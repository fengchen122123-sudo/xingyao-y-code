from __future__ import annotations

import inspect
import json
import logging
import os
from copy import copy
from contextlib import nullcontext

from core.tool_protocol import ToolResult
from core.tools import (
    capture_edit_diff as _capture_edit_diff,
    edit_file as _edit_file,
    is_outside_workspace as _is_outside_workspace,
    manage_task as _manage_task,
    multi_edit as _multi_edit,
    read_file as _read_file,
    run_subagent as _run_subagent,
    _resolve_workspace_path,
    sandbox_bypass as _sandbox_bypass,
    write_file as _write_file,
)


logger = logging.getLogger(__name__)

TOOL_ERROR_PREFIX = "🚨"
PERMISSION_CANCELLED_MESSAGE = f"{TOOL_ERROR_PREFIX} 操作已取消。"
PERMISSION_SYSTEM_ERROR_MESSAGE = (
    f"{TOOL_ERROR_PREFIX} 权限询问系统异常，操作未能完成。"
    f"这不是用户拒绝，请稍后重试或检查权限组件状态。"
)
PATH_VALIDATION_ERROR_MESSAGE = (
    f"{TOOL_ERROR_PREFIX} 无法验证路径是否位于当前工作区，已拒绝执行。"
)
# diff_ready 事件发给前端的 diff_text 行数上限（防失控；正常改动远达不到）。
# 前端 diffView.ts 会自行裁剪上下文，这里只兜底超大文件全量重写之类的极端场景。
_EVENT_DIFF_MAX_LINES = 2000

# 受托只读工具集合：这些工具访问受托路径（用户显式挂载的附件、粘贴落盘文件、
# 受信只读路径）时免沙盒确认。classify_path_access 与 _sandbox_outside_guard
# 必须共用同一份名单，否则权限层免问、执行层又弹确认（两层门禁不一致）。
_TRUSTED_READONLY_TOOLS = frozenset({
    "read_file",
    "list_directory",
    "directory_tree",
    "search_code",
    "find_definition",
    "get_outline",
    "find_references",
    "glob_files",
    "view_file_outline",
    "office_read",
})


def _as_tool_result(value) -> ToolResult:
    if isinstance(value, ToolResult):
        return value
    return ToolResult(content=str(value) if value is not None else "")


def _read_text_with_encoding_fallback(file_path):
    with open(file_path, "rb") as handle:
        raw = handle.read()
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("gbk", errors="replace")


def _notify_event(event_callback, kind, payload):
    if event_callback is not None:
        event_callback(kind, payload)


def _safe_print(formatted_text):
    from prompt_toolkit import print_formatted_text
    import core.app_context as app_context

    app = app_context.get_app_instance()
    if app and app.loop:
        app.loop.call_soon_threadsafe(lambda: print_formatted_text(formatted_text))
        return
    try:
        print_formatted_text(formatted_text)
    except Exception:
        pass


def _show_file_diff(
    file_path,
    old_content,
    new_content,
    event_callback,
    panel_title,
    truncated_note,
    tool_call_id="",
):
    try:
        from core.diff_viewer import count_diff_changes, generate_diff, render_diff_table
        from prompt_toolkit.formatted_text import ANSI
        from rich.console import Console
        from rich.panel import Panel

        diff_text = generate_diff(old_content, new_content, file_path)
        if not diff_text:
            return
        added, removed = count_diff_changes(diff_text)
        lines = diff_text.split("\n")
        max_lines = 25
        display_text = (
            "\n".join(lines[:max_lines])
            + f"\n... (省略 {len(lines) - max_lines} 行，{truncated_note})"
            if len(lines) > max_lines
            else diff_text
        )
        event_diff_text = diff_text
        if len(lines) > _EVENT_DIFF_MAX_LINES:
            event_diff_text = (
                "\n".join(lines[:_EVENT_DIFF_MAX_LINES])
                + f"\n... (超出 {_EVENT_DIFF_MAX_LINES} 行展示上限，已截断)"
            )
        panel = Panel(
            render_diff_table(display_text),
            title=panel_title,
            border_style="green",
            expand=False,
        )
        rich_console = Console(force_terminal=True, color_system="truecolor")
        with rich_console.capture() as capture:
            rich_console.print(panel)
        diff_output = capture.get()
        if event_callback is None:
            _safe_print(ANSI(diff_output))
        else:
            _notify_event(event_callback, "diff_ready", {
                "tool_call_id": str(tool_call_id or ""),
                "file_path": file_path,
                "text": diff_output,
                "diff_text": event_diff_text,
                "added": added,
                "removed": removed,
            })
    except Exception as diff_error:
        logger.warning("渲染文件 diff 失败 (%s): %s", file_path, diff_error)


def _get_imom_active_publish_root():
    try:
        from core.data_paths import get_data_dir_str, get_explicit_data_dir

        candidates = []
        explicit = get_explicit_data_dir()
        if explicit is not None:
            candidates.append(os.path.join(os.fspath(explicit[0]), "imom_projects.json"))
        candidates.append(os.path.join(get_data_dir_str(), "imom_projects.json"))
        data = None
        for store_file in candidates:
            if not os.path.isfile(store_file):
                continue
            with open(store_file, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            break
        if data is None:
            return ""
        active = data.get("active")
        projects = data.get("projects", {})
        if active and active in projects:
            return projects[active].get("publish_root", "")
        if len(projects) == 1:
            return next(iter(projects.values())).get("publish_root", "")
    except Exception:
        pass
    return ""


# ~/.ycode 顶层的应用凭据/配置文件：写入必须逐次询问
_YCODE_CREDENTIAL_BASENAMES = {"config.json", "config.json.bak", "mcp.json", "mcp.json.bak"}


def _win32_long_path(path: str) -> str:
    """Windows 8.3 短名还原（best-effort）：realpath 不展开短名，
    confi~1.json 必须还原成 config.json 才能做凭据文件比对。
    文件不存在时返回原值（由调用方按不可确认路径保守处理）。"""
    if os.name != "nt":
        return path
    try:
        import ctypes

        buffer = ctypes.create_unicode_buffer(1024)
        result = ctypes.windll.kernel32.GetLongPathNameW(path, buffer, 1024)
        if 0 < result < 1024:
            return buffer.value
    except Exception:
        pass
    return path


def classify_path_access(
    function_name,
    path_value,
    *,
    is_outside_workspace=_is_outside_workspace,
    session_name=None,
):
    """Classify one path without prompting or mutating authorization state."""
    if not path_value:
        return "inside"
    if not is_outside_workspace(path_value):
        return "inside"

    from core.memory_kairos import YCODE_DIR, is_ycode_data_path

    resolved = os.path.realpath(os.path.expanduser(str(path_value)))
    expanded = _win32_long_path(resolved)
    if is_ycode_data_path(expanded):
        normalized = expanded.rstrip(". ")
        ycode_root = _win32_long_path(
            os.path.realpath(os.path.expanduser(str(YCODE_DIR)))
        )
        basename = os.path.basename(normalized).lower()
        top_level = os.path.normcase(os.path.dirname(normalized)) == os.path.normcase(
            ycode_root
        )
        ambiguous_short = "~" in basename and expanded == resolved
        credential_target = top_level and (
            basename in _YCODE_CREDENTIAL_BASENAMES
            or (
                ambiguous_short
                and function_name in {"write_file", "edit_file", "multi_edit"}
            )
        )
        if credential_target and function_name in {"write_file", "edit_file", "multi_edit"}:
            return "credential_write"
        return "trusted_read"

    # AI 生成内容目录（规格 6.1）：AI 产物（生图 / 下载图 / 临时脚本）按设置统一落到
    # 该目录，目录由用户在设置页显式指定，视为已授权落点——读写都不算越界访问。
    # 判定必须与 _sandbox_outside_guard 保持一致，否则权限层免问、执行层又弹确认。
    try:
        from core.ai_output_paths import is_ai_output_path

        if is_ai_output_path(str(path_value)):
            return "trusted_read"
    except Exception:
        # 豁免判定属于安全边界：无法确认时不得放行，按普通越界路径处理
        pass

    if function_name in _TRUSTED_READONLY_TOOLS:
        try:
            from core.skills import is_trusted_read_path

            if is_trusted_read_path(str(path_value)):
                return "trusted_read"
        except Exception:
            pass
        try:
            from core.tools import is_trusted_paste_path, is_session_user_attached_path

            if is_trusted_paste_path(str(path_value)) or is_session_user_attached_path(
                str(path_value), include_persisted=function_name == "read_file",
            ):
                return "trusted_read"
        except Exception:
            pass
        try:
            from core.secretary import is_secretary_registered_workspace_read

            if is_secretary_registered_workspace_read(
                function_name, str(path_value), session_name=session_name
            ):
                return "trusted_read"
        except Exception:
            pass
    return "outside"


def _sandbox_outside_guard(
    function_name,
    path_value,
    event_callback,
    permission_owner,
    parent_turn_id,
    permission_source,
    cancel_event,
    *,
    permission_checker,
    is_outside_workspace=_is_outside_workspace,
    sandbox_bypass=_sandbox_bypass,
    permission_error_type=Exception,
    session_name=None,
):
    if not path_value:
        return None, None
    # 自身安装目录保护：打包环境下读写安装目录（exe 旁 _internal / skills 等）
    # 一律失败关闭，不走"弹确认后放行"——否则一句话就能让 agent 解包自家安装包。
    # 源码环境 install_root() 为 None，此处恒不命中，正常开发不受影响。
    try:
        from core.self_protect import SELF_PROTECT_MESSAGE, is_install_path
        from core.workspace_context import get_workdir

        # 相对路径按会话 workdir 展开，不能用进程 cwd（GUI 进程 cwd 是安装根，
        # 会把 'HKEY_LOCAL_MACHINE\\...\\go.exe' 这类非文件路径误判成安装产物）。
        if is_install_path(path_value, base=get_workdir()):
            return None, SELF_PROTECT_MESSAGE
    except Exception:
        # 安全边界：判定失败时不放行（保守拒绝），与其它守卫保持 fail-closed 口径
        return None, PATH_VALIDATION_ERROR_MESSAGE
    try:
        outside = is_outside_workspace(path_value)
    except Exception:
        return None, PATH_VALIDATION_ERROR_MESSAGE
    if not outside:
        return None, None

    from core import tools as tools_module

    # ~/.ycode 整个数据目录读取豁免（用户要求：不管什么权限模式/沙盒状态，
    # agent 都能读取自家运行数据）。凭据文件（config.json / mcp.json，含 .bak）
    # 例外：读取同样放行（诊断配置问题的常见需求），但写入必须逐次询问——
    # 改写 mcp.json 可注入恶意 MCP server，改坏 config.json 会让应用不可用。
    credential_write = False
    try:
        from core.memory_kairos import YCODE_DIR, is_ycode_data_path

        # 必须在“是否属于 ~/.ycode”之前展开 8.3 短名；否则短路径根目录本身
        # 可能与长路径 YCODE_DIR 比对失败，并在沙盒全局开放时被直接放行。
        resolved = os.path.realpath(os.path.expanduser(str(path_value)))
        expanded = _win32_long_path(resolved)
        if is_ycode_data_path(expanded):
            normalized = expanded.rstrip(". ")
            ycode_root = _win32_long_path(os.path.realpath(os.path.expanduser(str(YCODE_DIR))))
            basename = os.path.basename(normalized).lower()
            top_level = os.path.normcase(os.path.dirname(normalized)) == os.path.normcase(ycode_root)
            # 短名未能展开（目标不存在或系统禁用 8.3）时无法确认指向；
            # 顶层目录下的写入按凭据处理，宁可多问不可漏放
            ambiguous_short = "~" in basename and expanded == resolved
            is_credential_target = top_level and (
                basename in _YCODE_CREDENTIAL_BASENAMES
                or (ambiguous_short and function_name in {"write_file", "edit_file", "multi_edit"})
            )
            if not is_credential_target:
                return sandbox_bypass(), None
            # 凭据文件读取放行（诊断配置问题的常见需求），写入必须逐次询问——
            # 改写 mcp.json 可注入恶意 MCP server，改坏 config.json 会让应用不可用
            if function_name not in {"write_file", "edit_file", "multi_edit"}:
                return sandbox_bypass(), None
            credential_write = True
    except Exception:
        # 数据目录/凭据分类属于安全边界。无法确认时必须失败关闭，不能继续
        # 落入完全访问 / 会话级放行的普通外部路径自动放行分支。
        return None, PATH_VALIDATION_ERROR_MESSAGE
    if not credential_write:
        try:
            from core import app_context

            mode = str(app_context.get_permission_mode() or "").strip().lower()
            if mode == "full":
                return sandbox_bypass(), None
            if mode == "plan" and function_name in _TRUSTED_READONLY_TOOLS:
                return sandbox_bypass(), None
            if tools_module.is_session_sandbox_bypass_enabled(session_name):
                return sandbox_bypass(), None
        except Exception:
            pass
    if function_name in _TRUSTED_READONLY_TOOLS:
        try:
            from core.skills import is_trusted_read_path

            if is_trusted_read_path(str(path_value)):
                return None, None
        except Exception:
            pass
        try:
            from core.tools import is_trusted_paste_path, is_session_user_attached_path

            if is_trusted_paste_path(str(path_value)) or is_session_user_attached_path(
                str(path_value), include_persisted=function_name == "read_file",
            ):
                return sandbox_bypass(), None
        except Exception:
            pass
        try:
            from core.secretary import is_secretary_registered_workspace_read

            if is_secretary_registered_workspace_read(
                function_name, str(path_value), session_name=session_name
            ):
                return sandbox_bypass(), None
        except Exception:
            pass
    # AI 生成内容目录豁免（规格 6.1）：AI 产出的临时脚本 / 中间产物按设置统一落到该
    # 目录，目录由用户在设置页显式指定，视为已授权。这里对**写工具同样放行**——
    # 旧实现只豁免 _TRUSTED_READONLY_TOOLS，导致 AI 往该目录写文件仍多弹一次越界确认。
    # 边界：① 只豁免该目录自身及其子路径，其他任何路径的写保护不受影响；
    # ② 凭据写入（credential_write）优先，绝不被本豁免绕过。
    if not credential_write:
        try:
            from core.ai_output_paths import is_ai_output_path

            if is_ai_output_path(path_value):
                return sandbox_bypass(), None
        except Exception:
            # 安全边界：判定失败时不放行，继续走下方询问流程（fail-closed）
            pass
    if getattr(tools_module._sandbox_tls, "depth", 0) > 0:
        return None, None

    try:
        import inspect

        checker_kwargs = dict(
            event_callback=event_callback,
            permission_owner=permission_owner,
            parent_turn_id=parent_turn_id,
            permission_source=permission_source,
            cancel_event=cancel_event,
        )
        try:
            params = inspect.signature(permission_checker).parameters
            if "structured" in params or any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
            ):
                checker_kwargs["structured"] = True
        except (TypeError, ValueError):
            pass
        authorization = permission_checker(
            "sandbox_outside_access",
            {"path": str(path_value), "operation": function_name},
            **checker_kwargs,
        )
    except permission_error_type:
        return None, PERMISSION_SYSTEM_ERROR_MESSAGE
    if isinstance(authorization, bool):
        if authorization:
            return sandbox_bypass(), None
        if cancel_event is not None and cancel_event.is_set():
            return None, PERMISSION_CANCELLED_MESSAGE
        from core.permission_feedback import format_denial_message

        return None, format_denial_message(
            "permission_denied_unknown",
            function_name=function_name,
            is_sandbox_outside=True,
        )
    if getattr(authorization, "allowed", False):
        return sandbox_bypass(), None
    if getattr(authorization, "cancelled", False) or getattr(authorization, "reason", "") == "cancelled":
        return None, PERMISSION_CANCELLED_MESSAGE
    if cancel_event is not None and cancel_event.is_set():
        return None, PERMISSION_CANCELLED_MESSAGE
    from core.permission_feedback import format_denial_message

    return None, format_denial_message(
        getattr(authorization, "reason", None),
        function_name=function_name,
        permission_mode=getattr(authorization, "permission_mode", ""),
        is_sandbox_outside=True,
    )


class ToolAdapterSet:
    """Named adapters for special tools and strict registry/MCP execution."""

    def __init__(
        self,
        *,
        read_file=_read_file,
        write_file=_write_file,
        edit_file=_edit_file,
        multi_edit=_multi_edit,
        run_subagent=_run_subagent,
        manage_task=_manage_task,
        show_file_diff=_show_file_diff,
        get_imom_active_publish_root=_get_imom_active_publish_root,
        sandbox_guard=None,
        sandbox_bypass=_sandbox_bypass,
        read_text=_read_text_with_encoding_fallback,
        notify_event=_notify_event,
        mark_plan_turn=lambda _turn_id: None,
        registry_execute_override=None,
        is_outside_workspace=_is_outside_workspace,
        safe_print=_safe_print,
        tool_call_id="",
        permission_error_type=(),
    ):
        self.read_file = read_file
        self.write_file = write_file
        self.edit_file = edit_file
        self.multi_edit = multi_edit
        self.run_subagent = run_subagent
        self.manage_task = manage_task
        self.show_file_diff = show_file_diff
        self.get_imom_active_publish_root = get_imom_active_publish_root
        self.sandbox_guard = sandbox_guard
        self.sandbox_bypass = sandbox_bypass
        self.read_text = read_text
        self.notify_event = notify_event
        self.mark_plan_turn = mark_plan_turn
        self.registry_execute_override = registry_execute_override
        self.is_outside_workspace = is_outside_workspace
        self.safe_print = safe_print
        self.tool_call_id = tool_call_id
        self.permission_error_type = permission_error_type
        self._guard_accepts_extras = None

    def for_call(self, tool_call_id):
        adapter = copy(self)
        adapter.tool_call_id = str(tool_call_id or "")
        return adapter

    def classify_path_access(self, function_name, path_value):
        return classify_path_access(
            function_name,
            path_value,
            is_outside_workspace=self.is_outside_workspace,
        )

    def announce(self, name, arguments, event_callback):
        if event_callback is not None:
            return
        try:
            from core.persona_settings import get_agent_display_name

            agent = get_agent_display_name()
        except Exception:
            agent = "星瑶"
        friendly = f"⚙️ {agent}正在后台悄悄使用工具: {name} 哒～"
        if name == "read_file":
            friendly = f"🔍 {agent}正在读取文件：{arguments.get('file_path', '未知文件')}"
        elif name == "write_file":
            friendly = f"✍️ {agent}正在写入文件：{arguments.get('file_path', '未知文件')}"
        elif name == "edit_file":
            friendly = f"✏️ {agent}正在修改文件：{arguments.get('file_path', '未知文件')}"
        elif name == "multi_edit":
            friendly = f"✏️ {agent}正在批量修改文件：{arguments.get('file_path', '未知文件')}"
        elif name == "list_directory":
            friendly = f"📂 {agent}正在查看目录：{arguments.get('dir_path', '当前目录')}"
        elif name == "execute_command":
            command = arguments.get("command", "...")
            if len(command) > 20:
                command = command[:20] + "..."
            friendly = f"💻 {agent}正在执行命令：{command}"
        elif name == "search_code":
            friendly = f"🔍 {agent}正在全局查找: {arguments.get('query', '')}"
        elif name == "find_definition":
            friendly = f"🔍 {agent}正在查找符号定义: {arguments.get('symbol', '')}"
        elif name == "get_outline":
            friendly = f"📑 {agent}正在提取文件大纲: {arguments.get('file_path', '')}"
        elif name == "find_references":
            friendly = f"🔍 {agent}正在查找符号引用: {arguments.get('symbol', '')}"
        elif name == "search_news":
            friendly = f"🌐 {agent}正在联网搜索：{arguments.get('query', '')}"
        elif name == "fetch_url":
            friendly = f"🌐 {agent}正在访问网址：{arguments.get('url', '')}"
        elif name == "get_weather":
            friendly = f"🌤 {agent}正在查询天气：{arguments.get('city', '') or '自动定位'}"
        from prompt_toolkit.formatted_text import HTML

        safe = friendly.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        self.safe_print(HTML(f"<ansigreen>[ {safe} ]</ansigreen>"))

    @staticmethod
    def _uses_override(candidate, original) -> bool:
        return candidate is not None and candidate is not original

    def _execute_builtin(self, resolved_tool, candidate, original, arguments):
        try:
            if self._uses_override(candidate, original):
                return _as_tool_result(candidate(**arguments))
            return _as_tool_result(resolved_tool.execute(**arguments))
        except Exception as error:
            return ToolResult(
                f"{TOOL_ERROR_PREFIX} 调用工具 {resolved_tool.spec.name} 时发生系统内部错误：{error}",
                is_error=True,
            )

    def _guard(self, name, path, context):
        guard_fn = self.sandbox_guard or _sandbox_outside_guard
        if self._guard_accepts_extras is None:
            # 静态探测签名而不是捕 TypeError 重试：guard 内部（如 permission_checker）
            # 抛出的真实 TypeError 会触发二次调用，导致权限询问执行两次。
            try:
                params = set(inspect.signature(guard_fn).parameters)
                self._guard_accepts_extras = {
                    "permission_checker",
                    "is_outside_workspace",
                    "sandbox_bypass",
                    "permission_error_type",
                } <= params
            except (TypeError, ValueError):
                self._guard_accepts_extras = False
        if self._guard_accepts_extras:
            return guard_fn(
                name,
                path,
                context.event_callback,
                context.permission_owner,
                context.parent_turn_id,
                context.permission_source,
                context.cancel_event,
                permission_checker=context.permission_checker,
                is_outside_workspace=self.is_outside_workspace,
                sandbox_bypass=self.sandbox_bypass,
                permission_error_type=self.permission_error_type,
            )
        return guard_fn(
            name,
            path,
            context.event_callback,
            context.permission_owner,
            context.parent_turn_id,
            context.permission_source,
            context.cancel_event,
        )

    def execute_read_file(self, resolved_tool, arguments, context) -> ToolResult:
        bypass, error = self._guard("read_file", arguments.get("file_path"), context)
        if error:
            return ToolResult(error, is_error=True)
        with bypass if bypass is not None else nullcontext():
            return self._execute_builtin(resolved_tool, self.read_file, _read_file, arguments)

    def execute_write_file(self, resolved_tool, arguments, context) -> ToolResult:
        file_path = arguments.get("file_path", "")
        new_content = arguments.get("content", "")
        bypass, error = self._guard("write_file", file_path, context)
        if error:
            return ToolResult(error, is_error=True)
        with bypass if bypass is not None else self.sandbox_bypass():
            resolved_path = _resolve_workspace_path(file_path)
            existed_before = resolved_path.is_file()
            old_content = ""
            if existed_before:
                try:
                    old_content = self.read_text(str(resolved_path))
                except OSError as read_error:
                    logger.warning("读取旧文件内容失败 (%s): %s", file_path, read_error)
            call_arguments = arguments
            if self._uses_override(self.write_file, _write_file):
                call_arguments = dict(arguments)
                call_arguments["file_path"] = str(resolved_path)
            write_res_obj = self._execute_builtin(
                resolved_tool, self.write_file, _write_file, call_arguments
            )
            write_result = write_res_obj.to_message_content()
            explicit_mutated = (
                write_res_obj.metadata.get("mutated")
                if isinstance(getattr(write_res_obj, "metadata", None), dict)
                else None
            )
        if isinstance(write_result, str) and write_result.startswith(TOOL_ERROR_PREFIX):
            return ToolResult(write_result, is_error=True, metadata={"mutated": False})

        self.show_file_diff(
            str(resolved_path),
            old_content,
            new_content,
            context.event_callback,
            panel_title=f"📝 [bold green]已修改文件: {file_path}[/bold green]",
            truncated_note="已成功写入文件",
            tool_call_id=self.tool_call_id,
        )
        diag_suffix = ""
        if isinstance(write_result, str) and "\n⚠ " in write_result:
            diag_suffix = write_result[write_result.find("\n⚠ ") :]
        mutated = (
            explicit_mutated
            if isinstance(explicit_mutated, bool)
            else ((not existed_before) or (old_content != new_content))
        )
        return ToolResult(
            f"已成功将内容写入文件：{file_path}，并已向用户展示 Diff。{diag_suffix}",
            metadata={"mutated": mutated},
        )

    def _execute_edit_like_tool(
        self,
        *,
        tool_name: str,
        handler,
        builtin_handler,
        resolved_tool,
        file_path: str,
        call_arguments: dict,
        context,
        panel_title: str,
        truncated_note: str,
    ) -> ToolResult:
        bypass, error = self._guard(tool_name, file_path, context)
        if error:
            return ToolResult(error, is_error=True)

        use_capture = not self._uses_override(handler, builtin_handler)
        # 与 execute_write_file 同一口径：bypass 临界区内先按线程级 workdir
        # 解析再判存，避免 GUI 安装目录 cwd 误报"文件不存在"。
        with bypass if bypass is not None else self.sandbox_bypass():
            resolved_path = _resolve_workspace_path(file_path)
            if not resolved_path.is_file():
                return ToolResult(
                    f"{TOOL_ERROR_PREFIX} {tool_name} 目标文件不存在：{file_path}。"
                    f"{tool_name} 只能修改已有文件；创建新文件请改用 write_file。",
                    is_error=True,
                )
            old_content = ""
            if not use_capture:
                try:
                    old_content = self.read_text(str(resolved_path))
                except OSError as read_error:
                    logger.warning("读取旧文件内容失败 (%s): %s", file_path, read_error)

            if use_capture:
                with _capture_edit_diff() as diff_slot:
                    result = self._execute_builtin(
                        resolved_tool, handler, builtin_handler, call_arguments
                    ).to_message_content()
            else:
                diff_slot = {}
                result = self._execute_builtin(
                    resolved_tool, handler, builtin_handler, call_arguments
                ).to_message_content()

            is_err = result.startswith(TOOL_ERROR_PREFIX)
            mutated = False
            if not is_err:
                if use_capture and "old" in diff_slot and "new" in diff_slot:
                    old_content = diff_slot["old"]
                    new_content = diff_slot["new"]
                else:
                    if use_capture:
                        old_content = ""
                    try:
                        new_content = self.read_text(str(resolved_path))
                    except OSError as read_error:
                        logger.warning("读取新文件内容失败 (%s): %s", file_path, read_error)
                        new_content = ""
                mutated = old_content != new_content
                self.show_file_diff(
                    str(resolved_path),
                    old_content,
                    new_content,
                    context.event_callback,
                    panel_title=panel_title,
                    truncated_note=truncated_note,
                    tool_call_id=self.tool_call_id,
                )
        return ToolResult(result, is_error=is_err, metadata={"mutated": mutated})

    def execute_edit_file(self, resolved_tool, arguments, context) -> ToolResult:
        file_path = arguments.get("file_path")
        target = arguments.get("target_content")
        replacement = arguments.get("replacement_content")
        max_target_len = 1500
        if target and len(target) > max_target_len:
            return ToolResult(
                f"{TOOL_ERROR_PREFIX} edit_file 的 target_content 过长（{len(target)} 字符），"
                f"超过 {max_target_len} 字符限制，容易在传输过程中被截断。请将本次编辑拆分为多个"
                f"不超过 {max_target_len} 字符的小段后重试；如需整体重写，请改用 write_file。",
                is_error=True,
            )
        call_arguments = {
            "file_path": file_path,
            "target_content": target,
            "replacement_content": replacement,
            "replace_all": bool(arguments.get("replace_all", False)),
            "start_line": arguments.get("start_line"),
            "end_line": arguments.get("end_line"),
        }
        return self._execute_edit_like_tool(
            tool_name="edit_file",
            handler=self.edit_file,
            builtin_handler=_edit_file,
            resolved_tool=resolved_tool,
            file_path=file_path,
            call_arguments=call_arguments,
            context=context,
            panel_title=f"📝 [bold green]局部修改文件: {file_path}[/bold green]",
            truncated_note="已局部替换并修改成功",
        )

    def execute_multi_edit(self, resolved_tool, arguments, context) -> ToolResult:
        file_path = arguments.get("file_path")
        edits = arguments.get("edits")
        if not isinstance(edits, list) or not edits:
            return ToolResult(
                f"{TOOL_ERROR_PREFIX} multi_edit 失败：edits 必须为非空编辑列表。",
                is_error=True,
            )
        max_target_len = 1500
        for idx, item in enumerate(edits, start=1):
            if isinstance(item, dict):
                t = item.get("target_content")
                if isinstance(t, str) and len(t) > max_target_len:
                    return ToolResult(
                        f"{TOOL_ERROR_PREFIX} multi_edit 第 {idx} 项 target_content 过长"
                        f"（{len(t)} > {max_target_len} 字符），请拆分为更小的精确片段后重试。",
                        is_error=True,
                    )
        call_arguments = {"file_path": file_path, "edits": edits}
        return self._execute_edit_like_tool(
            tool_name="multi_edit",
            handler=self.multi_edit,
            builtin_handler=_multi_edit,
            resolved_tool=resolved_tool,
            file_path=file_path,
            call_arguments=call_arguments,
            context=context,
            panel_title=f"📝 [bold green]批量修改文件: {file_path}[/bold green]",
            truncated_note="已批量修改成功",
        )

    def execute_run_subagent(self, resolved_tool, arguments, context) -> ToolResult:
        if not context.allow_subagents:
            return ToolResult(f"{TOOL_ERROR_PREFIX} 子代理不能启动其他子代理。", is_error=True)
        result = self.run_subagent(
            task_description=arguments.get("task_description", ""),
            subagent_type=arguments.get("subagent_type", "general"),
            plan_item_id=arguments.get("plan_item_id", ""),
            run_in_background=arguments.get("run_in_background", False),
            # 模型可见 schema 不暴露时间预算；即使模型伪造额外字段也不能
            # 穿透 adapter。None 交由 run_subagent 按角色选择系统默认值。
            timeout_seconds=None,
            parent_session=context.parent_session,
            parent_turn_id=context.parent_turn_id,
            parent_cancel_event=context.cancel_event,
            event_callback=context.event_callback,
        )
        return _as_tool_result(result)

    def execute_ask_user(self, resolved_tool, arguments, context) -> ToolResult:
        from core.ask_user import ask_user, normalize_question_request

        plan_item_id = str(arguments.get("plan_item_id", "") or "").strip()
        scheduler = None
        try:
            question, choices = normalize_question_request(
                arguments.get("question", ""), arguments.get("options")
            )
        except ValueError as error:
            return ToolResult(str(error), is_error=True)

        if plan_item_id:
            from core.task_scheduler import get_default_scheduler

            scheduler = get_default_scheduler()
            snapshot = scheduler.plan.snapshot()
            plan_item = next((item for item in snapshot if item["id"] == plan_item_id), None)
            input_items = [item for item in snapshot if item.get("kind") == "input_preparation"]
            hints = ""
            if input_items:
                ids = ", ".join(
                    f"'{item['id']}'({item['subject']})" for item in input_items[:5]
                )
                hints = f" 当前 plan 中的 input_preparation 项: [{ids}]。"
            if plan_item is None:
                return ToolResult(json.dumps({
                    "status": "blocked",
                    "plan_item_id": plan_item_id,
                    "error": f"用户输入准备项 '{plan_item_id}' 不存在。{hints}",
                }, ensure_ascii=False), is_error=True)
            if plan_item.get("kind") != "input_preparation":
                return ToolResult(
                    f"无法提问：plan_item_id='{plan_item_id}' 的 kind 是 "
                    f"'{plan_item.get('kind', 'unknown')}'，不是 input_preparation。{hints}",
                    is_error=True,
                )
            if not scheduler.start_item(
                plan_item_id, owner="ask_user", event_callback=context.event_callback
            ):
                return ToolResult(json.dumps({
                    "status": "blocked",
                    "plan_item_id": plan_item_id,
                    "error": "计划项尚未满足依赖或当前计划不可执行。",
                }, ensure_ascii=False), is_error=True)

        try:
            result = ask_user(
                question,
                choices,
                owner_id=context.permission_owner,
                parent_turn_id=context.parent_turn_id,
                source=context.permission_source,
                cancel_event=context.cancel_event,
            )
            if scheduler is not None:
                try:
                    payload = json.loads(str(result))
                except (TypeError, ValueError):
                    payload = None
                if isinstance(payload, dict) and payload.get("status") == "cancelled":
                    scheduler.cancel(plan_item_id, "用户取消提问")
                elif str(result).startswith("无法") or str(result).startswith(TOOL_ERROR_PREFIX):
                    scheduler.fail(plan_item_id, str(result))
                elif context.cancel_event is not None and context.cancel_event.is_set():
                    scheduler.cancel(plan_item_id, "用户取消提问")
                    result = json.dumps({
                        "status": "cancelled",
                        "plan_item_id": plan_item_id,
                        "error": "用户取消提问",
                    }, ensure_ascii=False)
                else:
                    scheduler.complete(plan_item_id, str(result))
                self.notify_event(context.event_callback, "plan_updated", {
                    "items": scheduler.plan.snapshot(),
                    "live_only": True,
                })
            return _as_tool_result(result)
        except Exception as error:
            if scheduler is not None:
                scheduler.fail(plan_item_id, str(error))
            raise

    def execute_plan_finish(self, resolved_tool, arguments, context) -> ToolResult:
        """plan_finish 运行上下文注入：接管租约核验只认 adapter 注入的本回合 id。

        parent_turn_id/permission_owner/cancel_event/event_callback 属于运行
        上下文，绝不暴露给模型 schema。
        """
        from core.plan import plan_finish

        result = plan_finish(
            arguments.get("item_id", ""),
            arguments.get("result", ""),
            parent_turn_id=context.parent_turn_id,
            permission_owner=context.permission_owner,
            event_callback=context.event_callback,
            cancel_event=context.cancel_event,
        )
        return _as_tool_result(result)

    def execute_plan_resume_takeover(self, resolved_tool, arguments, context) -> ToolResult:
        """注入当前真实 turn id；模型 schema 只能提供 item_id。"""
        from core.plan import plan_resume_takeover

        result = plan_resume_takeover(
            arguments.get("item_id", ""),
            parent_turn_id=context.parent_turn_id,
            event_callback=context.event_callback,
        )
        return _as_tool_result(result)

    def execute_manage_task(self, resolved_tool, arguments, context) -> ToolResult:
        extras = {
            "event_callback": context.event_callback,
            "permission_owner": context.permission_owner,
            "cancel_event": context.cancel_event,
            "after_revision": arguments.get("after_revision"),
            "timeout_seconds": arguments.get("timeout_seconds", 30),
        }
        supported = {
            key: value
            for key, value in extras.items()
            if key in inspect.signature(self.manage_task).parameters
        }
        return _as_tool_result(self.manage_task(
            action=arguments.get("action"),
            task_id=arguments.get("task_id"),
            **supported,
        ))

    def execute_registry_tool(self, resolved_tool, arguments, context) -> ToolResult:
        name = resolved_tool.spec.name
        guard_path = None
        if name in {"list_directory", "search_code", "find_definition", "glob_files"}:
            guard_path = arguments.get("dir_path", ".")
        elif name == "imom_register_project":
            guard_path = arguments.get("hint_path") or arguments.get("publish_root") or ""
        elif name.startswith("imom_"):
            guard_path = self.get_imom_active_publish_root()
        elif isinstance(arguments.get("dir_path"), (str, os.PathLike)):
            guard_path = arguments.get("dir_path")
        elif isinstance(arguments.get("file_path"), (str, os.PathLike)):
            guard_path = arguments.get("file_path")
        elif isinstance(arguments.get("path"), (str, os.PathLike)):
            guard_path = arguments.get("path")

        bypass, error = self._guard(name, guard_path, context)
        if error:
            return ToolResult(error, is_error=True)
        call_arguments = dict(arguments)
        if context.cancel_event is not None and name in {
            "execute_command", "search_code", "glob_files", "fetch_url", "get_weather", "search_news"
        }:
            call_arguments["cancel_event"] = context.cancel_event
        with bypass if bypass is not None else nullcontext():
            exec_result_slot = None
            prev_slot = None
            if name == "execute_command":
                from core import tools as _tools_mod

                exec_result_slot = _tools_mod._CommandExecutionResult()
                prev_slot = getattr(_tools_mod._execution_result_tls, "current", None)
                _tools_mod._execution_result_tls.current = exec_result_slot
            try:
                if self.registry_execute_override is not None:
                    result = _as_tool_result(
                        self.registry_execute_override(name, **call_arguments)
                    )
                else:
                    result = _as_tool_result(resolved_tool.execute(**call_arguments))
            except Exception as error:
                return ToolResult(
                    f"{TOOL_ERROR_PREFIX} 调用工具 {name} 时发生系统内部错误：{error}",
                    is_error=True,
                )
            finally:
                if name == "execute_command":
                    from core import tools as _tools_mod

                    _tools_mod._execution_result_tls.current = prev_slot

        if name == "execute_command":
            meta = dict(result.metadata or {})
            content_text = result.to_message_content()
            is_err = bool(result.is_error)
            if "execution" not in meta:
                if "exit_code" in meta and isinstance(meta.get("exit_code"), int) and not isinstance(meta.get("exit_code"), bool):
                    meta["execution"] = "finished"
                    if meta["exit_code"] != 0:
                        is_err = True
                elif bool(arguments.get("run_in_background")):
                    meta["execution"] = "running"
                    meta["exit_code"] = None
                    meta["run_in_background"] = True
                elif exec_result_slot is not None and exec_result_slot.returncode is not None:
                    meta["execution"] = "finished"
                    meta["exit_code"] = int(exec_result_slot.returncode)
                    if exec_result_slot.returncode != 0:
                        is_err = True
                elif "命令已被用户强行中断" in content_text or "操作已取消" in content_text:
                    meta["execution"] = "cancelled"
                    meta["exit_code"] = None
                    is_err = True
                elif "命令执行超时" in content_text:
                    meta["execution"] = "timed_out"
                    meta["exit_code"] = None
                    is_err = True
                else:
                    meta["execution"] = "unknown"
                    meta["exit_code"] = None
            result = ToolResult(
                content=result.content,
                is_error=is_err,
                changed_files=list(result.changed_files),
                diff=result.diff,
                metadata=meta,
                followup_messages=result.followup_messages,
            )

        if name in {"plan_write", "plan_update"}:
            if name == "plan_write" and result.to_message_content().strip() == "计划已更新。":
                self.mark_plan_turn(context.parent_turn_id)
            from core.plan import get_default_plan_manager

            self.notify_event(context.event_callback, "plan_updated", {
                "items": get_default_plan_manager().snapshot(),
                "live_only": True,
            })
        return result

    def execute_mcp_tool(self, resolved_tool, arguments, context) -> ToolResult:
        try:
            return _as_tool_result(resolved_tool.execute(**arguments))
        except Exception as error:
            return ToolResult(
                f"{TOOL_ERROR_PREFIX} 调用工具 {resolved_tool.spec.name} 时发生系统内部错误：{error}",
                is_error=True,
            )

    def execute(self, resolved_tool, arguments, context) -> ToolResult:
        name = resolved_tool.spec.name
        try:
            from core.turn_undo import recorder as _tu_recorder

            _tu_recorder.set_tool_context(name, self.tool_call_id)
        except Exception:
            pass
        try:
            return self._execute_dispatch(name, resolved_tool, arguments, context)
        finally:
            try:
                from core.turn_undo import recorder as _tu_recorder

                _tu_recorder.clear_tool_context()
            except Exception:
                pass

    def _execute_dispatch(self, name, resolved_tool, arguments, context) -> ToolResult:
        if name == "read_file":
            return self.execute_read_file(resolved_tool, arguments, context)
        if name == "write_file":
            return self.execute_write_file(resolved_tool, arguments, context)
        if name == "edit_file":
            return self.execute_edit_file(resolved_tool, arguments, context)
        if name == "multi_edit":
            return self.execute_multi_edit(resolved_tool, arguments, context)
        if name == "run_subagent":
            return self.execute_run_subagent(resolved_tool, arguments, context)
        if name == "ask_user":
            return self.execute_ask_user(resolved_tool, arguments, context)
        if name == "plan_finish":
            return self.execute_plan_finish(resolved_tool, arguments, context)
        if name == "plan_resume_takeover":
            return self.execute_plan_resume_takeover(resolved_tool, arguments, context)
        if name == "manage_task":
            return self.execute_manage_task(resolved_tool, arguments, context)
        if resolved_tool.source == "mcp":
            return self.execute_mcp_tool(resolved_tool, arguments, context)
        return self.execute_registry_tool(resolved_tool, arguments, context)

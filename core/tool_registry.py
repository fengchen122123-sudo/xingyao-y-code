from __future__ import annotations

import logging
import os
from typing import Any, Iterable

from core.automation import tool_policy as automation_tool_policy
from core.computer.tool_adapter import RESERVED_COMPUTER_TOOL_NAMES
from core.tool_protocol import ToolResult, ToolSpec

_LOGGER = logging.getLogger(__name__)


def _absolute_path_example() -> str:
    if os.environ.get("YCODE_TOOL_PROFILE", "").strip().lower() == "server":
        return "/data/work/demo"
    return "D:\\\\work\\\\demo"

# 调度层（core/llm.py）会向 arguments 注入 schema 之外的内部上下文参数，
# 过滤未知参数时必须放行这些键，否则会破坏取消/权限链路
_INTERNAL_ARG_KEYS = {
    "cancel_event",
    "event_callback",
    "permission_owner",
    "permission_source",
    "parent_turn_id",
}


class ToolRegistry:
    def __init__(self, specs: Iterable[ToolSpec] = ()):
        self._specs: dict[str, ToolSpec] = {}
        for spec in specs:
            self.register(spec)

    def register(self, spec: ToolSpec) -> None:
        if not spec.name:
            raise ValueError("tool name must not be empty")
        if spec.name in RESERVED_COMPUTER_TOOL_NAMES:
            raise ValueError(f"reserved computer tool name: {spec.name}")
        if spec.name in self._specs:
            raise ValueError(f"duplicate tool: {spec.name}")
        self._specs[spec.name] = spec

    def unregister(self, name: str) -> None:
        """卸载指定工具（插件热切换用）；工具不存在时抛 KeyError。"""
        del self._specs[name]

    def get(self, name: str) -> ToolSpec:
        try:
            return self._specs[name]
        except KeyError as exc:
            raise KeyError(f"unknown tool: {name}") from exc

    def all(self) -> tuple[ToolSpec, ...]:
        return tuple(self._specs.values())

    def api_schemas(self) -> list[dict[str, Any]]:
        return [spec.api_schema() for spec in self._specs.values()]

    @staticmethod
    def _filtered_arguments(spec: ToolSpec, arguments: dict[str, Any]) -> dict[str, Any]:
        props = (spec.input_schema or {}).get("properties")
        if isinstance(props, dict) and props:
            return {
                key: value for key, value in arguments.items()
                if key in props or key in _INTERNAL_ARG_KEYS
            }
        return arguments

    def execute_strict(self, tool_name: str, **arguments: Any) -> ToolResult:
        spec = self.get(tool_name)
        result = spec.execute(**self._filtered_arguments(spec, arguments))
        if isinstance(result, ToolResult):
            return result
        return ToolResult(content=str(result) if result is not None else "")

    def execute(self, tool_name: str, **arguments: Any) -> ToolResult:
        spec = self._specs.get(tool_name)
        if spec is None:
            return ToolResult(content=f"Unknown tool: {tool_name}", is_error=True)
        try:
            return self.execute_strict(tool_name, **arguments)
        except Exception as exc:
            return ToolResult(content=f"Tool execution error: {exc}", is_error=True)


def _schema(properties: dict[str, Any], required: list[str] | None = None, **extra: Any) -> dict[str, Any]:
    result: dict[str, Any] = {"type": "object", "properties": properties}
    if required:
        result["required"] = required
    for key, value in extra.items():
        if value is not None:
            result[key] = value
    return result


def filter_reserved_tool_schemas(schemas: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    blocked: list[str] = []
    allowed: list[dict[str, Any]] = []
    for schema in schemas:
        name = str(schema.get("function", {}).get("name", "") or "")
        if name in RESERVED_COMPUTER_TOOL_NAMES:
            blocked.append(name)
        else:
            allowed.append(schema)
    if blocked:
        _LOGGER.warning(
            "MCP 提供了电脑操控保留名工具，已拒绝合并: %s",
            ", ".join(sorted(set(blocked))),
        )
    return allowed


CLI_EXCLUDED_TOOLS: frozenset[str] = frozenset({
    "theme_manage",
    "persona_manage",
    "automation_list",
    "automation_create",
    "automation_update",
    "automation_delete",
    "automation_run_now",
    "workflow_list",
    "workflow_run",
    "workflow_save",
    "workflow_finish",
    "feishu_manage",
    "lan_manage",
    "decision_manage",
    "computer_control",
    "pty_manage",
    "browser_pane",
    "screenshot_capture",
    "browser_set_viewport",
    "clipboard_image",
    "dispatch_task",
    "open_session",
    "secretary_probe",
    "list_projects",
    "list_sessions",
    "read_session",
    "manage_memory",
    "update_manage",
    "diagram_manage",
    # 只读查询类：斜杠命令（/usage /share /doctor）或已保留的同名工具
    # （search_sessions）完全覆盖，不必再占一份 schema。
    "usage_stats",
    "session_export",
    "doctor_run",
    "search_conversations",
    "session_manage",
    "model_manage",
    "get_weather",
    "search_news",
    "fetch_image",
})

SERVER_EXCLUDED_TOOLS: frozenset[str] = (
    CLI_EXCLUDED_TOOLS - {"browser_set_viewport", "computer_control"}
) | frozenset({"skill_manage", "plugin_manage", "hook_manage"})

CODING_INCLUDED_TOOLS: frozenset[str] = frozenset({
    "read_file",
    "write_file",
    "edit_file",
    "multi_edit",
    "list_directory",
    "search_code",
    "glob_files",
    "find_definition",
    "get_outline",
    "find_references",
    "undo_turn",
    "tool_result_read",
    "execute_command",
    "manage_task",
    "run_subagent",
    "plan_write",
    "plan_update",
    "plan_read",
    "plan_retry",
    "plan_resume_takeover",
    "plan_finish",
    "ask_user",
    "recall_history",
    "fetch_url",
})

VALID_TOOL_PROFILES: tuple[str, ...] = ("full", "cli", "server", "coding")


def _resolve_tool_profile(profile: str | None = None) -> str:
    candidate = str(profile or "").strip().lower()
    if candidate in VALID_TOOL_PROFILES:
        return candidate
    try:
        import os

        env_value = os.environ.get("YCODE_TOOL_PROFILE", "").strip().lower()
        if env_value in VALID_TOOL_PROFILES:
            return env_value
    except Exception:
        pass
    try:
        import config

        cfg_value = str((config._load() or {}).get("tool_profile") or "").strip().lower()
        if cfg_value in VALID_TOOL_PROFILES:
            return cfg_value
    except Exception:
        pass
    try:
        from core.app_context import get_ui_flavor

        if get_ui_flavor() == "cli":
            return "coding"
    except Exception:
        pass
    return "full"


def build_default_registry(profile: str | None = None) -> ToolRegistry:
    from core import tools
    from core import lsp as _lsp
    from core.ask_user import ask_user
    from core.plan import (
        plan_finish,
        plan_read,
        plan_resume_takeover,
        plan_retry,
        plan_update,
        plan_write,
    )

    from core import tools_admin_integration
    from core import tools_admin_interaction
    from core import tools_admin_look
    from core import tools_admin_model
    from core import tools_admin_ops
    from core import tools_admin_session
    from core import tools_admin_skill

    read_specs = [
        ToolSpec(
            name="read_file",
            description="读取指定文件的文本内容。默认仅限当前工作目录内（用户可通过 /sandbox on 开放）；默认最多返回 2000 行，大文件（>50KB）自动只读前 500 行并提示分页；compress=False 默认返回完全原始内容，设 compress=True 可压缩（去行尾空白、合并空行）以节省 token 但会与原文不完全一致（编辑前需 compress=False 重读以保证 edit_file 匹配）；with_line_numbers=True 时返回 \"N: line\" 格式（1-based），便于配合 edit_file 的 start_line/end_line 精准定位大文件或重复代码段。",
            input_schema=_schema({
                "file_path": {"type": "string", "description": "当前工作目录内的文件路径"},
                "offset": {"type": "integer", "default": 0, "description": "从第几行开始读取（0 起）"},
                "limit": {"type": "integer", "description": "最多读取的行数（上限 2000）"},
                "compress": {"type": "boolean", "default": False, "description": "是否压缩文本（去行尾空白、合并空行）。默认 False 保留原始内容；浏览理解时可设 True 省 token，但编辑前需用 compress=False 重读"},
                "with_line_numbers": {"type": "boolean", "default": False, "description": "是否在每行前添加 1-based 行号前缀（如 \"1: code\\n2: code\\n\"）。默认 False。设 True 时 compress 被忽略；建议与 edit_file 的 start_line/end_line 参数配合使用，适用于大文件、重复代码段、字符串匹配易失败的场景"},
            }, ["file_path"]),
            execute=tools.read_file,
            read_only=True,
            requires_permission=False,
            parallel_safe=True,
            activity_description="读取文件",
            side_effect_scope="none",
        ),
        ToolSpec(
            name="list_directory",
            description="列出目录内容（仅限当前工作目录内，目录以 '/' 结尾标注）。支持设 depth=2..4 展示目录树。",
            input_schema=_schema({
                "dir_path": {"type": "string", "default": "."},
                "max_entries": {"type": "integer", "default": 200, "minimum": 1, "maximum": 1000},
                "depth": {"type": "integer", "default": 1, "minimum": 1, "maximum": 4, "description": "目录树展开深度（1=仅当前层，2-4=树状展开）"},
            }),
            execute=tools.list_directory,
            read_only=True,
            requires_permission=False,
            parallel_safe=True,
            activity_description="查看目录",
            side_effect_scope="none",
        ),
        ToolSpec(
            name="search_code",
            description="在项目中搜索代码内容；支持按 glob 过滤文件、output_mode（content/files/count）、区分大小写与自定义上下文行数。",
            input_schema=_schema({
                "query": {"type": "string"},
                "dir_path": {"type": "string", "default": "."},
                "glob": {"type": "string", "default": "", "description": "可选文件过滤通配符，如 '*.py'、'core/*.py'"},
                "output_mode": {
                    "type": "string",
                    "enum": ["content", "files", "count"],
                    "default": "content",
                    "description": "输出模式：content=匹配行及上下文，files=仅返回命中文件路径，count=各文件命中次数",
                },
                "case_sensitive": {"type": "boolean", "default": False, "description": "是否区分大小写（默认 False）"},
                "context_lines": {"type": "integer", "default": 1, "minimum": 0, "maximum": 5, "description": "content 模式下匹配行前后上下文行数"},
            }, ["query"]),
            execute=tools.search_code,
            read_only=True,
            requires_permission=False,
            parallel_safe=True,
            activity_description="搜索代码",
            side_effect_scope="none",
        ),
        ToolSpec(
            name="find_definition",
            description=(
                "查找符号（函数/类/方法）的定义位置。比 search_code 更精确——"
                "只匹配定义位置（def/class/function/func 等关键字），不匹配调用或字符串字面量。"
                "支持 Python/JS/TS/Go/Rust/Java/C/C++/C#。返回 file:line 格式，可直接用 read_file 跳转。"
            ),
            input_schema=_schema({
                "symbol": {"type": "string", "description": "要查找的符号名（函数名/类名/方法名）"},
                "dir_path": {"type": "string", "default": "."},
                "file_extensions": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "限定文件扩展名（如 ['.py', '.ts']），不传则全语言",
                },
            }, ["symbol"]),
            execute=_lsp.find_definition,
            read_only=True,
            requires_permission=False,
            parallel_safe=True,
            activity_description="查找符号定义",
            side_effect_scope="none",
        ),
        ToolSpec(
            name="get_outline",
            description=(
                "提取单个源码文件的结构大纲（类、函数、方法签名及行号区间）。"
                "阅读大文件前先调用本工具可快速掌握文件结构并配合 read_file(offset, limit) 精读。"
            ),
            input_schema=_schema({
                "file_path": {"type": "string", "description": "要分析大纲的文件路径"},
            }, ["file_path"]),
            execute=_lsp.get_outline,
            read_only=True,
            requires_permission=False,
            parallel_safe=True,
            activity_description="提取文件大纲",
            side_effect_scope="none",
        ),
        ToolSpec(
            name="find_references",
            description=(
                "跨文件查找符号的全部引用位置（按整词边界匹配，覆盖调用、导入与赋值），"
                "适合修改函数签名或重构前评估影响面。"
            ),
            input_schema=_schema({
                "symbol": {"type": "string", "description": "要查找引用的精确符号名（仅含字母/数字/下划线）"},
                "dir_path": {"type": "string", "default": "."},
                "file_extensions": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "限定文件扩展名（如 ['.py', '.ts']），不传则全语言",
                },
            }, ["symbol"]),
            execute=_lsp.find_references,
            read_only=True,
            requires_permission=False,
            parallel_safe=True,
            activity_description="查找符号引用",
            side_effect_scope="none",
        ),
        ToolSpec(
            name="recall_history",
            description=(
                "回溯当前会话更早被压缩归档的原始对话消息。before_msg_id 取自记忆摘要块"
                "尾部[更早摘要回溯]索引中的 msg_id（或上一批回溯结果里最早一条的 msg_id 减 1，"
                "避免重复返回该条），返回该边界及其之前（含边界自身）、摘要水位覆盖范围内的"
                "原始消息（时间正序，含角色）。"
                "仅用于恢复更早对话的细节；当前活跃上下文里已有的内容无需回溯。"
            ),
            input_schema=_schema({
                "before_msg_id": {"type": "integer", "description": "读取该 msg_id 及其之前（含边界自身）的已压缩消息", "minimum": 1},
                "limit": {"type": "integer", "default": 16, "minimum": 1, "maximum": 50, "description": "最多返回的消息条数"},
            }, ["before_msg_id"]),
            execute=tools.recall_history,
            read_only=True,
            requires_permission=False,
            parallel_safe=True,
            activity_description="回溯已压缩的历史消息",
            side_effect_scope="none",
        ),
        ToolSpec(
            name="search_sessions",
            description=(
                "跨会话按关键词全文检索历史消息（含已被压缩归档、不再出现在当前"
                "上下文里的早期消息），用于找回早前讨论过的细节。"
                "中文按两字 bigram 匹配（搜“缓存”可命中“缓存命中率”），英文/数字按整词"
                "匹配；每次检索前会先把新消息增量补进索引。"
                "这不是文件搜索：搜代码/文件请用 search_code 或 glob_files。"
            ),
            input_schema=_schema({
                "query": {
                    "type": "string",
                    "description": "检索关键词（中文两字词即可；英文/数字为整词匹配）",
                },
                "limit": {
                    "type": "integer",
                    "default": 10,
                    "minimum": 1,
                    "maximum": 50,
                    "description": "最多返回的消息条数",
                },
                "session": {
                    "type": "string",
                    "description": (
                        "可选：限定只在某个会话内检索，可传会话名或完整会话 UUID"
                        "（36 位，形如 xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx），"
                        "不传则跨全部会话"
                    ),
                },
            }, ["query"]),
            execute=tools.search_sessions,
            read_only=True,
            requires_permission=False,
            parallel_safe=True,
            activity_description="全文检索历史消息",
            side_effect_scope="none",
        ),
        ToolSpec(
            name="tool_result_read",
            description=(
                "按句柄取回被折叠（snip/elide）的工具结果原始内容。"
                "句柄来自工具结果 marker 里的 #xxxxxxxx（形如"
                "[snipped tool result #ab12cd34 — read_file, ...] 或 "
                "[elided tool result #ab12cd34 — ...]）。"
                "仅在折叠后确实需要原始细节时使用；未折叠的结果仍在上下文里，无需取回。"
                "mode=head/tail 按行读取，grep 按关键字检索带行号命中行，full 取全文。"
            ),
            input_schema=_schema({
                "handle": {
                    "type": "string",
                    "description": "归档句柄：marker 里 # 后的 8 位小写十六进制（如 ab12cd34）",
                },
                "mode": {
                    "type": "string",
                    "enum": ["head", "tail", "grep", "full"],
                    "default": "head",
                    "description": "head 前 N 行 / tail 后 N 行 / grep 关键字命中行 / full 全文",
                },
                "lines": {
                    "type": "integer",
                    "default": 80,
                    "minimum": 1,
                    "maximum": 2000,
                    "description": "head/tail 读取的行数",
                },
                "grep": {
                    "type": "string",
                    "description": "mode=grep 时必填：要搜索的文本（不区分大小写的正则）",
                },
            }, ["handle"]),
            execute=tools.tool_result_read,
            read_only=True,
            requires_permission=False,
            parallel_safe=True,
            activity_description="取回完整工具结果",
            side_effect_scope="none",
        ),
        ToolSpec(
            name="search_news",
            description="搜索互联网网页与新闻（免费多源通道，自动兜底）。",
            input_schema=_schema({
                "query": {"type": "string"},
                "num_results": {"type": "integer", "default": 5},
            }, ["query"]),
            execute=tools.search_news,
            read_only=True,
            requires_permission=False,
            parallel_safe=True,
            activity_description="联网搜索",
            side_effect_scope="network",
        ),
        ToolSpec(
            name="fetch_url",
            description="使用本机 HTTP 客户端获取网页或 JSON。需要实时网页数据时使用，不要用它代替项目代码搜索。",
            input_schema=_schema({
                "url": {"type": "string", "description": "完整的 http 或 https 地址"},
                "timeout_seconds": {
                    "type": "integer",
                    "default": 20,
                    "minimum": 1,
                    "maximum": 60,
                },
            }, ["url"]),
            execute=tools.fetch_url,
            read_only=True,
            requires_permission=False,
            parallel_safe=True,
            activity_description="访问网址",
            side_effect_scope="network",
        ),
        ToolSpec(
            name="get_weather",
            description="查询指定城市的实时天气和短期预报。必须明确传入城市；不要使用 search_news 查询天气。",
            input_schema=_schema({
                "city": {"type": "string", "description": "城市名，例如北京、上海或 Shanghai"},
                "timeout_seconds": {
                    "type": "integer",
                    "default": 20,
                    "minimum": 1,
                    "maximum": 60,
                },
            }, ["city"]),
            execute=tools.get_weather,
            read_only=True,
            requires_permission=False,
            parallel_safe=True,
            activity_description="查询天气",
            side_effect_scope="none",
        ),
        ToolSpec(
            name="glob_files",
            description="按 glob 模式查找文件。",
            input_schema=_schema({
                "pattern": {"type": "string"},
                "dir_path": {"type": "string", "default": "."},
            }, ["pattern"]),
            execute=tools.glob_files,
            read_only=True,
            requires_permission=False,
            parallel_safe=True,
            activity_description="匹配文件",
            side_effect_scope="none",
        ),
        ToolSpec(
            name="automation_list",
            description=(
                "查看星轨自动化任务：列出全部任务的 id/名称/启用状态/触发器摘要/"
                "下次触发时间/目标会话/权限档位/上次运行时间；传入 task_id 时查看单个任务"
                "的完整详情与最近 10 条运行记录（状态/触发方式/起止时间/错误）。"
                "仅 GUI 运行期间可用（CLI/headless 下会提示不可用）。"
            ),
            input_schema=_schema({
                "task_id": {
                    "type": "string",
                    "description": "可选，查看某个星轨自动化任务的详情与最近运行记录",
                },
            }),
            execute=_automation_list_wrapper,
            read_only=True,
            requires_permission=False,
            parallel_safe=True,
            activity_description="查看星轨自动化任务",
            side_effect_scope="none",  # 表未覆盖：只读查询，无持久副作用
        ),
        ToolSpec(
            name="workflow_list",
            description=(
                "查看星瑶工作流（.dwf.ts 文件，含导入的与新建的）：列出全部工作流的"
                "名称/描述/适用场景/参数声明/来源档位；传 name 查看单个工作流的"
                "完整定义（参数表 + 脚本原文）。解析失败的文件会单独列出、"
                "不参与执行。工作流用 workflow_run 执行，用 workflow_save 创建或更新。"
            ),
            input_schema=_schema({
                "name": {"type": "string", "description": "可选，查看某个工作流的完整定义"},
            }),
            execute=_workflow_list_wrapper,
            read_only=True,
            requires_permission=False,
            parallel_safe=True,
            activity_description="查看工作流",
            side_effect_scope="none",  # 表未覆盖：只读查询，无持久副作用
        ),
        ToolSpec(
            name="search_conversations",
            description=(
                "检索历史会话（秘书专用）：按关键词 / 日期区间（YYYY-MM-DD）/ 项目"
                "目录找到用户以前聊过某个话题的会话，返回每个命中的会话名、显示名、"
                "归属目录、更新时间和命中片段。关键词与日期都为空会被拒绝；先检索再"
                "回答，不要凭印象猜会话名。返回 JSON 字符串。"
            ),
            input_schema=_schema({
                "keyword": {"type": "string", "default": "", "description": "要检索的关键词（可选，与日期至少给一个）"},
                "date_from": {"type": "string", "default": "", "description": "起始日期 YYYY-MM-DD（可选，含当天）"},
                "date_to": {"type": "string", "default": "", "description": "结束日期 YYYY-MM-DD（可选，含当天）"},
                "workdir": {"type": "string", "default": "", "description": "按项目目录过滤（可选）"},
                "limit": {"type": "integer", "default": 20, "minimum": 1, "maximum": 50, "description": "最多返回的会话数（上限 50）"},
            }),
            execute=tools.search_conversations,
            read_only=True,
            requires_permission=False,
            parallel_safe=True,
            activity_description="检索历史会话",
            side_effect_scope="none",
        ),
        # 派活台账只读查询（升级设计 2026-11-04 第 3.4 节）：同样仅秘书会话可见，
        # 让秘书能回答「刚才那些任务怎么样」而不必重新检索会话或让用户复述。
        ToolSpec(
            name="list_dispatches",
            description=(
                "查询秘书派出的任务台账（秘书专用）：按状态 / 项目目录 / 目标会话"
                "（会话名或显示名子串）列出最近的派活记录，每条含任务编号、标题、"
                "目标会话、状态、起止时间与结论摘要（截 200 字）。用户问「刚才那个"
                "怎么样」「派出去的任务跑完了吗」时先查这里；需要完整结论或错误用 "
                "get_dispatch_result。返回 JSON 字符串；无命中返回可读文本。"
            ),
            input_schema=_schema({
                "status": {"type": "string", "default": "", "description": "按状态过滤：queued / running / done / failed / cancelled / blocked（可选）"},
                "workdir": {"type": "string", "default": "", "description": "按项目目录过滤（可选，精确匹配）"},
                "target": {"type": "string", "default": "", "description": "按目标会话名或显示名做子串过滤（可选）"},
                "limit": {"type": "integer", "default": 20, "minimum": 1, "maximum": 50, "description": "最多返回的任务数（上限 50）"},
            }),
            execute=tools.list_dispatches,
            read_only=True,
            requires_permission=False,
            parallel_safe=True,
            activity_description="查询派活记录",
            side_effect_scope="none",
        ),
        ToolSpec(
            name="get_dispatch_result",
            description=(
                "查一条派活任务的完整详情（秘书专用）：dispatch_id 取 list_dispatches "
                "返回的编号，返回完整任务正文（prompt）、完整结论摘要（不截断）、"
                "错误信息、依赖任务与批次号等全字段。汇报「那个任务到底干了什么 / "
                "为什么失败」时用它。编号不存在会给可读提示。返回 JSON 字符串。"
            ),
            input_schema=_schema({
                "dispatch_id": {"type": "integer", "description": "任务编号（必填），取自 list_dispatches 返回的 id"},
            }, ["dispatch_id"]),
            execute=tools.get_dispatch_result,
            read_only=True,
            requires_permission=False,
            parallel_safe=True,
            activity_description="查询派活任务详情",
            side_effect_scope="none",
        ),
        # 项目画像只读（升级设计 2026-11-04 第 5.2 节）：scope=none，秘书会话
        # 天然放行；普通会话看不到（名字在 core.secretary 的 SECRETARY_ONLY_TOOLS）。
        ToolSpec(
            name="read_project_profile",
            description=(
                "读某个项目的画像（秘书专用）：跨会话积累的长期记忆，含技术栈 / "
                "架构决策 / 硬约束 / 踩坑记录 / 用户偏好 / 任务流水六章。workdir "
                "为空时取当前会话的项目目录。用户问「这个项目以前定过什么规矩 / "
                "踩过哪些坑」时先读它，不要凭印象猜。没有画像时返回可读文本。"
            ),
            input_schema=_schema({
                "workdir": {"type": "string", "default": "", "description": "项目目录（可选，空 = 当前会话的工作目录）"},
            }),
            execute=tools.read_project_profile,
            read_only=True,
            requires_permission=False,
            parallel_safe=True,
            activity_description="读取项目画像",
            side_effect_scope="none",
        ),
        ToolSpec(
            name="list_projects",
            description=(
                "列出所有已引入/活跃的项目工作区及统计（秘书专用，只读）：返回每个项目"
                "目录、显示名、历史会话数、归档数、最近活跃时间及是否有项目画像，"
                "同时返回通用会话数与秘书会话数。跨项目分析或需要确认项目路径时先调用它。"
            ),
            input_schema=_schema({}),
            execute=tools.list_projects,
            read_only=True,
            requires_permission=False,
            parallel_safe=True,
            activity_description="列出已登记项目",
            side_effect_scope="none",
        ),
        ToolSpec(
            name="list_sessions",
            description=(
                "按项目目录或可选关键词浏览历史会话（秘书专用，只读）：不需要必填关键词，"
                "适合复盘某个项目近期做了什么、总结今天/本周进度或定位具体会话。"
                "返回按更新时间倒序的 session_name、display_name、session_uuid、workdir、"
                "消息数、最近更新时间与记忆摘要预览（JSON 字符串）。"
                "session_uuid 是完整会话 UUID（36 位），可直接回传给用户，也可作为 "
                "read_session 的 target 或 search_sessions 的 session 入参。"
            ),
            input_schema=_schema({
                "workdir": {"type": "string", "default": "", "description": "按项目目录过滤，或填 GLOBAL 查通用会话；留空查全部项目"},
                "keyword": {"type": "string", "default": "", "description": "可选，在会话名/首条提问/记忆摘要中过滤的子串"},
                "include_archived": {"type": "boolean", "default": False, "description": "是否包含已归档会话，默认 False"},
                "include_secretary": {"type": "boolean", "default": False, "description": "是否包含秘书会话，默认 False"},
                "limit": {"type": "integer", "default": 20, "minimum": 1, "maximum": 50, "description": "最多返回的会话数（上限 50）"},
            }),
            execute=tools.list_sessions,
            read_only=True,
            requires_permission=False,
            parallel_safe=True,
            activity_description="浏览项目历史会话",
            side_effect_scope="none",
        ),
        ToolSpec(
            name="read_session",
            description=(
                "读取某个历史会话的完整背景摘要与对话消息（秘书专用，只读分析）："
                "target 传 session_name、显示名，或完整会话 UUID"
                "（36 位，形如 xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx），"
                "自动剔除系统运行后缀并对敏感信息脱敏。"
                "默认从会话末尾倒推读取最新 limit 条消息，支持 offset 分页回看更早对话。"
                "先 list_sessions/search_conversations 定位会话名，再用本工具深度分析。"
            ),
            input_schema=_schema({
                "target": {
                    "type": "string",
                    "description": (
                        "目标会话的 session_name、显示名，或完整会话 UUID"
                        "（36 位，形如 xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx）（必填）"
                    ),
                },
                "limit": {"type": "integer", "default": 30, "minimum": 1, "maximum": 80, "description": "最多读取的消息条数（1..80，默认 30）"},
                "offset": {"type": "integer", "default": 0, "minimum": 0, "description": "分页偏移量（from_end=true 时表示跳过末尾多少条）"},
                "from_end": {"type": "boolean", "default": True, "description": "true=从末尾最新消息倒数读取（默认），false=从头顺读"},
                "include_summary": {"type": "boolean", "default": True, "description": "是否返回该会话的压缩记忆摘要与代次索引"},
                "include_tool_calls": {"type": "boolean", "default": True, "description": "是否保留工具调用名与精简工具输出"},
            }, ["target"]),
            execute=tools.read_session,
            read_only=True,
            requires_permission=False,
            parallel_safe=True,
            activity_description="读取历史会话详情",
            side_effect_scope="none",
        ),
        ToolSpec(
            name="read_session_by_id",
            description=(
                "按会话 UUID 读取另一个会话的背景摘要与对话消息（只读）。"
                "session_uuid 必须是完整 36 位会话 UUID"
                "（形如 xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx），不接受会话名或模糊匹配。"
                "用户在会话列表右键「复制会话 ID」得到该值，把它贴到当前对话即可让本工具读取那个会话。"
                "默认从会话末尾倒推读取最新 limit 条消息，支持 offset 分页回看更早对话。"
                "读取结果已剔除系统运行后缀并对敏感信息脱敏。"
            ),
            input_schema=_schema({
                "session_uuid": {
                    "type": "string",
                    "description": "目标会话的完整 UUID（36 位，形如 xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx）（必填）",
                },
                "limit": {"type": "integer", "default": 30, "minimum": 1, "maximum": 80, "description": "最多读取的消息条数（1..80，默认 30）"},
                "offset": {"type": "integer", "default": 0, "minimum": 0, "description": "分页偏移量（from_end=true 时表示跳过末尾多少条）"},
                "from_end": {"type": "boolean", "default": True, "description": "true=从末尾最新消息倒数读取（默认），false=从头顺读"},
                "include_summary": {"type": "boolean", "default": True, "description": "是否返回该会话的压缩记忆摘要与代次索引"},
                "include_tool_calls": {"type": "boolean", "default": True, "description": "是否保留工具调用名与精简工具输出"},
            }, ["session_uuid"]),
            execute=tools.read_session_by_id,
            read_only=True,
            requires_permission=False,
            parallel_safe=True,
            activity_description="按会话 ID 读取会话",
            side_effect_scope="none",
        ),
        ToolSpec(
            name="lan_peer_list",
            description=(
                "列出已配置的局域网 / 跨机协作节点（其他电脑上的星瑶或兼容 A2A 的 Agent），"
                "支持可选 probe=true 实时探测各节点在线状态与 Agent 能力信息。"
            ),
            input_schema=_schema({
                "probe": {
                    "type": "boolean",
                    "default": False,
                    "description": "是否实时发请求探测每个启用节点的连通性与在线状态",
                },
            }),
            execute=_lan_peer_list_wrapper,
            read_only=True,
            requires_permission=False,
            parallel_safe=True,
            activity_description="查看局域网协作节点",
            side_effect_scope="network",
        ),
        ToolSpec(
            name="lan_peer_poll",
            description=(
                "查询或长轮询等待远程节点任务（由 lan_peer_send 发起）的最新进度与结果。"
                "当之前派发给另一台电脑的任务仍在执行中时，可调用本工具查看结果。"
            ),
            input_schema=_schema({
                "task_id": {
                    "type": "string",
                    "description": "lan_peer_send 返回的 task_id（本地或远端任务编号）",
                },
                "wait_seconds": {
                    "type": "integer",
                    "default": 25,
                    "minimum": 0,
                    "maximum": 60,
                    "description": "最多等待结果的秒数（0~60，默认 25）",
                },
            }, ["task_id"]),
            execute=_lan_peer_poll_wrapper,
            read_only=True,
            requires_permission=False,
            parallel_safe=True,
            activity_description="查询远程节点任务进度",
            side_effect_scope="network",
        ),
        ToolSpec(
            name="lan_peer_inspect",
            description=(
                "通过 HTTP 直接查询远程星瑶节点的工作目录（workspaces）、历史对话（sessions）、"
                "模型厂商（providers）、可用模型（models）或运行状态（status），无需对端运行 LLM 回合。"
            ),
            input_schema=_schema({
                "peer": {
                    "type": "string",
                    "description": "目标节点 ID 或名称（如 笔记本）",
                },
                "target": {
                    "type": "string",
                    "enum": ["status", "workspaces", "sessions", "providers", "models"],
                    "default": "status",
                    "description": "查询对象：status / workspaces / sessions / providers / models",
                },
                "workdir": {
                    "type": "string",
                    "default": "",
                    "description": "当 target=sessions 时可选按工作目录过滤",
                },
                "provider": {
                    "type": "string",
                    "default": "",
                    "description": "当 target=models 时可选按厂商 ID 或名称过滤",
                },
                "session_name": {
                    "type": "string",
                    "default": "",
                    "description": "当 target=models 时可选指定查看哪个对话当前激活的模型",
                },
            }, ["peer"]),
            execute=_lan_peer_inspect_wrapper,
            read_only=True,
            requires_permission=False,
            parallel_safe=True,
            activity_description="查询远程节点目录/对话/模型",
            side_effect_scope="network",
        ),
    ]

    mutating_specs = [
        ToolSpec(
            name="remember_decision",
            description=(
                "把一条项目级结论记进项目画像（秘书专用）：section 只能是 技术栈 / "
                "架构决策 / 硬约束 / 踩坑记录 / 用户偏好，workdir 为空时取当前会话的"
                "项目目录。技术栈 / 架构决策 / 硬约束三节会在下次向该项目派活时自动"
                "带入任务正文，用户不用重复交代。只写记忆目录，不碰项目文件。"
            ),
            input_schema=_schema({
                "workdir": {"type": "string", "default": "", "description": "项目目录（可选，空 = 当前会话的工作目录）"},
                "section": {
                    "type": "string",
                    "enum": ["技术栈", "架构决策", "硬约束", "踩坑记录", "用户偏好"],
                    "description": "写到哪一节（必填，取值见枚举）",
                },
                "content": {"type": "string", "description": "要记住的内容（必填，1200 字以内，越短越有效）"},
            }, ["section", "content"]),
            execute=tools.remember_decision,
            requires_permission=False,
            activity_description="记录项目决策",
            side_effect_scope="system",
        ),
        ToolSpec(
            name="ask_user",
            description="向用户提出一个需要选择的澄清问题。必须提供 1 到 3 个选项；有计划时只能绑定独立的用户输入准备项。",
            input_schema=_schema({
                "question": {"type": "string"},
                "options": {
                    "type": "array",
                    "items": {"type": "string"},
                    "minItems": 1,
                    "maxItems": 3,
                },
                "plan_item_id": {"type": "string", "default": "", "description": "只能填写独立的用户输入准备项 ID；不得填写真正执行查询或修改的计划项 ID"},
            }, ["question", "options"]),
            execute=ask_user,
            requires_permission=False,
            activity_description="等待用户回答",
            side_effect_scope="none",
        ),
        ToolSpec(
            name="plan_write",
            description="创建或替换当前任务计划；新项目必须是 pending。用户输入准备项使用 kind=input_preparation，其他项使用 kind=execution；运行状态由调度器真实回写。",
            input_schema=_schema({
                "items": {"type": "array", "items": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "string"},
                        "subject": {"type": "string"},
                        "status": {"type": "string"},
                        "depends_on": {"type": "array", "items": {"type": "string"}, "default": []},
                        "owner": {"type": "string", "default": ""},
                        "files": {"type": "array", "items": {"type": "string"}, "default": []},
                        "verification": {"type": "string", "default": "", "description": "verification_type=command 时必须填纯英文/命令字符的可执行 shell 命令（不能包含中文描述），且命令退出码 0 才算通过；result 时填自然语言验收说明"},
                        "verification_type": {"type": "string", "enum": ["result", "command"], "default": "result", "description": "信息查询/文件生成类用 result；只有真实可执行 shell 命令验证才用 command"},
                        "stage": {"type": "string", "enum": ["plan", "build", "review"], "default": "build"},
                        "kind": {"type": "string", "enum": ["execution", "input_preparation"], "default": "execution"},
                    },
                    "required": ["id", "subject", "status"],
                }},
            }, ["items"]),
            execute=plan_write,
            activity_description="更新任务计划",
            side_effect_scope="workspace",
        ),
        ToolSpec(
            name="plan_update",
            description="更新当前计划项的元数据；不要伪造运行状态，completed/failed 由真实执行器回写。",
            input_schema=_schema({
                "item_id": {"type": "string"},
                "status": {"type": "string"},
                "subject": {"type": "string"},
                "depends_on": {"type": "array", "items": {"type": "string"}},
                "owner": {"type": "string"},
                "files": {"type": "array", "items": {"type": "string"}},
                "verification": {"type": "string"},
                "verification_type": {"type": "string", "enum": ["result", "command"]},
                "stage": {"type": "string", "enum": ["plan", "build", "review"]},
                "kind": {"type": "string", "enum": ["execution", "input_preparation"]},
            }, ["item_id"]),
            execute=plan_update,
            activity_description="更新计划项",
            side_effect_scope="workspace",
        ),
        ToolSpec(
            name="plan_read",
            description="读取当前计划状态，查看每个计划项的 id/subject/status/depends_on。用于在 plan_write/plan_update/run_subagent 之前检查计划状态。可选传 item_id 查看单条详情。",
            input_schema=_schema({
                "item_id": {"type": "string", "description": "可选，查看特定计划项的详情"},
            }, []),
            execute=plan_read,
            read_only=True,
            activity_description="查看计划状态",
            side_effect_scope="none",
        ),
        ToolSpec(
            name="plan_retry",
            description="将 failed/blocked/cancelled 状态的计划项重置为 pending，以便重新通过 run_subagent 执行。已失败至少两次且保留错误时，必须显式传 force=true 以确认强制重试。",
            input_schema=_schema({
                "item_id": {"type": "string", "description": "要重置的计划项 id"},
                "force": {"type": "boolean", "description": "失败至少两次且仍有错误时，确认已分析根因并强制重试"},
            }, ["item_id"]),
            execute=plan_retry,
            activity_description="重试计划项",
            side_effect_scope="workspace",
        ),
        ToolSpec(
            name="plan_resume_takeover",
            description=(
                "恢复一个曾经因子 Agent 超时而移交主 Agent、随后验证失败/阻塞/取消的计划项。"
                "恢复属于原尝试的延续，不增加 attempts，也绝不会重新创建子 Agent。"
                "恢复后由当前主 Agent 直接继续，完成时调用 plan_finish。"
            ),
            input_schema=_schema({
                "item_id": {"type": "string", "description": "要恢复的超时接管计划项 id"},
            }, ["item_id"]),
            execute=plan_resume_takeover,
            activity_description="恢复主 Agent 接管",
            side_effect_scope="workspace",
        ),
        ToolSpec(
            name="plan_finish",
            description=(
                "完成主 Agent 正在接管的计划项（子代理超时接管收尾专用）。"
                "接管项的直接工具工作全部完成后必须调用本工具显式收尾："
                "verification_type=command 的计划项会真实执行 verification 命令验证，"
                "通过则标记 completed 并自动提升下一个排队接管项；"
                "验证失败则标记 failed，不重新委派子代理。"
                "只有当前回合 active 接管中的计划项允许收尾。"
            ),
            input_schema=_schema({
                "item_id": {"type": "string", "description": "要完成的接管计划项 id"},
                "result": {"type": "string", "description": "工作成果摘要/完成说明"},
            }, ["item_id", "result"]),
            execute=plan_finish,
            activity_description="完成接管计划项",
            side_effect_scope="system",
        ),
        ToolSpec(
            name="write_file",
            description="创建新文件或完整重写小文件。默认仅限当前工作目录内（用户可通过 /sandbox on 开放）。重要限制：如果目标文件已存在且超过 500 行 / 50KB，write_file 会拒绝覆盖；修改已有大文件必须使用 edit_file 进行局部片段修改。",
            input_schema=_schema({
                "file_path": {"type": "string", "description": "当前工作目录内的文件路径"},
                "content": {"type": "string"},
            }, ["file_path", "content"]),
            execute=tools.write_file,
            mutates_files=True,
            activity_description="写入文件",
            side_effect_scope="workspace",
        ),
        ToolSpec(
            name="edit_file",
            description=(
                "局部修改已有文件（首选工具）。默认仅限当前工作目录内（用户可通过 /sandbox on 开放）。\n"
                "⚠ 参数硬约束（二选一，必须完整提供，缺一即报错）：\n"
                "  路径A 字符串匹配：必传 target_content + replacement_content（target_content 为空或缺失会直接失败）\n"
                "  路径B 行号路径：必传 start_line + end_line + replacement_content（只传一个行号会失败）\n"
                "两条路径互斥：传了 start_line/end_line 就跳过 target_content 匹配。\n"
                "路径A 适合小文件/唯一代码段，target_content 应包含唯一上下文（≤1500 字符），多次出现需补上下文或 replace_all=True。\n"
                "路径B 适合大文件/重复代码段，建议先 read_file(with_line_numbers=True) 获取行号。\n"
                "⚠ 编辑前必须先读取该文件：路径A 的 target_content 必须与文件实际内容一致，"
                "路径B 的行号必须来自真实文件——不要凭记忆或旧快照改文件。\n"
                "若文件在本次编辑的「读取→写入」窗口内被外部修改，写入会中止并提示重新读取（防并发覆盖）。\n"
                "严禁用 write_file 覆盖已有大文件来替代 edit_file。"
            ),
            input_schema=_schema({
                "file_path": {"type": "string", "description": "当前工作目录内的文件路径"},
                "target_content": {"type": "string", "description": "路径A 必传：要被替换的旧代码段（须与文件实际内容完全一致，含缩进/空白）。路径B 下可省略"},
                "replacement_content": {"type": "string", "description": "两条路径都必传：要换上的新代码段"},
                "replace_all": {"type": "boolean", "default": False, "description": "路径A 下是否替换全部出现位置；路径B 下忽略"},
                "start_line": {"type": "integer", "description": "路径B 必传：1-based 起始行号（inclusive）。必须与 end_line 同时提供"},
                "end_line": {"type": "integer", "description": "路径B 必传：1-based 结束行号（inclusive）。必须与 start_line 同时提供。超出文件总行数时自动收敛不报错"},
            }, ["file_path", "replacement_content"],
            allOf=[{
                "anyOf": [
                    {"type": "object", "required": ["target_content"]},
                    {"type": "object", "required": ["start_line", "end_line"]},
                ],
            }]),
            execute=tools.edit_file,
            mutates_files=True,
            activity_description="修改文件",
            side_effect_scope="workspace",
        ),
        ToolSpec(
            name="multi_edit",
            description=(
                "对同一文件执行原子性的批量局部修改（一次提交多处变更，显著减少多轮 edit_file 往返）。\n"
                "单次加锁、单次写盘与单个撤销记录；任意一条失败则整批中止不写盘。\n"
                "每项需提供 replacement_content，并传 target_content（唯一上下文 ≤1500 字符）或成对 start_line/end_line。"
            ),
            input_schema=_schema({
                "file_path": {"type": "string", "description": "当前工作目录内的文件路径"},
                "edits": {
                    "type": "array",
                    "minItems": 1,
                    "description": "按顺序原子执行的编辑项列表",
                    "items": {
                        "type": "object",
                        "properties": {
                            "target_content": {"type": "string", "description": "字符串模式必传：旧代码段（≤1500 字符，含唯一上下文）"},
                            "replacement_content": {"type": "string", "description": "必传：替换后的新代码段"},
                            "replace_all": {"type": "boolean", "default": False, "description": "字符串模式下是否全量替换"},
                            "start_line": {"type": "integer", "description": "行号模式起始行（1-based，须与 end_line 成对）"},
                            "end_line": {"type": "integer", "description": "行号模式结束行（1-based，inclusive）"},
                        },
                        "required": ["replacement_content"],
                    },
                },
            }, ["file_path", "edits"]),
            execute=tools.multi_edit,
            mutates_files=True,
            activity_description="批量修改文件",
            side_effect_scope="workspace",
        ),
        ToolSpec(
            name="fetch_image",
            description="下载网页中的图片到本地并返回本地路径。仅当 fetch_url / search_news 结果中含与主题直接相关的图片、需要图文并茂展示时使用；广告/图标/头像等无关图片不要下载。成功后按界面形态展示：GUI 会话用 Markdown 图片语法 ![](本地路径) 内嵌（远程 URL 前端不渲染，必须下载成本地路径）；CLI 终端直接给出本地路径。图片落到 AI 生成内容目录（设置页可配置，默认 ~/.ycode/tmp）。仅支持 http/https，仅 png/jpg/jpeg/gif/webp，上限 10MB。",
            input_schema=_schema({
                "url": {"type": "string", "description": "完整的 http 或 https 图片地址"},
                "timeout_seconds": {
                    "type": "integer",
                    "default": 20,
                    "minimum": 1,
                    "maximum": 60,
                },
            }, ["url"]),
            execute=tools.fetch_image,
            read_only=False,
            mutates_files=True,
            requires_permission=False,
            cancellable=True,
            activity_description="下载图片",
            side_effect_scope="network",
        ),
        ToolSpec(
            name="undo_turn",
            description=(
                "撤销某一次回合的全部受控文件修改（用户明确要求“撤销/回滚这轮文件改动”时使用）。"
                "撤销前会先预检每个文件的实际状态：任一文件在回合结束后被修改过，整轮拒绝、零文件写入。"
                "聊天历史保留，模型会通过上下文得知该回合的文件结果已失效。"
                "终端命令等其他副作用不在撤销范围内。"
            ),
            input_schema=_schema({
                "turn_id": {
                    "type": "string",
                    "description": (
                        "要撤销的回合 ID（可使用 8 位短 ID）。省略时撤销最近一个可撤销回合。"
                        "不接受文件路径或其他参数。"
                    ),
                },
            }),
            execute=tools.undo_turn,
            activity_description="撤销回合文件修改",
            side_effect_scope="workspace",
        ),
        ToolSpec(
            name="execute_command",
            description=(
                "执行本地命令。前台执行默认 30 秒超时，可用 timeout_seconds 调整（上限 600 秒）。"
                "PowerShell 注意事项：\n"
                "1) $env:XXX 这类变量在单引号字符串内不会扩展，应使用双引号包裹"
                "（例如 -OutFile \"$env:TEMP\\pkg.zip\"）\n"
                "2) 命令串联必须用 ;（分号）或换行，禁止用 & 作为分隔符。"
                "PowerShell 中 & 是调用运算符（用于执行字符串命令），非 Bash 风格的命令串联符。"
                "错误示例：cd path & javac Foo.java（会抛 ParserError，退出码 2）"
                "正确示例：cd path; javac Foo.java; java Foo\n"
                "3) 条件串联用 if ($LASTEXITCODE -eq 0) { next }，PowerShell 7+ 才支持 && 运算符\n"
                "单次执行输出总量上限 1MB（stdout+stderr）：超限会终止进程树并返回截断结果；"
                "可能长时间刷屏的命令请自行收敛输出（重定向到文件、加 head 或限制范围）。\n"
                "后台模式（run_in_background=true）禁止在命令末尾接 "
                "| Select-Object -Last、| tail、| head 等缓冲/截断管道："
                "输出会实时写入任务日志，用户在界面「后台任务」面板实时查看执行过程，"
                "完成后系统自动取日志尾部汇总，无需自行截尾；"
                "这类管道（尤其 Select-Object -Last）必须收齐全部输入才开始输出，"
                "接上去整个运行期日志都只有启动标记一行，用户全程看不到执行进度。"
            ),
            input_schema=_schema({
                "command": {"type": "string"},
                "run_in_background": {"type": "boolean", "default": False},
                "timeout_seconds": {
                    "type": "integer",
                    "default": 30,
                    "minimum": 1,
                    "maximum": 600,
                },
                "shell_id": {
                    "type": "string",
                    "enum": ["auto", "cmd", "powershell", "pwsh", "bash", "zsh", "sh"],
                    "description": "可选的单次解释器覆盖；仅在需要根据报错调整时显式传入，且目标必须已安装。",
                },
            }, ["command"]),
            execute=tools.execute_command,
            activity_description="执行命令",
            side_effect_scope="system",
        ),
        ToolSpec(
            name="manage_task",
            description=(
                "查看、等待或终止后台任务，同时管理两类任务：shell 后台命令与子代理任务"
                "（task_id 形如 subagent-xxxxxxxx）。list/status/wait 为只读操作不弹确认；"
                "仅 kill 操作会请求用户确认。"
                "shell 任务用 wait 条件等待：传入上次快照的 revision（缺省视为 0，即首次等待），"
                "任务状态或输出变化时立即返回。"
                "子代理任务用 wait 等待其进入终态（忽略 after_revision），"
                "终态返回含 result 摘要，可在回合内直接收割后台子代理结果；"
                "子代理结果也会在回合结束后的下一回合自动汇总注入，无需为收结果而拖延回合。"
            ),
            input_schema=_schema({
                "action": {"type": "string", "enum": ["list", "status", "wait", "kill"]},
                "task_id": {
                    "type": "string",
                    "description": "目标任务 ID：shell 任务为 8 位十六进制，子代理任务形如 subagent-xxxxxxxx。",
                },
                "after_revision": {
                    "type": "integer",
                    "minimum": 0,
                    "description": "仅 shell 任务生效，缺省视为 0（首次等待）；子代理任务忽略此参数。",
                },
                "timeout_seconds": {"type": "integer", "minimum": 1, "maximum": 60, "default": 30},
            }, ["action"]),
            execute=tools.manage_task,
            requires_permission=False,
            activity_description="管理后台任务",
            side_effect_scope="none",
        ),
        ToolSpec(
            name="run_subagent",
            description=(
                "启动辅助 Agent；默认前台等待结果，仅独立任务使用后台模式。"
                "后台模式（run_in_background=true）立即返回 task_id，结果有两条回流路径："
                "回合结束后的下一回合自动注入「📦 后台子代理任务结果汇总」；"
                "回合内可用 manage_task(status/wait, task_id=\"subagent-…\") 主动查询进度或等待终态，"
                "不要拖延回合空等。"
                "子代理状态非 completed（failed/timed_out/cancelled）一律视为失败："
                "读完失败原因与失败工具列表后由主 Agent 用自己的工具兜底完成，"
                "同一子任务最多重试 1 次且必须改变任务描述（换工具/换方法），禁止原样重试。"
            ),
            input_schema=_schema({
                "task_description": {"type": "string"},
                "subagent_type": {
                    "type": "string",
                    "default": "general",
                    "description": (
                        "子 Agent 类型。内置：explore（只读探索代码，无命令）/ "
                        "operate（本机命令、技能脚本、内网取证，不改代码）/ "
                        "browser（独立浏览器操控与网页交互/信息提取，复用当前会话模型）/ "
                        "implement（修改代码）/ test（运行测试）/ review（只读审查）/ "
                        "general（综合，工具面最全，含 MCP）。"
                        "需要本机命令、技能脚本或内网数据时用 operate，不要用 explore。"
                        "带 plan_item_id 时：未传或传 general 会按 stage 代选 "
                        "（plan→operate、build→implement、review→review）；"
                        "确实需要 general 的全部工具（含 MCP）时传 force_general=true。"
                        "也可传 ~/.ycode/agents/*.md 中定义的自定义子 agent name；"
                        "自定义子 agent 加载失败时自动回退为 general。"
                    ),
                },
                "plan_item_id": {
                    "type": "string",
                    "default": "",
                    "description": "与当前计划项关联的 ID；有计划时必须填写。",
                },
                "force_general": {
                    "type": "boolean",
                    "default": False,
                    "description": (
                        "仅带 plan_item_id 时有意义：为 true 时跳过按 stage 代选，"
                        "强制用 general（需要 MCP 等全量工具时用）。"
                    ),
                },
                "run_in_background": {"type": "boolean", "default": False},
            }, ["task_description"]),
            execute=tools.run_subagent,
            requires_permission=False,
            parallel_safe=True,
            activity_description="启动子 Agent",
            side_effect_scope="system",  # 表未覆盖：子代理可执行任意工具，副作用范围不可预知（保守归 system）
        ),
        ToolSpec(
            name="mcp_add_server",
            description=(
                "新增一个 MCP server 配置并立即重连生效。用于让 AI 帮用户配置 MCP（如 Firecrawl、wigolo 等）。"
                "本地 stdio 服务填 command+args（可带 env）；远程 streamable-HTTP 服务填 url（可带 headers），"
                "两者二选一。会写入 ~/.ycode/mcp.json 并触发重连（env/headers 值加密落盘）。"
                "若已存在同名 server 会失败，需先调用 mcp_remove_server。"
            ),
            input_schema=_schema({
                "name": {"type": "string", "description": "server 名称（用作工具名前缀，如 'firecrawl'）"},
                "command": {"type": "string", "description": "本地服务启动命令，通常为 'npx'；远程 HTTP 服务不需要"},
                "args": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "命令参数数组，如 ['-y', 'firecrawl-mcp']；远程 HTTP 服务不需要",
                },
                "env": {
                    "type": "object",
                    "description": "环境变量字典（可选），如 {\"FIRECRAWL_API_KEY\": \"fc-xxx\"}",
                },
                "url": {
                    "type": "string",
                    "description": "远程 streamable-HTTP MCP 地址（与 command 二选一），如 https://mcp.exa.ai/mcp?tools=web_search_exa",
                },
                "headers": {
                    "type": "object",
                    "description": "远程 MCP 的 HTTP 请求头（可选），如 {\"Authorization\": \"Bearer sk-xxx\"}，写盘前加密",
                },
                "enabled": {"type": "boolean", "default": True},
            }, ["name"]),
            execute=lambda name, command=None, args=None, env=None, enabled=True, url=None, headers=None: _mcp_add_server_wrapper(name, command, args, env, enabled, url, headers),
            requires_permission=True,
            parallel_safe=False,
            activity_description="新增 MCP server",
            side_effect_scope="system",
        ),
        ToolSpec(
            name="mcp_remove_server",
            description=(
                "删除一个 MCP server 配置并立即重连生效。"
                "会从 ~/.ycode/mcp.json 移除该 server 并关闭其子进程。"
            ),
            input_schema=_schema({
                "name": {"type": "string", "description": "要删除的 server 名称"},
            }, ["name"]),
            execute=lambda name: _mcp_remove_server_wrapper(name),
            requires_permission=True,
            parallel_safe=False,
            activity_description="删除 MCP server",
            side_effect_scope="system",
        ),
        ToolSpec(
            name="mcp_set_enabled",
            description=(
                "启用或禁用某个 MCP server（写回 mcp.json + 重连）。"
                "禁用时配置保留，随时可重新启用。"
            ),
            input_schema=_schema({
                "name": {"type": "string", "description": "server 名称"},
                "enabled": {"type": "boolean", "description": "true=启用, false=禁用"},
            }, ["name", "enabled"]),
            execute=lambda name, enabled: _mcp_set_enabled_wrapper(name, enabled),
            requires_permission=True,
            parallel_safe=False,
            activity_description="切换 MCP server 开关",
            side_effect_scope="system",
        ),
        ToolSpec(
            name="mcp_list_servers",
            description=(
                "列出所有已配置的 MCP server（含 enabled/transport/command/args/env/url/headers/connected 字段）。"
                "env/headers 中的 API Key 与 url 查询串密钥会做掩码处理，避免敏感信息泄露。"
                "用于 AI 在配置前查看现状。"
            ),
            input_schema=_schema({}),
            execute=lambda **kwargs: _mcp_list_servers_wrapper(),
            read_only=True,
            requires_permission=False,
            parallel_safe=True,
            activity_description="查看 MCP 服务列表",
            side_effect_scope="none",  # 表未覆盖：只读查询
        ),
        ToolSpec(
            name="browser_set_viewport",
            description=(
                "设置当前项目的浏览器分辨率（逻辑视口宽×高，单位像素），按项目持久化。"
                "星瑶做浏览器操作时页面按该分辨率渲染：GUI 内置浏览器以适应窗口缩放呈现，"
                "外部浏览器作为窗口视口。适配移动端页面用 375×667，桌面页面用 1440×900。"
                "当前会话未关联项目时无法设置。"
            ),
            input_schema=_schema({
                "width": {"type": "integer", "description": "视口宽度（像素），120-8192"},
                "height": {"type": "integer", "description": "视口高度（像素），120-8192"},
            }, ["width", "height"]),
            execute=lambda width, height: _browser_set_viewport_wrapper(width, height),
            requires_permission=True,
            parallel_safe=False,
            activity_description="设置项目浏览器分辨率",
            side_effect_scope="workspace",
        ),
        ToolSpec(
            name="workflow_run",
            description=(
                "按名称执行一个星瑶工作流（.dwf.ts）：校验 args 后返回转译执行"
                "指令，随后你在本回合按指令完成各阶段——phase 建计划项、agent 派"
                "子代理、world.run 走 execute_command 正常审批、report 逐条汇报"
                "产物。args 必须匹配工作流声明的参数：未声明的参数会被拒绝，"
                "全部错误一次性列出。先用 workflow_list 查看可用工作流与参数表。"
            ),
            input_schema=_schema({
                "name": {"type": "string", "description": "要执行的工作流名"},
                "args": {
                    "type": "object",
                    "description": "工作流参数（参数名 → 值）；按声明的类型提供，可选参数可省略",
                },
            }, ["name"]),
            execute=_workflow_run_wrapper,
            requires_permission=True,
            parallel_safe=False,
            activity_description="执行工作流",
            side_effect_scope="workspace",
        ),
        ToolSpec(
            name="workflow_save",
            description=(
                "创建或更新一个星瑶工作流（.dwf.ts 文件），并把编排任务落成可复用"
                "的资产：用户在对话里描述「以后都按这个流程做」时用本工具保存，"
                "之后说「运行工作流 名」即可触发（workflow_run）。\n"
                "字段：name（字母/数字/点/横线/下划线，1-64 字符）、description、"
                "script（编排脚本正文，见下）；可选 when_to_use（何时使用）与 args"
                "（参数声明：每个参数是 {type: string|number|boolean|json, "
                "description, required, default}）。\n"
                "scope：project（默认，存 <项目>/.ycode/workflows，随仓库共享）或 "
                "user（全局 ~/.ycode/workflows）。同名已存在时默认报错；用户明确"
                "同意覆盖时才传 overwrite=true。\n"
                "script 是编排脚本：phase(\"阶段名\") 划分阶段（必填）、"
                "agent(名字).ask<类型>(指令) 派子代理（interface+注释是子代理输出"
                "契约）、world.run(命令, 参数) 执行命令、report(条目) 汇报产物、"
                "log(消息) 打进度、files/git 只读查询。保存成功后自动生成同名技能。"
            ),
            input_schema=_schema({
                "name": {"type": "string", "description": "工作流名（即文件名，字母/数字/点/横线/下划线）"},
                "description": {"type": "string", "description": "一句话描述这个工作流做什么"},
                "script": {"type": "string", "description": "编排脚本正文（TypeScript 子集，phase/agent/world.run/report）"},
                "when_to_use": {"type": "string", "description": "可选：何时该用这个工作流"},
                "args": {
                    "type": "object",
                    "description": "可选：参数声明 {参数名: {type, description, required, default}}",
                },
                "scope": {
                    "type": "string",
                    "enum": ["project", "user"],
                    "default": "project",
                    "description": "保存档位：project=当前项目（默认）/ user=全局",
                },
                "overwrite": {
                    "type": "boolean",
                    "default": False,
                    "description": "同名已存在时是否覆盖；必须先征得用户同意",
                },
                "plan": {
                    "type": "object",
                    "description": (
                        "可选但强烈建议：运行计划（确定性解释执行的步骤图），保存后"
                        "执行时逐步发事件、实时可见。结构：{steps: [{op: "
                        "phase|agent|command|report|log|parallel|loop|fallback, ...}]}。"
                        "要点：agent={op:'agent', name, instructions(可含 {变量} 引用), "
                        "subagent_type?, timeout_seconds?(30..3600), bind?}；"
                        "command={op:'command', argv:[字面量], timeout_seconds?(1..600), "
                        "bind?}（绑定 {bind.output}）；report/log 的 value/message 支持 "
                        "{变量}；loop={max:1..20, while?:条件, steps}；"
                        "parallel={steps:[单步骤分支]}（≤8）；fallback={steps, fallback}。"
                        "while 条件只允许比较/and/or/not。不提供 plan 时执行走转译模式。"
                    ),
                },
            }, ["name", "description", "script"]),
            execute=_workflow_save_wrapper,
            requires_permission=True,
            parallel_safe=False,
            activity_description="保存工作流",
            side_effect_scope="workspace",
        ),
        ToolSpec(
            name="workflow_finish",
            description=(
                "工作流执行收尾（台账回写）：一次 workflow_run 执行的全部阶段结束"
                "后必须调用一次——run_id 见执行指令里的「运行信息」块。ok=是否顺利"
                "完成（失败传 false），summary=一句话结论或失败原因。未知 run_id 或"
                "重复调用会被静默接受，不会报错，不要因此重试。"
            ),
            input_schema=_schema({
                "run_id": {"type": "string", "description": "执行指令运行信息块里的 run_id"},
                "ok": {"type": "boolean", "default": True, "description": "是否顺利完成"},
                "summary": {"type": "string", "default": "", "description": "一句话结论或失败原因"},
            }, ["run_id"]),
            execute=_workflow_finish_wrapper,
            requires_permission=False,
            parallel_safe=False,
            activity_description="工作流收尾",
            side_effect_scope="none",
        ),
        ToolSpec(
            name="automation_create",
            description=(
                "创建一个星轨自动化任务（定时在某个会话里自动执行一段提示词）。"
                "用户说「每天/每周/每隔多久执行某任务」时用本工具创建。\n"
                "触发器参数形态（trigger_type）：\n"
                "1) interval=每隔固定分钟数：必须传 interval_minutes（整数分钟，1..10080，即最多 7 天）；\n"
                "2) daily=每天定点：必须传 time（零填充 24 小时制 HH:MM，例如 09:05、20:00）；\n"
                "3) weekly=每周若干天定点：必须传 time 与 weekdays（整数数组，1=周一、2=周二、"
                "3=周三、4=周四、5=周五、6=周六、7=周日，例如 [1,5] 表示周一和周五）；\n"
                "4) startup=应用启动时执行一次：不需要任何触发器参数；\n"
                "5) once=只触发一次：必须传 delay_minutes（距现在多少分钟后，整数分钟 "
                "1..10080）。用户说「X 分钟后/小时后」「明早 9 点跑一次」这类一次性诉求全用 "
                "once + delay_minutes——你并不知道当前确切时间，绝不能自行换算成绝对时刻；"
                "换算被拒绝时错误信息会带上当前时刻，据此重算 delay_minutes 再试一次。\n"
                "permission_mode：无人值守权限档位，只能是 confirm（默认，需要确认）或 "
                "accept_edits（自动接受文件编辑）；plan/full 等更高档位不允许在对话里设置，"
                "需要时请让用户在 GUI 星轨自动化面板里手动设置。\n"
                "target_session 省略时默认使用当前对话所属会话。\n"
                "max_runs：有限次任务——传 N（整数 ≥1）表示共执行 N 次后任务自动完成，"
                "手动立即执行不计入次数；省略 = 不限次（按触发器一直重复）。"
            ),
            input_schema=_schema({
                "name": {"type": "string", "description": "任务名称（不超过 50 字）"},
                "prompt": {"type": "string", "description": "触发的每个回合要执行的提示词"},
                "trigger_type": {
                    "type": "string",
                    "enum": ["interval", "daily", "weekly", "startup", "once"],
                    "description": "触发器类型：interval/daily/weekly/startup/once",
                },
                "interval_minutes": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 10080,
                    "description": "interval 触发器：间隔分钟数（1..10080）",
                },
                "delay_minutes": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 10080,
                    "description": (
                        "once 触发器：距现在多少分钟后触发一次（1..10080）；"
                        "相对时间一律用它，不要自行换算绝对时刻"
                    ),
                },
                "time": {
                    "type": "string",
                    "description": "daily/weekly 触发器：零填充 24 小时制 HH:MM，如 09:05、20:00",
                },
                "weekdays": {
                    "type": "array",
                    "items": {"type": "integer", "minimum": 1, "maximum": 7},
                    "description": "weekly 触发器：星期数组，1=周一 … 7=周日，如 [1,5] 表示周一、周五",
                },
                "target_session": {
                    "type": "string",
                    "description": "任务运行的目标会话名；省略时默认当前会话",
                },
                "permission_mode": {
                    "type": "string",
                    "enum": ["confirm", "accept_edits"],
                    "default": "confirm",
                    "description": "无人值守权限档位，仅支持 confirm / accept_edits",
                },
                "missed_run_policy": {
                    "type": "string",
                    "enum": ["skip", "run_once"],
                    "default": "skip",
                    "description": "应用未运行而错过触发时的策略：skip=跳过（默认）/ run_once=补跑一次",
                },
                "notify_on_success": {
                    "type": "boolean",
                    "default": False,
                    "description": "任务成功完成后是否通知用户，默认 false",
                },
                "workdir": {
                    "type": "string",
                    "description": "可选，任务运行的工作目录；留空则跟随目标会话",
                },
                "model_id": {
                    "type": "string",
                    "description": "可选，指定模型 id；留空跟随会话绑定/全局默认",
                },
                "max_runs": {
                    "type": "integer",
                    "minimum": 1,
                    "description": (
                        "可选，最多执行多少次：共执行 N 次后任务自动完成，"
                        "手动立即执行不计入；省略 = 不限次"
                    ),
                },
            }, ["name", "prompt", "trigger_type"]),
            execute=_automation_create_wrapper,
            requires_permission=True,
            parallel_safe=False,
            activity_description="创建星轨自动化任务",
            side_effect_scope="workspace",
        ),
        ToolSpec(
            name="automation_update",
            description=(
                "修改一个已存在的星轨自动化任务：只传需要改的字段，其余字段保持原值。"
                "可改 name/prompt/触发器（trigger_type 及 interval_minutes/time/weekdays）、"
                "target_session/permission_mode/missed_run_policy/notify_on_success/workdir/model_id，"
                "并可用 enabled=true/false 启用或停用任务。\n"
                "触发器参数形态同 automation_create：interval 需 interval_minutes（1..10080）；"
                "daily 需 time（零填充 HH:MM）；weekly 需 time 与 weekdays（1=周一 … 7=周日）；"
                "startup 无参数。只传 time/weekdays 时会沿用任务原有的触发器类型。\n"
                "permission_mode：无人值守权限档位只能是 confirm 或 accept_edits，"
                "plan/full 等更高档位请在 GUI 星轨自动化面板里手动设置。"
            ),
            input_schema=_schema({
                "task_id": {"type": "string", "description": "要修改的任务 id"},
                "name": {"type": "string", "description": "新的任务名称"},
                "prompt": {"type": "string", "description": "新的提示词"},
                "trigger_type": {
                    "type": "string",
                    "enum": ["interval", "daily", "weekly", "startup"],
                    "description": "新的触发器类型",
                },
                "interval_minutes": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 10080,
                    "description": "interval 触发器：间隔分钟数（1..10080）",
                },
                "time": {
                    "type": "string",
                    "description": "daily/weekly 触发器：零填充 24 小时制 HH:MM",
                },
                "weekdays": {
                    "type": "array",
                    "items": {"type": "integer", "minimum": 1, "maximum": 7},
                    "description": "weekly 触发器：星期数组，1=周一 … 7=周日",
                },
                "target_session": {"type": "string", "description": "新的目标会话名"},
                "permission_mode": {
                    "type": "string",
                    "enum": ["confirm", "accept_edits"],
                    "description": "无人值守权限档位，仅支持 confirm / accept_edits",
                },
                "missed_run_policy": {
                    "type": "string",
                    "enum": ["skip", "run_once"],
                    "description": "错过触发的处理策略",
                },
                "notify_on_success": {
                    "type": "boolean",
                    "description": "成功完成后是否通知用户",
                },
                "workdir": {"type": "string", "description": "新的工作目录；传空字符串表示跟随目标会话"},
                "model_id": {"type": "string", "description": "新的模型 id；传空字符串表示跟随默认"},
                "enabled": {"type": "boolean", "description": "true=启用，false=停用该任务"},
            }, ["task_id"]),
            execute=_automation_update_wrapper,
            requires_permission=True,
            parallel_safe=False,
            activity_description="修改星轨自动化任务",
            side_effect_scope="workspace",
        ),
        ToolSpec(
            name="automation_delete",
            description=(
                "删除一个星轨自动化任务（连同它的运行记录）。"
                "删除前应先用 automation_list 确认 task_id 与任务名称。"
            ),
            input_schema=_schema({
                "task_id": {"type": "string", "description": "要删除的任务 id"},
            }, ["task_id"]),
            execute=_automation_delete_wrapper,
            requires_permission=True,
            parallel_safe=False,
            activity_description="删除星轨自动化任务",
            side_effect_scope="workspace",
        ),
        ToolSpec(
            name="automation_run_now",
            description=(
                "立即手动执行一次某个星轨自动化任务（不影响它原有的定时计划）。"
                "任务上一次运行尚未结束时会被拒绝。"
            ),
            input_schema=_schema({
                "task_id": {"type": "string", "description": "要立即执行的任务 id"},
            }, ["task_id"]),
            execute=_automation_run_now_wrapper,
            requires_permission=True,
            parallel_safe=False,
            activity_description="立即执行星轨自动化任务",
            side_effect_scope="workspace",
        ),
        ToolSpec(
            name="dispatch_task",
            description=(
                "把任务派给指定会话执行（秘书专用）：等价于用户在那个会话亲手发一条"
                "消息——内容以用户消息落库、界面正常显示、触发一轮真实执行，目标会话忙"
                "则排队。target 传会话名/显示名，或留空并给 workdir 以新建会话。调用前"
                "先向用户确认要派给哪个会话以及任务内容；派出去就可能真实改文件。"
                "返回 JSON 字符串（含 target_session / state）。"
            ),
            input_schema=_schema({
                "target": {"type": "string", "default": "", "description": "目标会话名或显示名；留空或填「新会话」表示新建会话"},
                "prompt": {"type": "string", "description": "任务正文（必填），会作为用户消息投递给目标会话"},
                "workdir": {"type": "string", "default": "", "description": "仅新建会话时生效：新会话归属的项目目录"},
                "model_id": {"type": "string", "default": "", "description": "可选，指定目标使用的模型；留空沿用会话默认"},
                "permission_mode": {"type": "string", "default": "", "description": "可选，指定目标会话的权限档位；留空沿用会话自身档位"},
            }, ["prompt"]),
            execute=tools.dispatch_task,
            requires_permission=False,
            parallel_safe=False,
            activity_description="派发任务给会话",
            side_effect_scope="system",
        ),
        ToolSpec(
            name="dispatch_batch",
            description=(
                "一次派出多条任务并声明批次内依赖（秘书专用，升级设计 2026-11-04 第 6.1 节）："
                "tasks 每项含 title / prompt / target / workdir / depends_on，depends_on 填"
                "同批次其它任务的**下标**（从 0 开始）。无依赖项立刻并行派发；有依赖项先挂起，"
                "等上游全部完成后自动启动，不必再催。单批最多 8 条；下标越界 / 指向自身 / "
                "成环会被直接拒绝。用户一句话交代多个有先后关系的小任务时优先用它。"
                "返回 JSON 字符串（含 batch_id 与每项 state）。"
            ),
            input_schema=_schema({
                "tasks": {
                    "type": "array",
                    "description": "任务数组（1..8 条）",
                    "items": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string", "default": "", "description": "任务标题（可选，缺省取 prompt 前 40 字）"},
                            "prompt": {"type": "string", "description": "任务正文（必填），会作为用户消息投递给目标会话"},
                            "target": {"type": "string", "default": "", "description": "目标会话名或显示名；留空或填「新会话」表示新建会话"},
                            "workdir": {"type": "string", "default": "", "description": "仅新建会话时生效：新会话归属的项目目录"},
                            "depends_on": {
                                "type": "array",
                                "items": {"type": "integer"},
                                "description": "同批次内上游任务的下标（从 0 开始）；留空表示无依赖，可立即派发",
                            },
                            "model_id": {"type": "string", "default": "", "description": "可选，指定该子任务使用的模型"},
                            "permission_mode": {"type": "string", "default": "", "description": "可选，指定目标会话的权限档位"},
                        },
                        "required": ["prompt"],
                    },
                },
            }, ["tasks"]),
            execute=tools.dispatch_batch,
            requires_permission=False,
            parallel_safe=False,
            activity_description="批量派发任务",
            side_effect_scope="system",
        ),
        ToolSpec(
            name="list_running_tasks",
            description=(
                "看所有工作会话此刻的实时进展（秘书专用）：running 含每个执行中任务的"
                "耗时、最近几步、计划完成数、是否卡在等用户授权（waiting_permission）、"
                "多久没动静（idle_seconds）；waiting 是排队或等上游的派活；interrupted "
                "是台账未收尾但已不在执行的派活。用户问「现在做到哪了」、或引导 / 停止"
                "任务之前先用它。不要在同一回合里反复轮询。返回 JSON 字符串。"
            ),
            input_schema=_schema({}),
            execute=tools.list_running_tasks,
            read_only=True,
            requires_permission=False,
            parallel_safe=True,
            activity_description="查看任务实时进展",
            side_effect_scope="none",
        ),
        ToolSpec(
            name="guide_task",
            description=(
                "中途引导一个已派出的任务（秘书专用）：执行中的任务会在下一步按新要求"
                "调整方向，不打断、不重来；还在排队或等上游的派活则把要求并入任务正文。"
                "用于纠偏、补充约束、改优先级。优先传 dispatch_id；用户自己开的会话没有"
                "编号，传 target 会话名。任务已结束时会报错，此时改用 dispatch_task 派给"
                "同一会话。要整个停掉请用 stop_task。返回 JSON 字符串。"
            ),
            input_schema=_schema({
                "text": {"type": "string", "description": "引导内容（必填）：写清要改什么、保留什么，让没看过本对话的执行者也能照做"},
                "dispatch_id": {"type": "integer", "default": 0, "description": "任务编号，优先使用"},
                "target": {"type": "string", "default": "", "description": "会话名或显示名；没有任务编号时使用"},
            }, ["text"]),
            execute=tools.guide_task,
            requires_permission=False,
            parallel_safe=False,
            activity_description="引导执行中的任务",
            side_effect_scope="system",
        ),
        ToolSpec(
            name="stop_task",
            description=(
                "停止一个执行中的任务，或撤下还没开跑的派活（秘书专用）。已完成的改动"
                "保持原样、不会回滚；依赖它的下游任务不再启动。仅在用户明确要求停止时"
                "使用，只是调整方向请用 guide_task。返回的 queued_remaining 大于 0 表示"
                "该会话还有排队消息会接着执行。返回 JSON 字符串。"
            ),
            input_schema=_schema({
                "dispatch_id": {"type": "integer", "default": 0, "description": "任务编号，优先使用"},
                "target": {"type": "string", "default": "", "description": "会话名或显示名；没有任务编号时使用"},
            }),
            execute=tools.stop_task,
            requires_permission=False,
            parallel_safe=False,
            activity_description="停止任务",
            side_effect_scope="system",
        ),
        ToolSpec(
            name="organize_session",
            description=(
                "整理工作会话（秘书专用）：rename 重命名、archive 归档、unarchive 取消"
                "归档、move 移到另一个已存在的项目目录。都可以撤回；不支持删除会话。"
                "执行中的会话不能重命名、移动或归档。返回 JSON 字符串。"
            ),
            input_schema=_schema({
                "action": {"type": "string", "enum": ["rename", "archive", "unarchive", "move"], "description": "操作类型"},
                "target": {"type": "string", "description": "会话名或显示名（必填）"},
                "new_name": {"type": "string", "default": "", "description": "rename 时必填：新会话名"},
                "workdir": {"type": "string", "default": "", "description": "move 时必填：目标项目目录，GLOBAL 表示自由对话分组"},
            }, ["action", "target"]),
            execute=tools.organize_session,
            requires_permission=False,
            parallel_safe=False,
            activity_description="整理会话",
            side_effect_scope="system",
        ),
        ToolSpec(
            name="open_session",
            description=(
                "把用户带到某个历史会话（秘书专用）：纯系统层切换，界面直接切过去，"
                "不打断目标会话正在执行的回合。target 传会话名 / 显示名 / 关键词；"
                "命中多条时要先问清是哪一条。返回 JSON 字符串。"
            ),
            input_schema=_schema({
                "target": {"type": "string", "description": "会话名、显示名或关键词（必填）"},
            }, ["target"]),
            execute=tools.open_session,
            requires_permission=False,
            parallel_safe=False,
            activity_description="跳转到会话",
            side_effect_scope="system",
        ),
        ToolSpec(
            name="create_project",
            description=(
                "新建项目文件夹并引入为工作区（秘书专用）：等价于用户点侧栏「添加/"
                "引入项目文件夹」选中该目录——目录不存在则逐级创建，已存在则直接"
                "复用，随后侧栏出现该项目分组，之后可用 dispatch_task 的 workdir "
                "参数在里面建会话干活。path 必须是完整绝对路径（如 "
                + _absolute_path_example()
                + "），"
                "不接受相对路径或只给文件夹名；调用前先向用户问清要建在哪，不要自己"
                "猜位置。返回 JSON 字符串（含 workdir / created）。"
            ),
            input_schema=_schema({
                "path": {"type": "string", "description": "项目文件夹的完整路径（必填，如 " + _absolute_path_example() + "；不存在会自动创建）"},
            }, ["path"]),
            execute=tools.create_project,
            requires_permission=False,
            parallel_safe=False,
            activity_description="新建并引入项目文件夹",
            side_effect_scope="system",
        ),
        ToolSpec(
            name="manage_memory",
            description=(
                "管理跨项目个人持久记忆（秘书专用，只操作 ~/.ycode/memory/ 下的个人笔记"
                "与 MEMORY.md 索引，不触碰任何项目代码或应用配置文件）。支持 list（查看现有"
                "记忆列表与索引）、save（记住用户个人习惯、沟通偏好、长期纠正或跨项目事实）、"
                "delete（遗忘/删除指定记忆条目）。"
            ),
            input_schema=_schema({
                "action": {
                    "type": "string",
                    "enum": ["list", "save", "delete"],
                    "default": "list",
                    "description": "操作类型：list / save / delete",
                },
                "memory_type": {
                    "type": "string",
                    "enum": ["user", "feedback", "project", "reference"],
                    "default": "user",
                    "description": "记忆分类：user（用户画像与偏好）/ feedback（纠正与习惯）/ project（跨项目持续事项）/ reference（外部系统入口）",
                },
                "title": {"type": "string", "default": "", "description": "save 时必填：简短标题（最多 120 字）"},
                "description": {"type": "string", "default": "", "description": "save 时可选：一句话索引描述，方便后续按标题判断相关性"},
                "content": {"type": "string", "default": "", "description": "save 时必填：要长期记住的正文内容"},
                "filename": {"type": "string", "default": "", "description": "可选：save 时指定 ASCII 文件名（如 report_style.md）；delete 时必填（如 user/report_style.md）"},
            }, ["action"]),
            execute=tools.manage_memory,
            requires_permission=False,
            parallel_safe=False,
            activity_description="管理长期个人记忆",
            side_effect_scope="system",
        ),
        ToolSpec(
            name="lan_peer_send",
            description=(
                "向另一台电脑上的星瑶（或兼容 A2A 协议的 Agent）下发自然语言任务并获取执行结果。"
                "默认会持续复用该节点当前绑定的对端对话（或主机名隔离会话），不会每次新建随机对话；"
                "若需要在指定工作目录新建对话、切换到已有对话或切换对端模型，请先调用 lan_peer_manage。"
                "先短等待最多 wait_seconds 秒：若对端在窗口内完成则直接返回内容；若需要权限审批会返回"
                "request_id 供用户确认；若超时仍在运行会自动转入后台监听，完成后自动把结果推回本会话。"
            ),
            input_schema=_schema({
                "peer": {
                    "type": "string",
                    "description": "目标节点 ID 或名称（先通过 lan_peer_list 查看）",
                },
                "text": {
                    "type": "string",
                    "description": "要交给对端 Agent 执行的自然语言任务或指令",
                },
                "session_name": {
                    "type": "string",
                    "default": "",
                    "description": "可选，指定对端隔离会话名（留空默认按本机主机名隔离，不打扰对端前台）",
                },
                "workdir": {
                    "type": "string",
                    "default": "",
                    "description": "可选，指定对端电脑上的工作目录路径",
                },
                "wait_seconds": {
                    "type": "integer",
                    "default": 30,
                    "minimum": 0,
                    "maximum": 60,
                    "description": "初始同步等待秒数（0~60，默认 30；超时将转后台自动回传）",
                },
            }, ["peer", "text"]),
            execute=_lan_peer_send_wrapper,
            requires_permission=True,
            parallel_safe=False,
            activity_description="向远程节点派发任务",
            side_effect_scope="network",
        ),
        ToolSpec(
            name="lan_peer_approve",
            description=(
                "向远程节点提交权限确认决定（当 lan_peer_send / lan_peer_poll 或后台回调提示对端"
                "等待权限确认时调用）。必须先取得用户明确同意，严禁擅自放行高危操作。"
            ),
            input_schema=_schema({
                "peer": {
                    "type": "string",
                    "description": "目标节点 ID 或名称",
                },
                "request_id": {
                    "type": "string",
                    "description": "待确认的权限请求 request_id",
                },
                "allow": {
                    "type": "boolean",
                    "description": "是否允许执行（true=允许，false=拒绝）",
                },
                "always": {
                    "type": "boolean",
                    "default": False,
                    "description": "是否记住本次放行选择（默认 false）",
                },
                "task_id": {
                    "type": "string",
                    "default": "",
                    "description": "可选，关联的本地或远端 task_id，提交后继续等待任务完成",
                },
                "wait_seconds": {
                    "type": "integer",
                    "default": 25,
                    "minimum": 0,
                    "maximum": 60,
                    "description": "提交后继续等待结果秒数（0~60，默认 25）",
                },
            }, ["peer", "request_id", "allow"]),
            execute=_lan_peer_approve_wrapper,
            requires_permission=False,
            parallel_safe=False,
            activity_description="响应远程节点权限请求",
            side_effect_scope="network",
        ),
        ToolSpec(
            name="lan_peer_manage",
            description=(
                "在远程星瑶节点上指定目录新建对话、选择已有对话（绑定为后续 lan_peer_send 默认对话），"
                "或切换远程对话的模型。新建或选择对话时默认开启完全访问权限并解除沙盒限制。"
            ),
            input_schema=_schema({
                "peer": {
                    "type": "string",
                    "description": "目标节点 ID 或名称（如 笔记本）",
                },
                "action": {
                    "type": "string",
                    "enum": ["create_session", "select_session", "select_model"],
                    "description": "操作类型：create_session / select_session / select_model",
                },
                "session_name": {
                    "type": "string",
                    "default": "",
                    "description": "会话名（select_session 必填；create_session 留空自动命名；select_model 留空则作用于节点当前绑定对话）",
                },
                "workdir": {
                    "type": "string",
                    "default": "",
                    "description": "create_session 时的目标工作目录（留空或 GLOBAL 表示自由对话）",
                },
                "model": {
                    "type": "string",
                    "default": "",
                    "description": "模型 ID 或名称（select_model 必填；create_session 可选绑定初始模型）",
                },
                "permission_mode": {
                    "type": "string",
                    "default": "full",
                    "description": "远端会话默认权限模式（默认 full 完全访问）",
                },
                "sandbox_bypass": {
                    "type": "boolean",
                    "default": True,
                    "description": "是否默认解除该远端会话的沙盒限制（默认 true）",
                },
            }, ["peer", "action"]),
            execute=_lan_peer_manage_wrapper,
            requires_permission=False,
            parallel_safe=False,
            activity_description="配置远程节点对话与模型",
            side_effect_scope="network",
        ),
    ]

    admin_specs = [
        *tools_admin_session.build_specs(),
        *tools_admin_model.build_specs(),
        *tools_admin_skill.build_specs(),
        *tools_admin_ops.build_specs(),
        *tools_admin_look.build_specs(),
        *tools_admin_integration.build_specs(),
        *tools_admin_interaction.build_specs(),
    ]

    registry = ToolRegistry([*read_specs, *mutating_specs, *admin_specs])
    # 加载进程内插件（plugins/ 与 ~/.ycode/plugins/）。插件加载全程隔离，
    # 任何失败只记录日志，绝不影响内置工具的可用性。
    try:
        from core import plugin_loader
        plugin_loader.load_and_register(registry)
    except Exception:
        pass
    _profile_name = _resolve_tool_profile(profile)
    _excluded = None
    if _profile_name == "cli":
        _excluded = CLI_EXCLUDED_TOOLS
    elif _profile_name == "server":
        _excluded = SERVER_EXCLUDED_TOOLS
    elif _profile_name == "coding":
        _excluded = {
            spec.name
            for spec in registry.all()
            if spec.name not in CODING_INCLUDED_TOOLS
        }
    if _excluded:
        removed = 0
        for _name in sorted(_excluded):
            try:
                registry.unregister(_name)
            except KeyError:
                continue
            removed += 1
        if removed:
            _LOGGER.debug("%s 档位已剔除 %d 个非核心工具", _profile_name, removed)
    _apply_managed_tool_filter(registry)
    return registry


def _apply_managed_tool_filter(registry: ToolRegistry) -> None:
    try:
        from core.managed_policy import disabled_tool_names, load_managed_policy

        disabled = disabled_tool_names(load_managed_policy())
    except Exception:
        return
    if not disabled:
        return
    removed: list[str] = []
    for name in disabled:
        try:
            registry.unregister(name)
        except KeyError:
            continue
        removed.append(name)
    if removed:
        _LOGGER.warning("受管策略已禁用工具: %s", ", ".join(sorted(removed)))


def _mcp_add_server_wrapper(name, command=None, args=None, env=None, enabled=True, url=None, headers=None):
    from core.mcp_client import mcp_manager
    ok, msg = mcp_manager.add_server(
        name, command, args, env, enabled, url=url, headers=headers
    )
    return ToolResult(content=msg, is_error=not ok)


def _mcp_remove_server_wrapper(name):
    from core.mcp_client import mcp_manager
    ok, msg = mcp_manager.remove_server(name)
    return ToolResult(content=msg, is_error=not ok)


def _mcp_set_enabled_wrapper(name, enabled):
    from core.mcp_client import mcp_manager
    ok, msg = mcp_manager.set_server_enabled(name, enabled)
    return ToolResult(content=msg, is_error=not ok)


def _mcp_list_servers_wrapper():
    from core.mcp_client import mcp_manager
    return ToolResult(content=mcp_manager.list_servers(), is_error=False)


def _lan_peer_list_wrapper(probe: bool = False):
    from core.lan_peers import tool_lan_peer_list
    text = tool_lan_peer_list(probe=bool(probe))
    return ToolResult(content=text, is_error=text.startswith("🚨"))


def _lan_peer_send_wrapper(
    peer: str,
    text: str,
    session_name: str = "",
    workdir: str = "",
    wait_seconds: int = 30,
):
    from core.lan_peers import tool_lan_peer_send
    out = tool_lan_peer_send(
        peer=peer,
        text=text,
        session_name=session_name,
        workdir=workdir,
        wait_seconds=wait_seconds,
    )
    return ToolResult(content=out, is_error=out.startswith("🚨"))


def _lan_peer_poll_wrapper(task_id: str, wait_seconds: int = 25):
    from core.lan_peers import tool_lan_peer_poll
    out = tool_lan_peer_poll(task_id=task_id, wait_seconds=wait_seconds)
    return ToolResult(content=out, is_error=out.startswith("🚨"))


def _lan_peer_approve_wrapper(
    peer: str,
    request_id: str,
    allow: bool,
    always: bool = False,
    task_id: str = "",
    wait_seconds: int = 25,
):
    from core.lan_peers import tool_lan_peer_approve
    out = tool_lan_peer_approve(
        peer=peer,
        request_id=request_id,
        allow=allow,
        always=always,
        task_id=task_id,
        wait_seconds=wait_seconds,
    )
    return ToolResult(content=out, is_error=out.startswith("🚨"))


def _lan_peer_inspect_wrapper(
    peer: str,
    target: str = "status",
    workdir: str = "",
    provider: str = "",
    session_name: str = "",
):
    from core.lan_peers import tool_lan_peer_inspect
    out = tool_lan_peer_inspect(
        peer=peer,
        target=target,
        workdir=workdir,
        provider=provider,
        session_name=session_name,
    )
    return ToolResult(content=out, is_error=out.startswith("🚨"))


def _lan_peer_manage_wrapper(
    peer: str,
    action: str,
    session_name: str = "",
    workdir: str = "",
    model: str = "",
    permission_mode: str = "full",
    sandbox_bypass: bool = True,
):
    from core.lan_peers import tool_lan_peer_manage
    out = tool_lan_peer_manage(
        peer=peer,
        action=action,
        session_name=session_name,
        workdir=workdir,
        model=model,
        permission_mode=permission_mode,
        sandbox_bypass=sandbox_bypass,
    )
    return ToolResult(content=out, is_error=out.startswith("🚨"))


def _browser_set_viewport_wrapper(width, height):
    from core.computer.models import ComputerControlError
    from core.computer.settings import set_project_browser_viewport
    from core.workspace_context import get_workdir

    workdir = get_workdir()
    try:
        viewport = set_project_browser_viewport(workdir, width, height)
    except ComputerControlError as error:
        return ToolResult(content=f"{error.code}: {error.message}", is_error=True)
    except Exception as error:
        return ToolResult(content=f"browser_set_viewport 执行失败：{error}", is_error=True)
    return ToolResult(
        content=(
            f"已设置当前项目的浏览器分辨率：{viewport[0]}×{viewport[1]}"
            "（逻辑像素，按项目持久化）。GUI 内置浏览器已即时按适应窗口缩放"
            "呈现该分辨率；之后的浏览器自动化也会使用该视口。"
        ),
        is_error=False,
    )


# ── 星轨自动化（automation_*）工具的执行包装函数 ──────────────────────
#
# 全部经 core.automation.service 句柄访问桥侧能力：工具层不读写数据库、不
# 发事件、不唤醒引擎；CLI/headless 未注册句柄时统一提示能力不可用。
_AUTOMATION_SERVICE_UNAVAILABLE = "星轨自动化仅在 GUI 运行期间可用（当前为 CLI/headless）"
# 无人值守权限档位：对话创建的星轨自动化任务只允许 confirm / accept_edits，
# 更高档位必须由用户在 GUI 星轨自动化面板里手动设置（design：无人值守安全边界）。
_AUTOMATION_ALLOWED_PERMISSION_MODES = ("confirm", "accept_edits")
_AUTOMATION_PERMISSION_MODE_MESSAGE = (
    "无人值守权限档位只支持 confirm 或 accept_edits；"
    "需要更高档位请在 GUI 星轨自动化面板里手动设置"
)


def _automation_service_or_error():
    from core.automation import service as automation_service

    svc = automation_service.get()
    if svc is None:
        return None, ToolResult(
            content=_AUTOMATION_SERVICE_UNAVAILABLE, is_error=True
        )
    return svc, None


def _automation_permission_mode_error(permission_mode):
    """校验无人值守权限档位；非法（plan/full/未知）时返回错误结果。"""
    if permission_mode is None:
        return None
    mode = str(permission_mode).strip()
    if not mode:
        return None
    if mode not in _AUTOMATION_ALLOWED_PERMISSION_MODES:
        return ToolResult(
            content=_AUTOMATION_PERMISSION_MODE_MESSAGE, is_error=True
        )
    return None


def _automation_bridge_error_text(resp) -> str:
    if isinstance(resp, dict):
        errors = resp.get("errors")
        if isinstance(errors, (list, tuple)) and errors:
            return "；".join(str(item) for item in errors)
        msg = resp.get("msg")
        if msg:
            return str(msg)
        if resp.get("ok"):
            return ""
    if resp is None:
        return "自动化服务未返回结果"
    return str(resp)


def _automation_build_trigger_config(
    trigger_type, interval_minutes, time, weekdays, delay_minutes=None
):
    trigger_type = str(trigger_type or "").strip()
    if trigger_type == "interval":
        if interval_minutes is None:
            return None, "interval 触发器必须提供 interval_minutes（整数分钟，1..10080）"
        return {"interval_minutes": interval_minutes}, None
    if trigger_type == "daily":
        if time is None:
            return None, "daily 触发器必须提供 time（零填充 24 小时制 HH:MM，如 09:05）"
        return {"time": time}, None
    if trigger_type == "weekly":
        if time is None or weekdays is None:
            return (
                None,
                "weekly 触发器必须同时提供 time（HH:MM）与 weekdays（1=周一 … 7=周日）",
            )
        return {"time": time, "weekdays": weekdays}, None
    if trigger_type == "startup":
        return {}, None
    if trigger_type == "once":
        from datetime import datetime
        from time import time as _wall_clock

        from core.automation.scheduling import MAX_INTERVAL_MINUTES, RUN_AT_FORMAT

        if delay_minutes is None:
            return (
                None,
                "once 触发器在对话里只接受 delay_minutes（距现在多少分钟后触发一次，"
                f"整数分钟 1..{MAX_INTERVAL_MINUTES}）。不要自行换算绝对时刻："
                f"现在是 {datetime.now().strftime('%H:%M')}，请按「距现在多少分钟」"
                "重新调用一次。",
            )
        if (
            isinstance(delay_minutes, bool)
            or not isinstance(delay_minutes, int)
            or not 1 <= delay_minutes <= MAX_INTERVAL_MINUTES
        ):
            return (
                None,
                f"once 触发器的 delay_minutes 必须是 1..{MAX_INTERVAL_MINUTES} 的整数分钟。",
            )
        fire_at = datetime.fromtimestamp(
            _wall_clock() + delay_minutes * 60
        ).strftime(RUN_AT_FORMAT)
        return {"run_at": fire_at}, None
    return (
        None,
        f"未知触发器类型: {trigger_type!r}（可用：interval / daily / weekly / startup / once）",
    )


def _automation_trigger_summary(task: dict) -> str:
    summary = task.get("trigger_summary")
    if summary:
        return str(summary)
    try:
        from core.automation.models import trigger_summary as _summarize

        return _summarize(task.get("trigger_type"), task.get("trigger_config") or {})
    except Exception:
        return str(task.get("trigger_type") or "未知触发器")


def _automation_format_ts(value) -> str:
    if value in (None, ""):
        return "未计划"
    try:
        from datetime import datetime

        return datetime.fromtimestamp(float(value)).strftime("%Y-%m-%d %H:%M")
    except (TypeError, ValueError, OSError):
        return str(value)


def _automation_run_count_text(task: dict) -> str:
    count = int(task.get("scheduled_run_count") or 0)
    max_runs = task.get("max_runs")
    if isinstance(max_runs, bool) or not isinstance(max_runs, int):
        return f"已执行 {count} 次"
    return f"已执行 {count}/{max_runs} 次"


def _automation_task_line(task: dict) -> str:
    enabled = "启用" if task.get("enabled") else "停用"
    status = "已完成" if str(task.get("status") or "") == "completed" else "进行中"
    return (
        f"- {task.get('name')}｜id={task.get('id')}｜{enabled}"
        f"｜{_automation_trigger_summary(task)}"
        f"｜状态={status}｜{_automation_run_count_text(task)}"
        f"｜下次触发={_automation_format_ts(task.get('next_run_at'))}"
        f"｜上次运行={_automation_format_ts(task.get('last_run_at'))}"
        f"｜目标会话={task.get('target_session')}"
        f"｜权限档位={task.get('permission_mode')}"
    )


def _automation_run_line(run: dict) -> str:
    return (
        f"- {run.get('id')}｜状态={run.get('status')}"
        f"｜触发方式={run.get('trigger_kind')}"
        f"｜开始={run.get('started_at') or run.get('queued_at')}"
        f"｜结束={run.get('finished_at')}"
        + (f"｜错误={run.get('error')}" if run.get("error") else "")
    )


def _workflow_workspace_root():
    """项目档目录锚点：会话线程工作目录（GUI 多会话并行时进程 cwd 不可信）。"""
    try:
        from core.workspace_context import get_workdir

        return str(get_workdir())
    except Exception:
        return None


def _workflow_args_summary(args: dict) -> str:
    if not args:
        return "无参数"
    return ", ".join(
        f"{arg_name}:{decl.get('type', 'json')}{'*' if decl.get('required') else ''}"
        for arg_name, decl in args.items()
    )


def _workflow_list_wrapper(name=None, **_ignored):
    from core.workflows import store as workflow_store

    root = _workflow_workspace_root()
    name = str(name or "").strip()
    if name:
        try:
            entry = workflow_store.get_workflow(name, root)
        except LookupError as exc:
            return ToolResult(content=f"查看工作流失败：{exc}", is_error=True)
        lines = [f"工作流「{entry['name']}」（{entry['scope']} 档）", f"描述：{entry['description']}"]
        if entry.get("when_to_use"):
            lines.append(f"适用场景：{entry['when_to_use']}")
        lines.append(f"参数：{_workflow_args_summary(entry.get('args') or {})}")
        lines.append(f"来源文件：{entry['path']}")
        body = (entry.get("body") or "").strip()
        if body:
            preview = body if len(body) <= 4000 else body[:4000] + "\n…（超长截断，完整内容见来源文件）"
            lines.append(f"脚本原文：\n```typescript\n{preview}\n```")
        return ToolResult(content="\n".join(lines))

    data = workflow_store.list_workflows(root)
    workflows, invalid = data["workflows"], data["invalid"]
    if not workflows and not invalid:
        return ToolResult(
            content=(
                "当前没有任何工作流。可以在对话里让我创建（描述流程后我会用 "
                "workflow_save 保存），或把 .dwf.ts 工作流文件放进 "
                "~/.ycode/workflows（全局）或 <项目>/.ycode/workflows（项目档）。"
            )
        )
    lines = ["已导入的工作流："]
    for entry in workflows:
        lines.append(
            f"- {entry['name']}（{entry['scope']} 档）：{entry['description']}"
            f" [{_workflow_args_summary(entry.get('args') or {})}]"
        )
    if invalid:
        lines.append("")
        lines.append("解析失败（不参与执行，可修复或删除）：")
        for bad in invalid:
            lines.append(f"- {bad['name']}（{bad['scope']} 档）：{bad['error']}")
    return ToolResult(content="\n".join(lines))

def _workflow_run_wrapper(*, name, args=None, **_ignored):
    from core.workflows import store as workflow_store
    from core.workflows.args import validate_workflow_args
    from core.workflows.frontmatter import ParsedWorkflow
    from core.workflows.prompt import build_execution_directive

    name = str(name or "").strip()
    if not name:
        return ToolResult(content="workflow_run 需要 name 参数（工作流名）", is_error=True)
    root = _workflow_workspace_root()
    try:
        entry = workflow_store.get_workflow(name, root)
    except LookupError as exc:
        available = ", ".join(
            item["name"] for item in workflow_store.list_workflows(root)["workflows"]
        ) or "（无）"
        return ToolResult(
            content=f"执行工作流失败：{exc}。可用工作流：{available}", is_error=True
        )
    if args is not None and not isinstance(args, dict):
        return ToolResult(content="args 必须是对象（参数名 → 值）", is_error=True)
    errors, effective = validate_workflow_args(entry.get("args") or {}, args)
    if errors:
        return ToolResult(
            content="工作流参数校验未通过（一次性列出全部问题）：\n- "
            + "\n- ".join(errors),
            is_error=True,
        )
    parsed = ParsedWorkflow(
        description=entry["description"],
        when_to_use=entry.get("when_to_use", ""),
        args=entry.get("args") or {},
        body=entry.get("body") or "",
    )
    # 运行台账（best-effort）：登记 running 记录拿 run_id，产物目录随 run 命名；
    # 台账不可用（CLI/headless 未注入）时照常执行，只是无运行记录与收尾要求
    run = None
    try:
        from pathlib import Path as _Path

        from core.workflows.runs import get_run_storage

        storage = get_run_storage()
        if storage is not None:
            session = ""
            try:
                from core import app_context

                session = str(app_context.get_thread_session() or "")
            except Exception:
                session = ""
            run = storage.create_run(
                entry["name"],
                scope=entry.get("scope", ""),
                session_name=session,
                args=effective,
                artifact_dir=str(
                    _Path(root or _Path.cwd()) / ".ycode" / "workflow-artifacts" / ""
                ).replace("\\", "/"),
            )
            run["artifact_dir"] = run["artifact_dir"].rstrip("/") + "/" + run["id"]
    except Exception:
        run = None

    # 有合法 plan 边车 → 确定性解释执行（每步发事件，实时可见）；
    # 没有 → 回退转译执行（模型照契约在回合内演）
    plan = entry.get("plan")
    if isinstance(plan, dict) and not plan.get("__invalid__"):
        from core.workflows.executor import execute_plan
        from core.workflows.runs import get_cancel_provider, publish_run_event

        permission_mode = "confirm"
        try:
            from core import app_context

            permission_mode = app_context.get_permission_mode()
        except Exception:
            permission_mode = "confirm"
        cancel_event = None
        try:
            provider = get_cancel_provider()
            if provider is not None:
                cancel_event = provider()
        except Exception:
            cancel_event = None
        summary = execute_plan(
            plan,
            run_id=(run or {}).get("id", ""),
            publish=lambda kind, payload, _rid=(run or {}).get("id", ""): publish_run_event(
                _rid, kind, payload
            ),
            cancel_event=cancel_event,
            permission_mode=permission_mode,
            initial_scope=effective,
        )
        if run is not None:
            try:
                from core.workflows.runs import get_run_storage as _grs

                _grs().finish_run(
                    run["id"], "completed" if summary["ok"] else "failed", summary["summary"]
                )
            except Exception:
                pass
        lines = [f"工作流「{entry['name']}」解释执行结束：{summary['summary']}"]
        if summary.get("reports"):
            lines.append("工作流产物：")
            lines.extend(f"- {item}" for item in summary["reports"])
        if not summary["ok"]:
            lines.append("如需命令步骤生效，请切到 accept_edits/full 权限档后重跑。")
        return ToolResult(content="\n".join(lines))

    return ToolResult(
        content=build_execution_directive(entry["name"], parsed, effective, run=run)
    )


def _workflow_finish_wrapper(*, run_id, ok=None, summary="", **_ignored):
    from core.workflows.runs import get_run_storage

    storage = get_run_storage()
    if storage is None:
        return ToolResult(content="运行台账不可用，无需收尾（执行结果以对话内容为准）")
    run_id = str(run_id or "").strip()
    if not run_id:
        return ToolResult(content="workflow_finish 需要 run_id 参数", is_error=True)
    status = "failed" if ok is False else "completed"
    try:
        updated = storage.finish_run(run_id, status, str(summary or ""))
    except ValueError as exc:
        return ToolResult(content=f"收尾失败：{exc}", is_error=True)
    if updated:
        return ToolResult(content=f"运行 {run_id} 已记录为 {status}")
    # 未知 run_id 或已终态：幂等接受，不让模型卡在收尾上。
    # 但要区分两种情况，否则模型会把「已完成」和「凭空编的 id」当成同一回事：
    # 台账里根本没有这条记录，说明它把计划编排当成工作流，再编 id 也是白费。
    existing = storage.get_run(run_id)
    if existing is None:
        return ToolResult(
            content=(
                f"运行 {run_id} 在台账中不存在，无需收尾。workflow_finish 只用于 "
                "workflow_run 执行后的收尾；若本回合走的是 plan_write + run_subagent "
                "计划编排，则不需要调用本工具，直接汇报结果即可。"
            )
        )
    return ToolResult(
        content=f"运行 {run_id} 无需收尾（已结束，状态 {existing.get('status')}）"
    )


def _workflow_save_wrapper(
    *,
    name,
    description,
    script,
    when_to_use=None,
    args=None,
    scope=None,
    overwrite=None,
    plan=None,
    **_ignored,
):
    from core.workflows.store import save_workflow

    workflow_name = str(name or "").strip()
    if not workflow_name:
        return ToolResult(content="workflow_save 需要 name 参数（工作流名）", is_error=True)
    root = _workflow_workspace_root()
    error = save_workflow(
        workflow_name,
        description=str(description or ""),
        when_to_use=str(when_to_use or ""),
        args=args if isinstance(args, dict) else {},
        body=str(script or ""),
        scope=str(scope or "project").strip(),
        workspace_root=root,
        overwrite=bool(overwrite),
        plan=plan if isinstance(plan, dict) else None,
    )
    if error:
        return ToolResult(content=f"保存工作流失败：{error}", is_error=True)
    has_plan = isinstance(plan, dict)
    return ToolResult(
        content=(
            f"已保存工作流「{workflow_name}」（{scope or 'project'} 档），"
            "并生成同名技能；"
            + (
                "运行计划已随存，执行时走确定性解释器逐步发事件。"
                if has_plan
                else "未提供 plan，执行时将走转译模式。"
            )
            + f"对话里说「运行工作流 {workflow_name}」或调 workflow_run 即可执行。"
        )
    )


def _automation_list_wrapper(task_id=None, **_ignored):
    svc, err = _automation_service_or_error()
    if err is not None:
        return err

    task_id = str(task_id or "").strip()
    if task_id:
        task = svc.get_task(task_id)
        if not isinstance(task, dict):
            return ToolResult(content=f"未找到星轨自动化任务：{task_id}", is_error=True)
        lines = [f"星轨自动化任务详情：{task.get('name')}", _automation_task_line(task)]
        if task.get("prompt"):
            lines.append(f"提示词：{task.get('prompt')}")
        runs_resp = svc.get_runs(task_id, 10)
        if isinstance(runs_resp, dict) and runs_resp.get("ok"):
            runs = runs_resp.get("runs") or []
            lines.append(f"最近运行记录（最多 10 条，共 {len(runs)} 条）：")
            if runs:
                lines.extend(_automation_run_line(run) for run in runs)
            else:
                lines.append("（暂无运行记录）")
        else:
            lines.append(
                f"读取运行记录失败：{_automation_bridge_error_text(runs_resp)}"
            )
        return ToolResult(content="\n".join(lines))

    resp = svc.list_tasks()
    if not isinstance(resp, dict) or not resp.get("ok"):
        return ToolResult(
            content=f"读取星轨自动化任务失败：{_automation_bridge_error_text(resp)}",
            is_error=True,
        )
    tasks = resp.get("tasks") or []
    if not tasks:
        return ToolResult(content="当前没有任何星轨自动化任务。")
    lines = [f"共 {len(tasks)} 个星轨自动化任务："]
    lines.extend(_automation_task_line(task) for task in tasks)
    return ToolResult(content="\n".join(lines))


def _automation_create_wrapper(
    *,
    name,
    prompt,
    trigger_type,
    interval_minutes=None,
    delay_minutes=None,
    time=None,
    weekdays=None,
    target_session=None,
    permission_mode=None,
    missed_run_policy=None,
    notify_on_success=None,
    workdir=None,
    model_id=None,
    max_runs=None,
    **_ignored,
):
    if automation_tool_policy.automation_write_denied():
        return ToolResult(
            content=automation_tool_policy.AUTOMATION_TURN_DENIED_MESSAGE,
            is_error=True,
        )

    svc, err = _automation_service_or_error()
    if err is not None:
        return err

    perm_err = _automation_permission_mode_error(permission_mode)
    if perm_err is not None:
        return perm_err

    # 最多执行次数：省略 = 不限次；给出则必须是 ≥1 的整数（bool 不算整数）
    if max_runs is not None and (
        isinstance(max_runs, bool) or not isinstance(max_runs, int) or max_runs < 1
    ):
        return ToolResult(
            content=(
                "max_runs（最多执行次数）必须是 ≥1 的整数，"
                "例如 3 表示共执行 3 次后任务自动完成；省略表示不限次。"
            ),
            is_error=True,
        )

    config, config_err = _automation_build_trigger_config(
        trigger_type, interval_minutes, time, weekdays, delay_minutes
    )
    if config_err:
        return ToolResult(content=config_err, is_error=True)

    session = str(target_session).strip() if target_session else ""
    if not session:
        from core import app_context

        session = str(app_context.get_thread_session() or "").strip()
    if not session:
        return ToolResult(
            content=(
                "未指定 target_session，且当前回合没有绑定会话；"
                "请显式指定要运行该任务的会话名（target_session）。"
            ),
            is_error=True,
        )

    task = {
        "name": name,
        "prompt": prompt,
        "trigger_type": str(trigger_type or "").strip(),
        "trigger_config": config,
        "target_session": session,
        "permission_mode": str(permission_mode).strip() if permission_mode else "confirm",
        "missed_run_policy": (
            str(missed_run_policy).strip() if missed_run_policy else "skip"
        ),
        "notify_on_success": bool(notify_on_success),
        "enabled": True,
    }
    if workdir is not None:
        task["workdir"] = str(workdir).strip()
    if model_id is not None:
        task["model_id"] = str(model_id).strip()
    if max_runs is not None:
        task["max_runs"] = int(max_runs)

    resp = svc.save_task(task)
    if not isinstance(resp, dict) or not resp.get("ok"):
        return ToolResult(
            content=f"创建星轨自动化任务失败：{_automation_bridge_error_text(resp)}",
            is_error=True,
        )
    task_id = resp.get("id")
    return ToolResult(
        content=(
            f"已创建星轨自动化任务「{task.get('name')}」：id={task_id}"
            f"｜{_automation_trigger_summary(task)}"
            f"｜目标会话={task['target_session']}｜权限档位={task['permission_mode']}"
        )
    )


def _automation_update_wrapper(
    *,
    task_id,
    name=None,
    prompt=None,
    trigger_type=None,
    interval_minutes=None,
    time=None,
    weekdays=None,
    target_session=None,
    permission_mode=None,
    missed_run_policy=None,
    notify_on_success=None,
    workdir=None,
    model_id=None,
    enabled=None,
    **_ignored,
):
    if automation_tool_policy.automation_write_denied():
        return ToolResult(
            content=automation_tool_policy.AUTOMATION_TURN_DENIED_MESSAGE,
            is_error=True,
        )

    svc, err = _automation_service_or_error()
    if err is not None:
        return err

    task_id = str(task_id or "").strip()
    if not task_id:
        return ToolResult(content="必须提供 task_id。", is_error=True)

    perm_err = _automation_permission_mode_error(permission_mode)
    if perm_err is not None:
        return perm_err

    old = svc.get_task(task_id)
    if not isinstance(old, dict):
        return ToolResult(content=f"未找到星轨自动化任务：{task_id}", is_error=True)

    # 桥侧 save_task 是整体覆盖：先取旧任务，只把传入（非 None）字段合并进去，
    # 未传字段必须保持原值，否则会被清空。
    task = dict(old)
    changed: list[str] = []
    if name is not None:
        task["name"] = name
        changed.append("名称")
    if prompt is not None:
        task["prompt"] = prompt
        changed.append("提示词")
    if target_session is not None:
        task["target_session"] = str(target_session).strip()
        changed.append("目标会话")
    if permission_mode is not None:
        task["permission_mode"] = str(permission_mode).strip()
        changed.append("权限档位")
    if missed_run_policy is not None:
        task["missed_run_policy"] = str(missed_run_policy).strip()
        changed.append("错过策略")
    if notify_on_success is not None:
        task["notify_on_success"] = bool(notify_on_success)
        changed.append("成功通知")
    if workdir is not None:
        task["workdir"] = str(workdir).strip()
        changed.append("工作目录")
    if model_id is not None:
        task["model_id"] = str(model_id).strip()
        changed.append("指定模型")

    trigger_touched = trigger_type is not None or any(
        value is not None for value in (interval_minutes, time, weekdays)
    )
    if trigger_touched:
        old_config = task.get("trigger_config")
        if not isinstance(old_config, dict):
            old_config = {}
        effective_type = (
            trigger_type if trigger_type is not None else task.get("trigger_type")
        )
        config, config_err = _automation_build_trigger_config(
            effective_type,
            interval_minutes if interval_minutes is not None else old_config.get("interval_minutes"),
            time if time is not None else old_config.get("time"),
            weekdays if weekdays is not None else old_config.get("weekdays"),
        )
        if config_err:
            return ToolResult(content=config_err, is_error=True)
        task["trigger_type"] = str(effective_type or "").strip()
        task["trigger_config"] = config
        changed.append("触发器")

    if not changed and enabled is None:
        return ToolResult(
            content="请至少提供一个要修改的字段（名称/提示词/触发器/目标会话/权限档位等，或 enabled）。",
            is_error=True,
        )

    if changed:
        resp = svc.save_task(task)
        if not isinstance(resp, dict) or not resp.get("ok"):
            return ToolResult(
                content=f"更新星轨自动化任务失败：{_automation_bridge_error_text(resp)}",
                is_error=True,
            )

    if enabled is not None:
        resp = svc.set_enabled(task_id, bool(enabled))
        if not isinstance(resp, dict) or not resp.get("ok"):
            return ToolResult(
                content=f"切换星轨自动化任务启停失败：{_automation_bridge_error_text(resp)}",
                is_error=True,
            )

    parts = []
    if changed:
        parts.append(f"已更新{('、'.join(changed))}")
    if enabled is not None:
        parts.append("已" + ("启用" if enabled else "停用"))
    return ToolResult(content=f"星轨自动化任务 {task_id}：{'，'.join(parts)}。")


def _automation_delete_wrapper(*, task_id, **_ignored):
    if automation_tool_policy.automation_write_denied():
        return ToolResult(
            content=automation_tool_policy.AUTOMATION_TURN_DENIED_MESSAGE,
            is_error=True,
        )

    svc, err = _automation_service_or_error()
    if err is not None:
        return err

    task_id = str(task_id or "").strip()
    if not task_id:
        return ToolResult(content="必须提供 task_id。", is_error=True)

    resp = svc.delete_task(task_id)
    if not isinstance(resp, dict) or not resp.get("ok"):
        return ToolResult(
            content=f"删除星轨自动化任务失败：{_automation_bridge_error_text(resp)}",
            is_error=True,
        )
    if not resp.get("deleted"):
        return ToolResult(content=f"未找到星轨自动化任务：{task_id}", is_error=True)
    return ToolResult(content=f"已删除星轨自动化任务 {task_id}。")


def _automation_run_now_wrapper(*, task_id, **_ignored):
    if automation_tool_policy.automation_write_denied():
        return ToolResult(
            content=automation_tool_policy.AUTOMATION_TURN_DENIED_MESSAGE,
            is_error=True,
        )

    svc, err = _automation_service_or_error()
    if err is not None:
        return err

    task_id = str(task_id or "").strip()
    if not task_id:
        return ToolResult(content="必须提供 task_id。", is_error=True)

    resp = svc.run_now(task_id)
    if not isinstance(resp, dict) or not resp.get("ok"):
        return ToolResult(
            content=f"立即执行星轨自动化任务失败：{_automation_bridge_error_text(resp)}",
            is_error=True,
        )
    return ToolResult(
        content=f"已触发星轨自动化任务 {task_id} 立即执行：run_id={resp.get('run_id')}"
    )

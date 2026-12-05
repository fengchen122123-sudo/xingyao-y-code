from __future__ import annotations

import json
import re
from typing import Any


def _agent_display_name() -> str:
    try:
        from core.secretary import get_active_agent_name

        return get_active_agent_name()
    except Exception:
        return "星瑶"


_TOOL_COPY = {
    "read_file": ("查看文件", "已查看文件", "file_path"),
    "write_file": ("写入文件", "已写入文件", "file_path"),
    "edit_file": ("修改文件", "已修改文件", "file_path"),
    "multi_edit": ("批量修改文件", "已批量修改文件", "file_path"),
    "execute_command": ("执行命令", "命令执行完成", "command"),
    "list_directory": ("查看目录", "已查看目录", "dir_path"),
    "glob_files": ("查找文件", "文件查找完成", "pattern"),
    "search_code": ("搜索代码", "代码搜索完成", "query"),
    "find_definition": ("跳转定义", "已查找定义", "symbol"),
    "get_outline": ("提取文件大纲", "已生成文件大纲", "file_path"),
    "find_references": ("查找引用", "已查找引用", "symbol"),
    "search_news": ("搜索资料", "资料搜索完成", "query"),
    "fetch_url": ("访问网址", "网址访问完成", "url"),
    "get_weather": ("查询天气", "天气查询完成", "city"),
    "run_subagent": ("调度子代理", "子代理任务完成", "task_description"),
    "manage_task": ("管理后台任务", "后台任务管理完成", "action"),
    "ask_user": ("等待用户回答", "已获得用户回答", "question"),
    "plan_write": ("更新任务计划", "任务计划已更新", ""),
    "plan_update": ("更新计划项", "计划项已更新", "item_id"),
}

_TOOL_CATEGORIES = {
    "read_file": "read",
    "get_outline": "read",
    "search_code": "search",
    "glob_files": "search",
    "find_definition": "search",
    "find_references": "search",
    "execute_command": "command",
    "write_file": "mutation",
    "edit_file": "mutation",
    "multi_edit": "mutation",
    "computer_action": "computer",
}

_COMPUTER_ACTION_VERBS = {
    "observe": "观察",
    "click": "点击",
    "double_click": "双击",
    "move": "移动",
    "drag": "拖拽",
    "scroll": "滚动",
    "type_text": "输入",
    "keypress": "按键",
    "wait": "等待",
    "wait_for": "等待条件",
    "navigate": "打开网址",
    "back": "后退",
    "forward": "前进",
    "reload": "刷新",
    "request_user_takeover": "请求接管",
    "list_surfaces": "列出窗口",
    "activate_surface": "切换窗口",
    "invoke_surface": "唤醒窗口",
    "observe_region": "局部观察",
    "sequence": "连续操作",
    "list_elements": "列出控件",
    "click_element": "点击控件",
    "set_value_element": "填写控件",
    "read_page": "读取页面",
    "dom_click": "DOM点击",
    "dom_fill": "填写表单",
    "select_option": "选择下拉项",
    "list_tabs": "列出标签页",
    "switch_tab": "切换标签页",
    "close_tab": "关闭标签页",
    "eval_js": "执行脚本",
}


def _computer_action_target(arguments: dict) -> str:
    """动作目标的一行摘要：控件引用 > 网址 > 选择器/名称 > 组合键 > 坐标 > 窗口 > 标签页 > 序列步数 > 文本长度。

    优先级按"最能识别目标"排序；所有字段都只是入参原值，不含截图或正文
    （text / value / fields / script 只输出字数或项数，绝不回显用户输入）。
    """
    ref = str(arguments.get("element_ref") or "").strip()
    if ref:
        return ref
    url = str(arguments.get("url") or "").strip()
    if url:
        return url
    selector = str(arguments.get("selector") or "").strip()
    if selector:
        return selector
    name = str(arguments.get("name") or arguments.get("label") or "").strip()
    if name:
        return name
    keys = arguments.get("keys")
    if isinstance(keys, (list, tuple)) and keys:
        return "+".join(str(key) for key in keys)
    surface_ref = str(arguments.get("surface_ref") or "").strip()
    if surface_ref:
        return surface_ref
    window_name = str(arguments.get("window_name") or "").strip()
    if window_name:
        return window_name
    tab_index = arguments.get("tab_index")
    if isinstance(tab_index, int) and not isinstance(tab_index, bool):
        return f"标签 {tab_index}"
    x, y = arguments.get("x"), arguments.get("y")
    if isinstance(x, int) and isinstance(y, int):
        return f"({x}, {y})"
    fields = arguments.get("fields")
    if isinstance(fields, list) and fields:
        return f"{len(fields)} 项"
    steps = arguments.get("steps")
    if isinstance(steps, list) and steps:
        return f"{len(steps)} 步"
    text = str(arguments.get("text") or arguments.get("value") or "")
    if text:
        return f"{len(text)} 字"
    return ""


def _computer_action_display(arguments: dict, result: dict, ok: bool | None) -> dict[str, object]:
    kind = str(arguments.get("kind") or "").strip().lower()
    error_summary = ""
    if ok is False:
        error_content = str(result.get("content", "") or "").lstrip("🚨").strip()
        error_summary = sanitize_tool_display_text(error_content, 160)
    return {
        "category": "computer",
        "action": _COMPUTER_ACTION_VERBS.get(kind, "操作"),
        "target": sanitize_tool_display_text(_computer_action_target(arguments), 160),
        "command": "",
        "metrics": {},
        "error_summary": error_summary,
        "is_skill": False,
        "background": False,
    }

_TOOL_ACTIONS = {
    "read_file": "读取文件",
    "search_code": "搜索代码",
    "glob_files": "查找文件",
    "find_definition": "跳转定义",
    "get_outline": "提取文件大纲",
    "find_references": "查找引用",
    "execute_command": "运行命令",
    "write_file": "写入文件",
    "edit_file": "修改文件",
    "multi_edit": "批量修改文件",
    "list_directory": "查看目录",
    "search_news": "搜索资料",
    "fetch_url": "访问网址",
    "get_weather": "查询天气",
    "run_subagent": "调度子代理",
    "manage_task": "管理后台任务",
    "ask_user": "等待用户回答",
    "plan_write": "更新任务计划",
    "plan_update": "更新计划项",
}

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_COOKIE_HEADER_RE = re.compile(r"(?im)^(\s*(?:set-)?cookie\s*:\s*)[^\r\n]*")
_NAMED_SECRET_RE = re.compile(
    r'(?i)(["\']?(?:api[_-]?key|authorization|token|password|client[_-]?secret|secret|cookie)["\']?\s*[:=]\s*)'
    r'(Bearer\s+[A-Za-z0-9._~+/=-]+|"[^"]*"|\'[^\']*\'|[^\s,;]+)'
)
_BEARER_RE = re.compile(r"(?i)(\bBearer\s+)[A-Za-z0-9._~+/=-]+")
_OPENAI_KEY_RE = re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b")


def _redact_tool_text(value: object, *, preserve_newlines: bool) -> str:
    text = _ANSI_RE.sub("", str(value or ""))
    text = _COOKIE_HEADER_RE.sub(lambda match: f"{match.group(1)}***", text)
    if preserve_newlines:
        text = text.replace("\r\n", "\n").replace("\r", "\n")
    else:
        text = text.replace("\r", " ").replace("\n", " ")
    text = _CONTROL_RE.sub("", text)
    text = _NAMED_SECRET_RE.sub(lambda match: f"{match.group(1)}***", text)
    text = _BEARER_RE.sub(lambda match: f"{match.group(1)}***", text)
    text = _OPENAI_KEY_RE.sub("***", text)
    return text


def _truncate_text(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    if limit <= 3:
        return text[:limit]
    return text[: limit - 3].rstrip() + "..."


def sanitize_tool_display_text(value: object, limit: int = 160) -> str:
    text = " ".join(_redact_tool_text(value, preserve_newlines=False).split())
    return _truncate_text(text, limit)


def sanitize_tool_multiline_text(value: object, limit: int = 1200) -> str:
    """保留换行的安全预览清洗：复用统一脱敏规则后裁剪长度。"""
    text = _redact_tool_text(value, preserve_newlines=True).strip()
    return _truncate_text(text, limit)


def format_tool_arguments_preview(
    function_name: str,
    arguments: Any,
    limit: int = 800,
) -> str:
    """把工具入参整理成可读的多行摘要（供子代理过程展开查看）。"""
    if not isinstance(arguments, dict) or not arguments:
        return ""
    lines: list[str] = []
    for key, val in arguments.items():
        k = str(key or "").strip()
        if not k:
            continue
        if isinstance(val, (dict, list)):
            try:
                rendered = json.dumps(val, ensure_ascii=False)
            except Exception:
                rendered = str(val)
        else:
            rendered = str(val)
        rendered = _redact_tool_text(rendered, preserve_newlines=True).strip()
        if len(rendered) > 360:
            rendered = _truncate_text(rendered, 360)
        lines.append(f"{k}: {rendered}")
    if not lines:
        return ""
    return _truncate_text("\n".join(lines), limit)


def _skill_name_from_path(file_path: str) -> str:
    normalized = str(file_path or "").replace("\\", "/")
    parts = [part for part in normalized.split("/") if part]
    if not parts or parts[-1].lower() != "skill.md":
        return ""
    for index, part in enumerate(parts[:-1]):
        if part.lower() == "skills" and index + 1 < len(parts) - 1:
            return parts[index + 1]
    return ""


def describe_permission_request(function_name: str, arguments: dict) -> str:
    """权限询问的人类可读描述：写清楚要执行什么命令 / 查看什么文件。

    GUI 内联权限卡片与任何需要向用户解释工具意图的场景共用，
    绝不把 arguments JSON 原文直接甩给用户。
    """
    args = dict(arguments or {})
    if function_name == "embedded_browser_recreate":
        url = sanitize_tool_display_text(args.get("url") or "", limit=180)
        url_line = f"当前页面：{url}\n" if url else ""
        return (
            "内置浏览器刷新接管确认\n"
            f"{url_line}"
            "当前页面未启用自动化调试端口；接管需要重建并重新加载该页面（可能丢失未保存表单、页面内存状态和导航历史）。"
        )
    if function_name == "sandbox_outside_access":
        path = str(args.get("path") or "")
        op = str(args.get("operation") or "")
        op_label = _TOOL_ACTIONS.get(op, op or "访问")
        return (
            "访问沙盒外路径（当前项目目录之外）\n"
            f"路径：{path}\n"
            f"操作：{op_label}"
        )
    if function_name == "execute_command":
        cmd = sanitize_tool_display_text(args.get("command") or "", limit=500)
        shell_id = sanitize_tool_display_text(args.get("shell_id") or "", limit=40)
        shell_line = f"\n解释器：{shell_id}（显式覆盖）" if shell_id else ""
        return f"执行命令{shell_line}：\n{cmd}" if cmd else f"执行命令{shell_line}"
    action = _TOOL_ACTIONS.get(function_name, f"使用工具 {function_name}")
    target = tool_target(function_name, args)
    if target:
        return f"{action}：{sanitize_tool_display_text(target, limit=300)}"
    return action


def tool_target(name: str, arguments: dict) -> str:
    key = _TOOL_COPY.get(name, ("使用工具", "工具执行完成", ""))[2]
    target = str(arguments.get(key, "")).strip() if key else ""
    if name == "read_file":
        skill_name = _skill_name_from_path(target)
        if skill_name:
            return skill_name
    if name == "run_subagent":
        target = " ".join(target.split())
        if len(target) > 48:
            target = target[:45] + "..."
    return target


def build_tool_display(
    name: str,
    arguments: dict,
    result: dict | None = None,
    ok: bool | None = None,
) -> dict[str, object]:
    if result is not None and not isinstance(result, dict):
        raise TypeError("result must be a dict or None")

    file_path = str(arguments.get("file_path", ""))
    skill_name = _skill_name_from_path(file_path) if name == "read_file" else ""
    category = "skill" if skill_name else _TOOL_CATEGORIES.get(name, "other")
    target = skill_name or tool_target(name, arguments)
    command = str(arguments.get("command", "")) if name == "execute_command" else ""
    result_data: dict[str, Any] = result or {}
    if name == "computer_action":
        return _computer_action_display(arguments, result_data, ok)
    metrics: dict[str, int] = {}
    if name == "read_file" and ok is True:
        content = result_data.get("content")
        if isinstance(content, str):
            metrics["line_count"] = len(content.splitlines()) if content else 0

    error_summary = ""
    if ok is False:
        error_content = str(result_data.get("content", "") or "").lstrip("🚨").strip()
        error_summary = sanitize_tool_display_text(error_content, 160)

    background = (
        name == "execute_command"
        and ok is True
        and arguments.get("run_in_background") is True
    )

    return {
        "category": category,
        "action": sanitize_tool_display_text(
            _TOOL_ACTIONS.get(name, f"使用工具 {name}"), 160
        ),
        "target": sanitize_tool_display_text(target, 160),
        "command": sanitize_tool_display_text(command, 240),
        "metrics": metrics,
        "error_summary": error_summary,
        "is_skill": bool(skill_name),
        "background": background,
    }


def summarize_tool_started(name: str, arguments: dict) -> str:
    agent = _agent_display_name()
    if name == "read_file":
        skill_name = _skill_name_from_path(str(arguments.get("file_path", "")))
        if skill_name:
            return f"{agent}正在使用skill：{skill_name}"
    action = _TOOL_COPY.get(name, (f"使用工具 {name}", "工具执行完成", ""))[0]
    target = tool_target(name, arguments)
    # 执行命令的预览需要截断，避免长命令（尤其 python -c / PowerShell）刷屏
    if name == "execute_command" and target:
        target = target.strip()
        if len(target) > 30:
            target = target[:27] + "..."
    return f"{agent}正在{action}：{target}" if target else f"{agent}正在{action}"


def summarize_tool_finished(
    name: str,
    arguments: dict,
    result: dict,
    ok: bool,
) -> str:
    target = tool_target(name, arguments)
    if name == "run_subagent":
        content = str(result.get("content", "") or "")
        status = "completed" if ok else "failed"
        try:
            payload = json.loads(content)
        except (TypeError, ValueError):
            payload = None
        if isinstance(payload, dict):
            status = str(payload.get("status") or status)
        elif content.startswith("子代理执行超时（"):
            status = "timed_out"
        elif content.startswith("子代理执行已取消（"):
            status = "cancelled"
        elif content.startswith("子代理执行失败（"):
            status = "failed"
        copy = {
            "running": "子代理已在后台启动",
            "completed": "子代理已完成",
            "timed_out": "子代理执行超时",
            "cancelled": "子代理已取消",
            "blocked": "子代理等待计划就绪",
            "failed": "子代理执行失败",
        }.get(status, "子代理暂未完成")
        return f"{copy}：{target}" if target else copy

    if not ok:
        # 显示真实的错误信息，而非通用的"此步骤暂未完成"，
        # 让用户/LLM 知道真正的原因以便修正
        content = str(result.get("content", "") or "").strip()
        error_hint = content.lstrip("🚨").strip() if content else ""
        # 多行错误压成一行展示；上限 160 字符，避免像原来 80 字符那样
        # 把最关键的指导语（如"请使用 read_file 工具"）截掉
        error_hint = " ".join(error_hint.split())[:160] if error_hint else ""
        if error_hint:
            # 错误文本里已包含目标（路径/命令）时不重复拼接，
            # 避免 "✗ 路径 — 失败：'路径'" 这种路径出现两次的噪音
            if target and target in error_hint:
                return error_hint
            if target:
                return f"{target} — {error_hint}"
            return error_hint
        return f"此步骤暂未完成：{target}" if target else "此步骤暂未完成"

    if name == "read_file":
        skill_name = _skill_name_from_path(str(arguments.get("file_path", "")))
        if skill_name:
            return f"{_agent_display_name()}已使用skill：{skill_name}"
        content = str(result.get("content", "") or "")
        line_count = len(content.splitlines()) if content else 0
        return f"{_agent_display_name()}已查看文件：{target}（{line_count} 行）"

    success = _TOOL_COPY.get(name, ("使用工具", "工具执行完成", ""))[1]
    if name == "execute_command" or not target:
        return success
    return f"{_agent_display_name()}{success}：{target}"

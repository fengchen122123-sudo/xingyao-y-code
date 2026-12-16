"""Permission denial attribution and unified human/automation/headless messages."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

TOOL_ERROR_PREFIX = "🚨"
PERMISSION_DENIED_MESSAGE = f"{TOOL_ERROR_PREFIX} 用户拒绝了执行该操作。"
PERMISSION_UNKNOWN_DENIED_MESSAGE = f"{TOOL_ERROR_PREFIX} 操作未获批准，已拒绝执行。"
PERMISSION_CANCELLED_MESSAGE = f"{TOOL_ERROR_PREFIX} 操作已取消。"
JEV_AUTO_DENIED_MESSAGE = (
    f"{TOOL_ERROR_PREFIX} 自动决策（JEV）评估风险后拒绝了执行该操作。"
)
PLAN_MODE_DENIED_MESSAGE = (
    f"{TOOL_ERROR_PREFIX} 当前处于计划模式：只允许读取信息、执行明确的只读查询和制定计划，"
    "不允许执行修改或删除操作。请改用 plan_write 把操作步骤写入计划，"
    "并提示用户切换到「变更前确认」「自动编辑」「自动决策」或「完全访问」模式后再执行。"
)
DANGEROUS_COMMAND_DENIED_MESSAGE = (
    f"{TOOL_ERROR_PREFIX} 危险命令已被安全策略拒绝。"
    "请改用范围明确、可恢复的操作。"
    "若这是文档/文件内容（而非要执行的命令），请改用文件写入工具（write_file）保存。"
)
SANDBOX_USER_DENIED_MESSAGE = (
    f"{TOOL_ERROR_PREFIX} 用户拒绝了访问沙盒外路径的请求。"
    "工作区外路径访问需要确认（可切换为「完全访问」模式，或在确认时选择本任务内放行）。"
)

_SOURCE_TO_REASON = {
    "automation": "automation_requires_confirmation",
    "human": "user_denied",
    "headless": "headless_requires_confirmation",
}

_DENY_OPTION_KEYS = frozenset({"deny", "reject", "no", "cancel", "disallow"})
_LEGACY_DENY_TOKENS = ("拒绝", "deny", "reject", "no,")


def denial_reason(source: str | None) -> str:
    """Map an internal permission resolution source to a canonical denial reason."""
    normalized = str(source or "").strip().lower()
    return _SOURCE_TO_REASON.get(normalized, "permission_denied_unknown")


def _is_explicit_shell_accept_edits(
    function_name: str,
    arguments: Mapping[str, object] | None,
    permission_mode: str,
) -> bool:
    if str(function_name or "").strip() != "execute_command":
        return False
    if str(permission_mode or "").strip().lower() != "accept_edits":
        return False
    if not isinstance(arguments, Mapping):
        return False
    return bool(str(arguments.get("shell_id") or "").strip())


def format_denial_message(
    reason: str | None,
    *,
    function_name: str = "",
    arguments: Mapping[str, object] | None = None,
    permission_mode: str = "",
    is_sandbox_outside: bool = False,
) -> str:
    """Build a user/model-facing denial message from a verified reason code."""
    code = str(reason or "").strip()
    if code == "catastrophic_denied":
        return DANGEROUS_COMMAND_DENIED_MESSAGE
    if code == "plan_mutation_denied":
        return PLAN_MODE_DENIED_MESSAGE
    if code == "jev_auto_deny":
        return JEV_AUTO_DENIED_MESSAGE
    if code == "cancelled":
        return PERMISSION_CANCELLED_MESSAGE
    if code == "user_denied":
        if is_sandbox_outside:
            return SANDBOX_USER_DENIED_MESSAGE
        return PERMISSION_DENIED_MESSAGE

    explicit_shell_hint = (
        "当前为自动编辑档，指定解释器需要确认。"
        if _is_explicit_shell_accept_edits(function_name, arguments, permission_mode)
        else ""
    )
    if code == "automation_requires_confirmation":
        if is_sandbox_outside:
            return f"{TOOL_ERROR_PREFIX} 无人值守任务需要人工确认才能访问沙盒外路径，操作未执行。"
        if str(function_name or "").strip() == "execute_command":
            return f"{TOOL_ERROR_PREFIX} 无人值守任务需要人工确认，命令未执行。{explicit_shell_hint}"
        return f"{TOOL_ERROR_PREFIX} 无人值守任务需要人工确认，操作未执行。"

    if code == "headless_requires_confirmation":
        if is_sandbox_outside:
            return f"{TOOL_ERROR_PREFIX} 无头模式无法进行人工确认，无法访问沙盒外路径，操作未执行。"
        if str(function_name or "").strip() == "execute_command":
            return f"{TOOL_ERROR_PREFIX} 无头模式无法进行人工确认，命令未执行。{explicit_shell_hint}"
        return f"{TOOL_ERROR_PREFIX} 无头模式无法进行人工确认，操作未执行。"

    if is_sandbox_outside:
        return f"{TOOL_ERROR_PREFIX} 访问沙盒外路径的操作未获批准，已拒绝执行。"
    return PERMISSION_UNKNOWN_DENIED_MESSAGE


def format_automation_denial_notice(
    *,
    task_name: str,
    function_name: str,
    arguments: Mapping[str, object] | None = None,
    permission_mode: str = "",
    cancelled: bool = False,
) -> str:
    """Format GUI notice text for an unattended automation denial using shared mapping."""
    if cancelled:
        return (
            f"星轨自动化任务「{task_name}」无人值守已自动取消未识别确认请求：{function_name}。"
        )
    detail = format_denial_message(
        "automation_requires_confirmation",
        function_name=function_name,
        arguments=arguments,
        permission_mode=permission_mode,
        is_sandbox_outside=(function_name == "sandbox_outside_access"),
    )
    detail_body = detail.removeprefix(TOOL_ERROR_PREFIX).strip()
    return f"星轨自动化任务「{task_name}」无人值守已自动拒绝执行 {function_name}：{detail_body}"


def _is_known_legacy_deny_label(label: object) -> bool:
    text = str(label or "").strip().lower()
    if not text:
        return False
    if text in {"no", "n", "deny"}:
        return True
    return any(token in text for token in _LEGACY_DENY_TOKENS)


def resolve_unattended_request(
    broker: Any,
    request: Any,
    *,
    decision_source: str,
) -> str:
    """Resolve an unattended permission request without guessing unknown options."""
    from core.permission_broker import CANCELLED_RESULT

    if getattr(request, "function_name", "") == "ask_user":
        broker.resolve(request.request_id, CANCELLED_RESULT)
        return "cancelled_ask_user"

    option_keys = tuple(getattr(request, "option_keys", ()) or ())
    deny_key = next(
        (key for key in option_keys if str(key).lower() in _DENY_OPTION_KEYS),
        None,
    )
    if deny_key is not None:
        broker.resolve_by_key(
            request.request_id,
            deny_key,
            decision_source=decision_source,
        )
        return "denied"

    options = tuple(getattr(request, "options", ()) or ())
    if (
        len(options) >= 2
        and option_keys
        and all(str(key).startswith("choice_") for key in option_keys)
        and _is_known_legacy_deny_label(options[1])
    ):
        broker.resolve(
            request.request_id,
            1,
            decision_source=decision_source,
        )
        return "denied"

    broker.resolve(request.request_id, CANCELLED_RESULT)
    return "cancelled_unknown"

"""T12 工具按需发现、权限再核与缓存链路保护（受 harness_experiments.tool_discovery 门控）。"""

from __future__ import annotations

from typing import Any, Collection, Mapping, Sequence

from core.harness.experiments import is_experiment_enabled

# 仅供离线对照测算体积的 26 项编码子集样本，绝不用于全局裁剪注册表。
CODING_SAMPLE_26: tuple[str, ...] = (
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
    "execute_command",
    "manage_task",
    "plan_write",
    "plan_update",
    "plan_read",
    "plan_retry",
    "run_subagent",
    "tool_result_read",
    "search_memory",
    "recall_history",
    "save_memory",
    "list_sessions",
    "search_sessions",
    "ask_user",
    "web_search",
    "fetch_url",
)

_CACHED_ROUTE_TOKENS = (
    "deepseek",
    "kimi",
    "moonshot",
    "qwen",
    "dashscope",
    "glm",
    "bigmodel",
    "zhipu",
)

_MUTATING_TOOLS = frozenset({
    "write_file",
    "edit_file",
    "multi_edit",
    "execute_command",
    "office_write",
    "novel_init",
    "novel_track",
    "automation_create",
    "automation_update",
    "automation_delete",
    "automation_run_now",
    "computer_action",
    "session_manage",
    "manage_task",
    "save_memory",
    "manage_memory",
    "remember_decision",
    "lan_peer_send",
    "lan_peer_approve",
    "lan_peer_manage",
    "browser_pane",
    "undo_turn",
    "mcp_add_server",
    "mcp_remove_server",
    "mcp_set_enabled",
    "workflow_save",
    "workflow_run",
    "skill_manage",
    "plugin_manage",
    "hook_manage",
    "pty_manage",
    "dispatch_task",
    "dispatch_batch",
    "guide_task",
    "stop_task",
    "organize_session",
    "create_project",
})


def discover(allowed: Sequence[str], requested: Collection[str]) -> tuple[str, ...]:
    """只在预授权工具名集合内按原顺序取交集；绝不新增或重排。"""
    wanted = {str(x).strip() for x in (requested or ()) if str(x).strip()}
    if not wanted:
        return ()
    return tuple(name for name in (allowed or ()) if str(name) in wanted)


def authorize_discovered_tool(
    name: str,
    *,
    allowed_names: Sequence[str],
    permission_mode: str = "confirm",
    is_secretary: bool = False,
    secretary_allowed: Collection[str] | None = None,
    is_automation_turn: bool = False,
    automation_blocked: Collection[str] | None = None,
    subagent_allowed: Collection[str] | None = None,
    registry_names: Collection[str] | None = None,
    live_mcp_tools: Collection[str] | None = None,
) -> bool:
    """运行前二次复核：权限模式、秘书/自动化/子代理边界、注册表在线性与 MCP 存活。"""
    tool = str(name or "").strip()
    if not tool or tool not in set(allowed_names or ()):
        return False

    if "__" in tool:
        if live_mcp_tools is None or tool not in live_mcp_tools:
            return False
    elif registry_names is not None and tool not in registry_names:
        return False

    if is_secretary and (secretary_allowed is None or tool not in secretary_allowed):
        return False

    if is_automation_turn and automation_blocked is not None and tool in automation_blocked:
        return False

    if subagent_allowed is not None and tool not in subagent_allowed:
        return False

    mode = str(permission_mode or "confirm").strip().lower()
    if mode in {"plan", "confirm"}:
        if "__" in tool or tool in _MUTATING_TOOLS:
            return False
        try:
            import core.llm as _llm

            spec = _llm.tool_registry.get(tool)
            if spec is not None and (not getattr(spec, "read_only", False) or getattr(spec, "mutates_files", False)):
                return False
        except Exception:
            # fail-closed：plan/confirm 模式下无法验证只读属性时拒绝发现放行
            return False

    return True


def supports_native_tool_discovery(
    model_name: str = "",
    api_base: str = "",
    provider: str = "",
    adapter_caps: Mapping[str, Any] | None = None,
) -> bool:
    """仅当适配层显式声明支持原生延迟工具发现，且非既有前缀缓存路由时返回 True。"""
    hint = f"{model_name} {api_base} {provider}".lower()
    if any(token in hint for token in _CACHED_ROUTE_TOKENS):
        return False
    if not isinstance(adapter_caps, Mapping):
        return False
    return adapter_caps.get("native_tool_search") is True


def select_discovered_tool_schemas(
    request_tools: list[dict],
    *,
    requested_names: Collection[str] | None = None,
    model_name: str = "",
    api_base: str = "",
    provider: str = "",
    cfg: Mapping[str, Any] | None = None,
    adapter_caps: Mapping[str, Any] | None = None,
) -> list[dict]:
    """受控实验筛选：默认关闭或路由不支持原生发现时原样透传全部字节。"""
    if not requested_names:
        return request_tools
    if not is_experiment_enabled("tool_discovery", cfg):
        return request_tools
    if not supports_native_tool_discovery(
        model_name, api_base=api_base, provider=provider, adapter_caps=adapter_caps
    ):
        return request_tools

    allowed_names = tuple(
        str(s.get("function", {}).get("name", "") or "") for s in request_tools
    )
    selected_order = discover(allowed_names, requested_names)
    selected_set = set(selected_order)
    return [
        schema
        for schema in request_tools
        if str(schema.get("function", {}).get("name", "") or "") in selected_set
    ]

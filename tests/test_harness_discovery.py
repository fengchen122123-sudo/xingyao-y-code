"""T12 工具按需发现、权限边界与缓存保护测试。"""

from __future__ import annotations


def test_discovery_only_narrows_preauthorized_names():
    from core.harness.tool_discovery import discover

    assert discover(("read_file", "edit_file"), {"edit_file", "automation_create"}) == ("edit_file",)
    assert discover(("read_file",), {"unknown"}) == ()
    assert discover(("read_file", "search_code", "edit_file"), {"edit_file", "read_file"}) == (
        "read_file",
        "edit_file",
    )


def test_runtime_recheck_enforces_all_security_and_liveness_boundaries():
    from core.harness.tool_discovery import authorize_discovered_tool

    base = {
        "allowed_names": ("read_file", "edit_file", "automation_create", "srv__query"),
        "permission_mode": "accept_edits",
        "is_secretary": False,
        "secretary_allowed": frozenset({"read_file"}),
        "is_automation_turn": False,
        "automation_blocked": frozenset({"automation_create"}),
        "subagent_allowed": None,
        "registry_names": frozenset({"read_file", "edit_file", "automation_create"}),
        "live_mcp_tools": frozenset({"srv__query"}),
    }

    assert authorize_discovered_tool("read_file", **base) is True
    assert authorize_discovered_tool("edit_file", **base) is True
    assert authorize_discovered_tool("srv__query", **base) is True

    # 未在预授权列表内 -> 拒绝
    assert authorize_discovered_tool("execute_command", **base) is False
    # 写副作用/MCP 工具在只读与需确认模式下必须拒绝
    assert authorize_discovered_tool("session_manage", **{**base, "permission_mode": "plan"}) is False
    assert authorize_discovered_tool("manage_task", **{**base, "permission_mode": "confirm"}) is False
    assert authorize_discovered_tool("srv__query", **{**base, "permission_mode": "plan"}) is False
    # 权限收窄至 plan -> 拒绝写入
    assert authorize_discovered_tool("edit_file", **{**base, "permission_mode": "plan"}) is False
    # 秘书会话限制 -> 拒绝越权
    assert authorize_discovered_tool("edit_file", **{**base, "is_secretary": True}) is False
    assert authorize_discovered_tool("read_file", **{**base, "is_secretary": True}) is True
    # 自动化禁止自我繁殖工具
    assert authorize_discovered_tool("automation_create", **{**base, "is_automation_turn": True}) is False
    # 子代理白名单限制
    assert authorize_discovered_tool(
        "edit_file",
        **{**base, "subagent_allowed": frozenset({"read_file"})},
    ) is False
    # 注册表被替换/工具消失 -> 保守拒绝
    assert authorize_discovered_tool(
        "edit_file",
        **{**base, "registry_names": frozenset({"read_file"})},
    ) is False
    # MCP 断连 -> 保守拒绝
    assert authorize_discovered_tool(
        "srv__query",
        **{**base, "live_mcp_tools": frozenset()},
    ) is False


def test_native_capability_gate_protects_cached_routes():
    from core.harness.tool_discovery import select_discovered_tool_schemas, supports_native_tool_discovery

    for model_name, api_base in (
        ("deepseek-chat", "https://api.deepseek.com"),
        ("deepseek-reasoner", "https://api.deepseek.com/v1"),
        ("kimi-k2", "https://api.moonshot.cn/v1"),
        ("qwen-plus", "https://dashscope.aliyuncs.com/compatible-mode/v1"),
        ("glm-5", "https://open.bigmodel.cn/api/paas/v4"),
    ):
        assert supports_native_tool_discovery(model_name, api_base=api_base) is False
        # 即便传入 native_tool_search=True，已知缓存兼容路由也不改原有工具列表
        assert (
            supports_native_tool_discovery(
                model_name,
                api_base=api_base,
                adapter_caps={"native_tool_search": True},
            )
            is False
        )
    # 未知 OpenAI 兼容端点默认未声明能力时同样不支持
    assert supports_native_tool_discovery("custom-openai", api_base="https://example.invalid/v1") is False

    assert supports_native_tool_discovery(
        "experimental-native-search-model",
        api_base="https://experimental.example/v1",
        adapter_caps={"native_tool_search": True},
    ) is True

    schemas = [
        {"type": "function", "function": {"name": "read_file"}},
        {"type": "function", "function": {"name": "edit_file"}},
        {"type": "function", "function": {"name": "search_code"}},
    ]
    # 实验开关关闭时：原样透传（含未知/实验路由）
    unchanged_off = select_discovered_tool_schemas(
        schemas,
        requested_names={"read_file"},
        model_name="experimental-native-search-model",
        api_base="https://experimental.example/v1",
        cfg={"harness_experiments": {"tool_discovery": False}},
        adapter_caps={"native_tool_search": True},
    )
    assert unchanged_off == schemas

    # 实验开启但对 DeepSeek 默认不支持原生发现 -> 原样透传，保护前缀缓存
    unchanged_ds = select_discovered_tool_schemas(
        schemas,
        requested_names={"read_file"},
        model_name="deepseek-chat",
        api_base="https://api.deepseek.com",
        cfg={"harness_experiments": {"tool_discovery": True}},
        adapter_caps={"native_tool_search": True},
    )
    assert unchanged_ds == schemas

    # 仅在开关开启 + 原生能力支持时才窄化并保持原有顺序
    narrowed = select_discovered_tool_schemas(
        schemas,
        requested_names={"search_code", "read_file", "automation_create"},
        model_name="experimental-native-search-model",
        api_base="https://experimental.example/v1",
        cfg={"harness_experiments": {"tool_discovery": True}},
        adapter_caps={"native_tool_search": True},
    )
    assert [s["function"]["name"] for s in narrowed] == ["read_file", "search_code"]


def test_offline_tool_benchmark_distinguishes_chars_and_missing_real_metrics():
    from scripts.benchmark_harness_tools import run_tool_benchmark

    report = run_tool_benchmark()
    assert report["online_experiment_enabled"] is False
    assert report["char_diff_is_not_token_or_cost_savings"] is True
    assert report["real_input_tokens"] is None
    assert report["cache_hit_rate"] is None
    assert report["total_cost"] is None
    domains = {row["domain"] for row in report["tasks"]}
    assert {"coding", "archive", "office", "novel", "computer", "mcp", "mixed"}.issubset(domains)
    assert all(0.0 <= row["selection_accuracy"] <= 1.0 for row in report["tasks"])

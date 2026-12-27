from __future__ import annotations

import json
import threading

import pytest

from core.permission_feedback import denial_reason


def test_denial_source():
    assert denial_reason("automation") == "automation_requires_confirmation"
    assert denial_reason("human") == "user_denied"
    assert denial_reason("headless") == "headless_requires_confirmation"
    assert denial_reason(None) == "permission_denied_unknown"
    assert denial_reason("") == "permission_denied_unknown"
    assert denial_reason("other") == "permission_denied_unknown"


def _make_bridge(manager):
    from gui_bridge import ApiBridge

    bridge = ApiBridge.__new__(ApiBridge)
    bridge._shutting_down = False
    bridge._turn_start_lock = threading.Lock()
    bridge._message_queues = {}
    bridge._active_turns = {}
    bridge._cancel_events = {}
    bridge._memory = manager
    bridge._automation_storage = None
    bridge._automation_turn_labels = {}
    bridge._turn_owner_lock = threading.Lock()
    bridge._turn_owner_sessions = {}
    bridge._active_turn_lock = threading.Lock()
    bridge._active_turn_snapshots = {}
    bridge._perm_lock = threading.Lock()
    bridge._perm_timers = {}
    events = []
    bridge.emit_event = lambda etype, payload: events.append((etype, payload))
    bridge._events = events
    bridge._undo_turn_impact_for_event = lambda request: None
    return bridge


def _make_command_registry(executed: list):
    from core.tool_protocol import ToolResult
    from core.tool_registry import ToolRegistry, ToolSpec

    return ToolRegistry([
        ToolSpec(
            name="execute_command",
            description="execute",
            input_schema={
                "type": "object",
                "properties": {
                    "command": {"type": "string"},
                    "shell_id": {"type": "string"},
                },
            },
            execute=lambda command, shell_id="": (
                executed.append((command, shell_id))
                or ToolResult(f"ran:{command}:{shell_id}")
            ),
            read_only=False,
            mutates_files=False,
            requires_permission=True,
        ),
        ToolSpec(
            name="write_file",
            description="write",
            input_schema={
                "type": "object",
                "properties": {
                    "file_path": {"type": "string"},
                    "content": {"type": "string"},
                },
            },
            execute=lambda file_path, content="": (
                executed.append(("write", file_path)) or ToolResult("ok")
            ),
            read_only=False,
            mutates_files=True,
            requires_permission=True,
        ),
    ])


def test_r1_unattended_accept_edits_explicit_pwsh_attributes_automation(
    tmp_path, monkeypatch
):
    import core.app_context as app_context
    import core.llm as llm
    from core import permission_grants
    from core.harness.tool_pipeline import ToolExecutionContext, ToolPipeline
    from core.memory import MemoryManager
    from core.permission_broker import PermissionBroker

    permission_grants._clear_all_for_tests()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(llm, "is_outside_workspace", lambda _p: False)
    manager = MemoryManager(str(tmp_path / "ycode.db"))
    bridge = _make_bridge(manager)
    broker = PermissionBroker(
        activate_prompt=bridge._activate_permission_request,
        dismiss_prompt=bridge._dismiss_permission_prompt,
    )
    monkeypatch.setattr(llm, "permission_broker", broker)
    import gui_bridge as gb_mod

    monkeypatch.setattr(gb_mod, "permission_broker", broker)

    executed: list = []
    registry = _make_command_registry(executed)
    monkeypatch.setattr(llm, "tool_registry", registry)

    turn_id = "turn-r1-auto"
    bridge._automation_turn_labels[turn_id] = {
        "run_id": "run-r1",
        "task_name": "归档旧会话",
        "session_name": "自动化会话",
        "permission_mode": "accept_edits",
    }

    from core.permission_terminal import _pipeline_permission_checker

    events = []
    ctx = ToolExecutionContext(
        event_callback=lambda k, p: events.append((k, p)),
        parent_session="自动化会话",
        parent_turn_id=turn_id,
        cancel_event=None,
        allow_subagents=True,
        permission_owner=turn_id,
        permission_source="主代理",
        permission_checker=_pipeline_permission_checker,
        registry=registry,
        mcp_manager=object(),
    )
    # 模拟 UI 全局档位仍为 confirm，但执行上下文是 accept_edits
    monkeypatch.setattr(app_context, "_current_permission_mode", "confirm", raising=False)
    with app_context.permission_mode_scope("accept_edits"):
        result = ToolPipeline().execute_one(
            {
                "id": "call-pwsh",
                "function": {
                    "name": "execute_command",
                    "arguments": json.dumps({"command": "git push origin dev", "shell_id": "pwsh"}),
                },
            },
            ctx,
        )

    assert executed == []
    content = result["content"]
    assert "无人值守" in content
    assert "用户拒绝" not in content
    assert "自动编辑" in content and "解释器" in content
    assert "full" not in content.lower() and "完全访问" not in content

    resolved_events = [p for k, p in events if k == "permission_resolved"]
    assert resolved_events
    assert resolved_events[-1]["reason"] == "automation_requires_confirmation"
    assert resolved_events[-1]["decision_source"] == "automation"

    notices = [p["message"] for k, p in bridge._events if k == "notice"]
    assert notices
    assert "无人值守已自动拒绝" in notices[0]
    assert "自动编辑" in notices[0] and "解释器" in notices[0]
    assert "完全访问" not in notices[0] and "full" not in notices[0].lower()

    # 只读命令（含显式 shell_id）在无人值守下同样直接放行、不进入拒绝流程
    with app_context.permission_mode_scope("accept_edits"):
        read_result = ToolPipeline().execute_one(
            {
                "id": "call-pwsh-read",
                "function": {
                    "name": "execute_command",
                    "arguments": json.dumps({"command": "Get-Date", "shell_id": "pwsh"}),
                },
            },
            ctx,
        )
    assert read_result["content"] == "ran:Get-Date:pwsh"
    permission_grants._clear_all_for_tests()


def test_accept_edits_omitted_shell_and_different_shell_behavior(tmp_path, monkeypatch):
    import core.app_context as app_context
    import core.llm as llm
    from core import permission_grants
    from core.harness.tool_pipeline import ToolExecutionContext, ToolPipeline
    from core.memory import MemoryManager
    from core.permission_broker import PermissionBroker

    permission_grants._clear_all_for_tests()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(llm, "is_outside_workspace", lambda _p: False)
    manager = MemoryManager(str(tmp_path / "ycode.db"))
    bridge = _make_bridge(manager)
    broker = PermissionBroker(
        activate_prompt=bridge._activate_permission_request,
        dismiss_prompt=bridge._dismiss_permission_prompt,
    )
    monkeypatch.setattr(llm, "permission_broker", broker)
    import gui_bridge as gb_mod

    monkeypatch.setattr(gb_mod, "permission_broker", broker)

    executed: list = []
    registry = _make_command_registry(executed)
    monkeypatch.setattr(llm, "tool_registry", registry)

    turn_id = "turn-auto-shells"
    bridge._automation_turn_labels[turn_id] = {
        "run_id": "run-s",
        "task_name": "测试任务",
        "session_name": "自动化会话",
        "permission_mode": "accept_edits",
    }
    from core.permission_terminal import _pipeline_permission_checker

    ctx = ToolExecutionContext(
        event_callback=lambda *_a: None,
        parent_session="自动化会话",
        parent_turn_id=turn_id,
        cancel_event=None,
        allow_subagents=True,
        permission_owner=turn_id,
        permission_source="主代理",
        permission_checker=_pipeline_permission_checker,
        registry=registry,
        mcp_manager=object(),
    )
    with app_context.permission_mode_scope("accept_edits"):
        # 1) 省略 shell_id 的只读查询在 accept_edits 下放行
        ok_res = ToolPipeline().execute_one(
            {
                "id": "c-omit",
                "function": {"name": "execute_command", "arguments": json.dumps({"command": "git status"})},
            },
            ctx,
        )
        assert ok_res["content"].startswith("ran:git status:")

        # 2) 非只读命令指定不同解释器（cmd）在 accept_edits + 无人值守下受阻且不提示切 full
        cmd_res = ToolPipeline().execute_one(
            {
                "id": "c-cmd",
                "function": {
                    "name": "execute_command",
                    "arguments": json.dumps({"command": "git push origin dev", "shell_id": "cmd"}),
                },
            },
            ctx,
        )
        assert "无人值守" in cmd_res["content"]
        assert "自动编辑" in cmd_res["content"] and "解释器" in cmd_res["content"]
        assert "用户拒绝" not in cmd_res["content"]

        # 2b) 纯读命令指定不同解释器（cmd）在无人值守下同样直接放行
        read_shell_res = ToolPipeline().execute_one(
            {
                "id": "c-cmd-read",
                "function": {
                    "name": "execute_command",
                    "arguments": json.dumps({"command": "echo hi", "shell_id": "cmd"}),
                },
            },
            ctx,
        )
        assert read_shell_res["content"] == "ran:echo hi:cmd"

        # 3) 普通需确认工具（无 shell_id 的 write/non-shell）不乱显示解释器提示
        write_res = ToolPipeline().execute_one(
            {
                "id": "c-mut",
                "function": {
                    "name": "execute_command",
                    "arguments": json.dumps({"command": "rm temp.txt"}),
                },
            },
            ctx,
        )
        assert "无人值守" in write_res["content"]
        assert "解释器" not in write_res["content"]
    permission_grants._clear_all_for_tests()


def test_broker_duplicate_resolve_and_queue_skip_preserve_source():
    from core.permission_broker import CANCELLED_RESULT, PermissionBroker, PermissionOption

    broker = PermissionBroker(activate_prompt=lambda _r: None)
    opts = (
        PermissionOption("allow_once", "允许"),
        PermissionOption("deny", "拒绝"),
    )
    r1 = broker.enqueue("execute_command", {"command": "a"}, "o1", "t1", "主代理", options=opts)
    r2 = broker.enqueue("execute_command", {"command": "b"}, "o2", "t2", "主代理", options=opts)

    assert broker.resolve_by_key(r1.request_id, "deny", decision_source="automation") is True
    # 重复 resolve 不得覆盖先前来源与结果
    assert broker.resolve_by_key(r1.request_id, "allow_once", decision_source="human") is False
    assert r1.future.result() == 1
    assert r1.decision_source == "automation"

    # r2 当前 active，传错 request_id 不得串来源
    assert broker.resolve_by_key(r1.request_id, "deny", decision_source="human") is False
    assert broker.resolve_by_key(r2.request_id, "deny", decision_source="human") is True
    assert r2.decision_source == "human"

    # 未知选项安全取消，不映射为拒绝
    r3 = broker.enqueue(
        "execute_command",
        {"command": "c"},
        "o3",
        "t3",
        "主代理",
        options=(PermissionOption("opt_a", "A"), PermissionOption("opt_b", "B")),
    )
    assert broker.resolve(r3.request_id, 99, decision_source="automation") is True
    assert r3.future.result() == CANCELLED_RESULT
    assert r3.decision_source is None


def test_unknown_options_automation_safely_cancels(tmp_path):
    from core.memory import MemoryManager
    from core.permission_broker import CANCELLED_RESULT, PermissionBroker, PermissionOption

    manager = MemoryManager(str(tmp_path / "ycode.db"))
    bridge = _make_bridge(manager)
    broker = PermissionBroker(
        activate_prompt=bridge._activate_permission_request,
        dismiss_prompt=bridge._dismiss_permission_prompt,
    )
    bridge._automation_turn_labels["t-unk"] = {"run_id": "r1", "task_name": "未知选项"}

    req = broker.enqueue(
        "execute_command",
        {"command": "x"},
        "t-unk",
        "t-unk",
        "主代理",
        options=(PermissionOption("opt_a", "选项A"), PermissionOption("opt_b", "选项B")),
    )
    # _auto_deny_automation_permission uses global permission_broker, so test directly on global or patch
    import core.permission_broker as pb_mod

    orig = pb_mod.permission_broker
    import gui_bridge as gb_mod

    orig_gb = gb_mod.permission_broker
    pb_mod.permission_broker = broker
    gb_mod.permission_broker = broker
    try:
        bridge._activate_permission_request(req)
    finally:
        pb_mod.permission_broker = orig
        gb_mod.permission_broker = orig_gb

    assert req.future.done()
    assert req.future.result() == CANCELLED_RESULT


def test_automation_subagent_and_human_concurrent_queue(tmp_path, monkeypatch):
    import core.llm as llm
    from core.memory import MemoryManager
    from core.permission_broker import PermissionBroker, PermissionOption
    from core.tools import SubagentTask, subagent_manager

    manager = MemoryManager(str(tmp_path / "ycode.db"))
    bridge = _make_bridge(manager)
    broker = PermissionBroker(
        activate_prompt=bridge._activate_permission_request,
        dismiss_prompt=bridge._dismiss_permission_prompt,
    )
    monkeypatch.setattr(llm, "permission_broker", broker)
    import gui_bridge as gb_mod

    monkeypatch.setattr(gb_mod, "permission_broker", broker)
    import gui_bridge as gb_mod

    monkeypatch.setattr(gb_mod, "permission_broker", broker)

    bridge._automation_turn_labels["t-auto"] = {
        "run_id": "run-a",
        "task_name": "自动任务",
        "session_name": "自动会话",
        "permission_mode": "accept_edits",
    }
    monkeypatch.setattr(
        subagent_manager,
        "snapshot",
        lambda: [
            SubagentTask(
                task_id="sub-auto",
                parent_session="自动会话",
                parent_turn_id="t-auto",
                description="子代理",
            )
        ],
    )
    opts = (PermissionOption("allow_once", "允许"), PermissionOption("deny", "拒绝"))
    human_req = broker.enqueue("write_file", {"file_path": "h.txt"}, "t-human", "t-human", "主代理", options=opts)
    auto_req = broker.enqueue("execute_command", {"command": "x", "shell_id": "pwsh"}, "sub-auto", "sub-auto", "子代理", options=opts)

    assert broker.is_active(human_req.request_id)
    assert any(k == "permission_request" for k, _ in bridge._events)
    assert not auto_req.future.done()

    # 人工拒绝只影响 human_req，随后激活 auto_req 并自动以 automation 来源拒绝，绝不串来源
    res = bridge.respond_permission_option(human_req.request_id, "deny")
    assert res["ok"] is True
    assert human_req.future.result() == 1
    assert human_req.decision_source == "human"
    assert auto_req.future.done()
    assert auto_req.future.result() == 1
    assert auto_req.decision_source == "automation"


def test_hook_ask_override_and_boolean_compat_and_unknown_source(tmp_path, monkeypatch):
    import core.llm as llm
    from core.harness.tool_pipeline import ToolExecutionContext, ToolPipeline
    from core.permission_broker import PermissionBroker, PermissionOption
    from core.tool_protocol import ToolResult
    from core.tool_registry import ToolRegistry, ToolSpec

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(llm, "is_outside_workspace", lambda _p: False)
    registry = ToolRegistry([
        ToolSpec(
            name="write_file",
            description="write",
            input_schema={"type": "object", "properties": {"file_path": {"type": "string"}}},
            execute=lambda file_path="": ToolResult("ok"),
            mutates_files=True,
            requires_permission=False,
        )
    ])

    # 1) 未知来源 resolve (未传 decision_source) -> 操作未获批准，不冒充用户拒绝
    broker = PermissionBroker()
    broker.set_prompt_handlers(
        lambda req: broker.resolve_by_key(req.request_id, "deny"),
        lambda: None,
    )
    monkeypatch.setattr(llm, "permission_broker", broker)
    import gui_bridge as gb_mod

    monkeypatch.setattr(gb_mod, "permission_broker", broker)
    registry_perm = ToolRegistry([
        ToolSpec(
            name="write_file",
            description="write",
            input_schema={"type": "object", "properties": {"file_path": {"type": "string"}}},
            execute=lambda file_path="": ToolResult("ok"),
            mutates_files=True,
            requires_permission=True,
        )
    ])
    from core.permission_terminal import _pipeline_permission_checker

    ctx = ToolExecutionContext(
        event_callback=lambda *_a: None,
        parent_session="s1",
        parent_turn_id="t1",
        cancel_event=None,
        allow_subagents=True,
        permission_owner="t1",
        permission_source="主代理",
        permission_checker=_pipeline_permission_checker,
        registry=registry_perm,
        mcp_manager=object(),
    )
    res_unknown = ToolPipeline().execute_one(
        {"id": "c1", "function": {"name": "write_file", "arguments": '{"file_path":"a.txt"}'}},
        ctx,
    )
    assert "操作未获批准" in res_unknown["content"]
    assert "用户拒绝" not in res_unknown["content"]

    # 2) 布尔兼容入口返回 False -> 操作未获批准
    ctx_bool = ToolExecutionContext(
        event_callback=lambda *_a: None,
        parent_session="s1",
        parent_turn_id="t1",
        cancel_event=None,
        allow_subagents=True,
        permission_owner="t1",
        permission_source="主代理",
        permission_checker=lambda *_a, **_k: False,
        registry=registry_perm,
        mcp_manager=object(),
    )
    res_bool = ToolPipeline().execute_one(
        {"id": "c2", "function": {"name": "write_file", "arguments": '{"file_path":"a.txt"}'}},
        ctx_bool,
    )
    assert "操作未获批准" in res_bool["content"]
    assert "用户拒绝" not in res_bool["content"]

    # 3) Hook 二次确认被 automation 拒绝 -> 归因 automation，不冒充用户拒绝
    from types import SimpleNamespace

    monkeypatch.setattr(
        ToolPipeline,
        "_run_tool_hook",
        lambda self, decoded, context, stage, **kw: SimpleNamespace(
            block_requested=False,
            permission_override="ask" if stage == "PreToolUse" else None,
            block_reason="",
            additional_contexts=(),
        ),
    )
    auto_broker = PermissionBroker()
    auto_broker.set_prompt_handlers(
        lambda req: auto_broker.resolve_by_key(
            req.request_id, "deny", decision_source="automation"
        ),
        lambda: None,
    )
    monkeypatch.setattr(llm, "permission_broker", auto_broker)
    ctx_hook = ToolExecutionContext(
        event_callback=lambda *_a: None,
        parent_session="s1",
        parent_turn_id="t-hook",
        cancel_event=None,
        allow_subagents=True,
        permission_owner="t-hook",
        permission_source="主代理",
        permission_checker=lambda *_a, **_k: llm.AuthorizationResult(True, "normal_mutation_allow"),
        registry=registry,
        mcp_manager=object(),
    )
    res_hook = ToolPipeline().execute_one(
        {"id": "c3", "function": {"name": "write_file", "arguments": '{"file_path":"a.txt"}'}},
        ctx_hook,
    )
    assert "无人值守" in res_hook["content"]
    assert "用户拒绝" not in res_hook["content"]


def test_headless_denial_attributes_headless_and_cancels_ask_user():
    from core.permission_broker import CANCELLED_RESULT, PermissionBroker, PermissionOption
    from core.permission_terminal import PermissionOptionSelection, _wait_permission_option
    import core.llm as llm

    broker = PermissionBroker()
    from main import _make_headless_permission_handler

    handler = _make_headless_permission_handler(broker)
    broker.set_prompt_handlers(handler, lambda: None)

    orig = llm.permission_broker
    llm.permission_broker = broker
    try:
        sel = _wait_permission_option(
            "execute_command",
            {"command": "echo 1"},
            (PermissionOption("allow_once", "允许"), PermissionOption("deny", "拒绝")),
            event_callback=None,
            permission_owner="h1",
            parent_turn_id="h1",
            permission_source="主代理",
            cancel_event=None,
        )
        assert sel == "deny"
        assert isinstance(sel, PermissionOptionSelection)
        assert sel.decision_source == "headless"

        ask_req = broker.enqueue("ask_user", {"question": "q"}, "h2", "h2", "主代理", options=("A", "B"))
        assert ask_req.future.result() == CANCELLED_RESULT
    finally:
        llm.permission_broker = orig


def test_cancel_race_never_records_denial_source():
    from core.permission_broker import CANCELLED_RESULT, PermissionBroker, PermissionOption

    broker = PermissionBroker(activate_prompt=lambda _r: None)
    req = broker.enqueue(
        "execute_command",
        {"command": "echo 1"},
        "o-race",
        "t-race",
        "主代理",
        options=(PermissionOption("allow_once", "允许"), PermissionOption("deny", "拒绝")),
    )
    assert broker.cancel_turn("t-race") == 1
    assert req.future.result() == CANCELLED_RESULT
    assert req.decision_source is None
    assert broker.resolve_by_key(req.request_id, "deny", decision_source="automation") is False
    assert req.decision_source is None


def test_unavailable_interpreter_and_project_grant_in_accept_edits(tmp_path, monkeypatch):
    import core.app_context as app_context
    import core.llm as llm
    from core import permission_grants, permission_store
    from core.command_shell import CommandShellUnavailableError
    from core.harness.tool_pipeline import ToolExecutionContext, ToolPipeline
    from core.permission_broker import PermissionBroker
    from core.permission_terminal import _pipeline_permission_checker
    from core.tool_protocol import ToolResult
    from core.tool_registry import ToolRegistry, ToolSpec

    permission_grants._clear_all_for_tests()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(llm, "is_outside_workspace", lambda _p: False)

    # 1) 显式不可用解释器在无人值守 accept_edits 下仍被自动化拒绝（不执行），若授权后才报解释器不可用
    broker = PermissionBroker()
    broker.set_prompt_handlers(
        lambda req: broker.resolve_by_key(req.request_id, "deny", decision_source="automation"),
        lambda: None,
    )
    monkeypatch.setattr(llm, "permission_broker", broker)
    import gui_bridge as gb_mod

    monkeypatch.setattr(gb_mod, "permission_broker", broker)

    def _run_cmd(command, shell_id=""):
        if shell_id == "missing_shell":
            raise CommandShellUnavailableError("missing_shell 不可用")
        return ToolResult(f"ran:{command}")

    monkeypatch.setattr(
        permission_store,
        "project_rules",
        lambda *_a, **_k: {
            "commands": {("pytest",)},
            "write_files": set(),
            "edit_files": set(),
        },
    )
    registry = ToolRegistry([
        ToolSpec(
            name="execute_command",
            description="cmd",
            input_schema={"type": "object", "properties": {"command": {"type": "string"}, "shell_id": {"type": "string"}}},
            execute=_run_cmd,
        )
    ])
    ctx = ToolExecutionContext(
        event_callback=lambda *_a: None,
        parent_session="s-proj",
        parent_turn_id="t-proj",
        cancel_event=None,
        allow_subagents=True,
        permission_owner="t-proj",
        permission_source="主代理",
        permission_checker=_pipeline_permission_checker,
        registry=registry,
        mcp_manager=object(),
    )
    with app_context.permission_mode_scope("accept_edits"):
        denied_missing = ToolPipeline().execute_one(
            {"id": "c-miss", "function": {"name": "execute_command", "arguments": '{"command":"git push origin dev","shell_id":"missing_shell"}'}},
            ctx,
        )
        assert "无人值守" in denied_missing["content"]
        assert "解释器" in denied_missing["content"]

        # 2) 项目白名单授权命令（无 shell_id）在 accept_edits 下直接放行
        ok_proj = ToolPipeline().execute_one(
            {"id": "c-proj", "function": {"name": "execute_command", "arguments": '{"command":"pytest -q"}'}},
            ctx,
        )
        assert ok_proj["content"] == "ran:pytest -q"
    permission_grants._clear_all_for_tests()


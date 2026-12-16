from __future__ import annotations

import json
import threading
from types import SimpleNamespace as NS
from unittest.mock import patch

import pytest

from core.harness.progress_guard import FailureWindow


def test_alternating_failures():
    window = FailureWindow()
    actions = [window.observe(("cmd", e), revision=1) for e in "AB" * 6]
    assert "pivot" in actions[:6]
    assert "stop" in actions
    assert window.observe(("cmd", "A"), revision=2) == "continue"


def test_abc_cycle_timing_noise_and_shrink_or_read_break():
    from core.harness.progress_guard import normalize_failure_signature

    # A/B/C 三元短周期第 9 步提示换法，12 步止损
    w_abc = FailureWindow()
    acts = [w_abc.observe(("cmd", c), revision=1) for c in "ABC" * 4]
    assert acts[8] == "pivot"
    assert acts[-1] == "stop"

    # 只变耗时/临时路径/时间戳 -> 归一化到同签名
    sig1 = normalize_failure_signature(
        "execute_command",
        '{"command":"pytest -q"}',
        "🚨 pytest failed at 2026-12-14 10:00:01 in 1.23s at C:\\Temp\\pytest-of-u\\pytest-12\\t0\\a.py:42",
    )
    sig2 = normalize_failure_signature(
        "execute_command",
        '{"command":"pytest -q"}',
        "🚨 pytest failed at 2026-12-14 10:00:09 in 4.56s at C:\\Temp\\pytest-of-u\\pytest-99\\t0\\a.py:42",
    )
    assert sig1 == sig2

    # 不同根因 / 不同退出码 / 不同文件名不混为同签名
    sig_other = normalize_failure_signature(
        "execute_command",
        '{"command":"pytest -q"}',
        "🚨 pytest failed: AssertionError in b.py:10 (退出码 2)",
    )
    assert sig1 != sig_other

    # 失败集合严格缩小 -> 解除周期
    w_shrink = FailureWindow()
    for _ in range(2):
        assert w_shrink.observe(("pytest", "fail"), revision=1, failure_set=frozenset({"t1", "t2", "t3"})) == "continue"
    assert w_shrink.observe(("pytest", "fail"), revision=1, failure_set=frozenset({"t1", "t2"})) == "continue"
    assert w_shrink.observe(("pytest", "fail"), revision=1, failure_set=frozenset({"t1"})) == "continue"

    # 读到新目标 -> 解除短周期
    w_read = FailureWindow()
    for e in "ABAB":
        w_read.observe(("cmd", e), revision=1)
    assert w_read.observe(("cmd", "A"), revision=1, new_read=True) == "continue"


def test_background_tasks_fingerprint_scoped_to_session_and_turn(tmp_path, monkeypatch):
    import sys
    from core import task_manager as tm

    logs_dir = tmp_path / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(tm, "LOG_DIR", str(logs_dir))
    monkeypatch.setattr(tm, "TASK_DB_PATH", str(tmp_path / "tasks.json"))
    monkeypatch.setattr(tm, "_LOADED", True)
    monkeypatch.setattr(tm, "ACTIVE_TASKS", {})

    tid_other = tm.start_background_task(
        f'"{sys.executable}" -c "import time; time.sleep(0.05)"',
        session_id="other-session",
        turn_id="other-turn",
    )
    def _wait_terminal(tid: str) -> None:
        snap = tm.wait_task_change(tid, after_revision=0, timeout_seconds=5)
        while snap is not None and not snap.terminal:
            snap = tm.wait_task_change(tid, after_revision=snap.revision, timeout_seconds=5)

    try:
        fp_mine_before = tm.background_tasks_fingerprint(session_id="my-session", turn_id="my-turn")
        # 等待 other-session 任务结束，不应影响 my-session 的进展指纹
        _wait_terminal(tid_other)
        fp_mine_after = tm.background_tasks_fingerprint(session_id="my-session", turn_id="my-turn")
        assert fp_mine_before == fp_mine_after

        # 空归属任务保守处理：不计入具名会话进度
        tid_anon = tm.start_background_task(
            f'"{sys.executable}" -c "print(\'anon\')"',
            session_id="",
            turn_id="",
        )
        _wait_terminal(tid_anon)
        fp_mine_after_anon = tm.background_tasks_fingerprint(session_id="my-session", turn_id="my-turn")
        assert fp_mine_before == fp_mine_after_anon
    finally:
        for tid in list(tm.ACTIVE_TASKS):
            tm.kill_background_task(tid)


def _chunk(content: str = "", tool_calls=None):
    return iter([
        NS(
            choices=[
                NS(
                    delta=NS(
                        content=content,
                        reasoning_content="",
                        tool_calls=tool_calls,
                        provider_specific_fields=None,
                    )
                )
            ],
            usage=None,
        )
    ])


def _tc(call_id: str, name: str, args: dict):
    return [
        NS(
            index=0,
            id=call_id,
            function=NS(name=name, arguments=json.dumps(args, ensure_ascii=False)),
        )
    ]


def test_r5_alternating_ab_failures_pivot_and_stop_without_jev(tmp_path, monkeypatch):
    import core.app_context as app_context
    import core.llm as llm
    from core.tool_protocol import ToolResult
    from core.tool_registry import ToolRegistry, ToolSpec

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(llm, "is_outside_workspace", lambda _p: False)

    counter = {"n": 0}

    def run_cmd(command):
        idx = counter["n"]
        counter["n"] += 1
        err_kind = "A" if idx % 2 == 0 else "B"
        return ToolResult(
            f"🚨 pytest failed: {err_kind}",
            is_error=True,
            metadata={"execution": "finished", "exit_code": 1},
        )

    registry = ToolRegistry([
        ToolSpec(
            name="execute_command",
            description="cmd",
            input_schema={"type": "object", "properties": {"command": {"type": "string"}}},
            execute=run_cmd,
        )
    ])
    monkeypatch.setattr(llm, "tool_registry", registry)
    responses = [
        _chunk(tool_calls=_tc(f"c{i}", "execute_command", {"command": "pytest -q"}))
        for i in range(20)
    ]
    msgs = [{"role": "user", "content": "修好测试"}]
    with app_context.permission_mode_scope("full"):
        with (
            patch.object(llm, "completion", side_effect=responses) as m,
            patch("core.task_decision_hooks.decide_loop_intervention", return_value=None),
        ):
            events = list(
                llm.chat_with_model_events(
                    "fake-model",
                    "fake-key",
                    msgs,
                    persist=False,
                    turn_id="t-r5",
                    consume_background_notifications=False,
                )
            )
    # 先在第 6 步提示换法，第 12 步止损（绝不跑满 20 步）
    assert m.call_count <= 13
    assert any(e.kind == "error" for e in events)
    assert any(
        m.get("role") == "user" and "纠偏" in str(m.get("content") or "")
        for m in msgs
    )


def test_readonly_exploration_and_permission_denied_not_misclassified(tmp_path, monkeypatch):
    import core.app_context as app_context
    import core.llm as llm
    from core.permission_broker import PermissionBroker, PermissionOption
    from core.tool_protocol import ToolResult
    from core.tool_registry import ToolRegistry, ToolSpec

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(llm, "is_outside_workspace", lambda _p: False)
    for i in range(15):
        (tmp_path / f"f{i}.py").write_text(f"v = {i}\n", encoding="utf-8")

    # 1) 长只读探索不被误杀
    registry = ToolRegistry([
        ToolSpec(
            name="read_file",
            description="read",
            input_schema={"type": "object", "properties": {"file_path": {"type": "string"}}},
            execute=lambda file_path: ToolResult((tmp_path / file_path).read_text(encoding="utf-8")),
            read_only=True,
            requires_permission=False,
        )
    ])
    monkeypatch.setattr(llm, "tool_registry", registry)
    responses = [
        _chunk(tool_calls=_tc(f"r{i}", "read_file", {"file_path": f"f{i}.py"}))
        for i in range(15)
    ] + [_chunk("阅读完毕。")]
    with app_context.permission_mode_scope("full"):
        with patch.object(llm, "completion", side_effect=responses) as m:
            events = list(
                llm.chat_with_model_events(
                    "fake-model",
                    "fake-key",
                    [{"role": "user", "content": "读这些文件"}],
                    persist=False,
                    turn_id="t-explore",
                    consume_background_notifications=False,
                )
            )
    assert m.call_count == 16
    assert not any(e.kind == "error" for e in events)

    # 2) 权限拒绝交给 T01，不进循环纠偏建议换法重试
    broker = PermissionBroker()
    broker.set_prompt_handlers(
        lambda req: broker.resolve_by_key(req.request_id, "deny", decision_source="automation"),
        lambda: None,
    )
    monkeypatch.setattr(llm, "permission_broker", broker)
    cmd_reg = ToolRegistry([
        ToolSpec(
            name="execute_command",
            description="cmd",
            input_schema={"type": "object", "properties": {"command": {"type": "string"}, "shell_id": {"type": "string"}}},
            execute=lambda command, shell_id="": ToolResult("ok"),
        )
    ])
    monkeypatch.setattr(llm, "tool_registry", cmd_reg)
    msgs_perm = [{"role": "user", "content": "跑命令"}]
    with app_context.permission_mode_scope("accept_edits"):
        with patch.object(
            llm,
            "completion",
            side_effect=[
                _chunk(tool_calls=_tc("p1", "execute_command", {"command": "Get-Date", "shell_id": "pwsh"})),
                _chunk(tool_calls=_tc("p2", "execute_command", {"command": "Get-Date", "shell_id": "pwsh"})),
                _chunk("受阻无法执行。"),
            ],
        ):
            list(
                llm.chat_with_model_events(
                    "fake-model",
                    "fake-key",
                    msgs_perm,
                    persist=False,
                    turn_id="t-perm-no-loop",
                    consume_background_notifications=False,
                )
            )
    assert not any(
        m.get("role") == "user" and "纠偏" in str(m.get("content") or "")
        for m in msgs_perm
    )

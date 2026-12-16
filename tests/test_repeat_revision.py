from __future__ import annotations

import json
import threading
from types import SimpleNamespace as NS
from unittest.mock import patch

import pytest

from core.harness.tool_pipeline import REPEAT_CALL_BLOCKED_TEXT, RepeatCallGuard


def test_verification_is_versioned():
    guard = RepeatCallGuard()
    args = '{"command":"pytest -q"}'
    for _ in range(2):
        guard.record("execute_command", args, ok=True, verification_revision=1)
    assert not guard.should_execute("execute_command", args, verification_revision=1)
    assert guard.should_execute("execute_command", args, verification_revision=2)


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


def _tc(call_id: str, name: str, args_json: str):
    return [
        NS(
            index=0,
            id=call_id,
            function=NS(name=name, arguments=args_json),
        )
    ]


def test_r4_three_effective_edits_allow_three_verifications(tmp_path, monkeypatch):
    import core.app_context as app_context
    import core.llm as llm
    from core.tool_protocol import ToolResult
    from core.tool_registry import ToolRegistry, ToolSpec

    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.py").write_text("same", encoding="utf-8")
    monkeypatch.setattr(llm, "is_outside_workspace", lambda _p: False)

    test_runs: list[str] = []
    registry = ToolRegistry([
        ToolSpec(
            name="write_file",
            description="write",
            input_schema={"type": "object", "properties": {"file_path": {"type": "string"}, "content": {"type": "string"}}},
            execute=lambda file_path, content="": (
                (tmp_path / file_path).write_text(content, encoding="utf-8"),
                ToolResult("written", metadata={"mutated": True}),
            )[1],
            mutates_files=True,
        ),
        ToolSpec(
            name="execute_command",
            description="cmd",
            input_schema={"type": "object", "properties": {"command": {"type": "string"}}},
            execute=lambda command: (
                test_runs.append(command),
                ToolResult("3 passed", metadata={"execution": "finished", "exit_code": 0}),
            )[1],
        ),
    ])
    monkeypatch.setattr(llm, "tool_registry", registry)

    responses = [
        _chunk(tool_calls=_tc("w1", "write_file", json.dumps({"file_path": "a.py", "content": "v1"}))),
        _chunk(tool_calls=_tc("t1", "execute_command", json.dumps({"command": "pytest -q"}))),
        _chunk(tool_calls=_tc("w2", "write_file", json.dumps({"file_path": "a.py", "content": "v2"}))),
        _chunk(tool_calls=_tc("t2", "execute_command", json.dumps({"command": "pytest -q"}))),
        _chunk(tool_calls=_tc("w3", "write_file", json.dumps({"file_path": "a.py", "content": "v3"}))),
        _chunk(tool_calls=_tc("t3", "execute_command", json.dumps({"command": "pytest -q"}))),
        _chunk("all tests passed"),
    ]
    msgs = [{"role": "user", "content": "三轮修改与复测"}]
    with app_context.permission_mode_scope("full"):
        with patch.object(llm, "completion", side_effect=responses) as m:
            list(
                llm.chat_with_model_events(
                    "fake-model",
                    "fake-key",
                    msgs,
                    persist=False,
                    turn_id="t-r4",
                    consume_background_notifications=False,
                )
            )
    assert len(test_runs) == 3
    assert m.call_count == 7
    assert not any(
        REPEAT_CALL_BLOCKED_TEXT in str(msg.get("content") or "")
        for msg in msgs
        if msg.get("role") == "tool"
    )


def test_same_revision_blocks_third_identical_or_reordered_or_noop_write(tmp_path, monkeypatch):
    import core.app_context as app_context
    import core.llm as llm
    from core.tool_protocol import ToolResult
    from core.tool_registry import ToolRegistry, ToolSpec

    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.py").write_text("same", encoding="utf-8")
    monkeypatch.setattr(llm, "is_outside_workspace", lambda _p: False)

    test_runs: list[str] = []
    registry = ToolRegistry([
        ToolSpec(
            name="write_file",
            description="write",
            input_schema={"type": "object", "properties": {"file_path": {"type": "string"}, "content": {"type": "string"}}},
            execute=lambda file_path, content="": ToolResult("unchanged", metadata={"mutated": False}),
            mutates_files=True,
        ),
        ToolSpec(
            name="execute_command",
            description="cmd",
            input_schema={"type": "object", "properties": {"command": {"type": "string"}, "timeout_seconds": {"type": "integer"}}},
            execute=lambda command, timeout_seconds=30: (
                test_runs.append(command),
                ToolResult("3 passed", metadata={"execution": "finished", "exit_code": 0}),
            )[1],
        ),
    ])
    monkeypatch.setattr(llm, "tool_registry", registry)

    # 无效写入（mutated=False）+ 换参数顺序（同规范签名）第三次仍应被拦
    responses = [
        _chunk(tool_calls=_tc("t1", "execute_command", '{"command":"pytest -q","timeout_seconds":30}')),
        _chunk(tool_calls=_tc("w1", "write_file", '{"file_path":"a.py","content":"same"}')),
        _chunk(tool_calls=_tc("t2", "execute_command", '{"timeout_seconds":30,"command":"pytest -q"}')),
        _chunk(tool_calls=_tc("t3", "execute_command", '{"command":"pytest -q","timeout_seconds":30}')),
        _chunk("已完成"),
    ]
    msgs = [{"role": "user", "content": "同版本重复"}]
    with app_context.permission_mode_scope("full"):
        with patch.object(llm, "completion", side_effect=responses):
            list(
                llm.chat_with_model_events(
                    "fake-model",
                    "fake-key",
                    msgs,
                    persist=False,
                    turn_id="t-same-rev",
                    consume_background_notifications=False,
                )
            )
    assert len(test_runs) == 2
    tool_msgs = [m["content"] for m in msgs if m.get("role") == "tool"]
    assert any(REPEAT_CALL_BLOCKED_TEXT in content for content in tool_msgs)


def test_denied_and_error_calls_do_not_consume_repeat_budget_and_cancel_stops(tmp_path, monkeypatch):
    import core.app_context as app_context
    import core.llm as llm
    from core.tool_protocol import ToolResult
    from core.tool_registry import ToolRegistry, ToolSpec

    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.py").write_text("same", encoding="utf-8")
    monkeypatch.setattr(llm, "is_outside_workspace", lambda _p: False)

    calls = []
    registry = ToolRegistry([
        ToolSpec(
            name="execute_command",
            description="cmd",
            input_schema={"type": "object", "properties": {"command": {"type": "string"}}},
            execute=lambda command: (
                calls.append(command),
                ToolResult("🚨 failed", is_error=True, metadata={"execution": "finished", "exit_code": 1}),
            )[1],
        ),
    ])
    monkeypatch.setattr(llm, "tool_registry", registry)
    responses = [
        _chunk(tool_calls=_tc("f1", "execute_command", '{"command":"pytest -q"}')),
        _chunk(tool_calls=_tc("f2", "execute_command", '{"command":"pytest -q"}')),
        _chunk(tool_calls=_tc("f3", "execute_command", '{"command":"pytest -q"}')),
        _chunk("测试未通过。"),
    ]
    msgs = [{"role": "user", "content": "连续失败"}]
    with app_context.permission_mode_scope("full"):
        with patch.object(llm, "completion", side_effect=responses):
            list(
                llm.chat_with_model_events(
                    "fake-model",
                    "fake-key",
                    msgs,
                    persist=False,
                    turn_id="t-err-repeat",
                    consume_background_notifications=False,
                )
            )
    assert len(calls) == 3

    # 取消事件在执行前中断（抛出 KeyboardInterrupt 终止当前回合）
    cancel_evt = threading.Event()
    cancel_evt.set()
    with app_context.permission_mode_scope("full"):
        with patch.object(llm, "completion", side_effect=[_chunk("x")]):
            with pytest.raises(KeyboardInterrupt):
                list(
                    llm.chat_with_model_events(
                        "fake-model",
                        "fake-key",
                        [{"role": "user", "content": "hi"}],
                        persist=False,
                        turn_id="t-cancel",
                        cancel_event=cancel_evt,
                        consume_background_notifications=False,
                    )
                )

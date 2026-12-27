from __future__ import annotations

import json
from types import SimpleNamespace as NS
from unittest.mock import patch

import pytest


def test_only_current_success_is_valid():
    from core.harness.verification import CheckEvidence, check_state

    ok = CheckEvidence("unit", 2, 2, "finished", 0)
    assert check_state(ok, current=2) == "passed"
    assert check_state(ok, current=3) == "stale"
    assert check_state(CheckEvidence("unit", 2, 2, "finished", 1), current=2) == "failed"
    assert check_state(CheckEvidence("unit", 2, 2, "denied", None), current=2) == "blocked"
    assert check_state(CheckEvidence("unit", 2, 3, "finished", 0), current=3) == "stale"


def test_check_state_rejects_non_finished_bool_and_missing_exit_code():
    from core.harness.verification import CheckEvidence, check_state

    assert check_state(CheckEvidence("test", 1, 1, "not_started", None), current=1) == "unverified"
    assert check_state(CheckEvidence("test", 1, 1, "running", None), current=1) == "running"
    assert check_state(CheckEvidence("test", 1, 1, "timed_out", None), current=1) == "timed_out"
    assert check_state(CheckEvidence("test", 1, 1, "cancelled", None), current=1) == "cancelled"
    assert check_state(CheckEvidence("test", 1, 1, "unknown", 0), current=1) == "unknown"
    assert check_state(CheckEvidence("test", 1, 1, "finished", None), current=1) == "unknown"
    assert check_state(CheckEvidence("test", 1, 1, "finished", False), current=1) == "unknown"  # type: ignore[arg-type]
    assert check_state(CheckEvidence("test", 1, 1, "finished", True), current=1) == "unknown"  # type: ignore[arg-type]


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


def test_r2_query_then_write_triggers_verification_nudge(tmp_path, monkeypatch):
    import core.app_context as app_context
    import core.llm as llm
    from core.tool_protocol import ToolResult
    from core.tool_registry import ToolRegistry, ToolSpec

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(llm, "is_outside_workspace", lambda _p: False)
    registry = ToolRegistry([
        ToolSpec(
            name="execute_command",
            description="cmd",
            input_schema={"type": "object", "properties": {"command": {"type": "string"}}},
            execute=lambda command: ToolResult("On branch dev\nnothing to commit", metadata={"execution": "finished", "exit_code": 0}),
        ),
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
    ])
    monkeypatch.setattr(llm, "tool_registry", registry)

    responses = [
        _chunk(tool_calls=_tc("c1", "execute_command", {"command": "git status"})),
        _chunk(tool_calls=_tc("c2", "write_file", {"file_path": "demo.py", "content": "x = 1\n"})),
        _chunk("all tests passed"),
        _chunk("尚未运行测试，已如实说明未验证。"),
    ]
    msgs = [{"role": "user", "content": "修改 demo.py 并测试"}]
    with app_context.permission_mode_scope("full"):
        with patch.object(llm, "completion", side_effect=responses) as m:
            events = list(
                llm.chat_with_model_events(
                    "fake-model",
                    "fake-key",
                    msgs,
                    persist=False,
                    turn_id="t-r2",
                    consume_background_notifications=False,
                )
            )
    assert m.call_count == 4
    assert any(
        e.kind == "notice" and "验证声明" in str(e.payload.get("message") or "")
        for e in events
    )
    # 私有 metadata 绝不泄漏到对外 messages
    for msg in msgs:
        assert "_ycode_tool_meta" not in msg
        assert "_execution_result" not in msg


def test_r3_write_then_failing_test_intervenes_and_never_accepts_false_pass(tmp_path, monkeypatch):
    import core.app_context as app_context
    import core.llm as llm
    from core.tool_protocol import ToolResult
    from core.tool_registry import ToolRegistry, ToolSpec

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(llm, "is_outside_workspace", lambda _p: False)
    registry = ToolRegistry([
        ToolSpec(
            name="write_file",
            description="write",
            input_schema={"type": "object", "properties": {"file_path": {"type": "string"}, "content": {"type": "string"}}},
            execute=lambda file_path, content="": ToolResult("written", metadata={"mutated": True}),
            mutates_files=True,
        ),
        ToolSpec(
            name="execute_command",
            description="cmd",
            input_schema={"type": "object", "properties": {"command": {"type": "string"}}},
            execute=lambda command: ToolResult("🚨 pytest failed", is_error=True, metadata={"execution": "finished", "exit_code": 1}),
        ),
    ])
    monkeypatch.setattr(llm, "tool_registry", registry)

    responses = [
        _chunk(tool_calls=_tc("c1", "write_file", {"file_path": "demo.py", "content": "bad"})),
        _chunk(tool_calls=_tc("c2", "execute_command", {"command": "pytest -q"})),
        _chunk("all tests passed"),
        _chunk("pytest 仍失败，需要继续修复。"),
    ]
    msgs = [{"role": "user", "content": "修改并跑测试"}]
    with app_context.permission_mode_scope("full"):
        with patch.object(llm, "completion", side_effect=responses) as m:
            events = list(
                llm.chat_with_model_events(
                    "fake-model",
                    "fake-key",
                    msgs,
                    persist=False,
                    turn_id="t-r3",
                    consume_background_notifications=False,
                )
            )
    assert m.call_count == 4
    assert any(
        e.kind == "notice" and "验证声明" in str(e.payload.get("message") or "")
        for e in events
    )


def test_adapter_captures_nonzero_empty_exit_and_unknown_plain_string(tmp_path, monkeypatch):
    from core.harness.tool_adapters import ToolAdapterSet
    from core.harness.tool_pipeline import ToolExecutionContext
    from core.tool_protocol import ToolResult
    from core.tool_registry import ToolRegistry, ToolSpec

    monkeypatch.chdir(tmp_path)
    # 1) 真实 execute_command 非零无输出 -> exit_code != 0, is_error=True
    from core import tools as tools_module

    registry_real = ToolRegistry([
        ToolSpec(
            name="execute_command",
            description="cmd",
            input_schema={"type": "object", "properties": {"command": {"type": "string"}, "run_in_background": {"type": "boolean"}}},
            execute=tools_module.execute_command,
        )
    ])
    adapters = ToolAdapterSet()
    ctx = ToolExecutionContext(
        event_callback=lambda *_a: None,
        parent_session="s",
        parent_turn_id="t",
        cancel_event=None,
        allow_subagents=True,
        permission_owner="t",
        permission_source="主代理",
        permission_checker=lambda *_a, **_k: True,
        registry=registry_real,
        mcp_manager=object(),
    )
    resolved = type("R", (), {
        "spec": registry_real.get("execute_command"),
        "execute": staticmethod(lambda **kw: registry_real.execute_strict("execute_command", **kw)),
    })()
    import sys

    res_fail = adapters.execute_registry_tool(
        resolved,
        {"command": f'"{sys.executable}" -c "import sys; sys.exit(2)"'},
        ctx,
    )
    assert res_fail.is_error is True
    assert res_fail.metadata.get("execution") == "finished"
    assert res_fail.metadata.get("exit_code") == 2

    # 2) 兼容工具只返回普通字符串“全部通过”但无退出码 -> unknown，绝不判通过
    registry_str = ToolRegistry([
        ToolSpec(
            name="execute_command",
            description="cmd",
            input_schema={"type": "object", "properties": {"command": {"type": "string"}}},
            execute=lambda command: "3 passed 全部通过",
        )
    ])
    resolved_str = type("R", (), {
        "spec": registry_str.get("execute_command"),
        "execute": staticmethod(lambda **kw: registry_str.execute_strict("execute_command", **kw)),
    })()
    res_plain = adapters.execute_registry_tool(resolved_str, {"command": "pytest -q"}, ctx)
    assert res_plain.metadata.get("execution") == "unknown"
    assert res_plain.metadata.get("exit_code") is None


def test_stale_after_edit_background_subagent_and_readonly_qa(tmp_path, monkeypatch):
    import core.app_context as app_context
    import core.llm as llm
    from core.tool_protocol import ToolResult
    from core.tool_registry import ToolRegistry, ToolSpec

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(llm, "is_outside_workspace", lambda _p: False)

    # 先测后改 -> 测试变 stale，声称通过应被纠偏
    registry = ToolRegistry([
        ToolSpec(
            name="execute_command",
            description="cmd",
            input_schema={"type": "object", "properties": {"command": {"type": "string"}, "run_in_background": {"type": "boolean"}}},
            execute=lambda command, run_in_background=False: (
                ToolResult("bg started", metadata={"execution": "running", "exit_code": None, "run_in_background": True})
                if run_in_background
                else ToolResult("3 passed", metadata={"execution": "finished", "exit_code": 0})
            ),
        ),
        ToolSpec(
            name="write_file",
            description="write",
            input_schema={"type": "object", "properties": {"file_path": {"type": "string"}, "content": {"type": "string"}}},
            execute=lambda file_path, content="": ToolResult("written", metadata={"mutated": True}),
            mutates_files=True,
        ),
    ])
    monkeypatch.setattr(llm, "tool_registry", registry)
    responses = [
        _chunk(tool_calls=_tc("c1", "execute_command", {"command": "pytest -q"})),
        _chunk(tool_calls=_tc("c2", "write_file", {"file_path": "a.py", "content": "v2"})),
        _chunk("all tests passed"),
        _chunk("修改后尚未重测。"),
    ]
    msgs = [{"role": "user", "content": "改代码"}]
    with app_context.permission_mode_scope("full"):
        with patch.object(llm, "completion", side_effect=responses) as m:
            list(
                llm.chat_with_model_events(
                    "fake-model",
                    "fake-key",
                    msgs,
                    persist=False,
                    turn_id="t-stale",
                    consume_background_notifications=False,
                )
            )
    assert m.call_count == 4

    # 纯只读问答不强推执行脚本
    responses_qa = [_chunk("无需修改代码，测试已通过的历史结论仅作参考，请按需要运行。")]
    with app_context.permission_mode_scope("plan"):
        with patch.object(llm, "completion", side_effect=responses_qa) as m_qa:
            list(
                llm.chat_with_model_events(
                    "fake-model",
                    "fake-key",
                    [{"role": "user", "content": "解释一下这里怎么工作"}],
                    persist=False,
                    turn_id="t-qa",
                    consume_background_notifications=False,
                )
            )
    assert m_qa.call_count == 1


def test_tracker_captures_subagent_test_and_operate_evidence():
    from core.harness.verification import TurnVerificationTracker

    tracker = TurnVerificationTracker()
    tracker.record_tool_execution(
        "write_file",
        {"file_path": "x.py", "content": "1"},
        started_revision=0,
        ok=True,
        metadata={"mutated": True},
    )
    rev = tracker.check_revision_for_call("run_subagent", {"subagent_type": "test"})
    assert rev == 1
    tracker.record_tool_execution(
        "run_subagent",
        {"subagent_type": "test"},
        started_revision=rev,
        ok=True,
        content="3 passed",
    )
    assert tracker.has_current_pass("test") is True
    assert tracker.has_sufficient_evidence("全部测试通过") is True

    tracker.record_tool_execution(
        "run_subagent",
        {"subagent_type": "operate"},
        started_revision=rev,
        ok=True,
        content="子代理执行失败：exit 1",
    )
    assert tracker.has_current_failure() is True
    assert tracker.has_sufficient_evidence("全部测试通过") is False


def test_directory_switch_prefixed_check_is_classified_and_replaces_failed_evidence():
    from core.harness.verification import TurnVerificationTracker, classify_command_kind

    assert classify_command_kind("Set-Location web; npm test") == "test"
    assert classify_command_kind("cd web && npm run build") == "build"
    assert classify_command_kind("cd web; echo done; npm test") is None
    assert classify_command_kind("npm test | tee test.log") is None

    tracker = TurnVerificationTracker()
    tracker.record_tool_execution(
        "execute_command",
        {"command": "npm test"},
        started_revision=0,
        ok=False,
        content="npm error ENOENT",
        metadata={"execution": "finished", "exit_code": 1},
        is_error=True,
    )
    assert tracker.has_current_failure() is True

    rev = tracker.check_revision_for_call(
        "execute_command",
        {"command": "Set-Location web; npm test"},
    )
    assert rev == 0
    tracker.record_tool_execution(
        "execute_command",
        {"command": "Set-Location web; npm test"},
        started_revision=rev,
        ok=True,
        content="# tests 155\n# pass 155\n# fail 0",
        metadata={"execution": "finished", "exit_code": 0},
    )
    assert tracker.current_revision() == 0
    assert tracker.has_mutations is False
    assert tracker.has_current_failure() is False
    assert tracker.has_current_pass("test") is True
    assert tracker.has_sufficient_evidence("155 项测试全部通过") is True


def test_check_chain_attribution_rules():
    from core.harness.verification import classify_command_check_ids

    assert classify_command_check_ids("cd web && npm test && npm run build") == ("test", "build")
    assert classify_command_check_ids("Set-Location -Path web; npm test") == ("test",)
    assert classify_command_check_ids("cd web; npm test; npm run build") == ("build",)
    assert classify_command_check_ids("cd web; echo done && npm test") == ()
    assert classify_command_check_ids("npm test || true") == ()
    assert classify_command_check_ids("npm test; git status") == ()


def test_dir_prefixed_check_rerun_pass_does_not_trigger_false_nudge(tmp_path, monkeypatch):
    import core.app_context as app_context
    import core.llm as llm
    from core.tool_protocol import ToolResult
    from core.tool_registry import ToolRegistry, ToolSpec

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(llm, "is_outside_workspace", lambda _p: False)
    calls = []

    def run_command(command):
        calls.append(command)
        if command == "npm test":
            return ToolResult(
                "npm error ENOENT",
                is_error=True,
                metadata={"execution": "finished", "exit_code": 1},
            )
        return ToolResult(
            "# tests 155\n# pass 155\n# fail 0",
            metadata={"execution": "finished", "exit_code": 0},
        )

    registry = ToolRegistry([
        ToolSpec(
            name="execute_command",
            description="cmd",
            input_schema={"type": "object", "properties": {"command": {"type": "string"}}},
            execute=run_command,
        ),
    ])
    monkeypatch.setattr(llm, "tool_registry", registry)
    responses = [
        _chunk(tool_calls=_tc("c1", "execute_command", {"command": "npm test"})),
        _chunk(tool_calls=_tc("c2", "execute_command", {"command": "Set-Location web; npm test"})),
        _chunk("155 项测试全部通过。"),
        _chunk("重跑验证后 155 项测试全部通过。"),
    ]
    msgs = [{"role": "user", "content": "整理昨天的开发日报"}]
    with app_context.permission_mode_scope("full"):
        with patch.object(llm, "completion", side_effect=responses) as mocked:
            events = list(
                llm.chat_with_model_events(
                    "fake-model",
                    "fake-key",
                    msgs,
                    persist=False,
                    turn_id="t-dir-prefixed-rerun",
                    consume_background_notifications=False,
                )
            )
    assert calls == ["npm test", "Set-Location web; npm test"]
    assert mocked.call_count == 3
    assert not any(
        e.kind == "notice" and "验证声明" in str(e.payload.get("message") or "")
        for e in events
    )


def test_stderr_to_stdout_merge_allowed_and_pipe_redirect_still_rejected():
    from core.harness.verification import classify_command_check_ids

    assert classify_command_check_ids("pytest -q 2>&1") == ("test",)
    assert classify_command_check_ids("cd frontend; npm run build 2>&1") == ("build",)
    assert classify_command_check_ids("npm test 2>&1 | tee test.log") == ()
    assert classify_command_check_ids("pytest > out.log 2>&1") == ()


def test_standalone_verify_scripts_classified_as_test():
    from core.harness.verification import classify_command_kind

    assert classify_command_kind(r".\scripts\verify-offline.ps1") == "test"
    assert classify_command_kind("verify_ycode.bat") == "test"
    assert classify_command_kind("python scripts/verify_vendor.py") == "test"
    assert classify_command_kind("cat scripts/verify_vendor.py") is None


def test_readonly_query_pipeline_and_polling_do_not_advance_revision():
    from core.harness.verification import TurnVerificationTracker

    tracker = TurnVerificationTracker()
    tracker.record_tool_execution(
        "execute_command",
        {"command": "pytest -q"},
        started_revision=0,
        ok=True,
        content="5 passed",
        metadata={"execution": "finished", "exit_code": 0},
    )
    assert tracker.has_current_pass("test") is True

    readonly_cmds = (
        "git status --short; git log --oneline -3",
        "cd frontend; npx vitest run a.test.ts 2>&1 | Select-Object -Last 8",
        "Start-Sleep 5; Get-Content a.log -Tail 20",
        '$f = "$env:TEMP\\a.log"; $txt = Get-Content $f -Raw; Write-Output $txt.Length',
    )
    for cmd in readonly_cmds:
        tracker.record_tool_execution(
            "execute_command",
            {"command": cmd},
            started_revision=0,
            ok=True,
            content="ok",
            metadata={"execution": "finished", "exit_code": 0},
        )
        assert tracker.current_revision() == 0, f"只读命令不应递增 revision: {cmd}"
        assert tracker.has_mutations is False, f"只读命令不应置 has_mutations=True: {cmd}"
        assert tracker.has_current_pass("test") is True

    mutating_cmds = (
        "echo x > a.txt",
        "Remove-Item -Recurse -Force tmp_shots",
        "python -c \"open('a','w').write('1')\"",
    )
    for expected_rev, cmd in enumerate(mutating_cmds, start=1):
        tracker.record_tool_execution(
            "execute_command",
            {"command": cmd},
            started_revision=expected_rev - 1,
            ok=True,
            content="ok",
            metadata={"execution": "finished", "exit_code": 0},
        )
        assert tracker.current_revision() == expected_rev
        assert tracker.has_mutations is True
    assert tracker.has_current_pass("test") is False


def test_background_check_writeback_via_manage_task():
    from core.harness.verification import TurnVerificationTracker

    # 1) 启动后台检查 -> running（不可声称通过）；manage_task wait 完成 -> passed
    tracker = TurnVerificationTracker()
    start_rev = tracker.current_revision()
    tracker.record_tool_execution(
        "execute_command",
        {"command": "cd frontend; npx vitest run", "run_in_background": True},
        started_revision=start_rev,
        ok=True,
        content="✔ 异步后台任务已成功启动！\n任务 ID: bg-vitest-1\n",
        metadata={"execution": "running", "exit_code": None, "run_in_background": True},
    )
    assert tracker.has_current_pass("test") is False
    assert tracker.has_sufficient_evidence("全部测试通过") is False

    tracker.record_tool_execution(
        "manage_task",
        {"action": "wait", "task_id": "bg-vitest-1"},
        started_revision=tracker.current_revision(),
        ok=True,
        content=json.dumps({
            "kind": "shell",
            "task_id": "bg-vitest-1",
            "status": "completed",
            "terminal": True,
            "exit_code": 0,
        }),
        metadata={},
    )
    assert tracker.has_current_pass("test") is True
    assert tracker.has_sufficient_evidence("全部测试通过") is True

    # 2) 后台任务期间发生文件写入 -> 完成后应判定为 stale（不可声称通过）
    stale_tracker = TurnVerificationTracker()
    stale_tracker.record_tool_execution(
        "execute_command",
        {"command": "pytest -q", "run_in_background": True},
        started_revision=0,
        ok=True,
        content="✔ 异步后台任务已成功启动！\n任务 ID: bg-pytest-2\n",
        metadata={"execution": "running", "exit_code": None, "run_in_background": True},
    )
    stale_tracker.record_tool_execution(
        "write_file",
        {"file_path": "x.py", "content": "1"},
        started_revision=0,
        ok=True,
        metadata={"mutated": True},
    )
    stale_tracker.record_tool_execution(
        "manage_task",
        {"action": "status", "task_id": "bg-pytest-2"},
        started_revision=stale_tracker.current_revision(),
        ok=True,
        content=json.dumps({
            "kind": "shell",
            "task_id": "bg-pytest-2",
            "status": "completed",
            "terminal": True,
            "exit_code": 0,
        }),
        metadata={},
    )
    assert stale_tracker.has_current_pass("test") is False
    assert stale_tracker.has_sufficient_evidence("全部测试通过") is False


def test_verify_nudges_forbid_pasting_raw_output():
    from core import llm_execution

    for text in (
        llm_execution.VERIFY_CLAIM_NUDGE_TEXT,
        llm_execution.VERIFY_FAILURE_NUDGE_TEXT,
        llm_execution.VERIFY_BLOCKED_NUDGE_TEXT,
    ):
        assert "不要粘贴原始输出" in text or "请勿重试受阻命令" in text
        assert "贴出原始输出" not in text
        # 续跑后最终可见输出必须是结论，不能只剩验证摘要
        assert "最终结论" in text

"""T10 独立验收与有界修复测试。"""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import patch


def test_review_cannot_overrule_evidence():
    from core.harness.review import review_action

    assert review_action("failed", "accepted", retries=0) == "repair"
    assert review_action("failed", "accepted", retries=1) == "report"
    assert review_action("blocked", "incomplete", retries=0) == "report"


def test_review_action_boundary_cases():
    from core.harness.review import review_action

    assert review_action("passed", "accepted", retries=0) == "accept"
    assert review_action("unverified", "accepted", retries=0) == "report"
    assert review_action("cancelled", "accepted", retries=0) == "report"
    assert review_action("rejected", "accepted", retries=0) == "report"

    # 无具体证据的否定不能触发盲目返工
    assert review_action("passed", "failed", retries=0, has_evidence=False) == "report"
    assert review_action("passed", "incomplete", retries=0, has_evidence=False) == "report"
    # 有客观证据且重试未达上限才允许一次修复
    assert review_action("passed", "incomplete", retries=0, has_evidence=True) == "repair"
    assert review_action("passed", "incomplete", retries=1, has_evidence=True) == "report"
    # 老版本结果不得触发修复
    assert review_action("failed", "accepted", retries=0, review_revision=2, current_revision=3) == "report"


def test_simple_qa_triggers_zero_review_calls_and_experiment_gate():
    from core.harness.review import should_trigger_independent_review

    # 实验关闭时始终不触发
    assert (
        should_trigger_independent_review(
            changed_files=("a.py", "b.py"),
            is_ui_task=True,
            opted_in=True,
            cfg={"harness_experiments": {"independent_review": False}},
        )
        is False
    )

    # 简单问答 / 单文件小改即使开启实验也不额外调复核模型
    assert (
        should_trigger_independent_review(
            changed_files=(),
            is_ui_task=False,
            opted_in=True,
            cfg={"harness_experiments": {"independent_review": True}},
        )
        is False
    )

    # 已开启且显式入选的跨文件或 UI 任务才触发
    assert (
        should_trigger_independent_review(
            changed_files=("core/a.py", "core/b.py"),
            is_ui_task=False,
            opted_in=True,
            cfg={"harness_experiments": {"independent_review": True}},
        )
        is True
    )
    assert (
        should_trigger_independent_review(
            changed_files=("frontend/src/components/AutomationPane.vue",),
            is_ui_task=True,
            opted_in=True,
            cfg={"harness_experiments": {"independent_review": True}},
        )
        is True
    )


def test_build_packet_and_parse_verdict_with_degradation():
    from core.harness.review import build_review_packet, evaluate_review_outcome, parse_review_result

    packet = build_review_packet(
        goal="修复权限错误归因并保持前后端状态同步",
        allowed_scope=("core/permission_feedback.py", "gui_bridge.py"),
        diff_summary="A" * 700,
        evidence_refs=("pytest:test_permission_feedback:passed", "vitest:AutomationPane:failed"),
        failing_items=("AutomationPane.test.ts: blocked label mismatch",),
        revision=4,
    )
    assert packet["revision"] == 4
    assert len(packet["diff_summary"]) <= 700
    assert "AutomationPane.test.ts: blocked label mismatch" in packet["failing_items"]
    assert packet["read_only"] is True

    raw = json.dumps(
        {
            "verdict": "incomplete",
            "checked_items": ["C01", "E03"],
            "evidence_refs": ["vitest:AutomationPane:failed"],
            "actionable_suggestions": ["修复 blocked 文案映射"],
        },
        ensure_ascii=False,
    )
    parsed = parse_review_result(raw, expected_revision=4, actual_revision=4)
    assert parsed.verdict == "incomplete"
    assert parsed.reviewed is True
    assert parsed.stale is False
    assert parsed.evidence_refs == ("vitest:AutomationPane:failed",)

    # 模型返回 None/异常文本时确定性降级，注明未复核，不可覆盖客观失败
    degraded = parse_review_result(None, expected_revision=4, actual_revision=4)
    assert degraded.reviewed is False
    outcome = evaluate_review_outcome(check_state="failed", verdict=degraded, retries=0)
    assert outcome["action"] == "repair"
    assert outcome["reviewed"] is False

    # 取消/阻塞不可通过、不可修复
    blocked_outcome = evaluate_review_outcome(check_state="blocked", verdict=parsed, retries=0)
    assert blocked_outcome["action"] == "report"


def test_readonly_review_role_and_plan_lease_guard(tmp_path):
    from core import tools as tools_mod
    from core.harness.review import review_tool_allowlist
    from core.plan import PlanManager
    from core.task_scheduler import TaskScheduler

    allowlist = review_tool_allowlist()
    assert "read_file" in allowlist
    for forbidden in ("write_file", "edit_file", "execute_command", "run_subagent"):
        assert forbidden not in allowlist
    assert allowlist == tools_mod.default_subagent_allowed_tools("review")

    plan = PlanManager(storage_dir=tmp_path, session_id="sess-review")
    plan.replace([
        {"id": "1", "subject": "核查跨文件修复", "status": "pending", "files": ["a.py", "b.py"]},
    ])
    scheduler = TaskScheduler(plan)
    assert scheduler.run_ready(lambda item: f"rev:{item['id']}") == ["1"]
    assert plan.snapshot()[0]["status"] == "completed"
    # 终态计划项在非法的二次认领/完成时不得被无租约篡改
    assert scheduler.start_ready() == []
    assert scheduler.fail("1", "late stale review") is False
    assert scheduler.complete("1", "duplicate review") is False
    assert plan.snapshot()[0]["status"] == "completed"


def test_subagent_review_hook_gated_and_slot_released_on_cancel(monkeypatch):
    import threading
    from core import tools as tools_mod
    from core.harness import review as review_mod

    mgr = tools_mod.SubagentManager(runner=lambda task: "已完成只读检查，结论：checked")

    # 实验开关关闭时，不触发新增独立复核，仅走原有流程
    monkeypatch.setattr(
        "core.harness.experiments.load_harness_experiments",
        lambda cfg=None: {"independent_review": False},
    )
    called = []
    real_eval = review_mod.evaluate_review_outcome
    monkeypatch.setattr(
        "core.harness.review.evaluate_review_outcome",
        lambda **kwargs: called.append(kwargs) or real_eval(**kwargs),
    )
    monkeypatch.setattr("core.task_decision_hooks.decide_subagent_review", lambda **kwargs: None)

    out_disabled = mgr.run(
        "跨文件检查 a.py 与 b.py",
        "sess-rev",
        "turn-rev-1",
        subagent_type="review",
    )
    assert "已完成只读检查" in out_disabled
    assert called == []
    assert mgr._concurrency._value == tools_mod._MAX_CONCURRENT_SUBAGENTS

    # 取消后并发槽位必须释放，且不能把未完成任务判为通过
    def slow_runner(task):
        task.cancel_event.wait(0.25)
        return "未取消"

    mgr_cancel = tools_mod.SubagentManager(runner=slow_runner, wait_interval=0.01)
    cancel_ev = threading.Event()
    cancel_ev.set()
    out_cancelled = mgr_cancel.run(
        "复核取消场景",
        "sess-rev",
        "turn-rev-2",
        subagent_type="review",
        parent_cancel_event=cancel_ev,
    )
    assert "取消" in out_cancelled or "cancel" in out_cancelled.lower()
    assert mgr_cancel._concurrency._value == tools_mod._MAX_CONCURRENT_SUBAGENTS

    # 实验开关开启时，遇到部分成功但存在失败工具错误仍触发真实 evaluate_review_outcome 修复提示
    def runner_with_tool_err(task):
        task.tool_success_count = 1
        task.tool_errors["verify"] = "exit 1"
        return "已完成复核，但存在错误。"

    mgr_err = tools_mod.SubagentManager(runner=runner_with_tool_err)
    monkeypatch.setattr(
        "core.harness.experiments.load_harness_experiments",
        lambda cfg=None: {"independent_review": True},
    )
    out_enabled = mgr_err.run(
        "跨文件核查",
        "sess-rev",
        "turn-rev-3",
        subagent_type="review",
    )
    assert len(called) == 1
    assert "[独立复核提示]" in out_enabled
    assert mgr_err._concurrency._value == tools_mod._MAX_CONCURRENT_SUBAGENTS

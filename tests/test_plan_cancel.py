"""「取消计划」链路回归测试（plan_cancel_all / scheduler.cancel_all）。

锁死三个不变量：
1. 取消后计划必须被真正清空，计划门禁 ``has_pending_plan`` 才会解除。
   只把状态改成 cancelled 不够——门禁判定是「存在非 completed 项」，
   cancelled 依然满足，模型会继续被要求携带 plan_item_id。
2. 执行租约字段（execution_mode / takeover_* / handoff_* / owner）必须清空，
   否则残留的 takeover_required=True 会让 plan_resume_takeover 继续把已取消
   项当成可恢复接管项，计划等于没结束。
3. scheduler.cancel_all(reason) 的 reason 透传、条目回调摘除与暂停标记复位。

全部使用临时 PlanManager，绝不触碰真实会话数据。
"""

from __future__ import annotations

import pytest

from core.plan import (
    PlanManager,
    clear_plan_auto_continue_suppression,
    plan_auto_continue_suppressed,
    plan_cancel_all,
)
from core.task_scheduler import TaskScheduler


@pytest.fixture(autouse=True)
def _restore_auto_continue_suppression():
    """取消会写进程级「抑制自动续推」标记，测试后整体还原，避免污染其它用例。"""
    import core.plan as plan_module

    with plan_module._PLAN_AUTO_CONTINUE_LOCK:
        snapshot = set(plan_module._PLAN_AUTO_CONTINUE_SUPPRESSED)
    try:
        yield
    finally:
        with plan_module._PLAN_AUTO_CONTINUE_LOCK:
            plan_module._PLAN_AUTO_CONTINUE_SUPPRESSED.clear()
            plan_module._PLAN_AUTO_CONTINUE_SUPPRESSED.update(snapshot)


def _make_plan(tmp_path, session: str, monkeypatch):
    """造一套临时计划 + 调度器，并把模块级默认入口指向它。"""
    plan = PlanManager(storage_dir=tmp_path, session_id=session)
    scheduler = TaskScheduler(plan)
    monkeypatch.setattr(
        "core.task_scheduler.get_default_scheduler", lambda *args, **kwargs: scheduler
    )
    monkeypatch.setattr("core.plan.get_default_plan_manager", lambda: plan)
    return plan, scheduler


def test_cancel_all_marks_pending_cancelled_and_clears_plan(tmp_path, monkeypatch):
    plan, _scheduler = _make_plan(tmp_path, "cancel-basic", monkeypatch)
    plan.replace([
        {"id": "a", "subject": "探索代码", "status": "pending"},
        {"id": "b", "subject": "实施修改", "status": "pending"},
        {"id": "c", "subject": "回归验证", "status": "pending"},
    ])

    message = plan_cancel_all()

    assert plan.snapshot() == []
    assert "计划已清空" in message
    assert "3 项" in message


def test_cancel_all_clears_takeover_lease(tmp_path, monkeypatch):
    plan, _scheduler = _make_plan(tmp_path, "cancel-lease", monkeypatch)
    plan.replace([{"id": "item", "subject": "超时接管项"}])
    claimed = plan.transition_execution(
        "item",
        status="in_progress",
        execution_mode="main_takeover",
        takeover_required=True,
        takeover_turn_id="turn-1",
        takeover_sequence=7,
        handoff_task_id="subagent-abcd1234",
        handoff_reason="foreground timeout",
        owner="main:turn-1",
    )
    assert claimed is not None
    assert plan.snapshot()[0]["takeover_required"] is True
    assert plan.snapshot()[0]["takeover_turn_id"] == "turn-1"

    plan_cancel_all(clear_after=False)

    item = plan.snapshot()[0]
    assert item["status"] == "cancelled"
    assert item["execution_mode"] == ""
    assert item["takeover_turn_id"] == ""
    assert item["handoff_task_id"] == ""
    assert item["owner"] == ""
    assert item["takeover_required"] is False
    assert item["takeover_sequence"] == 0


def test_cancel_all_suppresses_auto_continue(tmp_path, monkeypatch):
    session = "cancel-suppress"
    plan, _scheduler = _make_plan(tmp_path, session, monkeypatch)
    plan.replace([{"id": "a", "subject": "待执行项", "status": "pending"}])
    assert not plan_auto_continue_suppressed(session)

    try:
        plan_cancel_all()
        assert plan_auto_continue_suppressed(session) is True
    finally:
        clear_plan_auto_continue_suppression(session)

    assert plan_auto_continue_suppressed(session) is False


def test_cancel_all_unlocks_plan_gate(tmp_path, monkeypatch):
    """最关键用例：cancelled 状态不解除门禁，只有真正清空才解除。"""
    from core.harness.tool_pipeline import has_pending_plan
    from core.plan import get_plan_route, set_current_plan_session

    session = "cancel-gate"
    plan, _scheduler = _make_plan(tmp_path, session, monkeypatch)
    plan.replace([{"id": "gate", "subject": "被门禁盯住的任务", "status": "pending"}])

    previous_route = get_plan_route()
    set_current_plan_session(session, storage_dir=str(tmp_path))
    try:
        assert has_pending_plan(session) is True

        # clear_after=False 只改状态：项变 cancelled，门禁依然生效
        plan_cancel_all(clear_after=False)
        assert plan.snapshot()[0]["status"] == "cancelled"
        assert has_pending_plan(session) is True

        # 真正清空后门禁解除
        plan_cancel_all()
        assert plan.snapshot() == []
        assert has_pending_plan(session) is False
    finally:
        set_current_plan_session(previous_route[0], storage_dir=previous_route[1])
        clear_plan_auto_continue_suppression(session)


def test_cancel_all_with_empty_plan(tmp_path, monkeypatch):
    plan, _scheduler = _make_plan(tmp_path, "cancel-empty", monkeypatch)
    assert plan.snapshot() == []

    message = plan_cancel_all()

    assert message == "当前没有计划项，无需取消。"
    assert plan.snapshot() == []


def test_cancel_all_emits_plan_updated(tmp_path, monkeypatch):
    plan, _scheduler = _make_plan(tmp_path, "cancel-event", monkeypatch)
    plan.replace([
        {"id": "a", "subject": "待执行一", "status": "pending"},
        {"id": "b", "subject": "待执行二", "status": "pending"},
    ])
    events: list[tuple[str, dict]] = []

    plan_cancel_all(event_callback=lambda kind, payload: events.append((kind, payload)))

    assert [kind for kind, _payload in events] == ["plan_updated"]
    payload = events[0][1]
    assert "items" in payload
    assert payload["items"] == []
    assert payload["live_only"] is True


def test_scheduler_cancel_all_accepts_reason(tmp_path):
    plan = PlanManager(storage_dir=tmp_path, session_id="scheduler-reason")
    plan.replace([
        {"id": "a", "subject": "正在执行"},
        {"id": "b", "subject": "已经完成", "status": "completed"},
    ])
    scheduler = TaskScheduler(plan)
    assert scheduler.start_item("a", event_callback=lambda *args: None) is True
    assert plan.snapshot()[0]["status"] == "in_progress"
    # 先证明条目回调确实被登记过，否则「取消后为空」的断言会形同虚设
    assert "a" in scheduler._item_callbacks
    scheduler.pause()
    assert scheduler.paused is True

    count = scheduler.cancel_all("自定义原因")

    assert count == 1
    item = next(candidate for candidate in plan.snapshot() if candidate["id"] == "a")
    assert item["status"] == "cancelled"
    assert "自定义原因" in item["error"]
    # 已取消项的条目回调必须摘除，暂停标记必须复位，否则取消后计划仍停在「已暂停」
    assert getattr(scheduler, "_item_callbacks", {}) == {}
    assert scheduler.paused is False
    # 已完成项不受影响
    done = next(candidate for candidate in plan.snapshot() if candidate["id"] == "b")
    assert done["status"] == "completed"

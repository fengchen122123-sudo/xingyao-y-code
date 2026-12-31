"""GUI 侧引导入口（/引导、/steer）与收件箱联动测试。"""

import threading

import pytest

from core import guidance as guidance_mod
from gui_bridge import ApiBridge


def _make_bridge(active=True):
    bridge = ApiBridge.__new__(ApiBridge)
    bridge._shutting_down = False
    bridge._current_session = "s1"
    bridge._turn_start_lock = threading.Lock()
    bridge._message_queues = {}
    bridge._active_turns = {}
    bridge._cancel_events = {}
    bridge._active_turn_ids = {"s1": "turn-1"}
    bridge._is_turn_active = lambda s: active
    events = []
    bridge.emit_event = lambda etype, payload: events.append((etype, payload))
    stopped = []
    bridge.stop_current_turn = lambda session="", **kw: stopped.append((session, kw))
    return bridge, events, stopped


@pytest.fixture(autouse=True)
def _clean_inbox():
    guidance_mod.guidance_inbox.reset("s1")
    yield
    guidance_mod.guidance_inbox.reset("s1")


def test_send_guidance_steer_enqueues_inbox():
    bridge, events, stopped = _make_bridge(active=True)

    res = bridge.send_guidance("改用环境变量")

    assert res["ok"] is True
    assert res["kind"] == "steer"
    assert res["seq"] == 1
    assert guidance_mod.guidance_inbox.has_pending("s1")
    assert stopped == []
    assert any(e[0] == "guidance_received" for e in events)


def test_send_guidance_stop_cancels_and_prepends_queue():
    bridge, events, stopped = _make_bridge(active=True)
    bridge._message_queues["s1"] = [{
        "id": "q_old",
        "text": "旧排队",
        "display_text": "旧排队",
        "attachments": [],
        "queued_at": 0.0,
        "turn_source": "local",
    }]

    res = bridge.send_guidance("停止当前改动")

    assert res["ok"] is True
    assert res["kind"] == "stop"
    queue = bridge._message_queues["s1"]
    assert queue[0]["text"] == "停止当前改动"
    assert queue[1]["id"] == "q_old"
    assert stopped == [("s1", {"reason": "guidance_stop"})]
    assert not guidance_mod.guidance_inbox.has_pending("s1")
    assert any(e[0] == "guidance_stopped" for e in events)


def test_send_guidance_without_active_turn_refuses():
    bridge, events, stopped = _make_bridge(active=False)

    res = bridge.send_guidance("改用环境变量")

    assert res["ok"] is False
    assert "没有正在执行" in res["msg"]
    assert stopped == []
    assert events == []


def test_send_guidance_empty_text_reports_usage():
    bridge, _, _ = _make_bridge(active=True)

    res = bridge.send_guidance("   ")

    assert res["ok"] is False
    assert "用法" in res["msg"]


def test_flush_leftover_guidance_moves_to_queue_front():
    bridge, _, _ = _make_bridge(active=True)
    guidance_mod.guidance_inbox.submit("s1", "补充约束")
    bridge._message_queues["s1"] = [{
        "id": "q_old",
        "text": "旧排队",
        "display_text": "旧排队",
        "attachments": [],
        "queued_at": 0.0,
        "turn_source": "local",
    }]

    bridge._flush_leftover_guidance("s1")

    queue = bridge._message_queues["s1"]
    assert queue[0]["text"] == "补充约束"
    assert queue[1]["id"] == "q_old"
    assert not guidance_mod.guidance_inbox.has_pending("s1")


def test_slash_dispatch_guidance_commands():
    from core.slash_commands.dispatch import dispatch_command
    from core.slash_commands.specs import register_builtin_commands

    register_builtin_commands()
    for text in ("/引导 改用环境变量", "/steer 改用环境变量"):
        res = dispatch_command(text)
        assert res.handled is True
        assert res.kind == "action"
        assert res.action["action"] == {"action": "guidance", "text": "改用环境变量"}

    empty = dispatch_command("/引导")
    assert empty.handled is True
    assert empty.kind == "error"


def test_run_slash_action_routes_guidance():
    bridge, _, _ = _make_bridge(active=True)
    called = []
    bridge.send_guidance = lambda text, session=None: called.append((text, session)) or {"ok": True}

    bridge._run_slash_action({"action": "guidance", "text": "改用环境变量"}, "s1")

    assert called == [("改用环境变量", "s1")]

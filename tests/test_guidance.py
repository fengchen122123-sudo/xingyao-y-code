from __future__ import annotations

import pytest


STOP_CASES = [
    "停止当前改动",
    "停下",
    "停",
    "停一下",
    "别做了",
    "取消这个方案",
    "先别做了",
    "stop",
    "stop the current change",
    "够了",
    "算了",
    "停止使用 pytest，改用 unittest",
]

STEER_CASES = [
    "不要停",
    "别停，继续做",
    "继续做",
    "别改 config 文件",
    "不要改这个文件",
    "先别改",
    "stopping now",
    "把 xxx 停止",
    "改用环境变量",
    "",
]


@pytest.mark.parametrize("text", STOP_CASES)
def test_classify_guidance_stop_fast_path(text):
    from core.guidance import classify_guidance

    kind, reason = classify_guidance(text)
    assert kind == "stop"
    assert reason


@pytest.mark.parametrize("text", STEER_CASES)
def test_classify_guidance_steer_fast_path(text):
    from core.guidance import classify_guidance

    kind, reason = classify_guidance(text)
    assert kind == "steer"
    assert reason


def test_inbox_seq_monotonic_per_session():
    from core.guidance import GuidanceInbox

    inbox = GuidanceInbox()
    a1 = inbox.submit("sess-a", "补充约束 A1")
    a2 = inbox.submit("sess-a", "补充约束 A2")
    a3 = inbox.submit("sess-a", "补充约束 A3")
    assert [a1.seq, a2.seq, a3.seq] == [1, 2, 3]

    b1 = inbox.submit("sess-b", "补充约束 B1")
    b2 = inbox.submit("sess-b", "补充约束 B2")
    assert [b1.seq, b2.seq] == [1, 2]
    assert a3.session == "sess-a"
    assert b2.session == "sess-b"


def test_inbox_submit_steer_pending():
    from core.guidance import GuidanceInbox

    inbox = GuidanceInbox()
    item = inbox.submit("sess-1", "改用环境变量")
    assert item.kind == "steer"
    assert inbox.has_pending("sess-1") is True
    pending = inbox.pending("sess-1")
    assert len(pending) == 1
    assert pending[0] == item


def test_inbox_take_for_step_exactly_once():
    from core.guidance import GuidanceInbox

    inbox = GuidanceInbox()
    first = inbox.submit("sess-1", "第一项引导")
    second = inbox.submit("sess-1", "第二项引导")

    taken = inbox.take_for_step("sess-1")
    assert [item.seq for item in taken] == [first.seq, second.seq]
    assert inbox.take_for_step("sess-1") == []
    assert inbox.has_pending("sess-1") is False
    assert inbox.pending("sess-1") == []


def test_inbox_stop_not_enqueued_but_seq_advances():
    from core.guidance import GuidanceInbox

    inbox = GuidanceInbox()
    stop_item = inbox.submit("sess-1", "停止当前改动")
    assert stop_item.kind == "stop"
    assert stop_item.seq == 1
    assert inbox.has_pending("sess-1") is False
    assert inbox.pending("sess-1") == []

    steer_item = inbox.submit("sess-1", "继续做")
    assert steer_item.kind == "steer"
    assert steer_item.seq == 2
    assert inbox.has_pending("sess-1") is True


def test_inbox_pop_leftover_takes_remaining_steer():
    from core.guidance import GuidanceInbox

    inbox = GuidanceInbox()
    item = inbox.submit("sess-1", "补充约束")
    leftover = inbox.pop_leftover("sess-1")
    assert leftover == [item]
    assert inbox.has_pending("sess-1") is False
    assert inbox.pop_leftover("sess-1") == []


def test_inbox_discard_by_seq():
    from core.guidance import GuidanceInbox

    inbox = GuidanceInbox()
    item = inbox.submit("sess-1", "补充约束")
    assert inbox.discard("sess-1", item.seq) is True
    assert inbox.discard("sess-1", item.seq) is False
    assert inbox.has_pending("sess-1") is False


def test_inbox_reset_clears_seq_and_pending():
    from core.guidance import GuidanceInbox

    inbox = GuidanceInbox()
    inbox.submit("sess-1", "补充约束 1")
    inbox.submit("sess-1", "补充约束 2")
    inbox.reset("sess-1")
    assert inbox.has_pending("sess-1") is False
    assert inbox.pending("sess-1") == []

    fresh = inbox.submit("sess-1", "重置后的新引导")
    assert fresh.seq == 1
    assert inbox.has_pending("sess-1") is True


def test_render_guidance_block():
    from core.guidance import GUIDANCE_BLOCK_PREFIX, GuidanceInbox, render_guidance_block

    inbox = GuidanceInbox()
    item = inbox.submit("sess-1", "别改 config 文件，改用环境变量")
    block = render_guidance_block(item)
    assert block.startswith(GUIDANCE_BLOCK_PREFIX)
    assert item.text in block
    assert "最高优先级" in block
    assert "【引导处理】" in block


def test_submit_guidance_convenience_returns_item():
    from core.guidance import guidance_inbox, submit_guidance

    session = "test-guidance-convenience"
    guidance_inbox.reset(session)
    try:
        item = submit_guidance(session, "改用环境变量", source="cli", turn_id="turn-1")
        assert item.session == session
        assert item.text == "改用环境变量"
        assert item.source == "cli"
        assert item.turn_id == "turn-1"
        assert item.kind == "steer"
        assert guidance_inbox.pending(session) == [item]
    finally:
        guidance_inbox.reset(session)

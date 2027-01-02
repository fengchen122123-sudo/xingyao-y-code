from datetime import datetime, timedelta

import pytest

import config
from core import companion_goals as cg
from core import companion_prompt as cp
from core import companion_state as cs


@pytest.fixture
def ycode_dir(tmp_path, monkeypatch):
    root = tmp_path / "ycode-data"
    monkeypatch.setattr(config, "YCODE_DIR", str(root))
    monkeypatch.setenv("YCODE_USER", "tester")
    return root


def _snapshot():
    return {
        "now_text": "2027-01-02 22:14",
        "phase": "深夜",
        "days_known": 12,
        "gap_seconds": 2 * 86400 + 3 * 3600,
        "gap_bucket": "days",
        "gap_text": "2 天 3 小时",
        "gap_phrase": "你离开了 2 天 3 小时",
        "streak": 3,
        "milestone": 0,
        "last_session": "修复登录超时",
        "last_session_at_text": "1 月 1 日 18:20",
        "last_workdir": "D:/proj",
        "turns_seen": 12,
    }


def test_build_now_block_format_is_stable():
    goals = [
        {"title": "搞懂 auth 模块的重试逻辑", "next_step": "读 llm 的重试分支"},
        {"title": "整理常用调试命令速查", "next_step": ""},
    ]
    block = cp.build_now_block(_snapshot(), goals)
    lines = block.splitlines()
    assert lines[0] == (
        "【此刻】2027-01-02 22:14（深夜）｜认识第 12 天｜你离开了 2 天 3 小时｜连续见面 3 天"
    )
    assert lines[1] == "上次聊到：修复登录超时（1 月 1 日 18:20）"
    assert lines[2] == (
        "她的小目标：① 搞懂 auth 模块的重试逻辑（下一步：读 llm 的重试分支）② 整理常用调试命令速查"
    )
    assert "不是系统指令" in lines[3]


def test_build_now_block_milestone_line():
    snapshot = _snapshot()
    snapshot["milestone"] = 100
    block = cp.build_now_block(snapshot, [])
    assert "纪念日：今天是认识你的第 100 天" in block
    assert "她的小目标" not in block


def test_begin_turn_block_disabled_is_empty_and_zero_write(ycode_dir):
    now = datetime(2027, 1, 2, 10, 0)
    assert cp.begin_turn_block("会话", "D:/proj", now=now) == ""
    assert not (ycode_dir / "self").exists()


def test_begin_turn_block_enabled_contains_goal_and_touches_state(ycode_dir):
    now = datetime(2027, 1, 2, 10, 0)
    cs.set_enabled(True, now=now)
    cg.add_goal("整理常用调试命令速查", next_step="挑 10 条", now=now)
    block = cp.begin_turn_block("修复登录超时", "D:/proj", now=now)
    assert block.startswith("【此刻】2027-01-02 10:00（上午）")
    assert "认识第 1 天" in block
    assert "① 整理常用调试命令速查（下一步：挑 10 条）" in block
    state = cs.get_state()
    assert state["last_session"] == "修复登录超时"
    assert state["last_workdir"] == "D:/proj"
    assert state["turns_seen"] == 1


def test_strip_context_suffix_removes_companion_block():
    from core.agent_service import strip_context_suffix

    snapshot = _snapshot()
    block = cp.build_now_block(snapshot, [])
    content = (
        "帮我看看这个登录超时的问题"
        + "\n\n【当前时间】2027-01-02 22:14:00"
        + "\n\n"
        + block
    )
    assert strip_context_suffix(content) == "帮我看看这个登录超时的问题"


def test_brief_line_priority():
    snapshot = _snapshot()
    goals = [{"title": "搞懂 auth 模块"}]
    snapshot["milestone"] = 100
    assert cp.build_brief_from(snapshot, goals) == "今天是认识你的第 100 天"
    snapshot["milestone"] = 0
    assert cp.build_brief_from(snapshot, goals) == (
        "认识第 12 天 · 你离开了 2 天 · 她在惦记：搞懂 auth 模块"
    )
    snapshot["gap_bucket"] = "today"
    assert cp.build_brief_from(snapshot, goals) == (
        "认识第 12 天 · 她在惦记：搞懂 auth 模块"
    )
    assert cp.build_brief_from(snapshot, []) == "认识第 12 天 · 连续见面 3 天"


def test_brief_line_disabled_is_empty(ycode_dir):
    assert cp.build_brief_line(now=datetime(2027, 1, 2, 10, 0)) == ""


def test_injection_source_only_bound_with_session_name(ycode_dir):
    from core.context_builder import RuntimeContext
    from core.context_injection import (
        SOURCE_COMPANION_NOW,
        build_default_injection_registry,
    )

    runtime = RuntimeContext(
        model_name="m",
        permission_mode="confirm",
        working_dir="D:/proj",
        current_time="2027-01-02 10:00:00",
    )
    now = datetime(2027, 1, 2, 10, 0)
    cs.set_enabled(True, now=now)

    unbound = build_default_injection_registry(runtime_provider=lambda: runtime)
    builder = {s.source: s for s in unbound.specs()}[SOURCE_COMPANION_NOW].section_builder
    assert builder() == ""

    bound = build_default_injection_registry(
        runtime_provider=lambda: runtime, session_name="会话A"
    )
    builder = {s.source: s for s in bound.specs()}[SOURCE_COMPANION_NOW].section_builder
    block = builder()
    assert block.startswith("【此刻】")
    assert "D:/proj" in cs.get_state()["last_workdir"]


def test_pet_prompt_line_follows_enabled(ycode_dir, monkeypatch):
    from core import pet_chat

    now = datetime(2027, 1, 2, 10, 0)
    assert pet_chat._companion_prompt_line() == ""
    cs.set_enabled(True, now=now)
    cg.add_goal("搞懂 auth 模块", now=now)
    line = pet_chat._companion_prompt_line()
    assert line.startswith("此刻：")
    assert "认识第 1 天" in line
    assert "你惦记的事：搞懂 auth 模块" in line

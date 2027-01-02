from datetime import datetime, timedelta

import pytest

import config
from core import companion_state as cs


@pytest.fixture
def ycode_dir(tmp_path, monkeypatch):
    root = tmp_path / "ycode-data"
    monkeypatch.setattr(config, "YCODE_DIR", str(root))
    return root


def _enable_with_first_met(now, days_ago=0):
    state = cs.set_enabled(True, now=now)
    first = (now.date() - timedelta(days=days_ago)).isoformat()
    state["first_met"] = first
    with cs._io_lock:
        cs._write_state_unlocked(state)
    return state


def test_default_disabled_creates_no_file(ycode_dir):
    now = datetime(2027, 1, 2, 10, 0)
    assert cs.is_enabled() is False
    assert cs.begin_turn("会话", "D:/proj", now=now) is None
    assert not (ycode_dir / "self" / "companion.json").exists()


def test_enable_sets_first_met_today(ycode_dir):
    now = datetime(2027, 1, 2, 10, 0)
    state = cs.set_enabled(True, now=now)
    assert state["enabled"] is True
    assert state["first_met"] == "2027-01-02"
    snap = cs.get_snapshot(now=now)
    assert snap["days_known"] == 1
    assert snap["phase"] == "上午"


def test_days_known_counts_from_first_met(ycode_dir):
    now = datetime(2027, 1, 2, 22, 14)
    _enable_with_first_met(now, days_ago=11)
    assert cs.get_snapshot(now=now)["days_known"] == 12


def test_future_first_met_clamps_to_one_day(ycode_dir):
    now = datetime(2027, 1, 2, 10, 0)
    state = cs.set_enabled(True, now=now)
    state["first_met"] = "2027-02-01"
    with cs._io_lock:
        cs._write_state_unlocked(state)
    assert cs.get_snapshot(now=now)["days_known"] == 1


def test_gap_buckets(ycode_dir):
    now = datetime(2027, 1, 20, 12, 0)
    _enable_with_first_met(now, days_ago=30)

    def bucket_for(last_seen):
        state = cs.get_state()
        state["last_seen_at"] = last_seen.timestamp()
        with cs._io_lock:
            cs._write_state_unlocked(state)
        return cs.get_snapshot(now=now)["gap_bucket"]

    assert bucket_for(now - timedelta(minutes=5)) == "just"
    assert bucket_for(now - timedelta(minutes=31)) == "today"
    assert bucket_for(now - timedelta(days=1, hours=1)) == "yesterday"
    assert bucket_for(now - timedelta(days=3)) == "days"
    assert bucket_for(now - timedelta(days=10)) == "week"
    assert bucket_for(now - timedelta(days=40)) == "long"


def test_clock_rollback_clamps_gap_to_zero(ycode_dir):
    now = datetime(2027, 1, 2, 10, 0)
    _enable_with_first_met(now)
    state = cs.get_state()
    state["last_seen_at"] = (now + timedelta(hours=3)).timestamp()
    with cs._io_lock:
        cs._write_state_unlocked(state)
    snap = cs.get_snapshot(now=now)
    assert snap["gap_seconds"] == 0.0
    assert snap["gap_bucket"] == "just"


def test_streak_same_day_yesterday_and_reset(ycode_dir):
    day1 = datetime(2027, 1, 1, 9, 0)
    _enable_with_first_met(day1)
    first = cs.begin_turn("a", "", now=day1)
    assert first["streak"] == 1
    # 同日再来一次：不增加
    again = cs.begin_turn("a", "", now=day1 + timedelta(hours=2))
    assert again["streak"] == 1
    # 昨天来过 → +1
    day2 = datetime(2027, 1, 2, 9, 0)
    assert cs.begin_turn("a", "", now=day2)["streak"] == 2
    # 隔了两天 → 重置为 1
    day5 = datetime(2027, 1, 5, 9, 0)
    assert cs.begin_turn("a", "", now=day5)["streak"] == 1


def test_begin_turn_uses_previous_last_seen_for_gap(ycode_dir):
    day1 = datetime(2027, 1, 1, 9, 0)
    _enable_with_first_met(day1)
    cs.begin_turn("修复登录超时", "D:/proj", now=day1)
    day3 = datetime(2027, 1, 3, 12, 0)
    snap = cs.begin_turn("新会话", "D:/proj2", now=day3)
    assert snap["gap_bucket"] == "days"
    assert snap["gap_text"] == "2 天 3 小时"
    assert snap["last_session"] == "修复登录超时"
    state = cs.get_state()
    assert state["last_session"] == "新会话"
    assert state["turns_seen"] == 2


def test_milestone_reported_once(ycode_dir):
    now = datetime(2027, 1, 7, 10, 0)
    _enable_with_first_met(now, days_ago=6)
    first = cs.begin_turn("s", "", now=now)
    assert first["days_known"] == 7
    assert first["milestone"] == 7
    second = cs.begin_turn("s", "", now=now + timedelta(minutes=5))
    assert second["milestone"] == 0
    assert "7" in cs.get_state()["milestones_seen"]


def test_corrupt_file_falls_back_to_defaults(ycode_dir):
    path = ycode_dir / "self" / "companion.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{not-json", encoding="utf-8")
    assert cs.is_enabled() is False
    snap = cs.get_snapshot(now=datetime(2027, 1, 2, 10, 0))
    assert snap["days_known"] == 1
    assert snap["gap_bucket"] == "none"


def test_consume_call_daily_limits_and_date_reset(ycode_dir):
    now = datetime(2027, 1, 2, 10, 0)
    _enable_with_first_met(now)
    assert cs.consume_call("propose", 1, now=now) is True
    assert cs.consume_call("propose", 1, now=now) is False
    assert cs.consume_call("advance", 2, now=now) is True
    assert cs.consume_call("advance", 2, now=now) is True
    assert cs.consume_call("advance", 2, now=now) is False
    assert cs.calls_used("advance", now=now) == 2
    next_day = now + timedelta(days=1)
    assert cs.consume_call("propose", 1, now=next_day) is True


def test_consume_call_noop_when_disabled(ycode_dir):
    now = datetime(2027, 1, 2, 10, 0)
    assert cs.consume_call("propose", 1, now=now) is False
    assert not (ycode_dir / "self" / "companion.json").exists()


def test_clear_resets_days_but_keeps_enabled(ycode_dir):
    now = datetime(2027, 1, 20, 10, 0)
    _enable_with_first_met(now, days_ago=10)
    assert cs.get_snapshot(now=now)["days_known"] == 11
    assert cs.clear(now=now) is True
    assert cs.is_enabled() is True
    assert cs.get_state()["first_met"] == "2027-01-20"
    assert cs.get_snapshot(now=now)["days_known"] == 1


def test_phase_labels():
    assert cs.phase_label(2) == "凌晨"
    assert cs.phase_label(6) == "清晨"
    assert cs.phase_label(9) == "上午"
    assert cs.phase_label(12) == "中午"
    assert cs.phase_label(15) == "下午"
    assert cs.phase_label(18) == "傍晚"
    assert cs.phase_label(21) == "晚上"
    assert cs.phase_label(23) == "深夜"

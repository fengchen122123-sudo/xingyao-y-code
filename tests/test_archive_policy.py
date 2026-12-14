from __future__ import annotations

from datetime import datetime, timezone, timedelta

import pytest


def test_cutoff_excludes_boundaries():
    from core.automation.archive_policy import archive_cutoff, is_eligible

    cutoff = archive_cutoff(datetime.fromisoformat("2026-03-02 09:00:00"), days=3)
    assert cutoff == "2026-02-27 09:00:00"
    row = dict(name="sample", updated_at=cutoff, archived=False)
    assert not is_eligible(row, current="run", cutoff=cutoff)
    row["updated_at"] = "2026-02-27 08:59:59"
    assert is_eligible(row, current="run", cutoff=cutoff)
    assert not is_eligible(row, current="sample", cutoff=cutoff)


def test_cutoff_cross_year_leap_day_and_validation():
    from core.automation.archive_policy import archive_cutoff, is_eligible

    # 跨年与闰日
    assert archive_cutoff(datetime(2026, 1, 2, 12, 0, 0), days=3) == "2025-12-30 12:00:00"
    assert archive_cutoff(datetime(2024, 3, 1, 8, 30, 0), days=1) == "2024-02-29 08:30:00"

    # 非法参数拒绝
    with pytest.raises(ValueError):
        archive_cutoff(datetime(2026, 3, 2), days=0)
    with pytest.raises(ValueError):
        archive_cutoff(datetime(2026, 3, 2), days=-2)
    with pytest.raises(ValueError):
        archive_cutoff(datetime(2026, 3, 2), days=True)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        archive_cutoff("2026-03-02 09:00:00", days=3)  # type: ignore[arg-type]

    # 拒绝缺失 archived 标志、布尔值错误、无效时间、缺失当前会话
    cutoff = "2026-02-27 09:00:00"
    assert not is_eligible({"name": "a", "updated_at": "2026-02-26 09:00:00"}, current="run", cutoff=cutoff)
    assert not is_eligible({"name": "a", "updated_at": "2026-02-26 09:00:00", "archived": 0}, current="run", cutoff=cutoff)
    assert not is_eligible({"name": "a", "updated_at": "2026-02-26 09:00:00", "archived": True}, current="run", cutoff=cutoff)
    assert not is_eligible({"name": "a", "updated_at": "2026-02-26 09:00:00", "archived": False, "archived_at": "2026-02-27"}, current="run", cutoff=cutoff)
    assert not is_eligible({"name": "a", "updated_at": "invalid-date", "archived": False}, current="run", cutoff=cutoff)
    assert not is_eligible({"name": "a", "updated_at": "2026-02-26 09:00:00", "archived": False}, current="", cutoff=cutoff)


def test_task_storage_preserves_legacy_null_archive_policy_and_saves_structured(tmp_path):
    from core.automation.models import validate_task
    from core.automation.storage import AutomationStorage
    from core.memory import MemoryManager

    mgr = MemoryManager(str(tmp_path / "ycode.db"))
    storage = AutomationStorage(mgr)

    # 旧任务无 archive_policy，保存后仍为 None（不静默迁移）
    legacy_id = storage.save_task({
        "name": "旧自由文本任务",
        "trigger_type": "daily",
        "trigger_config": {"time": "09:00"},
        "target_session": "s1",
        "session_mode": "per_run",
        "prompt": "手动整理",
        "permission_mode": "accept_edits",
        "missed_run_policy": "skip",
    })
    legacy = storage.get_task(legacy_id)
    assert legacy is not None
    assert legacy["archive_policy"] is None

    # 显式开启内置归档策略
    bad_errors = validate_task({
        "name": "归档",
        "trigger_type": "daily",
        "trigger_config": {"time": "09:00"},
        "target_session": "s1",
        "session_mode": "per_run",
        "prompt": "内置归档过期会话",
        "permission_mode": "confirm",
        "missed_run_policy": "skip",
        "archive_policy": {"days": 0, "scope": "invalid"},
    })
    assert bad_errors

    good_task = {
        "name": "内置归档",
        "trigger_type": "daily",
        "trigger_config": {"time": "09:00"},
        "target_session": "s1",
        "session_mode": "per_run",
        "prompt": "内置归档过期会话",
        "permission_mode": "confirm",
        "missed_run_policy": "skip",
        "archive_policy": {
            "kind": "archive_expired_sessions",
            "days": 3,
            "scope": "visible_page",
            "confirmed": False,
        },
    }
    assert validate_task(good_task) == []
    tid = storage.save_task(good_task)
    loaded = storage.get_task(tid)
    assert loaded is not None
    assert loaded["archive_policy"] == {
        "kind": "archive_expired_sessions",
        "days": 3,
        "scope": "visible_page",
        "confirmed": False,
    }


def test_builtin_archive_run_uses_started_at_never_shells_and_respects_preview(tmp_path, monkeypatch):
    import core.tools as tools_module
    from core.automation.storage import AutomationStorage
    from core.memory import MemoryManager
    from gui_bridge import ApiBridge

    mgr = MemoryManager(str(tmp_path / "ycode.db"))
    # 创建 1 条过期会话和 1 条当天会话
    mgr.create_session_explicit("old-session", workdir="GLOBAL", source="GUI")
    with mgr._lock:
        mgr.conn.execute(
            "UPDATE sessions SET updated_at = '2026-02-20 08:00:00' WHERE session_name = 'old-session'"
        )
        mgr.conn.commit()
    mgr.create_session_explicit("fresh-session", workdir="GLOBAL", source="GUI")
    with mgr._lock:
        mgr.conn.execute(
            "UPDATE sessions SET updated_at = '2026-02-28 10:00:00' WHERE session_name = 'fresh-session'"
        )
        mgr.conn.commit()

    storage = AutomationStorage(mgr)
    bridge = ApiBridge.__new__(ApiBridge)
    bridge._shutting_down = False
    bridge._memory = mgr
    bridge._automation_storage = storage
    bridge._turn_start_lock = __import__("threading").Lock()
    bridge._message_queues = {}
    bridge._active_turns = {}
    bridge._cancel_events = {}
    events = []
    bridge.emit_event = lambda etype, payload: events.append((etype, payload))

    # 禁止执行任何命令解释器取时
    monkeypatch.setattr(
        tools_module,
        "execute_command",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("builtin archive must not run shell")),
    )

    # 1) confirmed=False 仅预览，不真正归档
    task_preview = {
        "id": "task-prev",
        "name": "预览归档",
        "session_mode": "per_run",
        "target_session": "run-sess",
        "permission_mode": "confirm",
        "notify_on_success": 1,
        "archive_policy": {
            "kind": "archive_expired_sessions",
            "days": 3,
            "scope": "visible_page",
            "confirmed": False,
        },
    }
    run_prev = storage.create_run(task_preview, trigger_kind="manual")
    storage.mark_run_running(run_prev["id"])
    # 冻结 started_at 为 2026-03-02 09:00:00 (queued_at 故意不同，证明只看 started_at)
    with mgr._lock:
        mgr.conn.execute(
            "UPDATE automation_runs SET queued_at = '2026-02-25 00:00:00', started_at = '2026-03-02 09:00:00' WHERE id = ?",
            (run_prev["id"],),
        )
        mgr.conn.commit()

    bridge._execute_builtin_archive_run(task_preview, run_prev["id"], "run-sess")
    saved_prev = storage.get_run(run_prev["id"])
    assert saved_prev["status"] == "completed"
    assert saved_prev["outcome"] == "verified"
    # old-session 在预览模式下未被归档
    sessions_map = {s["name"]: s for s in mgr.get_all_sessions(include_archived=True, include_empty=True)}
    assert sessions_map["old-session"]["archived_at"] is None

    # 2) 无效时间来源 -> blocked 且归档 0 次
    run_bad = storage.create_run(task_preview, trigger_kind="manual")
    storage.mark_run_running(run_bad["id"])
    with mgr._lock:
        mgr.conn.execute(
            "UPDATE automation_runs SET started_at = 'not-a-timestamp' WHERE id = ?",
            (run_bad["id"],),
        )
        mgr.conn.commit()
    bridge._execute_builtin_archive_run(
        {**task_preview, "archive_policy": {**task_preview["archive_policy"], "confirmed": True}},
        run_bad["id"],
        "run-sess",
    )
    saved_bad = storage.get_run(run_bad["id"])
    assert saved_bad["outcome"] == "blocked"
    assert "invalid_time_source" in (saved_bad["outcome_summary"] or "")
    sessions_map = {s["name"]: s for s in mgr.get_all_sessions(include_archived=True, include_empty=True)}
    assert sessions_map["old-session"]["archived_at"] is None


def test_builtin_archive_run_drains_queue_and_recovers_on_exception(tmp_path, monkeypatch):
    import threading
    from core.automation.storage import AutomationStorage
    from core.memory import MemoryManager
    from gui_bridge import ApiBridge

    mgr = MemoryManager(str(tmp_path / "ycode_drain.db"))
    storage = AutomationStorage(mgr)
    bridge = ApiBridge.__new__(ApiBridge)
    bridge._shutting_down = False
    bridge._memory = mgr
    bridge._automation_storage = storage
    bridge._turn_start_lock = threading.Lock()
    bridge._message_queues = {"run-sess": [{"text": "queued-after-archive"}]}
    bridge._active_turns = {}
    bridge._cancel_events = {}
    drained: list[str] = []
    bridge._drain_message_queue = lambda sess: drained.append(sess)
    bridge.emit_event = lambda *_a, **_k: None

    task = {
        "id": "task-err",
        "name": "异常收口",
        "session_mode": "per_run",
        "target_session": "run-sess",
        "permission_mode": "confirm",
        "notify_on_success": 0,
        "archive_policy": {"kind": "archive_expired_sessions", "days": 3, "scope": "all", "confirmed": True},
    }
    run_err = storage.create_run(task, trigger_kind="manual")
    storage.mark_run_running(run_err["id"])
    monkeypatch.setattr(mgr, "list_sessions_page", lambda **_kw: (_ for _ in ()).throw(RuntimeError("db_boom")))

    bridge._execute_builtin_archive_run(task, run_err["id"], "run-sess")
    saved = storage.get_run(run_err["id"])
    assert saved["status"] == "error"
    assert saved["outcome"] == "failed"
    assert drained == ["run-sess"]

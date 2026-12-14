from __future__ import annotations

import json
import sqlite3
import threading

import pytest


def test_outcome_is_independent_of_turn_completion():
    from core.automation.outcome import assess_run

    assert assess_run(required=0, passed=0) == "unverified"
    assert assess_run(required=1, passed=0, blocked=1) == "blocked"
    assert assess_run(required=2, passed=1, blocked=1) == "partial"
    assert assess_run(required=1, passed=1) == "verified"
    assert assess_run(required=1, passed=0, failed=1) == "failed"


def test_invalid_combinations_never_pass():
    from core.automation.outcome import assess_run

    assert assess_run(required=-1, passed=0) == "unverified"
    assert assess_run(required=1, passed=2) == "unverified"
    assert assess_run(required=1, passed=1, failed=1) == "unverified"
    assert assess_run(required=1, passed=-1, blocked=1) == "unverified"
    assert assess_run(required=True, passed=1) == "unverified"  # type: ignore[arg-type]
    assert assess_run(required=1, passed=True) == "unverified"  # type: ignore[arg-type]


def test_collector_tracks_required_latest_state_and_ignores_optional_noise():
    from core.automation.outcome import RunOutcomeCollector

    collector = RunOutcomeCollector()
    collector.begin_run(
        run_id="run-1",
        turn_id="turn-1",
        required_checks=("archive_batch", "verify_report"),
    )
    # 早期受阻，随后等价可信重试通过 -> 只按最新状态算通过
    collector.record_check("run-1", "turn-1", "archive_batch", "blocked", code="automation_requires_confirmation")
    collector.record_check("run-1", "turn-1", "archive_batch", "passed")
    # 可选工具失败不影响必需验收项
    collector.record_optional_error("run-1", "turn-1", "optional_fetch_failed")
    # 另一项未提供证据
    snap1 = collector.finalize("run-1", "turn-1")
    assert snap1["outcome"] == "partial"
    summary1 = json.loads(snap1["outcome_summary"])
    assert summary1["v"] == 1
    assert summary1["required"] == 2
    assert summary1["passed"] == 1

    # 普通任务无预先声明的验收条件 -> 即使任务名/模型自述“成功”也是 unverified
    collector.begin_run(run_id="run-2", turn_id="turn-2", required_checks=())
    snap2 = collector.finalize("run-2", "turn-2")
    assert snap2["outcome"] == "unverified"
    summary2 = json.loads(snap2["outcome_summary"])
    assert summary2["reason"] == "no_acceptance_criteria"


def test_storage_migration_and_atomic_finish_run(tmp_path):
    from core.automation.storage import AutomationStorage
    from core.memory import MemoryManager

    db_path = tmp_path / "legacy_auto.db"
    # 构造旧版无 outcome / outcome_summary 列的数据库
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        """
        CREATE TABLE automation_tasks (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1,
            trigger_type TEXT NOT NULL,
            trigger_config TEXT NOT NULL DEFAULT '{}',
            target_session TEXT NOT NULL,
            prompt TEXT NOT NULL,
            permission_mode TEXT NOT NULL DEFAULT 'confirm',
            missed_run_policy TEXT NOT NULL DEFAULT 'run_once',
            notify_on_success INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            last_run_at TEXT,
            next_run_at REAL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE automation_runs (
            id TEXT PRIMARY KEY,
            task_id TEXT NOT NULL,
            task_name TEXT NOT NULL DEFAULT '',
            trigger_kind TEXT NOT NULL DEFAULT 'scheduled',
            status TEXT NOT NULL,
            session_name TEXT NOT NULL DEFAULT '',
            turn_id TEXT,
            error TEXT,
            queued_at TEXT NOT NULL,
            started_at TEXT,
            finished_at TEXT
        )
        """
    )
    conn.execute(
        """
        INSERT INTO automation_runs (id, task_id, task_name, status, queued_at)
        VALUES ('old-run', 'task-1', '旧任务', 'completed', '2026-01-01 00:00:00')
        """
    )
    conn.commit()
    conn.close()

    mgr = MemoryManager(str(db_path))
    storage = AutomationStorage(mgr)
    # 重复迁移幂等无损
    storage2 = AutomationStorage(mgr)
    old_run = storage2.get_run("old-run")
    assert old_run is not None
    assert old_run["outcome"] is None
    assert old_run["outcome_summary"] is None

    events = []
    storage2.on_run_updated = lambda run: events.append(dict(run))
    storage2._insert_run_raw("run-new", "task-1", "sess-1", "running")
    summary_json = json.dumps(
        {"v": 1, "visible": 159, "total": 819, "matched": 27, "archived": 27, "truncated": True},
        ensure_ascii=False,
    )
    assert storage2.finish_run(
        "run-new",
        "completed",
        "",
        outcome="verified",
        outcome_summary=summary_json,
    ) is True
    # 广播发生时数据库已提交，且不接受重复终态覆盖
    assert len(events) == 1
    assert events[0]["outcome"] == "verified"
    assert json.loads(events[0]["outcome_summary"])["matched"] == 27
    assert storage2.finish_run(
        "run-new",
        "error",
        "late",
        outcome="failed",
    ) is False
    persisted = storage2.get_run("run-new")
    assert persisted is not None
    assert persisted["status"] == "completed"
    assert persisted["outcome"] == "verified"


def test_gui_notification_distinguishes_verified_from_unverified(tmp_path):
    from core.automation.outcome import format_run_completion_notice

    msg_verified = format_run_completion_notice(
        task_name="归档",
        final_status="completed",
        outcome="verified",
    )
    msg_unverified = format_run_completion_notice(
        task_name="普通巡检",
        final_status="completed",
        outcome="unverified",
    )
    msg_blocked = format_run_completion_notice(
        task_name="归档",
        final_status="completed",
        outcome="blocked",
    )
    assert "验收通过" in msg_verified
    assert "验收通过" not in msg_unverified and "运行完成" in msg_unverified
    assert "受阻" in msg_blocked and "验收通过" not in msg_blocked

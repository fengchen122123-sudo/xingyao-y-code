from __future__ import annotations

import json
import threading

import pytest

from core.automation.archive_policy import encode_page


def test_page_is_valid_and_bounded():
    rows = [
        dict(
            name="中文" * 90 + str(i),
            updated_at="2026-12-01 01:02:03",
            archived=False,
            id=i,
        )
        for i in range(20)
    ]
    raw = encode_page(rows, total=20, budget=1200)
    obj = json.loads(raw)
    assert len(raw) <= 1200
    assert 0 < obj["count"] == len(obj["sessions"]) < 20
    assert obj["truncated"] and obj["next_cursor"]


def test_encode_page_single_oversized_row_returns_valid_error_json():
    rows = [dict(name="超长" * 600, updated_at="2026-12-01 01:02:03", archived=False, id=1)]
    raw = encode_page(rows, total=1, budget=300)
    assert len(raw) <= 300
    obj = json.loads(raw)
    assert obj["ok"] is False
    assert obj["count"] == 0
    assert obj["truncated"] is True


def test_cursor_paging_and_conditional_archive_819_rows(tmp_path):
    from core.automation.archive_policy import decode_cursor
    from core.memory import MemoryManager

    mgr = MemoryManager(str(tmp_path / "ycode.db"))
    # 0 条与 1 条边界
    empty_page = mgr.list_sessions_page(limit=200, include_archived=True)
    assert empty_page["total"] == 0 and empty_page["sessions"] == []

    # 819 条合成记录（含同秒边界与中文长名）
    with mgr._lock:
        for i in range(819):
            name = f"中文测试会话_{'甲' * 15}_{i:04d}"
            # 100 条同秒，其余递增时间
            ts = "2026-02-20 08:00:00" if i < 100 else f"2026-02-{21 + (i % 7):02d} 09:{i % 60:02d}:00"
            archived_at = "2026-02-25 00:00:00" if i < 10 else None
            mgr.conn.execute(
                """
                INSERT INTO sessions (session_name, workdir, created_at, updated_at, source, archived_at)
                VALUES (?, 'GLOBAL', ?, ?, 'GUI', ?)
                """,
                (name, ts, ts, archived_at),
            )
        mgr.conn.commit()

    # 游标遍历无重无漏（200, 201, ..., 819）
    all_rows = []
    seen_ids = []
    cursor = None
    while True:
        page = mgr.list_sessions_page(cursor=cursor, limit=200, include_archived=True)
        all_rows.extend(page["sessions"])
        seen_ids.extend(r["id"] for r in page["sessions"])
        assert page["total"] == 819
        if not page["has_more"]:
            break
        cursor = page["next_cursor"]
        assert decode_cursor(cursor) is not None
    assert len(seen_ids) == 819
    assert len(set(seen_ids)) == 819

    # 条件归档：同秒边界、当前会话、已归档、候选变化、改名、重复归档
    sample = next(
        r for r in all_rows
        if not r["archived"] and r["updated_at"] == "2026-02-20 08:00:00"
    )
    # 1) 排除当前会话
    ok_cur, reason_cur = mgr.archive_session_conditional(
        session_id=sample["id"],
        expected_name=sample["name"],
        expected_updated_at=sample["updated_at"],
        cutoff="2026-02-27 09:00:00",
        current_session=sample["name"],
    )
    assert (ok_cur, reason_cur) == (False, "current_session")

    # 2) 同秒边界 updated_at == cutoff 不归档
    ok_eq, reason_eq = mgr.archive_session_conditional(
        session_id=sample["id"],
        expected_name=sample["name"],
        expected_updated_at=sample["updated_at"],
        cutoff=sample["updated_at"],
        current_session="run-current",
    )
    assert (ok_eq, reason_eq) == (False, "not_eligible")

    # 3) 候选在归档前新增消息（updated_at 变更）-> changed
    ok_chg, reason_chg = mgr.archive_session_conditional(
        session_id=sample["id"],
        expected_name=sample["name"],
        expected_updated_at="2026-02-19 00:00:00",
        cutoff="2026-02-27 09:00:00",
        current_session="run-current",
    )
    assert (ok_chg, reason_chg) == (False, "changed")

    # 4) 变更会话名 -> changed
    ok_ren, reason_ren = mgr.archive_session_conditional(
        session_id=sample["id"],
        expected_name="已改名",
        expected_updated_at=sample["updated_at"],
        cutoff="2026-02-27 09:00:00",
        current_session="run-current",
    )
    assert (ok_ren, reason_ren) == (False, "changed")

    # 5) 正常归档一次成功，第二次返回 already_archived
    ok_1, reason_1 = mgr.archive_session_conditional(
        session_id=sample["id"],
        expected_name=sample["name"],
        expected_updated_at=sample["updated_at"],
        cutoff="2026-02-27 09:00:00",
        current_session="run-current",
    )
    assert (ok_1, reason_1) == (True, "archived")
    ok_2, reason_2 = mgr.archive_session_conditional(
        session_id=sample["id"],
        expected_name=sample["name"],
        expected_updated_at=sample["updated_at"],
        cutoff="2026-02-27 09:00:00",
        current_session="run-current",
    )
    assert (ok_2, reason_2) == (False, "already_archived")


def test_tools_admin_list_valid_json_after_truncation(tmp_path, monkeypatch):
    from core.llm_execution import _truncate_tool_result_for_context
    from core.memory import MemoryManager
    import core.tools_admin_session as tas

    mgr = MemoryManager(str(tmp_path / "ycode.db"))
    with mgr._lock:
        for i in range(250):
            mgr.conn.execute(
                "INSERT INTO sessions (session_name, workdir, created_at, updated_at, source) VALUES (?, 'GLOBAL', '2026-02-01 00:00:00', '2026-02-01 00:00:00', 'GUI')",
                (f"超长中文会话名称_{'长' * 60}_{i:04d}",),
            )
        mgr.conn.commit()
    monkeypatch.setattr(tas, "_manager", lambda: mgr)
    raw = tas.session_manage(action="list")
    after_trunc = _truncate_tool_result_for_context("session_manage", raw)
    obj = json.loads(after_trunc)
    assert obj["ok"] is True
    assert obj["count"] == len(obj["sessions"]) > 0
    assert obj["total"] == 250
    assert obj["truncated"] is True


def test_builtin_archive_scopes_auth_cancel_and_rerun(tmp_path, monkeypatch):
    import core.llm as llm
    from core.automation.storage import AutomationStorage
    from core.memory import MemoryManager
    from core.permission_broker import PermissionBroker
    from gui_bridge import ApiBridge

    mgr = MemoryManager(str(tmp_path / "ycode.db"))
    # 建 210 条过期会话：前 200 条在默认可见页，后 10 条在可见页外
    with mgr._lock:
        for i in range(210):
            ts = f"2026-02-{10 + (i // 20):02d} 08:{i % 60:02d}:00"
            mgr.conn.execute(
                "INSERT INTO sessions (session_name, workdir, created_at, updated_at, source) VALUES (?, 'GLOBAL', ?, ?, 'GUI')",
                (f"sess_{i:03d}", ts, ts),
            )
        mgr.conn.commit()

    storage = AutomationStorage(mgr)
    bridge = ApiBridge.__new__(ApiBridge)
    bridge._shutting_down = False
    bridge._memory = mgr
    bridge._automation_storage = storage
    bridge._turn_start_lock = threading.Lock()
    bridge._message_queues = {}
    bridge._active_turns = {}
    bridge._cancel_events = {}
    bridge._automation_turn_labels = {}
    bridge._perm_lock = threading.Lock()
    bridge._perm_timers = {}
    events = []
    bridge.emit_event = lambda etype, payload: events.append((etype, payload))

    monkeypatch.setattr(llm, "permission_broker", PermissionBroker())

    # 1) visible_page + accept_edits -> 默认不扩大范围，只处理可见页 200 条
    task_vis = {
        "id": "t-vis",
        "name": "可见页归档",
        "session_mode": "per_run",
        "target_session": "run-vis",
        "permission_mode": "accept_edits",
        "notify_on_success": 1,
        "archive_policy": {
            "kind": "archive_expired_sessions",
            "days": 3,
            "scope": "visible_page",
            "confirmed": True,
        },
    }
    run_vis = storage.create_run(task_vis, trigger_kind="manual")
    storage.mark_run_running(run_vis["id"])
    with mgr._lock:
        mgr.conn.execute("UPDATE automation_runs SET started_at = '2026-03-02 09:00:00' WHERE id = ?", (run_vis["id"],))
        mgr.conn.commit()
    bridge._execute_builtin_archive_run(task_vis, run_vis["id"], "run-vis")
    res_vis = storage.get_run(run_vis["id"])
    assert res_vis["outcome"] == "verified"
    s_vis = json.loads(res_vis["outcome_summary"])
    assert s_vis["visible"] == 200
    assert s_vis["total"] == 210
    assert s_vis["archived"] == 200
    assert s_vis["truncated"] is True

    # 2) 第二次运行 visible_page 归档剩余 10 条（无重无漏）
    run_vis2 = storage.create_run(task_vis, trigger_kind="manual")
    storage.mark_run_running(run_vis2["id"])
    with mgr._lock:
        mgr.conn.execute("UPDATE automation_runs SET started_at = '2026-03-02 09:00:00' WHERE id = ?", (run_vis2["id"],))
        mgr.conn.commit()
    bridge._execute_builtin_archive_run(task_vis, run_vis2["id"], "run-vis")
    s_vis2 = json.loads(storage.get_run(run_vis2["id"])["outcome_summary"])
    assert s_vis2["archived"] == 10

    # 3) confirm 档位未经授权 -> 走工具鉴权被拒（archived=0, blocked）
    mgr.create_session_explicit("need-auth-old", workdir="GLOBAL", source="GUI")
    with mgr._lock:
        mgr.conn.execute("UPDATE sessions SET updated_at = '2026-02-01 00:00:00' WHERE session_name = 'need-auth-old'")
        mgr.conn.commit()
    broker = PermissionBroker(
        activate_prompt=bridge._activate_permission_request,
        dismiss_prompt=bridge._dismiss_permission_prompt,
    )
    monkeypatch.setattr(llm, "permission_broker", broker)
    import gui_bridge as gb_mod

    monkeypatch.setattr(gb_mod, "permission_broker", broker)
    task_confirm = {
        **task_vis,
        "id": "t-cfm",
        "permission_mode": "confirm",
        "archive_policy": {"kind": "archive_expired_sessions", "days": 3, "scope": "all", "confirmed": True},
    }
    run_cfm = storage.create_run(task_confirm, trigger_kind="manual")
    storage.mark_run_running(run_cfm["id"])
    with mgr._lock:
        mgr.conn.execute("UPDATE automation_runs SET started_at = '2026-03-02 09:00:00' WHERE id = ?", (run_cfm["id"],))
        mgr.conn.commit()
    bridge._execute_builtin_archive_run(task_confirm, run_cfm["id"], "run-cfm")
    res_cfm = storage.get_run(run_cfm["id"])
    assert res_cfm["outcome"] == "blocked"
    s_cfm = json.loads(res_cfm["outcome_summary"])
    assert s_cfm["archived"] == 0

    # 4) 取消立即停止后续归档
    cancel_evt = threading.Event()
    cancel_evt.set()
    run_can = storage.create_run(task_vis, trigger_kind="manual")
    storage.mark_run_running(run_can["id"])
    with mgr._lock:
        mgr.conn.execute("UPDATE automation_runs SET started_at = '2026-03-02 09:00:00' WHERE id = ?", (run_can["id"],))
        mgr.conn.commit()
    bridge._execute_builtin_archive_run(
        {**task_vis, "archive_policy": {"kind": "archive_expired_sessions", "days": 3, "scope": "all", "confirmed": True}},
        run_can["id"],
        "run-can",
        cancel_event=cancel_evt,
    )
    assert storage.get_run(run_can["id"])["status"] == "cancelled"

from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path

from core import app_context, fresh_read_guard, skills, tool_cache, tools
from core.harness.tool_adapters import ToolAdapterSet
from core.harness.tool_pipeline import (
    ToolBatchExecutor,
    ToolExecutionContext,
    ToolPipeline,
)
from core.harness.tool_scheduler import plan_tool_batches
from core.tool_registry import build_default_registry
from core.memory import MemoryManager
from core.turn_undo import models as undo_models
from core.turn_undo import recorder as undo_recorder
from core.turn_undo.service import configure_default_manager
from core.workspace_context import workspace_scope


def test_full_profile_retains_all_tools():
    reg = build_default_registry(profile="full")
    assert len(reg.all()) >= 102
    assert reg.get("multi_edit") is not None
    assert reg.get("execute_command") is not None
    assert reg.get("manage_task") is not None


def test_skills_scan_skips_replacing_and_catalog_dedupes(tmp_path, monkeypatch):
    root = tmp_path / "skills"
    real_dir = root / "demo-skill"
    staging_dir = root / "demo-skill.replacing"
    for d, desc in ((real_dir, "Real skill desc"), (staging_dir, "Stale staging desc")):
        d.mkdir(parents=True, exist_ok=True)
        (d / "SKILL.md").write_text(
            f"---\nname: demo-skill\ndescription: {desc}\n---\nBODY\n",
            encoding="utf-8",
        )

    monkeypatch.setattr(skills, "get_skill_dirs", lambda: [str(root)])
    monkeypatch.setattr(skills, "load_builtin_skill_index", lambda: {})
    found = skills.scan_all_skills()
    assert len(found) == 1
    assert ".replacing" not in found[0]["id"]

    # Even if two active entries share a name, catalog deduplicates deterministically.
    a = {"id": str(real_dir / "SKILL.md"), "name": "demo-skill", "description": "Real", "triggers": ""}
    b = {"id": str(staging_dir / "SKILL.md"), "name": "demo-skill", "description": "Stale", "triggers": ""}
    monkeypatch.setattr(skills, "get_active_skill_ids", lambda: [a["id"], b["id"]])
    monkeypatch.setattr(skills, "scan_all_skills", lambda: [a, b])
    catalog = skills.get_active_skills_catalog()
    assert catalog.count("- demo-skill:") == 1
    assert str(real_dir / "SKILL.md") in catalog
    assert ".replacing" not in catalog


def test_read_file_cache_survives_non_modifying_command_but_detects_external_write(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    tool_cache.clear_all()
    tool_cache.reset_stats()
    with fresh_read_guard._LOCK:
        fresh_read_guard._READ_STATE.clear()

    a = tmp_path / "a.py"
    b = tmp_path / "b.py"
    a.write_text("A = 1\n", encoding="utf-8")
    b.write_text("B = 1\n", encoding="utf-8")

    s_key = tool_cache.search_key("search_code", "A =", str(tmp_path))
    tool_cache.search_put(s_key, "cached-search")

    tool_cache.set_current_session("sess-cache-test")
    try:
        assert tools.read_file("a.py") == "A = 1\n"
        assert tools.read_file("b.py") == "B = 1\n"

        # External command modifies b.py only; a.py is untouched.
        cmd = (
            f'"{sys.executable}" -c '
            '"from pathlib import Path; Path(\'b.py\').write_text(\'B = 99999\\n\', encoding=\'utf-8\')"'
        )
        out = tools.execute_command(cmd, timeout_seconds=15)
        assert not out.startswith("🚨"), out

        # Search cache MUST be invalidated after non-QUERY command.
        assert tool_cache.search_get(s_key) is None

        tool_cache.reset_stats()
        # Untouched a.py hits cache; externally modified b.py misses and returns fresh content.
        assert tools.read_file("a.py") == "A = 1\n"
        assert tools.read_file("b.py") == "B = 99999\n"
        stats = tool_cache.get_stats()["tools"]["read_file"]
        assert stats["hits"] == 1
        assert stats["misses"] == 1
    finally:
        tool_cache.set_current_session(None)
        tool_cache.shared_clear("sess-cache-test")


def test_dynamic_scheduler_batches_readonly_commands_and_disjoint_writes(tmp_path):
    reg = build_default_registry(profile="full")
    calls = [
        {"id": "r1", "function": {"name": "read_file", "arguments": '{"file_path":"a.py"}'}},
        {"id": "q1", "function": {"name": "execute_command", "arguments": '{"command":"git status"}'}},
        {"id": "q2", "function": {"name": "execute_command", "arguments": '{"command":"echo hi"}'}},
        {"id": "m1", "function": {"name": "execute_command", "arguments": '{"command":"pytest tests/"}'}},
        {"id": "e1", "function": {"name": "edit_file", "arguments": '{"file_path":"a.py","target_content":"1","replacement_content":"2"}'}},
        {"id": "e2", "function": {"name": "edit_file", "arguments": '{"file_path":"b.py","target_content":"1","replacement_content":"2"}'}},
        {"id": "e3", "function": {"name": "edit_file", "arguments": '{"file_path":"a.py","target_content":"2","replacement_content":"3"}'}},
    ]
    batches = plan_tool_batches(
        calls,
        reg,
        max_concurrency=8,
        allow_dynamic_parallel=True,
        allow_cross_file_writes=True,
        workdir=str(tmp_path),
    )
    shape = tuple((b.parallel, tuple(c["id"] for c in b.calls)) for b in batches)
    assert shape == (
        (True, ("r1", "q1", "q2")),
        (False, ("m1",)),
        (True, ("e1", "e2")),
        (True, ("e3",)),
    )

    # Without allow_cross_file_writes (e.g. confirm mode), writes stay strictly serial.
    batches_confirm = plan_tool_batches(
        calls,
        reg,
        max_concurrency=8,
        allow_dynamic_parallel=True,
        allow_cross_file_writes=False,
        workdir=str(tmp_path),
    )
    shape_confirm = tuple((b.parallel, tuple(c["id"] for c in b.calls)) for b in batches_confirm)
    assert shape_confirm == (
        (True, ("r1", "q1", "q2")),
        (False, ("m1",)),
        (False, ("e1",)),
        (False, ("e2",)),
        (False, ("e3",)),
    )


def test_parallel_cross_file_edits_propagate_turn_undo_and_restore(tmp_path, monkeypatch):
    reg = build_default_registry(profile="full")
    ws = tmp_path / "ws"
    ws.mkdir()
    for idx in range(3):
        (ws / f"mod_{idx}.py").write_text(f"VAL = {idx}\n", encoding="utf-8")

    manager = MemoryManager(str(tmp_path / "undo.db"))
    storage = configure_default_manager(manager, blob_root=tmp_path / "blobs")
    monkeypatch.setattr("core.turn_undo.service.get_default_storage", lambda: storage)
    manager.add_messages("sess-par-undo", [("user", "hi")])
    sid = storage.resolve_session_id("sess-par-undo")

    with workspace_scope(str(ws)), app_context.permission_mode_scope("full"):
        with fresh_read_guard._LOCK:
            fresh_read_guard._READ_STATE.clear()
        tool_cache.clear_all()
        tool_cache.set_current_session("sess-par-undo")
        cp = storage.create_checkpoint(
            session_id=sid,
            turn_id="turn-par-undo",
            workspace_root=str(ws.resolve()),
            owner_kind=undo_models.OwnerKind.FOREGROUND_TURN,
        )
        undo_recorder.begin_recording(storage, cp)
        try:
            for idx in range(3):
                tools.read_file(f"mod_{idx}.py")

            adapters = ToolAdapterSet(
                read_file=tools.read_file,
                write_file=tools.write_file,
                edit_file=tools.edit_file,
                multi_edit=tools.multi_edit,
                run_subagent=tools.run_subagent,
                manage_task=tools.manage_task,
                show_file_diff=lambda *a, **kw: None,
                get_imom_active_publish_root=lambda: "",
                sandbox_guard=lambda *a, **kw: (None, None),
                sandbox_bypass=tools.sandbox_bypass,
                read_text=lambda p: Path(p).read_text(encoding="utf-8"),
                notify_event=lambda *a, **kw: None,
                mark_plan_turn=lambda *a, **kw: None,
                registry_execute_override=None,
                is_outside_workspace=lambda _p: False,
                safe_print=lambda *a, **kw: None,
            )
            pipeline = ToolPipeline(adapters)
            ctx = ToolExecutionContext(
                event_callback=None,
                parent_session="sess-par-undo",
                parent_turn_id="turn-par-undo",
                cancel_event=None,
                allow_subagents=False,
                permission_owner="test",
                permission_source="test",
                permission_checker=lambda *a, **kw: True,
                registry=reg,
                mcp_manager=None,
            )
            executor = ToolBatchExecutor(pipeline, max_parallel=8)
            edit_calls = [
                {
                    "id": f"e{idx}",
                    "function": {
                        "name": "edit_file",
                        "arguments": json.dumps({
                            "file_path": f"mod_{idx}.py",
                            "target_content": f"VAL = {idx}",
                            "replacement_content": f"VAL = {idx + 10}",
                        }),
                    },
                }
                for idx in range(3)
            ]
            batches = executor.prepare(edit_calls, ctx)
            assert len(batches) == 1 and batches[0].parallel is True

            records = executor.execute(edit_calls, ctx, None)
            assert all(not r.is_error for r in records)
            for idx in range(3):
                assert (ws / f"mod_{idx}.py").read_text(encoding="utf-8") == f"VAL = {idx + 10}\n"

            entries = storage.list_files(cp.checkpoint_id)
            assert len(entries) == 3, f"expected 3 turn_undo files, got {len(entries)}"
        finally:
            undo_recorder.release_context(cp.checkpoint_id)
            tool_cache.set_current_session(None)
            manager.conn.close()


def test_manage_task_status_coalesce_interrupts_on_cancel(monkeypatch):
    import core.task_manager as tm

    fake_snap = tm.TaskStatusSnapshot(
        task_id="bg-cancel-test",
        status="running",
        revision=0,
        terminal=False,
        output="",
        exit_code=None,
    )
    monkeypatch.setattr(tm, "get_task_snapshot", lambda tid: fake_snap if tid == "bg-cancel-test" else None)

    def slow_wait(tid, after_rev, timeout, cancel_event=None):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if cancel_event is not None and cancel_event.is_set():
                return fake_snap
            time.sleep(0.01)
        return fake_snap

    monkeypatch.setattr(tm, "wait_task_change", slow_wait)

    # First call must be instant and have no hint.
    t0 = time.perf_counter()
    first = json.loads(tools.manage_task("status", task_id="bg-cancel-test"))
    assert (time.perf_counter() - t0) < 0.2
    assert "hint" not in first
    assert "changed" not in first

    # Second consecutive unchanged call must wake immediately when cancel_event is set.
    cancel = threading.Event()
    cancel.set()
    t0 = time.perf_counter()
    second = json.loads(tools.manage_task("status", task_id="bg-cancel-test", cancel_event=cancel))
    assert (time.perf_counter() - t0) < 0.2
    assert "action='wait'" in second.get("hint", "")
    assert "changed" not in second

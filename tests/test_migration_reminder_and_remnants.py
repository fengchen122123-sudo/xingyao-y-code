from __future__ import annotations

import json
import os
import sqlite3
import sys
from pathlib import Path

import pytest

from core import data_migration, data_paths
from core.hooks.trust import HookTrustStore, compute_hook_digest, normalize_workspace_identity
from core.lan_server import LanServer
from core.memory import MemoryManager
from core.turn_undo import service as turn_undo_service


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch):
    monkeypatch.delenv("XINGYAOCODE_DATA_DIR", raising=False)
    monkeypatch.delenv("YCODE_DATA_DIR", raising=False)
    monkeypatch.delenv("XINGYAOCODE_ACTIVE_DATA_DIR", raising=False)
    monkeypatch.delenv("XINGYAOCODE_MIGRATION_STATE_DIR", raising=False)
    data_migration._reset_bootstrap_for_tests()
    yield
    data_migration._reset_bootstrap_for_tests()


def test_reminder_once_per_version_matrix(tmp_path):
    home = tmp_path / "home"
    (home / ".ycode").mkdir(parents=True)
    (home / ".ycode" / "config.json").write_text("{}", encoding="utf-8")

    # 1. 同版本主窗口首次认领成功
    c1 = data_migration.claim_migration_reminder("win-1", home=home, env={}, current_version="1.4.10")
    assert c1["should_show"] is True

    # 2. 第二个窗口在租约有效期内不得重复认领
    c2 = data_migration.claim_migration_reminder("win-2", home=home, env={}, current_version="1.4.10")
    assert c2["should_show"] is False
    assert c2["reason"] == "claimed_by_other"

    # 3. 实际渲染确认后同版本不再展示（重启/刷新均不弹）
    ack = data_migration.ack_migration_reminder_shown(c1["claim_id"], home=home, env={}, current_version="1.4.10")
    assert ack["ok"] is True
    c3 = data_migration.claim_migration_reminder("win-1", home=home, env={}, current_version="1.4.10")
    assert c3["should_show"] is False

    # 4. 降级到更低版本不重复提醒
    c_down = data_migration.claim_migration_reminder("win-1", home=home, env={}, current_version="1.4.9")
    assert c_down["should_show"] is False

    # 5. 升级到更高版本（仍使用旧目录）再提示一次
    c_up = data_migration.claim_migration_reminder("win-1", home=home, env={}, current_version="1.4.11")
    assert c_up["should_show"] is True

    # 6. 关闭 / 本版本不再提醒 后不改 selected_root，同版不再提示
    dis = data_migration.dismiss_migration_reminder("dismiss_version", claim_id=c_up["claim_id"], home=home, env={}, current_version="1.4.11")
    assert dis["ok"] is True
    prefs = data_migration.load_migration_preferences(home=home, env={})
    assert prefs["selected_root"] is None
    assert data_migration.claim_migration_reminder("win-1", home=home, env={}, current_version="1.4.11")["should_show"] is False

    # 7. 新装、已迁移、自定义目录均不弹
    h_fresh = tmp_path / "h_fresh"
    h_fresh.mkdir()
    assert data_migration.claim_migration_reminder("win-1", home=h_fresh, env={}, current_version="1.4.11")["should_show"] is False
    assert data_migration.claim_migration_reminder("win-1", home=home, env={"XINGYAOCODE_DATA_DIR": str(tmp_path / "c")}, current_version="1.4.11")["should_show"] is False


def test_reminder_claim_lease_recovery_when_never_acked(tmp_path):
    home = tmp_path / "home"
    (home / ".ycode").mkdir(parents=True)
    (home / ".ycode" / "config.json").write_text("{}", encoding="utf-8")

    # 租约非常短但从未 ack（模拟窗口创建前崩溃/最小化未实际渲染）
    c1 = data_migration.claim_migration_reminder("win-1", home=home, env={}, current_version="1.4.10", lease_seconds=0.01)
    assert c1["should_show"] is True
    import time
    time.sleep(0.05)
    # 到期后可重新认领，提醒机会不被吞掉
    c2 = data_migration.claim_migration_reminder("win-2", home=home, env={}, current_version="1.4.10", lease_seconds=30.0)
    assert c2["should_show"] is True


def test_expanded_whitelist_and_structured_path_rewriting(tmp_path):
    home = tmp_path / "home"
    legacy = home / ".ycode"
    new_root = home / ".xingyaocode"
    (legacy / "skills" / "my-skill").mkdir(parents=True)
    (legacy / "skills" / "my-skill" / "SKILL.md").write_text("# MySkill", encoding="utf-8")
    (legacy / "hooks").mkdir(parents=True)
    hook_script = legacy / "hooks" / "pre.py"
    hook_script.write_text("print('hook')\n", encoding="utf-8")
    (legacy / "mcp_servers").mkdir(parents=True)
    mcp_entry = legacy / "mcp_servers" / "srv.js"
    mcp_entry.write_text("// mcp\n", encoding="utf-8")
    (legacy / "default_workspace").mkdir(parents=True)
    (legacy / "default_workspace" / "note.txt").write_text("ws", encoding="utf-8")
    (legacy / "imom_index").mkdir(parents=True)
    (legacy / "imom_index" / "idx.json").write_text("{}", encoding="utf-8")
    (legacy / "gui-themes").mkdir(parents=True)
    (legacy / "gui-themes" / "custom.json").write_text('{"id":"c"}', encoding="utf-8")
    (legacy / "undo_blobs" / "aa").mkdir(parents=True)
    (legacy / "undo_blobs" / "aa" / "aabb").write_bytes(b"blob")
    (legacy / "undo_transactions").mkdir(parents=True)
    (legacy / "persona.json").write_text('{"agent_name":"星瑶"}', encoding="utf-8")
    (legacy / "decision.json").write_text('{"enabled":false}', encoding="utf-8")
    (legacy / "session_ui.json").write_text('{"s1":{}}', encoding="utf-8")
    (legacy / "system_prompt.md").write_text("custom prompt", encoding="utf-8")
    (legacy / "input_history.txt").write_text("+hello\n", encoding="utf-8")
    (legacy / "ycode.db.bak").write_bytes(b"backup-bytes")
    (legacy / "config.json").write_text('{"providers":[]}', encoding="utf-8")

    # active_skills.json
    skill_md = legacy / "skills" / "my-skill" / "SKILL.md"
    (legacy / "active_skills.json").write_text(json.dumps([str(skill_md), "plain-name"]), encoding="utf-8")

    # mcp.json（保护 env 不被字符串替换）
    (legacy / "mcp.json").write_text(
        json.dumps({
            "mcpServers": {
                "localSrv": {
                    "command": "node",
                    "args": [str(mcp_entry), "--flag"],
                    "cwd": str(legacy / "mcp_servers"),
                    "env": {"SECRET_NOTE": str(legacy / "should_not_touch")},
                }
            }
        }),
        encoding="utf-8",
    )

    # hooks.json + hook_trust.json（保留 revoked，绝不扩大授权）
    hook_cmd = f'python "{hook_script}" --check'
    (legacy / "hooks.json").write_text(
        json.dumps({
            "hooks": {
                "PreToolUse": [{"matcher": "write_file", "command": hook_cmd, "timeout_ms": 5000}]
            }
        }),
        encoding="utf-8",
    )
    old_digest = compute_hook_digest(
        {"event": "PreToolUse", "command": hook_cmd, "matcher": "write_file", "timeout_ms": 5000},
        str(legacy / "hooks.json"),
    )
    ws_id = normalize_workspace_identity(str(tmp_path))
    trust_store = HookTrustStore(store_path=legacy / "hook_trust.json")
    trust_store.revoke(workspace_identity=ws_id, digest=old_digest)

    outcome = data_migration.run_user_data_migration(home=home, env={})
    assert outcome.status == "migrated"
    assert (new_root / "persona.json").is_file()
    assert (new_root / "decision.json").is_file()
    assert (new_root / "session_ui.json").is_file()
    assert (new_root / "system_prompt.md").read_text(encoding="utf-8") == "custom prompt"
    assert (new_root / "input_history.txt").read_text(encoding="utf-8") == "+hello\n"
    assert (new_root / "ycode.db.bak").read_bytes() == b"backup-bytes"
    assert (new_root / "default_workspace" / "note.txt").is_file()
    assert (new_root / "imom_index" / "idx.json").is_file()
    assert (new_root / "gui-themes" / "custom.json").is_file()
    assert (new_root / "undo_blobs" / "aa" / "aabb").is_file()

    # 结构化路径改写校验
    skills_list = json.loads((new_root / "active_skills.json").read_text(encoding="utf-8"))
    assert skills_list[0] == str(new_root / "skills" / "my-skill" / "SKILL.md")
    assert skills_list[1] == "plain-name"

    mcp_cfg = json.loads((new_root / "mcp.json").read_text(encoding="utf-8"))["mcpServers"]["localSrv"]
    assert mcp_cfg["args"][0] == str(new_root / "mcp_servers" / "srv.js")
    assert mcp_cfg["cwd"] == str(new_root / "mcp_servers")
    assert mcp_cfg["env"]["SECRET_NOTE"] == str(legacy / "should_not_touch")

    hooks_cfg = json.loads((new_root / "hooks.json").read_text(encoding="utf-8"))
    new_cmd = hooks_cfg["hooks"]["PreToolUse"][0]["command"]
    assert str(new_root / "hooks" / "pre.py") in new_cmd
    new_digest = compute_hook_digest(
        {"event": "PreToolUse", "command": new_cmd, "matcher": "write_file", "timeout_ms": 5000},
        str(new_root / "hooks.json"),
    )
    migrated_trust = json.loads((new_root / "hook_trust.json").read_text(encoding="utf-8"))
    assert f"{ws_id}::{new_digest}" in migrated_trust["revoked"]


def test_turn_undo_managed_path_compatibility_without_mutating_history(tmp_path, monkeypatch):
    home = tmp_path / "home"
    legacy = home / ".ycode"
    new_root = home / ".xingyaocode"
    (legacy / "default_workspace").mkdir(parents=True)
    managed_file = legacy / "default_workspace" / "hello.txt"
    managed_file.write_text("before", encoding="utf-8")

    external_dir = tmp_path / "external_proj"
    external_dir.mkdir()
    external_file = external_dir / "ext.txt"
    external_file.write_text("ext-before", encoding="utf-8")

    from core.turn_undo import recorder as _rec
    from core.turn_undo.models import NodeKind

    prev_manager = turn_undo_service._default_manager
    prev_storage = turn_undo_service._default_storage
    mm = MemoryManager(db_path=str(legacy / "ycode_gui.db"))
    mm2 = None
    ctx = None
    try:
        mm.add_message("s1", "user", "init")
        sess_id_before = int(
            mm.conn.execute("SELECT id FROM sessions WHERE session_name = 's1'").fetchone()[0]
        )
        turn_undo_service.configure_default_manager(mm, blob_root=legacy / "undo_blobs")

        _, ctx = turn_undo_service.begin_turn(
            session_id=sess_id_before,
            turn_id="turn-1",
            workspace_root=str(legacy / "default_workspace"),
        )
        h1 = _rec.prepare_mutation(
            display_path=str(managed_file),
            after_kind=NodeKind.REGULAR_FILE,
            after_content=b"after",
            tool_name="write_file",
            tool_call_id="tc-1",
        )
        managed_file.write_text("after", encoding="utf-8")
        _rec.verify_after_mutation(h1)

        h2 = _rec.prepare_mutation(
            display_path=str(external_file),
            after_kind=NodeKind.REGULAR_FILE,
            after_content=b"ext-after",
            tool_name="write_file",
            tool_call_id="tc-2",
        )
        external_file.write_text("ext-after", encoding="utf-8")
        _rec.verify_after_mutation(h2)

        turn_undo_service.finish_turn(ctx)
        ctx = None
        mm.close()
        mm = None

        # 迁移到新目录（先固定隔离 state_dir，避免修改 HOME 后前后两次状态目录解析不一致）
        state_dir = tmp_path / "mig_state"
        (legacy / "config.json").write_text("{}", encoding="utf-8")
        res = data_migration.run_user_data_migration(
            home=home,
            env={"XINGYAOCODE_MIGRATION_STATE_DIR": str(state_dir)},
        )
        assert res.status == "migrated"

        monkeypatch.setenv("HOME", str(home))
        monkeypatch.setenv("USERPROFILE", str(home))
        monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
        monkeypatch.setenv("XINGYAOCODE_MIGRATION_STATE_DIR", str(state_dir))
        data_migration.bootstrap_user_data_dir(force=True)

        mm2 = MemoryManager(db_path=str(new_root / "ycode_gui.db"))
        storage2 = turn_undo_service.configure_default_manager(
            mm2, blob_root=new_root / "undo_blobs"
        )
        sess_id = int(
            mm2.conn.execute("SELECT id FROM sessions WHERE session_name = 's1'").fetchone()[0]
        )
        preview, token = turn_undo_service.preview_turn_undo(sess_id, "turn-1")
        assert token
        assert preview.restore_content_count == 2
        exec_res = turn_undo_service.execute_turn_undo(sess_id, "turn-1", token)
        assert exec_res.status.value == "reverted"
        assert (new_root / "default_workspace" / "hello.txt").read_text(encoding="utf-8") == "before"
        assert external_file.read_text(encoding="utf-8") == "ext-before"
        # 历史数据库行原文保持不动
        rows = storage2.list_files(preview.checkpoint_id)
        canonical_paths = [r.canonical_path for r in rows]
        assert any(str(legacy).lower() in p.lower() for p in canonical_paths)
        assert any(str(external_file).lower() == p.lower() for p in canonical_paths)
    finally:
        if ctx is not None:
            try:
                _rec.release_context(ctx.checkpoint_id)
            except Exception:
                pass
        _rec.unbind_thread()
        turn_undo_service._default_manager = prev_manager
        turn_undo_service._default_storage = prev_storage
        if mm is not None:
            mm.close()
        if mm2 is not None:
            mm2.close()


def test_remnant_inspector_and_idempotent_supplemental_fill(tmp_path):
    home = tmp_path / "home"
    legacy = home / ".ycode"
    new_root = home / ".xingyaocode"
    legacy.mkdir(parents=True)
    new_root.mkdir(parents=True)

    # 新目录已有正式库与新配置
    mm_new = MemoryManager(db_path=str(new_root / "ycode_gui.db"))
    mm_new.add_message("new-sess", "user", "新库正式对话")
    mm_new.close()
    (new_root / "config.json").write_text('{"active_model_id": "new-model"}', encoding="utf-8")
    (new_root / "permissions.json").write_text('{"allow":["a"]}', encoding="utf-8")

    # 旧目录存在：遗漏文件、完全相同文件、冲突文件、旧库、缓存组、未知自定义目录
    (legacy / "persona.json").write_text('{"agent_name": "星瑶"}', encoding="utf-8")
    (legacy / "permissions.json").write_text('{"allow":["a"]}', encoding="utf-8")
    (legacy / "config.json").write_text('{"active_model_id": "old-model"}', encoding="utf-8")
    mm_old = MemoryManager(db_path=str(legacy / "ycode_gui.db"))
    mm_old.add_message("old-sess", "user", "旧库对话")
    mm_old.close()
    (legacy / "logs").mkdir()
    (legacy / "logs" / "old.log").write_text("log", encoding="utf-8")
    (legacy / "my_notes").mkdir()
    (legacy / "my_notes" / "todo.txt").write_text("keep", encoding="utf-8")

    state_dir = data_paths.get_migration_state_dir(home=home, env={})
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "migration_active.json").write_text(
        json.dumps({"version": 1, "tx_id": "done-1", "stage": data_migration.STAGE_DONE, "expected_root_files": ["ycode_gui.db"]}),
        encoding="utf-8",
    )

    rep = data_migration.inspect_legacy_remnants(home=home, env={})
    assert rep["ok"] is True
    s = rep["summary"]
    assert s["missing_count"] == 1
    assert s["identical_count"] == 1
    assert s["conflict_count"] == 1
    assert s["legacy_db_count"] == 1
    assert s["cache_group_count"] == 1
    assert s["unknown_top_count"] == 1

    res = data_migration.apply_legacy_remnants_plan(
        rep["plan_id"],
        copy_missing=True,
        clean_identical=True,
        clean_caches=True,
        preserve_unknown=False,
        home=home,
        env={},
    )
    assert res["ok"] is True
    assert res["copied_count"] == 1
    # 缺失文件已补齐且旧件清理
    assert (new_root / "persona.json").is_file()
    assert not (legacy / "persona.json").exists()
    # 相同旧文件已清理
    assert not (legacy / "permissions.json").exists()
    # 冲突文件、旧库、未知文件都未被覆盖或删除
    assert json.loads((new_root / "config.json").read_text("utf-8"))["active_model_id"] == "new-model"
    assert json.loads((legacy / "config.json").read_text("utf-8"))["active_model_id"] == "old-model"
    assert (legacy / "ycode_gui.db").is_file()
    assert (legacy / "my_notes" / "todo.txt").is_file()

    # 幂等重复运行
    rep2 = data_migration.inspect_legacy_remnants(home=home, env={})
    res2 = data_migration.apply_legacy_remnants_plan(rep2["plan_id"], home=home, env={})
    assert res2["ok"] is True
    assert res2["copied_count"] == 0


def test_worker_cancel_before_switching_and_lan_blacklist(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".ycode").mkdir(parents=True)
    (home / ".ycode" / "config.json").write_text('{"providers":[]}', encoding="utf-8")

    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("XINGYAOCODE_MIGRATION_STATE_DIR", str(tmp_path / "mig_state"))

    prep = data_migration.prepare_migration_transaction()
    assert prep["ok"] is True
    tx_id = prep["tx_id"]
    data_migration.request_migration_cancel(tx_id)

    from core.migration_worker import run_worker_main

    code = run_worker_main(["--tx-id", tx_id, "--no-ui"])
    assert code == 0
    assert not (home / ".xingyaocode").exists()
    assert (home / ".ycode" / "config.json").is_file()

    # LAN 黑名单必须拦截全部新增桌面迁移方法，绝不进入真实桥接
    expected_forbidden = {
        "get_data_migration_status",
        "claim_migration_reminder",
        "ack_migration_reminder_shown",
        "dismiss_migration_reminder",
        "start_migration_preflight",
        "cancel_migration_preflight",
        "start_data_migration",
        "cancel_data_migration",
        "get_migration_progress",
        "retry_migration_cleanup",
        "resolve_dual_dir_conflict",
        "recover_interrupted_migration",
        "inspect_legacy_remnants",
        "apply_legacy_remnants_plan",
    }
    assert expected_forbidden.issubset(LanServer.FORBIDDEN_METHODS)

    class _SentinelBridge:
        called = False

        def get_data_migration_status(self):
            self.called = True
            return {}

    bridge = _SentinelBridge()
    srv = LanServer(bridge=bridge, port=0)
    resp = srv.dispatch_rpc("get_data_migration_status", [])
    assert resp.get("error", {}).get("code") == "method_not_allowed"
    assert bridge.called is False

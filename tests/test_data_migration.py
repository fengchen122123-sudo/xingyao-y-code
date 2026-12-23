from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import sys
import threading
from pathlib import Path

import pytest

from core import credentials, data_migration, data_paths
from core.automation.storage import AutomationStorage
from core.memory import MemoryManager


@pytest.fixture(autouse=True)
def _isolate_migration_env(monkeypatch, tmp_path):
    monkeypatch.delenv("XINGYAOCODE_DATA_DIR", raising=False)
    monkeypatch.delenv("YCODE_DATA_DIR", raising=False)
    monkeypatch.delenv("XINGYAOCODE_MIGRATION_STATE_DIR", raising=False)
    data_migration._reset_bootstrap_for_tests()
    credentials._reset_entropy_cache()
    yield
    data_migration._reset_bootstrap_for_tests()
    credentials._reset_entropy_cache()


def _make_uncheckpointed_wal_db(target_db: Path, seed_fn) -> None:
    """生成带未合并 -wal 帧的真实 SQLite WAL 库，模拟旧版异常退出后的最后一条已提交消息。"""
    work_dir = target_db.parent / ("_wal_src_" + target_db.stem)
    work_dir.mkdir(parents=True, exist_ok=True)
    src_db = work_dir / target_db.name
    mm = MemoryManager(db_path=str(src_db))
    try:
        mm.conn.execute("PRAGMA journal_mode=WAL")
        mm.conn.execute("PRAGMA wal_autocheckpoint=0")
        seed_fn(mm)
        mm.conn.commit()
        shutil.copy2(src_db, target_db)
        for suf in ("-wal", "-shm"):
            sc = Path(str(src_db) + suf)
            if sc.exists():
                shutil.copy2(sc, Path(str(target_db) + suf))
    finally:
        mm.close()
        shutil.rmtree(work_dir, ignore_errors=True)


def _seed_synthetic_legacy(home: Path, tmp_path: Path, monkeypatch) -> dict[str, str]:
    legacy = home / ".ycode"
    legacy.mkdir(parents=True, exist_ok=True)

    # 准备 local: 凭据（使用临时 linux 模拟以稳定测试 .master.key）+ Windows DPAPI + mocked keyring
    from cryptography.fernet import Fernet

    secrets_dir = legacy / "secrets"
    secrets_dir.mkdir(parents=True, exist_ok=True)
    master_key = Fernet.generate_key()
    (secrets_dir / ".master.key").write_bytes(master_key)
    local_token = "local:" + Fernet(master_key).encrypt(b"sk-local-secret").decode("ascii")

    dpapi_token = ""
    if sys.platform == "win32":
        dpapi_token = credentials.protect_secret("sk-dpapi-secret")

    external_skill_dir = tmp_path / "external_skills"
    external_skill_dir.mkdir(parents=True, exist_ok=True)
    external_electron = tmp_path / "tools" / "electron.exe"
    external_electron.parent.mkdir(parents=True, exist_ok=True)
    external_electron.write_text("exe", encoding="utf-8")

    cfg = {
        "active_model_id": "m1",
        "permission_mode": "accept_edits",
        "ai_output_dir": str(legacy / "tmp"),
        "skill_search_paths": [str(legacy / "extra_skills"), str(external_skill_dir)],
        "pet_electron_path": str(external_electron),
        "providers": [
            {
                "id": "p1",
                "name": "P1",
                "base_url": "https://api.example.com/v1",
                "api_key": local_token,
                "models": [{"id": "m1", "name": "m1", "litellm_model": "openai/m1"}],
            },
            *(
                [{
                    "id": "p2",
                    "name": "P2",
                    "base_url": "https://api2.example.com/v1",
                    "api_key": dpapi_token,
                    "models": [],
                }]
                if dpapi_token
                else []
            ),
        ],
    }
    (legacy / "config.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    (legacy / "mcp.json").write_text(
        json.dumps(
            {"mcpServers": {"srv": {"command": "npx", "args": [], "env": {"API_KEY": local_token}}}},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (legacy / "permissions.json").write_text(json.dumps({"allow": ["pytest"]}), encoding="utf-8")
    (legacy / "plugin_removed.json").write_text(json.dumps(["unused_plugin"]), encoding="utf-8")
    (legacy / "active_skills.json").write_text(json.dumps(["my-skill"]), encoding="utf-8")

    # 记忆、技能、插件、附件、图片、成长
    (legacy / "memory").mkdir(exist_ok=True)
    (legacy / "memory" / "MEMORY.md").write_text("# 长期记忆\n- 偏好简洁\n", encoding="utf-8")
    (legacy / "skills" / "my-skill").mkdir(parents=True, exist_ok=True)
    (legacy / "skills" / "my-skill" / "SKILL.md").write_text("# Skill", encoding="utf-8")
    (legacy / "plugins" / "custom_plug").mkdir(parents=True, exist_ok=True)
    (legacy / "plugins" / "custom_plug" / "plugin.json").write_text('{"name":"custom_plug"}', encoding="utf-8")
    (legacy / "attachments").mkdir(exist_ok=True)
    (legacy / "attachments" / "spec.txt").write_text("附件原文", encoding="utf-8")
    (legacy / "images").mkdir(exist_ok=True)
    (legacy / "images" / "shot.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
    (legacy / "self").mkdir(exist_ok=True)
    (legacy / "self" / "model.json").write_text('{"stage":"growing"}', encoding="utf-8")

    # CLI 库 ycode.db（含未合并 WAL 的最后一条已提交消息）
    def _seed_cli(mm: MemoryManager):
        mm.add_message("cli-sess", "user", "请保留消息里的 ~/.ycode/skills 文本不要改写")
        mm.add_message("cli-sess", "assistant", "已记录 WAL 末条消息")

    _make_uncheckpointed_wal_db(legacy / "ycode.db", _seed_cli)

    # GUI 库 ycode_gui.db（含摘要代次、自动化任务及运行历史、中断中的 harness turn）
    gui_mm = MemoryManager(db_path=str(legacy / "ycode_gui.db"))
    try:
        gui_mm.add_message("gui-sess", "user", "你好星瑶")
        gui_mm.add_message("gui-sess", "assistant", "你好，我在")
        gui_mm.archive_summary_generation("gui-sess", "第一代摘要", "主题A", 1)
        storage = AutomationStorage(gui_mm)
        tid = storage.save_task({
            "name": "晨间巡检",
            "trigger_type": "startup",
            "trigger_config": {},
            "prompt": "检查状态",
        })
        task = storage.get_task(tid)
        storage.create_run(task, trigger_kind="manual", status="completed")
        sess_row = gui_mm.conn.execute(
            "SELECT id FROM sessions WHERE session_name = ?", ("gui-sess",)
        ).fetchone()
        gui_mm.conn.execute(
            "INSERT INTO harness_owners (owner_id, heartbeat_at_ms) VALUES (?, ?)",
            ("owner-1", 1000),
        )
        gui_mm.conn.execute(
            """
            INSERT INTO harness_turns (
                turn_id, session_id, owner_id, status, started_at_ms, finished_at_ms
            ) VALUES (?, ?, ?, ?, ?, NULL)
            """,
            ("turn-int-1", int(sess_row[0]), "owner-1", "interrupted", 999),
        )
        gui_mm.conn.commit()
    finally:
        gui_mm.close()

    # harness/rules.db
    rules_db = legacy / "harness" / "rules.db"
    rules_db.parent.mkdir(parents=True, exist_ok=True)
    rconn = sqlite3.connect(str(rules_db))
    try:
        rconn.execute(
            "CREATE TABLE IF NOT EXISTS harness_rule(id TEXT PRIMARY KEY, must TEXT NOT NULL)"
        )
        rconn.execute("INSERT INTO harness_rule(id, must) VALUES ('r1', '先跑测试')")
        rconn.commit()
    finally:
        rconn.close()

    return {
        "local_token": local_token,
        "dpapi_token": dpapi_token,
        "external_skill_dir": str(external_skill_dir),
        "external_electron": str(external_electron),
    }


def test_env_precedence_and_custom_dir_never_migrated(tmp_path):
    home = tmp_path / "home"
    (home / ".ycode").mkdir(parents=True)
    ((home / ".ycode") / "config.json").write_text('{"active_model_id": "legacy"}', encoding="utf-8")

    custom_legacy = tmp_path / "custom-ycode"
    custom_new = tmp_path / "custom-xingyao"
    res_legacy = data_paths.resolve_data_dir(home=home, env={"YCODE_DATA_DIR": str(custom_legacy)})
    assert res_legacy.path == custom_legacy and res_legacy.source == "env_legacy" and res_legacy.is_custom

    res_both = data_paths.resolve_data_dir(
        home=home,
        env={"YCODE_DATA_DIR": str(custom_legacy), "XINGYAOCODE_DATA_DIR": str(custom_new)},
    )
    assert res_both.path == custom_new and res_both.source == "env_new" and res_both.is_custom

    outcome = data_migration.run_user_data_migration(
        home=home,
        env={"XINGYAOCODE_DATA_DIR": str(custom_new)},
    )
    assert outcome.status == "custom_dir"
    assert outcome.active_dir == custom_new
    assert (home / ".ycode" / "config.json").exists()
    assert not (home / ".xingyaocode").exists()


def test_fresh_install_initializes_new_dir_without_legacy(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    outcome = data_migration.run_user_data_migration(home=home, env={})
    assert outcome.status == "fresh"
    assert outcome.active_dir == home / ".xingyaocode"
    assert not (home / ".ycode").exists()


def test_full_upgrade_migrates_all_data_and_cleans_immediately(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    seeded = _seed_synthetic_legacy(home, tmp_path, monkeypatch)

    # 未知文件、用户自定义目录、项目级 .ycode 必须不被误删/改写
    ((home / ".ycode") / "custom_user_notes.txt").write_text("keep-me", encoding="utf-8")
    ((home / ".ycode") / "my_custom_dir").mkdir()
    ((home / ".ycode") / "my_custom_dir" / "a.txt").write_text("keep-dir", encoding="utf-8")
    project_ycode = tmp_path / "project" / ".ycode"
    project_ycode.mkdir(parents=True)
    (project_ycode / "hooks.json").write_text('{"project": true}', encoding="utf-8")

    outcome = data_migration.run_user_data_migration(home=home, env={})
    assert outcome.status == "migrated"
    new_root = home / ".xingyaocode"
    assert outcome.active_dir == new_root
    assert new_root.is_dir()

    # 1. 立即清理：已知旧文件全部删光；未知文件与自定义目录仍留在原处保护
    assert not (home / ".ycode" / "config.json").exists()
    assert not (home / ".ycode" / "ycode.db").exists()
    assert not (home / ".ycode" / "ycode_gui.db").exists()
    assert (home / ".ycode" / "custom_user_notes.txt").read_text(encoding="utf-8") == "keep-me"
    assert (home / ".ycode" / "my_custom_dir" / "a.txt").read_text(encoding="utf-8") == "keep-dir"
    assert (project_ycode / "hooks.json").read_text(encoding="utf-8") == '{"project": true}'

    # 2. 配置路径重写 & 外部绝对路径告警
    migrated_cfg = json.loads((new_root / "config.json").read_text(encoding="utf-8"))
    assert migrated_cfg["ai_output_dir"] == str(new_root / "tmp")
    assert migrated_cfg["skill_search_paths"] == [
        str(new_root / "extra_skills"),
        seeded["external_skill_dir"],
    ]
    assert migrated_cfg["pet_electron_path"] == seeded["external_electron"]
    assert any("pet_electron_path" in w for w in outcome.external_path_warnings)

    # 3. 凭据解密正常（无需重填）
    with data_migration._credentials_local_dir_scope(new_root):
        assert credentials.unprotect_secret(seeded["local_token"]) == "sk-local-secret"
        if seeded["dpapi_token"]:
            assert credentials.unprotect_secret(seeded["dpapi_token"]) == "sk-dpapi-secret"

    # 4. SQLite WAL 末条消息、消息正文不做文本替换、摘要代次、自动化、harness 中断态、rules.db 全部完好
    cli_mm = MemoryManager(db_path=str(new_root / "ycode.db"))
    try:
        hist = cli_mm.get_history_for_llm("cli-sess")
        contents = [m["content"] for m in hist]
        assert "请保留消息里的 ~/.ycode/skills 文本不要改写" in contents
        assert "已记录 WAL 末条消息" in contents
    finally:
        cli_mm.close()

    gui_mm = MemoryManager(db_path=str(new_root / "ycode_gui.db"))
    try:
        rows, total = gui_mm.get_summary_generation_index("gui-sess")
        assert total == 1 and rows[0]["topics"] == "主题A"
        storage = AutomationStorage(gui_mm)
        tasks = storage.list_tasks()
        assert len(tasks) == 1 and tasks[0]["name"] == "晨间巡检"
        runs = storage.list_runs(tasks[0]["id"])
        assert len(runs) == 1 and runs[0]["status"] == "completed"
        turn_row = gui_mm.conn.execute(
            "SELECT status FROM harness_turns WHERE turn_id = 'turn-int-1'"
        ).fetchone()
        assert turn_row == ("interrupted",)
    finally:
        gui_mm.close()

    rconn = sqlite3.connect(str(new_root / "harness" / "rules.db"))
    try:
        assert rconn.execute("SELECT id, must FROM harness_rule").fetchall() == [("r1", "先跑测试")]
    finally:
        rconn.close()

    # 5. 二次启动：不重复迁移、不再生旧数据
    second = data_migration.run_user_data_migration(home=home, env={})
    assert second.status == "already_new"
    assert second.active_dir == new_root
    assert not (home / ".ycode" / "ycode.db").exists()


def test_clean_legacy_dir_is_completely_removed_after_migration(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    legacy = home / ".ycode"
    legacy.mkdir()
    (legacy / "config.json").write_text('{"active_model_id": null, "providers": []}', encoding="utf-8")
    mm = MemoryManager(db_path=str(legacy / "ycode.db"))
    mm.add_message("s1", "user", "hi")
    mm.close()

    # 验证单库（仅有 ycode.db，无 ycode_gui.db）迁移并立即删空旧目录
    outcome = data_migration.run_user_data_migration(home=home, env={})
    assert outcome.status == "migrated"
    assert not legacy.exists()
    assert (home / ".xingyaocode" / "ycode.db").is_file()

    # 二次启动
    second = data_migration.run_user_data_migration(home=home, env={})
    assert second.status == "already_new"
    assert not legacy.exists()


def test_rollback_on_staged_checksum_mismatch(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    legacy = home / ".ycode"
    legacy.mkdir()
    (legacy / "config.json").write_text('{"active_model_id": null, "providers": []}', encoding="utf-8")
    (legacy / "permissions.json").write_text('{"allow": ["pytest"]}', encoding="utf-8")

    def _corrupt_in_staged(stage, state):
        if stage == data_migration.STAGE_STAGED:
            staged_perm = home / state["staging_name"] / "permissions.json"
            staged_perm.write_text('{"tampered": true}', encoding="utf-8")

    outcome = data_migration.run_user_data_migration(
        home=home, env={}, stage_hook=_corrupt_in_staged
    )
    assert outcome.status == "rolled_back"
    assert outcome.notice == data_migration.NOTICE_ROLLED_BACK
    assert outcome.active_dir == legacy
    assert not (home / ".xingyaocode").exists()
    assert json.loads((legacy / "permissions.json").read_text("utf-8")) == {"allow": ["pytest"]}


def test_rollback_when_credential_decryption_fails_without_regenerating_key(tmp_path, monkeypatch):
    from cryptography.fernet import Fernet

    home = tmp_path / "home"
    home.mkdir()
    legacy = home / ".ycode"
    (legacy / "secrets").mkdir(parents=True)
    key = Fernet.generate_key()
    (legacy / "secrets" / ".master.key").write_bytes(key)
    token = "local:" + Fernet(key).encrypt(b"my-api-key").decode("ascii")
    (legacy / "config.json").write_text(
        json.dumps({"providers": [{"id": "p", "api_key": token}]}),
        encoding="utf-8",
    )

    def _break_staged_key(stage, state):
        if stage == data_migration.STAGE_STAGED:
            # 模拟暂存目录密钥缺失：绝不允许自动生成新密钥覆盖
            (home / state["staging_name"] / "secrets" / ".master.key").unlink()

    outcome = data_migration.run_user_data_migration(
        home=home, env={}, stage_hook=_break_staged_key
    )
    assert outcome.status == "rolled_back"
    assert outcome.notice == data_migration.NOTICE_ROLLED_BACK
    assert not (home / ".xingyaocode").exists()
    assert (legacy / "secrets" / ".master.key").read_bytes() == key


def test_rollback_on_post_switch_init_failure_undoes_rename(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    legacy = home / ".ycode"
    legacy.mkdir()
    (legacy / "config.json").write_text('{"active_model_id": null, "providers": []}', encoding="utf-8")

    def _boom(_new_root: Path):
        raise RuntimeError("模拟切换后初始化失败")

    outcome = data_migration.run_user_data_migration(
        home=home, env={}, post_switch_check=_boom
    )
    assert outcome.status == "rolled_back"
    assert outcome.notice == data_migration.NOTICE_ROLLED_BACK
    assert outcome.active_dir == legacy
    assert not (home / ".xingyaocode").exists()
    assert (legacy / "config.json").is_file()


@pytest.mark.parametrize(
    "crash_stage",
    [
        data_migration.STAGE_PREPARED,
        data_migration.STAGE_STAGED,
        data_migration.STAGE_VALIDATED,
        data_migration.STAGE_SWITCHING,
        data_migration.STAGE_COMMITTED,
    ],
)
def test_crash_recovery_at_every_stage(tmp_path, crash_stage):
    home = tmp_path / "home"
    home.mkdir()
    legacy = home / ".ycode"
    legacy.mkdir()
    (legacy / "config.json").write_text('{"active_model_id": "m1", "providers": []}', encoding="utf-8")
    mm = MemoryManager(db_path=str(legacy / "ycode.db"))
    mm.add_message("s", "user", "crash-test")
    mm.close()

    class _CrashAbort(BaseException):
        pass

    def _abort_at(stage, _state):
        if stage == crash_stage:
            raise _CrashAbort(stage)

    with pytest.raises(_CrashAbort):
        data_migration.run_user_data_migration(home=home, env={}, stage_hook=_abort_at)

    # 模拟 SWITCHING 在 os.replace 之后崩溃：把 staged 改名为 .xingyaocode 以覆盖切换后中断分支
    state_file = data_paths.get_migration_state_dir(home=home, env={}) / "migration_state.json"
    state = json.loads(state_file.read_text(encoding="utf-8"))
    if crash_stage == data_migration.STAGE_SWITCHING:
        os.replace(home / state["staging_name"], home / ".xingyaocode")

    recovered = data_migration.run_user_data_migration(home=home, env={})
    if crash_stage == data_migration.STAGE_SWITCHING:
        # SWITCHING 未提交，优先回滚至原目录；再次启动再完整迁移成功
        assert recovered.status == "rolled_back"
        assert recovered.active_dir == legacy
        assert not (home / ".xingyaocode").exists()
        retried = data_migration.run_user_data_migration(home=home, env={})
        assert retried.status == "migrated"
    else:
        # PREPARED/STAGED/VALIDATED 自动清掉暂存并重跑；COMMITTED 直接继续清理并完成
        assert recovered.status == "migrated"

    assert (home / ".xingyaocode" / "ycode.db").is_file()
    assert not legacy.exists()


def test_switching_recovery_rejects_unmatched_existing_new_dir(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    (home / ".ycode").mkdir()
    (home / ".ycode" / "config.json").write_text("{}", encoding="utf-8")
    (home / ".xingyaocode").mkdir()
    (home / ".xingyaocode" / "config.json").write_text('{"user": "independent"}', encoding="utf-8")

    state_dir = data_paths.get_migration_state_dir(home=home, env={})
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "migration_state.json").write_text(
        json.dumps({
            "version": 1,
            "tx_id": "abc",
            "stage": data_migration.STAGE_SWITCHING,
            "staging_name": ".xingyaocode.migrating-0123456789abcdef-12345678",
            "staging_marker": "expected-marker",
            "manifest": {"files": {}, "dbs": {}, "skipped": []},
        }),
        encoding="utf-8",
    )

    outcome = data_migration.run_user_data_migration(home=home, env={})
    assert outcome.status == "dual_dir_conflict"
    assert outcome.block_writes is True
    assert (home / ".ycode" / "config.json").is_file()
    assert (home / ".xingyaocode" / "config.json").is_file()


def test_tampered_paths_in_state_cannot_delete_outside_files(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    (home / ".ycode").mkdir()
    (home / ".xingyaocode").mkdir()
    outside = tmp_path / "outside_important.txt"
    outside.write_text("do-not-delete", encoding="utf-8")

    state_dir = data_paths.get_migration_state_dir(home=home, env={})
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "migration_state.json").write_text(
        json.dumps({
            "version": 1,
            "tx_id": "abc",
            "stage": data_migration.STAGE_COMMITTED,
            "staging_name": "../outside",
            "staging_marker": "m",
            "manifest": {
                "files": {"../outside_important.txt": {"stat": {"size": 13}, "sha256": hashlib.sha256(b"do-not-delete").hexdigest()}},
                "dbs": {},
                "skipped": [],
            },
        }),
        encoding="utf-8",
    )

    outcome = data_migration.run_user_data_migration(home=home, env={})
    assert outcome.status == "migrated"
    assert outside.read_text(encoding="utf-8") == "do-not-delete"


def test_legacy_in_use_blocks_migration_without_killing(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    legacy = home / ".ycode"
    legacy.mkdir()
    (legacy / "config.json").write_text("{}", encoding="utf-8")
    (legacy / "gui_instance.json").write_text(json.dumps({"pid": 999999}), encoding="utf-8")
    monkeypatch.setattr(data_migration, "_pid_alive", lambda pid: pid == 999999)

    outcome = data_migration.run_user_data_migration(home=home, env={})
    assert outcome.status == "legacy_in_use"
    assert outcome.notice == data_migration.NOTICE_LEGACY_IN_USE
    assert outcome.block_writes is True
    assert not (home / ".xingyaocode").exists()


def test_post_commit_locked_file_retries_on_next_launch(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    legacy = home / ".ycode"
    legacy.mkdir()
    (legacy / "config.json").write_text('{"active_model_id": null, "providers": []}', encoding="utf-8")
    (legacy / "permissions.json").write_text('{"allow": []}', encoding="utf-8")

    real_remove = os.remove

    def _locked_remove(path, *args, **kwargs):
        if Path(path).name == "permissions.json" and Path(path).parent.name == ".ycode":
            raise PermissionError("模拟文件被占用")
        return real_remove(path, *args, **kwargs)

    monkeypatch.setattr(data_migration.os, "remove", _locked_remove)
    first = data_migration.run_user_data_migration(home=home, env={})
    assert first.status == "cleanup_pending"
    assert first.notice == data_migration.NOTICE_CLEANUP_PENDING
    assert first.active_dir == home / ".xingyaocode"
    assert "permissions.json" in first.remaining_cleanup
    assert (legacy / "permissions.json").is_file()
    assert not (legacy / "config.json").exists()

    # 解除占用后再次启动，仅清理残留并完成到 DONE，然后正常进入 already_new
    monkeypatch.setattr(data_migration.os, "remove", real_remove)
    second = data_migration.run_user_data_migration(home=home, env={})
    assert second.status == "migrated"
    assert second.active_dir == home / ".xingyaocode"
    assert not legacy.exists()

    third = data_migration.run_user_data_migration(home=home, env={})
    assert third.status == "already_new"


def test_dual_dir_conflict_preserves_both_and_blocks_writes(tmp_path):
    home = tmp_path / "home"
    (home / ".ycode").mkdir(parents=True)
    (home / ".ycode" / "config.json").write_text('{"from": "old"}', encoding="utf-8")
    (home / ".xingyaocode").mkdir(parents=True)
    (home / ".xingyaocode" / "config.json").write_text('{"from": "new"}', encoding="utf-8")

    outcome = data_migration.run_user_data_migration(home=home, env={})
    assert outcome.status == "dual_dir_conflict"
    assert outcome.notice == data_migration.NOTICE_DUAL_DIR_CONFLICT
    assert outcome.block_writes is True
    assert json.loads((home / ".ycode" / "config.json").read_text("utf-8"))["from"] == "old"
    assert json.loads((home / ".xingyaocode" / "config.json").read_text("utf-8"))["from"] == "new"


def test_concurrent_gui_and_cli_startup_migrates_exactly_once(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    legacy = home / ".ycode"
    legacy.mkdir()
    (legacy / "config.json").write_text('{"active_model_id": null, "providers": []}', encoding="utf-8")
    mm = MemoryManager(db_path=str(legacy / "ycode.db"))
    mm.add_message("s", "user", "concurrent")
    mm.close()

    barrier = threading.Barrier(2)
    outcomes = []
    lock = threading.Lock()

    def _worker():
        barrier.wait(timeout=5)
        res = data_migration.run_user_data_migration(home=home, env={})
        with lock:
            outcomes.append(res)

    t1 = threading.Thread(target=_worker)
    t2 = threading.Thread(target=_worker)
    t1.start()
    t2.start()
    t1.join(timeout=15)
    t2.join(timeout=15)

    statuses = sorted(o.status for o in outcomes)
    assert statuses == ["already_new", "migrated"]
    assert all(o.active_dir == home / ".xingyaocode" for o in outcomes)
    assert not legacy.exists()


def test_insufficient_disk_space_blocks_cleanly(tmp_path):
    home = tmp_path / "home"
    legacy = home / ".ycode"
    legacy.mkdir(parents=True)
    (legacy / "config.json").write_text('{"active_model_id": null}', encoding="utf-8")

    outcome = data_migration.run_user_data_migration(
        home=home,
        env={},
        disk_usage_fn=lambda _p: (1000, 999, 1024),
    )
    assert outcome.status == "blocked"
    assert outcome.block_writes is True
    assert outcome.active_dir == legacy
    assert not (home / ".xingyaocode").exists()


def test_identity_guard_defers_elevated_mismatched_admin_or_system(tmp_path, monkeypatch):
    home = tmp_path / "home"
    legacy = home / ".ycode"
    legacy.mkdir(parents=True)
    (legacy / "config.json").write_text('{"active_model_id": null}', encoding="utf-8")

    # 1. 可注入身份校验（模拟管理员代输凭据 / SYSTEM 账户）
    deferred = data_migration.run_user_data_migration(
        home=home,
        env={},
        identity_checker=lambda _p: (False, "身份不一致"),
    )
    assert deferred.status == "deferred_elevated"
    assert deferred.block_writes is True
    assert not (home / ".xingyaocode").exists()

    # 2. 默认身份校验在 Windows 下遇到 IsUserAnAdmin=True 且目录属主 SID 不同时暂缓
    if sys.platform == "win32":
        monkeypatch.setattr(data_migration, "_windows_current_token_sid", lambda: "S-1-5-21-1000")
        monkeypatch.setattr(data_migration, "_windows_path_owner_sid", lambda _p: "S-1-5-21-2000")
        fake_shell32 = type("Shell32", (), {"IsUserAnAdmin": staticmethod(lambda: 1)})()
        monkeypatch.setattr(data_migration.ctypes.windll, "shell32", fake_shell32)
        ok, reason = data_migration._default_identity_checker(legacy)
        assert ok is False and "所有者身份不一致" in reason


def test_permission_denied_rolls_back_without_acl_or_elevation(tmp_path, monkeypatch):
    home = tmp_path / "home"
    legacy = home / ".ycode"
    legacy.mkdir(parents=True)
    (legacy / "config.json").write_text('{"active_model_id": null}', encoding="utf-8")

    real_copy2 = data_migration.shutil.copy2

    def _deny_copy(src, dst, *args, **kwargs):
        if Path(src).name == "config.json":
            raise PermissionError("拒绝访问")
        return real_copy2(src, dst, *args, **kwargs)

    monkeypatch.setattr(data_migration.shutil, "copy2", _deny_copy)
    outcome = data_migration.run_user_data_migration(home=home, env={})
    assert outcome.status == "rolled_back"
    assert outcome.notice == data_migration.NOTICE_ROLLED_BACK
    assert outcome.active_dir == legacy
    assert not (home / ".xingyaocode").exists()
    assert (legacy / "config.json").is_file()


def test_keyring_and_top_level_secrets_verified_during_migration(tmp_path, monkeypatch):
    home = tmp_path / "home"
    legacy = home / ".ycode"
    legacy.mkdir(parents=True)

    fake_keyring = type(
        "FakeKeyring",
        (),
        {"get_password": staticmethod(lambda service, account: "feishu-secret-val" if account == "acc1" else None)},
    )
    monkeypatch.setitem(sys.modules, "keyring", fake_keyring)
    (legacy / "config.json").write_text(
        json.dumps({"feishu_app_secret": "keyring:acc1", "providers": []}),
        encoding="utf-8",
    )

    ok_outcome = data_migration.run_user_data_migration(home=home, env={})
    assert ok_outcome.status == "migrated"
    assert (home / ".xingyaocode" / "config.json").is_file()

    # 若原本可解而迁移后校验阶段解密失败，必须回滚（绝不掩盖）
    home2 = tmp_path / "home2"
    legacy2 = home2 / ".ycode"
    legacy2.mkdir(parents=True)
    (legacy2 / "config.json").write_text(
        json.dumps({"feishu_app_secret": "keyring:acc1", "providers": []}),
        encoding="utf-8",
    )

    calls = {"n": 0}

    def _get_pw_fail_on_second(service, account):
        calls["n"] += 1
        if calls["n"] == 1 and account == "acc1":
            return "feishu-secret-val"
        return None

    monkeypatch.setitem(
        sys.modules,
        "keyring",
        type("FlakyKeyring", (), {"get_password": staticmethod(_get_pw_fail_on_second)}),
    )

    bad_outcome = data_migration.run_user_data_migration(home=home2, env={})
    assert bad_outcome.status == "rolled_back"
    assert not (home2 / ".xingyaocode").exists()


def test_migrated_automation_tasks_run_without_duplication(tmp_path):
    from core.automation.scheduling import compute_next_run
    from core.automation.storage import AutomationStorage
    from core.memory import MemoryManager

    home = tmp_path / "home"
    legacy = home / ".ycode"
    legacy.mkdir(parents=True)
    now = 1_800_000_000.0

    mgr1 = MemoryManager(db_path=str(legacy / "ycode_gui.db"))
    try:
        storage1 = AutomationStorage(mgr1)
        already_done_id = storage1.save_task({
            "name": "already-ran",
            "trigger_type": "interval",
            "trigger_config": {"interval_minutes": 60},
            "prompt": "already executed",
        })
        storage1.set_next_run_raw(already_done_id, now + 3600)
        prev_run = storage1.create_run(
            storage1.get_task(already_done_id),
            trigger_kind="scheduled",
            status="running",
        )
        storage1.finish_run(prev_run["id"], "completed", outcome_summary="ok")

        due_id = storage1.save_task({
            "name": "due-task",
            "trigger_type": "interval",
            "trigger_config": {"interval_minutes": 30},
            "prompt": "run once",
        })
        storage1.set_next_run_raw(due_id, now - 5)
    finally:
        mgr1.close()

    outcome = data_migration.run_user_data_migration(home=home, env={})
    assert outcome.status == "migrated"
    assert not legacy.exists()

    new_db = home / ".xingyaocode" / "ycode_gui.db"
    mgr2 = MemoryManager(db_path=str(new_db))
    try:
        storage2 = AutomationStorage(mgr2)
        assert storage2.count_tasks() == 2
        assert len(storage2.list_runs(already_done_id)) == 1

        claimed1 = storage2.claim_due_tasks(
            now, compute_next_run, include_startup=False, catchup_enabled=True
        )
        assert [task["id"] for task, _run_id, _kind in claimed1] == [due_id]
        claimed2 = storage2.claim_due_tasks(
            now, compute_next_run, include_startup=False, catchup_enabled=True
        )
        assert claimed2 == []
    finally:
        mgr2.close()

    second = data_migration.run_user_data_migration(home=home, env={})
    assert second.status == "already_new"

    mgr3 = MemoryManager(db_path=str(new_db))
    try:
        storage3 = AutomationStorage(mgr3)
        assert storage3.count_tasks() == 2
        assert len(storage3.list_runs(already_done_id)) == 1
        assert len(storage3.list_runs(due_id)) == 1
        assert (
            storage3.claim_due_tasks(
                now, compute_next_run, include_startup=False, catchup_enabled=True
            )
            == []
        )
    finally:
        mgr3.close()


def _seed_simple_wal_db(db_path: Path, body: str = "before") -> None:
    conn = sqlite3.connect(str(db_path))
    try:
        assert conn.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
        conn.execute("CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY, body TEXT)")
        conn.execute("INSERT INTO messages(body) VALUES (?)", (body,))
        conn.commit()
    finally:
        conn.close()


def _read_simple_wal_rows(db_path: Path) -> list[str]:
    conn = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        return [r[0] for r in conn.execute("SELECT body FROM messages ORDER BY id").fetchall()]
    finally:
        conn.close()


def _spawn_uncheckpointed_wal_writer(db_path: Path, body: str) -> bool:
    import subprocess

    code = """
import os, sqlite3, sys
db = sqlite3.connect(sys.argv[1], timeout=1.0)
db.execute("PRAGMA wal_autocheckpoint=0")
try:
    db.execute("INSERT INTO messages(body) VALUES(?)", (sys.argv[2],))
    db.commit()
except sqlite3.OperationalError as e:
    if getattr(e, "sqlite_errorcode", None) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
        os._exit(42)
    raise
os._exit(0)
"""
    proc = subprocess.run(
        [sys.executable, "-I", "-B", "-c", code, str(db_path), body],
        timeout=15,
        check=False,
    )
    if proc.returncode == 42:
        return False
    assert proc.returncode == 0
    return True


def test_late_wal_commit_after_validated_rolls_back_and_migrates_all_on_retry(tmp_path):
    home = tmp_path / "home"
    legacy = home / ".ycode"
    legacy.mkdir(parents=True)
    (legacy / "config.json").write_text('{"providers": []}', encoding="utf-8")
    _seed_simple_wal_db(legacy / "ycode.db", "before")

    applied: list[bool] = []

    def _after_validate(stage, _state):
        if stage == data_migration.STAGE_VALIDATED:
            ok = _spawn_uncheckpointed_wal_writer(legacy / "ycode.db", "late")
            applied.append(ok)
            if ok:
                assert (legacy / "ycode.db-wal").is_file()

    first = data_migration.run_user_data_migration(home=home, env={}, stage_hook=_after_validate)
    assert applied == [True]
    assert first.status == "rolled_back"
    assert first.active_dir == legacy
    assert not (home / ".xingyaocode").exists()
    assert _read_simple_wal_rows(legacy / "ycode.db") == ["before", "late"]

    second = data_migration.run_user_data_migration(home=home, env={})
    assert second.status == "migrated"
    assert second.active_dir == home / ".xingyaocode"
    assert _read_simple_wal_rows(home / ".xingyaocode" / "ycode.db") == ["before", "late"]
    assert not legacy.exists()


def test_late_wal_commit_after_switch_before_commit_rolls_back(tmp_path):
    home = tmp_path / "home"
    legacy = home / ".ycode"
    legacy.mkdir(parents=True)
    (legacy / "config.json").write_text('{"providers": []}', encoding="utf-8")
    _seed_simple_wal_db(legacy / "ycode.db", "before")

    def _late_during_post_switch(_new_root: Path):
        ok = _spawn_uncheckpointed_wal_writer(legacy / "ycode.db", "late")
        assert ok is True

    outcome = data_migration.run_user_data_migration(
        home=home, env={}, post_switch_check=_late_during_post_switch
    )
    assert outcome.status == "rolled_back"
    assert outcome.active_dir == legacy
    assert not (home / ".xingyaocode").exists()
    assert _read_simple_wal_rows(legacy / "ycode.db") == ["before", "late"]


def test_active_sqlite_writer_pauses_migration_without_killing(tmp_path):
    if sys.platform != "win32":
        pytest.skip("Windows CreateFileW 文件占用探测专项")
    home = tmp_path / "home"
    legacy = home / ".ycode"
    legacy.mkdir(parents=True)
    (legacy / "config.json").write_text('{"providers": []}', encoding="utf-8")
    _seed_simple_wal_db(legacy / "ycode.db", "before")

    # 持有旧库连接并执行一条未提交写事务，模拟旧版进程仍在占用数据库
    conn = sqlite3.connect(str(legacy / "ycode.db"))
    try:
        conn.execute("INSERT INTO messages(body) VALUES ('in-flight')")
        outcome = data_migration.run_user_data_migration(home=home, env={})
        assert outcome.status == "legacy_in_use"
        assert outcome.notice == data_migration.NOTICE_LEGACY_IN_USE
        assert outcome.block_writes is True
        assert outcome.active_dir == legacy
        assert not (home / ".xingyaocode").exists()
    finally:
        conn.rollback()
        conn.close()


def test_cleanup_preserves_db_group_when_wal_changes_post_commit(tmp_path):
    home = tmp_path / "home"
    legacy = home / ".ycode"
    legacy.mkdir(parents=True)
    (legacy / "config.json").write_text('{"providers": []}', encoding="utf-8")
    _seed_simple_wal_db(legacy / "ycode.db", "before")

    class _AbortAtCommit(BaseException):
        pass

    def _stop_at_commit(stage, _state):
        if stage == data_migration.STAGE_COMMITTED:
            raise _AbortAtCommit

    with pytest.raises(_AbortAtCommit):
        data_migration.run_user_data_migration(home=home, env={}, stage_hook=_stop_at_commit)

    assert _spawn_uncheckpointed_wal_writer(legacy / "ycode.db", "post-commit-late") is True
    assert (legacy / "ycode.db-wal").is_file()

    res = data_migration.run_user_data_migration(home=home, env={})
    assert res.status == "dual_dir_conflict"
    assert res.block_writes is True
    assert _read_simple_wal_rows(legacy / "ycode.db") == ["before", "post-commit-late"]
    assert _read_simple_wal_rows(home / ".xingyaocode" / "ycode.db") == ["before"]


def test_committed_recovery_missing_target_db_preserves_source_and_blocks(tmp_path):
    home = tmp_path / "home"
    legacy = home / ".ycode"
    legacy.mkdir(parents=True)
    (legacy / "config.json").write_text('{"providers": []}', encoding="utf-8")
    _seed_simple_wal_db(legacy / "ycode.db", "before")

    class _AbortAtCommit(BaseException):
        pass

    def _stop_at_commit(stage, _state):
        if stage == data_migration.STAGE_COMMITTED:
            raise _AbortAtCommit

    with pytest.raises(_AbortAtCommit):
        data_migration.run_user_data_migration(home=home, env={}, stage_hook=_stop_at_commit)

    (home / ".xingyaocode" / "ycode.db").unlink()

    res = data_migration.run_user_data_migration(home=home, env={})
    assert res.status == "blocked"
    assert res.block_writes is True
    assert res.notice == data_migration.NOTICE_TARGET_INCOMPLETE
    assert _read_simple_wal_rows(legacy / "ycode.db") == ["before"]


@pytest.mark.parametrize("mode", ["corrupt", "empty_db"])
def test_cleanup_pending_corrupt_or_empty_target_db_preserves_source_and_blocks(
    tmp_path, monkeypatch, mode
):
    home = tmp_path / "home"
    legacy = home / ".ycode"
    legacy.mkdir(parents=True)
    (legacy / "config.json").write_text('{"providers": []}', encoding="utf-8")
    _seed_simple_wal_db(legacy / "ycode.db", "before")

    real_remove = os.remove

    def _lock_legacy_db(path, *args, **kwargs):
        if Path(path).name == "ycode.db" and Path(path).parent == legacy:
            raise PermissionError("模拟旧库被占用")
        return real_remove(path, *args, **kwargs)

    monkeypatch.setattr(data_migration.os, "remove", _lock_legacy_db)
    first = data_migration.run_user_data_migration(home=home, env={})
    assert first.status == "cleanup_pending"
    assert (legacy / "ycode.db").is_file()

    target_db = home / ".xingyaocode" / "ycode.db"
    if mode == "corrupt":
        target_db.write_bytes(b"not-a-valid-sqlite-database")
    else:
        target_db.unlink()
        sqlite3.connect(str(target_db)).close()

    monkeypatch.setattr(data_migration.os, "remove", real_remove)
    second = data_migration.run_user_data_migration(home=home, env={})
    assert second.status == "blocked"
    assert second.block_writes is True
    assert second.notice == data_migration.NOTICE_TARGET_INCOMPLETE
    assert _read_simple_wal_rows(legacy / "ycode.db") == ["before"]


def test_committed_recovery_replaced_target_dir_identity_mismatch_blocks(tmp_path):
    home = tmp_path / "home"
    legacy = home / ".ycode"
    legacy.mkdir(parents=True)
    (legacy / "config.json").write_text('{"providers": []}', encoding="utf-8")
    _seed_simple_wal_db(legacy / "ycode.db", "before")

    class _AbortAtCommit(BaseException):
        pass

    def _stop_at_commit(stage, _state):
        if stage == data_migration.STAGE_COMMITTED:
            raise _AbortAtCommit

    with pytest.raises(_AbortAtCommit):
        data_migration.run_user_data_migration(home=home, env={}, stage_hook=_stop_at_commit)

    new_root = home / ".xingyaocode"
    backup_copy = home / ".xingyaocode_moved_aside"
    shutil.copytree(new_root, backup_copy)
    shutil.rmtree(new_root)
    # 以新目录身份重建 .xingyaocode（新 inode），应因目录身份不匹配拒绝清理旧库
    shutil.copytree(backup_copy, new_root)

    res = data_migration.run_user_data_migration(home=home, env={})
    assert res.status == "blocked"
    assert res.block_writes is True
    assert res.notice == data_migration.NOTICE_TARGET_INCOMPLETE
    assert _read_simple_wal_rows(legacy / "ycode.db") == ["before"]


def test_cleanup_pending_allows_legitimate_new_messages_in_target_db(tmp_path, monkeypatch):
    home = tmp_path / "home"
    legacy = home / ".ycode"
    legacy.mkdir(parents=True)
    (legacy / "config.json").write_text('{"providers": []}', encoding="utf-8")
    _seed_simple_wal_db(legacy / "ycode.db", "before")

    real_remove = os.remove

    def _lock_legacy_db(path, *args, **kwargs):
        if Path(path).name == "ycode.db" and Path(path).parent == legacy:
            raise PermissionError("模拟旧库被占用")
        return real_remove(path, *args, **kwargs)

    monkeypatch.setattr(data_migration.os, "remove", _lock_legacy_db)
    first = data_migration.run_user_data_migration(home=home, env={})
    assert first.status == "cleanup_pending"

    new_root = home / ".xingyaocode"
    conn = sqlite3.connect(str(new_root / "ycode.db"))
    try:
        conn.execute("INSERT INTO messages(body) VALUES ('after-commit-new')")
        conn.commit()
    finally:
        conn.close()
    (new_root / "config.json").write_text('{"providers": [], "updated": true}', encoding="utf-8")

    monkeypatch.setattr(data_migration.os, "remove", real_remove)
    second = data_migration.run_user_data_migration(home=home, env={})
    assert second.status == "migrated"
    assert second.block_writes is False
    assert not legacy.exists()
    assert _read_simple_wal_rows(new_root / "ycode.db") == ["before", "after-commit-new"]


def test_commit_state_write_failure_rolls_back_and_recovers(tmp_path, monkeypatch):
    home = tmp_path / "home"
    legacy = home / ".ycode"
    legacy.mkdir(parents=True)
    (legacy / "config.json").write_text('{"providers": []}', encoding="utf-8")
    _seed_simple_wal_db(legacy / "ycode.db", "before")

    real_write = data_migration._atomic_write_json
    injected = []

    def _fail_commit_once(path, payload):
        if payload.get("stage") == data_migration.STAGE_COMMITTED and not injected:
            injected.append(True)
            raise OSError("simulated COMMITTED write failure")
        return real_write(path, payload)

    monkeypatch.setattr(data_migration, "_atomic_write_json", _fail_commit_once)
    first = data_migration.run_user_data_migration(home=home, env={})
    assert injected == [True]
    assert first.status == "rolled_back"
    assert first.active_dir == legacy
    assert not (home / ".xingyaocode").exists()
    assert _read_simple_wal_rows(legacy / "ycode.db") == ["before"]

    second = data_migration.run_user_data_migration(home=home, env={})
    assert second.status == "migrated"
    assert second.active_dir == home / ".xingyaocode"
    assert _read_simple_wal_rows(home / ".xingyaocode" / "ycode.db") == ["before"]
    assert not legacy.exists()


def test_commit_state_write_failure_and_undo_rename_failure_recovers_via_marker(tmp_path, monkeypatch):
    home = tmp_path / "home"
    legacy = home / ".ycode"
    legacy.mkdir(parents=True)
    (legacy / "config.json").write_text('{"providers": []}', encoding="utf-8")
    _seed_simple_wal_db(legacy / "ycode.db", "before")

    real_write = data_migration._atomic_write_json
    real_replace = data_migration.os.replace
    new_root = home / ".xingyaocode"
    injected_commit = []
    injected_undo = []

    def _fail_commit_once(path, payload):
        if payload.get("stage") == data_migration.STAGE_COMMITTED and not injected_commit:
            injected_commit.append(True)
            raise OSError("simulated COMMITTED write failure")
        return real_write(path, payload)

    def _fail_undo_once(src, dst):
        if Path(src) == new_root and not injected_undo:
            injected_undo.append(True)
            raise PermissionError("simulated undo replace failure")
        return real_replace(src, dst)

    monkeypatch.setattr(data_migration, "_atomic_write_json", _fail_commit_once)
    monkeypatch.setattr(data_migration.os, "replace", _fail_undo_once)

    first = data_migration.run_user_data_migration(home=home, env={})
    assert injected_commit == [True]
    assert injected_undo == [True]
    assert first.status == "blocked"
    assert first.source == "rollback_pending"
    assert first.block_writes is True
    assert (new_root / data_migration._CANDIDATE_MARKER_FILENAME).is_file()

    monkeypatch.setattr(data_migration.os, "replace", real_replace)
    second = data_migration.run_user_data_migration(home=home, env={})
    assert second.status == "rolled_back"
    assert second.active_dir == legacy
    assert not new_root.exists()
    assert _read_simple_wal_rows(legacy / "ycode.db") == ["before"]

    third = data_migration.run_user_data_migration(home=home, env={})
    assert third.status == "migrated"
    assert _read_simple_wal_rows(new_root / "ycode.db") == ["before"]
    assert not legacy.exists()


def test_committed_with_remaining_candidate_marker_recovers_and_removes_marker(tmp_path):
    home = tmp_path / "home"
    legacy = home / ".ycode"
    legacy.mkdir(parents=True)
    (legacy / "config.json").write_text('{"providers": []}', encoding="utf-8")
    _seed_simple_wal_db(legacy / "ycode.db", "before")

    class _AbortAtCommit(BaseException):
        pass

    def _stop_at_commit(stage, _state):
        if stage == data_migration.STAGE_COMMITTED:
            raise _AbortAtCommit

    with pytest.raises(_AbortAtCommit):
        data_migration.run_user_data_migration(home=home, env={}, stage_hook=_stop_at_commit)

    new_root = home / ".xingyaocode"
    assert (new_root / data_migration._CANDIDATE_MARKER_FILENAME).is_file()

    res = data_migration.run_user_data_migration(home=home, env={})
    assert res.status == "migrated"
    assert res.active_dir == new_root
    assert not (new_root / data_migration._CANDIDATE_MARKER_FILENAME).exists()
    assert not legacy.exists()
    assert _read_simple_wal_rows(new_root / "ycode.db") == ["before"]


def test_active_writer_detects_pet_pid_json_and_plain_int(tmp_path, monkeypatch):
    legacy = tmp_path / ".ycode"
    legacy.mkdir()
    pet_pid = legacy / "pet.pid"
    pet_pid.write_text(
        json.dumps({"pid": 43210, "created": 1.0, "pet_dir": "x"}),
        encoding="utf-8",
    )
    monkeypatch.setattr(data_migration, "_pid_alive", lambda pid: pid == 43210)
    reason = data_migration._detect_active_legacy_writer(legacy, check_host_processes=False)
    assert "43210" in reason

    pet_pid.write_text("43210", encoding="utf-8")
    reason_int = data_migration._detect_active_legacy_writer(legacy, check_host_processes=False)
    assert "43210" in reason_int


def test_staging_name_regex_supports_legacy_and_short_formats():
    assert data_migration._STAGING_NAME_RE.match(".xingyaocode.migrating-0123456789abcdef-12345678")
    assert data_migration._STAGING_NAME_RE.match(".xy-mig-0123456789ab-123456")
    assert not data_migration._STAGING_NAME_RE.match("../outside")
    assert not data_migration._STAGING_NAME_RE.match(".xy-mig-BAD")


def test_long_path_file_migrates_cleanly_over_max_path(tmp_path):
    home = tmp_path / "home"
    legacy = home / ".ycode"
    legacy.mkdir(parents=True)
    (legacy / "config.json").write_text('{"providers": []}', encoding="utf-8")

    # 构造绝对路径 > 280 字符（在 Windows MAX_PATH=260 下普通 API 会报 WinError 3）
    nested_parts = [
        "skills",
        "baoyu-post-to-wechat",
        "node_modules",
        "@jimp",
        "plugin-print",
        "src",
        "__image_snapshots__",
    ]
    long_dir = legacy.joinpath(*nested_parts)
    long_name = (
        "index-node-test-ts-write-text-over-image-middle-align-text-when-passing-"
        "object-with-alignment-y-can-offset-y-extra-padding-1-snap.png"
    )
    src_file = long_dir / long_name
    while len(str(src_file)) < 285:
        nested_parts.append("deep_subdir_segment")
        long_dir = legacy.joinpath(*nested_parts)
        src_file = long_dir / long_name

    payload = b"\x89PNG\r\n\x1a\nlong-path-test-payload"
    src_parent_fs = data_migration._fs_path(src_file.parent)
    os.makedirs(src_parent_fs, exist_ok=True)
    with open(data_migration._fs_path(src_file), "wb") as f:
        f.write(payload)

    outcome = data_migration.run_user_data_migration(home=home, env={})
    assert outcome.status == "migrated", outcome.detail
    new_root = home / ".xingyaocode"
    dst_file = new_root.joinpath(*nested_parts, long_name)
    dst_fs = data_migration._fs_path(dst_file)
    assert os.path.isfile(dst_fs)
    with open(dst_fs, "rb") as f:
        assert f.read() == payload
    assert not os.path.lexists(data_migration._fs_path(legacy))


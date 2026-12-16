from __future__ import annotations

import json
import os
import sqlite3
import time
from pathlib import Path

import pytest

from core import data_migration, data_paths
from core.memory import MemoryManager


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch):
    monkeypatch.delenv("XINGYAOCODE_DATA_DIR", raising=False)
    monkeypatch.delenv("YCODE_DATA_DIR", raising=False)
    monkeypatch.delenv("XINGYAOCODE_ACTIVE_DATA_DIR", raising=False)
    monkeypatch.delenv("XINGYAOCODE_MIGRATION_STATE_DIR", raising=False)
    data_migration._reset_bootstrap_for_tests()
    yield
    data_migration._reset_bootstrap_for_tests()


def test_startup_routing_fresh_legacy_new_and_custom(tmp_path):
    # 1. 全新安装（无旧无新）
    h_fresh = tmp_path / "fresh"
    h_fresh.mkdir()
    r_fresh = data_migration.select_startup_data_dir(home=h_fresh, env={})
    assert r_fresh.status == "fresh"
    assert r_fresh.active_dir == h_fresh / ".xingyaocode"
    assert not r_fresh.block_writes
    assert not (h_fresh / ".xingyaocode").exists()

    # 2. 仅旧目录存在 -> 绑定旧目录，绝不预建新目录
    h_legacy = tmp_path / "legacy_only"
    (h_legacy / ".ycode").mkdir(parents=True)
    (h_legacy / ".ycode" / "config.json").write_text('{"active_model_id": "m1"}', encoding="utf-8")
    r_legacy = data_migration.select_startup_data_dir(home=h_legacy, env={})
    assert r_legacy.status == "legacy_active"
    assert r_legacy.active_dir == h_legacy / ".ycode"
    assert not r_legacy.block_writes
    assert not (h_legacy / ".xingyaocode").exists()

    # 3. 仅新目录存在
    h_new = tmp_path / "new_only"
    (h_new / ".xingyaocode").mkdir(parents=True)
    r_new = data_migration.select_startup_data_dir(home=h_new, env={})
    assert r_new.status == "already_new"
    assert r_new.active_dir == h_new / ".xingyaocode"
    assert not r_new.block_writes

    # 4. 显式环境变量（XINGYAOCODE_DATA_DIR 优先于 YCODE_DATA_DIR）
    c_new = tmp_path / "c_new"
    c_old = tmp_path / "c_old"
    r_custom = data_migration.select_startup_data_dir(
        home=h_legacy,
        env={"YCODE_DATA_DIR": str(c_old), "XINGYAOCODE_DATA_DIR": str(c_new)},
    )
    assert r_custom.status == "custom_dir"
    assert r_custom.is_custom is True
    assert r_custom.custom_env_var == "XINGYAOCODE_DATA_DIR"
    assert r_custom.active_dir == c_new


def test_cold_start_zero_migration_and_legacy_rw(tmp_path, monkeypatch):
    home = tmp_path / "home"
    legacy = home / ".ycode"
    legacy.mkdir(parents=True)
    (legacy / "config.json").write_text('{"active_model_id": "m1", "providers": []}', encoding="utf-8")
    mm = MemoryManager(db_path=str(legacy / "ycode.db"))
    mm.add_message("legacy-sess", "user", "旧目录历史消息")
    mm.close()

    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("XINGYAOCODE_MIGRATION_STATE_DIR", str(tmp_path / "mig_state"))

    def _forbid(*_a, **_kw):
        raise AssertionError("启动路径禁止执行迁移扫描/哈希/SQLite备份/长锁")

    monkeypatch.setattr(data_migration, "_inventory_legacy_dir", _forbid)
    monkeypatch.setattr(data_migration, "_sqlite_backup", _forbid)
    monkeypatch.setattr(data_migration, "_sqlite_summary", _forbid)
    monkeypatch.setattr(data_migration, "_sha256_file", _forbid)
    monkeypatch.setattr(data_migration, "run_user_data_migration", _forbid)

    real_walk = os.walk
    walk_calls = []

    def _spy_walk(top, *args, **kwargs):
        walk_calls.append(str(top))
        return real_walk(top, *args, **kwargs)

    monkeypatch.setattr(os, "walk", _spy_walk)

    outcome = data_migration.bootstrap_user_data_dir(force=True)
    assert outcome.status == "legacy_active"
    assert outcome.active_dir == legacy
    assert data_paths.get_data_dir() == legacy
    assert walk_calls == []
    assert not (home / ".xingyaocode").exists()

    # 用户不迁移也能正常读写原旧目录会话
    mm2 = MemoryManager(db_path=str(data_paths.get_data_dir() / "ycode.db"))
    try:
        hist = mm2.get_history_for_llm("legacy-sess")
        assert any("旧目录历史消息" in str(m.get("content")) for m in hist)
        mm2.add_message("legacy-sess", "assistant", "未迁移继续对话")
        hist2 = mm2.get_history_for_llm("legacy-sess")
        assert any("未迁移继续对话" in str(m.get("content")) for m in hist2)
    finally:
        mm2.close()


def test_large_legacy_migration_state_bounded_read_on_startup(tmp_path):
    home = tmp_path / "home"
    new_root = home / ".xingyaocode"
    new_root.mkdir(parents=True)
    (new_root / "config.json").write_text("{}", encoding="utf-8")

    state_dir = data_paths.get_migration_state_dir(home=home, env={})
    state_dir.mkdir(parents=True, exist_ok=True)
    # 构造超过 5MB 的旧版 migration_state.json（无 migration_active.json）
    big_blob = "x" * (5 * 1024 * 1024)
    state_file = state_dir / "migration_state.json"
    state_file.write_text(
        '{\n  "version": 1,\n  "tx_id": "tx-big",\n  "stage": "DONE",\n  "big": "' + big_blob + '"\n}\n',
        encoding="utf-8",
    )

    t0 = time.perf_counter()
    outcome = data_migration.select_startup_data_dir(home=home, env={})
    elapsed = time.perf_counter() - t0
    assert outcome.status == "already_new"
    assert outcome.active_dir == new_root
    assert outcome.tx_stage == "DONE"
    assert elapsed < 0.5


def test_dual_dir_cache_only_vs_formal_conflict(tmp_path):
    # 1. 新目录有正式业务数据，旧目录仅残余缓存（如 xingyao-pet-data/logs）-> 自动用新目录并提示可检查旧目录
    home1 = tmp_path / "h1"
    (home1 / ".xingyaocode").mkdir(parents=True)
    (home1 / ".xingyaocode" / "config.json").write_text('{"active_model_id": "m1"}', encoding="utf-8")
    (home1 / ".ycode" / "xingyao-pet-data").mkdir(parents=True)
    (home1 / ".ycode" / "xingyao-pet-data" / "pet-state.json").write_text("{}", encoding="utf-8")

    r1 = data_migration.select_startup_data_dir(home=home1, env={})
    assert r1.status == "already_new"
    assert r1.active_dir == home1 / ".xingyaocode"
    assert r1.has_legacy_remnants is True
    assert r1.block_writes is False

    # 2. 两边均有正式业务数据 -> dual_dir_conflict + block_writes=True，不自动删/并库
    home2 = tmp_path / "h2"
    (home2 / ".xingyaocode").mkdir(parents=True)
    (home2 / ".xingyaocode" / "config.json").write_text('{"from": "new"}', encoding="utf-8")
    (home2 / ".ycode").mkdir(parents=True)
    (home2 / ".ycode" / "config.json").write_text('{"from": "old"}', encoding="utf-8")

    r2 = data_migration.select_startup_data_dir(home=home2, env={})
    assert r2.status == "dual_dir_conflict"
    assert r2.block_writes is True
    assert r2.needs_recovery is True

    # 用户明确选择旧目录后，后续启动稳定绑定旧目录
    res_pick = data_migration.set_selected_data_root("legacy", home=home2, env={})
    assert res_pick["ok"] is True
    r2_after = data_migration.select_startup_data_dir(home=home2, env={})
    assert r2_after.status == "legacy_active"
    assert r2_after.active_dir == home2 / ".ycode"
    assert r2_after.block_writes is False


@pytest.mark.parametrize(
    "stage",
    [
        data_migration.STAGE_PREPARED,
        data_migration.STAGE_STAGED,
        data_migration.STAGE_VALIDATED,
        data_migration.STAGE_SWITCHING,
    ],
)
def test_startup_detects_in_flight_stages_and_blocks_until_recovered(tmp_path, stage):
    home = tmp_path / "home"
    (home / ".ycode").mkdir(parents=True)
    (home / ".ycode" / "config.json").write_text("{}", encoding="utf-8")
    state_dir = data_paths.get_migration_state_dir(home=home, env={})
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "migration_active.json").write_text(
        json.dumps({"version": 1, "tx_id": "tx-1", "stage": stage, "pid": 99999999}),
        encoding="utf-8",
    )
    out = data_migration.select_startup_data_dir(home=home, env={})
    assert out.status == "recovery_needed"
    assert out.block_writes is True
    assert out.needs_recovery is True
    assert out.tx_stage == stage


def test_startup_committed_missing_target_blocks_without_creating_empty_db(tmp_path):
    home = tmp_path / "home"
    (home / ".ycode").mkdir(parents=True)
    (home / ".ycode" / "config.json").write_text("{}", encoding="utf-8")
    state_dir = data_paths.get_migration_state_dir(home=home, env={})
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "migration_active.json").write_text(
        json.dumps({
            "version": 1,
            "tx_id": "tx-2",
            "stage": data_migration.STAGE_COMMITTED,
            "expected_root_files": ["ycode_gui.db"],
        }),
        encoding="utf-8",
    )

    out = data_migration.select_startup_data_dir(home=home, env={})
    assert out.status == "target_missing_recovery"
    assert out.block_writes is True
    assert out.needs_recovery is True
    assert not (home / ".xingyaocode").exists()


def test_failed_worker_legacy_in_use_clears_queued_marker_for_next_startup(tmp_path, monkeypatch):
    home = tmp_path / "home"
    legacy = home / ".ycode"
    legacy.mkdir(parents=True)
    (legacy / "config.json").write_text('{"providers": []}', encoding="utf-8")
    env = {"XINGYAOCODE_MIGRATION_STATE_DIR": str(tmp_path / "mig_state")}

    prep = data_migration.prepare_migration_transaction(home=home, env=env)
    assert prep["ok"] is True
    tx_id = prep["tx_id"]

    monkeypatch.setattr(
        data_migration,
        "_detect_active_legacy_writer",
        lambda *_a, **_k: "关键文件被占用: config.json",
    )
    out = data_migration.run_user_data_migration(
        home=home,
        env=env,
        identity_checker=lambda _root: (True, ""),
        tx_id_override=tx_id,
    )
    assert out.status == "legacy_in_use"
    assert out.block_writes is True

    # 失败的 QUEUED 事务不得拦截紧接着的下一次启动
    nxt = data_migration.select_startup_data_dir(home=home, env=env)
    assert nxt.status == "legacy_active"
    assert nxt.block_writes is False


def test_worker_takes_over_queued_marker_before_inventory(tmp_path, monkeypatch):
    home = tmp_path / "home"
    legacy = home / ".ycode"
    legacy.mkdir(parents=True)
    (legacy / "config.json").write_text('{"providers": []}', encoding="utf-8")
    env = {"XINGYAOCODE_MIGRATION_STATE_DIR": str(tmp_path / "mig_state")}

    prep = data_migration.prepare_migration_transaction(home=home, env=env)
    tx_id = prep["tx_id"]
    state_dir = data_paths.get_migration_state_dir(home=home, env=env)
    active = state_dir / "migration_active.json"

    # 模拟主程序已退出（原 pid 不再存活），worker 盘点前必须接管 QUEUED 标记
    marker = json.loads(active.read_text(encoding="utf-8"))
    marker["pid"] = 99999999
    active.write_text(json.dumps(marker), encoding="utf-8")

    real_inventory = data_migration._inventory_legacy_dir
    seen = {}

    def _spy_inventory(root):
        seen.update(json.loads(active.read_text(encoding="utf-8")))
        return real_inventory(root)

    monkeypatch.setattr(data_migration, "_inventory_legacy_dir", _spy_inventory)
    out = data_migration.run_user_data_migration(
        home=home,
        env=env,
        identity_checker=lambda _root: (True, ""),
        tx_id_override=tx_id,
    )
    assert out.status == "migrated"
    assert seen.get("tx_id") == tx_id
    assert seen.get("pid") == os.getpid()

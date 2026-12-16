from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from core import data_migration, data_paths, pet_manager
from core.harness import tool_adapters


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch):
    monkeypatch.delenv("XINGYAOCODE_DATA_DIR", raising=False)
    monkeypatch.delenv("YCODE_DATA_DIR", raising=False)
    monkeypatch.delenv("XINGYAOCODE_ACTIVE_DATA_DIR", raising=False)
    monkeypatch.delenv("XINGYAOCODE_MIGRATION_STATE_DIR", raising=False)
    data_migration._reset_bootstrap_for_tests()
    yield
    data_migration._reset_bootstrap_for_tests()


def test_pet_manager_follows_active_data_dir(tmp_path, monkeypatch):
    home = tmp_path / "home"
    new_root = home / ".xingyaocode"
    new_root.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("XINGYAOCODE_MIGRATION_STATE_DIR", str(tmp_path / "mig_state"))

    data_migration.bootstrap_user_data_dir(force=True)
    assert pet_manager._pet_root_dir() == new_root
    assert pet_manager._pid_file() == new_root / "pet.pid"
    assert pet_manager._pet_data_dir() == new_root / "xingyao-pet-data"
    assert pet_manager._pet_log_dir() == new_root / "logs"
    assert not (home / ".ycode").exists()


def test_electron_data_root_js_resolution_never_recreates_legacy(tmp_path):
    script = Path.cwd() / "pets" / "xingyao_pet" / "src" / "data_root.js"
    assert script.is_file()

    home_migrated = tmp_path / "home_migrated"
    (home_migrated / ".xingyaocode").mkdir(parents=True)

    home_legacy = tmp_path / "home_legacy"
    (home_legacy / ".ycode").mkdir(parents=True)

    js = """
const { resolveUserDataRoot } = require(process.argv[1]);
const out = {
  migrated: resolveUserDataRoot({}, process.argv[2]),
  legacyOnly: resolveUserDataRoot({}, process.argv[3]),
  inherited: resolveUserDataRoot({ XINGYAOCODE_ACTIVE_DATA_DIR: process.argv[4] }, process.argv[3]),
  explicitNew: resolveUserDataRoot({ XINGYAOCODE_DATA_DIR: process.argv[5], XINGYAOCODE_ACTIVE_DATA_DIR: process.argv[4] }, process.argv[3]),
};
console.log(JSON.stringify(out));
"""
    inherited_dir = str(tmp_path / "inherited_dir")
    explicit_dir = str(tmp_path / "explicit_dir")
    res = subprocess.run(
        ["node", "-e", js, str(script), str(home_migrated), str(home_legacy), inherited_dir, explicit_dir],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    parsed = json.loads(res.stdout.strip())
    assert Path(parsed["migrated"]) == (home_migrated / ".xingyaocode")
    assert Path(parsed["legacyOnly"]) == (home_legacy / ".ycode")
    assert Path(parsed["inherited"]) == Path(inherited_dir).resolve()
    assert Path(parsed["explicitNew"]) == Path(explicit_dir).resolve()
    assert not (home_migrated / ".ycode").exists()


def test_imom_adapter_and_runtime_components_do_not_write_back_to_legacy(tmp_path, monkeypatch):
    home = tmp_path / "home"
    legacy = home / ".ycode"
    new_root = home / ".xingyaocode"
    new_root.mkdir(parents=True)
    # 即使旧目录意外存在过时的 imom_projects.json，已迁移用户也绝不能回读它
    legacy.mkdir(parents=True)
    (legacy / "imom_projects.json").write_text(
        json.dumps({"active": "p1", "projects": {"p1": {"publish_root": "C:/stale-legacy"}}}),
        encoding="utf-8",
    )

    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("XINGYAOCODE_MIGRATION_STATE_DIR", str(tmp_path / "mig_state"))
    state_dir = Path(os.environ["XINGYAOCODE_MIGRATION_STATE_DIR"])
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "migration_active.json").write_text(
        json.dumps({"version": 1, "tx_id": "done-1", "stage": data_migration.STAGE_DONE, "expected_root_files": []}),
        encoding="utf-8",
    )

    data_migration.bootstrap_user_data_dir(force=True)
    assert data_paths.get_data_dir() == new_root
    assert tool_adapters._get_imom_active_publish_root() == ""

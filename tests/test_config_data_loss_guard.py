import json

import config
import core.model_manager as model_manager


def _point_config(tmp_path, monkeypatch, raw_text):
    cfg = tmp_path / "config.json"
    cfg.write_text(raw_text, encoding="utf-8")
    monkeypatch.setattr(config, "_CONFIG_FILE", str(cfg))
    monkeypatch.setattr(model_manager, "_CONFIG_FILE", str(cfg))
    monkeypatch.setattr(config, "_CONFIG_CACHE", {})
    monkeypatch.setattr(config, "_TOML_CONFIG_FILE", str(tmp_path / "config.toml"))
    return cfg


def test_load_config_does_not_overwrite_corrupt_file(tmp_path, monkeypatch):
    broken = '{ "active_model_id": "abc", "providers": [ {"id": "p1"'
    cfg = _point_config(tmp_path, monkeypatch, broken)

    data = model_manager.load_config()

    assert len(data.get("providers") or []) == 1
    assert cfg.read_text(encoding="utf-8") == broken


def test_load_config_recovers_from_history_backup(tmp_path, monkeypatch):
    broken = "{ 这不是合法 JSON"
    cfg = _point_config(tmp_path, monkeypatch, broken)
    backup_data = {
        "active_model_id": "m1",
        "providers": [
            {
                "id": "p1",
                "name": "厂商A",
                "base_url": "https://a.example.com",
                "api_key": "",
                "protocol": "openai",
                "models": [{"id": "m1", "name": "a", "litellm_model": "openai/a"}],
            },
            {
                "id": "p2",
                "name": "厂商B",
                "base_url": "https://b.example.com",
                "api_key": "",
                "protocol": "openai",
                "models": [],
            },
        ],
    }
    backup = tmp_path / "config.json.bak.20260101000000"
    backup.write_text(json.dumps(backup_data, ensure_ascii=False), encoding="utf-8")

    data = model_manager.load_config()

    assert [provider["id"] for provider in data["providers"]] == ["p1", "p2"]
    assert cfg.read_text(encoding="utf-8") != broken
    assert list(tmp_path.glob("config.json.corrupt-*"))
    assert len(model_manager.load_config()["providers"]) == 2


def test_save_config_value_refuses_when_config_unreadable(tmp_path, monkeypatch):
    broken = "{oops"
    cfg = _point_config(tmp_path, monkeypatch, broken)

    assert config.save_config_value("theme", "dark") is False
    assert cfg.read_text(encoding="utf-8") == broken


def test_update_config_refuses_when_config_unreadable(tmp_path, monkeypatch):
    broken = "{oops"
    cfg = _point_config(tmp_path, monkeypatch, broken)
    called = []

    data = config.update_config(lambda current: called.append(True))

    assert data == {}
    assert not called
    assert cfg.read_text(encoding="utf-8") == broken
 
def _two_providers_config(): 
    return { 
 
        "active_model_id": "m1", 
        "providers": [ 
            { 
                "id": "p1", 
                "name": "厂商A", 
                "base_url": "https://a.example.com", 
                "api_key": "", 
                "protocol": "openai", 
                "models": [{"id": "m1", "name": "a", "litellm_model": "openai/a"}], 
            }, 
            { 
                "id": "p2", 
                "name": "厂商B", 
                "base_url": "https://b.example.com", 
                "api_key": "", 
                "protocol": "openai", 
                "models": [], 
            }, 
        ], 
    } 
 
 
def test_empty_object_config_not_wiped_by_single_key_save(tmp_path, monkeypatch): 
    cfg = _point_config(tmp_path, monkeypatch, "{}") 
 
    saved = config.save_config_value("theme", "dark") 
 
    raw = cfg.read_text(encoding="utf-8") 
    data = json.loads(raw) if raw.strip() else {} 
    assert "providers" in data or (saved is False and data == {}), ( 
        f"空对象配置被单键写入覆盖成了 {data!r}（返回值 {saved!r}）：" 
        "用户的 providers 会被整体清空" 
    ) 
 
 
def test_zero_byte_config_not_wiped_by_single_key_save(tmp_path, monkeypatch): 
    cfg = _point_config(tmp_path, monkeypatch, "") 
 
    saved = config.save_config_value("theme", "dark") 
 
    raw = cfg.read_text(encoding="utf-8") 
    data = json.loads(raw) if raw.strip() else {} 
    assert "providers" in data or (saved is False and raw.strip() == ""), ( 
        f"0 字节配置被单键写入覆盖成了 {data!r}（返回值 {saved!r}）" 
    ) 
    assert data != {"theme": "dark"}, "0 字节配置被写成了只含单个键的配置" 
 
 
def test_deleted_config_restored_from_backup_on_read(tmp_path, monkeypatch): 
    cfg = _point_config(tmp_path, monkeypatch, "") 
    cfg.unlink()
    backup = tmp_path / "config.json.bak" 
    backup.write_text(json.dumps(_two_providers_config(), ensure_ascii=False), encoding="utf-8") 
 
    data = model_manager.load_config() 
 
    assert [provider["id"] for provider in data.get("providers") or []] == ["p1", "p2"] 
    assert json.loads(backup.read_text(encoding="utf-8"))["providers"] 
 
 
def test_write_refused_when_providers_dropped_to_empty(tmp_path, monkeypatch): 
    original = _two_providers_config() 
    cfg = _point_config(tmp_path, monkeypatch, json.dumps(original, ensure_ascii=False)) 
 
    data = config.update_config(lambda current: current.update({"providers": []})) 
 
    on_disk = json.loads(cfg.read_text(encoding="utf-8")) 
    assert [provider["id"] for provider in on_disk.get("providers") or []] == ["p1", "p2"], ( 
        f"providers 被清空的写入落盘了：{on_disk!r}" 
    ) 
    assert [provider["id"] for provider in data.get("providers") or []] == ["p1", "p2"], ( 
        "写入被拒绝时应返回原配置，而不是被清空后的配置" 
    )


def test_save_config_value_preserves_unreadable_api_key_in_main_and_bak(tmp_path, monkeypatch):
    unreadable = "dpapi:unreadable-from-other-version"
    original = _two_providers_config()
    original["providers"][0]["api_key"] = unreadable
    cfg = _point_config(tmp_path, monkeypatch, json.dumps(original, ensure_ascii=False))

    def _fail_unprotect(value):
        if value == unreadable:
            raise OSError("模拟跨版本/跨熵 DPAPI 解密失败")
        return value

    monkeypatch.setattr(config, "unprotect_secret", _fail_unprotect)

    assert config.save_config_value("theme", "dark") is True

    on_disk = json.loads(cfg.read_text(encoding="utf-8"))
    bak_on_disk = json.loads((tmp_path / "config.json.bak").read_text(encoding="utf-8"))
    assert on_disk["theme"] == "dark"
    assert on_disk["providers"][0]["api_key"] == unreadable
    assert bak_on_disk["providers"][0]["api_key"] == unreadable


def test_unreadable_key_can_be_explicitly_replaced_while_readable_key_can_be_cleared(
    tmp_path, monkeypatch
):
    unreadable = "dpapi:unreadable-from-other-version"
    readable = "dpapi:readable-ciphertext"
    original = _two_providers_config()
    original["providers"][0]["api_key"] = unreadable
    original["providers"][1]["api_key"] = readable
    cfg = _point_config(tmp_path, monkeypatch, json.dumps(original, ensure_ascii=False))

    def _fake_protect(value):
        if not value or value.startswith("dpapi:"):
            return value
        return f"dpapi:enc:{value}"

    def _fake_unprotect(value):
        if value == unreadable:
            raise OSError("模拟跨版本/跨熵 DPAPI 解密失败")
        if value == readable:
            return "sk-old-readable"
        if isinstance(value, str) and value.startswith("dpapi:enc:"):
            return value[len("dpapi:enc:"):]
        return value

    monkeypatch.setattr(config, "protect_secret", _fake_protect)
    monkeypatch.setattr(config, "unprotect_secret", _fake_unprotect)

    def _mutator(current):
        current["providers"][0]["api_key"] = "sk-new-valid"
        current["providers"][1]["api_key"] = ""

    config.update_config(_mutator)

    on_disk = json.loads(cfg.read_text(encoding="utf-8"))
    assert _fake_unprotect(on_disk["providers"][0]["api_key"]) == "sk-new-valid"
    assert on_disk["providers"][1]["api_key"] == ""


def test_prune_history_backups_pins_key_bearing_snapshot(tmp_path, monkeypatch):
    import os

    cfg = _point_config(tmp_path, monkeypatch, json.dumps(_two_providers_config(), ensure_ascii=False))

    base_with_keys = _two_providers_config()
    base_with_keys["providers"][0]["api_key"] = "dpapi:k1"
    base_with_keys["providers"][1]["api_key"] = "dpapi:k2"

    base_empty = _two_providers_config()

    created = []
    for idx in range(12):
        snap = tmp_path / f"config.json.bak.20261208-0000{idx:02d}"
        payload = base_with_keys if idx < 2 else base_empty
        snap.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        ts = 1700000000 + idx * 10
        os.utime(snap, (ts, ts))
        created.append(snap)

    config._prune_history_backups(str(cfg), keep=10)

    # 最旧的那份（idx=0）应被淘汰，次旧且带 key 的（idx=1）应被保活
    assert not created[0].exists()
    assert created[1].exists()
    for snap in created[2:]:
        assert snap.exists()

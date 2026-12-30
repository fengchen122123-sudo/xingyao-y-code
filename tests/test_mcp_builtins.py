import json

import pytest

import core.mcp_client as mcp_client
from core.mcp_builtins import (
    build_builtin_server_config,
    get_builtin_preset,
    list_builtin_presets,
    resolve_builtin_api_key,
)
from core.mcp_client import MCPManager


def test_builtin_presets_include_search_and_tokenrhythm_services():
    ids = [preset["id"] for preset in list_builtin_presets()]

    assert ids == ["exa", "tavily", "yuanbao", "tokenrhythm"]
    for preset in list_builtin_presets():
        assert preset["title"] and preset["description"]
        assert preset["quota_note"]
        assert preset["api_key_hint"]
        assert preset["signup_url"].startswith("https://")


def test_exa_preset_works_without_api_key():
    preset = get_builtin_preset("exa")

    url, headers = build_builtin_server_config(preset)

    assert url == "https://mcp.exa.ai/mcp?tools=web_search_exa,web_fetch_exa"
    assert headers == {}
    assert preset["api_key_required"] is False


def test_exa_preset_with_optional_key_appends_query():
    preset = get_builtin_preset("exa")

    url, _ = build_builtin_server_config(preset, "exa-key-1")

    assert "exaApiKey=exa-key-1" in url


def test_tavily_preset_requires_api_key():
    preset = get_builtin_preset("tavily")

    with pytest.raises(ValueError) as info:
        build_builtin_server_config(preset, "")

    assert "API Key" in str(info.value)

    url, headers = build_builtin_server_config(preset, "tvly-abc")

    assert url == "https://mcp.tavily.com/mcp/?tavilyApiKey=tvly-abc"
    assert headers == {}


def test_yuanbao_preset_puts_key_in_authorization_header():
    preset = get_builtin_preset("yuanbao")

    url, headers = build_builtin_server_config(preset, "sk-abc")

    assert url == "https://api.wsa.cloud.tencent.com/Mcp"
    assert headers == {"Authorization": "Bearer sk-abc"}


def test_builtin_preset_rejects_whitespace_in_key():
    preset = get_builtin_preset("tavily")

    with pytest.raises(ValueError):
        build_builtin_server_config(preset, "tvly abc")


def test_tavily_key_is_url_encoded():
    preset = get_builtin_preset("tavily")

    url, _ = build_builtin_server_config(preset, "tvly+a/b")

    assert "tavilyApiKey=tvly%2Ba%2Fb" in url


def test_tokenrhythm_preset_targets_mcp_endpoint_with_bearer_header():
    preset = get_builtin_preset("tokenrhythm")

    assert preset["url"] == "https://tokenrhythm.studio/v1/mcp"
    assert preset["api_key_required"] is True
    assert preset["auto_key_source"] == "tokenrhythm"

    url, headers = build_builtin_server_config(preset, "sk-tr-1")

    assert url == "https://tokenrhythm.studio/v1/mcp"
    assert headers == {"Authorization": "Bearer sk-tr-1"}


def test_resolve_builtin_api_key_prefers_manual_key_for_non_auto_preset():
    preset = get_builtin_preset("tavily")

    assert resolve_builtin_api_key(preset, "tvly-abc") == ("tvly-abc", "ok")


def test_resolve_builtin_api_key_missing_for_keyed_preset():
    preset = get_builtin_preset("tavily")

    assert resolve_builtin_api_key(preset, None) == ("", "missing")


def test_resolve_builtin_api_key_reads_tokenrhythm_model_config(monkeypatch):
    from core import tokenrhythm_auth

    preset = get_builtin_preset("tokenrhythm")
    monkeypatch.setattr(tokenrhythm_auth, "current_api_key", lambda: "sk-auto")
    monkeypatch.setattr(tokenrhythm_auth, "api_key_status", lambda key: "ok")

    assert resolve_builtin_api_key(preset, None) == ("sk-auto", "ok")


def test_resolve_builtin_api_key_missing_when_no_tokenrhythm_key(monkeypatch):
    from core import tokenrhythm_auth

    preset = get_builtin_preset("tokenrhythm")
    monkeypatch.setattr(tokenrhythm_auth, "current_api_key", lambda: "")

    assert resolve_builtin_api_key(preset, None) == ("", "missing")


def test_resolve_builtin_api_key_reports_invalid_auto_key(monkeypatch):
    from core import tokenrhythm_auth

    preset = get_builtin_preset("tokenrhythm")
    monkeypatch.setattr(tokenrhythm_auth, "current_api_key", lambda: "sk-old")
    monkeypatch.setattr(tokenrhythm_auth, "api_key_status", lambda key: "invalid")

    assert resolve_builtin_api_key(preset, None) == ("", "invalid")


def test_resolve_builtin_api_key_reports_probe_error(monkeypatch):
    from core import tokenrhythm_auth

    preset = get_builtin_preset("tokenrhythm")
    monkeypatch.setattr(tokenrhythm_auth, "current_api_key", lambda: "sk-x")
    monkeypatch.setattr(tokenrhythm_auth, "api_key_status", lambda key: "error")

    assert resolve_builtin_api_key(preset, None) == ("", "error")


def test_resolve_builtin_api_key_verifies_manual_tokenrhythm_key(monkeypatch):
    from core import tokenrhythm_auth

    preset = get_builtin_preset("tokenrhythm")
    monkeypatch.setattr(tokenrhythm_auth, "api_key_status", lambda key: "invalid")

    assert resolve_builtin_api_key(preset, "sk-bad") == ("", "invalid")


def test_resolve_builtin_api_key_rejects_whitespace_key():
    preset = get_builtin_preset("tokenrhythm")

    with pytest.raises(ValueError):
        resolve_builtin_api_key(preset, "sk bad")


@pytest.fixture
def manager(monkeypatch, tmp_path):
    monkeypatch.setattr(mcp_client, "_emit_status", lambda *a, **k: None)
    mgr = MCPManager()
    cfg = tmp_path / "mcp.json"
    cfg.write_text(json.dumps({"mcpServers": {}}), encoding="utf-8")
    mgr.config_file = str(cfg)
    yield mgr
    try:
        mgr.close()
        mgr.loop.call_soon_threadsafe(mgr.loop.stop)
        mgr.thread.join(timeout=2)
    except Exception:
        pass


def test_install_builtin_server_writes_remote_config(manager, monkeypatch):
    monkeypatch.setattr(manager, "reconnect", lambda: (True, "ok"))
    monkeypatch.setattr(
        mcp_client.credentials, "protect_secret", lambda v: "dpapi:enc(" + v + ")"
    )

    ok, _ = manager.install_builtin_server("yuanbao", "sk-abc")

    assert ok is True
    saved = json.loads(open(manager.config_file, encoding="utf-8").read())
    entry = saved["mcpServers"]["yuanbao"]
    assert entry["url"] == "https://api.wsa.cloud.tencent.com/Mcp"
    assert entry["headers"] == {"Authorization": "dpapi:enc(Bearer sk-abc)"}


def test_install_builtin_server_requires_key_for_keyed_preset(manager, monkeypatch):
    monkeypatch.setattr(manager, "reconnect", lambda: (True, "ok"))

    ok, message = manager.install_builtin_server("tavily")

    assert ok is False
    assert "API Key" in message
    saved = json.loads(open(manager.config_file, encoding="utf-8").read())
    assert saved["mcpServers"] == {}


def test_install_builtin_server_rejects_unknown_preset(manager):
    ok, message = manager.install_builtin_server("nope")

    assert ok is False
    assert "未知" in message


def test_empty_config_does_not_autoseed_or_enable_builtins(manager):
    manager._load_config()

    assert manager.config["mcpServers"] == {}
    assert manager.servers == {}
    assert manager.tool_schemas == []
    saved = json.loads(open(manager.config_file, encoding="utf-8").read())
    assert saved["mcpServers"] == {}, "内置服务默认关闭：不得自动写入 mcp.json"

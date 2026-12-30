import os

import core.mcp_selector as mcp_selector


def test_build_server_config_expands_home_arg():
    preset = {"args": ["-y", "@modelcontextprotocol/server-filesystem", "$HOME"], "fields": []}

    args, env = mcp_selector._build_server_config(preset, {})

    assert args[-1] == os.path.expanduser("~")
    assert env == {}


def test_build_server_config_expands_tilde_and_env_vars(monkeypatch):
    monkeypatch.setenv("YC_TEST_EXPAND_DIR", "xdata")
    preset = {"args": ["$YC_TEST_EXPAND_DIR/sub", "~/data"], "fields": []}

    args, _ = mcp_selector._build_server_config(preset, {})

    assert args[0] == "xdata/sub"
    assert args[1] == os.path.expanduser("~") + "/data"


def test_postgres_preset_passes_dsn_via_env_not_args():
    preset = next(p for p in mcp_selector.PRESET_MCPS if p["name"] == "postgres")
    dsn = "postgresql://user:pass@host:5432/db"
    field_name = preset["fields"][0]["name"]

    args, env = mcp_selector._build_server_config(preset, {field_name: dsn})

    assert all(dsn not in str(a) for a in args), "DSN 不得出现在 args（可被 WMI 读取）"
    assert env[field_name] == dsn


def test_filesystem_preset_no_longer_keeps_literal_home():
    preset = next(p for p in mcp_selector.PRESET_MCPS if p["name"] == "filesystem")

    args, _ = mcp_selector._build_server_config(preset, {})

    assert "$HOME" not in args
    assert args[-1] == os.path.expanduser("~")


def test_builtin_presets_are_listed_first_with_remote_urls():
    names = [p["name"] for p in mcp_selector.PRESET_MCPS[:3]]

    assert names == ["exa", "tavily", "yuanbao"]
    for preset in mcp_selector.PRESET_MCPS[:3]:
        assert preset.get("url", "").startswith("https://")
        assert preset.get("support_level") == "official"
    exa = mcp_selector.PRESET_MCPS[0]
    assert exa["fields"] == [], "Exa 免 Key，不应要求输入字段"
    tavily = mcp_selector.PRESET_MCPS[1]
    assert tavily["fields"][0]["name"] == "api_key"
    assert tavily["fields"][0]["secret"] is True


def test_build_remote_preset_config_expands_tavily_key():
    preset = next(p for p in mcp_selector.PRESET_MCPS if p["name"] == "tavily")

    url, headers = mcp_selector._build_remote_preset_config(preset, {"api_key": "tvly-abc"})

    assert url == "https://mcp.tavily.com/mcp/?tavilyApiKey=tvly-abc"
    assert headers == {}


def test_build_remote_preset_config_expands_yuanbao_header():
    preset = next(p for p in mcp_selector.PRESET_MCPS if p["name"] == "yuanbao")

    url, headers = mcp_selector._build_remote_preset_config(preset, {"api_key": "sk-abc"})

    assert url == "https://api.wsa.cloud.tencent.com/Mcp"
    assert headers == {"Authorization": "Bearer sk-abc"}


def test_build_remote_preset_config_exa_keyless():
    preset = next(p for p in mcp_selector.PRESET_MCPS if p["name"] == "exa")

    url, headers = mcp_selector._build_remote_preset_config(preset, {})

    assert url == "https://mcp.exa.ai/mcp?tools=web_search_exa,web_fetch_exa"
    assert headers == {}


def test_builtin_presets_include_tokenrhythm_remote_preset():
    preset = next(p for p in mcp_selector.PRESET_MCPS if p["name"] == "tokenrhythm")

    assert preset["url"] == "https://tokenrhythm.studio/v1/mcp"
    assert preset["fields"][0]["name"] == "api_key"
    assert preset["fields"][0]["secret"] is True

    url, headers = mcp_selector._build_remote_preset_config(preset, {"api_key": "sk-tr"})

    assert url == "https://tokenrhythm.studio/v1/mcp"
    assert headers == {"Authorization": "Bearer sk-tr"}


def test_preset_line_count_counts_remote_url_line():
    exa = next(p for p in mcp_selector.PRESET_MCPS if p["name"] == "exa")

    # 1 标题行 + 1 url 行 + 0 字段行 + 1 signup_url 行 + 0 custom 行 + 1 空行
    assert mcp_selector._preset_line_count(exa) == 4

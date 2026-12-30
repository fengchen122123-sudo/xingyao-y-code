"""代理环境变量净化：NO_PROXY 非法条目（尤其带方括号的 IPv6）不再让 httpx 崩溃。"""

from __future__ import annotations

import pytest

from core.net_env import sanitize_no_proxy_env, sanitize_proxy_env


def _clear_no_proxy(monkeypatch):
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)


def test_sanitize_no_proxy_rewrites_bracketed_ipv6(monkeypatch):
    _clear_no_proxy(monkeypatch)
    monkeypatch.setenv("NO_PROXY", "[::1],localhost")

    rewritten = sanitize_no_proxy_env()

    import os

    assert rewritten == ["NO_PROXY"]
    assert os.environ["NO_PROXY"] == "::1,localhost"


def test_httpx_client_creatable_after_sanitize(monkeypatch):
    import os

    import httpx

    _clear_no_proxy(monkeypatch)
    monkeypatch.setenv("NO_PROXY", "[::1],localhost")

    sanitize_no_proxy_env()
    assert os.environ["NO_PROXY"] == "::1,localhost"

    client = httpx.Client()
    try:
        assert client is not None
    finally:
        client.close()


def test_sanitize_no_proxy_keeps_valid_entries_untouched(monkeypatch):
    valid = "localhost,127.0.0.1,.corp.example.com,10.0.0.0/8,*.foo.com,::1"
    _clear_no_proxy(monkeypatch)
    monkeypatch.setenv("NO_PROXY", valid)

    rewritten = sanitize_no_proxy_env()

    import os

    assert rewritten == []
    assert os.environ["NO_PROXY"] == valid


def test_sanitize_no_proxy_drops_cidr_ipv6_entry(monkeypatch):
    import os

    _clear_no_proxy(monkeypatch)
    monkeypatch.setenv("NO_PROXY", "2001:db8::/32,localhost")

    rewritten = sanitize_no_proxy_env()

    assert rewritten == ["NO_PROXY"]
    assert os.environ["NO_PROXY"] == "localhost"


def test_sanitize_no_proxy_normalizes_bracketed_ipv6_with_port(monkeypatch):
    import os

    _clear_no_proxy(monkeypatch)
    monkeypatch.setenv("NO_PROXY", "[::1]:8080,localhost")

    rewritten = sanitize_no_proxy_env()

    assert rewritten == ["NO_PROXY"]
    assert os.environ["NO_PROXY"] == "::1,localhost"


def test_sanitize_no_proxy_drops_malformed_bracketed_host(monkeypatch):
    import os

    _clear_no_proxy(monkeypatch)
    monkeypatch.setenv("NO_PROXY", "[::1].example.com,localhost")

    rewritten = sanitize_no_proxy_env()

    assert rewritten == ["NO_PROXY"]
    assert os.environ["NO_PROXY"] == "localhost"


def test_sanitize_proxy_env_does_not_break_http_proxy(monkeypatch):
    import os

    _clear_no_proxy(monkeypatch)
    monkeypatch.setenv("HTTP_PROXY", "http://10.9.9.9:3128")

    sanitize_proxy_env()

    assert os.environ["HTTP_PROXY"] == "http://10.9.9.9:3128"


def test_map_llm_error_classifies_httpx_invalid_url_as_proxy_config():
    import httpx

    from core.llm_error_mapper import map_llm_error

    exc = httpx.InvalidURL("Invalid port: ':1]'")
    info = map_llm_error(exc)

    assert info.category == "proxy_config"
    text = " ".join([info.title, info.reason, info.suggestion])
    assert "代理" in text
    assert "NO_PROXY" in text


def test_shared_client_sanitizes_no_proxy_before_building(monkeypatch):
    import os

    from core import llm_native_transport

    _clear_no_proxy(monkeypatch)
    monkeypatch.setenv("NO_PROXY", "[::1],localhost")
    monkeypatch.setattr(llm_native_transport, "_client_instance", None)

    client = llm_native_transport._get_shared_client()
    try:
        assert client is not None
        assert os.environ["NO_PROXY"] == "::1,localhost"
    finally:
        client.close()
        llm_native_transport._client_instance = None


def test_sanitize_no_proxy_reports_dropped_entries_via_log(monkeypatch):
    logs = []

    _clear_no_proxy(monkeypatch)
    monkeypatch.setenv("NO_PROXY", "[::1].example.com,localhost")

    sanitize_no_proxy_env(log=logs.append)

    assert any("NO_PROXY" in line for line in logs)


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("[::1],localhost", "::1,localhost"),
        ("localhost", "localhost"),
        ("[::1]:8080,localhost", "::1,localhost"),
    ],
)
def test_sanitize_no_proxy_parametrized(monkeypatch, raw, expected):
    import os

    _clear_no_proxy(monkeypatch)
    monkeypatch.setenv("NO_PROXY", raw)

    sanitize_no_proxy_env()

    assert os.environ["NO_PROXY"] == expected

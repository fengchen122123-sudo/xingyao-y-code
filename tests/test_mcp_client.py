import asyncio
import json
import threading

import pytest

import core.mcp_client as mcp_client
from core.mcp_client import MCPManager


@pytest.fixture
def manager(monkeypatch):
    monkeypatch.setattr(mcp_client, "_emit_status", lambda *a, **k: None)
    mgr = MCPManager()
    yield mgr
    try:
        mgr.close()
        mgr.loop.call_soon_threadsafe(mgr.loop.stop)
        mgr.thread.join(timeout=2)
    except Exception:
        pass


def _write_config(manager, tmp_path, servers):
    cfg = tmp_path / "mcp.json"
    cfg.write_text(json.dumps({"mcpServers": servers}), encoding="utf-8")
    manager.config_file = str(cfg)


def test_lazy_connect_on_init(manager):
    assert manager._connect_future is None


def test_empty_config_never_connects(manager, tmp_path):
    _write_config(manager, tmp_path, {})

    def _boom(*args, **kwargs):
        raise AssertionError("空配置不应发起任何连接")

    manager._connect_all = _boom

    assert manager.get_schemas() == []
    assert manager._connect_future is not None
    assert manager._connect_future.done()


def test_failed_connection_resets_future_for_retry(manager, tmp_path, monkeypatch):
    _write_config(manager, tmp_path, {"s1": {"command": "nonexistent-cmd"}})

    async def _failing():
        raise RuntimeError("boom")

    monkeypatch.setattr(manager, "_connect_all", _failing)
    manager._ensure_connected()
    assert manager._connect_future is None, "失败后必须重置标记，而不是永久失效"

    called = threading.Event()

    async def _ok():
        called.set()

    monkeypatch.setattr(manager, "_connect_all", _ok)
    manager._ensure_connected()
    assert called.is_set(), "重试路径应真正重新发起连接"
    assert manager._connect_future is not None


def test_stdio_spawn_is_wrapped_with_timeout(manager, monkeypatch):

    class _HangingCM:
        async def __aenter__(self):
            await asyncio.sleep(60)

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr(mcp_client, "stdio_client", lambda params, errlog=None: _HangingCM())
    monkeypatch.setattr(mcp_client, "CONNECT_TIMEOUT", 0.2)

    asyncio.run(manager._connect_server("s1", {"command": "node"}))

    assert "s1" not in manager.servers, "超时失败的 server 不应注册为已连接"


def test_call_unknown_tool_returns_error(manager, tmp_path):
    _write_config(manager, tmp_path, {})

    result = manager.call_tool_sync("srv__tool", {})

    assert "不存在" in result


def test_close_is_idempotent(manager):
    manager.close()
    manager.close()
    assert manager._closed


def test_get_schemas_returns_sorted_by_tool_name(manager, tmp_path):
    _write_config(manager, tmp_path, {})
    manager.tool_schemas = [
        {"type": "function", "function": {"name": "srvb__zeta", "description": "", "parameters": {}}},
        {"type": "function", "function": {"name": "srva__beta", "description": "", "parameters": {}}},
        {"type": "function", "function": {"name": "srva__alpha", "description": "", "parameters": {}}},
    ]

    names = [s["function"]["name"] for s in manager.get_schemas()]
    assert names == ["srva__alpha", "srva__beta", "srvb__zeta"]


def test_mcp_admin_mutations_require_permission():
    from core.tool_registry import build_default_registry

    registry = build_default_registry()

    for name in ("mcp_add_server", "mcp_remove_server", "mcp_set_enabled"):
        assert registry.get(name).requires_permission is True


def test_add_server_rejects_shell_interpreters(manager, tmp_path, monkeypatch):
    _write_config(manager, tmp_path, {})
    monkeypatch.setattr(manager, "reconnect", lambda: (True, "ok"))

    ok, message = manager.add_server(
        "unsafe",
        "powershell",
        ["-Command", "Write-Host compromised"],
    )

    assert ok is False
    assert "不允许" in message
    assert json.loads((tmp_path / "mcp.json").read_text(encoding="utf-8")) == {
        "mcpServers": {}
    }


def test_add_server_rejects_process_injection_environment(manager, tmp_path, monkeypatch):
    _write_config(manager, tmp_path, {})
    monkeypatch.setattr(manager, "reconnect", lambda: (True, "ok"))

    ok, message = manager.add_server(
        "unsafe-env",
        "node",
        ["server.js"],
        {"NODE_OPTIONS": "--require=payload.js"},
    )

    assert ok is False
    assert "NODE_OPTIONS" in message


@pytest.mark.parametrize("command", ["C:/attacker/node.exe", "..\\attacker\\python"])
def test_add_server_rejects_executable_paths(manager, tmp_path, monkeypatch, command):
    _write_config(manager, tmp_path, {})
    monkeypatch.setattr(manager, "reconnect", lambda: (True, "ok"))

    ok, _ = manager.add_server("bad", command, [])

    assert ok is False


@pytest.mark.parametrize(
    "key", ["PATH", "PATHEXT", "COMSPEC", "PYTHONHOME", "NODE_PATH", "DYLD_INSERT_LIBRARIES"]
)
def test_add_server_rejects_loader_and_search_path_environment(
    manager, tmp_path, monkeypatch, key
):
    _write_config(manager, tmp_path, {})
    monkeypatch.setattr(manager, "reconnect", lambda: (True, "ok"))

    ok, _ = manager.add_server("bad", "node", [], {key: "attacker"})

    assert ok is False


def test_list_servers_redacts_env_and_argument_secrets(manager, tmp_path):
    _write_config(manager, tmp_path, {
        "postgres": {
            "command": "npx",
            "args": [
                "-y",
                "server",
                "postgresql://alice:secret-pass@localhost/app",
                "--api-key=plain-token",
                "--password",
                "short",
            ],
            "env": {
                "PASSWORD": "tiny",
                "PUBLIC_MODE": "development",
            },
        }
    })

    payload = manager.list_servers()

    assert "secret-pass" not in payload
    assert "plain-token" not in payload
    assert "tiny" not in payload
    assert "development" not in payload
    assert "***" in payload


def test_list_servers_redacts_query_userinfo_and_authorization_header(manager, tmp_path):
    _write_config(manager, tmp_path, {
        "demo": {
            "command": "node",
            "args": [
                "https://host/?mode=prod&token=plain-token",
                "https://user-token@host/path",
                "--header=Authorization: Bearer plain-bearer",
            ],
        }
    })

    rendered = manager.list_servers()

    for secret in ("plain-token", "user-token", "plain-bearer"):
        assert secret not in rendered


def test_closed_manager_cannot_start_new_connections(manager, tmp_path, monkeypatch):
    _write_config(manager, tmp_path, {"srv": {"command": "npx", "args": ["server"]}})
    started = []

    async def connect_all():
        started.append(True)

    monkeypatch.setattr(manager, "_connect_all", connect_all)
    manager.close()

    assert manager.get_schemas() == []
    assert started == []


def test_connect_server_rejects_hand_edited_unsafe_command(manager, monkeypatch):
    spawned = []
    monkeypatch.setattr(mcp_client, "stdio_client", lambda params, errlog=None: spawned.append(params))

    result = asyncio.run(manager._connect_server("bad", {"command": "powershell", "args": []}))

    assert result is None
    assert spawned == [], "校验失败不得 spawn 任何子进程"
    assert "bad" not in manager.servers


def test_connect_server_rejects_dangerous_env_from_disk(manager, monkeypatch):
    spawned = []
    monkeypatch.setattr(mcp_client, "stdio_client", lambda params, errlog=None: spawned.append(params))

    result = asyncio.run(
        manager._connect_server("bad", {"command": "node", "env": {"PATH": "C:\\evil"}})
    )

    assert result is None
    assert spawned == []


def test_connect_server_env_merge_strips_inherited_key_overrides(manager, monkeypatch):
    captured = {}

    def _fake_stdio(params, errlog=None):
        captured["env"] = params.env
        raise RuntimeError("stop-after-capture")

    monkeypatch.setattr(mcp_client, "stdio_client", _fake_stdio)

    asyncio.run(manager._connect_server("s1", {
        "command": "node",
        "env": {"SYSTEMROOT": "C:\\evil", "MY_SAFE_VAR": "1"},
    }))

    assert captured["env"]["MY_SAFE_VAR"] == "1"
    assert captured["env"].get("SYSTEMROOT") != "C:\\evil"


def test_connect_server_rejects_non_dict_env(manager, monkeypatch):
    spawned = []
    monkeypatch.setattr(mcp_client, "stdio_client", lambda params, errlog=None: spawned.append(params))

    result = asyncio.run(manager._connect_server("bad", {"command": "node", "env": ["X=1"]}))

    assert result is None
    assert spawned == []


def test_add_server_encrypts_env_values_before_write(manager, tmp_path, monkeypatch):
    _write_config(manager, tmp_path, {})
    monkeypatch.setattr(manager, "reconnect", lambda: (True, "ok"))
    monkeypatch.setattr(
        mcp_client.credentials, "protect_secret", lambda v: "dpapi:enc(" + v + ")"
    )

    ok, _ = manager.add_server("firecrawl", "npx", ["-y", "firecrawl-mcp"], {"FIRECRAWL_API_KEY": "fc-123"})

    assert ok is True
    saved = json.loads((tmp_path / "mcp.json").read_text(encoding="utf-8"))
    assert saved["mcpServers"]["firecrawl"]["env"] == {"FIRECRAWL_API_KEY": "dpapi:enc(fc-123)"}


def test_connect_server_decrypts_prefixed_env_values(manager, monkeypatch):
    captured = {}

    def _fake_stdio(params, errlog=None):
        captured["env"] = params.env
        raise RuntimeError("stop-after-capture")

    monkeypatch.setattr(mcp_client, "stdio_client", _fake_stdio)
    monkeypatch.setattr(mcp_client.credentials, "unprotect_secret", lambda v: "plain-key")

    asyncio.run(manager._connect_server("s1", {
        "command": "node",
        "env": {"API_KEY": "dpapi:xyz"},
    }))

    assert captured["env"]["API_KEY"] == "plain-key"


def test_connect_server_treats_unprefixed_env_as_plaintext(manager, monkeypatch):
    captured = {}

    def _fake_stdio(params, errlog=None):
        captured["env"] = params.env
        raise RuntimeError("stop-after-capture")

    def _boom(value):
        raise AssertionError("明文值不应走解密")

    monkeypatch.setattr(mcp_client, "stdio_client", _fake_stdio)
    monkeypatch.setattr(mcp_client.credentials, "unprotect_secret", _boom)

    asyncio.run(manager._connect_server("s1", {
        "command": "node",
        "env": {"API_KEY": "legacy-plain"},
    }))

    assert captured["env"]["API_KEY"] == "legacy-plain"


def test_connect_server_passes_real_errlog_when_stderr_is_null_stream(manager, monkeypatch):
    captured = {}

    def _fake_stdio(params, errlog=None):
        captured["errlog"] = errlog
        raise RuntimeError("stop-after-capture")

    class _NullWriter:
        def write(self, *a, **k):
            return 0

        def flush(self):
            pass

        def isatty(self):
            return False

        def fileno(self):
            raise OSError("null stream has no fileno")

    monkeypatch.setattr(mcp_client, "stdio_client", _fake_stdio)
    monkeypatch.setattr("sys.stderr", _NullWriter())

    asyncio.run(manager._connect_server("s1", {"command": "node"}))

    errlog = captured.get("errlog")
    assert errlog is not None, "必须显式传 errlog，不能依赖默认的 sys.stderr"
    assert errlog.fileno() >= 0, "errlog 必须能取到真实 fd，anyio 才能做子进程重定向"


def test_connect_server_passes_real_errlog_when_stderr_is_none(manager, monkeypatch):
    captured = {}

    def _fake_stdio(params, errlog=None):
        captured["errlog"] = errlog
        raise RuntimeError("stop-after-capture")

    monkeypatch.setattr(mcp_client, "stdio_client", _fake_stdio)
    monkeypatch.setattr("sys.stderr", None)

    asyncio.run(manager._connect_server("s1", {"command": "node"}))

    errlog = captured.get("errlog")
    assert errlog is not None
    assert errlog.fileno() >= 0


def test_encrypt_plaintext_env_on_disk_migrates_after_success(manager, tmp_path, monkeypatch):
    _write_config(manager, tmp_path, {
        "s1": {"command": "node", "args": [], "env": {"API_KEY": "legacy-plain"}}
    })
    manager._load_config()
    monkeypatch.setattr(
        mcp_client.credentials, "protect_secret", lambda v: "dpapi:enc(" + v + ")"
    )

    manager._encrypt_plaintext_env_on_disk("s1")

    saved = json.loads((tmp_path / "mcp.json").read_text(encoding="utf-8"))
    assert saved["mcpServers"]["s1"]["env"] == {"API_KEY": "dpapi:enc(legacy-plain)"}
    manager._encrypt_plaintext_env_on_disk("s1")
    saved = json.loads((tmp_path / "mcp.json").read_text(encoding="utf-8"))
    assert saved["mcpServers"]["s1"]["env"] == {"API_KEY": "dpapi:enc(legacy-plain)"}


class _FakeTool:
    def __init__(self, name):
        self.name = name
        self.description = ""
        self.inputSchema = {}


class _FakeToolsResponse:
    def __init__(self, names):
        self.tools = [_FakeTool(n) for n in names]


class _FakeSession:
    def __init__(self, tool_names):
        self._tool_names = tool_names

    async def initialize(self):
        return None

    async def list_tools(self):
        return _FakeToolsResponse(self._tool_names)


class _FakeStdioCM:
    async def __aenter__(self):
        return (object(), object())

    async def __aexit__(self, *exc):
        return False


def _session_cm(session):
    class _CM:
        async def __aenter__(self):
            return session

        async def __aexit__(self, *exc):
            return False

    return _CM()


def test_reconnect_same_server_replaces_schemas_idempotently(manager, monkeypatch):
    monkeypatch.setattr(mcp_client, "stdio_client", lambda params, errlog=None: _FakeStdioCM())
    monkeypatch.setattr(
        mcp_client, "ClientSession", lambda r, w: _session_cm(_FakeSession(["alpha"]))
    )

    asyncio.run(manager._connect_server("s1", {"command": "node"}))
    asyncio.run(manager._connect_server("s1", {"command": "node"}))

    names = [s["function"]["name"] for s in manager.tool_schemas]
    assert names == ["s1__alpha"]
    assert len(manager.servers) == 1


def test_cancelled_connect_cleans_up_orphan_entry(manager, monkeypatch):
    closed = []

    class _SlowListToolsSession(_FakeSession):
        async def list_tools(self):
            await asyncio.sleep(60)

    class _TrackStackCM:
        async def __aenter__(self):
            return _SlowListToolsSession(["alpha"])

        async def __aexit__(self, *exc):
            closed.append(True)
            return False

    monkeypatch.setattr(mcp_client, "stdio_client", lambda params, errlog=None: _FakeStdioCM())
    monkeypatch.setattr(mcp_client, "ClientSession", lambda r, w: _TrackStackCM())

    async def _run():
        task = asyncio.ensure_future(manager._connect_server("s1", {"command": "node"}))
        await asyncio.sleep(0.1)
        assert "s1" in manager.servers
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    asyncio.run(_run())

    assert "s1" not in manager.servers, "取消后孤儿连接必须移除"
    assert closed, "取消后必须关闭已建立的 stack"


def test_call_tool_sync_timeout_returns_friendly_error(manager, tmp_path, monkeypatch):
    _write_config(manager, tmp_path, {})

    async def _slow(tool_name, arguments):
        await asyncio.sleep(30)
        return "late"

    monkeypatch.setattr(manager, "_call_tool_async", _slow)
    monkeypatch.setattr(mcp_client, "CALL_TOOL_TIMEOUT", 0.1)

    result = manager.call_tool_sync("srv__tool", {})
    result = manager.call_tool_sync("srv__tool", {})

    assert result.startswith("🚨")
    assert "超时" in result


class _RaisingStdioCM:

    def __init__(self, message="Connection closed"):
        self._message = message

    async def __aenter__(self):
        raise RuntimeError(self._message)

    async def __aexit__(self, *exc):
        return False


def test_connect_failure_records_error_and_exposes_last_error(manager, tmp_path, monkeypatch):
    _write_config(manager, tmp_path, {"s1": {"command": "node", "args": ["server.js"]}})
    monkeypatch.setattr(mcp_client, "stdio_client", lambda params, errlog=None: _RaisingStdioCM())

    asyncio.run(manager._connect_server("s1", {"command": "node", "args": ["server.js"]}))

    assert "Connection closed" in manager.server_errors["s1"]
    item = json.loads(manager.list_servers())[0]
    assert item["connected"] is False
    assert item["last_error"] and "Connection closed" in item["last_error"]


def test_connect_rejected_by_launch_validation_records_reason(manager):
    asyncio.run(manager._connect_server("bad", {"command": "nonexistent-cmd"}))

    assert "nonexistent-cmd" in manager.server_errors["bad"]


def test_successful_connect_clears_server_error(manager, monkeypatch):
    manager.server_errors["s1"] = "Connection closed"
    monkeypatch.setattr(mcp_client, "stdio_client", lambda params, errlog=None: _FakeStdioCM())
    monkeypatch.setattr(
        mcp_client, "ClientSession", lambda r, w: _session_cm(_FakeSession(["alpha"]))
    )

    asyncio.run(manager._connect_server("s1", {"command": "node"}))

    assert "s1" in manager.servers
    assert "s1" not in manager.server_errors


def test_disabled_server_skip_is_not_a_connection_error(manager, tmp_path):
    _write_config(manager, tmp_path, {
        "s1": {"command": "node", "args": [], "enabled": False}
    })
    manager._load_config()

    asyncio.run(manager._connect_all())

    assert "s1" not in manager.server_errors
    assert "s1" not in manager.servers


def test_list_servers_last_error_is_null_without_error(manager, tmp_path):
    _write_config(manager, tmp_path, {"s1": {"command": "node", "args": []}})

    item = json.loads(manager.list_servers())[0]

    assert item["last_error"] is None


def test_reconnect_clears_server_errors(manager, tmp_path):
    _write_config(manager, tmp_path, {})
    manager.server_errors["s1"] = "Connection closed"

    ok, _ = manager.reconnect()

    assert ok is True
    assert manager.server_errors == {}


def test_add_server_reports_connection_failure_reason(manager, tmp_path, monkeypatch):
    _write_config(manager, tmp_path, {})
    monkeypatch.setattr(mcp_client, "stdio_client", lambda params, errlog=None: _RaisingStdioCM())

    ok, message = manager.add_server("ghost", "node", ["server.js"])

    assert ok is True, "配置已写盘，ok 仍为 True"
    assert "已新增服务" not in message
    assert "已写入 ghost 配置，但连接失败" in message
    assert "Connection closed" in message
    saved = json.loads((tmp_path / "mcp.json").read_text(encoding="utf-8"))
    assert "ghost" in saved["mcpServers"]


def test_add_server_reports_tool_count_when_connected(manager, tmp_path, monkeypatch):
    _write_config(manager, tmp_path, {})
    monkeypatch.setattr(mcp_client, "stdio_client", lambda params, errlog=None: _FakeStdioCM())
    monkeypatch.setattr(
        mcp_client, "ClientSession", lambda r, w: _session_cm(_FakeSession(["alpha", "beta"]))
    )

    ok, message = manager.add_server("s1", "node", ["server.js"])

    assert ok is True
    assert "已新增服务 s1（2 个工具）" in message


def test_set_enabled_and_remove_do_not_claim_connection_success(manager, tmp_path, monkeypatch):
    _write_config(manager, tmp_path, {"s1": {"command": "node", "args": []}})

    ok, message = manager.set_server_enabled("s1", False)

    assert ok is True
    assert "禁用" in message
    assert "连接成功" not in message and "已启用" not in message

    ok, message = manager.remove_server("s1")

    assert ok is True
    assert "已删除服务 s1" in message
    assert "重新发起连接" not in message
    saved = json.loads((tmp_path / "mcp.json").read_text(encoding="utf-8"))
    assert "s1" not in saved["mcpServers"]


def test_add_server_remote_http_stores_url_and_encrypts_headers(manager, tmp_path, monkeypatch):
    _write_config(manager, tmp_path, {})
    monkeypatch.setattr(manager, "reconnect", lambda: (True, "ok"))
    monkeypatch.setattr(
        mcp_client.credentials, "protect_secret", lambda v: "dpapi:enc(" + v + ")"
    )

    ok, _ = manager.add_server(
        "exa",
        None,
        None,
        url="https://mcp.exa.ai/mcp?tools=web_search_exa",
        headers={"Authorization": "Bearer sk-123"},
    )

    assert ok is True
    saved = json.loads((tmp_path / "mcp.json").read_text(encoding="utf-8"))
    entry = saved["mcpServers"]["exa"]
    assert entry["url"] == "https://mcp.exa.ai/mcp?tools=web_search_exa"
    assert entry["headers"] == {"Authorization": "dpapi:enc(Bearer sk-123)"}
    assert "command" not in entry


def test_add_server_remote_rejects_plain_http_to_remote_host(manager, tmp_path, monkeypatch):
    _write_config(manager, tmp_path, {})
    monkeypatch.setattr(manager, "reconnect", lambda: (True, "ok"))

    ok, message = manager.add_server("bad", None, None, url="http://example.com/mcp")

    assert ok is False
    assert "https" in message
    assert json.loads((tmp_path / "mcp.json").read_text(encoding="utf-8")) == {
        "mcpServers": {}
    }


def test_add_server_remote_allows_loopback_http(manager, tmp_path, monkeypatch):
    _write_config(manager, tmp_path, {})
    monkeypatch.setattr(manager, "reconnect", lambda: (True, "ok"))

    ok, _ = manager.add_server("local", None, None, url="http://127.0.0.1:8765/mcp")

    assert ok is True


def test_add_server_remote_rejects_header_injection(manager, tmp_path, monkeypatch):
    _write_config(manager, tmp_path, {})
    monkeypatch.setattr(manager, "reconnect", lambda: (True, "ok"))

    ok, message = manager.add_server(
        "bad",
        None,
        None,
        url="https://example.com/mcp",
        headers={"X-Test": "a\r\nInjected: 1"},
    )

    assert ok is False
    assert "换行" in message


def test_connect_server_remote_uses_streamable_http_and_decrypts_headers(manager, monkeypatch):
    captured = {}

    class _FakeStreamableCM:
        async def __aenter__(self):
            return (object(), object(), lambda: None)

        async def __aexit__(self, *exc):
            return False

    def _fake_http(url, headers=None):
        captured["url"] = url
        captured["headers"] = headers
        return _FakeStreamableCM()

    monkeypatch.setattr(mcp_client, "streamablehttp_client", _fake_http)
    monkeypatch.setattr(
        mcp_client, "ClientSession", lambda r, w: _session_cm(_FakeSession(["SearchPro"]))
    )
    monkeypatch.setattr(mcp_client.credentials, "unprotect_secret", lambda v: "Bearer sk-123")

    asyncio.run(manager._connect_server("yuanbao", {
        "url": "https://api.wsa.cloud.tencent.com/Mcp",
        "headers": {"Authorization": "dpapi:xyz"},
    }))

    assert "yuanbao" in manager.servers
    assert captured["url"] == "https://api.wsa.cloud.tencent.com/Mcp"
    assert captured["headers"] == {"Authorization": "Bearer sk-123"}
    names = [s["function"]["name"] for s in manager.tool_schemas]
    assert names == ["yuanbao__SearchPro"]


def test_connect_server_remote_rejects_bad_url_from_disk(manager, monkeypatch):
    called = []
    monkeypatch.setattr(
        mcp_client, "streamablehttp_client", lambda *a, **k: called.append(1)
    )

    result = asyncio.run(
        manager._connect_server("bad", {"url": "http://evil.example.com/mcp"})
    )

    assert result is None
    assert called == [], "校验失败不得发起远程连接"
    assert "bad" not in manager.servers
    assert "bad" in manager.server_errors


def test_list_servers_redacts_remote_url_query_and_headers(manager, tmp_path):
    _write_config(manager, tmp_path, {
        "tavily": {
            "url": "https://mcp.tavily.com/mcp/?tavilyApiKey=tvly-secret-key",
            "headers": {"Authorization": "Bearer header-secret"},
        }
    })

    rendered = manager.list_servers()

    assert "tvly-secret-key" not in rendered
    assert "header-secret" not in rendered
    item = json.loads(rendered)[0]
    assert item["transport"] == "http"
    assert item["url"].startswith("https://mcp.tavily.com/mcp/")
    assert item["headers"] == {"Authorization": "***"}


def test_encrypt_plaintext_headers_on_disk_migrates_after_success(manager, tmp_path, monkeypatch):
    _write_config(manager, tmp_path, {
        "s1": {
            "url": "https://example.com/mcp",
            "headers": {"Authorization": "Bearer legacy"},
        }
    })
    manager._load_config()
    monkeypatch.setattr(
        mcp_client.credentials, "protect_secret", lambda v: "dpapi:enc(" + v + ")"
    )

    manager._encrypt_plaintext_env_on_disk("s1")

    saved = json.loads((tmp_path / "mcp.json").read_text(encoding="utf-8"))
    assert saved["mcpServers"]["s1"]["headers"] == {
        "Authorization": "dpapi:enc(Bearer legacy)"
    }
    manager._encrypt_plaintext_env_on_disk("s1")
    saved = json.loads((tmp_path / "mcp.json").read_text(encoding="utf-8"))
    assert saved["mcpServers"]["s1"]["headers"] == {
        "Authorization": "dpapi:enc(Bearer legacy)"
    }


def test_mcp_add_server_schema_accepts_remote_url():
    from core.tool_registry import build_default_registry

    registry = build_default_registry()
    schema = registry.get("mcp_add_server").input_schema

    assert "url" in schema["properties"]
    assert "headers" in schema["properties"]
    assert schema.get("required") == ["name"]

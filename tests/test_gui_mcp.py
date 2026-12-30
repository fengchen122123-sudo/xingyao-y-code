import json
import threading

from gui_bridge import ApiBridge


class _FakeMcp:

    def __init__(
        self,
        ok=True,
        msg="已新增服务 fs",
        servers=None,
        remove_ok=True,
        remove_msg="已删除服务 fs",
    ):
        self.calls = []
        self.install_calls = []
        self.remove_calls = []
        self.remove_threads = []
        self._ok = ok
        self._msg = msg
        self._servers = servers if servers is not None else []
        self._remove_ok = remove_ok
        self._remove_msg = remove_msg

    def add_server(self, name, command, args, env=None, enabled=True, url=None, headers=None):
        call = {
            "name": name, "command": command, "args": args, "env": env, "enabled": enabled,
        }
        if url is not None:
            call["url"] = url
        if headers is not None:
            call["headers"] = headers
        self.calls.append(call)
        return self._ok, self._msg

    def install_builtin_server(self, preset_id, api_key=None):
        self.install_calls.append({"id": preset_id, "api_key": api_key})
        return self._ok, self._msg

    def remove_server(self, name):
        self.remove_calls.append(name)
        self.remove_threads.append(threading.current_thread().name)
        if self._remove_ok:
            self._servers = [s for s in self._servers if s.get("name") != name]
        return self._remove_ok, self._remove_msg

    def list_servers(self):
        return json.dumps(self._servers, ensure_ascii=False)

    def get_schemas(self):
        return []


def _bare_bridge(fake):
    bridge = ApiBridge.__new__(ApiBridge)
    bridge._mcp = fake
    bridge._events = []
    bridge.emit_event = lambda event, payload: bridge._events.append((event, payload))
    return bridge


def test_add_mcp_server_unavailable_when_manager_missing():
    bridge = _bare_bridge(None)
    res = bridge.add_mcp_server("fs", "npx", ["-y", "srv"])
    assert res["ok"] is False


def test_add_mcp_server_rejects_invalid_fields():
    fake = _FakeMcp()
    bridge = _bare_bridge(fake)
    assert bridge.add_mcp_server("", "npx", ["-y", "x"])["ok"] is False
    assert bridge.add_mcp_server("  ", "npx", ["-y", "x"])["ok"] is False
    assert bridge.add_mcp_server("fs", "", ["-y", "x"])["ok"] is False
    assert bridge.add_mcp_server("fs", "npx", "not-a-list")["ok"] is False
    assert bridge.add_mcp_server("fs", "npx", [], env="not-a-dict")["ok"] is False
    # 校验失败绝不能触达底层 add_server
    assert fake.calls == []


def test_add_mcp_server_success_in_background():
    fake = _FakeMcp()
    bridge = _bare_bridge(fake)
    done = threading.Event()
    orig_emit = bridge.emit_event
    bridge.emit_event = lambda e, p: (orig_emit(e, p), done.set())

    res = bridge.add_mcp_server("fs", "npx", ["-y", "srv"], env={"KEY": "v"}, enabled=True)
    assert res["ok"] is True
    assert "mcps" in res

    assert done.wait(5), "后台线程应完成并发出 mcp_status 事件"
    assert fake.calls == [{
        "name": "fs", "command": "npx", "args": ["-y", "srv"],
        "env": {"KEY": "v"}, "enabled": True,
    }]
    event, payload = bridge._events[-1]
    assert event == "mcp_status"
    assert payload["ok"] is True


def test_add_mcp_server_failure_propagates_to_event():
    fake = _FakeMcp(ok=False, msg="已存在同名服务")
    bridge = _bare_bridge(fake)
    done = threading.Event()
    orig_emit = bridge.emit_event
    bridge.emit_event = lambda e, p: (orig_emit(e, p), done.set())

    res = bridge.add_mcp_server("fs", "npx", [])
    assert res["ok"] is True
    assert done.wait(5)
    event, payload = bridge._events[-1]
    assert event == "mcp_status"
    assert payload["ok"] is False
    assert "已存在同名服务" in payload["msg"]


def test_add_mcp_server_empty_env_passed_as_none():
    fake = _FakeMcp()
    bridge = _bare_bridge(fake)
    done = threading.Event()
    orig_emit = bridge.emit_event
    bridge.emit_event = lambda e, p: (orig_emit(e, p), done.set())

    bridge.add_mcp_server("fs", "npx", [], env={})
    assert done.wait(5)
    assert fake.calls[0]["env"] is None


def test_add_mcp_server_remote_url_passes_url_and_headers():
    fake = _FakeMcp()
    bridge = _bare_bridge(fake)
    done = threading.Event()
    orig_emit = bridge.emit_event
    bridge.emit_event = lambda e, p: (orig_emit(e, p), done.set())

    res = bridge.add_mcp_server(
        "exa",
        "",
        [],
        enabled=True,
        url="https://mcp.exa.ai/mcp?tools=web_search_exa",
        headers={"Authorization": "Bearer sk-1"},
    )

    assert res["ok"] is True
    assert done.wait(5)
    call = fake.calls[0]
    assert call["command"] is None
    assert call["url"] == "https://mcp.exa.ai/mcp?tools=web_search_exa"
    assert call["headers"] == {"Authorization": "Bearer sk-1"}


def test_add_mcp_server_remote_requires_nonblank_url():
    fake = _FakeMcp()
    bridge = _bare_bridge(fake)

    assert bridge.add_mcp_server("exa", "", [], url="   ")["ok"] is False
    assert fake.calls == []


def test_get_mcp_builtins_returns_presets_with_install_state():
    fake = _FakeMcp(servers=[
        {"name": "exa", "enabled": True, "connected": True, "last_error": None},
    ])
    bridge = _bare_bridge(fake)

    items = bridge.get_mcp_builtins()

    assert [item["id"] for item in items] == ["exa", "tavily", "yuanbao", "tokenrhythm"]
    exa = items[0]
    assert exa["installed"] is True and exa["connected"] is True
    assert exa["api_key_required"] is False
    assert exa["auto_key"] is False
    tavily = items[1]
    assert tavily["installed"] is False
    assert tavily["api_key_required"] is True
    assert tavily["auto_key"] is False
    assert tavily["signup_url"].startswith("https://")
    assert tavily["api_key_hint"]
    yuanbao = items[2]
    assert yuanbao["api_key_required"] is True
    tokenrhythm = items[3]
    assert tokenrhythm["api_key_required"] is True
    assert tokenrhythm["auto_key"] is True
    assert tokenrhythm["signup_url"].startswith("https://")


def test_enable_mcp_builtin_requires_key_and_returns_signup_hint():
    fake = _FakeMcp()
    bridge = _bare_bridge(fake)

    res = bridge.enable_mcp_builtin("tavily")

    assert res["ok"] is False
    assert res["need_key"] is True
    assert res["signup_url"].startswith("https://")
    assert "API Key" in res["msg"]
    assert fake.install_calls == []


def test_enable_mcp_builtin_runs_in_background():
    fake = _FakeMcp()
    bridge = _bare_bridge(fake)
    done = threading.Event()
    orig_emit = bridge.emit_event
    bridge.emit_event = lambda e, p: (orig_emit(e, p), done.set())

    res = bridge.enable_mcp_builtin("exa")

    assert res["ok"] is True
    assert done.wait(5), "后台线程应完成并发出 mcp_status 事件"
    assert fake.install_calls == [{"id": "exa", "api_key": None}]
    event, payload = bridge._events[-1]
    assert event == "mcp_status"
    assert payload["ok"] is True


def test_enable_mcp_builtin_passes_api_key_for_keyed_preset():
    fake = _FakeMcp()
    bridge = _bare_bridge(fake)
    done = threading.Event()
    orig_emit = bridge.emit_event
    bridge.emit_event = lambda e, p: (orig_emit(e, p), done.set())

    res = bridge.enable_mcp_builtin("yuanbao", "sk-abc")

    assert res["ok"] is True
    assert done.wait(5)
    assert fake.install_calls == [{"id": "yuanbao", "api_key": "sk-abc"}]


def test_enable_mcp_builtin_rejects_unknown_preset():
    fake = _FakeMcp()
    bridge = _bare_bridge(fake)

    res = bridge.enable_mcp_builtin("nope")

    assert res["ok"] is False
    assert "未知" in res["msg"]
    assert fake.install_calls == []


def _stub_tokenrhythm_key(monkeypatch, *, current_key="", status="ok"):
    from core import tokenrhythm_auth as tr_auth

    monkeypatch.setattr(tr_auth, "current_api_key", lambda: current_key)
    monkeypatch.setattr(tr_auth, "api_key_status", lambda key: status)


def test_enable_mcp_builtin_tokenrhythm_uses_model_config_key(monkeypatch):
    _stub_tokenrhythm_key(monkeypatch, current_key="sk-auto", status="ok")
    fake = _FakeMcp()
    bridge = _bare_bridge(fake)
    done = threading.Event()
    orig_emit = bridge.emit_event
    bridge.emit_event = lambda e, p: (orig_emit(e, p), done.set())

    res = bridge.enable_mcp_builtin("tokenrhythm")

    assert res["ok"] is True
    assert done.wait(5)
    assert fake.install_calls == [{"id": "tokenrhythm", "api_key": "sk-auto"}]


def test_enable_mcp_builtin_tokenrhythm_without_key_returns_need_key(monkeypatch):
    _stub_tokenrhythm_key(monkeypatch, current_key="", status="ok")
    fake = _FakeMcp()
    bridge = _bare_bridge(fake)

    res = bridge.enable_mcp_builtin("tokenrhythm")

    assert res["ok"] is False
    assert res["need_key"] is True
    assert res["key_status"] == "missing"
    assert "API Key" in res["msg"]
    assert res["signup_url"].startswith("https://")
    assert fake.install_calls == []


def test_enable_mcp_builtin_tokenrhythm_invalid_auto_key_returns_need_key(monkeypatch):
    _stub_tokenrhythm_key(monkeypatch, current_key="sk-old", status="invalid")
    fake = _FakeMcp()
    bridge = _bare_bridge(fake)

    res = bridge.enable_mcp_builtin("tokenrhythm")

    assert res["ok"] is False
    assert res["need_key"] is True
    assert res["key_status"] == "invalid"
    assert "无法使用" in res["msg"]
    assert fake.install_calls == []


def test_enable_mcp_builtin_tokenrhythm_manual_key_invalid_keeps_prompt(monkeypatch):
    _stub_tokenrhythm_key(monkeypatch, current_key="", status="invalid")
    fake = _FakeMcp()
    bridge = _bare_bridge(fake)

    res = bridge.enable_mcp_builtin("tokenrhythm", "sk-bad")

    assert res["ok"] is False
    assert res["need_key"] is True
    assert res["key_status"] == "invalid"
    assert "无法使用" in res["msg"]
    assert fake.install_calls == []


def test_enable_mcp_builtin_tokenrhythm_manual_key_valid(monkeypatch):
    _stub_tokenrhythm_key(monkeypatch, current_key="", status="ok")
    fake = _FakeMcp()
    bridge = _bare_bridge(fake)
    done = threading.Event()
    orig_emit = bridge.emit_event
    bridge.emit_event = lambda e, p: (orig_emit(e, p), done.set())

    res = bridge.enable_mcp_builtin("tokenrhythm", "sk-new")

    assert res["ok"] is True
    assert done.wait(5)
    assert fake.install_calls == [{"id": "tokenrhythm", "api_key": "sk-new"}]


def test_get_mcp_builtins_defaults_all_off_and_is_read_only():
    fake = _FakeMcp(servers=[])
    bridge = _bare_bridge(fake)

    items = bridge.get_mcp_builtins()

    assert len(items) == 4
    for item in items:
        assert item["installed"] is False
        assert item["enabled"] is False
        assert item["connected"] is False
    # 仅读取元数据：不得安装/启用任何内置服务
    assert fake.calls == []
    assert fake.install_calls == []


def test_build_mcp_list_passes_last_error():
    fake = _FakeMcp(servers=[
        {"name": "fs", "enabled": True, "connected": True, "last_error": None},
        {"name": "bad", "enabled": False, "connected": False, "last_error": "连接超时"},
    ])
    bridge = _bare_bridge(fake)

    items = bridge._build_mcp_list()
    assert [i["name"] for i in items] == ["fs", "bad"]
    assert items[0]["last_error"] is None
    assert items[1]["last_error"] == "连接超时"
    assert items[0]["enabled"] is True and items[0]["connected"] is True
    assert items[1]["enabled"] is False and items[1]["connected"] is False
    assert all(i["tools_count"] == 0 for i in items)
    assert bridge.get_mcp_servers() == items


def test_build_mcp_list_missing_last_error_defaults_to_none():
    fake = _FakeMcp(servers=[{"name": "fs", "enabled": True, "connected": False}])
    bridge = _bare_bridge(fake)
    assert bridge._build_mcp_list()[0]["last_error"] is None


def test_remove_mcp_server_unavailable_when_manager_missing():
    bridge = _bare_bridge(None)
    res = bridge.remove_mcp_server("fs")
    assert res["ok"] is False
    assert "MCP 管理器不可用" in res["msg"]


def test_remove_mcp_server_rejects_blank_name():
    fake = _FakeMcp()
    bridge = _bare_bridge(fake)
    assert bridge.remove_mcp_server("")["ok"] is False
    assert bridge.remove_mcp_server("   ")["ok"] is False
    assert bridge.remove_mcp_server(None)["ok"] is False
    # 校验失败绝不能触达底层 remove_server
    assert fake.remove_calls == []


def test_remove_mcp_server_success_in_background():
    fake = _FakeMcp(servers=[{"name": "fs", "enabled": True, "connected": True, "last_error": None}])
    bridge = _bare_bridge(fake)
    done = threading.Event()
    orig_emit = bridge.emit_event
    bridge.emit_event = lambda e, p: (orig_emit(e, p), done.set())

    res = bridge.remove_mcp_server(" fs ")
    assert res["ok"] is True
    assert "正在删除 fs" in res["msg"]
    assert "mcps" in res

    assert done.wait(5), "后台线程应完成并发出 mcp_status 事件"
    assert fake.remove_calls == ["fs"]
    assert fake.remove_threads == ["gui-mcp-remove"]
    event, payload = bridge._events[-1]
    assert event == "mcp_status"
    assert payload["ok"] is True
    assert "已删除服务 fs" in payload["msg"]
    assert payload["mcps"] == []


def test_remove_mcp_server_failure_propagates_to_event():
    fake = _FakeMcp(
        servers=[{"name": "fs", "enabled": True, "connected": True, "last_error": None}],
        remove_ok=False,
        remove_msg="未找到 MCP 服务: fs",
    )
    bridge = _bare_bridge(fake)
    done = threading.Event()
    orig_emit = bridge.emit_event
    bridge.emit_event = lambda e, p: (orig_emit(e, p), done.set())

    res = bridge.remove_mcp_server("fs")
    assert res["ok"] is True
    assert done.wait(5)
    event, payload = bridge._events[-1]
    assert event == "mcp_status"
    assert payload["ok"] is False
    assert payload["msg"] == "未找到 MCP 服务: fs"
    assert payload["mcps"] == [{"name": "fs", "enabled": True, "connected": True, "tools_count": 0, "last_error": None}]

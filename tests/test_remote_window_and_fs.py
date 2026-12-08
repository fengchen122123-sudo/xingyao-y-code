"""独立远程节点桌面窗口与远程文件浏览/新建测试。"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.lan_server import LanServer
from core.remote_window import RemoteWindowHostApi, resolve_peer_web_url
from core.slash_commands.peer_commands import try_dispatch_peer_command


def test_lan_server_forbidden_methods_blocks_host_window_opener_but_allows_remote_fs():
    assert "open_lan_peer_window" in LanServer.FORBIDDEN_METHODS
    for allowed in (
        "browse_remote_dirs",
        "create_remote_folder",
        "create_remote_file",
        "select_workspace_by_path",
    ):
        assert allowed not in LanServer.FORBIDDEN_METHODS


def test_remote_host_api_lacks_backend_state_entry():
    host = RemoteWindowHostApi("peer-b", "星瑶Code - 笔记本")
    assert host.is_remote_host_shell() is True
    assert not hasattr(host, "get_initial_state")
    for method in (
        "window_minimize",
        "window_toggle_maximize",
        "window_close",
        "window_begin_drag",
        "window_begin_resize",
        "set_titlebar_theme",
    ):
        assert callable(getattr(host, method))


def test_resolve_peer_web_url_rewrites_loopback_ws_host_to_a2a_host():
    peer = {
        "id": "notebook",
        "name": "笔记本",
        "url": "http://192.168.50.88:8765/a2a",
        "protocol": "a2a",
        "token": "secret-tok",
        "enabled": True,
    }
    with patch("core.remote_window.lan_peers._http_json", return_value=(200, {
        "name": "笔记本",
        "x-xingyao-ws": "ws://127.0.0.1:54321/",
    })):
        url, name = resolve_peer_web_url(peer)

    assert name == "笔记本"
    assert url.startswith("http://192.168.50.88:54321/?")
    assert "token=secret-tok" in url
    assert "remote_peer=" in url


def test_resolve_peer_web_url_supports_lan_ws_and_rejects_missing_ws_or_token():
    ws_peer = {
        "id": "ws1",
        "name": "台式机",
        "url": "ws://192.168.1.9:55000/",
        "protocol": "lan_ws",
        "token": "tok-1",
    }
    url, name = resolve_peer_web_url(ws_peer)
    assert name == "台式机"
    assert url.startswith("http://192.168.1.9:55000/?")
    assert "token=tok-1" in url

    with pytest.raises(ValueError, match="token|令牌"):
        resolve_peer_web_url({**ws_peer, "token": ""})

    with patch("core.remote_window.lan_peers._http_json", return_value=(200, {"name": "旧节点"})):
        with pytest.raises(ValueError, match="x-xingyao-ws"):
            resolve_peer_web_url({
                "id": "old",
                "name": "旧节点",
                "url": "http://192.168.1.10:8765/a2a",
                "protocol": "a2a",
                "token": "tok-2",
            })


def test_peer_window_slash_command_dispatches_open_action():
    peers = [{"id": "nb-1", "name": "笔记本", "url": "http://192.168.1.20:8765/a2a", "enabled": True}]
    with patch("core.slash_commands.peer_commands.lan_peers.list_peers", return_value=peers):
        for text in ("/笔记本窗口", "/笔记本 打开窗口", "/笔记本页面"):
            res = try_dispatch_peer_command(text)
            assert res is not None
            assert res.handled is True
            assert res.kind == "action"
            assert res.action == {
                "action": "open_lan_peer_window",
                "peer_id": "nb-1",
                "peer_name": "笔记本",
            }


def test_browse_and_create_remote_entries(tmp_path):
    from gui_bridge import ApiBridge

    bridge = ApiBridge.__new__(ApiBridge)
    sub = tmp_path / "src"
    sub.mkdir()
    f1 = tmp_path / "readme.txt"
    f1.write_text("hello", encoding="utf-8")

    dirs_only = bridge.browse_remote_dirs(str(tmp_path))
    assert dirs_only["ok"] is True
    assert [d["name"] for d in dirs_only["dirs"]] == ["src"]
    assert "files" not in dirs_only

    with_files = bridge.browse_remote_dirs(str(tmp_path), include_files=True)
    assert with_files["ok"] is True
    assert [d["name"] for d in with_files["dirs"]] == ["src"]
    assert [f["name"] for f in with_files["files"]] == ["readme.txt"]
    assert with_files["files"][0]["size"] == 5

    mk_dir = bridge.create_remote_folder(str(tmp_path), "docs")
    assert mk_dir["ok"] is True
    assert (tmp_path / "docs").is_dir()

    dup_dir = bridge.create_remote_folder(str(tmp_path), "docs")
    assert dup_dir["ok"] is False

    mk_file = bridge.create_remote_file(str(tmp_path), "notes.md", "# B")
    assert mk_file["ok"] is True
    assert (tmp_path / "notes.md").read_text(encoding="utf-8") == "# B"

    # 不允许覆盖同名文件，也不允许路径穿越
    dup_file = bridge.create_remote_file(str(tmp_path), "notes.md", "overwrite")
    assert dup_file["ok"] is False
    assert (tmp_path / "notes.md").read_text(encoding="utf-8") == "# B"

    for bad in ("", "..", "../evil", "a/b", r"a\b"):
        assert bridge.create_remote_folder(str(tmp_path), bad)["ok"] is False
        assert bridge.create_remote_file(str(tmp_path), bad)["ok"] is False


def test_remote_host_api_loaded_event_injects_host_window_bridge_patch():
    from core.remote_window import _HOST_WINDOW_BRIDGE_PATCH_JS

    class _EventHook:
        def __init__(self):
            self.handlers = []

        def __iadd__(self, fn):
            self.handlers.append(fn)
            return self

        def fire(self):
            for fn in list(self.handlers):
                fn()

    evaluated = []

    class _FakeWindow:
        uid = "remote-win-1"

        def __init__(self):
            self.events = type(
                "_Events",
                (),
                {
                    "shown": _EventHook(),
                    "loaded": _EventHook(),
                    "restored": _EventHook(),
                },
            )()

        def evaluate_js(self, script: str):
            evaluated.append(script)

    host = RemoteWindowHostApi("peer-b", "星瑶Code · 笔记本（远程）")
    fake_win = _FakeWindow()
    with patch.object(host, "_attach_native_window_worker"):
        host.set_window(fake_win)

    assert len(fake_win.events.loaded.handlers) == 1
    fake_win.events.loaded.fire()

    assert evaluated == [_HOST_WINDOW_BRIDGE_PATCH_JS]
    for method in (
        "window_minimize",
        "window_toggle_maximize",
        "window_native_maximize",
        "window_close",
        "window_confirm_close",
        "window_is_maximized",
        "window_begin_drag",
        "window_begin_resize",
        "set_titlebar_theme",
        "chrome.webview",
        "postMessage",
    ):
        assert method in _HOST_WINDOW_BRIDGE_PATCH_JS


def test_lan_server_allows_clipboard_image_and_replays_tr_auth_changed():
    from core.lan_server import REPLAYABLE_EVENT_TYPES

    assert "save_clipboard_image" not in LanServer.FORBIDDEN_METHODS
    assert "tr_auth_changed" in REPLAYABLE_EVENT_TYPES


def test_open_remote_peer_window_spawns_ui_shell_without_webview_loop(monkeypatch):
    import types
    import core.remote_window as rw

    peer = {
        "id": "peer-remote",
        "name": "办公台式机",
        "url": "http://192.168.1.9:8765/a2a",
        "protocol": "a2a",
        "token": "tok-remote",
        "enabled": True,
    }
    monkeypatch.setattr(rw.lan_peers, "get_peer", lambda cid, include_secret=True: peer)
    monkeypatch.setattr(
        rw,
        "resolve_peer_web_url",
        lambda _p: ("http://192.168.1.9:55000/?token=tok-remote", "办公台式机"),
    )
    fake_webview = types.SimpleNamespace(guilib=None)
    monkeypatch.setitem(sys.modules, "webview", fake_webview)

    class _FakeProc:
        def __init__(self, pid: int):
            self.pid = pid
            self._alive = True

        def poll(self):
            return None if self._alive else 0

    spawned = []

    def _fake_spawn(url, title, bg_color):
        proc = _FakeProc(pid=43210 + len(spawned))
        spawned.append((url, title, bg_color, proc))
        return proc

    activated = []
    monkeypatch.setattr(rw, "_spawn_remote_shell_process", _fake_spawn)
    monkeypatch.setattr("core.ui_shell.activate_window_for_pid", lambda pid: (activated.append(pid), True)[1])

    with rw._WINDOWS_LOCK:
        rw._OPEN_WINDOWS.clear()

    res1 = rw.open_remote_peer_window("peer-remote")
    assert res1["ok"] is True and res1["reused"] is False
    assert len(spawned) == 1
    assert "办公台式机" in spawned[0][1]

    # 第二次点击复用已存活壳进程并置顶
    res2 = rw.open_remote_peer_window("peer-remote")
    assert res2["ok"] is True and res2["reused"] is True
    assert len(spawned) == 1
    assert activated == [43210]

    # 进程关闭后可重新拉起
    spawned[0][3]._alive = False
    res3 = rw.open_remote_peer_window("peer-remote")
    assert res3["ok"] is True and res3["reused"] is False
    assert len(spawned) == 2

    with rw._WINDOWS_LOCK:
        rw._OPEN_WINDOWS.clear()

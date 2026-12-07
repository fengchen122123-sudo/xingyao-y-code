from __future__ import annotations

import json
import os
import threading
import time

import pytest

from core.serve import cli_client, daemon
from gui_main import WindowHostApi


def test_daemon_info_write_discover_and_stale_cleanup(tmp_path, monkeypatch):
    monkeypatch.setenv("YCODE_DATA_DIR", str(tmp_path))
    # 写入一个不存在的 PID（999999）应被 discover_running_daemon 自动清理
    daemon.write_daemon_info(45001, "tok-stale", "boot-stale", pid=999999, mode="daemon")
    assert daemon.daemon_info_path().is_file()
    assert daemon.discover_running_daemon() is None
    assert not daemon.daemon_info_path().exists()


def test_run_daemon_client_attach_and_shutdown(tmp_path, monkeypatch):
    monkeypatch.setenv("YCODE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("YCODE_TOOL_PROFILE", "server")

    class _FakeBridge:
        def __init__(self, mcp_manager=None):
            self._window = None
            self._gw = None
            self._lan_server = None

        def attach_local_gateway(self, gw, *, ws_event_primary=True):
            self._gw = gw

        def start_automation_engine(self):
            return None

        def get_initial_state(self):
            return {"ok": True, "current_session": "s1", "active_model_name": "test-model"}

        def switch_session(self, name):
            return {"ok": True, "current_session": name}

        def send_user_message(self, text="", session_name="s1"):
            def _emit():
                time.sleep(0.05)
                self._gw.broadcast(
                    json.dumps({"type": "token_delta", "data": {"session": session_name, "text": f"echo:{text}"}}),
                    event_type="token_delta",
                )
                self._gw.broadcast(
                    json.dumps({"type": "turn_finish", "data": {"session": session_name}}),
                    event_type="turn_finish",
                )

            threading.Thread(target=_emit, daemon=True).start()
            return {"ok": True}

        def stop_generation(self):
            return {"ok": True}

        def shutdown(self):
            return None

    import gui_bridge

    monkeypatch.setattr(gui_bridge, "ApiBridge", _FakeBridge)

    stop_evt = threading.Event()
    errors = []

    def _run():
        try:
            daemon.run_daemon(
                port=0,
                with_lan=False,
                stop_event=stop_evt,
                manage_signals=False,
                mcp_manager=None,
            )
        except Exception as exc:
            errors.append(exc)

    thread = threading.Thread(target=_run, daemon=True)
    thread.start()
    try:
        info = None
        for _ in range(50):
            info = daemon.discover_running_daemon(timeout=1.0)
            if info is not None:
                break
            time.sleep(0.05)
        assert info is not None
        assert info["mode"] == "daemon"

        # 测试 DaemonWsClient 直接 RPC + 广播事件接收
        client = cli_client.DaemonWsClient(info["port"], info["token"])
        hello = client.connect(timeout=3.0)
        assert hello["trust"] == "local_trusted"
        init = client.call("get_initial_state")
        assert init["current_session"] == "s1"
        client.close()

        # 测试 run_attached_headless 流式输出与退出码
        rc = cli_client.run_attached_headless("hello", daemon_info=info)
        assert rc == 0
    finally:
        stop_evt.set()
        thread.join(timeout=5.0)

    assert not errors
    assert not daemon.daemon_info_path().exists()


def test_window_host_api_exposes_only_nine_window_methods():
    public_methods = {
        name for name in dir(WindowHostApi)
        if not name.startswith("_") and callable(getattr(WindowHostApi, name))
    }
    assert public_methods == {
        "set_window",
        "set_lifecycle",
        "window_minimize",
        "window_toggle_maximize",
        "window_native_maximize",
        "window_close",
        "window_confirm_close",
        "window_is_maximized",
        "window_begin_drag",
        "window_begin_resize",
        "set_titlebar_theme",
    }
    host = WindowHostApi()
    assert host.window_is_maximized() == {"ok": True, "maximized": False}

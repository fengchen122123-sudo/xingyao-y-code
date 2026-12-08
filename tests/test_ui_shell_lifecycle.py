from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request

import pytest

from core.gateway_server import LocalGateway
from core.ui_shell import BackendTrayHost, UiShellHostApi, UiShellManager


class _FakeProc:
    def __init__(self, pid: int):
        self.pid = pid
        self._alive = True
        self.terminated = 0

    def poll(self):
        return None if self._alive else 0

    def terminate(self):
        self.terminated += 1
        self._alive = False

    def wait(self, timeout=None):
        return 0

    def simulate_user_close(self):
        self._alive = False


class _FakeTray:
    def __init__(self):
        self.stopped = 0

    def run_detached(self, setup=None):
        if setup is not None:
            setup(self)

    @property
    def visible(self):
        return True

    @visible.setter
    def visible(self, value):
        pass

    def stop(self):
        self.stopped += 1


def test_gateway_api_ui_show_auth_and_trigger():
    shown = threading.Event()
    gw = LocalGateway(
        bridge=None,
        port=0,
        on_ui_show=lambda: shown.set(),
    )
    gw.start(strict_port=True)
    try:
        bad_req = urllib.request.Request(
            f"http://127.0.0.1:{gw.port}/api/ui/show",
            method="POST",
            headers={"Authorization": "Bearer wrong"},
        )
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(bad_req, timeout=3)
        assert exc.value.code == 401

        ok_req = urllib.request.Request(
            f"http://127.0.0.1:{gw.port}/api/ui/show",
            method="POST",
            headers={"Authorization": f"Bearer {gw.local_token}"},
        )
        with urllib.request.urlopen(ok_req, timeout=3) as resp:
            assert resp.status == 200
            assert json.loads(resp.read().decode("utf-8"))["ok"] is True
        assert shown.wait(timeout=2.0) is True
    finally:
        gw.stop()


def test_ui_shell_manager_spawn_activate_and_respawn_after_close():
    spawned = []
    activated = []

    def _spawn(cmd, env):
        proc = _FakeProc(pid=1000 + len(spawned))
        spawned.append((cmd, env, proc))
        return proc

    mgr = UiShellManager(
        url_provider=lambda fast: f"http://127.0.0.1:42002/?local_token=tok{'&fast_open=1' if fast else ''}",
        gateway_port_provider=lambda: 42002,
        gateway_token_provider=lambda: "secret-local-tok",
        bg_color_provider=lambda: "#1a1a18",
        spawn_fn=_spawn,
        activate_pid_fn=lambda pid: (activated.append(pid), True)[1],
    )

    assert mgr.is_running() is False
    assert mgr.show_or_spawn(fast_open=True) is True
    assert len(spawned) == 1
    cmd0, env0, proc0 = spawned[0]
    assert "--ycode-ui-shell" in cmd0
    assert "fast_open=1" in " ".join(cmd0)
    # 安全隔离：token 只走环境变量，不落命令行参数
    assert "secret-local-tok" not in " ".join(cmd0)
    assert env0["YCODE_UI_SHELL_TOKEN"] == "secret-local-tok"
    assert mgr.is_running() is True

    # 窗口还在时再点托盘/双击：只激活不重复拉起
    assert mgr.show_or_spawn(fast_open=True) is True
    assert len(spawned) == 1
    assert activated == [proc0.pid]

    # 用户点关闭销毁前端进程后，后端仍活着；再点托盘可秒速重建
    proc0.simulate_user_close()
    assert mgr.is_running() is False
    assert mgr.show_or_spawn(fast_open=True) is True
    assert len(spawned) == 2

    mgr.terminate_shell()
    assert spawned[1][2].terminated == 1


def test_ui_shell_host_api_close_destroys_only_shell_window():
    destroyed = []

    class _FakeWin:
        def destroy(self):
            destroyed.append(True)

    host = UiShellHostApi(window=_FakeWin())
    public_methods = {
        name for name in dir(UiShellHostApi)
        if not name.startswith("_") and callable(getattr(UiShellHostApi, name))
    }
    assert public_methods == {
        "attach_window",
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
    res = host.window_close()
    assert res == {"ok": True, "shell_destroyed": True}
    assert destroyed == [True]


def test_backend_tray_host_lifecycle():
    stop_evt = threading.Event()
    tray = _FakeTray()
    shown = []
    browser_opened = []
    shutdown_calls = []
    terminated = []

    class _StubUiMgr:
        def terminate_shell(self):
            terminated.append(True)

    host = BackendTrayHost(
        on_show=lambda: shown.append(True),
        on_open_browser=lambda: browser_opened.append(True),
        shutdown=lambda: shutdown_calls.append(True),
        stop_event=stop_evt,
        ui_manager=_StubUiMgr(),  # type: ignore[arg-type]
        tray_factory=lambda show, exit_app: tray,
    )
    assert host.start_tray() is True
    assert host.is_tray_ready() is True

    host.show_window()
    assert shown == [True]

    host.exit_application()
    host.exit_application()  # 幂等
    assert stop_evt.is_set() is True

    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline and not shutdown_calls:
        time.sleep(0.01)

    assert terminated == [True]
    assert shutdown_calls == [True]
    assert tray.stopped == 1


def test_delayed_exit_terminates_ui_shell_and_removes_daemon_info(monkeypatch):
    import os
    from gui_bridge import ApiBridge

    events = []
    bridge = ApiBridge.__new__(ApiBridge)
    bridge._window = None
    bridge._terminate_ui_shell = lambda: events.append("terminate_ui_shell")
    bridge.shutdown = lambda: events.append("shutdown")

    monkeypatch.setattr(
        "core.serve.daemon.remove_daemon_info",
        lambda expected_pid=None: events.append(("remove_daemon_info", expected_pid)),
    )
    monkeypatch.setattr("gui_main._remove_instance_info", lambda: events.append("remove_instance_info"))
    monkeypatch.setattr("gui_bridge.time.sleep", lambda _s: None)
    monkeypatch.setattr("gui_bridge.os._exit", lambda code: events.append(("os._exit", code)))

    bridge._delayed_exit()

    assert events[0] == "terminate_ui_shell"
    assert events[1] == "shutdown"
    assert ("remove_daemon_info", os.getpid()) in events
    assert "remove_instance_info" in events
    assert events[-1] == ("os._exit", 0)


def test_window_host_api_without_bridge_delegates_to_ui_shell(monkeypatch):
    from gui_main import WindowHostApi

    host = WindowHostApi()
    calls = []
    monkeypatch.setattr(host._shell, "attach_window", lambda w: calls.append(("attach_window", w)))
    monkeypatch.setattr(host._shell, "window_begin_drag", lambda: (calls.append("drag"), {"ok": True})[1])
    monkeypatch.setattr(host._shell, "window_begin_resize", lambda edge: (calls.append(("resize", edge)), {"ok": True})[1])
    monkeypatch.setattr(host._shell, "window_toggle_maximize", lambda: (calls.append("toggle_max"), {"ok": True, "maximized": True})[1])

    fake_win = object()
    host.set_window(fake_win)
    assert host.window_begin_drag() == {"ok": True}
    assert host.window_begin_resize("bottom_right") == {"ok": True}
    assert host.window_toggle_maximize() == {"ok": True, "maximized": True}
    assert calls == [
        ("attach_window", fake_win),
        "drag",
        ("resize", "bottom_right"),
        "toggle_max",
    ]

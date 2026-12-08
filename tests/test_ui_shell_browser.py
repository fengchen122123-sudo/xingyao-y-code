from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request

import pytest
from websockets.exceptions import ConnectionClosedError
from websockets.sync.client import connect

import gui_browser_mixin
from core.computer.models import ComputerControlError
from core.gateway_server import LocalGateway
from core.permission_broker import PermissionBroker
from core.ui_shell_browser import UiShellBrowserAgent
from gui_browser_mixin import BrowserBridgeMixin


class _SeparatedBridge(BrowserBridgeMixin):
    def __init__(self, session_name: str = "sess-1"):
        self._window = None
        self._local_gateway = None
        self._current_session = session_name
        self.events = []

    def emit_event(self, event_type, data):
        self.events.append((event_type, data))


class _FakeShellController:
    def __init__(self, on_state, get_form):
        self.on_state = on_state
        self.get_form = get_form
        self.calls = []
        self.cookies = []
        self.require_recreate = False
        self.current_url = "https://example.com"
        self.endpoint = "http://127.0.0.1:9555"

    def open(self, rect, url="", zoom=1.0, surface_generation=None):
        self.calls.append(("open", rect, url, zoom, surface_generation))
        self.current_url = url or self.current_url
        return {
            "ok": True,
            "ack": True,
            "surface_generation": surface_generation or 1,
            "phase": "ready",
            "state": {"url": self.current_url, "ready": True, "visible": True, "phase": "ready"},
        }

    def set_bounds(self, rect, zoom=1.0, surface_generation=None):
        self.calls.append(("set_bounds", rect, zoom, surface_generation))
        return {"ok": True, "ack": True, "surface_generation": surface_generation or 1}

    def navigate(self, url):
        self.calls.append(("navigate", url))
        self.current_url = url
        return {"ok": True, "state": {"url": url}}

    def back(self):
        self.calls.append(("back",))
        return {"ok": True}

    def forward(self):
        self.calls.append(("forward",))
        return {"ok": True}

    def reload(self):
        self.calls.append(("reload",))
        return {"ok": True}

    def stop(self):
        self.calls.append(("stop",))
        return {"ok": True}

    def hide(self, surface_generation=None):
        self.calls.append(("hide", surface_generation))
        return {"ok": True, "ack": True, "phase": "hidden"}

    def get_state(self):
        self.calls.append(("get_state",))
        return {"ok": True, "state": {"url": self.current_url, "ready": True, "visible": True}}

    def set_session_cookies(self, cookies, domain="tokenrhythm.studio"):
        self.cookies.append((list(cookies), domain))
        self.calls.append(("set_session_cookies", domain, len(cookies)))

    def prepare_automation(self, *, confirm_recreate=None):
        self.calls.append(("prepare_automation", confirm_recreate is not None))
        if self.require_recreate and not (callable(confirm_recreate) and confirm_recreate(self.current_url)):
            return {
                "ok": False,
                "error": "recreate_confirmation_required",
                "current_url": self.current_url,
                "msg": "需要用户确认刷新接管",
            }
        return {"ok": True, "endpoint": self.endpoint, "recreated": bool(confirm_recreate)}

    def shutdown(self):
        self.calls.append(("shutdown",))
        return {"ok": True}


def _wait_until(pred, timeout: float = 5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(0.02)
    return bool(pred())


def _connect_ws_client(port: int, payload: dict):
    try:
        ws = connect(f"ws://127.0.0.1:{port}/ws", proxy=None, open_timeout=3.0)
    except TypeError:
        ws = connect(f"ws://127.0.0.1:{port}/ws", open_timeout=3.0)
    ws.send(json.dumps(payload))
    return ws


def test_gateway_capabilities_and_cookie_auth_rejection(monkeypatch):
    monkeypatch.setattr(gui_browser_mixin.sys, "platform", "win32")
    monkeypatch.setattr("core.gateway_server.sys.platform", "win32")

    bridge = _SeparatedBridge()
    gw = LocalGateway(bridge=bridge, port=0, mode="desktop_host")
    gw.start()
    try:
        with _connect_ws_client(gw.port, {"token": gw.local_token, "client_kind": "desktop_shell"}) as ws:
            hello = json.loads(ws.recv(timeout=2.0))
            assert hello["type"] == "hello"
            assert hello["data"]["capabilities"]["embedded_browser"] is True

        with _connect_ws_client(gw.port, {"token": gw.local_token, "client_kind": "local_browser"}) as ws:
            hello = json.loads(ws.recv(timeout=2.0))
            assert hello["data"]["capabilities"]["embedded_browser"] is False

        # Cookie 鉴权（无 local_token）不得接入 ui_shell_browser 控制通道
        class _NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                return None

        code = gw.create_browser_login_code()
        opener = urllib.request.build_opener(_NoRedirect)
        with pytest.raises(urllib.error.HTTPError) as http_exc:
            opener.open(f"http://127.0.0.1:{gw.port}/auth/exchange?code={code}", timeout=3.0)
        assert http_exc.value.code == 302
        set_cookie = http_exc.value.headers.get("Set-Cookie", "")
        cookie_hdr = set_cookie.split(";", 1)[0] if "yc_local_session=" in set_cookie else ""
        assert cookie_hdr
        with connect(
            f"ws://127.0.0.1:{gw.port}/ws",
            additional_headers={"Cookie": cookie_hdr},
            proxy=None,
            open_timeout=3.0,
        ) as ws:
            ws.send(json.dumps({"client_kind": "ui_shell_browser"}))
            with pytest.raises(ConnectionClosedError) as exc:
                ws.recv(timeout=2.0)
            assert exc.value.rcvd is not None and exc.value.rcvd.code == 4403
        assert gw.has_shell_browser() is False
    finally:
        gw.stop()


def test_daemon_mode_capabilities_reflect_connected_shell(monkeypatch):
    monkeypatch.setattr(gui_browser_mixin.sys, "platform", "win32")
    monkeypatch.setattr("core.gateway_server.sys.platform", "win32")

    bridge = _SeparatedBridge()
    gw = LocalGateway(bridge=bridge, port=0, mode="daemon")
    gw.start()
    agent = None
    try:
        with _connect_ws_client(gw.port, {"token": gw.local_token, "client_kind": "desktop_shell"}) as ws:
            hello = json.loads(ws.recv(timeout=2.0))
            assert hello["data"]["capabilities"]["embedded_browser"] is False

        agent = UiShellBrowserAgent(
            port=gw.port,
            token=gw.local_token,
            get_form=lambda: object(),
            controller_factory=lambda on_state, get_form: _FakeShellController(on_state, get_form),
        )
        agent.start()
        assert _wait_until(gw.has_shell_browser)

        with _connect_ws_client(gw.port, {"token": gw.local_token, "client_kind": "desktop_shell"}) as ws:
            hello = json.loads(ws.recv(timeout=2.0))
            assert hello["data"]["capabilities"]["embedded_browser"] is True
    finally:
        if agent is not None:
            agent.stop()
        gw.stop()


def test_end_to_end_surface_cookies_and_state_feedback(monkeypatch):
    monkeypatch.setattr(gui_browser_mixin.sys, "platform", "win32")
    monkeypatch.setattr("core.gateway_server.sys.platform", "win32")
    monkeypatch.setattr(
        "core.tokenrhythm_auth.export_session_cookies",
        lambda: [{"name": "tr_sid", "value": "secret-val", "domain": "tokenrhythm.studio", "path": "/", "http_only": True, "secure": True}],
    )

    bridge = _SeparatedBridge("sess-A")
    gw = LocalGateway(bridge=bridge, port=0, mode="desktop_host")
    gw.start()
    bridge._local_gateway = gw

    controllers: list[_FakeShellController] = []

    def _factory(on_state, get_form):
        ctrl = _FakeShellController(on_state, get_form)
        controllers.append(ctrl)
        return ctrl

    agent = UiShellBrowserAgent(
        port=gw.port,
        token=gw.local_token,
        get_form=lambda: object(),
        controller_factory=_factory,
    )
    try:
        agent.start()
        assert _wait_until(gw.has_shell_browser)

        rect = {"x": 10, "y": 20, "width": 500, "height": 700}
        res_open = bridge.browser_pane_open(
            rect, "https://tokenrhythm.studio/account/account", 1.25, "sess-A", surface_generation=3
        )
        assert res_open["ok"] is True
        ctrl = controllers[0]
        assert ctrl.cookies == [
            (
                [{"name": "tr_sid", "value": "secret-val", "domain": "tokenrhythm.studio", "path": "/", "http_only": True, "secure": True}],
                "tokenrhythm.studio",
            )
        ]

        assert bridge.browser_pane_set_bounds(rect, 1.0, "sess-A", surface_generation=4)["ok"] is True
        assert bridge.browser_pane_navigate("https://tokenrhythm.studio/account/recharge", "sess-A")["ok"] is True
        assert len(ctrl.cookies) == 2  # navigate 到 tokenrhythm 再次灌入 cookie
        assert bridge.browser_pane_back("sess-A")["ok"] is True
        assert bridge.browser_pane_forward("sess-A")["ok"] is True
        assert bridge.browser_pane_reload("sess-A")["ok"] is True
        assert bridge.browser_pane_stop("sess-A")["ok"] is True
        state_res = bridge.browser_pane_get_state("sess-A")
        assert state_res["ok"] is True
        assert state_res["state"]["session_name"] == "sess-A"
        assert bridge.browser_pane_hide("sess-A", surface_generation=5)["ok"] is True

        # 验证 UI 壳主动回推状态事件到达后端 emit_event
        ctrl.on_state({"url": "https://tokenrhythm.studio/account/usage", "title": "用量明细", "loading": False})
        assert _wait_until(lambda: any(ev[0] == "embedded_browser" and ev[1].get("title") == "用量明细" for ev in bridge.events))
        matched = [ev for ev in bridge.events if ev[0] == "embedded_browser" and ev[1].get("title") == "用量明细"][0]
        assert matched[1]["session_name"] == "sess-A"
    finally:
        agent.stop()
        gw.stop()


def test_prepare_automation_two_phase_confirm_and_wake_reconnect(monkeypatch):
    monkeypatch.setattr(gui_browser_mixin.sys, "platform", "win32")
    monkeypatch.setattr("core.gateway_server.sys.platform", "win32")
    monkeypatch.setattr("core.workspace_context.get_workdir", lambda: "D:\\proj")
    monkeypatch.setattr("core.computer.settings.get_project_browser_viewport", lambda _wd: (1280, 800))

    bridge = _SeparatedBridge("sess-A")
    woke = threading.Event()
    controllers: list[_FakeShellController] = []
    agents: list[UiShellBrowserAgent] = []

    def _factory(on_state, get_form):
        ctrl = _FakeShellController(on_state, get_form)
        ctrl.require_recreate = True
        ctrl.current_url = "https://tokenrhythm.studio/login"
        controllers.append(ctrl)
        return ctrl

    def _on_wake():
        woke.set()
        a = UiShellBrowserAgent(
            port=gw.port,
            token=gw.local_token,
            get_form=lambda: object(),
            controller_factory=_factory,
        )
        agents.append(a)
        a.start()

    gw = LocalGateway(bridge=bridge, port=0, mode="desktop_host", on_ui_show=_on_wake)
    gw.start()
    bridge._local_gateway = gw

    prompts = []
    deny_broker = PermissionBroker(
        activate_prompt=lambda req: (prompts.append(req), deny_broker.resolve_by_key(req.request_id, "deny")),
        dismiss_prompt=lambda: None,
    )
    monkeypatch.setattr("core.permission_broker.permission_broker", deny_broker)

    try:
        # 场景 1：UI 壳未连接 -> 自动触发 wake_shell，随后拦截 recreate_confirmation_required 并尊重用户拒绝
        with pytest.raises(ComputerControlError) as exc:
            bridge.embedded_browser_automation_endpoint("sess-A")
        assert exc.value.code == "computer_embedded_recreate_required"
        assert woke.is_set() is True
        assert len(prompts) == 1
        assert prompts[0].function_name == "embedded_browser_recreate"
        assert prompts[0].arguments["url"] == "https://tokenrhythm.studio/login"
        assert ("prepare_automation", True) not in controllers[0].calls

        # 场景 2：用户批准后允许重建并返回 CDP endpoint
        allow_broker = PermissionBroker(
            activate_prompt=lambda req: allow_broker.resolve_by_key(req.request_id, "allow_once"),
            dismiss_prompt=lambda: None,
        )
        monkeypatch.setattr("core.permission_broker.permission_broker", allow_broker)
        endpoint = bridge.embedded_browser_automation_endpoint("sess-A")
        assert endpoint == "http://127.0.0.1:9555"
        assert ("prepare_automation", True) in controllers[0].calls
        assert bridge._browser_pane_content_session() == "sess-A"

        # 场景 3：断开 UI 壳连接清空 content owner，重连新壳仍复用同一个 proxy 对象
        proxy_before = bridge._embedded_browser
        agents[0].stop()
        assert _wait_until(lambda: not gw.has_shell_browser() and bridge._browser_pane_content_session() == "")

        a2 = UiShellBrowserAgent(
            port=gw.port,
            token=gw.local_token,
            get_form=lambda: object(),
            controller_factory=_factory,
        )
        agents.append(a2)
        a2.start()
        assert _wait_until(gw.has_shell_browser)
        assert bridge._browser_controller() is proxy_before
        assert bridge.browser_pane_get_state("sess-A")["ok"] is True
    finally:
        for a in agents:
            a.stop()
        gw.stop()

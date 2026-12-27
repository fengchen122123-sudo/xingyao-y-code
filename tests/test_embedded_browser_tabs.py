"""多标签内置浏览器协调器（EmbeddedBrowserTabs）与桥接层测试。"""

from types import SimpleNamespace

import pytest

from core import embedded_browser as eb
from gui_browser_mixin import BrowserBridgeMixin

VALID_RECT = {"x": 0, "y": 0, "width": 400, "height": 600}


class FakeTabController:
    instances: list = []

    def __init__(self, on_state, get_form):
        self.on_state = on_state
        self.get_form = get_form
        self.calls: list = []
        self.cookies: list = []
        self._webview = None
        self._cdp_port = None
        self._url = ""
        self._visible = False
        self.shutdown_calls = 0
        FakeTabController.instances.append(self)

    def _state(self):
        return {
            "url": self._url,
            "title": f"T:{self._url}",
            "loading": False,
            "can_go_back": False,
            "can_go_forward": False,
            "ready": self._webview is not None,
            "visible": self._visible,
            "phase": "ready" if self._visible else "hidden",
            "surface_generation": 0,
        }

    def open(self, rect, url="", zoom=1.0, surface_generation=None):
        self.calls.append(("open", rect, url, zoom, surface_generation))
        if self._webview is None:
            self._webview = object()
        self._visible = True
        if url:
            self._url = url
        self.on_state(self._state())
        return {
            "ok": True,
            "ack": True,
            "surface_generation": surface_generation or 1,
            "phase": "ready",
            "state": self._state(),
        }

    def set_bounds(self, rect, zoom=1.0, surface_generation=None):
        self.calls.append(("set_bounds", rect, zoom, surface_generation))
        return {
            "ok": True,
            "ack": True,
            "surface_generation": surface_generation or 1,
            "phase": "ready",
            "state": self._state(),
        }

    def hide(self, surface_generation=None):
        self.calls.append(("hide", surface_generation))
        self._visible = False
        return {"ok": True, "ack": True, "phase": "hidden", "state": self._state()}

    def set_surface_hidden(self):
        self.calls.append(("set_surface_hidden",))
        self._visible = False
        return {"ok": True}

    def navigate(self, url):
        self.calls.append(("navigate", url))
        self._url = url
        return {"ok": True, "state": self._state()}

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

    def get_state(self):
        return {"ok": True, "state": self._state()}

    def set_session_cookies(self, cookies, domain="tokenrhythm.studio"):
        self.cookies.append((list(cookies), domain))

    def shutdown(self):
        self.shutdown_calls += 1
        self._webview = None
        return {"ok": True}

    def prepare_automation(self, *, confirm_recreate=None):
        self.calls.append(("prepare_automation", confirm_recreate is not None))
        self._webview = object()
        self._cdp_port = 9555
        return {"ok": True, "endpoint": "http://127.0.0.1:9555", "recreated": False}


@pytest.fixture(autouse=True)
def _reset_instances():
    FakeTabController.instances = []
    yield
    FakeTabController.instances = []


def _tabs():
    states: list = []
    tabs = eb.EmbeddedBrowserTabs(
        on_state=lambda st: states.append(st),
        get_form=lambda: None,
        controller_factory=lambda cb, gf: FakeTabController(cb, gf),
    )
    return tabs, states


def test_open_with_tab_id_spawns_controller_per_tab_and_hides_previous():
    tabs, states = _tabs()
    first = tabs.open(VALID_RECT, "https://a.example", tab_id="t1")
    assert first["ok"] is True
    c1 = FakeTabController.instances[-1]

    second = tabs.open(VALID_RECT, "https://b.example", tab_id="t2")
    assert second["ok"] is True
    c2 = FakeTabController.instances[-1]
    assert c2 is not c1
    # 切换标签时上一标签的控件被收起（不推进表面代次）
    assert ("set_surface_hidden",) in c1.calls

    snap = tabs.get_state()["state"]
    assert snap["tab_id"] == "t2"
    assert snap["url"] == "https://b.example"
    assert [t["tab_id"] for t in snap["tabs"]] == ["t1", "t2"]
    assert snap["tabs"][0]["url"] == "https://a.example"
    assert snap["tabs"][1]["active"] is True
    assert snap["tabs"][0]["active"] is False
    assert states, "子控制器状态变化应聚合推送"


def test_open_switches_back_to_existing_tab_without_spawning_new_controller():
    tabs, _ = _tabs()
    tabs.open(VALID_RECT, "https://a.example", tab_id="t1")
    tabs.open(VALID_RECT, "https://b.example", tab_id="t2")
    tabs.open(VALID_RECT, "", tab_id="t1")

    assert len(FakeTabController.instances) == 2
    snap = tabs.get_state()["state"]
    assert snap["tab_id"] == "t1"
    assert snap["url"] == "https://a.example"
    assert snap["tabs"][1]["active"] is False


def test_set_bounds_and_navigation_delegate_to_active_tab():
    tabs, _ = _tabs()
    tabs.open(VALID_RECT, "https://a.example", tab_id="t1")
    tabs.open(VALID_RECT, "https://b.example", tab_id="t2")
    c2 = FakeTabController.instances[1]

    tabs.set_bounds(VALID_RECT, 1.25, surface_generation=4)
    assert ("set_bounds", VALID_RECT, 1.25, 4) in c2.calls

    tabs.navigate("https://c.example")
    assert ("navigate", "https://c.example") in c2.calls
    assert tabs.get_state()["state"]["url"] == "https://c.example"

    tabs.back()
    tabs.forward()
    tabs.reload()
    tabs.stop()
    for name in ("back", "forward", "reload", "stop"):
        assert (name,) in c2.calls


def test_tab_close_shuts_down_controller_and_falls_back_active():
    tabs, _ = _tabs()
    tabs.open(VALID_RECT, "https://a.example", tab_id="t1")
    tabs.open(VALID_RECT, "https://b.example", tab_id="t2")
    c1, c2 = FakeTabController.instances

    res = tabs.tab_close("t2")
    assert res["ok"] is True
    assert c2.shutdown_calls == 1
    assert c1.shutdown_calls == 0

    snap = tabs.get_state()["state"]
    assert [t["tab_id"] for t in snap["tabs"]] == ["t1"]
    assert snap["tab_id"] == "t1"
    assert snap["url"] == "https://a.example"


def test_shared_creation_kwargs_follow_first_control_and_apply_to_new_tabs():
    tabs, _ = _tabs()
    tabs.open(VALID_RECT, "https://a.example", tab_id="t1")
    c1 = FakeTabController.instances[0]
    assert c1._forced_create_kwargs == {
        "additional_browser_args": "",
        "cdp_port": None,
    }
    tabs.open(VALID_RECT, "https://b.example", tab_id="t2")
    c2 = FakeTabController.instances[1]
    assert c2._forced_create_kwargs == c1._forced_create_kwargs


def test_prepare_automation_reuses_endpoint_and_shares_port_with_new_tabs():
    tabs, _ = _tabs()
    tabs.set_session_cookies(
        [{"name": "sid", "value": "secret"}], domain="tokenrhythm.studio"
    )
    res = tabs.prepare_automation()
    assert res["ok"] is True
    assert res["endpoint"] == "http://127.0.0.1:9555"
    c1 = FakeTabController.instances[-1]
    assert c1.cookies == [([{"name": "sid", "value": "secret"}], "tokenrhythm.studio")]

    tabs.open(VALID_RECT, "https://a.example", tab_id="t-new")
    c_new = FakeTabController.instances[-1]
    assert c_new._forced_create_kwargs == {
        "additional_browser_args": "--remote-debugging-port=9555",
        "cdp_port": 9555,
    }


def test_coordinator_snapshot_defaults_without_tabs():
    tabs, _ = _tabs()
    snap = tabs.get_state()
    assert snap["ok"] is True
    state = snap["state"]
    assert state["phase"] == "idle"
    assert state["tabs"] == []
    assert state["tab_id"] == ""
    assert tabs.set_bounds(VALID_RECT) == {"ok": False, "error": "not_open"}
    assert tabs.hide() == {"ok": True}


class _TabsBridge(BrowserBridgeMixin):
    def __init__(self, controller):
        self._window = SimpleNamespace(uid="master")
        self._current_session = "A"
        self._embedded_browser = controller
        self.events = []

    def emit_event(self, event_type, data):
        self.events.append((event_type, data))


class _TabsAwareController:
    def __init__(self):
        self.calls = []

    def open(self, rect, url="", zoom=1.0, surface_generation=None, tab_id=""):
        self.calls.append(("open", rect, url, zoom, surface_generation, tab_id))
        return {"ok": True, "state": {"url": url}}

    def tab_close(self, tab_id=""):
        self.calls.append(("tab_close", tab_id))
        return {"ok": True}

    def tab_activate(self, tab_id=""):
        self.calls.append(("tab_activate", tab_id))
        return {"ok": True}


def test_mixin_forwards_tab_id_and_tab_commands_to_controller(monkeypatch):
    import gui_browser_mixin

    monkeypatch.setattr(gui_browser_mixin.sys, "platform", "win32")
    ctrl = _TabsAwareController()
    bridge = _TabsBridge(ctrl)

    res = bridge.browser_pane_open(VALID_RECT, "https://example.com", 1.0, "A", 3, "tab-1")
    assert res["ok"] is True
    assert ctrl.calls[0][-1] == "tab-1"
    assert ctrl.calls[0][4] == 3
    # 多标签打开成功即把内容归属记到本会话
    assert bridge._browser_pane_content_session() == "A"

    assert bridge.browser_pane_tab_close("tab-1")["ok"] is True
    assert bridge.browser_pane_tab_activate("tab-2")["ok"] is True
    assert ctrl.calls[-2] == ("tab_close", "tab-1")
    assert ctrl.calls[-1] == ("tab_activate", "tab-2")


def test_mixin_legacy_controller_without_tab_params_still_works(monkeypatch):
    import gui_browser_mixin

    monkeypatch.setattr(gui_browser_mixin.sys, "platform", "win32")

    class LegacyController:
        def __init__(self):
            self.calls = []

        def open(self, rect, url="", zoom=1.0):
            self.calls.append(("open", rect, url, zoom))
            return {"ok": True}

    ctrl = LegacyController()
    bridge = _TabsBridge(ctrl)
    res = bridge.browser_pane_open(VALID_RECT, "https://example.com", 1.0, "A", None, "tab-1")
    assert res["ok"] is True
    assert ctrl.calls == [("open", VALID_RECT, "https://example.com", 1.0)]
    # 控制器没有 tab_close/tab_activate 时返回幂等成功
    assert bridge.browser_pane_tab_close("tab-1") == {"ok": True}
    assert bridge.browser_pane_tab_activate("tab-1") == {"ok": True}


def test_prepare_automation_with_tab_id_isolates_background_session_tab_from_foreground():
    hidden_calls = []

    class HiddenAwareTabController(FakeTabController):
        def __init__(self, on_state, get_form):
            super().__init__(on_state, get_form)
            self._cdp_probe = lambda port, _timeout: (True, "ready")

        def open(self, rect, url="", zoom=1.0, surface_generation=None):
            res = super().open(rect, url, zoom, surface_generation=surface_generation)
            if self._cdp_port is None:
                self._cdp_port = 9555
            return res

        def ensure_hidden_control(self, *, wait_ready=True):
            hidden_calls.append((getattr(self, "_tab_id", ""), self._visible, wait_ready))
            self._webview = object()
            self._visible = False
            return {"ok": True, "ready": True}

    states = []
    tabs = eb.EmbeddedBrowserTabs(
        on_state=lambda st: states.append(st),
        get_form=lambda: None,
        controller_factory=lambda cb, gf: HiddenAwareTabController(cb, gf),
    )

    # 前台会话 B 已打开并可见
    tabs.open(VALID_RECT, "https://b.example", tab_id="bt-B")
    ctrl_b = FakeTabController.instances[-1]
    assert ctrl_b._visible is True

    # 后台会话 A 启动自动化，指定专属 tab_id="auto-A"
    res = tabs.prepare_automation(tab_id="auto-A")
    assert res == {
        "ok": True,
        "endpoint": "http://127.0.0.1:9555",
        "recreated": False,
        "tab_id": "auto-A",
    }
    ctrl_a = FakeTabController.instances[-1]
    assert ctrl_a is not ctrl_b
    assert ctrl_a._tab_id == "auto-A"
    assert ctrl_a._visible is False
    # 前台会话 B 仍保持活动与可见，完全不受打扰
    assert tabs._active_id == "bt-B"
    assert ctrl_b._visible is True
    assert hidden_calls == [("auto-A", False, True)]


def test_background_tab_state_event_routes_to_owning_session_not_foreground(monkeypatch):
    import sys
    import gui_browser_mixin

    monkeypatch.setattr(gui_browser_mixin.sys, "platform", "win32")

    class Bridge(BrowserBridgeMixin):
        def __init__(self):
            self._window = SimpleNamespace(uid="master")
            self._current_session = "B"
            self.events = []

        def emit_event(self, event_type, data):
            self.events.append((event_type, data))

    fake_mod = SimpleNamespace(
        EmbeddedBrowserTabs=eb.EmbeddedBrowserTabs,
        EmbeddedBrowserController=FakeTabController,
    )
    monkeypatch.setitem(sys.modules, "core.embedded_browser", fake_mod)

    bridge = Bridge()
    # 先在会话 A 打开 tab-A
    bridge._current_session = "A"
    assert bridge.browser_pane_open(VALID_RECT, "https://a.example/start", 1.0, "A", 1, "tab-A")["ok"]
    ctrl_a = FakeTabController.instances[-1]

    # 切到会话 B 并打开 tab-B
    bridge._current_session = "B"
    assert bridge.browser_pane_open(VALID_RECT, "https://b.example/login", 1.0, "B", 2, "tab-B")["ok"]
    bridge.events.clear()

    # 后台会话 A 的 tab-A 在隐藏态下被自动化导航到新地址
    ctrl_a._url = "https://xh.token6688.com/zh-CN/api-docs"
    ctrl_a.on_state(ctrl_a._state())

    assert len(bridge.events) == 1
    ev_type, ev_data = bridge.events[0]
    assert ev_type == "embedded_browser"
    assert ev_data["session_name"] == "A"
    assert ev_data["tab_id"] == "tab-A"
    assert ev_data["url"] == "https://xh.token6688.com/zh-CN/api-docs"
    assert [t["tab_id"] for t in ev_data["tabs"]] == ["tab-A"]

    # B 会话查询 get_state 只看到自己的标签，不包含 A 的标签
    state_b = bridge.browser_pane_get_state("B")["state"]
    assert state_b["session_name"] == "B"
    assert state_b["tab_id"] == "tab-B"
    assert [t["tab_id"] for t in state_b["tabs"]] == ["tab-B"]


def test_hide_hides_any_stray_visible_non_active_tab():
    tabs, _ = _tabs()
    tabs.open(VALID_RECT, "https://a.example", tab_id="t1")
    c1 = FakeTabController.instances[-1]
    tabs.open(VALID_RECT, "https://b.example", tab_id="t2")
    c2 = FakeTabController.instances[-1]
    # 模拟异常状态下非活动标签仍残留可见
    c1._visible = True

    res = tabs.hide()
    assert res["ok"] is True
    assert c2._visible is False
    assert c1._visible is False


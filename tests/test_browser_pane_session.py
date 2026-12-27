import json
from types import SimpleNamespace

import gui_browser_mixin
import gui_bridge

from gui_browser_mixin import BrowserBridgeMixin


VALID_RECT = {"x": 0, "y": 0, "width": 400, "height": 600}


class Dummy(BrowserBridgeMixin):
    def __init__(self, current_session="A"):
        self._window = SimpleNamespace(uid="master")
        self._current_session = current_session
        self.events = []

    def emit_event(self, event_type, data):
        self.events.append((event_type, data))


class StubController:
    def __init__(self):
        self.calls = []

    def open(self, rect, url="", zoom=1.0):
        self.calls.append(("open", rect, url, zoom))
        return {"ok": True}

    def navigate(self, url):
        self.calls.append(("navigate", url))
        return {"ok": True}

    def hide(self):
        self.calls.append(("hide",))
        return {"ok": True}

    def set_bounds(self, rect, zoom=1.0):
        self.calls.append(("set_bounds", rect, zoom))
        return {"ok": True}


def _dummy(monkeypatch, current="A"):
    monkeypatch.setattr(gui_browser_mixin.sys, "platform", "win32")
    d = Dummy(current)
    d._embedded_browser = StubController()
    return d


def test_background_open_is_deferred_and_does_not_touch_controller(monkeypatch):
    d = _dummy(monkeypatch, "A")

    result = d.browser_pane_open(VALID_RECT, "https://example.com", 1.0, "B")

    assert result == {"ok": True, "deferred": True, "session_name": "B"}
    assert d._embedded_browser.calls == []
    assert d.events == [
        (
            "embedded_browser_assigned",
            {"session_name": "B", "url": "https://example.com"},
        )
    ]
    assert d._browser_pane_owner() == ""


def test_foreground_open_executes_and_claims_ownership(monkeypatch):
    d = _dummy(monkeypatch, "A")

    result = d.browser_pane_open(VALID_RECT, "https://example.com", 1.0, "A")

    assert result == {"ok": True}
    assert d._embedded_browser.calls == [
        ("open", VALID_RECT, "https://example.com", 1.0)
    ]
    assert d._browser_pane_owner() == "A"


def test_activate_session_replays_pending_url(monkeypatch):
    d = _dummy(monkeypatch, "A")
    d.browser_pane_open(VALID_RECT, "https://example.com", 1.0, "B")
    d.events.clear()

    result = d.browser_pane_set_active_session("B")

    assert result == {"ok": True, "session_name": "B", "activated": True}
    assert d.events == [
        (
            "embedded_browser_activation",
            {"session_name": "B", "url": "https://example.com"},
        )
    ]
    assert d._browser_pane_owner() == "B"
    assert d.browser_pane_set_active_session("B")["activated"] is False


def test_background_ops_report_not_visible(monkeypatch):
    d = _dummy(monkeypatch, "A")

    assert d.browser_pane_hide("B") == {"ok": False, "error": "not_visible"}
    assert d.browser_pane_reload("B") == {"ok": False, "error": "not_visible"}
    assert d._embedded_browser.calls == []


def test_background_navigate_only_updates_intent(monkeypatch):
    d = _dummy(monkeypatch, "A")

    result = d.browser_pane_navigate("https://example.com/next", "B")

    assert result == {"ok": True, "deferred": True, "session_name": "B"}
    assert d._embedded_browser.calls == []
    assert d._browser_pane_pending()["B"] == {"url": "https://example.com/next"}


def test_assign_records_intent_without_controller(monkeypatch):
    d = _dummy(monkeypatch, "A")

    result = d.browser_pane_assign("https://example.com", "A")

    assert result == {"ok": True, "deferred": True, "session_name": "A"}
    assert d._embedded_browser.calls == []
    assert d.events[0][0] == "embedded_browser_assigned"


def test_state_event_carries_owner_session(monkeypatch):
    monkeypatch.setattr(gui_browser_mixin.sys, "platform", "win32")
    d = Dummy("A")
    captured = {}

    class FakeController:
        def __init__(self, on_state=None, get_form=None):
            captured["on_state"] = on_state

        def shutdown(self):
            return {"ok": True}

    monkeypatch.setitem(
        __import__("sys").modules,
        "core.embedded_browser",
        SimpleNamespace(EmbeddedBrowserController=FakeController),
    )

    ctrl = d._browser_controller()
    assert ctrl is not None
    d._browser_pane_owner_session = "A"
    captured["on_state"]({"url": "https://example.com", "title": "t"})

    assert d.events[-1] == (
        "embedded_browser",
        {"url": "https://example.com", "title": "t", "session_name": "A"},
    )


def test_gui_context_forwards_browser_bridge_methods():

    class FakeBridge:
        def browser_pane_open(self, rect, url="", zoom=1.0, session_name=""):
            return {"ok": True, "args": (rect, url, zoom, session_name)}

        def browser_pane_assign(self, url="", session_name=""):
            return {"ok": True, "args": (url, session_name)}

    ctx = gui_bridge._GuiContext(FakeBridge())

    assert ctx.browser_pane_open(VALID_RECT, "u", 1.0, "B")["args"][3] == "B"
    assert ctx.browser_pane_assign("u", "B")["args"] == ("u", "B")
    try:
        ctx._window
    except AttributeError:
        pass
    else:  # pragma: no cover - 防御断言
        raise AssertionError("_GuiContext 不应暴露非白名单属性")


def test_tool_open_without_rect_uses_assign(monkeypatch):
    from core import app_context
    from core import tools_admin_interaction as tools

    calls = []

    class FakeCtx:
        current_session = "B"

        def browser_pane_assign(self, url, session_name=""):
            calls.append((url, session_name))
            return {"ok": True, "deferred": True, "session_name": session_name}

    monkeypatch.setattr(app_context, "get", lambda: FakeCtx())
    monkeypatch.setattr(app_context, "get_thread_session", lambda: "B")

    result = json.loads(tools.browser_pane("open", url="https://example.com"))

    assert result["ok"] is True
    assert result["deferred"] is True
    assert calls == [("https://example.com", "B")]


def test_tool_open_with_rect_passes_session(monkeypatch):
    from core import app_context
    from core import tools_admin_interaction as tools

    calls = []

    class FakeCtx:
        current_session = "B"

        def browser_pane_open(self, rect, url="", zoom=1.0, session_name=""):
            calls.append((rect, url, zoom, session_name))
            return {"ok": True}

    monkeypatch.setattr(app_context, "get", lambda: FakeCtx())
    monkeypatch.setattr(app_context, "get_thread_session", lambda: "B")

    result = json.loads(
        tools.browser_pane("open", url="https://example.com", rect=VALID_RECT)
    )

    assert result["ok"] is True
    assert calls == [(VALID_RECT, "https://example.com", 1.0, "B")]


def test_tool_to_gui_context_to_mixin_end_to_end(monkeypatch):
    from core import app_context
    from core import tools_admin_interaction as tools

    class Bridge(BrowserBridgeMixin):
        def __init__(self):
            self._current_session = "A"
            self.events = []
            self._embedded_browser = StubController()

        def emit_event(self, event_type, data):
            self.events.append((event_type, data))

    bridge = Bridge()
    ctx = gui_bridge._GuiContext(bridge)
    monkeypatch.setattr(app_context, "get", lambda: ctx)
    monkeypatch.setattr(app_context, "get_thread_session", lambda: "B")

    result = json.loads(tools.browser_pane("open", url="https://example.com"))

    assert result["ok"] is True
    assert result["deferred"] is True
    assert bridge._embedded_browser.calls == []
    assert bridge.events == [
        (
            "embedded_browser_assigned",
            {"session_name": "B", "url": "https://example.com"},
        )
    ]


def test_tool_not_visible_error_is_chinese(monkeypatch):
    from core import app_context
    from core import tools_admin_interaction as tools

    class FakeCtx:
        current_session = "B"

        def browser_pane_back(self, session_name=""):
            return {"ok": False, "error": "not_visible"}

    monkeypatch.setattr(app_context, "get", lambda: FakeCtx())
    monkeypatch.setattr(app_context, "get_thread_session", lambda: "B")

    result = json.loads(tools.browser_pane("back"))

    assert result["ok"] is False
    assert "不在前台" in result["error"]


def test_set_active_session_does_not_clobber_already_visible_target_surface(monkeypatch):
    d = _dummy(monkeypatch, "B")
    d._embedded_browser._visible = True
    d._browser_pane_owner_session = "B"
    d._browser_pane_mark_content("B")

    result = d.browser_pane_set_active_session("B")

    assert result == {"ok": True, "session_name": "B", "activated": False}
    assert d._embedded_browser.calls == []

    d._browser_pane_owner_session = "A"
    d._browser_pane_mark_content("A")
    result2 = d.browser_pane_set_active_session("B")

    assert result2 == {"ok": True, "session_name": "B", "activated": False}
    assert d._embedded_browser.calls == [("hide",)]


def test_migrate_browser_pane_session_moves_all_ownership_tables(monkeypatch):
    d = _dummy(monkeypatch, "session_abc")
    d._browser_pane_owner_session = "session_abc"
    d._browser_pane_mark_content("session_abc")
    d._browser_pane_urls()["session_abc"] = "https://xh.token6688.com"
    d._browser_pane_pending()["session_abc"] = {"url": "https://xh.token6688.com/next"}
    d._browser_pane_bind_tab("auto-1", "session_abc")

    d.migrate_browser_pane_session("session_abc", "查看指定站点页面")

    assert d._browser_pane_owner() == "查看指定站点页面"
    assert d._browser_pane_content_session() == "查看指定站点页面"
    assert d._browser_pane_urls().get("查看指定站点页面") == "https://xh.token6688.com"
    assert "session_abc" not in d._browser_pane_urls()
    assert d._browser_pane_pending().get("查看指定站点页面") == {"url": "https://xh.token6688.com/next"}
    assert d._browser_pane_tab_owners().get("auto-1") == "查看指定站点页面"
    assert d.embedded_browser_session_tab_id("查看指定站点页面") == "auto-1"
    assert d.embedded_browser_session_tab_id("session_abc") == ""


def test_browser_pane_assign_after_mid_turn_rename_routes_to_new_session(monkeypatch):
    """回归：回合中途会话被自动重命名后，回合线程仍带着旧会话名调用 browser_pane_assign，
    必须自动沿别名表路由到最新会话名，否则前端 currentSessionName 不匹配会停在 about:blank。"""
    d = _dummy(monkeypatch, "生成我的年度报告：帮我统")
    d._current_session = "生成智能体年度使用报告"
    d.migrate_browser_pane_session("生成我的年度报告：帮我统", "生成智能体年度使用报告")

    url = "file:///E:/xingyaocodetmp/%E6%98%9F%E7%91%B6-2026-AI%E5%B9%B4%E5%BA%A6%E6%8A%A5%E5%91%8A.html"
    res = d.browser_pane_assign(url, "生成我的年度报告：帮我统")

    assert res["ok"] is True
    assert res["session_name"] == "生成智能体年度使用报告"
    assert d.events[-1] == (
        "embedded_browser_assigned",
        {"session_name": "生成智能体年度使用报告", "url": url},
    )
    assert "生成智能体年度使用报告" in d._browser_pane_pending()
    assert "生成我的年度报告：帮我统" not in d._browser_pane_pending()


def test_embedded_browser_tabs_adopts_orphan_pending_tab_on_first_open():
    """回归：若无 tab_id 的 navigate 抢跑建了默认 tab-1 并缓存 _pending_url，
    随后前端带真实 tab_id 的首次 open 必须接管它而不是新建空白标签遗弃 URL。"""
    from core.embedded_browser import EmbeddedBrowserTabs

    class FakeCtrl:
        def __init__(self, tid):
            self._tab_id = tid
            self._webview = None
            self._ready = False
            self._pending_url = ""
            self._url = ""
            self.opened_with = []

        def navigate(self, url):
            self._pending_url = url
            self._url = url
            return {"ok": True}

        def open(self, rect, url="", zoom=1.0, surface_generation=None):
            self.opened_with.append((rect, url, self._pending_url))
            return {"ok": True, "state": {"url": url or self._pending_url}}

        def set_surface_hidden(self):
            pass

        def get_state(self):
            return {"ok": True, "state": {"url": self._url}}

    tabs = EmbeddedBrowserTabs(on_state=lambda _s: None, get_form=lambda: None)
    tabs._spawn_controller = lambda tid: FakeCtrl(tid)

    target_url = "file:///E:/xingyaocodetmp/report.html"
    tabs.navigate(target_url)
    assert list(tabs._tabs.keys()) == ["main"]

    res = tabs.open({"x": 0, "y": 0, "width": 400, "height": 600}, url="", tab_id="btab-real-1")
    assert res["ok"] is True
    assert list(tabs._tabs.keys()) == ["btab-real-1"]
    ctrl = tabs._tabs["btab-real-1"]
    assert ctrl._pending_url == target_url
    assert ctrl.opened_with == [({"x": 0, "y": 0, "width": 400, "height": 600}, "", target_url)]


def test_automation_endpoint_background_session_allocates_tab_without_hijacking_foreground(monkeypatch):
    monkeypatch.setattr(gui_browser_mixin.sys, "platform", "win32")
    monkeypatch.setattr("core.computer.settings.get_project_browser_viewport", lambda _w: (1440, 900))
    monkeypatch.setattr("core.workspace_context.get_workdir", lambda: "D:/proj")

    class TabAutoController:
        def __init__(self):
            self.prepared = []

        def prepare_automation(self, *, confirm_recreate=None, tab_id=""):
            self.prepared.append(tab_id)
            return {"ok": True, "endpoint": "http://127.0.0.1:9333", "tab_id": tab_id}

    d = Dummy("B")
    d._embedded_browser = TabAutoController()
    d._browser_pane_mark_content("B")

    endpoint = d.embedded_browser_automation_endpoint("A")
    assert endpoint == "http://127.0.0.1:9333"
    # 前台内容归属仍属于 B，不被后台自动化会话 A 篡改
    assert d._browser_pane_content_session() == "B"
    tab_a = d.embedded_browser_session_tab_id("A")
    assert tab_a.startswith("auto-")
    assert d._embedded_browser.prepared == [tab_a]
    assert d.events == [
        (
            "embedded_browser_automation",
            {"width": 1440, "height": 900, "session_name": "A", "tab_id": tab_a},
        )
    ]



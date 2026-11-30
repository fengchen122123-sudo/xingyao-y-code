from __future__ import annotations

import base64
import io
import json
import threading
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from core.computer.actions import parse_computer_action, sanitized_action_summary
from core.computer.browser_backend import BrowserComputerBackend
from core.computer.controller import ComputerControlService
from core.computer.embedded_browser_backend import EmbeddedBrowserBackend
from core.computer.frames import detect_image_mime, image_dimensions
from core.computer.models import (
    ComputerCapability,
    ComputerControlError,
    ComputerObservation,
    ComputerOwner,
)
from core.computer.preview_server import ComputerPreviewServer
from core.computer.provider_generic import _observation_followup_message
from core.computer.settings import ComputerSettingsSnapshot
from core.embedded_browser import EmbeddedBrowserController
from core.memory import MemoryManager
from tests.computer_fakes import (
    FakeComputerBackend,
    FakePage,
    FakePlaywrightRuntime,
)


def _make_jpeg_bytes(width: int = 320, height: int = 180, color=(40, 90, 140)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color).save(buf, format="JPEG", quality=80)
    return buf.getvalue()


def _make_png_bytes(width: int = 320, height: int = 180, color=(40, 90, 140)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color).save(buf, format="PNG")
    return buf.getvalue()


def _browser_settings() -> ComputerSettingsSnapshot:
    return ComputerSettingsSnapshot(
        browser_control_enabled=True,
        computer_control_enabled=True,
        computer_browser="edge",
        browser_options=(),
        profile_display_path="",
        platform_supported=True,
        generation=1,
    )


def _owner(session_id: str = "s-fast") -> ComputerOwner:
    return ComputerOwner(
        session_id=session_id,
        turn_id="t-fast",
        session_label=session_id,
        cancel_event=threading.Event(),
    )


# ── Stage 1: JPEG / PreviewServer / Frames / Skip Initial Observe / Settle ──


def test_frames_and_preview_server_support_jpeg(tmp_path):
    jpg = _make_jpeg_bytes(640, 360)
    assert detect_image_mime(jpg) == "image/jpeg"
    assert image_dimensions(jpg) == (640, 360)

    png = _make_png_bytes(200, 100)
    assert detect_image_mime(png) == "image/png"
    assert image_dimensions(png) == (200, 100)

    server = ComputerPreviewServer(tmp_path / "preview")
    server.start()
    try:
        u1 = server.publish("run-jpg", jpg)
        u2 = server.publish("run-jpg", png)
        u3 = server.publish("run-jpg", jpg)
        u4 = server.publish("run-jpg", jpg)
        assert u1.endswith(".jpg")
        assert u2.endswith(".png")
        assert u4.endswith(".jpg")
        with urllib.request.urlopen(u4, timeout=5) as resp:
            assert resp.status == 200
            assert resp.headers.get("Content-Type") == "image/jpeg"
            assert resp.read() == jpg
        with urllib.request.urlopen(u2, timeout=5) as resp:
            assert resp.status == 200
            assert resp.headers.get("Content-Type") == "image/png"
            assert resp.read() == png
        kept = list((tmp_path / "preview").rglob("*.png")) + list((tmp_path / "preview").rglob("*.jpg"))
        assert len(kept) == 3
    finally:
        server.stop()


def test_embedded_normalize_frame_preserves_jpeg_and_skips_redundant_viewport():
    jpg = _make_jpeg_bytes(2880, 1800)
    backend = EmbeddedBrowserBackend(
        "http://127.0.0.1:9222",
        profile_dir=Path("."),
    )
    calls = []

    class _StubPage:
        def evaluate(self, _expr):
            calls.append(1)
            return {"w": 1440, "h": 900, "dpr": 2}

    vp = {"width": 1440, "height": 900}
    out = backend._normalize_frame(jpg, _StubPage(), viewport=vp)
    assert calls == []
    assert detect_image_mime(out) == "image/jpeg"
    assert image_dimensions(out) == (1440, 900)


def test_controller_allows_browser_navigate_and_dom_without_initial_observe():
    created: list[FakeComputerBackend] = []

    def factory(target, identity):
        be = FakeComputerBackend(target=target)
        created.append(be)
        return be

    service = ComputerControlService(
        backend_factory=factory,
        settings_loader=_browser_settings,
        generation_provider=lambda: 1,
    )
    cap = ComputerCapability(
        enabled=True, protocol="generic", targets=("browser", "desktop"), browser="edge"
    )
    owner = _owner()
    run = service.start_run(owner, cap, target=None)

    with pytest.raises(ComputerControlError, match="先观察"):
        service.execute(
            run.run_id,
            owner,
            parse_computer_action({"kind": "click", "target": "browser", "x": 10, "y": 10}),
        )

    obs = service.execute(
        run.run_id,
        owner,
        parse_computer_action({"kind": "navigate", "target": "browser", "url": "https://example.com"}),
    )
    assert obs.ok is True
    assert created[0].execute_calls[-1][1] == "navigate"

    service.pause(run.run_id, "pause")
    service.resume(run.run_id)
    with pytest.raises(ComputerControlError, match="先观察"):
        service.execute(
            run.run_id,
            owner,
            parse_computer_action({"kind": "read_page", "target": "browser"}),
        )


def test_controller_allows_browser_sequence_starting_with_navigate_and_wait_for():
    action = parse_computer_action({
        "kind": "sequence",
        "target": "browser",
        "steps": [
            {"kind": "navigate", "target": "browser", "url": "https://example.com"},
            {"kind": "wait_for", "target": "browser", "condition": "text_exists", "text": "登录"},
            {"kind": "dom_fill", "target": "browser", "selector": "#user", "value": "alice"},
            {"kind": "dom_click", "target": "browser", "selector": "#submit"},
        ],
    })
    assert [s.kind for s in action.steps] == ["navigate", "wait_for", "dom_fill", "dom_click"]

    backend = FakeComputerBackend(target="browser")
    service = ComputerControlService(
        backend_factory=lambda t, i: backend,
        settings_loader=_browser_settings,
        generation_provider=lambda: 1,
    )
    cap = ComputerCapability(enabled=True, protocol="generic", targets=("browser",), browser="edge")
    owner = _owner()
    run = service.start_run(owner, cap, target="browser")
    obs = service.execute(run.run_id, owner, action)
    assert obs.ok is True
    assert [c[1] for c in backend.execute_calls] == ["navigate", "wait_for", "dom_fill", "dom_click"]


def test_dom_actions_skip_screenshot_by_default_and_preserve_coord_frame(tmp_path):
    jpg = _make_jpeg_bytes(800, 600)

    class _DomPage(FakePage):
        def evaluate(self, expression, *args, **kwargs):
            from core.computer.browser_backend import READ_PAGE_SCRIPT

            if expression == READ_PAGE_SCRIPT:
                return {
                    "url": "https://example.com/form",
                    "title": "示例表单",
                    "text": "欢迎来到示例表单",
                    "truncated": False,
                    "links": [{"text": "帮助", "href": "/help"}],
                    "fields": [{"tag": "input", "type": "text", "id": "u", "name": "user", "value": ""}],
                }
            return super().evaluate(expression, *args, **kwargs)

    page = _DomPage(None, url="https://example.com/form", title="示例表单", screenshot_bytes=jpg)
    runtime = FakePlaywrightRuntime(initial_pages=[page], screenshot_bytes=jpg)

    backend = BrowserComputerBackend(
        "edge", tmp_path / "p", playwright_factory=lambda: runtime, viewport=(800, 600)
    )
    service = ComputerControlService(
        backend_factory=lambda t, i: backend,
        settings_loader=_browser_settings,
        generation_provider=lambda: 1,
    )
    cap = ComputerCapability(enabled=True, protocol="generic", targets=("browser",), browser="edge")
    owner = _owner()
    run = service.start_run(owner, cap, target="browser")

    try:
        obs_read = service.execute(
            run.run_id,
            owner,
            parse_computer_action({"kind": "read_page", "target": "browser"}),
        )
        assert obs_read.png_path == ""
        assert obs_read.screenshot_error == ""
        assert "欢迎来到示例表单" in obs_read.page_text
        assert page.screenshot_calls == []

        msg = _observation_followup_message(obs_read, run_id=run.run_id, ordinal=1)
        assert all(block["type"] == "text" for block in msg["content"])
        assert "image_omitted" not in msg["_computer_v1"]
        joined = "\n".join(b["text"] for b in msg["content"])
        assert "欢迎来到示例表单" in joined
        assert "本次没有截图" not in joined

        obs_shot = service.execute(
            run.run_id,
            owner,
            parse_computer_action({
                "kind": "read_page", "target": "browser", "include_screenshot": True,
            }),
        )
        assert obs_shot.png_path.endswith(".jpg")
        assert len(page.screenshot_calls) == 1
    finally:
        service.stop(run.run_id, "test")
        backend.close()


def test_consecutive_dom_actions_with_changing_dom_do_not_trigger_no_progress():
    class _DomChangingBackend(FakeComputerBackend):
        def __init__(self):
            super().__init__(target="browser")
            self._step = 0

        def observe(self, run_id, *, skip_screenshot: bool = False):
            self._step += 1
            return ComputerObservation(
                run_id=run_id,
                target="browser",
                action="dom_fill",
                screen_sha256="" if skip_screenshot else f"s-{self._step}",
                page_origin="https://a.com",
                page_title="Form",
                page_text=f"step-{self._step}",
            )

    backend = _DomChangingBackend()
    service = ComputerControlService(
        backend_factory=lambda t, i: backend,
        settings_loader=_browser_settings,
        generation_provider=lambda: 1,
    )
    cap = ComputerCapability(enabled=True, protocol="generic", targets=("browser",), browser="edge")
    owner = _owner()
    run = service.start_run(owner, cap, target="browser")
    for idx in range(4):
        obs = service.execute(
            run.run_id,
            owner,
            parse_computer_action({"kind": "dom_fill", "target": "browser", "selector": "#f", "value": f"v{idx}"}),
        )
        assert obs.ok is True
    assert service.snapshot().status == "running"


# ── Stage 2: DOM Actions / Privacy / Model-Only SoM / Stale Element Folding ──


def test_dom_click_dom_fill_select_option_tabs_and_eval_js(tmp_path):
    created_locators = []

    class _RichLocator:
        def __init__(self, key):
            self.key = key
            self.clicks = 0
            self.fills = []
            self.selects = []
            self.presses = []

        def nth(self, idx):
            return self

        def count(self):
            return 1

        def click(self, **kwargs):
            self.clicks += 1

        def fill(self, text, **kwargs):
            self.fills.append(text)

        def select_option(self, **kwargs):
            self.selects.append(kwargs)

        def press(self, key, **kwargs):
            self.presses.append(key)

    class _RichPage(FakePage):
        def __init__(self, rt, url, title):
            super().__init__(rt, url=url, title=title)
            self.brought_to_front = 0

        def locator(self, selector):
            loc = _RichLocator(("locator", selector))
            created_locators.append(loc)
            return loc

        def get_by_role(self, role, **kwargs):
            loc = _RichLocator(("role", role, kwargs.get("name")))
            created_locators.append(loc)
            return loc

        def get_by_label(self, label, **kwargs):
            loc = _RichLocator(("label", label))
            created_locators.append(loc)
            return loc

        def get_by_text(self, text, **kwargs):
            loc = _RichLocator(("text", text))
            created_locators.append(loc)
            return loc

        def bring_to_front(self):
            self.brought_to_front += 1

        def evaluate(self, expression, *args, **kwargs):
            from core.computer.browser_backend import EVAL_JS_WRAPPER_SCRIPT

            if expression == EVAL_JS_WRAPPER_SCRIPT:
                return json.dumps({"count": 42})
            return super().evaluate(expression, *args, **kwargs)

    p1 = _RichPage(None, "https://one.example/a", "Page One")
    p2 = _RichPage(None, "https://two.example/b", "Page Two")
    p1.visibility_state = "hidden"
    p1.focused = False
    runtime = FakePlaywrightRuntime(initial_pages=[p1, p2], screenshot_bytes=_make_jpeg_bytes())

    backend = BrowserComputerBackend(
        "edge", tmp_path / "tabs", playwright_factory=lambda: runtime, viewport=(1280, 720)
    )
    backend.start()
    try:
        backend.execute("r", parse_computer_action({"kind": "list_tabs", "target": "browser"}))
        obs = backend.observe("r", skip_screenshot=True)
        assert "Page One" in obs.ui_note and "Page Two" in obs.ui_note

        backend.execute("r", parse_computer_action({"kind": "switch_tab", "target": "browser", "tab_index": 0}))
        obs = backend.observe("r", skip_screenshot=True)
        assert obs.page_title == "Page One"
        assert p1.brought_to_front == 1

        backend.execute("r", parse_computer_action({"kind": "dom_click", "target": "browser", "role": "button", "name": "提交"}))
        assert created_locators[-1].clicks == 1

        fill_action = parse_computer_action({
            "kind": "dom_fill",
            "target": "browser",
            "fields": [
                {"selector": "#u", "value": "secret-user"},
                {"label": "邮箱", "value": "a@b.com"},
            ],
            "submit": True,
        })
        summary = sanitized_action_summary(fill_action)
        assert "secret-user" not in json.dumps(summary)
        assert summary["fields_count"] == 2
        backend.execute("r", fill_action)
        assert created_locators[-2].fills == ["secret-user"]
        assert created_locators[-1].fills == ["a@b.com"]
        assert created_locators[-1].presses == ["Enter"]

        backend.execute("r", parse_computer_action({"kind": "select_option", "target": "browser", "selector": "#country", "label": "中国"}))
        assert created_locators[-1].selects == [{"label": "中国", "timeout": 10000}]

        eval_action = parse_computer_action({"kind": "eval_js", "target": "browser", "script": "document.querySelectorAll('a').length"})
        eval_summary = sanitized_action_summary(eval_action)
        assert "querySelectorAll" not in json.dumps(eval_summary)
        assert "script_sha256" in eval_summary
        backend.execute("r", eval_action)
        obs = backend.observe("r", skip_screenshot=True)
        assert '"count": 42' in obs.page_text

        backend.execute("r", parse_computer_action({"kind": "close_tab", "target": "browser", "tab_index": 1}))
        assert p2.closed is True
        with pytest.raises(ComputerControlError, match="最后一个标签页"):
            backend.execute("r", parse_computer_action({"kind": "close_tab", "target": "browser"}))
    finally:
        backend.close()


def test_eval_js_blocks_explicit_password_read(tmp_path):
    page = FakePage(None, url="https://example.com", title="Login")
    runtime = FakePlaywrightRuntime(initial_pages=[page], screenshot_bytes=_make_jpeg_bytes())
    backend = BrowserComputerBackend(
        "edge", tmp_path / "pwd", playwright_factory=lambda: runtime
    )
    backend.start()
    try:
        with pytest.raises(ComputerControlError, match="password"):
            backend.execute(
                "r",
                parse_computer_action({
                    "kind": "eval_js",
                    "target": "browser",
                    "script": "document.querySelector('input[type=\"password\"]').value",
                }),
            )
    finally:
        backend.close()


def test_model_only_som_annotates_browser_image_without_mutating_disk_file(tmp_path):
    raw_jpg = _make_jpeg_bytes(400, 300, color=(255, 255, 255))
    shot = tmp_path / "shot.jpg"
    shot.write_bytes(raw_jpg)

    obs = ComputerObservation(
        run_id="r-som",
        target="browser",
        action="observe",
        png_path=str(shot),
        width=400,
        height=300,
        original_width=400,
        original_height=300,
        elements=(
            {"ref": "el-1", "kind": "button", "name": "确定", "bounds": [40, 40, 140, 90], "enabled": True},
        ),
    )
    msg = _observation_followup_message(obs, run_id="r-som", ordinal=1)
    data_urls = [b["image_url"]["url"] for b in msg["content"] if b.get("type") == "image_url"]
    assert len(data_urls) == 1
    assert data_urls[0].startswith("data:image/jpeg;base64,")
    assert shot.read_bytes() == raw_jpg

    model_bytes = base64.b64decode(data_urls[0].split(",", 1)[1])
    assert model_bytes != raw_jpg


def test_memory_and_dialect_fold_stale_element_lists(tmp_path):
    mm = MemoryManager(db_path=str(tmp_path / "comp_fold.db"))
    obs_1 = {
        "role": "user",
        "content": [
            {"type": "text", "text": "【电脑观察·控件列表】请优先用元素引用动作操作"},
            {"type": "text", "text": "- el-1 button name='登录' bounds=(10, 10, 80, 40) enabled=True\n- el-2 link name='注册'"},
            {"type": "text", "text": "【电脑观察】请只依据这张最新截图决定下一步。"},
        ],
        "_computer_v1": {"run_id": "r1", "ordinal": 1, "target": "browser"},
    }
    obs_2 = {
        "role": "user",
        "content": [
            {"type": "text", "text": "【电脑观察·控件列表】请优先用元素引用动作操作"},
            {"type": "text", "text": "- el-3 button name='提交' bounds=(20, 20, 90, 50) enabled=True"},
            {"type": "text", "text": "【电脑观察】请只依据这张最新截图决定下一步。"},
        ],
        "_computer_v1": {"run_id": "r1", "ordinal": 2, "target": "browser"},
    }
    mm.add_messages("s-comp", [("user", obs_1)])
    mm.add_messages("s-comp", [("user", obs_2)])

    rows = mm.conn.execute(
        "SELECT content FROM messages WHERE session_id = (SELECT id FROM sessions WHERE session_name = 's-comp') ORDER BY id ASC"
    ).fetchall()
    assert len(rows) == 2
    assert "[历史页面观察已折叠]" in rows[0][0]
    assert "el-1" not in rows[0][0]
    assert "el-3" in rows[1][0]

    from core.llm_dialects import _strip_media_and_merge

    assistant_mid = {"role": "assistant", "content": "点击登录"}
    cleaned, _folded, _keep = _strip_media_and_merge(
        [obs_1, assistant_mid, obs_2], model_name="openai/gpt-4o"
    )
    assert "[历史页面观察已折叠]" in cleaned[0]["content"]
    assert "el-1" not in cleaned[0]["content"]
    assert "el-3" in cleaned[2]["content"]


# ── Stage 3: EmbeddedBrowserController Default CDP Port ──


def test_embedded_browser_open_enables_cdp_when_cdp_by_default_true(monkeypatch):
    import core.embedded_browser as eb

    monkeypatch.setattr(eb, "is_supported", lambda: True)
    monkeypatch.setattr(eb, "pick_free_loopback_port", lambda: 19222)
    fake_form = SimpleNamespace(Invoke=lambda fn: (fn(), True)[1])
    created_calls = []

    ctrl = EmbeddedBrowserController(
        on_state=lambda _s: None,
        get_form=lambda: fake_form,
        cdp_by_default=lambda: True,
    )

    def fake_create(form, additional_browser_args="", cdp_port=None, user_data_folder=None):
        created_calls.append((additional_browser_args, cdp_port))
        ctrl._webview = object()
        ctrl._cdp_port = cdp_port

    ctrl._create_control = fake_create
    ctrl._present_surface = lambda: None
    ctrl._apply_bounds = lambda *a, **k: None
    ctrl._cdp_probe = lambda port, timeout: (True, "ok")

    res = ctrl.open({"x": 0, "y": 0, "width": 800, "height": 600}, "https://example.com")
    assert res["ok"] is True
    assert created_calls == [("--remote-debugging-port=19222", 19222)]

    prep = ctrl.prepare_automation(
        confirm_recreate=lambda _u: (_ for _ in ()).throw(AssertionError("should not recreate"))
    )
    assert prep == {"ok": True, "endpoint": "http://127.0.0.1:19222", "recreated": False}


def test_embedded_browser_open_skips_cdp_when_cdp_by_default_false(monkeypatch):
    import core.embedded_browser as eb

    monkeypatch.setattr(eb, "is_supported", lambda: True)
    fake_form = SimpleNamespace(Invoke=lambda fn: (fn(), True)[1])
    created_calls = []

    ctrl = EmbeddedBrowserController(
        on_state=lambda _s: None,
        get_form=lambda: fake_form,
        cdp_by_default=lambda: False,
    )

    def fake_create(form, additional_browser_args="", cdp_port=None, user_data_folder=None):
        created_calls.append((additional_browser_args, cdp_port))
        ctrl._webview = object()
        ctrl._cdp_port = cdp_port

    ctrl._create_control = fake_create
    ctrl._present_surface = lambda: None
    ctrl._apply_bounds = lambda *a, **k: None

    res = ctrl.open({"x": 0, "y": 0, "width": 800, "height": 600})
    assert res["ok"] is True
    assert created_calls == [("", None)]


# ── Stage 4: Built-in `browser` Subagent Inheriting Session Model ──


def test_browser_subagent_inherits_session_model_and_receives_browser_capability(monkeypatch):
    from core.subagent_registry import BUILTIN_SUBAGENT_TYPES
    from core.tools import (
        _SUBAGENT_DEFAULT_ALLOWED_TOOLS,
        _SUBAGENT_SECONDARY_MODEL_ROLES,
        SubagentManager,
        SubagentTask,
    )

    assert "browser" in BUILTIN_SUBAGENT_TYPES
    assert "browser" not in _SUBAGENT_SECONDARY_MODEL_ROLES
    assert "browser" in _SUBAGENT_DEFAULT_ALLOWED_TOOLS

    captured = {}

    def fake_resolve(model_name, api_base, model_id, turn_source):
        return ComputerCapability(
            enabled=True,
            protocol="generic",
            targets=("browser", "desktop"),
            browser="embedded",
            settings_generation=3,
        )

    def fake_chat_events(*args, **kwargs):
        captured["args"] = args
        captured["kwargs"] = kwargs
        return iter([SimpleNamespace(kind="assistant_delta", payload={"text": "浏览器任务完成：" + "要点" * 70})])

    monkeypatch.setattr("core.llm.resolve_turn_computer_capability", fake_resolve)
    monkeypatch.setattr("core.llm.chat_with_model_events", fake_chat_events)

    mgr = SubagentManager()
    task = SubagentTask(
        task_id="sub-browser-1",
        description="打开 example.com 并读取标题",
        subagent_type="browser",
        parent_session="sess-user-1",
        parent_turn_id="turn-user-1",
        model_config=("openai/session-model", "k", "https://api.example/v1", "m-1"),
    )
    mgr._tasks[task.task_id] = task
    out = mgr._run_default_subagent(task)
    assert "浏览器任务完成" in out
    assert captured["args"][0] == "openai/session-model"
    cap = captured["kwargs"]["computer_capability"]
    assert cap is not None
    assert cap.enabled is True
    assert cap.targets == ("browser",)
    assert cap.browser == "embedded"
    assert captured["kwargs"]["allow_subagents"] is False


def test_llm_keeps_explicit_browser_capability_for_subagent_and_injects_tool(monkeypatch):
    import core.llm as llm_mod
    from tests.request_payload_snapshot import ALPHA_TOOL

    monkeypatch.setattr(llm_mod, "get_tools_schema", lambda: [ALPHA_TOOL])
    monkeypatch.setattr("core.model_manager.get_model_protocol", lambda *_a, **_k: "openai")
    monkeypatch.setattr("core.memory_kairos.build_memory_system_section", lambda: "")
    monkeypatch.setattr(llm_mod, "_describe_images_with_secondary", lambda *_a, **_k: None)
    monkeypatch.setattr(llm_mod, "estimate_tokens", lambda *_a, **_k: 0)

    captured_reqs = []

    def fake_completion(**kwargs):
        captured_reqs.append(kwargs)
        delta = SimpleNamespace(
            content="done",
            reasoning_content=None,
            tool_calls=None,
            provider_specific_fields=None,
        )
        return iter([SimpleNamespace(choices=[SimpleNamespace(delta=delta, finish_reason="stop")], usage=None)])

    monkeypatch.setattr(llm_mod, "completion", fake_completion)

    browser_cap = ComputerCapability(
        enabled=True, protocol="generic", targets=("browser",), browser="embedded"
    )
    list(
        llm_mod.chat_with_model_events(
            "openai/session-model",
            "fake-key",
            [{"role": "user", "content": "读取网页"}],
            persist=False,
            allow_subagents=False,
            allowed_tools=frozenset({"browser_pane"}),
            computer_capability=browser_cap,
            consume_background_notifications=False,
        )
    )
    assert len(captured_reqs) == 1
    tool_names = [t["function"]["name"] for t in captured_reqs[0]["tools"]]
    assert "computer_action" in tool_names

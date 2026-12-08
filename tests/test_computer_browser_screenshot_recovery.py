from __future__ import annotations

import hashlib
import io
import json
import shutil
import subprocess

import pytest
from PIL import Image, ImageDraw

import core.computer.browser_backend as bb
from core.computer.browser_backend import (
    BrowserComputerBackend,
    _FORCE_FRAME_SCRIPT,
    _SCREENSHOT_TIMEOUT_MS,
    _SETTLE_NAV_SCRIPT,
    _is_blank_frame,
)
from core.computer.models import ComputerControlError
from tests.computer_fakes import FakePage, FakePlaywrightRuntime, fake_png_bytes


def _solid_jpeg(color: tuple[int, int, int], size: tuple[int, int] = (320, 180)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="JPEG", quality=80)
    return buf.getvalue()


def _content_jpeg(size: tuple[int, int] = (320, 180)) -> bytes:
    img = Image.new("RGB", size, (250, 250, 252))
    draw = ImageDraw.Draw(img)
    draw.rectangle([20, 20, 180, 60], fill=(37, 99, 235))
    draw.rectangle([20, 80, 280, 140], fill=(15, 23, 42))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def _make_backend(tmp_path, page: FakePage) -> BrowserComputerBackend:
    runtime = FakePlaywrightRuntime(initial_pages=[page])
    backend = BrowserComputerBackend(
        "edge", tmp_path / "edge", playwright_factory=lambda: runtime
    )
    backend.start()
    return backend


# ── 1. _is_blank_frame ───────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "color",
    [
        (255, 255, 255),
        (248, 249, 250),
        (0, 0, 0),
        (24, 24, 27),
        (15, 23, 42),
    ],
)
def test_is_blank_frame_detects_light_and_dark_clear_frames(color):
    assert _is_blank_frame(_solid_jpeg(color)) is True


def test_is_blank_frame_ignores_saturated_content_and_invalid_bytes():
    assert _is_blank_frame(_solid_jpeg((40, 90, 140))) is False
    assert _is_blank_frame(_content_jpeg()) is False
    assert _is_blank_frame(fake_png_bytes(6)) is False


# ── 2. _cmd_observe blank-frame retry ────────────────────────────────────────


def test_observe_retries_blank_white_frame_and_recollects_elements(tmp_path, monkeypatch):
    monkeypatch.setattr(bb, "_BLANK_FRAME_RETRY_DELAY_S", 0.0)
    white = _solid_jpeg((255, 255, 255))
    real = _content_jpeg()

    class _BlankThenContentPage(FakePage):
        def __init__(self):
            super().__init__(None, url="https://example.com/app", title="App", screenshot_bytes=white)
            self._shots = 0
            self.element_collect_result = []

        def screenshot(self, **kwargs):
            self._shots += 1
            self.screenshot_calls.append(dict(kwargs))
            if self._shots == 1:
                return white
            self.element_collect_result = [
                {"ref": "el-1", "kind": "button", "name": "提交", "bounds": [10, 10, 80, 40], "enabled": True}
            ]
            return real

    page = _BlankThenContentPage()
    backend = _make_backend(tmp_path, page)
    try:
        obs = backend.observe("run-blank-white")
        assert len(page.screenshot_calls) == 2
        assert obs.screen_sha256 == hashlib.sha256(real).hexdigest()
        assert len(obs.elements) == 1
        assert obs.elements[0]["name"] == "提交"
    finally:
        backend.close()


def test_observe_retries_blank_dark_frame_and_recovers(tmp_path, monkeypatch):
    monkeypatch.setattr(bb, "_BLANK_FRAME_RETRY_DELAY_S", 0.0)
    dark = _solid_jpeg((15, 23, 42))
    real = _content_jpeg()

    class _DarkThenContentPage(FakePage):
        def __init__(self):
            super().__init__(None, url="https://example.com/dark", title="Dark")
            self._shots = 0

        def screenshot(self, **kwargs):
            self._shots += 1
            self.screenshot_calls.append(dict(kwargs))
            return dark if self._shots == 1 else real

    page = _DarkThenContentPage()
    backend = _make_backend(tmp_path, page)
    try:
        obs = backend.observe("run-blank-dark")
        assert len(page.screenshot_calls) == 2
        assert obs.screen_sha256 == hashlib.sha256(real).hexdigest()
    finally:
        backend.close()


def test_observe_stops_after_max_blank_retries(tmp_path, monkeypatch):
    monkeypatch.setattr(bb, "_BLANK_FRAME_RETRY_DELAY_S", 0.0)
    white = _solid_jpeg((255, 255, 255))
    page = FakePage(None, url="https://example.com/empty", title="Empty", screenshot_bytes=white)
    backend = _make_backend(tmp_path, page)
    try:
        obs = backend.observe("run-blank-cap")
        assert len(page.screenshot_calls) == 3
        assert obs.screen_sha256 == hashlib.sha256(white).hexdigest()
    finally:
        backend.close()


def test_observe_skips_blank_retry_on_about_blank(tmp_path, monkeypatch):
    monkeypatch.setattr(bb, "_BLANK_FRAME_RETRY_DELAY_S", 0.0)
    white = _solid_jpeg((255, 255, 255))
    page = FakePage(None, url="about:blank", title="", screenshot_bytes=white)
    backend = _make_backend(tmp_path, page)
    try:
        obs = backend.observe("run-about-blank")
        assert len(page.screenshot_calls) == 1
        assert obs.screen_sha256 == hashlib.sha256(white).hexdigest()
    finally:
        backend.close()


def test_observe_raises_surface_changed_if_page_switches_during_blank_retry(tmp_path, monkeypatch):
    monkeypatch.setattr(bb, "_BLANK_FRAME_RETRY_DELAY_S", 0.0)
    white = _solid_jpeg((255, 255, 255))
    real = _content_jpeg()
    page = FakePage(None, url="https://example.com/a", title="A", screenshot_bytes=white)
    backend = _make_backend(tmp_path, page)
    other = backend._context.new_page()
    other.url = "https://example.com/b"
    other.visibility_state = "hidden"
    other.focused = False

    shots = 0

    def switch_on_retry(**kwargs):
        nonlocal shots
        shots += 1
        page.screenshot_calls.append(dict(kwargs))
        if shots == 1:
            return white
        page.visibility_state = "hidden"
        page.focused = False
        other.visibility_state = "visible"
        other.focused = True
        return real

    page.screenshot = switch_on_retry
    try:
        with pytest.raises(ComputerControlError) as raised:
            backend.observe("run-r5")
        assert raised.value.code == "computer_surface_changed"
    finally:
        backend.close()


# ── 3. _cmd_observe timeout force-frame retry ────────────────────────────────


def test_observe_timeout_triggers_force_frame_script_and_recovers(tmp_path):
    real = _content_jpeg()

    class _TimeoutOncePage(FakePage):
        def __init__(self):
            super().__init__(None, url="https://example.com/stall", title="Stall")
            self._shots = 0
            self.force_frame_calls = 0

        def evaluate(self, expression, *args, **kwargs):
            if expression == _FORCE_FRAME_SCRIPT:
                self.force_frame_calls += 1
                self.evaluate_calls.append(expression)
                return True
            return super().evaluate(expression, *args, **kwargs)

        def screenshot(self, **kwargs):
            self._shots += 1
            self.screenshot_calls.append(dict(kwargs))
            if self._shots == 1:
                raise TimeoutError("Page.captureScreenshot timed out")
            return real

    page = _TimeoutOncePage()
    backend = _make_backend(tmp_path, page)
    try:
        obs = backend.observe("run-timeout-recover")
        assert page.force_frame_calls == 1
        assert len(page.screenshot_calls) == 2
        assert obs.screenshot_error == ""
        assert obs.screen_sha256 == hashlib.sha256(real).hexdigest()
    finally:
        backend.close()


def test_observe_second_timeout_degrades_to_dom_with_privacy_safe_error(tmp_path):
    class _AlwaysTimeoutPage(FakePage):
        def __init__(self):
            super().__init__(None, url="https://example.com/secret?token=abc", title="Secret")
            self.page_text = "兜底正文内容"
            self.force_frame_calls = 0

        def evaluate(self, expression, *args, **kwargs):
            if expression == _FORCE_FRAME_SCRIPT:
                self.force_frame_calls += 1
                self.evaluate_calls.append(expression)
                return False
            return super().evaluate(expression, *args, **kwargs)

        def screenshot(self, **kwargs):
            self.screenshot_calls.append(dict(kwargs))
            raise TimeoutError("https://example.com/secret?token=abc")

    page = _AlwaysTimeoutPage()
    backend = _make_backend(tmp_path, page)
    try:
        obs = backend.observe("run-timeout-degrade")
        assert page.force_frame_calls == 1
        assert len(page.screenshot_calls) == 2
        assert obs.png_path == ""
        assert obs.screen_sha256 == ""
        assert obs.page_text == "兜底正文内容"
        assert "TimeoutError" in obs.screenshot_error
        assert "token=abc" not in obs.screenshot_error
        assert "http" not in obs.screenshot_error
    finally:
        backend.close()


def test_observe_non_timeout_error_degrades_without_force_frame(tmp_path):
    class _CrashScreenshotPage(FakePage):
        def __init__(self):
            super().__init__(None, url="https://example.com/err", title="Err")
            self.page_text = "非超时降级正文"

        def screenshot(self, **kwargs):
            self.screenshot_calls.append(dict(kwargs))
            raise RuntimeError("target crashed")

    page = _CrashScreenshotPage()
    backend = _make_backend(tmp_path, page)
    try:
        obs = backend.observe("run-non-timeout")
        assert len(page.screenshot_calls) == 1
        assert _FORCE_FRAME_SCRIPT not in page.evaluate_calls
        assert obs.page_text == "非超时降级正文"
        assert "RuntimeError" in obs.screenshot_error
    finally:
        backend.close()


def test_observe_low_budget_skips_timeout_retry(tmp_path):
    class _TimeoutLowBudgetPage(FakePage):
        def __init__(self):
            super().__init__(None, url="https://example.com/budget", title="Budget")
            self.page_text = "预算不足降级"
            self.force_frame_calls = 0

        def evaluate(self, expression, *args, **kwargs):
            if expression == _FORCE_FRAME_SCRIPT:
                self.force_frame_calls += 1
                return True
            return super().evaluate(expression, *args, **kwargs)

        def screenshot(self, **kwargs):
            self.screenshot_calls.append(dict(kwargs))
            raise TimeoutError("timed out")

    page = _TimeoutLowBudgetPage()
    backend = _make_backend(tmp_path, page)
    try:
        backend._command_timeout = _SCREENSHOT_TIMEOUT_MS / 1000.0
        obs = backend.observe("run-low-budget")
        assert page.force_frame_calls == 0
        assert len(page.screenshot_calls) == 1
        assert obs.page_text == "预算不足降级"
        assert "TimeoutError" in obs.screenshot_error
    finally:
        backend.close()


# ── 4. _SETTLE_NAV_SCRIPT contract ───────────────────────────────────────────


def test_settle_nav_script_checks_content_readiness_and_cleans_up():
    assert "1500" in _SETTLE_NAV_SCRIPT
    assert "about:blank" in _SETTLE_NAV_SCRIPT
    assert "document.readyState === 'complete'" in _SETTLE_NAV_SCRIPT
    assert "querySelectorAll('canvas, img, svg" in _SETTLE_NAV_SCRIPT
    assert "clearTimeout(timer)" in _SETTLE_NAV_SCRIPT
    assert "clearInterval(poller)" in _SETTLE_NAV_SCRIPT
    assert "if (check) window.removeEventListener('load', check)" in _SETTLE_NAV_SCRIPT


def test_settle_nav_and_force_frame_scripts_execute_cleanly_in_node():
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("node 不可用，跳过 V8 JS 实测")

    js_runner = """
const [settleSrc, forceSrc] = JSON.parse(process.argv[1]);
const settleFn = new Function('return (' + settleSrc + ')')();
const forceFn = new Function('return (' + forceSrc + ')')();

globalThis.requestAnimationFrame = (cb) => setTimeout(() => cb(Date.now()), 1);

function makeWindow() {
  return {
    listeners: {},
    addEventListener(ev, fn) { (this.listeners[ev] ||= []).push(fn); },
    removeEventListener(ev, fn) {
      if (!this.listeners[ev]) return;
      this.listeners[ev] = this.listeners[ev].filter(f => f !== fn);
    },
  };
}

(async () => {
  // 1. about:blank fast path (must not hit TDZ ReferenceError on `check`)
  globalThis.window = makeWindow();
  globalThis.location = { href: 'about:blank' };
  globalThis.document = { readyState: 'complete', body: { innerText: '', querySelectorAll: () => [] } };
  const blankOk = await settleFn();
  if (blankOk !== true) throw new Error('about:blank expected true, got ' + blankOk);

  // 2. hidden 0x0 svg followed by visible 300x200 canvas should resolve immediately on complete
  globalThis.window = makeWindow();
  globalThis.location = { href: 'https://example.com/canvas' };
  const hiddenSvg = { getBoundingClientRect: () => ({ width: 0, height: 0 }) };
  const visibleCanvas = { getBoundingClientRect: () => ({ width: 300, height: 200 }) };
  globalThis.document = {
    readyState: 'complete',
    body: {
      innerText: '',
      querySelectorAll: () => [hiddenSvg, visibleCanvas],
    },
  };
  const canvasOk = await settleFn();
  if (canvasOk !== true) throw new Error('visible canvas expected true, got ' + canvasOk);

  // 3a. _FORCE_FRAME_SCRIPT sets transparent outline and restores original outline
  const seenOutlines = [];
  const styleObj = {
    _outline: '2px solid red',
    get outline() { return this._outline; },
    set outline(v) { seenOutlines.push(v); this._outline = v; },
  };
  globalThis.document = { body: { style: styleObj, offsetHeight: 900 } };
  const forceOk = await forceFn();
  if (forceOk !== true) throw new Error('forceFn expected true, got ' + forceOk);
  if (seenOutlines[0] !== '1px solid transparent' || styleObj.outline !== '2px solid red') {
    throw new Error('outline restore mismatch: ' + JSON.stringify({ seenOutlines, final: styleObj.outline }));
  }

  // 3b. _FORCE_FRAME_SCRIPT handles root element without .style cleanly
  globalThis.document = { body: null, documentElement: { offsetHeight: 100 } };
  const noStyleOk = await forceFn();
  if (noStyleOk !== true) throw new Error('noStyle forceFn expected true, got ' + noStyleOk);

  console.log('NODE_JS_OK');
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    proc = subprocess.run(
        [node_bin, "-e", js_runner, json.dumps([_SETTLE_NAV_SCRIPT, _FORCE_FRAME_SCRIPT])],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode == 0, f"stderr={proc.stderr}\nstdout={proc.stdout}"
    assert "NODE_JS_OK" in proc.stdout

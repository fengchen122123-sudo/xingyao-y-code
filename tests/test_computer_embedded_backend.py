from pathlib import Path

import pytest

from core.computer.embedded_browser_backend import EmbeddedBrowserBackend
from core.computer.models import ComputerControlError


def _backend(endpoint="http://127.0.0.1:9222", **kwargs):
    return EmbeddedBrowserBackend(endpoint, Path("."), **kwargs)


def test_endpoint_must_be_loopback():
    with pytest.raises(ComputerControlError) as excinfo:
        EmbeddedBrowserBackend("http://0.0.0.0:9222", Path("."))
    assert excinfo.value.code == "computer_invalid_config"
    with pytest.raises(ComputerControlError):
        EmbeddedBrowserBackend("", Path("."))


def test_backend_targets_browser_and_never_owns_context():
    backend = _backend()
    assert backend.target == "browser"
    # 浏览器归 GUI 所有：teardown/close 只断开 CDP 连接，绝不关 context
    assert backend._owns_context is False
    assert backend.cdp_endpoint == "http://127.0.0.1:9222"


def test_coordinate_validation_uses_project_viewport():
    backend = _backend(viewport=(800, 600))
    backend._check_coordinates(799, 599)
    with pytest.raises(ComputerControlError) as excinfo:
        backend._check_coordinates(800, 0)
    assert excinfo.value.code == "computer_coordinate_out_of_bounds"


def test_observation_viewport_reports_live_metrics_with_dpr():
    backend = _backend()

    class _FakePage:
        def evaluate(self, _script):
            return {"w": 1280, "h": 800, "dpr": 1.25}

    metrics = backend._observation_viewport(_FakePage())
    assert metrics["width"] == 1280
    assert metrics["height"] == 800
    assert metrics["original_width"] == 1280
    assert metrics["original_height"] == 800
    assert metrics["scale_x"] == 1.0
    assert metrics["scale_y"] == 1.0


def test_normalize_frame_resamples_physical_pixels_to_css_viewport():
    import io

    from PIL import Image

    backend = _backend()

    class _FakePage:
        def evaluate(self, _script):
            return {"w": 1280, "h": 800, "dpr": 1.25}

    buffer = io.BytesIO()
    Image.new("RGB", (1600, 1000), (255, 255, 255)).save(buffer, format="PNG")
    normalized = backend._normalize_frame(buffer.getvalue(), _FakePage())
    with Image.open(io.BytesIO(normalized)) as image:
        assert image.size == (1280, 800)


def test_normalize_frame_keeps_image_when_size_matches():
    import io

    from PIL import Image

    backend = _backend()

    class _FakePage:
        def evaluate(self, _script):
            return {"w": 1280, "h": 800, "dpr": 1.0}

    buffer = io.BytesIO()
    Image.new("RGB", (1280, 800), (255, 255, 255)).save(buffer, format="PNG")
    original = buffer.getvalue()
    assert backend._normalize_frame(original, _FakePage()) is original


def test_observation_viewport_falls_back_to_project_viewport_on_error():
    backend = _backend(viewport=(800, 600))

    class _BrokenPage:
        def evaluate(self, _script):
            raise RuntimeError("context gone")

    metrics = backend._observation_viewport(_BrokenPage())
    assert metrics["width"] == 800
    assert metrics["height"] == 600
    assert metrics["scale_x"] == 1.0


def test_connect_with_retry_aborts_immediately_when_stop_event_sets(monkeypatch):
    import threading
    import time

    import core.computer.embedded_browser_backend as emb

    monkeypatch.setattr(emb, "_CDP_READY_POLL_INTERVAL", 2.0)
    backend = _backend()

    class _FailingChromium:
        def connect_over_cdp(self, _endpoint):
            raise RuntimeError("not ready yet")

    class _FakePlaywright:
        chromium = _FailingChromium()

    backend._playwright = _FakePlaywright()
    backend._start_timeout = 10.0

    def trigger_stop():
        time.sleep(0.03)
        backend._worker_stop.set()

    stopper = threading.Thread(target=trigger_stop, daemon=True)
    stopper.start()
    started = time.monotonic()
    with pytest.raises(ComputerControlError) as excinfo:
        backend._connect_with_retry()
    elapsed = time.monotonic() - started
    stopper.join(timeout=1.0)
    assert excinfo.value.code == "computer_browser_closed"
    assert elapsed < 0.5


def test_normalize_frame_skips_giant_viewport_to_prevent_oom(caplog, monkeypatch):
    import io
    import logging

    from PIL import Image

    backend = _backend(viewport=(1440, 900))

    class _GiantViewportPage:
        def evaluate(self, _script):
            return {"w": 26119, "h": 16324, "dpr": 1.0}

    def _forbid_resize(*_args, **_kwargs):
        raise AssertionError("Image.resize should not be called for giant viewport")

    monkeypatch.setattr(Image.Image, "resize", _forbid_resize)

    buffer = io.BytesIO()
    Image.new("RGB", (548, 343), (20, 40, 60)).save(buffer, format="JPEG", quality=80)
    original = buffer.getvalue()

    with caplog.at_level(logging.WARNING):
        vp = backend._observation_viewport(_GiantViewportPage())
        out = backend._normalize_frame(original, _GiantViewportPage(), viewport=vp)

    assert out is original
    assert any("异常视口尺寸" in rec.message for rec in caplog.records)
    assert any("跳过 _normalize_frame 放大" in rec.message for rec in caplog.records)


def test_embedded_backend_selects_matching_tab_id_and_pins_explicit_page():
    class _FakePage:
        def __init__(self, tab_id: str, *, focused: bool = False):
            self.tab_id = tab_id
            self.focused = focused

        def is_closed(self):
            return False

        def evaluate(self, script):
            if "__ycodeTabId" in script:
                return self.tab_id
            return {"visible": True, "focused": self.focused}

    class _FakeContext:
        def __init__(self, pages):
            self.pages = pages

        def on(self, *_args, **_kwargs):
            pass

    page_a = _FakePage("auto-A", focused=False)
    page_b = _FakePage("bt-B", focused=True)
    ctx = _FakeContext([page_a, page_b])

    class _FakeBrowser:
        contexts = [ctx]

    class _FakeChromium:
        def connect_over_cdp(self, _endpoint):
            return _FakeBrowser()

    class _FakePlaywright:
        chromium = _FakeChromium()

    class _FakeRuntime:
        def start(self):
            return _FakePlaywright()

    backend = EmbeddedBrowserBackend(
        "http://127.0.0.1:9222",
        Path("."),
        playwright_factory=lambda: _FakeRuntime(),
        target_tab_id="auto-A",
        tab_match_timeout=0.1,
    )
    backend._boot()

    # 即使 page_b 是最后一页且处于焦点，仍精确绑定并锁定到 auto-A
    assert backend._active_page is page_a
    assert backend._explicit_active_page is page_a
    assert backend._resolve_active_page() is page_a


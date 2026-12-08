import io

import pytest
from PIL import Image

from core.screen_snip_native import SnipOverlayNative, clamp, normalize_rect


def test_clamp_keeps_value_within_range():
    assert clamp(5, 0, 10) == 5


def test_clamp_bounds_and_overflow():
    assert clamp(-3, 0, 10) == 0, "低于下界夹到下界"
    assert clamp(13, 0, 10) == 10, "高于上界夹到上界"
    assert clamp(0, 0, 10) == 0
    assert clamp(10, 0, 10) == 10


def test_normalize_rect_forward_drag():
    assert normalize_rect(10, 10, 100, 80, 1920, 2280) == (10, 10, 90, 70)


def test_normalize_rect_reverse_drag():
    assert normalize_rect(100, 80, 10, 10, 1920, 2280) == (10, 10, 90, 70)


def test_normalize_rect_zero_area_returns_none():
    assert normalize_rect(5, 5, 5, 5, 1920, 2280) is None


def test_normalize_rect_clamps_fully_overflowing_drag():
    assert normalize_rect(-50, -50, 5000, 5000, 1920, 2280) == (0, 0, 1920, 2280)


def test_normalize_rect_clamps_partial_overflow():
    assert normalize_rect(-20, 10, 100, 50, 1920, 2280) == (0, 10, 100, 40)


def test_overlay_init_state():
    overlay = SnipOverlayNative(b"png", lambda action, rect: None)
    assert overlay._sel is None
    assert overlay._anchor is None
    assert overlay._closed is False
    assert overlay.closed is False
    assert SnipOverlayNative.MIN_SEL == 8


def test_png_bytes_to_bitmap_roundtrip():
    pytest.importorskip("clr", reason="pythonnet 未安装，跳过 GDI 位图测试")
    from core import screen_snip_native

    try:
        screen_snip_native._load()
    except Exception as exc:
        pytest.skip(f"System.Drawing 加载失败：{exc}")

    buf = io.BytesIO()
    Image.new("RGB", (8, 8)).save(buf, format="PNG")
    bitmap = screen_snip_native.png_bytes_to_bitmap(buf.getvalue())
    try:
        assert bitmap.Width == 8 and bitmap.Height == 8
    finally:
        bitmap.Dispose()

from core import screen_snip_native  # noqa: E402  （追加段需 monkeypatch _load）


def _make_overlay():
    return SnipOverlayNative(b"png", lambda action, rect, strokes: None)


def test_pen_default_state():
    overlay = _make_overlay()
    assert overlay._mode == "select"
    assert overlay._pen_color == SnipOverlayNative.PEN_COLORS[0]
    assert overlay._strokes == []
    assert SnipOverlayNative.PEN_WIDTH == 3
    assert len(SnipOverlayNative.PEN_COLORS) == 6


def test_pen_stroke_record():
    overlay = _make_overlay()
    overlay._start_stroke(1, 2)
    overlay._extend_stroke(3, 4)
    overlay._extend_stroke(5, 6)
    overlay._end_stroke()

    assert len(overlay._strokes) == 1
    stroke = overlay._strokes[0]
    assert stroke["kind"] == "pen"
    assert stroke["points"] == [(1, 2), (3, 4), (5, 6)]
    assert stroke["color"] == SnipOverlayNative.PEN_COLORS[0]
    assert stroke["width"] == SnipOverlayNative.PEN_WIDTH
    assert overlay._current_stroke is None


def test_pen_toggle_mode(monkeypatch):
    monkeypatch.setattr(screen_snip_native, "_load", lambda: (None, None, None))
    overlay = _make_overlay()
    assert overlay._mode == "select"

    overlay._toggle_pen_mode()
    assert overlay._mode == "pen"

    overlay._toggle_pen_mode()
    assert overlay._mode == "select"


def test_pen_set_color(monkeypatch):
    monkeypatch.setattr(screen_snip_native, "_load", lambda: (None, None, None))
    overlay = _make_overlay()

    overlay._set_pen_color((0, 0, 0))

    assert overlay._pen_color == (0, 0, 0)


def test_pen_clear_strokes():
    overlay = _make_overlay()
    overlay._start_stroke(1, 2)
    overlay._extend_stroke(3, 4)
    overlay._end_stroke()
    assert len(overlay._strokes) == 1

    overlay._clear_strokes()

    assert overlay._strokes == []
    assert overlay._current_stroke is None


def test_pen_undo_stroke():
    overlay = _make_overlay()
    overlay._start_stroke(1, 2)
    overlay._extend_stroke(3, 4)
    overlay._end_stroke()
    overlay._start_stroke(10, 20)
    overlay._extend_stroke(30, 40)
    overlay._end_stroke()
    assert len(overlay._strokes) == 2

    overlay._undo_stroke()
    assert len(overlay._strokes) == 1
    assert overlay._strokes[0]["points"] == [(1, 2), (3, 4)]

    overlay._undo_stroke()
    overlay._undo_stroke()  # 空列表上再撤销也不抛错
    assert overlay._strokes == []


def test_selection_handles_hit_test_and_drag():
    from core.screen_snip_native import (
        apply_selection_drag,
        compute_selection_handles,
        hit_test_selection,
    )

    sel = (100, 100, 200, 120)
    handles = compute_selection_handles(sel)
    assert handles["nw"] == (100, 100)
    assert handles["se"] == (300, 220)
    assert handles["n"] == (200, 100)
    assert handles["e"] == (300, 160)

    assert hit_test_selection(102, 102, sel) == "nw"
    assert hit_test_selection(299, 219, sel) == "se"
    assert hit_test_selection(180, 150, sel) == "move"
    assert hit_test_selection(20, 20, sel) is None

    # 平移并夹紧画布边界
    moved = apply_selection_drag("move", sel, (150, 150), (950, 850), 1000, 800)
    assert moved == (800, 680, 200, 120)

    # 拖拽右下角与左上角缩放（保证最小选区尺寸）
    resized_se = apply_selection_drag("se", sel, (300, 220), (350, 260), 1000, 800)
    assert resized_se == (100, 100, 250, 160)

    clamped_nw = apply_selection_drag("nw", sel, (100, 100), (400, 400), 1000, 800, min_sel=8)
    assert clamped_nw == (292, 212, 8, 8)


def test_toolbar_layout_positions_and_hit_testing():
    from core.screen_snip_native import (
        compute_subtoolbar_layout,
        compute_toolbar_layout,
        hit_test_toolbar,
    )

    # 1. 普通选区：贴在选区下方右对齐，微信风格 8 个图标项（矩形/椭圆/箭头/画笔/马赛克/文字/取消/完成）+ 1 条分割线
    sel = (200, 150, 600, 300)
    rect, items = compute_toolbar_layout(sel, 1920, 1080, scale=1.0)
    assert rect is not None
    tx, ty, tw, th = rect
    assert ty == 150 + 300 + 10
    assert tx + tw == 200 + 600
    interactive = [i for i in items if i["kind"] != "divider"]
    dividers = [i for i in items if i["kind"] == "divider"]
    assert [i["action"] for i in interactive] == [
        "rect",
        "ellipse",
        "arrow",
        "pen",
        "mosaic",
        "text",
        "cancel",
        "send",
    ]
    assert len(dividers) == 1
    assert interactive[-1]["kind"] == "primary"

    # 2. 次级选项栏：非马赛克含 3 档粗细 + 1 分割线 + 6 色；马赛克仅 3 档粗细
    sub_rect, sub_items = compute_subtoolbar_layout(rect, "rect", 1920, 1080, scale=1.0)
    assert sub_rect is not None
    assert [i["kind"] for i in sub_items].count("size") == 3
    assert [i["kind"] for i in sub_items].count("color") == 6
    assert sub_rect[1] > ty + th

    mosaic_rect, mosaic_items = compute_subtoolbar_layout(rect, "mosaic", 1920, 1080, scale=1.0)
    assert mosaic_rect is not None
    assert [i["kind"] for i in mosaic_items] == ["size", "size", "size"]

    none_rect, none_items = compute_subtoolbar_layout(rect, "select", 1920, 1080, scale=1.0)
    assert none_rect is None and none_items == []

    # 3. 靠底部时自动翻到选区上方
    low_sel = (200, 760, 600, 290)
    low_rect, _ = compute_toolbar_layout(low_sel, 1920, 1080, scale=1.0)
    assert low_rect is not None
    assert low_rect[1] < low_sel[1]

    # 4. 铺满全屏上下都放不下时内收到选区右下角内部
    full_sel = (0, 0, 1920, 1080)
    full_rect, _ = compute_toolbar_layout(full_sel, 1920, 1080, scale=1.0)
    assert full_rect is not None
    assert 0 <= full_rect[0] and full_rect[0] + full_rect[2] <= 1920
    assert 0 <= full_rect[1] and full_rect[1] + full_rect[3] <= 1080

    # 5. DPI 缩放成比例放大，且命中测试跳过分割线
    rect_hi, _ = compute_toolbar_layout(sel, 3840, 2160, scale=1.5)
    assert rect_hi is not None and rect_hi[2] > tw and rect_hi[3] > th

    send_item = interactive[-1]
    sx, sy, sw, sh = send_item["rect"]
    hit_send = hit_test_toolbar(sx + sw // 2, sy + sh // 2, rect, items)
    assert hit_send is not None and hit_send["action"] == "send"

    dx, dy, dw, dh = dividers[0]["rect"]
    assert hit_test_toolbar(dx + dw // 2, dy + dh // 2, rect, items) is None
    assert hit_test_toolbar(0, 0, rect, items) is None


def test_resolve_dpi_scale_prefers_graphics_and_clamps(monkeypatch):
    from core.screen_snip_native import resolve_dpi_scale

    monkeypatch.setattr(screen_snip_native.sys, "platform", "linux")
    fake_g = type("FakeGraphics", (), {"DpiX": 144.0})()
    assert resolve_dpi_scale(graphics=fake_g, fallback_dpi=96.0) == pytest.approx(1.5)
    assert resolve_dpi_scale(graphics=None, fallback_dpi=192.0) == pytest.approx(2.0)
    assert resolve_dpi_scale(graphics=None, fallback_dpi=48.0) == pytest.approx(1.0)
    assert resolve_dpi_scale(graphics=None, fallback_dpi=480.0) == pytest.approx(3.0)


def test_annotation_tools_rect_ellipse_arrow_mosaic():
    from core.screen_snip_native import compute_arrow_polygon

    poly = compute_arrow_polygon((10, 10), (110, 60), width=4.0)
    assert len(poly) == 7
    assert poly[3] == (110.0, 60.0)
    assert compute_arrow_polygon((10, 10), (10, 10), width=4.0) == []

    overlay = _make_overlay()
    overlay._sel = (50, 50, 300, 200)

    overlay._set_tool_mode("rect")
    assert overlay._mode == "rect"
    overlay._start_annotation(60, 70)
    overlay._extend_stroke(180, 150)
    overlay._end_stroke()
    assert overlay._strokes[-1]["kind"] == "rect"
    assert overlay._strokes[-1]["rect"] == (60, 70, 120, 80)

    overlay._set_tool_mode("ellipse")
    overlay._start_annotation(200, 140)
    overlay._extend_stroke(120, 90)
    overlay._end_stroke()
    assert overlay._strokes[-1]["kind"] == "ellipse"
    assert overlay._strokes[-1]["rect"] == (120, 90, 80, 50)

    overlay._set_tool_mode("arrow")
    overlay._start_annotation(70, 80)
    overlay._extend_stroke(210, 170)
    overlay._end_stroke()
    assert overlay._strokes[-1]["kind"] == "arrow"
    assert overlay._strokes[-1]["start"] == (70, 80)
    assert overlay._strokes[-1]["end"] == (210, 170)

    overlay._set_tool_mode("mosaic")
    overlay._start_annotation(100, 100)
    overlay._extend_stroke(130, 110)
    overlay._end_stroke()
    assert overlay._strokes[-1]["kind"] == "mosaic"
    assert len(overlay._strokes[-1]["cells"]) > 0

    exported = overlay._export_strokes()
    assert len(exported) == 4
    assert all(not any(k.startswith("_") for k in item) for item in exported)


def test_paint_smoke_on_real_gdi_bitmap():
    pytest.importorskip("clr", reason="pythonnet 未安装，跳过 GDI+ 绘制冒烟测试")
    try:
        _System, _F, D = screen_snip_native._load()
    except Exception as exc:
        pytest.skip(f"System.Drawing 加载失败：{exc}")

    buf = io.BytesIO()
    Image.new("RGB", (900, 600), (40, 48, 64)).save(buf, format="PNG")
    overlay = SnipOverlayNative(buf.getvalue(), lambda action, rect, strokes: None)
    overlay._init_gdi_resources(1.5)

    canvas = D.Bitmap(900, 600)
    g = D.Graphics.FromImage(canvas)
    try:
        sender = type(
            "FakeSender",
            (),
            {"ClientSize": D.Size(900, 600), "ClientRectangle": D.Rectangle(0, 0, 900, 600)},
        )()
        ev = type("FakePaintEvent", (), {"Graphics": g})()

        # 空态：全屏遮罩 + 顶部清晰提示胶囊
        overlay._on_paint(sender, ev)

        # 选区态：微信绿框 + 8 手柄 + ClearType 尺寸胶囊 + 6 种标注 + 主/次工具栏 + 悬停提示
        overlay._sel = (120, 90, 560, 320)
        overlay._toolbar_visible = True
        overlay._mode = "arrow"
        overlay._hover_item_id = "arrow"
        overlay._hover_handle = "se"
        overlay._start_stroke(150, 120)
        overlay._extend_stroke(240, 200)
        overlay._end_stroke()
        overlay._strokes.extend(
            [
                {"kind": "rect", "color": (250, 81, 81), "width": 3, "rect": (160, 130, 120, 80)},
                {"kind": "ellipse", "color": (7, 193, 96), "width": 3, "rect": (300, 140, 110, 70)},
                {"kind": "arrow", "color": (16, 174, 255), "width": 4, "start": (170, 280), "end": (320, 230)},
                {"kind": "mosaic", "block": 12, "radius": 18, "points": [(420, 240)], "cells": [(420, 240, 90, 95, 105)]},
                {"kind": "text", "color": (250, 81, 81), "size": 24, "pos": (430, 150), "text": "星瑶标注测试"},
            ]
        )
        overlay._on_paint(sender, ev)
    finally:
        g.Dispose()
        canvas.Dispose()
        overlay._dispose_gdi()


class _FakeEventSlot:
    def __init__(self):
        self.handlers = []

    def __iadd__(self, handler):
        self.handlers.append(handler)
        return self

    def fire(self, sender=None, args=None):
        for h in list(self.handlers):
            h(sender, args)


def _install_fake_sta_runtime(monkeypatch, *, close_mode: str):
    import threading
    from types import SimpleNamespace

    sta_records = []

    class _FakeThread:
        def __init__(self, target):
            self._target = target
            self.IsBackground = False
            self.apartment = None
            sta_records.append(self)

        def SetApartmentState(self, state):
            self.apartment = state

        def Start(self):
            t = threading.Thread(target=self._target, daemon=True)
            t.start()

    class _FakeForm:
        def __init__(self):
            self.Shown = _FakeEventSlot()
            self.FormClosed = _FakeEventSlot()
            self.TopMost = False
            self.Handle = SimpleNamespace(ToInt64=lambda: 0)
            self.ClientSize = SimpleNamespace(Width=800, Height=600)
            self.hidden = False
            self.closed_called = False
            self.activated = False
            self.focused = False
            self._exit_evt = threading.Event()

        def Activate(self):
            self.activated = True

        def Focus(self):
            self.focused = True

        def Hide(self):
            self.hidden = True

        def Close(self):
            self.closed_called = True
            self._exit_evt.set()
            self.FormClosed.fire(self, None)

    created_forms = []

    class _FakeApplication:
        @staticmethod
        def Run(form):
            created_forms.append(form)
            form.Shown.fire(form, None)
            form._exit_evt.wait(timeout=2.0)

    fake_system = SimpleNamespace(
        EventHandler=lambda fn: fn,
        Threading=SimpleNamespace(
            Thread=_FakeThread,
            ThreadStart=lambda fn: fn,
            ApartmentState=SimpleNamespace(STA="STA"),
        ),
    )
    fake_forms = SimpleNamespace(
        FormClosedEventHandler=lambda fn: fn,
        Application=_FakeApplication,
    )
    monkeypatch.setattr(screen_snip_native, "_load", lambda: (fake_system, fake_forms, None))
    monkeypatch.setattr(screen_snip_native.sys, "platform", "linux")

    def _fake_build(self, *, show_now=True):
        form = _FakeForm()
        self._form = form
        if close_mode == "external_close":
            threading.Timer(0.02, form.Close).start()
        return form

    monkeypatch.setattr(SnipOverlayNative, "_build_form", _fake_build)
    return sta_records, created_forms


def test_standalone_sta_show_dispatches_action_after_form_closes(monkeypatch):
    import threading

    sta_records, created_forms = _install_fake_sta_runtime(monkeypatch, close_mode="explicit")
    actions = []
    done = threading.Event()

    def _on_action(action, rect, strokes):
        actions.append((action, rect, strokes))
        done.set()

    overlay = SnipOverlayNative(b"png", _on_action)
    assert overlay.show(None) is True
    assert len(sta_records) == 1
    assert sta_records[0].apartment == "STA"
    assert sta_records[0].IsBackground is True
    assert len(created_forms) == 1
    form = created_forms[0]
    assert form.TopMost is True and form.activated is True and form.focused is True

    overlay._sel = (10, 20, 30, 40)
    overlay._do_action("send")

    assert done.wait(timeout=2.0)
    assert form.hidden is True
    assert form.closed_called is True
    assert actions == [("send", (10, 20, 30, 40), [])]


def test_standalone_sta_form_closed_without_action_dispatches_cancel_once(monkeypatch):
    import threading

    _sta_records, created_forms = _install_fake_sta_runtime(monkeypatch, close_mode="external_close")
    actions = []
    done = threading.Event()

    def _on_action(action, rect, strokes):
        actions.append((action, rect, strokes))
        done.set()

    overlay = SnipOverlayNative(b"png", _on_action)
    assert overlay.show(None) is True
    assert done.wait(timeout=2.0)
    assert len(created_forms) == 1
    assert actions == [("cancel", None, [])]


def test_standalone_sta_real_clr_event_binding():
    pytest.importorskip("clr", reason="pythonnet 未安装，跳过真实 .NET 事件绑定测试")
    try:
        System, F, _D = screen_snip_native._load()
    except Exception as exc:
        pytest.skip(f"System.Windows.Forms 加载失败：{exc}")

    assert hasattr(System, "EventHandler")
    assert hasattr(System.Threading, "Thread")
    assert hasattr(System.Threading, "ThreadStart")
    assert hasattr(System.Threading.ApartmentState, "STA")
    assert hasattr(F, "FormClosedEventHandler")
    assert hasattr(F.Application, "Run")

    form = F.Form()
    try:
        form.Shown += System.EventHandler(lambda _s, _e: None)
        form.FormClosed += F.FormClosedEventHandler(lambda _s, _e: None)
    finally:
        form.Dispose()


def test_pil_image_to_bitmap_roundtrip_and_pixel_accuracy():
    pytest.importorskip("clr", reason="pythonnet 未安装，跳过 PIL→Bitmap 像素精度测试")
    try:
        screen_snip_native._load()
    except Exception as exc:
        pytest.skip(f"System.Drawing 加载失败：{exc}")

    # 奇数宽度 (17x9) 验证 4 字节行对齐 stride 与 RGB/BGR 通道顺序
    img = Image.new("RGB", (17, 9), (10, 20, 30))
    img.putpixel((0, 0), (200, 100, 30))
    img.putpixel((16, 0), (15, 220, 90))
    img.putpixel((8, 4), (77, 88, 199))
    img.putpixel((16, 8), (240, 12, 180))

    bitmap = screen_snip_native.pil_image_to_bitmap(img)
    try:
        assert bitmap.Width == 17 and bitmap.Height == 9
        for x, y, expected in (
            (0, 0, (200, 100, 30)),
            (16, 0, (15, 220, 90)),
            (8, 4, (77, 88, 199)),
            (16, 8, (240, 12, 180)),
            (5, 5, (10, 20, 30)),
        ):
            c = bitmap.GetPixel(x, y)
            assert (c.R, c.G, c.B) == expected
    finally:
        bitmap.Dispose()

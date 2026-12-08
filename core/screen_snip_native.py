from __future__ import annotations

import ctypes
import logging
import math
import sys
import threading
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

logger = logging.getLogger(__name__)

__all__ = [
    "clamp",
    "normalize_rect",
    "pil_image_to_bitmap",
    "png_bytes_to_bitmap",
    "prewarm_runtime",
    "resolve_dpi_scale",
    "compute_selection_handles",
    "hit_test_selection",
    "apply_selection_drag",
    "compute_toolbar_layout",
    "compute_subtoolbar_layout",
    "hit_test_toolbar",
    "compute_arrow_polygon",
    "SnipOverlayNative",
]

_System = None
_F = None
_D = None
_PREWARM_LOCK = threading.Lock()
_PREWARM_STARTED = False


def prewarm_runtime() -> None:
    """在后台线程静默预热 pythonnet / WinForms，消除分离模式下首次截图冷加载延迟。"""
    global _PREWARM_STARTED
    if sys.platform != "win32":
        return
    with _PREWARM_LOCK:
        if _PREWARM_STARTED:
            return
        _PREWARM_STARTED = True

    def _worker() -> None:
        try:
            _load()
        except Exception:
            logger.debug("预热原生截图 CLR 运行时失败（不影响后续按需加载）", exc_info=True)

    threading.Thread(
        target=_worker,
        daemon=True,
        name="snip-clr-prewarm",
    ).start()


def _load():
    global _System, _F, _D
    if _System is not None and _F is not None and _D is not None:
        return _System, _F, _D
    import clr

    clr.AddReference("System")
    clr.AddReference("System.Windows.Forms")
    clr.AddReference("System.Drawing")
    import System
    import System.Drawing as D
    import System.Windows.Forms as F

    _System, _F, _D = System, F, D
    return _System, _F, _D


def clamp(v, lo, hi):
    """把 ``v`` 夹紧到闭区间 ``[lo, hi]``。"""
    if v < lo:
        return lo
    if v > hi:
        return hi
    return v


def normalize_rect(x0, y0, x1, y1, max_w, max_h):
    left = clamp(min(x0, x1), 0, max_w)
    top = clamp(min(y0, y1), 0, max_h)
    right = clamp(max(x0, x1), 0, max_w)
    bottom = clamp(max(y0, y1), 0, max_h)
    w = right - left
    h = bottom - top
    if w <= 0 or h <= 0:
        return None
    return (left, top, w, h)


def _clamp_point_to_rect(
    x: int, y: int, rect: Optional[Tuple[int, int, int, int]]
) -> Tuple[int, int]:
    if not rect:
        return int(x), int(y)
    rx, ry, rw, rh = rect
    return (
        int(clamp(x, rx, rx + max(0, rw - 1))),
        int(clamp(y, ry, ry + max(0, rh - 1))),
    )


def _normalize_rect_in_bounds(
    x0: int, y0: int, x1: int, y1: int, bounds: Optional[Tuple[int, int, int, int]]
) -> Optional[Tuple[int, int, int, int]]:
    if bounds:
        bx, by, bw, bh = bounds
        left = int(clamp(min(x0, x1), bx, bx + bw))
        top = int(clamp(min(y0, y1), by, by + bh))
        right = int(clamp(max(x0, x1), bx, bx + bw))
        bottom = int(clamp(max(y0, y1), by, by + bh))
    else:
        left = int(min(x0, x1))
        top = int(min(y0, y1))
        right = int(max(x0, x1))
        bottom = int(max(y0, y1))
    w = right - left
    h = bottom - top
    if w <= 0 or h <= 0:
        return None
    return (left, top, w, h)


def resolve_dpi_scale(
    hwnd: Optional[int] = None,
    graphics: Any = None,
    fallback_dpi: float = 96.0,
) -> float:
    """获取真实物理 DPI 缩放倍率（1.0–3.0）。

    .NET Framework 4.x WinForms 在 pythonnet 下未走 WinForms PerMonitorV2
    manifest 时，``Form.DeviceDpi`` 恒返回 96，即使进程已调用
    ``SetProcessDpiAwarenessContext(PER_MONITOR_AWARE_V2)``。因此优先通过
    Win32 API（光标所在显示器 → 窗口 DPI → 系统 DPI → Graphics.DpiX）读取
    真实物理 DPI，避免高分屏上工具栏与字体按 96 DPI 缩成一团。
    """
    dpi = 0.0
    if sys.platform == "win32":
        try:
            user32 = ctypes.windll.user32

            class _POINT(ctypes.Structure):
                _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

            user32.GetCursorPos.argtypes = (ctypes.POINTER(_POINT),)
            user32.GetCursorPos.restype = ctypes.c_bool
            user32.MonitorFromPoint.argtypes = (_POINT, ctypes.c_uint)
            user32.MonitorFromPoint.restype = ctypes.c_void_p

            pt = _POINT()
            if user32.GetCursorPos(ctypes.byref(pt)):
                hmon = user32.MonitorFromPoint(pt, 2)  # MONITOR_DEFAULTTONEAREST
                if hmon:
                    shcore = ctypes.windll.shcore
                    shcore.GetDpiForMonitor.argtypes = (
                        ctypes.c_void_p,
                        ctypes.c_int,
                        ctypes.POINTER(ctypes.c_uint),
                        ctypes.POINTER(ctypes.c_uint),
                    )
                    shcore.GetDpiForMonitor.restype = ctypes.c_long
                    dx, dy = ctypes.c_uint(0), ctypes.c_uint(0)
                    if shcore.GetDpiForMonitor(hmon, 0, ctypes.byref(dx), ctypes.byref(dy)) == 0:
                        if dx.value >= 96:
                            dpi = float(dx.value)
        except Exception:
            pass

        if dpi < 96.0 and hwnd:
            try:
                user32 = ctypes.windll.user32
                user32.GetDpiForWindow.argtypes = (ctypes.c_void_p,)
                user32.GetDpiForWindow.restype = ctypes.c_uint
                val = int(user32.GetDpiForWindow(ctypes.c_void_p(int(hwnd))))
                if val >= 96:
                    dpi = float(val)
            except Exception:
                pass

        if dpi < 96.0:
            try:
                user32 = ctypes.windll.user32
                user32.GetDpiForSystem.argtypes = ()
                user32.GetDpiForSystem.restype = ctypes.c_uint
                val = int(user32.GetDpiForSystem())
                if val >= 96:
                    dpi = float(val)
            except Exception:
                pass

    if dpi < 96.0 and graphics is not None:
        try:
            val = float(getattr(graphics, "DpiX", 0.0) or 0.0)
            if val >= 96.0:
                dpi = val
        except Exception:
            pass

    if dpi < 96.0:
        try:
            dpi = float(fallback_dpi or 96.0)
        except (TypeError, ValueError):
            dpi = 96.0

    return clamp(dpi / 96.0, 1.0, 3.0)


def pil_image_to_bitmap(image):
    """PIL.Image → ``System.Drawing.Bitmap``（LockBits + ctypes.memmove 零压缩直写）。"""
    _System, _F, D = _load()
    img = image if getattr(image, "mode", None) == "RGB" else image.convert("RGB")
    w, h = img.size
    if w <= 0 or h <= 0:
        raise ValueError("截图尺寸无效")
    stride = (w * 3 + 3) & ~3
    raw = img.tobytes("raw", "BGR", stride, 1)

    bmp = D.Bitmap(w, h, D.Imaging.PixelFormat.Format24bppRgb)
    try:
        rect = D.Rectangle(0, 0, w, h)
        data = bmp.LockBits(
            rect,
            D.Imaging.ImageLockMode.WriteOnly,
            D.Imaging.PixelFormat.Format24bppRgb,
        )
        try:
            scan0 = data.Scan0.ToInt64()
            dst_stride = int(data.Stride)
            if dst_stride == stride:
                ctypes.memmove(scan0, raw, len(raw))
            else:
                src_buf = (ctypes.c_ubyte * len(raw)).from_buffer_copy(raw)
                src_base = ctypes.addressof(src_buf)
                copy_bytes = min(stride, abs(dst_stride))
                for row in range(h):
                    ctypes.memmove(
                        scan0 + row * dst_stride,
                        src_base + row * stride,
                        copy_bytes,
                    )
        finally:
            bmp.UnlockBits(data)
        return bmp
    except Exception:
        bmp.Dispose()
        raise


def png_bytes_to_bitmap(png_bytes):
    """PNG/BMP 字节 → ``System.Drawing.Bitmap``（Marshal.Copy + MemoryStream 中转）。

    GDI+ 要求源流在 Bitmap 整个生命周期内保持打开；这里从流解码后再复制一份
    独立像素并立即释放流与原位图，使返回的位图不悬挂任何流引用（否则流被 GC
    后 DrawImage 会抛"GDI+ 中发生一般性错误"）。
    """
    _System, _F, D = _load()
    raw = bytes(png_bytes or b"")
    if not raw:
        raise ValueError("图片字节为空")
    net_arr = _System.Array.CreateInstance(_System.Byte, len(raw))
    c_buf = (ctypes.c_char * len(raw)).from_buffer_copy(raw)
    _System.Runtime.InteropServices.Marshal.Copy(
        _System.IntPtr(ctypes.addressof(c_buf)),
        net_arr,
        0,
        len(raw),
    )
    ms = _System.IO.MemoryStream(net_arr)
    try:
        decoded = D.Bitmap(ms)
        try:
            return D.Bitmap(decoded)
        finally:
            decoded.Dispose()
    finally:
        ms.Dispose()


_HANDLE_NAMES = ("nw", "n", "ne", "e", "se", "s", "sw", "w")
_ANNOTATION_MODES = ("rect", "ellipse", "arrow", "pen", "mosaic", "text")

# 微信截图标准 6 色（红/黄/蓝/绿/黑/白）
_DEFAULT_PEN_COLORS = (
    (250, 81, 81),
    (255, 195, 0),
    (16, 174, 255),
    (7, 193, 96),
    (31, 35, 41),
    (255, 255, 255),
)

# 3 档粗细/字号预设（逻辑像素基准，渲染时乘以 DPI 缩放）
_STROKE_WIDTH_LEVELS = (2.0, 3.5, 6.0)
_MOSAIC_LEVELS = ((8.0, 12.0), (12.0, 20.0), (16.0, 28.0))  # (block, radius)
_TEXT_SIZE_LEVELS = (16.0, 22.0, 30.0)

# 微信绿 / 微信红 / 图标深灰
_WECHAT_GREEN = (7, 193, 96)
_WECHAT_RED = (250, 81, 81)


def compute_selection_handles(
    sel: Optional[Tuple[int, int, int, int]],
) -> Dict[str, Tuple[int, int]]:
    """计算选区 8 个拖拽控制点的中心坐标。"""
    if not sel:
        return {}
    x, y, w, h = sel
    mx = x + w // 2
    my = y + h // 2
    r = x + w
    b = y + h
    return {
        "nw": (x, y),
        "n": (mx, y),
        "ne": (r, y),
        "e": (r, my),
        "se": (r, b),
        "s": (mx, b),
        "sw": (x, b),
        "w": (x, my),
    }


def hit_test_selection(
    x: int,
    y: int,
    sel: Optional[Tuple[int, int, int, int]],
    handle_radius: int = 8,
) -> Optional[str]:
    """命中测试选区：优先命中 8 个缩放控制点，其次选区内部返回 ``'move'``。"""
    if not sel:
        return None
    r_sq = handle_radius * handle_radius
    handles = compute_selection_handles(sel)
    for key in _HANDLE_NAMES:
        hx, hy = handles[key]
        dx = x - hx
        dy = y - hy
        if dx * dx + dy * dy <= r_sq:
            return key
    sx, sy, sw, sh = sel
    if sx <= x <= sx + sw and sy <= y <= sy + sh:
        return "move"
    return None


def apply_selection_drag(
    drag_kind: str,
    orig_sel: Tuple[int, int, int, int],
    start_pt: Tuple[int, int],
    cur_pt: Tuple[int, int],
    max_w: int,
    max_h: int,
    min_sel: int = 8,
) -> Tuple[int, int, int, int]:
    """根据拖拽类型更新选区，保证不超出画布且保持最小尺寸。"""
    ox, oy, ow, oh = orig_sel
    dx = cur_pt[0] - start_pt[0]
    dy = cur_pt[1] - start_pt[1]

    if drag_kind == "move":
        nx = clamp(ox + dx, 0, max(0, max_w - ow))
        ny = clamp(oy + dy, 0, max(0, max_h - oh))
        return (int(nx), int(ny), int(ow), int(oh))

    left = ox
    top = oy
    right = ox + ow
    bottom = oy + oh

    if "w" in drag_kind:
        left = clamp(ox + dx, 0, right - min_sel)
    if "e" in drag_kind:
        right = clamp((ox + ow) + dx, left + min_sel, max_w)
    if "n" in drag_kind:
        top = clamp(oy + dy, 0, bottom - min_sel)
    if "s" in drag_kind:
        bottom = clamp((oy + oh) + dy, top + min_sel, max_h)

    return (int(left), int(top), int(right - left), int(bottom - top))


def compute_arrow_polygon(
    start: Tuple[float, float],
    end: Tuple[float, float],
    width: float = 3.0,
) -> List[Tuple[float, float]]:
    """计算微信风格的渐宽实心箭头 7 点多边形（GDI+ 与 PIL 共用，确保预览与落盘一致）。"""
    x0, y0 = float(start[0]), float(start[1])
    x1, y1 = float(end[0]), float(end[1])
    dx = x1 - x0
    dy = y1 - y0
    length = math.hypot(dx, dy)
    if length < 2.0:
        return []
    ux = dx / length
    uy = dy / length
    nx = -uy
    ny = ux

    w = max(1.5, float(width))
    head_len = clamp(length * 0.36, w * 3.0, max(w * 5.4, 24.0))
    if head_len > length * 0.72:
        head_len = length * 0.72
    head_hw = max(w * 1.45, head_len * 0.42)
    neck_hw = max(1.2, w * 0.56)
    tail_hw = max(0.7, w * 0.22)

    bx = x1 - ux * head_len
    by = y1 - uy * head_len
    return [
        (x0 + nx * tail_hw, y0 + ny * tail_hw),
        (bx + nx * neck_hw, by + ny * neck_hw),
        (bx + nx * head_hw, by + ny * head_hw),
        (x1, y1),
        (bx - nx * head_hw, by - ny * head_hw),
        (bx - nx * neck_hw, by - ny * neck_hw),
        (x0 - nx * tail_hw, y0 - ny * tail_hw),
    ]


def _rect_contains(rect: Tuple[int, int, int, int], x: int, y: int) -> bool:
    rx, ry, rw, rh = rect
    return rx <= x < rx + rw and ry <= y < ry + rh


def compute_toolbar_layout(
    sel: Optional[Tuple[int, int, int, int]],
    client_w: int,
    client_h: int,
    *,
    scale: float = 1.0,
    pen_colors: Sequence[Tuple[int, int, int]] = _DEFAULT_PEN_COLORS,
) -> Tuple[Optional[Tuple[int, int, int, int]], List[Dict[str, Any]]]:
    """计算微信风格浅色图标主工具栏的矩形与各按钮坐标（DPI 自适应）。

    仅保留 8 个核心按钮：矩形、椭圆、箭头、画笔、马赛克、文字 | 取消(×)、完成(✓)。
    """
    del pen_colors  # 保留参数签名兼容；颜色选项位于次级浮动栏
    if not sel or client_w <= 0 or client_h <= 0:
        return None, []

    s = clamp(float(scale or 1.0), 1.0, 3.0)
    pad_x = max(8, round(10 * s))
    pad_y = max(5, round(6 * s))
    item_w = max(32, round(36 * s))
    item_h = max(30, round(34 * s))
    bar_h = item_h + pad_y * 2
    gap_item = max(2, round(4 * s))
    div_w = max(9, round(11 * s))

    specs: List[Dict[str, Any]] = [
        {"id": "rect", "kind": "tool", "action": "rect", "label": "", "tooltip": "矩形", "icon": "rect", "w": item_w},
        {"id": "ellipse", "kind": "tool", "action": "ellipse", "label": "", "tooltip": "椭圆", "icon": "ellipse", "w": item_w},
        {"id": "arrow", "kind": "tool", "action": "arrow", "label": "", "tooltip": "箭头", "icon": "arrow", "w": item_w},
        {"id": "pen", "kind": "tool", "action": "pen", "label": "", "tooltip": "画笔", "icon": "pen", "w": item_w},
        {"id": "mosaic", "kind": "tool", "action": "mosaic", "label": "", "tooltip": "马赛克", "icon": "mosaic", "w": item_w},
        {"id": "text", "kind": "tool", "action": "text", "label": "", "tooltip": "文字", "icon": "text", "w": item_w},
        {"id": "div-1", "kind": "divider", "action": "", "label": "", "tooltip": "", "icon": "", "w": div_w},
        {"id": "cancel", "kind": "cancel", "action": "cancel", "label": "", "tooltip": "退出截图 (Esc)", "icon": "cancel", "w": item_w},
        {"id": "send", "kind": "primary", "action": "send", "label": "", "tooltip": "发到输入框 (Enter)", "icon": "send", "w": item_w},
    ]

    content_w = sum(int(sp["w"]) for sp in specs) + gap_item * max(0, len(specs) - 1)
    bar_w = content_w + pad_x * 2

    sx, sy, sw, sh = sel
    gap_bar = round(10 * s)
    margin = round(6 * s)

    tx = sx + sw - bar_w
    ty = sy + sh + gap_bar
    if ty + bar_h > client_h - margin:
        above_y = sy - bar_h - gap_bar
        if above_y >= margin:
            ty = above_y
        else:
            ty = sy + sh - bar_h - gap_bar
            tx = sx + sw - bar_w - gap_bar

    tx = int(clamp(tx, margin, max(margin, client_w - bar_w - margin)))
    ty = int(clamp(ty, margin, max(margin, client_h - bar_h - margin)))
    toolbar_rect = (tx, ty, bar_w, bar_h)

    items: List[Dict[str, Any]] = []
    cx = tx + pad_x
    cy = ty + pad_y
    for sp in specs:
        w = int(sp["w"])
        items.append(
            {
                "id": sp["id"],
                "kind": sp["kind"],
                "action": sp["action"],
                "label": sp["label"],
                "tooltip": sp["tooltip"],
                "icon": sp["icon"],
                "color": None,
                "rect": (cx, cy, w, item_h),
            }
        )
        cx += w + gap_item

    return toolbar_rect, items


def compute_subtoolbar_layout(
    toolbar_rect: Optional[Tuple[int, int, int, int]],
    mode: str,
    client_w: int,
    client_h: int,
    *,
    scale: float = 1.0,
    pen_colors: Sequence[Tuple[int, int, int]] = _DEFAULT_PEN_COLORS,
) -> Tuple[Optional[Tuple[int, int, int, int]], List[Dict[str, Any]]]:
    """计算微信风格次级选项栏（粗细/字号 + 颜色）坐标。仅在标注模式激活时显示。"""
    if not toolbar_rect or mode not in _ANNOTATION_MODES or client_w <= 0 or client_h <= 0:
        return None, []

    s = clamp(float(scale or 1.0), 1.0, 3.0)
    pad_x = max(8, round(10 * s))
    pad_y = max(5, round(6 * s))
    item_h = max(24, round(28 * s))
    bar_h = item_h + pad_y * 2
    gap_item = max(2, round(4 * s))
    div_w = max(9, round(11 * s))

    specs: List[Dict[str, Any]] = [
        {"id": "size-0", "kind": "size", "action": "size", "level": 0, "color": None, "w": round(24 * s)},
        {"id": "size-1", "kind": "size", "action": "size", "level": 1, "color": None, "w": round(24 * s)},
        {"id": "size-2", "kind": "size", "action": "size", "level": 2, "color": None, "w": round(24 * s)},
    ]
    if mode != "mosaic":
        specs.append(
            {"id": "sub-div", "kind": "divider", "action": "", "level": None, "color": None, "w": div_w}
        )
        for idx, color in enumerate(pen_colors):
            specs.append(
                {
                    "id": f"color-{idx}",
                    "kind": "color",
                    "action": "color",
                    "level": None,
                    "color": tuple(color),
                    "w": round(24 * s),
                }
            )

    content_w = sum(int(sp["w"]) for sp in specs) + gap_item * max(0, len(specs) - 1)
    bar_w = content_w + pad_x * 2

    bx, by, _bw, bh = toolbar_rect
    gap_sub = round(6 * s)
    margin = round(6 * s)

    sx = bx
    sy = by + bh + gap_sub
    if sy + bar_h > client_h - margin:
        sy = by - bar_h - gap_sub
    sx = int(clamp(sx, margin, max(margin, client_w - bar_w - margin)))
    sy = int(clamp(sy, margin, max(margin, client_h - bar_h - margin)))
    sub_rect = (sx, sy, bar_w, bar_h)

    items: List[Dict[str, Any]] = []
    cx = sx + pad_x
    cy = sy + pad_y
    for sp in specs:
        w = int(sp["w"])
        items.append(
            {
                "id": sp["id"],
                "kind": sp["kind"],
                "action": sp["action"],
                "level": sp["level"],
                "color": sp["color"],
                "rect": (cx, cy, w, item_h),
            }
        )
        cx += w + gap_item

    return sub_rect, items


def hit_test_toolbar(
    x: int,
    y: int,
    toolbar_rect: Optional[Tuple[int, int, int, int]],
    items: Sequence[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """命中测试浮动工具栏，忽略分割线并返回命中的交互项。"""
    if not toolbar_rect or not _rect_contains(toolbar_rect, x, y):
        return None
    for item in items:
        if item.get("kind") == "divider":
            continue
        rect = item.get("rect")
        if rect and _rect_contains(rect, x, y):
            return item
    return None


class SnipOverlayNative:

    ACCEPTS_PIL_IMAGE = True
    MIN_SEL = 8

    PEN_WIDTH = 3
    PEN_COLORS = list(_DEFAULT_PEN_COLORS)

    def __init__(self, png_bytes, on_action, *, source_image=None):
        self._png_bytes = png_bytes
        self._source_image = source_image
        self._on_action = on_action
        self._form = None
        self._frame = None
        self._dark = None
        self._border_pen = None
        self._border_shadow_pen = None
        self._font = None
        self._badge_font = None
        self._tooltip_font = None
        self._dpi_scale = 1.0
        self._client_w = 0
        self._client_h = 0
        self._sel = None
        self._anchor = None
        self._toolbar_visible = False
        self._drag_kind = None
        self._drag_start = None
        self._drag_orig_sel = None
        self._pressed_item_id = None
        self._hover_item_id = None
        self._hover_handle = None
        self._mode = "select"
        self._pen_color = _DEFAULT_PEN_COLORS[0]
        self._size_level = 1  # 0=细/小, 1=中, 2=粗/大
        self._strokes: List[Dict[str, Any]] = []
        self._current_stroke: Optional[Dict[str, Any]] = None
        self._text_box = None
        self._text_box_font = None
        self._text_pos: Optional[Tuple[int, int]] = None
        self._closed = False
        self._lock = threading.Lock()
        self._standalone_mode = False
        self._pending_action = None
        self._action_dispatched = False

    def _dispatch_action_once(self, action, rect, strokes):
        with self._lock:
            if self._action_dispatched:
                return
            self._action_dispatched = True
        try:
            self._on_action(action, rect, strokes)
        except Exception:
            logger.exception("截图动作回调失败: %s", action)

    @property
    def closed(self) -> bool:
        """蒙版是否已关闭（供宿主做重复调用保护）。"""
        return self._closed

    def show(self, invoker=None) -> bool:
        """创建并显示原生截图蒙版；支持宿主 GUI 线程 invoker 或独立 STA 线程。"""
        if invoker is not None:
            def _create():
                self._build_form(show_now=True)

            try:
                _System, F, _D = _load()
                invoker.Invoke(F.MethodInvoker(_create))
                return True
            except Exception:
                logger.exception("创建原生截图蒙版失败")
                return False

        self._standalone_mode = True
        ready = threading.Event()
        started = [False]
        error_box: Dict[str, Any] = {"exc": None}

        try:
            _System, F, _D = _load()
        except Exception:
            logger.exception("加载原生截图蒙版运行时失败")
            return False

        def _run_standalone():
            try:
                form = self._build_form(show_now=False)

                def _on_shown(_sender, _args):
                    started[0] = True
                    try:
                        form.TopMost = True
                        form.Activate()
                        form.Focus()
                    except Exception:
                        pass
                    if sys.platform == "win32":
                        try:
                            hwnd = int(form.Handle.ToInt64())
                            if hwnd:
                                user32 = ctypes.windll.user32
                                user32.SetForegroundWindow.argtypes = (ctypes.c_void_p,)
                                user32.SetForegroundWindow.restype = ctypes.c_bool
                                user32.SetForegroundWindow(ctypes.c_void_p(hwnd))
                        except Exception:
                            pass
                    ready.set()

                def _on_form_closed(_sender, _args):
                    self._close()

                form.Shown += _System.EventHandler(_on_shown)
                form.FormClosed += F.FormClosedEventHandler(_on_form_closed)
                F.Application.Run(form)
            except Exception as exc:
                error_box["exc"] = exc
                logger.exception("独立 STA 原生截图蒙版运行失败")
                ready.set()
            finally:
                ready.set()
                self._close()
                if started[0]:
                    pending = self._pending_action or ("cancel", None, [])
                    self._dispatch_action_once(*pending)

        try:
            thread = _System.Threading.Thread(_System.Threading.ThreadStart(_run_standalone))
            thread.SetApartmentState(_System.Threading.ApartmentState.STA)
            thread.IsBackground = True
            thread.Start()
        except Exception:
            logger.exception("启动独立 STA 原生截图线程失败")
            return False

        ready.wait(timeout=5.0)
        if error_box["exc"] is not None or not started[0]:
            self._close()
            return False
        return True

    def _init_gdi_resources(self, dpi_scale: float):
        _System, _F, D = _load()
        s = clamp(float(dpi_scale or 1.0), 1.0, 3.0)
        self._dpi_scale = s
        if self._frame is None:
            if self._source_image is not None:
                self._frame = pil_image_to_bitmap(self._source_image)
                self._source_image = None
            elif self._png_bytes:
                self._frame = png_bytes_to_bitmap(self._png_bytes)
        self._dark = D.SolidBrush(D.Color.FromArgb(110, 0, 0, 0))
        self._border_shadow_pen = D.Pen(
            D.Color.FromArgb(75, 0, 0, 0), max(3.0, 3.0 * s)
        )
        self._border_pen = D.Pen(
            D.Color.FromArgb(255, *_WECHAT_GREEN), max(1.5, 2.0 * s)
        )
        px_unit = D.GraphicsUnit.Pixel
        self._font = D.Font(
            "Microsoft YaHei UI", float(max(13, round(13.5 * s))), D.FontStyle.Regular, px_unit
        )
        self._badge_font = D.Font(
            "Microsoft YaHei UI", float(max(12, round(12.5 * s))), D.FontStyle.Regular, px_unit
        )
        self._tooltip_font = D.Font(
            "Microsoft YaHei UI", float(max(12, round(12.0 * s))), D.FontStyle.Regular, px_unit
        )

    def _build_form(self, *, show_now: bool = True):
        _System, F, D = _load()
        from core.screen_snip import get_virtual_screen_rect

        vx, vy, vw, vh = get_virtual_screen_rect()

        form = F.Form()
        form.FormBorderStyle = getattr(F.FormBorderStyle, "None")
        form.TopMost = True
        form.ShowInTaskbar = False
        form.StartPosition = F.FormStartPosition.Manual
        form.Location = D.Point(vx, vy)
        form.Size = D.Size(vw, vh)
        form.KeyPreview = True
        form.Cursor = F.Cursors.Cross
        form.BackColor = D.Color.Black
        form.SetStyle(
            F.ControlStyles.OptimizedDoubleBuffer
            | F.ControlStyles.AllPaintingInWmPaint
            | F.ControlStyles.UserPaint,
            True,
        )

        hwnd = 0
        try:
            hwnd = int(form.Handle.ToInt64())
        except Exception:
            hwnd = 0
        g_probe = None
        try:
            g_probe = form.CreateGraphics()
            dpi_scale = resolve_dpi_scale(
                hwnd=hwnd,
                graphics=g_probe,
                fallback_dpi=float(getattr(form, "DeviceDpi", 96) or 96),
            )
        finally:
            if g_probe is not None:
                try:
                    g_probe.Dispose()
                except Exception:
                    pass

        self._client_w = vw
        self._client_h = vh
        self._init_gdi_resources(dpi_scale)

        form.Paint += F.PaintEventHandler(self._on_paint)
        form.MouseDown += F.MouseEventHandler(self._on_mouse_down)
        form.MouseMove += F.MouseEventHandler(self._on_mouse_move)
        form.MouseUp += F.MouseEventHandler(self._on_mouse_up)
        form.KeyDown += F.KeyEventHandler(self._on_key_down)

        self._form = form
        if show_now:
            form.Show()
            form.Activate()
            form.Focus()
        return form

    def _get_toolbar_layout(
        self, client_w: Optional[int] = None, client_h: Optional[int] = None
    ) -> Tuple[Optional[Tuple[int, int, int, int]], List[Dict[str, Any]]]:
        if not self._toolbar_visible or self._sel is None:
            return None, []
        cw = client_w or self._client_w
        ch = client_h or self._client_h
        if (cw <= 0 or ch <= 0) and self._form is not None:
            cw = int(self._form.ClientSize.Width)
            ch = int(self._form.ClientSize.Height)
        return compute_toolbar_layout(
            self._sel,
            cw,
            ch,
            scale=self._dpi_scale,
            pen_colors=self.PEN_COLORS,
        )

    def _get_subtoolbar_layout(
        self,
        toolbar_rect: Optional[Tuple[int, int, int, int]],
        client_w: Optional[int] = None,
        client_h: Optional[int] = None,
    ) -> Tuple[Optional[Tuple[int, int, int, int]], List[Dict[str, Any]]]:
        if not toolbar_rect or self._mode not in _ANNOTATION_MODES:
            return None, []
        cw = client_w or self._client_w
        ch = client_h or self._client_h
        if (cw <= 0 or ch <= 0) and self._form is not None:
            cw = int(self._form.ClientSize.Width)
            ch = int(self._form.ClientSize.Height)
        return compute_subtoolbar_layout(
            toolbar_rect,
            self._mode,
            cw,
            ch,
            scale=self._dpi_scale,
            pen_colors=self.PEN_COLORS,
        )

    def _hit_test_all_toolbars(
        self, x: int, y: int
    ) -> Tuple[Optional[Dict[str, Any]], bool]:
        """同时测试主工具栏与次级选项栏，返回 ``(命中项, 是否落在任意栏内)``。"""
        toolbar_rect, items = self._get_toolbar_layout()
        in_main = bool(toolbar_rect and _rect_contains(toolbar_rect, x, y))
        if in_main:
            return hit_test_toolbar(x, y, toolbar_rect, items), True
        sub_rect, sub_items = self._get_subtoolbar_layout(toolbar_rect)
        in_sub = bool(sub_rect and _rect_contains(sub_rect, x, y))
        if in_sub:
            return hit_test_toolbar(x, y, sub_rect, sub_items), True
        return None, False

    def _current_stroke_width(self) -> int:
        idx = int(clamp(self._size_level, 0, len(_STROKE_WIDTH_LEVELS) - 1))
        if idx == 1 and self._dpi_scale == 1.0:
            return self.PEN_WIDTH
        return max(2, int(round(_STROKE_WIDTH_LEVELS[idx] * self._dpi_scale)))

    def _current_mosaic_params(self) -> Tuple[int, int]:
        idx = int(clamp(self._size_level, 0, len(_MOSAIC_LEVELS) - 1))
        base_block, base_radius = _MOSAIC_LEVELS[idx]
        return (
            max(6, int(round(base_block * self._dpi_scale))),
            max(8, int(round(base_radius * self._dpi_scale))),
        )

    def _current_text_size(self) -> int:
        idx = int(clamp(self._size_level, 0, len(_TEXT_SIZE_LEVELS) - 1))
        return max(14, int(round(_TEXT_SIZE_LEVELS[idx] * self._dpi_scale)))

    def _set_pen_color(self, color):
        self._pen_color = tuple(color)
        self._sync_active_text_box_style()
        if self._form is not None:
            self._form.Invalidate()

    def _set_size_level(self, level: int):
        self._size_level = int(clamp(level, 0, 2))
        self._sync_active_text_box_style()
        if self._form is not None:
            self._form.Invalidate()

    def _set_tool_mode(self, mode: str):
        self._commit_text_box()
        self._mode = "select" if self._mode == mode else mode
        if self._form is not None:
            self._form.Invalidate()

    def _toggle_pen_mode(self):
        self._set_tool_mode("pen")

    def _clear_strokes(self):
        self._discard_text_box()
        self._strokes = []
        self._current_stroke = None
        if self._form is not None:
            self._form.Invalidate()

    def _undo_stroke(self):
        if self._text_box is not None:
            self._discard_text_box()
            return
        if self._strokes:
            self._strokes.pop()
            self._current_stroke = None
            if self._form is not None:
                self._form.Invalidate()

    # ------------------------------------------------------------------
    # 标注创建与更新（pen / rect / ellipse / arrow / mosaic / text）
    # ------------------------------------------------------------------

    def _start_stroke(self, x, y):
        px, py = _clamp_point_to_rect(x, y, self._sel)
        self._current_stroke = {
            "kind": "pen",
            "color": self._pen_color,
            "width": self._current_stroke_width(),
            "points": [(px, py)],
        }
        self._strokes.append(self._current_stroke)

    def _extend_stroke(self, x, y):
        if self._current_stroke is None:
            return
        px, py = _clamp_point_to_rect(x, y, self._sel)
        kind = self._current_stroke.get("kind", "pen")
        if kind == "pen":
            self._current_stroke["points"].append((px, py))
        elif kind in ("rect", "ellipse"):
            ax, ay = self._current_stroke["_anchor"]
            rect = _normalize_rect_in_bounds(ax, ay, px, py, self._sel)
            self._current_stroke["rect"] = rect
        elif kind == "arrow":
            self._current_stroke["end"] = (px, py)
        elif kind == "mosaic":
            pts = self._current_stroke["points"]
            prev = pts[-1] if pts else (px, py)
            pts.append((px, py))
            self._rasterize_mosaic_segment(self._current_stroke, prev, (px, py))

    def _end_stroke(self):
        st = self._current_stroke
        self._current_stroke = None
        if st is None:
            return
        kind = st.get("kind", "pen")
        st.pop("_anchor", None)
        if kind in ("rect", "ellipse"):
            rect = st.get("rect")
            if not rect or rect[2] < 2 or rect[3] < 2:
                if st in self._strokes:
                    self._strokes.remove(st)
        elif kind == "arrow":
            sx, sy = st["start"]
            ex, ey = st["end"]
            if math.hypot(ex - sx, ey - sy) < 4.0:
                if st in self._strokes:
                    self._strokes.remove(st)
        elif kind == "mosaic":
            if not st.get("cells") and len(st.get("points", [])) < 1:
                if st in self._strokes:
                    self._strokes.remove(st)

    def _start_annotation(self, x: int, y: int) -> None:
        px, py = _clamp_point_to_rect(x, y, self._sel)
        mode = self._mode
        if mode == "pen":
            self._start_stroke(px, py)
            return
        if mode in ("rect", "ellipse"):
            self._current_stroke = {
                "kind": mode,
                "color": self._pen_color,
                "width": self._current_stroke_width(),
                "rect": None,
                "_anchor": (px, py),
            }
            self._strokes.append(self._current_stroke)
            return
        if mode == "arrow":
            self._current_stroke = {
                "kind": "arrow",
                "color": self._pen_color,
                "width": self._current_stroke_width(),
                "start": (px, py),
                "end": (px, py),
            }
            self._strokes.append(self._current_stroke)
            return
        if mode == "mosaic":
            block, radius = self._current_mosaic_params()
            st: Dict[str, Any] = {
                "kind": "mosaic",
                "block": block,
                "radius": radius,
                "points": [(px, py)],
                "cells": [],
                "_cell_set": set(),
            }
            self._current_stroke = st
            self._strokes.append(st)
            self._rasterize_mosaic_segment(st, (px, py), (px, py))

    def _sample_frame_rgb(self, x: int, y: int) -> Tuple[int, int, int]:
        frame = self._frame
        if frame is None:
            return (128, 128, 128)
        fw = int(frame.Width)
        fh = int(frame.Height)
        if fw <= 0 or fh <= 0:
            return (128, 128, 128)
        sx = int(clamp(x, 0, fw - 1))
        sy = int(clamp(y, 0, fh - 1))
        c = frame.GetPixel(sx, sy)
        return (int(c.R), int(c.G), int(c.B))

    def _rasterize_mosaic_segment(
        self,
        stroke: Dict[str, Any],
        p0: Tuple[int, int],
        p1: Tuple[int, int],
    ) -> None:
        block = max(4, int(stroke.get("block", 12)))
        radius = max(block // 2, int(stroke.get("radius", 18)))
        cell_set: Set[Tuple[int, int]] = stroke.setdefault("_cell_set", set())
        cells: List[Tuple[int, int, int, int, int]] = stroke.setdefault("cells", [])

        x0, y0 = p0
        x1, y1 = p1
        dist = math.hypot(x1 - x0, y1 - y0)
        steps = max(1, int(math.ceil(dist / max(2.0, block * 0.5))))
        r_sq = radius * radius

        sel = self._sel
        for i in range(steps + 1):
            t = i / steps
            cx = x0 + (x1 - x0) * t
            cy = y0 + (y1 - y0) * t
            gx0 = int(math.floor((cx - radius) / block))
            gx1 = int(math.floor((cx + radius) / block))
            gy0 = int(math.floor((cy - radius) / block))
            gy1 = int(math.floor((cy + radius) / block))
            for gx in range(gx0, gx1 + 1):
                cell_x = gx * block
                center_x = cell_x + block * 0.5
                dx = center_x - cx
                if dx * dx > r_sq:
                    continue
                for gy in range(gy0, gy1 + 1):
                    if (gx, gy) in cell_set:
                        continue
                    cell_y = gy * block
                    center_y = cell_y + block * 0.5
                    dy = center_y - cy
                    if dx * dx + dy * dy > r_sq:
                        continue
                    if sel is not None:
                        sx, sy, sw, sh = sel
                        if cell_x + block <= sx or cell_x >= sx + sw:
                            continue
                        if cell_y + block <= sy or cell_y >= sy + sh:
                            continue
                    cell_set.add((gx, gy))
                    rgb = self._sample_frame_rgb(int(center_x), int(center_y))
                    cells.append((cell_x, cell_y, rgb[0], rgb[1], rgb[2]))

    # ------------------------------------------------------------------
    # 行内文字输入（WinForms TextBox，原生支持中文输入法 IME）
    # ------------------------------------------------------------------

    def _open_text_box(self, x: int, y: int) -> None:
        self._commit_text_box()
        if self._form is None or self._sel is None:
            return
        _System, F, D = _load()
        sx, sy, sw, sh = self._sel
        px = int(clamp(x, sx + 2, max(sx + 2, sx + sw - 40)))
        py = int(clamp(y, sy + 2, max(sy + 2, sy + sh - 28)))
        self._text_pos = (px, py)

        tb = F.TextBox()
        tb.Multiline = True
        tb.WordWrap = False
        tb.AcceptsReturn = True
        tb.BorderStyle = F.BorderStyle.FixedSingle
        tb.Location = D.Point(px, py)

        self._text_box = tb
        self._sync_active_text_box_style()
        tb.TextChanged += _System.EventHandler(self._on_text_box_changed)
        tb.KeyDown += F.KeyEventHandler(self._on_text_box_key_down)

        self._form.Controls.Add(tb)
        tb.BringToFront()
        tb.Focus()

    def _sync_active_text_box_style(self) -> None:
        tb = self._text_box
        if tb is None:
            return
        _System, _F, D = _load()
        font_px = self._current_text_size()
        old_font = self._text_box_font
        new_font = D.Font(
            "Microsoft YaHei UI", float(font_px), D.FontStyle.Regular, D.GraphicsUnit.Pixel
        )
        tb.Font = new_font
        self._text_box_font = new_font
        if old_font is not None:
            try:
                old_font.Dispose()
            except Exception:
                pass

        r, g, b = self._pen_color
        tb.ForeColor = D.Color.FromArgb(255, r, g, b)
        # 白色字使用深色输入底框，其余深/彩色字使用纯白输入底框，保证编辑态高对比可读
        luminance = 0.299 * r + 0.587 * g + 0.114 * b
        tb.BackColor = (
            D.Color.FromArgb(255, 28, 32, 40)
            if luminance > 210
            else D.Color.FromArgb(255, 255, 255, 255)
        )
        self._resize_text_box()

    def _resize_text_box(self) -> None:
        tb = self._text_box
        if tb is None or self._sel is None or self._text_pos is None:
            return
        _System, F, D = _load()
        sx, sy, sw, sh = self._sel
        px, py = self._text_pos
        max_w = max(48, (sx + sw) - px - 2)
        max_h = max(28, (sy + sh) - py - 2)
        sample = (tb.Text or " ") + "  "
        flags = F.TextFormatFlags.NoPrefix | F.TextFormatFlags.NoPadding
        measured = F.TextRenderer.MeasureText(sample, tb.Font, D.Size(max_w, 0), flags)
        min_w = max(60, int(round(90 * self._dpi_scale)))
        min_h = max(26, int(round(self._current_text_size() * 1.45)) + 8)
        w = int(clamp(measured.Width + 16, min_w, max_w))
        h = int(clamp(measured.Height + 12, min_h, max_h))
        tb.Size = D.Size(w, h)

    def _on_text_box_changed(self, sender, e) -> None:
        self._resize_text_box()

    def _on_text_box_key_down(self, sender, e) -> None:
        _System, F, _D = _load()
        ctrl = (e.Modifiers & F.Keys.Control) == F.Keys.Control
        if e.KeyCode == F.Keys.Escape:
            e.SuppressKeyPress = True
            e.Handled = True
            self._discard_text_box()
        elif ctrl and e.KeyCode == F.Keys.Enter:
            e.SuppressKeyPress = True
            e.Handled = True
            self._commit_text_box()

    def _commit_text_box(self) -> None:
        tb = self._text_box
        if tb is None:
            return
        text = str(tb.Text or "").rstrip("\r\n")
        pos = self._text_pos
        font_px = self._current_text_size()
        color = self._pen_color
        self._discard_text_box()
        if text.strip() and pos is not None:
            self._strokes.append(
                {
                    "kind": "text",
                    "color": color,
                    "size": font_px,
                    "pos": (int(pos[0]), int(pos[1])),
                    "text": text.replace("\r\n", "\n"),
                }
            )
            if self._form is not None:
                self._form.Invalidate()

    def _discard_text_box(self) -> None:
        tb = self._text_box
        self._text_box = None
        self._text_pos = None
        if tb is not None:
            try:
                if self._form is not None:
                    self._form.Controls.Remove(tb)
            except Exception:
                pass
            try:
                tb.Dispose()
            except Exception:
                pass
        if self._text_box_font is not None:
            try:
                self._text_box_font.Dispose()
            except Exception:
                pass
            self._text_box_font = None
        if self._form is not None:
            try:
                self._form.Focus()
                self._form.Invalidate()
            except Exception:
                pass

    def _export_strokes(self) -> List[Dict[str, Any]]:
        """导出干净的标注列表（剥离内部辅助字段，供 PIL 合成落盘）。"""
        exported: List[Dict[str, Any]] = []
        for st in self._strokes:
            clean = {k: v for k, v in st.items() if not str(k).startswith("_")}
            exported.append(clean)
        return exported

    # ------------------------------------------------------------------
    # GDI+ 形状与 ClearType 文本绘制辅助
    # ------------------------------------------------------------------

    @staticmethod
    def _rounded_rect_path(D, x: float, y: float, w: float, h: float, radius: float):
        path = D.Drawing2D.GraphicsPath()
        r = min(float(radius), float(w) / 2.0, float(h) / 2.0)
        if r <= 0.5 or w <= 1.0 or h <= 1.0:
            path.AddRectangle(D.RectangleF(float(x), float(y), float(w), float(h)))
            return path
        d = r * 2.0
        fx, fy, fw, fh = float(x), float(y), float(w), float(h)
        path.AddArc(fx, fy, d, d, 180.0, 90.0)
        path.AddArc(fx + fw - d, fy, d, d, 270.0, 90.0)
        path.AddArc(fx + fw - d, fy + fh - d, d, d, 0.0, 90.0)
        path.AddArc(fx, fy + fh - d, d, d, 90.0, 90.0)
        path.CloseFigure()
        return path

    def _fill_round_rect(
        self, g, D, x: float, y: float, w: float, h: float, radius: float, color
    ) -> None:
        path = self._rounded_rect_path(D, x, y, w, h, radius)
        brush = D.SolidBrush(color)
        try:
            g.FillPath(brush, path)
        finally:
            brush.Dispose()
            path.Dispose()

    def _draw_round_rect(
        self,
        g,
        D,
        x: float,
        y: float,
        w: float,
        h: float,
        radius: float,
        color,
        width: float = 1.0,
    ) -> None:
        path = self._rounded_rect_path(D, x, y, w, h, radius)
        pen = D.Pen(color, float(width))
        try:
            g.DrawPath(pen, path)
        finally:
            pen.Dispose()
            path.Dispose()

    @staticmethod
    def _measure_crisp_text(g, F, D, text: str, font) -> Tuple[int, int]:
        del F
        sf = D.StringFormat(D.StringFormat.GenericTypographic)
        sf.FormatFlags = sf.FormatFlags | D.StringFormatFlags.MeasureTrailingSpaces
        try:
            sz = g.MeasureString(text, font, 10000, sf)
            return max(1, int(math.ceil(float(sz.Width)))), max(1, int(math.ceil(float(sz.Height))))
        finally:
            sf.Dispose()

    @staticmethod
    def _draw_crisp_text(
        g,
        F,
        D,
        text: str,
        font,
        x: float,
        y: float,
        w: float,
        h: float,
        color,
        *,
        center_h: bool = True,
        center_v: bool = True,
        multiline: bool = False,
    ) -> None:
        del F
        old_hint = g.TextRenderingHint
        old_offset = g.PixelOffsetMode
        g.TextRenderingHint = D.Text.TextRenderingHint.ClearTypeGridFit
        g.PixelOffsetMode = D.Drawing2D.PixelOffsetMode.Default
        sf = D.StringFormat(D.StringFormat.GenericTypographic)
        if not multiline:
            sf.FormatFlags = sf.FormatFlags | D.StringFormatFlags.NoWrap
            sf.Alignment = D.StringAlignment.Center if center_h else D.StringAlignment.Near
            sf.LineAlignment = D.StringAlignment.Center if center_v else D.StringAlignment.Near
        else:
            sf.Alignment = D.StringAlignment.Near
            sf.LineAlignment = D.StringAlignment.Near
        brush = D.SolidBrush(D.Color.FromArgb(255, color.R, color.G, color.B))
        try:
            rect = D.RectangleF(float(x), float(y), max(1.0, float(w)), max(1.0, float(h)))
            g.DrawString(text, font, brush, rect, sf)
        finally:
            brush.Dispose()
            sf.Dispose()
            g.TextRenderingHint = old_hint
            g.PixelOffsetMode = old_offset

    # ------------------------------------------------------------------
    # 主绘制管线
    # ------------------------------------------------------------------

    def _on_paint(self, sender, e):
        _System, F, D = _load()
        g = e.Graphics
        if self._frame is None:
            return
        g.SmoothingMode = D.Drawing2D.SmoothingMode.AntiAlias
        g.PixelOffsetMode = D.Drawing2D.PixelOffsetMode.HighQuality
        g.TextRenderingHint = D.Text.TextRenderingHint.ClearTypeGridFit

        g.DrawImageUnscaled(self._frame, 0, 0)
        cw = int(sender.ClientSize.Width)
        ch = int(sender.ClientSize.Height)
        self._client_w = cw
        self._client_h = ch

        if self._sel is None:
            g.FillRectangle(self._dark, sender.ClientRectangle)
            self._draw_hint_capsule(g, F, D, cw)
        else:
            self._draw_strokes(g, F, D)
            self._draw_selection(g, F, D, cw, ch)

        if self._toolbar_visible and self._sel is not None:
            self._draw_toolbar(g, F, D, cw, ch)

    def _draw_hint_capsule(self, g, F, D, cw: int) -> None:
        s = self._dpi_scale
        hint = "拖动框选截图区域  ·  Enter 发送  ·  Esc 取消"
        tw, th = self._measure_crisp_text(g, F, D, hint, self._font)
        dot_d = 7.0 * s
        pad_x = 16.0 * s
        gap = 8.0 * s
        pill_w = pad_x * 2.0 + dot_d + gap + float(tw)
        pill_h = max(34.0 * s, float(th) + 14.0 * s)
        px = max(8.0, (float(cw) - pill_w) / 2.0)
        py = 32.0 * s

        self._fill_round_rect(
            g, D, px, py + 4.0 * s, pill_w, pill_h, pill_h / 2.0, D.Color.FromArgb(65, 0, 0, 0)
        )
        self._fill_round_rect(
            g, D, px, py, pill_w, pill_h, pill_h / 2.0, D.Color.FromArgb(236, 26, 28, 34)
        )
        self._draw_round_rect(
            g, D, px, py, pill_w, pill_h, pill_h / 2.0, D.Color.FromArgb(40, 255, 255, 255), 1.0 * s
        )

        dot_x = px + pad_x
        dot_y = py + (pill_h - dot_d) / 2.0
        dot_brush = D.SolidBrush(D.Color.FromArgb(255, *_WECHAT_GREEN))
        try:
            g.FillEllipse(dot_brush, float(dot_x), float(dot_y), float(dot_d), float(dot_d))
        finally:
            dot_brush.Dispose()

        text_x = dot_x + dot_d + gap
        self._draw_crisp_text(
            g,
            F,
            D,
            hint,
            self._font,
            text_x,
            py,
            float(tw) + 4.0,
            pill_h,
            D.Color.FromArgb(255, 245, 247, 250),
            center_h=False,
            center_v=True,
        )

    def _draw_selection(self, g, F, D, cw: int, ch: int) -> None:
        s = self._dpi_scale
        x, y, w, h = self._sel
        if y > 0:
            g.FillRectangle(self._dark, 0, 0, cw, y)
        if x > 0:
            g.FillRectangle(self._dark, 0, y, x, h)
        if x + w < cw:
            g.FillRectangle(self._dark, x + w, y, cw - (x + w), h)
        if y + h < ch:
            g.FillRectangle(self._dark, 0, y + h, cw, ch - (y + h))

        # 微信绿选区精描边（关闭平滑保证像素级锐利）
        old_mode = g.SmoothingMode
        g.SmoothingMode = getattr(D.Drawing2D.SmoothingMode, "None")
        g.DrawRectangle(self._border_shadow_pen, x, y, w, h)
        g.DrawRectangle(self._border_pen, x, y, w, h)
        g.SmoothingMode = old_mode

        # 8 个拖拽控制点（微信绿圆点 + 白芯描边）
        if self._toolbar_visible and self._drag_kind is None and self._mode == "select":
            handles = compute_selection_handles(self._sel)
            fill_brush = D.SolidBrush(D.Color.FromArgb(255, *_WECHAT_GREEN))
            ring_pen = D.Pen(D.Color.White, max(1.2, 1.4 * s))
            try:
                for key, (hx, hy) in handles.items():
                    r = (4.2 if key == self._hover_handle else 3.2) * s
                    g.FillEllipse(
                        fill_brush,
                        float(hx - r),
                        float(hy - r),
                        float(r * 2.0),
                        float(r * 2.0),
                    )
                    g.DrawEllipse(
                        ring_pen,
                        float(hx - r),
                        float(hy - r),
                        float(r * 2.0),
                        float(r * 2.0),
                    )
            finally:
                fill_brush.Dispose()
                ring_pen.Dispose()

        # 清晰尺寸标注胶囊（ClearType）
        label = "%d × %d" % (w, h)
        tw, th = self._measure_crisp_text(g, F, D, label, self._badge_font)
        pad_x = 10.0 * s
        pill_w = float(tw) + pad_x * 2.0
        pill_h = max(24.0 * s, float(th) + 6.0 * s)
        lx = clamp(float(x), 6.0 * s, max(6.0 * s, float(cw) - pill_w - 6.0 * s))
        ly = float(y) - pill_h - 6.0 * s
        if ly < 6.0 * s:
            lx = clamp(float(x) + 8.0 * s, 6.0 * s, max(6.0 * s, float(cw) - pill_w - 6.0 * s))
            ly = float(y) + 8.0 * s

        self._fill_round_rect(
            g, D, lx, ly, pill_w, pill_h, 5.0 * s, D.Color.FromArgb(224, 24, 26, 32)
        )
        self._draw_crisp_text(
            g,
            F,
            D,
            label,
            self._badge_font,
            lx,
            ly,
            pill_w,
            pill_h,
            D.Color.FromArgb(255, 248, 250, 252),
            center_h=True,
            center_v=True,
        )

    def _draw_strokes(self, g, F, D) -> None:
        if not self._strokes:
            return
        state = g.Save()
        try:
            if self._sel is not None:
                sx, sy, sw, sh = self._sel
                g.SetClip(D.Rectangle(int(sx), int(sy), int(sw), int(sh)))
            for stroke in self._strokes:
                kind = stroke.get("kind", "pen")
                if kind == "pen":
                    points = stroke.get("points") or []
                    if len(points) < 2:
                        continue
                    c = stroke["color"]
                    pen = D.Pen(D.Color.FromArgb(255, c[0], c[1], c[2]), float(stroke["width"]))
                    try:
                        pen.StartCap = D.Drawing2D.LineCap.Round
                        pen.EndCap = D.Drawing2D.LineCap.Round
                        pen.LineJoin = D.Drawing2D.LineJoin.Round
                        g.DrawLines(pen, [D.PointF(float(px), float(py)) for px, py in points])
                    finally:
                        pen.Dispose()
                elif kind == "rect":
                    rect = stroke.get("rect")
                    if not rect:
                        continue
                    c = stroke["color"]
                    pen = D.Pen(D.Color.FromArgb(255, c[0], c[1], c[2]), float(stroke["width"]))
                    try:
                        pen.LineJoin = D.Drawing2D.LineJoin.Miter
                        g.DrawRectangle(
                            pen, float(rect[0]), float(rect[1]), float(rect[2]), float(rect[3])
                        )
                    finally:
                        pen.Dispose()
                elif kind == "ellipse":
                    rect = stroke.get("rect")
                    if not rect:
                        continue
                    c = stroke["color"]
                    pen = D.Pen(D.Color.FromArgb(255, c[0], c[1], c[2]), float(stroke["width"]))
                    try:
                        g.DrawEllipse(
                            pen, float(rect[0]), float(rect[1]), float(rect[2]), float(rect[3])
                        )
                    finally:
                        pen.Dispose()
                elif kind == "arrow":
                    poly = compute_arrow_polygon(
                        stroke["start"], stroke["end"], float(stroke["width"])
                    )
                    if len(poly) < 3:
                        continue
                    c = stroke["color"]
                    brush = D.SolidBrush(D.Color.FromArgb(255, c[0], c[1], c[2]))
                    try:
                        g.FillPolygon(brush, [D.PointF(float(px), float(py)) for px, py in poly])
                    finally:
                        brush.Dispose()
                elif kind == "mosaic":
                    block = max(4, int(stroke.get("block", 12)))
                    old_smooth = g.SmoothingMode
                    g.SmoothingMode = getattr(D.Drawing2D.SmoothingMode, "None")
                    try:
                        for cell in stroke.get("cells") or ():
                            cx, cy, r, gv, b = cell
                            brush = D.SolidBrush(D.Color.FromArgb(255, r, gv, b))
                            try:
                                g.FillRectangle(brush, int(cx), int(cy), block, block)
                            finally:
                                brush.Dispose()
                    finally:
                        g.SmoothingMode = old_smooth
                elif kind == "text":
                    text = str(stroke.get("text") or "")
                    if not text:
                        continue
                    px, py = stroke["pos"]
                    c = stroke["color"]
                    font_px = max(12, int(stroke.get("size", 20)))
                    tfont = D.Font(
                        "Microsoft YaHei UI",
                        float(font_px),
                        D.FontStyle.Regular,
                        D.GraphicsUnit.Pixel,
                    )
                    try:
                        max_w = 2000
                        max_h = 2000
                        if self._sel is not None:
                            max_w = max(20, (self._sel[0] + self._sel[2]) - int(px))
                            max_h = max(20, (self._sel[1] + self._sel[3]) - int(py))
                        self._draw_crisp_text(
                            g,
                            F,
                            D,
                            text,
                            tfont,
                            float(px),
                            float(py),
                            float(max_w),
                            float(max_h),
                            D.Color.FromArgb(255, c[0], c[1], c[2]),
                            center_h=False,
                            center_v=False,
                            multiline=True,
                        )
                    finally:
                        tfont.Dispose()
        finally:
            g.Restore(state)

    def _draw_light_card(self, g, D, x: int, y: int, w: int, h: int, radius: float) -> None:
        """绘制微信风格浅色悬浮白底卡片（多层柔和投影 + 白底 + 浅灰 1px 边框）。"""
        s = self._dpi_scale
        for offset_y, expand, alpha in (
            (5.0 * s, 3.5 * s, 14),
            (2.5 * s, 1.8 * s, 22),
            (1.0 * s, 0.5 * s, 28),
        ):
            self._fill_round_rect(
                g,
                D,
                float(x) - expand,
                float(y) + offset_y,
                float(w) + expand * 2.0,
                float(h) + expand * 0.6,
                radius + expand * 0.5,
                D.Color.FromArgb(alpha, 0, 0, 0),
            )
        self._fill_round_rect(
            g, D, float(x), float(y), float(w), float(h), radius, D.Color.FromArgb(250, 252, 252, 253)
        )
        self._draw_round_rect(
            g,
            D,
            float(x),
            float(y),
            float(w),
            float(h),
            radius,
            D.Color.FromArgb(34, 0, 0, 0),
            max(1.0, 1.0 * s),
        )

    def _draw_toolbar(self, g, F, D, cw: int, ch: int) -> None:
        toolbar_rect, items = self._get_toolbar_layout(cw, ch)
        if not toolbar_rect:
            return
        s = self._dpi_scale
        bx, by, bw, bh = toolbar_rect
        self._draw_light_card(g, D, bx, by, bw, bh, 8.0 * s)

        hovered_item = None
        for item in items:
            ix, iy, iw, ih = item["rect"]
            kind = item["kind"]
            item_id = item["id"]
            hovered = item_id == self._hover_item_id
            if hovered and item.get("tooltip"):
                hovered_item = item

            if kind == "divider":
                line_x = float(ix) + float(iw) / 2.0
                div_pen = D.Pen(D.Color.FromArgb(255, 226, 228, 232), max(1.0, 1.0 * s))
                try:
                    g.DrawLine(
                        div_pen,
                        line_x,
                        float(iy) + 6.0 * s,
                        line_x,
                        float(iy + ih) - 6.0 * s,
                    )
                finally:
                    div_pen.Dispose()
                continue

            active = kind == "tool" and self._mode == item["action"]
            if active:
                self._fill_round_rect(
                    g,
                    D,
                    float(ix),
                    float(iy),
                    float(iw),
                    float(ih),
                    6.0 * s,
                    D.Color.FromArgb(32, *_WECHAT_GREEN),
                )
            elif hovered:
                hover_bg = (
                    D.Color.FromArgb(28, *_WECHAT_RED)
                    if kind == "cancel"
                    else (
                        D.Color.FromArgb(28, *_WECHAT_GREEN)
                        if kind == "primary"
                        else D.Color.FromArgb(255, 236, 238, 241)
                    )
                )
                self._fill_round_rect(
                    g, D, float(ix), float(iy), float(iw), float(ih), 6.0 * s, hover_bg
                )

            if kind == "cancel":
                fg_color = D.Color.FromArgb(255, *_WECHAT_RED)
                stroke_w = max(1.6, 1.9 * s)
            elif kind == "primary":
                fg_color = D.Color.FromArgb(255, *_WECHAT_GREEN)
                stroke_w = max(1.8, 2.2 * s)
            elif active:
                fg_color = D.Color.FromArgb(255, *_WECHAT_GREEN)
                stroke_w = max(1.5, 1.7 * s)
            else:
                fg_color = D.Color.FromArgb(255, 51, 51, 51)
                stroke_w = max(1.4, 1.6 * s)

            icon_sz = 17.0 * s
            self._draw_icon(
                g,
                D,
                item["icon"],
                float(ix) + float(iw) / 2.0,
                float(iy) + float(ih) / 2.0,
                icon_sz,
                fg_color,
                stroke_w,
            )

        sub_rect, sub_items = self._get_subtoolbar_layout(toolbar_rect, cw, ch)
        if sub_rect and sub_items:
            self._draw_subtoolbar(g, D, sub_rect, sub_items)

        if hovered_item is not None:
            self._draw_tooltip(g, F, D, hovered_item, toolbar_rect, sub_rect, cw, ch)

    def _draw_subtoolbar(
        self,
        g,
        D,
        sub_rect: Tuple[int, int, int, int],
        sub_items: Sequence[Dict[str, Any]],
    ) -> None:
        s = self._dpi_scale
        sx, sy, sw, sh = sub_rect
        self._draw_light_card(g, D, sx, sy, sw, sh, 7.0 * s)

        for item in sub_items:
            ix, iy, iw, ih = item["rect"]
            kind = item["kind"]
            hovered = item["id"] == self._hover_item_id

            if kind == "divider":
                line_x = float(ix) + float(iw) / 2.0
                div_pen = D.Pen(D.Color.FromArgb(255, 226, 228, 232), max(1.0, 1.0 * s))
                try:
                    g.DrawLine(
                        div_pen,
                        line_x,
                        float(iy) + 5.0 * s,
                        line_x,
                        float(iy + ih) - 5.0 * s,
                    )
                finally:
                    div_pen.Dispose()
                continue

            cx = float(ix) + float(iw) / 2.0
            cy = float(iy) + float(ih) / 2.0

            if kind == "size":
                level = int(item["level"])
                selected = level == self._size_level
                if hovered and not selected:
                    self._fill_round_rect(
                        g,
                        D,
                        float(ix),
                        float(iy),
                        float(iw),
                        float(ih),
                        5.0 * s,
                        D.Color.FromArgb(255, 236, 238, 241),
                    )
                dot_d = (5.0, 8.5, 12.5)[level] * s
                dot_color = (
                    D.Color.FromArgb(255, *_WECHAT_GREEN)
                    if selected
                    else D.Color.FromArgb(255, 110, 118, 129)
                )
                brush = D.SolidBrush(dot_color)
                try:
                    g.FillEllipse(brush, cx - dot_d / 2.0, cy - dot_d / 2.0, dot_d, dot_d)
                finally:
                    brush.Dispose()
                continue

            if kind == "color":
                color = item["color"]
                selected = tuple(color) == tuple(self._pen_color)
                sq = (15.0 if (selected or hovered) else 13.5) * s
                rx = cx - sq / 2.0
                ry = cy - sq / 2.0
                self._fill_round_rect(
                    g, D, rx, ry, sq, sq, 3.0 * s, D.Color.FromArgb(255, color[0], color[1], color[2])
                )
                # 白色块补浅灰描边，避免在白底上隐身
                border_col = (
                    D.Color.FromArgb(255, 180, 186, 194)
                    if (color[0] > 235 and color[1] > 235 and color[2] > 235)
                    else D.Color.FromArgb(40, 0, 0, 0)
                )
                self._draw_round_rect(g, D, rx, ry, sq, sq, 3.0 * s, border_col, max(1.0, 1.0 * s))
                if selected:
                    pad = 2.5 * s
                    self._draw_round_rect(
                        g,
                        D,
                        rx - pad,
                        ry - pad,
                        sq + pad * 2.0,
                        sq + pad * 2.0,
                        4.5 * s,
                        D.Color.FromArgb(255, *_WECHAT_GREEN),
                        max(1.5, 1.7 * s),
                    )

    def _draw_tooltip(
        self,
        g,
        F,
        D,
        item: Dict[str, Any],
        toolbar_rect: Tuple[int, int, int, int],
        sub_rect: Optional[Tuple[int, int, int, int]],
        cw: int,
        ch: int,
    ) -> None:
        tip = str(item.get("tooltip") or "")
        if not tip:
            return
        s = self._dpi_scale
        tw, th = self._measure_crisp_text(g, F, D, tip, self._tooltip_font)
        pad_x = 8.0 * s
        pill_w = float(tw) + pad_x * 2.0
        pill_h = max(24.0 * s, float(th) + 8.0 * s)

        ix, iy, iw, _ih = item["rect"]
        bx, by, _bw, bh = toolbar_rect
        tx = clamp(
            float(ix) + float(iw) / 2.0 - pill_w / 2.0,
            6.0 * s,
            max(6.0 * s, float(cw) - pill_w - 6.0 * s),
        )
        # 若次级栏在主栏下方，提示放主栏上方；否则放下方
        sub_below = sub_rect is not None and sub_rect[1] >= by
        if sub_below:
            ty = float(by) - pill_h - 6.0 * s
            if ty < 6.0 * s:
                ty = float(sub_rect[1] + sub_rect[3]) + 6.0 * s
        else:
            ty = float(by + bh) + 6.0 * s
            if ty + pill_h > float(ch) - 6.0 * s:
                ty = float(by) - pill_h - 6.0 * s

        self._fill_round_rect(
            g, D, tx, ty, pill_w, pill_h, 5.0 * s, D.Color.FromArgb(232, 30, 34, 42)
        )
        self._draw_crisp_text(
            g,
            F,
            D,
            tip,
            self._tooltip_font,
            tx,
            ty,
            pill_w,
            pill_h,
            D.Color.FromArgb(255, 248, 250, 252),
            center_h=True,
            center_v=True,
        )

    @staticmethod
    def _draw_icon(
        g, D, name: str, cx: float, cy: float, size: float, color, width: float
    ) -> None:
        r = size / 2.0
        pen = D.Pen(color, float(width))
        pen.StartCap = D.Drawing2D.LineCap.Round
        pen.EndCap = D.Drawing2D.LineCap.Round
        pen.LineJoin = D.Drawing2D.LineJoin.Round
        try:
            if name == "rect":
                path = SnipOverlayNative._rounded_rect_path(
                    D, cx - r * 0.85, cy - r * 0.72, r * 1.70, r * 1.44, r * 0.18
                )
                try:
                    g.DrawPath(pen, path)
                finally:
                    path.Dispose()
            elif name == "ellipse":
                g.DrawEllipse(pen, cx - r * 0.84, cy - r * 0.84, r * 1.68, r * 1.68)
            elif name == "arrow":
                # 微信风格 ↗ 箭头
                x0, y0 = cx - r * 0.68, cy + r * 0.68
                x1, y1 = cx + r * 0.68, cy - r * 0.68
                g.DrawLine(pen, x0, y0, x1, y1)
                g.DrawLine(pen, x1, y1, x1 - r * 0.72, y1)
                g.DrawLine(pen, x1, y1, x1, y1 + r * 0.72)
            elif name == "pen":
                # 微信风格斜放铅笔轮廓
                pts = [
                    D.PointF(cx - r * 0.72, cy + r * 0.72),
                    D.PointF(cx - r * 0.56, cy + r * 0.14),
                    D.PointF(cx + r * 0.36, cy - r * 0.76),
                    D.PointF(cx + r * 0.76, cy - r * 0.36),
                    D.PointF(cx - r * 0.14, cy + r * 0.56),
                ]
                g.DrawPolygon(pen, pts)
                g.DrawLine(pen, cx + r * 0.12, cy - r * 0.52, cx + r * 0.52, cy - r * 0.12)
            elif name == "mosaic":
                # 微信风格方框棋盘格马赛克图标
                box_x = cx - r * 0.78
                box_y = cy - r * 0.78
                box_s = r * 1.56
                path = SnipOverlayNative._rounded_rect_path(D, box_x, box_y, box_s, box_s, r * 0.16)
                try:
                    g.DrawPath(pen, path)
                finally:
                    path.Dispose()
                grid = 3
                pad = box_s * 0.14
                cell = (box_s - pad * 2.0) / grid
                brush = D.SolidBrush(color)
                try:
                    for row in range(grid):
                        for col in range(grid):
                            if (row + col) % 2 == 0:
                                g.FillRectangle(
                                    brush,
                                    box_x + pad + col * cell,
                                    box_y + pad + row * cell,
                                    cell * 0.92,
                                    cell * 0.92,
                                )
                finally:
                    brush.Dispose()
            elif name == "text":
                # 微信风格方框内 T 图标
                box_x = cx - r * 0.78
                box_y = cy - r * 0.78
                box_s = r * 1.56
                path = SnipOverlayNative._rounded_rect_path(D, box_x, box_y, box_s, box_s, r * 0.16)
                try:
                    g.DrawPath(pen, path)
                finally:
                    path.Dispose()
                g.DrawLine(pen, cx - r * 0.42, cy - r * 0.36, cx + r * 0.42, cy - r * 0.36)
                g.DrawLine(pen, cx, cy - r * 0.36, cx, cy + r * 0.44)
            elif name == "cancel":
                g.DrawLine(pen, cx - r * 0.56, cy - r * 0.56, cx + r * 0.56, cy + r * 0.56)
                g.DrawLine(pen, cx + r * 0.56, cy - r * 0.56, cx - r * 0.56, cy + r * 0.56)
            elif name == "send":
                # 微信绿对勾 ✓
                g.DrawLine(pen, cx - r * 0.64, cy + r * 0.04, cx - r * 0.16, cy + r * 0.52)
                g.DrawLine(pen, cx - r * 0.16, cy + r * 0.52, cx + r * 0.68, cy - r * 0.48)
        finally:
            pen.Dispose()

    # ------------------------------------------------------------------
    # 光标与鼠标/键盘交互
    # ------------------------------------------------------------------

    def _update_cursor(self, form, x: int, y: int) -> None:
        _System, F, _D = _load()
        hit_item, in_bar = self._hit_test_all_toolbars(x, y)
        if in_bar:
            form.Cursor = F.Cursors.Hand if hit_item is not None else F.Cursors.Arrow
            return
        if self._mode == "text":
            if self._sel and _rect_contains(self._sel, x, y):
                form.Cursor = F.Cursors.IBeam
            else:
                form.Cursor = F.Cursors.Arrow
            return
        if self._mode in _ANNOTATION_MODES:
            form.Cursor = F.Cursors.Cross
            return
        hit = hit_test_selection(
            x, y, self._sel, handle_radius=max(8, round(9 * self._dpi_scale))
        )
        cursor_map = {
            "nw": F.Cursors.SizeNWSE,
            "se": F.Cursors.SizeNWSE,
            "ne": F.Cursors.SizeNESW,
            "sw": F.Cursors.SizeNESW,
            "n": F.Cursors.SizeNS,
            "s": F.Cursors.SizeNS,
            "e": F.Cursors.SizeWE,
            "w": F.Cursors.SizeWE,
            "move": F.Cursors.SizeAll,
        }
        form.Cursor = cursor_map.get(hit, F.Cursors.Cross)

    def _on_mouse_down(self, sender, e):
        _System, F, _D = _load()
        if e.Button == F.MouseButtons.Right:
            if self._text_box is not None:
                self._discard_text_box()
                return
            self._do_action("cancel")
            return
        if e.Button != F.MouseButtons.Left:
            return

        hit_item, in_bar = self._hit_test_all_toolbars(e.X, e.Y)
        if in_bar:
            if hit_item is not None:
                self._pressed_item_id = hit_item["id"]
            return

        if self._mode == "text":
            if self._sel and _rect_contains(self._sel, e.X, e.Y):
                self._open_text_box(e.X, e.Y)
            else:
                self._commit_text_box()
            return

        if self._mode in _ANNOTATION_MODES:
            self._commit_text_box()
            if self._sel and _rect_contains(self._sel, e.X, e.Y):
                self._start_annotation(e.X, e.Y)
                sender.Invalidate()
            return

        hit = hit_test_selection(
            e.X, e.Y, self._sel, handle_radius=max(8, round(9 * self._dpi_scale))
        )
        if hit is not None and self._sel is not None:
            self._drag_kind = hit
            self._drag_orig_sel = self._sel
            self._drag_start = (e.X, e.Y)
            self._toolbar_visible = False
            sender.Invalidate()
            return

        self._drag_kind = "new"
        self._anchor = (e.X, e.Y)
        self._sel = None
        self._toolbar_visible = False
        sender.Invalidate()

    def _on_mouse_move(self, sender, e):
        if self._pressed_item_id is not None:
            hit_item, _in_bar = self._hit_test_all_toolbars(e.X, e.Y)
            new_hover = hit_item["id"] if hit_item else None
            if new_hover != self._hover_item_id:
                self._hover_item_id = new_hover
                sender.Invalidate()
            return

        if self._mode in _ANNOTATION_MODES and self._current_stroke is not None:
            self._extend_stroke(e.X, e.Y)
            sender.Invalidate()
            return

        if self._drag_kind == "new" and self._anchor is not None:
            rect = normalize_rect(
                self._anchor[0],
                self._anchor[1],
                e.X,
                e.Y,
                sender.ClientSize.Width,
                sender.ClientSize.Height,
            )
            if rect != self._sel:
                self._sel = rect
                sender.Invalidate()
            return

        if (
            self._drag_kind is not None
            and self._drag_orig_sel is not None
            and self._drag_start is not None
        ):
            updated = apply_selection_drag(
                self._drag_kind,
                self._drag_orig_sel,
                self._drag_start,
                (e.X, e.Y),
                sender.ClientSize.Width,
                sender.ClientSize.Height,
                min_sel=self.MIN_SEL,
            )
            if updated != self._sel:
                self._sel = updated
                sender.Invalidate()
            return

        hit_item, in_bar = self._hit_test_all_toolbars(e.X, e.Y)
        new_hover_item = hit_item["id"] if hit_item else None
        hit_sel = (
            None
            if in_bar or self._mode in _ANNOTATION_MODES
            else hit_test_selection(
                e.X, e.Y, self._sel, handle_radius=max(8, round(9 * self._dpi_scale))
            )
        )
        new_hover_handle = hit_sel if hit_sel in _HANDLE_NAMES else None
        if new_hover_item != self._hover_item_id or new_hover_handle != self._hover_handle:
            self._hover_item_id = new_hover_item
            self._hover_handle = new_hover_handle
            sender.Invalidate()
        self._update_cursor(sender, e.X, e.Y)

    def _on_mouse_up(self, sender, e):
        if self._pressed_item_id is not None:
            pressed = self._pressed_item_id
            self._pressed_item_id = None
            hit_item, _in_bar = self._hit_test_all_toolbars(e.X, e.Y)
            if hit_item is not None and hit_item["id"] == pressed:
                action = hit_item["action"]
                if action == "color":
                    self._set_pen_color(hit_item["color"])
                elif action == "size":
                    self._set_size_level(int(hit_item["level"]))
                else:
                    self._do_action(action)
            else:
                sender.Invalidate()
            return

        if self._mode in _ANNOTATION_MODES and self._current_stroke is not None:
            self._end_stroke()
            sender.Invalidate()
            return

        if self._drag_kind == "new":
            if self._anchor is None:
                self._drag_kind = None
                return
            self._sel = normalize_rect(
                self._anchor[0],
                self._anchor[1],
                e.X,
                e.Y,
                sender.ClientSize.Width,
                sender.ClientSize.Height,
            )
            self._anchor = None
            self._drag_kind = None
            sel = self._sel
            if sel is None or sel[2] < self.MIN_SEL or sel[3] < self.MIN_SEL:
                self._sel = None
                self._toolbar_visible = False
            else:
                self._toolbar_visible = True
            sender.Invalidate()
            self._update_cursor(sender, e.X, e.Y)
            return

        if self._drag_kind is not None:
            self._drag_kind = None
            self._drag_orig_sel = None
            self._drag_start = None
            self._toolbar_visible = self._sel is not None
            sender.Invalidate()
            self._update_cursor(sender, e.X, e.Y)

    def _on_key_down(self, sender, e):
        _System, F, _D = _load()
        if self._text_box is not None:
            return
        ctrl = (e.Modifiers & F.Keys.Control) == F.Keys.Control
        if e.KeyCode == F.Keys.Escape:
            self._do_action("cancel")
        elif e.KeyCode == F.Keys.Enter and self._sel is not None:
            self._do_action("send")
        elif ctrl and e.KeyCode == F.Keys.Z:
            self._do_action("undo")
        elif ctrl and e.KeyCode == F.Keys.C and self._sel is not None:
            self._do_action("copy")
        elif ctrl and e.KeyCode == F.Keys.S and self._sel is not None:
            self._do_action("save")

    def _do_action(self, action):
        if action in _ANNOTATION_MODES:
            self._set_tool_mode(action)
            return
        if action == "undo":
            self._undo_stroke()
            return
        if action == "clear":
            self._clear_strokes()
            return
        if action != "cancel":
            self._commit_text_box()
        else:
            self._discard_text_box()
        rect = self._sel
        exported = self._export_strokes()
        if self._standalone_mode:
            self._pending_action = (action, rect, exported)
            self._close()
            return
        self._close()
        self._dispatch_action_once(action, rect, exported)

    def _close(self):
        """幂等关闭：加锁置位防重入，关窗容错，最后释放 GDI 资源。"""
        with self._lock:
            if self._closed:
                return
            self._closed = True
        self._discard_text_box()
        try:
            if self._form is not None:
                try:
                    self._form.Hide()
                except Exception:
                    pass
                self._form.Close()
        except Exception:
            logger.exception("关闭原生截图蒙版窗口失败")
        self._dispose_gdi()

    def _dispose_gdi(self):
        for attr in (
            "_frame",
            "_dark",
            "_border_pen",
            "_border_shadow_pen",
            "_font",
            "_badge_font",
            "_tooltip_font",
            "_text_box_font",
        ):
            obj = getattr(self, attr, None)
            if obj is None:
                continue
            try:
                obj.Dispose()
            except Exception:
                pass
            setattr(self, attr, None)

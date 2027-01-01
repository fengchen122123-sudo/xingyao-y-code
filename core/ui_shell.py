from __future__ import annotations

import ctypes
import logging
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from core.frameless import (
    _MONITORINFO,
    enable_native_window_behaviors,
    suppress_frame_border,
)

logger = logging.getLogger(__name__)

_MONITOR_DEFAULTTONEAREST = 2
_DEFAULT_WEBVIEW2_ARGS = (
    "--disable-background-timer-throttling "
    "--disable-renderer-backgrounding"
)


def _data_dir() -> Path:
    from core.data_paths import get_data_dir

    return get_data_dir()


def _base_dir() -> str:
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _app_title() -> str:
    return "星瑶Code · 星瑶"


def register_drop_listener(window, on_dropped_paths: Callable[[list], None]) -> None:
    """把系统拖放文件监听挂到页面 body 上，并在每次整页加载后自动重新挂载。

    pywebview 注入完整本地路径（pywebviewFullPath）依赖挂在 body 元素上的原生
    drop 监听。页面一旦整页刷新（前端产物自愈重载 / 手动刷新 / Vite HMR），旧
    document 的监听随 DOM 一起销毁，而 Python 侧 _dnd_state['num_listeners']
    仍 > 0，WebView2 继续放行系统拖放，但 drop 事件再也到不了 Python，前端等
    待路径推送超时后报「未获取到文件路径」。因此订阅 window.events.loaded：
    首次加载与每次重载后都会再次触发，重新挂载监听即可覆盖两种时机。
    """

    def _on_body_drop(event):
        files = (event or {}).get("dataTransfer", {}).get("files", []) or []
        items = [
            {
                "name": f.get("name") or os.path.basename(f.get("pywebviewFullPath") or ""),
                "path": f.get("pywebviewFullPath"),
            }
            for f in files
            if isinstance(f, dict) and f.get("pywebviewFullPath")
        ]
        if not items:
            return
        on_dropped_paths(items)

    # 同一份 document 的 body 节点 id 不变：loaded 若对同一次加载重复触发，
    # 跳过重复挂载，避免同一次 drop 被转发多次
    installed_node_id = {"id": None}

    def _install_on_loaded(*_args):
        try:
            body = window.dom.get_element("body")
            if not body:
                return
            node_id = getattr(body, "_node_id", None)
            if node_id and node_id == installed_node_id["id"]:
                return
            body.on("drop", _on_body_drop)
            installed_node_id["id"] = node_id
        except Exception:
            logger.warning("注册页面拖放监听失败", exc_info=True)

    window.events.loaded += _install_on_loaded


def _cursor_snap_vk() -> Optional[int]:
    if sys.platform != "win32":
        return None
    try:
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
        user32.MonitorFromPoint.restype = wintypes.HANDLE
        user32.GetMonitorInfoW.argtypes = [
            wintypes.HANDLE, ctypes.POINTER(_MONITORINFO),
        ]
        user32.GetMonitorInfoW.restype = wintypes.BOOL
        point = wintypes.POINT()
        if not user32.GetCursorPos(ctypes.byref(point)):
            return None
        monitor = user32.MonitorFromPoint(point, _MONITOR_DEFAULTTONEAREST)
        if not monitor:
            return None
        mi = _MONITORINFO()
        mi.cbSize = ctypes.sizeof(_MONITORINFO)
        if not user32.GetMonitorInfoW(monitor, ctypes.byref(mi)):
            return None
        if point.x <= mi.rcMonitor.left + 2:
            return 0x25
        if point.x >= mi.rcMonitor.right - 2:
            return 0x27
        if point.y <= mi.rcMonitor.top + 2:
            return 0x26
        return None
    except Exception:
        return None


def activate_window_for_pid(pid: int) -> bool:
    if sys.platform != "win32" or not pid:
        return False
    try:
        from ctypes import wintypes

        u32 = ctypes.windll.user32
        found = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def _cb(hwnd, _lparam):
            if not u32.IsWindowVisible(hwnd):
                return True
            proc_id = wintypes.DWORD()
            u32.GetWindowThreadProcessId(hwnd, ctypes.byref(proc_id))
            if proc_id.value == pid:
                length = u32.GetWindowTextLengthW(hwnd)
                if length > 0:
                    found.append(hwnd)
                    return False
            return True

        u32.EnumWindows(_cb, 0)
        if not found:
            return False
        hwnd = found[0]
        u32.ShowWindow(hwnd, 9)  # SW_RESTORE
        u32.SetForegroundWindow(hwnd)
        return True
    except Exception:
        return False


class UiShellHostApi:
    """独立前端子进程的极薄窗口壳：只暴露 9 个无边框窗口控制方法。

    点击关闭按钮仅销毁当前前端 WebView2 子进程释放内存；后端与系统托盘
    独立存活在宿主进程中，任务照常继续。
    """

    def __init__(self, window=None):
        self._window = window
        self._hwnd = 0
        self._browser_form = None
        self._frameless_maximized = False

    def attach_window(self, window) -> None:
        self._window = window
        if sys.platform == "win32":
            threading.Thread(
                target=self._init_win32_frameless,
                daemon=True,
                name="ui-shell-frameless-init",
            ).start()

    def _init_win32_frameless(self) -> None:
        title = getattr(self._window, "title", "") or _app_title()
        hwnd = 0
        for _ in range(150):
            hwnd = self._find_own_hwnd(title)
            if hwnd:
                break
            time.sleep(0.05)
        if not hwnd:
            return
        self._hwnd = hwnd
        self._apply_window_icon()
        try:
            import webview.platforms.winforms as wf

            uid = getattr(self._window, "uid", "master")
            for _ in range(60):
                form = wf.BrowserView.instances.get(uid)
                if form is not None and form.Handle is not None and form.Handle.ToInt32() != 0:
                    self._browser_form = form
                    enable_native_window_behaviors(form)
                    break
                time.sleep(0.05)
        except Exception:
            logger.debug("UI 壳初始化原生 frameless 行为失败", exc_info=True)
        try:
            suppress_frame_border(hwnd)
        except Exception:
            logger.debug("UI 壳隐藏 DWM 外框失败", exc_info=True)

    @staticmethod
    def _find_own_hwnd(title: str) -> int:
        from ctypes import wintypes

        u32 = ctypes.windll.user32
        pid = os.getpid()
        found = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def _callback(hwnd, _lparam):
            proc_id = wintypes.DWORD()
            u32.GetWindowThreadProcessId(hwnd, ctypes.byref(proc_id))
            if proc_id.value == pid:
                length = u32.GetWindowTextLengthW(hwnd)
                buf = ctypes.create_unicode_buffer(length + 1)
                u32.GetWindowTextW(hwnd, buf, length + 1)
                if buf.value == title:
                    found.append(hwnd)
                    return False
            return True

        u32.EnumWindows(_callback, 0)
        return found[0] if found else 0

    def _apply_window_icon(self) -> None:
        if not self._hwnd or sys.platform != "win32":
            return
        try:
            from ctypes import wintypes

            ico_path = os.path.join(_base_dir(), "assets", "ycode.ico")
            if not os.path.exists(ico_path):
                return
            u32 = ctypes.windll.user32
            u32.LoadImageW.restype = wintypes.HANDLE
            u32.LoadImageW.argtypes = [
                wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
                ctypes.c_int, ctypes.c_int, wintypes.UINT,
            ]
            big = u32.LoadImageW(None, ico_path, 1, 32, 32, 0x00000010)
            small = u32.LoadImageW(None, ico_path, 1, 16, 16, 0x00000010)
            if big:
                u32.SendMessageW(self._hwnd, 0x0080, 1, big)
                u32.DestroyIcon(big)
            if small:
                u32.SendMessageW(self._hwnd, 0x0080, 0, small)
                u32.DestroyIcon(small)
        except Exception:
            pass

    def _send_sys_command(self, sc_code: int) -> bool:
        if not self._hwnd or sys.platform != "win32":
            return False
        ctypes.windll.user32.SendMessageW(self._hwnd, 0x0112, sc_code, 0)
        return True

    def _is_window_zoomed(self) -> bool:
        if not self._hwnd or sys.platform != "win32":
            return False
        return bool(ctypes.windll.user32.IsZoomed(self._hwnd))

    def window_minimize(self) -> Dict[str, Any]:
        try:
            if self._send_sys_command(0xF020):
                return {"ok": True}
            if self._window is not None:
                self._window.minimize()
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def window_toggle_maximize(self) -> Dict[str, Any]:
        try:
            if self._window is None:
                return {"ok": False, "error": "窗口未就绪"}
            if sys.platform != "win32":
                maximized = bool(self._is_window_zoomed())
                if maximized:
                    self._window.restore()
                else:
                    self._window.maximize()
                self._frameless_maximized = not maximized
                return {"ok": True, "maximized": self._frameless_maximized}

            maximized = bool(self._is_window_zoomed())
            if maximized:
                if not self._send_sys_command(0xF120):
                    self._window.restore()
                self._frameless_maximized = False
            else:
                if not self._send_sys_command(0xF030):
                    self._window.maximize()
                self._frameless_maximized = True
            return {"ok": True, "maximized": self._frameless_maximized}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def window_native_maximize(self) -> Dict[str, Any]:
        return self.window_toggle_maximize()

    def window_close(self) -> Dict[str, Any]:
        # 方案 2 核心语义：关窗口只销毁前端壳进程，后端+托盘继续后台运行。
        try:
            if self._window is not None:
                self._window.destroy()
            return {"ok": True, "shell_destroyed": True}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def window_confirm_close(self, choice: str) -> Dict[str, Any]:
        if choice == "cancel":
            return {"ok": True}
        return self.window_close()

    def window_is_maximized(self) -> Dict[str, Any]:
        return {
            "ok": True,
            "maximized": bool(self._is_window_zoomed()) or bool(self._frameless_maximized),
        }

    def window_begin_drag(self) -> Dict[str, Any]:
        try:
            form = self._browser_form
            if not self._hwnd or form is None or sys.platform != "win32":
                return {"ok": False, "error": "窗口未就绪"}
            done = {"ok": False, "error": None}

            def _drag():
                try:
                    u = ctypes.windll.user32
                    if not (u.GetAsyncKeyState(0x01) & 0x8000):
                        done["error"] = "left_button_released"
                        return
                    u.ReleaseCapture()
                    u.SendMessageW(self._hwnd, 0x0112, 0xF012, 0)
                    vk = _cursor_snap_vk()
                    if vk:
                        u.keybd_event(0x5B, 0, 0, 0)
                        u.keybd_event(vk, 0, 0, 0)
                        u.keybd_event(vk, 0, 0x0002, 0)
                        u.keybd_event(0x5B, 0, 0x0002, 0)
                    done["ok"] = True
                except Exception as exc:
                    done["error"] = str(exc)

            from System.Windows import Forms as WinForms

            form.Invoke(WinForms.MethodInvoker(_drag))
            return {"ok": done["ok"], "error": done.get("error")}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def window_begin_resize(self, edge: str) -> Dict[str, Any]:
        resize_codes = {
            "left": 1, "right": 2, "top": 3, "top_left": 4,
            "top_right": 5, "bottom": 6, "bottom_left": 7, "bottom_right": 8,
        }
        code = resize_codes.get(str(edge))
        if code is None:
            return {"ok": False, "error": "无效的窗口缩放方向"}
        form = self._browser_form
        if not self._hwnd or form is None or sys.platform != "win32":
            return {"ok": False, "error": "窗口未就绪"}
        done = {"ok": False, "error": None}

        def _resize():
            try:
                from ctypes import wintypes

                u32 = ctypes.windll.user32
                u32.IsZoomed.argtypes = [wintypes.HWND]
                u32.IsZoomed.restype = wintypes.BOOL
                if u32.IsZoomed(self._hwnd):
                    done["error"] = "最大化窗口不能调整大小"
                    return
                u32.ReleaseCapture()
                u32.SendMessageW(self._hwnd, 0x0112, 0xF000 | code, 0)
                done["ok"] = True
            except Exception as exc:
                done["error"] = str(exc)

        try:
            from System.Windows import Forms as WinForms

            form.Invoke(WinForms.MethodInvoker(_resize))
            return done
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def set_titlebar_theme(self, dark: bool) -> Dict[str, Any]:
        if sys.platform == "win32" and self._hwnd:
            try:
                suppress_frame_border(self._hwnd)
            except Exception:
                pass
        return {"ok": True}


def run_ui_shell(
    *,
    url: str,
    port: int = 0,
    token: str = "",
    host: str = "127.0.0.1",
    bg_color: str = "#1a1a18",
    title: str = "星瑶Code · 星瑶",
    debug: bool = False,
) -> int:
    if sys.platform == "win32":
        try:
            ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        except Exception:
            pass
    os.environ.setdefault("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", _DEFAULT_WEBVIEW2_ARGS)

    import webview

    host_api = UiShellHostApi()
    window = webview.create_window(
        title=title or _app_title(),
        url=url,
        js_api=host_api,
        width=1178,
        height=840,
        min_size=(960, 640),
        text_select=True,
        confirm_close=False,
        background_color=bg_color or "#1a1a18",
        frameless=True,
        easy_drag=False,
        shadow=False,
    )
    host_api.attach_window(window)

    if port and token:
        def _forward_dropped(items):
            try:
                from core.serve.cli_client import DaemonWsClient

                cli = DaemonWsClient(port, token, host=host, client_kind="ui_shell_dnd")
                cli.connect(timeout=2.0)
                try:
                    cli.call("push_dropped_paths", [items], timeout=3.0)
                finally:
                    cli.close()
            except Exception:
                logger.debug("UI 壳转发拖放路径失败", exc_info=True)

        register_drop_listener(window, _forward_dropped)

    from core.ui_shell_browser import start_ui_shell_browser_agent

    browser_agent = start_ui_shell_browser_agent(
        window, host=host, port=port, token=token
    )

    try:
        webview.start(
            debug=bool(debug),
            private_mode=False,
            storage_path=str(_data_dir() / "webview"),
        )
    finally:
        if browser_agent is not None:
            try:
                browser_agent.stop()
            except Exception:
                logger.debug("关闭 UI 壳内置浏览器代理失败", exc_info=True)
    return 0


class UiShellManager:
    """管理独立前端 WebView2 子进程的生命周期（唤起、置顶、销毁）。"""

    def __init__(
        self,
        *,
        url_provider: Callable[[bool], str],
        gateway_port_provider: Callable[[], int],
        gateway_token_provider: Callable[[], str],
        bg_color_provider: Callable[[], str] = lambda: "#1a1a18",
        title: str = "星瑶Code · 星瑶",
        debug_provider: Callable[[], bool] = lambda: False,
        spawn_fn: Optional[Callable[[list[str], Dict[str, str]], Any]] = None,
        activate_pid_fn: Optional[Callable[[int], bool]] = None,
    ) -> None:
        self._url_provider = url_provider
        self._port_provider = gateway_port_provider
        self._token_provider = gateway_token_provider
        self._bg_provider = bg_color_provider
        self._title = title
        self._debug_provider = debug_provider
        self._spawn_fn = spawn_fn or self._default_spawn
        self._activate_pid_fn = activate_pid_fn or activate_window_for_pid
        self._lock = threading.Lock()
        self._proc = None

    @staticmethod
    def _default_spawn(cmd: list[str], env: Dict[str, str]):
        kwargs: Dict[str, Any] = {"env": env}
        if sys.platform == "win32" and not getattr(sys, "frozen", False):
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        return subprocess.Popen(cmd, **kwargs)

    def is_running(self) -> bool:
        with self._lock:
            return self._proc is not None and self._proc.poll() is None

    def get_pid(self) -> Optional[int]:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                pid = getattr(self._proc, "pid", None)
                if isinstance(pid, int) and pid > 0:
                    return pid
            return None

    def show_or_spawn(self, *, fast_open: bool = True) -> bool:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                pid = getattr(self._proc, "pid", 0)
                if pid and self._activate_pid_fn(pid):
                    return True
                # 若窗口已存在但激活失败，仍保持单壳进程不重复双开
                return True

            url = self._url_provider(bool(fast_open))
            port = int(self._port_provider() or 0)
            token = str(self._token_provider() or "")
            bg = str(self._bg_provider() or "#1a1a18")
            debug = bool(self._debug_provider())

            if getattr(sys, "frozen", False):
                cmd = [sys.executable, "--ycode-ui-shell"]
            else:
                gui_main_path = os.path.join(_base_dir(), "gui_main.py")
                cmd = [sys.executable, gui_main_path, "--ycode-ui-shell"]
            cmd.extend([
                "--url", url,
                "--port", str(port),
                "--bg", bg,
                "--title", self._title,
            ])
            if debug:
                cmd.append("--debug")

            env = os.environ.copy()
            # 绝不把 local_token 塞进进程命令行参数，走环境变量隔离传递
            env["YCODE_UI_SHELL_TOKEN"] = token
            from core.data_paths import ACTIVE_DATA_DIR_ENV, get_explicit_data_dir

            if get_explicit_data_dir(env) is None:
                env[ACTIVE_DATA_DIR_ENV] = str(_data_dir())
            self._proc = self._spawn_fn(cmd, env)
            return True

    def terminate_shell(self, timeout: float = 3.0) -> None:
        with self._lock:
            proc = self._proc
            self._proc = None
        if proc is None or proc.poll() is not None:
            return
        try:
            proc.terminate()
            proc.wait(timeout=timeout)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass


class BackendTrayHost:
    """常驻后端主进程的系统托盘控制器（方案 2：点击托盘唤起前端，点击退出才停后端）。"""

    def __init__(
        self,
        *,
        on_show: Callable[[], Any],
        on_open_browser: Optional[Callable[[], Any]] = None,
        shutdown: Callable[[], None],
        stop_event: threading.Event,
        ui_manager: Optional[UiShellManager] = None,
        icon_path: str = "",
        tray_factory: Optional[Callable] = None,
    ) -> None:
        self._on_show = on_show
        self._on_open_browser = on_open_browser
        self._shutdown = shutdown
        self._stop_event = stop_event
        self._ui_manager = ui_manager
        self._icon_path = icon_path
        self._tray_factory = tray_factory or self._create_native_tray
        self._tray = None
        self._tray_ready = False
        self._exiting = False
        self._finalized = False
        self._finalizing_thread: Optional[int] = None
        self._finalize_done = threading.Event()
        self._lock = threading.RLock()

    def _create_native_tray(self, show_window, exit_application):
        if sys.platform != "win32":
            raise RuntimeError("system tray is currently supported on Windows only")
        import pystray
        from PIL import Image

        if not self._icon_path or not os.path.isfile(self._icon_path):
            raise FileNotFoundError(self._icon_path or "tray icon")
        image = Image.open(self._icon_path)
        items = [pystray.MenuItem("显示主窗口", show_window, default=True)]
        if self._on_open_browser is not None:
            items.append(
                pystray.MenuItem(
                    "在浏览器中打开",
                    lambda *_a: self._on_open_browser(),
                )
            )
        items.append(pystray.MenuItem("退出", exit_application))
        return pystray.Icon("ycode", image, _app_title(), menu=pystray.Menu(*items))

    def start_tray(self) -> bool:
        ready = threading.Event()

        def mark_ready(icon):
            icon.visible = True
            ready.set()

        try:
            tray = self._tray_factory(self.show_window, self.exit_application)
            try:
                tray.run_detached(setup=mark_ready)
            except TypeError:
                tray.run_detached()
                ready.set()
            if not ready.wait(timeout=5.0):
                tray.stop()
                raise RuntimeError("system tray did not become ready")
        except Exception:
            logger.exception("常驻宿主系统托盘初始化失败")
            return False
        with self._lock:
            self._tray = tray
            self._tray_ready = True
        return True

    def is_tray_ready(self) -> bool:
        with self._lock:
            return self._tray_ready

    def show_window(self, *_args) -> None:
        with self._lock:
            if self._exiting:
                return
        try:
            self._on_show()
        except Exception:
            logger.exception("通过托盘唤起主窗口失败")

    def finalize(self) -> None:
        tid = threading.get_ident()
        with self._lock:
            if self._finalized:
                same_thread = self._finalizing_thread == tid
                should_wait = not same_thread
            else:
                self._finalized = True
                self._finalizing_thread = tid
                should_wait = False
                tray = self._tray
        if should_wait:
            self._finalize_done.wait(timeout=10.0)
            return
        try:
            if self._ui_manager is not None:
                try:
                    self._ui_manager.terminate_shell()
                except Exception:
                    logger.debug("停止 UI 壳进程失败", exc_info=True)
            try:
                self._shutdown()
            finally:
                if tray is not None:
                    try:
                        tray.stop()
                    except Exception:
                        logger.exception("停止系统托盘失败")
        finally:
            with self._lock:
                self._finalizing_thread = None
            self._finalize_done.set()

    def exit_application(self, *_args) -> None:
        with self._lock:
            if self._exiting:
                return
            self._exiting = True
        self._stop_event.set()
        threading.Thread(
            target=self.finalize,
            daemon=True,
            name="backend-tray-exit",
        ).start()

"""独立远程星瑶桌面窗口宿主：在主控端开启无边框窗口直接操作对端完整界面。"""

from __future__ import annotations

import ctypes
import logging
import os
import subprocess
import sys
import threading
import time
from typing import Any, Dict, Optional
from urllib.parse import urlencode, urlsplit, urlunsplit

from core import lan_peers

logger = logging.getLogger(__name__)

_WINDOWS_LOCK = threading.Lock()
# {peer_id: {"window": win, "host_api": host_api, "title": str}}
_OPEN_WINDOWS: dict[str, dict[str, Any]] = {}

_HOST_WINDOW_BRIDGE_PATCH_JS = """(function () {
  var HOST_METHODS = {
    window_minimize: true,
    window_toggle_maximize: true,
    window_native_maximize: true,
    window_close: true,
    window_confirm_close: true,
    window_is_maximized: true,
    window_begin_drag: true,
    window_begin_resize: true,
    set_titlebar_theme: true
  };

  function callHost(funcName, args) {
    return new Promise(function (resolve, reject) {
      var webviewBridge = window.chrome && window.chrome.webview;
      if (!webviewBridge || typeof webviewBridge.postMessage !== 'function') {
        reject(new Error('Host WebView2 bridge unavailable'));
        return;
      }
      var pw = window.pywebview;
      if (!pw) {
        reject(new Error('pywebview missing'));
        return;
      }
      pw._returnValuesCallbacks = pw._returnValuesCallbacks || {};
      pw._returnValuesCallbacks[funcName] = pw._returnValuesCallbacks[funcName] || {};
      var id = (Math.random() + '').substring(2);
      pw._returnValuesCallbacks[funcName][id] = function (returnObj) {
        delete pw._returnValuesCallbacks[funcName][id];
        if (returnObj && returnObj.isError) {
          var pyError = {};
          try {
            pyError = JSON.parse(returnObj.value || '{}');
          } catch (_) {}
          var error = new Error(pyError.message || 'Host call failed');
          if (pyError.name) error.name = pyError.name;
          if (pyError.stack) error.stack = pyError.stack;
          reject(error);
          return;
        }
        try {
          resolve(JSON.parse(returnObj ? returnObj.value : 'null'));
        } catch (err) {
          reject(err);
        }
      };
      var serialized = '[]';
      try {
        serialized = JSON.stringify(Array.prototype.slice.call(args || []));
      } catch (_) {
        serialized = '[]';
      }
      webviewBridge.postMessage([funcName, serialized, id]);
    });
  }

  function patchWindowBridge() {
    var pw = window.pywebview;
    if (!pw || !pw.api || pw.__ycRemoteHostPatched) return;
    if (
      typeof pw._checkValue === 'function' &&
      typeof pw._jsApiCallback === 'function' &&
      pw._returnValuesCallbacks
    ) {
      pw.__ycRemoteHostPatched = true;
      return;
    }
    pw._returnValuesCallbacks = pw._returnValuesCallbacks || {};
    var origApi = pw.api;
    pw.api = new Proxy(origApi, {
      get: function (target, prop, receiver) {
        if (typeof prop === 'string' && HOST_METHODS[prop]) {
          return function () {
            return callHost(prop, arguments);
          };
        }
        var val = Reflect.get(target, prop, receiver);
        return typeof val === 'function' ? val.bind(target) : val;
      }
    });
    pw.__ycRemoteHostPatched = true;
  }

  patchWindowBridge();
  if (!window.__ycRemoteHostPatchListener) {
    window.__ycRemoteHostPatchListener = true;
    window.addEventListener('pywebviewready', patchWindowBridge);
  }
})();"""


def _cursor_snap_vk() -> int:
    if sys.platform != "win32":
        return 0
    try:
        from ctypes import wintypes

        class _POINT(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

        class _RECT(ctypes.Structure):
            _fields_ = [
                ("left", ctypes.c_long),
                ("top", ctypes.c_long),
                ("right", ctypes.c_long),
                ("bottom", ctypes.c_long),
            ]

        class _MONITORINFO(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("rcMonitor", _RECT),
                ("rcWork", _RECT),
                ("dwFlags", wintypes.DWORD),
            ]

        pt = _POINT()
        u32 = ctypes.windll.user32
        if not u32.GetCursorPos(ctypes.byref(pt)):
            return 0
        hmon = u32.MonitorFromPoint(pt, 2)
        if not hmon:
            return 0
        mi = _MONITORINFO()
        mi.cbSize = ctypes.sizeof(_MONITORINFO)
        if not u32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            return 0
        rc = mi.rcWork
        if pt.x <= rc.left + 8:
            return 0x25  # VK_LEFT
        if pt.x >= rc.right - 8:
            return 0x27  # VK_RIGHT
        if pt.y <= rc.top + 8:
            return 0x26  # VK_UP
    except Exception:
        return 0
    return 0


class RemoteWindowHostApi:
    """绑定在远程桌面子窗口上的轻量本地 JS API：仅提供本地窗体控制与外观同步。"""

    def __init__(self, peer_id: str, title: str):
        self._peer_id = str(peer_id or "")
        self._title = str(title or "")
        self._window: Any = None
        self._hwnd: int = 0
        self._browser_form: Any = None
        self._frameless_maximized: bool = False
        self._theme_ready: bool = False

    def is_remote_host_shell(self) -> bool:
        return True

    def set_window(self, window: Any) -> None:
        self._window = window
        self._hwnd = 0
        threading.Thread(
            target=self._attach_native_window_worker,
            daemon=True,
            name=f"remote-win-attach-{self._peer_id or 'peer'}",
        ).start()
        try:
            window.events.shown += self._on_window_frame_event
            window.events.loaded += self._on_window_loaded
            window.events.restored += self._on_window_frame_event
        except Exception:
            logger.debug("订阅远程窗口事件失败", exc_info=True)

    def _ensure_host_window_bridge(self) -> None:
        win = self._window
        if win is None or not hasattr(win, "evaluate_js"):
            return
        try:
            win.evaluate_js(_HOST_WINDOW_BRIDGE_PATCH_JS)
        except Exception:
            logger.debug("注入远程窗口宿主窗体桥补丁失败", exc_info=True)

    def _on_window_loaded(self, *_args) -> None:
        self._on_window_frame_event(*_args)
        self._ensure_host_window_bridge()

    def _on_window_frame_event(self, *_args) -> None:
        if sys.platform != "win32" or not self._hwnd:
            return
        try:
            from core.frameless import suppress_frame_border

            suppress_frame_border(self._hwnd)
        except Exception:
            logger.debug("重设远程窗口无边框失败", exc_info=True)

    def _attach_native_window_worker(self) -> None:
        if sys.platform != "win32":
            return
        try:
            import webview.platforms.winforms as wf
            from core.frameless import enable_native_window_behaviors, suppress_frame_border

            uid = getattr(self._window, "uid", "")
            for _ in range(150):
                form = wf.BrowserView.instances.get(uid) if uid else None
                if form is not None and getattr(form, "Handle", None) is not None:
                    hwnd = form.Handle.ToInt32()
                    if hwnd:
                        self._browser_form = form
                        self._hwnd = hwnd
                        self._apply_window_icon()
                        enable_native_window_behaviors(form)
                        suppress_frame_border(hwnd)
                        return
                time.sleep(0.1)
        except Exception:
            logger.debug("挂载远程窗口原生无边框行为失败", exc_info=True)

    def _apply_window_icon(self) -> None:
        if not self._hwnd or sys.platform != "win32":
            return
        try:
            if getattr(sys, "frozen", False):
                base = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
            else:
                base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            ico_path = os.path.join(base, "assets", "ycode.ico")
            if not os.path.exists(ico_path):
                return
            from ctypes import wintypes

            u32 = ctypes.windll.user32
            u32.LoadImageW.restype = wintypes.HANDLE
            u32.LoadImageW.argtypes = [
                wintypes.HINSTANCE,
                wintypes.LPCWSTR,
                wintypes.UINT,
                ctypes.c_int,
                ctypes.c_int,
                wintypes.UINT,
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
            logger.debug("设置远程窗口图标失败", exc_info=True)

    def _send_sys_command(self, sc_code: int) -> bool:
        if not self._hwnd or sys.platform != "win32":
            return False
        ctypes.windll.user32.SendMessageW(self._hwnd, 0x0112, sc_code, 0)
        return True

    def _is_window_zoomed(self) -> bool:
        if not self._hwnd or sys.platform != "win32":
            return False
        return bool(ctypes.windll.user32.IsZoomed(self._hwnd))

    def set_titlebar_theme(self, _native_titlebar: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        self._theme_ready = True
        return {"ok": True, "color_capability": "supported"}

    def window_is_maximized(self) -> Dict[str, Any]:
        return {
            "ok": True,
            "maximized": bool(self._is_window_zoomed()) or bool(self._frameless_maximized),
        }

    def window_minimize(self) -> Dict[str, Any]:
        try:
            if self._send_sys_command(0xF020):
                return {"ok": True}
            if self._window is not None:
                self._window.minimize()
            return {"ok": True}
        except Exception as error:
            return {"ok": False, "error": str(error)}

    def window_toggle_maximize(self) -> Dict[str, Any]:
        try:
            if self._window is None:
                return {"ok": False, "error": "窗口未就绪"}
            if sys.platform != "win32":
                maximized = self._is_window_zoomed()
                if maximized:
                    self._window.restore()
                else:
                    self._window.maximize()
                self._frameless_maximized = not maximized
                return {"ok": True, "maximized": self._frameless_maximized}
            maximized = self._is_window_zoomed()
            if maximized:
                if not self._send_sys_command(0xF120):
                    self._window.restore()
                self._frameless_maximized = False
            else:
                if not self._send_sys_command(0xF030):
                    self._window.maximize()
                self._frameless_maximized = True
            return {"ok": True, "maximized": self._frameless_maximized}
        except Exception as error:
            return {"ok": False, "error": str(error)}

    def window_native_maximize(self) -> Dict[str, Any]:
        return self.window_toggle_maximize()

    def window_begin_drag(self) -> Dict[str, Any]:
        try:
            if not self._hwnd or self._browser_form is None or sys.platform != "win32":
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

            self._browser_form.Invoke(WinForms.MethodInvoker(_drag))
            return {"ok": done["ok"], "error": done.get("error")}
        except Exception as error:
            return {"ok": False, "error": str(error)}

    def window_begin_resize(self, edge: str) -> Dict[str, Any]:
        resize_codes = {
            "left": 1,
            "right": 2,
            "top": 3,
            "top_left": 4,
            "top_right": 5,
            "bottom": 6,
            "bottom_left": 7,
            "bottom_right": 8,
        }
        code = resize_codes.get(str(edge))
        if code is None:
            return {"ok": False, "error": "无效的窗口缩放方向"}
        if not self._hwnd or self._browser_form is None or sys.platform != "win32":
            return {"ok": False, "error": "窗口未就绪"}
        done = {"ok": False, "error": None}

        def _resize():
            try:
                u = ctypes.windll.user32
                if u.IsZoomed(self._hwnd):
                    done["error"] = "最大化窗口不能调整大小"
                    return
                u.ReleaseCapture()
                u.SendMessageW(self._hwnd, 0x0112, 0xF000 | code, 0)
                done["ok"] = True
            except Exception as exc:
                done["error"] = str(exc)

        try:
            from System.Windows import Forms as WinForms

            self._browser_form.Invoke(WinForms.MethodInvoker(_resize))
            return done
        except Exception as error:
            return {"ok": False, "error": str(error)}

    def window_close(self) -> Dict[str, Any]:
        """仅销毁当前远程子窗口，绝不影响本地主窗口。"""
        win = self._window
        if win is None:
            return {"ok": False, "error": "窗口未就绪"}

        def _destroy():
            try:
                win.destroy()
            except Exception:
                logger.debug("关闭远程子窗口失败", exc_info=True)

        threading.Thread(target=_destroy, daemon=True, name="remote-win-close").start()
        return {"ok": True}

    def window_confirm_close(self, _choice: str = "exit") -> Dict[str, Any]:
        return self.window_close()


def resolve_peer_web_url(peer: dict[str, Any]) -> tuple[str, str]:
    """根据节点配置解析对端星瑶网页版直连 URL（携带 token 与 remote_peer 标识）。"""
    token = str(peer.get("token") or "").strip()
    if not token:
        raise ValueError("该节点尚未配置配对令牌（Bearer Token），无法打开远程操作窗口")

    peer_name = str(peer.get("name") or peer.get("id") or "远程节点").strip()
    raw_url = str(peer.get("url") or "").strip()
    if not raw_url:
        raise ValueError("节点地址为空")

    proto = lan_peers._resolve_protocol(peer)
    parsed_raw = urlsplit(raw_url)
    target_scheme = "http"
    target_netloc = ""

    if proto == "lan_ws":
        target_scheme = "https" if parsed_raw.scheme.lower() == "wss" else "http"
        target_netloc = parsed_raw.netloc
    else:
        base_url, _ = lan_peers._a2a_urls(raw_url)
        base_parsed = urlsplit(base_url)
        try:
            status_code, card = lan_peers._http_json(
                "GET", f"{base_url}/.well-known/agent.json", timeout=5.0
            )
        except Exception as exc:
            raise ValueError(f"无法连接节点 {peer_name} 获取网页入口：{exc}") from exc

        if status_code != 200 or not isinstance(card, dict):
            raise ValueError(f"获取节点 {peer_name} 能力卡片失败（HTTP {status_code}）")

        ws_raw = str(card.get("x-xingyao-ws") or "").strip()
        if not ws_raw:
            raise ValueError(
                f"节点 {peer_name} 暂未开启局域网网页入口（agent.json 缺少 x-xingyao-ws），请先在对方星瑶重启或启动局域网服务"
            )
        ws_parsed = urlsplit(ws_raw)
        target_scheme = "https" if ws_parsed.scheme.lower() == "wss" else "http"
        ws_host = ws_parsed.hostname or ""
        # 如果对端回报了回环/通配地址，沿用 A 端连过去时经过的主机地址（例如局域网/Tailscale IP）
        host = (
            base_parsed.hostname or ws_host
            if ws_host in ("", "127.0.0.1", "localhost", "0.0.0.0")
            else ws_host
        )
        port_part = f":{ws_parsed.port}" if ws_parsed.port else ""
        target_netloc = f"{host}{port_part}"

    if not target_netloc:
        raise ValueError("无法解析对端星瑶网页端口")

    query = urlencode({"token": token, "remote_peer": peer_name})
    url = urlunsplit((target_scheme, target_netloc, "/", query, ""))
    return url, peer_name


def _has_running_webview_loop(webview_mod) -> bool:
    return bool(getattr(webview_mod, "guilib", None))


def _base_dir() -> str:
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _spawn_remote_shell_process(url: str, title: str, bg_color: str):
    if getattr(sys, "frozen", False):
        cmd = [sys.executable, "--ycode-ui-shell"]
    else:
        cmd = [sys.executable, os.path.join(_base_dir(), "gui_main.py"), "--ycode-ui-shell"]
    cmd.extend([
        "--url", str(url),
        "--title", str(title),
        "--bg", str(bg_color or "#FFFFFF"),
    ])
    kwargs: Dict[str, Any] = {}
    if sys.platform == "win32" and not getattr(sys, "frozen", False):
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.Popen(cmd, **kwargs)


def _bring_window_front(entry: dict[str, Any]) -> bool:
    proc = entry.get("proc")
    if proc is not None:
        if proc.poll() is not None:
            return False
        pid = getattr(proc, "pid", 0)
        if pid:
            try:
                from core.ui_shell import activate_window_for_pid

                activate_window_for_pid(int(pid))
            except Exception:
                pass
        return True
    host_api = entry.get("host_api")
    hwnd = int(getattr(host_api, "_hwnd", 0) or 0)
    if sys.platform == "win32" and hwnd:
        try:
            u32 = ctypes.windll.user32
            if not u32.IsWindow(hwnd):
                return False
            u32.ShowWindow(hwnd, 9)  # SW_RESTORE
            u32.SetForegroundWindow(hwnd)
            return True
        except Exception:
            return False
    win = entry.get("window")
    if win is not None:
        try:
            win.restore()
            return True
        except Exception:
            return False
    return False


def open_remote_peer_window(peer_id: str) -> Dict[str, Any]:
    """在本地拉起一个独立无边框窗口，直接加载并操作对端星瑶完整页面。"""
    clean_id = str(peer_id or "").strip()
    if not clean_id:
        return {"ok": False, "msg": "peer_id 不能为空"}

    peer = lan_peers.get_peer(clean_id, include_secret=True)
    if peer is None:
        return {"ok": False, "msg": f"未找到节点: {clean_id}"}
    if not peer.get("enabled", True):
        return {"ok": False, "msg": f"节点 {peer['name']} 已停用"}

    canonical_id = str(peer["id"])
    with _WINDOWS_LOCK:
        existing = _OPEN_WINDOWS.get(canonical_id)
        if existing is not None and _bring_window_front(existing):
            return {
                "ok": True,
                "reused": True,
                "peer_id": canonical_id,
                "peer_name": peer["name"],
                "msg": f"已置前节点【{peer['name']}】的远程操作窗口",
            }
        _OPEN_WINDOWS.pop(canonical_id, None)

    try:
        target_url, peer_name = resolve_peer_web_url(peer)
    except ValueError as exc:
        return {"ok": False, "msg": str(exc)}

    try:
        import webview
    except Exception as exc:
        return {"ok": False, "msg": f"无法创建桌面窗口（pywebview 不可用）: {exc}"}

    bg_color = "#FFFFFF"
    try:
        from core.gui_theme import get_repository as get_gui_theme_repository

        theme = get_gui_theme_repository().get_active()
        bg_color = str(theme.get("native_titlebar", {}).get("background") or "#FFFFFF")
    except Exception:
        pass

    title = f"星瑶Code · {peer_name}（远程）"
    if not _has_running_webview_loop(webview):
        try:
            proc = _spawn_remote_shell_process(target_url, title, bg_color)
        except Exception as exc:
            logger.exception("拉起远程节点独立壳进程失败")
            return {"ok": False, "msg": f"创建窗口失败：{exc}"}
        with _WINDOWS_LOCK:
            _OPEN_WINDOWS[canonical_id] = {
                "proc": proc,
                "title": title,
            }
        return {
            "ok": True,
            "reused": False,
            "peer_id": canonical_id,
            "peer_name": peer_name,
            "msg": f"已打开节点【{peer_name}】的远程操作窗口（文件与工作区均直连对端电脑）",
        }

    host_api = RemoteWindowHostApi(canonical_id, title)
    try:
        win = webview.create_window(
            title=title,
            url=target_url,
            js_api=host_api,
            width=1178,
            height=840,
            min_size=(960, 640),
            text_select=True,
            confirm_close=False,
            background_color=bg_color,
            frameless=True,
            easy_drag=False,
            shadow=False,
        )
    except Exception as exc:
        logger.exception("创建远程节点独立窗口失败")
        return {"ok": False, "msg": f"创建窗口失败：{exc}"}

    if win is None:
        return {"ok": False, "msg": "窗口初始化被取消"}

    host_api.set_window(win)

    def _on_closed(*_args) -> None:
        with _WINDOWS_LOCK:
            cur = _OPEN_WINDOWS.get(canonical_id)
            if cur is not None and cur.get("window") is win:
                _OPEN_WINDOWS.pop(canonical_id, None)

    try:
        win.events.closed += _on_closed
    except Exception:
        pass

    with _WINDOWS_LOCK:
        _OPEN_WINDOWS[canonical_id] = {
            "window": win,
            "host_api": host_api,
            "title": title,
        }

    return {
        "ok": True,
        "reused": False,
        "peer_id": canonical_id,
        "peer_name": peer_name,
        "msg": f"已打开节点【{peer_name}】的远程操作窗口（文件与工作区均直连对端电脑）",
    }

"""双进程分离模式下前端窗口壳与后端之间内置浏览器控制代理。

前端独立窗口进程（--ycode-ui-shell 或附着外部 Daemon 的薄壳）持有真实 WinForms
Form，本地实例化 EmbeddedBrowserController；后端宿主进程通过 LocalGateway 上的
`client_kind="ui_shell_browser"` 信道向前端壳转发表面操作与自动化准备指令，同时
把前端回推的 `shell_browser_state` 事件转为后端 `on_state` 回调，完整保留会话
归属记账、TokenRhythm Cookie 注入与用户确认重连机制。
"""

from __future__ import annotations

import inspect
import json
import logging
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, Optional

from websockets.sync.client import connect

logger = logging.getLogger(__name__)

_FORM_POLL_INTERVAL = 0.05


def _accepts_surface_generation(method: Any) -> bool:
    return _accepts_kwarg(method, "surface_generation")


def _accepts_kwarg(method: Any, name: str) -> bool:
    try:
        sig = inspect.signature(method)
    except (TypeError, ValueError):
        return False
    if name in sig.parameters:
        return True
    return any(
        param.kind == inspect.Parameter.VAR_KEYWORD
        for param in sig.parameters.values()
    )


class UiShellBrowserProxy:
    """运行在后端进程中的内置浏览器控制代理（实现 EmbeddedBrowserController 接口）。"""

    def __init__(self, *, wake_shell: Optional[Callable[[], Any]] = None) -> None:
        self._lock = threading.Lock()
        self._send_lock = threading.Lock()
        self._connected_event = threading.Event()
        self._conn_seq = 0
        self._conn_id = 0
        self._send_fn: Optional[Callable[[str], None]] = None
        self._pending: Dict[str, Dict[str, Any]] = {}
        self._on_state: Optional[Callable[[Dict[str, Any]], None]] = None
        self._on_disconnect: Optional[Callable[[], None]] = None
        self._wake_shell: Optional[Callable[[], Any]] = wake_shell

    def set_callbacks(
        self,
        *,
        on_state: Optional[Callable[[Dict[str, Any]], None]] = None,
        on_disconnect: Optional[Callable[[], None]] = None,
        wake_shell: Optional[Callable[[], Any]] = None,
    ) -> None:
        with self._lock:
            if on_state is not None:
                self._on_state = on_state
            if on_disconnect is not None:
                self._on_disconnect = on_disconnect
            if wake_shell is not None:
                self._wake_shell = wake_shell

    def is_connected(self) -> bool:
        with self._lock:
            return self._send_fn is not None

    def wait_connected(self, timeout: float = 5.0) -> bool:
        if self.is_connected():
            return True
        if timeout <= 0:
            return False
        return self._connected_event.wait(timeout=timeout)

    def attach_connection(self, send_fn: Callable[[str], None]) -> int:
        evicted: list[Dict[str, Any]] = []
        with self._lock:
            self._conn_seq += 1
            conn_id = self._conn_seq
            if self._pending:
                evicted = list(self._pending.values())
                self._pending.clear()
            self._conn_id = conn_id
            self._send_fn = send_fn
            self._connected_event.set()
        for waiter in evicted:
            waiter["result"] = {"ok": False, "error": "shell_disconnected"}
            waiter["event"].set()
        return conn_id

    def detach_connection(self, conn_id: int) -> None:
        pending: list[Dict[str, Any]] = []
        on_disconnect: Optional[Callable[[], None]] = None
        with self._lock:
            if self._conn_id != conn_id:
                return
            self._conn_id = 0
            self._send_fn = None
            self._connected_event.clear()
            if self._pending:
                pending = list(self._pending.values())
                self._pending.clear()
            on_disconnect = self._on_disconnect
        for waiter in pending:
            waiter["result"] = {"ok": False, "error": "shell_disconnected"}
            waiter["event"].set()
        if callable(on_disconnect):
            try:
                on_disconnect()
            except Exception:
                logger.debug("内置浏览器代理断开回调异常", exc_info=True)

    def close_all(self) -> None:
        with self._lock:
            conn_id = self._conn_id
        if conn_id:
            self.detach_connection(conn_id)
            return
        pending: list[Dict[str, Any]] = []
        with self._lock:
            self._connected_event.clear()
            if self._pending:
                pending = list(self._pending.values())
                self._pending.clear()
        for waiter in pending:
            waiter["result"] = {"ok": False, "error": "gateway_stopped"}
            waiter["event"].set()

    def handle_message(self, msg: Dict[str, Any]) -> None:
        if not isinstance(msg, dict):
            return
        msg_type = msg.get("type")
        if msg_type == "shell_browser_reply":
            cmd_id = str(msg.get("cmd_id") or "")
            if not cmd_id:
                return
            with self._lock:
                waiter = self._pending.pop(cmd_id, None)
            if waiter is not None:
                waiter["result"] = msg.get("result")
                waiter["event"].set()
            return
        if msg_type == "shell_browser_state":
            state = msg.get("state")
            with self._lock:
                on_state = self._on_state
            if callable(on_state) and isinstance(state, dict):
                try:
                    on_state(state)
                except Exception:
                    logger.debug("内置浏览器状态转发异常", exc_info=True)

    def _rpc(
        self,
        op: str,
        args: Dict[str, Any],
        *,
        timeout: float = 10.0,
        wait_connect: float = 5.0,
        allow_wake: bool = False,
    ) -> Dict[str, Any]:
        with self._lock:
            send_fn = self._send_fn
            conn_id = self._conn_id
            wake_shell = self._wake_shell
        if send_fn is None:
            if allow_wake and callable(wake_shell):
                try:
                    wake_shell()
                except Exception:
                    logger.debug("自动唤起 UI 壳失败", exc_info=True)
            if wait_connect > 0:
                self.wait_connected(timeout=wait_connect)
                with self._lock:
                    send_fn = self._send_fn
                    conn_id = self._conn_id
            if send_fn is None:
                return {"ok": False, "error": "shell_disconnected"}

        cmd_id = uuid.uuid4().hex
        evt = threading.Event()
        waiter: Dict[str, Any] = {"event": evt, "result": None, "conn_id": conn_id}
        payload = json.dumps(
            {
                "type": "shell_browser_cmd",
                "cmd_id": cmd_id,
                "op": op,
                "args": args,
            },
            ensure_ascii=False,
        )
        with self._lock:
            if self._conn_id != conn_id or self._send_fn is None:
                return {"ok": False, "error": "shell_disconnected"}
            self._pending[cmd_id] = waiter
            send_fn = self._send_fn

        try:
            with self._send_lock:
                send_fn(payload)
        except Exception as exc:
            with self._lock:
                self._pending.pop(cmd_id, None)
            return {"ok": False, "error": str(exc)}

        if not evt.wait(timeout=timeout):
            with self._lock:
                self._pending.pop(cmd_id, None)
            return {"ok": False, "error": f"timeout:{op}"}

        result = waiter.get("result")
        if isinstance(result, dict):
            return result
        return {"ok": True, "result": result}

    def open(
        self,
        rect: Dict[str, Any],
        url: str = "",
        zoom: float = 1.0,
        surface_generation: Optional[int] = None,
        tab_id: str = "",
    ) -> Dict[str, Any]:
        args: Dict[str, Any] = {
            "rect": dict(rect or {}),
            "url": str(url or ""),
            "zoom": float(zoom),
        }
        if surface_generation is not None:
            args["surface_generation"] = surface_generation
        if str(tab_id or "").strip():
            args["tab_id"] = str(tab_id).strip()
        return self._rpc("open", args, timeout=15.0, wait_connect=5.0)

    def tab_close(self, tab_id: str = "") -> Dict[str, Any]:
        return self._rpc(
            "tab_close", {"tab_id": str(tab_id or "")}, timeout=10.0, wait_connect=0.0
        )

    def tab_activate(self, tab_id: str = "") -> Dict[str, Any]:
        return self._rpc(
            "tab_activate", {"tab_id": str(tab_id or "")}, timeout=10.0, wait_connect=0.0
        )

    def set_bounds(
        self,
        rect: Dict[str, Any],
        zoom: float = 1.0,
        surface_generation: Optional[int] = None,
    ) -> Dict[str, Any]:
        args: Dict[str, Any] = {
            "rect": dict(rect or {}),
            "zoom": float(zoom),
        }
        if surface_generation is not None:
            args["surface_generation"] = surface_generation
        return self._rpc("set_bounds", args, timeout=10.0, wait_connect=5.0)

    def navigate(self, url: str) -> Dict[str, Any]:
        return self._rpc(
            "navigate", {"url": str(url or "")}, timeout=10.0, wait_connect=5.0
        )

    def back(self) -> Dict[str, Any]:
        return self._rpc("back", {}, timeout=10.0, wait_connect=2.0)

    def forward(self) -> Dict[str, Any]:
        return self._rpc("forward", {}, timeout=10.0, wait_connect=2.0)

    def reload(self) -> Dict[str, Any]:
        return self._rpc("reload", {}, timeout=10.0, wait_connect=2.0)

    def stop(self) -> Dict[str, Any]:
        return self._rpc("stop", {}, timeout=10.0, wait_connect=2.0)

    def hide(self, surface_generation: Optional[int] = None) -> Dict[str, Any]:
        if not self.is_connected():
            return {"ok": True}
        args: Dict[str, Any] = {}
        if surface_generation is not None:
            args["surface_generation"] = surface_generation
        return self._rpc("hide", args, timeout=10.0, wait_connect=0.0)

    def get_state(self) -> Dict[str, Any]:
        if not self.is_connected():
            self.wait_connected(timeout=1.5)
            if not self.is_connected():
                return {"ok": True, "state": None}
        res = self._rpc("get_state", {}, timeout=5.0, wait_connect=0.0)
        if not res.get("ok") and res.get("error") == "shell_disconnected":
            return {"ok": True, "state": None}
        return res

    def set_session_cookies(
        self, cookies: list[dict], domain: str = "tokenrhythm.studio"
    ) -> Dict[str, Any]:
        # 安全：cookie 为登录凭据，严禁在日志中打印参数内容。
        return self._rpc(
            "set_session_cookies",
            {"cookies": list(cookies or []), "domain": str(domain or "")},
            timeout=10.0,
            wait_connect=5.0,
        )

    def prepare_automation(
        self,
        *,
        confirm_recreate: Optional[Callable[[str], bool]] = None,
        tab_id: str = "",
    ) -> Dict[str, Any]:
        req_args: Dict[str, Any] = {"allow_recreate": False}
        clean_tab = str(tab_id or "").strip()
        if clean_tab:
            req_args["tab_id"] = clean_tab
        res = self._rpc(
            "prepare_automation",
            req_args,
            timeout=55.0,
            wait_connect=12.0,
            allow_wake=True,
        )
        if res.get("error") == "recreate_confirmation_required":
            current_url = str(res.get("current_url") or "")
            if callable(confirm_recreate) and confirm_recreate(current_url):
                retry_args: Dict[str, Any] = {"allow_recreate": True}
                if clean_tab:
                    retry_args["tab_id"] = clean_tab
                return self._rpc(
                    "prepare_automation",
                    retry_args,
                    timeout=55.0,
                    wait_connect=5.0,
                    allow_wake=False,
                )
        return res

    def shutdown(self) -> Dict[str, Any]:
        if not self.is_connected():
            return {"ok": True}
        return self._rpc("shutdown", {}, timeout=5.0, wait_connect=0.0)


class UiShellBrowserAgent:
    """运行在前端窗口壳进程内的内置浏览器执行代理。"""

    def __init__(
        self,
        *,
        host: str = "127.0.0.1",
        port: int,
        token: str,
        get_form: Callable[[], Optional[object]],
        controller_factory: Optional[
            Callable[[Callable[[Dict[str, Any]], None], Callable[[], Optional[object]]], Any]
        ] = None,
        form_wait_timeout: float = 5.0,
        reconnect_delay: float = 0.5,
    ) -> None:
        self._host = str(host or "127.0.0.1")
        self._port = int(port)
        self._token = str(token or "")
        self._get_form = get_form
        self._controller_factory = controller_factory
        self._form_wait_timeout = float(form_wait_timeout)
        self._reconnect_delay = float(reconnect_delay)

        self._stop_event = threading.Event()
        self._ws_lock = threading.Lock()
        self._send_lock = threading.Lock()
        self._ws = None
        self._ctrl = None
        self._ctrl_lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._pool: Optional[ThreadPoolExecutor] = None

    def _get_or_create_controller(self):
        with self._ctrl_lock:
            if self._ctrl is not None:
                return self._ctrl
            if callable(self._controller_factory):
                self._ctrl = self._controller_factory(self._send_state, self._get_form)
            else:
                from core import embedded_browser as _embedded_browser_mod

                tabs_cls = getattr(_embedded_browser_mod, "EmbeddedBrowserTabs", None)
                if tabs_cls is not None:
                    self._ctrl = tabs_cls(
                        on_state=self._send_state,
                        get_form=self._get_form,
                    )
                else:
                    self._ctrl = _embedded_browser_mod.EmbeddedBrowserController(
                        on_state=self._send_state,
                        get_form=self._get_form,
                    )
            return self._ctrl

    def _send_json(self, payload: Dict[str, Any]) -> None:
        raw = json.dumps(payload, ensure_ascii=False)
        with self._ws_lock:
            ws = self._ws
        if ws is None:
            return
        with self._send_lock:
            with self._ws_lock:
                cur = self._ws
            if cur is None:
                return
            cur.send(raw)

    def _send_state(self, state: Dict[str, Any]) -> None:
        if self._stop_event.is_set():
            return
        try:
            self._send_json({"type": "shell_browser_state", "state": dict(state or {})})
        except Exception:
            logger.debug("UI 壳回传内置浏览器状态失败", exc_info=True)

    def _wait_form_ready(self) -> None:
        if self._form_wait_timeout <= 0:
            return
        deadline = time.monotonic() + self._form_wait_timeout
        while not self._stop_event.is_set():
            try:
                form = self._get_form()
            except Exception:
                form = None
            if form is not None:
                handle = getattr(form, "Handle", None)
                if handle is None or not hasattr(handle, "ToInt32"):
                    return
                try:
                    if handle.ToInt32() != 0:
                        return
                except Exception:
                    return
            if time.monotonic() >= deadline:
                return
            self._stop_event.wait(timeout=_FORM_POLL_INTERVAL)

    def _execute_cmd(self, op: str, args: Dict[str, Any]) -> Dict[str, Any]:
        ctrl = self._get_or_create_controller()
        if op in ("open", "prepare_automation"):
            self._wait_form_ready()

        if op == "open":
            rect = args.get("rect") or {}
            url = str(args.get("url") or "")
            zoom = float(args.get("zoom", 1.0))
            sg = args.get("surface_generation")
            tab_id = str(args.get("tab_id") or "").strip()
            kwargs: Dict[str, Any] = {}
            if sg is not None and _accepts_surface_generation(ctrl.open):
                kwargs["surface_generation"] = sg
            if tab_id and _accepts_kwarg(ctrl.open, "tab_id"):
                kwargs["tab_id"] = tab_id
            if kwargs:
                return ctrl.open(rect, url, zoom, **kwargs)
            return ctrl.open(rect, url, zoom)
        if op == "tab_close":
            tab_close = getattr(ctrl, "tab_close", None)
            if not callable(tab_close):
                return {"ok": True}
            return tab_close(str(args.get("tab_id") or ""))
        if op == "tab_activate":
            tab_activate = getattr(ctrl, "tab_activate", None)
            if not callable(tab_activate):
                return {"ok": True}
            return tab_activate(str(args.get("tab_id") or ""))
        if op == "set_bounds":
            rect = args.get("rect") or {}
            zoom = float(args.get("zoom", 1.0))
            sg = args.get("surface_generation")
            if sg is not None and _accepts_surface_generation(ctrl.set_bounds):
                return ctrl.set_bounds(rect, zoom, surface_generation=sg)
            return ctrl.set_bounds(rect, zoom)
        if op == "navigate":
            return ctrl.navigate(str(args.get("url") or ""))
        if op == "back":
            return ctrl.back()
        if op == "forward":
            return ctrl.forward()
        if op == "reload":
            return ctrl.reload()
        if op == "stop":
            return ctrl.stop()
        if op == "hide":
            sg = args.get("surface_generation")
            if sg is not None and _accepts_surface_generation(ctrl.hide):
                return ctrl.hide(surface_generation=sg)
            return ctrl.hide()
        if op == "get_state":
            return ctrl.get_state()
        if op == "set_session_cookies":
            cookies = args.get("cookies") or []
            domain = str(args.get("domain") or "tokenrhythm.studio")
            ctrl.set_session_cookies(cookies, domain=domain)
            return {"ok": True}
        if op == "prepare_automation":
            allow_recreate = bool(args.get("allow_recreate"))
            tab_id = str(args.get("tab_id") or "").strip()
            kwargs: Dict[str, Any] = {}
            if allow_recreate:
                kwargs["confirm_recreate"] = lambda _url: True
            if tab_id and _accepts_kwarg(ctrl.prepare_automation, "tab_id"):
                kwargs["tab_id"] = tab_id
            return ctrl.prepare_automation(**kwargs)
        if op == "shutdown":
            return ctrl.shutdown()
        return {"ok": False, "error": f"unknown_op:{op}"}

    def _handle_cmd_frame(self, msg: Dict[str, Any]) -> None:
        cmd_id = str(msg.get("cmd_id") or "")
        op = str(msg.get("op") or "")
        raw_args = msg.get("args")
        args = raw_args if isinstance(raw_args, dict) else {}
        try:
            result = self._execute_cmd(op, args)
        except Exception as exc:
            logger.debug("UI 壳执行内置浏览器指令 %s 失败", op, exc_info=True)
            result = {"ok": False, "error": str(exc)}
        if not self._stop_event.is_set() and cmd_id:
            try:
                self._send_json(
                    {
                        "type": "shell_browser_reply",
                        "cmd_id": cmd_id,
                        "result": result,
                    }
                )
            except Exception:
                logger.debug("UI 壳回传内置浏览器结果失败", exc_info=True)

    def _connect_once(self) -> None:
        url = f"ws://{self._host}:{self._port}/ws"
        try:
            ws = connect(url, proxy=None, open_timeout=5.0, max_size=70 * 1024 * 1024)
        except TypeError:
            ws = connect(url, open_timeout=5.0, max_size=70 * 1024 * 1024)

        with self._ws_lock:
            self._ws = ws
        try:
            ws.send(
                json.dumps(
                    {"token": self._token, "client_kind": "ui_shell_browser"},
                    ensure_ascii=False,
                )
            )
            ws.recv(timeout=5.0)  # hello
            # 预先绑定控制器（按需惰性创建 WinForms WebView2 控件，此处不强建控件）
            self._get_or_create_controller()
            for raw in ws:
                if self._stop_event.is_set():
                    break
                try:
                    msg = json.loads(raw)
                except Exception:
                    continue
                if not isinstance(msg, dict):
                    continue
                if msg.get("type") != "shell_browser_cmd":
                    continue
                pool = self._pool
                if pool is not None and not self._stop_event.is_set():
                    pool.submit(self._handle_cmd_frame, msg)
        finally:
            with self._ws_lock:
                if self._ws is ws:
                    self._ws = None
            try:
                ws.close()
            except Exception:
                pass

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self._connect_once()
            except Exception:
                logger.debug("UI 壳内置浏览器通道连接异常，准备重连", exc_info=True)
            if self._stop_event.is_set():
                break
            self._stop_event.wait(timeout=self._reconnect_delay)

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._pool = ThreadPoolExecutor(
            max_workers=4, thread_name_prefix="ui-shell-browser-cmd"
        )
        self._thread = threading.Thread(
            target=self._run_loop,
            daemon=True,
            name="ui-shell-browser-agent",
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        with self._ws_lock:
            ws = self._ws
            self._ws = None
        if ws is not None:
            try:
                ws.close()
            except Exception:
                pass
        thread = self._thread
        self._thread = None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2.0)
        pool = self._pool
        self._pool = None
        if pool is not None:
            try:
                pool.shutdown(wait=False, cancel_futures=True)
            except Exception:
                pass
        with self._ctrl_lock:
            ctrl = self._ctrl
            self._ctrl = None
        if ctrl is not None:
            try:
                ctrl.shutdown()
            except Exception:
                logger.debug("关闭 UI 壳内置浏览器控制器失败", exc_info=True)


def start_ui_shell_browser_agent(
    window,
    *,
    host: str = "127.0.0.1",
    port: int = 0,
    token: str = "",
) -> Optional[UiShellBrowserAgent]:
    """在持有 WinForms 窗体的 UI 壳进程内按需启动内置浏览器执行代理。"""
    if sys.platform != "win32" or not port or not token:
        return None
    try:
        def _get_form():
            try:
                import webview.platforms.winforms as wf

                uid = getattr(window, "uid", None) or "master"
                return wf.BrowserView.instances.get(uid)
            except Exception:
                logger.debug("UI 壳获取主窗体失败", exc_info=True)
                return None

        agent = UiShellBrowserAgent(
            host=host,
            port=port,
            token=token,
            get_form=_get_form,
        )
        agent.start()
        return agent
    except Exception:
        logger.debug("启动 UI 壳内置浏览器代理失败", exc_info=True)
        return None

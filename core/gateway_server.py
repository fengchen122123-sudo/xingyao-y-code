from __future__ import annotations

import json
import logging
import mimetypes
import os
import queue as queue_mod
import secrets
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http import HTTPStatus
from http.cookies import SimpleCookie
from typing import Any, Callable, Dict, Optional, Set
from urllib.parse import parse_qs, urlparse

from websockets.http11 import Headers, Response
from websockets.sync.server import serve

from core.lan_server import (
    ClientTrust,
    PROCESS_BOOT_ID,
    REPLAYABLE_EVENT_TYPES,
    _OUTBOUND_DROP_WARN_EVERY,
    _OUTBOUND_QUEUE_MAX,
    _REPLAY_BUFFER_MAX,
)
from core.remote_transport import EventReplayBuffer

logger = logging.getLogger(__name__)

_HTTP_PORT_FROZEN = 42001
_HTTP_PORT_SOURCE = 42002
_SESSION_COOKIE_NAME = "yc_local_session"
_LOGIN_CODE_TTL_SECONDS = 60.0
_SESSION_TTL_SECONDS = 86400.0
_BLOCKED_LOCAL_RPC_METHODS = frozenset({"drain_js_queue", "attach_local_gateway"})
_LOCAL_REPLAYABLE_EVENT_TYPES = REPLAYABLE_EVENT_TYPES | frozenset({
    "dropped_paths_push",
    "frontend_dist_updated",
})


def default_local_gateway_port() -> int:
    return _HTTP_PORT_FROZEN if getattr(sys, "frozen", False) else _HTTP_PORT_SOURCE


def _base_dir() -> str:
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def is_loopback_host(host_header: str, allowed_ports: Set[int]) -> bool:
    raw = str(host_header or "").strip().lower()
    if not raw or "/" in raw or "\\" in raw or "@" in raw:
        return False
    if raw.startswith("["):
        return False
    host, sep, port_str = raw.partition(":")
    if host not in ("127.0.0.1", "localhost"):
        return False
    if not sep:
        return False
    try:
        port = int(port_str)
    except ValueError:
        return False
    return port in allowed_ports


def is_allowed_local_origin(origin_header: str, allowed_ports: Set[int]) -> bool:
    raw = str(origin_header or "").strip()
    if not raw:
        return True
    try:
        parsed = urlparse(raw)
    except ValueError:
        return False
    if parsed.scheme != "http":
        return False
    if parsed.hostname not in ("127.0.0.1", "localhost"):
        return False
    if parsed.port is None:
        return False
    return parsed.port in allowed_ports


class LocalGateway:
    """本机可信统一网关（仅绑定 127.0.0.1，负责桌面壳 / 本机浏览器 HTTP + WS 接入）。"""

    def __init__(
        self,
        bridge=None,
        port: Optional[int] = None,
        *,
        local_token: str = "",
        mode: str = "desktop",
        allow_remote_shutdown: bool = False,
        on_shutdown: Optional[Callable[[], None]] = None,
        on_ui_show: Optional[Callable[[], None]] = None,
    ) -> None:
        self.bridge = bridge
        self._requested_port = default_local_gateway_port() if port is None else int(port)
        self.port = self._requested_port
        self.bind = "127.0.0.1"
        self.mode = str(mode or "desktop")
        self.allow_remote_shutdown = bool(allow_remote_shutdown)
        self._on_shutdown = on_shutdown
        self._on_ui_show = on_ui_show
        self.local_token: str = str(local_token or "").strip() or secrets.token_urlsafe(32)

        self._clients = []
        self._clients_lock = threading.Lock()
        self._client_locks: Dict[Any, threading.Lock] = {}
        self._outbound_queues: Dict[Any, "queue_mod.Queue"] = {}
        self._outbound_threads: Dict[Any, threading.Thread] = {}
        self._outbound_dropped = 0
        self._replay = EventReplayBuffer(_REPLAY_BUFFER_MAX)
        self._event_seq = 0
        self._replay_buffer = self._replay.items
        self._preview_upstreams: Dict[str, str] = {}

        self._auth_lock = threading.Lock()
        self._login_codes: Dict[str, float] = {}
        self._sessions: Dict[str, float] = {}
        self._ws_cookie_authed: Dict[int, bool] = {}

        self._rpc_pool: Optional[ThreadPoolExecutor] = None
        self._rpc_pool_lock = threading.Lock()
        from core.ui_shell_browser import UiShellBrowserProxy

        self._shell_browser_proxy = UiShellBrowserProxy(wake_shell=self._wake_ui_shell)
        self._shell_browser_ws = None
        self._shell_browser_ws_lock = threading.Lock()
        self._server = None
        self._thread: Optional[threading.Thread] = None

    def _wake_ui_shell(self) -> None:
        cb = self._on_ui_show
        if callable(cb):
            cb()

    def has_shell_browser(self) -> bool:
        return self._shell_browser_proxy.is_connected()

    def supports_shell_browser(self) -> bool:
        return sys.platform == "win32" and (
            self.mode == "desktop_host" or self.has_shell_browser()
        )

    def get_shell_browser_proxy(
        self,
        *,
        on_state: Optional[Callable[[Dict[str, Any]], None]] = None,
        on_disconnect: Optional[Callable[[], None]] = None,
    ):
        self._shell_browser_proxy.set_callbacks(
            on_state=on_state,
            on_disconnect=on_disconnect,
            wake_shell=self._wake_ui_shell,
        )
        return self._shell_browser_proxy

    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}" if self.port else ""

    def client_count(self) -> int:
        with self._clients_lock:
            return len(self._clients)

    def _allowed_ports(self) -> Set[int]:
        ports = {self.port} if self.port else set()
        if not getattr(sys, "frozen", False):
            ports.add(5173)
        return ports

    def _verify_local_token(self, token: Any) -> bool:
        if not isinstance(token, str) or not token:
            return False
        try:
            return secrets.compare_digest(token, self.local_token)
        except Exception:
            return False

    def create_browser_login_code(self) -> str:
        code = secrets.token_urlsafe(24)
        now = time.time()
        with self._auth_lock:
            expired = [k for k, exp in self._login_codes.items() if exp <= now]
            for k in expired:
                self._login_codes.pop(k, None)
            self._login_codes[code] = now + _LOGIN_CODE_TTL_SECONDS
        return code

    def _consume_login_code(self, code: str) -> bool:
        clean = str(code or "").strip()
        if not clean:
            return False
        now = time.time()
        with self._auth_lock:
            exp = self._login_codes.pop(clean, None)
        return exp is not None and exp > now

    def _mint_session(self) -> str:
        sid = secrets.token_urlsafe(32)
        now = time.time()
        with self._auth_lock:
            expired = [k for k, exp in self._sessions.items() if exp <= now]
            for k in expired:
                self._sessions.pop(k, None)
            self._sessions[sid] = now + _SESSION_TTL_SECONDS
        return sid

    def _verify_session_cookie(self, request) -> bool:
        try:
            cookie_hdr = request.headers.get("Cookie") or ""
        except Exception:
            cookie_hdr = ""
        if not cookie_hdr:
            return False
        jar = SimpleCookie()
        try:
            jar.load(cookie_hdr)
        except Exception:
            return False
        morsel = jar.get(_SESSION_COOKIE_NAME)
        if morsel is None:
            return False
        sid = str(morsel.value or "").strip()
        if not sid:
            return False
        now = time.time()
        with self._auth_lock:
            exp = self._sessions.get(sid)
            if exp is None or exp <= now:
                self._sessions.pop(sid, None)
                return False
            self._sessions[sid] = now + _SESSION_TTL_SECONDS
            return True

    def _bearer_or_header_token(self, request) -> str:
        try:
            auth = request.headers.get("Authorization") or ""
        except Exception:
            auth = ""
        if auth.lower().startswith("bearer "):
            return auth[7:].strip()
        try:
            return (request.headers.get("X-YC-Token") or "").strip()
        except Exception:
            return ""

    def _http_authed(self, request, query_token: str = "") -> bool:
        if self._verify_session_cookie(request):
            return True
        if self._verify_local_token(query_token):
            return True
        return self._verify_local_token(self._bearer_or_header_token(request))

    def _get_rpc_pool(self) -> ThreadPoolExecutor:
        with self._rpc_pool_lock:
            if self._rpc_pool is None:
                self._rpc_pool = ThreadPoolExecutor(
                    max_workers=16, thread_name_prefix="gw-rpc"
                )
            return self._rpc_pool

    def _register_and_collect_replay(self, ws) -> None:
        with self._clients_lock:
            self._clients.append(ws)
            self._client_locks[ws] = threading.Lock()
            outbound: queue_mod.Queue = queue_mod.Queue(maxsize=_OUTBOUND_QUEUE_MAX)
            self._outbound_queues[ws] = outbound
            sender = threading.Thread(
                target=self._outbound_sender_loop,
                args=(ws, outbound),
                name=f"gw-outbound-{id(ws):x}",
                daemon=True,
            )
            self._outbound_threads[ws] = sender
            sender.start()

    def _outbound_sender_loop(self, ws, outbound: "queue_mod.Queue") -> None:
        while True:
            item = outbound.get()
            try:
                if item is None:
                    return
                self._safe_send(ws, item)
            finally:
                outbound.task_done()

    def _shutdown_outbound(self, ws) -> None:
        outbound = self._outbound_queues.pop(ws, None)
        self._outbound_threads.pop(ws, None)
        if outbound is not None:
            try:
                outbound.put_nowait(None)
            except queue_mod.Full:
                pass

    def wait_outbound_drain(self, timeout: float = 5.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self._clients_lock:
                queues = list(self._outbound_queues.values())
            if all(q.unfinished_tasks == 0 for q in queues):
                return True
            time.sleep(0.01)
        return False

    def _safe_send(self, ws, payload: str) -> bool:
        with self._clients_lock:
            lock = self._client_locks.get(ws)
        if lock is None:
            return False
        with lock:
            try:
                ws.send(payload)
                return True
            except Exception:
                return False

    def _send_control(self, ws, event_type: str, data: dict) -> None:
        payload = json.dumps({"type": event_type, "data": data}, ensure_ascii=False)
        self._safe_send(ws, payload)

    def _admission_plan(self, last_boot_id, last_seq):
        with self._clients_lock:
            if not last_boot_id or last_boot_id != PROCESS_BOOT_ID:
                return "reset", "boot", []
            if not self._replay_buffer:
                return "reset", "gap", []
            oldest = self._replay_buffer[0][0]
            if last_seq is None or oldest > int(last_seq) + 1:
                return "reset", "gap", []
            items = [
                payload for seq, payload in self._replay_buffer
                if seq > int(last_seq)
            ]
            return "replay", "", items

    def _send_replay(self, ws, replay_items) -> None:
        if not replay_items:
            return
        self._send_control_raw_frames(ws, replay_items)

    def _send_control_raw_frames(self, ws, replay_items) -> None:
        payload = json.dumps(
            {"type": "replay", "frames": list(replay_items)},
            ensure_ascii=False,
        )
        self._safe_send(ws, payload)

    def _stamp_and_buffer_locked(self, payload: str) -> str:
        stamped = self._replay.stamp(payload)
        self._event_seq = self._replay.seq
        return stamped

    def broadcast(self, payload: str, event_type: str = "") -> None:
        with self._clients_lock:
            clients = list(self._clients)
            if event_type in _LOCAL_REPLAYABLE_EVENT_TYPES:
                payload = self._stamp_and_buffer_locked(payload)
        for client in clients:
            outbound = self._outbound_queues.get(client)
            if outbound is None:
                self._safe_send(client, payload)
                continue
            try:
                outbound.put_nowait(payload)
            except queue_mod.Full:
                self._outbound_dropped += 1
                if self._outbound_dropped % _OUTBOUND_DROP_WARN_EVERY == 1:
                    logger.warning(
                        "LocalGateway 出站队列已满，丢弃事件（累计 %d 条）",
                        self._outbound_dropped,
                    )

    def _capabilities(self, client_kind: str = "") -> Dict[str, Any]:
        in_process_window = (
            self.bridge is not None and getattr(self.bridge, "_window", None) is not None
        )
        shell_browser_ok = (
            client_kind == "desktop_shell" and self.supports_shell_browser()
        )
        return {
            "local_os_dialogs": True,
            "embedded_browser": bool(in_process_window or shell_browser_ok),
            "screen_snip": True,
            "desktop_pet": True,
            "http_upload": True,
        }

    def _handle_shell_browser_ws(self, ws) -> None:
        ws_send_lock = threading.Lock()

        def _send_raw(payload: str) -> None:
            with ws_send_lock:
                ws.send(payload)

        with self._shell_browser_ws_lock:
            self._shell_browser_ws = ws
        try:
            _send_raw(
                json.dumps(
                    {
                        "type": "hello",
                        "role": "ui_shell_browser",
                        "boot_id": PROCESS_BOOT_ID,
                    },
                    ensure_ascii=False,
                )
            )
        except Exception:
            with self._shell_browser_ws_lock:
                if self._shell_browser_ws is ws:
                    self._shell_browser_ws = None
            return
        conn_id = self._shell_browser_proxy.attach_connection(_send_raw)
        try:
            for raw in ws:
                try:
                    msg = json.loads(raw)
                except Exception:
                    continue
                if isinstance(msg, dict):
                    self._shell_browser_proxy.handle_message(msg)
        except Exception:
            logger.debug("UI 壳内置浏览器 WS 循环退出", exc_info=True)
        finally:
            with self._shell_browser_ws_lock:
                if self._shell_browser_ws is ws:
                    self._shell_browser_ws = None
            self._shell_browser_proxy.detach_connection(conn_id)

    def _handle_ws(self, ws) -> None:
        conn_id = id(ws)
        with self._auth_lock:
            cookie_authed = bool(self._ws_cookie_authed.pop(conn_id, False))
        try:
            try:
                raw = ws.recv(timeout=10)
            except Exception:
                raw = None
            try:
                msg = json.loads(raw) if isinstance(raw, (str, bytes)) else None
            except Exception:
                msg = None

            token = msg.get("token") if isinstance(msg, dict) else None
            token_ok = self._verify_local_token(token)
            if not token_ok and not cookie_authed:
                try:
                    ws.close(code=4401, reason="invalid token")
                except Exception:
                    pass
                return

            last_seq = None
            last_boot_id = None
            client_kind = "local_browser" if cookie_authed and not token_ok else "desktop_shell"
            if isinstance(msg, dict):
                if isinstance(msg.get("client_kind"), str) and msg.get("client_kind").strip():
                    client_kind = msg.get("client_kind").strip()
                if msg.get("last_seq") is not None:
                    try:
                        last_seq = int(msg["last_seq"])
                    except (TypeError, ValueError):
                        last_seq = None
                if isinstance(msg.get("last_boot_id"), str):
                    last_boot_id = msg.get("last_boot_id").strip() or None

            if client_kind == "ui_shell_browser":
                if not token_ok:
                    try:
                        ws.close(code=4403, reason="local token required")
                    except Exception:
                        pass
                    return
                self._handle_shell_browser_ws(ws)
                return

            self._register_and_collect_replay(ws)
            self._send_control(
                ws,
                "hello",
                {
                    "boot_id": PROCESS_BOOT_ID,
                    "trust": ClientTrust.LOCAL_TRUSTED,
                    "client_kind": client_kind,
                    "protocol_version": 2,
                    "capabilities": self._capabilities(client_kind),
                },
            )
            if last_boot_id is not None or last_seq is not None:
                kind, reason, replay_items = self._admission_plan(last_boot_id, last_seq)
                if kind == "reset":
                    self._send_control(
                        ws,
                        "seq_reset",
                        {
                            "boot_id": PROCESS_BOOT_ID,
                            "reason": reason,
                            "resync_required": True,
                        },
                    )
                elif replay_items:
                    self._send_replay(ws, replay_items)

            conn_sem = threading.Semaphore(32)

            def _run_rpc(message_raw: str) -> None:
                try:
                    self._route_message(ws, message_raw)
                except Exception:
                    logger.debug("LocalGateway WS RPC 执行异常", exc_info=True)
                finally:
                    conn_sem.release()

            try:
                pool = self._get_rpc_pool()
                for raw in ws:
                    conn_sem.acquire()
                    try:
                        pool.submit(_run_rpc, raw)
                    except Exception:
                        conn_sem.release()
                        break
            finally:
                with self._clients_lock:
                    try:
                        self._clients.remove(ws)
                    except ValueError:
                        pass
                    self._client_locks.pop(ws, None)
                self._shutdown_outbound(ws)
        finally:
            with self._auth_lock:
                self._ws_cookie_authed.pop(conn_id, None)

    def _route_message(self, ws, raw: str) -> None:
        try:
            msg = json.loads(raw)
        except Exception:
            return
        if not isinstance(msg, dict):
            return
        if msg.get("type") == "ping" and "method" not in msg:
            self._safe_send(ws, json.dumps({"type": "pong"}))
            return
        method = msg.get("method")
        args = msg.get("args") or {}
        msg_id = msg.get("id")
        result = self.dispatch_rpc(method, args)
        error = result.get("error") if isinstance(result, dict) else None
        if isinstance(error, dict) and error.get("code") == "method_not_allowed":
            self._safe_send(ws, json.dumps({"id": msg_id, "error": "method not allowed"}))
            return
        self._safe_send(
            ws, json.dumps({"id": msg_id, "result": result}, ensure_ascii=False)
        )

    def dispatch_rpc(self, method, args) -> Dict[str, Any]:
        if not isinstance(method, str) or not method:
            return {"error": {"code": "method_not_allowed"}}
        if method.startswith("_") or method in _BLOCKED_LOCAL_RPC_METHODS:
            return {"error": {"code": "method_not_allowed"}}
        return self._call_bridge(method, args)

    def _call_bridge(self, method: str, args) -> Dict[str, Any]:
        if self.bridge is None:
            return {"ok": False, "msg": "bridge 未初始化"}
        fn = getattr(self.bridge, method, None)
        if fn is None:
            return {"ok": False, "msg": "未知方法"}
        try:
            if isinstance(args, list):
                return fn(*args)
            if isinstance(args, dict):
                return fn(**args)
            return fn()
        except Exception as e:
            logger.exception("LocalGateway RPC %s 执行失败", method)
            return {"ok": False, "msg": f"内部方法执行失败（{type(e).__name__}），详见桌面端日志"}

    def _serve_http(self, connection, request) -> Optional[Response]:
        allowed_ports = self._allowed_ports()
        try:
            host_hdr = request.headers.get("Host") or ""
            origin_hdr = request.headers.get("Origin") or ""
        except Exception:
            host_hdr = ""
            origin_hdr = ""
        if allowed_ports and not is_loopback_host(host_hdr, allowed_ports):
            return self._http_response(403, "forbidden host", "text/plain; charset=utf-8")
        if origin_hdr and allowed_ports and not is_allowed_local_origin(origin_hdr, allowed_ports):
            return self._http_response(403, "forbidden origin", "text/plain; charset=utf-8")

        parsed = urlparse(request.path)
        path = parsed.path or "/"
        upgrade = ""
        try:
            upgrade = (request.headers.get("Upgrade") or "").lower()
        except Exception:
            upgrade = ""
        if upgrade == "websocket":
            if path not in ("/", "/ws"):
                return self._http_404()
            cookie_ok = self._verify_session_cookie(request)
            with self._auth_lock:
                self._ws_cookie_authed[id(connection)] = cookie_ok
            return None

        method = (getattr(request, "method", "GET") or "GET").upper()
        if path == "/health":
            body = json.dumps(
                {
                    "ok": True,
                    "boot_id": PROCESS_BOOT_ID,
                    "port": self.port,
                    "mode": self.mode,
                },
                ensure_ascii=False,
            )
            return self._http_response(
                200, body, "application/json; charset=utf-8", cache_control="no-store"
            )

        if path == "/auth/session":
            q_tok = (parse_qs(parsed.query).get("local_token") or [""])[0]
            hdr_tok = self._bearer_or_header_token(request)
            if not (self._verify_local_token(hdr_tok) or self._verify_local_token(q_tok)):
                return self._http_response(401, "unauthorized", "text/plain; charset=utf-8")
            sid = self._mint_session()
            headers = Headers()
            headers["Set-Cookie"] = (
                f"{_SESSION_COOKIE_NAME}={sid}; HttpOnly; SameSite=Strict; Path=/"
            )
            headers["Cache-Control"] = "no-store"
            headers["Content-Length"] = "0"
            return Response(204, HTTPStatus.NO_CONTENT.phrase, headers, b"")

        if path == "/auth/exchange":
            code = (parse_qs(parsed.query).get("code") or [""])[0]
            if not self._consume_login_code(code):
                return self._http_response(403, "invalid or expired code", "text/plain; charset=utf-8")
            sid = self._mint_session()
            headers = Headers()
            headers["Location"] = "/"
            headers["Set-Cookie"] = (
                f"{_SESSION_COOKIE_NAME}={sid}; HttpOnly; SameSite=Strict; Path=/"
            )
            headers["Cache-Control"] = "no-store"
            headers["Content-Length"] = "0"
            return Response(302, HTTPStatus.FOUND.phrase, headers, b"")

        if path == "/api/daemon/shutdown" and method == "POST":
            if not self.allow_remote_shutdown:
                return self._http_404()
            if not self._verify_local_token(self._bearer_or_header_token(request)):
                return self._http_response(401, "unauthorized", "text/plain; charset=utf-8")
            if self._on_shutdown is not None:
                threading.Thread(
                    target=self._on_shutdown, daemon=True, name="gw-shutdown-trigger"
                ).start()
            return self._http_response(
                200,
                json.dumps({"ok": True}, ensure_ascii=False),
                "application/json; charset=utf-8",
                cache_control="no-store",
            )

        if path == "/api/ui/show" and method == "POST":
            if self._on_ui_show is None:
                return self._http_404()
            if not self._verify_local_token(self._bearer_or_header_token(request)):
                return self._http_response(401, "unauthorized", "text/plain; charset=utf-8")
            threading.Thread(
                target=self._on_ui_show, daemon=True, name="gw-ui-show-trigger"
            ).start()
            return self._http_response(
                200,
                json.dumps({"ok": True}, ensure_ascii=False),
                "application/json; charset=utf-8",
                cache_control="no-store",
            )

        if path.startswith("/media/"):
            return self._serve_media(path, parsed.query, request, method)

        if path.startswith("/computer-preview/"):
            return self._serve_computer_preview(path, parsed.query, request)

        if path in ("/", "/index.html"):
            q_tok = (parse_qs(parsed.query).get("local_token") or [""])[0]
            resp = self._serve_index()
            if resp.status_code == 200 and self._verify_local_token(q_tok):
                sid = self._mint_session()
                resp.headers["Set-Cookie"] = (
                    f"{_SESSION_COOKIE_NAME}={sid}; HttpOnly; SameSite=Strict; Path=/"
                )
            return resp
        if path in ("/m", "/m/") or path == "/m/index.html":
            return self._serve_mobile_index()
        if path == "/m/mobile-shim.js":
            return self._serve_mobile_shim()
        if path.startswith("/m/"):
            return self._serve_mobile_static(path)
        return self._serve_static(path)

    def _serve_media(self, path: str, query: str, request, method: str) -> Response:
        from core.media_server import media_server, serve_media_request

        blob_name = path[len("/media/"):]
        if "/" in blob_name:
            return self._http_404()
        query_token = (parse_qs(query).get("t") or [""])[0]
        range_header = ""
        try:
            range_header = request.headers.get("Range") or ""
        except Exception:
            range_header = ""
        cookie_ok = self._verify_session_cookie(request)
        header_tok = self._bearer_or_header_token(request)

        def _check(tok: str) -> bool:
            if media_server.check_token(tok) or self._verify_local_token(tok):
                return True
            return cookie_ok or self._verify_local_token(header_tok)

        status, resp_headers, body = serve_media_request(
            blob_name, query_token, range_header, method, _check
        )
        headers = Headers()
        for k, v in resp_headers.items():
            headers[k] = v
        return Response(status, HTTPStatus(status).phrase, headers, body)

    def _serve_computer_preview(self, path: str, query: str, request) -> Response:
        query_token = (parse_qs(query).get("t") or [""])[0]
        if not self._http_authed(request, query_token):
            return self._http_response(401, "unauthorized", "text/plain; charset=utf-8")
        upstream = self._preview_upstreams.get(path)
        if not upstream or not upstream.startswith("http://127.0.0.1"):
            return self._http_404()
        try:
            import urllib.request

            with urllib.request.urlopen(upstream, timeout=3) as response:
                body = response.read()
                content_type = response.headers.get("Content-Type") or "image/png"
        except Exception:
            return self._http_404()
        return self._http_response(200, body, content_type)

    @staticmethod
    def _dist_dir() -> str:
        return os.path.join(_base_dir(), "frontend", "dist")

    @staticmethod
    def _mobile_dist_dir() -> str:
        return os.path.join(_base_dir(), "frontend-mobile", "dist")

    def _http_response(
        self,
        status_code: int,
        body,
        content_type: str,
        cache_control: Optional[str] = None,
    ) -> Response:
        if isinstance(body, str):
            body = body.encode("utf-8")
        headers = Headers()
        headers["Content-Type"] = content_type
        headers["Content-Length"] = str(len(body))
        if cache_control:
            headers["Cache-Control"] = cache_control
        return Response(status_code, HTTPStatus(status_code).phrase, headers, body)

    def _http_404(self) -> Response:
        return self._http_response(404, "not found", "text/plain; charset=utf-8")

    def _serve_index(self) -> Response:
        index_path = os.path.join(self._dist_dir(), "index.html")
        try:
            with open(index_path, "rb") as f:
                data = f.read()
        except OSError:
            return self._http_404()
        return self._http_response(
            200, data, "text/html; charset=utf-8", cache_control="no-store"
        )

    def _serve_static(self, path: str) -> Response:
        dist = os.path.normpath(self._dist_dir())
        rel = path.lstrip("/") or "index.html"
        full = os.path.normpath(os.path.join(dist, rel))
        if full != dist and not full.startswith(dist + os.sep):
            return self._http_404()
        if not os.path.isfile(full):
            return self._http_404()
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        try:
            with open(full, "rb") as f:
                data = f.read()
        except OSError:
            return self._http_404()
        cache_ctl = "public, max-age=31536000, immutable" if path.startswith("/assets/") else None
        return self._http_response(200, data, ctype, cache_control=cache_ctl)

    def _serve_mobile_index(self) -> Response:
        index_path = os.path.join(self._mobile_dist_dir(), "index.html")
        try:
            with open(index_path, "r", encoding="utf-8") as f:
                html = f.read()
        except OSError:
            return self._http_404()
        html = html.replace(
            "</head>", '<script src="/m/mobile-shim.js"></script></head>', 1
        )
        return self._http_response(
            200, html, "text/html; charset=utf-8", cache_control="no-store"
        )

    def _serve_mobile_shim(self) -> Response:
        from core.lan_server import _MOBILE_SHIM_FALLBACK_JS

        shim_path = os.path.join(_base_dir(), "frontend", "mobile-shim.js")
        try:
            with open(shim_path, "rb") as f:
                data = f.read()
        except OSError:
            data = _MOBILE_SHIM_FALLBACK_JS.encode("utf-8")
        return self._http_response(
            200, data, "application/javascript; charset=utf-8", cache_control="no-store"
        )

    def _serve_mobile_static(self, path: str) -> Response:
        dist = os.path.normpath(self._mobile_dist_dir())
        rel = path[len("/m/"):] if path.startswith("/m/") else path.lstrip("/")
        full = os.path.normpath(os.path.join(dist, rel))
        if full != dist and not full.startswith(dist + os.sep):
            return self._http_404()
        if not os.path.isfile(full):
            last_seg = rel.rstrip("/").split("/")[-1] if rel.rstrip("/") else ""
            if "." not in last_seg:
                return self._serve_mobile_index()
            return self._http_404()
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        try:
            with open(full, "rb") as f:
                data = f.read()
        except OSError:
            return self._http_404()
        return self._http_response(200, data, ctype)

    def start(self, *, strict_port: bool = False) -> Dict[str, Any]:
        try:
            self._server = self._serve(self._requested_port)
        except OSError:
            if strict_port:
                raise
            self._server = self._serve(0)
        self.port = self._server.socket.getsockname()[1]
        self._thread = threading.Thread(
            target=self._serve_forever_quiet,
            args=(self._server,),
            daemon=True,
            name="local-gateway-server",
        )
        self._thread.start()
        return {"ok": True, "host": self.bind, "port": self.port, "url": self.base_url()}

    def _serve(self, port: int):
        return serve(
            self._handle_ws,
            host=self.bind,
            port=port,
            process_request=self._serve_http,
            max_size=70 * 1024 * 1024,
        )

    @staticmethod
    def _serve_forever_quiet(server) -> None:
        try:
            server.serve_forever()
        except OSError as exc:
            if getattr(exc, "winerror", None) == 10038 or getattr(exc, "errno", None) == 10038:
                return
            raise

    def stop(self) -> None:
        with self._shell_browser_ws_lock:
            shell_ws = self._shell_browser_ws
            self._shell_browser_ws = None
        if shell_ws is not None:
            try:
                shell_ws.close()
            except Exception:
                pass
        self._shell_browser_proxy.close_all()
        for ws in list(self._outbound_queues):
            self._shutdown_outbound(ws)
        with self._rpc_pool_lock:
            pool = self._rpc_pool
            self._rpc_pool = None
        if pool is not None:
            try:
                pool.shutdown(wait=False, cancel_futures=True)
            except Exception:
                pass
        server = self._server
        self._server = None
        if server is not None:
            try:
                server.shutdown()
            except Exception:
                pass

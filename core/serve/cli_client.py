from __future__ import annotations

import json
import queue
import sys
import threading
import time
from concurrent.futures import Future
from typing import Any, Callable, Dict, Optional

from websockets.sync.client import connect

from core.serve.daemon import discover_running_daemon


class DaemonWsClient:
    """CLI / 无头客户端附着到本地统一网关的 WebSocket RPC 客户端。"""

    def __init__(
        self,
        port: int,
        token: str,
        *,
        host: str = "127.0.0.1",
        client_kind: str = "cli",
        on_event: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> None:
        self.host = host
        self.port = int(port)
        self.token = token
        self.client_kind = client_kind
        self.on_event = on_event

        self.events: "queue.Queue[Dict[str, Any]]" = queue.Queue()
        self.hello: Dict[str, Any] = {}
        self._ws = None
        self._reader_thread: Optional[threading.Thread] = None
        self._send_lock = threading.Lock()
        self._pending_lock = threading.Lock()
        self._pending: Dict[int, Future] = {}
        self._seq = 0
        self._closed = False

    def connect(self, timeout: float = 5.0) -> Dict[str, Any]:
        url = f"ws://{self.host}:{self.port}/ws"
        try:
            self._ws = connect(url, proxy=None, open_timeout=timeout, max_size=70 * 1024 * 1024)
        except TypeError:
            self._ws = connect(url, open_timeout=timeout, max_size=70 * 1024 * 1024)
        self._ws.send(
            json.dumps(
                {"token": self.token, "client_kind": self.client_kind},
                ensure_ascii=False,
            )
        )
        raw = self._ws.recv(timeout=timeout)
        first = json.loads(raw)
        if isinstance(first, dict) and first.get("type") == "hello":
            self.hello = dict(first.get("data") or {})
        self._reader_thread = threading.Thread(
            target=self._reader_loop, daemon=True, name="daemon-cli-ws-reader"
        )
        self._reader_thread.start()
        return self.hello

    def _reader_loop(self) -> None:
        try:
            for raw in self._ws:
                try:
                    msg = json.loads(raw)
                except Exception:
                    continue
                if not isinstance(msg, dict):
                    continue
                if "id" in msg and msg["id"] is not None:
                    with self._pending_lock:
                        fut = self._pending.pop(msg["id"], None)
                    if fut is not None and not fut.done():
                        if msg.get("error"):
                            fut.set_exception(RuntimeError(str(msg["error"])))
                        else:
                            fut.set_result(msg.get("result"))
                    continue
                if msg.get("type") == "pong":
                    continue
                self.events.put(msg)
                if self.on_event is not None:
                    try:
                        self.on_event(msg)
                    except Exception:
                        pass
        except Exception:
            pass
        finally:
            self._closed = True
            with self._pending_lock:
                pending = list(self._pending.values())
                self._pending.clear()
            for fut in pending:
                if not fut.done():
                    fut.set_exception(ConnectionError("Daemon 连接已断开"))

    def call(
        self,
        method: str,
        args: Any = None,
        *,
        timeout: Optional[float] = 30.0,
    ) -> Any:
        if self._ws is None or self._closed:
            raise ConnectionError("未连接到 Daemon")
        fut: Future = Future()
        with self._pending_lock:
            self._seq += 1
            msg_id = self._seq
            self._pending[msg_id] = fut
        payload = json.dumps(
            {"method": method, "args": args if args is not None else [], "id": msg_id},
            ensure_ascii=False,
        )
        try:
            with self._send_lock:
                self._ws.send(payload)
        except Exception:
            with self._pending_lock:
                self._pending.pop(msg_id, None)
            raise
        return fut.result(timeout=timeout)

    def close(self) -> None:
        self._closed = True
        ws = self._ws
        self._ws = None
        if ws is not None:
            try:
                ws.close()
            except Exception:
                pass


def _resolve_daemon_info(daemon_info: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if daemon_info is not None:
        return daemon_info
    return discover_running_daemon()


def run_attached_headless(
    prompt: str,
    *,
    session_name: Optional[str] = None,
    daemon_info: Optional[Dict[str, Any]] = None,
) -> int:
    info = _resolve_daemon_info(daemon_info)
    if not info:
        print("🚨 未检测到正在运行的星瑶Code Daemon（请先运行 ycode serve 或启动桌面端）", file=sys.stderr)
        return 2

    text = sys.stdin.read() if prompt == "-" else str(prompt or "")
    client = DaemonWsClient(
        int(info["port"]),
        str(info["token"]),
        host=str(info.get("host") or "127.0.0.1"),
        client_kind="cli_headless",
    )
    client.connect()
    try:
        init = client.call("get_initial_state") or {}
        target_session = session_name or str(init.get("current_session") or "default")
        if session_name and session_name != init.get("current_session"):
            client.call("switch_session", [session_name])
        res = client.call(
            "send_user_message",
            {"text": text, "session_name": target_session},
        )
        if isinstance(res, dict) and res.get("ok") is False:
            print(res.get("msg") or "发送失败", file=sys.stderr)
            return 1

        while True:
            try:
                ev = client.events.get(timeout=0.5)
            except queue.Empty:
                if client._closed:
                    return 1
                continue
            etype = ev.get("type")
            data = ev.get("data") or {}
            ev_session = data.get("session") or data.get("session_name")
            if ev_session and ev_session != target_session:
                continue
            if etype == "token_delta":
                sys.stdout.write(str(data.get("text") or ""))
                sys.stdout.flush()
            elif etype == "tool_start":
                name = data.get("name") or data.get("tool") or "tool"
                print(f"\n[tool] {name}...", file=sys.stderr)
            elif etype == "permission_request":
                req_id = data.get("request_id")
                if req_id:
                    client.call("respond_permission", [req_id, "allow_once"])
            elif etype == "turn_finish":
                print()
                return 0
            elif etype == "turn_cancelled":
                print("\n[cancelled]", file=sys.stderr)
                return 130
            elif etype == "turn_error":
                print(f"\n🚨 {data.get('error') or data.get('msg') or '执行失败'}", file=sys.stderr)
                return 1
    except KeyboardInterrupt:
        try:
            client.call("stop_generation", [])
        except Exception:
            pass
        return 130
    finally:
        client.close()


def run_attached_cli(
    *,
    session_name: Optional[str] = None,
    daemon_info: Optional[Dict[str, Any]] = None,
) -> int:
    info = _resolve_daemon_info(daemon_info)
    if not info:
        print("🚨 未检测到正在运行的星瑶Code Daemon（请先运行 ycode serve 或启动桌面端）", file=sys.stderr)
        return 2

    client = DaemonWsClient(
        int(info["port"]),
        str(info["token"]),
        host=str(info.get("host") or "127.0.0.1"),
        client_kind="cli_attach",
    )
    client.connect()
    try:
        init = client.call("get_initial_state") or {}
        current_session = session_name or str(init.get("current_session") or "default")
        if session_name and session_name != init.get("current_session"):
            client.call("switch_session", [session_name])
        model_name = init.get("active_model_name") or init.get("active_model_id") or ""
        print(
            f"已连接到星瑶Code Daemon (http://{info.get('host', '127.0.0.1')}:{info['port']})"
            f" · 会话: {current_session} · 模型: {model_name}"
        )
        print("输入消息发送给 Agent；支持 /sessions, /switch <名称>, /stop, /browser, /quit")

        turn_done = threading.Event()
        turn_done.set()

        def _print_events():
            while not client._closed:
                try:
                    ev = client.events.get(timeout=0.2)
                except queue.Empty:
                    continue
                etype = ev.get("type")
                data = ev.get("data") or {}
                if etype == "token_delta":
                    sys.stdout.write(str(data.get("text") or ""))
                    sys.stdout.flush()
                elif etype == "tool_start":
                    print(f"\n[tool] {data.get('name') or data.get('tool') or 'tool'}...")
                elif etype == "permission_request":
                    req_id = data.get("request_id")
                    desc = data.get("title") or data.get("tool") or "操作"
                    print(f"\n[权限请求] {desc} (自动放行或输入 /stop 中止)")
                    if req_id:
                        try:
                            client.call("respond_permission", [req_id, "allow_once"])
                        except Exception:
                            pass
                elif etype in ("turn_finish", "turn_cancelled", "turn_error"):
                    if etype == "turn_error":
                        print(f"\n🚨 {data.get('error') or data.get('msg') or '执行失败'}")
                    else:
                        print()
                    turn_done.set()

        printer = threading.Thread(target=_print_events, daemon=True)
        printer.start()

        while True:
            try:
                line = input("\nycode> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if not line:
                continue
            if line in ("/quit", "/exit"):
                break
            if line == "/stop":
                client.call("stop_generation", [])
                continue
            if line == "/browser":
                res = client.call("open_in_local_browser", [])
                print(res)
                continue
            if line == "/sessions":
                res = client.call("get_sessions", [])
                print(json.dumps(res, ensure_ascii=False, indent=2))
                continue
            if line.startswith("/switch "):
                target = line[len("/switch "):].strip()
                if target:
                    client.call("switch_session", [target])
                    current_session = target
                    print(f"已切换会话: {current_session}")
                continue

            turn_done.clear()
            res = client.call(
                "send_user_message",
                {"text": line, "session_name": current_session},
            )
            if isinstance(res, dict) and res.get("ok") is False:
                print(f"🚨 {res.get('msg') or '发送失败'}")
                turn_done.set()
                continue
            try:
                while not turn_done.wait(timeout=0.2):
                    pass
            except KeyboardInterrupt:
                client.call("stop_generation", [])
                turn_done.set()
        return 0
    finally:
        client.close()

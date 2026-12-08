from __future__ import annotations

import hashlib
import json
import os
import socket
import time
import urllib.error
import urllib.request
from http.cookiejar import CookieJar

import pytest
from websockets.exceptions import ConnectionClosedError
from websockets.sync.client import connect

from core.gateway_server import LocalGateway
from core.lan_server import ClientTrust, LanServer, PROCESS_BOOT_ID
from core.media_server import media_server
from core.media_store import MEDIA_BLOBS_DIR


class _StubBridge:
    def __init__(self):
        self._window = object()
        self.calls = []
        self.dropped = []

    def get_initial_state(self):
        return {"ok": True, "current_session": "default"}

    def save_ui_layout(self, layout=None):
        self.calls.append(("save_ui_layout", layout))
        return {"ok": True, "saved": layout}

    def send_user_message(self, text="", session_name="default", turn_source="local"):
        self.calls.append(("send_user_message", text, session_name, turn_source))
        return {"ok": True, "turn_source": turn_source}

    def slow_op(self, delay=1.2):
        time.sleep(float(delay))
        return {"ok": True, "slow": True}

    def fast_op(self):
        return {"ok": True, "fast": True}

    def push_dropped_paths(self, items):
        self.dropped.append(items)
        return {"ok": True, "count": len(items)}

    def open_in_local_browser(self):
        return {"ok": True}

    def drain_js_queue(self):
        return None


def _raw_http_get(host: str, port: int, path: str, headers: dict[str, str]) -> tuple[int, str]:
    with socket.create_connection((host, port), timeout=3) as sock:
        req_lines = [f"GET {path} HTTP/1.1"]
        for k, v in headers.items():
            req_lines.append(f"{k}: {v}")
        req_lines.append("Connection: close")
        req_lines.append("")
        req_lines.append("")
        sock.sendall("\r\n".join(req_lines).encode("ascii"))
        data = b""
        while True:
            chunk = sock.recv(4096)
            if not chunk:
                break
            data += chunk
    text = data.decode("utf-8", errors="replace")
    status_line = text.splitlines()[0]
    code = int(status_line.split()[1])
    return code, text


def test_local_gateway_binds_loopback_and_enforces_host_origin():
    bridge = _StubBridge()
    gw = LocalGateway(bridge=bridge, port=0)
    info = gw.start(strict_port=True)
    try:
        assert info["host"] == "127.0.0.1"
        assert gw.bind == "127.0.0.1"

        code, _ = _raw_http_get("127.0.0.1", gw.port, "/health", {"Host": f"127.0.0.1:{gw.port}"})
        assert code == 200

        code_bad_host, _ = _raw_http_get("127.0.0.1", gw.port, "/health", {"Host": "evil.example:80"})
        assert code_bad_host == 403

        code_bad_origin, _ = _raw_http_get(
            "127.0.0.1",
            gw.port,
            "/health",
            {"Host": f"127.0.0.1:{gw.port}", "Origin": "https://evil.example"},
        )
        assert code_bad_origin == 403
    finally:
        gw.stop()


def test_token_isolation_and_capability_boundaries():
    bridge = _StubBridge()
    gw = LocalGateway(bridge=bridge, port=0)
    lan = LanServer(bridge=bridge, port=0, bind="127.0.0.1")
    gw.start(strict_port=True)
    lan.start(strict_port=True)
    try:
        pair = lan.get_bind_info(force_new=True)
        pair_token = pair["token"]

        # LanServer 绝不接受 LocalGateway 的 local_token
        with connect(f"ws://127.0.0.1:{lan.port}/", proxy=None) as ws:
            ws.send(json.dumps({"token": gw.local_token}))
            with pytest.raises(ConnectionClosedError) as exc:
                ws.recv(timeout=2)
            assert exc.value.rcvd is not None and exc.value.rcvd.code == 4401

        # LocalGateway 绝不接受 LanServer 的 pair_token
        with connect(f"ws://127.0.0.1:{gw.port}/ws", proxy=None) as ws:
            ws.send(json.dumps({"token": pair_token}))
            with pytest.raises(ConnectionClosedError) as exc:
                ws.recv(timeout=2)
            assert exc.value.rcvd is not None and exc.value.rcvd.code == 4401

        # LanServer 继续拦截桌面独占方法并强制 turn_source="lan"
        assert "open_in_local_browser" in LanServer.FORBIDDEN_METHODS
        assert "push_dropped_paths" in LanServer.FORBIDDEN_METHODS
        assert "attach_local_gateway" in LanServer.FORBIDDEN_METHODS
        assert lan.dispatch_rpc("open_in_local_browser", []) == {"error": {"code": "method_not_allowed"}}
        assert lan.dispatch_rpc("attach_local_gateway", [None]) == {"error": {"code": "method_not_allowed"}}
        assert gw.dispatch_rpc("attach_local_gateway", [None]) == {"error": {"code": "method_not_allowed"}}
        assert lan.dispatch_rpc("save_ui_layout", [{"a": 1}]) == {"error": {"code": "method_not_allowed"}}
        lan_res = lan.dispatch_rpc("send_user_message", {"text": "hi", "turn_source": "local"})
        assert lan_res["turn_source"] == "lan"

        # LocalGateway 放行 LOCAL_TRUSTED 方法且不强改 turn_source
        with connect(f"ws://127.0.0.1:{gw.port}/ws", proxy=None) as ws:
            ws.send(json.dumps({"token": gw.local_token, "client_kind": "desktop_shell"}))
            hello = json.loads(ws.recv(timeout=2))
            assert hello["type"] == "hello"
            assert hello["data"]["boot_id"] == PROCESS_BOOT_ID
            assert hello["data"]["trust"] == ClientTrust.LOCAL_TRUSTED
            assert hello["data"]["capabilities"]["embedded_browser"] is True

            ws.send(json.dumps({"id": 1, "method": "save_ui_layout", "args": [{"k": 1}]}))
            r1 = json.loads(ws.recv(timeout=2))
            assert r1["result"] == {"ok": True, "saved": {"k": 1}}

            ws.send(json.dumps({
                "id": 2,
                "method": "send_user_message",
                "args": {"text": "hello", "turn_source": "local"},
            }))
            r2 = json.loads(ws.recv(timeout=2))
            assert r2["result"]["turn_source"] == "local"

            # drain_js_queue 依然禁止 RPC 调用
            ws.send(json.dumps({"id": 3, "method": "drain_js_queue", "args": []}))
            r3 = json.loads(ws.recv(timeout=2))
            assert r3["error"] == "method not allowed"
    finally:
        lan.stop()
        gw.stop()


def test_auth_exchange_single_use_code_and_cookie_ws_auth():
    bridge = _StubBridge()
    gw = LocalGateway(bridge=bridge, port=0)
    gw.start(strict_port=True)
    try:
        code = gw.create_browser_login_code()

        class _NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                return None

        opener = urllib.request.build_opener(_NoRedirect)
        with pytest.raises(urllib.error.HTTPError) as exc:
            opener.open(f"http://127.0.0.1:{gw.port}/auth/exchange?code={code}", timeout=3)
        assert exc.value.code == 302
        set_cookie = exc.value.headers.get("Set-Cookie", "")
        assert "yc_local_session=" in set_cookie
        assert "HttpOnly" in set_cookie
        assert "SameSite=Strict" in set_cookie
        cookie_pair = set_cookie.split(";", 1)[0]

        # 一次性 code 不可复用
        with pytest.raises(urllib.error.HTTPError) as exc2:
            opener.open(f"http://127.0.0.1:{gw.port}/auth/exchange?code={code}", timeout=3)
        assert exc2.value.code == 403

        # 仅携带 HttpOnly Session Cookie（首帧不带 local_token）即可连接 WS
        with connect(
            f"ws://127.0.0.1:{gw.port}/ws",
            additional_headers={"Cookie": cookie_pair},
            proxy=None,
        ) as ws:
            ws.send(json.dumps({"token": "", "client_kind": "local_browser"}))
            hello = json.loads(ws.recv(timeout=2))
            assert hello["type"] == "hello"
            assert hello["data"]["client_kind"] == "local_browser"
    finally:
        gw.stop()


def test_concurrent_ws_rpc_no_head_of_line_blocking():
    bridge = _StubBridge()
    gw = LocalGateway(bridge=bridge, port=0)
    lan = LanServer(bridge=bridge, port=0, bind="127.0.0.1")
    gw.start(strict_port=True)
    lan.start(strict_port=True)
    try:
        # LocalGateway 并发校验：慢 RPC 阻塞 1.2s，快 RPC 应在 <0.5s 先返回
        with connect(f"ws://127.0.0.1:{gw.port}/ws", proxy=None) as ws:
            ws.send(json.dumps({"token": gw.local_token}))
            _ = json.loads(ws.recv(timeout=2))

            t0 = time.monotonic()
            ws.send(json.dumps({"id": 10, "method": "slow_op", "args": [1.2]}))
            ws.send(json.dumps({"id": 11, "method": "fast_op", "args": []}))
            first = json.loads(ws.recv(timeout=2))
            elapsed_fast = time.monotonic() - t0
            assert first["id"] == 11
            assert first["result"]["fast"] is True
            assert elapsed_fast < 0.6

            second = json.loads(ws.recv(timeout=3))
            assert second["id"] == 10
            assert second["result"]["slow"] is True

        # LanServer 并发校验
        pair = lan.get_bind_info(force_new=True)
        with connect(f"ws://127.0.0.1:{lan.port}/", proxy=None) as ws:
            ws.send(json.dumps({"token": pair["token"]}))
            hello = json.loads(ws.recv(timeout=2))
            reset = json.loads(ws.recv(timeout=2))
            assert hello["type"] == "hello"
            assert reset["type"] == "seq_reset"

            t0 = time.monotonic()
            ws.send(json.dumps({"id": 20, "method": "slow_op", "args": [1.2]}))
            ws.send(json.dumps({"id": 21, "method": "fast_op", "args": []}))
            first = json.loads(ws.recv(timeout=2))
            elapsed_fast = time.monotonic() - t0
            assert first["id"] == 21
            assert elapsed_fast < 0.6
            second = json.loads(ws.recv(timeout=3))
            assert second["id"] == 20
    finally:
        lan.stop()
        gw.stop()


def test_merged_media_routes_and_gateway_attach_detach():
    png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x11" * 100
    digest = hashlib.sha256(png_bytes).hexdigest()
    os.makedirs(MEDIA_BLOBS_DIR, exist_ok=True)
    blob_path = os.path.join(MEDIA_BLOBS_DIR, digest + ".png")
    with open(blob_path, "wb") as f:
        f.write(png_bytes)

    bridge = _StubBridge()
    gw = LocalGateway(bridge=bridge, port=0)
    lan = LanServer(bridge=bridge, port=0, bind="127.0.0.1")
    gw.start(strict_port=True)
    lan.start(strict_port=True)
    try:
        media_server.attach_gateway(gw.base_url(), gw.local_token, path_prefix="/media")
        url = media_server.public_url(digest, "png")
        assert url == f"http://127.0.0.1:{gw.port}/media/{digest}.png?t={gw.local_token}"
        assert media_server.local_path_for_url(url) == blob_path
        assert media_server.local_path_for_url(f"/media/{digest}.png?t={gw.local_token}") == blob_path

        # 200 GET
        with urllib.request.urlopen(url, timeout=3) as resp:
            assert resp.status == 200
            assert resp.read() == png_bytes

        # 206 Range
        req = urllib.request.Request(url, headers={"Range": "bytes=0-7"})
        with urllib.request.urlopen(req, timeout=3) as resp:
            assert resp.status == 206
            assert resp.read() == png_bytes[:8]

        # 416 Bad Range
        req_bad = urllib.request.Request(url, headers={"Range": f"bytes={len(png_bytes)}-"})
        with pytest.raises(urllib.error.HTTPError) as exc_416:
            urllib.request.urlopen(req_bad, timeout=3)
        assert exc_416.value.code == 416

        # HEAD
        req_head = urllib.request.Request(url, method="HEAD")
        with urllib.request.urlopen(req_head, timeout=3) as resp:
            assert resp.status == 200
            assert resp.read() == b""

        # 错令牌 404
        with pytest.raises(urllib.error.HTTPError) as exc_404:
            urllib.request.urlopen(f"http://127.0.0.1:{gw.port}/media/{digest}.png?t=bad", timeout=3)
        assert exc_404.value.code == 404

        # LAN 同一相对路径使用 pair_token 可读，且 broadcast 会将本机 URL 重写为 /media/
        pair = lan.get_bind_info(force_new=True)
        lan_media_url = f"http://127.0.0.1:{lan.port}/media/{digest}.png?t={pair['token']}"
        with urllib.request.urlopen(lan_media_url, timeout=3) as resp:
            assert resp.status == 200
            assert resp.read() == png_bytes

        rewritten = lan._rewrite_media_urls(json.dumps({"url": url}))
        assert f"/media/{digest}.png" in rewritten
        assert f"127.0.0.1:{gw.port}" not in rewritten
    finally:
        media_server.detach_gateway()
        lan.stop()
        gw.stop()


def test_daemon_shutdown_endpoint_auth():
    triggered = []
    gw = LocalGateway(
        bridge=_StubBridge(),
        port=0,
        allow_remote_shutdown=True,
        on_shutdown=lambda: triggered.append(True),
    )
    gw.start(strict_port=True)
    try:
        bad_req = urllib.request.Request(
            f"http://127.0.0.1:{gw.port}/api/daemon/shutdown",
            method="POST",
            headers={"Authorization": "Bearer wrong"},
        )
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(bad_req, timeout=3)
        assert exc.value.code == 401

        ok_req = urllib.request.Request(
            f"http://127.0.0.1:{gw.port}/api/daemon/shutdown",
            method="POST",
            headers={"Authorization": f"Bearer {gw.local_token}"},
        )
        with urllib.request.urlopen(ok_req, timeout=3) as resp:
            assert resp.status == 200
            assert json.loads(resp.read().decode("utf-8"))["ok"] is True
        time.sleep(0.1)
        assert triggered == [True]
    finally:
        gw.stop()


def test_index_and_auth_session_mint_cookie_for_reload(tmp_path, monkeypatch):
    dist_dir = tmp_path / "dist"
    dist_dir.mkdir()
    (dist_dir / "index.html").write_text("<html><body>ok</body></html>", encoding="utf-8")

    gw = LocalGateway(bridge=_StubBridge(), port=0)
    monkeypatch.setattr(gw, "_dist_dir", lambda: str(dist_dir))
    gw.start(strict_port=True)
    try:
        # 1. GET /?local_token=<local_token> 自动下发 HttpOnly; SameSite=Strict Cookie
        with urllib.request.urlopen(
            f"http://127.0.0.1:{gw.port}/?local_token={gw.local_token}",
            timeout=3,
        ) as resp:
            assert resp.status == 200
            set_cookie = resp.headers.get("Set-Cookie", "")
            assert "yc_local_session=" in set_cookie
            assert "HttpOnly" in set_cookie
            assert "SameSite=Strict" in set_cookie
        cookie_pair = set_cookie.split(";", 1)[0]

        # 模拟页面刷新（URL 已被 replaceState 抹掉 token），仅凭 Cookie 连接 WS
        with connect(
            f"ws://127.0.0.1:{gw.port}/ws",
            additional_headers={"Cookie": cookie_pair},
            proxy=None,
        ) as ws:
            ws.send(json.dumps({"token": "", "client_kind": "desktop_shell"}))
            hello = json.loads(ws.recv(timeout=2))
            assert hello["type"] == "hello"
            assert hello["data"]["trust"] == ClientTrust.LOCAL_TRUSTED

        # 2. GET /auth/session 校验 X-YC-Token（供 Vite dev proxy 模式刷新续命）
        bad_req = urllib.request.Request(
            f"http://127.0.0.1:{gw.port}/auth/session",
            headers={"X-YC-Token": "wrong-token"},
        )
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(bad_req, timeout=3)
        assert exc.value.code == 401

        ok_req = urllib.request.Request(
            f"http://127.0.0.1:{gw.port}/auth/session",
            headers={"X-YC-Token": gw.local_token},
        )
        with urllib.request.urlopen(ok_req, timeout=3) as resp:
            assert resp.status == 204
            sc2 = resp.headers.get("Set-Cookie", "")
            assert "yc_local_session=" in sc2
    finally:
        gw.stop()


def test_window_close_falls_back_to_exit_when_ws_disconnected():
    from gui_bridge import ApiBridge

    gw = LocalGateway(bridge=None, port=0)
    exited = []
    fake = type("Bridge", (), {})()
    fake._window = object()
    fake._shutting_down = False
    fake._local_gateway = gw
    fake._ws_event_primary = True
    fake.has_active_turns = lambda: False
    fake._tray_available = lambda: True
    fake._exit_application = lambda: exited.append(True)
    fake._lifecycle_exit = lambda: ApiBridge._lifecycle_exit(fake)
    fake.emit_event = lambda *a, **kw: None

    res = ApiBridge.window_close(fake)
    assert res.get("ok") is True
    assert res.get("fallback_exit") is True
    assert exited == [True]

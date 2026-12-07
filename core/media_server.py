from __future__ import annotations

import hmac
import logging
import os
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from core.media_store import (
    SUPPORTED_MIME,
    MediaStoreError,
    blob_name_is_safe,
    blob_path_for,
)

logger = logging.getLogger(__name__)


def _mime_for_ext(ext: str) -> str | None:
    return next((m for m, e in SUPPORTED_MIME.items() if e.lstrip(".") == ext), None)


class MediaServer:
    """127.0.0.1 单端口媒体只读服务；支持挂载到统一网关或独立端口回退。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._server: ThreadingHTTPServer | None = None
        self._token: str = ""
        self._gateway_base_url: str = ""
        self._gateway_token: str = ""
        self._gateway_prefix: str = "/media"

    def attach_gateway(
        self, base_url: str, token: str, path_prefix: str = "/media"
    ) -> None:
        clean_base = str(base_url or "").strip().rstrip("/")
        clean_token = str(token or "").strip()
        clean_prefix = "/" + str(path_prefix or "/media").strip("/")
        with self._lock:
            self._gateway_base_url = clean_base
            self._gateway_token = clean_token
            self._gateway_prefix = clean_prefix

    def detach_gateway(self) -> None:
        with self._lock:
            self._gateway_base_url = ""
            self._gateway_token = ""
            self._gateway_prefix = "/media"

    def gateway_attached(self) -> bool:
        with self._lock:
            return bool(self._gateway_base_url and self._gateway_token)

    def gateway_base_url(self) -> str:
        with self._lock:
            return self._gateway_base_url

    def ensure_started(self) -> bool:
        """惰性启动；返回服务是否可用。启动失败只记日志并返回 False。"""
        with self._lock:
            if self._server is not None:
                return True
            token = secrets.token_urlsafe(32)
            try:
                server = ThreadingHTTPServer(("127.0.0.1", 0), _MediaRequestHandler)
                server.daemon_threads = True
            except OSError:
                logger.warning("媒体服务启动失败（端口绑定异常）", exc_info=True)
                return False
            server.media_server_ref = self  # type: ignore[attr-defined]
            thread = threading.Thread(
                target=server.serve_forever,
                kwargs={"poll_interval": 0.5},
                name="media-http-server",
                daemon=True,
            )
            thread.start()
            self._server = server
            self._token = token
            logger.info("媒体服务已启动: %s", self.base_url())
            return True

    def base_url(self) -> str:
        if self._server is None:
            return ""
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}"

    def check_token(self, token: str) -> bool:
        if not token:
            return False
        with self._lock:
            gw_token = self._gateway_token
            standalone_token = self._token
        if gw_token and hmac.compare_digest(token, gw_token):
            return True
        if standalone_token and hmac.compare_digest(token, standalone_token):
            return True
        return False

    def public_url(self, digest: str, ext: str) -> str:
        """生成带令牌的媒体访问 URL；网关已挂载时复用网关端口，否则回退独立端口。"""
        with self._lock:
            gw_base = self._gateway_base_url
            gw_token = self._gateway_token
            gw_prefix = self._gateway_prefix
        if gw_base and gw_token:
            return f"{gw_base}{gw_prefix}/{digest}.{ext}?t={gw_token}"
        if not self.ensure_started():
            return ""
        return f"{self.base_url()}/m/{digest}.{ext}?t={self._token}"

    def local_path_for_url(self, url: str) -> str | None:
        if not url:
            return None
        try:
            parsed = urlparse(url)
        except ValueError:
            return None
        token = (parse_qs(parsed.query).get("t") or [""])[0]
        blob_name: str | None = None

        with self._lock:
            gw_base = self._gateway_base_url
            gw_token = self._gateway_token
            gw_prefix = self._gateway_prefix
            standalone_srv = self._server
            standalone_token = self._token

        if gw_base and gw_token:
            gw_parsed = urlparse(gw_base)
            is_rel_gw = (
                not parsed.scheme
                and not parsed.netloc
                and parsed.path.startswith(gw_prefix + "/")
            )
            is_abs_gw = (
                parsed.scheme == gw_parsed.scheme
                and parsed.hostname in ("127.0.0.1", "localhost")
                and parsed.port == gw_parsed.port
                and parsed.path.startswith(gw_prefix + "/")
            )
            if is_rel_gw or is_abs_gw:
                if not hmac.compare_digest(token, gw_token):
                    return None
                candidate = parsed.path[len(gw_prefix) + 1:]
                if "/" not in candidate and blob_name_is_safe(candidate):
                    blob_name = candidate

        if blob_name is None and standalone_srv is not None:
            try:
                port = parsed.port
            except ValueError:
                return None
            if (
                parsed.scheme == "http"
                and parsed.hostname in ("127.0.0.1", "localhost")
                and port == standalone_srv.server_address[1]
                and hmac.compare_digest(token, standalone_token)
            ):
                parts = parsed.path.split("/")
                if len(parts) == 3 and parts[1] == "m" and blob_name_is_safe(parts[2]):
                    blob_name = parts[2]

        if blob_name is None:
            return None
        digest, _, ext = blob_name.partition(".")
        mime = _mime_for_ext(ext)
        if mime is None:
            return None
        try:
            path = blob_path_for(digest, mime)
        except MediaStoreError:
            return None
        return path if os.path.isfile(path) else None


media_server = MediaServer()


def resolve_media_request(
    blob_name: str,
    token: str,
    range_header: str,
    method: str,
    check_token_fn,
) -> tuple[int, dict[str, str], str | None, int, int]:
    """校验并发起本地媒体文件解析；返回 (status, headers, path, start, length)。"""
    not_found = (
        404,
        {"Content-Type": "text/plain; charset=utf-8", "Content-Length": "0"},
        None,
        0,
        0,
    )
    if not blob_name or not blob_name_is_safe(blob_name):
        return not_found
    if not check_token_fn(token):
        return not_found
    digest, _, ext = blob_name.partition(".")
    mime = _mime_for_ext(ext)
    if mime is None:
        return not_found
    try:
        path = blob_path_for(digest, mime)
        size = os.path.getsize(path)
    except (MediaStoreError, OSError):
        return not_found

    base_headers = {
        "Content-Type": mime,
        "Accept-Ranges": "bytes",
        "Cache-Control": "private, max-age=31536000, immutable",
        "X-Content-Type-Options": "nosniff",
        # 前端"复制原图"需要 fetch Blob 再写入剪贴板，跨端口请求依赖 CORS。
        # 访问控制已由随机令牌承担（错令牌 404），CORS 在此不是安全边界；
        # <img>/<video> 嵌入本就不受同源策略限制，放行读请求不扩大暴露面。
        "Access-Control-Allow-Origin": "*",
    }

    if range_header.startswith("bytes="):
        start, end = _parse_range(range_header[len("bytes="):], size)
        if start is None:
            return (
                416,
                {"Content-Range": f"bytes */{size}", "Content-Length": "0"},
                None,
                0,
                0,
            )
        length = end - start + 1
        headers = dict(base_headers)
        headers.update({
            "Content-Range": f"bytes {start}-{end}/{size}",
            "Content-Length": str(length),
        })
        return 206, headers, path, start, length

    headers = dict(base_headers)
    headers["Content-Length"] = str(size)
    return 200, headers, path, 0, size


def serve_media_request(
    blob_name: str,
    token: str,
    range_header: str = "",
    method: str = "GET",
    check_token_fn=None,
) -> tuple[int, dict[str, str], bytes]:
    """为统一网关提供同步 HTTP 响应元组 (status, headers, body)。"""
    fn = check_token_fn or media_server.check_token
    status, headers, path, start, length = resolve_media_request(
        blob_name, token, range_header, method, fn
    )
    if path is None or method.upper() == "HEAD" or length <= 0:
        return status, headers, b""
    try:
        with open(path, "rb") as handle:
            handle.seek(start)
            body = handle.read(length)
    except OSError:
        return (
            404,
            {"Content-Type": "text/plain; charset=utf-8", "Content-Length": "0"},
            b"",
        )
    if len(body) != length:
        headers = dict(headers)
        headers["Content-Length"] = str(len(body))
    return status, headers, body


class _MediaRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "YCodeMedia/1"

    def log_message(self, fmt, *args):  # noqa: N802 (BaseHTTPRequestHandler 约定)
        logger.debug("media http: " + fmt, *args)

    def _send(self, status: int, headers: dict, body: bytes = b"") -> None:
        try:
            self.send_response(status)
            for key, value in headers.items():
                self.send_header(key, value)
            self.end_headers()
            if body and self.command != "HEAD":
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _not_found(self) -> None:
        self._send(404, {"Content-Type": "text/plain; charset=utf-8",
                         "Content-Length": "0"}, b"")

    def _do(self) -> None:
        server: MediaServer = self.server.media_server_ref  # type: ignore[attr-defined]
        parsed = urlparse(self.path)
        parts = parsed.path.split("/")
        if len(parts) != 3 or parts[1] != "m":
            self._not_found()
            return
        token = (parse_qs(parsed.query).get("t") or [""])[0]
        range_header = self.headers.get("Range") or ""
        status, headers, path, start, length = resolve_media_request(
            parts[2], token, range_header, self.command, server.check_token
        )
        self._send(status, headers)
        if path is not None:
            self._stream(path, start, length)

    def _stream(self, path: str, start: int, length: int) -> None:
        if self.command == "HEAD" or length <= 0:
            return
        chunk = 256 * 1024
        try:
            with open(path, "rb") as handle:
                handle.seek(start)
                remaining = length
                while remaining > 0:
                    data = handle.read(min(chunk, remaining))
                    if not data:
                        break
                    self.wfile.write(data)
                    remaining -= len(data)
        except (BrokenPipeError, ConnectionResetError, OSError):
            # 客户端拖动进度条会频繁中断旧 Range 连接，属正常现象
            pass

    do_GET = _do
    do_HEAD = _do


def _parse_range(spec: str, size: int):
    """解析 bytes=a-b 单区间；合法返回 (start, end) 闭区间，否则 (None, None)。"""
    try:
        first, _, last = spec.partition("-")
        first = first.strip()
        last = last.strip()
        if not first:
            suffix = int(last)
            if suffix <= 0 or size == 0:
                return None, None
            start = max(0, size - suffix)
            return start, size - 1
        start = int(first)
        if start >= size:
            return None, None
        if not last:
            return start, size - 1
        end = int(last)
        return start, min(end, size - 1)
    except (ValueError, TypeError):
        return None, None

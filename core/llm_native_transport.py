from __future__ import annotations

import errno
import json
import logging
import os
import re
import ssl
import threading
import time
import uuid
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple
from urllib.parse import urlsplit

import httpx
from httpcore._backends.sync import SyncBackend, SyncStream

from core.llm_policy import (
    ModelPolicy,
    get_model_policy,
    DEFAULT_USER_AGENT,
    tokenrhythm_agent_headers,
    session_id_headers,
)
# 内容过滤的识别与打码只保留一份实现（mapper 是纯工具模块，不反向依赖传输层）。
from core.llm_error_mapper import (
    gateway_filter_hit_words,
    looks_like_gateway_content_filter,
    mask_gateway_filter_words,
)

logger = logging.getLogger(__name__)


class NativeLLMError(Exception):
    """原生 LLM 通信基础异常。"""

    def __init__(
        self,
        message: str,
        status_code: Optional[int] = None,
        response: Optional[Any] = None,
        body: Optional[str] = None,
    ):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.response = response
        self.body = body


class RateLimitError(NativeLLMError):
    """触发频率限制或配额耗尽 (HTTP 429)。"""
    pass


class ContextWindowExceededError(NativeLLMError):
    """模型上下文窗口溢出 (HTTP 400/413)。"""
    pass


class AuthenticationError(NativeLLMError):
    """API Key 缺失、未授权或过期 (HTTP 401/403)。"""
    pass


class APIConnectionError(NativeLLMError):
    """上游服务故障或连接失败 (HTTP 5xx / 网络超时)。"""
    pass


class APIError(NativeLLMError):
    """其他通用 API 异常。"""
    pass


class ContentFilteredError(NativeLLMError):
    """请求文本被中转网关的内容过滤规则拦截（不是上游模型故障）。

    new-api / one-api 系网关命中后台配置的关键词后，会在转发前直接回 HTTP 500
    并附 {"code":"sensitive_words_detected"}。它与上游无关，且同一上下文重试必然
    再次被拦，所以不能用 APIConnectionError 归类去触发“等待重试”。
    """
    pass


class ToolCallFunction:
    __slots__ = ("name", "arguments")

    def __init__(self, name: str = "", arguments: str = ""):
        self.name = name
        self.arguments = arguments

    def get(self, key: str, default: Any = None) -> Any:
        return getattr(self, key, default)


class ChunkToolCall:
    __slots__ = ("index", "id", "type", "function", "thought_signature")

    def __init__(
        self,
        index: int = 0,
        id: Optional[str] = None,
        type: str = "function",
        function: Optional[ToolCallFunction] = None,
        thought_signature: Optional[str] = None,
    ):
        self.index = index
        self.id = id
        self.type = type
        self.function = function or ToolCallFunction()
        self.thought_signature = thought_signature

    def get(self, key: str, default: Any = None) -> Any:
        return getattr(self, key, default)


class ChunkDelta:
    __slots__ = ("content", "reasoning_content", "tool_calls")

    def __init__(
        self,
        content: str = "",
        reasoning_content: str = "",
        tool_calls: Optional[List[ChunkToolCall]] = None,
    ):
        self.content = content
        self.reasoning_content = reasoning_content
        self.tool_calls = tool_calls or []

    def get(self, key: str, default: Any = None) -> Any:
        return getattr(self, key, default)


class _ChoiceMessage:

    __slots__ = ("role", "content", "reasoning_content", "tool_calls")

    def __init__(
        self,
        content: str = "",
        reasoning_content: str = "",
        tool_calls: Optional[List[ChunkToolCall]] = None,
        role: str = "assistant",
    ):
        self.role = role
        self.content = content
        self.reasoning_content = reasoning_content
        self.tool_calls = tool_calls or []

    def get(self, key: str, default: Any = None) -> Any:
        return getattr(self, key, default)


class ChunkChoice:
    __slots__ = ("index", "delta", "finish_reason", "message")

    def __init__(
        self,
        delta: ChunkDelta,
        finish_reason: Optional[str] = None,
        index: int = 0,
        message: Optional[_ChoiceMessage] = None,
    ):
        self.delta = delta
        self.finish_reason = finish_reason
        self.index = index
        self.message = message

    def get(self, key: str, default: Any = None) -> Any:
        return getattr(self, key, default)


class ChunkUsage:
    __slots__ = (
        "window_usage",
        "prompt_tokens",
        "completion_tokens",
        "total_tokens",
        "prompt_tokens_details",
        "prompt_cache_hit_tokens",
        "prompt_cache_miss_tokens",
    )

    def __init__(
        self,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        total_tokens: int = 0,
        prompt_tokens_details: Optional[Dict[str, Any]] = None,
        prompt_cache_hit_tokens: Optional[int] = None,
        prompt_cache_miss_tokens: Optional[int] = None,
    ):
        self.window_usage = None
        self.prompt_tokens = prompt_tokens
        self.completion_tokens = completion_tokens
        self.total_tokens = total_tokens
        self.prompt_tokens_details = prompt_tokens_details
        self.prompt_cache_hit_tokens = prompt_cache_hit_tokens
        self.prompt_cache_miss_tokens = prompt_cache_miss_tokens

    def get(self, key: str, default: Any = None) -> Any:
        return getattr(self, key, default)


class StreamChunk:
    __slots__ = ("id", "model", "choices", "usage")

    def __init__(
        self,
        choices: Optional[List[ChunkChoice]] = None,
        usage: Optional[ChunkUsage] = None,
        id: Optional[str] = None,
        model: Optional[str] = None,
    ):
        self.choices = choices or []
        self.usage = usage
        self.id = id
        self.model = model

    def get(self, key: str, default: Any = None) -> Any:
        return getattr(self, key, default)


class SSEDecoder:
    """标准 Server-Sent Events (SSE) 流式解析器。"""

    @staticmethod
    def iter_events(line_iterator: Iterator[str]) -> Iterator[dict]:
        """从 HTTP 文本行迭代器中提取标准 JSON 数据包。"""
        for line in line_iterator:
            line = line.strip()
            if not line or line.startswith(":"):
                continue
            if line.startswith("data:"):
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    yield json.loads(data)
                except json.JSONDecodeError:
                    # 容忍偶发的非标准分段
                    continue


class ChunkNormalizer:
    """将厂商原始 SSE JSON 块归一化为标准的 StreamChunk 结构。"""

    def __init__(self, policy: ModelPolicy):
        self.policy = policy

    def normalize_usage(self, raw_usage: Any) -> Optional[ChunkUsage]:
        """归一化 usage 字段，完整提取 prompt_tokens_details.cached_tokens。"""
        if not isinstance(raw_usage, dict):
            return None
        details = raw_usage.get("prompt_tokens_details")
        cached_tokens = None
        if isinstance(details, dict):
            cached_tokens = details.get("cached_tokens")
        if cached_tokens is None:
            cached_tokens = raw_usage.get("prompt_cache_hit_tokens")

        prompt_tokens = int(raw_usage.get("prompt_tokens") or 0)
        completion_tokens = int(raw_usage.get("completion_tokens") or 0)
        # total_tokens 缺省时由 prompt+completion 推导，不算缺失，
        # 避免部分 provider 省略该字段时记账 total=0。
        total_tokens = raw_usage.get("total_tokens")
        if total_tokens is None:
            total_tokens = prompt_tokens + completion_tokens

        return ChunkUsage(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=int(total_tokens or 0),
            prompt_tokens_details={"cached_tokens": cached_tokens} if cached_tokens is not None else details,
            prompt_cache_hit_tokens=cached_tokens,
            prompt_cache_miss_tokens=raw_usage.get("prompt_cache_miss_tokens"),
        )

    def normalize(self, raw: dict) -> Optional[StreamChunk]:
        if not isinstance(raw, dict):
            return None

        usage_obj = self.normalize_usage(raw.get("usage"))

        raw_choices = raw.get("choices") or []
        choices_list: List[ChunkChoice] = []

        for idx, choice in enumerate(raw_choices):
            if not isinstance(choice, dict):
                continue
            delta_dict = choice.get("delta") or {}

            content = delta_dict.get("content") or ""

            # 思维链抽取 (按 policy.reasoning_field 优先，其余字段兜底)
            reasoning = (
                delta_dict.get(self.policy.reasoning_field)
                or delta_dict.get("reasoning_content")
                or delta_dict.get("reasoning")
                or delta_dict.get("thought")
                or ""
            )

            tool_calls_list: List[ChunkToolCall] = []
            for tc in delta_dict.get("tool_calls") or []:
                if not isinstance(tc, dict):
                    continue
                fn_dict = tc.get("function") or {}
                fn_obj = ToolCallFunction(
                    name=str(fn_dict.get("name") or ""),
                    arguments=str(fn_dict.get("arguments") or ""),
                )
                thought_sig = (
                    tc.get("thought_signature")
                    or ((tc.get("extra_content") or {}).get("google") or {}).get("thought_signature")
                )
                tool_calls_list.append(
                    ChunkToolCall(
                        index=int(tc.get("index") or 0),
                        id=tc.get("id"),
                        type=tc.get("type") or "function",
                        function=fn_obj,
                        thought_signature=str(thought_sig) if thought_sig else None,
                    )
                )

            choices_list.append(
                ChunkChoice(
                    delta=ChunkDelta(
                        content=content,
                        reasoning_content=reasoning,
                        tool_calls=tool_calls_list,
                    ),
                    finish_reason=choice.get("finish_reason"),
                    index=int(choice.get("index", idx)),
                )
            )

        return StreamChunk(
            choices=choices_list,
            usage=usage_obj,
            id=raw.get("id"),
            model=raw.get("model"),
        )

    def finalize_sync(self, raw: dict) -> "NativeSyncResponse":
        """非流式响应收口：OpenAI 兼容形状原样包装。"""
        return NativeSyncResponse(raw, self)


class NativeStreamResponse:
    """包装原生 HTTP 响应，支持同步流式消费与毫秒级硬中断关闭。"""

    def __init__(self, response: httpx.Response, normalizer: ChunkNormalizer):
        self._response = response
        self._normalizer = normalizer
        self._closed = False
        self._lock = threading.Lock()
        self.chunks: List[StreamChunk] = []

    def __iter__(self) -> Iterator[StreamChunk]:
        try:
            for raw_dict in SSEDecoder.iter_events(self._response.iter_lines()):
                chunk = self._normalizer.normalize(raw_dict)
                if chunk is not None:
                    self.chunks.append(chunk)
                    yield chunk
        finally:
            self.close()

    def close(self) -> None:
        """物理级硬中断：立即掐断底层 TCP 套接字连接。"""
        with self._lock:
            if self._closed:
                return
            self._closed = True
        try:
            self._response.close()
        except Exception:
            pass


class NativeSyncResponse:
    """包装原生 HTTP 非流式响应对象，提供 .usage 与 .choices 兼容访问。"""

    def __init__(self, raw: dict, normalizer: ChunkNormalizer):
        self.raw = raw
        self.usage = normalizer.normalize_usage(raw.get("usage"))
        self.id = raw.get("id")
        self.model = raw.get("model")

        choices_list: List[ChunkChoice] = []
        for idx, choice in enumerate(raw.get("choices") or []):
            if not isinstance(choice, dict):
                continue
            msg = choice.get("message") or {}
            content = msg.get("content") or ""
            reasoning = (
                msg.get(normalizer.policy.reasoning_field)
                or msg.get("reasoning_content")
                or msg.get("reasoning")
                or msg.get("thought")
                or ""
            )
            tool_calls_list: List[ChunkToolCall] = []
            for tc in msg.get("tool_calls") or []:
                if not isinstance(tc, dict):
                    continue
                fn = tc.get("function") or {}
                thought_sig = (
                    tc.get("thought_signature")
                    or ((tc.get("extra_content") or {}).get("google") or {}).get("thought_signature")
                )
                tool_calls_list.append(
                    ChunkToolCall(
                        index=int(tc.get("index") or 0),
                        id=tc.get("id"),
                        type=tc.get("type") or "function",
                        function=ToolCallFunction(
                            name=str(fn.get("name") or ""),
                            arguments=str(fn.get("arguments") or ""),
                        ),
                        thought_signature=str(thought_sig) if thought_sig else None,
                    )
                )
            choices_list.append(
                ChunkChoice(
                    delta=ChunkDelta(
                        content=content,
                        reasoning_content=reasoning,
                        tool_calls=tool_calls_list,
                    ),
                    finish_reason=choice.get("finish_reason"),
                    index=int(choice.get("index", idx)),
                    message=_ChoiceMessage(
                        content=content,
                        reasoning_content=reasoning,
                        tool_calls=tool_calls_list,
                        role=str(msg.get("role") or "assistant"),
                    ),
                )
            )
        self.choices = choices_list

    def get(self, key: str, default: Any = None) -> Any:
        return getattr(self, key, default)


_client_instance: Optional[httpx.Client] = None
_client_lock = threading.Lock()

# 共享 HTTP/2 连接上，读线程和写线程会交替 settimeout。Windows 上这次
# recv 可能立刻返回 WSAEWOULDBLOCK（WinError 10035），表示「这一下还没有
# 数据」，并没有断开。httpcore 会把它收成 ReadError 并毒死整条连接，回合
# 就被判异常结束。读是幂等的（10035 没有吃掉字节），在超时预算内再读即可。
_WOULD_BLOCK_PAUSE_MAX = 0.2
_UNBOUNDED_WOULD_BLOCK_ATTEMPTS = 50
_would_block_log_at = 0.0


def _is_would_block(exc: BaseException) -> bool:
    """沿异常链识别「非阻塞套接字这一下没有数据」。"""
    would_block_errnos = {errno.EWOULDBLOCK, 10035}
    if errno.EAGAIN == errno.EWOULDBLOCK or os.name != "nt":
        would_block_errnos.add(errno.EAGAIN)

    seen: set[int] = set()
    current: Optional[BaseException] = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, (BlockingIOError, ssl.SSLWantReadError)):
            return True
        if getattr(current, "winerror", None) == 10035:
            return True
        if getattr(current, "errno", None) in would_block_errnos:
            return True
        text = str(current)
        if "10035" in text or "WSAEWOULDBLOCK" in text.upper() or "非阻止性套接字" in text:
            return True
        current = current.__cause__
    return False


def _note_would_block_retry() -> None:
    global _would_block_log_at
    now = time.monotonic()
    if now - _would_block_log_at < 60:
        return
    _would_block_log_at = now
    logger.info("模型流读取暂时无数据 (WinError 10035)，继续等待，不中断本轮")


def _call_retrying_would_block(
    operation: Callable[[Optional[float]], Any],
    timeout: Optional[float],
    *,
    sleeper: Optional[Callable[[float], None]] = None,
    clock: Optional[Callable[[], float]] = None,
    pause_start: float = 0.01,
) -> Any:
    """在读超时预算内重试 WSAEWOULDBLOCK。timeout=0 是有意的非阻塞读，不重试。"""
    if sleeper is None:
        sleeper = time.sleep
    if clock is None:
        clock = time.monotonic

    deadline = None if timeout is None else clock() + timeout
    pause = pause_start
    unbounded_left = _UNBOUNDED_WOULD_BLOCK_ATTEMPTS
    last_exc: Optional[BaseException] = None

    while True:
        remaining = None if deadline is None else deadline - clock()
        if remaining is not None and remaining <= 0:
            if last_exc is not None:
                raise last_exc
            remaining = timeout
        try:
            return operation(remaining)
        except Exception as exc:
            if timeout == 0 or not _is_would_block(exc):
                raise
            last_exc = exc
            now = clock()
            if deadline is not None and now >= deadline:
                raise
            if deadline is None:
                unbounded_left -= 1
                if unbounded_left <= 0:
                    raise
            step = pause
            if deadline is not None:
                step = min(step, deadline - now)
            if step <= 0:
                raise
            _note_would_block_retry()
            sleeper(step)
            pause = min(pause * 2, _WOULD_BLOCK_PAUSE_MAX)


class _WouldBlockRetryStream(SyncStream):
    """HTTPS 升级后的套接字仍走这里，read 遇到 10035 不把连接判死。"""

    def read(self, max_bytes: int, timeout: Optional[float] = None) -> bytes:
        def operation(remaining: Optional[float]) -> bytes:
            return SyncStream.read(self, max_bytes, remaining)

        return _call_retrying_would_block(operation, timeout)

    def start_tls(
        self,
        ssl_context: ssl.SSLContext,
        server_hostname: Optional[str] = None,
        timeout: Optional[float] = None,
    ) -> SyncStream:
        upgraded = SyncStream.start_tls(self, ssl_context, server_hostname, timeout)
        sock = upgraded.get_extra_info("socket")
        if sock is None:
            return upgraded
        return _WouldBlockRetryStream(sock)


class _WouldBlockRetryBackend(SyncBackend):
    def connect_tcp(self, *args: Any, **kwargs: Any) -> SyncStream:
        stream = super().connect_tcp(*args, **kwargs)
        sock = stream.get_extra_info("socket")
        return _WouldBlockRetryStream(sock)


def _install_would_block_retry(client: httpx.Client) -> None:
    """把已建好的连接池后端换成会重试 10035 的实现。此时还没有任何连接。"""
    transports = [client._transport, *client._mounts.values()]
    for transport in transports:
        pool = getattr(transport, "_pool", None)
        if pool is not None and hasattr(pool, "_network_backend"):
            pool._network_backend = _WouldBlockRetryBackend()


_PROXY_ENV_KEYS = (
    "HTTPS_PROXY",
    "HTTP_PROXY",
    "ALL_PROXY",
    "https_proxy",
    "http_proxy",
    "all_proxy",
)


def _has_active_proxy() -> bool:
    """检测当前进程或系统是否配置了 HTTP/HTTPS/ALL 代理。"""
    for key in _PROXY_ENV_KEYS:
        if os.environ.get(key, "").strip():
            return True
    try:
        import urllib.request

        proxies = urllib.request.getproxies() or {}
        return bool(
            proxies.get("https") or proxies.get("http") or proxies.get("all")
        )
    except Exception:
        return False


def _http2_enabled() -> bool:
    """默认关闭 HTTP/2（使用 HTTP/1.1 连接池），仅在显式开启时启用。

    同步 httpx/httpcore 的 HTTP2Connection 会将多个并发长流式请求与大请求体
    （如 cache_keepalive、多会话并发）复用到同一条 TCP/TLS 连接上：
    1) 跨线程并发读写同一 SSLSocket 并交替 settimeout，易触发 WinError 10035；
    2) 经由 HTTP 代理（如 Clash/v2ray）或部分网关并发大包流控时，对端断开会通过
       connection 级 _read_exception 同毫秒毒死共享该连接的全部在飞流。

    启用规则：
    - 环境变量 YCODE_HTTP2=0/false/no/off 强制关闭；
    - 环境变量 YCODE_HTTP2=1/true/yes/on 强制开启（需已安装 h2）；
    - 配置 native_http2=true 在无代理环境下开启（检测到代理时自动降级 HTTP/1.1）；
    - 默认关闭（HTTP/1.1 仍支持 keep-alive 连接池复用，且并发请求天然连接隔离）。
    """
    env_flag = os.environ.get("YCODE_HTTP2", "").strip().lower()
    if env_flag in ("0", "false", "no", "off"):
        return False

    explicit_env_on = env_flag in ("1", "true", "yes", "on")
    explicit_cfg_on = False
    if not explicit_env_on:
        try:
            import config

            if (config._load() or {}).get("native_http2") is True:
                explicit_cfg_on = True
        except Exception:
            pass

    if not explicit_env_on and not explicit_cfg_on:
        return False

    if explicit_cfg_on and not explicit_env_on and _has_active_proxy():
        logger.warning(
            "检测到系统/环境代理，已忽略 native_http2=true 并自动降级为 HTTP/1.1，"
            "避免代理隧道上 HTTP/2 并发复用导致在飞流连带断连（如需强制启用请设置 YCODE_HTTP2=1）"
        )
        return False

    try:
        import importlib.util

        return importlib.util.find_spec("h2") is not None
    except Exception:
        return False


def _get_shared_client() -> httpx.Client:
    global _client_instance
    if _client_instance is not None:
        return _client_instance
    with _client_lock:
        if _client_instance is None:
            # NO_PROXY 里的 IPv6 方括号等非法条目会让 httpx 构造 URLPattern 时抛
            # InvalidURL，建客户端前先按 httpx 规则清洗一遍代理环境变量。
            try:
                from core.net_env import sanitize_proxy_env

                sanitize_proxy_env()
            except Exception:
                pass
            limits = httpx.Limits(
                max_keepalive_connections=20,
                max_connections=50,
                keepalive_expiry=60.0,
            )
            # 客户端级兜底 read=None：主路径请求都会带请求级 timeout_arg
            # （流式 read 有界 600s，见 native_completion），此默认仅覆盖
            # 未指定 timeout 的边缘调用。
            timeout = httpx.Timeout(connect=15.0, read=None, write=30.0, pool=10.0)
            try:
                _client_instance = httpx.Client(
                    limits=limits,
                    timeout=timeout,
                    http2=_http2_enabled(),
                )
            except (httpx.InvalidURL, ValueError):
                try:
                    from core.net_env import sanitize_proxy_env

                    sanitize_proxy_env()
                except Exception:
                    pass
                try:
                    _client_instance = httpx.Client(
                        limits=limits,
                        timeout=timeout,
                        http2=_http2_enabled(),
                    )
                except (httpx.InvalidURL, ValueError) as retry_exc:
                    # 不把原始条目值写进报错，避免泄露环境变量内容
                    raise APIConnectionError(
                        "代理环境变量配置异常，无法初始化模型请求客户端："
                        "请检查 HTTP_PROXY/HTTPS_PROXY/ALL_PROXY/NO_PROXY"
                        "（IPv6 地址不要带方括号，例如 ::1 而非 [::1]）："
                        f"{retry_exc}"
                    ) from retry_exc
            _install_would_block_retry(_client_instance)
        return _client_instance


def _send_request(
    url: str,
    headers: Dict[str, str],
    payload: Dict[str, Any],
    is_stream: bool,
    timeout_arg: Optional[httpx.Timeout],
) -> httpx.Response:
    client = _get_shared_client()
    req = client.build_request(
        "POST", url, headers=headers, json=payload, timeout=timeout_arg
    )
    try:
        resp = client.send(req, stream=is_stream)
    except httpx.RequestError as exc:
        raise APIConnectionError(f"无法建立与模型服务端的连接: {exc}") from exc

    if resp.status_code != 200:
        try:
            resp.read()
        except httpx.HTTPError as exc:
            # 错误体读取失败必须包成 NativeLLMError：裸 httpx 异常冒泡出去
            # 会被回合循环按未知错误收口，丢失可诊断的结构化信息。
            raise APIConnectionError(f"错误响应体读取失败: {exc}") from exc
        finally:
            resp.close()
        raise _map_http_error(resp)
    return resp


def _dispatch_request(
    url: str,
    headers: Dict[str, str],
    payload: Dict[str, Any],
    is_stream: bool,
    timeout_arg: Optional[httpx.Timeout],
    normalizer: Any,
):
    resp = _send_request(url, headers, payload, is_stream, timeout_arg)
    if is_stream:
        return NativeStreamResponse(resp, normalizer)
    try:
        raw_json = resp.json()
    except httpx.HTTPError as exc:
        raise APIConnectionError(f"非流式响应体读取失败: {exc}") from exc
    return normalizer.finalize_sync(raw_json)


def _resolve_endpoint_and_headers(
    model: str,
    api_key: Optional[str],
    api_base: Optional[str],
    policy: ModelPolicy,
    extra_headers: Optional[Dict[str, str]] = None,
) -> Tuple[str, Dict[str, str], str]:
    clean_model = model
    if "/" in model:
        prefix, remainder = model.split("/", 1)
        if prefix.lower() in ("deepseek", "moonshot", "zhipu", "openai", "dashscope", "minimax"):
            clean_model = remainder

    if api_base:
        base = api_base.rstrip("/")
        if base.endswith("/chat/completions"):
            url = base
        else:
            url = f"{base}/chat/completions"
    else:
        kind = policy.provider_kind
        if kind == "deepseek":
            url = "https://api.deepseek.com/chat/completions"
        elif kind == "moonshot":
            url = "https://api.moonshot.cn/v1/chat/completions"
        elif kind == "zhipu":
            url = "https://open.bigmodel.cn/api/paas/v4/chat/completions"
        elif kind == "dashscope":
            url = "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"
        elif kind == "minimax":
            # 兜底 URL 用官方现行域名（与 model_catalog 预置一致；旧域名
            # api.minimax.chat 仍可被 llm_policy 识别，但不再作为默认）
            url = "https://api.minimaxi.com/v1/text/chatcompletion_v2"
        else:
            url = "https://api.openai.com/v1/chat/completions"

    headers = {
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
    }
    effective_key = api_key
    if not effective_key:
        env_keys = {
            "deepseek": "DEEPSEEK_API_KEY",
            "moonshot": "MOONSHOT_API_KEY",
            "zhipu": "ZHIPU_API_KEY",
            "dashscope": "DASHSCOPE_API_KEY",
            "minimax": "MINIMAX_API_KEY",
            "openai": "OPENAI_API_KEY",
        }
        env_var = env_keys.get(policy.provider_kind, "OPENAI_API_KEY")
        effective_key = os.environ.get(env_var)

    if effective_key:
        headers["Authorization"] = f"Bearer {effective_key}"

    headers.update(policy.default_headers)
    headers.update(tokenrhythm_agent_headers(url))
    headers.update(session_id_headers())
    if extra_headers:
        headers.update(extra_headers)

    return url, headers, clean_model


def _map_http_error(resp: httpx.Response) -> NativeLLMError:
    code = resp.status_code
    body = resp.text
    clean_body = body[:500] if body else ""

    # 中转网关的内容过滤：命中后网关在转发前直接回错，报文里带过滤标记。
    # 必须前置于 code >= 500 判定，否则会被当成“服务商内部故障”把人引向等待重试。
    # 报文全文参与识别（截断到 500 字符的 clean_body 可能丢掉尾部的 code 字段）。
    if looks_like_gateway_content_filter(body):
        hit_words = gateway_filter_hit_words(body)
        masked_body = mask_gateway_filter_words(clean_body, hit_words)
        return ContentFilteredError(
            f"请求被中转网关内容过滤拦截 (HTTP {code}): {masked_body}",
            status_code=code,
            response=resp,
            body=masked_body,
        )

    if code == 401 or code == 403:
        return AuthenticationError(
            f"API 凭证无效或未授权 (HTTP {code}): {clean_body}",
            status_code=code,
            response=resp,
            body=body,
        )
    if code == 429:
        return RateLimitError(
            f"触发频率限制或余额耗尽 (HTTP 429): {clean_body}",
            status_code=code,
            response=resp,
            body=body,
        )
    if code in (400, 413):
        lower_body = clean_body.lower()
        if any(k in lower_body for k in ("context", "maximum context", "token limit", "too long")):
            return ContextWindowExceededError(
                f"模型上下文窗口超限 (HTTP {code}): {clean_body}",
                status_code=code,
                response=resp,
                body=body,
            )
    if code >= 500:
        return APIConnectionError(
            f"模型服务提供商内部故障 (HTTP {code}): {clean_body}",
            status_code=code,
            response=resp,
            body=body,
        )

    return APIError(
        f"LLM 请求失败 (HTTP {code}): {clean_body}",
        status_code=code,
        response=resp,
        body=body,
    )


_NATIVE_KNOWN_KWARGS = frozenset({
    "model", "api_key", "api_base", "messages", "stream",
    "temperature", "tools", "tool_choice",
    "max_tokens", "max_output_tokens", "max_completion_tokens",
    "extra_body", "extra_headers", "timeout",
    "num_retries", "allowed_openai_params", "metadata",
    "stream_options",
})

# OpenAI 兼容标准参数：存在即透传到请求体顶层
_NATIVE_PASSTHROUGH_KEYS = frozenset({
    "reasoning_effort", "output_config", "thinking",
    "top_p", "presence_penalty", "frequency_penalty",
    "seed", "stop", "n", "logit_bias", "user",
    "response_format", "parallel_tool_calls",
})


_CLAUDE_FORBIDDEN_ROOT_SCHEMA_KEYS = ("allOf", "anyOf", "oneOf")


def _sanitize_claude_tool_schema(schema: Any) -> Dict[str, Any]:
    """剥离 Claude / Anthropic 禁止出现在工具根 schema 的组合关键字。"""
    if not isinstance(schema, dict):
        return {"type": "object", "properties": {}}
    if not any(key in schema for key in _CLAUDE_FORBIDDEN_ROOT_SCHEMA_KEYS):
        return schema
    cleaned = dict(schema)
    for key in _CLAUDE_FORBIDDEN_ROOT_SCHEMA_KEYS:
        cleaned.pop(key, None)
    return cleaned


def _sanitize_openai_tools_for_model(tools: Any, clean_model: str) -> Any:
    """仅对 Claude 系列模型清理工具参数根节点的 allOf/anyOf/oneOf，其余模型原样透传。"""
    if "claude" not in str(clean_model or "").lower():
        return tools
    if not isinstance(tools, list):
        return tools
    sanitized = []
    changed = False
    for tool in tools:
        if not isinstance(tool, dict):
            sanitized.append(tool)
            continue
        fn = tool.get("function")
        if not isinstance(fn, dict):
            sanitized.append(tool)
            continue
        params = fn.get("parameters")
        cleaned_params = _sanitize_claude_tool_schema(params)
        if cleaned_params is not params:
            changed = True
            tool_copy = dict(tool)
            fn_copy = dict(fn)
            fn_copy["parameters"] = cleaned_params
            tool_copy["function"] = fn_copy
            sanitized.append(tool_copy)
        else:
            sanitized.append(tool)
    return sanitized if changed else tools


def _gemini_openai_messages(messages):
    """签名按 Google 兼容接口的扩展字段发送，不改变持久化消息。"""
    def wire_call(call):
        if not isinstance(call, dict) or "thought_signature" not in call:
            return call
        copy = dict(call)
        signature = copy.pop("thought_signature")
        extra = dict(copy.get("extra_content") or {})
        extra["google"] = {**(extra.get("google") or {}), "thought_signature": signature}
        copy["extra_content"] = extra
        return copy

    return [
        {**msg, "tool_calls": [wire_call(tc) for tc in msg["tool_calls"]]}
        if msg.get("tool_calls") else msg
        for msg in messages
    ]


def native_completion(**kwargs) -> NativeStreamResponse:
    try:
        from core.net_env import sanitize_proxy_env

        sanitize_proxy_env()
    except Exception:
        pass
    model = kwargs.get("model") or ""
    if model.startswith("mmsp/"):
        from core.llm_mmsp import mmsp_completion

        return mmsp_completion(**kwargs)
    if _is_anthropic_route(model):
        return _anthropic_completion(**kwargs)
    if _is_gemini_route(model, kwargs.get("api_base")):
        return _gemini_completion(**kwargs)
    api_key = kwargs.get("api_key")
    api_base = kwargs.get("api_base")
    policy = get_model_policy(model_name=model, api_base=api_base)

    url, headers, clean_model = _resolve_endpoint_and_headers(
        model=model,
        api_key=api_key,
        api_base=api_base,
        policy=policy,
        extra_headers=kwargs.get("extra_headers"),
    )

    for litellm_meta_key in ("num_retries", "allowed_openai_params", "metadata"):
        kwargs.pop(litellm_meta_key, None)

    # stream_options：流式 usage 统计由下方 policy.supports_stream_options
    # 统一决定并自加（与调用方契约值等价），显式消费避免落进未知参数告警。
    kwargs.pop("stream_options", None)

    is_stream = bool(kwargs.get("stream", False))
    payload: Dict[str, Any] = {
        "model": clean_model,
        "messages": kwargs.get("messages") or [],
        "stream": is_stream,
    }
    if "gemini" in clean_model.lower() or urlsplit(url).hostname == "generativelanguage.googleapis.com":
        payload["messages"] = _gemini_openai_messages(payload["messages"])

    # 流式使用量统计 (DeepSeek/Kimi 等前缀缓存必需)
    if is_stream and policy.supports_stream_options:
        payload["stream_options"] = {"include_usage": True}

    if policy.supports_temperature and kwargs.get("temperature") is not None:
        payload["temperature"] = kwargs.get("temperature")

    if kwargs.get("tools"):
        payload["tools"] = _sanitize_openai_tools_for_model(kwargs["tools"], clean_model)
        if kwargs.get("tool_choice"):
            payload["tool_choice"] = kwargs["tool_choice"]
        else:
            payload["tool_choice"] = "auto"

    max_completion_tokens = kwargs.get("max_completion_tokens")
    if max_completion_tokens is not None:
        payload["max_completion_tokens"] = max_completion_tokens
    else:
        max_tok = kwargs.get("max_tokens") or kwargs.get("max_output_tokens")
        if max_tok is not None:
            payload["max_tokens"] = max_tok

    # OpenAI 兼容标准参数透传（litellm 旧路径同样全量转发）；
    # 缺省不发送，保持与不传参时一致的请求字节。
    for passthrough_key in (
        "reasoning_effort", "output_config", "thinking",
        "top_p", "presence_penalty", "frequency_penalty",
        "seed", "stop", "n", "logit_bias", "user",
        "response_format", "parallel_tool_calls",
    ):
        value = kwargs.get(passthrough_key)
        if value is not None:
            payload[passthrough_key] = value

    known_keys = _NATIVE_KNOWN_KWARGS | _NATIVE_PASSTHROUGH_KEYS
    unknown_keys = sorted(set(kwargs) - known_keys)
    if unknown_keys:
        logger.warning(
            "native 传输忽略未识别的请求参数（不会发送到服务端）: %s",
            ", ".join(unknown_keys),
        )

    payload.update(policy.default_extra_body)
    extra_body = kwargs.get("extra_body")
    if isinstance(extra_body, dict):
        payload.update(extra_body)

    req_timeout = kwargs.get("timeout")
    timeout_arg = None
    if req_timeout is not None:
        timeout_arg = httpx.Timeout(
            connect=min(15.0, float(req_timeout)),
            read=600.0 if is_stream else float(req_timeout),
            write=30.0,
            pool=10.0,
        )

    return _dispatch_request(
        url, headers, payload, is_stream, timeout_arg, ChunkNormalizer(policy)
    )


_RE_CHINESE = re.compile(r"[\u4e00-\u9fff]")


def fast_token_counter(model: str, messages: Any) -> int:
    if not messages:
        return 0

    if isinstance(messages, str):
        text_samples = [messages]
    elif isinstance(messages, list):
        text_samples = []
        for msg in messages:
            if isinstance(msg, dict):
                content = msg.get("content")
                if isinstance(content, str):
                    text_samples.append(content)
                elif isinstance(content, list):
                    for item in content:
                        if isinstance(item, dict) and item.get("type") == "text":
                            text_samples.append(item.get("text") or "")
                for tc in msg.get("tool_calls") or []:
                    if isinstance(tc, dict):
                        fn = tc.get("function") or {}
                        text_samples.append(str(fn.get("arguments") or ""))
            elif isinstance(msg, str):
                text_samples.append(msg)
    else:
        text_samples = [str(messages)]

    total_tokens = len(messages) * 4 if isinstance(messages, list) else 4

    for text in text_samples:
        if not text:
            continue
        total_len = len(text)
        cn_chars = len(_RE_CHINESE.findall(text))
        en_chars = total_len - cn_chars
        tokens = int(cn_chars * 0.75 + en_chars * 0.28)
        total_tokens += max(1, tokens)

    return max(1, total_tokens)


_ANTHROPIC_VERSION = "2023-06-01"
_ANTHROPIC_DEFAULT_MAX_TOKENS = 4096

_ANTHROPIC_STOP_REASON_MAP = {
    "end_turn": "stop",
    "stop_sequence": "stop",
    "max_tokens": "length",
    "tool_use": "tool_calls",
    "refusal": "stop",
    "pause_turn": "stop",
}

_ANTHROPIC_STREAM_ERROR_MAP = {
    "rate_limit_error": RateLimitError,
    "authentication_error": AuthenticationError,
    "permission_error": AuthenticationError,
    "invalid_request_error": APIError,
    "request_too_large": APIError,
    "overloaded_error": APIConnectionError,
    "api_error": APIConnectionError,
    "timeout_error": APIConnectionError,
}


def _is_anthropic_route(model: str) -> bool:
    return str(model or "").strip().lower().startswith("anthropic/")


def _anthropic_resolve_endpoint(
    api_base: Optional[str],
    api_key: Optional[str],
    extra_headers: Optional[Dict[str, str]],
) -> Tuple[str, Dict[str, str]]:
    base = (api_base or "https://api.anthropic.com").rstrip("/")
    if base.endswith("/v1/messages"):
        url = base
    elif base.endswith("/messages"):
        url = base
    else:
        url = f"{base}/v1/messages"

    headers = {
        "content-type": "application/json",
        "accept": "text/event-stream",
        "anthropic-version": _ANTHROPIC_VERSION,
        "User-Agent": DEFAULT_USER_AGENT,
    }
    effective_key = api_key or os.environ.get("ANTHROPIC_API_KEY")
    if effective_key:
        headers["x-api-key"] = effective_key
    headers.update(tokenrhythm_agent_headers(url))
    headers.update(session_id_headers())
    if extra_headers:
        headers.update(extra_headers)
    return url, headers


def _anthropic_image_block(url: str) -> Optional[Dict[str, Any]]:
    url = str(url or "")
    if url.startswith("data:"):
        head, _, b64 = url.partition(",")
        media_type = head[5:].split(";", 1)[0] or "image/png"
        if not b64:
            return None
        return {"type": "image", "source": {"type": "base64", "media_type": media_type, "data": b64}}
    if url:
        return {"type": "image", "source": {"type": "url", "url": url}}
    return None


def _anthropic_content_blocks(content: Any) -> List[Dict[str, Any]]:
    if content is None:
        return []
    if isinstance(content, str):
        return [{"type": "text", "text": content}] if content else []
    blocks: List[Dict[str, Any]] = []
    for item in content:
        if not isinstance(item, dict):
            continue
        item_type = item.get("type")
        if item_type in ("text", "input_text"):
            block: Dict[str, Any] = {"type": "text", "text": item.get("text") or ""}
            if item.get("cache_control"):
                block["cache_control"] = item["cache_control"]
            blocks.append(block)
        elif item_type == "image_url":
            image_block = _anthropic_image_block((item.get("image_url") or {}).get("url"))
            if image_block is not None:
                blocks.append(image_block)
        elif item_type == "image":
            blocks.append(item)
    return blocks


def _anthropic_translate_messages(messages: Any) -> Tuple[Optional[Any], List[Dict[str, Any]]]:
    system_blocks: List[Dict[str, Any]] = []
    out: List[Dict[str, Any]] = []

    for msg in messages or []:
        if not isinstance(msg, dict):
            continue
        role = msg.get("role")
        content = msg.get("content")
        cache_ctrl = msg.get("cache_control")

        if role == "system":
            if isinstance(content, list):
                blocks = _anthropic_content_blocks(content)
            elif content:
                blocks = [{"type": "text", "text": str(content)}]
            else:
                blocks = []
            for block in blocks:
                if cache_ctrl and "cache_control" not in block:
                    block["cache_control"] = cache_ctrl
            system_blocks.extend(blocks)
            continue

        if role == "tool":
            if isinstance(content, list):
                result_content: Any = _anthropic_content_blocks(content)
            else:
                result_content = str(content or "")
            tool_result = {
                "type": "tool_result",
                "tool_use_id": str(msg.get("tool_call_id") or ""),
                "content": result_content,
            }
            prev = out[-1] if out else None
            if (
                isinstance(prev, dict)
                and prev.get("role") == "user"
                and isinstance(prev.get("content"), list)
                and any(b.get("type") == "tool_result" for b in prev["content"])
            ):
                prev["content"].append(tool_result)
            else:
                out.append({"role": "user", "content": [tool_result]})
            continue

        if role == "assistant":
            blocks: List[Dict[str, Any]] = []
            reasoning = msg.get("reasoning_content")
            if reasoning:
                blocks.append({"type": "thinking", "thinking": str(reasoning)})
            if isinstance(content, list):
                blocks.extend(_anthropic_content_blocks(content))
            elif content:
                blocks.append({"type": "text", "text": str(content)})
            for tc in msg.get("tool_calls") or []:
                if not isinstance(tc, dict):
                    continue
                fn = tc.get("function") or {}
                try:
                    tool_input = json.loads(fn.get("arguments") or "{}")
                except (TypeError, ValueError):
                    tool_input = {}
                if not isinstance(tool_input, dict):
                    tool_input = {"value": tool_input}
                blocks.append({
                    "type": "tool_use",
                    "id": str(tc.get("id") or ""),
                    "name": str(fn.get("name") or ""),
                    "input": tool_input,
                })
            if not blocks:
                blocks.append({"type": "text", "text": ""})
            if cache_ctrl:
                blocks[-1]["cache_control"] = cache_ctrl
            out.append({"role": "assistant", "content": blocks})
            continue

        if isinstance(content, list):
            blocks = _anthropic_content_blocks(content)
        elif content:
            blocks = [{"type": "text", "text": str(content)}]
        else:
            blocks = []
        if not blocks:
            blocks = [{"type": "text", "text": ""}]
        if cache_ctrl:
            blocks[-1]["cache_control"] = cache_ctrl
        prev = out[-1] if out else None
        if (
            isinstance(prev, dict)
            and prev.get("role") == "user"
            and isinstance(prev.get("content"), list)
        ):
            prev["content"].extend(blocks)
        else:
            out.append({"role": "user", "content": blocks})

    system: Optional[Any] = None
    if system_blocks:
        if len(system_blocks) == 1 and "cache_control" not in system_blocks[0]:
            system = system_blocks[0]["text"]
        else:
            system = system_blocks
    return system, out


def _anthropic_translate_tools(tools: Any) -> List[Dict[str, Any]]:
    anthropic_tools: List[Dict[str, Any]] = []
    for tool in tools or []:
        if not isinstance(tool, dict):
            continue
        fn = tool.get("function") or tool
        if not isinstance(fn, dict) or not fn.get("name"):
            continue
        schema = _sanitize_claude_tool_schema(fn.get("parameters"))
        anthropic_tools.append({
            "name": str(fn.get("name")),
            "description": str(fn.get("description") or ""),
            "input_schema": schema,
        })
    return anthropic_tools


def _anthropic_translate_tool_choice(tool_choice: Any) -> Optional[Dict[str, Any]]:
    if tool_choice is None or tool_choice == "auto":
        return {"type": "auto"}
    if tool_choice == "required" or tool_choice == "any":
        return {"type": "any"}
    if tool_choice == "none":
        return None
    if isinstance(tool_choice, dict):
        fn = tool_choice.get("function") or {}
        if fn.get("name"):
            return {"type": "tool", "name": str(fn["name"])}
    return {"type": "auto"}


def _anthropic_usage_to_openai(usage_raw: Dict[str, Any]) -> Dict[str, Any]:
    input_tokens = int(usage_raw.get("input_tokens") or 0)
    cache_read = int(usage_raw.get("cache_read_input_tokens") or 0)
    cache_creation = int(usage_raw.get("cache_creation_input_tokens") or 0)
    output_tokens = int(usage_raw.get("output_tokens") or 0)
    prompt_tokens = input_tokens + cache_read + cache_creation
    return {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": output_tokens,
        "total_tokens": prompt_tokens + output_tokens,
        "prompt_tokens_details": {"cached_tokens": cache_read} if cache_read else None,
        "prompt_cache_hit_tokens": cache_read or None,
        "prompt_cache_miss_tokens": input_tokens or None,
        "cache_creation_input_tokens": cache_creation or None,
    }


def _anthropic_sync_to_openai(raw: dict) -> dict:
    content_parts: List[str] = []
    reasoning_parts: List[str] = []
    tool_calls: List[Dict[str, Any]] = []
    for block in raw.get("content") or []:
        if not isinstance(block, dict):
            continue
        block_type = block.get("type")
        if block_type == "text":
            content_parts.append(block.get("text") or "")
        elif block_type == "thinking":
            reasoning_parts.append(block.get("thinking") or "")
        elif block_type == "tool_use":
            tool_calls.append({
                "index": len(tool_calls),
                "id": block.get("id"),
                "type": "function",
                "function": {
                    "name": block.get("name"),
                    "arguments": json.dumps(block.get("input") or {}, ensure_ascii=False),
                },
            })
    return {
        "id": raw.get("id"),
        "model": raw.get("model"),
        "choices": [{
            "index": 0,
            "message": {
                "role": "assistant",
                "content": "".join(content_parts),
                "reasoning_content": "".join(reasoning_parts),
                "tool_calls": tool_calls or None,
            },
            "finish_reason": _ANTHROPIC_STOP_REASON_MAP.get(str(raw.get("stop_reason")), "stop"),
        }],
        "usage": _anthropic_usage_to_openai(raw.get("usage") or {}),
    }


class AnthropicStreamNormalizer:

    def __init__(self):
        self._request_id: Optional[str] = None
        self._model: Optional[str] = None
        self._start_usage: Dict[str, Any] = {}
        self._output_tokens = 0
        self._tool_index = 0

    def normalize(self, raw: Any) -> Optional[StreamChunk]:
        if not isinstance(raw, dict):
            return None
        event_type = raw.get("type")

        if event_type == "ping":
            return None
        if event_type == "error":
            error = raw.get("error") or {}
            exc_cls = _ANTHROPIC_STREAM_ERROR_MAP.get(
                str(error.get("type") or ""), APIError,
            )
            raise exc_cls(
                f"Anthropic 流内错误 ({error.get('type')}): {error.get('message')}"
            )
        if event_type == "message_start":
            message = raw.get("message") or {}
            self._request_id = message.get("id")
            self._model = message.get("model")
            self._start_usage = dict(message.get("usage") or {})
            return StreamChunk(id=self._request_id, model=self._model, choices=[])
        if event_type == "content_block_start":
            block = raw.get("content_block") or {}
            if block.get("type") == "tool_use":
                tool_call = ChunkToolCall(
                    index=self._tool_index,
                    id=block.get("id"),
                    function=ToolCallFunction(name=str(block.get("name") or ""), arguments=""),
                )
                self._tool_index += 1
                return StreamChunk(
                    id=self._request_id,
                    model=self._model,
                    choices=[ChunkChoice(delta=ChunkDelta(tool_calls=[tool_call]))],
                )
            return None
        if event_type == "content_block_delta":
            delta = raw.get("delta") or {}
            delta_type = delta.get("type")
            if delta_type == "text_delta":
                text = delta.get("text") or ""
                if not text:
                    return None
                return StreamChunk(
                    id=self._request_id,
                    model=self._model,
                    choices=[ChunkChoice(delta=ChunkDelta(content=text))],
                )
            if delta_type == "thinking_delta":
                thinking = delta.get("thinking") or ""
                if not thinking:
                    return None
                return StreamChunk(
                    id=self._request_id,
                    model=self._model,
                    choices=[ChunkChoice(delta=ChunkDelta(reasoning_content=thinking))],
                )
            if delta_type == "input_json_delta":
                partial = delta.get("partial_json")
                if partial is None:
                    return None
                tool_call = ChunkToolCall(
                    index=max(self._tool_index - 1, 0),
                    function=ToolCallFunction(arguments=str(partial)),
                )
                return StreamChunk(
                    id=self._request_id,
                    model=self._model,
                    choices=[ChunkChoice(delta=ChunkDelta(tool_calls=[tool_call]))],
                )
            return None
        if event_type == "message_delta":
            delta = raw.get("delta") or {}
            stop_reason = delta.get("stop_reason")
            usage_raw = raw.get("usage") or {}
            if usage_raw.get("output_tokens") is not None:
                self._output_tokens = int(usage_raw.get("output_tokens") or 0)
            if stop_reason is not None:
                self._finish_reason = _ANTHROPIC_STOP_REASON_MAP.get(str(stop_reason), "stop")
                return StreamChunk(
                    id=self._request_id,
                    model=self._model,
                    choices=[ChunkChoice(delta=ChunkDelta(), finish_reason=self._finish_reason)],
                )
            return None
        if event_type == "message_stop":
            usage_dict = _anthropic_usage_to_openai(self._start_usage)
            usage_dict["completion_tokens"] = self._output_tokens
            usage_dict["total_tokens"] = usage_dict["prompt_tokens"] + self._output_tokens
            return StreamChunk(
                id=self._request_id,
                model=self._model,
                usage=ChunkUsage(
                    prompt_tokens=usage_dict["prompt_tokens"],
                    completion_tokens=usage_dict["completion_tokens"],
                    total_tokens=usage_dict["total_tokens"],
                    prompt_tokens_details=usage_dict["prompt_tokens_details"],
                    prompt_cache_hit_tokens=usage_dict["prompt_cache_hit_tokens"],
                    prompt_cache_miss_tokens=usage_dict["prompt_cache_miss_tokens"],
                ),
            )
        return None

    def finalize_sync(self, raw: dict) -> "NativeSyncResponse":
        """非流式 Anthropic 响应 JSON → OpenAI 形状 → NativeSyncResponse。"""
        return NativeSyncResponse(
            _anthropic_sync_to_openai(raw),
            ChunkNormalizer(get_model_policy(model_name="openai/standard", api_base="")),
        )


_ANTHROPIC_KNOWN_KWARGS = {
    "model", "messages", "api_key", "api_base", "timeout", "stream",
    "max_tokens", "max_completion_tokens", "max_output_tokens",
    "temperature", "top_p", "top_k", "stop",
    "tools", "tool_choice", "thinking", "output_config", "metadata",
    "extra_body", "extra_headers", "stream_options", "user",
}


def _anthropic_completion(**kwargs):
    model = str(kwargs.get("model") or "")
    clean_model = model.split("/", 1)[1] if "/" in model else model
    url, headers = _anthropic_resolve_endpoint(
        api_base=kwargs.get("api_base"),
        api_key=kwargs.get("api_key"),
        extra_headers=kwargs.get("extra_headers"),
    )

    for litellm_meta_key in ("num_retries", "allowed_openai_params"):
        kwargs.pop(litellm_meta_key, None)

    unknown_keys = sorted(set(kwargs) - _ANTHROPIC_KNOWN_KWARGS)
    if unknown_keys:
        logger.warning(
            "native anthropic 传输忽略未识别的请求参数（不会发送到服务端）: %s",
            ", ".join(unknown_keys),
        )

    is_stream = bool(kwargs.get("stream", False))
    system, anth_messages = _anthropic_translate_messages(kwargs.get("messages"))
    payload: Dict[str, Any] = {
        "model": clean_model,
        "messages": anth_messages,
        "max_tokens": (
            kwargs.get("max_tokens")
            or kwargs.get("max_completion_tokens")
            or kwargs.get("max_output_tokens")
            or _ANTHROPIC_DEFAULT_MAX_TOKENS
        ),
        "stream": is_stream,
    }
    if system is not None:
        payload["system"] = system

    anthropic_tools = _anthropic_translate_tools(kwargs.get("tools"))
    if anthropic_tools:
        payload["tools"] = anthropic_tools
        tool_choice = _anthropic_translate_tool_choice(kwargs.get("tool_choice"))
        if tool_choice is not None:
            payload["tool_choice"] = tool_choice

    if kwargs.get("temperature") is not None:
        payload["temperature"] = kwargs.get("temperature")
    if kwargs.get("top_p") is not None:
        payload["top_p"] = kwargs.get("top_p")
    if kwargs.get("top_k") is not None:
        payload["top_k"] = kwargs.get("top_k")
    if kwargs.get("metadata") is not None:
        payload["metadata"] = kwargs.get("metadata")
    for anthropic_key in ("thinking", "output_config"):
        if kwargs.get(anthropic_key) is not None:
            payload[anthropic_key] = kwargs.get(anthropic_key)
    stop = kwargs.get("stop")
    if stop:
        payload["stop_sequences"] = [stop] if isinstance(stop, str) else list(stop)

    extra_body = kwargs.get("extra_body")
    if isinstance(extra_body, dict):
        payload.update(extra_body)

    req_timeout = kwargs.get("timeout")
    timeout_arg = None
    if req_timeout is not None:
        timeout_arg = httpx.Timeout(
            connect=min(15.0, float(req_timeout)),
            read=600.0 if is_stream else float(req_timeout),
            write=30.0,
            pool=10.0,
        )

    return _dispatch_request(
        url, headers, payload, is_stream, timeout_arg, AnthropicStreamNormalizer()
    )


_GEMINI_UNSUPPORTED_SCHEMA_KEYS = (
    "additionalProperties",
    "$schema",
    "$defs",
    "definitions",
    "default",
    "allOf",
    "oneOf",
    "anyOf",
    "not",
    "const",
    "title",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "pattern",
    "format",
    "examples",
    "$id",
    "$ref",
)

_GEMINI_THINKING_LEVEL_MAP = {
    "minimal": "MINIMAL",
    "low": "LOW",
    "medium": "MEDIUM",
    "high": "HIGH",
    "xhigh": "XHIGH",
}

_GEMINI_25_BUDGET = {"low": 1024, "medium": 8192, "high": 24576}

_GEMINI_KNOWN_KWARGS = {
    "model", "messages", "api_key", "api_base", "timeout", "stream",
    "max_tokens", "max_completion_tokens", "max_output_tokens",
    "temperature", "top_p", "top_k", "stop", "seed",
    "tools", "tool_choice", "reasoning_effort", "thinking", "output_config",
    "response_format", "parallel_tool_calls", "presence_penalty",
    "frequency_penalty", "user", "metadata", "extra_body", "extra_headers",
    "stream_options",
}


def _is_gemini_route(model: str, api_base: Optional[str] = None) -> bool:
    raw = str(model or "").strip().lower()
    if not raw:
        return False
    if raw.startswith("gemini/"):
        return True
    if raw.startswith("anthropic/"):
        return False
    stripped = raw
    for prefix in ("openai/", "responses/"):
        if stripped.startswith(prefix):
            stripped = stripped[len(prefix):]
            break
    if "gemini" not in stripped:
        return False
    try:
        host = str(urlsplit(str(api_base or "").strip()).hostname or "").lower()
    except Exception:
        host = ""
    return host == "openai-next.com" or host.endswith(".openai-next.com")


def _gemini_resolve_endpoint(
    clean_model: str,
    api_base: Optional[str],
    api_key: Optional[str],
    is_stream: bool,
    extra_headers: Optional[Dict[str, str]],
) -> Tuple[str, Dict[str, str]]:
    base = (api_base or "https://generativelanguage.googleapis.com").strip().rstrip("/")
    path_no_query = base.split("?", 1)[0]
    if path_no_query.endswith((":streamGenerateContent", ":generateContent")):
        url = base
        if is_stream and path_no_query.endswith(":streamGenerateContent") and "alt=sse" not in base:
            url = f"{base}{'&' if '?' in base else '?'}alt=sse"
    else:
        root = base
        for suffix in (
            "/v1/chat/completions",
            "/chat/completions",
            "/v1beta/models",
            "/v1beta",
            "/v1",
        ):
            if root.lower().endswith(suffix):
                root = root[:-len(suffix)]
                break
        root = root.rstrip("/")
        action = "streamGenerateContent?alt=sse" if is_stream else "generateContent"
        url = f"{root}/v1beta/models/{clean_model}:{action}"

    headers = {
        "Content-Type": "application/json",
        "Accept": "text/event-stream" if is_stream else "application/json",
        "User-Agent": DEFAULT_USER_AGENT,
    }
    if urlsplit(url).hostname == "generativelanguage.googleapis.com":
        effective_key = api_key or os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
        if effective_key:
            headers["x-goog-api-key"] = effective_key
    elif api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    headers.update(tokenrhythm_agent_headers(url))
    headers.update(session_id_headers())
    if extra_headers:
        headers.update(extra_headers)
    return url, headers


def _gemini_sanitize_schema(schema: Any) -> Dict[str, Any]:
    """将工具 JSON Schema 递归清洗为 Gemini functionDeclarations 可接受的子集。"""
    if not isinstance(schema, dict):
        return {"type": "object"}

    def _clean(node: Any) -> Any:
        if not isinstance(node, dict):
            return node
        out: Dict[str, Any] = {}
        for k, v in node.items():
            if k in _GEMINI_UNSUPPORTED_SCHEMA_KEYS:
                continue
            if k == "type" and isinstance(v, list):
                non_null = [str(item) for item in v if item != "null"]
                if "string" in non_null:
                    out["type"] = "string"
                elif non_null:
                    out["type"] = non_null[0]
                else:
                    out["type"] = "string"
            elif k == "properties" and isinstance(v, dict):
                cleaned_props = {
                    str(pk): _clean(pv)
                    for pk, pv in v.items()
                }
                if cleaned_props:
                    out["properties"] = cleaned_props
            elif k == "items":
                if isinstance(v, dict):
                    out["items"] = _clean(v)
                elif isinstance(v, list) and v:
                    out["items"] = _clean(v[0]) if isinstance(v[0], dict) else {"type": "string"}
            else:
                out[k] = v

        props = out.get("properties")
        if not isinstance(props, dict) or not props:
            out.pop("properties", None)
            out.pop("required", None)
        elif isinstance(out.get("required"), list):
            filtered_req = [r for r in out["required"] if r in props]
            if filtered_req:
                out["required"] = filtered_req
            else:
                out.pop("required", None)
        return out

    cleaned = _clean(schema)
    if not isinstance(cleaned, dict) or not cleaned:
        return {"type": "object"}
    return cleaned


def _gemini_translate_tools(tools: Any, *, json_schema: bool = False) -> List[Dict[str, Any]]:
    decls: List[Dict[str, Any]] = []
    for tool in tools or []:
        if not isinstance(tool, dict):
            continue
        fn = tool.get("function") or tool
        if not isinstance(fn, dict) or not fn.get("name"):
            continue
        params = fn.get("parameters") or {"type": "object"}
        decls.append({
            "name": str(fn["name"]),
            "description": str(fn.get("description") or ""),
            **({"parametersJsonSchema": params} if json_schema
               else {"parameters": _gemini_sanitize_schema(params)}),
        })
    return [{"functionDeclarations": decls}] if decls else []


def _gemini_translate_tool_choice(tool_choice: Any) -> Optional[Dict[str, Any]]:
    if tool_choice is None or tool_choice == "auto":
        return {"functionCallingConfig": {"mode": "AUTO"}}
    if tool_choice == "none":
        return {"functionCallingConfig": {"mode": "NONE"}}
    if tool_choice in ("required", "any"):
        return {"functionCallingConfig": {"mode": "ANY"}}
    if isinstance(tool_choice, dict):
        fn = tool_choice.get("function") or {}
        if fn.get("name"):
            return {
                "functionCallingConfig": {
                    "mode": "ANY",
                    "allowedFunctionNames": [str(fn["name"])],
                }
            }
    return {"functionCallingConfig": {"mode": "AUTO"}}


def _gemini_image_part(url: str) -> Optional[Dict[str, Any]]:
    url = str(url or "")
    if url.startswith("data:"):
        head, _, b64 = url.partition(",")
        mime_type = head[5:].split(";", 1)[0] or "image/png"
        if not b64:
            return None
        return {"inlineData": {"mimeType": mime_type, "data": b64}}
    if url:
        return {"fileData": {"fileUri": url}}
    return None


def _gemini_content_parts(content: Any) -> List[Dict[str, Any]]:
    if content is None:
        return []
    if isinstance(content, str):
        return [{"text": content}] if content else []
    parts: List[Dict[str, Any]] = []
    for item in content:
        if not isinstance(item, dict):
            continue
        item_type = item.get("type")
        if item_type in ("text", "input_text"):
            text = str(item.get("text") or "")
            if text:
                parts.append({"text": text})
        elif item_type == "image_url":
            img_part = _gemini_image_part((item.get("image_url") or {}).get("url"))
            if img_part is not None:
                parts.append(img_part)
        elif item_type == "image":
            source = item.get("source") or {}
            if source.get("type") == "base64" and source.get("data"):
                parts.append({
                    "inlineData": {
                        "mimeType": str(source.get("media_type") or "image/png"),
                        "data": str(source["data"]),
                    }
                })
            elif source.get("url"):
                parts.append({"fileData": {"fileUri": str(source["url"])}})
    return parts


def _gemini_append_turn(
    contents: List[Dict[str, Any]],
    role: str,
    parts: List[Dict[str, Any]],
) -> None:
    if not parts:
        return
    if contents and contents[-1].get("role") == role:
        contents[-1]["parts"].extend(parts)
    else:
        contents.append({"role": role, "parts": list(parts)})


def _gemini_translate_messages(messages: Any) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]]]:
    system_texts: List[str] = []
    contents: List[Dict[str, Any]] = []
    tool_call_id_to_name: Dict[str, str] = {}

    for msg in messages or []:
        if not isinstance(msg, dict):
            continue
        role = msg.get("role")
        content = msg.get("content")

        if role == "system":
            if isinstance(content, list):
                text = "\n".join(
                    str(item.get("text") or "")
                    for item in content
                    if isinstance(item, dict) and item.get("type") in ("text", "input_text")
                )
            else:
                text = str(content or "")
            if text:
                system_texts.append(text)
            continue

        if role == "assistant":
            parts = _gemini_content_parts(content)
            for tc in msg.get("tool_calls") or []:
                if not isinstance(tc, dict):
                    continue
                fn = tc.get("function") or {}
                fn_name = str(fn.get("name") or "")
                call_id = str(tc.get("id") or "")
                if call_id and fn_name:
                    tool_call_id_to_name[call_id] = fn_name
                try:
                    args_obj = json.loads(fn.get("arguments") or "{}")
                except (TypeError, ValueError) as exc:
                    raise ValueError(f"Gemini 工具参数不是有效 JSON（{fn_name}）") from exc
                if not isinstance(args_obj, dict):
                    raise ValueError(f"Gemini 工具参数必须是 JSON 对象（{fn_name}）")
                fc_obj: Dict[str, Any] = {"name": fn_name, "args": args_obj}
                if call_id:
                    fc_obj["id"] = call_id
                fc_part: Dict[str, Any] = {"functionCall": fc_obj}
                thought_sig = tc.get("thought_signature") or (
                    (tc.get("extra_content") or {}).get("google") or {}
                ).get("thought_signature")
                if thought_sig:
                    fc_part["thoughtSignature"] = str(thought_sig)
                parts.append(fc_part)
            if not parts:
                parts = [{"text": ""}]
            _gemini_append_turn(contents, "model", parts)
            continue

        if role == "tool":
            call_id = str(msg.get("tool_call_id") or "")
            fn_name = str(msg.get("name") or tool_call_id_to_name.get(call_id) or "unknown_tool")
            extra_parts: List[Dict[str, Any]] = []
            if isinstance(content, list):
                text_chunks: List[str] = []
                for item in content:
                    if not isinstance(item, dict):
                        continue
                    item_type = item.get("type")
                    if item_type in ("text", "input_text"):
                        text_chunks.append(str(item.get("text") or ""))
                    elif item_type == "image_url":
                        img_part = _gemini_image_part((item.get("image_url") or {}).get("url"))
                        if img_part is not None:
                            extra_parts.append(img_part)
                result_text = "\n".join(t for t in text_chunks if t)
            else:
                result_text = str(content or "")
            fn_resp: Dict[str, Any] = {
                "name": fn_name,
                "response": {"result": result_text},
            }
            if call_id:
                fn_resp["id"] = call_id
            _gemini_append_turn(contents, "user", [{"functionResponse": fn_resp}, *extra_parts])
            continue

        user_parts = _gemini_content_parts(content)
        if not user_parts:
            user_parts = [{"text": ""}]
        _gemini_append_turn(contents, "user", user_parts)

    system_instruction = (
        {"parts": [{"text": "\n\n".join(system_texts)}]}
        if system_texts
        else None
    )
    return system_instruction, contents


def _gemini_usage_to_chunk_usage(usage_raw: Any) -> Optional[ChunkUsage]:
    if not isinstance(usage_raw, dict):
        return None
    prompt_tokens = int(usage_raw.get("promptTokenCount") or 0)
    candidates_tokens = int(usage_raw.get("candidatesTokenCount") or 0)
    thoughts_tokens = int(usage_raw.get("thoughtsTokenCount") or 0)
    completion_tokens = candidates_tokens + thoughts_tokens
    total_tokens = int(usage_raw.get("totalTokenCount") or (prompt_tokens + completion_tokens))
    cached_raw = usage_raw.get("cachedContentTokenCount")
    cached_tokens = int(cached_raw) if cached_raw is not None else None
    return ChunkUsage(
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=total_tokens,
        prompt_tokens_details={"cached_tokens": cached_tokens} if cached_tokens is not None else None,
        prompt_cache_hit_tokens=cached_tokens,
    )


def _gemini_map_stream_error(error: Dict[str, Any]) -> NativeLLMError:
    code = error.get("code")
    status_str = str(error.get("status") or "").upper()
    msg = str(error.get("message") or error)
    http_code = int(code) if isinstance(code, int) else None
    if http_code in (401, 403) or status_str in ("UNAUTHENTICATED", "PERMISSION_DENIED"):
        return AuthenticationError(f"Gemini 鉴权失败: {msg}", status_code=http_code)
    if http_code == 429 or status_str == "RESOURCE_EXHAUSTED":
        return RateLimitError(f"Gemini 频率或配额受限: {msg}", status_code=http_code)
    if (http_code is not None and http_code >= 500) or status_str in ("INTERNAL", "UNAVAILABLE", "DEADLINE_EXCEEDED"):
        return APIConnectionError(f"Gemini 服务端故障: {msg}", status_code=http_code)
    return APIError(f"Gemini 请求失败: {msg}", status_code=http_code)


class GeminiStreamNormalizer:
    """将 Gemini Native generateContent / streamGenerateContent 响应归一化为 StreamChunk。"""

    def __init__(self, model: str = ""):
        self._model = model
        self._tool_index = 0
        self._saw_tool_calls = False

    def _map_finish_reason(self, raw_reason: Optional[str]) -> Optional[str]:
        if not raw_reason:
            return None
        upper = str(raw_reason).upper()
        if upper == "STOP":
            return "tool_calls" if self._saw_tool_calls else "stop"
        if upper == "MAX_TOKENS":
            return "length"
        if upper in {"SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII", "IMAGE_SAFETY"}:
            raise ContentFilteredError(f"Gemini 已拦截输出（{upper}），请检查请求内容。")
        if upper in {"MALFORMED_FUNCTION_CALL", "UNEXPECTED_TOOL_CALL", "TOO_MANY_TOOL_CALLS"}:
            raise APIError(f"Gemini 工具调用异常（{upper}），本次调用未执行。")
        raise APIError(f"Gemini 生成异常结束（{upper}）。")

    @staticmethod
    def _check_response(raw):
        if isinstance(raw.get("error"), dict):
            raise _gemini_map_stream_error(raw["error"])
        blocked = (raw.get("promptFeedback") or {}).get("blockReason")
        if blocked and blocked != "BLOCK_REASON_UNSPECIFIED":
            raise ContentFilteredError(f"Gemini 已拦截输入（{blocked}），请检查请求内容。")

    @staticmethod
    def _call_id(fc):
        # 历史按整个会话的 ID 配对，响应内的 index 在下一个 Step 从零开始。
        return str(fc.get("id") or f"call_{uuid.uuid4().hex}")

    def normalize(self, raw: Any) -> Optional[StreamChunk]:
        if not isinstance(raw, dict):
            return None
        self._check_response(raw)
        usage_obj = _gemini_usage_to_chunk_usage(raw.get("usageMetadata"))
        content_parts: List[str] = []
        reasoning_parts: List[str] = []
        tool_calls_list: List[ChunkToolCall] = []
        finish_reason: Optional[str] = None

        candidates = raw.get("candidates") or []
        if candidates and isinstance(candidates[0], dict):
            cand = candidates[0]
            parts = ((cand.get("content") or {}).get("parts")) or []
            for part in parts:
                if not isinstance(part, dict):
                    continue
                if "functionCall" in part and isinstance(part["functionCall"], dict):
                    fc = part["functionCall"]
                    self._saw_tool_calls = True
                    call_id = self._call_id(fc)
                    args_str = json.dumps(fc.get("args") or {}, ensure_ascii=False)
                    thought_sig = part.get("thoughtSignature")
                    tool_calls_list.append(
                        ChunkToolCall(
                            index=self._tool_index,
                            id=call_id,
                            type="function",
                            function=ToolCallFunction(
                                name=str(fc.get("name") or ""),
                                arguments=args_str,
                            ),
                            thought_signature=str(thought_sig) if thought_sig else None,
                        )
                    )
                    self._tool_index += 1
                elif part.get("thought") is True:
                    text = part.get("text") or ""
                    if text:
                        reasoning_parts.append(str(text))
                elif "text" in part:
                    text = part.get("text") or ""
                    if text:
                        content_parts.append(str(text))

            finish_reason = self._map_finish_reason(cand.get("finishReason"))

        if not content_parts and not reasoning_parts and not tool_calls_list and finish_reason is None and usage_obj is None:
            return None

        choices = []
        if content_parts or reasoning_parts or tool_calls_list or finish_reason is not None:
            choices.append(
                ChunkChoice(
                    delta=ChunkDelta(
                        content="".join(content_parts),
                        reasoning_content="".join(reasoning_parts),
                        tool_calls=tool_calls_list,
                    ),
                    finish_reason=finish_reason,
                    index=0,
                )
            )
        return StreamChunk(
            choices=choices,
            usage=usage_obj,
            id=raw.get("responseId"),
            model=raw.get("modelVersion") or self._model,
        )

    def finalize_sync(self, raw: dict) -> NativeSyncResponse:
        self._check_response(raw)
        content_parts: List[str] = []
        reasoning_parts: List[str] = []
        tool_calls_raw: List[Dict[str, Any]] = []
        finish_reason: Optional[str] = None
        candidates = (raw or {}).get("candidates") or []
        if candidates and isinstance(candidates[0], dict):
            cand = candidates[0]
            for part in ((cand.get("content") or {}).get("parts")) or []:
                if not isinstance(part, dict):
                    continue
                if "functionCall" in part and isinstance(part["functionCall"], dict):
                    fc = part["functionCall"]
                    self._saw_tool_calls = True
                    tc_dict: Dict[str, Any] = {
                        "index": len(tool_calls_raw),
                        "id": self._call_id(fc),
                        "type": "function",
                        "function": {
                            "name": str(fc.get("name") or ""),
                            "arguments": json.dumps(fc.get("args") or {}, ensure_ascii=False),
                        },
                    }
                    if part.get("thoughtSignature"):
                        tc_dict["thought_signature"] = str(part["thoughtSignature"])
                    tool_calls_raw.append(tc_dict)
                elif part.get("thought") is True:
                    if part.get("text"):
                        reasoning_parts.append(str(part["text"]))
                elif "text" in part and part.get("text"):
                    content_parts.append(str(part["text"]))
            finish_reason = self._map_finish_reason(cand.get("finishReason"))

        usage_raw = (raw or {}).get("usageMetadata") or {}
        prompt_tokens = int(usage_raw.get("promptTokenCount") or 0)
        completion_tokens = int(usage_raw.get("candidatesTokenCount") or 0) + int(usage_raw.get("thoughtsTokenCount") or 0)
        cached_raw = usage_raw.get("cachedContentTokenCount")
        openai_usage: Dict[str, Any] = {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": int(usage_raw.get("totalTokenCount") or (prompt_tokens + completion_tokens)),
        }
        if cached_raw is not None:
            openai_usage["prompt_tokens_details"] = {"cached_tokens": int(cached_raw)}
            openai_usage["prompt_cache_hit_tokens"] = int(cached_raw)

        openai_shaped = {
            "id": (raw or {}).get("responseId"),
            "model": (raw or {}).get("modelVersion") or self._model,
            "choices": [{
                "index": 0,
                "message": {
                    "role": "assistant",
                    "content": "".join(content_parts),
                    "reasoning_content": "".join(reasoning_parts),
                    "tool_calls": tool_calls_raw or None,
                },
                "finish_reason": finish_reason or "stop",
            }],
            "usage": openai_usage,
        }
        return NativeSyncResponse(
            openai_shaped,
            ChunkNormalizer(get_model_policy(model_name="openai/standard", api_base="")),
        )


def _gemini_response_format(config, fmt):
    kind = fmt.get("type") if isinstance(fmt, dict) else None
    if kind == "text":
        config["responseMimeType"] = "text/plain"
        return
    if kind not in ("json_object", "json_schema"):
        raise ValueError(f"Gemini 不支持 response_format 类型 {kind!r}")
    config["responseMimeType"] = "application/json"
    if kind == "json_schema":
        spec = fmt.get("json_schema")
        if not isinstance(spec, dict) or not isinstance(spec.get("schema"), dict):
            raise ValueError("Gemini 要求 json_schema.schema 为 JSON 对象")
        config["responseJsonSchema"] = spec["schema"]


def _gemini_thinking_config(model, effort):
    from core.reasoning_capabilities import get_reasoning_capability

    choice = "off" if effort == "none" else effort
    if choice not in get_reasoning_capability(model).options:
        raise ValueError(f"{model} 不支持思考档位 {choice!r}")
    if choice == "off":
        return {"thinkingBudget": 0}
    if model.lower().split("/")[-1].startswith("gemini-2.5-"):
        if choice in _GEMINI_25_BUDGET:
            return {"thinkingBudget": _GEMINI_25_BUDGET[choice], "includeThoughts": True}
    elif choice in _GEMINI_THINKING_LEVEL_MAP:
        return {"thinkingLevel": _GEMINI_THINKING_LEVEL_MAP[choice], "includeThoughts": True}
    raise ValueError(f"{model} 不支持思考档位 {choice!r}")


class _GeminiHops:
    """同一次生成的各段共享原始请求，仅追加服务端最新的续传令牌。"""

    def __init__(self, payload):
        self.payload = payload
        self.token = None
        self._seen = set()
        self._usage = {}
        self._hop_usage = {}
        self.window_usage = None

    def next_payload(self):
        if not self.token:
            raise APIError("Gemini 缺少续传令牌")
        self._usage = self._hop_usage
        token = self.token
        self.token = None
        return {**self.payload, "continuationToken": token}

    def consume(self, raw):
        GeminiStreamNormalizer._check_response(raw)
        usage = raw.get("usageMetadata")
        if usage:
            self.window_usage = _gemini_usage_to_chunk_usage(usage)
            # 每段内的流式用量是累计值，只有上一段的最终值可以相加。
            self._hop_usage = {
                key: self._usage.get(key, 0) + int(usage.get(key) or 0)
                for key in ("promptTokenCount", "candidatesTokenCount", "thoughtsTokenCount",
                            "totalTokenCount", "cachedContentTokenCount")
                if key in self._usage or key in usage
            }
            raw["usageMetadata"] = self._hop_usage
        candidates = raw.get("candidates")
        if not candidates or candidates[0].get("finishReason") != "CONTINUATION":
            return
        candidate = candidates[0]
        token = candidate.pop("continuationToken", None)
        if not isinstance(token, str) or not token:
            raise APIError("Gemini 缺少续传令牌")
        if token in self._seen or self.token is not None:
            raise APIError("Gemini 返回重复的续传令牌")
        # 1M 窗口最多 32 个 32K 段，禁止上游用不断变化的令牌无限续传。
        if len(self._seen) >= 31:
            raise APIError("Gemini 续传超过上下文窗口允许的段数")
        self._seen.add(token)
        self.token = token
        candidate.pop("finishReason")


class GeminiLongStream:
    """Harness 按段消费并登记 Step，独立传输调用方可以直接迭代整个响应。"""

    def __init__(self, send, payload, normalizer):
        self.hops = _GeminiHops(payload)
        self._send = send
        self._normalizer = normalizer
        self._response = send(payload)
        self._closed = threading.Event()

    def close(self):
        self._closed.set()
        self._response.close()

    def iter_hop(self):
        if self._closed.is_set():
            return
        if self.hops.token:
            self._response = self._send(self.hops.next_payload())
        try:
            if self._closed.is_set():
                return
            finished = False
            for raw in SSEDecoder.iter_events(self._response.iter_lines()):
                if self._closed.is_set():
                    return
                candidates = raw.get("candidates")
                if candidates and candidates[0].get("finishReason"):
                    finished = True
                self.hops.consume(raw)
                chunk = self._normalizer.normalize(raw)
                if chunk is not None:
                    if chunk.usage is not None:
                        chunk.usage.window_usage = self.hops.window_usage
                    yield chunk
            if not finished and not self._closed.is_set():
                raise APIError("Gemini 长输出缺少结束标记，响应不完整。")
        finally:
            self._response.close()

    def __iter__(self):
        while not self._closed.is_set():
            yield from self.iter_hop()
            if not self.hops.token:
                return


def _gemini_long_sync(send, payload, normalizer):
    hops = _GeminiHops(payload)
    parts = []
    while True:
        response = send(payload)
        try:
            raw = response.json()
        finally:
            response.close()
        hops.consume(raw)
        candidates = raw.get("candidates")
        if not candidates:
            raise APIError("Gemini 长输出缺少候选结果")
        candidate = candidates[0]
        parts.extend((candidate.get("content") or {}).get("parts") or [])
        if not hops.token:
            candidate["content"] = {"role": "model", "parts": parts}
            result = normalizer.finalize_sync(raw)
            if result.usage is not None:
                result.usage.window_usage = hops.window_usage
            return result
        payload = hops.next_payload()


def _gemini_completion(**kwargs):
    model = str(kwargs.get("model") or "")
    clean_model = model
    for prefix in ("gemini/", "openai/", "responses/"):
        if clean_model.lower().startswith(prefix):
            clean_model = clean_model[len(prefix):]
            break
    clean_model = clean_model.removeprefix("models/")

    is_stream = bool(kwargs.get("stream", False))
    url, headers = _gemini_resolve_endpoint(
        clean_model=clean_model,
        api_base=kwargs.get("api_base"),
        api_key=kwargs.get("api_key"),
        is_stream=is_stream,
        extra_headers=kwargs.get("extra_headers"),
    )

    for litellm_meta_key in ("num_retries", "allowed_openai_params", "metadata", "stream_options"):
        kwargs.pop(litellm_meta_key, None)

    unknown_keys = sorted(set(kwargs) - _GEMINI_KNOWN_KWARGS)
    if unknown_keys:
        logger.warning(
            "native gemini 传输忽略未识别的请求参数（不会发送到服务端）: %s",
            ", ".join(unknown_keys),
        )

    system_instruction, contents = _gemini_translate_messages(kwargs.get("messages"))
    payload: Dict[str, Any] = {"contents": contents}
    if system_instruction is not None:
        payload["systemInstruction"] = system_instruction

    # Google 支持原始 JSON Schema，兼容中转沿用其 OpenAPI 子集契约。
    gemini_tools = _gemini_translate_tools(
        kwargs.get("tools"), json_schema=urlsplit(url).hostname == "generativelanguage.googleapis.com"
    )
    if gemini_tools:
        payload["tools"] = gemini_tools
        tool_cfg = _gemini_translate_tool_choice(kwargs.get("tool_choice"))
        if tool_cfg is not None:
            payload["toolConfig"] = tool_cfg

    gen_cfg: Dict[str, Any] = {}
    max_tok = (
        kwargs.get("max_completion_tokens")
        or kwargs.get("max_tokens")
        or kwargs.get("max_output_tokens")
    )
    long_decode = (
        urlsplit(url).hostname == "generativelanguage.googleapis.com"
        and clean_model.lower() in {"gemini-4-neon", "gemini-4-hydrogen", "gemini-4-carbon", "gemini-4-argon"}
        and max_tok is not None and int(max_tok) > 65536
    )
    if max_tok is not None:
        if long_decode and int(max_tok) > 1048576:
            raise ValueError("Gemini 4 最大输出不可超过 1048576")
        gen_cfg["maxOutputTokens"] = int(max_tok) if long_decode else min(int(max_tok), 65536)
    if kwargs.get("temperature") is not None:
        gen_cfg["temperature"] = kwargs["temperature"]
    if kwargs.get("top_p") is not None:
        gen_cfg["topP"] = kwargs["top_p"]
    if kwargs.get("top_k") is not None:
        gen_cfg["topK"] = kwargs["top_k"]
    if kwargs.get("seed") is not None:
        gen_cfg["seed"] = kwargs["seed"]
    stop = kwargs.get("stop")
    if stop:
        gen_cfg["stopSequences"] = [stop] if isinstance(stop, str) else list(stop)

    fmt = kwargs.get("response_format")
    if fmt is not None:
        _gemini_response_format(gen_cfg, fmt)

    effort = str(kwargs.get("reasoning_effort") or "").strip().lower()
    if effort and effort != "default":
        gen_cfg["thinkingConfig"] = _gemini_thinking_config(clean_model, effort)
    elif max_tok is None or int(max_tok) > 16:
        gen_cfg["thinkingConfig"] = {"includeThoughts": True}

    if gen_cfg:
        payload["generationConfig"] = gen_cfg

    extra_body = kwargs.get("extra_body")
    if isinstance(extra_body, dict):
        for ek, ev in extra_body.items():
            if ek == "generationConfig" and isinstance(ev, dict) and isinstance(payload.get("generationConfig"), dict):
                payload["generationConfig"].update(ev)
            else:
                payload[ek] = ev

    req_timeout = kwargs.get("timeout")
    timeout_arg = None
    if req_timeout is not None:
        timeout_arg = httpx.Timeout(
            connect=min(15.0, float(req_timeout)),
            read=600.0 if is_stream else float(req_timeout),
            write=30.0,
            pool=10.0,
        )

    normalizer = GeminiStreamNormalizer(clean_model)
    if long_decode:
        def send(body):
            return _send_request(url, headers, body, is_stream, timeout_arg)

        if is_stream:
            return GeminiLongStream(send, payload, normalizer)
        return _gemini_long_sync(send, payload, normalizer)
    return _dispatch_request(url, headers, payload, is_stream, timeout_arg, normalizer)


_RESPONSES_PASSTHROUGH_KEYS = (
    "instructions",
    "previous_response_id",
    "reasoning",
    "temperature",
    "top_p",
    "parallel_tool_calls",
    "store",
    "truncation",
    "text",
    "include",
    "user",
    "metadata",
    "prompt_cache_key",
    "service_tier",
    "max_tool_calls",
)

_RESPONSES_KNOWN_KWARGS = frozenset({
    "model",
    "input",
    "api_key",
    "api_base",
    "stream",
    "timeout",
    "tools",
    "tool_choice",
    "max_output_tokens",
    "max_tokens",
    "max_completion_tokens",
    "extra_headers",
    "extra_body",
}) | frozenset(_RESPONSES_PASSTHROUGH_KEYS)

_RESPONSES_MIN_OUTPUT_TOKENS = 16


def _responses_resolve_endpoint(
    model: str,
    api_key: Optional[str],
    api_base: Optional[str],
    policy: ModelPolicy,
    extra_headers: Optional[Dict[str, str]],
    is_stream: bool,
) -> Tuple[str, Dict[str, str], str]:
    clean_model = model
    if "/" in model:
        prefix, remainder = model.split("/", 1)
        if prefix.lower() in (
            "openai",
            "responses",
            "deepseek",
            "moonshot",
            "zhipu",
            "dashscope",
            "minimax",
        ):
            clean_model = remainder

    if api_base:
        base = str(api_base).strip().rstrip("/")
        if base.endswith("/responses"):
            url = base
        elif base.endswith("/chat/completions"):
            url = f"{base[:-len('/chat/completions')]}/responses"
        else:
            url = f"{base}/responses"
    else:
        url = "https://api.openai.com/v1/responses"

    headers: Dict[str, str] = {
        "Content-Type": "application/json",
        "Accept": "text/event-stream" if is_stream else "application/json",
    }
    effective_key = api_key or os.environ.get("OPENAI_API_KEY")
    if effective_key:
        headers["Authorization"] = f"Bearer {effective_key}"

    headers.update(policy.default_headers)
    headers.update(tokenrhythm_agent_headers(url))
    headers.update(session_id_headers())
    if extra_headers:
        headers.update(extra_headers)

    return url, headers, clean_model


class NativeResponsesStreamResponse:
    """包装原生 OpenAI Responses SSE 流，产出原始事件字典并支持硬中断关闭。"""

    def __init__(self, response: httpx.Response):
        self._response = response
        self._closed = False
        self._lock = threading.Lock()

    def __iter__(self) -> Iterator[Dict[str, Any]]:
        current_event: Optional[str] = None
        try:
            for raw_line in self._response.iter_lines():
                line = raw_line.strip()
                if not line:
                    current_event = None
                    continue
                if line.startswith(":"):
                    continue
                if line.startswith("event:"):
                    current_event = line[6:].strip() or None
                    continue
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    event_obj = json.loads(data)
                except json.JSONDecodeError:
                    continue
                if isinstance(event_obj, dict):
                    if current_event and not event_obj.get("type"):
                        event_obj.setdefault("type", current_event)
                    yield event_obj
                current_event = None
        finally:
            self.close()

    def close(self) -> None:
        """物理级硬中断：立即关闭底层响应流。"""
        with self._lock:
            if self._closed:
                return
            self._closed = True
        try:
            self._response.close()
        except Exception:
            pass


class _ResponsesSyntheticEventStream:
    """将非流式 JSON 响应包装为带 close() 的轻量事件迭代器。"""

    def __init__(self, events: List[Dict[str, Any]]):
        self._events = events

    def __iter__(self) -> Iterator[Dict[str, Any]]:
        return iter(self._events)

    def close(self) -> None:
        pass


def _responses_events_from_sync_json(
    raw_json: Dict[str, Any],
) -> _ResponsesSyntheticEventStream:
    events: List[Dict[str, Any]] = []
    if not isinstance(raw_json, dict):
        return _ResponsesSyntheticEventStream(events)
    resp_id = str(raw_json.get("id") or "")
    if resp_id:
        events.append({"type": "response.created", "response": {"id": resp_id}})
    for item in raw_json.get("output") or ():
        if not isinstance(item, dict) or item.get("type") != "message":
            continue
        for part in item.get("content") or ():
            if (
                isinstance(part, dict)
                and part.get("type") in ("output_text", "text")
                and part.get("text")
            ):
                events.append({
                    "type": "response.output_text.delta",
                    "delta": str(part["text"]),
                })
    events.append({"type": "response.completed", "response": raw_json})
    return _ResponsesSyntheticEventStream(events)


def native_responses(**kwargs) -> Any:
    model = str(kwargs.get("model") or "")
    api_base = kwargs.get("api_base")
    api_key = kwargs.get("api_key")
    is_stream = bool(kwargs.get("stream", False))

    policy = get_model_policy(model_name=model, api_base=api_base)
    url, headers, clean_model = _responses_resolve_endpoint(
        model=model,
        api_key=api_key,
        api_base=api_base,
        policy=policy,
        extra_headers=kwargs.get("extra_headers"),
        is_stream=is_stream,
    )

    for litellm_meta_key in ("num_retries", "allowed_openai_params", "stream_options"):
        kwargs.pop(litellm_meta_key, None)

    unknown_keys = sorted(set(kwargs) - _RESPONSES_KNOWN_KWARGS)
    if unknown_keys:
        logger.warning(
            "native responses 传输忽略未识别的请求参数（不会发送到服务端）: %s",
            ", ".join(unknown_keys),
        )

    raw_input = kwargs.get("input")
    payload: Dict[str, Any] = {
        "model": clean_model,
        "input": [] if raw_input is None else raw_input,
        "stream": is_stream,
    }

    tools = kwargs.get("tools")
    if tools:
        payload["tools"] = tools
        if kwargs.get("tool_choice") is not None:
            payload["tool_choice"] = kwargs["tool_choice"]

    max_out = kwargs.get("max_output_tokens")
    if max_out is None:
        max_out = kwargs.get("max_tokens")
    if max_out is None:
        max_out = kwargs.get("max_completion_tokens")
    if max_out is not None:
        payload["max_output_tokens"] = max(_RESPONSES_MIN_OUTPUT_TOKENS, int(max_out))

    for passthrough_key in _RESPONSES_PASSTHROUGH_KEYS:
        value = kwargs.get(passthrough_key)
        if value is not None:
            payload[passthrough_key] = value

    extra_body = kwargs.get("extra_body")
    if isinstance(extra_body, dict):
        payload.update(extra_body)

    req_timeout = kwargs.get("timeout")
    timeout_arg = None
    if req_timeout is not None:
        timeout_arg = httpx.Timeout(
            connect=min(15.0, float(req_timeout)),
            read=600.0 if is_stream else float(req_timeout),
            write=30.0,
            pool=10.0,
        )

    client = _get_shared_client()
    req = client.build_request(
        "POST", url, headers=headers, json=payload, timeout=timeout_arg
    )
    try:
        resp = client.send(req, stream=is_stream)
    except httpx.RequestError as exc:
        raise APIConnectionError(f"无法建立与模型服务端的连接: {exc}") from exc

    if resp.status_code != 200:
        try:
            resp.read()
        except httpx.HTTPError as exc:
            raise APIConnectionError(f"错误响应体读取失败: {exc}") from exc
        finally:
            resp.close()
        raise _map_http_error(resp)

    if is_stream:
        resp_headers = getattr(resp, "headers", None) or {}
        content_type = str(resp_headers.get("content-type") or "").lower()
        if "application/json" in content_type:
            try:
                resp.read()
                raw_json = resp.json()
            except (httpx.HTTPError, ValueError) as exc:
                raise APIConnectionError(f"Responses JSON 响应读取失败: {exc}") from exc
            finally:
                resp.close()
            return _responses_events_from_sync_json(raw_json)
        return NativeResponsesStreamResponse(resp)

    try:
        return resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise APIConnectionError(f"非流式响应体读取失败: {exc}") from exc

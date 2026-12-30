from __future__ import annotations

import functools
import hashlib
import json
import logging
import os
import re
import threading
import time
from pathlib import Path
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

logger = logging.getLogger(__name__)

BASE_URL = "https://tokenrhythm.studio"
API_BASE_URL = BASE_URL + "/v1"
DEFAULT_PROVIDER_NAME = "基元律动"
MANAGED_PROVIDER_FLAG = "managed_by"
# 注意：这个值不是插件名。core/plugin_loader 的孤儿清理会通过
# _core_managed_markers() 把它排除，否则每次启动都会把账号绑定的厂商连 Key 删掉。
MANAGED_PROVIDER_VALUE = "tokenrhythm"
# 上游某条模型记录缺 contextWindow（或给了非正数）时的保守兜底值：只为让本地
# 配置有个合法正数，不代表模型真实上限——有值一律用接口给的 contextWindow。
DEFAULT_CONTEXT_WINDOW = 128000
API_KEY_NAME = "星瑶Code"

_REQUEST_TIMEOUT = 20.0
# MCP 启用时校验 Key 的探测超时：短于常规请求，避免点「启用」后界面长时间等待
_KEY_PROBE_TIMEOUT = 8.0
_TERMS_CACHE_TTL = 30 * 60
# 会话健康检查结果缓存时长：对话入口每轮都会问一次，60 秒内复用上次结论，
# 避免每发一条消息都打一次 /api/auth/me。
_SESSION_HEALTH_TTL = 60.0


def _tokenrhythm_secret_dir() -> Path:
    from core.data_paths import get_data_dir

    return get_data_dir() / "secrets"


_TR_SECRET_DIR = _tokenrhythm_secret_dir()
try:
    _TR_SECRET_DIR.mkdir(parents=True, exist_ok=True)
except OSError:
    pass
_SESSION_FILE = _TR_SECRET_DIR / "tokenrhythm_session.json"
_BINDING_FILE = _TR_SECRET_DIR / "tokenrhythm_binding.json"

_CAPTCHA_ERROR_CODES = frozenset(
    {"CAPTCHA_REQUIRED", "CAPTCHA_INVALID", "CAPTCHA_SERVICE_UNAVAILABLE"}
)

# 各错误码对应的用户引导：既要说明"要完成安全验证"，也要给出兜底路径（密码登录）。
_CAPTCHA_HINTS = {
    "CAPTCHA_REQUIRED": (
        "短信登录需要完成安全验证，请重试或在弹窗内完成滑块验证；"
        "若仍失败可改用密码登录。"
    ),
    "CAPTCHA_INVALID": (
        "安全验证未通过或已过期，请在弹窗内重新完成滑块验证后再试；"
        "若仍失败可改用密码登录。"
    ),
    "CAPTCHA_SERVICE_UNAVAILABLE": (
        "安全验证服务暂时不可用，请稍后重试或在弹窗内重新完成滑块验证；"
        "若仍失败可改用密码登录。"
    ),
}

_PLAIN_KEY_FIELDS = ("key", "apiKey", "secret", "plaintext", "token")

_LOCK = threading.RLock()
_CLIENT: httpx.Client | None = None
_STATE: dict[str, Any] = {
    "logged_in": False,
    "user": None,
    "challenge_id": None,
    "challenge_phone": None,
    "terms_version": None,
    "terms_fetched_at": 0.0,
    "restored": False,
}

# 会话健康检查（session_health）的上次结论：{"result": dict | None, "at": monotonic}
# at 是判定时刻，用于 60 秒 TTL；登录 / 退出 / 重置时清空，避免拿旧结论卡住新会话。
_HEALTH_CACHE: dict[str, Any] = {"result": None, "at": 0.0}

# 会话健康检查的三种中文原因：区分「没登录」「登录失效」「网络不通」，文案直接给
# 用户看——网络抖动时不该逼用户重新登录，所以这两种结论绝不能合并成一句话。
_HEALTH_REASON_NO_LOGIN = "未登录基元律动账号"
_HEALTH_REASON_EXPIRED = "登录已失效，请重新登录"
_HEALTH_REASON_NETWORK = "会话校验失败（网络异常，可稍后重试）"
_TRANSIENT_HTTP_STATUSES = frozenset({408, 429})

# 会话 cookie 的指纹：只有相对上次落盘发生变化时才重新加密写文件。
# 服务端会在请求之间轮换 tr_session，而旧实现只在登录那一刻存一次盘，
# 重启后恢复的往往已是作废快照——这是登录态两三天就失效的主因。
_COOKIE_DIGEST = ""

# 会话保活：服务端没有 refresh 端点，客户端只能靠「定期活动」维持会话，
# 并在服务端下发新 cookie 时回写。间隔默认 10 分钟，设为 0 可关闭。
_KEEPALIVE_ENV = "YCODE_TR_KEEPALIVE_MINUTES"
_KEEPALIVE_DEFAULT_MINUTES = 10.0
_KEEPALIVE_MIN_SECONDS = 60.0
_KEEPALIVE_THREAD: threading.Thread | None = None
_KEEPALIVE_LOCK = threading.Lock()
_KEEPALIVE_STOP = threading.Event()
# 主线程与保活线程都可能触发回写：串行化文件写入，避免并发 truncate 写出半截密文。
_SESSION_WRITE_LOCK = threading.Lock()
_BINDING_WRITE_LOCK = threading.Lock()


class TokenRhythmAuthError(RuntimeError):
    """登录 / 绑定失败。message 为可直接展示给用户的中文提示。"""

    def __init__(
        self,
        message: str,
        *,
        code: Any = None,
        server_message: str = "",
        status: int | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.server_message = server_message
        self.status = status


def _atomic_write_text(path: Path, content: str, lock: threading.Lock) -> None:
    """串行化 + 临时文件原子替换落盘，避免中途强退写出半截密文。"""
    with lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.parent / f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp"
        try:
            tmp.write_text(content, encoding="utf-8")
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
            os.replace(tmp, path)
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass


def _snapshot_cookies(client: httpx.Client) -> list[dict[str, Any]]:
    """提取未过期 cookie 并按同域去重（保留最新 / 有效期更长的一条）。"""
    now = time.time()
    jar = list(getattr(getattr(client, "cookies", None), "jar", None) or ())
    dedup: dict[tuple[str, str, str], tuple[int, dict[str, Any]]] = {}
    for idx, cookie in enumerate(jar):
        name = str(getattr(cookie, "name", "") or "")
        value = str(getattr(cookie, "value", "") or "")
        if not name or not value:
            continue
        expires = getattr(cookie, "expires", None)
        exp_val: int | float | None = None
        if expires is not None:
            try:
                exp_float = float(expires)
                if exp_float <= now:
                    continue
                exp_val = int(exp_float) if exp_float.is_integer() else exp_float
            except (TypeError, ValueError):
                continue
        domain = str(getattr(cookie, "domain", "") or "")
        path = str(getattr(cookie, "path", "") or "/")
        host = domain.lower().lstrip(".")
        dedup_domain = "tokenrhythm.studio" if host == "tokenrhythm.studio" else domain
        key = (dedup_domain, path, name)
        entry = {
            "name": name,
            "value": value,
            "domain": domain,
            "path": path,
            "expires": exp_val,
        }
        prev = dedup.get(key)
        if prev is None:
            dedup[key] = (idx, entry)
            continue
        prev_idx, prev_entry = prev
        prev_exp = prev_entry.get("expires")
        if prev_exp is not None and exp_val is not None:
            if (float(exp_val), idx) >= (float(prev_exp), prev_idx):
                dedup[key] = (idx, entry)
        else:
            dedup[key] = (idx, entry)
    return [pair[1] for pair in dedup.values()]


def _save_session(client: httpx.Client) -> bool:
    """把当前会话 cookie 加密写入本地，供下次启动恢复登录态。

    只保存 name/value/domain/path/expires；cookie 等同于账号凭证，整体经
    DPAPI 加密（绑定当前 Windows 用户）后再原子落盘。已过期的 cookie 不写。
    保存失败只记日志，绝不影响本次登录结果；返回是否真的写了盘。
    """
    global _COOKIE_DIGEST
    try:
        cookies = _snapshot_cookies(client)
        if not cookies:
            return False
        from core.credentials import protect_secret

        now = time.time()
        payload = json.dumps(
            {"v": 1, "saved_at": int(now), "cookies": cookies}, ensure_ascii=False
        )
        encrypted = protect_secret(payload)
        _atomic_write_text(_SESSION_FILE, encrypted, _SESSION_WRITE_LOCK)
        _COOKIE_DIGEST = _cookie_digest(client)
        return True
    except Exception:  # noqa: BLE001 - 持久化失败不能影响登录主流程
        logger.warning("基元律动会话保存失败（不影响本次登录）", exc_info=True)
        return False


def _cookie_digest(client: httpx.Client) -> str:
    """cookie jar 的稳定指纹：含 expires 以便滑动续期也能触发回写。"""
    cookies = _snapshot_cookies(client)
    parts = sorted(
        f"{c['domain']}\x00{c['path']}\x00{c['name']}\x00{c['value']}\x00{c['expires']}"
        for c in cookies
    )
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()


def _save_session_if_changed(client: httpx.Client) -> None:
    """cookie jar 相对上次落盘有变化才重新加密写文件。

    每个请求都做一次 DPAPI 加密代价过高，而服务端只在轮换会话或滑动续期时
    更新 cookie，所以用指纹去重；写盘失败只记 debug 日志，绝不影响本次请求。
    """
    try:
        digest = _cookie_digest(client)
        if digest == _COOKIE_DIGEST:
            return
        _save_session(client)
    except Exception:  # noqa: BLE001 - 回写失败不能影响请求结果
        logger.debug("基元律动会话回写失败", exc_info=True)


def _load_session(client: httpx.Client) -> bool:
    global _COOKIE_DIGEST
    try:
        if not _SESSION_FILE.exists():
            return False
        from core.credentials import unprotect_secret

        raw = unprotect_secret(_SESSION_FILE.read_text(encoding="utf-8").strip())
        data = json.loads(raw)
        cookies = data.get("cookies") if isinstance(data, dict) else None
        if not isinstance(cookies, list) or not cookies:
            return False
        now = time.time()
        restored = False
        for item in cookies:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "")
            value = str(item.get("value") or "")
            if not name or not value:
                continue
            expires = item.get("expires")
            exp_int: int | None = None
            if expires is not None:
                try:
                    exp_float = float(expires)
                    if exp_float <= now:
                        continue
                    exp_int = int(exp_float)
                except (TypeError, ValueError):
                    continue
            domain = str(item.get("domain") or "tokenrhythm.studio")
            path = str(item.get("path") or "/")
            client.cookies.set(
                name,
                value,
                domain=domain,
                path=path,
            )
            if exp_int is not None:
                for ck in getattr(client.cookies, "jar", ()) or ():
                    if ck.name == name and ck.domain == domain and ck.path == path:
                        ck.expires = exp_int
            restored = True
        if restored:
            _COOKIE_DIGEST = _cookie_digest(client)
        return restored
    except Exception:  # noqa: BLE001 - 恢复失败按未登录处理
        logger.warning("基元律动会话恢复失败，按未登录处理", exc_info=True)
        return False


def _clear_session() -> None:
    try:
        _SESSION_FILE.unlink(missing_ok=True)
    except OSError:
        logger.warning("基元律动会话清理失败", exc_info=True)


def _keepalive_interval_seconds() -> float:
    """保活间隔（秒）；0 表示关闭。低于 60 秒一律抬到 60 秒，避免配置手滑刷屏。"""
    raw = os.environ.get(_KEEPALIVE_ENV, "").strip()
    if raw:
        try:
            minutes = float(raw)
        except ValueError:
            minutes = _KEEPALIVE_DEFAULT_MINUTES
    else:
        minutes = _KEEPALIVE_DEFAULT_MINUTES
    if minutes <= 0:
        return 0.0
    return max(_KEEPALIVE_MIN_SECONDS, minutes * 60.0)


def _keepalive_loop(interval: float) -> None:
    """低频探活：维持服务端会话活跃，并借响应把轮换后的 cookie 回写。

    - 按墙钟时间 + ≤30s 短切片等待，休眠唤醒后能迅速补发保活；
    - 遇到网络/5xx 等临时故障时缩短到 60s 重试，绝不误清本地会话；
    - 未登录 / 未恢复会话时直接跳过，空闲进程不会产生任何请求；
    - 任何异常都在线程内吞掉，保活失败不能把主进程带崩。
    """
    last_ping = time.time()
    wait_seconds = interval
    while not _KEEPALIVE_STOP.wait(min(wait_seconds, 30.0)):
        now = time.time()
        if now < last_ping:
            last_ping = now
        if now - last_ping < wait_seconds:
            continue
        with _LOCK:
            active = bool(_STATE.get("logged_in") or _STATE.get("restored"))
        if not active:
            last_ping = now
            wait_seconds = interval
            continue
        last_ping = now
        try:
            health = session_health(force=True)
            if (
                isinstance(health, dict)
                and not health.get("ok")
                and health.get("reason") == _HEALTH_REASON_NETWORK
            ):
                wait_seconds = min(interval, 60.0)
            else:
                wait_seconds = interval
        except Exception:  # noqa: BLE001 - 保活线程绝不向外抛
            logger.debug("基元律动会话保活异常", exc_info=True)
            wait_seconds = min(interval, 60.0)


def _ensure_keepalive() -> None:
    """幂等启动保活线程；间隔为 0 时不做任何事。"""
    global _KEEPALIVE_THREAD
    interval = _keepalive_interval_seconds()
    if interval <= 0:
        return
    with _KEEPALIVE_LOCK:
        if _KEEPALIVE_THREAD is not None and _KEEPALIVE_THREAD.is_alive():
            return
        thread = threading.Thread(
            target=_keepalive_loop,
            args=(interval,),
            name="tr-session-keepalive",
            daemon=True,
        )
        _KEEPALIVE_THREAD = thread
        thread.start()


def _stop_keepalive() -> None:
    """唤醒并等待保活线程结束；供测试与进程收尾使用。"""
    global _KEEPALIVE_THREAD
    with _KEEPALIVE_LOCK:
        thread = _KEEPALIVE_THREAD
        _KEEPALIVE_THREAD = None
    if thread is None:
        return
    _KEEPALIVE_STOP.set()
    thread.join(timeout=2.0)
    _KEEPALIVE_STOP.clear()


def _get_client() -> httpx.Client:
    global _CLIENT
    with _LOCK:
        if _CLIENT is None:
            client = httpx.Client(timeout=_REQUEST_TIMEOUT)
            if _load_session(client):
                _STATE["restored"] = True
                _ensure_keepalive()
            _CLIENT = client
        return _CLIENT


def _reset_state() -> None:
    global _CLIENT, _COOKIE_DIGEST
    with _LOCK:
        client = _CLIENT
        _CLIENT = None
        _STATE.update(
            {
                "logged_in": False,
                "user": None,
                "challenge_id": None,
                "challenge_phone": None,
                "terms_version": None,
                "terms_fetched_at": 0.0,
                # 退出/重置后下次必须重新判定是否能从本地恢复会话，
                # 否则残留的 restored=True 会让 account_status 白发一次 /auth/me
                "restored": False,
            }
        )
    # 会话状态变了：健康检查缓存必须同步作废，否则旧结论会卡住新会话最多 60 秒
    _invalidate_health_cache()
    _COOKIE_DIGEST = ""
    if client is not None:
        try:
            cookies = getattr(client, "cookies", None)
            clear_fn = getattr(cookies, "clear", None)
            if callable(clear_fn):
                clear_fn()
        except Exception:
            pass
        try:
            client.close()
        except Exception:
            pass


def logout() -> dict:
    """退出登录：先删掉服务端那枚专属 Key，再清本地绑定 / 会话 / 进程内状态。

    顺序固定：``POST /api/api-keys/{id}/delete`` → 记录未删成待清队列 →
    清当前激活绑定 → 清会话文件与进程状态。删 Key 失败时把 key_id 记入对应账号
    的 pending_deletes，下次该账号重新登录时自动补删，避免 Key 越积越多触发上限。
    """
    store = _load_binding_store()
    active = store.get("active") or {}
    account_id = str(active.get("account_id") or "").strip()
    key_id = str(active.get("key_id") or "").strip()
    deleted = _delete_api_key(key_id) if key_id else False
    if account_id:
        store["accounts"].pop(account_id, None)
        if key_id and not deleted:
            bucket = store["pending_deletes"].setdefault(account_id, [])
            if key_id not in bucket:
                bucket.append(key_id)
        _save_binding_store(store)
    providers_removed = _delete_tr_providers()
    _clear_binding()
    _reset_state()
    _clear_session()
    # 返回删除结果：删 Key 失败时前端要如实提示用户去控制台手动清理，
    # 不能一律显示"已删除"。
    return {
        "ok": True,
        "had_key": bool(key_id),
        "key_deleted": deleted,
        "providers_removed": providers_removed,
    }


def _require_login() -> None:
    with _LOCK:
        logged_in = bool(_STATE.get("logged_in"))
    if not logged_in:
        raise TokenRhythmAuthError("尚未登录基元律动账号，请先登录后再自动绑定 API Key")


def _headers_for(method: str) -> dict[str, str]:
    headers = {"accept": "application/json"}
    if method.upper() != "GET":
        # 非 GET 必须补 CSRF 相关头，否则服务端返回 403 CSRF_INVALID。
        headers.update(
            {
                "content-type": "application/json",
                "origin": BASE_URL,
                "referer": BASE_URL + "/",
                "sec-fetch-site": "same-origin",
            }
        )
        try:
            csrf_token = _get_client().cookies.get("tr_csrf")
        except Exception:
            csrf_token = None
        if csrf_token:
            headers["x-csrf-token"] = str(csrf_token)
    try:
        from core.llm_policy import tokenrhythm_agent_headers

        headers.update(tokenrhythm_agent_headers(BASE_URL))
    except Exception:
        pass
    return headers


def _is_error_code(code: Any) -> bool:
    return isinstance(code, str) and code.strip() != ""


def _json_payload(response: Any, status: int) -> dict:
    try:
        payload = response.json()
    except Exception as error:
        raise TokenRhythmAuthError(
            f"服务端返回了无法解析的响应（HTTP {status}），请稍后重试"
        ) from error
    if not isinstance(payload, dict):
        raise TokenRhythmAuthError(
            f"服务端返回了非预期的响应格式（HTTP {status}），请稍后重试"
        )
    return payload


def _error_text(server_message: str, code: Any, status: int) -> str:
    text = server_message or f"服务端请求失败（HTTP {status}）"
    if code:
        text = f"{text}（错误码：{code}）"
    return text


def _request(
    method: str,
    path: str,
    body: dict | None = None,
    *,
    allow_empty_data: bool = False,
    timeout: float | None = None,
) -> dict:
    url = BASE_URL + path
    try:
        response = _get_client().request(
            method.upper(),
            url,
            json=body,
            headers=_headers_for(method),
            timeout=timeout if timeout is not None else _REQUEST_TIMEOUT,
        )
    except httpx.HTTPError as error:
        raise TokenRhythmAuthError(
            f"网络请求失败，请检查网络后重试：{error}"
        ) from error
    except Exception as error:  # 兜底：任何非 HTTP 层异常也收敛成可展示中文
        raise TokenRhythmAuthError(f"请求基元律动服务失败：{error}") from error

    status = int(getattr(response, "status_code", 0) or 0)
    payload = _json_payload(response, status)
    code = payload.get("code")
    server_message = str(payload.get("message") or "").strip()
    has_data = payload.get("data") is not None
    failed = (
        status >= 400
        or _is_error_code(code)
        or (code is not None and code != 0)
        or (not has_data and not allow_empty_data)
    )
    if failed:
        raise TokenRhythmAuthError(
            _error_text(server_message, code, status),
            code=code,
            server_message=server_message,
            status=status,
        )
    # 成功响应可能带来轮换后的会话 cookie：立刻回写，保证重启后拿到最新快照。
    _save_session_if_changed(_get_client())
    return payload


def _payload_data(payload: dict) -> dict:
    data = payload.get("data")
    return data if isinstance(data, dict) else {}


def _user_from(payload: dict) -> dict:
    data = _payload_data(payload)
    user = data.get("user")
    if isinstance(user, dict):
        return user
    return data


def _as_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def password_login(account: str, password: str) -> dict:
    """密码登录，并用 GET /api/auth/me 校验会话。"""
    account = str(account or "").strip()
    password = str(password or "")
    if not account:
        raise TokenRhythmAuthError("请输入基元律动账号（手机号或邮箱）")
    if not password:
        raise TokenRhythmAuthError("请输入基元律动账号密码")

    login_payload = _request(
        "POST", "/api/auth/login", {"account": account, "password": password}
    )
    user = _user_from(login_payload)

    me_payload = _request("GET", "/api/auth/me")
    me_user = _user_from(me_payload)
    if me_user:
        user = me_user
    if not user:
        raise TokenRhythmAuthError("登录成功，但服务端未返回用户信息，请稍后重试")

    with _LOCK:
        _STATE["logged_in"] = True
        _STATE["user"] = user
        _STATE["challenge_id"] = None
        _STATE["challenge_phone"] = None
    _save_session(_get_client())
    _ensure_keepalive()
    # 刚登录的会话必须立刻重新校验，不能拿登录前的旧健康结论挡住对话
    _invalidate_health_cache()
    return {"user": user, "ok": True}


def send_sms_code(phone: str, captcha_verify_param: str | None = None) -> dict:
    """发送短信验证码，challengeId 保存在进程内供 sms_login 使用。

    captcha_verify_param 是阿里云验证码 success 回调产出的凭证，官方前端在发码
    请求里原样上送为 ``captchaVerifyParam``。只有非空时才加该字段：空串会被服务端
    当成“提供了但无效”直接判失败，所以空值一律不带该键。该值是一次性校验凭据，
    绝不写日志。
    """
    phone = str(phone or "").strip()
    if not phone:
        raise TokenRhythmAuthError("请输入手机号")
    body: dict[str, Any] = {"scene": "login_register", "phone": phone}
    captcha = str(captcha_verify_param or "")
    if captcha.strip():
        body["captchaVerifyParam"] = captcha
    try:
        payload = _request("POST", "/api/auth/sms/send", body)
    except TokenRhythmAuthError as error:
        code = str(error.code or "")
        if code in _CAPTCHA_ERROR_CODES:
            hint = _CAPTCHA_HINTS.get(
                code,
                "短信登录需要完成安全验证，请重试或在弹窗内完成滑块验证；"
                "若仍失败可改用密码登录。",
            )
            detail = f"服务端返回：{error.server_message}" if error.server_message else ""
            raise TokenRhythmAuthError(
                hint + detail,
                code=error.code,
                server_message=error.server_message,
                status=error.status,
            ) from error
        raise

    data = _payload_data(payload)
    challenge_id = str(data.get("challengeId") or "").strip()
    if not challenge_id:
        raise TokenRhythmAuthError("验证码已发送，但服务端未返回 challengeId，请稍后重试")
    with _LOCK:
        _STATE["challenge_id"] = challenge_id
        _STATE["challenge_phone"] = phone
    return {
        "challenge_id": challenge_id,
        "interval_seconds": _as_int(data.get("intervalSeconds"), 60),
        "ttl_seconds": _as_int(data.get("ttlSeconds"), 300),
        "masked_target": str(data.get("maskedTarget") or ""),
    }


def _terms_version() -> str:
    now = time.monotonic()
    with _LOCK:
        cached = str(_STATE.get("terms_version") or "")
        fetched_at = float(_STATE.get("terms_fetched_at") or 0.0)
        if cached and now - fetched_at < _TERMS_CACHE_TTL:
            return cached

    payload = _request("GET", "/api/legal-documents/current")
    data = _payload_data(payload)
    version = str(data.get("termsVersion") or "").strip()
    if not version:
        raise TokenRhythmAuthError("获取当前用户协议版本失败，请稍后重试")
    with _LOCK:
        _STATE["terms_version"] = version
        _STATE["terms_fetched_at"] = time.monotonic()
    return version


def sms_login(phone: str, code: str, invite_code: str | None = None) -> dict:
    phone = str(phone or "").strip()
    code = str(code or "").strip()
    if not code:
        raise TokenRhythmAuthError("请输入短信验证码")
    with _LOCK:
        challenge_id = str(_STATE.get("challenge_id") or "")
        challenge_phone = str(_STATE.get("challenge_phone") or "")
    if not challenge_id:
        raise TokenRhythmAuthError("请先获取短信验证码")
    if phone and challenge_phone and phone != challenge_phone:
        raise TokenRhythmAuthError("手机号与获取验证码时不一致，请重新获取验证码")

    verify_payload = _request(
        "POST",
        "/api/auth/sms/verify",
        {"challengeId": challenge_id, "code": code},
    )
    verification_token = str(
        _payload_data(verify_payload).get("verificationToken") or ""
    ).strip()
    if not verification_token:
        raise TokenRhythmAuthError("验证码校验成功，但未返回 verificationToken，请稍后重试")

    terms_version = _terms_version()
    body: dict[str, Any] = {
        "channel": "sms",
        "verificationToken": verification_token,
        "termsAccepted": True,
        "termsVersion": terms_version,
    }
    invite = str(invite_code or "").strip()
    if invite:
        body["inviteCode"] = invite
    login_payload = _request(
        "POST",
        "/api/auth/login-or-register",
        body,
    )
    user = _user_from(login_payload)
    if not user:
        raise TokenRhythmAuthError("登录成功，但服务端未返回用户信息，请稍后重试")

    with _LOCK:
        _STATE["logged_in"] = True
        _STATE["user"] = user
        _STATE["challenge_id"] = None
        _STATE["challenge_phone"] = None
    _save_session(_get_client())
    _ensure_keepalive()
    _invalidate_health_cache()
    return {"user": user, "ok": True}


def account_status() -> dict:
    with _LOCK:
        logged_in = bool(_STATE.get("logged_in"))
        cached_user = _STATE.get("user")
    _get_client()
    with _LOCK:
        restored = bool(_STATE.get("restored"))

    if not logged_in:
        if not restored:
            return {"logged_in": False}
        try:
            payload = _request("GET", _ME_PATH)
        except TokenRhythmAuthError as error:
            if _is_transient_failure(error):
                return {"logged_in": False, "reason": str(error), "transient": True}
            _expire_session()
            return {"logged_in": False, "reason": str(error)}
        user = _user_from(payload)
        if not user:
            _expire_session()
            return {"logged_in": False}
        with _LOCK:
            _STATE["logged_in"] = True
            _STATE["user"] = user
        return {"logged_in": True, "user": user}

    try:
        payload = _request("GET", "/api/auth/me")
    except TokenRhythmAuthError as error:
        if _is_transient_failure(error):
            result: dict[str, Any] = {
                "logged_in": True,
                "reason": str(error),
                "transient": True,
            }
            if isinstance(cached_user, dict):
                result["user"] = cached_user
            return result
        _expire_session()
        return {"logged_in": False, "reason": str(error)}
    user = _user_from(payload)
    if not user:
        _expire_session()
        return {"logged_in": False}
    with _LOCK:
        _STATE["user"] = user
    return {"logged_in": True, "user": user}


def export_session_cookies() -> list[dict[str, Any]]:
    try:
        client = _get_client()
        jar = getattr(getattr(client, "cookies", None), "jar", None) or ()
        exported: list[dict[str, Any]] = []
        for cookie in jar:
            try:
                name = str(getattr(cookie, "name", "") or "")
                value = str(getattr(cookie, "value", "") or "")
                if not name or not value:
                    continue
                domain = str(getattr(cookie, "domain", "") or "").strip()
                host = domain.lower().lstrip(".")
                if host != "tokenrhythm.studio" and not host.endswith(
                    ".tokenrhythm.studio"
                ):
                    continue
                if cookie.is_expired():
                    continue
                try:
                    expires = int(cookie.expires or 0)
                except (TypeError, ValueError):
                    expires = 0
                checker = getattr(cookie, "has_nonstandard_attr", None)
                try:
                    http_only = bool(checker("HttpOnly")) if callable(checker) else False
                except Exception:  # noqa: BLE001 - 拿不到就当非 HttpOnly
                    http_only = False
                exported.append(
                    {
                        "name": name,
                        "value": value,
                        "domain": domain,
                        "path": str(getattr(cookie, "path", "") or "/"),
                        "secure": bool(getattr(cookie, "secure", False)),
                        "http_only": http_only,
                        "expires": expires,
                    }
                )
            except Exception:  # noqa: BLE001 - 单枚 cookie 异常不影响其余导出
                continue
        return exported
    except Exception as error:  # noqa: BLE001 - 内嵌浏览器不能因导 cookie 崩溃
        # 只记异常类型：cookie 的 value 绝不进日志
        logger.warning("基元律动会话 cookie 导出失败（%s）", type(error).__name__)
        return []


# ---------------------------------------------------------------------------
# 会话守门：cookie 失效 → 绑定在会话上的专属 Key 不可用
# ---------------------------------------------------------------------------


def _invalidate_health_cache() -> None:
    with _LOCK:
        _HEALTH_CACHE["result"] = None
        _HEALTH_CACHE["at"] = 0.0


def _cached_health(now: float) -> dict | None:
    with _LOCK:
        result = _HEALTH_CACHE.get("result")
        at = float(_HEALTH_CACHE.get("at") or 0.0)
    if isinstance(result, dict) and now - at < _SESSION_HEALTH_TTL:
        return dict(result)
    return None


def _remember_health(result: dict, now: float) -> dict:
    snapshot = {
        "ok": bool(result.get("ok")),
        "logged_in": bool(result.get("logged_in")),
        "reason": str(result.get("reason") or ""),
    }
    with _LOCK:
        _HEALTH_CACHE["result"] = dict(snapshot)
        _HEALTH_CACHE["at"] = now
    return snapshot


def _is_network_failure(error: BaseException) -> bool:
    """区分「网络层异常」与「服务端否决了会话」。

    网络层错误由 _request 在拿到响应之前抛出，因此没有 HTTP 状态码；status 有值
    就说明服务端确实回过话（401 等），属于鉴权失败。日志与提示只给结论，
    绝不打印 cookie / Key。
    """
    if getattr(error, "status", None) is not None:
        return False
    if isinstance(getattr(error, "__cause__", None), httpx.HTTPError):
        return True
    return str(error).startswith(("网络请求失败", "请求基元律动服务失败"))


def _is_transient_failure(error: BaseException) -> bool:
    """区分「网络或服务端临时故障」与「服务端明确否决了会话」。"""
    if _is_network_failure(error):
        return True
    status = getattr(error, "status", None)
    return isinstance(status, int) and (
        status >= 500 or status in _TRANSIENT_HTTP_STATUSES
    )


def _expire_session() -> None:
    global _COOKIE_DIGEST
    with _LOCK:
        _STATE["logged_in"] = False
        _STATE["restored"] = False
        _STATE["user"] = None
        client = _CLIENT
    _COOKIE_DIGEST = ""
    if client is not None:
        try:
            cookies = getattr(client, "cookies", None)
            clear_fn = getattr(cookies, "clear", None)
            if callable(clear_fn):
                clear_fn()
        except Exception:
            pass
    _clear_session()
    _invalidate_health_cache()


def session_health(force: bool = False) -> dict:
    now = time.monotonic()
    if not force:
        cached = _cached_health(now)
        if cached is not None:
            return cached

    with _LOCK:
        logged_in = bool(_STATE.get("logged_in"))
    _get_client()
    with _LOCK:
        restored = bool(_STATE.get("restored"))

    if not logged_in and not restored:
        return _remember_health(
            {"ok": False, "logged_in": False, "reason": _HEALTH_REASON_NO_LOGIN}, now
        )

    try:
        payload = _request("GET", _ME_PATH)
    except TokenRhythmAuthError as error:
        if _is_transient_failure(error):
            logger.warning("基元律动会话校验失败（网络或服务临时异常）：%s", type(error).__name__)
            return {
                "ok": False,
                "logged_in": logged_in,
                "reason": _HEALTH_REASON_NETWORK,
            }
        logger.info("基元律动登录已失效，已清理本地会话")
        _expire_session()
        return _remember_health(
            {"ok": False, "logged_in": False, "reason": _HEALTH_REASON_EXPIRED}, now
        )
    except Exception as error:  # noqa: BLE001 - 任何异常都不能把对话入口打崩
        logger.warning("基元律动会话校验异常：%s", type(error).__name__)
        return {
            "ok": False,
            "logged_in": logged_in,
            "reason": _HEALTH_REASON_NETWORK,
        }

    user = _user_from(payload)
    if not user:
        logger.info("基元律动会话校验未返回用户信息，按登录失效处理")
        _expire_session()
        return _remember_health(
            {"ok": False, "logged_in": False, "reason": _HEALTH_REASON_EXPIRED}, now
        )

    with _LOCK:
        _STATE["logged_in"] = True
        _STATE["user"] = user
    return _remember_health({"ok": True, "logged_in": True, "reason": ""}, now)


def binding_active() -> bool:
    binding = _load_binding() or {}
    return bool(
        str(binding.get("key_id") or "").strip()
        and str(binding.get("provider_id") or "").strip()
    )


_WALLET_PATH = "/api/wallet/summary"
_USAGE_TODAY_PATH = "/api/usage/panel?range=today"
_MULTIMODAL_TODAY_PATH = (
    "/api/usage/multimodal/overview"
    "?type=all&metric=cost&groupBy=model&range=today&fundingScope=WALLET"
)
_ME_PATH = "/api/auth/me"
_TEMPORARY_CREDITS_PATH = (
    "/api/wallet/expiring-credits?page=1&pageSize=100"
    "&includeInactive=false&includeModelCredits=true"
)
_TEMPORARY_CREDITS_HORIZON = timedelta(days=365 * 10)
_TEMPORARY_CREDITS_TIMEOUT = 45.0
_RETRYABLE_CREDITS_CODES = frozenset({"INTERNAL_ERROR", "TIMEOUT", "SERVICE_UNAVAILABLE"})
_INACTIVE_CREDIT_STATUSES = frozenset(
    {"EXPIRED", "USED_UP", "VOIDED", "CANCELLED", "INACTIVE", "DEPLETED"}
)


def _is_retryable_credits_error(error: TokenRhythmAuthError) -> bool:
    if error.status is None and error.code is None:
        return True
    if error.status is not None and error.status >= 500:
        return True
    return str(error.code or "").strip().upper() in _RETRYABLE_CREDITS_CODES


def _amount_text(value: Any) -> str:
    """金额字段一律按字符串原样保留，绝不做 float 换算（避免浮点精度丢失）。

    服务端契约是字符串（如 "298.09757398"）；只有字段缺失 / 类型异常时用 "0"。
    """
    if isinstance(value, str):
        return value
    if value is None or isinstance(value, bool):
        return "0"
    if isinstance(value, (int, float)):
        return str(value)
    return "0"


def _wallet_default() -> dict:
    """余额接口失败时的降级值：金额 "0"、币种 CNY。"""
    return {
        "available_balance_cny": "0",
        "frozen_balance_cny": "",
        "currency": "CNY",
    }


def _usage_default() -> dict:
    """今日用量接口失败时的降级值：计数 0、金额 "0"。"""
    return {
        "calls": 0,
        "total_tokens": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "cost_cny": "0",
    }


def _temporary_credits_default() -> dict:
    """临时额度接口失败时的降级值：金额 "0"、条数 0、最早到期时间与金额为空。"""
    return {"total_cny": "0", "count": 0, "nearest_expires_at": "", "nearest_amount_cny": "0"}


def _model_credits_default() -> list[dict]:
    """模型专属赠金接口失败或无数据时的降级值：空列表。"""
    return []


def _credit_items(payload: dict) -> list[dict]:
    data = payload.get("data")
    if isinstance(data, list):
        candidates: list = data
    elif isinstance(data, dict):
        candidates = []
        for key in ("items", "records", "list"):
            value = data.get(key)
            if isinstance(value, list):
                candidates = value
                break
    else:
        candidates = []
    return [item for item in candidates if isinstance(item, dict)]


def _decimal_amount(value: Any) -> Decimal | None:
    """把金额字段转成 Decimal，无法解析返回 None。

    金额契约是字符串（如 remainingCny = "12.30000000"），一律走 Decimal，
    绝不经过 float：float 运算会丢掉 *.**00000001 这类低位精度。
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        return value
    if isinstance(value, (int, float, str)):
        text = str(value).strip()
        if not text:
            return None
        try:
            return Decimal(text)
        except (InvalidOperation, ValueError):
            return None
    return None


_ISO_FRACTION_RE = re.compile(r"(\.\d{6})\d+")


def _parse_expires_at(value: Any) -> datetime | None:
    """把 expiresAt 解析成 UTC 时间；空值 / 解析失败返回 None。

    官方控制台把 expiresAt 直接喂给 `new Date(...)`，说明它既可能是 ISO 字符串，
    也可能是秒/毫秒时间戳；两种都要认，否则整批额度会被误判成"已过期"而清零。
    """
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        seconds = float(value)
        if seconds <= 0:
            return None
        # 毫秒时间戳（13 位）按毫秒处理：1e12 秒对应公元 33658 年，实际不可能出现
        if seconds > 1e12:
            seconds /= 1000.0
        try:
            return datetime.fromtimestamp(seconds, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    text = str(value or "").strip()
    if not text:
        return None
    if text.endswith(("z", "Z")):
        text = text[:-1] + "+00:00"
    text = _ISO_FRACTION_RE.sub(r"\1", text)
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        # 无时区信息时按 UTC 解释，避免与 now(timezone.utc) 比较抛 TypeError。
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _first_field(item: dict, keys: tuple[str, ...]) -> Any:
    """按顺序取第一个存在且非空值的字段：接口字段命名在版本间有出入，做多重兜底。"""
    for key in keys:
        if key in item:
            value = item[key]
            if value is not None and value != "":
                return value
    return None


def _is_model_gift_item(item: dict) -> bool:
    kind = str(item.get("kind") or "").strip().upper()
    source = str(item.get("source") or "").strip().upper()
    return kind == "MODEL_GIFT" or source == "MODEL_GIFT"


def _parse_model_credit(item: dict, now: datetime) -> tuple[datetime, dict] | None:
    """解析单条有效模型专属赠金；已用完、已过期或非活跃状态返回 None。"""
    status = str(item.get("status") or "").strip().upper()
    if status in _INACTIVE_CREDIT_STATUSES:
        return None
    remaining = _decimal_amount(
        _first_field(item, ("remainingCny", "remainingAmountCny", "remaining", "amountCny"))
    )
    if remaining is None or not remaining.is_finite() or remaining <= 0:
        return None

    raw_expires = _first_field(item, ("expiresAt", "expireAt", "expires_at", "validUntil"))
    expires_raw = str(raw_expires if raw_expires is not None else "").strip()
    expires_at: datetime | None = None
    if expires_raw:
        expires_at = _parse_expires_at(raw_expires)
        if expires_at is None or expires_at <= now:
            return None

    granted = _decimal_amount(
        _first_field(item, ("grantedCny", "grantedAmountCny", "totalCny"))
    )
    granted_cny = (
        format(granted, "f")
        if granted is not None and granted.is_finite() and granted > 0
        else ""
    )
    model_id = str(_first_field(item, ("modelId", "model_id")) or "").strip()
    model_name = str(
        _first_field(item, ("modelName", "model_name", "modelId", "model_id")) or ""
    ).strip()
    if not model_name:
        model_name = str(_first_field(item, ("sourceLabel",)) or "").strip() or "模型专属赠金"
    credit_id = str(_first_field(item, ("id", "creditId", "giftId")) or "").strip()

    sort_dt = (
        expires_at
        if expires_at is not None
        else datetime.max.replace(tzinfo=timezone.utc)
    )
    return (
        sort_dt,
        {
            "id": credit_id,
            "model_id": model_id,
            "model_name": model_name,
            "remaining_cny": format(remaining, "f"),
            "granted_cny": granted_cny,
            "expires_at": expires_raw,
        },
    )


def _fetch_credits() -> tuple[dict, list[dict]]:
    try:
        payload = _request("GET", _TEMPORARY_CREDITS_PATH)
    except TokenRhythmAuthError as error:
        # 只重试"临时性"失败：该接口冷启动要现算全量汇总，实测首次请求会在
        # 13~30 秒后超时或直接回 INTERNAL_ERROR，紧接着的第二次只需 0.3~5 秒
        # 就能命中结果（服务端已算完并缓存）。HTTP 4xx / 鉴权类错误重试没有意义，
        # 直接抛给上层走降级。
        if not _is_retryable_credits_error(error):
            raise
        logger.warning("临时额度请求失败，重试一次：%s", error)
        payload = _request(
            "GET", _TEMPORARY_CREDITS_PATH, timeout=_TEMPORARY_CREDITS_TIMEOUT
        )
    items = _credit_items(payload)
    now = datetime.now(timezone.utc)
    horizon = now + _TEMPORARY_CREDITS_HORIZON
    total = Decimal("0")
    count = 0
    valid: list[tuple[datetime, Decimal, str]] = []
    model_entries: list[tuple[datetime, dict]] = []
    for item in items:
        if _is_model_gift_item(item):
            parsed_model = _parse_model_credit(item, now)
            if parsed_model is not None:
                model_entries.append(parsed_model)
            continue
        status = str(item.get("status") or "").strip().upper()
        if status in _INACTIVE_CREDIT_STATUSES:
            continue
        remaining = _decimal_amount(
            _first_field(item, ("remainingCny", "remainingAmountCny", "remaining", "amountCny"))
        )
        if remaining is None or not remaining.is_finite() or remaining <= 0:
            continue
        raw_expires = _first_field(item, ("expiresAt", "expireAt", "expires_at", "validUntil"))
        expires_at = _parse_expires_at(raw_expires)
        if expires_at is None or expires_at <= now:
            continue
        if expires_at > horizon:
            continue
        valid.append(
            (expires_at, remaining, str(raw_expires if raw_expires is not None else "").strip())
        )

    nearest_raw = ""
    for _expires_at, remaining, _raw in valid:
        total += remaining
        count += 1
    if valid:
        nearest_raw = min(valid, key=lambda entry: entry[0])[2]
    nearest_day = min((expires_at.date() for expires_at, _r, _raw in valid), default=None)
    nearest_amount = sum(
        (
            remaining
            for expires_at, remaining, _raw in valid
            if nearest_day is not None and expires_at.date() == nearest_day
        ),
        Decimal("0"),
    )
    model_entries.sort(
        key=lambda entry: (
            entry[0],
            entry[1]["model_name"].lower(),
            entry[1]["model_id"].lower(),
            entry[1]["id"],
        )
    )
    model_credits = [entry[1] for entry in model_entries]

    data = payload.get("data")
    server_total = data.get("total") if isinstance(data, dict) else None
    if isinstance(server_total, int) and server_total > len(items):
        logger.warning(
            "临时额度列表未取全：服务端共 %d 条，本页返回 %d 条", server_total, len(items)
        )

    if not count and not model_credits and items:
        # 接口有返回但一条都没算进合计（全是伪永久 / 已过期 / 字段不匹配）：
        # 把首条的字段名记进日志（不含金额），方便按服务端真实字段补兜底，不必靠猜。
        try:
            sample_keys = sorted(str(key) for key in items[0].keys())[:24]
        except Exception:  # noqa: BLE001 - 诊断信息不能反过来影响主流程
            sample_keys = []
        logger.warning(
            "临时额度未匹配到有效项：共 %d 条，首条字段 %s", len(items), sample_keys
        )
    temporary_credits = {
        "total_cny": format(total, "f"),
        "count": count,
        "nearest_expires_at": nearest_raw,
        "nearest_amount_cny": format(nearest_amount, "f"),
    }
    return temporary_credits, model_credits


def _fetch_temporary_credits() -> dict:
    return _fetch_credits()[0]


def _fetch_wallet() -> dict:
    data = _payload_data(_request("GET", _WALLET_PATH))
    frozen = data.get("frozenBalanceCny")
    return {
        "available_balance_cny": _amount_text(data.get("availableBalanceCny")),
        "frozen_balance_cny": "" if frozen is None else _amount_text(frozen),
        "currency": str(data.get("currency") or "").strip() or "CNY",
    }


def _fetch_multimodal_cost(fallback: str) -> str:
    try:
        payload = _request("GET", _MULTIMODAL_TODAY_PATH)
    except TokenRhythmAuthError:
        return fallback
    summary = _payload_data(payload).get("summary")
    if not isinstance(summary, dict) or summary.get("costCny") is None:
        return fallback
    return _amount_text(summary.get("costCny"))


def _fetch_usage_today() -> dict:
    data = _payload_data(_request("GET", _USAGE_TODAY_PATH))
    summary = data.get("summary")
    if not isinstance(summary, dict):
        raise TokenRhythmAuthError("服务端未返回今日用量汇总数据，请稍后重试")
    return {
        "calls": _as_int(summary.get("calls"), 0),
        "total_tokens": _as_int(summary.get("totalTokens"), 0),
        "input_tokens": _as_int(summary.get("inputTokens"), 0),
        "output_tokens": _as_int(summary.get("outputTokens"), 0),
        # 金额取全口径：语言 + 视频 + 图片，避免「今日已用」漏掉视频任务费用
        "cost_cny": _fetch_multimodal_cost(_amount_text(summary.get("costCny"))),
    }


def _fetch_user_profile() -> dict:
    user = _user_from(_request("GET", _ME_PATH))
    if not user:
        raise TokenRhythmAuthError("服务端未返回用户信息，请稍后重试")
    return user


def account_overview() -> dict:
    with _LOCK:
        logged_in = bool(_STATE.get("logged_in"))
        has_client = _CLIENT is not None
    if not logged_in or not has_client:
        return {"ok": False, "reason": "未登录"}

    errors: dict[str, str] = {}

    try:
        wallet = _fetch_wallet()
    except TokenRhythmAuthError as error:
        errors["wallet"] = str(error)
        wallet = _wallet_default()

    try:
        usage_today = _fetch_usage_today()
    except TokenRhythmAuthError as error:
        errors["usage"] = str(error)
        usage_today = _usage_default()

    try:
        user = _fetch_user_profile()
    except TokenRhythmAuthError as error:
        errors["user"] = str(error)
        user = {}

    try:
        temporary_credits, model_credits = _fetch_credits()
    except TokenRhythmAuthError as error:
        errors["temporary_credits"] = str(error)
        temporary_credits = _temporary_credits_default()
        model_credits = _model_credits_default()

    if all(key in errors for key in ("wallet", "usage", "user")):
        raise TokenRhythmAuthError(
            "获取账号概览失败："
            + "；".join(errors[key] for key in ("wallet", "usage", "user"))
        )

    if errors:
        # 只打分区名与原因，不打任何数值 / 用户标识。
        logger.warning(
            "基元律动账号概览部分失败：%s（%s）",
            "、".join(errors),
            "；".join(errors.values()),
        )

    result: dict[str, Any] = {
        "ok": True,
        "user": user,
        "wallet": wallet,
        "usage_today": usage_today,
        "temporary_credits": temporary_credits,
        "model_credits": model_credits,
    }
    if errors:
        result["partial"] = True
        result["errors"] = errors
    return result


_USAGE_RANGES = frozenset(
    {"1h", "3h", "today", "3d", "7d", "14d", "30d", "all", "custom"}
)
_CALL_LOG_PAGE_PATH = "/api/call-logs/page"
_WALLET_TXN_PATH = "/api/wallet/transactions"


def _require_logged_in_client() -> httpx.Client | None:
    """返回已登录进程内 client，否则 None（调用方据此返回未登录）。"""
    with _LOCK:
        logged_in = bool(_STATE.get("logged_in"))
    client = _get_client()
    with _LOCK:
        has_client = _CLIENT is not None
    if not logged_in or not has_client:
        return None
    return client


def user_profile() -> dict:
    """个人信息：GET /api/auth/me → data（用户对象，字段随服务端，原样返回）。"""
    if _require_logged_in_client() is None:
        return {"ok": False, "reason": "未登录"}
    try:
        user = _fetch_user_profile()
    except TokenRhythmAuthError as error:
        return {"ok": False, "msg": str(error)}
    return {"ok": True, "data": user}


def usage_detail(
    range: str = "7d", page: int = 1, page_size: int = 20
) -> dict:
    if _require_logged_in_client() is None:
        return {"ok": False, "reason": "未登录"}
    r = str(range or "7d").strip()
    if r not in _USAGE_RANGES:
        r = "7d"
    try:
        params = f"range={r}&page={int(page)}&pageSize={int(page_size)}"
        data = _payload_data(_request("GET", f"{_USAGE_TODAY_PATH.split('?')[0]}?{params}"))
    except TokenRhythmAuthError as error:
        return {"ok": False, "msg": str(error)}
    return {"ok": True, "data": data if isinstance(data, dict) else {}}


def wallet_transactions() -> dict:
    if _require_logged_in_client() is None:
        return {"ok": False, "reason": "未登录"}
    try:
        data = _payload_data(_request("GET", _WALLET_TXN_PATH))
    except TokenRhythmAuthError as error:
        return {"ok": False, "msg": str(error)}
    return {"ok": True, "data": data if isinstance(data, dict) else {}}


def call_logs(page: int = 1, page_size: int = 20, status: str = "") -> dict:
    if _require_logged_in_client() is None:
        return {"ok": False, "reason": "未登录"}
    try:
        params = f"page={int(page)}&pageSize={int(page_size)}"
        status = str(status or "").strip()
        if status:
            params += f"&status={status}"
        data = _payload_data(_request("GET", f"{_CALL_LOG_PAGE_PATH}?{params}"))
    except TokenRhythmAuthError as error:
        return {"ok": False, "msg": str(error)}
    return {"ok": True, "data": data if isinstance(data, dict) else {}}


def _load_providers() -> list[dict]:
    try:
        import config

        data = config._load()
    except Exception as error:
        raise TokenRhythmAuthError(f"读取本地模型配置失败：{error}") from error
    providers = data.get("providers", []) if isinstance(data, dict) else []
    if not isinstance(providers, list):
        return []
    return [provider for provider in providers if isinstance(provider, dict)]


def _is_tokenrhythm_provider(provider: dict) -> bool:
    return "tokenrhythm.studio" in str(provider.get("base_url") or "").lower()


def _existing_key(provider: dict) -> str:
    raw_key = str(provider.get("api_key") or "")
    if not raw_key:
        return ""
    try:
        from core.credentials import unprotect_secret

        return unprotect_secret(raw_key).strip()
    except Exception:
        return ""


def _models_url(base_url: str) -> str:
    base = str(base_url or API_BASE_URL).strip().rstrip("/")
    if base.endswith("/v1"):
        return base + "/models"
    return base + "/v1/models"


def _probe_api_key_status(
    base_url: str, api_key: str, timeout: float = _REQUEST_TIMEOUT
) -> str:
    """用 GET {base_url}/models 探测 Key：返回 ok / invalid（401/403）/ error（其它）。"""
    url = _models_url(base_url)
    headers = {
        "accept": "application/json",
        "authorization": f"Bearer {api_key}",
    }
    try:
        from core.llm_policy import tokenrhythm_agent_headers

        headers.update(tokenrhythm_agent_headers(url))
    except Exception:
        pass
    try:
        response = _get_client().request(
            "GET", url, headers=headers, timeout=timeout
        )
    except Exception:
        return "error"
    status = int(getattr(response, "status_code", 0) or 0)
    if status == 200:
        return "ok"
    if status in (401, 403):
        return "invalid"
    return "error"


def _verify_api_key(base_url: str, api_key: str) -> bool:
    """用 GET {base_url}/models 验证 Key 是否可用；任何异常都视为不可用。"""
    return _probe_api_key_status(base_url, api_key) == "ok"


def api_key_status(api_key: str) -> str:
    """校验基元律动 API Key 可用性：返回 "ok" / "invalid" / "error"。

    探测用免费的 GET /v1/models，不消耗调用额度；401/403 判为失效，
    网络异常等其它失败归为 error，避免把网络抖动误报成 Key 无效。
    """
    key = str(api_key or "").strip()
    if not key:
        return "invalid"
    return _probe_api_key_status(API_BASE_URL, key, timeout=_KEY_PROBE_TIMEOUT)


def current_api_key() -> str:
    """读取本地模型配置里基元律动厂商绑定的 API Key（明文）；没有则返回空串。"""
    try:
        providers = _load_providers()
    except Exception:
        return ""
    for provider in providers:
        if not _is_tokenrhythm_provider(provider):
            continue
        key = _existing_key(provider)
        if key:
            return key
    return ""


def _extract_plain_key(data: Any) -> str:
    if isinstance(data, str):
        return data.strip()
    if not isinstance(data, dict):
        return ""
    for field in _PLAIN_KEY_FIELDS:
        value = data.get(field)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


_KEY_ID_FIELDS = ("id", "keyId", "apiKeyId")
_KEY_LIMIT_STATUSES = frozenset({400, 403, 409, 422, 429})
_KEY_LIMIT_KEYWORDS = (
    "limit",
    "quota",
    "max",
    "exceed",
    "too_many",
    "too many",
    "上限",
    "最多",
    "超出",
    "已满",
    "数量",
)
_MAX_KEY_RECLAIM_ATTEMPTS = 5


def _create_api_key() -> tuple[str, str]:
    _require_login()
    payload = _request("POST", "/api/api-keys", {"name": API_KEY_NAME})
    data = payload.get("data")
    key = _extract_plain_key(data)
    if not key:
        raise TokenRhythmAuthError(
            "API Key 创建成功，但服务端未返回明文 Key（已尝试 key / apiKey / "
            "secret / plaintext / token 字段），请到基元律动控制台手动复制 Key 后"
            "填入模型厂商配置"
        )
    key_id = ""
    if isinstance(data, dict):
        key_id = str(_first_field(data, _KEY_ID_FIELDS) or "").strip()
    return key, key_id


def _is_key_limit_error(error: TokenRhythmAuthError) -> bool:
    if error.status is not None and error.status not in _KEY_LIMIT_STATUSES:
        return False
    if error.status is None and not _is_error_code(str(error.code or "")):
        return False
    haystack = " ".join(
        part for part in (str(error.code or ""), str(error.server_message or ""), str(error)) if part
    ).lower()
    return any(kw in haystack for kw in _KEY_LIMIT_KEYWORDS)


def _key_sort_key(item: dict, index: int) -> tuple[int, float, str, int]:
    raw = item.get("created_at")
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return (0, float(raw), "", index)
    text = str(raw or "").strip()
    if text:
        parsed = _parse_expires_at(text)
        if parsed is not None:
            return (0, parsed.timestamp(), text, index)
        return (1, 0.0, text, index)
    return (2, 0.0, "", index)


def _delete_api_key(key_id: str) -> bool:
    """删掉账号下指定 id 的 API Key（换账号 / 退出登录时清理专属 Key）。

    接口：``POST /api/api-keys/{id}/delete``（成功返回 status=deleted，data 可能为空）。
    失败只记 warning 并返回 False，绝不抛异常：清理失败不能把用户卡在登录态；
    日志只出现 key_id，绝不出现 Key 明文。
    """
    target = str(key_id or "").strip()
    if not target:
        return False
    try:
        # 删除接口没有请求体，但 content-type 是 application/json 时 httpx 会拒绝
        # 空 body（"Body cannot be empty"），所以显式传一个空对象。
        _request(
            "POST",
            f"/api/api-keys/{target}/delete",
            {},
            allow_empty_data=True,
        )
    except TokenRhythmAuthError as error:
        logger.warning(
            "基元律动 API Key 删除失败（key=%s）：%s",
            target,
            error.server_message or error,
        )
        return False
    except Exception as error:  # noqa: BLE001 - 清理失败不能反向打断主流程
        logger.warning("基元律动 API Key 删除异常（key=%s）：%s", target, error)
        return False
    logger.info("基元律动 API Key 已删除（key=%s）", target)
    return True


def _fetch_account_keys() -> list[dict[str, Any]] | None:
    try:
        payload = _request("GET", "/api/api-keys")
    except TokenRhythmAuthError as error:
        logger.warning(
            "基元律动 API Key 列表读取失败：%s", error.server_message or error
        )
        return None
    data = payload.get("data")
    items: Any = data
    if isinstance(data, dict):
        items = []
        for key in ("items", "list", "records"):
            value = data.get(key)
            if isinstance(value, list):
                items = value
                break
    if not isinstance(items, list):
        return []
    keys: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        key_id = str(_first_field(item, _KEY_ID_FIELDS) or "").strip()
        if not key_id:
            continue
        keys.append(
            {
                "id": key_id,
                "name": str(item.get("name") or "").strip(),
                "created_at": item.get("createdAt") or item.get("created_at") or "",
            }
        )
    return keys


def _account_keys() -> list[dict[str, Any]]:
    return _fetch_account_keys() or []


def _account_key_ids() -> set[str]:
    return {item["id"] for item in _account_keys() if item.get("id")}


def _create_api_key_with_reclaim() -> tuple[str, str]:
    """创建专属 Key；若触发账号数量上限，仅回收最旧的同名「星瑶Code」Key 后重试。"""
    try:
        return _create_api_key()
    except TokenRhythmAuthError as first_error:
        if not _is_key_limit_error(first_error):
            raise
        keys = _account_keys()
        candidates = [
            (idx, item)
            for idx, item in enumerate(keys)
            if str(item.get("name") or "").strip() == API_KEY_NAME
            and str(item.get("id") or "").strip()
        ]
        if not candidates:
            raise
        candidates.sort(key=lambda pair: _key_sort_key(pair[1], pair[0]))
        last_error: TokenRhythmAuthError = first_error
        for _idx, item in candidates[:_MAX_KEY_RECLAIM_ATTEMPTS]:
            kid = str(item["id"]).strip()
            if not _delete_api_key(kid):
                continue
            try:
                return _create_api_key()
            except TokenRhythmAuthError as retry_error:
                last_error = retry_error
                if not _is_key_limit_error(retry_error):
                    raise
        raise last_error


def _empty_binding_store() -> dict[str, Any]:
    return {"active": None, "accounts": {}, "pending_deletes": {}}


def _normalize_active_binding(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    account_id = str(raw.get("account_id") or "").strip()
    if not account_id:
        return None
    return {
        "v": _as_int(raw.get("v"), 1),
        "account_id": account_id,
        "account_name": str(raw.get("account_name") or "").strip(),
        "provider_id": str(raw.get("provider_id") or "").strip(),
        "key_id": str(raw.get("key_id") or "").strip(),
        "bound_at": _as_int(raw.get("bound_at"), 0),
    }


def _normalize_vault_accounts(raw: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(raw, dict):
        return {}
    accounts: dict[str, dict[str, Any]] = {}
    for aid, entry in raw.items():
        if not isinstance(entry, dict):
            continue
        account_id = str(entry.get("account_id") or aid or "").strip()
        key_id = str(entry.get("key_id") or "").strip()
        api_key = str(entry.get("api_key") or "").strip()
        if not account_id or not key_id or not api_key:
            continue
        accounts[account_id] = {
            "account_id": account_id,
            "account_name": str(entry.get("account_name") or "").strip(),
            "key_id": key_id,
            "api_key": api_key,
            "bound_at": _as_int(entry.get("bound_at"), 0),
        }
    return accounts


def _normalize_pending_deletes(raw: Any) -> dict[str, list[str]]:
    if not isinstance(raw, dict):
        return {}
    pending: dict[str, list[str]] = {}
    for aid, ids in raw.items():
        account_id = str(aid or "").strip()
        if not account_id or not isinstance(ids, list):
            continue
        cleaned: list[str] = []
        seen: set[str] = set()
        for item in ids:
            kid = str(item or "").strip()
            if kid and kid not in seen:
                seen.add(kid)
                cleaned.append(kid)
        if cleaned:
            pending[account_id] = cleaned
    return pending


def _load_binding_store() -> dict[str, Any]:
    try:
        if not _BINDING_FILE.exists():
            return _empty_binding_store()
        from core.credentials import unprotect_secret

        raw = unprotect_secret(_BINDING_FILE.read_text(encoding="utf-8").strip())
        data = json.loads(raw)
    except Exception:  # noqa: BLE001 - 读不出来就当作没绑定过
        logger.warning("基元律动账号绑定信息读取失败，按未绑定处理", exc_info=True)
        return _empty_binding_store()
    if not isinstance(data, dict):
        return _empty_binding_store()
    return {
        "active": _normalize_active_binding(data),
        "accounts": _normalize_vault_accounts(data.get("accounts")),
        "pending_deletes": _normalize_pending_deletes(data.get("pending_deletes")),
    }


def _save_binding_store(store: dict[str, Any]) -> bool:
    """保存多账号绑定仓库；整体经 DPAPI 加密后原子落盘。"""
    try:
        active = _normalize_active_binding(store.get("active"))
        accounts = _normalize_vault_accounts(store.get("accounts"))
        pending_deletes = _normalize_pending_deletes(store.get("pending_deletes"))
        if active is None and not accounts and not pending_deletes:
            with _BINDING_WRITE_LOCK:
                _BINDING_FILE.unlink(missing_ok=True)
            return True
        payload: dict[str, Any] = {
            "v": _as_int(active.get("v"), 1) if active else 1,
            "account_id": active["account_id"] if active else "",
            "account_name": active["account_name"] if active else "",
            "provider_id": active["provider_id"] if active else "",
            "key_id": active["key_id"] if active else "",
            "bound_at": active["bound_at"] if active else 0,
        }
        if accounts:
            payload["accounts"] = accounts
        if pending_deletes:
            payload["pending_deletes"] = pending_deletes
        from core.credentials import protect_secret

        encrypted = protect_secret(json.dumps(payload, ensure_ascii=False))
        _atomic_write_text(_BINDING_FILE, encrypted, _BINDING_WRITE_LOCK)
        return True
    except Exception:  # noqa: BLE001 - 落盘失败不能影响绑定主流程
        logger.warning("基元律动账号绑定信息保存失败（不影响本次绑定）", exc_info=True)
        return False


def _save_binding(data: dict) -> bool:
    """把「账号 ⇄ 厂商/Key」绑定关系加密写入本地；保留多账号仓库与待删队列。"""
    store = _load_binding_store()
    account_id = str(data.get("account_id") or "").strip()
    if account_id:
        bound_at = _as_int(data.get("bound_at"), int(time.time()))
        key_id = str(data.get("key_id") or "").strip()
        active = {
            "v": 1,
            "account_id": account_id,
            "account_name": str(data.get("account_name") or "").strip(),
            "provider_id": str(data.get("provider_id") or "").strip(),
            "key_id": key_id,
            "bound_at": bound_at,
        }
        store["active"] = active
        api_key = str(data.get("api_key") or "").strip()
        if key_id and api_key:
            store["accounts"][account_id] = {
                "account_id": account_id,
                "account_name": active["account_name"],
                "key_id": key_id,
                "api_key": api_key,
                "bound_at": bound_at,
            }
    else:
        store["active"] = None
    return _save_binding_store(store)


def _load_binding() -> dict | None:
    return _load_binding_store()["active"]


def _clear_binding() -> None:
    try:
        store = _load_binding_store()
        if not store["accounts"] and not store["pending_deletes"]:
            with _BINDING_WRITE_LOCK:
                _BINDING_FILE.unlink(missing_ok=True)
            return
        store["active"] = None
        _save_binding_store(store)
    except OSError:
        logger.warning("基元律动账号绑定信息清理失败", exc_info=True)


def _remember_binding(
    account: dict,
    provider_id: str,
    key_id: str = "",
    bound_at: int = 0,
    *,
    api_key: str = "",
) -> None:
    _save_binding(
        {
            "account_id": account.get("id"),
            "account_name": account.get("name"),
            "provider_id": provider_id,
            "key_id": key_id,
            "bound_at": bound_at or int(time.time()),
            "api_key": api_key,
        }
    )
    _mark_provider_managed(provider_id)


def _current_account() -> dict:
    """取当前登录账号：GET /api/auth/me → data，返回 {"id", "name"}。

    未登录直接抛中文异常；会话已被服务端判定失效时同样提示重新登录。
    name 取不到时依次用 nickname / phoneMasked / emailMasked 兜底，仍为空返回空串
    （调用方回退成默认厂商名）。账号 id / 昵称绝不写日志。
    """
    with _LOCK:
        logged_in = bool(_STATE.get("logged_in"))
    if not logged_in:
        raise TokenRhythmAuthError("请先登录基元律动账号")
    try:
        payload = _request("GET", _ME_PATH)
    except TokenRhythmAuthError as error:
        raise TokenRhythmAuthError(
            "请先登录基元律动账号（登录态已失效，请重新登录后再试）",
            code=error.code,
            server_message=error.server_message,
            status=error.status,
        ) from error
    data = _user_from(payload)
    account_id = str(_first_field(data, ("id", "userId", "uid")) or "").strip()
    if not account_id:
        raise TokenRhythmAuthError("未获取到当前基元律动账号标识，请重新登录后再试")
    account_name = str(
        _first_field(data, ("name", "nickname", "phoneMasked", "emailMasked")) or ""
    ).strip()
    return {"id": account_id, "name": account_name}


def _short_account_label(account_name: str, limit: int = 6) -> str:
    text = str(account_name or "").strip()
    keep = max(1, int(limit))
    chars = list(text)
    if len(chars) <= keep:
        return text
    return "".join(chars[:keep]) + "…"


def _bound_provider_name(account_name: str) -> str:
    nickname = _short_account_label(account_name) or "账号"
    return f"{DEFAULT_PROVIDER_NAME}（{nickname}）"


def _rename_provider(provider: dict, provider_name: str) -> None:
    """把已有厂商改成带账号昵称的名字（模型配置里能一眼看出属于哪个账号）。

    名称已一致或密钥解密失败时直接返回：改名只是展示优化，绝不能影响绑定结果。
    """
    current = str(provider.get("name") or "").strip()
    target_name = str(provider_name or "").strip()
    if not target_name or current == target_name:
        return
    try:
        from core import model_manager
        from core.credentials import unprotect_secret

        plain_key = unprotect_secret(str(provider.get("api_key") or "")).strip()
        if not plain_key:
            return
        model_manager.update_provider(
            str(provider.get("id") or ""),
            name=target_name,
            base_url=str(provider.get("base_url") or API_BASE_URL).strip() or API_BASE_URL,
            api_key=plain_key,
            protocol=str(provider.get("protocol") or "openai").strip() or "openai",
        )
    except Exception:  # noqa: BLE001 - 只是改名，失败不影响绑定
        logger.warning("基元律动厂商重命名失败（不影响绑定）", exc_info=True)


def _find_provider(providers: list[dict], provider_id: str) -> dict | None:
    target = str(provider_id or "").strip()
    if not target:
        return None
    for provider in providers:
        if str(provider.get("id") or "").strip() == target:
            return provider
    return None


def _provider_key_usable(provider: dict) -> bool:
    key = _existing_key(provider)
    if not key:
        return False
    return _verify_api_key(str(provider.get("base_url") or API_BASE_URL), key)


def _delete_provider_quietly(provider_id: str) -> None:
    """删除厂商；旧账号的条目删不掉也不能阻断新账号绑定，只记 warning。"""
    target = str(provider_id or "").strip()
    if not target:
        return
    try:
        from core import model_manager

        model_manager.delete_provider(target)
    except Exception as error:  # noqa: BLE001 - 删除失败退化为"忽略旧条目"
        logger.warning("基元律动旧账号厂商删除失败（provider=%s）：%s", target, error)


def _bind_result(
    account: dict,
    *,
    created: bool,
    provider_id: Any,
    reason: str,
    provider_name: str = "",
    model_added: bool = False,
    account_switched: bool = False,
    key_created: bool | None = None,
    old_key_deleted: bool = False,
) -> dict:
    created_key = bool(created) if key_created is None else bool(key_created)
    result: dict[str, Any] = {
        "created": bool(created),
        "key_created": created_key,
        "old_key_deleted": bool(old_key_deleted),
        "provider_id": str(provider_id or "").strip(),
        "model_added": bool(model_added),
        "reason": reason,
        "account_id": str(account.get("id") or ""),
        "account_name": str(account.get("name") or ""),
        "provider_name": str(provider_name or "").strip() or DEFAULT_PROVIDER_NAME,
    }
    if account_switched:
        result["account_switched"] = True
    return result


def _reuse_bound_key(
    account: dict,
    binding: dict,
    provider_name: str,
    *,
    server_key_ids: set[str],
    checked_secrets: dict[str, bool],
) -> tuple[dict | None, str]:
    key_id = str(binding.get("key_id") or "").strip()
    if not key_id:
        return None, ""
    if key_id not in server_key_ids:
        logger.info("基元律动绑定 Key 已不在账号下（key=%s），将重新创建", key_id)
        return None, ""
    provider = _find_provider(_load_providers(), binding.get("provider_id") or "")
    if provider is None:
        logger.info("基元律动绑定厂商缺失（key=%s）", key_id)
        return None, key_id
    plain_key = _existing_key(provider)
    usable = False
    if plain_key:
        if plain_key in checked_secrets:
            usable = checked_secrets[plain_key]
        else:
            usable = _verify_api_key(
                str(provider.get("base_url") or API_BASE_URL), plain_key
            )
            checked_secrets[plain_key] = usable
    if not usable:
        logger.info("基元律动绑定 Key 已失效（key=%s），将清理后重新创建", key_id)
        return None, key_id
    provider_id = str(provider.get("id") or "").strip()
    _rename_provider(provider, provider_name)
    _remember_binding(
        account,
        provider_id,
        key_id,
        _as_int(binding.get("bound_at"), 0),
        api_key=plain_key,
    )
    return (
        _bind_result(
            account,
            created=False,
            provider_id=provider_id,
            reason="复用当前账号已绑定的 Key",
            provider_name=provider_name,
            key_created=False,
        ),
        "",
    )


def _mark_provider_managed(provider_id: str) -> None:
    target = str(provider_id or "").strip()
    if not target:
        return
    try:
        from core.model_manager import load_config

        provider = next(
            (
                item
                for item in load_config().get("providers", []) or []
                if str(item.get("id") or "").strip() == target
            ),
            None,
        )
        if provider is None:
            return
        if str(provider.get(MANAGED_PROVIDER_FLAG) or "").strip() == MANAGED_PROVIDER_VALUE:
            return

        import config as app_config

        def _mutate(data: dict) -> None:
            for item in data.get("providers", []) or []:
                if str(item.get("id") or "").strip() != target:
                    continue
                item[MANAGED_PROVIDER_FLAG] = MANAGED_PROVIDER_VALUE
                return

        app_config.update_config(_mutate)
    except Exception:  # noqa: BLE001 - 标记失败不能影响登录绑定
        logger.warning("基元律动厂商托管标记写入失败（id=%s）", target, exc_info=True)


def _is_managed_provider(provider: dict, bound_ids: set[str]) -> bool:
    if str(provider.get(MANAGED_PROVIDER_FLAG) or "").strip() == MANAGED_PROVIDER_VALUE:
        return True
    provider_id = str(provider.get("id") or "").strip()
    return bool(provider_id) and provider_id in bound_ids


def _delete_tr_providers(keep_id: str = "") -> int:
    removed = 0
    try:
        from core import model_manager
        from core.model_manager import load_config

        bound_provider_id = str((_load_binding() or {}).get("provider_id") or "").strip()
        bound_ids = {bound_provider_id} if bound_provider_id else set()
        providers = load_config().get("providers", []) or []
        for provider in providers:
            if not isinstance(provider, dict):
                continue
            if "tokenrhythm.studio" not in str(provider.get("base_url") or "").lower():
                continue
            provider_id = str(provider.get("id") or "").strip()
            if not provider_id or (keep_id and provider_id == keep_id):
                continue
            if not _is_managed_provider(provider, bound_ids):
                continue
            try:
                model_manager.delete_provider(provider_id)
                removed += 1
            except Exception:  # noqa: BLE001 - 单条删不掉不影响其它条目
                logger.warning("删除基元律动厂商失败（id=%s）", provider_id, exc_info=True)
    except Exception:  # noqa: BLE001 - 清理失败不能反过来打断退出/绑定
        logger.warning("清理基元律动厂商失败", exc_info=True)
    return removed


def ensure_bound() -> dict:
    account = _current_account()
    provider_name = _bound_provider_name(account["name"])
    account_id = account["id"]

    store = _load_binding_store()
    binding = store.get("active") or {}
    bound_account_id = str(binding.get("account_id") or "").strip()
    account_switched = bool(bound_account_id) and bound_account_id != account_id
    old_key_deleted = False

    # Step A：排空当前账号历史退出时未删成功的遗留 Key（此时已持有当前账号有效会话）
    pending_for_account = list(store["pending_deletes"].get(account_id) or [])
    if pending_for_account:
        remaining: list[str] = []
        for kid in pending_for_account:
            if not _delete_api_key(kid):
                remaining.append(kid)
        if remaining:
            store["pending_deletes"][account_id] = remaining
        else:
            store["pending_deletes"].pop(account_id, None)
        _save_binding_store(store)

    # Step B：跨账号切换时，先把旧账号可用 Key 归档进仓库，再从配置移除旧厂商；
    # 绝不用新账号 cookie 去删旧账号 Key（必失败且白丢本地归档）。
    if account_switched:
        old_key_id = str(binding.get("key_id") or "").strip()
        dropped_provider_id = str(binding.get("provider_id") or "").strip()
        existing_vault = store["accounts"].get(bound_account_id) or {}
        if old_key_id and not existing_vault.get("api_key"):
            old_provider = _find_provider(_load_providers(), dropped_provider_id)
            old_plain_key = _existing_key(old_provider) if old_provider is not None else ""
            if old_plain_key:
                store["accounts"][bound_account_id] = {
                    "account_id": bound_account_id,
                    "account_name": str(binding.get("account_name") or "").strip(),
                    "key_id": old_key_id,
                    "api_key": old_plain_key,
                    "bound_at": _as_int(binding.get("bound_at"), 0),
                }
        store["active"] = None
        _save_binding_store(store)
        _delete_tr_providers()
        _delete_provider_quietly(dropped_provider_id)
        binding = {}

    server_keys_cache: list[dict[str, Any]] | None = None

    def _get_server_key_ids() -> set[str]:
        nonlocal server_keys_cache
        if server_keys_cache is None:
            fetched = _fetch_account_keys()
            server_keys_cache = fetched if fetched is not None else []
        ids = {item["id"] for item in server_keys_cache if item.get("id")}
        # 若待删队列里某些 Key 已经不在服务端，直接清掉以免反复重试
        if store["pending_deletes"].get(account_id):
            filtered = [k for k in store["pending_deletes"][account_id] if k in ids]
            if filtered != store["pending_deletes"][account_id]:
                if filtered:
                    store["pending_deletes"][account_id] = filtered
                else:
                    store["pending_deletes"].pop(account_id, None)
                _save_binding_store(store)
        return ids

    # Step C：复用当前账号已绑定的 Key（先查当前激活绑定，再查多账号仓库）
    checked_secrets: dict[str, bool] = {}
    dead_key_id = ""
    if not account_switched and binding:
        reused, maybe_dead = _reuse_bound_key(
            account,
            binding,
            provider_name,
            server_key_ids=_get_server_key_ids(),
            checked_secrets=checked_secrets,
        )
        if reused is not None:
            return reused
        dead_key_id = maybe_dead

    vault = store["accounts"].get(account_id)
    if vault:
        v_key_id = str(vault.get("key_id") or "").strip()
        v_secret = str(vault.get("api_key") or "").strip()
        server_ids = _get_server_key_ids()
        if v_key_id and v_secret and v_key_id in server_ids:
            if v_secret in checked_secrets:
                usable = checked_secrets[v_secret]
            else:
                usable = _verify_api_key(API_BASE_URL, v_secret)
                checked_secrets[v_secret] = usable
            if usable:
                if dead_key_id and dead_key_id != v_key_id:
                    _delete_api_key(dead_key_id)
                _delete_tr_providers()
                try:
                    from core import model_manager

                    provider_id = str(
                        model_manager.add_provider(
                            provider_name, API_BASE_URL, v_secret, "openai"
                        )
                        or ""
                    ).strip()
                except Exception as error:
                    raise TokenRhythmAuthError(
                        f"恢复账号模型厂商配置失败：{error}"
                    ) from error
                _remember_binding(
                    account,
                    provider_id,
                    v_key_id,
                    _as_int(vault.get("bound_at"), 0),
                    api_key=v_secret,
                )
                return _bind_result(
                    account,
                    created=False,
                    provider_id=provider_id,
                    reason="复用当前账号已绑定的 Key",
                    provider_name=provider_name,
                    account_switched=account_switched,
                    key_created=False,
                    old_key_deleted=old_key_deleted,
                )
            if not dead_key_id:
                dead_key_id = v_key_id
        store["accounts"].pop(account_id, None)
        _save_binding_store(store)

    # Step D：清理当前账号已损坏/失配的旧 Key，再创建新 Key（超上限时自动回收最旧同名 Key）
    if dead_key_id:
        _delete_api_key(dead_key_id)

    # 走到这里必须新建一枚专属 Key：不复用本地任何已有 Key（含用户手动填的）。
    # 建之前先清掉本地所有基元律动厂商，保证配置里始终只有一条「基元律动（账号）」。
    _delete_tr_providers()
    new_key, key_id = _create_api_key_with_reclaim()

    target: dict | None = None
    if not account_switched and binding:
        target = _find_provider(_load_providers(), binding.get("provider_id") or "")

    if target is not None:
        provider_id = str(target.get("id") or "").strip()
        base_url = str(target.get("base_url") or API_BASE_URL).strip() or API_BASE_URL
        try:
            from core import model_manager

            model_manager.update_provider(
                provider_id,
                name=provider_name,
                base_url=base_url,
                api_key=new_key,
                protocol="openai",
            )
        except Exception as error:
            raise TokenRhythmAuthError(
                f"API Key 已创建，但写入模型厂商配置失败：{error}"
            ) from error
        _remember_binding(account, provider_id, key_id, api_key=new_key)
        return _bind_result(
            account,
            created=True,
            provider_id=provider_id,
            reason="已自动创建并绑定 Key",
            provider_name=provider_name,
            account_switched=account_switched,
            key_created=True,
            old_key_deleted=old_key_deleted,
        )

    try:
        from core import model_manager

        provider_id = str(
            model_manager.add_provider(provider_name, API_BASE_URL, new_key, "openai")
            or ""
        ).strip()
    except Exception as error:
        raise TokenRhythmAuthError(
            f"API Key 已创建，但新增模型厂商失败：{error}"
        ) from error

    _remember_binding(account, provider_id, key_id, api_key=new_key)
    return _bind_result(
        account,
        created=True,
        provider_id=provider_id,
        reason="已自动创建并绑定 Key",
        provider_name=provider_name,
        account_switched=account_switched,
        key_created=True,
        old_key_deleted=old_key_deleted,
    )


# 公开模型目录（无需登录）：GET BASE_URL + /api/models
# 注意它和 Key 校验用的 {base_url}/v1/models 不是同一个端点。
MODELS_PATH = "/api/models"
_SYNC_MODEL_TYPE = "chat"
_SYNC_MODEL_STATUS = "online"


def _flag(mapping: Any, key: str) -> bool | None:
    if not isinstance(mapping, dict) or key not in mapping:
        return None
    value = mapping[key]
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ("true", "1", "yes"):
            return True
        if text in ("false", "0", "no"):
            return False
    return None


def _positive_int(value: Any, default: int | None) -> int | None:
    if value is None or isinstance(value, bool):
        return default
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return number if number > 0 else default


def _openai_available(model: dict) -> bool:
    flag = _flag(model.get("capabilities"), "openai")
    if flag is not None:
        return flag
    protocol_capabilities = model.get("protocolCapabilities")
    if isinstance(protocol_capabilities, dict):
        flag = _flag(protocol_capabilities.get("openai"), "available")
        if flag is not None:
            return flag
    return False


def _model_items(payload: dict) -> list[dict]:
    """取模型数组：data 是数组直接用；是对象时兜底 items / models / list。"""
    data = payload.get("data")
    candidates: Any = data
    if isinstance(data, dict):
        candidates = []
        for key in ("items", "models", "list"):
            value = data.get(key)
            if isinstance(value, list):
                candidates = value
                break
    if not isinstance(candidates, list):
        return []
    return [item for item in candidates if isinstance(item, dict)]


def _syncable_models(payload: dict) -> list[dict]:
    usable: list[dict] = []
    for model in _model_items(payload):
        if str(model.get("type") or "").strip() != _SYNC_MODEL_TYPE:
            continue
        if str(model.get("status") or "").strip() != _SYNC_MODEL_STATUS:
            continue
        if not _openai_available(model):
            continue
        if not str(model.get("id") or "").strip():
            continue
        usable.append(model)
    return usable


def _sync_model_fields(model: dict) -> dict[str, Any]:
    capabilities = model.get("capabilities")
    capabilities = capabilities if isinstance(capabilities, dict) else {}

    vision = _flag(capabilities, "vision")
    if vision is None:
        vision = _flag(model, "supportsVision")
    if vision is None:
        vision = False

    tools = _flag(capabilities, "tools")
    if tools is None:
        tools = _flag(model, "supportsTools")
    if tools is None:
        tools = True

    return {
        "name": str(model.get("id") or "").strip(),
        "context_window": _positive_int(
            model.get("contextWindow"), DEFAULT_CONTEXT_WINDOW
        ),
        "max_tokens": _positive_int(model.get("maxOutputTokens"), None),
        "supports_vision": vision,
        "supports_function_calling": tools,
    }


def _resolve_sync_provider(provider_id: str | None) -> tuple[str, str]:
    providers = _load_providers()
    explicit = str(provider_id or "").strip()
    if explicit:
        provider = _find_provider(providers, explicit)
        if provider is not None:
            name = str(provider.get("name") or "").strip() or DEFAULT_PROVIDER_NAME
            return explicit, name
    else:
        binding = _load_binding() or {}
        bound_id = str(binding.get("provider_id") or "").strip()
        if bound_id:
            provider = _find_provider(providers, bound_id)
            if provider is not None:
                name = str(provider.get("name") or "").strip() or DEFAULT_PROVIDER_NAME
                return bound_id, name

    # 兜底：优先挑本程序托管的厂商，别把模型塞进用户手动配置的那条里
    fallback: tuple[str, str] | None = None
    for provider in providers:
        if not _is_tokenrhythm_provider(provider):
            continue
        candidate_id = str(provider.get("id") or "").strip()
        if not candidate_id:
            continue
        name = str(provider.get("name") or "").strip() or DEFAULT_PROVIDER_NAME
        if str(provider.get(MANAGED_PROVIDER_FLAG) or "").strip() == MANAGED_PROVIDER_VALUE:
            return candidate_id, name
        if fallback is None:
            fallback = (candidate_id, name)
    if fallback is not None:
        return fallback
    raise TokenRhythmAuthError("未找到基元律动厂商配置，请先登录")


def _existing_model_names(provider_id: str) -> set[str]:
    """本地厂商里已有的模型名（用于幂等：同名跳过，不重复添加）。"""
    provider = _find_provider(_load_providers(), provider_id)
    if provider is None:
        return set()
    names: set[str] = set()
    for model in provider.get("models") or []:
        if isinstance(model, dict):
            name = str(model.get("name") or "").strip()
            if name:
                names.add(name)
    return names


def sync_models(provider_id: str | None = None) -> dict:
    target_id, provider_name = _resolve_sync_provider(provider_id)
    payload = _request("GET", MODELS_PATH)
    models = _syncable_models(payload)
    existing = _existing_model_names(target_id)

    added = 0
    skipped = 0
    failed: list[dict[str, str]] = []
    for model in models:
        fields = _sync_model_fields(model)
        name = fields["name"]
        if not name:
            continue
        if name in existing:
            skipped += 1
            continue
        kwargs: dict[str, Any] = {
            "supports_vision": fields["supports_vision"],
            "supports_function_calling": fields["supports_function_calling"],
        }
        if fields["max_tokens"] is not None:
            kwargs["max_tokens"] = fields["max_tokens"]
        try:
            from core import model_manager

            model_manager.add_model_to_provider(
                target_id, name, fields["context_window"], **kwargs
            )
        except Exception as error:  # noqa: BLE001 - 单个模型失败不整体报错
            failed.append({"model": name, "error": str(error)})
            continue
        existing.add(name)
        added += 1

    logger.info(
        "基元律动模型同步完成（provider=%s）：可用 %d，新增 %d，跳过 %d，失败 %d",
        target_id,
        len(models),
        added,
        skipped,
        len(failed),
    )
    return {
        "ok": True,
        "provider_id": target_id,
        "provider_name": provider_name,
        "total": len(models),
        "added": added,
        "skipped": skipped,
        "failed": failed,
    }


def _server_profile() -> bool:
    return os.environ.get("YCODE_TOOL_PROFILE", "").strip().lower() == "server"


def _server_disabled_payload() -> dict:
    return {
        "ok": False,
        "logged_in": False,
        "reason": "disabled",
        "msg": "server 档已禁用基元律动",
    }


def _disable_on_server(fn):

    @functools.wraps(fn)
    def wrapped(*args, **kwargs):
        if _server_profile():
            if fn.__name__ == "binding_active":
                return False
            return _server_disabled_payload()
        return fn(*args, **kwargs)

    return wrapped


for _server_gated_name in (
    "password_login",
    "send_sms_code",
    "sms_login",
    "account_status",
    "export_session_cookies",
    "session_health",
    "binding_active",
    "account_overview",
    "user_profile",
    "usage_detail",
    "wallet_transactions",
    "call_logs",
    "logout",
    "ensure_bound",
    "sync_models",
):
    globals()[_server_gated_name] = _disable_on_server(globals()[_server_gated_name])


__all__ = [
    "TokenRhythmAuthError",
    "password_login",
    "send_sms_code",
    "sms_login",
    "account_status",
    "export_session_cookies",
    "session_health",
    "binding_active",
    "account_overview",
    "user_profile",
    "usage_detail",
    "wallet_transactions",
    "call_logs",
    "logout",
    "ensure_bound",
    "sync_models",
]

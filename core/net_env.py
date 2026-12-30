from __future__ import annotations

import ipaddress
import os
import socket

PROXY_ENV_VARS = (
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
)

# 代理绕过列表：httpx 会用这些条目构造 URLPattern，条目格式非法时初始化
# httpx.Client 直接抛 httpx.InvalidURL（典型是 IPv6 字面量带了方括号）。
NO_PROXY_ENV_VARS = ("NO_PROXY", "no_proxy")

_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
_PROBE_TIMEOUT = 0.3


def _parse_local_target(value: str):
    text = (value or "").strip()
    if not text:
        return None, None
    if "://" in text:
        text = text.split("://", 1)[1]
    text = text.rstrip("/")
    host, sep, port = text.rpartition(":")
    if not sep or not port.isdigit():
        return None, None
    host = host.strip().strip("[]").lower()
    if host not in _LOCAL_HOSTS:
        return None, None
    return host, int(port)


def _port_alive(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=_PROBE_TIMEOUT):
            return True
    except OSError:
        return False


def sanitize_dead_local_proxy(log=None) -> list:
    """移除指向本机但端口未监听的代理环境变量，返回被移除的变量名列表。"""
    cleared = []
    for name in PROXY_ENV_VARS:
        value = os.environ.get(name)
        if not value:
            continue
        host, port = _parse_local_target(value)
        if port is None or _port_alive(host, port):
            continue
        os.environ.pop(name, None)
        cleared.append(name)
    if cleared and log is not None:
        try:
            log("已移除失效的本机代理环境变量：" + ", ".join(cleared))
        except Exception:
            pass
    return cleared


def _normalize_no_proxy_entry(entry):
    """规范化单条 NO_PROXY 条目，返回可安全交给 httpx 的字符串；非法条目返回 None。"""
    item = (entry or "").strip()
    if not item:
        return None
    if item.startswith("[") and "]" in item:
        idx = item.index("]")
        inner = item[1:idx].strip()
        rest = item[idx + 1:]
        rest_ok = rest == "" or (
            rest.startswith(":") and rest[1:].isdigit()
        )
        if not rest_ok:
            # 形如 [::1].example.com 这种既不是裸字面量也不是 主机:端口 的写法直接丢弃
            return None
        try:
            ipaddress.IPv6Address(inner)
        except ValueError:
            return None
        # httpx 拼 key 时自己会加方括号，这里必须去掉，否则拼出 all://[::1] 解析失败
        return inner
    return item


def _no_proxy_entry_breaks_httpx(item: str) -> bool:
    """按 httpx 自身规则尝试构造 URLPattern，解析失败说明该条目会让 httpx 初始化报错。"""
    try:
        import httpx
        from httpx._utils import is_ipv4_hostname, is_ipv6_hostname
    except Exception:
        # httpx 不可用或私有辅助变了：宁可不动环境变量，避免误删用户配置
        return False
    try:
        if "://" in item:
            key = item
        elif is_ipv4_hostname(item):
            key = f"all://{item}"
        elif is_ipv6_hostname(item):
            key = f"all://[{item}]"
        elif item.lower() == "localhost":
            key = f"all://{item}"
        else:
            key = f"all://*{item}"
        httpx.URL(key)
    except Exception:
        return True
    return False


def sanitize_no_proxy_env(log=None) -> list:
    """清洗 NO_PROXY/no_proxy 中会让 httpx 初始化失败的条目，返回被改写的变量名列表。"""
    rewritten = []
    for name in NO_PROXY_ENV_VARS:
        value = os.environ.get(name)
        if not value:
            continue
        kept = []
        dropped = []
        for part in value.split(","):
            text = part.strip()
            if not text:
                continue
            normalized = _normalize_no_proxy_entry(text)
            if normalized is None or _no_proxy_entry_breaks_httpx(normalized):
                dropped.append(text)
                continue
            kept.append(normalized)
        new_value = ",".join(kept)
        if new_value != value:
            if new_value:
                os.environ[name] = new_value
            else:
                os.environ.pop(name, None)
            rewritten.append(name)
        if dropped and log is not None:
            try:
                log(
                    f"已清洗 {name} 中的非法代理绕过条目："
                    + ", ".join(dropped)
                )
            except Exception:
                pass
    return rewritten


def sanitize_proxy_env(log=None) -> list:
    """一次清洗所有代理相关环境变量：先清失效本机代理，再清非法 NO_PROXY 条目。"""
    touched = []
    try:
        touched.extend(sanitize_dead_local_proxy(log=log) or [])
    except Exception:
        pass
    try:
        touched.extend(sanitize_no_proxy_env(log=log) or [])
    except Exception:
        pass
    return touched

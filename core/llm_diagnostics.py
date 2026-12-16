from __future__ import annotations

import copy
import hashlib
import json
import logging
import threading
import time

logger = logging.getLogger(__name__)

session_token_usage = {
    "cumulative_total": 0,
    "cumulative_prompt": 0,
    "cumulative_completion": 0,
    "cumulative_cached": 0,
    "cumulative_cache_prompt": 0,

    # 窗口占用（用来防止爆 128k 上下文）
    "latest_total": 0,
    "latest_prompt": 0,
    "latest_cached": 0,

    "cache_latest_rate": 0.0,
    "cache_hot_rate": 0.0,
    "cache_cumulative_rate": 0.0,
    "cache_hot_turns": 0,
    "cache_cumulative_cached": 0,
    "cache_invalidation_reason": "",

    "max_window": 128000,
}
# session_token_usage 会被后台 worker 线程与 UI 线程同时读写，所有读写必须走锁
token_usage_lock = threading.Lock()

# 记账完成回调：GUI（gui_bridge.py）启动时注册 _emit_token_usage，
# 让统计栏/上下文圆圈在每次 LLM 请求记账后立即刷新，而不必等整个
# 回合结束。CLI 不注册则完全无感。仅保存回调引用，不持锁调用，
# 避免回调里再取 token_usage_lock 时死锁。
_token_usage_listener = None


def set_token_usage_listener(callback):
    """注册/注销（传 None）token 记账完成监听器；幂等且线程安全（GIL 原子赋值）。"""
    global _token_usage_listener
    _token_usage_listener = callback


_cache_request_states = {}
_cache_usage_states = {}
_session_window_usage = {}


def set_session_window_usage(
    session_id,
    *,
    latest_total=None,
    latest_prompt=None,
    latest_cached=None,
    update_global=True,
):
    """更新指定会话的窗口占用快照；必要时同步全局兼容字典。"""
    sid = str(session_id or "").strip()
    with token_usage_lock:
        if sid:
            entry = _session_window_usage.setdefault(
                sid,
                {"latest_total": 0, "latest_prompt": 0, "latest_cached": 0},
            )
            if latest_total is not None:
                entry["latest_total"] = int(latest_total or 0)
            if latest_prompt is not None:
                entry["latest_prompt"] = int(latest_prompt or 0)
            if latest_cached is not None:
                entry["latest_cached"] = int(latest_cached or 0)
        if update_global:
            if latest_total is not None:
                session_token_usage["latest_total"] = int(latest_total or 0)
            if latest_prompt is not None:
                session_token_usage["latest_prompt"] = int(latest_prompt or 0)
            if latest_cached is not None:
                session_token_usage["latest_cached"] = int(latest_cached or 0)


def get_session_window_usage(session_id):
    """只读读取指定会话的窗口占用快照；未登记时返回 None。"""
    sid = str(session_id or "").strip()
    if not sid:
        return None
    with token_usage_lock:
        entry = _session_window_usage.get(sid)
        return dict(entry) if entry is not None else None


def clear_session_window_usage(session_id):
    """清理指定会话的窗口占用快照。"""
    sid = str(session_id or "").strip()
    if not sid:
        return
    with token_usage_lock:
        _session_window_usage.pop(sid, None)


def _cache_usage_key(session_id, model_name, api_base, cache_scope="main"):
    """生成缓存遥测身份；同会话的不同模型、接口与作用域绝不合并。"""
    return (
        str(session_id),
        str(model_name or "").lower(),
        str(api_base or "").rstrip("/").lower(),
        str(cache_scope or "main"),
    )


def _strip_cache_control_markers(messages):
    normalized = []
    for message in messages or []:
        if not isinstance(message, dict):
            normalized.append(message)
            continue
        clean = copy.deepcopy(message)
        clean.pop("cache_control", None)
        content = clean.get("content")
        if isinstance(content, list):
            for block in content:
                if isinstance(block, dict):
                    block.pop("cache_control", None)
            if (
                len(content) == 1
                and isinstance(content[0], dict)
                and content[0].get("type") == "text"
                and set(content[0]) == {"type", "text"}
            ):
                clean["content"] = content[0]["text"]
        normalized.append(clean)
    return normalized


def _cache_message_fingerprints(messages):
    fingerprints = []
    for message in _strip_cache_control_markers(messages):
        payload = _canonical_diagnostic_json(message)
        fingerprints.append(hashlib.sha256(payload.encode("utf-8")).hexdigest())
    return tuple(fingerprints)


def _canonical_diagnostic_json(value):
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _build_cache_request_diagnostic(
    session_id,
    cache_scope,
    model_name,
    api_base,
    tools,
    messages,
    route_override_fingerprint="",
):
    normalized_messages = _strip_cache_control_markers(messages)
    system_messages = [
        message for message in normalized_messages
        if message.get("role") == "system"
    ]
    normalized_tools = list(tools or [])
    messages_json = _canonical_diagnostic_json(normalized_messages)
    system_json = _canonical_diagnostic_json(system_messages)
    tools_json = _canonical_diagnostic_json(normalized_tools)
    return {
        "session_id": str(session_id),
        "model": str(model_name or "").lower(),
        "api_base": str(api_base or "").rstrip("/").lower(),
        "cache_scope": str(cache_scope or "main"),
        "messages_sha256": hashlib.sha256(messages_json.encode("utf-8")).hexdigest(),
        "system_sha256": hashlib.sha256(system_json.encode("utf-8")).hexdigest(),
        "tools_sha256": hashlib.sha256(tools_json.encode("utf-8")).hexdigest(),
        "message_count": len(normalized_messages),
        "system_message_count": len(system_messages),
        "request_bytes": len(messages_json.encode("utf-8")),
        "system_bytes": len(system_json.encode("utf-8")),
        "tools_bytes": len(tools_json.encode("utf-8")),
        "route_override_sha256": str(route_override_fingerprint or ""),
        "_message_fingerprints": _cache_message_fingerprints(normalized_messages),
    }


def _cache_control_request_metrics(messages):
    marker_count = 0
    for message in messages or []:
        if not isinstance(message, dict):
            continue
        if "cache_control" in message:
            marker_count += 1
        content = message.get("content")
        if isinstance(content, list):
            marker_count += sum(
                1
                for block in content
                if isinstance(block, dict) and "cache_control" in block
            )
    payload = _canonical_diagnostic_json(messages or [])
    return marker_count, len(payload.encode("utf-8"))


def _classify_cache_request_details(
    session_id,
    cache_scope,
    model_name,
    api_base,
    tool_contract,
    messages,
    tools=None,
    route_override_fingerprint="",
):
    state_key = (str(session_id), str(cache_scope or "main"))
    details = _build_cache_request_diagnostic(
        session_id, cache_scope, model_name, api_base, tools, messages,
        route_override_fingerprint=route_override_fingerprint,
    )
    current = {
        "model": details["model"],
        "api_base": details["api_base"],
        "tool_contract": str(tool_contract or details["tools_sha256"]),
        "messages": details["_message_fingerprints"],
    }
    with token_usage_lock:
        previous = _cache_request_states.get(state_key)
        common_prefix = 0
        if previous is not None:
            for old_hash, new_hash in zip(previous["messages"], current["messages"]):
                if old_hash != new_hash:
                    break
                common_prefix += 1
        if previous is None:
            reason = "冷启动"
        elif (
            previous["model"] != current["model"]
            or previous["api_base"] != current["api_base"]
        ):
            reason = "模型或接口变化"
        elif previous["tool_contract"] != current["tool_contract"]:
            reason = "工具契约变化"
        elif (
            str(cache_scope or "").startswith("subagent:")
            and (
                len(current["messages"]) < len(previous["messages"])
                or (
                    len(previous["messages"]) >= 2
                    and len(current["messages"]) >= 2
                    and previous["messages"][0] == current["messages"][0]
                    and previous["messages"][1] != current["messages"][1]
                )
            )
        ):
            reason = "冷启动"
        elif common_prefix != len(previous["messages"]):
            reason = "上下文压缩或历史重写"
        else:
            reason = ""
        _cache_request_states[state_key] = current
        if len(_cache_request_states) > 128:
            _cache_request_states.pop(next(iter(_cache_request_states)))
    details["request_reason"] = reason
    details["common_prefix_messages"] = common_prefix
    del details["_message_fingerprints"]
    return details


def _classify_cache_request(
    session_id,
    cache_scope,
    model_name,
    api_base,
    tool_contract,
    messages,
):
    """记录请求形状并返回确定性的缓存失效原因；空字符串表示严格追加。"""
    return _classify_cache_request_details(
        session_id,
        cache_scope,
        model_name,
        api_base,
        tool_contract,
        messages,
    )["request_reason"]


def _record_cache_usage(
    session_id,
    cache_scope,
    prompt_tokens,
    cached_tokens,
    invalidation_reason,
    model_name="",
    api_base="",
):
    if isinstance(prompt_tokens, bool) or not isinstance(prompt_tokens, int) or prompt_tokens < 0:
        raise ValueError("prompt_tokens must be a non-negative integer")
    if isinstance(cached_tokens, bool) or not isinstance(cached_tokens, int) or cached_tokens < 0:
        raise ValueError("cached_tokens must be a non-negative integer")
    if cached_tokens > prompt_tokens:
        raise ValueError("cached_tokens cannot exceed prompt_tokens")
    prompt = prompt_tokens
    cached = cached_tokens
    state_key = _cache_usage_key(
        session_id, model_name, api_base, cache_scope
    )
    with token_usage_lock:
        state = _cache_usage_states.setdefault(state_key, {
            "cumulative_prompt": 0,
            "cumulative_cached": 0,
            "hot_prompt": 0,
            "hot_cached": 0,
            "hot_turns": 0,
            "latest_prompt": 0,
            "latest_cached": 0,
            "usage_valid": True,
            "usage_error": "",
            "invalidation_reason": "",
        })
        state["latest_prompt"] = prompt
        state["latest_cached"] = cached
        state["cumulative_prompt"] += prompt
        state["cumulative_cached"] += cached
        if not invalidation_reason:
            state["hot_prompt"] += prompt
            state["hot_cached"] += cached
            state["hot_turns"] += 1
        state["usage_valid"] = True
        state["usage_error"] = ""
        state["invalidation_reason"] = str(invalidation_reason or "")

        snapshot = dict(state)
        snapshot["latest_rate"] = (cached / prompt * 100) if prompt else 0.0
        snapshot["hot_rate"] = (
            state["hot_cached"] / state["hot_prompt"] * 100
            if state["hot_prompt"] else 0.0
        )
        snapshot["cumulative_rate"] = (
            state["cumulative_cached"] / state["cumulative_prompt"] * 100
            if state["cumulative_prompt"] else 0.0
        )
        snapshot["invalidation_reason"] = str(invalidation_reason or "")

        if str(cache_scope or "main") == "main":
            session_token_usage["cache_latest_rate"] = snapshot["latest_rate"]
            session_token_usage["cache_hot_rate"] = snapshot["hot_rate"]
            session_token_usage["cache_cumulative_rate"] = snapshot["cumulative_rate"]
            session_token_usage["cache_hot_turns"] = snapshot["hot_turns"]
            session_token_usage["cache_cumulative_cached"] = snapshot["cumulative_cached"]
            session_token_usage["cache_invalidation_reason"] = snapshot["invalidation_reason"]
        return snapshot


def _mark_cache_usage_unavailable(
    session_id,
    model_name,
    api_base,
    cache_scope="main",
    reason="usage 不可用",
):
    """标记最新缓存 usage 不可用，同时保留此前已验证的累计计数。"""
    state_key = _cache_usage_key(
        session_id, model_name, api_base, cache_scope
    )
    with token_usage_lock:
        state = _cache_usage_states.setdefault(state_key, {
            "cumulative_prompt": 0,
            "cumulative_cached": 0,
            "hot_prompt": 0,
            "hot_cached": 0,
            "hot_turns": 0,
            "latest_prompt": 0,
            "latest_cached": 0,
            "usage_valid": False,
            "usage_error": "",
            "invalidation_reason": "",
        })
        state["usage_valid"] = False
        state["usage_error"] = str(reason or "usage 不可用")
        if str(cache_scope or "main") == "main":
            session_token_usage["cache_invalidation_reason"] = state["usage_error"]


def record_keepalive_lane_usage(
    session_id,
    model_name,
    api_base,
    prompt_tokens,
    cached_tokens,
):
    _record_cache_usage(
        session_id,
        "keepalive",
        prompt_tokens,
        cached_tokens,
        "",
        model_name,
        api_base,
    )
    state_key = _cache_usage_key(session_id, model_name, api_base, "keepalive")
    with token_usage_lock:
        state = _cache_usage_states.get(state_key)
        if state is not None:
            state["turns"] = int(state.get("turns", 0) or 0) + 1


def _cache_usage_view(state):
    """把某车道的 usage 状态转成 latest/hot/session_all 三口径视图。

    usage_valid=False（usage 未报告/不一致）时三个 rate 一律为 None：
    未报告 ≠ 0 命中（铁律 3），调用方按 None 展示为 "--" 而不是 0%。
    """
    if state is None:
        return {
            "available": False,
            "usage_valid": False,
            "latest": {"prompt_tokens": 0, "cached_tokens": 0, "rate": None},
            "hot": {"prompt_tokens": 0, "cached_tokens": 0, "rate": None},
            "session_all": {"prompt_tokens": 0, "cached_tokens": 0, "rate": None},
            "hot_turns": 0,
            "invalidation_reason": "",
        }
    valid = bool(state.get("usage_valid", True))

    def _rate(cached_value, prompt_value):
        if not valid or not prompt_value:
            return None
        return cached_value / prompt_value * 100

    latest_prompt = int(state.get("latest_prompt", 0) or 0)
    latest_cached = int(state.get("latest_cached", 0) or 0)
    hot_prompt = int(state.get("hot_prompt", 0) or 0)
    hot_cached = int(state.get("hot_cached", 0) or 0)
    cumulative_prompt = int(state.get("cumulative_prompt", 0) or 0)
    cumulative_cached = int(state.get("cumulative_cached", 0) or 0)
    return {
        "available": valid,
        "usage_valid": valid,
        "latest": {
            "prompt_tokens": latest_prompt,
            "cached_tokens": latest_cached,
            "rate": _rate(latest_cached, latest_prompt),
        },
        "hot": {
            "prompt_tokens": hot_prompt,
            "cached_tokens": hot_cached,
            "rate": _rate(hot_cached, hot_prompt),
        },
        "session_all": {
            "prompt_tokens": cumulative_prompt,
            "cached_tokens": cumulative_cached,
            "rate": _rate(cumulative_cached, cumulative_prompt),
        },
        "hot_turns": int(state.get("hot_turns", 0) or 0),
        "invalidation_reason": str(
            state.get("usage_error")
            if not valid
            else state.get("invalidation_reason", "")
        ),
    }


def get_token_usage_snapshot(
    session_id,
    model_name,
    api_base,
    cache_scope="main",
):
    """返回线程安全的 token 与当前缓存身份快照，不暴露内部可变状态。

    cache 仍是「当前 scope」的视图（键与语义不变）；cache_scopes 是
    同一 (会话, 模型, 接口) 下按 scope 分离的只读视图（如 keepalive 单列），
    供展示层把保活与 main 分开，不改变任何记账语义。
    """
    state_key = _cache_usage_key(
        session_id, model_name, api_base, cache_scope
    )
    sid = str(session_id or "").strip()
    with token_usage_lock:
        state = _cache_usage_states.get(state_key)
        win_state = _session_window_usage.get(sid) if sid else None
        win_source = win_state if win_state is not None else session_token_usage
        window = {
            "latest_total": int(win_source.get("latest_total", 0) or 0),
            "latest_prompt": int(win_source.get("latest_prompt", 0) or 0),
            "latest_cached": int(win_source.get("latest_cached", 0) or 0),
            "max_window": int(session_token_usage.get("max_window", 0) or 0),
        }
        process = {
            "cumulative_total": int(session_token_usage.get("cumulative_total", 0) or 0),
            "cumulative_prompt": int(session_token_usage.get("cumulative_prompt", 0) or 0),
            "cumulative_completion": int(
                session_token_usage.get("cumulative_completion", 0) or 0
            ),
            "cumulative_cached": int(session_token_usage.get("cumulative_cached", 0) or 0),
            "cumulative_cache_prompt": int(
                session_token_usage.get("cumulative_cache_prompt", 0) or 0
            ),
        }
        cache = _cache_usage_view(state)
        current_scope = str(cache_scope or "main")
        cache_scopes = {current_scope: cache}
        lane_identity = state_key[:3]
        for key, scope_state in _cache_usage_states.items():
            if key[:3] != lane_identity or key[3] == current_scope:
                continue
            cache_scopes[key[3]] = _cache_usage_view(scope_state)
    return {
        "window": window,
        "process": process,
        "cache": cache,
        "cache_scopes": cache_scopes,
    }


# 保活车道证据的短 TTL 缓存：_supports_cache_keepalive 在热路径上每轮被多次
# 调用，跨会话聚合是 O(桶数) 扫描，不能每轮都做。30~60 秒窗口对「分钟级保活 +
# 小时级止损」完全够用。测试可清空/置零 expire_at 强制重读（与
# _keepalive_routes_cfg_cache 同款手法）。
_KEEPALIVE_LANE_EVIDENCE_TTL_SECONDS = 45.0
_keepalive_lane_evidence_cache = {"expire_at": 0.0, "lanes": {}}
_keepalive_lane_evidence_lock = threading.RLock()


def _scan_keepalive_lane_evidence():
    """扫描一次 _cache_usage_states：按 (model, api_base) 聚合 keepalive 桶。

    只读聚合，不写任何状态：轮次取桶的 turns 计数，token 取累计口径。
    未报告缓存明细的轮次从不写桶，天然不进分母（未报告 ≠ 0，铁律 3）。
    键口径与 _cache_usage_key 一致（小写 + 去尾斜杠）。
    """
    lanes = {}
    with token_usage_lock:
        for key, state in _cache_usage_states.items():
            if str(key[3]) != "keepalive":
                continue
            lane = (key[1], key[2])
            turns, prompt_tokens, cached_tokens = lanes.get(lane, (0, 0, 0))
            lanes[lane] = (
                turns + int(state.get("turns", 0) or 0),
                prompt_tokens + int(state.get("cumulative_prompt", 0) or 0),
                cached_tokens + int(state.get("cumulative_cached", 0) or 0),
            )
    return lanes


def lane_keepalive_evidence(model_name, api_base):
    """返回该车道 keepalive 的 (turns, prompt_tokens, cached_tokens, hit_rate)。

    跨会话聚合同一 (model, api_base) 下所有 cache_scope='keepalive' 桶：
    hit_rate = sum(cached)/sum(prompt)（token 加权）；无样本（prompt=0）时为
    None——调用方必须先看 turns，无样本绝不当作 0 命中处理。
    """
    lane = (
        str(model_name or "").lower(),
        str(api_base or "").rstrip("/").lower(),
    )
    now = time.monotonic()
    with _keepalive_lane_evidence_lock:
        if _keepalive_lane_evidence_cache["expire_at"] > now:
            lanes = _keepalive_lane_evidence_cache["lanes"]
        else:
            lanes = _scan_keepalive_lane_evidence()
            _keepalive_lane_evidence_cache["lanes"] = lanes
            _keepalive_lane_evidence_cache["expire_at"] = (
                now + _KEEPALIVE_LANE_EVIDENCE_TTL_SECONDS
            )
    turns, prompt_tokens, cached_tokens = lanes.get(lane, (0, 0, 0))
    hit_rate = (cached_tokens / prompt_tokens) if prompt_tokens else None
    return (turns, prompt_tokens, cached_tokens, hit_rate)


PERSISTED_KEEPALIVE_EVIDENCE_SESSION = "__persisted_keepalive__"
_KEEPALIVE_EVIDENCE_SEED_WINDOW_DAYS = 7
_KEEPALIVE_EVIDENCE_PROCESS_STARTED_AT = int(time.time())
_keepalive_lane_evidence_seeded = False
_keepalive_lane_evidence_seed_lock = threading.RLock()


def seed_keepalive_lane_evidence_from_store(
    before_ts=None,
    window_days=_KEEPALIVE_EVIDENCE_SEED_WINDOW_DAYS,
    force=False,
    manager=None,
):
    global _keepalive_lane_evidence_seeded
    with _keepalive_lane_evidence_seed_lock:
        if _keepalive_lane_evidence_seeded and not force:
            return 0
        resolved = manager
        if resolved is None:
            try:
                from core import app_context

                resolved = app_context.get_manager()
            except Exception:
                resolved = None
        if resolved is None:
            return 0
        cutoff = int(
            before_ts
            if before_ts is not None
            else _KEEPALIVE_EVIDENCE_PROCESS_STARTED_AT
        )
        try:
            lanes = resolved.query_keepalive_lane_evidence(
                before_ts=cutoff,
                since_ts=cutoff - int(window_days) * 86400,
            )
        except Exception:
            logger.debug("保活车道证据播种查询失败（已忽略）", exc_info=True)
            return 0
        seeded = 0
        with token_usage_lock:
            for (model_key, base_key), totals in sorted((lanes or {}).items()):
                turns, prompt_total, cached_total = totals
                if int(turns) <= 0 or int(prompt_total) <= 0:
                    continue
                state_key = (
                    PERSISTED_KEEPALIVE_EVIDENCE_SESSION,
                    model_key,
                    base_key,
                    "keepalive",
                )
                if state_key in _cache_usage_states:
                    continue
                _cache_usage_states[state_key] = {
                    "cumulative_prompt": int(prompt_total),
                    "cumulative_cached": int(cached_total),
                    "hot_prompt": int(prompt_total),
                    "hot_cached": int(cached_total),
                    "hot_turns": int(turns),
                    "latest_prompt": 0,
                    "latest_cached": 0,
                    "usage_valid": True,
                    "usage_error": "",
                    "invalidation_reason": "持久化保活证据播种",
                    "turns": int(turns),
                }
                seeded += 1
        with _keepalive_lane_evidence_lock:
            _keepalive_lane_evidence_cache["expire_at"] = 0.0
            _keepalive_lane_evidence_cache["lanes"] = {}
        _keepalive_lane_evidence_seeded = True
        if seeded:
            logger.info(
                "保活车道证据已从持久化用量播种：%d 条车道（本进程启动前、最近 %d 天）",
                seeded,
                int(window_days),
            )
        return seeded


def rename_cache_usage_session(old_name, new_name):
    """会话重命名时原子迁移缓存请求形状与 usage 遥测。"""
    old_key = str(old_name)
    new_key = str(new_name)
    if old_key == new_key:
        return
    with token_usage_lock:
        if old_key in _session_window_usage:
            _session_window_usage[new_key] = _session_window_usage.pop(old_key)
        for mapping in (_cache_request_states, _cache_usage_states):
            moves = [
                (key, (new_key, *key[1:]), value)
                for key, value in list(mapping.items())
                if key and key[0] == old_key
            ]
            for source, target, value in moves:
                mapping[target] = value
                del mapping[source]
    try:
        from core.context_breakdown import rename_breakdown_session

        rename_breakdown_session(old_key, new_key)
    except Exception:
        logger.debug("上下文来源占比快照迁移失败（已忽略）", exc_info=True)
    try:
        from core.agent_service import rename_session_stable_sections

        rename_session_stable_sections(old_key, new_key)
    except Exception:
        logger.debug("稳定段落快照迁移失败（已忽略）", exc_info=True)
    try:
        # 预压缩冷却时间戳随改名迁移（与稳定段落快照同生命周期）
        from core.agent_service import _PRECOMPRESS_LAST_START

        if old_key in _PRECOMPRESS_LAST_START:
            _PRECOMPRESS_LAST_START[new_key] = _PRECOMPRESS_LAST_START.pop(old_key)
    except Exception:
        logger.debug("预压缩冷却迁移失败（已忽略）", exc_info=True)
    try:
        from core.cache_keepalive import cache_keepalive_service

        cache_keepalive_service.rename_session(old_key, new_key)
    except Exception:
        logger.debug("prompt cache 保活会话迁移失败（已忽略）", exc_info=True)


def clear_cache_usage_session(session_name):
    """清理指定会话的进程内缓存遥测，防止同名新会话继承旧状态。"""
    session_key = str(session_name)
    with token_usage_lock:
        _session_window_usage.pop(session_key, None)
        for mapping in (_cache_request_states, _cache_usage_states):
            for key in [key for key in mapping if key and key[0] == session_key]:
                del mapping[key]
    try:
        from core.context_breakdown import clear_breakdown

        clear_breakdown(session_id=session_key, clear_global=False)
    except Exception:
        logger.debug("上下文来源占比快照清理失败（已忽略）", exc_info=True)
    try:
        from core.agent_service import clear_session_stable_sections

        clear_session_stable_sections(session_key)
    except Exception:
        logger.debug("稳定段落快照清理失败（已忽略）", exc_info=True)
    try:
        # 预压缩冷却时间戳同生命周期：不清理会随会话名无界累积，且同名新
        # 会话会继承旧冷却、首次空闲压缩被莫名推迟
        from core.agent_service import _PRECOMPRESS_LAST_START

        _PRECOMPRESS_LAST_START.pop(session_key, None)
    except Exception:
        logger.debug("预压缩冷却清理失败（已忽略）", exc_info=True)
    try:
        from core.cache_keepalive import cache_keepalive_service

        cache_keepalive_service.remove_session(session_key)
    except Exception:
        logger.debug("prompt cache 保活会话清理失败（已忽略）", exc_info=True)


def _persist_token_usage(model_name, prompt_tokens, completion_tokens,
                         cached_tokens, total_tokens, session_id=None,
                         api_base="", cache_scope="legacy",
                         cache_write_tokens=None):
    """把本轮真实 token 用量追加到本地 token_usage 表，供 /usage 按模型/日期统计。

    失败仅记日志，绝不影响对话主流程。model_name 为 provider 路由模型串
    （如 "openai/deepseek-v4-pro"），按第一个 "/" 拆出 provider 与 model。
    """
    try:
        from core import app_context
        manager = app_context.get_manager()
        if manager is None:
            return
        full_name = str(model_name or "")
        if "/" in full_name:
            provider, model = full_name.split("/", 1)
        else:
            provider, model = "", full_name
        manager.add_token_usage(
            provider=provider,
            model=model,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cached_tokens=cached_tokens,
            total_tokens=total_tokens,
            session_id=session_id,
            api_base=api_base,
            cache_scope=cache_scope,
            cache_write_tokens=cache_write_tokens,
        )
    except Exception as _persist_err:
        try:
            logger.debug("token 用量持久化失败（已忽略）: %s", _persist_err)
        except Exception:
            pass


_USAGE_FIELD_MISSING = object()


def _usage_field(value, name):
    if isinstance(value, dict):
        return value[name] if name in value else _USAGE_FIELD_MISSING
    if value is None:
        return _USAGE_FIELD_MISSING
    return getattr(value, name, _USAGE_FIELD_MISSING)


def _optional_nonnegative_int(raw, field_name, errors):
    if raw is _USAGE_FIELD_MISSING or raw is None:
        return None
    if isinstance(raw, bool):
        errors.append(f"{field_name} must be a non-negative integer")
        return None
    if isinstance(raw, int):
        value = raw
    elif isinstance(raw, str) and raw.strip().isdigit():
        value = int(raw.strip())
    else:
        errors.append(f"{field_name} must be a non-negative integer")
        return None
    if value < 0:
        errors.append(f"{field_name} must be a non-negative integer")
        return None
    return value


def _normalize_server_usage(usage):
    errors = []
    prompt_raw = _usage_field(usage, "prompt_tokens")
    completion_raw = _usage_field(usage, "completion_tokens")
    total_raw = _usage_field(usage, "total_tokens")

    # Anthropic 协议端点（Kimi /coding、聚合网关等）返回 input_tokens/
    # output_tokens 且通常不返回 total_tokens。OpenAI 字段缺失时改读
    # anthropic 字段兜底，避免整条记账被 "prompt_tokens is required" 拒绝。
    if prompt_raw is _USAGE_FIELD_MISSING or prompt_raw is None:
        anthropic_prompt = _usage_field(usage, "input_tokens")
        if anthropic_prompt is not _USAGE_FIELD_MISSING and anthropic_prompt is not None:
            prompt_raw = anthropic_prompt
    if completion_raw is _USAGE_FIELD_MISSING or completion_raw is None:
        anthropic_completion = _usage_field(usage, "output_tokens")
        if anthropic_completion is not _USAGE_FIELD_MISSING and anthropic_completion is not None:
            completion_raw = anthropic_completion

    prompt = _optional_nonnegative_int(prompt_raw, "prompt_tokens", errors)
    completion = _optional_nonnegative_int(
        completion_raw, "completion_tokens", errors
    )
    total = _optional_nonnegative_int(total_raw, "total_tokens", errors)

    if prompt_raw is _USAGE_FIELD_MISSING or prompt_raw is None:
        errors.append("prompt_tokens is required")
    if total_raw is _USAGE_FIELD_MISSING or total_raw is None:
        if prompt is not None and completion is not None:
            total = prompt + completion
        else:
            errors.append("total_tokens is required")

    details = _usage_field(usage, "prompt_tokens_details")
    details_cached_raw = _usage_field(details, "cached_tokens")
    direct_cached_raw = _usage_field(usage, "prompt_cache_hit_tokens")
    anthropic_cached_raw = _usage_field(usage, "cache_read_input_tokens")
    miss_raw = _usage_field(usage, "prompt_cache_miss_tokens")

    details_cache_reported = (
        details_cached_raw is not _USAGE_FIELD_MISSING
        and details_cached_raw is not None
    )
    direct_cache_reported = (
        direct_cached_raw is not _USAGE_FIELD_MISSING
        and direct_cached_raw is not None
    )
    details_cached = _optional_nonnegative_int(
        details_cached_raw, "prompt_tokens_details.cached_tokens", errors
    )
    direct_cached = _optional_nonnegative_int(
        direct_cached_raw, "prompt_cache_hit_tokens", errors
    )
    if (
        details_cache_reported
        and direct_cache_reported
        and details_cached is not None
        and direct_cached is not None
        and details_cached != direct_cached
    ):
        errors.append("cached token sources disagree")

    if details_cache_reported:
        cached_raw = details_cached_raw
    elif direct_cache_reported:
        cached_raw = direct_cached_raw
    else:
        cached_raw = anthropic_cached_raw
    cache_reported = cached_raw is not _USAGE_FIELD_MISSING and cached_raw is not None
    miss_reported = miss_raw is not _USAGE_FIELD_MISSING and miss_raw is not None

    cached = _optional_nonnegative_int(cached_raw, "cached_tokens", errors)
    cache_miss = _optional_nonnegative_int(miss_raw, "cache_miss_tokens", errors)

    completion_was_reported = (
        completion_raw is not _USAGE_FIELD_MISSING and completion_raw is not None
    )
    if not completion_was_reported and prompt is not None and total is not None:
        if total < prompt:
            errors.append("total_tokens is smaller than prompt_tokens")
        else:
            completion = total - prompt

    if (
        prompt is not None
        and completion is not None
        and total is not None
        and prompt + completion != total
    ):
        errors.append("prompt + completion does not equal total_tokens")
    if cached is not None and prompt is not None and cached > prompt:
        errors.append("cached_tokens exceeds prompt_tokens")
    if miss_reported and not cache_reported:
        errors.append("cache miss reported without cache hit")
    if (
        cache_reported
        and miss_reported
        and cached is not None
        and cache_miss is not None
        and prompt is not None
        and cached + cache_miss != prompt
    ):
        errors.append("cache hit + miss does not equal prompt_tokens")

    return {
        "valid": not errors,
        "errors": tuple(errors),
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": total,
        "cached_tokens": cached if cache_reported else None,
        "cache_miss_tokens": cache_miss if miss_reported else None,
        "cache_reported": cache_reported,
    }


def _extract_cached_tokens(usage):
    """兼容旧调用方：读取缓存命中 token；未报告时返回 0。"""
    record = _normalize_server_usage(usage)
    return int(record["cached_tokens"] or 0)


def _extract_cache_write_tokens(usage):
    if usage is None:
        return None
    details = _usage_field(usage, "prompt_tokens_details")
    for raw in (
        _usage_field(details, "cache_creation_tokens"),
        _usage_field(usage, "cache_write_tokens"),
        _usage_field(usage, "cache_creation_input_tokens"),
    ):
        if raw is _USAGE_FIELD_MISSING or raw is None:
            continue
        errors = []
        value = _optional_nonnegative_int(raw, "cache_write_tokens", errors)
        if errors or value is None:
            logger.debug("忽略非法的缓存写入量字段（按未报告处理）")
            return None
        return value
    return None


def _persist_cache_request_diagnostic(request_details, usage):
    if not request_details:
        logger.warning("缓存请求诊断缺少请求形状，已跳过持久化")
        return
    if usage is None:
        usage_record = {
            "valid": False,
            "errors": ("usage missing",),
            "prompt_tokens": None,
            "cached_tokens": None,
            "cache_miss_tokens": None,
            "cache_reported": False,
        }
    else:
        usage_record = _normalize_server_usage(usage)
    diagnostic = dict(request_details)
    diagnostic.update({
        "prompt_tokens": usage_record["prompt_tokens"],
        "cached_tokens": usage_record["cached_tokens"],
        "cache_miss_tokens": usage_record["cache_miss_tokens"],
        "cache_reported": usage_record["cache_reported"],
        "usage_valid": usage_record["valid"],
        "usage_errors": tuple(usage_record["errors"]),
    })
    diagnostic["cache_write_tokens"] = _extract_cache_write_tokens(usage)
    try:
        from core import app_context
        manager = app_context.get_manager()
        if manager is not None:
            manager.add_cache_request_diagnostic(diagnostic)
    except Exception as exc:
        logger.warning("缓存请求诊断持久化失败: %s", exc)


def _account_server_usage(
    usage,
    *,
    model_name,
    api_base,
    session_id,
    cache_scope,
    invalidation_reason,
):
    """校验并一次性记账最终 usage；无效记录绝不进入正式统计。"""
    record = _normalize_server_usage(usage)
    if not record["valid"]:
        reason = "usage 不一致: " + "; ".join(record["errors"])
        if str(cache_scope or "main") == "main":
            _mark_cache_usage_unavailable(
                session_id, model_name, api_base, cache_scope, reason
            )
        logger.warning(
            "拒绝 token 记账 model=%s api_base=%s session=%s scope=%s errors=%s raw=%r",
            model_name,
            api_base,
            session_id,
            cache_scope,
            record["errors"],
            usage,
        )
        return None

    prompt_tokens = record["prompt_tokens"]
    completion_tokens = record["completion_tokens"]
    total_tokens = record["total_tokens"]
    cached_tokens = record["cached_tokens"]
    cache_reported = record["cache_reported"]
    main_scope = str(cache_scope or "main") == "main"

    # Gemini 续传会把先前输出再计作输入。累计计费看所有段，窗口只看最后一段。
    window = getattr(usage, "window_usage", None)
    window_total = window.total_tokens if window is not None else total_tokens
    window_prompt = window.prompt_tokens if window is not None else prompt_tokens
    window_cached = window.prompt_cache_hit_tokens if window is not None else cached_tokens
    with token_usage_lock:
        session_token_usage["cumulative_total"] += total_tokens
        session_token_usage["cumulative_prompt"] += prompt_tokens
        session_token_usage["cumulative_completion"] += completion_tokens
        if cache_reported:
            session_token_usage["cumulative_cached"] += cached_tokens
            session_token_usage["cumulative_cache_prompt"] += prompt_tokens
        if main_scope:
            session_token_usage["latest_total"] = window_total
            session_token_usage["latest_prompt"] = window_prompt
            session_token_usage["latest_cached"] = window_cached or 0
            sid = str(session_id or "").strip()
            if sid:
                _session_window_usage[sid] = {
                    "latest_total": int(window_total or 0),
                    "latest_prompt": int(window_prompt or 0),
                    "latest_cached": int(window_cached or 0),
                }

    if main_scope:
        if cache_reported:
            _record_cache_usage(
                session_id,
                cache_scope,
                prompt_tokens,
                cached_tokens,
                invalidation_reason,
                model_name,
                api_base,
            )
        else:
            _mark_cache_usage_unavailable(
                session_id,
                model_name,
                api_base,
                cache_scope,
                "服务端未报告缓存 token 明细",
            )

    # llm-first 解析：core.llm 保留兼容入口，测试/外部调用方 patch
    # core.llm._persist_token_usage 必须生效；解析失败回落本模块实现。
    persist = None
    try:
        import core.llm as _llm
        persist = getattr(_llm, "_persist_token_usage", None)
    except Exception:
        persist = None
    if persist is None:
        persist = _persist_token_usage
    persist_kwargs = {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "cached_tokens": cached_tokens,
        "total_tokens": total_tokens,
        "session_id": session_id,
        "api_base": api_base,
        "cache_scope": cache_scope,
    }
    cache_write_tokens = _extract_cache_write_tokens(usage)
    if cache_write_tokens is not None:
        persist_kwargs["cache_write_tokens"] = cache_write_tokens
    persist(model_name, **persist_kwargs)

    listener = _token_usage_listener
    if listener is not None:
        try:
            listener()
        except Exception:
            logger.debug("token_usage 监听器执行失败", exc_info=True)
    return record

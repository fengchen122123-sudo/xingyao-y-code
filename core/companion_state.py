"""星瑶的「她的小日子」时间感状态。

只存短摘要与时间戳（约 1KB），默认关闭：文件不存在即视为关闭，关闭时零读写。
所有写入复用 identity_store 的原子写与安全路径，异常一律不向上抛。
"""

from __future__ import annotations

import json
import logging
import re
import threading
from datetime import date, datetime, timedelta

logger = logging.getLogger("ycode.companion")

STATE_VERSION = 1
MAX_FILE_BYTES = 8 * 1024
MAX_SESSION_CHARS = 60
MAX_WORKDIR_CHARS = 200
MAX_MILESTONES = 12
MILESTONES = (1, 7, 30, 100, 365, 1000)
GAP_JUST_SECONDS = 30 * 60

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_io_lock = threading.RLock()


def _store():
    from core import identity_store

    return identity_store


def _state_path():
    try:
        path = _store().safe_data_path("self", "companion.json")
        if path is not None:
            return path
    except Exception as exc:
        logger.debug("解析 companion.json 路径失败：%s", exc)
    return None


def _redact(text: str) -> str:
    try:
        from core.decision_gateway import redact_sensitive

        return redact_sensitive(text)
    except Exception:
        return text


def _clip(value, limit: int) -> str:
    text = "" if value is None else str(value)
    text = re.sub(r"\s+", " ", text).strip()
    return _redact(text)[:limit]


def _to_int(value, default: int = 0) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return default


def _valid_date(value) -> str:
    text = str(value or "").strip()
    if not _DATE_RE.match(text):
        return ""
    try:
        date.fromisoformat(text)
    except ValueError:
        return ""
    return text


def _default_state() -> dict:
    return {
        "version": STATE_VERSION,
        "enabled": False,
        "first_met": "",
        "last_seen_at": 0.0,
        "last_session": "",
        "last_workdir": "",
        "streak": 0,
        "streak_last_day": "",
        "milestones_seen": [],
        "turns_seen": 0,
        "daily_calls": {"date": "", "propose": 0, "advance": 0},
    }


def _normalize_state(data) -> dict:
    state = _default_state()
    if not isinstance(data, dict):
        return state
    state["enabled"] = bool(data.get("enabled"))
    state["first_met"] = _valid_date(data.get("first_met"))
    try:
        last_seen = float(data.get("last_seen_at") or 0)
    except (TypeError, ValueError):
        last_seen = 0.0
    state["last_seen_at"] = last_seen if last_seen > 0 else 0.0
    state["last_session"] = _clip(data.get("last_session"), MAX_SESSION_CHARS)
    state["last_workdir"] = _clip(data.get("last_workdir"), MAX_WORKDIR_CHARS)
    state["streak"] = _to_int(data.get("streak"))
    state["streak_last_day"] = _valid_date(data.get("streak_last_day"))
    seen = data.get("milestones_seen")
    if isinstance(seen, (list, tuple)):
        items: list[str] = []
        for item in seen:
            text = str(item or "").strip()
            if text.isdigit() and text not in items:
                items.append(text)
        state["milestones_seen"] = items[:MAX_MILESTONES]
    state["turns_seen"] = _to_int(data.get("turns_seen"))
    calls = data.get("daily_calls")
    if isinstance(calls, dict):
        state["daily_calls"] = {
            "date": _valid_date(calls.get("date")),
            "propose": _to_int(calls.get("propose")),
            "advance": _to_int(calls.get("advance")),
        }
    return state


def _read_state_unlocked() -> dict:
    path = _state_path()
    if path is None:
        return _default_state()
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return _default_state()
    except Exception as exc:
        logger.debug("读取 companion.json 失败，回落默认值：%s", exc)
        return _default_state()
    if not raw.strip():
        return _default_state()
    try:
        data = json.loads(raw)
    except Exception as exc:
        logger.debug("解析 companion.json 失败，回落默认值：%s", exc)
        return _default_state()
    return _normalize_state(data)


def _write_state_unlocked(state: dict) -> bool:
    path = _state_path()
    if path is None:
        return False
    try:
        text = json.dumps(state, ensure_ascii=False, indent=2)
        if len(text.encode("utf-8")) > MAX_FILE_BYTES:
            logger.debug("companion.json 超过上限，放弃写入")
            return False
        return bool(_store().write_text_atomic(path, text))
    except Exception as exc:
        logger.debug("写入 companion.json 失败：%s", exc)
        return False


def phase_label(hour: int) -> str:
    hour = int(hour) % 24
    if hour < 5:
        return "凌晨"
    if hour < 8:
        return "清晨"
    if hour < 11:
        return "上午"
    if hour < 13:
        return "中午"
    if hour < 17:
        return "下午"
    if hour < 19:
        return "傍晚"
    if hour < 23:
        return "晚上"
    return "深夜"


def _format_duration(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    if seconds < 60:
        return "不到 1 分钟"
    minutes = int(seconds // 60)
    if minutes < 60:
        return f"{minutes} 分钟"
    hours = minutes // 60
    if hours < 24:
        rest = minutes % 60
        return f"{hours} 小时 {rest} 分钟" if rest else f"{hours} 小时"
    days = hours // 24
    rest_hours = hours % 24
    return f"{days} 天 {rest_hours} 小时" if rest_hours else f"{days} 天"


def _gap_bucket(gap_seconds: float, last_day: date, today: date) -> str:
    if gap_seconds < GAP_JUST_SECONDS:
        return "just"
    days = (today - last_day).days
    if days <= 0:
        return "today"
    if days == 1:
        return "yesterday"
    if days <= 6:
        return "days"
    if days <= 29:
        return "week"
    return "long"


def _format_last_seen(last_dt: datetime, now: datetime) -> str:
    if last_dt.year == now.year:
        return f"{last_dt.month} 月 {last_dt.day} 日 {last_dt.strftime('%H:%M')}"
    return f"{last_dt.year} 年 {last_dt.month} 月 {last_dt.day} 日 {last_dt.strftime('%H:%M')}"


def _snapshot(state: dict, now: datetime) -> dict:
    today = now.date()
    first_met = state.get("first_met") or ""
    days_known = 1
    if first_met:
        try:
            days_known = max(1, (today - date.fromisoformat(first_met)).days + 1)
        except Exception:
            days_known = 1

    last_seen = float(state.get("last_seen_at") or 0)
    last_dt = None
    if last_seen > 0:
        try:
            last_dt = datetime.fromtimestamp(last_seen)
        except Exception:
            last_dt = None

    gap_seconds = None
    gap_bucket = "none"
    gap_text = ""
    gap_phrase = ""
    if last_dt is not None:
        gap_seconds = max(0.0, (now - last_dt).total_seconds())
        gap_bucket = _gap_bucket(gap_seconds, last_dt.date(), today)
        gap_text = _format_duration(gap_seconds)
        gap_phrase = "你刚离开一会儿" if gap_bucket == "just" else f"你离开了 {gap_text}"

    today_iso = today.isoformat()
    yesterday_iso = (today - timedelta(days=1)).isoformat()
    streak_last_day = state.get("streak_last_day") or ""
    if streak_last_day == today_iso:
        streak = max(1, int(state.get("streak") or 0))
    elif streak_last_day == yesterday_iso:
        streak = max(1, int(state.get("streak") or 0) + 1)
    else:
        streak = 1

    seen = set(state.get("milestones_seen") or [])
    milestone = (
        days_known
        if days_known in MILESTONES and str(days_known) not in seen
        else 0
    )

    return {
        "now_text": now.strftime("%Y-%m-%d %H:%M"),
        "phase": phase_label(now.hour),
        "days_known": days_known,
        "gap_seconds": gap_seconds,
        "gap_bucket": gap_bucket,
        "gap_text": gap_text,
        "gap_phrase": gap_phrase,
        "streak": streak,
        "milestone": milestone,
        "last_session": state.get("last_session") or "",
        "last_session_at_text": _format_last_seen(last_dt, now) if last_dt else "",
        "last_workdir": state.get("last_workdir") or "",
        "turns_seen": int(state.get("turns_seen") or 0),
    }


def get_state() -> dict:
    with _io_lock:
        return _read_state_unlocked()


def is_enabled() -> bool:
    with _io_lock:
        return bool(_read_state_unlocked().get("enabled"))


def set_enabled(enabled, now=None) -> dict:
    now = now or datetime.now()
    with _io_lock:
        state = _read_state_unlocked()
        state["enabled"] = bool(enabled)
        if state["enabled"] and not state["first_met"]:
            state["first_met"] = now.date().isoformat()
        _write_state_unlocked(state)
        return state


def get_snapshot(now=None) -> dict:
    now = now or datetime.now()
    with _io_lock:
        return _snapshot(_read_state_unlocked(), now)


def begin_turn(session_name: str = "", workdir: str = "", now=None):
    """开关开启时：先用旧状态算本轮快照，再更新 last_seen / streak。

    返回本轮【此刻】用的快照；关闭或异常返回 None（关闭时零读写）。
    """
    now = now or datetime.now()
    with _io_lock:
        state = _read_state_unlocked()
        if not state.get("enabled"):
            return None
        snapshot = _snapshot(state, now)
        today_iso = now.date().isoformat()
        yesterday_iso = (now.date() - timedelta(days=1)).isoformat()
        streak_last_day = state.get("streak_last_day") or ""
        if streak_last_day == today_iso:
            streak = max(1, int(state.get("streak") or 0))
        elif streak_last_day == yesterday_iso:
            streak = max(1, int(state.get("streak") or 0) + 1)
        else:
            streak = 1
        state["streak"] = streak
        state["streak_last_day"] = today_iso
        state["last_seen_at"] = now.timestamp()
        state["last_session"] = _clip(session_name, MAX_SESSION_CHARS)
        state["last_workdir"] = _clip(workdir, MAX_WORKDIR_CHARS)
        state["turns_seen"] = int(state.get("turns_seen") or 0) + 1
        if not state.get("first_met"):
            state["first_met"] = today_iso
        milestone = int(snapshot.get("milestone") or 0)
        if milestone > 0:
            seen = list(state.get("milestones_seen") or [])
            token = str(milestone)
            if token not in seen:
                seen.append(token)
            state["milestones_seen"] = seen[:MAX_MILESTONES]
        _write_state_unlocked(state)
        snapshot["streak"] = streak
        return snapshot


def clear(now=None) -> bool:
    """清空时间感记录（认识天数从今天重新开始）；从未启用时不产生文件。"""
    now = now or datetime.now()
    with _io_lock:
        state = _read_state_unlocked()
        if not state.get("enabled"):
            return True
        fresh = _default_state()
        fresh["enabled"] = True
        fresh["first_met"] = now.date().isoformat()
        return _write_state_unlocked(fresh)


def consume_call(kind: str, limit: int, now=None) -> bool:
    """每天有上限的模型调用计数（propose / advance）；未启用或超限返回 False。"""
    if kind not in ("propose", "advance") or limit <= 0:
        return False
    now = now or datetime.now()
    today_iso = now.date().isoformat()
    with _io_lock:
        state = _read_state_unlocked()
        if not state.get("enabled"):
            return False
        calls = state.get("daily_calls") or {}
        if calls.get("date") != today_iso:
            calls = {"date": today_iso, "propose": 0, "advance": 0}
        if _to_int(calls.get(kind)) >= limit:
            return False
        calls[kind] = _to_int(calls.get(kind)) + 1
        state["daily_calls"] = calls
        _write_state_unlocked(state)
        return True


def calls_used(kind: str, now=None) -> int:
    if kind not in ("propose", "advance"):
        return 0
    now = now or datetime.now()
    with _io_lock:
        state = _read_state_unlocked()
        calls = state.get("daily_calls") or {}
        if calls.get("date") != now.date().isoformat():
            return 0
        return _to_int(calls.get(kind))

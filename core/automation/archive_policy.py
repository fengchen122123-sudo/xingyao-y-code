"""Deterministic archive cutoff, eligibility checks, and bounded JSON paging."""

from __future__ import annotations

import base64
import json
from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any

ARCHIVE_POLICY_KIND = "archive_expired_sessions"
ARCHIVE_SCOPES = ("visible_page", "all")
_TS_FORMAT = "%Y-%m-%d %H:%M:%S"


def _to_local_naive(dt: datetime) -> datetime:
    if dt.tzinfo is not None:
        return dt.astimezone().replace(tzinfo=None)
    return dt


def parse_timestamp(raw: object) -> datetime | None:
    """Parse a DB/local timestamp strictly; return None if invalid."""
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text.replace(" ", "T", 1) if " " in text and "T" not in text else text)
    except ValueError:
        return None
    return _to_local_naive(dt)


def archive_cutoff(started_at: datetime, *, days: int) -> str:
    """Compute local naive cutoff timestamp from execution started_at."""
    if not isinstance(started_at, datetime):
        raise ValueError("started_at must be a datetime instance")
    if isinstance(days, bool) or not isinstance(days, int) or days < 1:
        raise ValueError("days must be a positive integer")
    local_started = _to_local_naive(started_at)
    cutoff_dt = local_started - timedelta(days=days)
    return cutoff_dt.strftime(_TS_FORMAT)


def is_eligible(row: Mapping[str, Any], *, current: str, cutoff: str) -> bool:
    """Strictly decide whether a session row is eligible for expiration archive."""
    if not isinstance(row, Mapping):
        return False
    current_name = str(current or "").strip() if isinstance(current, str) else ""
    if not current_name:
        return False
    cutoff_dt = parse_timestamp(cutoff)
    if cutoff_dt is None:
        return False
    name = row.get("name")
    if name is None:
        name = row.get("session_name")
    if not isinstance(name, str) or not name.strip() or name.strip() == current_name:
        return False
    archived = row.get("archived")
    if type(archived) is not bool or archived:
        return False
    if row.get("archived_at"):
        return False
    updated_dt = parse_timestamp(row.get("updated_at"))
    if updated_dt is None:
        return False
    return updated_dt < cutoff_dt


def normalize_archive_policy(raw: object) -> tuple[dict[str, Any] | None, list[str]]:
    """Validate and normalize optional structured archive_policy config."""
    if raw is None or raw == "":
        return None, []
    if not isinstance(raw, Mapping):
        return None, ["内置归档策略必须是对象"]
    errors: list[str] = []
    kind = str(raw.get("kind") or ARCHIVE_POLICY_KIND).strip()
    if kind != ARCHIVE_POLICY_KIND:
        errors.append(f"不支持的内置归档类型: {kind}")
    days = raw.get("days", 3)
    if isinstance(days, bool) or not isinstance(days, int) or days < 1 or days > 3650:
        errors.append("归档过期天数必须是 1 到 3650 之间的整数")
    scope = str(raw.get("scope") or "visible_page").strip()
    if scope not in ARCHIVE_SCOPES:
        errors.append("归档范围必须是 visible_page 或 all")
    confirmed = raw.get("confirmed", False)
    if type(confirmed) is not bool:
        errors.append("归档确认标志必须是布尔值")
    if errors:
        return None, errors
    return {
        "kind": ARCHIVE_POLICY_KIND,
        "days": int(days),
        "scope": scope,
        "confirmed": bool(confirmed),
    }, []


def encode_cursor(updated_at: str, session_id: int) -> str:
    """Encode a stable opaque keyset cursor (updated_at, id) without paths or SQL."""
    payload = json.dumps(
        {"u": str(updated_at or ""), "i": int(session_id)},
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def decode_cursor(cursor: str | None) -> tuple[str, int] | None:
    """Decode an opaque keyset cursor; return None when empty."""
    if cursor is None or not str(cursor).strip():
        return None
    raw = str(cursor).strip()
    padded = raw + "=" * (-len(raw) % 4)
    try:
        decoded = base64.urlsafe_b64decode(padded.encode("ascii"))
        obj = json.loads(decoded.decode("utf-8"))
    except Exception as exc:
        raise ValueError("invalid archive cursor") from exc
    if not isinstance(obj, dict):
        raise ValueError("invalid archive cursor")
    updated_at = obj.get("u")
    session_id = obj.get("i")
    if (
        not isinstance(updated_at, str)
        or parse_timestamp(updated_at) is None
        or isinstance(session_id, bool)
        or not isinstance(session_id, int)
        or session_id < 0
    ):
        raise ValueError("invalid archive cursor")
    return updated_at, session_id


def _session_item_cursor(row: Mapping[str, Any]) -> str:
    updated = str(row.get("updated_at") or "")
    row_id = row.get("id")
    if isinstance(row_id, int) and not isinstance(row_id, bool) and parse_timestamp(updated) is not None:
        return encode_cursor(updated, row_id)
    return base64.urlsafe_b64encode(updated.encode("utf-8")).decode("ascii").rstrip("=")


def encode_page(rows: list[dict], *, total: int, budget: int) -> str:
    """Serialize complete session objects within a strict character budget."""
    if isinstance(budget, bool) or not isinstance(budget, int) or budget < 120:
        raise ValueError("budget must be an integer >= 120")

    def _build(items: list[dict], *, truncated: bool, cursor: str) -> str:
        payload = {
            "ok": True,
            "count": len(items),
            "total": int(total),
            "truncated": bool(truncated),
            "next_cursor": cursor,
            "sessions": items,
        }
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))

    if not rows:
        raw = _build([], truncated=(total > 0), cursor="")
        if len(raw) <= budget:
            return raw
        raise ValueError("budget too small for empty page metadata")

    # Binary search largest prefix of complete objects whose full JSON fits budget
    lo, hi = 1, len(rows)
    best_k = 0
    best_raw = ""
    while lo <= hi:
        mid = (lo + hi) // 2
        subset = rows[:mid]
        is_truncated = mid < len(rows) or mid < int(total)
        cursor = _session_item_cursor(subset[-1]) if is_truncated else ""
        candidate = _build(subset, truncated=is_truncated, cursor=cursor)
        if len(candidate) <= budget:
            best_k = mid
            best_raw = candidate
            lo = mid + 1
        else:
            hi = mid - 1

    if best_k > 0:
        return best_raw

    err_payload = {
        "ok": False,
        "error": "budget_too_small_for_row",
        "count": 0,
        "total": int(total),
        "truncated": True,
        "next_cursor": "",
        "sessions": [],
    }
    raw_err = json.dumps(err_payload, ensure_ascii=False, separators=(",", ":"))
    if len(raw_err) <= budget:
        return raw_err
    return json.dumps(
        {"ok": False, "error": "budget_too_small_for_row"},
        ensure_ascii=False,
        separators=(",", ":"),
    )[:budget]

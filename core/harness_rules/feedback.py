"""Harness 规则客观反馈跟踪：把回合终态与 turn_undo 撤销关联到生效规则。

仅在进程内存中维护有界 ``turn_id -> active_rule_ids`` 映射（绝不写 Journal 正文）。
"""

from __future__ import annotations

import logging
import os
import threading
from collections import OrderedDict
from collections.abc import Iterable

from core.harness_rules import compiler, store

logger = logging.getLogger(__name__)

_MAX_TRACKED_TURNS = 256
_lock = threading.Lock()
_turn_rules: OrderedDict[str, dict] = OrderedDict()


def _rules_enabled() -> bool:
    try:
        from core import identity_store

        return bool(identity_store.get_growth_settings().get("rules_enabled", True))
    except Exception:
        return True


def _append_retire_changelog(retired_rules: list[dict]) -> None:
    if not retired_rules:
        return
    try:
        from core import identity_store

        for rule in retired_rules:
            rid = str(rule.get("id") or "")[:6]
            must = str(rule.get("must") or "")[:60]
            reason = str(rule.get("retire_reason") or "auto_fp_threshold")
            identity_store.append_changelog(
                "rule", f"规则 [{rid}] 因误报触发自动退役（{reason}）：{must}"
            )
    except Exception as exc:
        logger.debug("写入规则自动退役 changelog 失败：%s", exc)


def collect_active_rule_ids_for_turn(workdir: str = "") -> tuple[str, ...]:
    """只读收集本回合生效的 active 规则 ID（全局 ≤6 + 目录匹配 ≤5，零副作用）。"""
    try:
        if not _rules_enabled():
            return ()
        if not os.path.exists(store.db_path()):
            return ()
        active = store.list_rules("active")
        if not active:
            return ()
        ordered = sorted(
            (r for r in active if isinstance(r, dict) and r.get("id")),
            key=lambda r: str(r.get("id") or ""),
        )
        ids: list[str] = []
        global_count = 0
        scoped_count = 0
        norm_workdir = str(workdir or "").strip().replace("\\", "/").lower().rstrip("/")
        for rule in ordered:
            rid = str(rule.get("id") or "").strip()
            if not rid:
                continue
            scope_raw = str(rule.get("scope") or "").strip()
            if not scope_raw or scope_raw.lower() == compiler.GLOBAL_SCOPE:
                if global_count < compiler.MAX_ACTIVE_GLOBAL_RULES:
                    ids.append(rid)
                    global_count += 1
            elif norm_workdir:
                norm_scope = scope_raw.replace("\\", "/").lower().rstrip("/")
                if norm_scope and norm_scope in norm_workdir:
                    if scoped_count < compiler.MAX_ACTIVE_SCOPED_RULES:
                        ids.append(rid)
                        scoped_count += 1
        return tuple(ids)
    except Exception as exc:
        logger.debug("collect_active_rule_ids_for_turn failed: %s", exc)
        return ()


def record_turn_active_rules(turn_id: str, rule_ids: Iterable[str]) -> None:
    """登记某个回合生效的规则 ID 集合。"""
    tid = str(turn_id or "").strip()
    if not tid:
        return
    cleaned = tuple(
        dict.fromkeys(str(rid).strip() for rid in (rule_ids or ()) if str(rid).strip())
    )
    if not cleaned:
        return
    with _lock:
        _turn_rules[tid] = {
            "rule_ids": cleaned,
            "outcome_recorded": False,
            "undo_recorded": False,
        }
        _turn_rules.move_to_end(tid)
        while len(_turn_rules) > _MAX_TRACKED_TURNS:
            _turn_rules.popitem(last=False)


def record_turn_outcome(turn_id: str, *, success: bool) -> list[dict]:
    """回合终态结算：每个 turn_id 只记一次；失败时检查自动退役。"""
    tid = str(turn_id or "").strip()
    if not tid:
        return []
    with _lock:
        entry = _turn_rules.get(tid)
        if not entry or entry.get("outcome_recorded"):
            return []
        entry["outcome_recorded"] = True
        rule_ids = tuple(entry.get("rule_ids") or ())
    retired: list[dict] = []
    for rid in rule_ids:
        store.bump_hit(rid, false_positive=not success)
        if not success:
            retired.extend(store.evaluate_auto_retire(rid))
    _append_retire_changelog(retired)
    return retired


def record_turn_undo_feedback(turn_id: str) -> list[dict]:
    """用户撤销某个回合时追记一次负反馈（防重复追记）并检查自动退役。"""
    tid = str(turn_id or "").strip()
    if not tid:
        return []
    with _lock:
        entry = _turn_rules.get(tid)
        if not entry or entry.get("undo_recorded"):
            return []
        entry["undo_recorded"] = True
        rule_ids = tuple(entry.get("rule_ids") or ())
    retired: list[dict] = []
    for rid in rule_ids:
        store.bump_hit(rid, false_positive=True)
        retired.extend(store.evaluate_auto_retire(rid))
    _append_retire_changelog(retired)
    return retired


def clear_tracked_turns() -> None:
    """清理内存跟踪表（仅供测试隔离使用）。"""
    with _lock:
        _turn_rules.clear()

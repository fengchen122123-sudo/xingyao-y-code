"""RSI 客观反馈：把回合终态与 turn_undo 撤销归因到该回合实际注入的规则与经验。

归因记录落在规则库（``turn_attribution`` 表），重启后撤销旧回合仍能追记。
只存回合 ID、规则 ID、经验 slug 与终态，绝不写对话正文。
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Iterable

from core.harness_rules import compiler, store

logger = logging.getLogger(__name__)

_LESSON_LINE_RE = re.compile(r"^- \[([A-Za-z0-9][A-Za-z0-9._-]{0,63})\] ", re.MULTILINE)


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
        for rule in ordered:
            rid = str(rule.get("id") or "").strip()
            if not rid:
                continue
            scope_raw = str(rule.get("scope") or "").strip()
            if not scope_raw or scope_raw.lower() == compiler.GLOBAL_SCOPE:
                if global_count < compiler.MAX_ACTIVE_GLOBAL_RULES:
                    ids.append(rid)
                    global_count += 1
            elif compiler.scope_matches(scope_raw, workdir):
                if scoped_count < compiler.MAX_ACTIVE_SCOPED_RULES:
                    ids.append(rid)
                    scoped_count += 1
        return tuple(ids)
    except Exception as exc:
        logger.debug("collect_active_rule_ids_for_turn failed: %s", exc)
        return ()


def _content_text(message: dict) -> str:
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            str(block.get("text") or "") for block in content if isinstance(block, dict)
        )
    return ""


def register_turn(turn_id: str, messages: list, workdir: str = "") -> None:
    """按最终请求消息登记本回合真正注入的规则与经验。

    以消息内容为准而非规则库现状：全局规则在会话首轮冻结，会话中途才启用的
    规则并未进入本会话提示词，不应为它的结果负责。历史 user 消息里残留着往轮
    的上下文后缀，因此 user 侧只看最后一条。
    """
    try:
        if not str(turn_id or "").strip():
            return
        system_text = "\n".join(
            _content_text(m) for m in messages if isinstance(m, dict) and m.get("role") == "system"
        )
        last_user_text = next(
            (
                _content_text(m)
                for m in reversed(messages)
                if isinstance(m, dict) and m.get("role") == "user"
            ),
            "",
        )
        prompt_text = f"{system_text}\n{last_user_text}"
        rule_ids = [
            rid
            for rid in collect_active_rule_ids_for_turn(workdir)
            if f"[R-{rid[:compiler.ID_PREFIX_LEN]}]" in prompt_text
        ]

        from core.lesson_recall import RECALL_HEADER

        slugs: list[str] = []
        _, found, recalled = last_user_text.rpartition(RECALL_HEADER)
        if found:
            # 召回块是连续的列表行，遇到空行即结束
            slugs = _LESSON_LINE_RE.findall(recalled.split("\n\n", 1)[0])
        store.record_attribution(turn_id, rule_ids, slugs)
    except Exception:
        logger.warning("RSI 回合归因登记失败（已忽略）", exc_info=True)


def record_turn_active_rules(turn_id: str, rule_ids: Iterable[str]) -> None:
    """登记某个回合生效的规则 ID 集合。"""
    store.record_attribution(turn_id, rule_ids)


def _retire_harmful(rule_ids: Iterable[str]) -> list[dict]:
    retired: list[dict] = []
    for rid in rule_ids:
        retired.extend(store.evaluate_auto_retire(rid))
    _append_retire_changelog(retired)
    return retired


def record_turn_outcome(turn_id: str, outcome: str) -> list[dict]:
    """回合终态结算（success / failed / neutral），每回合只计一次。"""
    return _retire_harmful(store.settle_attribution(turn_id, outcome))


def record_turn_undo_feedback(turn_id: str) -> list[dict]:
    """用户撤销某个回合时改判为负反馈（幂等）并检查自动退役。"""
    return _retire_harmful(store.settle_attribution(turn_id, undone=True))


def clear_tracked_turns() -> None:
    """清理归因记录（仅供测试与离线评测隔离使用）。"""
    store.clear_attribution()

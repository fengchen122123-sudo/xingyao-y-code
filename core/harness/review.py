"""T10 独立只读验收判定与有界修复模块（受 harness_experiments.independent_review 门控）。"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from core.harness.experiments import is_experiment_enabled

MAX_REVIEW_REPAIR_RETRIES = 1
VALID_VERDICTS = frozenset({"accepted", "incomplete", "failed"})
_NON_REPAIRABLE_CHECK_STATES = frozenset({"blocked", "cancelled", "rejected", "unverified"})


@dataclass(frozen=True)
class ReviewVerdict:
    verdict: str
    checked_items: tuple[str, ...] = ()
    evidence_refs: tuple[str, ...] = ()
    actionable_suggestions: tuple[str, ...] = ()
    reviewed: bool = True
    stale: bool = False
    reason: str = ""


def review_tool_allowlist() -> frozenset[str]:
    """返回只读复核角色的工具白名单（严禁写入与递归派发）。"""
    from core.tools import default_subagent_allowed_tools

    allowed = default_subagent_allowed_tools("review")
    return frozenset(allowed) if allowed is not None else frozenset()


def review_action(
    check_state: str,
    verdict: str,
    *,
    retries: int,
    has_evidence: bool = True,
    review_revision: int | None = None,
    current_revision: int | None = None,
) -> str:
    """结合客观检查状态、复核结论与重试次数给出有界动作：accept / repair / report。"""
    normalized_check = str(check_state or "unverified").strip().lower()
    normalized_verdict = str(verdict or "incomplete").strip().lower()

    if (
        review_revision is not None
        and current_revision is not None
        and int(review_revision) < int(current_revision)
    ):
        return "report"

    if normalized_check in _NON_REPAIRABLE_CHECK_STATES:
        return "report"

    if normalized_check == "failed":
        return "repair" if int(retries) < MAX_REVIEW_REPAIR_RETRIES else "report"

    if normalized_check == "passed":
        if normalized_verdict == "accepted":
            return "accept"
        if normalized_verdict in {"incomplete", "failed"}:
            if not has_evidence:
                return "report"
            return "repair" if int(retries) < MAX_REVIEW_REPAIR_RETRIES else "report"
        return "report"

    return "report"


def should_trigger_independent_review(
    *,
    changed_files: Sequence[str] = (),
    is_ui_task: bool = False,
    opted_in: bool = False,
    cfg: Mapping[str, Any] | None = None,
) -> bool:
    """仅在实验开启、任务显式入选，且属于跨文件或 UI 任务时触发独立复核。"""
    if not is_experiment_enabled("independent_review", cfg):
        return False
    if not opted_in:
        return False
    unique_files = {str(p).strip() for p in (changed_files or ()) if str(p).strip()}
    return len(unique_files) >= 2 or bool(is_ui_task)


def build_review_packet(
    *,
    goal: str,
    allowed_scope: Sequence[str] = (),
    diff_summary: str = "",
    evidence_refs: Sequence[str] = (),
    failing_items: Sequence[str] = (),
    revision: int = 0,
    max_diff_chars: int = 2400,
) -> dict[str, Any]:
    """构造传给独立只读复核者的结构化摘要包（禁止授予写权限）。"""
    diff_text = str(diff_summary or "").strip()
    if max_diff_chars > 0 and len(diff_text) > max_diff_chars:
        diff_text = diff_text[: max_diff_chars - 3].rstrip() + "..."
    return {
        "goal": str(goal or "").strip()[:600],
        "allowed_scope": tuple(str(x).strip() for x in (allowed_scope or ()) if str(x).strip())[:32],
        "diff_summary": diff_text,
        "evidence_refs": tuple(str(x).strip() for x in (evidence_refs or ()) if str(x).strip())[:32],
        "failing_items": tuple(str(x).strip() for x in (failing_items or ()) if str(x).strip())[:24],
        "revision": int(revision),
        "read_only": True,
    }


def _str_tuple(raw: Any, limit: int = 16) -> tuple[str, ...]:
    if not isinstance(raw, (list, tuple)):
        return ()
    return tuple(str(x).strip() for x in raw if str(x).strip())[:limit]


def parse_review_result(
    raw: str | Mapping[str, Any] | None,
    *,
    expected_revision: int = 0,
    actual_revision: int = 0,
) -> ReviewVerdict:
    """解析复核输出；模型异常或不可解析时降级为 unreviewed 确定性结果。"""
    stale = int(expected_revision) < int(actual_revision)
    if raw is None:
        return ReviewVerdict(verdict="incomplete", reviewed=False, stale=stale, reason="review_unavailable")

    data: Mapping[str, Any] | None = None
    if isinstance(raw, Mapping):
        data = raw
    else:
        text = str(raw or "").strip()
        if not text:
            return ReviewVerdict(verdict="incomplete", reviewed=False, stale=stale, reason="empty_review")
        try:
            loaded = json.loads(text)
            if isinstance(loaded, Mapping):
                data = loaded
        except Exception:
            data = None

    if data is None:
        return ReviewVerdict(verdict="incomplete", reviewed=False, stale=stale, reason="unstructured_review")

    verdict = str(data.get("verdict") or "incomplete").strip().lower()
    if verdict not in VALID_VERDICTS:
        return ReviewVerdict(verdict="incomplete", reviewed=False, stale=stale, reason="invalid_verdict")

    return ReviewVerdict(
        verdict=verdict,
        checked_items=_str_tuple(data.get("checked_items")),
        evidence_refs=_str_tuple(data.get("evidence_refs")),
        actionable_suggestions=_str_tuple(data.get("actionable_suggestions")),
        reviewed=True,
        stale=stale,
        reason=str(data.get("reason") or "").strip(),
    )


def evaluate_review_outcome(
    *,
    check_state: str,
    verdict: ReviewVerdict,
    retries: int = 0,
) -> dict[str, Any]:
    """输出独立复核终态结构，客观检查失败或受阻绝不允许被覆盖。"""
    has_evidence = bool(verdict.evidence_refs)
    rev_arg = 0 if verdict.stale else 1
    cur_arg = 1
    action = review_action(
        check_state,
        verdict.verdict,
        retries=retries,
        has_evidence=has_evidence,
        review_revision=rev_arg,
        current_revision=cur_arg,
    )
    state_lower = str(check_state).lower()
    if action == "accept":
        final_verdict = verdict.verdict
    elif state_lower == "failed":
        final_verdict = "failed"
    elif state_lower in {"blocked", "cancelled", "timed_out"}:
        final_verdict = state_lower
    elif verdict.verdict == "accepted":
        final_verdict = "unverified"
    else:
        final_verdict = verdict.verdict
    return {
        "action": action,
        "verdict": final_verdict,
        "checked_items": verdict.checked_items,
        "evidence_refs": verdict.evidence_refs,
        "actionable_suggestions": verdict.actionable_suggestions,
        "reviewed": bool(verdict.reviewed),
        "stale": bool(verdict.stale),
    }

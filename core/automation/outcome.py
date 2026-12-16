"""Separation between automation run completion status and business outcome."""

from __future__ import annotations

import json
import threading
from typing import Any

OUTCOME_VALUES = frozenset({
    "verified",
    "partial",
    "blocked",
    "failed",
    "unverified",
})


def _is_non_negative_int(value: Any) -> bool:
    return not isinstance(value, bool) and isinstance(value, int) and value >= 0


def assess_run(
    *,
    required: int,
    passed: int,
    blocked: int = 0,
    failed: int = 0,
) -> str:
    """Assess business outcome independently of Turn completion status."""
    if not (
        _is_non_negative_int(required)
        and _is_non_negative_int(passed)
        and _is_non_negative_int(blocked)
        and _is_non_negative_int(failed)
    ):
        return "unverified"
    if required == 0:
        return "unverified"
    if passed + blocked + failed > required:
        return "unverified"
    if passed == required and blocked == 0 and failed == 0:
        return "verified"
    if passed > 0:
        return "partial"
    if failed > 0:
        return "failed"
    if blocked > 0:
        return "blocked"
    return "unverified"


def format_run_completion_notice(
    *,
    task_name: str,
    final_status: str,
    outcome: str | None = None,
    error: str = "",
) -> str:
    """Format automation completion notice without inflating unverified runs."""
    if final_status == "error":
        return f"星轨自动化任务「{task_name}」运行失败：{error[:120]}"
    if final_status == "cancelled":
        return f"星轨自动化任务「{task_name}」运行已取消。"
    if final_status == "interrupted":
        return f"星轨自动化任务「{task_name}」运行已中断。"

    normalized = str(outcome or "").strip().lower()
    if normalized == "verified":
        return f"星轨自动化任务「{task_name}」验收通过。"
    if normalized == "partial":
        return f"星轨自动化任务「{task_name}」运行完成，仅部分验收项通过。"
    if normalized == "blocked":
        return f"星轨自动化任务「{task_name}」运行完成，关键验收受阻。"
    if normalized == "failed":
        return f"星轨自动化任务「{task_name}」运行完成，验收未通过。"
    return f"星轨自动化任务「{task_name}」运行完成（未设置自动验收）。"


class RunOutcomeCollector:
    """Thread-safe per-(run_id, turn_id) collector of declared check states."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._runs: dict[tuple[str, str], dict[str, Any]] = {}

    def begin_run(
        self,
        *,
        run_id: str,
        turn_id: str = "",
        required_checks: tuple[str, ...] = (),
    ) -> None:
        key = (str(run_id), str(turn_id or ""))
        ordered_checks = tuple(dict.fromkeys(str(item) for item in required_checks if item))
        with self._lock:
            self._runs[key] = {
                "required": ordered_checks,
                "states": {},
                "codes": {},
                "optional_errors": [],
                "extra": {},
            }

    def _entry_locked(self, run_id: str, turn_id: str) -> dict[str, Any] | None:
        key = (str(run_id), str(turn_id or ""))
        if key in self._runs:
            return self._runs[key]
        # Allow lookup by run_id when turn_id was bound after begin_run
        for (rid, _tid), entry in self._runs.items():
            if rid == str(run_id):
                return entry
        return None

    def record_check(
        self,
        run_id: str,
        turn_id: str,
        check_id: str,
        state: str,
        *,
        code: str = "",
    ) -> None:
        normalized_state = str(state or "").strip().lower()
        if normalized_state not in {"passed", "blocked", "failed", "unverified"}:
            normalized_state = "unverified"
        with self._lock:
            entry = self._entry_locked(run_id, turn_id)
            if entry is None:
                return
            if str(check_id) not in entry["required"]:
                return
            entry["states"][str(check_id)] = normalized_state
            if code:
                entry["codes"].setdefault(str(check_id), []).append(str(code))

    def record_optional_error(self, run_id: str, turn_id: str, code: str) -> None:
        with self._lock:
            entry = self._entry_locked(run_id, turn_id)
            if entry is None:
                return
            entry["optional_errors"].append(str(code))

    def set_metrics(self, run_id: str, turn_id: str, metrics: dict[str, Any]) -> None:
        """Attach bounded numeric/boolean/reason counters (no free-text content)."""
        allowed_keys = {
            "visible",
            "total",
            "matched",
            "archived",
            "skipped",
            "failed",
            "truncated",
            "reason",
            "scope",
        }
        clean = {k: v for k, v in dict(metrics).items() if k in allowed_keys}
        with self._lock:
            entry = self._entry_locked(run_id, turn_id)
            if entry is None:
                return
            entry["extra"].update(clean)

    def finalize(self, run_id: str, turn_id: str = "") -> dict[str, str]:
        with self._lock:
            key = (str(run_id), str(turn_id or ""))
            entry = self._runs.pop(key, None)
            if entry is None:
                for cand_key in list(self._runs.keys()):
                    if cand_key[0] == str(run_id):
                        entry = self._runs.pop(cand_key)
                        break

        if entry is None:
            summary = {"v": 1, "required": 0, "passed": 0, "reason": "no_acceptance_criteria"}
            return {
                "outcome": "unverified",
                "outcome_summary": json.dumps(summary, ensure_ascii=False, separators=(",", ":")),
            }

        required = entry["required"]
        states = entry["states"]
        passed = sum(1 for cid in required if states.get(cid) == "passed")
        blocked = sum(1 for cid in required if states.get(cid) == "blocked")
        failed = sum(1 for cid in required if states.get(cid) == "failed")
        outcome = assess_run(
            required=len(required),
            passed=passed,
            blocked=blocked,
            failed=failed,
        )
        summary: dict[str, Any] = {
            "v": 1,
            "required": len(required),
            "passed": passed,
        }
        if blocked:
            summary["blocked"] = blocked
        if failed:
            summary["failed"] = failed
        if len(required) == 0 and "reason" not in entry["extra"]:
            summary["reason"] = "no_acceptance_criteria"
        all_codes = sorted({c for codes in entry["codes"].values() for c in codes if c})
        if all_codes:
            summary["codes"] = all_codes[:5]
        if entry["optional_errors"]:
            summary["optional_errors"] = len(entry["optional_errors"])
        summary.update(entry["extra"])
        return {
            "outcome": outcome,
            "outcome_summary": json.dumps(summary, ensure_ascii=False, separators=(",", ":")),
        }


run_outcome_collector = RunOutcomeCollector()

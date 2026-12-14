from __future__ import annotations

import json
import re
from collections import deque
from dataclasses import dataclass


@dataclass(frozen=True)
class ProgressObservation:
    task_snapshots_sha256: str
    plan_snapshot_sha256: str
    tool_results_sha256: str
    mutation_committed: bool
    # 本步成功只读工具的读取签名（tool name + canonical arguments 哈希）。
    # 由观察方计算，guard 负责有界计数；签名仅存当前 Turn 内存，不写 Journal。
    read_signatures: tuple[str, ...] = ()


class TurnProgressGuard:
    MAX_STALLED_STEPS = 12
    # 每回合允许计为进展的新读取目标上限：超过后不再自动重置停滞计数，
    # 防止模型通过无限更换读取路径绕过熔断。真实进展（修改提交或状态哈希
    # 变化）会重置预算为满额。取值按真实调查回合校准：大型代码库的纯只读
    # 调查（读文件+搜索）单回合可涉及 20-40 个不同目标，预算必须留足余量，
    # 否则合法调查会在首次写入前被误杀。
    MAX_UNIQUE_READS = 48

    def __init__(self, max_unique_reads: int | None = None) -> None:
        self._max_unique_reads = self._resolve_read_budget(max_unique_reads)
        self._baseline: ProgressObservation | None = None
        self._stalled_steps = 0
        self._seen_reads: set[str] = set()

    @classmethod
    def _resolve_read_budget(cls, value: int | None) -> int:
        """把调用方传入的只读预算归一为合法正整数，非法值回落默认。

        交互回合（主 Agent）沿用 MAX_UNIQUE_READS；一次性子代理任务——尤其
        只读审查（逐章读正文 + 设定 + 追踪文件，且没有写工具可产生 mutation）
        ——读取目标数天然远超交互回合，必须由调用方显式放宽，否则合法审查会在
        收敛出结论前被误判为停滞并熔断（NoProgressError）。
        """
        if value is None:
            return cls.MAX_UNIQUE_READS
        try:
            budget = int(value)
        except (TypeError, ValueError):
            return cls.MAX_UNIQUE_READS
        return budget if budget > 0 else cls.MAX_UNIQUE_READS

    def observe(self, observation: ProgressObservation) -> bool:
        hash_changed = (
            self._baseline is not None
            and (
                observation.task_snapshots_sha256
                != self._baseline.task_snapshots_sha256
                or observation.plan_snapshot_sha256
                != self._baseline.plan_snapshot_sha256
                or observation.tool_results_sha256
                != self._baseline.tool_results_sha256
            )
        )
        progressed = observation.mutation_committed or hash_changed
        if progressed:
            self._seen_reads.clear()
        if observation.read_signatures:
            for signature in observation.read_signatures:
                if len(self._seen_reads) >= self._max_unique_reads:
                    break
                if signature not in self._seen_reads:
                    self._seen_reads.add(signature)
                    progressed = True
        if progressed:
            self._stalled_steps = 0
        else:
            self._stalled_steps += 1
        self._baseline = observation
        return progressed

    @property
    def stalled_steps(self) -> int:
        return self._stalled_steps

    def should_abort(self) -> bool:
        return self._stalled_steps >= self.MAX_STALLED_STEPS


_TIMESTAMP_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?Z?\b")
_TIME_ONLY_RE = re.compile(r"\b\d{2}:\d{2}:\d{2}(?:\.\d+)?\b")
_DURATION_RE = re.compile(r"\b\d+(?:\.\d+)?\s*(?:ms|s|sec|secs|seconds)\b", re.IGNORECASE)
_TEMP_PATH_RE = re.compile(
    r"(?:[A-Za-z]:)?(?:[\\/][^\\/\s]+)*[\\/](?:pytest-of-[^\\/\s]+|pytest-\d+|tmp[A-Za-z0-9_-]{4,})[\\/][^\s:)]*",
    re.IGNORECASE,
)
_HEX_ADDR_RE = re.compile(r"\b0x[0-9a-fA-F]{4,}\b")
_FAILURE_ID_RE = re.compile(r"(?:^|\s)(?:FAILED|FAIL)\s+([^\s:]+(?:::[^\s]+)?)")


def extract_failure_set(error_text: str) -> frozenset[str]:
    """Extract failing test/case identifiers from an error snippet."""
    found = {
        match.group(1).strip()
        for match in _FAILURE_ID_RE.finditer(str(error_text or ""))
        if match.group(1).strip()
    }
    return frozenset(found)


def normalize_failure_signature(
    tool_name: str,
    args_text: str,
    error_text: str,
) -> tuple[str, str]:
    """Build an in-memory failure signature stripping timing/temp-path jitter."""
    family = str(tool_name or "tool").strip() or "tool"
    if family == "execute_command":
        cmd = ""
        try:
            parsed = json.loads(args_text or "{}")
            if isinstance(parsed, dict):
                cmd = str(parsed.get("command") or "").strip()
        except Exception:
            cmd = str(args_text or "").strip()
        if cmd:
            first_token = cmd.split()[0].lower()
            family = first_token.rsplit("/", 1)[-1].rsplit("\\", 1)[-1] or "execute_command"

    cleaned = str(error_text or "").strip()
    cleaned = _TIMESTAMP_RE.sub("<ts>", cleaned)
    cleaned = _TIME_ONLY_RE.sub("<time>", cleaned)
    cleaned = _DURATION_RE.sub("<dur>", cleaned)
    cleaned = _TEMP_PATH_RE.sub("<tmp>", cleaned)
    cleaned = _HEX_ADDR_RE.sub("<hex>", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned)[:240]
    return family, cleaned


class FailureWindow:
    """In-memory bounded short-cycle failure detector (periods 1, 2, 3)."""

    MAX_WINDOW = 12

    def __init__(self, max_window: int = MAX_WINDOW) -> None:
        self._max_window = max(6, int(max_window))
        self._history: deque[tuple[str, str]] = deque(maxlen=self._max_window)
        self._last_revision: int | None = None
        self._last_failure_set: frozenset[str] | None = None

    def reset(self) -> None:
        self._history.clear()
        self._last_failure_set = None

    @staticmethod
    def _has_three_cycle(items: list[tuple[str, str]]) -> int | None:
        n = len(items)
        for period in (1, 2, 3):
            need = period * 3
            if n >= need:
                unit = items[-period:]
                if items[-need:] == unit * 3:
                    return period
        return None

    def observe(
        self,
        key: tuple[str, str],
        *,
        revision: int,
        failure_set: frozenset[str] | None = None,
        new_read: bool = False,
    ) -> str:
        norm_key = (str(key[0]), str(key[1]))
        if self._last_revision is not None and revision != self._last_revision:
            self._history.clear()
            self._last_failure_set = failure_set
            self._last_revision = revision
            self._history.append(norm_key)
            return "continue"
        self._last_revision = revision

        if new_read:
            self._history.clear()
            self._last_failure_set = failure_set
            self._history.append(norm_key)
            return "continue"

        if (
            failure_set is not None
            and self._last_failure_set is not None
            and failure_set < self._last_failure_set
        ):
            self._history.clear()
            self._last_failure_set = failure_set
            self._history.append(norm_key)
            return "continue"

        if failure_set is not None:
            self._last_failure_set = failure_set

        self._history.append(norm_key)
        items = list(self._history)
        period = self._has_three_cycle(items)
        if len(items) >= self._max_window and (
            period is not None or len(set(items)) <= 3
        ):
            return "stop"
        if period is not None:
            return "pivot"
        return "continue"

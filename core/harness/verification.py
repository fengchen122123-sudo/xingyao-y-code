"""Structured execution evidence and workspace-revision verification tracking."""

from __future__ import annotations

import re
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from core.command_policy import classify_command_risk

_EXECUTION_STATES = frozenset({
    "not_started",
    "denied",
    "running",
    "timed_out",
    "cancelled",
    "finished",
    "unknown",
})

_QUERY_CMD_RE = re.compile(
    r"^(?:"
    r"git\s+(?:status|diff|log|show|branch|rev-parse)\b|"
    r"(?:ls|dir|pwd|cat|head|tail|rg|grep|findstr|where|which|echo|type|get-date|get-childitem|get-content|select-string)\b"
    r")",
    re.IGNORECASE,
)

_SYNTAX_CMD_RE = re.compile(
    r"\b(?:py_compile|compileall|tsc\b.*--noemit|vue-tsc|eslint|ruff\s+check|flake8|mypy|pyright|black\s+--check)\b",
    re.IGNORECASE,
)

_BUILD_CMD_RE = re.compile(
    r"\b(?:npm\s+run\s+build|pnpm\s+(?:run\s+)?build|yarn\s+build|vite\s+build|"
    r"cargo\s+build|go\s+build|mvn\s+(?:package|compile)|gradle\s+build|dotnet\s+build)\b",
    re.IGNORECASE,
)

_TEST_CMD_RE = re.compile(
    r"\b(?:pytest|py\.test|python(?:\.exe)?\s+-m\s+(?:pytest|unittest)|"
    r"vitest|npm\s+(?:test|run\s+test)|pnpm\s+(?:test|run\s+test)|yarn\s+test|"
    r"jest|mocha|cargo\s+test|go\s+test|mvn\s+test|gradle\s+test|dotnet\s+test|ctest)\b",
    re.IGNORECASE,
)

_WRITE_TOOLS = frozenset({"write_file", "edit_file", "multi_edit", "office_write"})
_EXIT_CODE_RE = re.compile(r"退出码\s*(-?\d+)")


@dataclass(frozen=True)
class CheckEvidence:
    check_id: str
    started_revision: int
    finished_revision: int
    execution: str
    exit_code: int | None


def check_state(evidence: CheckEvidence, *, current: int) -> str:
    """Evaluate whether a check evidence item is passed, failed, blocked, stale, or unknown."""
    execution = str(evidence.execution or "").strip()
    if execution == "denied":
        return "blocked"
    if execution == "not_started":
        return "unverified"
    if execution in {"running", "timed_out", "cancelled", "unknown"}:
        return execution
    if execution != "finished":
        return "unverified"
    code = evidence.exit_code
    if code is None or isinstance(code, bool) or not isinstance(code, int):
        return "unknown"
    if code != 0:
        return "failed"
    if evidence.started_revision != current or evidence.finished_revision != current:
        return "stale"
    return "passed"


_DIR_SWITCH_CMD_RE = re.compile(
    r"^(?:cd|set-location|pushd|push-location|popd)"
    r"(?:\s+(?:(?:/d|-path)\s+)?(?:\"[^\"]+\"|'[^']+'|[^\s]+))?$",
    re.IGNORECASE,
)

# 命令链里不允许出现的 shell 语法字符（引号内不受限）；不支持的语法一律不认定为检查。
_UNSUPPORTED_CHAIN_CHARS = frozenset("\n\r`$|><()[]{}")


def _split_shell_statements(command: str) -> list[list[str]] | None:
    """把命令按顶层 ';' 拆成语句，语句内按 '&&' 拆成命令段。

    出现不支持的 shell 语法（管道、重定向、子表达式、换行等）或引号未闭合时
    返回 None；其余情况返回语句列表（每条语句是命令段列表）。
    """
    text = str(command or "").strip()
    if not text:
        return []
    statements: list[list[str]] = []
    current: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if quote is not None:
            if ch == "\\" and quote == '"' and i + 1 < n:
                buf.append(ch)
                buf.append(text[i + 1])
                i += 2
                continue
            if ch == quote:
                quote = None
            buf.append(ch)
            i += 1
            continue
        if ch in {'"', "'"}:
            quote = ch
            buf.append(ch)
            i += 1
            continue
        if ch in _UNSUPPORTED_CHAIN_CHARS:
            return None
        if ch == "&":
            if i + 1 < n and text[i + 1] == "&":
                seg = "".join(buf).strip()
                if not seg:
                    return None
                current.append(seg)
                buf = []
                i += 2
                continue
            return None
        if ch == ";":
            seg = "".join(buf).strip()
            if seg:
                current.append(seg)
            if current:
                statements.append(current)
            current = []
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    if quote is not None:
        return None
    seg = "".join(buf).strip()
    if seg:
        current.append(seg)
    if current:
        statements.append(current)
    return statements


def _classify_single_check(command: str) -> str | None:
    text = str(command or "").strip()
    if not text or _QUERY_CMD_RE.match(text):
        return None
    if _TEST_CMD_RE.search(text):
        return "test"
    if _BUILD_CMD_RE.search(text):
        return "build"
    if _SYNTAX_CMD_RE.search(text):
        return "syntax"
    return None


def classify_command_check_ids(command: str) -> tuple[str, ...]:
    """返回退出码可可靠归因的检查 id 列表。

    支持纯目录切换前缀（cd / Set-Location / pushd / Push-Location / popd）
    以及由目录切换、test/build/syntax 检查命令组成的 ';'/'&&' 链：
      * '&&' 语句：退出码 0 说明链上每条命令都成功，可同时记录多个检查；
      * ';' 链：只有最后一条语句的退出码可归因，前面的语句不记录，
        避免把中间失败但最后一条成功误记为通过。
    含其他命令或不支持的 shell 语法时返回空元组（保守放弃）。
    """
    statements = _split_shell_statements(command)
    if not statements:
        return ()
    parsed: list[list[str]] = []
    for statement in statements:
        ids: list[str] = []
        for segment in statement:
            if _DIR_SWITCH_CMD_RE.match(segment):
                continue
            check_id = _classify_single_check(segment)
            if check_id is None:
                return ()
            ids.append(check_id)
        parsed.append(ids)
    result: list[str] = []
    for check_id in parsed[-1]:
        if check_id not in result:
            result.append(check_id)
    return tuple(result)


def classify_command_kind(command: str) -> str | None:
    """Classify a foreground shell command into test/build/syntax check_id or None."""
    check_ids = classify_command_check_ids(command)
    return check_ids[0] if check_ids else None


def classify_command_check(command: str, *, run_in_background: bool = False) -> str | None:
    """Return verifiable check_id only for non-background check commands."""
    if run_in_background:
        return None
    return classify_command_kind(command)


def _extract_exit_code_from_text(content: str) -> int | None:
    match = _EXIT_CODE_RE.search(str(content or ""))
    if not match:
        return None
    try:
        return int(match.group(1))
    except ValueError:
        return None


class TurnVerificationTracker:
    """In-memory per-turn revision and check evidence tracker."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.revision: int = 0
        self.has_mutations: bool = False
        self.checks: dict[str, CheckEvidence] = {}

    def current_revision(self) -> int:
        with self._lock:
            return self.revision

    def check_revision_for_call(self, name: str, arguments: Mapping[str, Any] | None) -> int | None:
        """Return active revision iff this call is a verifiable foreground check."""
        tool_name = str(name or "")
        args = arguments if isinstance(arguments, Mapping) else {}
        if bool(args.get("run_in_background")):
            return None
        if tool_name == "run_subagent":
            if str(args.get("subagent_type") or "").strip().lower() not in {"test", "operate"}:
                return None
            with self._lock:
                return self.revision
        if tool_name != "execute_command":
            return None
        if not classify_command_check_ids(str(args.get("command") or "")):
            return None
        with self._lock:
            return self.revision

    def record_tool_execution(
        self,
        name: str,
        arguments: Mapping[str, Any] | None,
        *,
        started_revision: int,
        ok: bool,
        content: str = "",
        metadata: Mapping[str, Any] | None = None,
        is_error: bool = False,
    ) -> None:
        meta = dict(metadata or {})
        tool_name = str(name or "")
        args = arguments if isinstance(arguments, Mapping) else {}
        content_text = str(content or "")

        with self._lock:
            if meta.get("execution") == "denied":
                if tool_name == "execute_command":
                    for check_id in classify_command_check_ids(str(args.get("command") or "")):
                        self.checks[check_id] = CheckEvidence(
                            check_id=check_id,
                            started_revision=started_revision,
                            finished_revision=self.revision,
                            execution="denied",
                            exit_code=None,
                        )
                return

            if tool_name in _WRITE_TOOLS:
                mutated_meta = meta.get("mutated")
                if isinstance(mutated_meta, bool):
                    mutated = mutated_meta
                else:
                    mutated = bool(ok and not is_error and not content_text.lstrip().startswith("🚨"))
                if mutated:
                    self.revision += 1
                    self.has_mutations = True
                return

            if tool_name == "run_subagent":
                sub_type = str(args.get("subagent_type") or "").strip().lower()
                if sub_type in {"test", "operate"} and not bool(args.get("run_in_background")):
                    check_id = "test" if sub_type == "test" else "check"
                    if "拒绝" in content_text or "未获批准" in content_text:
                        exec_state, code = "denied", None
                    elif "超时" in content_text:
                        exec_state, code = "timed_out", None
                    elif "已取消" in content_text or "cancel" in content_text.lower():
                        exec_state, code = "cancelled", None
                    elif (
                        not ok
                        or is_error
                        or content_text.lstrip().startswith("🚨")
                        or "子代理执行失败" in content_text
                        or "工具调用失败" in content_text
                    ):
                        exec_state, code = "finished", 1
                    else:
                        exec_state, code = "finished", 0
                    self.checks[check_id] = CheckEvidence(
                        check_id=check_id,
                        started_revision=started_revision,
                        finished_revision=self.revision,
                        execution=exec_state,
                        exit_code=code,
                    )
                return

            if tool_name != "execute_command":
                return

            cmd = str(args.get("command") or "")
            run_in_bg = bool(args.get("run_in_background") or meta.get("run_in_background"))
            check_ids = classify_command_check_ids(cmd)

            if not check_ids:
                # Non-check mutating shell commands advance workspace revision on confirmed exit_code == 0
                if (
                    not run_in_bg
                    and meta.get("execution") == "finished"
                    and meta.get("exit_code") == 0
                    and classify_command_risk(cmd).value != "query"
                ):
                    self.revision += 1
                    self.has_mutations = True
                return

            execution = str(meta.get("execution") or "").strip()
            exit_code = meta.get("exit_code")
            if run_in_bg:
                execution = "running"
                exit_code = None
            elif not execution:
                if "超时" in content_text:
                    execution = "timed_out"
                    exit_code = None
                elif "已取消" in content_text or "中断" in content_text:
                    execution = "cancelled"
                    exit_code = None
                elif "拒绝" in content_text or "无人值守" in content_text or "未获批准" in content_text:
                    execution = "denied"
                    exit_code = None
                elif not ok or is_error or content_text.lstrip().startswith("🚨"):
                    execution = "finished"
                    parsed = _extract_exit_code_from_text(content_text)
                    exit_code = parsed if parsed not in (None, 0) else 1
                else:
                    execution = "unknown"
                    exit_code = None

            if execution not in _EXECUTION_STATES:
                execution = "unknown"
            if isinstance(exit_code, bool) or (exit_code is not None and not isinstance(exit_code, int)):
                exit_code = None

            for check_id in check_ids:
                self.checks[check_id] = CheckEvidence(
                    check_id=check_id,
                    started_revision=started_revision,
                    finished_revision=self.revision,
                    execution=execution,
                    exit_code=exit_code,
                )

    def has_blocked_check(self) -> bool:
        with self._lock:
            return any(
                check_state(ev, current=self.revision) == "blocked"
                for ev in self.checks.values()
            )

    def has_current_failure(self) -> bool:
        with self._lock:
            return any(
                check_state(ev, current=self.revision)
                in {"failed", "blocked", "timed_out", "cancelled", "running", "unknown"}
                for ev in self.checks.values()
            )

    def has_current_pass(self, check_id: str | None = None) -> bool:
        with self._lock:
            if check_id is not None:
                ev = self.checks.get(check_id)
                return ev is not None and check_state(ev, current=self.revision) == "passed"
            return any(
                check_state(ev, current=self.revision) == "passed"
                for ev in self.checks.values()
            )

    def has_sufficient_evidence(self, final_text: str) -> bool:
        """Whether current revision check evidence justifies a verification claim."""
        text = str(final_text or "")
        lowered = text.lower()
        with self._lock:
            rev = self.revision
            has_mut = self.has_mutations
            states = {
                cid: check_state(ev, current=rev)
                for cid, ev in self.checks.items()
            }
        if any(
            st in {"failed", "blocked", "timed_out", "cancelled", "running", "unknown"}
            for st in states.values()
        ):
            return False
        if not states:
            return not has_mut
        claims_tests = (
            "测试" in text
            or "test" in lowered
            or "全部通过" in text
            or "all tests" in lowered
        )
        if claims_tests:
            return states.get("test") == "passed"
        return any(st == "passed" for st in states.values())

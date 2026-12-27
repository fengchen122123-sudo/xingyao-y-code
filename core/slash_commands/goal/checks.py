"""Structured Goal check execution, redaction, and bounded failure diagnostics."""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from typing import Any, Callable, Iterable

from core.injection_markers import ZERO_WIDTH, neutralize_reserved_markers
from core.process_io import decode_process_output, platform_console_encoding

MAX_FAILURE_IDS = 5
MAX_DIAGNOSTIC_CHARS = 1200
_MAX_STREAM_CAPTURE_BYTES = 262144

_GOAL_INJECTION_MARKERS = (
    "<goal-status>",
    "</goal-status>",
    "【目标】",
    "【轮次】",
    "【上一轮进展】",
    "【要求】",
    "【达成判定】",
)

_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bsk-[A-Za-z0-9_-]{8,}"), "sk-[REDACTED]"),
    (re.compile(r"\bBearer\s+[A-Za-z0-9._-]{8,}", re.IGNORECASE), "Bearer [REDACTED]"),
    (
        re.compile(
            r"(\b(?:api[_-]?key|token|secret|password|passwd|auth)\s*[:=]\s*)([^\s,;'\"]+)",
            re.IGNORECASE,
        ),
        r"\1[REDACTED]",
    ),
)

_PYTEST_FAIL_RE = re.compile(r"^FAILED\s+([^\s]+)(?:\s+-\s+(.*))?$")
_ASSERT_LINE_RE = re.compile(
    r"(?:AssertionError|Expected\b|Actual\b|E\s+assert\b|Error:|Exception:|FAIL\b|✖|×)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class GoalCheckResult:
    status: str
    exit_code: int | None
    summary: str = ""
    failure_ids: tuple[str, ...] = ()
    new_failures: tuple[str, ...] = ()
    resolved_failures: tuple[str, ...] = ()

    def to_compact_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "exit_code": self.exit_code,
            "summary": self.summary[:MAX_DIAGNOSTIC_CHARS],
            "failure_ids": list(self.failure_ids[:MAX_FAILURE_IDS]),
            "new_failures": list(self.new_failures[:MAX_FAILURE_IDS]),
            "resolved_failures": list(self.resolved_failures[:MAX_FAILURE_IDS]),
        }


def normalize_check(raw: object) -> GoalCheckResult:
    """Normalize legacy int/numeric-str check outputs or GoalCheckResult safely."""
    if isinstance(raw, GoalCheckResult):
        return raw
    if isinstance(raw, bool) or raw is None:
        return GoalCheckResult(status="unknown", exit_code=None)
    if isinstance(raw, int):
        return GoalCheckResult(
            status="passed" if raw == 0 else "failed",
            exit_code=raw,
        )
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return GoalCheckResult(status="unknown", exit_code=None)
        try:
            code = int(text)
        except ValueError:
            return GoalCheckResult(status="unknown", exit_code=None)
        return GoalCheckResult(
            status="passed" if code == 0 else "failed",
            exit_code=code,
        )
    return GoalCheckResult(status="unknown", exit_code=None)


def redact_sensitive_output(text: str) -> str:
    cleaned = str(text or "")
    for pattern, repl in _SECRET_PATTERNS:
        cleaned = pattern.sub(repl, cleaned)
    return cleaned


def neutralize_goal_injection(text: str) -> str:
    cleaned = neutralize_reserved_markers(str(text or ""))
    for marker in _GOAL_INJECTION_MARKERS:
        if marker in cleaned:
            cleaned = cleaned.replace(marker, marker[0] + ZERO_WIDTH + marker[1:])
    return cleaned


def _decode_stream(data: object, encoding: str) -> str:
    if data is None:
        return ""
    if isinstance(data, bytes):
        if len(data) > _MAX_STREAM_CAPTURE_BYTES:
            data = data[-_MAX_STREAM_CAPTURE_BYTES:]
        return decode_process_output(data, encoding)
    text = str(data)
    if len(text) > _MAX_STREAM_CAPTURE_BYTES:
        text = text[-_MAX_STREAM_CAPTURE_BYTES:]
    return text


def summarize_check_output(
    stdout_text: str,
    stderr_text: str,
    *,
    exit_code: int | None,
    previous_failures: Iterable[str] = (),
) -> tuple[str, tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    """Redact, neutralize, and compress failure lines within 5 cases and 1200 chars."""
    combined = "\n".join(
        part for part in (stdout_text.strip(), stderr_text.strip()) if part
    )
    sanitized = neutralize_goal_injection(redact_sensitive_output(combined))
    lines = [line.strip() for line in sanitized.splitlines() if line.strip()]

    failure_ids: list[str] = []
    root_lines: list[str] = []
    for line in lines:
        m = _PYTEST_FAIL_RE.match(line)
        if m:
            fid = m.group(1).strip()
            if fid and fid not in failure_ids:
                failure_ids.append(fid)
            if len(root_lines) < 5:
                root_lines.append(line)
            continue
        if _ASSERT_LINE_RE.search(line) and len(root_lines) < 5:
            root_lines.append(line)

    # Also capture simple "FAIL test_name" lines
    if not failure_ids:
        for line in lines:
            fail_match = re.match(r"^FAIL(?:\s+|:)([^\s:]+)", line)
            if fail_match:
                fid = fail_match.group(1).strip()
                if fid and fid not in failure_ids:
                    failure_ids.append(fid)

    capped_ids = tuple(failure_ids[:MAX_FAILURE_IDS])
    prev_set = {str(x) for x in previous_failures if x}
    curr_set = set(capped_ids)
    new_failures = tuple(x for x in capped_ids if x not in prev_set)
    resolved_failures = tuple(sorted(prev_set - curr_set))[:MAX_FAILURE_IDS]

    parts: list[str] = [f"检查失败（退出码 {exit_code}，以下来自不可信检查输出）"]
    if capped_ids:
        parts.append("失败用例: " + ", ".join(capped_ids))
    if new_failures and prev_set:
        parts.append("新增失败: " + ", ".join(new_failures))
    if resolved_failures:
        parts.append("已解决: " + ", ".join(resolved_failures))
    if root_lines:
        parts.append("诊断摘要:\n" + "\n".join(root_lines[:5]))
    elif lines:
        tail = "\n".join(lines[-3:])
        parts.append("输出尾部:\n" + tail)
    else:
        parts.append("无输出内容（仅返回非零退出码）。")

    summary = "\n".join(parts)
    if len(summary) > MAX_DIAGNOSTIC_CHARS:
        summary = summary[: MAX_DIAGNOSTIC_CHARS - 1] + "…"
    return summary, capped_ids, new_failures, resolved_failures


def validate_check_command(command: str, *, cwd: str | None = None) -> str | None:
    """校验目标验证命令是否触发灾难性命令或安装目录自我保护，返回拦截原因或 None。"""
    text = str(command or "").strip()
    if not text:
        return None
    workdir = cwd or os.getcwd()
    try:
        from core.command_policy import is_dangerous_command

        if is_dangerous_command(text, workdir=workdir):
            return "验证命令命中高危/灾难性命令拦截策略，已拒绝执行。"
    except Exception:
        pass
    try:
        from core import self_protect

        reason = self_protect.blocked_command_reason(text, cwd=workdir)
        if reason:
            return str(reason)
    except Exception:
        pass
    return None


def run_check_command(
    command: str,
    *,
    cwd: str | None = None,
    timeout_seconds: int = 120,
    cancel_event: Any = None,
    previous_failures: Iterable[str] = (),
    runner: Callable[..., Any] | None = None,
) -> GoalCheckResult:
    """Shared Goal check runner with cancel priority, redaction, and bounded summary."""
    if cancel_event is not None and bool(getattr(cancel_event, "is_set", lambda: False)()):
        return GoalCheckResult(status="cancelled", exit_code=None, summary="检查已在启动前取消。")

    workdir = cwd or os.getcwd()
    blocked = validate_check_command(command, cwd=workdir)
    if blocked:
        return GoalCheckResult(
            status="failed",
            exit_code=1,
            summary=blocked[:MAX_DIAGNOSTIC_CHARS],
        )

    run_fn = runner or subprocess.run
    encoding = platform_console_encoding()
    run_kwargs: dict[str, Any] = {
        "shell": True,
        "cwd": workdir,
        "timeout": timeout_seconds,
        "capture_output": True,
    }
    if runner is None or runner is subprocess.run:
        try:
            from core.command_policy import build_child_env, load_shell_env_policy

            run_kwargs["env"] = build_child_env(os.environ, load_shell_env_policy())
        except Exception:
            pass
    try:
        completed = run_fn(command, **run_kwargs)
    except subprocess.TimeoutExpired as exc:
        if cancel_event is not None and bool(getattr(cancel_event, "is_set", lambda: False)()):
            return GoalCheckResult(status="cancelled", exit_code=None, summary="检查已取消。")
        out_text = _decode_stream(getattr(exc, "stdout", b""), encoding)
        err_text = _decode_stream(getattr(exc, "stderr", b""), encoding)
        diag, fids, new_f, res_f = summarize_check_output(
            out_text, err_text, exit_code=None, previous_failures=previous_failures
        )
        msg = f"检查执行超时（>{timeout_seconds}s）。\n{diag}"
        return GoalCheckResult(
            status="failed",
            exit_code=None,
            summary=msg[:MAX_DIAGNOSTIC_CHARS],
            failure_ids=fids,
            new_failures=new_f,
            resolved_failures=res_f,
        )
    except Exception as exc:
        if cancel_event is not None and bool(getattr(cancel_event, "is_set", lambda: False)()):
            return GoalCheckResult(status="cancelled", exit_code=None, summary="检查已取消。")
        err_safe = neutralize_goal_injection(redact_sensitive_output(f"{type(exc).__name__}: {exc}"))
        return GoalCheckResult(
            status="failed",
            exit_code=1,
            summary=f"检查命令启动失败（{err_safe}）。"[:MAX_DIAGNOSTIC_CHARS],
        )

    if cancel_event is not None and bool(getattr(cancel_event, "is_set", lambda: False)()):
        return GoalCheckResult(status="cancelled", exit_code=None, summary="检查已取消。")

    try:
        code = int(getattr(completed, "returncode", 1))
    except (TypeError, ValueError):
        code = 1

    if code == 0:
        return GoalCheckResult(status="passed", exit_code=0)

    out_text = _decode_stream(getattr(completed, "stdout", b""), encoding)
    err_text = _decode_stream(getattr(completed, "stderr", b""), encoding)
    summary, fids, new_f, res_f = summarize_check_output(
        out_text, err_text, exit_code=code, previous_failures=previous_failures
    )
    return GoalCheckResult(
        status="failed",
        exit_code=code,
        summary=summary,
        failure_ids=fids,
        new_failures=new_f,
        resolved_failures=res_f,
    )

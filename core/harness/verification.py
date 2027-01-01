"""Structured execution evidence and workspace-revision verification tracking."""

from __future__ import annotations

import json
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

_VERIFY_SCRIPT_RE = re.compile(
    r"(?:^|[\s\"'\\/])verify(?:[_-][\w.-]+)?\.(?:ps1|sh|bat|cmd|py)\b",
    re.IGNORECASE,
)

_WRITE_TOOLS = frozenset({"write_file", "edit_file", "multi_edit", "office_write", "undo_turn"})
_MUTATING_SUBAGENT_TYPES = frozenset({"implement", "general", "refactor", "coder", "build"})
_NON_CHECK_MUTATING_PREFIX_RE = re.compile(
    r"^(?:"
    r"(?:pip|pip3|uv\s+pip|poetry|conda)\s+(?:install|uninstall|add|remove)\b|"
    r"(?:npm|pnpm|yarn)\s+(?:install|i|add|remove|uninstall|update)\b|"
    r"git\s+(?:commit|checkout|switch|add|rm|mv|reset|revert|merge|rebase|cherry-pick|stash|clean|restore)\b|"
    r"(?:rm|del|erase|rmdir|rd|remove-item|mv|move|move-item|cp|copy|copy-item|mkdir|new-item|touch)\b"
    r")",
    re.IGNORECASE,
)
_DRY_CHECK_FLAG_RE = re.compile(
    r"(?:^|\s)(?:--version|-V|--help|-h|--collect-only|--fix(?:\b|=)|--fix-only\b|--unsafe-fixes\b)",
    re.IGNORECASE,
)
_EXIT_CODE_RE = re.compile(r"退出码\s*(-?\d+)")
_BG_TASK_ID_RE = re.compile(r"任务\s*ID\s*:\s*([A-Za-z0-9_-]+)")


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
    if execution == "not_started":
        return "unverified"
    if execution == "running":
        return "running"
    if evidence.started_revision != current or evidence.finished_revision != current:
        return "stale"
    if execution == "denied":
        return "blocked"
    if execution in {"timed_out", "cancelled", "unknown"}:
        return execution
    if execution != "finished":
        return "unverified"
    code = evidence.exit_code
    if code is None or isinstance(code, bool) or not isinstance(code, int):
        return "unknown"
    if code != 0:
        return "failed"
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
        if (
            ch == "2"
            and text[i : i + 4] == "2>&1"
            and (i == 0 or text[i - 1].isspace())
            and (i + 4 == n or text[i + 4].isspace() or text[i + 4] in {";", "&"})
        ):
            i += 4
            continue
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
    if _NON_CHECK_MUTATING_PREFIX_RE.match(text):
        return None
    if _DRY_CHECK_FLAG_RE.search(text):
        return None
    if _TEST_CMD_RE.search(text):
        return "test"
    if _BUILD_CMD_RE.search(text):
        return "build"
    if _SYNTAX_CMD_RE.search(text):
        return "syntax"
    if _VERIFY_SCRIPT_RE.search(text):
        return "test"
    return None


_EXTRA_READONLY_CMD_RE = re.compile(
    r"^(?:"
    r"git\s+(?:ls-files|ls-tree|describe|blame|shortlog|cat-file|rev-list|name-rev)\b|"
    r"(?:select-object|where-object|measure-object|sort-object|format-table|format-list|"
    r"test-path|get-item|get-location|start-sleep|sleep|write-output|write-host|"
    r"join-path|resolve-path|wc|sort|uniq|tree)\b"
    r")",
    re.IGNORECASE,
)
_GIT_BRANCH_MUTATING_RE = re.compile(
    r"^git\s+branch\b.*\s(?:-[dDmMcC]\b|--(?:delete|move|copy)\b)",
    re.IGNORECASE,
)
_MUTATING_CMD_KEYWORD_RE = re.compile(
    r"(?:^|[\s;|&({])(?:"
    r"set-content|add-content|out-file|tee-object|remove-item|new-item|copy-item|"
    r"move-item|rename-item|clear-content|invoke-expression|iex|start-process|stop-process|"
    r"rm|mv|cp|touch|mkdir|rmdir|del|erase|tee|sed|kill|pkill|taskkill|"
    r"git\s+(?:add|commit|checkout|switch|reset|revert|merge|rebase|cherry-pick|"
    r"stash|apply|clean|worktree|mv|rm|pull|push)|"
    r"(?:npm|pnpm|yarn|pip\d*(?:\.\d+)*)\s+(?:install|uninstall|add|remove|update|ci)"
    r")\b",
    re.IGNORECASE,
)
_MUTATING_DOTNET_METHOD_RE = re.compile(
    r"(?:\bWriteAllText\b|\bWriteAllBytes\b|\bAppendAllText\b|"
    r"\.(?:Delete|Create|Move|Copy|Write|Append|Save|Remove|Set|Kill|Start)\s*\()",
    re.IGNORECASE,
)
_PS_ASSIGNMENT_RE = re.compile(r"^\$[A-Za-z_][A-Za-z0-9_]*\s*=\s*(.+)$", re.DOTALL)
_PS_IDENT_OR_LITERAL_RE = re.compile(
    r"^(?:"
    r"-?\d+(?:\.\d+)?|"
    r"\$(?:true|false|null)|"
    r"\$[A-Za-z_][A-Za-z0-9_]*(?::[A-Za-z_][A-Za-z0-9_]*)?|"
    r"\[(?:regex|math|io\.path|system\.io\.path)\]::[A-Za-z_][A-Za-z0-9_]*"
    r")$",
    re.IGNORECASE,
)
_PS_BINOP_SPLIT_RE = re.compile(
    r"\s+(?:-(?:eq|ne|gt|ge|lt|le|like|notlike|match|notmatch|and|or)|[+\-*/])\s+",
    re.IGNORECASE,
)


def _strip_unquoted_stderr_to_stdout(command: str) -> str:
    """剔除引号外独立的 `2>&1` 合并写法，保留其他字符原样。"""
    text = str(command or "")
    out: list[str] = []
    quote: str | None = None
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if quote is not None:
            if ch == "\\" and quote == '"' and i + 1 < n:
                out.append(text[i : i + 2])
                i += 2
                continue
            if ch == "`" and quote == '"' and i + 1 < n:
                out.append(text[i : i + 2])
                i += 2
                continue
            if ch == quote:
                quote = None
            out.append(ch)
            i += 1
            continue
        if ch in {'"', "'"}:
            quote = ch
            out.append(ch)
            i += 1
            continue
        if (
            ch == "2"
            and text[i : i + 4] == "2>&1"
            and (i == 0 or text[i - 1].isspace())
            and (i + 4 == n or text[i + 4].isspace() or text[i + 4] in {";", "&", "|"})
        ):
            i += 4
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _scan_unquoted_and_check_safety(text: str) -> tuple[str, bool]:
    """返回剥离引号字面量内容后的文本，以及是否不含重定向/子表达式/转义等高风险语法。"""
    unquoted: list[str] = []
    quote: str | None = None
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if quote is not None:
            if ch == "\\" and quote == '"' and i + 1 < n:
                i += 2
                continue
            if ch == "`" and quote == '"' and i + 1 < n:
                i += 2
                continue
            if quote == '"' and ch == "$" and i + 1 < n and text[i + 1] == "(":
                return "", False
            if ch == quote:
                quote = None
                unquoted.append(" ")
            i += 1
            continue
        if ch in {'"', "'"}:
            quote = ch
            unquoted.append(" ")
            i += 1
            continue
        if ch in {">", "<", "`"}:
            return "", False
        if ch == "$" and i + 1 < n and text[i + 1] == "(":
            return "", False
        unquoted.append(ch)
        i += 1
    if quote is not None:
        return "", False
    return "".join(unquoted), True


def _split_top_level_segments(text: str) -> list[str] | None:
    """按顶层（引号与 ()/{}/[] 之外）的 ';', '&&', '||', '|' 拆分命令段。"""
    segments: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    paren_depth = 0
    brace_depth = 0
    bracket_depth = 0
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if quote is not None:
            if ch in {"\\", "`"} and quote == '"' and i + 1 < n:
                buf.append(text[i : i + 2])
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
        if ch == "(":
            paren_depth += 1
            buf.append(ch)
            i += 1
            continue
        if ch == ")":
            paren_depth -= 1
            if paren_depth < 0:
                return None
            buf.append(ch)
            i += 1
            continue
        if ch == "{":
            brace_depth += 1
            buf.append(ch)
            i += 1
            continue
        if ch == "}":
            brace_depth -= 1
            if brace_depth < 0:
                return None
            buf.append(ch)
            i += 1
            continue
        if ch == "[":
            bracket_depth += 1
            buf.append(ch)
            i += 1
            continue
        if ch == "]":
            bracket_depth -= 1
            if bracket_depth < 0:
                return None
            buf.append(ch)
            i += 1
            continue
        if paren_depth == 0 and brace_depth == 0 and bracket_depth == 0:
            if ch == ";":
                seg = "".join(buf).strip()
                if seg:
                    segments.append(seg)
                buf = []
                i += 1
                continue
            if ch in {"&", "|"}:
                step = 2 if (i + 1 < n and text[i + 1] == ch) else 1
                if ch == "&" and step == 1:
                    return None
                seg = "".join(buf).strip()
                if not seg:
                    return None
                segments.append(seg)
                buf = []
                i += step
                continue
        buf.append(ch)
        i += 1
    if quote is not None or paren_depth != 0 or brace_depth != 0 or bracket_depth != 0:
        return None
    tail = "".join(buf).strip()
    if tail:
        segments.append(tail)
    elif text.rstrip().endswith(("&&", "||", "|")):
        return None
    return segments if segments else None


def _split_top_level_args(text: str) -> list[str] | None:
    args: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    paren_depth = 0
    bracket_depth = 0
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if quote is not None:
            if ch in {"\\", "`"} and quote == '"' and i + 1 < n:
                buf.append(text[i : i + 2])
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
        if ch == "(":
            paren_depth += 1
        elif ch == ")":
            paren_depth -= 1
            if paren_depth < 0:
                return None
        elif ch == "[":
            bracket_depth += 1
        elif ch == "]":
            bracket_depth -= 1
            if bracket_depth < 0:
                return None
        elif ch == "," and paren_depth == 0 and bracket_depth == 0:
            item = "".join(buf).strip()
            if not item:
                return None
            args.append(item)
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    if quote is not None or paren_depth != 0 or bracket_depth != 0:
        return None
    tail = "".join(buf).strip()
    if tail:
        args.append(tail)
    return args


def _is_quoted_literal(text: str) -> bool:
    if len(text) < 2 or text[0] != text[-1] or text[0] not in {'"', "'"}:
        return False
    quote = text[0]
    i = 1
    n = len(text) - 1
    while i < n:
        ch = text[i]
        if ch in {"\\", "`"} and quote == '"' and i + 1 < n:
            i += 2
            continue
        if ch == quote:
            return False
        i += 1
    return True


def _find_matching_delimiter(text: str, start: int, open_ch: str, close_ch: str) -> int:
    depth = 0
    quote: str | None = None
    i = start
    n = len(text)
    while i < n:
        ch = text[i]
        if quote is not None:
            if ch in {"\\", "`"} and quote == '"' and i + 1 < n:
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in {'"', "'"}:
            quote = ch
            i += 1
            continue
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def _is_readonly_query_segment(seg: str) -> bool:
    if _GIT_BRANCH_MUTATING_RE.match(seg):
        return False
    return bool(_QUERY_CMD_RE.match(seg) or _EXTRA_READONLY_CMD_RE.match(seg))


def _is_readonly_ps_expr(expr: str) -> bool:
    text = str(expr or "").strip()
    if not text:
        return False
    if _is_readonly_query_segment(text):
        return True
    if _is_quoted_literal(text) or _PS_IDENT_OR_LITERAL_RE.match(text):
        return True

    # 支持括号包裹表达式及链式属性/只读方法访问，例如 (Get-Item $f).Length
    if text.startswith("("):
        close_idx = _find_matching_delimiter(text, 0, "(", ")")
        if close_idx > 0:
            inner = text[1:close_idx].strip()
            suffix = text[close_idx + 1 :].strip()
            if not _is_readonly_ps_expr(inner):
                return False
            if not suffix:
                return True
            if suffix.startswith("."):
                return _is_readonly_ps_member_chain(suffix)

    # 支持 $var.Prop / $var.Method(...) / [regex]::Matches(...).Count
    if text.startswith(("$", "[")):
        if _is_readonly_ps_base_and_chain(text):
            return True

    # 支持纯只读比较/逻辑/算术表达式（如 $idx -ge 0）
    parts = _PS_BINOP_SPLIT_RE.split(text)
    if len(parts) > 1 and all(_is_readonly_ps_expr(p) for p in parts):
        return True
    return False


def _is_readonly_ps_base_and_chain(text: str) -> bool:
    # 找到首段属性/方法分隔点（不在引号或括号内）
    quote: str | None = None
    paren_depth = 0
    bracket_depth = 0
    split_at = -1
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if quote is not None:
            if ch in {"\\", "`"} and quote == '"' and i + 1 < n:
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in {'"', "'"}:
            quote = ch
            i += 1
            continue
        if ch == "(":
            paren_depth += 1
        elif ch == ")":
            paren_depth -= 1
            if paren_depth < 0:
                return False
        elif ch == "[":
            bracket_depth += 1
        elif ch == "]":
            bracket_depth -= 1
            if bracket_depth < 0:
                return False
        elif ch == "." and paren_depth == 0 and bracket_depth == 0 and i > 0:
            split_at = i
            break
        i += 1

    if split_at < 0:
        # 可能是 [regex]::Matches(arg1, arg2)
        if text.startswith("[") and "(" in text and text.endswith(")"):
            open_idx = text.find("(")
            head = text[:open_idx].strip()
            args_text = text[open_idx + 1 : -1].strip()
            if not _PS_IDENT_OR_LITERAL_RE.match(head):
                return False
            if not args_text:
                return True
            args = _split_top_level_args(args_text)
            return args is not None and all(_is_readonly_ps_expr(a) for a in args)
        return bool(_PS_IDENT_OR_LITERAL_RE.match(text))

    base = text[:split_at].strip()
    chain = text[split_at:].strip()
    if not _is_readonly_ps_expr(base):
        return False
    return _is_readonly_ps_member_chain(chain)


def _is_readonly_ps_member_chain(chain: str) -> bool:
    rest = chain.strip()
    while rest:
        if not rest.startswith("."):
            return False
        rest = rest[1:]
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)", rest)
        if not m:
            return False
        rest = rest[m.end() :].lstrip()
        if rest.startswith("("):
            close_idx = _find_matching_delimiter(rest, 0, "(", ")")
            if close_idx < 0:
                return False
            args_text = rest[1:close_idx].strip()
            if args_text:
                args = _split_top_level_args(args_text)
                if args is None or not all(_is_readonly_ps_expr(a) for a in args):
                    return False
            rest = rest[close_idx + 1 :].lstrip()
    return True


def _is_non_mutating_if_statement(seg: str) -> bool:
    match = re.match(r"^if\s*\(", seg, re.IGNORECASE)
    if not match:
        return False
    open_paren = seg.find("(")
    close_paren = _find_matching_delimiter(seg, open_paren, "(", ")")
    if close_paren < 0:
        return False
    cond = seg[open_paren + 1 : close_paren].strip()
    if not _is_readonly_ps_expr(cond):
        return False
    rest = seg[close_paren + 1 :].strip()
    if not rest.startswith("{"):
        return False
    close_brace = _find_matching_delimiter(rest, 0, "{", "}")
    if close_brace < 0:
        return False
    body = rest[1:close_brace].strip()
    if not body or not _is_non_mutating_block(body):
        return False
    tail = rest[close_brace + 1 :].strip()
    if not tail:
        return True
    else_match = re.match(r"^else\s*\{", tail, re.IGNORECASE)
    if not else_match:
        return False
    open_else = tail.find("{")
    close_else = _find_matching_delimiter(tail, open_else, "{", "}")
    if close_else < 0 or tail[close_else + 1 :].strip():
        return False
    else_body = tail[open_else + 1 : close_else].strip()
    return bool(else_body and _is_non_mutating_block(else_body))


def _is_non_mutating_segment(seg: str) -> bool:
    text = str(seg or "").strip()
    if not text:
        return False
    if _DIR_SWITCH_CMD_RE.match(text):
        return True
    if _classify_single_check(text) is not None:
        return True
    if _is_readonly_query_segment(text):
        return True
    assign_match = _PS_ASSIGNMENT_RE.match(text)
    if assign_match:
        rhs = assign_match.group(1).strip()
        return _is_readonly_ps_expr(rhs)
    if _is_non_mutating_if_statement(text):
        return True
    return False


def _is_non_mutating_block(block: str) -> bool:
    segments = _split_top_level_segments(block)
    if not segments:
        return False
    for seg in segments:
        if _is_non_mutating_segment(seg):
            continue
        if _is_readonly_ps_expr(seg):
            continue
        return False
    return True


def _is_non_mutating_shell_command(command: str) -> bool:
    """保守判定 shell 命令是否确定不产生工作区修改（仅用于验证门 revision 追踪）。"""
    raw = str(command or "").strip()
    if not raw:
        return False
    if classify_command_risk(raw).value == "query":
        return True
    cleaned = _strip_unquoted_stderr_to_stdout(raw)
    unquoted, safe_syntax = _scan_unquoted_and_check_safety(cleaned)
    if not safe_syntax:
        return False
    if _MUTATING_CMD_KEYWORD_RE.search(unquoted) or _MUTATING_DOTNET_METHOD_RE.search(unquoted):
        return False
    segments = _split_top_level_segments(cleaned)
    if not segments:
        return False
    return all(_is_non_mutating_segment(seg) for seg in segments)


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
        self._bg_tasks: dict[str, tuple[tuple[str, ...], int]] = {}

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
                    has_warning_marker = "⚠️ 子代理执行期有工具报错" in content_text
                    failed_signal = (
                        not ok
                        or is_error
                        or has_warning_marker
                        or content_text.lstrip().startswith("🚨")
                        or "子代理执行失败" in content_text
                        or "子代理执行超时" in content_text
                        or "子代理已取消" in content_text
                        or "工具调用失败" in content_text
                    )
                    if failed_signal and ("拒绝" in content_text or "未获批准" in content_text):
                        exec_state, code = "denied", None
                    elif failed_signal and "超时" in content_text:
                        exec_state, code = "timed_out", None
                    elif failed_signal and ("已取消" in content_text or "cancel" in content_text.lower()):
                        exec_state, code = "cancelled", None
                    elif failed_signal:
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
                elif (
                    sub_type in _MUTATING_SUBAGENT_TYPES
                    and not bool(args.get("run_in_background"))
                    and ok
                    and not is_error
                    and not content_text.lstrip().startswith("🚨")
                ):
                    self.revision += 1
                    self.has_mutations = True
                return

            if tool_name == "manage_task":
                action = str(args.get("action") or "").strip().lower()
                if action in {"wait", "status"}:
                    try:
                        payload = json.loads(content_text)
                    except (TypeError, ValueError):
                        payload = None
                    if (
                        isinstance(payload, dict)
                        and payload.get("kind") == "shell"
                        and payload.get("terminal") is True
                    ):
                        tid = str(payload.get("task_id") or args.get("task_id") or "").strip()
                        bg_entry = self._bg_tasks.get(tid) if tid else None
                        if bg_entry is not None:
                            bg_check_ids, bg_started_rev = bg_entry
                            bg_status = str(payload.get("status") or "").strip().lower()
                            raw_code = payload.get("exit_code")
                            parsed_code = (
                                raw_code
                                if isinstance(raw_code, int) and not isinstance(raw_code, bool)
                                else None
                            )
                            if bg_status == "completed" and parsed_code is not None:
                                exec_state, code = "finished", parsed_code
                            elif bg_status == "failed":
                                exec_state, code = (
                                    "finished",
                                    parsed_code if parsed_code not in (None, 0) else 1,
                                )
                            elif bg_status in {"cancelled", "killed"}:
                                exec_state, code = "cancelled", None
                            elif bg_status == "timed_out":
                                exec_state, code = "timed_out", None
                            else:
                                exec_state, code = "unknown", None
                            for check_id in bg_check_ids:
                                self.checks[check_id] = CheckEvidence(
                                    check_id=check_id,
                                    started_revision=bg_started_rev,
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
                    and not _is_non_mutating_shell_command(cmd)
                ):
                    self.revision += 1
                    self.has_mutations = True
                return

            execution = str(meta.get("execution") or "").strip()
            exit_code = meta.get("exit_code")
            if run_in_bg:
                execution = "running"
                exit_code = None
                tid = str(meta.get("task_id") or "").strip()
                if not tid:
                    tid_match = _BG_TASK_ID_RE.search(content_text)
                    if tid_match:
                        tid = tid_match.group(1).strip()
                if tid:
                    self._bg_tasks[tid] = (check_ids, started_revision)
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

    def feedback_outcome(self) -> str:
        """供 RSI 归因的客观终态：success / failed / neutral。

        只有改动过工作区的回合才有资格计成败：纯问答，或用户只是让跑一遍测试，
        都不能说明注入的规则与经验有没有用。语法检查通过证据太弱，按 neutral 处理。
        """
        with self._lock:
            if not self.has_mutations:
                return "neutral"
            states = {
                cid: check_state(ev, current=self.revision)
                for cid, ev in self.checks.items()
            }
        if "failed" in states.values():
            return "failed"
        if "passed" in (states.get("test"), states.get("build")):
            return "success"
        return "neutral"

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

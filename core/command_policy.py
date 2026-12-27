import fnmatch
import os
import re
import shlex
import sys

from collections.abc import Mapping

from core.permission_policy import PermissionRisk


_INLINE_EXEC_FLAGS = {
    "-c",
    "-e",
    "--eval",
    "-command",
    "-encodedcommand",
    "/c",
    "/k",
    "-m",
    "-p",
}
_SCRIPT_EVAL_EXECUTABLES = {"node", "nodejs", "perl", "ruby", "php"}
_SHELL_EXECUTABLES = {"sh", "bash", "zsh", "dash", "ksh", "ash"}
_POWERSHELL_EXECUTABLES = {"powershell", "pwsh"}
_SAFE_PYTHON_MODULES = frozenset({
    "py_compile",
    "compileall",
    "ast",
    "dis",
    "tokenize",
    "json.tool",
    "inspect",
    "pytest",
    "unittest",
    "mypy",
    "ruff",
    "flake8",
    "black",
    "isort",
})
_READONLY_PYTHON_MODULES = frozenset({
    "py_compile",
    "ast",
    "dis",
    "tokenize",
    "json.tool",
})
_QUERY_FLAGS = {"-v", "--version", "-version", "-h", "--help"}
_UNSAFE_COMMAND_TEXT = (";", "&", "|", "<", ">", "`", "\r", "\n", "$(", "${")
_FIND_UNSAFE_FLAGS = frozenset({
    "-delete",
    "-exec",
    "-execdir",
    "-ok",
    "-okdir",
    "-fprint",
    "-fprint0",
    "-fprintf",
    "-fls",
})
_PYTHON_SAFE_NOARG_FLAGS = frozenset({
    "-b",
    "-bb",
    "-B",
    "-E",
    "-I",
    "-O",
    "-OO",
    "-P",
    "-q",
    "-s",
    "-S",
    "-u",
    "-v",
    "-vv",
})
_PYTHON_SAFE_VALUE_FLAGS = frozenset({"-W", "-X"})
_PYTHON_OR_PIP = re.compile(r"(?:python|pip)(?:\d+(?:\.\d+)*)?(?:\.exe)?\Z", re.IGNORECASE)
_QUERY_GIT_SUBCOMMANDS = {
    "status",
    "diff",
    "log",
    "show",
    "rev-parse",
    "ls-files",
    "ls-tree",
    "cat-file",
    "blame",
    "shortlog",
    "describe",
    "whatchanged",
    "grep",
    "diff-tree",
    "merge-base",
}
_GIT_BRANCH_WRITE_FLAGS = {
    "-d",
    "-m",
    "-c",
    "--delete",
    "--move",
    "--copy",
    "--edit-description",
    "--set-upstream-to",
    "--unset-upstream",
}
_GIT_BRANCH_QUERY_FLAGS = {
    "-a",
    "--all",
    "-r",
    "--remotes",
    "-l",
    "--list",
    "-v",
    "-vv",
    "--verbose",
    "--show-current",
    "--contains",
    "--no-contains",
    "--merged",
    "--no-merged",
    "--sort",
    "--format",
}
_GIT_TAG_QUERY_FLAGS = {"-l", "--list", "-n", "--sort", "--contains", "--points-at"}
_GIT_REMOTE_QUERY_SUBS = {"-v", "--verbose", "show", "get-url"}
_DELETE_COMMANDS = {"rm", "del", "erase", "rd", "rmdir", "remove-item"}
_PROCESS_KILL_COMMANDS = {"kill", "pkill", "taskkill", "stop-process"}
_PACKAGE_MUTATION_PAIRS = {
    ("pip", "install"),
    ("pip", "uninstall"),
    ("npm", "install"),
    ("npm", "uninstall"),
    ("npm", "remove"),
    ("npm", "update"),
    ("pnpm", "add"),
    ("pnpm", "install"),
    ("pnpm", "remove"),
    ("yarn", "add"),
    ("yarn", "install"),
    ("yarn", "remove"),
    ("cargo", "install"),
    ("cargo", "uninstall"),
}
_QUERY_COMMANDS = {
    "cat",
    "dir",
    "findstr",
    "get-childitem",
    "get-content",
    "head",
    "ls",
    "pwd",
    "rg",
    "ripgrep",
    "select-string",
    "tail",
    "test-path",
    "tree",
    "type",
    "wc",
    "where",
    "where.exe",
    "which",
    "whoami",
    "get-date",
    "get-process",
    "get-service",
    "get-item",
    "get-itemproperty",
    "get-location",
    "get-filehash",
    "get-computerinfo",
    "get-volume",
    "get-nettcpconnection",
    "get-alias",
    "get-command",
    "get-module",
    "get-help",
    "get-member",
    "resolve-path",
    "split-path",
    "join-path",
    "echo",
    "write-output",
    "more",
}
# 管道对象筛选/格式化工具：仅在不带 {} 脚本块参数时按纯读处理，防止 @{e={...}} 注入
_QUERY_PIPELINE_TOOLS = frozenset({
    "select-object",
    "where-object",
    "sort-object",
    "measure-object",
    "group-object",
    "format-table",
    "format-list",
    "format-wide",
    "out-string",
})
_VERSION_QUERY_COMMANDS = {
    "cargo",
    "java",
    "mvn",
    "node",
    "npm",
    "pip",
    "pnpm",
    "python",
    "yarn",
}

# ---------------------------------------------------------------------------
# 敏感信息脱敏：命令回显/日志/持久化前屏蔽内联凭据，
# 避免 export TOKEN=sk-... 这类命令把密钥明文喂回模型或写入磁盘记录
# ---------------------------------------------------------------------------
_SK_KEY_RE = re.compile(r"\bsk-[A-Za-z0-9_-]{4,}")
_SENSITIVE_KV_RE = re.compile(
    r"(?i)\b(api[_-]?key|access[_-]?token|auth[_-]?token|token|secret|password|passwd|pwd)"
    r"(\s*[=:]\s*['\"]?)([^\s'\";&|]+)"
)
_BEARER_RE = re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]{8,}")


def redact_sensitive_text(text):
    """对命令/日志文本中的内联凭据做脱敏（替换为 ***）。"""
    redacted = str(text or "")
    redacted = _SK_KEY_RE.sub("sk-***", redacted)
    redacted = _SENSITIVE_KV_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}***", redacted)
    redacted = _BEARER_RE.sub(lambda m: f"{m.group(1)}***", redacted)
    return redacted

_CATASTROPHIC_COMMAND_PATTERNS = (
    re.compile(r":\s*\(\s*\)\s*\{\s*:\s*\|:\s*&\s*\}\s*;\s*:", re.IGNORECASE),
    re.compile(
        r">\s*/dev/(?:[sh]d[a-z]|nvme\d+n\d+|mmcblk\d+|loop\d+|rdisk\d+|disk\d+)",
        re.IGNORECASE,
    ),
    re.compile(r"\bdd\s+[^\r\n]*\bof\s*=\s*/dev/", re.IGNORECASE),
    re.compile(r"\bmkfs(?:\.[a-z0-9]+)?\s+", re.IGNORECASE),
    re.compile(
        r"\b(?:curl|wget)\b[^\r\n|]*\|\s*(?:sudo\s+)?(?:sh|bash|zsh|ksh)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:curl|wget)\b[^\r\n|]*\|\s*(?:sudo\s+)?(?:python\d*(?:\.exe)?|perl|ruby)\b",
        re.IGNORECASE,
    ),
    # base64 解码后管道执行：载荷被编码混淆，静态审查不可见
    re.compile(
        r"\bbase64\b[^\r\n|]*(?:\s-d\b|--decode\b)[^\r\n]*\|\s*(?:sudo\s+)?"
        r"(?:sh|bash|zsh|ksh|python\d*(?:\.exe)?|perl)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:powershell|pwsh)(?:\.exe)?\b[^\r\n]*\s-(?:enc|ec|encodedcommand)\b",
        re.IGNORECASE,
    ),
    re.compile(r"^\s*(?:format(?:\.com)?\s+[a-z]:|reboot\b|halt\b|poweroff\b|shutdown\s+(?:/s|/r|-h|-r)\b)", re.IGNORECASE),
)


def _shell_segments(text):
    return [part.strip() for part in re.split(r"(?:&&|\|\||[;&])", text) if part.strip()]


def _normalize_delete_target(target, *, workdir=None):
    text = str(target or "").strip().strip("\"'")
    if not text:
        return ""
    expanded = os.path.expandvars(os.path.expanduser(text))
    if not os.path.isabs(expanded):
        try:
            if workdir is None:
                from core.workspace_context import get_workdir

                workdir = str(get_workdir())
            expanded = os.path.join(str(workdir), expanded)
        except Exception:
            return ""
    try:
        return os.path.normcase(os.path.realpath(os.path.abspath(expanded)))
    except (OSError, TypeError, ValueError):
        return ""


def _is_protected_delete_target(target, *, workdir=None, home=None):
    candidate = _normalize_delete_target(target, workdir=workdir)
    if not candidate:
        return False
    protected_values = [workdir]
    protected_values.append(home if home is not None else os.path.expanduser("~"))
    for protected_value in protected_values:
        protected = _normalize_delete_target(protected_value, workdir=workdir)
        if not protected:
            continue
        try:
            common = os.path.commonpath((candidate, protected))
        except ValueError:
            continue
        if os.path.normcase(common) == candidate:
            return True
    return False


def _dangerous_rm(segment, *, workdir=None, home=None):
    try:
        tokens = shlex.split(segment, posix=os.name != "nt")
    except ValueError:
        return False
    if tokens and tokens[0].lower() == "sudo":
        tokens = tokens[1:]
    if not tokens or tokens[0].lower() != "rm":
        return False
    recursive = force = False
    targets = []
    for token in tokens[1:]:
        lower = token.lower()
        if lower in {"--recursive", "--force", "--no-preserve-root", "--preserve-root"}:
            recursive |= lower == "--recursive"
            force |= lower == "--force"
        elif token.startswith("-") and token != "-":
            flags = token.lstrip("-").lower()
            recursive |= "r" in flags
            force |= "f" in flags
        else:
            targets.append(token)
    # 灾难性目标：根路径/家目录/通配符，以及纯变量展开目标（$VAR/${VAR}/%VAR%）。
    # 纯变量目标的实际取值静态不可见，递归强制删除等同于未审查的 rm -rf /。
    catastrophic_target = re.compile(
        r"^(?:/(?:\*|\.\*|\?)?|~(?:/(?:\*|\.\*|\?))?|\$HOME(?:/(?:\*|\.\*|\?))?|\.(?:/(?:\*|\.\*|\?))?|\*|\.\*|\?"
        r"|\$\{?[A-Za-z_][A-Za-z0-9_]*\}?|%[A-Za-z_][A-Za-z0-9_]*%)$",
        re.IGNORECASE,
    )
    return recursive and force and any(
        catastrophic_target.fullmatch(target.strip("\"'"))
        or _is_protected_delete_target(target, workdir=workdir, home=home)
        for target in targets
    )


def _dangerous_windows_delete(segment, *, workdir=None, home=None):
    command_match = re.match(r"^(?:cmd(?:\.exe)?\s+/(?:c|k)\s+)?(del|erase|rd|rmdir)\b(.*)$", segment, re.IGNORECASE)
    if not command_match:
        return False
    body = command_match.group(2)
    flags = set(re.findall(r"(?:^|\s)/([a-z])(?=\s|$)", body, re.IGNORECASE))
    root_target = re.search(r"(?:^|\s)[\"']?(?:[a-z]:\\|\\\\)[\"']?(?=\s|$)", body, re.IGNORECASE)
    recursive = "s" in {flag.lower() for flag in flags}
    forceful = command_match.group(1).lower() in {"rd", "rmdir"} or "q" in {
        flag.lower() for flag in flags
    }
    try:
        body_tokens = shlex.split(body, posix=False)
    except ValueError:
        body_tokens = []
    targets = [token for token in body_tokens if not token.startswith("/")]
    protected_target = any(
        _is_protected_delete_target(target, workdir=workdir, home=home)
        for target in targets
    )
    return recursive and forceful and (bool(root_target) or protected_target)


def _dangerous_powershell_delete(segment, *, workdir=None, home=None):
    command = re.match(r"^\s*(?:powershell|pwsh)(?:\.exe)?\b", segment, re.IGNORECASE)
    if command:
        match = re.search(r"\b(Remove-Item|Format-Volume)\b(.*)$", segment, re.IGNORECASE)
    else:
        match = re.match(r"^\s*(Remove-Item|Format-Volume)\b(.*)$", segment, re.IGNORECASE)
    if not match:
        return False
    if match.group(1).lower() == "format-volume":
        return True
    body = match.group(2)
    recursive = re.search(
        r"(?:^|\s)-(?:Recurse|R)(?=\s|$|[\"'])",
        body,
        re.IGNORECASE,
    ) is not None
    forceful = re.search(
        r"(?:^|\s)-(?:Force|F)(?=\s|$|[\"'])",
        body,
        re.IGNORECASE,
    ) is not None
    root_target = re.search(
            r"(?:^|\s|[\"'])(?:[a-z]:\\+|\\\\|~(?:[/\\]|$)|\$HOME(?:[/\\]|$)|[*.?])(?=\s|$|[\"'])",
            body,
            re.IGNORECASE,
        ) is not None
    try:
        body_tokens = shlex.split(body, posix=False)
    except ValueError:
        body_tokens = []
    targets = []
    consume_path = False
    for token in body_tokens:
        lowered = token.lower()
        if consume_path:
            targets.append(token)
            consume_path = False
        elif lowered in {"-path", "-literalpath"}:
            consume_path = True
        elif not token.startswith("-"):
            targets.append(token)
    protected_target = any(
        _is_protected_delete_target(target, workdir=workdir, home=home)
        for target in targets
    )
    return recursive and forceful and (root_target or protected_target)


_PROTECTED_SELF_PROCESS_NAMES = frozenset(
    {"y-code", "ycode", "xingyaocode", "xingyaocode-desktop"}
)


def _normalize_process_name(raw: str) -> str:
    text = str(raw or "").strip().strip("\"'")
    if not text:
        return ""
    name = os.path.basename(text).lower()
    if name.endswith(".exe"):
        name = name[:-4]
    return name


def _protected_process_names(self_exe: str | None = None) -> frozenset[str]:
    names = set(_PROTECTED_SELF_PROCESS_NAMES)
    exe_path = getattr(sys, "executable", "") if self_exe is None else self_exe
    exe_name = _normalize_process_name(exe_path)
    if exe_name:
        names.add(exe_name)
    return frozenset(names)


def _matches_protected_process(target: str, protected_names: frozenset[str]) -> bool:
    raw = str(target or "").strip().strip("\"'")
    if not raw:
        return False
    norm = _normalize_process_name(raw)
    if not norm:
        return False
    if any(ch in norm for ch in ("*", "?", "[")):
        for name in protected_names:
            if fnmatch.fnmatchcase(name, norm) or fnmatch.fnmatchcase(f"{name}.exe", norm):
                return True
        return False
    return norm in protected_names


def _parse_int_targets(raw: str) -> list[int]:
    results: list[int] = []
    for part in str(raw or "").split(","):
        cleaned = part.strip().strip("\"'")
        if not cleaned:
            continue
        try:
            results.append(int(cleaned))
        except ValueError:
            continue
    return results


def _split_tokens_loose(command: str) -> list[str]:
    try:
        return shlex.split(command, posix=False)
    except ValueError:
        return str(command or "").split()


def _strip_outer_quotes(text: str) -> str:
    stripped = text.strip()
    if len(stripped) >= 2 and stripped[0] == stripped[-1] and stripped[0] in {"'", '"'}:
        return stripped[1:-1]
    return stripped


def _split_unquoted(text: str, *, pipes_only: bool = False) -> list[str]:
    parts: list[str] = []
    buf: list[str] = []
    in_single = False
    in_double = False
    i = 0
    length = len(text)
    while i < length:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < length else ""
        if ch == "'" and not in_double:
            in_single = not in_single
            buf.append(ch)
            i += 1
            continue
        if ch == '"' and not in_single:
            in_double = not in_double
            buf.append(ch)
            i += 1
            continue
        if not in_single and not in_double:
            if pipes_only:
                if ch == "|" and nxt != "|":
                    parts.append("".join(buf).strip())
                    buf.clear()
                    i += 1
                    continue
                if ch == "|" and nxt == "|":
                    buf.append("||")
                    i += 2
                    continue
            else:
                if (ch == "&" and nxt == "&") or (ch == "|" and nxt == "|"):
                    parts.append("".join(buf).strip())
                    buf.clear()
                    i += 2
                    continue
                if ch in {";", "&"}:
                    parts.append("".join(buf).strip())
                    buf.clear()
                    i += 1
                    continue
        buf.append(ch)
        i += 1
    parts.append("".join(buf).strip())
    return [part for part in parts if part]


def _unwrap_shell_wrapper(segment: str) -> str:
    current = str(segment or "").strip()
    for _ in range(4):
        tokens = _split_tokens_loose(current)
        if not tokens:
            break
        exe = _normalize_process_name(tokens[0])
        if exe == "sudo" and len(tokens) > 1:
            current = " ".join(tokens[1:]).strip()
            continue
        if exe == "cmd" and len(tokens) >= 3 and tokens[1].lower() in {"/c", "/k"}:
            rest = tokens[2:]
            current = _strip_outer_quotes(rest[0]) if len(rest) == 1 else " ".join(rest)
            continue
        if exe in {"powershell", "pwsh"} and len(tokens) >= 2:
            value_flags = {
                "-executionpolicy",
                "-ep",
                "-windowstyle",
                "-w",
                "-inputformat",
                "-if",
                "-outputformat",
                "-of",
                "-version",
                "-v",
                "-configurationname",
                "-workingdirectory",
                "-wd",
            }
            idx = 1
            unwrapped = None
            while idx < len(tokens):
                flag = tokens[idx].strip("\"'").lower()
                if flag in {"-command", "-c"}:
                    rest = tokens[idx + 1 :]
                    if rest:
                        unwrapped = (
                            _strip_outer_quotes(rest[0])
                            if len(rest) == 1
                            else " ".join(rest)
                        )
                    break
                if flag in value_flags:
                    idx += 2
                    continue
                if flag.startswith("-"):
                    idx += 1
                    continue
                break
            if unwrapped is not None:
                current = unwrapped.strip()
                continue
        if exe in _SHELL_EXECUTABLES and len(tokens) >= 3 and tokens[1].lower() == "-c":
            rest = tokens[2:]
            current = _strip_outer_quotes(rest[0]) if len(rest) == 1 else " ".join(rest)
            continue
        break
    return current


def _dangerous_stop_process_args(
    args: list[str], *, self_pid: int, protected_names: frozenset[str]
) -> bool:
    expect_kind: str | None = None
    saw_named_target = False
    skip_value_flags = {
        "-erroraction",
        "-ea",
        "-warningaction",
        "-wa",
        "-informationaction",
        "-infa",
        "-outvariable",
        "-ov",
        "-errorvariable",
        "-ev",
        "-inputobject",
    }
    for token in args:
        cleaned = token.strip().strip("\"'")
        lower = cleaned.lower()
        if not cleaned:
            continue
        if lower in {"-id", "-pid", "/id", "/pid"}:
            expect_kind = "id"
            saw_named_target = True
            continue
        if lower.startswith(("-id:", "-pid:", "/id:", "/pid:")):
            suffix = cleaned.split(":", 1)[1]
            if self_pid in _parse_int_targets(suffix):
                return True
            expect_kind = None
            saw_named_target = True
            continue
        if lower in {"-name", "-processname", "/name", "/processname"}:
            expect_kind = "name"
            saw_named_target = True
            continue
        if lower.startswith(("-name:", "-processname:", "/name:", "/processname:")):
            suffix = cleaned.split(":", 1)[1]
            if any(
                _matches_protected_process(item, protected_names)
                for item in suffix.split(",")
            ):
                return True
            expect_kind = None
            saw_named_target = True
            continue
        if lower in skip_value_flags:
            expect_kind = "skip"
            continue
        if lower.startswith("-"):
            expect_kind = None
            continue
        if expect_kind == "skip":
            expect_kind = None
            continue
        if expect_kind == "id":
            if self_pid in _parse_int_targets(cleaned):
                return True
            expect_kind = None
            continue
        if expect_kind == "name":
            if any(
                _matches_protected_process(item, protected_names)
                for item in cleaned.split(",")
            ):
                return True
            expect_kind = None
            continue
        if not saw_named_target and self_pid in _parse_int_targets(cleaned):
            return True
    return False


def _dangerous_self_kill_command(
    cmd_text: str, *, self_pid: int, protected_names: frozenset[str]
) -> bool:
    tokens = _split_tokens_loose(cmd_text)
    while tokens and _normalize_process_name(tokens[0]) == "sudo":
        tokens = tokens[1:]
    if not tokens:
        return False
    exe = _normalize_process_name(tokens[0])
    args = tokens[1:]

    if exe == "taskkill":
        expect_kind: str | None = None
        for token in args:
            cleaned = token.strip().strip("\"'")
            lower = cleaned.lower()
            if not cleaned:
                continue
            if lower in {"/pid", "-pid"}:
                expect_kind = "pid"
                continue
            if lower.startswith(("/pid:", "-pid:")):
                suffix = cleaned.split(":", 1)[1]
                if self_pid in _parse_int_targets(suffix):
                    return True
                expect_kind = None
                continue
            if lower in {"/im", "-im"}:
                expect_kind = "im"
                continue
            if lower.startswith(("/im:", "-im:")):
                suffix = cleaned.split(":", 1)[1]
                if _matches_protected_process(suffix, protected_names):
                    return True
                expect_kind = None
                continue
            if expect_kind == "pid":
                if self_pid in _parse_int_targets(cleaned):
                    return True
                expect_kind = None
                continue
            if expect_kind == "im":
                if _matches_protected_process(cleaned, protected_names):
                    return True
                expect_kind = None
                continue
        return False

    if exe in {"stop-process", "spps"}:
        return _dangerous_stop_process_args(
            args, self_pid=self_pid, protected_names=protected_names
        )

    if exe == "kill":
        if any(
            token.strip("\"'").lower().split(":", 1)[0]
            in {"-id", "-pid", "-name", "-processname"}
            for token in args
        ):
            return _dangerous_stop_process_args(
                args, self_pid=self_pid, protected_names=protected_names
            )
        after_double_dash = False
        saw_signal = False
        skip_next = False
        for token in args:
            cleaned = token.strip().strip("\"'")
            if not cleaned:
                continue
            if skip_next:
                skip_next = False
                continue
            if not after_double_dash:
                if cleaned == "--":
                    after_double_dash = True
                    continue
                lower = cleaned.lower()
                if lower in {"-s", "-signal", "--signal"}:
                    saw_signal = True
                    skip_next = True
                    continue
                if lower.startswith("--signal="):
                    saw_signal = True
                    continue
                if cleaned.startswith("-") and cleaned != "-1" and not saw_signal:
                    saw_signal = True
                    continue
            for val in _parse_int_targets(cleaned):
                if val in {self_pid, 0, -1}:
                    return True
        return False

    if exe in {"pkill", "killall"}:
        value_flags = {"-u", "-g", "-t", "-p", "-s", "--signal"}
        skip_next = False
        full_cmdline = False
        for token in args:
            cleaned = token.strip().strip("\"'")
            if not cleaned:
                continue
            if skip_next:
                skip_next = False
                continue
            if cleaned in {"-F", "--pidfile"}:
                skip_next = True
                continue
            if cleaned == "-f" or cleaned == "--full":
                full_cmdline = True
                continue
            if cleaned.lower() in value_flags:
                skip_next = True
                continue
            if cleaned.startswith("-"):
                continue
            if _matches_protected_process(cleaned, protected_names):
                return True
            if full_cmdline:
                lowered = cleaned.lower()
                if any(name in lowered for name in protected_names):
                    return True
        return False

    return False


def _get_process_targets_self(
    cmd_text: str, *, self_pid: int, protected_names: frozenset[str]
) -> bool:
    tokens = _split_tokens_loose(cmd_text)
    if not tokens or _normalize_process_name(tokens[0]) not in {"get-process", "gps", "ps"}:
        return False
    expect_kind: str | None = None
    saw_named_target = False
    for token in tokens[1:]:
        cleaned = token.strip().strip("\"'")
        lower = cleaned.lower()
        if not cleaned:
            continue
        if lower in {"-id", "-pid"}:
            expect_kind = "id"
            saw_named_target = True
            continue
        if lower.startswith(("-id:", "-pid:")):
            if self_pid in _parse_int_targets(cleaned.split(":", 1)[1]):
                return True
            expect_kind = None
            saw_named_target = True
            continue
        if lower in {"-name", "-processname"}:
            expect_kind = "name"
            saw_named_target = True
            continue
        if lower.startswith(("-name:", "-processname:")):
            if any(
                _matches_protected_process(item, protected_names)
                for item in cleaned.split(":", 1)[1].split(",")
            ):
                return True
            expect_kind = None
            saw_named_target = True
            continue
        if lower.startswith("-"):
            expect_kind = None
            continue
        if expect_kind == "id":
            if self_pid in _parse_int_targets(cleaned):
                return True
            expect_kind = None
            continue
        if expect_kind == "name" or not saw_named_target:
            if any(
                _matches_protected_process(item, protected_names)
                for item in cleaned.split(",")
            ):
                return True
            expect_kind = None
    return False


def _dangerous_self_kill_pipeline(
    segment: str, *, self_pid: int, protected_names: frozenset[str]
) -> bool:
    unwrapped = _unwrap_shell_wrapper(segment)
    for sub_stmt in _split_unquoted(unwrapped):
        stages = _split_unquoted(sub_stmt, pipes_only=True)
        if any(
            _dangerous_self_kill_command(
                stage, self_pid=self_pid, protected_names=protected_names
            )
            for stage in stages
        ):
            return True
        if len(stages) >= 2:
            has_kill_sink = any(
                (_split_tokens_loose(stage) and _normalize_process_name(_split_tokens_loose(stage)[0]) in {"stop-process", "spps", "kill"})
                for stage in stages[1:]
            )
            if has_kill_sink and any(
                _get_process_targets_self(
                    stage, self_pid=self_pid, protected_names=protected_names
                )
                for stage in stages[:-1]
            ):
                return True
    return False


def is_dangerous_command(
    command: str,
    *,
    workdir=None,
    home=None,
    self_pid: int | None = None,
    self_exe: str | None = None,
) -> bool:
    text = str(command or "").strip()
    if not text:
        return False
    if any(pattern.search(text) for pattern in _CATASTROPHIC_COMMAND_PATTERNS):
        return True
    resolved_pid = os.getpid() if self_pid is None else int(self_pid)
    protected_names = _protected_process_names(self_exe)
    return any(
        _dangerous_rm(segment, workdir=workdir, home=home)
        or _dangerous_windows_delete(segment, workdir=workdir, home=home)
        or _dangerous_powershell_delete(segment, workdir=workdir, home=home)
        or _dangerous_self_kill_pipeline(
            segment, self_pid=resolved_pid, protected_names=protected_names
        )
        for segment in _shell_segments(text)
    )


def _has_unsafe_unquoted_syntax(
    command: str, *, single_quotes_are_literal: bool = False
) -> bool:
    """检测未加引号的子表达式/脚本块括号，以及 cmd 下的单引号元字符注入。"""
    in_single = False
    in_double = False
    i = 0
    length = len(command)
    while i < length:
        ch = command[i]
        nxt = command[i + 1] if i + 1 < length else ""
        if ch in {"\r", "\n"}:
            return True
        if not in_single and (command[i : i + 2] in {"$(", "${"} or ch == "`"):
            return True
        if os.name != "nt" and not in_single and ch == "\\" and i + 1 < length:
            i += 2
            continue
        if not single_quotes_are_literal and ch == "'" and not in_double:
            in_single = not in_single
            i += 1
            continue
        if ch == '"' and not in_single:
            in_double = not in_double
            i += 1
            continue
        if in_single and os.name == "nt" and ch in {"&", "<", ">", ";"}:
            return True
        if not in_single and not in_double:
            if ch in {"(", ")", "{", "}"}:
                return True
            if single_quotes_are_literal and ch in {"&", "|", "<", ">", ";", "^"}:
                return True
        i += 1
    return in_single or in_double


def _safe_tokens(
    command: str, *, single_quotes_are_literal: bool = False
) -> tuple[str, ...] | None:
    if not isinstance(command, str) or not command.strip():
        return None
    if any(fragment in command for fragment in _UNSAFE_COMMAND_TEXT):
        return None
    if _has_unsafe_unquoted_syntax(
        command, single_quotes_are_literal=single_quotes_are_literal
    ):
        return None
    try:
        tokens = tuple(shlex.split(command, posix=os.name != "nt"))
    except ValueError:
        return None
    return tokens or None


def _is_python_or_pip(executable: str) -> bool:
    name = os.path.basename(executable.strip('"'))
    return _PYTHON_OR_PIP.fullmatch(name) is not None


def _is_git_command(executable: str) -> bool:
    return executable in {"git", "git.exe"}


def _extract_python_module(tokens: tuple[str, ...]) -> tuple[str, tuple[str, ...]] | None:
    """仅当 -m 是 Python 的首个执行选择器时返回 (模块名小写, 模块后续参数)。"""
    i = 1
    n = len(tokens)
    while i < n:
        tok = tokens[i]
        if tok == "--":
            return None
        if tok == "-m":
            if i + 1 < n and tokens[i + 1]:
                return tokens[i + 1].lower(), tokens[i + 2 :]
            return None
        if tok.startswith("-m") and len(tok) > 2:
            return tok[2:].lower(), tokens[i + 1 :]
        if tok in _PYTHON_SAFE_NOARG_FLAGS:
            i += 1
            continue
        if tok in _PYTHON_SAFE_VALUE_FLAGS:
            i += 2
            continue
        if any(tok.startswith(prefix) and len(tok) > len(prefix) for prefix in _PYTHON_SAFE_VALUE_FLAGS):
            i += 1
            continue
        # 碰到脚本文件、-c 或其它未识别参数，不再视为纯 -m 启动
        return None
    return None


def _is_readonly_json_tool_args(args: tuple[str, ...]) -> bool:
    """python -m json.tool 接受 [infile [outfile]]；超过 1 个位置参数会写磁盘。"""
    positional = 0
    i = 0
    while i < len(args):
        tok = args[i]
        low = tok.lower()
        if low == "--indent":
            i += 2
            continue
        if low.startswith("-"):
            i += 1
            continue
        positional += 1
        if positional > 1:
            return False
        i += 1
    return True


def _has_inline_exec_flag(tokens: tuple[str, ...]) -> bool:
    executable = _normalized_executable(tokens[0])
    is_python = _is_python_or_pip(tokens[0])
    is_shell = executable in _SHELL_EXECUTABLES
    is_script_eval = executable in _SCRIPT_EVAL_EXECUTABLES
    if is_python:
        # 仅在首个执行选择器之前扫描 Python 解释器参数，防止 -c"..." 或脚本后伪造 -m
        i = 1
        while i < len(tokens):
            tok = tokens[i]
            flag = tok.lower()
            if flag == "-c" or (flag.startswith("-c") and len(flag) > 2):
                return True
            if flag == "-m":
                module_name = tokens[i + 1].lower() if i + 1 < len(tokens) else ""
                return module_name not in _SAFE_PYTHON_MODULES
            if flag.startswith("-m") and len(flag) > 2:
                return flag[2:] not in _SAFE_PYTHON_MODULES
            if tok in _PYTHON_SAFE_NOARG_FLAGS:
                i += 1
                continue
            if tok in _PYTHON_SAFE_VALUE_FLAGS:
                i += 2
                continue
            if any(tok.startswith(p) and len(tok) > len(p) for p in _PYTHON_SAFE_VALUE_FLAGS):
                i += 1
                continue
            break
        return False
    i = 1
    while i < len(tokens):
        flag = tokens[i].lower()
        if flag in {"-command", "-encodedcommand"}:
            return True
        if flag in {"/c", "/k"} and executable == "cmd":
            return True
        if (flag == "-c" or (flag.startswith("-c") and len(flag) > 2)) and (
            is_shell or is_script_eval
        ):
            return True
        if (
            flag in {"-e", "--eval"}
            or flag.startswith("--eval=")
            or (flag.startswith("-e") and len(flag) > 2)
        ) and (is_script_eval or is_shell):
            return True
        if (flag == "-p" or (flag.startswith("-p") and len(flag) > 2)) and executable in {
            "perl",
            "ruby",
        }:
            return True
        if (
            flag in {"-p", "--print"} or flag.startswith("--print=")
        ) and executable in {"node", "nodejs"}:
            return True
        i += 1
    return False


def _normalized_executable(token: str) -> str:
    executable = os.path.basename(token.strip('"')).lower()
    if executable.endswith(".exe"):
        executable = executable[:-4]
    return executable


def _has_dangerous_git_query_flag(raw_rest: tuple[str, ...]) -> bool:
    """拦截会执行外部命令或写文件的 git 查询标志（区分大小写，保留 git grep -o）。"""
    for raw in raw_rest:
        low = raw.lower()
        if (
            low == "--output"
            or low.startswith("--output=")
            or low == "--open-files-in-pager"
            or low.startswith("--open-files-in-pager=")
            or low == "--ext-diff"
            or low == "--textconv"
            or low == "--exec-path"
            or low.startswith("--exec-path=")
            or raw == "-O"
            or (raw.startswith("-O") and len(raw) > 2)
        ):
            return True
    return False


def _classify_git_command(raw_arguments: tuple[str, ...]) -> PermissionRisk:
    """精确区分只读 git 查询、安全选项查询与变更型 git 子命令。"""
    arguments = tuple(arg.lower() for arg in raw_arguments)
    if not arguments or (len(arguments) == 1 and arguments[0] in _QUERY_FLAGS):
        return PermissionRisk.QUERY
    sub = arguments[0]
    rest = arguments[1:]
    raw_rest = raw_arguments[1:]
    if sub in _QUERY_GIT_SUBCOMMANDS:
        if _has_dangerous_git_query_flag(raw_rest):
            return PermissionRisk.SENSITIVE_MUTATION
        return PermissionRisk.QUERY
    if sub == "branch":
        if any(arg in _GIT_BRANCH_WRITE_FLAGS for arg in rest):
            return PermissionRisk.SENSITIVE_MUTATION
        # 无参数或仅包含只读查询标志时视为 QUERY；含位置参数视为新建分支
        for arg in rest:
            if arg.startswith("--") and arg.split("=", 1)[0] in _GIT_BRANCH_QUERY_FLAGS:
                continue
            if arg in _GIT_BRANCH_QUERY_FLAGS:
                continue
            return PermissionRisk.SENSITIVE_MUTATION
        return PermissionRisk.QUERY
    if sub == "tag":
        if not rest:
            return PermissionRisk.QUERY
        if all(arg in _GIT_TAG_QUERY_FLAGS for arg in rest):
            return PermissionRisk.QUERY
        return PermissionRisk.SENSITIVE_MUTATION
    if sub == "remote":
        if not rest or rest[0] in _GIT_REMOTE_QUERY_SUBS:
            return PermissionRisk.QUERY
        return PermissionRisk.SENSITIVE_MUTATION
    if sub == "stash":
        if rest and rest[0] in {"list", "show"}:
            return PermissionRisk.QUERY
        return PermissionRisk.SENSITIVE_MUTATION
    if sub == "config":
        if rest and any(arg in {"--get", "--get-all", "--list", "-l", "--show-origin"} for arg in rest):
            positional = [arg for arg in rest if not arg.startswith("-")]
            if "--list" in rest or "-l" in rest or len(positional) <= 1:
                return PermissionRisk.QUERY
        return PermissionRisk.SENSITIVE_MUTATION
    return PermissionRisk.SENSITIVE_MUTATION


def _classify_single_command_tokens(
    tokens: tuple[str, ...], *, allow_chdir_query: bool = False
) -> PermissionRisk:
    if _has_inline_exec_flag(tokens):
        return PermissionRisk.SENSITIVE_MUTATION

    executable = _normalized_executable(tokens[0])
    arguments = tuple(token.lower() for token in tokens[1:])

    if allow_chdir_query and executable in {"cd", "set-location"}:
        return PermissionRisk.QUERY

    if executable == "git":
        return _classify_git_command(tokens[1:])

    if executable in _DELETE_COMMANDS or executable in _PROCESS_KILL_COMMANDS:
        return PermissionRisk.SENSITIVE_MUTATION

    if arguments and (executable, arguments[0]) in _PACKAGE_MUTATION_PAIRS:
        return PermissionRisk.SENSITIVE_MUTATION

    if _is_python_or_pip(tokens[0]):
        py_mod = _extract_python_module(tokens)
        if py_mod is not None:
            mod, mod_args = py_mod
            if mod in _READONLY_PYTHON_MODULES:
                if mod == "json.tool" and not _is_readonly_json_tool_args(mod_args):
                    return PermissionRisk.NORMAL_MUTATION
                return PermissionRisk.QUERY
            if mod in _SAFE_PYTHON_MODULES:
                return PermissionRisk.NORMAL_MUTATION

    if executable == "ruff" and arguments and arguments[0] == "check":
        if any(
            arg in {"--fix", "--fix-only", "--unsafe-fixes", "--add-noqa"}
            or arg.startswith("--fix=")
            for arg in arguments[1:]
        ):
            return PermissionRisk.NORMAL_MUTATION
        return PermissionRisk.QUERY

    if executable == "tsc":
        has_noemit = False
        emit_disabled = True
        for idx, arg in enumerate(arguments):
            if arg == "--emitdeclarationonly" or arg.startswith("--emitdeclarationonly="):
                emit_disabled = False
            elif arg == "--noemit":
                nxt = arguments[idx + 1] if idx + 1 < len(arguments) else ""
                if nxt in {"false", "0"}:
                    emit_disabled = False
                else:
                    has_noemit = True
            elif arg.startswith("--noemit="):
                val = arg.split("=", 1)[1]
                if val in {"false", "0"}:
                    emit_disabled = False
                elif val in {"true", "1"}:
                    has_noemit = True
        if has_noemit and emit_disabled:
            return PermissionRisk.QUERY

    if executable in {"rg", "ripgrep"}:
        if any(
            arg in {"--pre", "--pre-glob"}
            or arg.startswith("--pre=")
            or arg.startswith("--pre-glob=")
            for arg in arguments
        ):
            return PermissionRisk.SENSITIVE_MUTATION
        return PermissionRisk.QUERY

    if executable in _QUERY_COMMANDS:
        return PermissionRisk.QUERY

    if executable in _QUERY_PIPELINE_TOOLS:
        if any(
            ch in token
            for token in tokens[1:]
            for ch in ("{", "}", "(", ")")
        ):
            return PermissionRisk.NORMAL_MUTATION
        return PermissionRisk.QUERY

    if executable == "find":
        return (
            PermissionRisk.SENSITIVE_MUTATION
            if any(arg in _FIND_UNSAFE_FLAGS for arg in arguments)
            else PermissionRisk.QUERY
        )

    if arguments and executable in {"pip", "pip3"} and arguments[0] in {"list", "show", "freeze"}:
        return PermissionRisk.QUERY
    if arguments and executable == "npm" and arguments[0] in {"list", "ls", "view"}:
        return PermissionRisk.QUERY

    if (
        executable in _VERSION_QUERY_COMMANDS
        and len(arguments) == 1
        and arguments[0] in _QUERY_FLAGS
    ):
        return PermissionRisk.QUERY

    return PermissionRisk.NORMAL_MUTATION


def _split_safe_compound_segments(
    command: str, *, single_quotes_are_literal: bool = False
) -> list[tuple[str, ...]] | None:
    if not isinstance(command, str) or not command.strip():
        return None

    segments_raw: list[str] = []
    buf: list[str] = []
    in_single = False
    in_double = False
    i = 0
    length = len(command)
    while i < length:
        ch = command[i]
        nxt = command[i + 1] if i + 1 < length else ""
        if ch in {"\r", "\n"}:
            return None
        if not in_single and (command[i : i + 2] in {"$(", "${"} or ch == "`"):
            return None
        if os.name != "nt" and not in_single and ch == "\\" and i + 1 < length:
            buf.append(ch)
            buf.append(nxt)
            i += 2
            continue
        if not single_quotes_are_literal and ch == "'" and not in_double:
            in_single = not in_single
            buf.append(ch)
            i += 1
            continue
        if ch == '"' and not in_single:
            in_double = not in_double
            buf.append(ch)
            i += 1
            continue
        if in_single and os.name == "nt" and ch in {"&", "<", ">", ";"}:
            return None
        if not in_single and not in_double:
            if ch in {"<", ">", "(", ")", "{", "}"}:
                return None
            if single_quotes_are_literal and ch == "^":
                return None
            if ch == "&":
                if nxt == "&":
                    segments_raw.append("".join(buf))
                    buf.clear()
                    i += 2
                    continue
                return None
            if ch == "|":
                segments_raw.append("".join(buf))
                buf.clear()
                i += 2 if nxt == "|" else 1
                continue
            if ch == ";":
                segments_raw.append("".join(buf))
                buf.clear()
                i += 1
                continue
        buf.append(ch)
        i += 1

    if in_single or in_double:
        return None
    segments_raw.append("".join(buf))

    parsed: list[tuple[str, ...]] = []
    for raw in segments_raw:
        text = raw.strip()
        if not text:
            return None
        try:
            tokens = tuple(shlex.split(text, posix=os.name != "nt"))
        except ValueError:
            return None
        if not tokens:
            return None
        parsed.append(tokens)
    return parsed or None


_RISK_SEVERITY = {
    PermissionRisk.QUERY: 0,
    PermissionRisk.NORMAL_MUTATION: 1,
    PermissionRisk.SENSITIVE_MUTATION: 2,
    PermissionRisk.CATASTROPHIC: 3,
}


def classify_command_risk(
    command: str, *, workdir=None, home=None, shell_id: str = ""
) -> PermissionRisk:
    """Classify a shell command without executing or expanding it."""
    if is_dangerous_command(command, workdir=workdir, home=home):
        return PermissionRisk.CATASTROPHIC

    single_quotes_are_literal = _normalized_executable(str(shell_id or "")) == "cmd"
    tokens = _safe_tokens(
        command, single_quotes_are_literal=single_quotes_are_literal
    )
    if tokens is not None:
        return _classify_single_command_tokens(tokens)

    segments = _split_safe_compound_segments(
        command, single_quotes_are_literal=single_quotes_are_literal
    )
    if not segments:
        return PermissionRisk.SENSITIVE_MUTATION

    max_risk = PermissionRisk.QUERY
    last_idx = len(segments) - 1
    for idx, seg_tokens in enumerate(segments):
        risk = _classify_single_command_tokens(
            seg_tokens, allow_chdir_query=(idx < last_idx)
        )
        if _RISK_SEVERITY[risk] > _RISK_SEVERITY[max_risk]:
            max_risk = risk
    return max_risk


def parse_manual_command_rule(command: str) -> tuple[str, ...]:
    if is_dangerous_command(command):
        raise ValueError("灾难性命令不能加入白名单")

    tokens = _safe_tokens(command)
    if tokens is None:
        raise ValueError("命令白名单不支持管道、串联、重定向或变量展开")
    if _has_inline_exec_flag(tokens):
        raise ValueError("内联解释器命令不能加入白名单")
    return tokens


def session_rule_for_command(command: str) -> tuple[str, ...] | None:
    tokens = _safe_tokens(command)
    if tokens is None:
        return None

    if _has_inline_exec_flag(tokens):
        return None

    executable = tokens[0]
    if len(tokens) == 1:
        return (executable,)
    if any(token.lower() in _QUERY_FLAGS for token in tokens[1:]):
        return tokens
    if tokens[1].startswith("-"):
        return tokens
    if _is_python_or_pip(executable):
        return executable, tokens[1]
    return executable, tokens[1]


def command_matches_session_rule(command: str, rule: tuple[str, ...]) -> bool:
    """Match a command against complete token elements of a session rule."""
    if not isinstance(rule, tuple) or not rule or not all(isinstance(item, str) for item in rule):
        return False
    tokens = _safe_tokens(command)
    if tokens is None:
        return False
    if _has_inline_exec_flag(tokens):
        return False
    if _session_rule_is_exact(rule):
        return tokens == rule
    return len(tokens) >= len(rule) and tokens[: len(rule)] == rule


def _session_rule_is_exact(rule: tuple[str, ...]) -> bool:
    return (
        len(rule) == 1
        or (len(rule) > 1 and rule[1].startswith("-"))
        or any(token.lower() in _QUERY_FLAGS for token in rule[1:])
    )


SHELL_ENV_POLICY_CONFIG_KEY = "shell_env_policy"
DEFAULT_SHELL_ENV_POLICY = {"inherit": "all", "exclude_sensitive": True}
DEFAULT_SENSITIVE_ENV_PATTERNS = ("*KEY*", "*SECRET*", "*TOKEN*", "*PASSWORD*")


def _env_pattern_list(value) -> list[str]:
    if isinstance(value, str):
        return [value] if value else []
    if isinstance(value, (list, tuple, set, frozenset)):
        return [item for item in value if isinstance(item, str) and item]
    return []


def _env_name_matches(name: str, patterns: list[str]) -> bool:
    upper = str(name).upper()
    return any(fnmatch.fnmatchcase(upper, pattern.upper()) for pattern in patterns)


def build_child_env(
    base_env: Mapping[str, str], *, policy: dict | None = None
) -> dict[str, str]:
    options = policy if isinstance(policy, dict) else {}
    base = dict(base_env) if isinstance(base_env, Mapping) else {}

    inherit = str(options.get("inherit", "all") or "all").strip().lower()
    if inherit == "none":
        env: dict[str, str] = {}
    else:
        env = {str(key): str(value) for key, value in base.items()}

    exclude_patterns: list[str] = []
    if options.get("exclude_sensitive", True):
        exclude_patterns.extend(DEFAULT_SENSITIVE_ENV_PATTERNS)
    exclude_patterns.extend(_env_pattern_list(options.get("exclude")))
    for name in list(env):
        if _env_name_matches(name, exclude_patterns):
            del env[name]

    include_only = _env_pattern_list(options.get("include_only"))
    if include_only:
        env = {
            name: value
            for name, value in env.items()
            if _env_name_matches(name, include_only)
        }

    fixed = options.get("set")
    if isinstance(fixed, Mapping):
        env.update({str(key): str(value) for key, value in fixed.items()})
    return env


def load_shell_env_policy() -> dict:
    resolved = dict(DEFAULT_SHELL_ENV_POLICY)
    try:
        import config

        data = config._load()
    except Exception:
        data = None
    user_policy = (
        data.get(SHELL_ENV_POLICY_CONFIG_KEY) if isinstance(data, dict) else None
    )
    if isinstance(user_policy, dict):
        resolved.update(user_policy)
    return resolved

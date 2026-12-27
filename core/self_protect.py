"""星瑶自身安装目录保护。

背景：GUI 在 full 权限 + 解除沙盒后，agent 能直接读自己的安装目录
（如 ``D:\\app\\XingYuan``，内含 exe 与 ``_internal``），有用户一句话就让
agent 把自家安装包解包分析了。这里提供一组纯函数给工具层做**失败关闭**的
硬拦截——命中即返回错误，不弹确认、不给放行选项。

边界（有意为之）：
- 只在打包环境生效。源码环境（``sys.frozen`` 为假且无 ``sys._MEIPASS``）
  ``install_root()`` 返回 None，所有判定恒为 False，正常开发不受影响。
- ``~/.ycode`` 数据目录的读取放行是用户明确要求的行为，本模块不参与，
  只额外提供凭据文件（config.json / mcp.json 及其 .bak）的判定供调用方使用。
- 命令层只要出现指向安装目录的路径就拦截（不再要求同时命中解包关键词）；
  工作目录层另行拦截 cwd 落在安装目录内的情形，防止用相对路径绕开。
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

__all__ = [
    "SELF_PROTECT_MESSAGE",
    "SELF_PROTECT_COMMAND_MESSAGE",
    "SELF_PROTECT_CWD_MESSAGE",
    "blocked_command_reason",
    "cwd_blocked_reason",
    "extract_command_paths",
    "install_root",
    "is_install_path",
    "is_protected_credential_path",
]

SELF_PROTECT_MESSAGE = (
    "🚨 星瑶自身的安装目录受保护，自动化读写已被拒绝。"
    "排查安装包请手动操作或联系开发者。"
)

SELF_PROTECT_COMMAND_MESSAGE = (
    "🚨 命令中出现星瑶安装目录路径，已被自身安装目录保护拒绝。"
    "排查安装包请手动操作或联系开发者。"
)

SELF_PROTECT_CWD_MESSAGE = (
    "🚨 当前工作目录位于星瑶安装目录内，命令执行已被拒绝。"
    "请在项目工作区内操作。"
)

# 顶层凭据/配置文件（不递归）：与 tool_adapters._YCODE_CREDENTIAL_BASENAMES 同口径
_CREDENTIAL_BASENAMES = frozenset(
    {"config.json", "config.json.bak", "mcp.json", "mcp.json.bak"}
)

# 解包 / 反编译 / DPAPI 解密关键词表。
# 注意：自 2026-11 起本表**不再参与** blocked_command_reason 的判定（命令层改为
# "出现安装目录路径即拦"）。保留它是作为文档性辅助信号：便于排查/审计时人工比对，
# 或将来做告警分级时使用。不要在判定逻辑里重新引入它，否则会退回"双命中"的漏洞。
_UNPACK_KEYWORDS = (
    "pyinstxtractor",
    "pyinste",
    "uncompyle6",
    "decompyle3",
    "pycdc",
    "pycdas",
    "xdis",
    "uncompyle",
    "cryptunprotectdata",
    "dpapi",
)


def _win32_long_path(path: str) -> str:
    """Windows 8.3 短名还原（best-effort）。

    与 ``core.harness.tool_adapters._win32_long_path`` 同口径；此处独立实现是为了
    避免 tool_adapters ↔ self_protect 的循环导入（tool_adapters 会在模块级导入本模块）。
    """
    if os.name != "nt":
        return path
    try:
        import ctypes

        buffer = ctypes.create_unicode_buffer(1024)
        result = ctypes.windll.kernel32.GetLongPathNameW(path, buffer, 1024)
        if 0 < result < 1024:
            return buffer.value
    except Exception:
        pass
    return path


def _normalize_path(value, base=None) -> str:
    """展开 ~ / 相对结构 / 符号链接 / 8.3 短名，再 normpath + normcase。

    相对路径按 ``base`` 展开（调用方应传命令/工具实际执行的工作目录）；
    ``base`` 为 None 时沿用 os.path.realpath 的进程 cwd 语义。不要把进程 cwd
    当作会话工作目录：GUI 进程 cwd 是安装根，普通相对路径会被误判进安装目录。
    """
    text = os.fspath(value) if hasattr(value, "__fspath__") else str(value)
    expanded = os.path.expanduser(text)
    if base is not None and not os.path.isabs(expanded):
        expanded = os.path.join(os.fspath(base), expanded)
    resolved = os.path.realpath(expanded)
    expanded_long = _win32_long_path(resolved)
    return os.path.normcase(os.path.normpath(expanded_long))


def _is_within(candidate: str, root: str) -> bool:
    """按相对路径段判断 candidate 是否等于 root 或位于 root 之下。

    不用字符串 startswith：``D:\\app\\XingYuan2`` 会以 ``D:\\app\\XingYuan`` 开头，
    字符串前缀判断会把兄弟目录误判为安装目录内。
    """
    try:
        relative = os.path.relpath(candidate, root)
    except ValueError:
        # Windows 跨盘符时 relpath 抛 ValueError
        return False
    if relative == os.curdir:
        return True
    if relative == os.pardir or relative.startswith(os.pardir + os.sep):
        return False
    return not os.path.isabs(relative)


def install_root() -> Path | None:
    """打包环境的安装根目录（exe 所在目录）；源码环境返回 None。"""
    try:
        frozen = bool(getattr(sys, "frozen", False))
        meipass = getattr(sys, "_MEIPASS", None)
        if not frozen and not meipass:
            return None
        executable = getattr(sys, "executable", "") or ""
        if not executable:
            return None
        return Path(executable).resolve().parent
    except Exception:
        return None


# ---------------------------------------------------------------------------
# 安装产物保护清单：只保护「属于星瑶自身」的文件，而不是整个安装目录树。
#
# 真实案例：用户把安装目录当工作目录用（D:\app\Ycode 里堆着他自己的
# _analyze.py、mytemp/、.ycode_tasks/ 等 32 个文件）。若按整棵树保护，用户在
# 那个目录下的读写与命令执行会全部被拒——防护就变成了破坏。因此这里用
# **产物黑名单**而不是目录白名单。
# ---------------------------------------------------------------------------
_PROTECTED_DIR_NAMES = frozenset({"_internal"})
# 只收安装产物才会出现的后缀；刻意不收 .zip/.pkg——用户自己的压缩包常放在
# 安装目录里，误伤代价高于收益（base_library.zip 走下面的精确文件名）。
_PROTECTED_SUFFIXES = (".exe", ".dll", ".pyd", ".pyz")
_PROTECTED_FILENAMES = frozenset(
    {"prompts.bin", "base_library.zip", "ycode_install_manifest.txt"}
)


def _install_relative(path, base=None) -> str | None:
    """返回 path 相对安装根目录的路径（正斜杠、小写）；不在安装根内返回 None。

    返回空串表示 path 就是安装根目录本身。相对路径按 ``base``（会话工作目录）
    展开，不是进程 cwd。
    """
    root = install_root()
    if root is None or not path:
        return None
    try:
        candidate = _normalize_path(path, base)
        root_norm = _normalize_path(root)
    except Exception:
        return None
    if not root_norm:
        return None
    if not _is_within(candidate, root_norm):
        return None
    try:
        relative = os.path.relpath(candidate, root_norm)
    except ValueError:
        return None
    if relative == os.curdir:
        return ""
    return relative.replace(os.sep, "/").lower()


def _is_protected_rel(relative: str) -> bool:
    """安装根内的相对路径是否属于受保护的安装产物。"""
    if not relative:
        # 安装根目录本身不算产物：它是用户可能正在工作的目录
        return False
    parts = relative.split("/")
    if parts[0] in _PROTECTED_DIR_NAMES:
        return True
    name = parts[-1]
    if name in _PROTECTED_FILENAMES:
        return True
    return name.endswith(_PROTECTED_SUFFIXES)


def is_install_path(path, base=None) -> bool:
    """路径是否指向受保护的星瑶安装产物（不是整个安装目录树）。

    保护范围刻意收窄到「星瑶自己的文件」：``_internal/`` 整个子树、安装根下的
    exe/dll/pyd/pyz，以及 prompts.bin 等少数产物文件。安装目录里的**用户文件**
    （脚本、笔记、临时目录）一律放行——真实案例里用户的安装目录同时是他的
    工作目录，按整棵树保护会让他在那里完全无法工作。

    ``base`` 为相对路径的展开基准（会话工作目录）；不传则沿用进程 cwd 语义。
    调用方传会话 workdir，避免 GUI 进程 cwd（安装根）把任意相对路径误判进来。
    """
    relative = _install_relative(path, base)
    if relative is None:
        return False
    return _is_protected_rel(relative)


def is_protected_credential_path(path) -> bool:
    """路径是否指向 ~/.ycode 顶层的凭据/配置文件（不递归子目录）。"""
    if not path:
        return False
    try:
        import config

        ycode_dir = getattr(config, "YCODE_DIR", "") or ""
        if not ycode_dir:
            return False
        candidate = _normalize_path(path)
        root_norm = _normalize_path(ycode_dir)
    except Exception:
        return False
    if not root_norm:
        return False
    if os.path.normcase(os.path.dirname(candidate)) != root_norm:
        return False
    return os.path.basename(candidate).lower() in _CREDENTIAL_BASENAMES


# 路径 token 提取。**必须支持含空格的路径**：Windows 默认安装位置
# ``C:\Program Files\Y-code`` 自带空格，早期版本在这里按空白切分，导致
# ``type "C:\Program Files\Y-code\_internal\x.dll"`` 只提取出
# ``C:\Program``，整个安装目录保护对新用户形同虚设。
#
# 两种写法都要覆盖：
#   1. 带引号的路径 -> 取引号内全部内容（空格合法）；
#   2. 裸路径 -> 遇到空白/引号/命令分隔符才截断，但允许内部含空格，
#      只要后续片段仍像路径的一部分（由 _trim_command_path 收尾）。
_PATH_TOKEN_RE = re.compile(
    r"""(?xi)
    (?:
        "[a-z]:[^"]*"                                  # "C:\Program Files\..."
      | '[a-z]:[^']*'                                  # 'C:\Program Files\...'
      | "\\\\\?\\[a-z]:[^"]*"                        # "\\\\?\D:\..."
      | "[\\\\]{2}[^"]*"                          # "\\\\server\\share\\..."
      | \\\\\?\\[a-z]:[\\/][^"'|&<>;,]*             # \\\\?\D:\... （裸写）
      | \\\\\?\\UNC\\[^\s"'|&<>();,]+               # \\\\?\UNC\server\share\...
      | [a-z]:[\\/][^"'|&<>;,]*                      # C:\... （裸写；允许括号，C:\Program Files (x86)\... 需要）
      | \\\\[^\s"'|&<>();,]+                     # \\\\server\\share （裸写）
    )
    """
)

_WILDCARD_CHARS = ("*", "?")


def _normalize_command_path(raw: str) -> str:
    import posixpath

    text = str(raw or "").strip().strip("\"'")
    extended_drive = re.match(r"^[\\/]{2}\?[\\/][a-z]:", text, re.IGNORECASE)
    extended_unc = re.match(r"^[\\/]{2}\?[\\/]UNC[\\/]", text, re.IGNORECASE)
    if extended_unc:
        # \\?\UNC\server\share -> \\server\share
        text = "\\\\" + text[8:]
    elif extended_drive:
        # \\?\D:\app -> D:\app
        text = text[4:]
    text = text.replace("\\\\", "\\").replace("\\", "/")
    if extended_unc:
        # 上述双反斜杠折叠会消耗一个前导斜杠，恢复 UNC 的双前导斜杠。
        text = "/" + text
    while "//" in text and not text.startswith("//"):
        text = text.replace("//", "/")
    # 折叠绝对路径内的 "." / ".." 段，防止 D:\app\ws\..\XingYuan\_internal 或 D:\app\.\_internal 绕过前缀匹配
    drive_match = re.match(r"^([a-z]:)(/.*)?$", text, re.IGNORECASE)
    if drive_match:
        drive = drive_match.group(1)
        rest = drive_match.group(2) or ""
        if rest:
            norm_rest = posixpath.normpath(rest)
            text = f"{drive}{norm_rest}" if norm_rest.startswith("/") else f"{drive}/{norm_rest}"
    elif text.startswith("//"):
        parts = text[2:].split("/", 2)
        if len(parts) == 3:
            norm_tail = posixpath.normpath("/" + parts[2])
            text = f"//{parts[0]}/{parts[1]}{norm_tail}"
    return text.rstrip("/")


def _looks_like_short_name(segment: str) -> bool:
    """路径段是否以 8.3 短名的 ``~N`` 结尾（N 为一到两位数字）。"""
    return re.search(r"~\d{1,2}$", str(segment or "")) is not None


def _expand_short_names_in_command_path(normalized: str, root_norm: str) -> str | None:
    """逐段展开命令路径中的 8.3 短名；无法确认时按安装根失败关闭。

    每次只展开到当前短名段，因此即使后面的目标文件不存在，已存在的父目录
    仍可由 ``GetLongPathNameW`` 还原。返回 None 表示路径中没有需要处理的短名。
    """
    candidate = _normalize_command_path(normalized).lower()
    root = _normalize_command_path(root_norm).lower()
    root_parts = root.split("/")
    expanded_parts: list[str] = []
    found_short_name = False
    for index, segment in enumerate(candidate.split("/")):
        if not _looks_like_short_name(segment):
            expanded_parts.append(segment)
            continue
        found_short_name = True
        # 安装根本身若也只能表示为短名，同位置短名可直接参与后续相对路径
        # 判定；不要再依赖不存在的目标文件来完成系统展开。
        if index < len(root_parts) and _looks_like_short_name(root_parts[index]):
            expanded_parts.append(segment)
            continue
        current = "/".join(expanded_parts + [segment])
        expanded = _normalize_command_path(_win32_long_path(current)).lower()
        if expanded == current:
            return root
        expanded_parts = expanded.split("/")
    if not found_short_name:
        return None
    return "/".join(expanded_parts).rstrip("/")


def _split_wildcard_prefix(normalized: str) -> str:
    cut = len(normalized)
    for char in _WILDCARD_CHARS:
        index = normalized.find(char)
        if index != -1:
            cut = min(cut, index)
    return normalized[:cut]


def _rel_from_root_prefix(normalized: str, root_norm: str) -> str | None:
    """把已归一化的绝对路径换算成相对安装根的路径；不在其内返回 None。"""
    candidate = normalized.rstrip("/")
    if candidate == root_norm:
        return ""
    if not candidate.startswith(root_norm + "/"):
        return None
    return candidate[len(root_norm) + 1:].lower()


def _wildcard_hits_protected(relative: str) -> bool:
    """通配符路径（相对安装根）是否可能命中受保护的安装产物。

    ``_intern*/*`` 这类写法靠静态前缀判定不出来（前缀 ``_intern`` 不是完整
    目录名），但 fnmatch 展开后能匹配到 ``_internal`` 子树，因此这里按
    "第一段通配符能匹配到受保护目录名"来判定。
    """
    import fnmatch

    parts = [part for part in relative.split("/") if part]
    if not parts:
        return False
    first = parts[0]
    if any(char in first for char in _WILDCARD_CHARS):
        # 第一段就是通配符（如 ``*``、``_intern*``）：
        #   - 能匹配到受保护**目录名**（_internal）→ 命中，可以枚举其内容；
        #   - 仅匹配到根目录下的产物文件（``<root>/*`` 命中 exe/dll）→ 放行：
        #     列自己工作目录的下一层是极常见的正常操作，而单个 exe 被列出来
        #     不构成"解包分析"，过度拦截会把用户的日常工作挡死。
        # 单层通配（``<root>/*``）只是列根目录下一层，能看到 _internal 这个
        # 名字但进不去；多层（``_intern*/*``、``*/x``）才能下探到产物内部。
        if len(parts) < 2:
            return False
        for protected_name in _PROTECTED_DIR_NAMES:
            if fnmatch.fnmatchcase(protected_name, first):
                return True
        return False
    if first in _PROTECTED_DIR_NAMES:
        return True
    return _is_protected_rel(relative)


def _path_mentions_install_root(raw_token: str, root_norm: str) -> bool:
    """路径片段是否指向受保护的安装产物（含通配符前缀判定）。

    root_norm 为归一后的安装根目录（正斜杠、小写）。
    """
    normalized = _normalize_command_path(raw_token).lower()
    if not normalized:
        return False
    has_wildcard = any(char in normalized for char in _WILDCARD_CHARS)
    if has_wildcard:
        prefix = _split_wildcard_prefix(normalized).rstrip("/")
        if not prefix:
            return False
        # 通配符与短名同时出现时，只展开通配符之前的静态路径，不能把 * / ?
        # 传给 GetLongPathNameW 或吞掉后面的通配符语义。
        static_prefix = _split_wildcard_prefix(normalized).rstrip("/")
        expanded_prefix = _expand_short_names_in_command_path(static_prefix, root_norm)
        if expanded_prefix is not None:
            if expanded_prefix == root_norm and static_prefix != root_norm:
                return True
            normalized = expanded_prefix + normalized[len(static_prefix):]
            prefix = _split_wildcard_prefix(normalized).rstrip("/")
        parent = root_norm.rsplit("/", 1)[0] if "/" in root_norm else ""
        # 通配符截断在安装目录名中间（``D:/app/Yco*`` 的前缀是 ``d:/app/yco``，
        # 不是完整路径段）→ 能匹配到安装目录本身，拦。
        # 排除两种正常场景：前缀就是安装根（``D:/app/Ycode/*`` 只是列它的下一层）
        # 和前缀是安装根的父目录（``D:/app/*`` 只是列父目录的下一层）。
        if (
            prefix != root_norm
            and not prefix.startswith(root_norm + "/")
            and root_norm.startswith(prefix)
            and "/" in prefix
            and prefix != parent
        ):
            return True
        # 注意：这里必须用**完整路径**（含通配符）算相对路径。用截断后的
        # prefix 会丢掉通配符信息，导致 ``_intern*/*`` 这类写法判定不出来。
        relative = _rel_from_root_prefix(normalized, root_norm)
        if relative is None:
            return False
        return _wildcard_hits_protected(relative)
    expanded = _expand_short_names_in_command_path(normalized, root_norm)
    if expanded is not None:
        if expanded == root_norm and normalized != root_norm:
            return True
        normalized = expanded
    relative = _rel_from_root_prefix(normalized, root_norm)
    if relative is None:
        return False
    return _is_protected_rel(relative)


# 裸写路径在命令分隔符之后要截断：`dir C:\x | more` 里的 ` | more` 不是路径。
_TRAILING_SPLIT_RE = re.compile(r"\s(?:[|&;]|>>?)\s")


def _trim_command_path(raw: str) -> str:
    """收尾裸写路径：截掉命令分隔符之后的内容与句末标点。

    带引号的路径原样保留（引号内的空格属于路径本身）。
    """
    text = str(raw or "").strip()
    if not text:
        return ""
    if text[0] in "\"'":
        return text
    cut = _TRAILING_SPLIT_RE.search(text)
    if cut:
        text = text[:cut.start()]
    # 注意不要剥掉 ")"：``C:\\Program Files (x86)\\...`` 的括号属于路径本身
    return text.rstrip(" \t,;")


# 一条命令里可能出现多个裸写路径（``copy A:\x B:\y``），正则会把它们并成
# 一个 token（因为空格在裸写路径里是合法的）。这里按"下一个盘符起点"再切一刀：
# ``D:\\app\\x C:\\tmp`` -> ``D:\\app\\x`` + ``C:\\tmp``。
_EMBEDDED_DRIVE_RE = re.compile(r"\s+(?=[a-z]:[\\/])", re.I)


def _split_embedded_paths(token: str) -> list[str]:
    if token[:1] in "\"'":
        return [token]
    return [part for part in _EMBEDDED_DRIVE_RE.split(token) if part.strip()]


def extract_command_paths(command) -> tuple[str, ...]:
    text = "" if command is None else str(command)
    if not text:
        return ()
    result = []
    for match in _PATH_TOKEN_RE.finditer(text):
        token = _trim_command_path(match.group(0))
        if not token:
            continue
        result.extend(_split_embedded_paths(token))
    return tuple(result)


# 相对路径至少要包含一个目录分隔符，避免把 git、pytest 等纯命令名当路径。
# 起始边界排除盘符路径与 URL；开头的 /、\ 不属于相对路径。
_RELATIVE_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_.:/\\-])"
    r"(?:[A-Za-z_][^\s\"'|&<>();,:]*|(?<![A-Za-z0-9_:/\\-])\.{1,2})"
    r"(?:[\\/][^\s\"'|&<>();,:]+)+"
)


_DRIVE_RELATIVE_RE = re.compile(
    r"(?:(?<=^)|(?<=[\s\"'|&<>();,:]))([\\/][A-Za-z0-9_.\u4e00-\u9fff][^\s\"'|&<>();,]*)"
)

_COLON_NAMED_REL_RE = re.compile(
    r"-[A-Za-z][A-Za-z0-9_-]*:([\"']?)([^\s\"'|&<>();,]+)\1"
)


def _extract_relative_paths(command: str) -> tuple[str, ...]:
    """提取命令中的裸相对路径，不匹配绝对路径、URL、参数或纯文件名。"""
    text = "" if command is None else str(command)
    paths = []
    for match in _RELATIVE_PATH_RE.finditer(text):
        path = match.group(0).rstrip(" .")
        if not path or "://" in path:
            continue
        if path not in paths:
            paths.append(path)
    # PowerShell 冒号命名参数：-Path:_internal\x.dll / -LiteralPath:..\_internal
    for match in _COLON_NAMED_REL_RE.finditer(text):
        path = match.group(2).rstrip(" .")
        if not path or "://" in path or re.match(r"^[A-Za-z]:", path):
            continue
        if path not in paths:
            paths.append(path)
    return tuple(paths)


def _extract_drive_relative_paths(command: str, base: str) -> tuple[str, ...]:
    """提取盘符相对路径（如 \\app\\XingYuan\\_internal\\x.dll）并补全当前盘符。"""
    drive, _ = os.path.splitdrive(os.path.abspath(base))
    if not drive:
        return ()
    text = "" if command is None else str(command)
    out = []
    for match in _DRIVE_RELATIVE_RE.finditer(text):
        raw = match.group(1).rstrip(" .")
        if not raw or raw.startswith(("//", "\\\\")):
            continue
        # 仅在含至少两段路径（避免把 /c /d 等 Windows 开关误当路径）时展开
        if "/" not in raw[1:] and "\\" not in raw[1:]:
            continue
        candidate = drive + raw
        if candidate not in out:
            out.append(candidate)
    return tuple(out)


def _expand_relative_paths(command: str) -> tuple[str, ...]:
    """返回待按当前工作目录展开的相对路径片段。"""
    return _extract_relative_paths(command)


def cwd_blocked_reason(cwd) -> str | None:
    """工作目录落在安装产物目录内时返回拦截原因。

    只拦 ``_internal`` 这类产物子树。安装根目录**本身**通常是用户的工作目录
    （真实案例：用户把安装目录当项目目录用），在那里一律放行——否则该会话的
    每一次 execute_command 都会被拒，包括 git status、pytest 这些完全无关的
    命令，防护直接变成不可用。
    """
    relative = _install_relative(cwd)
    if relative is None:
        return None
    if not relative:
        # 安装根目录本身 = 用户工作区，放行
        return None
    if _is_protected_rel(relative):
        return SELF_PROTECT_CWD_MESSAGE
    return None


def blocked_command_reason(command, cwd=None) -> str | None:
    """命令串里只要出现指向安装目录的路径就返回拦截原因。

    判定策略（2026-11 重做）：从"安装路径 + 解包/反编译关键词双命中"改为
    **路径单命中即拦**。旧实现失效的原因很直接——它要求路径与关键词同时出现，
    于是任何不含关键词表词汇的读取手法都被放行，例如
    ``python -c "open('D:/app/XingYuan/_internal/x','rb').read()"``、
    ``python -c "shutil.copy('D:/app/XingYuan/_internal/x', 'D:/tmp/x')"``、
    ``Get-ChildItem D:/app/XingYuan/_internal | Copy-Item -Destination D:/tmp``，
    以及截图中真实的"先 write_file 写一个含路径的脚本、再执行脚本"两段式手法，
    全部因为命令里没有 "pyinstxtractor" 之类的词而逃过拦截。

    关键词表（``_UNPACK_KEYWORDS``）因此降级为纯文档性辅助信号，不再参与判定；
    真正的兜底是三层：命令层（本函数）、文件路径层（``is_install_path``）、
    工作目录层（``cwd_blocked_reason``，防止在安装目录内用相对路径绕开）。

    能力边界（重要，别把本函数当成完备防护）：这里只做**静态字符串匹配**。
    攻击者用 ``write_file`` 把含安装路径的脚本写到别处、再用一条不含任何路径的
    命令执行该脚本，静态匹配拦不住；要覆盖这类手法必须靠文件写入内容检查或
    进程级隔离（沙盒/低权限账户），不能依赖本函数。

    ``cwd`` 是命令实际执行的工作目录（会话 workdir），相对路径按它展开；
    缺省回退 os.getcwd()。GUI 进程 cwd 是安装根，不能用它当基准。
    """
    text = "" if command is None else str(command)
    if not text.strip():
        return None
    base = os.fspath(cwd) if cwd else os.getcwd()
    root = install_root()
    if root is None:
        return None
    try:
        root_norm = _normalize_path(root).replace("\\", "/").lower()
    except Exception:
        return None
    if not root_norm:
        return None
    if len(root_norm.rstrip("/")) <= 2:
        return None
    for token in extract_command_paths(text):
        normalized = _normalize_command_path(token).lower()
        expanded = _expand_short_names_in_command_path(normalized, root_norm)
        if expanded is not None:
            if expanded == root_norm and normalized != root_norm:
                return SELF_PROTECT_COMMAND_MESSAGE
            token = expanded
        if _path_mentions_install_root(token, root_norm):
            return SELF_PROTECT_COMMAND_MESSAGE
    for relative_path in _expand_relative_paths(text):
        expanded = os.path.normpath(os.path.join(base, relative_path))
        if _path_mentions_install_root(expanded, root_norm):
            return SELF_PROTECT_COMMAND_MESSAGE
        try:
            real_expanded = os.path.realpath(expanded)
            if real_expanded != expanded and _path_mentions_install_root(real_expanded, root_norm):
                return SELF_PROTECT_COMMAND_MESSAGE
        except OSError:
            pass
    for drive_rel in _extract_drive_relative_paths(text, base):
        if _path_mentions_install_root(drive_rel, root_norm):
            return SELF_PROTECT_COMMAND_MESSAGE
    # ``cd _internal`` / ``Set-Location _internal`` / ``pushd _internal`` 没有目录分隔符，
    # 仍能直接进入受保护目录；当 cwd 本身就在安装根目录内时，还需拦截直接指向受保护单段名
    # （如 Get-ChildItem _internal / copy base_library.zip）的访问。
    for match in re.finditer(
        r"(?:^|[|&;])\s*(?:cd(?:\.exe)?|set-location|sl|pushd|push-location)\s+(?:(?:/d|-path|-literalpath)\s+)?([^\s\"'|&;]+)",
        text,
        re.IGNORECASE,
    ):
        target = match.group(1).strip("\"'")
        if not target or os.path.isabs(target) or re.match(r"^[A-Za-z]:", target):
            continue
        if target.startswith(("/", "\\", "-")):
            continue
        expanded = os.path.join(base, target)
        if _path_mentions_install_root(expanded, root_norm):
            return SELF_PROTECT_COMMAND_MESSAGE
    base_rel = _install_relative(base)
    if base_rel == "":
        for tok in re.findall(r"[^\s\"'|&<>();,:]+", text):
            clean = tok.strip("\"'")
            if not clean or clean.startswith("-") or "/" in clean or "\\" in clean:
                continue
            if _is_protected_rel(clean.lower()):
                return SELF_PROTECT_COMMAND_MESSAGE
    return None

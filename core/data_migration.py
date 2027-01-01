"""星瑶Code 用户数据自动迁移引擎（~/.ycode -> ~/.xingyaocode，导入期零副作用）。

设计原则（对应设计文档第 6 章）：
1. 仅在默认路径分支运行；显式设置 XINGYAOCODE_DATA_DIR / YCODE_DATA_DIR 时绝不自动迁移或删除。
2. 必须获取当前用户跨进程迁移锁，先恢复未完事务，再做目录状态判断。
3. 采用 7 阶段事务状态机：
   PREPARED -> STAGED -> VALIDATED -> SWITCHING -> COMMITTED -> CLEANUP_PENDING -> DONE
   - 提交（COMMITTED）前任何异常或进程崩溃：自动回滚至原始 ~/.ycode 目录，不丢失用户数据；
   - 提交（COMMITTED）并自检通过后：立即清理已确认迁移成功的旧文件；
   - 提交后部分旧文件被占用或清理中断：继续使用 ~/.xingyaocode，进入 CLEANUP_PENDING，
     仅重试清单内可确认的残留旧文件，绝不回切，也不保留七天备份。
4. 禁止主动请求管理员提权（UAC），禁止修改 ACL 或接管所有权；发现管理员代输凭据或
   系统账户等身份不一致场景时暂缓迁移。
5. 迁移状态文件只存事务元数据、路径相对清单、长度与 SHA-256 摘要，严禁写入用户正文或凭据。
"""

from __future__ import annotations

import contextlib
import ctypes
import hashlib
import json
import logging
import os
import re
import shlex
import shutil
import sqlite3
import stat
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Optional

from core.data_paths import (
    get_default_data_dir,
    get_explicit_data_dir,
    get_legacy_data_dir,
    get_migration_state_dir,
    get_user_home,
    set_active_data_dir,
)

logger = logging.getLogger("xingyaocode.migration")

# ---------------------------------------------------------------------------
# 用户可见通知文案（设计文档 6.6）
# ---------------------------------------------------------------------------
NOTICE_LEGACY_IN_USE = "旧版星瑶仍在使用数据，请退出后重试。"
NOTICE_ROLLED_BACK = "迁移未完成，原数据已保留。请重试。"
NOTICE_DUAL_DIR_CONFLICT = "发现两份星瑶数据，已保留两份。请选择要使用的数据目录。"
NOTICE_CLEANUP_PENDING = "数据已迁移，部分旧文件被占用，稍后会自动重试清理。"
NOTICE_TARGET_INCOMPLETE = "迁移目标数据缺失或损坏，已保留旧目录剩余数据并暂停写入。请先检查并恢复数据目录后再启动。"


class _LegacyBusyError(RuntimeError):
    pass


class _SourceDriftError(RuntimeError):
    pass

# ---------------------------------------------------------------------------
# 事务阶段常量
# ---------------------------------------------------------------------------
STAGE_QUEUED = "QUEUED"
STAGE_PREPARED = "PREPARED"
STAGE_STAGED = "STAGED"
STAGE_VALIDATED = "VALIDATED"
STAGE_SWITCHING = "SWITCHING"
STAGE_COMMITTED = "COMMITTED"
STAGE_CLEANUP_PENDING = "CLEANUP_PENDING"
STAGE_DONE = "DONE"

_STATE_VERSION = 1
_PREFS_VERSION = 1
_STATE_FILENAME = "migration_state.json"
_ACTIVE_TX_FILENAME = "migration_active.json"
_PREFS_FILENAME = "migration_preferences.json"
_PREFS_LOCK_FILENAME = "migration_preferences.lock"
_PROGRESS_FILENAME = "migration_progress.json"
_CANCEL_FLAG_FILENAME = "migration_cancel.flag"
_LOCK_FILENAME = "migration.lock"
_CANDIDATE_MARKER_FILENAME = ".migration_candidate.json"
_STAGING_NAME_RE = re.compile(
    r"^(?:\.xingyaocode\.migrating-[0-9a-f]{8,32}-[0-9a-f]{6,16}|\.xy-mig-[0-9a-f]{8,32}-[0-9a-f]{6,16})$"
)

# ---------------------------------------------------------------------------
# 已知用户数据白名单（未知文件与用户自定义目录一律保留，绝不自动删除）
# ---------------------------------------------------------------------------
_KNOWN_SQLITE_DBS: tuple[str, ...] = (
    "ycode.db",
    "ycode_gui.db",
    "harness/rules.db",
)

_SQLITE_SIDECAR_SUFFIXES: tuple[str, ...] = ("-wal", "-shm", "-journal")
_DB_FINGERPRINT_SUFFIXES: tuple[str, ...] = ("", "-wal", "-journal")

_KNOWN_TOP_FILES: frozenset[str] = frozenset({
    "config.json",
    "config.toml",
    "mcp.json",
    "active_skills.json",
    "builtin_skills_released.json",
    "builtin_skills_index.json",
    "builtin_skills_index.version",
    "permissions.json",
    "plugin_removed.json",
    "disclaimer_consent.json",
    "persona.json",
    "persona_settings.json",
    "decision.json",
    "hooks.json",
    "hook_trust.json",
    "session_ui.json",
    "system_prompt.md",
    "system_prompt_gui.md",
    "ui_layout.json",
    "lan_peers.json",
    "imom_projects.json",
    "tokenrhythm_auth.json",
    "cloud_relay_status.json",
    "feishu_state.json",
    "git_trust.json",
    "history",
    ".history",
    "input_history.txt",
    "runtime_warnings.log",
    "runtime-warnings.log",
})

_KNOWN_TOP_FILE_PREFIXES: tuple[str, ...] = (
    "config.json.bak",
    "config.json.corrupt-",
    "mcp.json.bak",
    "active_skills.json.bak",
    "builtin_skills_released.json.bak",
    "hooks.json.bak",
    "permissions.json.bak",
    "decision.json.bak",
    "persona.json.bak",
    "ui_layout.json.bak",
    "ycode.db.bak",
    "ycode_gui.db.bak",
    "ycode.db.backup",
    "ycode_gui.db.backup",
    "ycode.db.pre-",
    "ycode_gui.db.pre-",
    "ycode.db.corrupt-",
    "ycode_gui.db.corrupt-",
)

_TRANSIENT_RUNTIME_FILES: frozenset[str] = frozenset({
    "gui_instance.json",
    "daemon.json",
    "pet.pid",
})

_KNOWN_TOP_DIRS: frozenset[str] = frozenset({
    "memory",
    "sessions",
    "skills",
    "plugins",
    "secrets",
    "agents",
    "workflows",
    "self",
    "lessons",
    "users",
    "harness",
    "exports",
    "tmp",
    "logs",
    "cache",
    "components",
    "attachments",
    "images",
    "media",
    "turn_undo",
    "undo_blobs",
    "undo_transactions",
    "default_workspace",
    "imom_index",
    "decision_audit",
    "gui-themes",
    "hooks",
    "mcp",
    "mcp_servers",
    "bin",
    "scripts",
    "backups",
    "browser-profiles",
    "browser_profile",
    "browser_profile_cdp",
    "webview",
    "pets",
    "pet-runtime",
    "xingyao-pet-data",
    "traces",
})

# 启动期 O(1) 目录身份判断用（禁止递归扫描）
_FORMAL_DATA_MARKERS: tuple[str, ...] = (
    "config.json",
    "config.toml",
    "ycode.db",
    "ycode_gui.db",
    "mcp.json",
    "permissions.json",
    "hooks.json",
    "active_skills.json",
    "harness/rules.db",
    "memory/MEMORY.md",
)

_CACHE_ONLY_TOP_ENTRIES: frozenset[str] = frozenset({
    "xingyao-pet-data",
    "logs",
    "cache",
    "tmp",
    "webview",
    "pet.pid",
    "gui_instance.json",
    "daemon.json",
    "runtime-warnings.log",
    "runtime_warnings.log",
})

_CACHE_GROUP_TOP_DIRS: frozenset[str] = frozenset({
    "xingyao-pet-data",
    "webview",
    "browser-profiles",
    "browser_profile",
    "browser_profile_cdp",
    "cache",
    "logs",
    "tmp",
})

_VERIFY_KEY_TABLES: tuple[str, ...] = (
    "sessions",
    "messages",
    "session_summary_generations",
    "automation_tasks",
    "automation_runs",
    "harness_turns",
    "harness_steps",
    "harness_rule",
    "plans",
    "plan_items",
)

_MIN_SPACE_MARGIN_BYTES = 16 * 1024 * 1024

_BOOTSTRAP_LOCK = threading.Lock()
_LAST_OUTCOME: Optional["MigrationOutcome"] = None
_BOOTSTRAP_DONE = False


@dataclass
class MigrationOutcome:
    status: str
    active_dir: Path
    source: str
    notice: str = ""
    block_writes: bool = False
    is_custom: bool = False
    detail: str = ""
    external_path_warnings: list[str] = field(default_factory=list)
    skipped_items: list[str] = field(default_factory=list)
    remaining_cleanup: list[str] = field(default_factory=list)
    has_legacy_remnants: bool = False
    needs_recovery: bool = False
    tx_stage: str = ""
    tx_id: str = ""
    custom_env_var: str = ""


# ---------------------------------------------------------------------------
# 基础路径、安全与文件工具
# ---------------------------------------------------------------------------

def _fs_path(path: Path | str) -> str:
    """Windows 下转为扩展长度路径（\\\\?\\...），规避 MAX_PATH=260 触发 WinError 3。"""
    raw = str(path)
    if sys.platform != "win32":
        return raw
    if raw.startswith("\\\\?\\"):
        return raw
    abs_p = os.path.abspath(raw)
    if abs_p.startswith("\\\\?\\"):
        return abs_p
    if abs_p.startswith("\\\\"):
        return "\\\\?\\UNC\\" + abs_p[2:]
    return "\\\\?\\" + abs_p


def _strip_fs_prefix(path: Path | str) -> str:
    raw = str(path)
    if sys.platform == "win32":
        if raw.startswith("\\\\?\\UNC\\"):
            return "\\\\" + raw[8:]
        if raw.startswith("\\\\?\\"):
            return raw[4:]
    return raw


def _is_reparse_or_link(path: Path | str) -> bool:
    fp = _fs_path(path)
    try:
        if os.path.islink(fp):
            return True
        isjunction = getattr(os.path, "isjunction", None)
        if callable(isjunction) and isjunction(fp):
            return True
        if sys.platform == "win32":
            st = os.lstat(fp)
            attrs = getattr(st, "st_file_attributes", 0)
            if attrs & 0x0400:  # FILE_ATTRIBUTE_REPARSE_POINT
                return True
    except OSError:
        return False
    return False


def _has_suspicious_hardlink(path: Path | str) -> bool:
    try:
        st = os.lstat(_fs_path(path))
        return st.st_nlink > 1
    except OSError:
        return False


def _normalize_rel(rel: str) -> str:
    return str(rel or "").replace("\\", "/").strip("/")


def _safe_child_path(root: Path, rel: str) -> Optional[Path]:
    """严格复算 root 下的安全子路径；包含 ..、盘符、绝对路径或重解析点一律拒绝。"""
    norm_rel = _normalize_rel(rel)
    if not norm_rel or norm_rel.startswith("/") or ":" in norm_rel:
        return None
    parts = norm_rel.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return None
    try:
        root_resolved = os.path.realpath(root)
        candidate = root.joinpath(*parts)
        cur = root
        for part in parts:
            cur = cur / part
            if os.path.lexists(_fs_path(cur)) and _is_reparse_or_link(cur):
                return None
        cand_norm = os.path.normcase(os.path.abspath(candidate))
        root_norm = os.path.normcase(os.path.abspath(root_resolved))
        if os.path.commonpath((cand_norm, root_norm)) != root_norm:
            return None
        if cand_norm == root_norm:
            return None
        return candidate
    except Exception:
        return None


def _sha256_file(path: Path | str) -> str:
    h = hashlib.sha256()
    with open(_fs_path(path), "rb") as f:
        while True:
            chunk = f.read(256 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _stat_identity(path: Path | str) -> dict[str, Any]:
    st = os.lstat(_fs_path(path))
    return {
        "size": int(st.st_size),
        "mtime_ns": int(getattr(st, "st_mtime_ns", int(st.st_mtime * 1_000_000_000))),
        "ino": int(getattr(st, "st_ino", 0)),
        "dev": int(getattr(st, "st_dev", 0)),
    }


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    raw = json.dumps(data, ensure_ascii=False, indent=2)
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass


def _copy_file_preserving(src: Path, dst: Path) -> None:
    src_fs = _fs_path(src)
    dst_fs = _fs_path(dst)
    os.makedirs(_fs_path(dst.parent), exist_ok=True)
    shutil.copy2(src_fs, dst_fs)
    if os.name == "posix":
        try:
            mode = os.lstat(src_fs).st_mode & 0o777
            os.chmod(dst_fs, mode)
        except OSError:
            pass


def _is_known_top_file(name: str) -> bool:
    if name in _KNOWN_TOP_FILES:
        return True
    return any(name.startswith(prefix) for prefix in _KNOWN_TOP_FILE_PREFIXES)


def _is_db_sidecar_rel(rel: str) -> bool:
    norm = _normalize_rel(rel)
    for db_rel in _KNOWN_SQLITE_DBS:
        if any(norm == db_rel + suf for suf in _SQLITE_SIDECAR_SUFFIXES):
            return True
    return False


def _sqlite_ro_uri(db_path: Path) -> str:
    return f"{db_path.resolve().as_uri()}?mode=ro"


def _is_file_open_elsewhere(path: Path | str) -> bool:
    """Windows 下零修改探测文件是否正被其他进程以共享冲突模式打开。"""
    fp = _fs_path(path)
    if sys.platform != "win32" or not os.path.isfile(fp) or _is_reparse_or_link(fp):
        return False
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        GENERIC_READ = 0x80000000
        OPEN_EXISTING = 3
        FILE_ATTRIBUTE_NORMAL = 0x80
        INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
        kernel32.CreateFileW.restype = ctypes.c_void_p
        handle = kernel32.CreateFileW(
            fp,
            GENERIC_READ,
            0,
            None,
            OPEN_EXISTING,
            FILE_ATTRIBUTE_NORMAL,
            None,
        )
        if handle == INVALID_HANDLE_VALUE:
            err = ctypes.get_last_error()
            return err in (32, 33)
        kernel32.CloseHandle(ctypes.c_void_p(handle))
        return False
    except Exception:
        return False


def _is_db_group_busy(root: Path, db_rel: str) -> bool:
    for suf in ("", "-wal", "-shm", "-journal"):
        cand = _safe_child_path(root, db_rel + suf)
        if cand is not None and _is_file_open_elsewhere(cand):
            return True
    return False


def _file_fingerprint(path: Path) -> Optional[dict[str, Any]]:
    if not os.path.lexists(_fs_path(path)):
        return None
    if _is_reparse_or_link(path):
        raise RuntimeError(f"检测到符号链接或重解析点: {path.name}")
    return {
        "stat": _stat_identity(path),
        "sha256": _sha256_file(path),
    }


def _db_group_fingerprint(root: Path, db_rel: str) -> dict[str, Optional[dict[str, Any]]]:
    fp: dict[str, Optional[dict[str, Any]]] = {}
    for suf in _DB_FINGERPRINT_SUFFIXES:
        member_rel = db_rel + suf
        member_path = _safe_child_path(root, member_rel)
        if member_path is None:
            raise RuntimeError(f"非法数据库关联路径: {member_rel}")
        member_fp = _file_fingerprint(member_path)
        # WAL 模式库以 ?mode=ro 打开时，SQLite 可能会创建 0 字节的空 -wal 文件（不含任何 WAL 帧）
        if suf == "-wal" and member_fp is not None and (member_fp.get("stat") or {}).get("size") == 0:
            member_fp = None
        fp[suf] = member_fp
    return fp


def _file_fingerprint_matches(
    cur: Optional[dict[str, Any]],
    exp: Optional[dict[str, Any]],
) -> bool:
    if cur is None and exp is None:
        return True
    if cur is None or exp is None:
        return False
    cur_stat = cur.get("stat") or {}
    exp_stat = exp.get("stat") or {}
    return (
        cur_stat.get("size") == exp_stat.get("size")
        and cur_stat.get("mtime_ns") == exp_stat.get("mtime_ns")
        and cur_stat.get("ino") == exp_stat.get("ino")
        and cur_stat.get("dev") == exp_stat.get("dev")
        and cur.get("sha256") == exp.get("sha256")
    )


def _db_group_fingerprint_matches(
    cur_fp: dict[str, Any],
    exp_fp: dict[str, Any],
) -> bool:
    return all(
        _file_fingerprint_matches(cur_fp.get(suf), exp_fp.get(suf))
        for suf in _DB_FINGERPRINT_SUFFIXES
    )


def _detect_source_drift(
    legacy_root: Path,
    files_manifest: dict[str, Any],
    dbs_manifest: dict[str, Any],
) -> str:
    for db_rel, meta in dbs_manifest.items():
        exp_group = meta.get("group_fp")
        if not isinstance(exp_group, dict):
            return f"数据库组指纹缺失: {db_rel}"
        try:
            cur_fp = _db_group_fingerprint(legacy_root, db_rel)
        except Exception as exc:
            return f"读取数据库组指纹失败 ({db_rel}): {exc}"
        if not _db_group_fingerprint_matches(cur_fp, exp_group):
            return f"数据库及关联事务文件发生变化: {db_rel}"

    for rel, meta in files_manifest.items():
        src = _safe_child_path(legacy_root, rel)
        if src is None or not os.path.lexists(_fs_path(src)) or _is_reparse_or_link(src):
            return f"源文件缺失或变为链接: {rel}"
        try:
            cur_stat = _stat_identity(src)
            cur_sha = _sha256_file(src)
        except Exception as exc:
            return f"读取源文件指纹失败 ({rel}): {exc}"
        exp_stat = meta.get("stat") or {}
        if cur_stat != exp_stat or cur_sha != meta.get("sha256"):
            return f"源文件发生变化: {rel}"
    return ""


# ---------------------------------------------------------------------------
# 跨进程互斥锁
# ---------------------------------------------------------------------------

class _CrossProcessLock:
    """基于文件锁的跨进程互斥锁，绝不阻塞超时外无限制挂死。"""

    def __init__(self, lock_path: Path, timeout: float = 15.0):
        self._lock_path = lock_path
        self._timeout = max(0.2, float(timeout))
        self._fh = None

    def __enter__(self):
        self._lock_path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = open(self._lock_path, "a+b")
        if os.path.getsize(self._lock_path) == 0:
            try:
                self._fh.write(b"\x00")
                self._fh.flush()
            except OSError:
                pass
        deadline = time.monotonic() + self._timeout
        while True:
            try:
                self._try_lock()
                return self
            except OSError:
                if time.monotonic() >= deadline:
                    try:
                        self._fh.close()
                    except OSError:
                        pass
                    self._fh = None
                    raise TimeoutError(f"获取迁移锁超时: {self._lock_path}")
                time.sleep(0.05)

    def __exit__(self, *_exc):
        if self._fh is None:
            return
        try:
            self._unlock()
        except OSError:
            pass
        try:
            self._fh.close()
        except OSError:
            pass
        self._fh = None

    def _try_lock(self) -> None:
        if sys.platform == "win32":
            import msvcrt

            self._fh.seek(0)
            msvcrt.locking(self._fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(self._fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock(self) -> None:
        if sys.platform == "win32":
            import msvcrt

            self._fh.seek(0)
            msvcrt.locking(self._fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(self._fh.fileno(), fcntl.LOCK_UN)


# ---------------------------------------------------------------------------
# 身份与权限校验（只读检查，绝不请求提权、绝不修改 ACL）
# ---------------------------------------------------------------------------

def _windows_current_token_sid() -> str:
    if sys.platform != "win32":
        return ""
    try:
        from ctypes import wintypes

        advapi32 = ctypes.windll.advapi32
        kernel32 = ctypes.windll.kernel32
        TOKEN_QUERY = 0x0008
        TokenUser = 1

        token = wintypes.HANDLE()
        if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), TOKEN_QUERY, ctypes.byref(token)):
            return ""
        try:
            needed = wintypes.DWORD(0)
            advapi32.GetTokenInformation(token, TokenUser, None, 0, ctypes.byref(needed))
            if needed.value == 0:
                return ""
            buf = ctypes.create_string_buffer(needed.value)
            if not advapi32.GetTokenInformation(token, TokenUser, buf, needed.value, ctypes.byref(needed)):
                return ""
            sid_ptr = ctypes.c_void_p.from_buffer_copy(buf.raw[:ctypes.sizeof(ctypes.c_void_p)]).value
            sid_str = wintypes.LPWSTR()
            if not advapi32.ConvertSidToStringSidW(ctypes.c_void_p(sid_ptr), ctypes.byref(sid_str)):
                return ""
            try:
                return str(sid_str.value or "")
            finally:
                kernel32.LocalFree(sid_str)
        finally:
            kernel32.CloseHandle(token)
    except Exception:
        return ""


def _windows_path_owner_sid(path: Path) -> str:
    if sys.platform != "win32" or not path.exists():
        return ""
    try:
        from ctypes import wintypes

        advapi32 = ctypes.windll.advapi32
        kernel32 = ctypes.windll.kernel32
        SE_FILE_OBJECT = 1
        OWNER_SECURITY_INFORMATION = 0x00000001

        owner_sid = ctypes.c_void_p()
        sd = ctypes.c_void_p()
        rc = advapi32.GetNamedSecurityInfoW(
            str(path),
            SE_FILE_OBJECT,
            OWNER_SECURITY_INFORMATION,
            ctypes.byref(owner_sid),
            None,
            None,
            None,
            ctypes.byref(sd),
        )
        if rc != 0:
            return ""
        try:
            if not owner_sid.value:
                return ""
            sid_str = wintypes.LPWSTR()
            if not advapi32.ConvertSidToStringSidW(owner_sid, ctypes.byref(sid_str)):
                return ""
            try:
                return str(sid_str.value or "")
            finally:
                kernel32.LocalFree(sid_str)
        finally:
            if sd.value:
                kernel32.LocalFree(sd)
    except Exception:
        return ""


def _default_identity_checker(legacy_root: Path) -> tuple[bool, str]:
    """只读检查当前进程身份是否适合执行自动迁移。返回 (ok, reason)。"""
    username = str(os.environ.get("USERNAME") or "").strip().upper()
    if sys.platform == "win32":
        if username in ("SYSTEM", "LOCAL SERVICE", "NETWORK SERVICE") or username.endswith("$"):
            return False, "当前为系统服务账户运行，暂缓用户数据迁移"
        tok_sid = _windows_current_token_sid()
        if tok_sid in ("S-1-5-18", "S-1-5-19", "S-1-5-20"):
            return False, "当前为系统服务令牌（SYSTEM/Service），暂缓用户数据迁移"
        try:
            is_admin = bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            is_admin = False
        if is_admin and legacy_root.exists():
            owner_sid = _windows_path_owner_sid(legacy_root)
            if tok_sid and owner_sid and tok_sid.upper() != owner_sid.upper():
                return False, "当前提权进程与旧数据目录所有者身份不一致，暂缓迁移"
    return True, ""


# ---------------------------------------------------------------------------
# 在线写入者检测（不强杀进程）
# ---------------------------------------------------------------------------

def _pid_alive(pid: int) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        if sys.platform == "win32":
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            STILL_ACTIVE = 259
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not handle:
                return False
            try:
                code = ctypes.c_ulong()
                if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                    return False
                return code.value == STILL_ACTIVE
            finally:
                kernel32.CloseHandle(handle)
        os.kill(pid, 0)
        return True
    except Exception:
        return False


_MANAGED_GUI_CHILD_FLAGS: frozenset[str] = frozenset({
    "--ycode-ui-shell",
    "--ycode-browser-worker",
})


def _detect_active_legacy_writer(
    legacy_root: Path,
    *,
    check_host_processes: Optional[bool] = None,
    skip_probe_rels: Optional[set[str] | frozenset[str]] = None,
    ignore_pids: Optional[set[int] | frozenset[int]] = None,
    ignore_pet_pid: bool = False,
    ignore_managed_children: bool = False,
) -> str:
    """若发现旧版星瑶仍在运行或关键文件被占用，返回占用原因；否则返回空串。"""
    current_pid = os.getpid()
    self_pids = {current_pid}
    try:
        ppid = os.getppid()
        if ppid:
            self_pids.add(ppid)
    except Exception:
        pass
    for raw_pid in ignore_pids or ():
        if isinstance(raw_pid, int) and not isinstance(raw_pid, bool) and raw_pid > 0:
            self_pids.add(raw_pid)

    for runtime_name in ("gui_instance.json", "daemon.json"):
        p = legacy_root / runtime_name
        if p.is_file():
            try:
                info = json.loads(p.read_text(encoding="utf-8"))
                pid = info.get("pid") if isinstance(info, dict) else None
                if isinstance(pid, int) and pid not in self_pids and _pid_alive(pid):
                    return f"检测到旧版进程仍在运行 (pid={pid})"
            except Exception:
                pass

    if not ignore_pet_pid:
        pet_pid_file = legacy_root / "pet.pid"
        if pet_pid_file.is_file():
            try:
                raw = pet_pid_file.read_text(encoding="utf-8").strip()
                pid = None
                if raw.isdigit():
                    pid = int(raw)
                else:
                    record = json.loads(raw)
                    if isinstance(record, dict):
                        value = record.get("pid")
                        if isinstance(value, int) and not isinstance(value, bool):
                            pid = value
                        elif isinstance(value, str) and value.strip().isdigit():
                            pid = int(value.strip())
                if pid and pid not in self_pids and _pid_alive(pid):
                    return f"检测到桌宠进程仍在运行 (pid={pid})"
            except Exception:
                pass

    if check_host_processes is None:
        try:
            check_host_processes = os.path.normcase(
                os.path.abspath(legacy_root)
            ) == os.path.normcase(os.path.abspath(get_legacy_data_dir()))
        except Exception:
            check_host_processes = False

    if check_host_processes:
        try:
            import psutil

            for proc in psutil.process_iter(["pid", "ppid", "name"]):
                pid = proc.info.get("pid")
                name = str(proc.info.get("name") or "").lower()
                if pid in self_pids:
                    continue
                if name in (
                    "y-code.exe",
                    "ycode.exe",
                    "xingyaocode-desktop.exe",
                    "xingyaocode.exe",
                ):
                    if ignore_managed_children:
                        proc_ppid = proc.info.get("ppid")
                        if proc_ppid is None:
                            try:
                                proc_ppid = proc.ppid()
                            except Exception:
                                proc_ppid = None
                        if proc_ppid == current_pid:
                            try:
                                cmdline = proc.cmdline()
                            except Exception:
                                cmdline = None
                            if isinstance(cmdline, (list, tuple)) and any(
                                str(arg) in _MANAGED_GUI_CHILD_FLAGS for arg in cmdline
                            ):
                                continue
                    return f"检测到星瑶进程仍在运行 ({name}, pid={pid})"
        except Exception:
            pass

    # 若在 Windows 上以无共享冲突探测或只读打开关键文件（含 SQLite 组及 sidecar）失败，视为仍在写入
    probe_rels: list[str] = ["config.json"]
    for db_rel in _KNOWN_SQLITE_DBS:
        probe_rels.append(db_rel)
        for suf in _SQLITE_SIDECAR_SUFFIXES:
            probe_rels.append(db_rel + suf)

    skipped_probes = set(skip_probe_rels or ())
    for rel in probe_rels:
        if rel in skipped_probes:
            continue
        cand = _safe_child_path(legacy_root, rel)
        if cand is None or not cand.is_file():
            continue
        if _is_file_open_elsewhere(cand):
            return f"关键文件被占用: {rel}"
        try:
            with open(cand, "rb") as _f:
                pass
        except PermissionError:
            return f"关键文件被占用: {rel}"
        except OSError:
            pass
    return ""


# ---------------------------------------------------------------------------
# 盘点已知文件与 SQLite 数据库
# ---------------------------------------------------------------------------

def _inventory_legacy_dir(legacy_root: Path) -> tuple[list[str], list[str], list[str], int]:
    """扫描 legacy_root，返回 (db_rels, file_rels, skipped_items, total_bytes)。"""
    db_rels: list[str] = []
    file_rels: list[str] = []
    skipped: list[str] = []
    total_bytes = 0

    try:
        entries = sorted(os.scandir(_fs_path(legacy_root)), key=lambda e: e.name)
    except OSError as exc:
        raise RuntimeError(f"无法读取旧数据目录: {exc}") from exc

    legacy_root_clean = _strip_fs_prefix(legacy_root)
    for entry in entries:
        name = entry.name
        child = legacy_root / name
        if _is_reparse_or_link(child):
            skipped.append(name)
            continue

        if entry.is_dir(follow_symlinks=False):
            if name not in _KNOWN_TOP_DIRS:
                skipped.append(name)
                continue
            for root_str, dirnames, filenames in os.walk(_fs_path(child), followlinks=False):
                root_clean = _strip_fs_prefix(root_str)
                root_path = Path(root_clean)
                kept_dirs: list[str] = []
                for dname in sorted(dirnames):
                    dpath = root_path / dname
                    rel_d = _normalize_rel(os.path.relpath(dpath, legacy_root_clean))
                    if _is_reparse_or_link(dpath):
                        skipped.append(rel_d)
                    else:
                        kept_dirs.append(dname)
                dirnames[:] = kept_dirs

                for fname in sorted(filenames):
                    fpath = root_path / fname
                    fpath_fs = _fs_path(fpath)
                    rel_f = _normalize_rel(os.path.relpath(fpath, legacy_root_clean))
                    if _is_reparse_or_link(fpath_fs) or _has_suspicious_hardlink(fpath_fs):
                        skipped.append(rel_f)
                        continue
                    if rel_f in _KNOWN_SQLITE_DBS:
                        db_rels.append(rel_f)
                        try:
                            total_bytes += os.lstat(fpath_fs).st_size
                        except OSError:
                            pass
                        for suf in _SQLITE_SIDECAR_SUFFIXES:
                            sc_fs = _fs_path(str(fpath) + suf)
                            if os.path.lexists(sc_fs):
                                try:
                                    total_bytes += os.lstat(sc_fs).st_size
                                except OSError:
                                    pass
                        continue
                    if _is_db_sidecar_rel(rel_f):
                        continue
                    file_rels.append(rel_f)
                    try:
                        total_bytes += os.lstat(fpath_fs).st_size
                    except OSError:
                        pass
            continue

        # 顶层普通文件
        if _has_suspicious_hardlink(child):
            skipped.append(name)
            continue
        if name in _TRANSIENT_RUNTIME_FILES:
            continue
        if name in _KNOWN_SQLITE_DBS:
            db_rels.append(name)
            try:
                total_bytes += os.lstat(child).st_size
            except OSError:
                pass
            for suf in _SQLITE_SIDECAR_SUFFIXES:
                sc = Path(str(child) + suf)
                if sc.exists():
                    try:
                        total_bytes += os.lstat(sc).st_size
                    except OSError:
                        pass
            continue
        if _is_db_sidecar_rel(name):
            continue
        if _is_known_top_file(name):
            file_rels.append(name)
            try:
                total_bytes += os.lstat(child).st_size
            except OSError:
                pass
        else:
            skipped.append(name)

    return sorted(db_rels), sorted(file_rels), sorted(skipped), total_bytes


# ---------------------------------------------------------------------------
# SQLite 一致性快照与内容摘要校验
# ---------------------------------------------------------------------------

def _sqlite_backup(src_db: Path, dst_db: Path) -> None:
    dst_db.parent.mkdir(parents=True, exist_ok=True)
    src_conn = sqlite3.connect(_sqlite_ro_uri(src_db), uri=True, timeout=5.0)
    dst_conn = None
    try:
        dst_conn = sqlite3.connect(str(dst_db), timeout=5.0)
        src_conn.backup(dst_conn)
        dst_conn.commit()
    finally:
        if dst_conn is not None:
            try:
                dst_conn.close()
            except Exception:
                pass
        try:
            src_conn.close()
        except Exception:
            pass


def _sqlite_summary(db_path: Path) -> dict[str, Any]:
    conn = sqlite3.connect(_sqlite_ro_uri(db_path), uri=True, timeout=5.0)
    try:
        integrity = conn.execute("PRAGMA integrity_check").fetchall()
        if integrity != [("ok",)]:
            raise RuntimeError(f"SQLite integrity_check 失败 ({db_path.name}): {integrity}")
        tables = sorted(
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        )
        row_counts: dict[str, int] = {}
        key_digests: dict[str, str] = {}
        for tbl in tables:
            quoted = '"' + tbl.replace('"', '""') + '"'
            cnt = conn.execute(f"SELECT COUNT(*) FROM {quoted}").fetchone()[0]
            row_counts[tbl] = int(cnt)
            if tbl in _VERIFY_KEY_TABLES:
                h = hashlib.sha256()
                cols = [r[1] for r in conn.execute(f"PRAGMA table_info({quoted})").fetchall()]
                h.update(json.dumps(cols).encode("utf-8"))
                order_expr = "rowid"
                try:
                    rows = conn.execute(f"SELECT * FROM {quoted} ORDER BY {order_expr}").fetchall()
                except sqlite3.OperationalError:
                    rows = conn.execute(f"SELECT * FROM {quoted}").fetchall()
                for r in rows:
                    h.update(json.dumps(list(r), ensure_ascii=False, default=str).encode("utf-8"))
                    h.update(b"\n")
                key_digests[tbl] = h.hexdigest()
        return {
            "tables": tables,
            "row_counts": row_counts,
            "key_digests": key_digests,
        }
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 配置路径字段映射与凭据验证
# ---------------------------------------------------------------------------

def _is_within_root(candidate_str: str, legacy_root: Path) -> Optional[str]:
    """仅当 candidate_str 明确是绝对路径且位于 legacy_root 自身或其子路径时，返回相对路径；否则返回 None。"""
    raw = str(candidate_str or "").strip()
    if not raw:
        return None
    expanded = os.path.expanduser(raw)
    if not os.path.isabs(expanded):
        return None
    try:
        cand_abs = os.path.normcase(os.path.abspath(expanded))
        leg_abs = os.path.normcase(os.path.abspath(legacy_root))
        if os.path.commonpath((cand_abs, leg_abs)) != leg_abs:
            return None
        rel = os.path.relpath(os.path.abspath(expanded), os.path.abspath(legacy_root))
        return "" if rel == "." else rel
    except ValueError:
        return None


def _rewrite_config_paths(
    staged_config_path: Path,
    legacy_root: Path,
    new_root: Path,
) -> tuple[bool, list[str]]:
    """只改写 config.json 中明确定义且确实指向旧根目录的路径字段。

    返回 (was_rewritten, external_path_warnings)。
    绝不对消息正文、提示词或任意脚本做文本替换。
    """
    if not staged_config_path.is_file():
        return False, []
    try:
        raw_text = staged_config_path.read_text(encoding="utf-8")
        data = json.loads(raw_text)
    except Exception:
        return False, []
    if not isinstance(data, dict):
        return False, []

    rewritten = False
    warnings: list[str] = []

    for key in ("ai_output_dir", "pet_electron_path"):
        val = data.get(key)
        if isinstance(val, str) and val.strip():
            rel = _is_within_root(val, legacy_root)
            if rel is not None:
                data[key] = str(new_root / rel) if rel else str(new_root)
                rewritten = True
            elif os.path.isabs(os.path.expanduser(val.strip())):
                warnings.append(f"{key}: {val}")

    skill_paths = data.get("skill_search_paths")
    if isinstance(skill_paths, list):
        updated_list = []
        list_changed = False
        for item in skill_paths:
            if isinstance(item, str) and item.strip():
                rel = _is_within_root(item, legacy_root)
                if rel is not None:
                    updated_list.append(str(new_root / rel) if rel else str(new_root))
                    list_changed = True
                    continue
                if os.path.isabs(os.path.expanduser(item.strip())):
                    warnings.append(f"skill_search_paths: {item}")
            updated_list.append(item)
        if list_changed:
            data["skill_search_paths"] = updated_list
            rewritten = True

    if rewritten:
        staged_config_path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    return rewritten, warnings


def _rewrite_active_skills_paths(
    staged_file: Path,
    staged_root: Path,
    legacy_root: Path,
    new_root: Path,
) -> tuple[bool, list[str]]:
    """仅改写 active_skills.json 中位于旧根目录且暂存目标存在的技能路径。"""
    if not staged_file.is_file():
        return False, []
    try:
        data = json.loads(staged_file.read_text(encoding="utf-8"))
    except Exception:
        return False, []
    if not isinstance(data, list):
        return False, []

    rewritten = False
    warnings: list[str] = []
    updated: list[Any] = []
    for item in data:
        if isinstance(item, str) and item.strip():
            rel = _is_within_root(item, legacy_root)
            if rel is not None:
                target_staged = _safe_child_path(staged_root, rel) if rel else staged_root
                if target_staged is not None and os.path.lexists(_fs_path(target_staged)):
                    updated.append(str(new_root / rel) if rel else str(new_root))
                    rewritten = True
                    continue
                warnings.append(f"active_skills: {item}")
            elif os.path.isabs(os.path.expanduser(item.strip())):
                warnings.append(f"active_skills: {item}")
        updated.append(item)

    if rewritten:
        staged_file.write_text(
            json.dumps(updated, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    return rewritten, warnings


def _rewrite_mcp_paths(
    staged_file: Path,
    staged_root: Path,
    legacy_root: Path,
    new_root: Path,
) -> tuple[bool, list[str]]:
    """仅改写 mcp.json 中受管本地路径字段（cwd 与独立文件 args），绝不触碰 env 密文与 command。"""
    if not staged_file.is_file():
        return False, []
    try:
        data = json.loads(staged_file.read_text(encoding="utf-8"))
    except Exception:
        return False, []
    if not isinstance(data, dict):
        return False, []

    servers_key = None
    if isinstance(data.get("mcpServers"), dict):
        servers_key = "mcpServers"
    elif isinstance(data.get("servers"), dict):
        servers_key = "servers"
    if not servers_key:
        return False, []

    rewritten = False
    warnings: list[str] = []
    for sname, sdata in data[servers_key].items():
        if not isinstance(sdata, dict):
            continue
        cwd_val = sdata.get("cwd")
        if isinstance(cwd_val, str) and cwd_val.strip():
            rel = _is_within_root(cwd_val, legacy_root)
            if rel is not None:
                target_staged = _safe_child_path(staged_root, rel) if rel else staged_root
                if target_staged is not None and os.path.lexists(_fs_path(target_staged)):
                    sdata["cwd"] = str(new_root / rel) if rel else str(new_root)
                    rewritten = True
                else:
                    warnings.append(f"mcp.{sname}.cwd: {cwd_val}")
            elif os.path.isabs(os.path.expanduser(cwd_val.strip())):
                warnings.append(f"mcp.{sname}.cwd: {cwd_val}")

        args_val = sdata.get("args")
        if isinstance(args_val, list):
            new_args: list[Any] = []
            args_changed = False
            for arg in args_val:
                if isinstance(arg, str) and arg.strip() and "://" not in arg:
                    rel = _is_within_root(arg, legacy_root)
                    if rel is not None:
                        target_staged = _safe_child_path(staged_root, rel) if rel else staged_root
                        if target_staged is not None and os.path.lexists(_fs_path(target_staged)):
                            new_args.append(str(new_root / rel) if rel else str(new_root))
                            args_changed = True
                            continue
                        warnings.append(f"mcp.{sname}.args: {arg}")
                    elif os.path.isabs(os.path.expanduser(arg.strip())):
                        warnings.append(f"mcp.{sname}.args: {arg}")
                new_args.append(arg)
            if args_changed:
                sdata["args"] = new_args
                rewritten = True

    if rewritten:
        staged_file.write_text(
            json.dumps(data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    return rewritten, warnings


_HOOK_SHELL_METACHARS = frozenset({"|", "&", ";", ">", "<", "`", "\n", "\r"})
_HOOK_INLINE_FLAGS = frozenset({"-c", "-e", "--eval", "/c", "-command", "-encodedcommand"})


def _scan_command_tokens(cmd: str) -> list[tuple[int, int, str, str]]:
    """无执行分词扫描，返回 [(start, end, inner_text, quote_char), ...]。"""
    tokens: list[tuple[int, int, str, str]] = []
    n = len(cmd)
    i = 0
    while i < n:
        while i < n and cmd[i].isspace():
            i += 1
        if i >= n:
            break
        start = i
        if cmd[i] in ('"', "'"):
            q = cmd[i]
            i += 1
            inner_start = i
            while i < n and cmd[i] != q:
                i += 1
            inner = cmd[inner_start:i]
            if i < n and cmd[i] == q:
                i += 1
            tokens.append((start, i, inner, q))
        else:
            while i < n and not cmd[i].isspace():
                i += 1
            tokens.append((start, i, cmd[start:i], ""))
    return tokens


def _rewrite_hook_command(
    command: str,
    staged_root: Path,
    legacy_root: Path,
    new_root: Path,
) -> tuple[str, bool, list[str]]:
    if not isinstance(command, str) or not command.strip():
        return command, False, []
    if any(ch in command for ch in _HOOK_SHELL_METACHARS):
        # 含管道/重定向/复合命令时仅做外部路径检测提示，不冒险改写复合命令行
        return command, False, []
    tokens = _scan_command_tokens(command)
    if not tokens:
        return command, False, []

    warnings: list[str] = []
    replacements: list[tuple[int, int, str]] = []
    skip_next = False
    for idx, (start, end, inner, quote) in enumerate(tokens):
        lower = inner.strip().lower()
        if skip_next:
            skip_next = False
            continue
        if lower in _HOOK_INLINE_FLAGS:
            skip_next = True
            continue
        if not inner.strip() or "://" in inner:
            continue
        rel = _is_within_root(inner, legacy_root)
        if rel is not None:
            target_staged = _safe_child_path(staged_root, rel) if rel else staged_root
            if target_staged is not None and os.path.lexists(_fs_path(target_staged)):
                new_path = str(new_root / rel) if rel else str(new_root)
                if quote:
                    rep = f"{quote}{new_path}{quote}"
                elif any(c.isspace() for c in new_path):
                    rep = f'"{new_path}"'
                else:
                    rep = new_path
                if rep != command[start:end]:
                    replacements.append((start, end, rep))
            else:
                warnings.append(f"hooks.command: {inner}")
        elif idx > 0 and os.path.isabs(os.path.expanduser(inner.strip())):
            warnings.append(f"hooks.command: {inner}")

    if not replacements:
        return command, False, warnings

    pieces: list[str] = []
    cursor = 0
    for start, end, rep in replacements:
        pieces.append(command[cursor:start])
        pieces.append(rep)
        cursor = end
    pieces.append(command[cursor:])
    return "".join(pieces), True, warnings


def _rewrite_hooks_paths(
    staged_hooks_file: Path,
    staged_trust_file: Path,
    staged_root: Path,
    legacy_root: Path,
    new_root: Path,
) -> tuple[bool, bool, list[str]]:
    """结构化改写 hooks.json 的受管脚本路径，并同步保留 hook_trust.json 中的撤销记录（绝不扩大授权）。"""
    if not staged_hooks_file.is_file():
        return False, False, []
    try:
        data = json.loads(staged_hooks_file.read_text(encoding="utf-8"))
    except Exception:
        return False, False, []
    if not isinstance(data, dict) or not isinstance(data.get("hooks"), dict):
        return False, False, []

    from core.hooks.trust import compute_hook_digest

    old_source = str(legacy_root / "hooks.json")
    new_source = str(new_root / "hooks.json")
    hooks_rewritten = False
    trust_rewritten = False
    warnings: list[str] = []
    digest_pairs: list[tuple[str, str]] = []

    for event_name, entries in data["hooks"].items():
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            old_cmd = entry.get("command")
            if not isinstance(old_cmd, str) or not old_cmd.strip():
                continue
            old_entry = {
                "event": str(event_name),
                "command": old_cmd,
                "matcher": entry.get("matcher", "*"),
                "timeout_ms": entry.get("timeout_ms", 10000),
            }
            old_digest = compute_hook_digest(old_entry, old_source)
            new_cmd, changed, cmd_warnings = _rewrite_hook_command(
                old_cmd, staged_root, legacy_root, new_root
            )
            warnings.extend(cmd_warnings)
            if changed:
                entry["command"] = new_cmd
                hooks_rewritten = True
            new_entry = dict(old_entry, command=entry.get("command", old_cmd))
            new_digest = compute_hook_digest(new_entry, new_source)
            digest_pairs.append((old_digest, new_digest))

    if hooks_rewritten:
        staged_hooks_file.write_text(
            json.dumps(data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    if digest_pairs and staged_trust_file.is_file():
        try:
            trust_data = json.loads(staged_trust_file.read_text(encoding="utf-8"))
        except Exception:
            trust_data = None
        if isinstance(trust_data, dict):
            revoked_list = trust_data.get("revoked")
            if isinstance(revoked_list, list):
                revoked_set = {str(x) for x in revoked_list if isinstance(x, str)}
                added = False
                for old_d, new_d in digest_pairs:
                    suffix = f"::{old_d}"
                    for rec_key in list(revoked_set):
                        if rec_key.endswith(suffix):
                            ws_id = rec_key[: -len(suffix)]
                            new_key = f"{ws_id}::{new_d}"
                            if new_key not in revoked_set:
                                revoked_set.add(new_key)
                                added = True
                if added:
                    trust_data["revoked"] = sorted(revoked_set)
                    staged_trust_file.write_text(
                        json.dumps(trust_data, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8",
                    )
                    trust_rewritten = True

    return hooks_rewritten, trust_rewritten, warnings


@contextlib.contextmanager
def _credentials_local_dir_scope(data_dir: Path):
    """临时把 core.credentials 的本地对称密钥路径指向指定数据目录（不创建任何密钥）。"""
    from core import credentials

    orig_fn = credentials._local_key_path
    key_path = os.path.join(os.fspath(data_dir), "secrets", ".master.key")
    credentials._local_key_path = lambda: key_path
    try:
        yield
    finally:
        credentials._local_key_path = orig_fn


def _collect_protected_secrets(data_root: Path) -> list[tuple[str, str]]:
    """收集 config.json 与 mcp.json 中所有受保护密文（返回 [(location, token), ...]）。"""
    found: list[tuple[str, str]] = []
    cfg_file = data_root / "config.json"
    if cfg_file.is_file():
        cfg = json.loads(cfg_file.read_text(encoding="utf-8"))
        if isinstance(cfg, dict):
            for key, val in cfg.items():
                if isinstance(val, str) and val.startswith(("dpapi:", "keyring:", "local:")):
                    found.append((f"config.{key}", val))
            providers = cfg.get("providers")
            if isinstance(providers, list):
                for idx, prov in enumerate(providers):
                    if isinstance(prov, dict):
                        val = prov.get("api_key")
                        if isinstance(val, str) and val.startswith(("dpapi:", "keyring:", "local:")):
                            found.append((f"config.providers[{idx}].api_key", val))

    mcp_file = data_root / "mcp.json"
    if mcp_file.is_file():
        mcp = json.loads(mcp_file.read_text(encoding="utf-8"))
        if isinstance(mcp, dict):
            servers = mcp.get("mcpServers") if isinstance(mcp.get("mcpServers"), dict) else mcp.get("servers")
            if isinstance(servers, dict):
                for sname, sdata in servers.items():
                    if not isinstance(sdata, dict):
                        continue
                    for field in ("env", "headers"):
                        secret_map = sdata.get(field)
                        if not isinstance(secret_map, dict):
                            continue
                        for ek, ev in secret_map.items():
                            if isinstance(ev, str) and ev.startswith(("dpapi:", "keyring:", "local:")):
                                found.append((f"mcp.{sname}.{field}.{ek}", ev))
    return found


def _verify_credentials_migration(legacy_root: Path, candidate_root: Path) -> None:
    """确保原目录原本可解密的凭据在候选目录中也必须以完全相同的明文解密。

    绝不允许重新生成 .master.key 来掩盖解密失败。
    """
    from core import credentials

    secrets = _collect_protected_secrets(candidate_root)
    if not secrets:
        return

    baseline_plain: dict[str, str] = {}
    with _credentials_local_dir_scope(legacy_root):
        for loc, token in secrets:
            try:
                baseline_plain[loc] = credentials.unprotect_secret(token)
            except Exception:
                # 若原目录本身已不可解（例如跨机拷贝的旧密文），不强行阻止迁移；
                # 仅对原本可解密的项做严格一致性验证。
                continue

    if not baseline_plain:
        return

    with _credentials_local_dir_scope(candidate_root):
        for loc, expected in baseline_plain.items():
            token = next(t for l, t in secrets if l == loc)
            try:
                actual = credentials.unprotect_secret(token)
            except Exception as exc:
                raise RuntimeError(f"迁移后凭据 {loc} 解密失败: {exc}") from exc
            if actual != expected:
                raise RuntimeError(f"迁移后凭据 {loc} 解密结果与原件不一致")


def _side_effect_free_init_check(target_root: Path, expected_dbs: list[str]) -> None:
    """无副作用初始化自检：只读解析配置、检查数据库可读性与凭据解密，不联网/不触发业务写入。"""
    for cfg_name in (
        "config.json",
        "mcp.json",
        "permissions.json",
        "plugin_removed.json",
        "active_skills.json",
        "hooks.json",
    ):
        p = _safe_child_path(target_root, cfg_name)
        if p is not None and p.is_file():
            json.loads(p.read_text(encoding="utf-8"))

    for db_rel in expected_dbs:
        db_p = _safe_child_path(target_root, db_rel)
        if db_p is None or not db_p.is_file():
            raise RuntimeError(f"目标数据库缺失: {db_rel}")
        conn = sqlite3.connect(_sqlite_ro_uri(db_p), uri=True, timeout=5.0)
        try:
            qc = conn.execute("PRAGMA quick_check").fetchall()
            if qc != [("ok",)]:
                raise RuntimeError(f"目标数据库 quick_check 失败 ({db_rel}): {qc}")
        finally:
            conn.close()

    secrets = _collect_protected_secrets(target_root)
    if secrets:
        from core import credentials

        with _credentials_local_dir_scope(target_root):
            for _loc, token in secrets:
                try:
                    credentials.unprotect_secret(token)
                except Exception:
                    # 原来可解的已在 VALIDATED 检查过；此处仅验证调用链路无初始化异常
                    pass


def _verify_legacy_usable(legacy_root: Path) -> None:
    cfg = legacy_root / "config.json"
    if cfg.is_file():
        json.loads(cfg.read_text(encoding="utf-8"))
    for db_rel in _KNOWN_SQLITE_DBS:
        db_p = _safe_child_path(legacy_root, db_rel)
        if db_p is not None and db_p.is_file():
            conn = sqlite3.connect(_sqlite_ro_uri(db_p), uri=True, timeout=5.0)
            try:
                qc = conn.execute("PRAGMA quick_check").fetchall()
                if qc != [("ok",)]:
                    raise RuntimeError(f"旧库自检失败 ({db_rel}): {qc}")
            finally:
                conn.close()


def _verify_committed_target_integrity(
    new_root: Path,
    legacy_root: Path,
    state: dict[str, Any],
) -> tuple[bool, str]:
    """在恢复 COMMITTED / CLEANUP_PENDING 清理任何旧文件前，核实目标目录归属与数据完整性。

    允许目标库与配置文件在提交后被新进程合法更新（不要求初始字节一致），
    但目标目录、已迁移数据库、关键表集合及未清理文件必须真实存在且可读完整。
    """
    if not new_root.exists() or not new_root.is_dir() or _is_reparse_or_link(new_root):
        return False, "迁移目标目录不存在或为非法链接"

    target_dir_id = state.get("target_dir_id")
    if isinstance(target_dir_id, dict):
        exp_dev = target_dir_id.get("dev")
        exp_ino = target_dir_id.get("ino")
        if exp_dev and exp_ino:
            try:
                cur_st = os.lstat(new_root)
            except OSError as exc:
                return False, f"无法读取目标目录身份信息: {exc}"
            if (
                int(getattr(cur_st, "st_dev", 0)) != int(exp_dev)
                or int(getattr(cur_st, "st_ino", 0)) != int(exp_ino)
            ):
                return False, "目标目录身份与提交记录不一致，拒绝清理旧数据"

    marker_path = new_root / _CANDIDATE_MARKER_FILENAME
    if os.path.lexists(marker_path):
        marker = _read_candidate_marker(new_root)
        if (
            marker is None
            or marker.get("tx_id") != state.get("tx_id")
            or marker.get("marker") != state.get("staging_marker")
        ):
            return False, "目标目录残留的候选标记与提交事务不匹配"

    manifest = state.get("manifest") if isinstance(state.get("manifest"), dict) else {}
    target_dbs = state.get("target_dbs") if isinstance(state.get("target_dbs"), dict) else {}
    manifest_dbs = manifest.get("dbs") if isinstance(manifest.get("dbs"), dict) else {}

    all_db_rels = sorted(set(target_dbs.keys()) | set(manifest_dbs.keys()))
    for db_rel in all_db_rels:
        if _safe_child_path(legacy_root, db_rel) is None:
            continue
        dst_db = _safe_child_path(new_root, db_rel)
        if dst_db is None or _is_reparse_or_link(dst_db) or not dst_db.is_file():
            return False, f"目标数据库缺失: {db_rel}"
        try:
            conn = sqlite3.connect(_sqlite_ro_uri(dst_db), uri=True, timeout=5.0)
            try:
                ic = conn.execute("PRAGMA integrity_check").fetchall()
                if ic != [("ok",)]:
                    return False, f"目标数据库完整性校验失败 ({db_rel}): {ic}"
                actual_tables = {
                    row[0]
                    for row in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                    ).fetchall()
                }
            finally:
                conn.close()
        except Exception as exc:
            return False, f"目标数据库读取或校验失败 ({db_rel}): {exc}"

        expected_tables: list[str] = []
        t_meta = target_dbs.get(db_rel)
        if isinstance(t_meta, dict) and isinstance(t_meta.get("tables"), list):
            expected_tables = [str(t) for t in t_meta["tables"]]
        else:
            m_meta = manifest_dbs.get(db_rel)
            if isinstance(m_meta, dict):
                summary = m_meta.get("summary")
                if isinstance(summary, dict) and isinstance(summary.get("tables"), list):
                    expected_tables = [str(t) for t in summary["tables"]]
        if expected_tables and not set(expected_tables).issubset(actual_tables):
            missing = sorted(set(expected_tables) - actual_tables)
            return False, f"目标数据库缺失预期表 ({db_rel}): {missing}"

    manifest_files = manifest.get("files") if isinstance(manifest.get("files"), dict) else {}
    _json_verify_names = {
        "config.json",
        "mcp.json",
        "permissions.json",
        "plugin_removed.json",
        "active_skills.json",
        "hooks.json",
        "hook_trust.json",
        "persona.json",
        "decision.json",
    }
    for rel in manifest_files:
        if _safe_child_path(legacy_root, rel) is None:
            continue
        dst = _safe_child_path(new_root, rel)
        dst_fs = _fs_path(dst) if dst is not None else ""
        if dst is None or _is_reparse_or_link(dst_fs) or not os.path.isfile(dst_fs):
            return False, f"目标文件缺失: {rel}"
        try:
            if rel in _json_verify_names:
                with open(dst_fs, "r", encoding="utf-8") as f:
                    json.loads(f.read())
            else:
                with open(dst_fs, "rb") as f:
                    f.read(1)
        except Exception as exc:
            return False, f"目标文件不可读或损坏 ({rel}): {exc}"

    return True, ""


# ---------------------------------------------------------------------------
# 清理与回滚辅助
# ---------------------------------------------------------------------------

def _remove_empty_dirs_bottom_up(root: Path, allowed_subdirs: set[str]) -> None:
    for rel_dir in sorted(allowed_subdirs, key=lambda s: s.count("/"), reverse=True):
        d = _safe_child_path(root, rel_dir)
        if d is None or not os.path.isdir(_fs_path(d)) or _is_reparse_or_link(d):
            continue
        try:
            os.rmdir(_fs_path(d))
        except OSError:
            pass
    try:
        if os.path.isdir(_fs_path(root)) and not _is_reparse_or_link(root):
            os.rmdir(_fs_path(root))
    except OSError:
        pass


def _remove_file_clear_readonly(path_fs: str) -> None:
    """删除文件；Windows 下遇到只读属性（如 .git/objects）先清只读位再删。"""
    try:
        os.remove(path_fs)
    except PermissionError:
        if sys.platform == "win32":
            try:
                os.chmod(path_fs, stat.S_IWRITE | stat.S_IREAD)
            except OSError:
                pass
            os.remove(path_fs)
        else:
            raise


def _rmtree_clear_readonly(func, path, _exc_info) -> None:
    try:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
        func(path)
    except OSError:
        pass


def _safe_walk_bottom_up(root_dir: Path) -> list[tuple[Path, list[str], list[str]]]:
    """安全自底向上遍历目录：先 topdown 剪枝所有符号链接与 NTFS 目录联接，绝不穿越重解析点。"""
    entries: list[tuple[Path, list[str], list[str]]] = []
    root_fs = _fs_path(root_dir)
    if not os.path.isdir(root_fs) or _is_reparse_or_link(root_fs):
        return entries
    for cur_str, dirnames, filenames in os.walk(root_fs, topdown=True, followlinks=False):
        cur_p = Path(_strip_fs_prefix(cur_str))
        safe_dirs = [d for d in dirnames if not _is_reparse_or_link(cur_p / d)]
        dirnames[:] = safe_dirs
        entries.append((cur_p, list(safe_dirs), list(filenames)))
    entries.reverse()
    return entries


def _cleanup_manifest_items(
    legacy_root: Path,
    manifest: dict[str, Any],
) -> tuple[list[str], list[str], list[str]]:
    """按事务清单校验身份后逐项清理旧文件。返回 (remaining_file_rels, remaining_db_rels, modified_items)。"""
    remaining_files: list[str] = []
    remaining_dbs: list[str] = []
    modified_items: list[str] = []
    touched_dirs: set[str] = set()

    files_meta: dict[str, Any] = manifest.get("files") or {}
    for rel, meta in files_meta.items():
        if "/" in rel:
            parts = _normalize_rel(rel).split("/")[:-1]
            for i in range(1, len(parts) + 1):
                touched_dirs.add("/".join(parts[:i]))
        src = _safe_child_path(legacy_root, rel)
        if src is None:
            continue
        src_fs = _fs_path(src)
        if not os.path.lexists(src_fs):
            continue
        if _is_reparse_or_link(src_fs) or _has_suspicious_hardlink(src_fs):
            continue
        try:
            cur_stat = _stat_identity(src_fs)
            exp_stat = meta.get("stat") or {}
            if cur_stat.get("size") != exp_stat.get("size") or _sha256_file(src_fs) != meta.get("sha256"):
                # 文件内容已被用户/外部进程改写：保留，不误删
                modified_items.append(rel)
                continue
            _remove_file_clear_readonly(src_fs)
        except OSError:
            remaining_files.append(rel)

    dbs_meta: dict[str, Any] = manifest.get("dbs") or {}
    for db_rel, meta in dbs_meta.items():
        if "/" in db_rel:
            parts = _normalize_rel(db_rel).split("/")[:-1]
            for i in range(1, len(parts) + 1):
                touched_dirs.add("/".join(parts[:i]))
        src_db = _safe_child_path(legacy_root, db_rel)
        if src_db is None:
            continue

        if _is_db_group_busy(legacy_root, db_rel):
            remaining_dbs.append(db_rel)
            continue

        exp_group = meta.get("group_fp")
        if os.path.lexists(src_db):
            if _is_reparse_or_link(src_db) or _has_suspicious_hardlink(src_db):
                continue
            if isinstance(exp_group, dict):
                try:
                    cur_fp = _db_group_fingerprint(legacy_root, db_rel)
                except OSError:
                    remaining_dbs.append(db_rel)
                    continue
                except Exception:
                    modified_items.append(db_rel)
                    continue
                if not _db_group_fingerprint_matches(cur_fp, exp_group):
                    modified_items.append(db_rel)
                    continue
            else:
                try:
                    cur_stat = _stat_identity(src_db)
                except OSError:
                    remaining_dbs.append(db_rel)
                    continue
                exp_stat = meta.get("stat") or {}
                if (
                    cur_stat.get("size") != exp_stat.get("size")
                    or cur_stat.get("mtime_ns") != exp_stat.get("mtime_ns")
                ):
                    modified_items.append(db_rel)
                    continue
                sidecar_changed = False
                for suf in ("-wal", "-journal"):
                    sc_p = _safe_child_path(legacy_root, db_rel + suf)
                    if sc_p is not None and os.path.lexists(sc_p):
                        sidecar_changed = True
                        break
                if sidecar_changed:
                    modified_items.append(db_rel)
                    continue
        else:
            # 主库已在此前清理中删除，若仍有残留 -wal/-journal 则必须核对 group_fp 匹配后才允许清理
            sidecar_mismatch = False
            sidecar_err = False
            for suf in ("-wal", "-journal"):
                sc_p = _safe_child_path(legacy_root, db_rel + suf)
                if sc_p is not None and os.path.lexists(sc_p) and not _is_reparse_or_link(sc_p):
                    if not isinstance(exp_group, dict) or exp_group.get(suf) is None:
                        sidecar_mismatch = True
                        break
                    try:
                        if not _file_fingerprint_matches(_file_fingerprint(sc_p), exp_group.get(suf)):
                            sidecar_mismatch = True
                            break
                    except OSError:
                        sidecar_err = True
                        break
            if sidecar_err:
                remaining_dbs.append(db_rel)
                continue
            if sidecar_mismatch:
                modified_items.append(db_rel)
                continue

        db_still_locked = False
        if os.path.lexists(src_db) and not _is_reparse_or_link(src_db):
            try:
                os.remove(src_db)
            except OSError:
                db_still_locked = True
        if not db_still_locked:
            for suf in _SQLITE_SIDECAR_SUFFIXES:
                sc_rel = db_rel + suf
                sc_path = _safe_child_path(legacy_root, sc_rel)
                if sc_path is not None and os.path.lexists(sc_path) and not _is_reparse_or_link(sc_path):
                    try:
                        os.remove(sc_path)
                    except OSError:
                        db_still_locked = True
        if db_still_locked:
            remaining_dbs.append(db_rel)

    # 清理已知临时 PID/实例文件（仅当旧进程已不存活时）
    for transient in _TRANSIENT_RUNTIME_FILES:
        tp = _safe_child_path(legacy_root, transient)
        if tp is not None and tp.is_file() and not _is_reparse_or_link(tp):
            try:
                os.remove(tp)
            except OSError:
                pass

    _remove_empty_dirs_bottom_up(legacy_root, touched_dirs)
    return remaining_files, remaining_dbs, modified_items


def _safe_staging_dir(home: Path, staging_name: str) -> Optional[Path]:
    if not isinstance(staging_name, str) or not _STAGING_NAME_RE.match(staging_name):
        return None
    cand = home / staging_name
    if _is_reparse_or_link(cand):
        return None
    return cand


def _remove_staging_dir(staging_dir: Optional[Path]) -> None:
    if staging_dir is None:
        return
    staging_fs = _fs_path(staging_dir)
    if not os.path.lexists(staging_fs) or _is_reparse_or_link(staging_fs):
        return
    shutil.rmtree(staging_fs, onerror=_rmtree_clear_readonly)
    if os.path.lexists(staging_fs):
        shutil.rmtree(staging_fs, ignore_errors=True)


def _read_candidate_marker(target_dir: Path) -> Optional[dict[str, Any]]:
    marker_file = target_dir / _CANDIDATE_MARKER_FILENAME
    if not marker_file.is_file() or _is_reparse_or_link(marker_file):
        return None
    try:
        data = json.loads(marker_file.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _quarantine_corrupt_state(state_path: Path) -> None:
    if not state_path.exists():
        return
    target = state_path.with_name(f"{state_path.name}.corrupt-{int(time.time())}")
    try:
        os.replace(state_path, target)
    except OSError:
        pass


class _CancelledByUser(RuntimeError):
    pass


def _state_paths(
    *,
    home: Optional[Path] = None,
    env: Optional[Mapping[str, str]] = None,
) -> tuple[Path, Path, Path, Path]:
    base_home = Path(home) if home is not None else get_user_home()
    legacy_root = get_legacy_data_dir(base_home)
    new_root = get_default_data_dir(base_home)
    state_dir = get_migration_state_dir(home=base_home, env=env)
    return base_home, legacy_root, new_root, state_dir


def _parse_version_tuple(v_str: str) -> tuple[int, ...]:
    nums = [int(x) for x in re.findall(r"\d+", str(v_str or ""))]
    while len(nums) < 3:
        nums.append(0)
    return tuple(nums[:4])


def _compare_versions(v1: str, v2: str) -> int:
    t1 = _parse_version_tuple(v1)
    t2 = _parse_version_tuple(v2)
    if t1 < t2:
        return -1
    if t1 > t2:
        return 1
    return 0


def _current_app_version() -> str:
    try:
        from core.version import __version__

        return str(__version__ or "").strip() or "0.0.0"
    except Exception:
        return "0.0.0"


def _default_prefs_payload() -> dict[str, Any]:
    return {
        "schema_version": _PREFS_VERSION,
        "selected_root": None,
        "last_prompted_version": None,
        "dismissed_version": None,
        "prompt_claim": None,
        "updated_at": time.time(),
    }


def _read_prefs_unlocked(state_dir: Path) -> dict[str, Any]:
    prefs_path = state_dir / _PREFS_FILENAME
    if not prefs_path.is_file():
        return _default_prefs_payload()
    try:
        raw = json.loads(prefs_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return _default_prefs_payload()
        data = _default_prefs_payload()
        sel = raw.get("selected_root")
        if sel in ("legacy", "new"):
            data["selected_root"] = sel
        for k in ("last_prompted_version", "dismissed_version"):
            v = raw.get(k)
            if isinstance(v, str) and v.strip():
                data[k] = v.strip()
        if isinstance(raw.get("prompt_claim"), dict):
            data["prompt_claim"] = dict(raw["prompt_claim"])
        if isinstance(raw.get("updated_at"), (int, float)):
            data["updated_at"] = float(raw["updated_at"])
        return data
    except Exception:
        return _default_prefs_payload()


def load_migration_preferences(
    *,
    home: Optional[Path] = None,
    env: Optional[Mapping[str, str]] = None,
) -> dict[str, Any]:
    _bh, _leg, _new, state_dir = _state_paths(home=home, env=env)
    return _read_prefs_unlocked(state_dir)


def _update_selected_root_pref(
    choice: Optional[str],
    *,
    home: Optional[Path] = None,
    env: Optional[Mapping[str, str]] = None,
) -> None:
    if choice not in ("legacy", "new", None):
        return
    _bh, _leg, _new, state_dir = _state_paths(home=home, env=env)
    lock_path = state_dir / _PREFS_LOCK_FILENAME
    prefs_path = state_dir / _PREFS_FILENAME
    try:
        with _CrossProcessLock(lock_path, timeout=1.5):
            data = _read_prefs_unlocked(state_dir)
            data["selected_root"] = choice
            data["updated_at"] = time.time()
            _atomic_write_json(prefs_path, data)
    except Exception as exc:
        logger.debug("更新 migration_preferences.json 失败: %s", exc)


def _write_active_marker(state_dir: Path, payload: dict[str, Any]) -> None:
    manifest = payload.get("manifest") if isinstance(payload.get("manifest"), dict) else {}
    files_map = manifest.get("files") if isinstance(manifest.get("files"), dict) else {}
    dbs_map = manifest.get("dbs") if isinstance(manifest.get("dbs"), dict) else {}
    target_dbs = payload.get("target_dbs") if isinstance(payload.get("target_dbs"), dict) else {}

    expected_root_files: list[str] = []
    for db_rel in sorted(set(dbs_map.keys()) | set(target_dbs.keys())):
        expected_root_files.append(db_rel)
    for key_file in ("config.json", "mcp.json", "permissions.json", "active_skills.json", "hooks.json"):
        if key_file in files_map:
            expected_root_files.append(key_file)

    marker = {
        "version": _STATE_VERSION,
        "tx_id": str(payload.get("tx_id") or ""),
        "stage": str(payload.get("stage") or ""),
        "staging_name": str(payload.get("staging_name") or ""),
        "updated_at": float(payload.get("updated_at") or time.time()),
        "pid": os.getpid(),
        "expected_root_files": expected_root_files[:12],
        "has_remaining_cleanup": bool(files_map or dbs_map)
        and str(payload.get("stage") or "") in (STAGE_COMMITTED, STAGE_CLEANUP_PENDING),
        "has_skipped_items": bool(manifest.get("skipped")),
    }
    _atomic_write_json(state_dir / _ACTIVE_TX_FILENAME, marker)


def _clear_active_marker(state_dir: Path) -> None:
    try:
        (state_dir / _ACTIVE_TX_FILENAME).unlink(missing_ok=True)
    except OSError:
        pass


def _clear_queued_marker_for_tx(state_dir: Path, tx_id: str = "") -> bool:
    """迁移提前失败退出时清理尚未执行的 QUEUED 标记（仅匹配本事务）。"""
    marker = _read_tx_marker_lightweight(state_dir)
    if not marker or str(marker.get("stage") or "") != STAGE_QUEUED:
        return False
    marker_tx = str(marker.get("tx_id") or "")
    if marker_tx and marker_tx != str(tx_id):
        return False
    _clear_active_marker(state_dir)
    return True


def _take_over_queued_marker(state_dir: Path, tx_id: str) -> None:
    """worker 取得执行权后刷新 QUEUED 标记的 pid/时间，防止盘点期间被误判为过期队列。"""
    if not tx_id:
        return
    marker = _read_tx_marker_lightweight(state_dir)
    if marker is not None:
        stage = str(marker.get("stage") or "")
        marker_tx = str(marker.get("tx_id") or "")
        if stage != STAGE_QUEUED or (marker_tx and marker_tx != str(tx_id)):
            return
    try:
        _atomic_write_json(
            state_dir / _ACTIVE_TX_FILENAME,
            {
                "version": _STATE_VERSION,
                "tx_id": str(tx_id),
                "stage": STAGE_QUEUED,
                "staging_name": "",
                "updated_at": time.time(),
                "pid": os.getpid(),
                "expected_root_files": [],
                "has_remaining_cleanup": False,
                "has_skipped_items": False,
            },
        )
    except Exception as exc:
        logger.debug("刷新迁移 QUEUED 标记失败: %s", exc)


def _read_tx_marker_lightweight(state_dir: Path) -> Optional[dict[str, Any]]:
    """启动期 O(1) 读取事务标记：优先读小文件 migration_active.json，必要时有界读取旧版大 migration_state.json。"""
    active_path = state_dir / _ACTIVE_TX_FILENAME
    if active_path.is_file():
        try:
            data = json.loads(active_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("stage"), str):
                return data
        except Exception:
            return {"stage": "__CORRUPT__"}

    state_path = state_dir / _STATE_FILENAME
    if not state_path.is_file():
        return None
    try:
        size = state_path.stat().st_size
        if size <= 65536:
            raw = json.loads(state_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict) or not isinstance(raw.get("stage"), str):
                return {"stage": "__CORRUPT__"}
            manifest = raw.get("manifest") if isinstance(raw.get("manifest"), dict) else {}
            target_dbs = raw.get("target_dbs") if isinstance(raw.get("target_dbs"), dict) else {}
            expected_files = list(target_dbs.keys())
            if not expected_files and isinstance(manifest.get("dbs"), dict):
                expected_files = list(manifest["dbs"].keys())
            return {
                "version": raw.get("version", _STATE_VERSION),
                "tx_id": str(raw.get("tx_id") or ""),
                "stage": str(raw.get("stage") or ""),
                "staging_name": str(raw.get("staging_name") or ""),
                "updated_at": raw.get("updated_at", 0),
                "pid": 0,
                "expected_root_files": expected_files[:12],
                "has_remaining_cleanup": bool(
                    (manifest.get("files") or manifest.get("dbs"))
                    and raw.get("stage") in (STAGE_COMMITTED, STAGE_CLEANUP_PENDING)
                ),
                "has_skipped_items": bool(manifest.get("skipped")),
            }

        # 旧版残留超大 migration_state.json（可能数 MB）：只读头/尾固定窗口，绝不加载整棵 manifest
        with open(state_path, "rb") as f:
            head = f.read(4096).decode("utf-8", errors="ignore")
            tail = ""
            if size > 4096:
                f.seek(max(0, size - 4096))
                tail = f.read(4096).decode("utf-8", errors="ignore")
        combined = head + "\n" + tail
        stage_matches = re.findall(r'"stage"\s*:\s*"([A-Z_]+)"', combined)
        if not stage_matches:
            return {"stage": "__CORRUPT__"}
        tx_matches = re.findall(r'"tx_id"\s*:\s*"([^"]+)"', head)
        staging_matches = re.findall(r'"staging_name"\s*:\s*"([^"]+)"', head)
        return {
            "version": _STATE_VERSION,
            "tx_id": tx_matches[0] if tx_matches else "",
            "stage": stage_matches[-1],
            "staging_name": staging_matches[0] if staging_matches else "",
            "updated_at": 0,
            "pid": 0,
            "expected_root_files": [],
            "has_remaining_cleanup": stage_matches[-1] in (STAGE_COMMITTED, STAGE_CLEANUP_PENDING),
            "has_skipped_items": False,
        }
    except Exception:
        return {"stage": "__CORRUPT__"}


def _has_formal_business_data(root: Path) -> bool:
    if not root.is_dir() or _is_reparse_or_link(root):
        return False
    for rel in _FORMAL_DATA_MARKERS:
        p = _safe_child_path(root, rel)
        if p is not None and p.is_file() and not _is_reparse_or_link(p):
            return True
    return False


def _dir_has_any_entry(root: Path) -> bool:
    if not root.is_dir() or _is_reparse_or_link(root):
        return False
    try:
        with os.scandir(root) as it:
            for _entry in it:
                return True
    except OSError:
        return False
    return False


def _is_cache_only_dir(root: Path) -> bool:
    if not root.is_dir() or _is_reparse_or_link(root):
        return False
    try:
        with os.scandir(root) as it:
            for entry in it:
                if entry.name not in _CACHE_ONLY_TOP_ENTRIES:
                    return False
        return True
    except OSError:
        return False


def select_startup_data_dir(
    *,
    home: Optional[Path] = None,
    env: Optional[Mapping[str, str]] = None,
) -> MigrationOutcome:
    """启动期 O(1) 轻量目录选址：零递归、零哈希、零 SQLite、零长锁、零目录预建。"""
    explicit = get_explicit_data_dir(env)
    if explicit is not None:
        explicit_path, source = explicit
        env_var = "XINGYAOCODE_DATA_DIR" if source == "env_new" else "YCODE_DATA_DIR"
        return MigrationOutcome(
            status="custom_dir",
            active_dir=explicit_path,
            source=source,
            is_custom=True,
            custom_env_var=env_var,
        )

    base_home, legacy_root, new_root, state_dir = _state_paths(home=home, env=env)
    tx_marker = _read_tx_marker_lightweight(state_dir)
    prefs = _read_prefs_unlocked(state_dir)

    has_legacy = os.path.lexists(legacy_root)
    has_new = os.path.lexists(new_root)

    # 1. 检测到真实在途迁移或损坏事务记录
    if tx_marker is not None:
        stage = str(tx_marker.get("stage") or "")
        tx_id = str(tx_marker.get("tx_id") or "")
        tx_pid = int(tx_marker.get("pid") or 0) if str(tx_marker.get("pid") or "").isdigit() else 0

        if stage == "__CORRUPT__":
            if has_legacy and has_new:
                return MigrationOutcome(
                    status="dual_dir_conflict",
                    active_dir=new_root,
                    source="conflict",
                    notice=NOTICE_DUAL_DIR_CONFLICT,
                    block_writes=True,
                    needs_recovery=True,
                    detail="迁移状态记录损坏且新旧目录同时存在，已保留双方并停止写入",
                )
            return MigrationOutcome(
                status="recovery_needed",
                active_dir=legacy_root if has_legacy else new_root,
                source="recovery_needed",
                notice=NOTICE_ROLLED_BACK,
                block_writes=True,
                needs_recovery=True,
                detail="检测到异常的迁移状态记录，请先核对恢复后启动",
            )

        if stage == STAGE_QUEUED:
            updated_at = float(tx_marker.get("updated_at") or 0)
            is_fresh_queue = (time.time() - updated_at) < 30.0
            if (tx_pid and _pid_alive(tx_pid)) or is_fresh_queue:
                return MigrationOutcome(
                    status="migration_in_progress",
                    active_dir=legacy_root if has_legacy else new_root,
                    source="migration_in_progress",
                    block_writes=True,
                    needs_recovery=True,
                    tx_stage=stage,
                    tx_id=tx_id,
                    detail="数据迁移正在准备或执行中，请稍候",
                )
            _clear_active_marker(state_dir)
            tx_marker = None

    if tx_marker is not None:
        stage = str(tx_marker.get("stage") or "")
        tx_id = str(tx_marker.get("tx_id") or "")
        tx_pid = int(tx_marker.get("pid") or 0) if str(tx_marker.get("pid") or "").isdigit() else 0

        if stage in (STAGE_PREPARED, STAGE_STAGED, STAGE_VALIDATED, STAGE_SWITCHING):
            active_now = bool(tx_pid and _pid_alive(tx_pid) and tx_pid != os.getpid())
            return MigrationOutcome(
                status="migration_in_progress" if active_now else "recovery_needed",
                active_dir=legacy_root if has_legacy else new_root,
                source="migration_in_progress" if active_now else "recovery_needed",
                notice="" if active_now else NOTICE_ROLLED_BACK,
                block_writes=True,
                needs_recovery=True,
                tx_stage=stage,
                tx_id=tx_id,
                detail="数据迁移正在进行中，请等待完成" if active_now else f"检测到未完成的迁移事务（{stage}），需要先安全恢复",
            )

        # 2. 有可信 COMMITTED / CLEANUP_PENDING / DONE
        if stage in (STAGE_COMMITTED, STAGE_CLEANUP_PENDING, STAGE_DONE):
            expected_files = [
                str(x)
                for x in (tx_marker.get("expected_root_files") or [])
                if isinstance(x, str) and x
            ]
            new_ok = (
                new_root.is_dir()
                and not _is_reparse_or_link(new_root)
                and all(
                    (_safe_child_path(new_root, rel) is not None and _safe_child_path(new_root, rel).is_file())
                    for rel in expected_files
                )
            )
            if not new_ok:
                return MigrationOutcome(
                    status="target_missing_recovery",
                    active_dir=new_root,
                    source="target_integrity_failed",
                    notice=NOTICE_TARGET_INCOMPLETE,
                    block_writes=True,
                    needs_recovery=True,
                    tx_stage=stage,
                    tx_id=tx_id,
                    detail="已记录切换至新目录，但目标目录或关键文件缺失，已禁止建空库并暂停写入",
                )
            has_remnants = has_legacy and _dir_has_any_entry(legacy_root)
            if stage == STAGE_CLEANUP_PENDING and has_remnants:
                return MigrationOutcome(
                    status="cleanup_pending",
                    active_dir=new_root,
                    source="migrated",
                    has_legacy_remnants=True,
                    tx_stage=stage,
                    tx_id=tx_id,
                )
            return MigrationOutcome(
                status="already_new",
                active_dir=new_root,
                source="migrated",
                has_legacy_remnants=has_remnants,
                tx_stage=stage,
                tx_id=tx_id,
            )

    # 3. 偏好记录明确选定新目录
    selected_root = prefs.get("selected_root")
    if selected_root == "new":
        if new_root.is_dir() and not _is_reparse_or_link(new_root):
            has_remnants = has_legacy and _dir_has_any_entry(legacy_root)
            return MigrationOutcome(
                status="already_new",
                active_dir=new_root,
                source="default",
                has_legacy_remnants=has_remnants,
            )
        if has_legacy:
            return MigrationOutcome(
                status="target_missing_recovery",
                active_dir=new_root,
                source="target_integrity_failed",
                notice=NOTICE_TARGET_INCOMPLETE,
                block_writes=True,
                needs_recovery=True,
                detail="已选定新目录但目标目录缺失，已保留旧目录并暂停写入",
            )

    # 4. 偏好记录明确选定旧目录且旧目录仍存在
    if selected_root == "legacy" and legacy_root.is_dir() and not _is_reparse_or_link(legacy_root):
        return MigrationOutcome(
            status="legacy_active",
            active_dir=legacy_root,
            source="legacy_selected",
        )

    # 5. 常规目录判断（无事务、无冲突选择）
    if not has_legacy and not has_new:
        return MigrationOutcome(
            status="fresh",
            active_dir=new_root,
            source="default",
        )
    if not has_legacy and has_new:
        return MigrationOutcome(
            status="already_new",
            active_dir=new_root,
            source="default",
        )
    if has_legacy and not has_new:
        if _is_reparse_or_link(legacy_root) or not legacy_root.is_dir():
            return MigrationOutcome(
                status="blocked",
                active_dir=legacy_root,
                source="legacy_blocked",
                block_writes=True,
                needs_recovery=True,
                detail="旧数据目录为符号链接/重解析点或非目录，拒绝直接写入",
            )
        return MigrationOutcome(
            status="legacy_active",
            active_dir=legacy_root,
            source="legacy_default",
        )

    # 6. 双目录同时存在，缺少可信状态或选择
    if _has_formal_business_data(new_root) and _is_cache_only_dir(legacy_root):
        return MigrationOutcome(
            status="already_new",
            active_dir=new_root,
            source="default",
            has_legacy_remnants=_dir_has_any_entry(legacy_root),
        )
    return MigrationOutcome(
        status="dual_dir_conflict",
        active_dir=new_root,
        source="conflict",
        notice=NOTICE_DUAL_DIR_CONFLICT,
        block_writes=True,
        needs_recovery=True,
        detail="新旧默认数据目录同时存在且缺少迁移选择，已保留双方",
    )


def get_data_dir_status_snapshot(
    *,
    home: Optional[Path] = None,
    env: Optional[Mapping[str, str]] = None,
) -> dict[str, Any]:
    """返回供系统设置页与桌面端读取的 O(1) 状态摘要（不含正文、凭据或完整文件列表）。"""
    _bh, legacy_root, new_root, state_dir = _state_paths(home=home, env=env)
    outcome = select_startup_data_dir(home=home, env=env)
    progress = read_migration_progress(home=home, env=env)
    prefs = _read_prefs_unlocked(state_dir)

    in_progress = outcome.status == "migration_in_progress" or bool(
        progress and progress.get("in_progress")
    )
    can_migrate = outcome.status == "legacy_active" and not in_progress
    can_check_remnants = (
        outcome.status in ("already_new", "cleanup_pending")
        and not outcome.is_custom
        and not in_progress
    )
    can_retry_cleanup = outcome.status == "cleanup_pending" and not in_progress

    return {
        "state": outcome.status,
        "active_dir": str(outcome.active_dir),
        "legacy_dir": str(legacy_root),
        "target_dir": str(new_root),
        "is_custom": bool(outcome.is_custom),
        "custom_env_var": outcome.custom_env_var,
        "has_legacy_remnants": bool(outcome.has_legacy_remnants),
        "needs_recovery": bool(outcome.needs_recovery),
        "tx_stage": outcome.tx_stage,
        "tx_id": outcome.tx_id,
        "selected_root": prefs.get("selected_root"),
        "can_migrate": can_migrate,
        "can_check_remnants": can_check_remnants,
        "can_retry_cleanup": can_retry_cleanup,
        "in_progress": in_progress,
        "progress": progress,
        "notice": outcome.notice,
        "detail": outcome.detail,
        "version": _current_app_version(),
    }


# ---------------------------------------------------------------------------
# 每版一次的主窗口提醒控制（独立存于 migration_preferences.json）
# ---------------------------------------------------------------------------

def claim_migration_reminder(
    window_id: str = "",
    *,
    home: Optional[Path] = None,
    env: Optional[Mapping[str, str]] = None,
    current_version: Optional[str] = None,
    lease_seconds: float = 30.0,
) -> dict[str, Any]:
    """主窗口可交互后认领本版本迁移提醒机会（同版只展示一次，支持短期租约防双窗口重弹）。"""
    outcome = select_startup_data_dir(home=home, env=env)
    cur_ver = str(current_version or _current_app_version()).strip() or "0.0.0"
    if outcome.status != "legacy_active" or outcome.is_custom or outcome.block_writes:
        return {
            "should_show": False,
            "reason": f"ineligible:{outcome.status}",
            "version": cur_ver,
        }

    _bh, legacy_root, new_root, state_dir = _state_paths(home=home, env=env)
    lock_path = state_dir / _PREFS_LOCK_FILENAME
    prefs_path = state_dir / _PREFS_FILENAME
    owner = str(window_id or f"win-{os.getpid()}").strip()

    with _CrossProcessLock(lock_path, timeout=1.5):
        prefs = _read_prefs_unlocked(state_dir)
        for ver_field in ("dismissed_version", "last_prompted_version"):
            recorded = prefs.get(ver_field)
            if isinstance(recorded, str) and recorded.strip():
                if _compare_versions(recorded.strip(), cur_ver) >= 0:
                    return {
                        "should_show": False,
                        "reason": "already_prompted_or_dismissed",
                        "version": cur_ver,
                    }

        now = time.time()
        existing_claim = prefs.get("prompt_claim")
        if isinstance(existing_claim, dict):
            claim_ver = str(existing_claim.get("version") or "")
            lease_until = float(existing_claim.get("lease_until") or 0)
            claim_owner = str(existing_claim.get("owner") or "")
            if claim_ver == cur_ver and lease_until > now and claim_owner != owner:
                return {
                    "should_show": False,
                    "reason": "claimed_by_other",
                    "version": cur_ver,
                }

        claim_id = uuid.uuid4().hex
        prefs["prompt_claim"] = {
            "claim_id": claim_id,
            "version": cur_ver,
            "owner": owner,
            "claimed_at": now,
            "lease_until": now + max(0.01, float(lease_seconds)),
        }
        prefs["updated_at"] = now
        _atomic_write_json(prefs_path, prefs)
        return {
            "should_show": True,
            "claim_id": claim_id,
            "version": cur_ver,
            "current_dir": str(legacy_root),
            "target_dir": str(new_root),
        }


def ack_migration_reminder_shown(
    claim_id: str,
    *,
    home: Optional[Path] = None,
    env: Optional[Mapping[str, str]] = None,
    current_version: Optional[str] = None,
) -> dict[str, Any]:
    """前端实际渲染成功后再确认消耗本版本提醒机会（防止未展示就被吞掉）。"""
    _bh, _leg, _new, state_dir = _state_paths(home=home, env=env)
    cur_ver = str(current_version or _current_app_version()).strip() or "0.0.0"
    lock_path = state_dir / _PREFS_LOCK_FILENAME
    prefs_path = state_dir / _PREFS_FILENAME

    with _CrossProcessLock(lock_path, timeout=1.5):
        prefs = _read_prefs_unlocked(state_dir)
        claim = prefs.get("prompt_claim")
        if isinstance(claim, dict) and claim.get("claim_id") and claim_id:
            if claim.get("claim_id") != claim_id:
                return {"ok": False, "msg": "claim_mismatch"}
        existing = prefs.get("last_prompted_version")
        if not isinstance(existing, str) or _compare_versions(cur_ver, existing) > 0:
            prefs["last_prompted_version"] = cur_ver
        prefs["prompt_claim"] = None
        prefs["updated_at"] = time.time()
        _atomic_write_json(prefs_path, prefs)
        return {"ok": True, "version": cur_ver}


def dismiss_migration_reminder(
    action: str = "dismiss_version",
    *,
    claim_id: str = "",
    home: Optional[Path] = None,
    env: Optional[Mapping[str, str]] = None,
    current_version: Optional[str] = None,
) -> dict[str, Any]:
    """关闭、忽略或选择“本版本不再提醒”，仅结束当前版本自动提示，不改变数据目录选择。"""
    _bh, _leg, _new, state_dir = _state_paths(home=home, env=env)
    cur_ver = str(current_version or _current_app_version()).strip() or "0.0.0"
    lock_path = state_dir / _PREFS_LOCK_FILENAME
    prefs_path = state_dir / _PREFS_FILENAME

    with _CrossProcessLock(lock_path, timeout=1.5):
        prefs = _read_prefs_unlocked(state_dir)
        for field_name in ("dismissed_version", "last_prompted_version"):
            existing = prefs.get(field_name)
            if not isinstance(existing, str) or _compare_versions(cur_ver, existing) > 0:
                prefs[field_name] = cur_ver
        prefs["prompt_claim"] = None
        prefs["updated_at"] = time.time()
        _atomic_write_json(prefs_path, prefs)
        return {"ok": True, "action": action, "version": cur_ver}


def set_selected_data_root(
    choice: str,
    *,
    home: Optional[Path] = None,
    env: Optional[Mapping[str, str]] = None,
) -> dict[str, Any]:
    if choice not in ("legacy", "new"):
        raise ValueError("选择目录仅支持 'legacy' 或 'new'")
    _bh, legacy_root, new_root, _sd = _state_paths(home=home, env=env)
    target = legacy_root if choice == "legacy" else new_root
    if not target.is_dir() or _is_reparse_or_link(target):
        raise RuntimeError(f"选定目录不存在或不可访问: {target}")
    _update_selected_root_pref(choice, home=home, env=env)
    return {
        "ok": True,
        "choice": choice,
        "active_dir": str(target),
        "restart_required": True,
    }


# ---------------------------------------------------------------------------
# 进度与协作取消状态文件
# ---------------------------------------------------------------------------

def write_migration_progress(
    payload: dict[str, Any],
    *,
    home: Optional[Path] = None,
    env: Optional[Mapping[str, str]] = None,
) -> None:
    _bh, _leg, _new, state_dir = _state_paths(home=home, env=env)
    data = dict(payload)
    data.setdefault("updated_at", time.time())
    try:
        _atomic_write_json(state_dir / _PROGRESS_FILENAME, data)
    except Exception as exc:
        logger.debug("写入迁移进度失败: %s", exc)


def read_migration_progress(
    *,
    home: Optional[Path] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Optional[dict[str, Any]]:
    _bh, _leg, _new, state_dir = _state_paths(home=home, env=env)
    p = state_dir / _PROGRESS_FILENAME
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None
        if data.get("in_progress"):
            pid = int(data.get("pid") or 0) if str(data.get("pid") or "").isdigit() else 0
            if pid and pid != os.getpid() and not _pid_alive(pid):
                # 进度文件中的守护/工作进程已退出：标记非在途，避免设置页一直卡在执行中
                data["in_progress"] = False
                data.setdefault("stale", True)
        return data
    except Exception:
        return None


def request_migration_cancel(
    tx_id: str = "",
    *,
    home: Optional[Path] = None,
    env: Optional[Mapping[str, str]] = None,
) -> dict[str, Any]:
    _bh, _leg, _new, state_dir = _state_paths(home=home, env=env)
    marker = _read_tx_marker_lightweight(state_dir)
    if marker and marker.get("stage") in (STAGE_SWITCHING, STAGE_COMMITTED, STAGE_CLEANUP_PENDING, STAGE_DONE):
        return {
            "ok": False,
            "cancellable": False,
            "msg": "已进入原子切换关键阶段，为保护数据完整性暂不允许取消",
        }
    _atomic_write_json(
        state_dir / _CANCEL_FLAG_FILENAME,
        {"tx_id": str(tx_id or ""), "requested_at": time.time()},
    )
    return {"ok": True, "cancellable": True, "msg": "已请求在安全检查点取消迁移"}


def clear_migration_cancel(
    *,
    home: Optional[Path] = None,
    env: Optional[Mapping[str, str]] = None,
) -> None:
    _bh, _leg, _new, state_dir = _state_paths(home=home, env=env)
    try:
        (state_dir / _CANCEL_FLAG_FILENAME).unlink(missing_ok=True)
    except OSError:
        pass


def is_migration_cancel_requested(
    tx_id: str = "",
    *,
    home: Optional[Path] = None,
    env: Optional[Mapping[str, str]] = None,
) -> bool:
    _bh, _leg, _new, state_dir = _state_paths(home=home, env=env)
    flag_path = state_dir / _CANCEL_FLAG_FILENAME
    if not flag_path.is_file():
        return False
    try:
        data = json.loads(flag_path.read_text(encoding="utf-8"))
        flag_tx = str((data or {}).get("tx_id") or "")
        return not flag_tx or not tx_id or flag_tx == tx_id
    except Exception:
        return True


def prepare_migration_transaction(
    *,
    home: Optional[Path] = None,
    env: Optional[Mapping[str, str]] = None,
) -> dict[str, Any]:
    """为主程序拉起独立迁移工作进程登记 QUEUED 事务（绝不提前创建目标目录）。"""
    _bh, legacy_root, new_root, state_dir = _state_paths(home=home, env=env)
    outcome = select_startup_data_dir(home=home, env=env)
    if outcome.status != "legacy_active":
        return {"ok": False, "msg": f"当前状态不允许开始迁移（{outcome.status}）"}
    tx_id = uuid.uuid4().hex
    clear_migration_cancel(home=home, env=env)
    _atomic_write_json(
        state_dir / _ACTIVE_TX_FILENAME,
        {
            "version": _STATE_VERSION,
            "tx_id": tx_id,
            "stage": STAGE_QUEUED,
            "staging_name": "",
            "updated_at": time.time(),
            "pid": os.getpid(),
            "expected_root_files": [],
            "has_remaining_cleanup": False,
            "has_skipped_items": False,
        },
    )
    write_migration_progress(
        {
            "tx_id": tx_id,
            "stage": STAGE_QUEUED,
            "label": "正在准备独立迁移环境…",
            "percent": 0,
            "in_progress": True,
            "cancellable": True,
            "pid": os.getpid(),
        },
        home=home,
        env=env,
    )
    return {
        "ok": True,
        "tx_id": tx_id,
        "legacy_dir": str(legacy_root),
        "target_dir": str(new_root),
    }


def recover_interrupted_migration(
    *,
    home: Optional[Path] = None,
    env: Optional[Mapping[str, str]] = None,
) -> MigrationOutcome:
    return run_user_data_migration(home=home, env=env)


def retry_migration_cleanup(
    *,
    home: Optional[Path] = None,
    env: Optional[Mapping[str, str]] = None,
) -> MigrationOutcome:
    return run_user_data_migration(home=home, env=env)


# ---------------------------------------------------------------------------
# 主迁移入口
# ---------------------------------------------------------------------------

def run_user_data_migration(
    *,
    home: Optional[Path] = None,
    env: Optional[Mapping[str, str]] = None,
    lock_timeout: float = 15.0,
    disk_usage_fn: Optional[Callable[[Path], Any]] = None,
    identity_checker: Optional[Callable[[Path], tuple[bool, str]]] = None,
    post_switch_check: Optional[Callable[[Path], None]] = None,
    stage_hook: Optional[Callable[[str, dict[str, Any]], None]] = None,
    progress_callback: Optional[Callable[[dict[str, Any]], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
    tx_id_override: Optional[str] = None,
) -> MigrationOutcome:
    """执行一次用户数据目录检查、事务恢复或显式迁移。"""
    explicit = get_explicit_data_dir(env)
    if explicit is not None:
        explicit_path, source = explicit
        return MigrationOutcome(
            status="custom_dir",
            active_dir=explicit_path,
            source=source,
            is_custom=True,
        )

    base_home = Path(home) if home is not None else get_user_home()
    legacy_root = get_legacy_data_dir(base_home)
    new_root = get_default_data_dir(base_home)
    state_dir = get_migration_state_dir(home=base_home, env=env)
    state_path = state_dir / _STATE_FILENAME
    lock_path = state_dir / _LOCK_FILENAME

    chk_identity = identity_checker or _default_identity_checker
    ok_id, id_reason = chk_identity(legacy_root)
    if not ok_id:
        # 身份不匹配（系统账户/管理员代输凭据）：暂缓迁移且禁止创建空库覆盖
        _clear_queued_marker_for_tx(state_dir, str(tx_id_override or ""))
        active = legacy_root if legacy_root.exists() and not new_root.exists() else new_root
        return MigrationOutcome(
            status="deferred_elevated",
            active_dir=active,
            source="deferred",
            block_writes=True,
            detail=id_reason,
        )

    with _CrossProcessLock(lock_path, timeout=lock_timeout):
        return _run_migration_locked(
            base_home=base_home,
            legacy_root=legacy_root,
            new_root=new_root,
            state_dir=state_dir,
            state_path=state_path,
            disk_usage_fn=disk_usage_fn or shutil.disk_usage,
            post_switch_check=post_switch_check,
            stage_hook=stage_hook,
            progress_callback=progress_callback,
            cancel_check=cancel_check,
            tx_id_override=tx_id_override,
            home=home,
            env=env,
        )


def _run_migration_locked(
    *,
    base_home: Path,
    legacy_root: Path,
    new_root: Path,
    state_dir: Path,
    state_path: Path,
    disk_usage_fn: Callable[[Path], Any],
    post_switch_check: Optional[Callable[[Path], None]],
    stage_hook: Optional[Callable[[str, dict[str, Any]], None]],
    progress_callback: Optional[Callable[[dict[str, Any]], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
    tx_id_override: Optional[str] = None,
    home: Optional[Path] = None,
    env: Optional[Mapping[str, str]] = None,
) -> MigrationOutcome:
    def _emit_progress(
        stage_name: str,
        label: str,
        percent: Optional[int],
        *,
        tx_id_val: str = "",
        in_progress: bool = True,
        cancellable: bool = True,
        extra: Optional[dict[str, Any]] = None,
    ) -> None:
        payload: dict[str, Any] = {
            "tx_id": tx_id_val,
            "stage": stage_name,
            "label": label,
            "percent": percent,
            "in_progress": in_progress,
            "cancellable": cancellable,
            "pid": os.getpid(),
            "updated_at": time.time(),
        }
        if extra:
            payload.update(extra)
        write_migration_progress(payload, home=home, env=env)
        if progress_callback is not None:
            try:
                progress_callback(dict(payload))
            except Exception:
                pass

    def _check_cancelled(tx_id_val: str = "") -> None:
        if cancel_check is not None and cancel_check():
            raise _CancelledByUser("用户已取消迁移")
        if is_migration_cancel_requested(tx_id_val, home=home, env=env):
            raise _CancelledByUser("用户已取消迁移")

    def _save_state(payload: dict[str, Any]) -> None:
        _atomic_write_json(state_path, payload)
        _write_active_marker(state_dir, payload)
        if payload.get("stage") in (STAGE_COMMITTED, STAGE_CLEANUP_PENDING, STAGE_DONE):
            _update_selected_root_pref("new", home=home, env=env)

    def _clear_state() -> None:
        try:
            state_path.unlink(missing_ok=True)
        except OSError:
            pass
        _clear_active_marker(state_dir)
        clear_migration_cancel(home=home, env=env)

    # 1. 恢复先于普通目录判断
    if state_path.exists():
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
            if not isinstance(state, dict) or "stage" not in state:
                raise ValueError("invalid migration state structure")
        except Exception:
            _quarantine_corrupt_state(state_path)
            if legacy_root.exists() and new_root.exists():
                return MigrationOutcome(
                    status="dual_dir_conflict",
                    active_dir=new_root,
                    source="conflict",
                    notice=NOTICE_DUAL_DIR_CONFLICT,
                    block_writes=True,
                    detail="迁移状态记录损坏且新旧目录同时存在，已保留双方并停止写入",
                )
            state = None
        if state is not None:
            stage = str(state.get("stage") or "")
            tx_id = str(state.get("tx_id") or "")
            staging_name = str(state.get("staging_name") or "")
            staging_marker = str(state.get("staging_marker") or "")
            manifest = state.get("manifest") if isinstance(state.get("manifest"), dict) else {}

            if stage in (STAGE_COMMITTED, STAGE_CLEANUP_PENDING):
                if not new_root.exists():
                    return MigrationOutcome(
                        status="dual_dir_conflict",
                        active_dir=new_root,
                        source="conflict",
                        notice=NOTICE_DUAL_DIR_CONFLICT,
                        block_writes=True,
                        detail="已记录提交迁移但新目录缺失",
                    )
                ok_target, target_err = _verify_committed_target_integrity(
                    new_root, legacy_root, state
                )
                if not ok_target:
                    return MigrationOutcome(
                        status="blocked",
                        active_dir=new_root,
                        source="target_integrity_failed",
                        notice=NOTICE_TARGET_INCOMPLETE,
                        block_writes=True,
                        detail=target_err,
                    )
                try:
                    (new_root / _CANDIDATE_MARKER_FILENAME).unlink(missing_ok=True)
                except OSError:
                    pass
                if legacy_root.exists():
                    rem_files, rem_dbs, modified_items = _cleanup_manifest_items(legacy_root, manifest)
                    if rem_files or rem_dbs:
                        filtered_manifest = {
                            "files": {k: v for k, v in (manifest.get("files") or {}).items() if k in rem_files},
                            "dbs": {k: v for k, v in (manifest.get("dbs") or {}).items() if k in rem_dbs},
                            "skipped": manifest.get("skipped") or [],
                        }
                        state["stage"] = STAGE_CLEANUP_PENDING
                        state["manifest"] = filtered_manifest
                        state["updated_at"] = time.time()
                        _save_state(state)
                        if modified_items:
                            return MigrationOutcome(
                                status="dual_dir_conflict",
                                active_dir=new_root,
                                source="conflict",
                                notice=NOTICE_DUAL_DIR_CONFLICT,
                                block_writes=True,
                                detail=f"清理旧目录时检测到源数据已变更，已保留双方: {', '.join(modified_items)}",
                                remaining_cleanup=rem_files + rem_dbs,
                            )
                        return MigrationOutcome(
                            status="cleanup_pending",
                            active_dir=new_root,
                            source="migrated",
                            notice=NOTICE_CLEANUP_PENDING,
                            remaining_cleanup=rem_files + rem_dbs,
                        )
                    if modified_items:
                        _clear_state()
                        _update_selected_root_pref(None, home=home, env=env)
                        return MigrationOutcome(
                            status="dual_dir_conflict",
                            active_dir=new_root,
                            source="conflict",
                            notice=NOTICE_DUAL_DIR_CONFLICT,
                            block_writes=True,
                            detail=f"清理旧目录时检测到源数据已变更，已保留双方: {', '.join(modified_items)}",
                        )
                state["stage"] = STAGE_DONE
                state["manifest"] = {"files": {}, "dbs": {}, "skipped": manifest.get("skipped") or []}
                state["updated_at"] = time.time()
                _save_state(state)
                _emit_progress(STAGE_DONE, "迁移与清理已完成", 100, tx_id_val=tx_id, in_progress=False, cancellable=False)
                return MigrationOutcome(
                    status="migrated",
                    active_dir=new_root,
                    source="migrated",
                    skipped_items=list(manifest.get("skipped") or []),
                    has_legacy_remnants=legacy_root.exists() and _dir_has_any_entry(legacy_root),
                    tx_stage=STAGE_DONE,
                    tx_id=tx_id,
                )

            if stage == STAGE_SWITCHING:
                # 尚未到达 COMMITTED：优先回滚到原旧目录
                staging_dir = _safe_staging_dir(base_home, staging_name)
                if new_root.exists():
                    marker = _read_candidate_marker(new_root)
                    if (
                        marker is not None
                        and marker.get("tx_id") == tx_id
                        and marker.get("marker") == staging_marker
                        and staging_dir is not None
                        and not staging_dir.exists()
                    ):
                        try:
                            os.replace(new_root, staging_dir)
                        except OSError as exc:
                            return MigrationOutcome(
                                status="blocked",
                                active_dir=legacy_root,
                                source="rollback_pending",
                                notice=NOTICE_ROLLED_BACK,
                                block_writes=True,
                                detail=f"SWITCHING 回滚改名失败，已保留双方待重试: {exc}",
                            )
                        _remove_staging_dir(staging_dir)
                    else:
                        return MigrationOutcome(
                            status="dual_dir_conflict",
                            active_dir=new_root,
                            source="conflict",
                            notice=NOTICE_DUAL_DIR_CONFLICT,
                            block_writes=True,
                            detail="SWITCHING 恢复检测到非本事务候选目录，已保留双方",
                        )
                elif staging_dir is not None:
                    _remove_staging_dir(staging_dir)
                try:
                    _verify_legacy_usable(legacy_root)
                except Exception as exc:
                    return MigrationOutcome(
                        status="blocked",
                        active_dir=legacy_root,
                        source="rollback_failed",
                        block_writes=True,
                        detail=f"回滚后旧数据自检失败: {exc}",
                    )
                _clear_state()
                return MigrationOutcome(
                    status="rolled_back",
                    active_dir=legacy_root,
                    source="legacy_fallback",
                    notice=NOTICE_ROLLED_BACK,
                    detail="上次切换未完成，已自动回滚至原数据目录",
                )

            if stage in (STAGE_PREPARED, STAGE_STAGED, STAGE_VALIDATED):
                staging_dir = _safe_staging_dir(base_home, staging_name)
                _remove_staging_dir(staging_dir)
                _clear_state()

            elif stage == STAGE_DONE:
                expected_files = [
                    x
                    for x in (state.get("expected_root_files") or [])
                    if isinstance(x, str) and x
                ]
                new_ok = (
                    new_root.is_dir()
                    and not _is_reparse_or_link(new_root)
                    and all(
                        (
                            _safe_child_path(new_root, rel) is not None
                            and _safe_child_path(new_root, rel).is_file()
                        )
                        for rel in expected_files
                    )
                )
                if new_ok:
                    has_remnants = legacy_root.exists() and _dir_has_any_entry(legacy_root)
                    return MigrationOutcome(
                        status="already_new",
                        active_dir=new_root,
                        source="default",
                        has_legacy_remnants=has_remnants,
                        tx_stage=STAGE_DONE,
                        tx_id=tx_id,
                    )
                # STAGE_DONE 记录的新目录缺失或关键文件不完整：清除陈旧 DONE 状态与 new 偏好，
                # 允许后续逻辑回退旧目录或由用户显式抉择，避免卡死在 target_missing_recovery。
                _clear_state()
                _update_selected_root_pref(None, home=home, env=env)

    # 2. 常规目录状态判断
    has_legacy = os.path.lexists(legacy_root)
    has_new = os.path.lexists(new_root)

    if not has_legacy and not has_new:
        _clear_queued_marker_for_tx(state_dir, str(tx_id_override or ""))
        return MigrationOutcome(
            status="fresh",
            active_dir=new_root,
            source="default",
        )
    if not has_legacy and has_new:
        _clear_queued_marker_for_tx(state_dir, str(tx_id_override or ""))
        return MigrationOutcome(
            status="already_new",
            active_dir=new_root,
            source="default",
        )
    if has_legacy and has_new:
        _clear_queued_marker_for_tx(state_dir, str(tx_id_override or ""))
        return MigrationOutcome(
            status="dual_dir_conflict",
            active_dir=new_root,
            source="conflict",
            notice=NOTICE_DUAL_DIR_CONFLICT,
            block_writes=True,
            detail="新旧默认数据目录同时存在且无匹配迁移事务，已保留双方",
        )

    # 3. 仅旧目录存在 -> 进入迁移事务
    if _is_reparse_or_link(legacy_root) or not legacy_root.is_dir():
        _clear_queued_marker_for_tx(state_dir, str(tx_id_override or ""))
        return MigrationOutcome(
            status="blocked",
            active_dir=legacy_root,
            source="legacy_blocked",
            block_writes=True,
            detail="旧数据目录为符号链接/重解析点或非目录，拒绝自动迁移",
        )

    try:
        _check_cancelled(str(tx_id_override or ""))
    except _CancelledByUser:
        clear_migration_cancel(home=home, env=env)
        _clear_active_marker(state_dir)
        _emit_progress("cancelled", "已取消迁移，原数据保持不变", 0, tx_id_val=str(tx_id_override or ""), in_progress=False, cancellable=False)
        return MigrationOutcome(
            status="cancelled",
            active_dir=legacy_root,
            source="user_cancelled",
            detail="已取消迁移，原数据保持不变",
        )

    busy_reason = _detect_active_legacy_writer(legacy_root)
    if busy_reason:
        _clear_queued_marker_for_tx(state_dir, str(tx_id_override or ""))
        return MigrationOutcome(
            status="legacy_in_use",
            active_dir=legacy_root,
            source="legacy_in_use",
            notice=NOTICE_LEGACY_IN_USE,
            block_writes=True,
            detail=busy_reason,
        )

    # worker 接管后立即把 QUEUED 归属刷新为本进程，避免盘点/等待期间被并发启动误判为过期队列
    _take_over_queued_marker(state_dir, str(tx_id_override or ""))

    # 3.1 PREPARED
    _emit_progress("checking", "正在检查数据…", None, tx_id_val=str(tx_id_override or ""), cancellable=True)

    db_rels, file_rels, skipped_items, total_bytes = _inventory_legacy_dir(legacy_root)
    required_bytes = int(total_bytes * 1.2) + _MIN_SPACE_MARGIN_BYTES
    try:
        usage = disk_usage_fn(base_home)
        free_bytes = int(getattr(usage, "free", usage[2]))
    except Exception:
        free_bytes = required_bytes
    if free_bytes < required_bytes:
        _clear_active_marker(state_dir)
        _emit_progress("blocked", "磁盘可用空间不足", 0, in_progress=False, cancellable=False)
        return MigrationOutcome(
            status="blocked",
            active_dir=legacy_root,
            source="insufficient_space",
            block_writes=True,
            detail=f"磁盘可用空间不足（需要约 {required_bytes} 字节，可用 {free_bytes} 字节）",
        )

    tx_id = str(tx_id_override or "").strip() or uuid.uuid4().hex
    staging_marker = uuid.uuid4().hex
    staging_name = f".xy-mig-{tx_id[:12]}-{uuid.uuid4().hex[:6]}"
    staging_dir = base_home / staging_name

    state_payload: dict[str, Any] = {
        "version": _STATE_VERSION,
        "tx_id": tx_id,
        "stage": STAGE_PREPARED,
        "staging_name": staging_name,
        "staging_marker": staging_marker,
        "started_at": time.time(),
        "updated_at": time.time(),
        "manifest": {"files": {}, "dbs": {}, "skipped": skipped_items},
    }

    try:
        _check_cancelled(tx_id)
        staging_dir.mkdir(parents=False, exist_ok=False)
        _atomic_write_json(
            staging_dir / _CANDIDATE_MARKER_FILENAME,
            {"tx_id": tx_id, "marker": staging_marker},
        )
        _save_state(state_payload)
        _emit_progress(STAGE_PREPARED, "已准备迁移事务", 5, tx_id_val=tx_id, cancellable=True)
        if stage_hook:
            stage_hook(STAGE_PREPARED, dict(state_payload))
    except _CancelledByUser:
        _remove_staging_dir(staging_dir)
        _clear_state()
        _emit_progress("cancelled", "已取消迁移，原数据保持不变", 0, tx_id_val=tx_id, in_progress=False, cancellable=False)
        return MigrationOutcome(
            status="cancelled",
            active_dir=legacy_root,
            source="user_cancelled",
            detail="已取消迁移，原数据保持不变",
        )
    except Exception as exc:
        _remove_staging_dir(staging_dir)
        _clear_state()
        _emit_progress("rolled_back", f"准备阶段失败: {exc}", 0, tx_id_val=tx_id, in_progress=False, cancellable=False)
        return MigrationOutcome(
            status="rolled_back",
            active_dir=legacy_root,
            source="legacy_fallback",
            notice=NOTICE_ROLLED_BACK,
            detail=f"PREPARED 阶段失败: {exc}",
        )

    # 3.2 STAGED
    files_manifest: dict[str, Any] = {}
    dbs_manifest: dict[str, Any] = {}
    external_warnings: list[str] = []
    total_units = max(1, len(file_rels) + len(db_rels))
    done_units = 0

    try:
        for rel in file_rels:
            _check_cancelled(tx_id)
            src = _safe_child_path(legacy_root, rel)
            dst = _safe_child_path(staging_dir, rel)
            if src is None or dst is None:
                raise RuntimeError(f"非法相对路径: {rel}")
            before_stat = _stat_identity(src)
            src_hash = _sha256_file(src)
            _copy_file_preserving(src, dst)
            after_stat = _stat_identity(src)
            if before_stat != after_stat:
                raise RuntimeError(f"迁移过程中源文件发生变化: {rel}")
            files_manifest[rel] = {
                "stat": before_stat,
                "sha256": src_hash,
                "rewritten": False,
            }
            done_units += 1
            if done_units % 25 == 0 or done_units == len(file_rels):
                pct = 10 + int(45 * done_units / total_units)
                _emit_progress(STAGE_STAGED, f"正在复制用户文件 ({done_units}/{total_units})…", pct, tx_id_val=tx_id, cancellable=True)

        if "config.json" in files_manifest:
            staged_cfg = staging_dir / "config.json"
            config_rewritten, cfg_warnings = _rewrite_config_paths(
                staged_cfg, legacy_root, new_root
            )
            external_warnings.extend(cfg_warnings)
            if config_rewritten:
                files_manifest["config.json"]["rewritten"] = True
                files_manifest["config.json"]["staged_sha256"] = _sha256_file(staged_cfg)

        if "active_skills.json" in files_manifest:
            staged_skills = staging_dir / "active_skills.json"
            skills_rw, skills_warnings = _rewrite_active_skills_paths(
                staged_skills, staging_dir, legacy_root, new_root
            )
            external_warnings.extend(skills_warnings)
            if skills_rw:
                files_manifest["active_skills.json"]["rewritten"] = True
                files_manifest["active_skills.json"]["staged_sha256"] = _sha256_file(staged_skills)

        if "mcp.json" in files_manifest:
            staged_mcp = staging_dir / "mcp.json"
            mcp_rw, mcp_warnings = _rewrite_mcp_paths(
                staged_mcp, staging_dir, legacy_root, new_root
            )
            external_warnings.extend(mcp_warnings)
            if mcp_rw:
                files_manifest["mcp.json"]["rewritten"] = True
                files_manifest["mcp.json"]["staged_sha256"] = _sha256_file(staged_mcp)

        if "hooks.json" in files_manifest:
            staged_hooks = staging_dir / "hooks.json"
            staged_trust = staging_dir / "hook_trust.json"
            hooks_rw, trust_rw, hook_warnings = _rewrite_hooks_paths(
                staged_hooks, staged_trust, staging_dir, legacy_root, new_root
            )
            external_warnings.extend(hook_warnings)
            if hooks_rw:
                files_manifest["hooks.json"]["rewritten"] = True
                files_manifest["hooks.json"]["staged_sha256"] = _sha256_file(staged_hooks)
            if trust_rw and "hook_trust.json" in files_manifest:
                files_manifest["hook_trust.json"]["rewritten"] = True
                files_manifest["hook_trust.json"]["staged_sha256"] = _sha256_file(staged_trust)

        for db_rel in db_rels:
            _check_cancelled(tx_id)
            src_db = _safe_child_path(legacy_root, db_rel)
            dst_db = _safe_child_path(staging_dir, db_rel)
            if src_db is None or dst_db is None:
                raise RuntimeError(f"非法数据库路径: {db_rel}")
            before_fp = _db_group_fingerprint(legacy_root, db_rel)
            src_summary = _sqlite_summary(src_db)
            _sqlite_backup(src_db, dst_db)
            after_fp = _db_group_fingerprint(legacy_root, db_rel)
            if not _db_group_fingerprint_matches(after_fp, before_fp):
                raise RuntimeError(f"迁移过程中数据库发生变化: {db_rel}")
            dbs_manifest[db_rel] = {
                "stat": before_fp[""]["stat"],
                "group_fp": before_fp,
                "summary": src_summary,
            }
            done_units += 1
            pct = 10 + int(45 * done_units / total_units)
            _emit_progress(STAGE_STAGED, f"正在备份数据库 ({db_rel})…", pct, tx_id_val=tx_id, cancellable=True)

        state_payload["stage"] = STAGE_STAGED
        state_payload["updated_at"] = time.time()
        state_payload["manifest"] = {
            "files": files_manifest,
            "dbs": dbs_manifest,
            "skipped": skipped_items,
        }
        _save_state(state_payload)
        if stage_hook:
            stage_hook(STAGE_STAGED, dict(state_payload))
    except _CancelledByUser:
        _remove_staging_dir(staging_dir)
        _clear_state()
        _emit_progress("cancelled", "已取消迁移，原数据保持不变", 0, tx_id_val=tx_id, in_progress=False, cancellable=False)
        return MigrationOutcome(
            status="cancelled",
            active_dir=legacy_root,
            source="user_cancelled",
            detail="已取消迁移，原数据保持不变",
        )
    except Exception as exc:
        _remove_staging_dir(staging_dir)
        _clear_state()
        _emit_progress("rolled_back", f"复制阶段失败: {exc}", 0, tx_id_val=tx_id, in_progress=False, cancellable=False)
        return MigrationOutcome(
            status="rolled_back",
            active_dir=legacy_root,
            source="legacy_fallback",
            notice=NOTICE_ROLLED_BACK,
            detail=f"STAGED 阶段失败: {exc}",
        )

    def _ensure_source_unchanged() -> None:
        busy = _detect_active_legacy_writer(legacy_root)
        if busy:
            raise _LegacyBusyError(busy)
        drift = _detect_source_drift(legacy_root, files_manifest, dbs_manifest)
        if drift:
            raise _SourceDriftError(drift)

    # 3.3 VALIDATED
    _emit_progress(STAGE_VALIDATED, "正在校验迁移数据与凭据完整性…", 65, tx_id_val=tx_id, cancellable=True)
    _json_validate_files = {"config.json", "active_skills.json", "mcp.json", "hooks.json", "hook_trust.json"}
    try:
        for rel, meta in files_manifest.items():
            _check_cancelled(tx_id)
            dst = _safe_child_path(staging_dir, rel)
            dst_fs = _fs_path(dst) if dst is not None else ""
            if dst is None or not os.path.isfile(dst_fs):
                raise RuntimeError(f"暂存文件缺失: {rel}")
            expected_hash = meta.get("staged_sha256") if meta.get("rewritten") else meta.get("sha256")
            if _sha256_file(dst_fs) != expected_hash:
                raise RuntimeError(f"暂存文件校验和不一致: {rel}")
            if rel in _json_validate_files:
                with open(dst_fs, "r", encoding="utf-8") as _jf:
                    json.loads(_jf.read())

        for db_rel, meta in dbs_manifest.items():
            _check_cancelled(tx_id)
            dst_db = _safe_child_path(staging_dir, db_rel)
            if dst_db is None or not dst_db.is_file():
                raise RuntimeError(f"暂存数据库缺失: {db_rel}")
            dst_summary = _sqlite_summary(dst_db)
            if dst_summary != meta["summary"]:
                raise RuntimeError(f"数据库一致性校验不匹配: {db_rel}")

        _verify_credentials_migration(legacy_root, staging_dir)

        if os.path.lexists(new_root):
            raise RuntimeError("切换前检测到目标新目录已存在")

        _ensure_source_unchanged()
        _check_cancelled(tx_id)

        state_payload["stage"] = STAGE_VALIDATED
        state_payload["updated_at"] = time.time()
        _save_state(state_payload)
        if stage_hook:
            stage_hook(STAGE_VALIDATED, dict(state_payload))
    except _CancelledByUser:
        _remove_staging_dir(staging_dir)
        _clear_state()
        _emit_progress("cancelled", "已取消迁移，原数据保持不变", 0, tx_id_val=tx_id, in_progress=False, cancellable=False)
        return MigrationOutcome(
            status="cancelled",
            active_dir=legacy_root,
            source="user_cancelled",
            detail="已取消迁移，原数据保持不变",
        )
    except Exception as exc:
        _remove_staging_dir(staging_dir)
        _clear_state()
        if isinstance(exc, _LegacyBusyError):
            _emit_progress("legacy_in_use", str(exc), 0, tx_id_val=tx_id, in_progress=False, cancellable=False)
            return MigrationOutcome(
                status="legacy_in_use",
                active_dir=legacy_root,
                source="legacy_in_use",
                notice=NOTICE_LEGACY_IN_USE,
                block_writes=True,
                detail=str(exc),
            )
        _emit_progress("rolled_back", f"校验阶段失败: {exc}", 0, tx_id_val=tx_id, in_progress=False, cancellable=False)
        return MigrationOutcome(
            status="rolled_back",
            active_dir=legacy_root,
            source="legacy_fallback",
            notice=NOTICE_ROLLED_BACK,
            detail=f"VALIDATED 阶段失败: {exc}",
        )

    # 切换临界区前最后一次安全取消点；进入 SWITCHING 后绝不再接受取消
    try:
        _check_cancelled(tx_id)
    except _CancelledByUser:
        _remove_staging_dir(staging_dir)
        _clear_state()
        _emit_progress("cancelled", "已取消迁移，原数据保持不变", 0, tx_id_val=tx_id, in_progress=False, cancellable=False)
        return MigrationOutcome(
            status="cancelled",
            active_dir=legacy_root,
            source="user_cancelled",
            detail="已取消迁移，原数据保持不变",
        )

    # 3.4 SWITCHING -> 持久化 COMMITTED（先落盘提交状态，再清除候选标记）
    _emit_progress(STAGE_SWITCHING, "正在切换至新数据目录（关键阶段不可取消）…", 80, tx_id_val=tx_id, cancellable=False)
    switched = False
    try:
        _ensure_source_unchanged()
        state_payload["stage"] = STAGE_SWITCHING
        state_payload["updated_at"] = time.time()
        _save_state(state_payload)
        if stage_hook:
            stage_hook(STAGE_SWITCHING, dict(state_payload))

        _ensure_source_unchanged()
        os.replace(staging_dir, new_root)
        switched = True

        _side_effect_free_init_check(new_root, db_rels)
        if post_switch_check is not None:
            post_switch_check(new_root)

        _ensure_source_unchanged()

        new_st = os.lstat(new_root)
        state_payload["target_dir_id"] = {
            "dev": int(getattr(new_st, "st_dev", 0)),
            "ino": int(getattr(new_st, "st_ino", 0)),
        }
        state_payload["target_dbs"] = {
            db_rel: {"tables": list((meta.get("summary") or {}).get("tables") or [])}
            for db_rel, meta in dbs_manifest.items()
        }
        state_payload["stage"] = STAGE_COMMITTED
        state_payload["updated_at"] = time.time()
        _save_state(state_payload)
    except Exception as exc:
        persisted_committed = False
        try:
            if state_path.is_file():
                disk_state = json.loads(state_path.read_text(encoding="utf-8"))
                persisted_committed = (
                    isinstance(disk_state, dict)
                    and disk_state.get("tx_id") == tx_id
                    and disk_state.get("stage") == STAGE_COMMITTED
                )
        except Exception:
            persisted_committed = False

        if not persisted_committed:
            if switched and new_root.exists() and not staging_dir.exists():
                try:
                    os.replace(new_root, staging_dir)
                except Exception as undo_exc:
                    return MigrationOutcome(
                        status="blocked",
                        active_dir=legacy_root,
                        source="rollback_pending",
                        notice=NOTICE_ROLLED_BACK,
                        block_writes=True,
                        detail=f"切换或提交失败且回滚改名失败: {exc}; undo={undo_exc}",
                    )
            _remove_staging_dir(staging_dir)
            try:
                _verify_legacy_usable(legacy_root)
            except Exception as leg_exc:
                return MigrationOutcome(
                    status="blocked",
                    active_dir=legacy_root,
                    source="rollback_failed",
                    block_writes=True,
                    detail=f"切换失败后旧数据不可读: {leg_exc}",
                )
            _clear_state()
            if isinstance(exc, _LegacyBusyError):
                return MigrationOutcome(
                    status="legacy_in_use",
                    active_dir=legacy_root,
                    source="legacy_in_use",
                    notice=NOTICE_LEGACY_IN_USE,
                    block_writes=True,
                    detail=str(exc),
                )
            return MigrationOutcome(
                status="rolled_back",
                active_dir=legacy_root,
                source="legacy_fallback",
                notice=NOTICE_ROLLED_BACK,
                detail=f"SWITCHING/COMMITTED 失败，已回滚: {exc}",
            )

    # 3.5 COMMITTED 已落盘 -> 去除候选标记 -> 立即清理 -> DONE / CLEANUP_PENDING
    if stage_hook:
        stage_hook(STAGE_COMMITTED, dict(state_payload))
    try:
        (new_root / _CANDIDATE_MARKER_FILENAME).unlink(missing_ok=True)
    except OSError:
        pass

    rem_files, rem_dbs, modified_items = _cleanup_manifest_items(legacy_root, state_payload["manifest"])
    if rem_files or rem_dbs:
        state_payload["stage"] = STAGE_CLEANUP_PENDING
        state_payload["manifest"] = {
            "files": {k: v for k, v in files_manifest.items() if k in rem_files},
            "dbs": {k: v for k, v in dbs_manifest.items() if k in rem_dbs},
            "skipped": skipped_items,
        }
        state_payload["updated_at"] = time.time()
        _save_state(state_payload)
        if modified_items:
            return MigrationOutcome(
                status="dual_dir_conflict",
                active_dir=new_root,
                source="conflict",
                notice=NOTICE_DUAL_DIR_CONFLICT,
                block_writes=True,
                detail=f"清理旧目录时检测到源数据已变更，已保留双方: {', '.join(modified_items)}",
                external_path_warnings=external_warnings,
                skipped_items=skipped_items,
                remaining_cleanup=rem_files + rem_dbs,
            )
        return MigrationOutcome(
            status="cleanup_pending",
            active_dir=new_root,
            source="migrated",
            notice=NOTICE_CLEANUP_PENDING,
            external_path_warnings=external_warnings,
            skipped_items=skipped_items,
            remaining_cleanup=rem_files + rem_dbs,
        )

    if modified_items:
        _clear_state()
        _update_selected_root_pref(None, home=home, env=env)
        return MigrationOutcome(
            status="dual_dir_conflict",
            active_dir=new_root,
            source="conflict",
            notice=NOTICE_DUAL_DIR_CONFLICT,
            block_writes=True,
            detail=f"清理旧目录时检测到源数据已变更，已保留双方: {', '.join(modified_items)}",
            external_path_warnings=external_warnings,
            skipped_items=skipped_items,
        )

    state_payload["stage"] = STAGE_DONE
    state_payload["manifest"] = {"files": {}, "dbs": {}, "skipped": skipped_items}
    state_payload["updated_at"] = time.time()
    _save_state(state_payload)
    _emit_progress(STAGE_DONE, "迁移完成，已切换至新目录", 100, tx_id_val=tx_id, in_progress=False, cancellable=False)
    return MigrationOutcome(
        status="migrated",
        active_dir=new_root,
        source="migrated",
        external_path_warnings=external_warnings,
        skipped_items=skipped_items,
        has_legacy_remnants=legacy_root.exists() and _dir_has_any_entry(legacy_root),
        tx_stage=STAGE_DONE,
        tx_id=tx_id,
    )


# ---------------------------------------------------------------------------
# 已迁移用户的旧目录残留检查与补齐（绝不在启动时调用）
# ---------------------------------------------------------------------------

_REMNANT_PLANS_LOCK = threading.Lock()
_REMNANT_PLANS: dict[str, dict[str, Any]] = {}


def _verify_target_authoritative_quick(new_root: Path) -> tuple[bool, str]:
    if not new_root.is_dir() or _is_reparse_or_link(new_root):
        return False, "新数据目录不存在或为非法链接"
    for db_rel in _KNOWN_SQLITE_DBS:
        db_p = _safe_child_path(new_root, db_rel)
        if db_p is not None and db_p.is_file():
            try:
                conn = sqlite3.connect(_sqlite_ro_uri(db_p), uri=True, timeout=3.0)
                try:
                    qc = conn.execute("PRAGMA quick_check").fetchall()
                    if qc != [("ok",)]:
                        return False, f"新目录数据库校验异常 ({db_rel})"
                finally:
                    conn.close()
            except Exception as exc:
                return False, f"新目录数据库不可读 ({db_rel}): {exc}"
    return True, ""


def _count_subtree_files(path: Path) -> tuple[int, int]:
    files = 0
    total_bytes = 0
    if _is_reparse_or_link(path):
        return 0, 0
    path_fs = _fs_path(path)
    if os.path.isfile(path_fs):
        try:
            return 1, int(os.lstat(path_fs).st_size)
        except OSError:
            return 1, 0
    for root_str, dirnames, filenames in os.walk(path_fs, followlinks=False):
        root_p = Path(_strip_fs_prefix(root_str))
        dirnames[:] = [d for d in dirnames if not _is_reparse_or_link(root_p / d)]
        for fname in filenames:
            fp = root_p / fname
            fp_fs = _fs_path(fp)
            if _is_reparse_or_link(fp_fs):
                continue
            files += 1
            try:
                total_bytes += int(os.lstat(fp_fs).st_size)
            except OSError:
                pass
    return files, total_bytes


def inspect_legacy_remnants(
    *,
    home: Optional[Path] = None,
    env: Optional[Mapping[str, str]] = None,
) -> dict[str, Any]:
    """仅由设置页显式触发：盘点旧目录残留并分类，绝不覆盖新目录已有正式库或文件。"""
    explicit = get_explicit_data_dir(env)
    if explicit is not None:
        return {"ok": False, "msg": "当前通过环境变量指定数据目录，不支持检查旧目录"}

    base_home, legacy_root, new_root, _state_dir = _state_paths(home=home, env=env)
    outcome = select_startup_data_dir(home=home, env=env)
    if outcome.status not in ("already_new", "cleanup_pending"):
        return {"ok": False, "msg": f"当前尚未启用新目录（{outcome.status}），无法执行旧目录残留检查"}

    ok_target, target_msg = _verify_target_authoritative_quick(new_root)
    if not ok_target:
        return {"ok": False, "msg": target_msg}

    if not os.path.lexists(legacy_root):
        return {
            "ok": True,
            "plan_id": "",
            "legacy_exists": False,
            "status_label": "清理完成",
            "summary": {
                "missing_count": 0,
                "identical_count": 0,
                "conflict_count": 0,
                "legacy_db_count": 0,
                "cache_group_count": 0,
                "unknown_top_count": 0,
                "unknown_file_count": 0,
                "unsafe_count": 0,
                "in_use_count": 0,
                "total_bytes": 0,
            },
            "items": {},
        }

    if _is_reparse_or_link(legacy_root) or not legacy_root.is_dir():
        return {"ok": False, "msg": "旧数据目录为链接或非目录，已安全跳过"}

    missing_files: list[dict[str, Any]] = []
    identical_files: list[dict[str, Any]] = []
    conflict_files: list[dict[str, Any]] = []
    legacy_dbs: list[dict[str, Any]] = []
    cache_groups: list[dict[str, Any]] = []
    unknown_items: list[dict[str, Any]] = []
    unsafe_items: list[dict[str, Any]] = []
    in_use_items: list[dict[str, Any]] = []
    total_bytes = 0
    unknown_nested_files = 0

    def _classify_known_file(rel: str, src: Path) -> None:
        nonlocal total_bytes
        if _is_reparse_or_link(src) or _has_suspicious_hardlink(src):
            unsafe_items.append({"rel": rel, "reason": "链接或硬链接"})
            return
        try:
            st = os.lstat(_fs_path(src))
            sz = int(st.st_size)
        except OSError:
            in_use_items.append({"rel": rel, "reason": "无法读取文件信息"})
            return
        total_bytes += sz
        if _is_file_open_elsewhere(src):
            in_use_items.append({"rel": rel, "size": sz, "reason": "文件正在被占用"})
            return
        try:
            src_sha = _sha256_file(src)
        except OSError:
            in_use_items.append({"rel": rel, "size": sz, "reason": "文件被占用或不可读"})
            return

        dst = _safe_child_path(new_root, rel)
        if dst is None:
            unsafe_items.append({"rel": rel, "reason": "目标路径不安全"})
            return
        if not os.path.lexists(_fs_path(dst)):
            missing_files.append({"rel": rel, "size": sz, "sha256": src_sha})
            return
        if _is_reparse_or_link(dst) or not os.path.isfile(_fs_path(dst)):
            conflict_files.append({"rel": rel, "size": sz, "reason": "目标路径存在非普通文件"})
            return
        try:
            dst_sha = _sha256_file(dst)
        except OSError:
            conflict_files.append({"rel": rel, "size": sz, "reason": "目标文件不可读"})
            return
        if dst_sha == src_sha:
            identical_files.append({"rel": rel, "size": sz, "sha256": src_sha})
        else:
            conflict_files.append({"rel": rel, "size": sz, "reason": "同名内容不同"})

    for entry in sorted(os.scandir(legacy_root), key=lambda e: e.name):
        name = entry.name
        child = legacy_root / name
        if _is_reparse_or_link(child):
            unsafe_items.append({"rel": name, "reason": "符号链接或重解析点"})
            continue

        if entry.is_dir(follow_symlinks=False):
            if name in _CACHE_GROUP_TOP_DIRS:
                cnt, b_sz = _count_subtree_files(child)
                total_bytes += b_sz
                cache_groups.append({"rel": name, "file_count": cnt, "size": b_sz})
                continue
            if name not in _KNOWN_TOP_DIRS:
                cnt, b_sz = _count_subtree_files(child)
                total_bytes += b_sz
                unknown_nested_files += cnt
                unknown_items.append({"rel": name, "is_dir": True, "file_count": cnt, "size": b_sz})
                continue

            for root_str, dirnames, filenames in os.walk(_fs_path(child), followlinks=False):
                root_p = Path(_strip_fs_prefix(root_str))
                legacy_clean = _strip_fs_prefix(legacy_root)
                kept_dirs: list[str] = []
                for dname in sorted(dirnames):
                    dp = root_p / dname
                    rel_d = _normalize_rel(os.path.relpath(dp, legacy_clean))
                    if _is_reparse_or_link(dp):
                        unsafe_items.append({"rel": rel_d, "reason": "符号链接目录"})
                    else:
                        kept_dirs.append(dname)
                dirnames[:] = kept_dirs

                for fname in sorted(filenames):
                    fp = root_p / fname
                    rel_f = _normalize_rel(os.path.relpath(fp, legacy_clean))
                    if rel_f in _KNOWN_SQLITE_DBS:
                        try:
                            sz = int(os.lstat(_fs_path(fp)).st_size)
                        except OSError:
                            sz = 0
                        total_bytes += sz
                        new_db = _safe_child_path(new_root, rel_f)
                        has_new_db = bool(new_db is not None and new_db.is_file())
                        legacy_dbs.append({
                            "rel": rel_f,
                            "size": sz,
                            "new_exists": has_new_db,
                            "note": "新目录已有正式库，禁止覆盖或自动合并" if has_new_db else "旧数据库（未自动导入）",
                        })
                        continue
                    if _is_db_sidecar_rel(rel_f):
                        continue
                    _classify_known_file(rel_f, fp)
            continue

        if name in _TRANSIENT_RUNTIME_FILES:
            try:
                sz = int(os.lstat(child).st_size)
            except OSError:
                sz = 0
            total_bytes += sz
            cache_groups.append({"rel": name, "file_count": 1, "size": sz})
            continue
        if name in _KNOWN_SQLITE_DBS:
            try:
                sz = int(os.lstat(child).st_size)
            except OSError:
                sz = 0
            total_bytes += sz
            new_db = _safe_child_path(new_root, name)
            has_new_db = bool(new_db is not None and new_db.is_file())
            legacy_dbs.append({
                "rel": name,
                "size": sz,
                "new_exists": has_new_db,
                "note": "新目录已有正式库，禁止覆盖或自动合并" if has_new_db else "旧数据库（未自动导入）",
            })
            continue
        if _is_db_sidecar_rel(name):
            continue
        if _is_known_top_file(name):
            _classify_known_file(name, child)
        else:
            if _has_suspicious_hardlink(child):
                unsafe_items.append({"rel": name, "reason": "硬链接"})
                continue
            try:
                sz = int(os.lstat(child).st_size)
            except OSError:
                sz = 0
            total_bytes += sz
            unknown_nested_files += 1
            unknown_items.append({"rel": name, "is_dir": False, "file_count": 1, "size": sz})

    plan_id = uuid.uuid4().hex
    plan_record = {
        "plan_id": plan_id,
        "created_at": time.time(),
        "home": str(base_home),
        "legacy_root": str(legacy_root),
        "new_root": str(new_root),
        "missing_files": missing_files,
        "identical_files": identical_files,
        "cache_groups": cache_groups,
        "unknown_items": unknown_items,
    }
    with _REMNANT_PLANS_LOCK:
        if len(_REMNANT_PLANS) >= 8:
            oldest_key = min(_REMNANT_PLANS, key=lambda k: _REMNANT_PLANS[k].get("created_at", 0))
            _REMNANT_PLANS.pop(oldest_key, None)
        _REMNANT_PLANS[plan_id] = plan_record

    return {
        "ok": True,
        "plan_id": plan_id,
        "legacy_exists": True,
        "status_label": "尚有旧文件待核对",
        "summary": {
            "missing_count": len(missing_files),
            "identical_count": len(identical_files),
            "conflict_count": len(conflict_files),
            "legacy_db_count": len(legacy_dbs),
            "cache_group_count": len(cache_groups),
            "unknown_top_count": len(unknown_items),
            "unknown_file_count": unknown_nested_files,
            "unsafe_count": len(unsafe_items),
            "in_use_count": len(in_use_items),
            "total_bytes": total_bytes,
        },
        "items": {
            "missing": [x["rel"] for x in missing_files[:50]],
            "identical": [x["rel"] for x in identical_files[:50]],
            "conflicts": [{"rel": x["rel"], "reason": x.get("reason", "")} for x in conflict_files[:50]],
            "legacy_dbs": legacy_dbs[:20],
            "cache_groups": cache_groups[:30],
            "unknown": unknown_items[:50],
            "unsafe": unsafe_items[:30],
            "in_use": in_use_items[:30],
        },
    }


def apply_legacy_remnants_plan(
    plan_id: str,
    *,
    copy_missing: bool = True,
    clean_identical: bool = True,
    clean_caches: bool = False,
    preserve_unknown: bool = False,
    home: Optional[Path] = None,
    env: Optional[Mapping[str, str]] = None,
) -> dict[str, Any]:
    """根据已生成的脱敏盘点计划执行安全补齐与逐项核验清理（幂等、不覆盖新库/冲突项）。"""
    explicit = get_explicit_data_dir(env)
    if explicit is not None:
        return {"ok": False, "msg": "自定义环境变量目录模式下禁止执行旧目录清理"}

    with _REMNANT_PLANS_LOCK:
        plan = _REMNANT_PLANS.get(str(plan_id or ""))
    if plan is None:
        return {"ok": False, "msg": "检查方案已过期或不存在，请重新检查旧目录"}

    base_home, legacy_root, new_root, state_dir = _state_paths(home=home, env=env)
    if os.path.normcase(os.path.abspath(legacy_root)) != os.path.normcase(os.path.abspath(plan["legacy_root"])):
        return {"ok": False, "msg": "盘点上下文已变化，请重新检查"}

    lock_path = state_dir / _LOCK_FILENAME
    with _CrossProcessLock(lock_path, timeout=10.0):
        ok_target, target_msg = _verify_target_authoritative_quick(new_root)
        if not ok_target:
            return {"ok": False, "msg": target_msg}

        copied: list[str] = []
        cleaned: list[str] = []
        preserved: list[str] = []
        still_in_use: list[str] = []
        warnings: list[str] = []
        touched_dirs: set[str] = set()

        def _track_dir(rel: str) -> None:
            norm = _normalize_rel(rel)
            if "/" in norm:
                parts = norm.split("/")[:-1]
                for i in range(1, len(parts) + 1):
                    touched_dirs.add("/".join(parts[:i]))

        # 1. 仅补齐目标缺失的已知普通文件（绝不覆盖目标已存在文件）
        if copy_missing:
            for item in plan.get("missing_files") or []:
                rel = str(item.get("rel") or "")
                exp_sha = str(item.get("sha256") or "")
                src = _safe_child_path(legacy_root, rel)
                dst = _safe_child_path(new_root, rel)
                if src is None or dst is None or not os.path.isfile(_fs_path(src)):
                    continue
                if _is_reparse_or_link(src) or _has_suspicious_hardlink(src) or _is_file_open_elsewhere(src):
                    still_in_use.append(rel)
                    continue
                if os.path.lexists(_fs_path(dst)):
                    # 幂等保护：目标已经出现，不再覆盖
                    continue
                try:
                    cur_sha = _sha256_file(src)
                    if exp_sha and cur_sha != exp_sha:
                        still_in_use.append(rel)
                        continue
                    _copy_file_preserving(src, dst)
                    if _sha256_file(dst) != cur_sha:
                        try:
                            os.remove(_fs_path(dst))
                        except OSError:
                            pass
                        still_in_use.append(rel)
                        continue
                    copied.append(rel)
                    if rel == "config.json":
                        _rw, w = _rewrite_config_paths(dst, legacy_root, new_root)
                        warnings.extend(w)
                    elif rel == "active_skills.json":
                        _rw, w = _rewrite_active_skills_paths(dst, new_root, legacy_root, new_root)
                        warnings.extend(w)
                    elif rel == "mcp.json":
                        _rw, w = _rewrite_mcp_paths(dst, new_root, legacy_root, new_root)
                        warnings.extend(w)
                    elif rel == "hooks.json":
                        _rw, _trw, w = _rewrite_hooks_paths(
                            dst, new_root / "hook_trust.json", new_root, legacy_root, new_root
                        )
                        warnings.extend(w)

                    if _sha256_file(src) == cur_sha:
                        os.remove(_fs_path(src))
                        cleaned.append(rel)
                        _track_dir(rel)
                except OSError:
                    still_in_use.append(rel)

        # 2. 清理经 SHA-256 验证与新目录完全一致的旧文件
        if clean_identical:
            for item in plan.get("identical_files") or []:
                rel = str(item.get("rel") or "")
                exp_sha = str(item.get("sha256") or "")
                src = _safe_child_path(legacy_root, rel)
                dst = _safe_child_path(new_root, rel)
                if src is None or dst is None or not os.path.isfile(_fs_path(src)) or not os.path.isfile(_fs_path(dst)):
                    continue
                if _is_reparse_or_link(src) or _has_suspicious_hardlink(src) or _is_file_open_elsewhere(src):
                    still_in_use.append(rel)
                    continue
                try:
                    if _sha256_file(src) == exp_sha and _sha256_file(dst) == exp_sha:
                        _remove_file_clear_readonly(_fs_path(src))
                        cleaned.append(rel)
                        _track_dir(rel)
                except OSError:
                    still_in_use.append(rel)

        # 3. 清理整体缓存组（绝不混拼不同版本缓存/浏览器目录）
        if clean_caches:
            for grp in plan.get("cache_groups") or []:
                rel = str(grp.get("rel") or "")
                src = _safe_child_path(legacy_root, rel)
                if src is None or not os.path.lexists(_fs_path(src)) or _is_reparse_or_link(src):
                    continue
                src_fs = _fs_path(src)
                if os.path.isfile(src_fs):
                    if _is_file_open_elsewhere(src):
                        still_in_use.append(rel)
                        continue
                    try:
                        _remove_file_clear_readonly(src_fs)
                        cleaned.append(rel)
                    except OSError:
                        still_in_use.append(rel)
                elif os.path.isdir(src_fs):
                    legacy_clean = _strip_fs_prefix(legacy_root)
                    for root_p, dirnames, filenames in _safe_walk_bottom_up(src):
                        for fname in filenames:
                            fp = root_p / fname
                            fp_fs = _fs_path(fp)
                            if _is_reparse_or_link(fp_fs) or _has_suspicious_hardlink(fp_fs) or _is_file_open_elsewhere(fp_fs):
                                still_in_use.append(_normalize_rel(os.path.relpath(fp, legacy_clean)))
                                continue
                            try:
                                _remove_file_clear_readonly(fp_fs)
                                cleaned.append(_normalize_rel(os.path.relpath(fp, legacy_clean)))
                            except OSError:
                                still_in_use.append(_normalize_rel(os.path.relpath(fp, legacy_clean)))
                        for dname in dirnames:
                            dp = root_p / dname
                            if not _is_reparse_or_link(dp):
                                try:
                                    os.rmdir(_fs_path(dp))
                                except OSError:
                                    pass
                    try:
                        os.rmdir(src_fs)
                    except OSError:
                        pass

        # 4. 可选：将未知用户文件迁入新目录独立保留区 legacy_preserved/
        if preserve_unknown:
            preserve_root = new_root / "legacy_preserved"
            legacy_clean = _strip_fs_prefix(legacy_root)
            for item in plan.get("unknown_items") or []:
                rel = str(item.get("rel") or "")
                src = _safe_child_path(legacy_root, rel)
                if src is None or not os.path.lexists(_fs_path(src)) or _is_reparse_or_link(src):
                    continue
                src_fs = _fs_path(src)
                if os.path.isfile(src_fs):
                    dst = _safe_child_path(preserve_root, rel)
                    if dst is None or os.path.lexists(_fs_path(dst)) or _has_suspicious_hardlink(src_fs):
                        continue
                    try:
                        cur_sha = _sha256_file(src_fs)
                        _copy_file_preserving(src, dst)
                        if _sha256_file(dst) == cur_sha:
                            preserved.append(rel)
                            if _sha256_file(src_fs) == cur_sha:
                                _remove_file_clear_readonly(src_fs)
                                cleaned.append(rel)
                    except OSError:
                        still_in_use.append(rel)
                elif os.path.isdir(src_fs):
                    for root_p, dirnames, filenames in _safe_walk_bottom_up(src):
                        for fname in filenames:
                            fp = root_p / fname
                            fp_fs = _fs_path(fp)
                            if _is_reparse_or_link(fp_fs) or _has_suspicious_hardlink(fp_fs):
                                continue
                            sub_rel = _normalize_rel(os.path.relpath(fp, legacy_clean))
                            dst = _safe_child_path(preserve_root, sub_rel)
                            if dst is None or os.path.lexists(_fs_path(dst)):
                                continue
                            try:
                                cur_sha = _sha256_file(fp_fs)
                                _copy_file_preserving(fp, dst)
                                if _sha256_file(dst) == cur_sha:
                                    preserved.append(sub_rel)
                                    if _sha256_file(fp_fs) == cur_sha:
                                        _remove_file_clear_readonly(fp_fs)
                                        cleaned.append(sub_rel)
                            except OSError:
                                still_in_use.append(sub_rel)
                        for dname in dirnames:
                            dp = root_p / dname
                            if not _is_reparse_or_link(dp):
                                try:
                                    os.rmdir(_fs_path(dp))
                                except OSError:
                                    pass
                    try:
                        os.rmdir(src_fs)
                    except OSError:
                        pass

        _remove_empty_dirs_bottom_up(legacy_root, touched_dirs)
        rem_exists = legacy_root.exists() and _dir_has_any_entry(legacy_root)
        if not rem_exists and legacy_root.exists():
            try:
                os.rmdir(legacy_root)
            except OSError:
                pass
            rem_exists = legacy_root.exists()

        return {
            "ok": True,
            "copied_count": len(copied),
            "cleaned_count": len(cleaned),
            "preserved_count": len(preserved),
            "still_in_use_count": len(still_in_use),
            "still_in_use": still_in_use[:30],
            "warnings": warnings[:20],
            "remaining_legacy_exists": rem_exists,
            "status_label": "尚有旧文件待核对" if rem_exists else "清理完成",
        }


def bootstrap_user_data_dir(*, force: bool = False) -> MigrationOutcome:
    """进程启动期幂等轻量引导入口：仅绑定选定根目录到 core.data_paths，绝不自动搬迁或建空目录。"""
    global _LAST_OUTCOME, _BOOTSTRAP_DONE
    with _BOOTSTRAP_LOCK:
        if _BOOTSTRAP_DONE and not force and _LAST_OUTCOME is not None:
            explicit = get_explicit_data_dir()
            if explicit is None:
                return _LAST_OUTCOME
        outcome = select_startup_data_dir()
        set_active_data_dir(None if outcome.is_custom else outcome.active_dir)
        _LAST_OUTCOME = outcome
        _BOOTSTRAP_DONE = True
        if outcome.notice:
            logger.warning("用户数据目录状态提示: %s", outcome.notice)
        return outcome


def get_last_migration_outcome() -> Optional[MigrationOutcome]:
    with _BOOTSTRAP_LOCK:
        return _LAST_OUTCOME


def _reset_bootstrap_for_tests() -> None:
    global _LAST_OUTCOME, _BOOTSTRAP_DONE
    with _BOOTSTRAP_LOCK:
        _LAST_OUTCOME = None
        _BOOTSTRAP_DONE = False
        set_active_data_dir(None)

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
import shutil
import sqlite3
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
STAGE_PREPARED = "PREPARED"
STAGE_STAGED = "STAGED"
STAGE_VALIDATED = "VALIDATED"
STAGE_SWITCHING = "SWITCHING"
STAGE_COMMITTED = "COMMITTED"
STAGE_CLEANUP_PENDING = "CLEANUP_PENDING"
STAGE_DONE = "DONE"

_STATE_VERSION = 1
_STATE_FILENAME = "migration_state.json"
_LOCK_FILENAME = "migration.lock"
_CANDIDATE_MARKER_FILENAME = ".migration_candidate.json"
_STAGING_NAME_RE = re.compile(r"^\.xingyaocode\.migrating-[0-9a-f]{8,32}-[0-9a-f]{6,16}$")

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
    "persona_settings.json",
    "ui_layout.json",
    "lan_peers.json",
    "imom_projects.json",
    "tokenrhythm_auth.json",
    "cloud_relay_status.json",
    "history",
    ".history",
    "runtime_warnings.log",
})

_KNOWN_TOP_FILE_PREFIXES: tuple[str, ...] = (
    "config.json.bak",
    "config.json.corrupt-",
    "mcp.json.bak",
    "active_skills.json.bak",
    "builtin_skills_released.json.bak",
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
    "decision_audit",
    "browser-profiles",
    "webview",
    "pets",
    "pet-runtime",
    "xingyao-pet-data",
    "traces",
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


# ---------------------------------------------------------------------------
# 基础路径、安全与文件工具
# ---------------------------------------------------------------------------

def _is_reparse_or_link(path: Path) -> bool:
    try:
        if os.path.islink(path):
            return True
        isjunction = getattr(os.path, "isjunction", None)
        if callable(isjunction) and isjunction(path):
            return True
        if sys.platform == "win32":
            st = os.lstat(path)
            attrs = getattr(st, "st_file_attributes", 0)
            if attrs & 0x0400:  # FILE_ATTRIBUTE_REPARSE_POINT
                return True
    except OSError:
        return False
    return False


def _has_suspicious_hardlink(path: Path) -> bool:
    try:
        st = os.lstat(path)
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
            if os.path.lexists(cur) and _is_reparse_or_link(cur):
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


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(256 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _stat_identity(path: Path) -> dict[str, Any]:
    st = os.lstat(path)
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
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    if os.name == "posix":
        try:
            mode = os.lstat(src).st_mode & 0o777
            os.chmod(dst, mode)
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


def _is_file_open_elsewhere(path: Path) -> bool:
    """Windows 下零修改探测文件是否正被其他进程以共享冲突模式打开。"""
    if sys.platform != "win32" or not path.is_file() or _is_reparse_or_link(path):
        return False
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        GENERIC_READ = 0x80000000
        OPEN_EXISTING = 3
        FILE_ATTRIBUTE_NORMAL = 0x80
        INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
        kernel32.CreateFileW.restype = ctypes.c_void_p
        handle = kernel32.CreateFileW(
            str(path),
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
    if not os.path.lexists(path):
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
        if src is None or not os.path.lexists(src) or _is_reparse_or_link(src):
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


def _detect_active_legacy_writer(
    legacy_root: Path,
    *,
    check_host_processes: Optional[bool] = None,
) -> str:
    """若发现旧版星瑶仍在运行或关键文件被占用，返回占用原因；否则返回空串。"""
    self_pids = {os.getpid()}
    try:
        ppid = os.getppid()
        if ppid:
            self_pids.add(ppid)
    except Exception:
        pass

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

    pet_pid_file = legacy_root / "pet.pid"
    if pet_pid_file.is_file():
        try:
            pid = int(pet_pid_file.read_text(encoding="utf-8").strip())
            if pid not in self_pids and _pid_alive(pid):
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

            for proc in psutil.process_iter(["pid", "name"]):
                pid = proc.info.get("pid")
                name = str(proc.info.get("name") or "").lower()
                if pid in self_pids:
                    continue
                if name in ("y-code.exe", "ycode.exe"):
                    return f"检测到旧版进程仍在运行 ({name}, pid={pid})"
        except Exception:
            pass

    # 若在 Windows 上以无共享冲突探测或只读打开关键文件（含 SQLite 组及 sidecar）失败，视为仍在写入
    probe_rels: list[str] = ["config.json"]
    for db_rel in _KNOWN_SQLITE_DBS:
        probe_rels.append(db_rel)
        for suf in _SQLITE_SIDECAR_SUFFIXES:
            probe_rels.append(db_rel + suf)

    for rel in probe_rels:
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
        entries = sorted(os.scandir(legacy_root), key=lambda e: e.name)
    except OSError as exc:
        raise RuntimeError(f"无法读取旧数据目录: {exc}") from exc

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
            for root_str, dirnames, filenames in os.walk(child, followlinks=False):
                root_path = Path(root_str)
                kept_dirs: list[str] = []
                for dname in sorted(dirnames):
                    dpath = root_path / dname
                    rel_d = _normalize_rel(os.path.relpath(dpath, legacy_root))
                    if _is_reparse_or_link(dpath):
                        skipped.append(rel_d)
                    else:
                        kept_dirs.append(dname)
                dirnames[:] = kept_dirs

                for fname in sorted(filenames):
                    fpath = root_path / fname
                    rel_f = _normalize_rel(os.path.relpath(fpath, legacy_root))
                    if _is_reparse_or_link(fpath) or _has_suspicious_hardlink(fpath):
                        skipped.append(rel_f)
                        continue
                    if rel_f in _KNOWN_SQLITE_DBS:
                        db_rels.append(rel_f)
                        try:
                            total_bytes += os.lstat(fpath).st_size
                        except OSError:
                            pass
                        for suf in _SQLITE_SIDECAR_SUFFIXES:
                            sc = Path(str(fpath) + suf)
                            if sc.exists():
                                try:
                                    total_bytes += os.lstat(sc).st_size
                                except OSError:
                                    pass
                        continue
                    if _is_db_sidecar_rel(rel_f):
                        continue
                    file_rels.append(rel_f)
                    try:
                        total_bytes += os.lstat(fpath).st_size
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
                    env_map = sdata.get("env")
                    if isinstance(env_map, dict):
                        for ek, ev in env_map.items():
                            if isinstance(ev, str) and ev.startswith(("dpapi:", "keyring:", "local:")):
                                found.append((f"mcp.{sname}.env.{ek}", ev))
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
    }
    for rel in manifest_files:
        if _safe_child_path(legacy_root, rel) is None:
            continue
        dst = _safe_child_path(new_root, rel)
        if dst is None or _is_reparse_or_link(dst) or not dst.is_file():
            return False, f"目标文件缺失: {rel}"
        try:
            if rel in _json_verify_names:
                json.loads(dst.read_text(encoding="utf-8"))
            else:
                with open(dst, "rb") as f:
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
        if d is None or not d.is_dir() or _is_reparse_or_link(d):
            continue
        try:
            os.rmdir(d)
        except OSError:
            pass
    try:
        if root.is_dir() and not _is_reparse_or_link(root):
            os.rmdir(root)
    except OSError:
        pass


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
        if not os.path.lexists(src):
            continue
        if _is_reparse_or_link(src) or _has_suspicious_hardlink(src):
            continue
        try:
            cur_stat = _stat_identity(src)
            exp_stat = meta.get("stat") or {}
            if cur_stat.get("size") != exp_stat.get("size") or _sha256_file(src) != meta.get("sha256"):
                # 文件内容已被用户/外部进程改写：保留，不误删
                modified_items.append(rel)
                continue
            os.remove(src)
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
    if staging_dir is None or not staging_dir.exists() or _is_reparse_or_link(staging_dir):
        return
    shutil.rmtree(staging_dir, ignore_errors=True)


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
) -> MigrationOutcome:
    """执行一次用户数据目录检查、事务恢复或自动迁移。"""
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
            state_path=state_path,
            disk_usage_fn=disk_usage_fn or shutil.disk_usage,
            post_switch_check=post_switch_check,
            stage_hook=stage_hook,
        )


def _run_migration_locked(
    *,
    base_home: Path,
    legacy_root: Path,
    new_root: Path,
    state_path: Path,
    disk_usage_fn: Callable[[Path], Any],
    post_switch_check: Optional[Callable[[Path], None]],
    stage_hook: Optional[Callable[[str, dict[str, Any]], None]],
) -> MigrationOutcome:
    def _save_state(payload: dict[str, Any]) -> None:
        _atomic_write_json(state_path, payload)

    def _clear_state() -> None:
        try:
            state_path.unlink(missing_ok=True)
        except OSError:
            pass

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
                        state["stage"] = STAGE_DONE
                        state["manifest"] = {"files": {}, "dbs": {}, "skipped": manifest.get("skipped") or []}
                        state["updated_at"] = time.time()
                        _save_state(state)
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
                return MigrationOutcome(
                    status="migrated",
                    active_dir=new_root,
                    source="migrated",
                    skipped_items=list(manifest.get("skipped") or []),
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
                if new_root.exists():
                    if not legacy_root.exists():
                        return MigrationOutcome(status="already_new", active_dir=new_root, source="default")
                    # 旧目录仍存在：只有当其中仅剩先前记录的未知项/链接时才继续使用新目录
                    rem_dbs, rem_files, _rem_skipped, _ = _inventory_legacy_dir(legacy_root)
                    if not rem_dbs and not rem_files:
                        return MigrationOutcome(status="already_new", active_dir=new_root, source="default")
                    return MigrationOutcome(
                        status="dual_dir_conflict",
                        active_dir=new_root,
                        source="conflict",
                        notice=NOTICE_DUAL_DIR_CONFLICT,
                        block_writes=True,
                        detail="迁移已完成但旧目录又出现了有效业务数据，已保留双方并停止自动覆盖",
                    )
                _clear_state()

    # 2. 常规目录状态判断
    has_legacy = os.path.lexists(legacy_root)
    has_new = os.path.lexists(new_root)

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
    if has_legacy and has_new:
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
        return MigrationOutcome(
            status="blocked",
            active_dir=legacy_root,
            source="legacy_blocked",
            block_writes=True,
            detail="旧数据目录为符号链接/重解析点或非目录，拒绝自动迁移",
        )

    busy_reason = _detect_active_legacy_writer(legacy_root)
    if busy_reason:
        return MigrationOutcome(
            status="legacy_in_use",
            active_dir=legacy_root,
            source="legacy_in_use",
            notice=NOTICE_LEGACY_IN_USE,
            block_writes=True,
            detail=busy_reason,
        )

    # 3.1 PREPARED
    db_rels, file_rels, skipped_items, total_bytes = _inventory_legacy_dir(legacy_root)
    required_bytes = int(total_bytes * 1.2) + _MIN_SPACE_MARGIN_BYTES
    try:
        usage = disk_usage_fn(base_home)
        free_bytes = int(getattr(usage, "free", usage[2]))
    except Exception:
        free_bytes = required_bytes
    if free_bytes < required_bytes:
        return MigrationOutcome(
            status="blocked",
            active_dir=legacy_root,
            source="insufficient_space",
            block_writes=True,
            detail=f"磁盘可用空间不足（需要约 {required_bytes} 字节，可用 {free_bytes} 字节）",
        )

    tx_id = uuid.uuid4().hex
    staging_marker = uuid.uuid4().hex
    staging_name = f".xingyaocode.migrating-{tx_id[:16]}-{uuid.uuid4().hex[:8]}"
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
        staging_dir.mkdir(parents=False, exist_ok=False)
        _atomic_write_json(
            staging_dir / _CANDIDATE_MARKER_FILENAME,
            {"tx_id": tx_id, "marker": staging_marker},
        )
        _save_state(state_payload)
        if stage_hook:
            stage_hook(STAGE_PREPARED, dict(state_payload))
    except Exception as exc:
        _remove_staging_dir(staging_dir)
        _clear_state()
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
    config_rewritten = False

    try:
        for rel in file_rels:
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

        if "config.json" in files_manifest:
            staged_cfg = staging_dir / "config.json"
            config_rewritten, external_warnings = _rewrite_config_paths(
                staged_cfg, legacy_root, new_root
            )
            if config_rewritten:
                files_manifest["config.json"]["rewritten"] = True
                files_manifest["config.json"]["staged_sha256"] = _sha256_file(staged_cfg)

        for db_rel in db_rels:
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
    except Exception as exc:
        _remove_staging_dir(staging_dir)
        _clear_state()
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
    try:
        for rel, meta in files_manifest.items():
            dst = _safe_child_path(staging_dir, rel)
            if dst is None or not dst.is_file():
                raise RuntimeError(f"暂存文件缺失: {rel}")
            expected_hash = meta.get("staged_sha256") if meta.get("rewritten") else meta.get("sha256")
            if _sha256_file(dst) != expected_hash:
                raise RuntimeError(f"暂存文件校验和不一致: {rel}")
            if rel == "config.json":
                json.loads(dst.read_text(encoding="utf-8"))

        for db_rel, meta in dbs_manifest.items():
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

        state_payload["stage"] = STAGE_VALIDATED
        state_payload["updated_at"] = time.time()
        _save_state(state_payload)
        if stage_hook:
            stage_hook(STAGE_VALIDATED, dict(state_payload))
    except Exception as exc:
        _remove_staging_dir(staging_dir)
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
            detail=f"VALIDATED 阶段失败: {exc}",
        )

    # 3.4 SWITCHING -> 持久化 COMMITTED（先落盘提交状态，再清除候选标记）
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
        state_payload["stage"] = STAGE_DONE
        state_payload["manifest"] = {"files": {}, "dbs": {}, "skipped": skipped_items}
        state_payload["updated_at"] = time.time()
        _save_state(state_payload)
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
    return MigrationOutcome(
        status="migrated",
        active_dir=new_root,
        source="migrated",
        external_path_warnings=external_warnings,
        skipped_items=skipped_items,
    )


def bootstrap_user_data_dir(*, force: bool = False) -> MigrationOutcome:
    """进程启动期幂等引导入口：执行迁移/恢复并将选定目录写入 core.data_paths。"""
    global _LAST_OUTCOME, _BOOTSTRAP_DONE
    with _BOOTSTRAP_LOCK:
        if _BOOTSTRAP_DONE and not force and _LAST_OUTCOME is not None:
            explicit = get_explicit_data_dir()
            if explicit is None:
                return _LAST_OUTCOME
        outcome = run_user_data_migration()
        set_active_data_dir(None if outcome.is_custom else outcome.active_dir)
        _LAST_OUTCOME = outcome
        _BOOTSTRAP_DONE = True
        if outcome.notice:
            logger.warning("用户数据迁移提示: %s", outcome.notice)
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

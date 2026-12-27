# -*- coding: utf-8 -*-
"""AI 年度报告多 Agent 采集公共数据结构与工具函数（纯 Python 标准库）。"""

from __future__ import annotations

import contextlib
import datetime
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator

# 仅做文本估算时使用的正则：CJK 按约 1.5 字/token，ASCII/代码按约 4 字符/token
_CJK_RE = re.compile(r"[\u3400-\u9fff\uf900-\ufaff\u3040-\u30ff\uac00-\ud7af]")

# 绝不读取的凭据/密钥文件名（防御性黑名单）
_FORBIDDEN_FILENAMES = frozenset({
    ".env",
    "auth.json",
    "credentials.json",
    "mcp.json",
    "config.json",
    "secrets.json",
})


def is_forbidden_file(path: Path) -> bool:
    name = path.name.lower()
    return name in _FORBIDDEN_FILENAMES or name.endswith(".key") or name.endswith(".pem")


def estimate_tokens_from_text(text: str | None) -> int:
    """按中英混合规则估算文本 Token 数（非精确值，调用方需标记 is_estimated=True）。"""
    if not text:
        return 0
    s = str(text)
    if not s:
        return 0
    cjk_count = len(_CJK_RE.findall(s))
    other_count = max(0, len(s) - cjk_count)
    est = int(round(cjk_count / 1.5 + other_count / 4.0))
    return max(1, est) if s.strip() else 0


def parse_timestamp_to_local_dt(value: Any) -> datetime.datetime | None:
    """将 ISO8601 字符串或 Unix 时间戳（秒/毫秒）归一化为本地 naive datetime。"""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        ts = float(value)
        if ts <= 0:
            return None
        # 毫秒时间戳归一到秒
        if ts > 1e11:
            ts /= 1000.0
        try:
            return datetime.datetime.fromtimestamp(ts)
        except (OSError, OverflowError, ValueError):
            return None
    text = str(value).strip()
    if not text:
        return None
    if text.isdigit():
        return parse_timestamp_to_local_dt(int(text))
    # 兼容 2026-08-09T12:34:56.789Z / +08:00 / 2026-08-09 12:34:56 / 2026-08-09
    try:
        iso = text.replace("Z", "+00:00")
        if len(iso) == 10 and iso[4] == "-" and iso[7] == "-":
            return datetime.datetime.fromisoformat(iso + "T12:00:00")
        dt = datetime.datetime.fromisoformat(iso)
        if dt.tzinfo is not None:
            dt = dt.astimezone().replace(tzinfo=None)
        return dt
    except ValueError:
        pass
    m = re.match(r"^(\d{4}-\d{2}-\d{2})(?:[T\s](\d{2}:\d{2}(?::\d{2})?))?", text)
    if m:
        date_part = m.group(1)
        time_part = m.group(2) or "12:00:00"
        if len(time_part) == 5:
            time_part += ":00"
        try:
            return datetime.datetime.fromisoformat(f"{date_part}T{time_part}")
        except ValueError:
            return None
    return None


def date_in_year(dt: datetime.datetime | None, year: int) -> bool:
    return dt is not None and dt.year == year


def normalize_project_path(raw: str | None) -> tuple[str, str]:
    """返回 (normalized_path, display_project_name)；无效/全局返回 ('', '')。"""
    s = str(raw or "").strip().strip("\"'")
    if not s or s.upper() == "GLOBAL":
        return "", ""
    # 兼容 file:///E:/foo/bar 或 URL 编码路径
    if s.lower().startswith("file://"):
        from urllib.parse import unquote, urlparse

        parsed = urlparse(s)
        p = unquote(parsed.path or "")
        if len(p) >= 3 and p[0] == "/" and p[2] == ":":
            p = p[1:]
        s = p
    # 剥离 Windows 扩展长度路径前缀 \\?\ 与 \\?\UNC\（避免同目录被拆成两条项目）
    if s.startswith("\\\\?\\UNC\\") or s.startswith("//?/UNC/"):
        s = "\\\\" + s[8:]
    elif s.startswith("\\\\?\\") or s.startswith("//?/"):
        s = s[4:]
    s = os.path.normpath(s)
    if s in (".", "..", "/", "\\"):
        return "", ""
    base = os.path.basename(s.rstrip("\\/"))
    if not base:
        base = s
    return s, base


def classify_tool_bucket(tool_name: str | None) -> str:
    """将不同 Agent 的工具名统一归类为 4 大执行桶。"""
    name = str(tool_name or "").strip().lower()
    if not name:
        return "other"
    if any(
        k in name
        for k in (
            "read", "search", "grep", "glob", "list", "find", "outline",
            "definition", "reference", "view", "fetch", "web", "ls", "inspect",
        )
    ):
        return "read_search"
    if any(
        k in name
        for k in (
            "write", "edit", "patch", "replace", "create", "delete", "remove",
            "apply_diff", "multiedit", "notebook", "office_write", "save",
        )
    ):
        return "write_edit"
    if any(
        k in name
        for k in (
            "command", "bash", "shell", "exec", "terminal", "run_", "pty",
            "pytest", "npm", "cargo", "git",
        )
    ) and "subagent" not in name:
        return "command_test"
    if any(
        k in name
        for k in ("subagent", "agent", "task", "browser", "computer", "automation", "dispatch", "plan")
    ):
        return "agent_auto"
    return "other"


@contextlib.contextmanager
def open_sqlite_readonly(db_path: Path) -> Iterator[sqlite3.Connection | None]:
    """以只读模式安全打开 SQLite；若文件被运行中的 IDE/应用锁住，拷贝临时快照读取后即删。"""
    if not db_path.is_file():
        yield None
        return

    conn: sqlite3.Connection | None = None
    tmp_dir: Path | None = None
    try:
        uri = f"file:{db_path.as_posix()}?mode=ro"
        try:
            conn = sqlite3.connect(uri, uri=True, timeout=1.5)
            conn.execute("SELECT 1").fetchone()
            yield conn
            return
        except sqlite3.Error:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
                conn = None

        # 回落：拷贝主库与可能存在的 wal/shm 到临时目录（绝不修改原文件）
        tmp_dir = Path(tempfile.mkdtemp(prefix="xy-annual-ro-"))
        dst = tmp_dir / db_path.name
        shutil.copy2(db_path, dst)
        for suf in ("-wal", "-shm"):
            sidecar = Path(str(db_path) + suf)
            if sidecar.is_file():
                try:
                    shutil.copy2(sidecar, Path(str(dst) + suf))
                except OSError:
                    pass
        conn = sqlite3.connect(f"file:{dst.as_posix()}?mode=ro", uri=True, timeout=2.0)
        yield conn
    except Exception:
        yield None
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        if tmp_dir is not None:
            shutil.rmtree(tmp_dir, ignore_errors=True)


def appdata_dir(home: Path) -> Path:
    """获取当前系统的漫游配置目录（Windows %APPDATA%、macOS Application Support、Linux .config）。"""
    if sys.platform == "win32":
        raw = os.environ.get("APPDATA", "").strip()
        if raw:
            return Path(raw)
        return home / "AppData" / "Roaming"
    if sys.platform == "darwin":
        return home / "Library" / "Application Support"
    raw = os.environ.get("XDG_CONFIG_HOME", "").strip()
    return Path(raw) if raw else (home / ".config")


def local_appdata_dir(home: Path) -> Path:
    if sys.platform == "win32":
        raw = os.environ.get("LOCALAPPDATA", "").strip()
        if raw:
            return Path(raw)
        return home / "AppData" / "Local"
    if sys.platform == "darwin":
        return home / "Library" / "Application Support"
    raw = os.environ.get("XDG_DATA_HOME", "").strip()
    return Path(raw) if raw else (home / ".local" / "share")


def safe_read_json(path: Path, *, max_bytes: int = 25 * 1024 * 1024) -> Any:
    try:
        if not path.is_file() or is_forbidden_file(path):
            return None
        if path.stat().st_size > max_bytes:
            return None
        return json.loads(path.read_text(encoding="utf-8", errors="ignore"))
    except Exception:
        return None


def iter_jsonl(path: Path, *, max_bytes: int = 80 * 1024 * 1024) -> Iterator[dict[str, Any]]:
    try:
        if not path.is_file() or is_forbidden_file(path):
            return
        if path.stat().st_size > max_bytes:
            return
        with open(path, "r", encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                line = line.strip()
                if not line or line[0] != "{":
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                if isinstance(obj, dict):
                    yield obj
    except OSError:
        return


@dataclass
class AgentStats:
    """单个 Agent 在指定年份内的统一聚合对象。"""

    agent_id: str
    display_name: str
    role: str
    color: str
    abbr: str
    is_home_base: bool = False
    detected: bool = False

    # 精确 Token 与估算 Token 严格分桶
    exact_input_tokens: int = 0
    exact_output_tokens: int = 0
    exact_cached_tokens: int = 0
    exact_cache_prompt_tokens: int = 0
    exact_total_tokens: int = 0
    estimated_tokens: int = 0

    requests: int = 0
    user_messages: int = 0
    sessions: int = 0
    tool_calls: int = 0
    tool_success: int = 0
    subagent_runs: int = 0
    automation_runs: int = 0

    # 细粒度维度（由主汇总器合并）
    daily: dict[str, dict[str, Any]] = field(default_factory=dict)
    hourly: list[int] = field(default_factory=lambda: [0] * 24)
    models: dict[str, dict[str, int]] = field(default_factory=dict)
    projects: dict[str, dict[str, Any]] = field(default_factory=dict)
    tool_buckets: dict[str, int] = field(
        default_factory=lambda: {
            "read_search": 0,
            "write_edit": 0,
            "command_test": 0,
            "agent_auto": 0,
            "other": 0,
        }
    )
    active_dates: set[str] = field(default_factory=set)
    first_dt: datetime.datetime | None = None
    last_dt: datetime.datetime | None = None
    late_night_candidate: tuple[int, str, str] | None = None  # (minutes_after_midnight, date_str, label)
    notes: list[str] = field(default_factory=list)

    @property
    def total_tokens(self) -> int:
        return self.exact_total_tokens + self.estimated_tokens

    @property
    def accuracy(self) -> str:
        if self.exact_total_tokens > 0 and self.estimated_tokens > 0:
            return "hybrid"
        if self.exact_total_tokens > 0:
            return "exact"
        if self.estimated_tokens > 0:
            return "estimated"
        return "metadata_only"

    def touch_dt(self, dt: datetime.datetime | None, *, context_label: str = "") -> None:
        if dt is None:
            return
        ds = dt.strftime("%Y-%m-%d")
        self.active_dates.add(ds)
        if self.first_dt is None or dt < self.first_dt:
            self.first_dt = dt
        if self.last_dt is None or dt > self.last_dt:
            self.last_dt = dt
        # 深夜时段（00:00 - 05:30）记录最晚熄灯候选
        if 0 <= dt.hour <= 5 and not (dt.hour == 5 and dt.minute > 30):
            mins = dt.hour * 60 + dt.minute
            if self.late_night_candidate is None or mins > self.late_night_candidate[0]:
                self.late_night_candidate = (
                    mins,
                    ds,
                    context_label or f"在 {self.display_name} 深夜编码",
                )

    def add_daily(
        self,
        dt: datetime.datetime | None,
        *,
        exact_tokens: int = 0,
        est_tokens: int = 0,
        messages: int = 0,
        requests: int = 0,
        tools: int = 0,
        context_label: str = "",
    ) -> None:
        if dt is None:
            return
        self.touch_dt(dt, context_label=context_label)
        ds = dt.strftime("%Y-%m-%d")
        bucket = self.daily.setdefault(
            ds,
            {
                "exact_tokens": 0,
                "est_tokens": 0,
                "messages": 0,
                "requests": 0,
                "tools": 0,
            },
        )
        bucket["exact_tokens"] += max(0, int(exact_tokens))
        bucket["est_tokens"] += max(0, int(est_tokens))
        bucket["messages"] += max(0, int(messages))
        bucket["requests"] += max(0, int(requests))
        bucket["tools"] += max(0, int(tools))
        if messages > 0 or requests > 0 or tools > 0:
            self.hourly[dt.hour] += max(1, int(messages or requests or 1))

    def add_model(
        self,
        model_name: str | None,
        *,
        total: int = 0,
        prompt: int = 0,
        completion: int = 0,
        cached: int = 0,
        cache_prompt: int = 0,
        requests: int = 0,
    ) -> None:
        m = str(model_name or "").strip()
        if not m:
            return
        rec = self.models.setdefault(
            m,
            {
                "total": 0,
                "prompt": 0,
                "completion": 0,
                "cached": 0,
                "cache_prompt": 0,
                "requests": 0,
            },
        )
        rec["total"] += max(0, int(total))
        rec["prompt"] += max(0, int(prompt))
        rec["completion"] += max(0, int(completion))
        rec["cached"] += max(0, int(cached))
        rec["cache_prompt"] += max(0, int(cache_prompt))
        rec["requests"] += max(0, int(requests))

    def add_project(
        self,
        raw_path: str | None,
        *,
        tokens: int = 0,
        messages: int = 0,
        sessions: int = 0,
        dt: datetime.datetime | None = None,
        sample_title: str = "",
    ) -> None:
        norm_path, name = normalize_project_path(raw_path)
        if not norm_path:
            return
        key = os.path.normcase(norm_path)
        rec = self.projects.setdefault(
            key,
            {
                "name": name,
                "path": norm_path,
                "tokens": 0,
                "messages": 0,
                "sessions": 0,
                "active_dates": set(),
                "sample_titles": [],
            },
        )
        rec["tokens"] += max(0, int(tokens))
        rec["messages"] += max(0, int(messages))
        rec["sessions"] += max(0, int(sessions))
        if dt is not None:
            rec["active_dates"].add(dt.strftime("%Y-%m-%d"))
        title = str(sample_title or "").strip()
        if (
            title
            and not re.match(r"^session_[a-f0-9]{6,}$", title, re.IGNORECASE)
            and title not in rec["sample_titles"]
            and len(rec["sample_titles"]) < 8
        ):
            rec["sample_titles"].append(title[:80])

    def add_tool(self, tool_name: str | None, *, ok: bool = True, count: int = 1) -> None:
        n = max(1, int(count))
        self.tool_calls += n
        if ok:
            self.tool_success += n
        bucket = classify_tool_bucket(tool_name)
        self.tool_buckets[bucket] = self.tool_buckets.get(bucket, 0) + n

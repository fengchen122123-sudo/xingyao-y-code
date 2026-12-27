# -*- coding: utf-8 -*-
"""本机 AI Agent 磁盘只读侦察器（供 AI 实地调查使用，纯 Python 标准库）。

职责边界：
- 仅做文件系统元数据侦察（目录存在性、大小、文件数、数据扩展名、当年活跃文件样例），
  绝不读取文件内容，绝不触碰 .env / auth.json / credentials / 密钥 / Cookie 文件；
- 同时执行两层发现：
  1. 已知主流 AI Agent / IDE / CLI / 插件的常见落盘位置探针（含国内外 35+ 工具）；
  2. 开放式目录扫描（~ 下的隐藏目录、%APPDATA%、%LOCALAPPDATA%、IDE globalStorage 等），
     把本机真实存在的其他疑似 AI 目录与全部 ~ 点目录一并汇报给 AI，彻底避免写死名单漏检。
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import sys
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from adapters.common import appdata_dir, is_forbidden_file, local_appdata_dir

# 仅关注可能存放聊天/用量/历史记录的数据文件扩展名
DATA_EXTS = frozenset({
    ".db",
    ".sqlite",
    ".sqlite3",
    ".vscdb",
    ".jsonl",
    ".json",
    ".log",
    ".ndjson",
    ".pb",
    ".ldb",
    ".sst",
    ".md",
    ".txt",
    ".csv",
})

# 明确跳过的缓存/二进制/无意义大目录名（小写）
SKIP_DIR_NAMES = frozenset({
    "cache",
    "code cache",
    "gpucache",
    "dawngraphitecache",
    "dawnwebgpucache",
    "cacheddata",
    "cachedprofilesdata",
    "cachedextensionvsixs",
    "crashpad",
    "blob_storage",
    "service worker",
    "webstorage",
    "indexeddb",
    "node_modules",
    ".git",
    "__pycache__",
    "venv",
    ".venv",
    "bin",
    "lib",
    "models",
    "binaries",
    "installers",
    "updates",
    "temp",
    "tmp",
})

# 开放式扫描关键词（用于从 AppData / LocalAppData / globalStorage 中挑出未登记的 AI 工具）
AI_KEYWORDS = (
    "ai",
    "agent",
    "claude",
    "codex",
    "openai",
    "gemini",
    "antigravity",
    "cursor",
    "windsurf",
    "codeium",
    "trae",
    "qoder",
    "kiro",
    "cline",
    "roo",
    "kilo",
    "copilot",
    "continue",
    "opencode",
    "openclaw",
    "aider",
    "zcode",
    "zed",
    "goose",
    "amp",
    "lingma",
    "tongyi",
    "marscode",
    "codebuddy",
    "comate",
    "augment",
    "cody",
    "sourcegraph",
    "supermaven",
    "tabnine",
    "kimi",
    "qwen",
    "deepseek",
    "minimax",
    "iflow",
    "droid",
    "factory",
    "crush",
    "openhands",
    "warp",
    "amazonq",
    "aws",
    "xingyao",
    "ycode",
    "chat",
    "llm",
    "mcp",
)

# 开放式扫描明确忽略的非对话/更新器/网盘/系统噪点目录名（小写前缀或全名）
IGNORED_SUSPECT_NAMES = frozenset({
    "baiduyunguanjia",
    "baiduyunkernel",
    "baidunetdisk",
    "baidu",
    "rail",
    ".android",
    ".agents",
    "ycode-desktop",
    "xingyaocode",
    "xingyao-showtv-desktop",
})

def _is_noise_suspect_name(name: str) -> bool:
    low = name.lower()
    if low in IGNORED_SUSPECT_NAMES:
        return True
    if low.endswith(("-updater", "_updater", "-compile-cache", "_compile_cache", "-cache")):
        return True
    return False
def _known_agent_probes(home: Path) -> list[dict[str, Any]]:
    app = appdata_dir(home)
    loc = local_appdata_dir(home)
    ide_global_roots = [
        app / "Code" / "User" / "globalStorage",
        app / "Code - Insiders" / "User" / "globalStorage",
        app / "Cursor" / "User" / "globalStorage",
        app / "Windsurf" / "User" / "globalStorage",
        app / "Trae" / "User" / "globalStorage",
        app / "Trae CN" / "User" / "globalStorage",
        app / "Kiro" / "User" / "globalStorage",
        app / "Qoder" / "User" / "globalStorage",
        app / "VSCodium" / "User" / "globalStorage",
    ]

    def ext_paths(*ext_ids: str) -> list[Path]:
        out: list[Path] = []
        for root in ide_global_roots:
            for eid in ext_ids:
                out.append(root / eid)
        return out

    return [
        {
            "agent_id": "xingyao",
            "display_name": "星瑶Code",
            "category": "home_base",
            "paths": [
                home / ".xingyaocode",
                home / ".ycode",
                *(
                    [Path(os.environ["YCODE_DATA_DIR"])]
                    if os.environ.get("YCODE_DATA_DIR")
                    else []
                ),
            ],
        },
        {
            "agent_id": "claude_code",
            "display_name": "Claude Code",
            "category": "cli",
            "paths": [home / ".claude", app / "Claude", loc / "Claude"],
        },
        {
            "agent_id": "codex_cli",
            "display_name": "Codex CLI",
            "category": "cli",
            "paths": [home / ".codex", app / "Codex", loc / "Codex"],
        },
        {
            "agent_id": "antigravity",
            "display_name": "Antigravity",
            "category": "ide",
            "paths": [
                home / ".gemini" / "antigravity",
                home / ".antigravity",
                app / "Antigravity",
                loc / "Antigravity",
            ],
        },
        {
            "agent_id": "gemini_cli",
            "display_name": "Gemini CLI",
            "category": "cli",
            "paths": [home / ".gemini" / "tmp", home / ".gemini" / "history"],
        },
        {
            "agent_id": "cursor",
            "display_name": "Cursor",
            "category": "ide",
            "paths": [
                home / ".cursor",
                app / "Cursor" / "User" / "globalStorage",
                app / "Cursor" / "User" / "workspaceStorage",
                loc / "Cursor",
            ],
        },
        {
            "agent_id": "vscode_copilot",
            "display_name": "VS Code Copilot",
            "category": "ide",
            "paths": [
                app / "Code" / "User" / "workspaceStorage",
                app / "Code" / "User" / "globalStorage" / "github.copilot-chat",
                app / "Code - Insiders" / "User" / "workspaceStorage",
                home / ".copilot",
            ],
        },
        {
            "agent_id": "windsurf",
            "display_name": "Windsurf",
            "category": "ide",
            "paths": [
                home / ".codeium" / "windsurf",
                home / ".windsurf",
                app / "Windsurf" / "User",
            ],
        },
        {
            "agent_id": "trae",
            "display_name": "Trae / Trae CN",
            "category": "ide",
            "paths": [
                home / ".trae",
                home / ".trae-cn",
                app / "Trae" / "User",
                app / "Trae CN" / "User",
                loc / "Trae",
                loc / "Trae CN",
            ],
        },
        {
            "agent_id": "qoder",
            "display_name": "Qoder",
            "category": "ide",
            "paths": [
                home / ".qoder",
                app / "Qoder" / "User",
                app / "com.qoder.app.stable",
                loc / "Qoder",
            ],
        },
        {
            "agent_id": "kiro",
            "display_name": "Kiro",
            "category": "ide",
            "paths": [home / ".kiro", app / "Kiro" / "User", loc / "Kiro"],
        },
        {
            "agent_id": "cline",
            "display_name": "Cline",
            "category": "extension",
            "paths": [home / ".cline", *ext_paths("saoudrizwan.claude-dev")],
        },
        {
            "agent_id": "roo_code",
            "display_name": "Roo Code",
            "category": "extension",
            "paths": [home / ".roo", *ext_paths("rooveterinaryinc.roo-cline")],
        },
        {
            "agent_id": "kilo_code",
            "display_name": "Kilo Code",
            "category": "extension",
            "paths": [home / ".kilocode", *ext_paths("kilocode.kilo-code")],
        },
        {
            "agent_id": "continue_dev",
            "display_name": "Continue",
            "category": "extension",
            "paths": [home / ".continue", *ext_paths("continue.continue")],
        },
        {
            "agent_id": "opencode",
            "display_name": "OpenCode",
            "category": "cli",
            "paths": [
                home / ".opencode",
                home / ".local" / "share" / "opencode",
                loc / "opencode",
                app / "opencode",
            ],
        },
        {
            "agent_id": "openclaw",
            "display_name": "OpenClaw",
            "category": "cli",
            "paths": [home / ".openclaw", app / "openclaw", loc / "openclaw"],
        },
        {
            "agent_id": "aider",
            "display_name": "Aider",
            "category": "cli",
            "paths": [home / ".aider", home / ".aider.chat.history.md"],
        },
        {
            "agent_id": "zcode",
            "display_name": "ZCode",
            "category": "cli",
            "paths": [home / ".zcode", app / "zcode", loc / "zcode"],
        },
        {
            "agent_id": "zed_ai",
            "display_name": "Zed AI",
            "category": "ide",
            "paths": [loc / "Zed", app / "Zed", home / ".local" / "share" / "zed"],
        },
        {
            "agent_id": "goose",
            "display_name": "Goose",
            "category": "cli",
            "paths": [
                home / ".config" / "goose",
                home / ".local" / "share" / "goose",
                app / "Block" / "goose",
                loc / "Block" / "goose",
            ],
        },
        {
            "agent_id": "amp",
            "display_name": "Amp",
            "category": "cli",
            "paths": [
                home / ".amp",
                home / ".local" / "share" / "amp",
                loc / "amp",
                app / "amp",
            ],
        },
        {
            "agent_id": "tongyi_lingma",
            "display_name": "通义灵码 (Lingma)",
            "category": "extension",
            "paths": [
                home / ".lingma",
                *ext_paths("alibaba-cloud.tongyi-lingma"),
            ],
        },
        {
            "agent_id": "codebuddy",
            "display_name": "腾讯 CodeBuddy",
            "category": "ide",
            "paths": [
                home / ".codebuddy",
                app / "CodeBuddy" / "User",
                *ext_paths("tencent-cloud.coding-copilot"),
            ],
        },
        {
            "agent_id": "marscode",
            "display_name": "MarsCode / 豆包编程",
            "category": "extension",
            "paths": [
                home / ".marscode",
                *ext_paths("mars-code.marscode-extension", "bytedance.marscode"),
            ],
        },
        {
            "agent_id": "comate",
            "display_name": "百度文心快码 (Comate)",
            "category": "extension",
            "paths": [home / ".comate", *ext_paths("baiducomate.comate")],
        },
        {
            "agent_id": "kimi_cli",
            "display_name": "Kimi CLI / Kimi Code",
            "category": "cli",
            "paths": [home / ".kimi", app / "kimi", loc / "kimi"],
        },
        {
            "agent_id": "qwen_code",
            "display_name": "Qwen Code",
            "category": "cli",
            "paths": [home / ".qwen", app / "qwen-code"],
        },
        {
            "agent_id": "iflow",
            "display_name": "iFlow CLI",
            "category": "cli",
            "paths": [home / ".iflow"],
        },
        {
            "agent_id": "augment",
            "display_name": "Augment Code",
            "category": "extension",
            "paths": [home / ".augment", *ext_paths("augment.vscode-augment")],
        },
        {
            "agent_id": "droid",
            "display_name": "Factory Droid",
            "category": "cli",
            "paths": [home / ".factory"],
        },
        {
            "agent_id": "crush",
            "display_name": "Crush",
            "category": "cli",
            "paths": [home / ".crush", loc / "crush", app / "crush"],
        },
        {
            "agent_id": "warp",
            "display_name": "Warp",
            "category": "cli",
            "paths": [loc / "warp", app / "warp", home / ".warp"],
        },
        {
            "agent_id": "jetbrains_ai",
            "display_name": "JetBrains AI / Junie",
            "category": "ide",
            "paths": [app / "JetBrains", loc / "JetBrains", home / ".junie"],
        },
        {
            "agent_id": "workbuddy",
            "display_name": "WorkBuddy",
            "category": "ide",
            "paths": [home / ".workbuddy"],
        },
        {
            "agent_id": "grok",
            "display_name": "Grok",
            "category": "cli",
            "paths": [home / ".grok"],
        },
        {
            "agent_id": "stepcode",
            "display_name": "StepCode",
            "category": "cli",
            "paths": [home / ".stepcode"],
        },
        {
            "agent_id": "opensquilla",
            "display_name": "OpenSquilla",
            "category": "cli",
            "paths": [home / ".opensquilla"],
        },
        {
            "agent_id": "bohrium",
            "display_name": "Bohrium",
            "category": "cli",
            "paths": [home / ".bohrium"],
        },
        {
            "agent_id": "qwenworkcn",
            "display_name": "QwenWork CN",
            "category": "ide",
            "paths": [home / ".qwenworkcn", app / "QwenWorkCN"],
        },
        {
            "agent_id": "magpie",
            "display_name": "Magpie",
            "category": "cli",
            "paths": [home / ".config" / "magpie"],
        },
        {
            "agent_id": "antigravity_tools",
            "display_name": "Antigravity Tools",
            "category": "cli",
            "paths": [home / ".antigravity_tools"],
        },
        {
            "agent_id": "quickwork",
            "display_name": "QuickWork",
            "category": "ide",
            "paths": [home / ".quickwork"],
        },
    ]


def _inspect_path_metadata(
    target: Path,
    year: int,
    *,
    max_depth: int = 5,
    max_files: int = 6000,
) -> dict[str, Any]:
    """只读扫描单个文件或目录的元数据（不读内容、不碰凭据文件）。"""
    if target.is_file():
        if is_forbidden_file(target):
            return {"path": str(target), "exists": False}
        try:
            st = target.stat()
        except OSError:
            return {"path": str(target), "exists": False}
        dt = datetime.datetime.fromtimestamp(st.st_mtime)
        in_y = dt.year == year
        return {
            "path": str(target),
            "exists": True,
            "is_file": True,
            "total_bytes": st.st_size,
            "total_mb": round(st.st_size / (1024 * 1024), 2),
            "file_count": 1,
            "year_file_count": 1 if in_y else 0,
            "year_bytes": st.st_size if in_y else 0,
            "year_mb": round(st.st_size / (1024 * 1024), 2) if in_y else 0.0,
            "latest_mtime": dt.strftime("%Y-%m-%d %H:%M"),
            "extensions": {target.suffix.lower() or "(none)": 1},
            "top_data_files": [
                {
                    "rel": target.name,
                    "size_mb": round(st.st_size / (1024 * 1024), 2),
                    "mtime": dt.strftime("%Y-%m-%d"),
                }
            ]
            if in_y
            else [],
            "truncated": False,
        }

    total_bytes = 0
    year_bytes = 0
    file_count = 0
    year_file_count = 0
    latest_ts = 0.0
    ext_counts: dict[str, int] = {}
    interesting_files: list[tuple[int, float, str, int]] = []  # (in_year, size, rel, mtime)
    truncated = False

    base_parts = len(target.parts)
    try:
        for cur_root, dirnames, filenames in os.walk(target):
            cur_p = Path(cur_root)
            depth = len(cur_p.parts) - base_parts
            if depth >= max_depth:
                dirnames[:] = []
            else:
                dirnames[:] = [
                    d
                    for d in dirnames
                    if d.lower() not in SKIP_DIR_NAMES and not d.startswith("__")
                ]

            for fname in filenames:
                file_count += 1
                if file_count > max_files:
                    truncated = True
                    break
                fpath = cur_p / fname
                if is_forbidden_file(fpath):
                    continue
                try:
                    st = fpath.stat()
                except OSError:
                    continue
                sz = st.st_size
                mt = st.st_mtime
                total_bytes += sz
                if mt > latest_ts:
                    latest_ts = mt
                ext = fpath.suffix.lower()
                if ext in DATA_EXTS:
                    ext_counts[ext] = ext_counts.get(ext, 0) + 1
                try:
                    dt = datetime.datetime.fromtimestamp(mt)
                    in_y = dt.year == year
                except (OSError, OverflowError, ValueError):
                    in_y = False
                if in_y:
                    year_file_count += 1
                    year_bytes += sz
                if ext in DATA_EXTS and sz > 0:
                    try:
                        rel = str(fpath.relative_to(target))
                    except ValueError:
                        rel = fname
                    interesting_files.append((1 if in_y else 0, float(sz), rel, int(mt)))
            if truncated:
                break
    except OSError:
        pass

    interesting_files.sort(key=lambda x: (-x[0], -x[1], -x[3]))
    top_files = []
    for in_y, sz, rel, mt in interesting_files[:12]:
        try:
            mds = datetime.datetime.fromtimestamp(mt).strftime("%Y-%m-%d")
        except Exception:
            mds = ""
        top_files.append(
            {
                "rel": rel,
                "size_mb": round(sz / (1024 * 1024), 3),
                "mtime": mds,
                "in_year": bool(in_y),
            }
        )

    latest_str = ""
    if latest_ts > 0:
        try:
            latest_str = datetime.datetime.fromtimestamp(latest_ts).strftime("%Y-%m-%d %H:%M")
        except Exception:
            latest_str = ""

    return {
        "path": str(target),
        "exists": True,
        "is_file": False,
        "total_bytes": total_bytes,
        "total_mb": round(total_bytes / (1024 * 1024), 2),
        "file_count": min(file_count, max_files),
        "year_file_count": year_file_count,
        "year_bytes": year_bytes,
        "year_mb": round(year_bytes / (1024 * 1024), 2),
        "latest_mtime": latest_str,
        "extensions": dict(sorted(ext_counts.items(), key=lambda kv: -kv[1])[:8]),
        "top_data_files": top_files,
        "truncated": truncated,
    }


def _quick_dir_summary(p: Path, year: int) -> dict[str, Any]:
    """轻量检查一级目录，用于开放式扫描（不深挖大缓存目录）。"""
    return _inspect_path_metadata(p, year, max_depth=3, max_files=800)


def discover_local_agents(
    *,
    year: int | None = None,
    home: Path | None = None,
) -> dict[str, Any]:
    now = datetime.date.today()
    target_year = int(year or now.year)
    base_home = Path(home) if home is not None else Path.home()
    app = appdata_dir(base_home)
    loc = local_appdata_dir(base_home)

    known_found: list[dict[str, Any]] = []
    known_missing: list[str] = []
    covered_norm_paths: set[str] = set()

    for probe in _known_agent_probes(base_home):
        existing_entries: list[dict[str, Any]] = []
        seen_local: set[str] = set()
        for raw_p in probe["paths"]:
            try:
                norm = os.path.normcase(str(raw_p.resolve()))
            except OSError:
                norm = os.path.normcase(str(raw_p))
            if norm in seen_local:
                continue
            seen_local.add(norm)
            if not raw_p.exists():
                continue
            covered_norm_paths.add(norm)
            meta = _inspect_path_metadata(raw_p, target_year)
            if meta.get("exists"):
                existing_entries.append(meta)

        if existing_entries:
            total_mb = round(sum(e["total_mb"] for e in existing_entries), 2)
            year_mb = round(sum(e["year_mb"] for e in existing_entries), 2)
            year_files = sum(e["year_file_count"] for e in existing_entries)
            latest_mtime = max((e["latest_mtime"] for e in existing_entries if e["latest_mtime"]), default="")
            known_found.append(
                {
                    "agent_id": probe["agent_id"],
                    "display_name": probe["display_name"],
                    "category": probe["category"],
                    "total_mb": total_mb,
                    "year_mb": year_mb,
                    "year_file_count": year_files,
                    "latest_mtime": latest_mtime,
                    "locations": existing_entries,
                }
            )
        else:
            known_missing.append(probe["display_name"])

    known_found.sort(key=lambda x: (-x["year_mb"], -x["year_file_count"], -x["total_mb"]))

    # 第 2 层：开放式扫描（~ 全部点目录 + AppData / LocalAppData / IDE globalStorage 疑似 AI 目录）
    extra_suspects: list[dict[str, Any]] = []
    home_dotfiles_overview: list[dict[str, Any]] = []
    seen_extra: set[str] = set()

    def _is_covered(p: Path) -> bool:
        try:
            norm = os.path.normcase(str(p.resolve()))
        except OSError:
            norm = os.path.normcase(str(p))
        for c in covered_norm_paths:
            if norm == c or norm.startswith(c + os.sep) or c.startswith(norm + os.sep):
                return True
        return False

    # 2a. 扫 ~ 下所有以 . 开头的目录（让 AI 一眼看到 C:\Users\<user>\.xxx 全貌）
    if base_home.is_dir():
        try:
            for entry in sorted(base_home.iterdir(), key=lambda x: x.name.lower()):
                if not entry.name.startswith(".") or not entry.is_dir():
                    continue
                if entry.name.lower() in (".git", ".ssh", ".gnupg", ".npm", ".cache", ".nuget", ".m2", ".gradle", ".cargo", ".rustup"):
                    continue
                if _is_noise_suspect_name(entry.name):
                    continue
                if _is_covered(entry):
                    continue
                try:
                    mtime = datetime.datetime.fromtimestamp(entry.stat().st_mtime).strftime("%Y-%m-%d")
                except OSError:
                    mtime = ""
                home_dotfiles_overview.append({"name": entry.name, "path": str(entry), "mtime": mtime})
                low = entry.name.lower()
                if any(k in low for k in AI_KEYWORDS):
                    norm = os.path.normcase(str(entry))
                    if norm not in seen_extra:
                        seen_extra.add(norm)
                        s = _quick_dir_summary(entry, target_year)
                        if s.get("file_count", 0) > 0:
                            extra_suspects.append({"source": "home_dotdir", "name": entry.name, **s})
        except OSError:
            pass

    # 2b. 扫 AppData / LocalAppData / IDE globalStorage 下未登记的疑似 AI 目录
    scan_roots: list[tuple[str, Path]] = [
        ("appdata", app),
        ("local_appdata", loc),
    ]
    for ide_name in ("Code", "Code - Insiders", "Cursor", "Windsurf", "Trae", "Trae CN", "Kiro", "Qoder"):
        gs = app / ide_name / "User" / "globalStorage"
        if gs.is_dir():
            scan_roots.append((f"{ide_name}_globalStorage", gs))

    for src_label, root_dir in scan_roots:
        if not root_dir.is_dir():
            continue
        try:
            for entry in root_dir.iterdir():
                if not entry.is_dir():
                    continue
                low = entry.name.lower()
                if not any(k in low for k in AI_KEYWORDS):
                    continue
                if _is_noise_suspect_name(entry.name):
                    continue
                if _is_covered(entry):
                    continue
                norm = os.path.normcase(str(entry))
                if norm in seen_extra:
                    continue
                seen_extra.add(norm)
                s = _quick_dir_summary(entry, target_year)
                if s.get("year_file_count", 0) > 0 or s.get("total_mb", 0) >= 0.1:
                    extra_suspects.append({"source": src_label, "name": entry.name, **s})
        except OSError:
            pass

    extra_suspects.sort(key=lambda x: (-x.get("year_mb", 0), -x.get("year_file_count", 0), x["name"]))

    return {
        "meta": {
            "year": target_year,
            "home": str(base_home),
            "appdata": str(app),
            "local_appdata": str(loc),
            "scanned_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        },
        "known_agents_found": known_found,
        "known_agents_missing": known_missing,
        "extra_ai_suspects": extra_suspects[:40],
        "other_home_dotfiles": home_dotfiles_overview[:60],
    }


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
    parser = argparse.ArgumentParser(
        description="只读侦察本机实际存在的 AI Agent 数据目录（仅元信息，不读取任何文件内容）。"
    )
    parser.add_argument("--year", type=int, default=datetime.date.today().year, help="目标年份")
    parser.add_argument("--out", required=True, help="输出 discovery.json 路径")
    args = parser.parse_args(argv)

    result = discover_local_agents(year=args.year)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    found = result["known_agents_found"]
    extra = result["extra_ai_suspects"]
    print(
        f"[OK] 本机磁盘侦察完成（{result['meta']['year']} 年）："
        f"匹配到 {len(found)} 个已知 Agent 目录，额外发现 {len(extra)} 个疑似 AI 目录 -> {out_path}"
    )
    for item in found:
        locs = ", ".join(loc["path"] for loc in item["locations"][:2])
        print(
            f"  - {item['display_name']} ({item['agent_id']}): "
            f"当年活跃 {item['year_file_count']} 文件 / {item['year_mb']} MB"
            f"（总 {item['total_mb']} MB，最新 {item['latest_mtime'] or '未知'}）| {locs}"
        )
    if extra:
        print("  [额外发现的疑似 AI 目录（请 AI 逐一确认是否纳入统计）]")
        for ex in extra[:15]:
            print(
                f"  * [{ex['source']}] {ex['name']}: "
                f"当年 {ex['year_file_count']} 文件 / {ex['year_mb']} MB | {ex['path']}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

from __future__ import annotations

from collections import Counter
import hashlib
import json
import logging
import os
from pathlib import Path
import subprocess
from typing import Any, Mapping, Sequence

from core import novel_service
from core.followup_suggestions import parse_followup_suggestions
from core.llm_native_transport import native_completion

logger = logging.getLogger("py.warnings")

MAX_SUGGESTIONS = 3
_SKIP_SCAN_NAMES = frozenset({".git", "node_modules", "venv", ".venv", "__pycache__", "dist", "build"})
_GENERIC_SESSION_TITLES = frozenset({"新会话", "未命名会话", "new session", "untitled"})
_LOW_SIGNAL_FILENAMES = frozenset({
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    "uv.lock",
    "poetry.lock",
    "cargo.lock",
})
_AI_LABEL_MAX_CHARS = 18
_AI_PROMPT_MAX_CHARS = 120


def _make_item(item_id: str, label: str, prompt: str) -> dict[str, str]:
    return {"id": item_id, "label": label, "prompt": prompt}


def _short_title(text: str, limit: int = 16) -> str:
    clean = " ".join(str(text or "").split()).strip()
    if len(clean) <= limit:
        return clean
    return f"{clean[:limit - 1]}…"


def _is_low_signal_path(rel_path: str) -> bool:
    norm = str(rel_path or "").replace("\\", "/").strip().lower()
    if not norm:
        return True
    name = norm.rsplit("/", 1)[-1]
    if name in _LOW_SIGNAL_FILENAMES or name.endswith(".map"):
        return True
    parts = [p for p in norm.split("/") if p]
    return any(p in {"dist", "build", "node_modules", "__pycache__"} for p in parts)


def _extract_git_changed_paths(git_snapshot: Mapping[str, Any] | None) -> list[str]:
    if not isinstance(git_snapshot, Mapping):
        return []
    seen: set[str] = set()
    ordered: list[str] = []
    for key in ("conflicts", "staged", "unstaged", "untracked"):
        raw_items = git_snapshot.get(key) or ()
        for entry in raw_items:
            raw_path = ""
            if isinstance(entry, Mapping):
                raw_path = str(entry.get("path") or entry.get("file") or "").strip()
            elif isinstance(entry, str):
                raw_path = entry.strip()
            norm = raw_path.replace("\\", "/").lstrip("./")
            if not norm or norm in seen:
                continue
            seen.add(norm)
            ordered.append(norm)
    return ordered


def _prioritize_changed_paths(paths: Sequence[str], limit: int = 12) -> list[str]:
    high_signal = [p for p in paths if not _is_low_signal_path(p)]
    low_signal = [p for p in paths if _is_low_signal_path(p)]
    return (high_signal + low_signal)[:max(1, int(limit))]


def _summarize_changed_areas(paths: Sequence[str], limit: int = 3) -> list[str]:
    candidates = [p for p in paths if not _is_low_signal_path(p)] or list(paths)
    if not candidates:
        return []
    if len(candidates) <= 2:
        names: list[str] = []
        for path in candidates:
            base = path.rsplit("/", 1)[-1]
            if base and base not in names:
                names.append(base)
        return names[:limit]

    counts: Counter[str] = Counter()
    first_seen: dict[str, int] = {}
    for idx, path in enumerate(candidates):
        parts = [p for p in path.split("/") if p]
        if not parts:
            continue
        area = parts[0]
        counts[area] += 1
        first_seen.setdefault(area, idx)
    ranked = sorted(counts.keys(), key=lambda k: (-counts[k], first_seen[k]))
    return ranked[:limit]


def _pick_meaningful_session_title(recent_session_titles: Sequence[str] | None) -> str:
    for raw_title in recent_session_titles or ():
        clean = " ".join(str(raw_title or "").split()).strip()
        if not clean:
            continue
        if clean.casefold() in _GENERIC_SESSION_TITLES:
            continue
        return clean
    return ""


def _discover_primary_novel_book(root: Path) -> dict[str, Any] | None:
    discovered = novel_service.discover_novel_projects(root, max_depth=1, limit=5)
    projects = discovered.get("projects") if discovered.get("ok") else None
    if not projects:
        return None
    book = max(projects, key=lambda p: int(p.get("chapters_written") or 0))
    title = str(book.get("title") or "").strip() or root.name or "本书"
    chapters = int(book.get("chapters_written") or 0)
    book_dir = root if book.get("path") in (None, "", ".") else (root / str(book["path"]))
    has_tracking = (book_dir / "追踪" / "tracking-state.json").is_file()
    return {
        "title": title,
        "chapters_written": chapters,
        "has_tracking": has_tracking,
    }


def _detect_novel_suggestions(root: Path) -> list[dict[str, str]]:
    book = _discover_primary_novel_book(root)
    if not book:
        return []

    title = str(book["title"])
    chapters = int(book["chapters_written"])
    has_tracking = bool(book["has_tracking"])

    if chapters > 0:
        suggestions = [
            _make_item(
                "novel-continuity",
                f"核对《{title}》前 {chapters} 章衔接",
                f"请核对《{title}》当前已写 {chapters} 章的剧情衔接、伏笔状态与人物一致性，指出需要修补的断档。",
            ),
            _make_item(
                "novel-polish",
                f"排查《{title}》重复表达与字数",
                f"帮我扫描《{title}》近期章节的字数分布与高频机械表达，列出最值得优先润色的章节。",
            ),
        ]
        if has_tracking:
            suggestions.append(
                _make_item(
                    "novel-next",
                    "依据追踪进度推进下一章",
                    f"读取《{title}》的追踪进度与大纲设定，梳理接下来一章的事件安排并准备起稿。",
                )
            )
        return suggestions

    return [
        _make_item(
            "novel-outline",
            f"梳理《{title}》核心设定与大纲",
            f"读取《{title}》现有设定与大纲文档，帮我梳理主线脉络与开篇前几章的推进节奏。",
        ),
        _make_item(
            "novel-chapter1",
            f"起草《{title}》第 1 章正文",
            f"依据《{title}》当前设定与大纲，先列出第 1 章细纲并确认开篇切入点。",
        ),
    ]


def _extract_git_counts(git_snapshot: Mapping[str, Any] | None) -> tuple[str, int, int, int]:
    if not isinstance(git_snapshot, Mapping):
        return "", 0, 0, 0
    branch = str(git_snapshot.get("branch_name") or "").strip()
    conflicts = len(git_snapshot.get("conflicts") or ())
    dirty = (
        len(git_snapshot.get("staged") or ())
        + len(git_snapshot.get("unstaged") or ())
        + len(git_snapshot.get("untracked") or ())
    )
    ahead = int(git_snapshot.get("ahead") or 0)
    return branch, conflicts, dirty, ahead


def _has_package_scripts(root: Path) -> bool:
    pkg = root / "package.json"
    if not pkg.is_file():
        return False
    try:
        data = json.loads(pkg.read_text(encoding="utf-8"))
        return isinstance(data, dict) and bool(data.get("scripts"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return False


def _detect_code_markers(root: Path) -> dict[str, bool]:
    has_pkg = (root / "package.json").is_file() or (root / "frontend" / "package.json").is_file()
    has_py = (
        (root / "pyproject.toml").is_file()
        or (root / "requirements.txt").is_file()
        or (root / "setup.py").is_file()
    )
    has_tests = (root / "tests").is_dir() or (root / "frontend" / "src").is_dir()
    has_changelog = (root / "CHANGELOG.md").is_file() or (root / "assets" / "CHANGELOG.md").is_file()
    has_git = (root / ".git").exists()
    is_code = (
        has_git
        or has_pkg
        or has_py
        or (root / "Cargo.toml").is_file()
        or (root / "go.mod").is_file()
        or _has_package_scripts(root)
    )
    return {
        "is_code": is_code,
        "has_git": has_git,
        "has_pkg": has_pkg,
        "has_py": has_py,
        "has_tests": has_tests,
        "has_changelog": has_changelog,
    }


def _detect_code_suggestions(
    root: Path,
    git_snapshot: Mapping[str, Any] | None,
    recent_session_titles: Sequence[str] | None = None,
) -> list[dict[str, str]]:
    markers = _detect_code_markers(root)
    branch, conflicts, dirty, ahead = _extract_git_counts(git_snapshot)
    has_git = markers["has_git"] or bool(git_snapshot)
    if not markers["is_code"] and not has_git:
        return []

    changed_paths = _extract_git_changed_paths(git_snapshot)
    areas = _summarize_changed_areas(changed_paths)
    area_text = "、".join(areas)
    changelog_dirty = any(
        path.rsplit("/", 1)[-1].lower() == "changelog.md" for path in changed_paths
    )

    suggestions: list[dict[str, str]] = []
    added_ahead = False
    if conflicts > 0:
        suggestions.append(
            _make_item(
                "git-conflicts",
                f"处理 {conflicts} 个 Git 合并冲突",
                "查看当前仓库中的 Git 冲突文件，逐个分析冲突双方改动并给出合入方案。",
            )
        )
    elif dirty > 0:
        branch_hint = f" {branch} 分支" if branch else ""
        dirty_prompt = (
            f"查看当前{branch_hint}涉及 {area_text} 等 {dirty} 处未提交改动，按模块梳理变更并排查潜在风险。"
            if area_text
            else f"查看当前{branch_hint}的未提交改动与 diff 摘要，梳理变更模块并确认是否可分批提交。"
        )
        suggestions.append(
            _make_item(
                "git-dirty",
                f"检视 {dirty} 处未提交改动",
                dirty_prompt,
            )
        )
    elif ahead > 0 and branch:
        added_ahead = True
        suggestions.append(
            _make_item(
                "git-ahead",
                f"核对 {branch} 待推送的 {ahead} 个提交",
                f"检查 {branch} 分支领先远端的 {ahead} 个提交记录与差异，确认推送或发版前是否有遗漏。",
            )
        )
    elif has_git:
        suggestions.append(
            _make_item(
                "git-status",
                "查看分支状态与近期改动",
                "检查当前仓库的分支状态、最近提交记录与工作区干净度，准备下一步开发。",
            )
        )

    if markers["has_tests"] or markers["has_py"] or markers["has_pkg"]:
        test_prompt = (
            f"围绕近期改动的 {area_text} 运行相关回归测试与语法/类型检查，若有失败项直接定位具体原因。"
            if area_text
            else "运行当前项目相关的回归测试与语法/类型检查，若有失败项直接定位到具体文件与原因。"
        )
        suggestions.append(
            _make_item(
                "code-tests",
                "运行测试与语法校验",
                test_prompt,
            )
        )

    if len(suggestions) < MAX_SUGGESTIONS:
        recent_title = _pick_meaningful_session_title(recent_session_titles)
        if changelog_dirty:
            suggestions.append(
                _make_item(
                    "code-release",
                    "核对变更与更新日志",
                    "对照近期代码改动核对更新日志或发布清单，梳理尚未记录或需要收尾的事项。",
                )
            )
        elif recent_title:
            suggestions.append(
                _make_item(
                    "recent-followup",
                    f"延续「{_short_title(recent_title, 12)}」",
                    f"结合当前工作区与「{recent_title}」相关的最新改动，检查遗留事项并继续推进下一步。",
                )
            )
        elif ahead > 0 and branch and not added_ahead:
            suggestions.append(
                _make_item(
                    "git-ahead",
                    f"核对 {branch} 待推送的 {ahead} 个提交",
                    f"检查 {branch} 分支领先远端的 {ahead} 个提交记录与差异，确认推送或发版前是否有遗漏。",
                )
            )
        elif markers["has_changelog"]:
            suggestions.append(
                _make_item(
                    "code-release",
                    "核对变更与更新日志",
                    "对照近期代码改动核对更新日志或发布清单，梳理尚未记录或需要收尾的事项。",
                )
            )
        else:
            suggestions.append(
                _make_item(
                    "code-arch",
                    "梳理项目模块与当前待办",
                    "快速概览当前项目的主要目录与核心入口，整理目前可以继续推进的改造或优化点。",
                )
            )
    return suggestions[:MAX_SUGGESTIONS]


def _detect_general_suggestions(
    root: Path, recent_session_titles: Sequence[str] | None
) -> list[dict[str, str]]:
    try:
        entries = [
            p for p in root.iterdir()
            if p.name not in _SKIP_SCAN_NAMES and not p.name.startswith(".")
        ]
    except OSError:
        return []

    if not entries and not recent_session_titles:
        return []

    suggestions: list[dict[str, str]] = []
    if entries:
        suggestions.append(
            _make_item(
                "dir-overview",
                "概览当前目录与重点文件",
                "扫描当前工作区下的目录结构与关键文件，帮我整理一份简明情况说明。",
            )
        )

    doc_count = sum(
        1 for p in entries if p.is_file() and p.suffix.lower() in {".md", ".txt", ".docx", ".pdf"}
    )
    if doc_count >= 2:
        suggestions.append(
            _make_item(
                "dir-docs",
                f"汇总目录内 {doc_count} 份文档要点",
                "读取当前目录中的文档资料，提炼核心内容、差异或待处理事项。",
            )
        )

    for raw_title in recent_session_titles or ():
        clean = str(raw_title or "").strip()
        if clean:
            suggestions.append(
                _make_item(
                    "recent-followup",
                    f"延续「{_short_title(clean, 14)}」",
                    f"结合工作区中与「{clean}」相关的最新文件变动，帮我检查当前进度和下一步待办。",
                )
            )
            break

    return suggestions[:MAX_SUGGESTIONS]


def _detect_global_suggestions(
    recent_session_titles: Sequence[str] | None = None,
) -> list[dict[str, str]]:
    suggestions: list[dict[str, str]] = []
    recent_title = _pick_meaningful_session_title(recent_session_titles)
    if recent_title:
        suggestions.append(
            _make_item(
                "global-followup",
                f"延续「{_short_title(recent_title, 12)}」",
                f"继续上次「{recent_title}」的思路，帮我梳理当前结论并推进下一步。",
            )
        )
    defaults = [
        _make_item(
            "global-brainstorm",
            "拆解思路与方案对比",
            "我有一个想法或问题需要推进，先帮我拆解核心目标、列出 2~3 种可行方案并对比利弊。",
        ),
        _make_item(
            "global-writing",
            "润色文案或整理大纲",
            "帮我把接下来要写的主题或草稿整理成结构清晰、表达自然的中文成稿。",
        ),
        _make_item(
            "global-daily",
            "梳理今日待办与优先级",
            "帮我把今天要处理的事情按轻重缓急排个顺序，给出先做什么的执行建议。",
        ),
    ]
    for item in defaults:
        if len(suggestions) >= MAX_SUGGESTIONS:
            break
        suggestions.append(item)
    return suggestions[:MAX_SUGGESTIONS]


def build_workspace_prompt_suggestions(
    workdir: str,
    *,
    git_snapshot: Mapping[str, Any] | None = None,
    recent_session_titles: Sequence[str] | None = None,
) -> list[dict[str, str]]:
    raw = str(workdir or "").strip()
    if not raw:
        return []
    if raw.upper() == "GLOBAL":
        return _detect_global_suggestions(recent_session_titles)
    try:
        root = Path(raw).expanduser()
        if not root.is_dir():
            return []
    except OSError:
        return []

    try:
        novel_items = _detect_novel_suggestions(root)
        if novel_items:
            return novel_items[:MAX_SUGGESTIONS]

        code_items = _detect_code_suggestions(root, git_snapshot, recent_session_titles)
        if code_items:
            return code_items[:MAX_SUGGESTIONS]

        return _detect_general_suggestions(root, recent_session_titles)[:MAX_SUGGESTIONS]
    except Exception:
        return []


def collect_recent_git_commits(
    root: Path | str, *, limit: int = 3, timeout: float = 1.5
) -> list[str]:
    """只读读取最近若干条 Git 提交标题；非仓库或异常时静默返回空列表。"""
    try:
        repo_root = Path(root).expanduser()
        if not repo_root.is_dir() or not (repo_root / ".git").exists():
            return []
        cap = max(1, int(limit))
        kwargs: dict[str, Any] = {}
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.run(
            ["git", "-C", str(repo_root), "log", f"-n{cap}", "--pretty=format:%s"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            **kwargs,
        )
        if proc.returncode != 0:
            return []
        commits: list[str] = []
        for line in (proc.stdout or "").splitlines():
            clean = " ".join(line.split()).strip()
            if clean:
                commits.append(clean[:80])
            if len(commits) >= cap:
                break
        return commits
    except Exception:
        return []


def collect_workspace_prompt_context(
    workdir: str,
    *,
    git_snapshot: Mapping[str, Any] | None = None,
    recent_sessions: Sequence[Mapping[str, Any]] | None = None,
    active_plan_items: Sequence[str] | None = None,
    recent_commits: Sequence[str] | None = None,
    memory_notes: Sequence[str] | None = None,
    recent_projects: Sequence[str] | None = None,
) -> dict[str, Any]:
    """收集用于首页智能提示生成的轻量工作区上下文快照。"""
    raw = str(workdir or "").strip()
    is_global = raw.upper() == "GLOBAL"
    root = Path(raw).expanduser()
    novel_book = None if is_global else _discover_primary_novel_book(root)
    markers = {} if is_global else _detect_code_markers(root)
    has_git = False if is_global else (markers.get("has_git", False) or bool(git_snapshot))

    if is_global:
        project_kind = "global"
    elif novel_book:
        project_kind = "novel"
    elif markers.get("is_code") or has_git:
        project_kind = "code"
    else:
        project_kind = "general"

    git_ctx: dict[str, Any] | None = None
    if not is_global and (project_kind == "code" or has_git):
        changed_paths = _extract_git_changed_paths(git_snapshot)
        conflicts_raw = (
            git_snapshot.get("conflicts") if isinstance(git_snapshot, Mapping) else None
        ) or ()
        conflict_paths: list[str] = []
        for entry in conflicts_raw:
            p = (
                str(entry.get("path") or entry.get("file") or "").strip()
                if isinstance(entry, Mapping)
                else str(entry or "").strip()
            )
            if p:
                conflict_paths.append(p.replace("\\", "/"))
            if len(conflict_paths) >= 5:
                break
        commits = [
            " ".join(str(c or "").split()).strip()[:80]
            for c in (recent_commits or ())
            if str(c or "").strip()
        ][:3]
        git_ctx = {
            "branch": str(
                git_snapshot.get("branch_name") if isinstance(git_snapshot, Mapping) else ""
            ).strip(),
            "conflicts": conflict_paths,
            "changed_count": len(changed_paths),
            "changed_files": _prioritize_changed_paths(changed_paths, limit=12),
            "ahead": int(git_snapshot.get("ahead") or 0) if isinstance(git_snapshot, Mapping) else 0,
            "behind": int(git_snapshot.get("behind") or 0) if isinstance(git_snapshot, Mapping) else 0,
            "recent_commits": commits,
        }

    top_entries: list[str] = []
    if not is_global:
        try:
            visible = sorted(
                (
                    p.name + ("/" if p.is_dir() else "")
                    for p in root.iterdir()
                    if p.name not in _SKIP_SCAN_NAMES and not p.name.startswith(".")
                ),
                key=str.casefold,
            )
            top_entries = visible[:12]
        except OSError:
            top_entries = []

    sessions_ctx: list[dict[str, str]] = []
    for item in (recent_sessions or ())[:3]:
        if not isinstance(item, Mapping):
            continue
        title = " ".join(str(item.get("title") or "").split()).strip()[:60]
        user_ex = " ".join(str(item.get("user_excerpt") or "").split()).strip()[:120]
        asst_ex = " ".join(str(item.get("assistant_excerpt") or "").split()).strip()[:180]
        if not (title or user_ex or asst_ex):
            continue
        sessions_ctx.append(
            {
                "title": title,
                "user_excerpt": user_ex,
                "assistant_excerpt": asst_ex,
            }
        )

    plan_ctx = [
        " ".join(str(p or "").split()).strip()[:80]
        for p in (active_plan_items or ())
        if str(p or "").strip()
    ][:4]

    memory_ctx = [
        " ".join(str(m or "").split()).strip()[:80]
        for m in (memory_notes or ())
        if str(m or "").strip()
    ][:6]

    seen_proj: set[str] = set()
    projects_ctx: list[str] = []
    for raw_proj in recent_projects or ():
        clean_proj = " ".join(str(raw_proj or "").split()).strip()[:40]
        if clean_proj and clean_proj.casefold() not in seen_proj:
            seen_proj.add(clean_proj.casefold())
            projects_ctx.append(clean_proj)
        if len(projects_ctx) >= 4:
            break

    context_dict: dict[str, Any] = {
        "workdir_name": "自由对话" if is_global else (root.name or raw),
        "project_kind": project_kind,
        "novel": novel_book,
        "git": git_ctx,
        "top_entries": top_entries,
        "recent_sessions": sessions_ctx,
        "active_plan_items": plan_ctx,
    }
    if memory_ctx:
        context_dict["memory_notes"] = memory_ctx
    if projects_ctx:
        context_dict["recent_projects"] = projects_ctx
    return context_dict


def compute_workspace_prompt_fingerprint(
    workdir: str, context: Mapping[str, Any]
) -> str:
    """计算工作区状态指纹，用于缓存与去重。"""
    norm_dir = str(workdir or "").strip().replace("\\", "/").rstrip("/").lower()
    payload = json.dumps(
        {"workdir": norm_dir, "context": context},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def build_workspace_suggestions_prompt(
    context: Mapping[str, Any],
    *,
    avoid_labels: Sequence[str] | None = None,
) -> str:
    """构造用于生成首页 3 条智能化开场建议的轻量提示词。"""
    lines = [
        f"工作区：{context.get('workdir_name') or '未命名项目'}（类型：{context.get('project_kind') or 'general'}）"
    ]

    novel = context.get("novel")
    if isinstance(novel, Mapping):
        lines.append(
            f"小说项目：《{novel.get('title') or '未命名'}》，已写 {int(novel.get('chapters_written') or 0)} 章，"
            f"{'有' if novel.get('has_tracking') else '暂无'}追踪进度文件"
        )

    git_ctx = context.get("git")
    if isinstance(git_ctx, Mapping):
        branch = git_ctx.get("branch") or "未知分支"
        lines.append(
            f"Git 状态：分支 {branch}，未提交改动 {int(git_ctx.get('changed_count') or 0)} 处，"
            f"冲突 {len(git_ctx.get('conflicts') or ())} 个，"
            f"领先远端 {int(git_ctx.get('ahead') or 0)} 提交 / 落后 {int(git_ctx.get('behind') or 0)} 提交"
        )
        conflicts = git_ctx.get("conflicts") or ()
        if conflicts:
            lines.append("冲突文件：" + "、".join(str(x) for x in conflicts))
        changed_files = git_ctx.get("changed_files") or ()
        if changed_files:
            lines.append("当前改动文件：" + "、".join(str(x) for x in changed_files))
        recent_commits = git_ctx.get("recent_commits") or ()
        if recent_commits:
            lines.append("最近提交：" + " | ".join(str(x) for x in recent_commits))

    top_entries = context.get("top_entries") or ()
    if top_entries and (
        context.get("project_kind") == "general"
        or not (isinstance(git_ctx, Mapping) and git_ctx.get("changed_files"))
    ):
        lines.append("顶层目录/文件：" + "、".join(str(x) for x in top_entries))

    recent_sessions = context.get("recent_sessions") or ()
    if recent_sessions:
        lines.append("最近会话：")
        for idx, sess in enumerate(recent_sessions, 1):
            if not isinstance(sess, Mapping):
                continue
            parts = []
            if sess.get("title"):
                parts.append(f"标题「{sess['title']}」")
            if sess.get("user_excerpt"):
                parts.append(f"最后提问「{sess['user_excerpt']}」")
            if sess.get("assistant_excerpt"):
                parts.append(f"助手结论「{sess['assistant_excerpt']}」")
            if parts:
                lines.append(f"- {idx}. " + "；".join(parts))

    plan_items = context.get("active_plan_items") or ()
    if plan_items:
        lines.append("未完成计划项：" + "；".join(str(x) for x in plan_items))

    memory_notes = context.get("memory_notes") or ()
    if memory_notes:
        lines.append("个人长期记忆要点：" + "；".join(str(x) for x in memory_notes))

    recent_projects = context.get("recent_projects") or ()
    if recent_projects:
        lines.append("近期活跃项目：" + "、".join(str(x) for x in recent_projects))

    avoid_clean = [
        str(x).strip() for x in (avoid_labels or ()) if str(x or "").strip()
    ]
    avoid_block = (
        "\n4. 本次为「换一批」，请换 3 个不同切入点，避免与以下既有标签重复："
        + "、".join(avoid_clean)
        if avoid_clean
        else ""
    )

    context_block = "\n".join(lines)
    if context.get("project_kind") == "global":
        return (
            "你是星瑶自由对话首页的新会话开场建议助手。当前用户未锁定具体项目目录，处于「自由对话」模式。"
            "请站在「用户视角」，结合下面最近的自由对话记录与个人记忆，生成 3 条自然、实用、用户现在很可能会发的新对话指令。\n"
            "要求：\n"
            "1. 优先结合最近自由对话未尽话题、个人长期记忆偏好或近期关注方向来出题，避免代码仓库/Git 提交类套话。\n"
            "2. 3 条建议尽量覆盖不同方向，例如：① 延续或深挖近期自由对话主题；② 结合用户偏好的创作/分析/学习/思考拆解；③ 日常效率规划或灵感整理。\n"
            "3. 每条包含 label（6~16 个字符的简洁展示标签，不含序号、引号或 Markdown 符号）和 prompt（填入输入框后用户可直接发送的自然中文指令，18~80 字）。"
            f"{avoid_block}\n"
            "5. 仅输出一个严格合法的 JSON 数组，不要 Markdown 代码块或任何解释。\n"
            '格式示例：[{"label":"梳理近期思考结论","prompt":"结合我最近关注的主题，帮我整理一份清晰的行动框架与优先级清单"}]\n\n'
            f"用户上下文：\n{context_block}\n\n"
            "JSON 数组："
        )

    return (
        "你是星瑶工作台的新会话开场建议助手。请站在「用户视角」，结合下面这个工作区的真实近况，"
        "生成 3 条用户此刻最值得立刻发起的高价值任务指令。\n"
        "要求：\n"
        "1. 必须贴合上下文里的真实文件、模块、近期会话、提交记录、小说章节或文档，"
        "避免「检视未提交改动」「运行测试与语法校验」「核对变更与更新日志」这类泛泛套话（除非明确落到具体模块/文件/功能）。\n"
        "2. 3 条建议分别覆盖不同维度，例如：① 延续/推进近期工作或未完成计划；② 针对近期修改模块的排查/验证/重构；③ 总结、文档或收尾提交准备。\n"
        "3. 每条包含 label（6~16 个字符的简洁展示标签，不含序号、引号或 Markdown 符号）和 prompt（填入输入框后用户可直接发送的自然中文指令，18~80 字）。"
        f"{avoid_block}\n"
        "5. 仅输出一个严格合法的 JSON 数组，不要 Markdown 代码块或任何解释。\n"
        '格式示例：[{"label":"排查登录保活多账号边界","prompt":"检查 core/tokenrhythm_auth.py 的保活与多账号 key 隔离逻辑，补齐异常切换测试用例"}]\n\n'
        f"工作区快照：\n{context_block}\n\n"
        "JSON 数组："
    )


def generate_workspace_prompt_suggestions(
    model: str,
    api_key: str,
    base_url: str,
    context: Mapping[str, Any],
    *,
    avoid_labels: Sequence[str] | None = None,
    timeout: float = 15.0,
    limit: int = MAX_SUGGESTIONS,
) -> list[dict[str, str]]:
    """调用轻量模型生成工作区首页智能提示；任何失败静默返回空列表。"""
    model = str(model or "").strip()
    if not model:
        return []
    prompt_text = build_workspace_suggestions_prompt(context, avoid_labels=avoid_labels)
    try:
        response = native_completion(
            model=model,
            api_key=str(api_key or ""),
            api_base=str(base_url or ""),
            messages=[{"role": "user", "content": prompt_text}],
            timeout=timeout,
        )
        content = response.choices[0].message.content
    except Exception:
        logger.debug("生成工作区智能提示失败", exc_info=True)
        return []

    cap = max(1, int(limit))
    parsed = parse_followup_suggestions(
        content,
        limit=max(cap + 3, 6),
        label_max_chars=_AI_LABEL_MAX_CHARS,
        prompt_max_chars=_AI_PROMPT_MAX_CHARS,
    )
    if not parsed:
        return []

    avoid_set = {
        str(x).strip().casefold() for x in (avoid_labels or ()) if str(x or "").strip()
    }
    if avoid_set:
        filtered = [item for item in parsed if item["label"].casefold() not in avoid_set]
        if filtered:
            parsed = filtered

    return [
        _make_item(f"ai-ws-{idx}", item["label"], item["prompt"])
        for idx, item in enumerate(parsed[:cap], 1)
    ]

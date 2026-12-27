from __future__ import annotations

import datetime
import importlib
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

from core.tool_protocol import ToolResult, ToolSpec


def _resolve_skill_dir() -> Path:
    """定位随包发布的 skills/ai-annual-report 目录（兼容源码态、PyInstaller 打包态与用户目录）。"""
    candidates: list[Path] = []
    # 1. 同仓/同打包根目录：plugins/annual_report/plugin.py -> ../../skills/ai-annual-report
    try:
        candidates.append(Path(__file__).resolve().parents[2] / "skills" / "ai-annual-report")
    except Exception:
        pass
    # 2. PyInstaller _MEIPASS
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "skills" / "ai-annual-report")
    # 3. 当前激活数据目录 / 用户默认数据目录兜底
    try:
        import config

        if getattr(config, "YCODE_DIR", None):
            candidates.append(Path(config.YCODE_DIR) / "skills" / "ai-annual-report")
    except Exception:
        pass
    home = Path.home()
    candidates.append(home / ".xingyaocode" / "skills" / "ai-annual-report")
    candidates.append(home / ".ycode" / "skills" / "ai-annual-report")

    for c in candidates:
        if (c / "scripts" / "collect_agent_usage.py").is_file():
            return c
    raise FileNotFoundError(
        "未找到 ai-annual-report 技能脚本目录（skills/ai-annual-report/scripts/collect_agent_usage.py）。"
    )


def _load_report_modules():
    """加载 skills/ai-annual-report/scripts 下的采集、合并与渲染模块（一份核心代码复用）。"""
    skill_dir = _resolve_skill_dir()
    scripts_dir = str(skill_dir / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    collector = importlib.import_module("collect_agent_usage")
    builder = importlib.import_module("build_stats")
    renderer = importlib.import_module("render_report")
    return skill_dir, collector, builder, renderer


def _resolve_user_path(raw_path: str | None, default_path: Path) -> Path:
    s = str(raw_path or "").strip()
    if not s:
        return default_path
    p = Path(os.path.expanduser(s))
    if not p.is_absolute():
        try:
            from core.workspace_context import get_workdir

            wd = get_workdir()
            if wd and wd.upper() != "GLOBAL" and os.path.isdir(wd):
                return (Path(wd) / p).resolve()
        except Exception:
            pass
        return (Path.cwd() / p).resolve()
    return p


def _default_work_dir(year: int) -> Path:
    base = Path(tempfile.gettempdir()) / f"xingyao_annual_report_{year}"
    base.mkdir(parents=True, exist_ok=True)
    return base


def _default_html_path(year: int) -> Path:
    try:
        from core.workspace_context import get_workdir

        wd = get_workdir()
        if wd and wd.upper() != "GLOBAL" and os.path.isdir(wd):
            return Path(wd) / f"星瑶-{year}-AI年度报告.html"
    except Exception:
        pass
    return Path.home() / "Desktop" / f"星瑶-{year}-AI年度报告.html"


def _compact_stats_payload(
    stats: dict[str, Any],
    *,
    stats_path: Path,
    agents_dir: Path | None = None,
    warnings: list[str] | None = None,
) -> dict[str, Any]:
    """返回去掉冗长 daily / scanned_registry 的紧凑结构化摘要（控制在 <8KB 防截断）。"""
    compact_agents = []
    for a in stats.get("agents") or []:
        if not isinstance(a, dict):
            continue
        item: dict[str, Any] = {
            "agent_id": a.get("agent_id"),
            "display_name": a.get("display_name"),
            "accuracy": a.get("accuracy"),
            "total_tokens": a.get("total_tokens"),
            "share_pct": a.get("share_pct"),
            "requests": a.get("requests"),
            "user_messages": a.get("user_messages"),
            "sessions": a.get("sessions"),
            "active_days": a.get("active_days"),
        }
        if a.get("cache_hit_rate") is not None:
            item["cache_hit_rate"] = a.get("cache_hit_rate")
        if a.get("top_models"):
            item["top_models"] = list(a["top_models"])[:2]
        if a.get("note"):
            item["note"] = str(a["note"])[:100]
        compact_agents.append(item)

    compact_projects = []
    for p in (stats.get("projects") or [])[:8]:
        if not isinstance(p, dict):
            continue
        compact_projects.append(
            {
                "name": p.get("name"),
                "path": p.get("path"),
                "tokens": p.get("tokens"),
                "messages": p.get("messages"),
                "sessions": p.get("sessions"),
                "active_days": p.get("active_days"),
                "agents": p.get("agents") or [],
                "sample_titles": [str(t)[:40] for t in (p.get("sample_titles") or [])[:3]],
            }
        )

    compact_models = [
        {
            "model": m.get("model"),
            "total_tokens": m.get("total_tokens"),
            "requests": m.get("requests"),
            "cache_hit_rate": m.get("cache_hit_rate"),
        }
        for m in (stats.get("models") or [])[:8]
        if isinstance(m, dict)
    ]

    compact_suspects = [
        {
            "kind": s.get("kind"),
            "name": s.get("display_name") or s.get("name") or s.get("agent_id"),
            "year_mb": s.get("year_mb"),
            "year_file_count": s.get("year_file_count"),
            "paths": (s.get("paths") or [])[:2],
        }
        for s in (stats.get("unmatched_disk_suspects") or [])[:10]
        if isinstance(s, dict)
    ]

    return {
        "ok": True,
        "stats_path": str(stats_path),
        "agents_dir": str(agents_dir) if agents_dir is not None else "",
        "meta": stats.get("meta") or {},
        "overview": stats.get("overview") or {},
        "agents": compact_agents,
        "milestones": stats.get("milestones") or {},
        "projects": compact_projects,
        "models": compact_models,
        "execution": stats.get("execution") or {},
        "unmatched_disk_suspects": compact_suspects,
        "warnings": warnings or [],
    }


def _action_collect(
    *,
    year: int,
    scope: str,
    user_approved_other_agents: bool,
    work_dir: str,
    include_disk_audit: bool,
) -> ToolResult:
    norm_scope = "all" if str(scope or "").strip().lower() in ("all", "full", "all-agents") else "xingyao-only"
    if norm_scope == "all" and not user_approved_other_agents:
        return ToolResult(
            content=(
                "安全门禁拦截：扫描本机其他 AI Agent（scope='all'）前，无论当前权限模式如何，"
                "都必须先调用 ask_user 获得用户明确同意，再传 user_approved_other_agents=true；"
                "若用户仅允许统计星瑶Code，请传 scope='xingyao-only'。"
            ),
            is_error=True,
        )

    _, collector, _, _ = _load_report_modules()
    wdir = _resolve_user_path(work_dir, _default_work_dir(year))
    wdir.mkdir(parents=True, exist_ok=True)
    agents_dir = wdir / "agents"
    stats_path = wdir / "annual_stats.json"

    stats = collector.collect_all_usage(
        year=year,
        scope=norm_scope,
        export_agents_dir=agents_dir,
        include_disk_audit=bool(include_disk_audit),
    )
    stats_path.write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")

    payload = _compact_stats_payload(stats, stats_path=stats_path, agents_dir=agents_dir)
    return ToolResult(content=json.dumps(payload, ensure_ascii=False, indent=2), is_error=False)


def _action_merge(
    *,
    year: int,
    scope: str,
    agents_dir: str,
    extra_agents: list[dict[str, Any]] | None,
    stats_path: str,
) -> ToolResult:
    _, _, builder, _ = _load_report_modules()
    wdir = _default_work_dir(year)
    adir = _resolve_user_path(agents_dir, wdir / "agents")
    adir.mkdir(parents=True, exist_ok=True)

    # 若 AI 直接通过参数传入补充的 Agent 统计字典，一并落盘后合并
    if isinstance(extra_agents, list):
        for idx, item in enumerate(extra_agents):
            if not isinstance(item, dict):
                continue
            aid = str(item.get("agent_id") or item.get("id") or f"extra_{idx + 1}").strip().lower()
            safe_aid = "".join(ch if (ch.isalnum() or ch in ("_", "-")) else "_" for ch in aid) or f"extra_{idx + 1}"
            (adir / f"{safe_aid}.json").write_text(
                json.dumps(item, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

    loaded = builder._load_agent_jsons(adir, [])
    if not loaded:
        return ToolResult(
            content=f"合并失败：目录 {adir} 下未找到任何 *.json 统计文件，请先执行 action='collect'。",
            is_error=True,
        )

    out_stats = _resolve_user_path(stats_path, adir.parent / "annual_stats.json")
    out_stats.parent.mkdir(parents=True, exist_ok=True)
    merged, warnings = builder.build_annual_stats(
        year=year,
        scope=scope or "all",
        agent_dicts=loaded,
        include_xingyao=False,
    )
    out_stats.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")

    payload = _compact_stats_payload(merged, stats_path=out_stats, agents_dir=adir, warnings=warnings)
    return ToolResult(content=json.dumps(payload, ensure_ascii=False, indent=2), is_error=False)


def _action_render(
    *,
    year: int,
    stats_path: str,
    narrative: dict[str, Any] | None,
    narrative_path: str,
    output_path: str,
) -> ToolResult:
    skill_dir, _, _, renderer = _load_report_modules()
    spath = _resolve_user_path(stats_path, _default_work_dir(year) / "annual_stats.json")
    if not spath.is_file():
        return ToolResult(
            content=f"渲染失败：未找到统计数据文件 {spath}，请先执行 action='collect'。",
            is_error=True,
        )

    stats_data = json.loads(spath.read_text(encoding="utf-8"))
    narr_data: dict[str, Any] = {}
    if narrative_path:
        np = _resolve_user_path(narrative_path, spath.parent / "narrative.json")
        if np.is_file():
            narr_data = json.loads(np.read_text(encoding="utf-8"))
    if isinstance(narrative, dict):
        narr_data.update(narrative)

    report_year = int((stats_data.get("meta") or {}).get("year") or year)
    out_html = _resolve_user_path(output_path, _default_html_path(report_year))
    out_html.parent.mkdir(parents=True, exist_ok=True)

    html_text = renderer.render_annual_report(
        stats_data,
        narr_data,
        template_path=skill_dir / "templates" / "annual_report.html",
        assets_path=skill_dir / "assets" / "xingyao_assets.json",
    )
    out_html.write_text(html_text, encoding="utf-8")

    ov = stats_data.get("overview") or {}
    meta = stats_data.get("meta") or {}
    res = {
        "ok": True,
        "output_path": str(out_html),
        "file_url": out_html.resolve().as_uri(),
        "size_bytes": out_html.stat().st_size,
        "year": report_year,
        "scope": meta.get("scope"),
        "total_tokens": ov.get("total_tokens"),
        "detected_agent_count": ov.get("detected_agent_count"),
        "disclaimer_reminder": "请在最终回复中明确提醒用户：统计结果基于本机留存日志与部分文本估算，仅供参考，并非绝对准确的官方账单。",
    }
    return ToolResult(content=json.dumps(res, ensure_ascii=False, indent=2), is_error=False)


def annual_report(
    action: str,
    year: int | None = None,
    scope: str = "xingyao-only",
    user_approved_other_agents: bool = False,
    work_dir: str = "",
    include_disk_audit: bool = True,
    agents_dir: str = "",
    extra_agents: list[dict[str, Any]] | None = None,
    stats_path: str = "",
    narrative: dict[str, Any] | None = None,
    narrative_path: str = "",
    output_path: str = "",
) -> ToolResult:
    """进程内执行星瑶 AI 年度报告的采集、增量合并与单文件 HTML 渲染。"""
    target_year = int(year or datetime.date.today().year)
    act = str(action or "").strip().lower()
    try:
        if act == "collect":
            return _action_collect(
                year=target_year,
                scope=scope,
                user_approved_other_agents=bool(user_approved_other_agents),
                work_dir=work_dir,
                include_disk_audit=bool(include_disk_audit),
            )
        if act == "merge":
            return _action_merge(
                year=target_year,
                scope=scope,
                agents_dir=agents_dir,
                extra_agents=extra_agents,
                stats_path=stats_path,
            )
        if act == "render":
            return _action_render(
                year=target_year,
                stats_path=stats_path,
                narrative=narrative,
                narrative_path=narrative_path,
                output_path=output_path,
            )
        return ToolResult(
            content=f"不支持的 action={action!r}，请传 'collect'、'merge' 或 'render'。",
            is_error=True,
        )
    except Exception as exc:
        return ToolResult(content=f"年度报告工具执行异常：{exc}", is_error=True)


def register(registry) -> None:
    registry.register(
        ToolSpec(
            name="annual_report",
            description=(
                "星瑶 AI 年度报告进程内工具（零外部 Python 依赖，多线程极速采集 + 合并 + 离线 HTML 渲染）。"
                "action='collect' 并发采集星瑶Code 及 33 款主流 AI Agent 本地用量并直接返回紧凑汇总与陌生目录清单"
                "（传 scope='all' 前无论权限档位都必须先调用 ask_user 获得用户同意并设 user_approved_other_agents=true）；"
                "action='merge' 在已有采集结果上增量合并 AI 补查的陌生 Agent；"
                "action='render' 结合星瑶撰写的 narrative 渲染暖纸墨蓝·围巾红离线单文件 HTML。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["collect", "merge", "render"],
                        "description": "执行动作：collect（极速并行采集）、merge（增量合并补查的陌生 Agent）、render（渲染离线 HTML）",
                    },
                    "year": {
                        "type": "integer",
                        "description": "统计年份，默认当年",
                    },
                    "scope": {
                        "type": "string",
                        "enum": ["xingyao-only", "all"],
                        "description": "采集范围：默认 xingyao-only；仅在 ask_user 获用户同意后传 all",
                    },
                    "user_approved_other_agents": {
                        "type": "boolean",
                        "description": "硬门禁：当 scope='all' 时必须为 true，且只能在调用 ask_user 获得用户明确允许后设为 true",
                    },
                    "work_dir": {
                        "type": "string",
                        "description": "可选：临时中间文件目录（collect 写出 annual_stats.json 与 agents/*.json）",
                    },
                    "include_disk_audit": {
                        "type": "boolean",
                        "description": "collect 时是否附带陌生 AI 目录侦察，默认 true",
                    },
                    "agents_dir": {
                        "type": "string",
                        "description": "merge 用：collect 导出的 agents 目录路径",
                    },
                    "extra_agents": {
                        "type": "array",
                        "items": {"type": "object"},
                        "description": "merge 用：可选直接传入 AI 补查出的陌生 Agent 统计对象列表",
                    },
                    "stats_path": {
                        "type": "string",
                        "description": "merge 输出路径或 render 输入的 annual_stats.json 路径",
                    },
                    "narrative": {
                        "type": "object",
                        "description": "render 用：星瑶基于真实统计数字撰写的叙事对象（annual_title/hero_lead/late_night_note/peak_day_note/streak_note/project_summaries/closing_letter）",
                    },
                    "narrative_path": {
                        "type": "string",
                        "description": "render 用：可选的 narrative.json 文件路径（若已直接传 narrative 对象可省略）",
                    },
                    "output_path": {
                        "type": "string",
                        "description": "render 用：最终离线单文件 HTML 输出路径（例如 星瑶-2026-AI年度报告.html）",
                    },
                },
                "required": ["action"],
            },
            execute=annual_report,
            activity_description="生成星瑶 AI 年度报告中",
            read_only=False,
            mutates_files=False,
            requires_permission=True,
            parallel_safe=False,
            side_effect_scope="workspace",
        )
    )

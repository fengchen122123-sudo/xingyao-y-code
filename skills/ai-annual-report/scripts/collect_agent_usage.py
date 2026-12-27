# -*- coding: utf-8 -*-
"""星瑶Code AI 年度报告多 Agent 极速并行采集器（纯 Python 标准库）。

默认安全策略：
- --scope 默认为 xingyao-only，绝不越权扫描本机其他 Agent 目录；
- 仅当用户明确同意并传入 --scope all 后，才多线程并发扫描本机 32 款主流与实战 AI Agent；
- 同时执行轻量磁盘侦察，把内置适配器未覆盖、但在磁盘上有明显本年活跃数据的陌生目录汇总到
  unmatched_disk_suspects，交由 AI 仅做极速补差，彻底兼顾「秒级速度」与「全盘无遗漏」；
- 所有数据库均以只读模式访问，绝不读取 API Key / .env / 凭据文件。
"""

from __future__ import annotations

import argparse
import concurrent.futures
import datetime
import json
import sys
import time
from pathlib import Path
from typing import Any, Callable

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from adapters.claude_code import collect_claude_code
from adapters.cli_agents import (
    collect_aider,
    collect_amp,
    collect_goose,
    collect_openclaw,
    collect_opencode,
    collect_zcode,
)
from adapters.codex_cli import collect_codex_cli
from adapters.common import AgentStats
from adapters.extra_agents import (
    collect_antigravity_tools,
    collect_bohrium,
    collect_codebuddy,
    collect_grok,
    collect_kimi_cli,
    collect_magpie,
    collect_opensquilla,
    collect_quickwork,
    collect_qwenwork,
    collect_stepcode,
    collect_workbuddy,
)
from adapters.gemini_family import collect_antigravity, collect_gemini_cli
from adapters.ide_vscdb import (
    collect_cursor,
    collect_kiro,
    collect_qoder,
    collect_trae,
    collect_vscode_copilot,
    collect_windsurf,
    collect_zed_ai,
)
from adapters.vscode_extensions import (
    collect_cline,
    collect_continue_dev,
    collect_kilo_code,
    collect_roo_code,
    collect_tongyi_lingma,
)
from adapters.xingyao import collect_xingyao
from discover_agents import discover_local_agents

DISCLAIMER_TEXT = (
    "本报告基于本机留存的数据库与对话日志统计生成。"
    "不同 Agent 记录粒度存在差异（部分 IDE 仅存文本需词法估算），且可能受日志清理、更换设备或未同步记录影响，"
    "数据结果仅供参考，并非绝对准确的官方账单。"
)

OTHER_AGENT_ADAPTERS: tuple[tuple[str, str, Callable[[Path, int], AgentStats]], ...] = (
    ("claude_code", "Claude Code", collect_claude_code),
    ("codex_cli", "Codex CLI", collect_codex_cli),
    ("antigravity", "Antigravity", collect_antigravity),
    ("gemini_cli", "Gemini CLI", collect_gemini_cli),
    ("zcode", "ZCode", collect_zcode),
    ("cursor", "Cursor", collect_cursor),
    ("kimi_cli", "Kimi CLI", collect_kimi_cli),
    ("workbuddy", "WorkBuddy", collect_workbuddy),
    ("codebuddy", "腾讯 CodeBuddy", collect_codebuddy),
    ("vscode_copilot", "VS Code Copilot", collect_vscode_copilot),
    ("cline", "Cline", collect_cline),
    ("roo_code", "Roo Code", collect_roo_code),
    ("kilo_code", "Kilo Code", collect_kilo_code),
    ("qoder", "Qoder", collect_qoder),
    ("kiro", "Kiro", collect_kiro),
    ("windsurf", "Windsurf", collect_windsurf),
    ("trae", "Trae / Trae CN", collect_trae),
    ("continue_dev", "Continue", collect_continue_dev),
    ("opencode", "OpenCode", collect_opencode),
    ("aider", "Aider", collect_aider),
    ("zed_ai", "Zed AI", collect_zed_ai),
    ("goose", "Goose", collect_goose),
    ("amp", "Amp", collect_amp),
    ("openclaw", "OpenClaw", collect_openclaw),
    ("tongyi_lingma", "通义灵码", collect_tongyi_lingma),
    ("grok", "Grok", collect_grok),
    ("stepcode", "StepCode", collect_stepcode),
    ("opensquilla", "OpenSquilla", collect_opensquilla),
    ("bohrium", "Bohrium", collect_bohrium),
    ("qwenworkcn", "QwenWork CN", collect_qwenwork),
    ("magpie", "Magpie", collect_magpie),
    ("antigravity_tools", "Antigravity Tools", collect_antigravity_tools),
    ("quickwork", "QuickWork", collect_quickwork),
)


def _compute_longest_streak(sorted_dates: list[str]) -> tuple[int, str, str]:
    if not sorted_dates:
        return 0, "", ""
    best_len = 0
    best_start = ""
    best_end = ""
    cur_len = 0
    cur_start = ""
    prev_d: datetime.date | None = None
    for ds in sorted_dates:
        try:
            d = datetime.date.fromisoformat(ds)
        except ValueError:
            continue
        if prev_d is not None and (d - prev_d).days == 1:
            cur_len += 1
        else:
            cur_len = 1
            cur_start = ds
        if cur_len > best_len:
            best_len = cur_len
            best_start = cur_start
            best_end = ds
        prev_d = d
    return best_len, best_start, best_end


def _peak_hour_window(hourly: list[int]) -> str:
    if not any(hourly):
        return "暂无明显高峰时段"
    best_sum = -1
    best_start = 0
    for h in range(24):
        s = sum(hourly[(h + k) % 24] for k in range(4))
        if s > best_sum:
            best_sum = s
            best_start = h
    end_h = (best_start + 4) % 24
    return f"{best_start:02d}:00 — {end_h:02d}:00"


def export_agent_stats_dict(a: AgentStats) -> dict[str, Any]:
    """将 AgentStats 导出为 build_stats.py 可直接无损读入的标准 per-agent JSON 字典。"""
    out: dict[str, Any] = {
        "agent_id": a.agent_id,
        "display_name": a.display_name,
        "role": a.role,
        "color": a.color,
        "abbr": a.abbr,
        "is_home_base": a.is_home_base,
        "detected": a.detected,
        "accuracy": a.accuracy,
        "exact_input_tokens": a.exact_input_tokens,
        "exact_output_tokens": a.exact_output_tokens,
        "exact_cached_tokens": a.exact_cached_tokens,
        "exact_cache_prompt_tokens": a.exact_cache_prompt_tokens,
        "exact_total_tokens": a.exact_total_tokens,
        "estimated_tokens": a.estimated_tokens,
        "requests": a.requests,
        "user_messages": a.user_messages,
        "sessions": a.sessions,
        "tool_calls": a.tool_calls,
        "tool_success": a.tool_success,
        "subagent_runs": a.subagent_runs,
        "automation_runs": a.automation_runs,
        "daily": a.daily,
        "active_dates": sorted(a.active_dates),
        "hourly": list(a.hourly),
        "models": a.models,
        "projects": [
            {
                "name": p["name"],
                "path": p["path"],
                "tokens": p["tokens"],
                "messages": p["messages"],
                "sessions": p["sessions"],
                "active_dates": sorted(p["active_dates"]),
                "sample_titles": list(p["sample_titles"]),
            }
            for p in a.projects.values()
        ],
        "tool_buckets": dict(a.tool_buckets),
        "note": "；".join(a.notes) if a.notes else "",
    }
    if a.late_night_candidate is not None:
        mins, ldate, llabel = a.late_night_candidate
        out["late_night"] = {
            "time": f"{mins // 60:02d}:{mins % 60:02d}",
            "date": ldate,
            "label": llabel,
        }
    return out


def _run_adapter_safe(
    aid: str,
    dname: str,
    fn: Callable[[Path, int], AgentStats],
    base_home: Path,
    target_year: int,
) -> AgentStats:
    try:
        return fn(base_home, target_year)
    except Exception:
        return AgentStats(agent_id=aid, display_name=dname, role="", color="#64748b", abbr=aid[:2].upper())


def collect_all_usage(
    *,
    year: int | None = None,
    scope: str = "xingyao-only",
    home: Path | None = None,
    today: datetime.date | None = None,
    xingyao_dirs: list[Path] | None = None,
    export_agents_dir: Path | None = None,
    include_disk_audit: bool = True,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    now_date = today or datetime.date.today()
    target_year = int(year or now_date.year)
    base_home = Path(home) if home is not None else Path.home()
    norm_scope = "all" if str(scope or "").strip().lower() in ("all", "full", "all-agents") else "xingyao-only"

    collected: list[AgentStats] = []
    scanned_registry: list[dict[str, Any]] = []
    discovery_res: dict[str, Any] | None = None

    if norm_scope == "all":
        # 多线程并发：星瑶主库 + 32 款其他 Agent + 轻量磁盘陌生目录侦察全部并行执行
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            xy_fut = pool.submit(collect_xingyao, base_home, target_year, data_dirs=xingyao_dirs)
            other_futs = [
                (aid, dname, pool.submit(_run_adapter_safe, aid, dname, fn, base_home, target_year))
                for aid, dname, fn in OTHER_AGENT_ADAPTERS
            ]
            disc_fut = (
                pool.submit(discover_local_agents, year=target_year, home=base_home)
                if include_disk_audit
                else None
            )

            xy = xy_fut.result()
            collected.append(xy)
            scanned_registry.append(
                {
                    "agent_id": xy.agent_id,
                    "display_name": xy.display_name,
                    "detected": xy.detected,
                    "accuracy": xy.accuracy,
                    "scope_included": True,
                }
            )
            for aid, dname, fut in other_futs:
                st = fut.result()
                collected.append(st)
                scanned_registry.append(
                    {
                        "agent_id": st.agent_id,
                        "display_name": st.display_name,
                        "detected": st.detected,
                        "accuracy": st.accuracy,
                        "scope_included": True,
                    }
                )
            if disc_fut is not None:
                try:
                    discovery_res = disc_fut.result()
                except Exception:
                    discovery_res = None
    else:
        xy = collect_xingyao(base_home, target_year, data_dirs=xingyao_dirs)
        collected.append(xy)
        scanned_registry.append(
            {
                "agent_id": xy.agent_id,
                "display_name": xy.display_name,
                "detected": xy.detected,
                "accuracy": xy.accuracy,
                "scope_included": True,
            }
        )
        for aid, dname, _ in OTHER_AGENT_ADAPTERS:
            scanned_registry.append(
                {
                    "agent_id": aid,
                    "display_name": dname,
                    "detected": False,
                    "accuracy": "skipped",
                    "scope_included": False,
                }
            )

    active_agents = [a for a in collected if a.detected]

    # 可选：将每个检出 Agent 的无损明细 JSON 导出，供 AI 后续增量补差合并
    if export_agents_dir is not None:
        export_agents_dir.mkdir(parents=True, exist_ok=True)
        for a in active_agents:
            p = export_agents_dir / f"{a.agent_id}.json"
            p.write_text(
                json.dumps(export_agent_stats_dict(a), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

    # 盘点磁盘上发现但内置适配器未检出/未覆盖的陌生目录（供 AI 精准补差）
    detected_ids = {a.agent_id for a in active_agents}
    unmatched_suspects: list[dict[str, Any]] = []
    if norm_scope == "all" and isinstance(discovery_res, dict):
        # 1) 已知表里本年有 >= 5 MB 且内置适配器结果为 0 Token / 未检出的目录
        by_id = {a.agent_id: a for a in collected}
        for kf in discovery_res.get("known_agents_found") or []:
            aid = str(kf.get("agent_id") or "")
            if aid in ("xingyao", "jetbrains_ai", "claude_code"):
                continue
            st = by_id.get(aid)
            year_mb = float(kf.get("year_mb") or 0)
            year_files = int(kf.get("year_file_count") or 0)
            if (st is None or (not st.detected)) and (year_mb >= 5.0 and year_files >= 10):
                unmatched_suspects.append(
                    {
                        "kind": "known_zero_output",
                        "agent_id": aid,
                        "display_name": kf.get("display_name") or aid,
                        "year_mb": year_mb,
                        "year_file_count": year_files,
                        "paths": [loc["path"] for loc in (kf.get("locations") or [])[:3]],
                    }
                )
        # 2) 开放式扫描出的额外陌生 AI 目录（>= 2 MB 且 >= 5 个当年数据文件）
        for ex in discovery_res.get("extra_ai_suspects") or []:
            year_mb = float(ex.get("year_mb") or 0)
            year_files = int(ex.get("year_file_count") or 0)
            if year_mb >= 2.0 and year_files >= 5:
                unmatched_suspects.append(
                    {
                        "kind": "extra_ai_dir",
                        "name": ex.get("name"),
                        "source": ex.get("source"),
                        "year_mb": year_mb,
                        "year_file_count": year_files,
                        "paths": [ex.get("path")],
                        "top_data_files": (ex.get("top_data_files") or [])[:5],
                    }
                )

    # 汇总全局指标
    exact_input = sum(a.exact_input_tokens for a in active_agents)
    exact_output = sum(a.exact_output_tokens for a in active_agents)
    exact_cached = sum(a.exact_cached_tokens for a in active_agents)
    exact_cache_prompt = sum(a.exact_cache_prompt_tokens for a in active_agents)
    exact_total = sum(a.exact_total_tokens for a in active_agents)
    estimated_total = sum(a.estimated_tokens for a in active_agents)
    grand_total = exact_total + estimated_total

    total_requests = sum(a.requests for a in active_agents)
    total_user_msgs = sum(a.user_messages for a in active_agents)
    total_sessions = sum(a.sessions for a in active_agents)
    total_tool_calls = sum(a.tool_calls for a in active_agents)
    total_tool_success = sum(a.tool_success for a in active_agents)
    total_subagents = sum(a.subagent_runs for a in active_agents)
    total_automations = sum(a.automation_runs for a in active_agents)

    daily_merged: dict[str, dict[str, Any]] = {}
    hourly_merged = [0] * 24
    all_active_dates: set[str] = set()
    best_late: tuple[int, str, str] | None = None

    for a in active_agents:
        all_active_dates.update(a.active_dates)
        if a.late_night_candidate is not None:
            if best_late is None or a.late_night_candidate[0] > best_late[0]:
                best_late = a.late_night_candidate
        for h in range(24):
            hourly_merged[h] += a.hourly[h]
        for ds, bucket in a.daily.items():
            m = daily_merged.setdefault(
                ds,
                {
                    "date": ds,
                    "exact_tokens": 0,
                    "est_tokens": 0,
                    "total_tokens": 0,
                    "messages": 0,
                    "requests": 0,
                    "tools": 0,
                    "agents": set(),
                },
            )
            m["exact_tokens"] += bucket["exact_tokens"]
            m["est_tokens"] += bucket["est_tokens"]
            m["total_tokens"] += bucket["exact_tokens"] + bucket["est_tokens"]
            m["messages"] += bucket["messages"]
            m["requests"] += bucket["requests"]
            m["tools"] += bucket["tools"]
            m["agents"].add(a.display_name)

    sorted_dates = sorted(all_active_dates)
    first_active_date = sorted_dates[0] if sorted_dates else ""
    end_ref_date = now_date if target_year == now_date.year else datetime.date(target_year, 12, 31)
    if first_active_date:
        try:
            d0 = datetime.date.fromisoformat(first_active_date)
            span_days = max(1, (end_ref_date - d0).days + 1)
        except ValueError:
            span_days = len(sorted_dates)
    else:
        span_days = 0

    streak_days, streak_start, streak_end = _compute_longest_streak(sorted_dates)

    daily_list = []
    peak_day: dict[str, Any] | None = None
    for ds in sorted(daily_merged.keys()):
        item = daily_merged[ds]
        row = {
            "date": ds,
            "exact_tokens": item["exact_tokens"],
            "est_tokens": item["est_tokens"],
            "total_tokens": item["total_tokens"],
            "messages": item["messages"],
            "requests": item["requests"],
            "tools": item["tools"],
            "agents": sorted(item["agents"]),
        }
        daily_list.append(row)
        if peak_day is None or (row["total_tokens"], row["messages"]) > (
            peak_day["total_tokens"],
            peak_day["messages"],
        ):
            peak_day = row

    proj_merged: dict[str, dict[str, Any]] = {}
    for a in active_agents:
        for pkey, pdata in a.projects.items():
            pm = proj_merged.setdefault(
                pkey,
                {
                    "name": pdata["name"],
                    "path": pdata["path"],
                    "tokens": 0,
                    "messages": 0,
                    "sessions": 0,
                    "active_dates": set(),
                    "agents": set(),
                    "sample_titles": [],
                },
            )
            pm["tokens"] += pdata["tokens"]
            pm["messages"] += pdata["messages"]
            pm["sessions"] += pdata["sessions"]
            pm["active_dates"].update(pdata["active_dates"])
            pm["agents"].add(a.display_name)
            for t in pdata["sample_titles"]:
                if t not in pm["sample_titles"] and len(pm["sample_titles"]) < 8:
                    pm["sample_titles"].append(t)

    projects_list = [
        {
            "name": v["name"],
            "path": v["path"],
            "tokens": v["tokens"],
            "messages": v["messages"],
            "sessions": v["sessions"],
            "active_days": len(v["active_dates"]),
            "agents": sorted(v["agents"]),
            "sample_titles": v["sample_titles"],
        }
        for v in proj_merged.values()
    ]
    projects_list.sort(key=lambda x: (-x["tokens"], -x["messages"], -x["active_days"], x["name"]))

    models_merged: dict[str, dict[str, int]] = {}
    for a in active_agents:
        for mname, md in a.models.items():
            mm = models_merged.setdefault(
                mname,
                {"total": 0, "prompt": 0, "completion": 0, "cached": 0, "cache_prompt": 0, "requests": 0},
            )
            for k in mm:
                mm[k] += md[k]
    models_list = []
    for mname, md in models_merged.items():
        if md["total"] <= 0 and md["requests"] <= 0:
            continue
        hit_rate = (
            round(md["cached"] / md["cache_prompt"] * 100, 1)
            if md["cache_prompt"] > 0
            else None
        )
        models_list.append(
            {
                "model": mname,
                "total_tokens": md["total"],
                "prompt_tokens": md["prompt"],
                "completion_tokens": md["completion"],
                "cached_tokens": md["cached"],
                "requests": md["requests"],
                "cache_hit_rate": hit_rate,
            }
        )
    models_list.sort(key=lambda x: (-x["total_tokens"], -x["requests"], x["model"]))

    tool_buckets = {"read_search": 0, "write_edit": 0, "command_test": 0, "agent_auto": 0, "other": 0}
    for a in active_agents:
        for k, v in a.tool_buckets.items():
            tool_buckets[k] = tool_buckets.get(k, 0) + v

    agents_out = []
    for a in active_agents:
        a_dates = sorted(a.active_dates)
        hit_rate = (
            round(a.exact_cached_tokens / a.exact_cache_prompt_tokens * 100, 1)
            if a.exact_cache_prompt_tokens > 0
            else None
        )
        top_models = sorted(a.models.items(), key=lambda kv: (-kv[1]["total"], -kv[1]["requests"]))[:3]
        share_pct = round(a.total_tokens / grand_total * 100, 1) if grand_total > 0 else 0.0
        agents_out.append(
            {
                "agent_id": a.agent_id,
                "display_name": a.display_name,
                "role": a.role,
                "color": a.color,
                "abbr": a.abbr,
                "is_home_base": a.is_home_base,
                "accuracy": a.accuracy,
                "total_tokens": a.total_tokens,
                "exact_total_tokens": a.exact_total_tokens,
                "exact_input_tokens": a.exact_input_tokens,
                "exact_output_tokens": a.exact_output_tokens,
                "exact_cached_tokens": a.exact_cached_tokens,
                "estimated_tokens": a.estimated_tokens,
                "cache_hit_rate": hit_rate,
                "share_pct": share_pct,
                "requests": a.requests,
                "user_messages": a.user_messages,
                "sessions": a.sessions,
                "tool_calls": a.tool_calls,
                "tool_success": a.tool_success,
                "subagent_runs": a.subagent_runs,
                "automation_runs": a.automation_runs,
                "active_days": len(a_dates),
                "first_date": a_dates[0] if a_dates else "",
                "last_date": a_dates[-1] if a_dates else "",
                "top_models": [m for m, _ in top_models],
                "note": "；".join(a.notes) if a.notes else "",
            }
        )
    agents_out.sort(key=lambda x: (-x["total_tokens"], -x["user_messages"], not x["is_home_base"]))

    late_night_out = None
    if best_late is not None:
        mins, ldate, llabel = best_late
        late_night_out = {
            "time": f"{mins // 60:02d}:{mins % 60:02d}",
            "date": ldate,
            "label": llabel,
        }

    elapsed_s = round(time.perf_counter() - t0, 2)

    return {
        "meta": {
            "year": target_year,
            "scope": norm_scope,
            "collection_mode": "hybrid_fast",
            "elapsed_seconds": elapsed_s,
            "generated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "report_end_date": end_ref_date.isoformat(),
            "first_active_date": first_active_date,
            "last_active_date": sorted_dates[-1] if sorted_dates else "",
            "span_days": span_days,
            "active_days": len(sorted_dates),
            "longest_streak_days": streak_days,
            "longest_streak_start": streak_start,
            "longest_streak_end": streak_end,
            "disclaimer": DISCLAIMER_TEXT,
        },
        "overview": {
            "total_tokens": grand_total,
            "exact_total_tokens": exact_total,
            "estimated_tokens": estimated_total,
            "exact_input_tokens": exact_input,
            "exact_output_tokens": exact_output,
            "exact_cached_tokens": exact_cached,
            "exact_cache_prompt_tokens": exact_cache_prompt,
            "cache_hit_rate": (
                round(exact_cached / exact_cache_prompt * 100, 1)
                if exact_cache_prompt > 0
                else None
            ),
            "total_requests": total_requests,
            "total_user_messages": total_user_msgs,
            "total_sessions": total_sessions,
            "total_projects": len(projects_list),
            "total_tool_calls": total_tool_calls,
            "tool_success_calls": total_tool_success,
            "tool_success_rate": (
                round(total_tool_success / total_tool_calls * 100, 1)
                if total_tool_calls > 0
                else None
            ),
            "total_subagent_runs": total_subagents,
            "total_automation_runs": total_automations,
            "detected_agent_count": len(agents_out),
            "scanned_agent_count": sum(1 for r in scanned_registry if r["scope_included"]),
        },
        "agents": agents_out,
        "daily": daily_list,
        "hourly": hourly_merged,
        "milestones": {
            "peak_day": peak_day,
            "late_night": late_night_out,
            "longest_streak": {
                "days": streak_days,
                "start": streak_start,
                "end": streak_end,
            },
            "peak_hour_window": _peak_hour_window(hourly_merged),
        },
        "projects": projects_list[:20],
        "models": models_list[:15],
        "execution": {
            "total_calls": total_tool_calls,
            "success_calls": total_tool_success,
            "success_rate": (
                round(total_tool_success / total_tool_calls * 100, 1)
                if total_tool_calls > 0
                else None
            ),
            "buckets": tool_buckets,
        },
        "scanned_registry": scanned_registry,
        "unmatched_disk_suspects": unmatched_suspects,
    }


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
    parser = argparse.ArgumentParser(
        description="星瑶Code AI 年度报告本地多 Agent 极速并行采集器（默认仅采集星瑶Code）。"
    )
    parser.add_argument(
        "--year",
        type=int,
        default=datetime.date.today().year,
        help="统计年份（默认当年）",
    )
    parser.add_argument(
        "--scope",
        choices=("xingyao-only", "all"),
        default="xingyao-only",
        help="扫描范围：xingyao-only（默认，仅星瑶Code）或 all（经用户明确同意后并行扫描全机 33 款 Agent + 陌生目录侦察）",
    )
    parser.add_argument(
        "--out",
        required=True,
        help="输出 annual_stats.json 路径",
    )
    parser.add_argument(
        "--export-agents-dir",
        default="",
        help="可选：将已检出各 Agent 的无损明细 JSON 导出到此目录，供 AI 仅针对陌生目录增量补差后用 build_stats.py 秒级合并",
    )
    parser.add_argument(
        "--no-disk-audit",
        action="store_true",
        help="跳过陌生目录附带侦察（默认开启）",
    )
    args = parser.parse_args(argv)

    export_dir = Path(args.export_agents_dir) if args.export_agents_dir else None
    result = collect_all_usage(
        year=args.year,
        scope=args.scope,
        export_agents_dir=export_dir,
        include_disk_audit=(not args.no_disk_audit),
    )
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    ov = result["overview"]
    meta = result["meta"]
    print(
        f"[OK] 极速并行采集完成（{meta['year']} 年，scope={meta['scope']}，耗时 {meta['elapsed_seconds']}s）："
        f"检出 {ov['detected_agent_count']}/{ov['scanned_agent_count']} 款 Agent，"
        f"总 Token={ov['total_tokens']:,}（精确={ov['exact_total_tokens']:,}，估算={ov['estimated_tokens']:,}），"
        f"活跃 {meta['active_days']} 天，项目 {ov['total_projects']} 个 -> {out_path}"
    )
    for a in result["agents"]:
        note_s = f" | {a['note']}" if a.get("note") else ""
        print(
            f"  - {a['display_name']} [{a['accuracy']}]: "
            f"Token={a['total_tokens']:,} ({a['share_pct']}%), "
            f"请求={a['requests']:,}, 发言={a['user_messages']:,}, 活跃={a['active_days']}天{note_s}"
        )
    suspects = result.get("unmatched_disk_suspects") or []
    if suspects:
        print(f"  [待 AI 精准补差的陌生/异常目录 ({len(suspects)} 个)]")
        for s in suspects:
            nm = s.get("display_name") or s.get("name") or s.get("agent_id")
            print(
                f"  * [{s.get('kind')}] {nm}: 当年 {s.get('year_file_count')} 文件 / {s.get('year_mb')} MB | {s.get('paths')}"
            )
    else:
        print("  [磁盘复核] 未发现内置适配器之外的明显大体积陌生 AI 目录，可直接进入叙事与渲染。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

# -*- coding: utf-8 -*-
"""星瑶Code AI 年度报告：AI 实测结果统一合并、口径校验与汇总引擎（纯 Python 标准库）。

设计定位：
- 星瑶（AI）亲自对本机每个发现的 Agent 做磁盘结构探查与只读脚本统计，
  把每个 Agent 的统计结果保存为简洁 JSON（放入 --agents-dir 目录）；
- 本脚本负责把所有 AI 实测的 per-agent JSON（以及可选的星瑶Code 精确主库采集）
  合并为 render_report.py 所需的标准 annual_stats.json，自动完成：
  1. 全机精确 / 估算 / 缓存汇总与占比重算；
  2. 跨 Agent 365 天热力图、24h 生物钟、单日峰值、最晚熄灯、最长连续打卡；
  3. 跨 Agent 项目路径规范化去重与模型排行汇总；
  4. 对照 discovery.json 检查是否有「盘上存在明显数据但尚未统计或说明」的遗漏 Agent。
"""

from __future__ import annotations

import argparse
import datetime
import json
import sys
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from adapters.common import (
    AgentStats,
    classify_tool_bucket,
    normalize_project_path,
)
from adapters.xingyao import collect_xingyao
from collect_agent_usage import (
    DISCLAIMER_TEXT,
    _compute_longest_streak,
    _peak_hour_window,
)

# 自动配色池（供 AI 动态发现的新 Agent 自动分配和谐的暖纸墨蓝色系）
_PALETTE = (
    "#1f6494",
    "#2f7f6d",
    "#3b82c4",
    "#4d5d73",
    "#6d5da8",
    "#b07a24",
    "#3b7a8c",
    "#5b6fa6",
    "#8f5d46",
    "#4b7a5a",
    "#7a5c8f",
    "#3d6b82",
)


def _auto_abbr(agent_id: str, display_name: str) -> str:
    raw = "".join(ch for ch in (display_name or agent_id) if ch.isalnum())
    if len(raw) >= 2:
        return raw[:2].upper()
    return (agent_id[:2] or "AI").upper()


def _auto_color(agent_id: str, idx: int) -> str:
    known = {
        "xingyao": "#c41620",
        "xingyao_code": "#c41620",
        "claude_code": "#1f6494",
        "codex_cli": "#2f7f6d",
        "antigravity": "#3b82c4",
        "gemini_cli": "#2d72b8",
        "cursor": "#4d5d73",
        "vscode_copilot": "#5b6fa6",
        "windsurf": "#2b7f7b",
        "trae": "#c96a4b",
        "qoder": "#6d5da8",
        "kiro": "#8a5a96",
        "cline": "#b07a24",
        "roo_code": "#9b5d3b",
        "kilo_code": "#6a7b3b",
        "opencode": "#3d6b82",
        "openclaw": "#a84c4c",
    }
    return known.get(agent_id, _PALETTE[idx % len(_PALETTE)])


def _safe_int(v: Any, default: int = 0) -> int:
    try:
        if v is None or v == "":
            return default
        return max(0, int(round(float(v))))
    except (TypeError, ValueError):
        return default


def _parse_hhmm(time_str: str) -> int | None:
    s = str(time_str or "").strip()
    if ":" not in s:
        return None
    parts = s.split(":")
    try:
        h = int(parts[0])
        m = int(parts[1])
        if 0 <= h <= 23 and 0 <= m <= 59:
            return h * 60 + m
    except ValueError:
        return None
    return None


def _agent_stats_from_dict(raw: dict[str, Any], year: int, idx: int) -> dict[str, Any]:
    """将 AI 产出的宽松单 Agent JSON 归一化为内部统一结构。"""
    agent_id = str(raw.get("agent_id") or raw.get("id") or f"agent_{idx + 1}").strip().lower()
    display_name = str(raw.get("display_name") or raw.get("name") or agent_id).strip()
    is_home = bool(raw.get("is_home_base")) or agent_id in ("xingyao_code", "xingyao", "ycode")
    role = str(raw.get("role") or ("星瑶主阵地工作台" if is_home else "AI 编程 Agent")).strip()
    color = str(raw.get("color") or _auto_color(agent_id, idx)).strip()
    abbr = str(raw.get("abbr") or _auto_abbr(agent_id, display_name)).strip()[:4]

    exact_in = _safe_int(raw.get("exact_input_tokens"))
    exact_out = _safe_int(raw.get("exact_output_tokens"))
    exact_cached = _safe_int(raw.get("exact_cached_tokens"))
    exact_cache_prompt = _safe_int(raw.get("exact_cache_prompt_tokens"))
    if exact_cached > 0 and exact_cache_prompt == 0:
        exact_cache_prompt = exact_in
    exact_total = _safe_int(raw.get("exact_total_tokens"))
    if exact_total == 0 and (exact_in > 0 or exact_out > 0):
        exact_total = exact_in + exact_out

    est_total = _safe_int(raw.get("estimated_tokens"))

    # 兼容 AI 直接填 total_tokens + accuracy
    raw_acc = str(raw.get("accuracy") or "").strip().lower()
    raw_total = _safe_int(raw.get("total_tokens"))
    if exact_total == 0 and est_total == 0 and raw_total > 0:
        if raw_acc == "exact":
            exact_total = raw_total
        else:
            est_total = raw_total

    total_tokens = exact_total + est_total

    # 精确判定 accuracy
    if raw_acc in ("exact", "estimated", "hybrid", "metadata_only"):
        accuracy = raw_acc
        # 若声明 exact 但实际只有估算，或两者皆有则自动校正，避免口径误导
        if exact_total > 0 and est_total > 0:
            accuracy = "hybrid"
        elif exact_total > 0 and accuracy == "estimated":
            accuracy = "hybrid"
        elif exact_total == 0 and est_total > 0 and accuracy == "exact":
            accuracy = "estimated"
    else:
        if exact_total > 0 and est_total > 0:
            accuracy = "hybrid"
        elif exact_total > 0:
            accuracy = "exact"
        elif est_total > 0:
            accuracy = "estimated"
        else:
            accuracy = "metadata_only"

    requests = _safe_int(raw.get("requests"))
    user_messages = _safe_int(raw.get("user_messages"))
    sessions = _safe_int(raw.get("sessions"))
    tool_calls = _safe_int(raw.get("tool_calls"))
    tool_success = _safe_int(raw.get("tool_success"))
    if tool_success > tool_calls:
        tool_success = tool_calls
    subagent_runs = _safe_int(raw.get("subagent_runs"))
    automation_runs = _safe_int(raw.get("automation_runs"))

    # daily 支持 dict[date -> obj] 或 list[{date, ...}]
    daily_norm: dict[str, dict[str, int]] = {}
    active_dates: set[str] = set()
    year_prefix = f"{year}-"

    def _add_daily_entry(ds: str, item: dict[str, Any]) -> None:
        ds = str(ds or "").strip()[:10]
        if not ds.startswith(year_prefix):
            return
        try:
            datetime.date.fromisoformat(ds)
        except ValueError:
            return
        active_dates.add(ds)
        d_exact = _safe_int(item.get("exact_tokens"))
        d_est = _safe_int(item.get("est_tokens") or item.get("estimated_tokens"))
        d_tot = _safe_int(item.get("total_tokens") or item.get("tokens"))
        if d_exact == 0 and d_est == 0 and d_tot > 0:
            if accuracy == "exact":
                d_exact = d_tot
            else:
                d_est = d_tot
        b = daily_norm.setdefault(
            ds,
            {"exact_tokens": 0, "est_tokens": 0, "messages": 0, "requests": 0, "tools": 0},
        )
        b["exact_tokens"] += d_exact
        b["est_tokens"] += d_est
        b["messages"] += _safe_int(item.get("messages") or item.get("user_messages"))
        b["requests"] += _safe_int(item.get("requests"))
        b["tools"] += _safe_int(item.get("tools") or item.get("tool_calls"))

    raw_daily = raw.get("daily")
    if isinstance(raw_daily, dict):
        for ds, item in raw_daily.items():
            if isinstance(item, dict):
                _add_daily_entry(ds, item)
            elif isinstance(item, (int, float)):
                _add_daily_entry(ds, {"total_tokens": item})
    elif isinstance(raw_daily, list):
        for item in raw_daily:
            if isinstance(item, dict) and item.get("date"):
                _add_daily_entry(str(item["date"]), item)

    for ds in raw.get("active_dates") or []:
        s = str(ds or "").strip()[:10]
        if s.startswith(year_prefix):
            try:
                datetime.date.fromisoformat(s)
                active_dates.add(s)
            except ValueError:
                pass
    for edge_key in ("first_date", "last_date"):
        s = str(raw.get(edge_key) or "").strip()[:10]
        if s.startswith(year_prefix):
            try:
                datetime.date.fromisoformat(s)
                active_dates.add(s)
            except ValueError:
                pass

    # hourly 24 槽
    hourly = [0] * 24
    raw_hourly = raw.get("hourly")
    if isinstance(raw_hourly, list):
        for h in range(min(24, len(raw_hourly))):
            hourly[h] = _safe_int(raw_hourly[h])
    elif isinstance(raw_hourly, dict):
        for hk, hv in raw_hourly.items():
            try:
                hi = int(hk)
                if 0 <= hi <= 23:
                    hourly[hi] = _safe_int(hv)
            except ValueError:
                pass

    # models 支持 dict 或 list
    models_norm: dict[str, dict[str, int]] = {}
    raw_models = raw.get("models")
    if isinstance(raw_models, dict):
        for mname, md in raw_models.items():
            mn = str(mname or "").strip()
            if not mn:
                continue
            if isinstance(md, dict):
                models_norm[mn] = {
                    "total": _safe_int(md.get("total") or md.get("total_tokens")),
                    "prompt": _safe_int(md.get("prompt") or md.get("prompt_tokens")),
                    "completion": _safe_int(md.get("completion") or md.get("completion_tokens")),
                    "cached": _safe_int(md.get("cached") or md.get("cached_tokens")),
                    "cache_prompt": _safe_int(md.get("cache_prompt") or md.get("prompt") or md.get("prompt_tokens")),
                    "requests": _safe_int(md.get("requests")),
                }
            else:
                models_norm[mn] = {
                    "total": _safe_int(md),
                    "prompt": 0,
                    "completion": 0,
                    "cached": 0,
                    "cache_prompt": 0,
                    "requests": 1,
                }
    elif isinstance(raw_models, list):
        for md in raw_models:
            if isinstance(md, dict):
                mn = str(md.get("model") or md.get("name") or "").strip()
                if not mn:
                    continue
                models_norm[mn] = {
                    "total": _safe_int(md.get("total_tokens") or md.get("total")),
                    "prompt": _safe_int(md.get("prompt_tokens") or md.get("prompt")),
                    "completion": _safe_int(md.get("completion_tokens") or md.get("completion")),
                    "cached": _safe_int(md.get("cached_tokens") or md.get("cached")),
                    "cache_prompt": _safe_int(md.get("cache_prompt") or md.get("prompt_tokens") or md.get("prompt")),
                    "requests": _safe_int(md.get("requests")),
                }
            elif isinstance(md, str) and md.strip():
                models_norm[md.strip()] = {
                    "total": 0,
                    "prompt": 0,
                    "completion": 0,
                    "cached": 0,
                    "cache_prompt": 0,
                    "requests": 1,
                }

    # projects 支持 list 或 dict
    projects_norm: dict[str, dict[str, Any]] = {}
    raw_projects = raw.get("projects")
    proj_iter: list[dict[str, Any]] = []
    if isinstance(raw_projects, list):
        proj_iter = [p for p in raw_projects if isinstance(p, dict)]
    elif isinstance(raw_projects, dict):
        for pk, pv in raw_projects.items():
            if isinstance(pv, dict):
                item = dict(pv)
                item.setdefault("path", pk)
                proj_iter.append(item)

    for p in proj_iter:
        raw_path = str(p.get("path") or p.get("name") or "").strip()
        norm_p, disp_name = normalize_project_path(raw_path)
        if not norm_p:
            continue
        key = norm_p.lower()
        p_dates: set[str] = set()
        for d in p.get("active_dates") or []:
            ds = str(d or "").strip()[:10]
            if ds.startswith(year_prefix):
                p_dates.add(ds)
        entry = projects_norm.setdefault(
            key,
            {
                "name": str(p.get("name") or disp_name),
                "path": norm_p,
                "tokens": 0,
                "messages": 0,
                "sessions": 0,
                "active_dates": set(),
                "active_days_hint": 0,
                "sample_titles": [],
            },
        )
        entry["tokens"] += _safe_int(p.get("tokens") or p.get("total_tokens"))
        entry["messages"] += _safe_int(p.get("messages") or p.get("user_messages"))
        entry["sessions"] += _safe_int(p.get("sessions"))
        entry["active_dates"].update(p_dates)
        entry["active_days_hint"] = max(entry["active_days_hint"], _safe_int(p.get("active_days")))
        for t in p.get("sample_titles") or []:
            ts = str(t or "").strip()
            if ts and ts not in entry["sample_titles"] and len(entry["sample_titles"]) < 8:
                entry["sample_titles"].append(ts[:80])

    # tool_buckets
    tool_buckets = {"read_search": 0, "write_edit": 0, "command_test": 0, "agent_auto": 0, "other": 0}
    raw_tb = raw.get("tool_buckets")
    if isinstance(raw_tb, dict):
        for tk, tv in raw_tb.items():
            cnt = _safe_int(tv)
            if tk in tool_buckets:
                tool_buckets[tk] += cnt
            else:
                tool_buckets[classify_tool_bucket(tk)] += cnt
    if tool_calls > 0 and sum(tool_buckets.values()) == 0:
        tool_buckets["other"] = tool_calls

    # late_night
    late_night_candidate: tuple[int, str, str] | None = None
    ln = raw.get("late_night")
    if isinstance(ln, dict):
        mins = _parse_hhmm(str(ln.get("time") or ""))
        ldate = str(ln.get("date") or "").strip()[:10]
        if mins is not None and mins < 300 and ldate.startswith(year_prefix):
            late_night_candidate = (mins, ldate, str(ln.get("label") or f"在 {display_name} 深夜编码"))

    note = str(raw.get("note") or "").strip()
    data_sources = [str(s) for s in (raw.get("data_sources") or []) if str(s).strip()]

    detected = bool(
        raw.get("detected", True)
        and (
            total_tokens > 0
            or requests > 0
            or user_messages > 0
            or sessions > 0
            or tool_calls > 0
            or bool(active_dates)
            or bool(note)
        )
    )

    return {
        "agent_id": agent_id,
        "display_name": display_name,
        "role": role,
        "color": color,
        "abbr": abbr,
        "is_home_base": is_home,
        "detected": detected,
        "accuracy": accuracy,
        "exact_input_tokens": exact_in,
        "exact_output_tokens": exact_out,
        "exact_cached_tokens": exact_cached,
        "exact_cache_prompt_tokens": exact_cache_prompt,
        "exact_total_tokens": exact_total,
        "estimated_tokens": est_total,
        "total_tokens": total_tokens,
        "requests": requests,
        "user_messages": user_messages,
        "sessions": sessions,
        "tool_calls": tool_calls,
        "tool_success": tool_success,
        "subagent_runs": subagent_runs,
        "automation_runs": automation_runs,
        "daily": daily_norm,
        "active_dates": active_dates,
        "hourly": hourly,
        "models": models_norm,
        "projects": projects_norm,
        "tool_buckets": tool_buckets,
        "late_night_candidate": late_night_candidate,
        "note": note,
        "data_sources": data_sources,
    }


def _agent_stats_from_obj(a: AgentStats, year: int) -> dict[str, Any]:
    """把内置 AgentStats（如星瑶Code 精确主库采集）转换为统一结构。"""
    raw = {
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
        "hourly": a.hourly,
        "models": a.models,
        "projects": [
            {
                "name": p["name"],
                "path": p["path"],
                "tokens": p["tokens"],
                "messages": p["messages"],
                "sessions": p["sessions"],
                "active_dates": sorted(p["active_dates"]),
                "sample_titles": p["sample_titles"],
            }
            for p in a.projects.values()
        ],
        "tool_buckets": a.tool_buckets,
        "note": "读取自星瑶Code 本地 SQLite（token_usage / messages / harness_events），与设置页口径一致",
    }
    if a.late_night_candidate is not None:
        mins, ldate, llabel = a.late_night_candidate
        raw["late_night"] = {
            "time": f"{mins // 60:02d}:{mins % 60:02d}",
            "date": ldate,
            "label": llabel,
        }
    return _agent_stats_from_dict(raw, year, 0)


def build_annual_stats(
    *,
    year: int,
    scope: str = "all",
    agent_dicts: list[dict[str, Any]] | None = None,
    include_xingyao: bool = False,
    home: Path | None = None,
    today: datetime.date | None = None,
    xingyao_dirs: list[Path] | None = None,
    discovery: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """合并全部单 Agent 统计并执行完整性校验，返回 (stats_dict, warnings)。"""
    now_date = today or datetime.date.today()
    target_year = int(year)
    norm_scope = "all" if str(scope or "").strip().lower() in ("all", "full", "all-agents") else "xingyao-only"

    normalized_by_id: dict[str, dict[str, Any]] = {}

    if include_xingyao:
        base_home = Path(home) if home is not None else Path.home()
        xy = collect_xingyao(base_home, target_year, data_dirs=xingyao_dirs)
        if xy.detected:
            normalized_by_id[xy.agent_id] = _agent_stats_from_obj(xy, target_year)

    for idx, raw in enumerate(agent_dicts or []):
        if not isinstance(raw, dict):
            continue
        item = _agent_stats_from_dict(raw, target_year, idx)
        # AI 显式提供的同 agent_id JSON 覆盖默认底稿
        normalized_by_id[item["agent_id"]] = item

    active_agents = [a for a in normalized_by_id.values() if a["detected"]]

    # 全局汇总
    exact_input = sum(a["exact_input_tokens"] for a in active_agents)
    exact_output = sum(a["exact_output_tokens"] for a in active_agents)
    exact_cached = sum(a["exact_cached_tokens"] for a in active_agents)
    exact_cache_prompt = sum(a["exact_cache_prompt_tokens"] for a in active_agents)
    exact_total = sum(a["exact_total_tokens"] for a in active_agents)
    estimated_total = sum(a["estimated_tokens"] for a in active_agents)
    grand_total = exact_total + estimated_total

    total_requests = sum(a["requests"] for a in active_agents)
    total_user_msgs = sum(a["user_messages"] for a in active_agents)
    total_sessions = sum(a["sessions"] for a in active_agents)
    total_tool_calls = sum(a["tool_calls"] for a in active_agents)
    total_tool_success = sum(a["tool_success"] for a in active_agents)
    total_subagents = sum(a["subagent_runs"] for a in active_agents)
    total_automations = sum(a["automation_runs"] for a in active_agents)

    daily_merged: dict[str, dict[str, Any]] = {}
    hourly_merged = [0] * 24
    all_active_dates: set[str] = set()
    best_late: tuple[int, str, str] | None = None

    for a in active_agents:
        all_active_dates.update(a["active_dates"])
        if a["late_night_candidate"] is not None:
            if best_late is None or a["late_night_candidate"][0] > best_late[0]:
                best_late = a["late_night_candidate"]
        for h in range(24):
            hourly_merged[h] += a["hourly"][h]
        for ds, bucket in a["daily"].items():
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
            m["agents"].add(a["display_name"])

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

    # 合并项目
    proj_merged: dict[str, dict[str, Any]] = {}
    for a in active_agents:
        for pkey, pdata in a["projects"].items():
            pm = proj_merged.setdefault(
                pkey,
                {
                    "name": pdata["name"],
                    "path": pdata["path"],
                    "tokens": 0,
                    "messages": 0,
                    "sessions": 0,
                    "active_dates": set(),
                    "active_days_hint": 0,
                    "agents": set(),
                    "sample_titles": [],
                },
            )
            pm["tokens"] += pdata["tokens"]
            pm["messages"] += pdata["messages"]
            pm["sessions"] += pdata["sessions"]
            pm["active_dates"].update(pdata["active_dates"])
            pm["active_days_hint"] = max(pm["active_days_hint"], pdata["active_days_hint"])
            pm["agents"].add(a["display_name"])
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
            "active_days": max(len(v["active_dates"]), v["active_days_hint"]),
            "agents": sorted(v["agents"]),
            "sample_titles": v["sample_titles"],
        }
        for v in proj_merged.values()
    ]
    projects_list.sort(key=lambda x: (-x["tokens"], -x["messages"], -x["active_days"], x["name"]))

    # 合并模型
    models_merged: dict[str, dict[str, int]] = {}
    for a in active_agents:
        for mname, md in a["models"].items():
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
        for k, v in a["tool_buckets"].items():
            tool_buckets[k] = tool_buckets.get(k, 0) + v

    agents_out = []
    for a in active_agents:
        a_dates = sorted(a["active_dates"])
        hit_rate = (
            round(a["exact_cached_tokens"] / a["exact_cache_prompt_tokens"] * 100, 1)
            if a["exact_cache_prompt_tokens"] > 0
            else None
        )
        top_models = sorted(a["models"].items(), key=lambda kv: (-kv[1]["total"], -kv[1]["requests"]))[:3]
        share_pct = round(a["total_tokens"] / grand_total * 100, 1) if grand_total > 0 else 0.0
        agents_out.append(
            {
                "agent_id": a["agent_id"],
                "display_name": a["display_name"],
                "role": a["role"],
                "color": a["color"],
                "abbr": a["abbr"],
                "is_home_base": a["is_home_base"],
                "accuracy": a["accuracy"],
                "total_tokens": a["total_tokens"],
                "exact_total_tokens": a["exact_total_tokens"],
                "exact_input_tokens": a["exact_input_tokens"],
                "exact_output_tokens": a["exact_output_tokens"],
                "exact_cached_tokens": a["exact_cached_tokens"],
                "estimated_tokens": a["estimated_tokens"],
                "cache_hit_rate": hit_rate,
                "share_pct": share_pct,
                "requests": a["requests"],
                "user_messages": a["user_messages"],
                "sessions": a["sessions"],
                "tool_calls": a["tool_calls"],
                "tool_success": a["tool_success"],
                "subagent_runs": a["subagent_runs"],
                "automation_runs": a["automation_runs"],
                "active_days": len(a_dates),
                "first_date": a_dates[0] if a_dates else "",
                "last_date": a_dates[-1] if a_dates else "",
                "top_models": [m for m, _ in top_models],
                "note": a["note"],
                "data_sources": a["data_sources"],
            }
        )
    agents_out.sort(key=lambda x: (-x["total_tokens"], -x["user_messages"], not x["is_home_base"]))

    # 构造 scanned_registry 并对照 discovery.json 做遗漏告警
    scanned_registry: list[dict[str, Any]] = []
    seen_reg_ids: set[str] = set()
    warnings: list[str] = []

    for a in agents_out:
        seen_reg_ids.add(a["agent_id"])
        scanned_registry.append(
            {
                "agent_id": a["agent_id"],
                "display_name": a["display_name"],
                "detected": True,
                "accuracy": a["accuracy"],
                "scope_included": True,
            }
        )

    if isinstance(discovery, dict):
        for kf in discovery.get("known_agents_found") or []:
            aid = str(kf.get("agent_id") or "")
            dname = str(kf.get("display_name") or aid)
            if aid and aid not in seen_reg_ids:
                seen_reg_ids.add(aid)
                scanned_registry.append(
                    {
                        "agent_id": aid,
                        "display_name": dname,
                        "detected": False,
                        "accuracy": "uncounted",
                        "scope_included": norm_scope == "all",
                    }
                )
                if norm_scope == "all" and (
                    float(kf.get("year_mb") or 0) >= 1.0 or int(kf.get("year_file_count") or 0) >= 5
                ):
                    warnings.append(
                        f"磁盘发现 {dname} ({aid}) 有 {kf.get('year_file_count')} 个本年活跃文件"
                        f"（{kf.get('year_mb')} MB），但尚未出现在 --agents-dir 统计结果中！请 AI 核查后补录或写入 note 说明。"
                    )
        for miss_name in discovery.get("known_agents_missing") or []:
            scanned_registry.append(
                {
                    "agent_id": str(miss_name).lower().replace(" ", "_"),
                    "display_name": str(miss_name),
                    "detected": False,
                    "accuracy": "not_installed",
                    "scope_included": norm_scope == "all",
                }
            )

    late_night_out = None
    if best_late is not None:
        mins, ldate, llabel = best_late
        late_night_out = {
            "time": f"{mins // 60:02d}:{mins % 60:02d}",
            "date": ldate,
            "label": llabel,
        }

    stats_out = {
        "meta": {
            "year": target_year,
            "scope": norm_scope,
            "collection_mode": "ai_investigated",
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
    }
    return stats_out, warnings


def _load_agent_jsons(agents_dir: Path | None, agent_files: list[str]) -> list[dict[str, Any]]:
    loaded: list[dict[str, Any]] = []
    paths: list[Path] = []
    if agents_dir and agents_dir.is_dir():
        paths.extend(sorted(agents_dir.glob("*.json")))
    for fp in agent_files:
        p = Path(fp)
        if p.is_file():
            paths.append(p)
    for p in paths:
        try:
            obj = json.loads(p.read_text(encoding="utf-8"))
        except Exception as exc:
            print(f"[WARN] 无法解析 Agent JSON {p}: {exc}", file=sys.stderr)
            continue
        if isinstance(obj, dict):
            loaded.append(obj)
        elif isinstance(obj, list):
            loaded.extend(x for x in obj if isinstance(x, dict))
    return loaded


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
    parser = argparse.ArgumentParser(
        description="合并 AI 实测的各 Agent JSON（及可选星瑶主库采集）为 annual_stats.json。"
    )
    parser.add_argument("--year", type=int, default=datetime.date.today().year, help="目标年份")
    parser.add_argument(
        "--scope",
        choices=("xingyao-only", "all"),
        default="all",
        help="统计范围标记",
    )
    parser.add_argument(
        "--include-xingyao",
        action="store_true",
        help="自动附带星瑶Code 官方精确主库采集结果（若 --agents-dir 内已有 xingyao_code.json 则以后者为准）",
    )
    parser.add_argument("--agents-dir", default="", help="存放 AI 统计产出的单 Agent JSON 目录")
    parser.add_argument("--agent-file", action="append", default=[], help="可多次指定单个 Agent JSON 文件")
    parser.add_argument("--discovery", default="", help="可选：discover_agents.py 产出的 discovery.json，用于遗漏自检")
    parser.add_argument("--out", required=True, help="输出合并后的 annual_stats.json 路径")
    args = parser.parse_args(argv)

    agents_dir = Path(args.agents_dir) if args.agents_dir else None
    agent_dicts = _load_agent_jsons(agents_dir, args.agent_file)

    discovery_data = None
    if args.discovery and Path(args.discovery).is_file():
        try:
            discovery_data = json.loads(Path(args.discovery).read_text(encoding="utf-8"))
        except Exception:
            discovery_data = None

    result, warnings = build_annual_stats(
        year=args.year,
        scope=args.scope,
        agent_dicts=agent_dicts,
        include_xingyao=args.include_xingyao,
        discovery=discovery_data,
    )

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    ov = result["overview"]
    meta = result["meta"]
    print(
        f"[OK] 已合并 {meta['year']} 年统计（scope={meta['scope']}）："
        f"共纳入 {ov['detected_agent_count']} 款 Agent，"
        f"总 Token={ov['total_tokens']:,}（精确={ov['exact_total_tokens']:,}，估算={ov['estimated_tokens']:,}），"
        f"活跃 {meta['active_days']} 天，项目 {ov['total_projects']} 个 -> {out_path}"
    )
    for a in result["agents"]:
        note_str = f" | 备注：{a['note']}" if a.get("note") else ""
        print(
            f"  - {a['display_name']} [{a['accuracy']}]: "
            f"Token={a['total_tokens']:,} ({a['share_pct']}%), "
            f"请求={a['requests']:,}, 发言={a['user_messages']:,}, 活跃={a['active_days']}天{note_str}"
        )
    if warnings:
        print("  [遗漏自检告警]")
        for w in warnings:
            print(f"  ⚠️ {w}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

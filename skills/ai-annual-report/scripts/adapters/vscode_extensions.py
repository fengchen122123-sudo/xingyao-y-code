# -*- coding: utf-8 -*-
"""IDE 代理插件适配器：Cline / Roo Code / Kilo Code / Continue / 通义灵码。"""

from __future__ import annotations

import json
from pathlib import Path

from .common import (
    AgentStats,
    appdata_dir,
    date_in_year,
    estimate_tokens_from_text,
    parse_timestamp_to_local_dt,
    safe_read_json,
)

_IDE_ROOTS = ("Code", "Cursor", "Windsurf", "Trae", "Kiro", "Qoder", "VSCodium")


def _collect_cline_family(
    home: Path,
    year: int,
    *,
    agent_id: str,
    display_name: str,
    role: str,
    color: str,
    abbr: str,
    ext_id: str,
) -> AgentStats:
    stats = AgentStats(
        agent_id=agent_id,
        display_name=display_name,
        role=role,
        color=color,
        abbr=abbr,
    )
    app = appdata_dir(home)
    seen_tasks: set[str] = set()

    for ide_name in _IDE_ROOTS:
        tasks_dir = app / ide_name / "User" / "globalStorage" / ext_id / "tasks"
        if not tasks_dir.is_dir():
            continue
        for task_dir in tasks_dir.iterdir():
            if not task_dir.is_dir() or task_dir.name in seen_tasks:
                continue
            ui_file = task_dir / "ui_messages.json"
            if not ui_file.is_file():
                continue
            messages = safe_read_json(ui_file)
            if not isinstance(messages, list):
                continue

            task_in_year = False
            for m in messages:
                if not isinstance(m, dict):
                    continue
                dt = parse_timestamp_to_local_dt(m.get("ts"))
                if not date_in_year(dt, year):
                    continue
                task_in_year = True
                stats.detected = True

                say = str(m.get("say") or "")
                ask = str(m.get("ask") or "")
                if say == "user_feedback" or ask == "followup":
                    stats.user_messages += 1
                    stats.add_daily(dt, messages=1)
                elif say == "api_req_started":
                    raw_text = m.get("text")
                    req_info = None
                    if isinstance(raw_text, str) and raw_text.strip().startswith("{"):
                        try:
                            req_info = json.loads(raw_text)
                        except Exception:
                            req_info = None
                    if isinstance(req_info, dict):
                        inp = max(0, int(req_info.get("tokensIn") or 0))
                        out = max(0, int(req_info.get("tokensOut") or 0))
                        cw = max(0, int(req_info.get("cacheWrites") or 0))
                        cr = max(0, int(req_info.get("cacheReads") or 0))
                        prompt = inp + cw + cr
                        total = prompt + out
                        if total > 0:
                            stats.exact_input_tokens += prompt
                            stats.exact_output_tokens += out
                            stats.exact_cached_tokens += cr
                            stats.exact_cache_prompt_tokens += prompt if cr > 0 else 0
                            stats.exact_total_tokens += total
                            stats.requests += 1
                            stats.add_daily(dt, exact_tokens=total, requests=1)
                            stats.add_model(
                                str(req_info.get("model") or display_name.lower()),
                                total=total,
                                prompt=prompt,
                                completion=out,
                                cached=cr,
                                cache_prompt=prompt if cr > 0 else 0,
                                requests=1,
                            )
                elif ask == "tool" or say == "tool":
                    stats.add_tool("tool", ok=True)
                    stats.add_daily(dt, tools=1)

            if task_in_year:
                seen_tasks.add(task_dir.name)
                stats.sessions += 1

    return stats


def collect_cline(home: Path, year: int) -> AgentStats:
    return _collect_cline_family(
        home,
        year,
        agent_id="cline",
        display_name="Cline",
        role="VS Code 自主编码代理插件",
        color="#9c6b30",
        abbr="CL",
        ext_id="saoudrizwan.claude-dev",
    )


def collect_roo_code(home: Path, year: int) -> AgentStats:
    return _collect_cline_family(
        home,
        year,
        agent_id="roo_code",
        display_name="Roo Code",
        role="多角色自主编程插件",
        color="#b85d3b",
        abbr="RC",
        ext_id="rooveterinaryinc.roo-cline",
    )


def collect_kilo_code(home: Path, year: int) -> AgentStats:
    return _collect_cline_family(
        home,
        year,
        agent_id="kilo_code",
        display_name="Kilo Code",
        role="IDE 代理插件",
        color="#a36f28",
        abbr="KC",
        ext_id="kilocode.kilo-code",
    )


def collect_continue_dev(home: Path, year: int) -> AgentStats:
    """采集 Continue.dev（~/.continue/sessions/*.json）。"""
    stats = AgentStats(
        agent_id="continue_dev",
        display_name="Continue",
        role="开源 IDE AI 助手",
        color="#5e7c6d",
        abbr="CT",
    )

    sess_dir = home / ".continue" / "sessions"
    if not sess_dir.is_dir():
        return stats

    for sf in sess_dir.glob("*.json"):
        if sf.name == "sessions.json":
            continue
        data = safe_read_json(sf)
        if not isinstance(data, dict):
            continue
        dt = parse_timestamp_to_local_dt(data.get("dateCreated") or sf.stat().st_mtime)
        if not date_in_year(dt, year):
            continue
        history = data.get("history")
        if not isinstance(history, list) or not history:
            continue

        stats.detected = True
        stats.sessions += 1
        ws = str(data.get("workspaceDirectory") or "")
        title = str(data.get("title") or "")
        sess_est = 0
        sess_msgs = 0

        for item in history:
            if not isinstance(item, dict):
                continue
            msg = item.get("message") if isinstance(item.get("message"), dict) else item
            role = str(msg.get("role") or "").lower()
            content = msg.get("content")
            txt = content if isinstance(content, str) else str(content or "")
            est = estimate_tokens_from_text(txt)
            stats.estimated_tokens += est
            sess_est += est
            if role == "user":
                stats.user_messages += 1
                sess_msgs += 1
                stats.add_daily(dt, est_tokens=est, messages=1)
            else:
                stats.requests += 1
                stats.add_daily(dt, est_tokens=est, requests=1)

        if ws:
            stats.add_project(ws, tokens=sess_est, messages=sess_msgs, sessions=1, dt=dt, sample_title=title)

    return stats


def collect_tongyi_lingma(home: Path, year: int) -> AgentStats:
    """采集通义灵码（~/.lingma/ 或 IDE globalStorage/alibabacloud.tongyi-lingma）。"""
    stats = AgentStats(
        agent_id="tongyi_lingma",
        display_name="通义灵码",
        role="阿里云 AI 编程插件",
        color="#4f6ca8",
        abbr="LM",
    )

    roots = [home / ".lingma"]
    app = appdata_dir(home)
    for ide in ("Code", "Cursor"):
        roots.append(app / ide / "User" / "globalStorage" / "alibabacloud.tongyi-lingma")

    for r in roots:
        if not r.is_dir():
            continue
        for jf in r.rglob("*.json"):
            if "chat" not in jf.as_posix().lower() and "session" not in jf.as_posix().lower():
                continue
            dt = parse_timestamp_to_local_dt(jf.stat().st_mtime)
            if not date_in_year(dt, year):
                continue
            data = safe_read_json(jf)
            if not isinstance(data, (dict, list)):
                continue
            stats.detected = True
            stats.sessions += 1
            est = estimate_tokens_from_text(json.dumps(data, ensure_ascii=False)[:100000])
            stats.estimated_tokens += est
            stats.user_messages += 1
            stats.add_daily(dt, est_tokens=est, messages=1)

    return stats

# -*- coding: utf-8 -*-
"""Google Antigravity 与 Gemini CLI 适配器（高速精准版）。"""

from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import unquote

from .common import (
    AgentStats,
    date_in_year,
    estimate_tokens_from_text,
    iter_jsonl,
    open_sqlite_readonly,
    parse_timestamp_to_local_dt,
    safe_read_json,
)

_MODEL_CHANGE_RE = re.compile(r"Model Selection`?\s+from\s+.*?\s+to\s+([^\n.]+)", re.IGNORECASE)
_WORKSPACE_RE = re.compile(r"Active Workspaces:\s*\n-\s*([^\n]+)", re.IGNORECASE)


def collect_antigravity(home: Path, year: int) -> AgentStats:
    """采集 Google Antigravity（优先 transcript_full.jsonl + conversation_summaries.db，按 step_index 去重）。"""
    stats = AgentStats(
        agent_id="antigravity",
        display_name="Antigravity",
        role="Google Agentic AI 工作台",
        color="#3b82c4",
        abbr="AG",
    )

    gemini_root = home / ".gemini"
    if not gemini_root.is_dir():
        return stats

    # 发现所有含 brain/ 的子工作台（通常为 ~/.gemini/antigravity）
    ag_roots: list[Path] = []
    for entry in gemini_root.iterdir():
        if entry.is_dir() and (entry / "brain").is_dir():
            ag_roots.append(entry)

    if not ag_roots:
        return stats

    seen_steps: set[tuple[str, object]] = set()
    convs_parsed = 0

    for ag_root in ag_roots:
        # 读取 conversation_summaries.db 补充工作区路径、标题与子代理深度
        conv_meta: dict[str, dict[str, str]] = {}
        summary_db = ag_root / "conversation_summaries.db"
        if summary_db.is_file():
            with open_sqlite_readonly(summary_db) as conn:
                if conn is not None:
                    try:
                        cols = {r[1] for r in conn.execute("PRAGMA table_info(conversation_summaries)").fetchall()}
                        if "conversation_id" in cols:
                            sel_title = "title" if "title" in cols else "''"
                            sel_ws = "workspace_uris" if "workspace_uris" in cols else "''"
                            sel_depth = "nesting_depth" if "nesting_depth" in cols else "0"
                            for cid, title, ws_raw, depth in conn.execute(
                                f"SELECT conversation_id, {sel_title}, {sel_ws}, {sel_depth} FROM conversation_summaries"
                            ).fetchall():
                                ws_path = ""
                                if ws_raw:
                                    try:
                                        arr = json.loads(ws_raw)
                                        if isinstance(arr, list) and arr:
                                            ws_path = unquote(str(arr[0]))
                                    except Exception:
                                        ws_path = str(ws_raw)
                                conv_meta[str(cid)] = {
                                    "title": str(title or "").strip(),
                                    "ws": ws_path,
                                    "depth": str(depth or 0),
                                }
                    except Exception:
                        pass

        brain_dir = ag_root / "brain"
        for conv_dir in brain_dir.iterdir():
            if not conv_dir.is_dir():
                continue
            logs_dir = conv_dir / ".system_generated" / "logs"
            # 优先使用 transcript_full.jsonl（与 transcript.jsonl 为同内容，绝不双计）
            transcript = logs_dir / "transcript_full.jsonl"
            if not transcript.is_file():
                transcript = logs_dir / "transcript.jsonl"
            if not transcript.is_file():
                continue

            cid = conv_dir.name
            meta = conv_meta.get(cid, {})
            current_model = "Gemini"
            conv_in_year = False
            conv_tokens = 0
            conv_msgs = 0
            conv_first_dt = None
            conv_title = meta.get("title", "")
            conv_workspace = meta.get("ws", "")

            for line_no, step in enumerate(iter_jsonl(transcript, max_bytes=200 * 1024 * 1024)):
                stype = str(step.get("type") or "")
                dt = parse_timestamp_to_local_dt(step.get("created_at") or step.get("timestamp"))

                if stype == "USER_INPUT":
                    content = str(step.get("content") or "")
                    m_mod = _MODEL_CHANGE_RE.search(content)
                    if m_mod:
                        current_model = m_mod.group(1).strip()
                    if not conv_workspace:
                        m_ws = _WORKSPACE_RE.search(content)
                        if m_ws:
                            conv_workspace = m_ws.group(1).strip()
                    is_explicit = step.get("source") in (None, "", "USER_EXPLICIT")
                    if is_explicit and date_in_year(dt, year):
                        conv_in_year = True
                        stats.detected = True
                        stats.user_messages += 1
                        conv_msgs += 1
                        if conv_first_dt is None or (dt and dt < conv_first_dt):
                            conv_first_dt = dt
                        stats.add_daily(dt, messages=1)
                        if not conv_title:
                            m_req = re.search(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", content, re.S)
                            raw_t = (m_req.group(1) if m_req else content).strip()
                            if raw_t:
                                conv_title = raw_t.splitlines()[0][:60]
                    continue

                if not date_in_year(dt, year):
                    continue

                # 1. 新版 PLANNER_RESPONSE 内嵌 tool_calls 数组
                tcs = step.get("tool_calls")
                if isinstance(tcs, list) and tcs:
                    stats.detected = True
                    conv_in_year = True
                    for tc in tcs:
                        if isinstance(tc, dict):
                            tname = str(tc.get("name") or tc.get("tool_name") or "tool")
                            stats.add_tool(tname, ok=True)
                            if "subagent" in tname.lower():
                                stats.subagent_runs += 1
                    stats.add_daily(dt, tools=len(tcs))
                elif stype in ("TOOL_CALL", "FUNCTION_CALL") or step.get("tool_name"):
                    stats.detected = True
                    conv_in_year = True
                    tname = str(step.get("tool_name") or step.get("name") or "tool")
                    stats.add_tool(tname, ok=True)
                    stats.add_daily(dt, tools=1)

                has_usage = (
                    step.get("input_tokens") is not None
                    or step.get("output_tokens") is not None
                    or step.get("cache_read_tokens") is not None
                )
                if not has_usage:
                    continue

                sidx = step.get("step_index")
                dedup_key = (cid, sidx if sidx is not None else f"line:{line_no}")
                if dedup_key in seen_steps:
                    continue
                seen_steps.add(dedup_key)

                conv_in_year = True
                stats.detected = True
                if conv_first_dt is None or (dt and dt < conv_first_dt):
                    conv_first_dt = dt

                if step.get("model"):
                    current_model = str(step["model"])

                uncached = max(0, int(step.get("input_tokens") or 0))
                cached = max(0, int(step.get("cache_read_tokens") or 0))
                prompt = uncached + cached
                completion = max(0, int(step.get("output_tokens") or 0))
                total = prompt + completion
                if total > 0:
                    stats.exact_input_tokens += prompt
                    stats.exact_output_tokens += completion
                    stats.exact_cached_tokens += cached
                    stats.exact_cache_prompt_tokens += prompt
                    stats.exact_total_tokens += total
                    stats.requests += 1
                    conv_tokens += total
                    stats.add_model(
                        current_model,
                        total=total,
                        prompt=prompt,
                        completion=completion,
                        cached=cached,
                        cache_prompt=prompt,
                        requests=1,
                    )
                    stats.add_daily(
                        dt,
                        exact_tokens=total,
                        requests=1,
                        context_label=f"在 Antigravity 使用 {current_model}",
                    )

            if conv_in_year:
                convs_parsed += 1
                stats.sessions += 1
                if meta.get("depth") not in ("", "0"):
                    stats.subagent_runs += 1
                if conv_workspace:
                    stats.add_project(
                        conv_workspace,
                        tokens=conv_tokens,
                        messages=conv_msgs,
                        sessions=1,
                        dt=conv_first_dt,
                        sample_title=conv_title,
                    )

    if stats.detected:
        stats.notes.append(f"读取 ~/.gemini/antigravity/brain/* transcript_full.jsonl（{convs_parsed} 场会话，按 step_index 去重）")

    return stats


def collect_gemini_cli(home: Path, year: int) -> AgentStats:
    """采集 Google Gemini CLI（严格限于 ~/.gemini/tmp/*/chats/*.json 与 logs.json，绝不与 Antigravity 重叠）。"""
    stats = AgentStats(
        agent_id="gemini_cli",
        display_name="Gemini CLI",
        role="Google 终端 AI 编程代理",
        color="#2d72b8",
        abbr="GM",
    )

    tmp_root = home / ".gemini" / "tmp"
    if not tmp_root.is_dir():
        return stats

    for proj_dir in tmp_root.iterdir():
        if not proj_dir.is_dir():
            continue
        proj_root_file = proj_dir / ".project_root"
        proj_path = ""
        if proj_root_file.is_file():
            try:
                proj_path = proj_root_file.read_text(encoding="utf-8", errors="ignore").strip()
            except OSError:
                proj_path = ""

        chats_dir = proj_dir / "chats"
        if chats_dir.is_dir():
            for cf in chats_dir.glob("*.json"):
                data = safe_read_json(cf)
                if not isinstance(data, dict):
                    continue
                messages = data.get("messages")
                if not isinstance(messages, list):
                    continue

                session_in_year = False
                session_tokens = 0
                session_msgs = 0
                session_first_dt = None
                first_title = ""

                for m in messages:
                    if not isinstance(m, dict):
                        continue
                    dt = parse_timestamp_to_local_dt(
                        m.get("timestamp") or data.get("startTime") or data.get("lastUpdated")
                    )
                    if not date_in_year(dt, year):
                        continue
                    session_in_year = True
                    stats.detected = True
                    if session_first_dt is None or (dt and dt < session_first_dt):
                        session_first_dt = dt

                    mtype = str(m.get("type") or m.get("role") or "").lower()
                    content = m.get("content")
                    text_str = content if isinstance(content, str) else str(content or "")
                    if mtype == "user":
                        stats.user_messages += 1
                        session_msgs += 1
                        stats.add_daily(dt, messages=1)
                        if not first_title and text_str.strip():
                            first_title = text_str.strip().splitlines()[0][:60]

                    tok_obj = m.get("tokens") if isinstance(m.get("tokens"), dict) else None
                    if tok_obj:
                        inp = max(0, int(tok_obj.get("input") or tok_obj.get("prompt") or 0))
                        out = max(0, int(tok_obj.get("output") or tok_obj.get("candidates") or 0))
                        cached = max(0, int(tok_obj.get("cached") or 0))
                        tot = max(0, int(tok_obj.get("total") or 0)) or (inp + out)
                        if tot > 0:
                            stats.exact_input_tokens += inp
                            stats.exact_output_tokens += out
                            stats.exact_cached_tokens += cached
                            stats.exact_cache_prompt_tokens += inp if cached > 0 else 0
                            stats.exact_total_tokens += tot
                            stats.requests += 1
                            session_tokens += tot
                            model = str(m.get("model") or "gemini-cli")
                            stats.add_model(
                                model,
                                total=tot,
                                prompt=inp,
                                completion=out,
                                cached=cached,
                                cache_prompt=inp if cached > 0 else 0,
                                requests=1,
                            )
                            stats.add_daily(dt, exact_tokens=tot, requests=1)
                    elif text_str.strip():
                        est = estimate_tokens_from_text(text_str)
                        stats.estimated_tokens += est
                        session_tokens += est
                        stats.add_daily(dt, est_tokens=est)

                    tcalls = m.get("toolCalls")
                    if isinstance(tcalls, list):
                        for tc in tcalls:
                            if isinstance(tc, dict):
                                stats.add_tool(str(tc.get("name") or "tool"), ok=True)
                                stats.add_daily(dt, tools=1)

                if session_in_year:
                    stats.sessions += 1
                    if proj_path:
                        stats.add_project(
                            proj_path,
                            tokens=session_tokens,
                            messages=session_msgs,
                            sessions=1,
                            dt=session_first_dt,
                            sample_title=first_title,
                        )

        # 若无 chats/*.json，但有 logs.json（仅有用户历史记录，无 Token）
        logs_json = proj_dir / "logs.json"
        if stats.total_tokens == 0 and logs_json.is_file():
            ldata = safe_read_json(logs_json)
            if isinstance(ldata, list):
                sids: set[str] = set()
                for item in ldata:
                    if not isinstance(item, dict):
                        continue
                    dt = parse_timestamp_to_local_dt(item.get("timestamp"))
                    if not date_in_year(dt, year):
                        continue
                    stats.detected = True
                    stats.user_messages += 1
                    stats.add_daily(dt, messages=1)
                    if item.get("sessionId"):
                        sids.add(str(item["sessionId"]))
                if sids:
                    stats.sessions += len(sids)

    if stats.detected and stats.total_tokens == 0:
        stats.notes.append("仅 ~/.gemini/tmp/*/logs.json 有少量用户发言元数据，无 Token 记录（已排除 Antigravity 目录防重复）")

    return stats

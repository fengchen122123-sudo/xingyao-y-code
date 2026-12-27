# -*- coding: utf-8 -*-
"""Claude Code 适配器：扫描 ~/.claude/projects/**/*.jsonl 与 history.jsonl / stats-cache.json。"""

from __future__ import annotations

from pathlib import Path

from .common import (
    AgentStats,
    date_in_year,
    iter_jsonl,
    parse_timestamp_to_local_dt,
    safe_read_json,
)


def collect_claude_code(home: Path, year: int) -> AgentStats:
    stats = AgentStats(
        agent_id="claude_code",
        display_name="Claude Code",
        role="Anthropic 终端 AI 编程代理",
        color="#1f6494",
        abbr="CC",
    )

    root = home / ".claude"
    if not root.is_dir():
        return stats

    projects_dir = root / "projects"
    jsonl_files = list(projects_dir.rglob("*.jsonl")) if projects_dir.is_dir() else []
    history_file = root / "history.jsonl"
    stats_cache = root / "stats-cache.json"

    if not jsonl_files and not history_file.is_file() and not stats_cache.is_file():
        return stats

    seen_request_ids: set[str] = set()
    counted_sessions: set[str] = set()

    for jf in jsonl_files:
        session_id = jf.stem
        session_in_year = False
        session_cwd = ""
        session_msgs = 0
        session_tokens = 0
        session_first_dt = None
        first_user_preview = ""

        for obj in iter_jsonl(jf):
            if not session_cwd and obj.get("cwd"):
                session_cwd = str(obj.get("cwd"))
            dt = parse_timestamp_to_local_dt(obj.get("timestamp"))
            if not date_in_year(dt, year):
                continue

            session_in_year = True
            if session_first_dt is None or (dt and dt < session_first_dt):
                session_first_dt = dt
            stats.detected = True

            rec_type = str(obj.get("type") or "").lower()
            msg = obj.get("message") if isinstance(obj.get("message"), dict) else {}
            role = str(msg.get("role") or rec_type).lower()

            if role == "user" and not obj.get("isMeta"):
                # 排除 tool_result 回传，只计真实用户发言
                content = msg.get("content")
                is_tool_result = isinstance(content, list) and all(
                    isinstance(b, dict) and b.get("type") == "tool_result" for b in content
                )
                if not is_tool_result:
                    stats.user_messages += 1
                    session_msgs += 1
                    stats.add_daily(dt, messages=1)
                    if not first_user_preview:
                        if isinstance(content, str):
                            first_user_preview = content.strip().splitlines()[0][:60]
                        elif isinstance(content, list):
                            for b in content:
                                if isinstance(b, dict) and b.get("type") == "text" and b.get("text"):
                                    first_user_preview = str(b["text"]).strip().splitlines()[0][:60]
                                    break

            if role == "assistant":
                content = msg.get("content")
                if isinstance(content, list):
                    for block in content:
                        if isinstance(block, dict) and block.get("type") == "tool_use":
                            tname = str(block.get("name") or "")
                            stats.add_tool(tname, ok=True)
                            if tname.lower() in ("task", "agent", "subagent"):
                                stats.subagent_runs += 1
                            stats.add_daily(dt, tools=1)

                usage = msg.get("usage") if isinstance(msg.get("usage"), dict) else None
                if usage:
                    req_id = str(obj.get("requestId") or msg.get("id") or obj.get("uuid") or "")
                    if req_id and req_id in seen_request_ids:
                        continue
                    if req_id:
                        seen_request_ids.add(req_id)

                    inp = max(0, int(usage.get("input_tokens") or 0))
                    out = max(0, int(usage.get("output_tokens") or 0))
                    cache_read = max(0, int(usage.get("cache_read_input_tokens") or 0))
                    cache_create = max(0, int(usage.get("cache_creation_input_tokens") or 0))
                    prompt_total = inp + cache_read + cache_create
                    total = prompt_total + out
                    if total > 0:
                        stats.exact_input_tokens += prompt_total
                        stats.exact_output_tokens += out
                        stats.exact_cached_tokens += cache_read
                        stats.exact_cache_prompt_tokens += prompt_total
                        stats.exact_total_tokens += total
                        stats.requests += 1
                        session_tokens += total

                        model = str(msg.get("model") or "claude")
                        stats.add_model(
                            model,
                            total=total,
                            prompt=prompt_total,
                            completion=out,
                            cached=cache_read,
                            cache_prompt=prompt_total,
                            requests=1,
                        )
                        stats.add_daily(
                            dt,
                            exact_tokens=total,
                            requests=1,
                            context_label=f"在 Claude Code 使用 {model}",
                        )

        if session_in_year and session_id not in counted_sessions:
            counted_sessions.add(session_id)
            stats.sessions += 1
            if session_cwd:
                stats.add_project(
                    session_cwd,
                    tokens=session_tokens,
                    messages=session_msgs,
                    sessions=1,
                    dt=session_first_dt,
                    sample_title=first_user_preview,
                )

    # 若无 projects jsonl，但存在 stats-cache.json 或 history.jsonl 则兜底补录
    if stats.total_tokens == 0 and stats_cache.is_file():
        cache_data = safe_read_json(stats_cache)
        if isinstance(cache_data, dict):
            daily_rows = cache_data.get("dailyActivity") or cache_data.get("dailyModelTokens") or []
            if isinstance(daily_rows, list):
                for row in daily_rows:
                    if not isinstance(row, dict):
                        continue
                    dt = parse_timestamp_to_local_dt(row.get("date"))
                    if not date_in_year(dt, year):
                        continue
                    stats.detected = True
                    msgs = int(row.get("messageCount") or 0)
                    tcalls = int(row.get("toolCallCount") or 0)
                    stats.user_messages += msgs
                    if tcalls:
                        stats.add_tool("tool", ok=True, count=tcalls)
                    toks_by_model = row.get("tokensByModel")
                    day_tok = 0
                    if isinstance(toks_by_model, dict):
                        for mname, mval in toks_by_model.items():
                            mv = max(0, int(mval or 0))
                            day_tok += mv
                            stats.exact_total_tokens += mv
                            stats.add_model(mname, total=mv, requests=1)
                    stats.add_daily(dt, exact_tokens=day_tok, messages=msgs, tools=tcalls)

    if stats.user_messages == 0 and history_file.is_file():
        for obj in iter_jsonl(history_file):
            dt = parse_timestamp_to_local_dt(obj.get("timestamp"))
            if not date_in_year(dt, year):
                continue
            stats.detected = True
            stats.user_messages += 1
            stats.add_daily(dt, messages=1)
            if obj.get("project"):
                stats.add_project(str(obj["project"]), messages=1, dt=dt)

    return stats

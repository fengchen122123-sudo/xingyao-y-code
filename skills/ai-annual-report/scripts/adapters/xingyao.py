# -*- coding: utf-8 -*-
"""星瑶Code / Y-code 适配器：严格对齐内置 token_usage 精确口径，跨 ~/.xingyaocode 与 ~/.ycode 去重。"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Iterable

from .common import (
    AgentStats,
    date_in_year,
    open_sqlite_readonly,
    parse_timestamp_to_local_dt,
)


def _candidate_data_dirs(home: Path, explicit_dirs: Iterable[Path] | None = None) -> list[Path]:
    dirs: list[Path] = []
    if explicit_dirs:
        for d in explicit_dirs:
            if d.is_dir():
                dirs.append(d)
    for env_key in ("XINGYAOCODE_DATA_DIR", "YCODE_DATA_DIR", "XINGYAOCODE_ACTIVE_DATA_DIR"):
        raw = os.environ.get(env_key, "").strip()
        if raw:
            p = Path(os.path.expanduser(raw))
            if p.is_dir():
                dirs.append(p)
    for name in (".xingyaocode", ".ycode"):
        p = home / name
        if p.is_dir():
            dirs.append(p)
    # 按规范路径去重保序（优先新目录，再兼容旧目录残留）
    seen: set[str] = set()
    unique: list[Path] = []
    for d in dirs:
        key = os.path.normcase(os.path.abspath(d))
        if key not in seen:
            seen.add(key)
            unique.append(d)
    return unique


def _table_exists(conn, table_name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (table_name,),
    ).fetchone()
    return row is not None


def _table_columns(conn, table_name: str) -> set[str]:
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table_name})").fetchall()}


def collect_xingyao(
    home: Path,
    year: int,
    *,
    data_dirs: Iterable[Path] | None = None,
) -> AgentStats:
    stats = AgentStats(
        agent_id="xingyao",
        display_name="星瑶Code",
        role="主力本地 AI 编程工作台 · 主阵地",
        color="#c41620",
        abbr="XY",
        is_home_base=True,
    )

    dirs = _candidate_data_dirs(home, data_dirs)
    db_paths: list[Path] = []
    for d in dirs:
        for db_name in ("ycode_gui.db", "ycode.db"):
            p = d / db_name
            if p.is_file():
                db_paths.append(p)

    if not db_paths:
        return stats

    stats.detected = True
    year_start = f"{year:04d}-01-01"
    year_end = f"{year:04d}-12-31"

    # 跨目录/双库去重集合
    seen_token_rows: set[tuple] = set()
    seen_sessions: set[str] = set()
    seen_turns: set[str] = set()
    seen_auto_runs: set[str] = set()
    seen_tool_events: set[tuple] = set()

    # session_name -> workdir 映射，用于把 token_usage 归属到项目
    session_workdir_map: dict[str, str] = {}
    session_title_map: dict[str, str] = {}

    for db_path in db_paths:
        with open_sqlite_readonly(db_path) as conn:
            if conn is None:
                continue

            # 1. 读取 sessions 与消息数（按会话名/UUID 去重）
            if _table_exists(conn, "sessions"):
                cols = _table_columns(conn, "sessions")
                sel_uuid = "session_uuid" if "session_uuid" in cols else "NULL"
                sel_wd = "workdir" if "workdir" in cols else "NULL"
                sel_created = "created_at" if "created_at" in cols else "NULL"
                sel_updated = "updated_at" if "updated_at" in cols else "NULL"
                sel_summary = "memory_summary" if "memory_summary" in cols else "NULL"

                msg_counts: dict[int, int] = {}
                if _table_exists(conn, "messages"):
                    for sid, cnt in conn.execute(
                        "SELECT session_id, COUNT(*) FROM messages WHERE role='user' GROUP BY session_id"
                    ).fetchall():
                        if sid is not None:
                            msg_counts[int(sid)] = int(cnt or 0)

                for row in conn.execute(
                    f"SELECT id, session_name, {sel_uuid}, {sel_wd}, {sel_created}, {sel_updated}, {sel_summary} FROM sessions"
                ).fetchall():
                    row_id, sname, suuid, workdir, created_at, updated_at, _summary = row
                    sname_str = str(sname or "").strip()
                    if not sname_str:
                        continue
                    if workdir:
                        session_workdir_map.setdefault(sname_str, str(workdir))
                    session_title_map.setdefault(sname_str, sname_str)

                    dt_c = parse_timestamp_to_local_dt(created_at)
                    dt_u = parse_timestamp_to_local_dt(updated_at)
                    dt_ref = dt_u or dt_c
                    if not (date_in_year(dt_c, year) or date_in_year(dt_u, year)):
                        continue

                    dedup_key = str(suuid or "").strip() or f"{sname_str}|{workdir or ''}|{str(created_at or '')[:10]}"
                    if dedup_key in seen_sessions:
                        continue
                    seen_sessions.add(dedup_key)

                    user_msgs = msg_counts.get(int(row_id), 0)
                    stats.sessions += 1
                    stats.user_messages += user_msgs
                    if dt_ref is not None and date_in_year(dt_ref, year):
                        stats.add_daily(
                            dt_ref,
                            messages=user_msgs,
                            context_label=f"在星瑶Code 处理「{sname_str[:28]}」",
                        )
                    if workdir:
                        stats.add_project(
                            str(workdir),
                            messages=user_msgs,
                            sessions=1,
                            dt=dt_ref if date_in_year(dt_ref, year) else dt_c,
                            sample_title=sname_str,
                        )

            # 2. 读取 token_usage（与 gui_bridge.get_token_usage_statistics 严格同源）
            if _table_exists(conn, "token_usage"):
                tcols = _table_columns(conn, "token_usage")
                sel_cached = "cached_tokens" if "cached_tokens" in tcols else "NULL"
                sel_session = "session_id" if "session_id" in tcols else "''"
                for row in conn.execute(
                    f"""
                    SELECT ts, date, provider, model, prompt_tokens, completion_tokens,
                           {sel_cached}, total_tokens, {sel_session}
                    FROM token_usage
                    WHERE date >= ? AND date <= ?
                    """,
                    (year_start, year_end),
                ).fetchall():
                    ts, date_str, provider, model, prompt, comp, cached, total, sid = row
                    prompt_i = max(0, int(prompt or 0))
                    comp_i = max(0, int(comp or 0))
                    cached_i = max(0, int(cached or 0)) if cached is not None else 0
                    cache_prompt_i = prompt_i if cached is not None else 0
                    total_i = max(0, int(total or 0)) or (prompt_i + comp_i)

                    dedup_key = (
                        int(ts or 0),
                        str(date_str or ""),
                        str(provider or ""),
                        str(model or ""),
                        prompt_i,
                        comp_i,
                        cached_i,
                        total_i,
                        str(sid or ""),
                    )
                    if dedup_key in seen_token_rows:
                        continue
                    seen_token_rows.add(dedup_key)

                    dt = parse_timestamp_to_local_dt(ts) or parse_timestamp_to_local_dt(date_str)
                    if not date_in_year(dt, year):
                        dt = parse_timestamp_to_local_dt(date_str)
                    if not date_in_year(dt, year):
                        continue

                    stats.exact_input_tokens += prompt_i
                    stats.exact_output_tokens += comp_i
                    stats.exact_cached_tokens += cached_i
                    stats.exact_cache_prompt_tokens += cache_prompt_i
                    stats.exact_total_tokens += total_i
                    stats.requests += 1

                    model_key = f"{provider}/{model}" if provider and "/" not in str(model or "") else str(model or provider or "unknown")
                    stats.add_model(
                        model_key,
                        total=total_i,
                        prompt=prompt_i,
                        completion=comp_i,
                        cached=cached_i,
                        cache_prompt=cache_prompt_i,
                        requests=1,
                    )
                    sess_name = str(sid or "").strip()
                    stats.add_daily(
                        dt,
                        exact_tokens=total_i,
                        requests=1,
                        context_label=f"在星瑶Code 使用 {model_key}" + (f"（{sess_name[:22]}）" if sess_name else ""),
                    )
                    wd = session_workdir_map.get(sess_name)
                    if wd:
                        stats.add_project(
                            wd,
                            tokens=total_i,
                            dt=dt,
                            sample_title=session_title_map.get(sess_name, ""),
                        )

            # 3. 读取 harness_events（工具执行次数、通过率与子代理次数）
            if _table_exists(conn, "harness_events"):
                ecols = _table_columns(conn, "harness_events")
                ts_col = (
                    "created_at_ms"
                    if "created_at_ms" in ecols
                    else ("created_at" if "created_at" in ecols else None)
                )
                if ts_col and {"kind", "tool_name"}.issubset(ecols):
                    sel_status = "result_status" if "result_status" in ecols else "'ok'"
                    sel_turn = "turn_id" if "turn_id" in ecols else "''"
                    sel_step = "step_id" if "step_id" in ecols else "''"
                    sel_ord = (
                        "call_ordinal"
                        if "call_ordinal" in ecols
                        else ("sequence" if "sequence" in ecols else ("seq" if "seq" in ecols else "id"))
                    )
                    # tool_finished 优先于 tool_result_committed，按 (turn_id, step_id, call_ordinal, tool_name) 去重防双计
                    for row in conn.execute(
                        f"""
                        SELECT {sel_turn}, {sel_step}, {sel_ord}, tool_name, {sel_status}, {ts_col}
                        FROM harness_events
                        WHERE kind IN ('tool_finished', 'tool_result_committed')
                        ORDER BY CASE WHEN kind = 'tool_finished' THEN 0 ELSE 1 END
                        """
                    ).fetchall():
                        turn_id, step_id, ord_val, tname, status, ts_val = row
                        dt = parse_timestamp_to_local_dt(ts_val)
                        if not date_in_year(dt, year):
                            continue
                        ekey = (str(turn_id or ""), str(step_id or ""), int(ord_val or 0), str(tname or ""))
                        if ekey in seen_tool_events:
                            continue
                        seen_tool_events.add(ekey)
                        ok = str(status or "ok").lower() not in ("error", "failed", "denied")
                        stats.add_tool(str(tname or ""), ok=ok)
                        if str(tname or "").strip().lower() == "run_subagent":
                            stats.subagent_runs += 1
                        stats.add_daily(dt, tools=1)

            # 4. 读取 harness_turns（辅助统计回合活跃时间）
            if _table_exists(conn, "harness_turns"):
                hcols = _table_columns(conn, "harness_turns")
                hts_col = (
                    "started_at_ms"
                    if "started_at_ms" in hcols
                    else ("created_at" if "created_at" in hcols else None)
                )
                if hts_col and "turn_id" in hcols:
                    for turn_id, ts_val in conn.execute(
                        f"SELECT turn_id, {hts_col} FROM harness_turns"
                    ).fetchall():
                        dt = parse_timestamp_to_local_dt(ts_val)
                        if date_in_year(dt, year) and str(turn_id) not in seen_turns:
                            seen_turns.add(str(turn_id))
                            stats.touch_dt(dt)

            # 5. 读取星轨自动化任务运行记录
            if _table_exists(conn, "automation_runs"):
                acols = _table_columns(conn, "automation_runs")
                ts_col = "started_at" if "started_at" in acols else ("created_at" if "created_at" in acols else None)
                if ts_col and "id" in acols:
                    for run_id, ts_val in conn.execute(
                        f"SELECT id, {ts_col} FROM automation_runs"
                    ).fetchall():
                        dt = parse_timestamp_to_local_dt(ts_val)
                        if date_in_year(dt, year) and str(run_id) not in seen_auto_runs:
                            seen_auto_runs.add(str(run_id))
                            stats.automation_runs += 1
                            stats.touch_dt(dt)

    return stats

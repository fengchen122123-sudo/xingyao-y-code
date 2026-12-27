# -*- coding: utf-8 -*-
"""扩展实战 Agent 适配器集合：Kimi CLI / WorkBuddy / CodeBuddy / Grok / StepCode / OpenSquilla / Bohrium / QwenWork / Magpie / Antigravity Tools / QuickWork。

所有适配器遵循统一安全底线：
- 纯 Python 标准库、只读打开 SQLite（含锁库临时快照回退）；
- 严禁读取 .env / auth.json / credentials / *.key / *.pem 等凭据文件；
- 精确 usage 与文本估算严格分桶，按目标年份精确过滤并防重复计数。
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from .common import (
    AgentStats,
    appdata_dir,
    date_in_year,
    estimate_tokens_from_text,
    iter_jsonl,
    open_sqlite_readonly,
    parse_timestamp_to_local_dt,
    safe_read_json,
)

_REMINDER_RE = re.compile(r"<system-reminder[^>]*>.*?</system-reminder>", re.S)


def _extract_text(obj: Any, *, strip_reminder: bool = False) -> str:
    if isinstance(obj, str):
        if obj.startswith("data:image"):
            return ""
        return _REMINDER_RE.sub("", obj) if strip_reminder else obj
    if isinstance(obj, list):
        parts: list[str] = []
        for blk in obj:
            if isinstance(blk, str):
                if not blk.startswith("data:image"):
                    parts.append(_REMINDER_RE.sub("", blk) if strip_reminder else blk)
            elif isinstance(blk, dict):
                if blk.get("type") in ("image", "image_url"):
                    continue
                for key in ("text", "content", "output", "reasoning_text", "value"):
                    val = blk.get(key)
                    if isinstance(val, str) and val and not val.startswith("data:image"):
                        parts.append(_REMINDER_RE.sub("", val) if strip_reminder else val)
                        break
        return "\n".join(p for p in parts if p)
    if isinstance(obj, dict):
        if obj.get("type") in ("image", "image_url"):
            return ""
        for key in ("text", "content", "output", "message", "value"):
            val = obj.get(key)
            if isinstance(val, (str, list)):
                res = _extract_text(val, strip_reminder=strip_reminder)
                if res:
                    return res
    return ""


def collect_kimi_cli(home: Path, year: int) -> AgentStats:
    """采集 Kimi CLI / Kimi Code（~/.kimi/sessions/*/*/wire.jsonl 与 context.jsonl）。"""
    stats = AgentStats(
        agent_id="kimi_cli",
        display_name="Kimi CLI",
        role="月之暗面 Kimi Code 终端代理",
        color="#2f6b8a",
        abbr="KM",
    )

    sess_root = home / ".kimi" / "sessions"
    if not sess_root.is_dir():
        return stats

    seen_msg_ids: set[str] = set()
    seen_sessions: set[str] = set()

    for user_hash_dir in sess_root.iterdir():
        if not user_hash_dir.is_dir():
            continue
        for sess_dir in user_hash_dir.iterdir():
            if not sess_dir.is_dir():
                continue
            sid = sess_dir.name
            wire_file = sess_dir / "wire.jsonl"
            state_json = safe_read_json(sess_dir / "state.json")
            sess_title = ""
            if isinstance(state_json, dict):
                sess_title = str(state_json.get("custom_title") or "").strip()[:60]

            sess_in_year = False
            sess_tokens = 0

            if wire_file.is_file():
                for obj in iter_jsonl(wire_file, max_bytes=120 * 1024 * 1024):
                    dt = parse_timestamp_to_local_dt(obj.get("timestamp"))
                    if not date_in_year(dt, year):
                        continue
                    msg = obj.get("message") if isinstance(obj.get("message"), dict) else {}
                    mtype = str(msg.get("type") or "")
                    payload = msg.get("payload") if isinstance(msg.get("payload"), dict) else {}

                    if mtype == "TurnBegin":
                        sess_in_year = True
                        stats.detected = True
                        stats.user_messages += 1
                        stats.add_daily(dt, messages=1)
                    elif mtype == "ToolCall":
                        sess_in_year = True
                        stats.detected = True
                        tname = str(payload.get("name") or payload.get("tool_name") or "tool")
                        stats.add_tool(tname, ok=True)
                        stats.add_daily(dt, tools=1)
                    elif mtype == "StatusUpdate":
                        tu = payload.get("token_usage") if isinstance(payload.get("token_usage"), dict) else None
                        if not tu:
                            continue
                        mid = str(payload.get("message_id") or "")
                        if mid and mid in seen_msg_ids:
                            continue
                        if mid:
                            seen_msg_ids.add(mid)
                        inp_other = max(0, int(tu.get("input_other") or 0))
                        inp_cr = max(0, int(tu.get("input_cache_read") or 0))
                        inp_cw = max(0, int(tu.get("input_cache_creation") or 0))
                        out = max(0, int(tu.get("output") or 0))
                        prompt = inp_other + inp_cr + inp_cw
                        total = prompt + out
                        if total > 0:
                            sess_in_year = True
                            stats.detected = True
                            stats.exact_input_tokens += prompt
                            stats.exact_output_tokens += out
                            stats.exact_cached_tokens += inp_cr
                            stats.exact_cache_prompt_tokens += prompt if inp_cr > 0 else 0
                            stats.exact_total_tokens += total
                            stats.requests += 1
                            sess_tokens += total
                            model = str(payload.get("model") or "kimi-code")
                            stats.add_model(
                                model,
                                total=total,
                                prompt=prompt,
                                completion=out,
                                cached=inp_cr,
                                cache_prompt=prompt if inp_cr > 0 else 0,
                                requests=1,
                            )
                            stats.add_daily(
                                dt,
                                exact_tokens=total,
                                requests=1,
                                context_label=f"在 Kimi CLI 使用 {model}",
                            )
            else:
                # 兜底：无 wire.jsonl 时检查 context.jsonl 的 _usage / 文本
                ctx_file = sess_dir / "context.jsonl"
                if ctx_file.is_file():
                    try:
                        mt = parse_timestamp_to_local_dt(ctx_file.stat().st_mtime)
                    except OSError:
                        mt = None
                    if date_in_year(mt, year):
                        for obj in iter_jsonl(ctx_file, max_bytes=40 * 1024 * 1024):
                            role = str(obj.get("role") or "")
                            if role == "user":
                                sess_in_year = True
                                stats.detected = True
                                stats.user_messages += 1
                                est = estimate_tokens_from_text(_extract_text(obj.get("content")))
                                if est > 0:
                                    stats.estimated_tokens += est
                                    sess_tokens += est
                                stats.add_daily(mt, est_tokens=est, messages=1)
                            elif role == "assistant":
                                est = estimate_tokens_from_text(_extract_text(obj.get("content")))
                                if est > 0:
                                    sess_in_year = True
                                    stats.detected = True
                                    stats.estimated_tokens += est
                                    stats.requests += 1
                                    sess_tokens += est
                                    stats.add_daily(mt, est_tokens=est, requests=1)

            if sess_in_year and sid not in seen_sessions:
                seen_sessions.add(sid)
                stats.sessions += 1

    if stats.detected:
        stats.notes.append("读取 ~/.kimi/sessions/*/*/wire.jsonl（StatusUpdate.token_usage 按 message_id 去重）")
    return stats


def collect_workbuddy(home: Path, year: int) -> AgentStats:
    """采集腾讯 WorkBuddy（~/.workbuddy/workbuddy.db + projects/**/*.jsonl）。"""
    stats = AgentStats(
        agent_id="workbuddy",
        display_name="WorkBuddy",
        role="腾讯 AI 桌面工作台 / 代码智能体",
        color="#3b7a8c",
        abbr="WB",
    )

    root = home / ".workbuddy"
    if not root.is_dir():
        return stats

    session_cwd: dict[str, str] = {}
    session_model: dict[str, str] = {}
    session_title: dict[str, str] = {}
    db_sessions: set[str] = set()

    dbp = root / "workbuddy.db"
    if dbp.is_file():
        with open_sqlite_readonly(dbp) as conn:
            if conn is not None:
                tables = {
                    r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                }
                if "sessions" in tables:
                    try:
                        cols = {r[1] for r in conn.execute("PRAGMA table_info(sessions)").fetchall()}
                        sel_cwd = "cwd" if "cwd" in cols else "NULL"
                        sel_title = "COALESCE(custom_title, title)" if {"custom_title", "title"}.issubset(cols) else ("title" if "title" in cols else "NULL")
                        sel_model = "model" if "model" in cols else "NULL"
                        sel_created = "created_at" if "created_at" in cols else "NULL"
                        for sid, cwd, title, model, created in conn.execute(
                            f"SELECT id, {sel_cwd}, {sel_title}, {sel_model}, {sel_created} FROM sessions"
                        ).fetchall():
                            dt = parse_timestamp_to_local_dt(created)
                            if not date_in_year(dt, year):
                                continue
                            sid_s = str(sid)
                            db_sessions.add(sid_s)
                            stats.detected = True
                            stats.touch_dt(dt)
                            if cwd:
                                session_cwd[sid_s] = str(cwd)
                            if model:
                                session_model[sid_s] = str(model)
                            if title:
                                session_title[sid_s] = str(title).strip()[:60]
                    except Exception:
                        pass
                if "automation_runs" in tables:
                    try:
                        stats.automation_runs = int(conn.execute("SELECT COUNT(*) FROM automation_runs").fetchone()[0] or 0)
                    except Exception:
                        pass

    proj_dir = root / "projects"
    seen_steps: set[tuple[str, str]] = set()
    rid_first_day: dict[str, tuple[Any, str]] = {}
    rid_has_step: set[str] = set()
    sess_tokens: dict[str, int] = {}
    sess_msgs: dict[str, int] = {}
    sess_dt: dict[str, Any] = {}
    transcript_sessions: set[str] = set()

    if proj_dir.is_dir():
        for jf in proj_dir.rglob("*.jsonl"):
            sid_default = jf.stem
            for obj in iter_jsonl(jf, max_bytes=100 * 1024 * 1024):
                dt = parse_timestamp_to_local_dt(obj.get("timestamp"))
                if not date_in_year(dt, year):
                    continue
                stats.detected = True
                sid = str(obj.get("sessionId") or sid_default)
                transcript_sessions.add(sid)
                if sid not in sess_dt:
                    sess_dt[sid] = dt
                if obj.get("cwd"):
                    session_cwd.setdefault(sid, str(obj["cwd"]))

                pd = obj.get("providerData") if isinstance(obj.get("providerData"), dict) else {}
                md = str(pd.get("model") or pd.get("requestModelId") or session_model.get(sid) or "workbuddy")
                rid = str(pd.get("conversationRequestId") or "")
                if rid:
                    rid_first_day.setdefault(rid, (dt, md))
                    step_seq = pd.get("stepSeq")
                    if step_seq is not None:
                        rid_has_step.add(rid)
                        skey = (rid, str(step_seq))
                        if skey not in seen_steps:
                            seen_steps.add(skey)
                            stats.requests += 1
                            stats.add_model(md, total=0, requests=1)
                            stats.add_daily(dt, requests=1)

                t = str(obj.get("type") or "")
                if t == "message":
                    role = str(obj.get("role") or "")
                    txt = _extract_text(obj.get("content"), strip_reminder=(role == "user"))
                    est = estimate_tokens_from_text(txt)
                    if est > 0:
                        stats.estimated_tokens += est
                        sess_tokens[sid] = sess_tokens.get(sid, 0) + est
                        stats.add_model(md, total=est, requests=0)
                    if role == "user":
                        stats.user_messages += 1
                        sess_msgs[sid] = sess_msgs.get(sid, 0) + 1
                        stats.add_daily(dt, est_tokens=est, messages=1)
                        if sid not in session_title and txt.strip():
                            session_title[sid] = txt.strip().splitlines()[0][:60]
                    elif est > 0:
                        stats.add_daily(dt, est_tokens=est)
                elif t == "reasoning":
                    txt = _extract_text(obj.get("rawContent") or obj.get("content"))
                    est = estimate_tokens_from_text(txt)
                    if est > 0:
                        stats.estimated_tokens += est
                        sess_tokens[sid] = sess_tokens.get(sid, 0) + est
                        stats.add_model(md, total=est, requests=0)
                        stats.add_daily(dt, est_tokens=est)
                elif t == "function_call":
                    tname = str(obj.get("name") or "tool")
                    stats.add_tool(tname, ok=True)
                    if tname in ("Agent", "SubAgent"):
                        stats.subagent_runs += 1
                    args_v = obj.get("arguments")
                    args_s = args_v if isinstance(args_v, str) else json.dumps(args_v or {}, ensure_ascii=False)
                    est = estimate_tokens_from_text(args_s)
                    if est > 0:
                        stats.estimated_tokens += est
                        sess_tokens[sid] = sess_tokens.get(sid, 0) + est
                        stats.add_model(md, total=est, requests=0)
                    stats.add_daily(dt, est_tokens=est, tools=1)
                elif t == "function_call_result":
                    txt = _extract_text(obj.get("output"))
                    est = estimate_tokens_from_text(txt)
                    if est > 0:
                        stats.estimated_tokens += est
                        sess_tokens[sid] = sess_tokens.get(sid, 0) + est
                        stats.add_model(md, total=est, requests=0)
                        stats.add_daily(dt, est_tokens=est)
                elif t == "model-usage":
                    ru = pd.get("rawUsage") if isinstance(pd.get("rawUsage"), dict) else {}
                    u2 = pd.get("usage") if isinstance(pd.get("usage"), dict) else {}
                    prompt = max(0, int(ru.get("prompt_tokens") or u2.get("inputTokens") or 0))
                    comp = max(0, int(ru.get("completion_tokens") or u2.get("outputTokens") or 0))
                    total = max(0, int(ru.get("total_tokens") or u2.get("totalTokens") or (prompt + comp)))
                    ptd = ru.get("prompt_tokens_details") if isinstance(ru.get("prompt_tokens_details"), dict) else {}
                    cached = max(0, int(ptd.get("cached_tokens") or ru.get("prompt_cache_hit_tokens") or 0))
                    if total > 0:
                        stats.exact_input_tokens += prompt
                        stats.exact_output_tokens += comp
                        stats.exact_cached_tokens += cached
                        stats.exact_cache_prompt_tokens += prompt if cached > 0 else 0
                        stats.exact_total_tokens += total
                        sess_tokens[sid] = sess_tokens.get(sid, 0) + total
                        stats.add_model(md, total=total, prompt=prompt, completion=comp, cached=cached, requests=1)
                        stats.add_daily(dt, exact_tokens=total, requests=1)
                elif t == "ai-title":
                    ti = str(obj.get("aiTitle") or "").strip()
                    if ti:
                        session_title[sid] = ti[:60]

    for rid, (dt, md) in rid_first_day.items():
        if rid not in rid_has_step:
            stats.requests += 1
            stats.add_model(md, total=0, requests=1)
            stats.add_daily(dt, requests=1)

    all_sids = db_sessions | transcript_sessions
    stats.sessions = len(all_sids)
    for sid in all_sids:
        cwd = session_cwd.get(sid, "")
        if cwd:
            stats.add_project(
                cwd,
                tokens=sess_tokens.get(sid, 0),
                messages=sess_msgs.get(sid, 0),
                sessions=1,
                dt=sess_dt.get(sid),
                sample_title=session_title.get(sid, ""),
            )

    if stats.detected:
        stats.notes.append("读取 ~/.workbuddy/workbuddy.db 与 projects/**/*.jsonl（model-usage 精确 + 转写文本估算）")
    return stats


def collect_codebuddy(home: Path, year: int) -> AgentStats:
    """采集腾讯 CodeBuddy（~/.codebuddy/projects/**/*.jsonl）。"""
    stats = AgentStats(
        agent_id="codebuddy",
        display_name="腾讯 CodeBuddy",
        role="腾讯云 AI 编程助手",
        color="#2c73a8",
        abbr="CB",
    )

    proj_root = home / ".codebuddy" / "projects"
    if not proj_root.is_dir():
        return stats

    for jf in proj_root.rglob("*.jsonl"):
        sess_in_year = False
        sess_cwd = ""
        sess_tokens = 0
        sess_msgs = 0
        sess_dt = None
        first_title = ""

        for obj in iter_jsonl(jf):
            if not sess_cwd and obj.get("cwd"):
                sess_cwd = str(obj["cwd"])
            dt = parse_timestamp_to_local_dt(obj.get("timestamp") or obj.get("createdAt"))
            if not date_in_year(dt, year):
                continue
            sess_in_year = True
            stats.detected = True
            if sess_dt is None:
                sess_dt = dt
            msg = obj.get("message") if isinstance(obj.get("message"), dict) else {}
            role = str(msg.get("role") or obj.get("role") or obj.get("type") or "").lower()
            txt = _extract_text(msg.get("content") or obj.get("content"))
            usage = msg.get("usage") if isinstance(msg.get("usage"), dict) else (obj.get("usage") if isinstance(obj.get("usage"), dict) else None)
            if usage and int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0) + int(usage.get("output_tokens") or usage.get("completion_tokens") or 0) > 0:
                inp = max(0, int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0))
                out = max(0, int(usage.get("output_tokens") or usage.get("completion_tokens") or 0))
                cached = max(0, int(usage.get("cache_read_input_tokens") or usage.get("cached_tokens") or 0))
                tot = inp + cached + out
                stats.exact_input_tokens += inp + cached
                stats.exact_output_tokens += out
                stats.exact_cached_tokens += cached
                stats.exact_cache_prompt_tokens += (inp + cached) if cached > 0 else 0
                stats.exact_total_tokens += tot
                stats.requests += 1
                sess_tokens += tot
                mdl = str(msg.get("model") or obj.get("model") or "codebuddy")
                stats.add_model(mdl, total=tot, prompt=inp + cached, completion=out, cached=cached, requests=1)
                stats.add_daily(dt, exact_tokens=tot, requests=1)
            elif txt.strip():
                est = estimate_tokens_from_text(txt)
                stats.estimated_tokens += est
                sess_tokens += est
                if role == "user":
                    stats.user_messages += 1
                    sess_msgs += 1
                    stats.add_daily(dt, est_tokens=est, messages=1)
                    if not first_title:
                        first_title = txt.strip().splitlines()[0][:60]
                else:
                    stats.requests += 1
                    stats.add_daily(dt, est_tokens=est, requests=1)

        if sess_in_year:
            stats.sessions += 1
            if sess_cwd:
                stats.add_project(sess_cwd, tokens=sess_tokens, messages=sess_msgs, sessions=1, dt=sess_dt, sample_title=first_title)

    if stats.detected:
        stats.notes.append("读取 ~/.codebuddy/projects/**/*.jsonl")
    return stats


def _scan_generic_sqlite_sessions(db_path: Path, stats: AgentStats, year: int, default_model: str) -> None:
    """通用只读 SQLite 对话/用量表扫查器（自动识别 token 列或消息文本列）。"""
    with open_sqlite_readonly(db_path) as conn:
        if conn is None:
            return
        try:
            tables = [
                r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            ]
        except Exception:
            return

        # 优先查找显式包含 token 字段的表
        found_exact = False
        for tbl in tables:
            try:
                cols = [r[1] for r in conn.execute(f'PRAGMA table_info("{tbl}")').fetchall()]
            except Exception:
                continue
            low_map = {c.lower(): c for c in cols}
            tok_col = next(
                (low_map[k] for k in ("total_tokens", "tokens_used", "token_count", "tokens") if k in low_map),
                None,
            )
            in_col = next((low_map[k] for k in ("input_tokens", "prompt_tokens") if k in low_map), None)
            out_col = next((low_map[k] for k in ("output_tokens", "completion_tokens") if k in low_map), None)
            ts_col = next(
                (low_map[k] for k in ("created_at", "timestamp", "updated_at", "started_at", "ts", "time_created") if k in low_map),
                None,
            )
            if not (tok_col or (in_col and out_col)) or not ts_col:
                continue
            mdl_col = next((low_map[k] for k in ("model", "model_id", "model_name") if k in low_map), None)
            sel = [f'"{ts_col}"']
            sel.append(f'"{tok_col}"' if tok_col else "0")
            sel.append(f'"{in_col}"' if in_col else "0")
            sel.append(f'"{out_col}"' if out_col else "0")
            sel.append(f'"{mdl_col}"' if mdl_col else "NULL")
            try:
                rows = conn.execute(f'SELECT {", ".join(sel)} FROM "{tbl}"').fetchall()
            except Exception:
                continue
            for ts_v, tv, iv, ov, mv in rows:
                dt = parse_timestamp_to_local_dt(ts_v)
                if not date_in_year(dt, year):
                    continue
                i = max(0, int(iv or 0)) if isinstance(iv, (int, float)) else 0
                o = max(0, int(ov or 0)) if isinstance(ov, (int, float)) else 0
                t = max(0, int(tv or 0)) if isinstance(tv, (int, float)) else (i + o)
                if t <= 0:
                    continue
                found_exact = True
                stats.detected = True
                stats.exact_input_tokens += i
                stats.exact_output_tokens += o
                stats.exact_total_tokens += t
                stats.requests += 1
                mname = str(mv or default_model)
                stats.add_model(mname, total=t, prompt=i, completion=o, requests=1)
                stats.add_daily(dt, exact_tokens=t, requests=1)

        if found_exact:
            return

        # 次选：扫描包含消息正文的表做词法估算
        for tbl in tables:
            tlow = tbl.lower()
            if not any(k in tlow for k in ("message", "event", "turn", "chat", "item", "conversation", "entry")):
                continue
            try:
                cols = [r[1] for r in conn.execute(f'PRAGMA table_info("{tbl}")').fetchall()]
            except Exception:
                continue
            low_map = {c.lower(): c for c in cols}
            txt_col = next(
                (low_map[k] for k in ("content", "text", "payload", "data", "body", "message") if k in low_map),
                None,
            )
            ts_col = next(
                (low_map[k] for k in ("created_at", "timestamp", "updated_at", "ts", "time_created", "created") if k in low_map),
                None,
            )
            role_col = next((low_map[k] for k in ("role", "sender", "type", "author") if k in low_map), None)
            if not txt_col:
                continue
            sel = [
                f'"{ts_col}"' if ts_col else "NULL",
                f'"{role_col}"' if role_col else "NULL",
                f'"{txt_col}"',
            ]
            try:
                rows = conn.execute(f'SELECT {", ".join(sel)} FROM "{tbl}" LIMIT 50000').fetchall()
            except Exception:
                continue
            fallback_dt = parse_timestamp_to_local_dt(db_path.stat().st_mtime)
            any_row = False
            for ts_v, role_v, raw_txt in rows:
                dt = parse_timestamp_to_local_dt(ts_v) or fallback_dt
                if not date_in_year(dt, year):
                    continue
                if isinstance(raw_txt, bytes):
                    raw_txt = raw_txt.decode("utf-8", errors="ignore")
                s = str(raw_txt or "")
                if not s.strip():
                    continue
                if s.startswith("{") or s.startswith("["):
                    try:
                        parsed = json.loads(s)
                        s = _extract_text(parsed) or s[:4000]
                    except Exception:
                        pass
                est = estimate_tokens_from_text(s)
                if est <= 0:
                    continue
                any_row = True
                stats.detected = True
                stats.estimated_tokens += est
                rlow = str(role_v or "").lower()
                if "user" in rlow or "human" in rlow:
                    stats.user_messages += 1
                    stats.add_daily(dt, est_tokens=est, messages=1)
                else:
                    stats.requests += 1
                    stats.add_daily(dt, est_tokens=est, requests=1)
            if any_row:
                break


def collect_grok(home: Path, year: int) -> AgentStats:
    """采集 Grok CLI / Desktop（~/.grok/agent-host-daemon/sessions/*/session.sqlite 的 cursorDiskKV 或常规表）。"""
    stats = AgentStats(
        agent_id="grok",
        display_name="Grok",
        role="xAI Grok 本地代理",
        color="#475569",
        abbr="GK",
    )
    root = home / ".grok"
    if not root.is_dir():
        return stats

    dbs = list(root.rglob("*.sqlite")) + list(root.rglob("*.db"))
    for db in dbs:
        try:
            mt = parse_timestamp_to_local_dt(db.stat().st_mtime)
        except OSError:
            mt = None
        if not date_in_year(mt, year):
            continue
        before = stats.total_tokens + stats.requests + stats.user_messages
        with open_sqlite_readonly(db) as conn:
            if conn is not None:
                tables = {
                    r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                }
                if "cursorDiskKV" in tables:
                    sess_est = 0
                    sess_msgs = 0
                    sess_reqs = 0
                    try:
                        for (val,) in conn.execute(
                            "SELECT value FROM cursorDiskKV WHERE key LIKE 'agentKv:blob:%'"
                        ).fetchall():
                            s = val.decode("utf-8", errors="ignore") if isinstance(val, bytes) else str(val or "")
                            if not s or not s.startswith("{"):
                                continue
                            try:
                                obj = json.loads(s)
                            except Exception:
                                continue
                            if not isinstance(obj, dict):
                                continue
                            role = str(obj.get("role") or "").lower()
                            if role == "system":
                                continue
                            txt = _extract_text(obj.get("content"), strip_reminder=(role == "user"))
                            est = estimate_tokens_from_text(txt)
                            if est > 0:
                                sess_est += est
                            if role == "user":
                                sess_msgs += 1
                            elif role == "assistant":
                                sess_reqs += 1
                            elif role == "tool":
                                content = obj.get("content")
                                if isinstance(content, list):
                                    for blk in content:
                                        if isinstance(blk, dict) and blk.get("toolName"):
                                            stats.add_tool(str(blk["toolName"]), ok=True)
                    except Exception:
                        pass
                    if sess_est > 0 or sess_msgs > 0 or sess_reqs > 0:
                        stats.detected = True
                        stats.estimated_tokens += sess_est
                        stats.user_messages += sess_msgs
                        stats.requests += sess_reqs
                        stats.sessions += 1
                        stats.add_model("grok", total=sess_est, requests=max(1, sess_reqs))
                        stats.add_daily(mt, est_tokens=sess_est, messages=sess_msgs, requests=sess_reqs)
                        continue
        _scan_generic_sqlite_sessions(db, stats, year, "grok")
        if stats.total_tokens + stats.requests + stats.user_messages > before:
            stats.sessions += 1

    if stats.detected:
        stats.notes.append("读取 ~/.grok/agent-host-daemon/sessions/*/session.sqlite（cursorDiskKV agentKv:blob 文本估算）")
    return stats


def collect_stepcode(home: Path, year: int) -> AgentStats:
    """采集 StepCode（~/.stepcode/agent/sessions/**/*.jsonl）。"""
    stats = AgentStats(
        agent_id="stepcode",
        display_name="StepCode",
        role="阶跃星辰 StepCode 代理",
        color="#5b6ea8",
        abbr="SC",
    )
    root = home / ".stepcode"
    if not root.is_dir():
        return stats

    for jf in root.rglob("*.jsonl"):
        if "log" in jf.name.lower():
            continue
        sess_in_year = False
        for obj in iter_jsonl(jf):
            dt = parse_timestamp_to_local_dt(obj.get("timestamp") or obj.get("createdAt") or obj.get("created_at"))
            if not date_in_year(dt, year):
                continue
            sess_in_year = True
            stats.detected = True
            usage = obj.get("usage") if isinstance(obj.get("usage"), dict) else None
            msg = obj.get("message") if isinstance(obj.get("message"), dict) else {}
            if not usage and isinstance(msg.get("usage"), dict):
                usage = msg.get("usage")
            if usage:
                inp = max(0, int(usage.get("input_tokens") or usage.get("prompt_tokens") or usage.get("input") or 0))
                out = max(0, int(usage.get("output_tokens") or usage.get("completion_tokens") or usage.get("output") or 0))
                cached = max(0, int(usage.get("cache_read_input_tokens") or usage.get("cached_tokens") or usage.get("cacheRead") or 0))
                tot = max(0, int(usage.get("total_tokens") or usage.get("totalTokens") or 0)) or (inp + out)
                if tot > 0:
                    stats.exact_input_tokens += inp
                    stats.exact_output_tokens += out
                    stats.exact_cached_tokens += cached
                    stats.exact_cache_prompt_tokens += inp if cached > 0 else 0
                    stats.exact_total_tokens += tot
                    stats.requests += 1
                    mdl = str(msg.get("model") or obj.get("model") or "stepcode")
                    stats.add_model(mdl, total=tot, prompt=inp, completion=out, cached=cached, requests=1)
                    stats.add_daily(dt, exact_tokens=tot, requests=1)
                    continue
            role = str(msg.get("role") or obj.get("role") or obj.get("type") or "").lower()
            txt = _extract_text(msg.get("content") or obj.get("content"))
            est = estimate_tokens_from_text(txt)
            if est > 0:
                stats.estimated_tokens += est
                if role == "user":
                    stats.user_messages += 1
                    stats.add_daily(dt, est_tokens=est, messages=1)
                else:
                    stats.requests += 1
                    stats.add_daily(dt, est_tokens=est, requests=1)
        if sess_in_year:
            stats.sessions += 1

    if stats.detected:
        stats.notes.append("读取 ~/.stepcode/agent/sessions/**/*.jsonl")
    return stats


def collect_opensquilla(home: Path, year: int) -> AgentStats:
    """采集 OpenSquilla（~/.opensquilla/state/sessions.db 与 checkpoints/*.jsonl）。"""
    stats = AgentStats(
        agent_id="opensquilla",
        display_name="OpenSquilla",
        role="OpenSquilla 本地 AI 代理",
        color="#3b8276",
        abbr="OS",
    )
    root = home / ".opensquilla"
    if not root.is_dir():
        return stats

    sdb = root / "state" / "sessions.db"
    if sdb.is_file():
        _scan_generic_sqlite_sessions(sdb, stats, year, "opensquilla")
    if stats.total_tokens == 0:
        for jf in root.rglob("*.jsonl"):
            if "decisions" in jf.name.lower():
                continue
            sess_in_year = False
            for obj in iter_jsonl(jf):
                dt = parse_timestamp_to_local_dt(obj.get("timestamp") or obj.get("created_at") or obj.get("ts"))
                if not date_in_year(dt, year):
                    continue
                sess_in_year = True
                stats.detected = True
                txt = _extract_text(obj.get("content") or obj.get("message"))
                est = estimate_tokens_from_text(txt)
                if est > 0:
                    stats.estimated_tokens += est
                    if str(obj.get("role") or "").lower() == "user":
                        stats.user_messages += 1
                        stats.add_daily(dt, est_tokens=est, messages=1)
                    else:
                        stats.requests += 1
                        stats.add_daily(dt, est_tokens=est, requests=1)
            if sess_in_year:
                stats.sessions += 1

    if stats.detected:
        stats.notes.append("读取 ~/.opensquilla 本地会话记录")
    return stats


def collect_bohrium(home: Path, year: int) -> AgentStats:
    """采集 Bohrium（~/.bohrium/conversations.sqlite3）。"""
    stats = AgentStats(
        agent_id="bohrium",
        display_name="Bohrium",
        role="深势科技 Bohrium AI 助手",
        color="#566399",
        abbr="BH",
    )
    root = home / ".bohrium"
    if not root.is_dir():
        return stats
    db = root / "conversations.sqlite3"
    if db.is_file():
        _scan_generic_sqlite_sessions(db, stats, year, "bohrium")
    if stats.detected:
        stats.notes.append("读取 ~/.bohrium/conversations.sqlite3")
    return stats


def collect_qwenwork(home: Path, year: int) -> AgentStats:
    """采集 QwenWork CN（~/.qwenworkcn 与 %APPDATA%/QwenWorkCN）。"""
    stats = AgentStats(
        agent_id="qwenworkcn",
        display_name="QwenWork CN",
        role="通义千问桌面工作台",
        color="#6a58a6",
        abbr="QW",
    )
    roots = [home / ".qwenworkcn", appdata_dir(home) / "QwenWorkCN"]
    if not any(r.is_dir() for r in roots):
        return stats

    for r in roots:
        if not r.is_dir():
            continue
        for db in r.rglob("*.db"):
            if "index" in db.name.lower():
                continue
            _scan_generic_sqlite_sessions(db, stats, year, "qwen")
        sess_logs = r / "logs" / "sessions"
        if sess_logs.is_dir():
            for jf in sess_logs.rglob("*.jsonl"):
                sess_in_year = False
                for obj in iter_jsonl(jf):
                    dt = parse_timestamp_to_local_dt(obj.get("timestamp") or obj.get("created_at"))
                    if not date_in_year(dt, year):
                        continue
                    sess_in_year = True
                    stats.detected = True
                    txt = _extract_text(obj.get("content") or obj.get("message"))
                    est = estimate_tokens_from_text(txt)
                    if est > 0:
                        stats.estimated_tokens += est
                        stats.add_daily(dt, est_tokens=est, messages=1)
                if sess_in_year:
                    stats.sessions += 1

    if stats.detected:
        stats.notes.append("读取 ~/.qwenworkcn 与 AppData/Roaming/QwenWorkCN 本地记录")
    return stats


def collect_magpie(home: Path, year: int) -> AgentStats:
    """采集 Magpie 本地 AI 网关（~/.config/magpie/usage.jsonl）。"""
    stats = AgentStats(
        agent_id="magpie",
        display_name="Magpie",
        role="本地 AI 路由 / 中转网关",
        color="#8f5d46",
        abbr="MP",
    )
    usage_file = home / ".config" / "magpie" / "usage.jsonl"
    if not usage_file.is_file():
        return stats

    seen: set[str] = set()
    for obj in iter_jsonl(usage_file):
        dt = parse_timestamp_to_local_dt(obj.get("t") or obj.get("timestamp"))
        if not date_in_year(dt, year):
            continue
        if obj.get("kind") is not None:
            continue
        inp = max(0, int(obj.get("in") or 0))
        out = max(0, int(obj.get("out") or 0))
        cr = max(0, int(obj.get("cache_read") or 0))
        cw = max(0, int(obj.get("cache_write") or 0))
        tot = inp + out + cr + cw
        if tot <= 0:
            continue
        key = str(obj.get("route_id") or obj.get("response_id") or f"{obj.get('t')}|{obj.get('provider')}")
        if key in seen:
            continue
        seen.add(key)
        stats.detected = True
        stats.exact_input_tokens += inp + cr + cw
        stats.exact_output_tokens += out
        stats.exact_cached_tokens += cr
        stats.exact_cache_prompt_tokens += (inp + cr + cw) if cr > 0 else 0
        stats.exact_total_tokens += tot
        stats.requests += 1
        stats.user_messages += 1
        mdl = str(obj.get("served") or obj.get("model") or obj.get("req") or "magpie")
        stats.add_model(mdl, total=tot, prompt=inp + cr + cw, completion=out, cached=cr, requests=1)
        stats.add_daily(dt, exact_tokens=tot, requests=1, messages=1)

    if stats.detected:
        stats.sessions = max(1, len(stats.active_dates))
        stats.notes.append("读取 ~/.config/magpie/usage.jsonl 精确用量")
    return stats


def collect_antigravity_tools(home: Path, year: int) -> AgentStats:
    """采集 Antigravity Tools（~/.antigravity_tools/token_stats.db）。"""
    stats = AgentStats(
        agent_id="antigravity_tools",
        display_name="Antigravity Tools",
        role="Antigravity 本地代理工具",
        color="#4a7099",
        abbr="AT",
    )
    dbp = home / ".antigravity_tools" / "token_stats.db"
    if not dbp.is_file():
        return stats

    with open_sqlite_readonly(dbp) as conn:
        if conn is None:
            return stats
        try:
            rows = conn.execute(
                "SELECT timestamp, model, input_tokens, output_tokens, cached_tokens, total_tokens FROM token_usage"
            ).fetchall()
        except Exception:
            return stats
        for ts_v, mdl, inp, out, cached, tot in rows:
            dt = parse_timestamp_to_local_dt(ts_v)
            if not date_in_year(dt, year):
                continue
            i = max(0, int(inp or 0))
            o = max(0, int(out or 0))
            c = max(0, int(cached or 0))
            t = max(0, int(tot or 0)) or (i + o)
            if t <= 0:
                continue
            stats.detected = True
            stats.exact_input_tokens += i
            stats.exact_output_tokens += o
            stats.exact_cached_tokens += c
            stats.exact_cache_prompt_tokens += i if c > 0 else 0
            stats.exact_total_tokens += t
            stats.requests += 1
            stats.user_messages += 1
            mname = str(mdl or "antigravity_tools")
            stats.add_model(mname, total=t, prompt=i, completion=o, cached=c, requests=1)
            stats.add_daily(dt, exact_tokens=t, requests=1, messages=1)

    if stats.detected:
        stats.sessions = max(1, len(stats.active_dates))
        stats.notes.append("读取 ~/.antigravity_tools/token_stats.db 精确用量")
    return stats


def collect_quickwork(home: Path, year: int) -> AgentStats:
    """采集 QuickWork（~/.quickwork/metrics/metrics-*.jsonl 遥测元数据）。"""
    stats = AgentStats(
        agent_id="quickwork",
        display_name="QuickWork",
        role="AI 桌面工作助手",
        color="#64748b",
        abbr="QW",
    )
    metrics_dir = home / ".quickwork" / "metrics"
    if not metrics_dir.is_dir():
        return stats

    for mf in metrics_dir.glob("metrics-*.jsonl"):
        for obj in iter_jsonl(mf, max_bytes=30 * 1024 * 1024):
            if "ChatTurnOutcome" not in obj:
                continue
            aws = obj.get("_aws") if isinstance(obj.get("_aws"), dict) else {}
            dt = parse_timestamp_to_local_dt(aws.get("Timestamp"))
            if not date_in_year(dt, year):
                continue
            stats.detected = True
            stats.requests += 1
            stats.user_messages += 1
            stats.add_daily(dt, requests=1, messages=1)

    if stats.detected:
        stats.sessions = max(1, len(stats.active_dates))
        stats.notes.append("~/.quickwork/metrics 仅记录 CloudWatch 回合遥测，无 Token 字段（metadata_only）")
    return stats

# -*- coding: utf-8 -*-
"""其他主流终端/独立 Agent 适配器：OpenCode / Aider / ZCode / Goose / Amp / OpenClaw。"""

from __future__ import annotations

import re
from pathlib import Path

from .common import (
    AgentStats,
    appdata_dir,
    date_in_year,
    estimate_tokens_from_text,
    iter_jsonl,
    local_appdata_dir,
    open_sqlite_readonly,
    parse_timestamp_to_local_dt,
    safe_read_json,
)

_AIDER_HEADER_RE = re.compile(r"^#\s+aider chat started at\s+(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})")
_AIDER_TOKENS_RE = re.compile(r"Tokens:\s*([\d.]+)([kKmM]?)\s*sent,\s*([\d.]+)([kKmM]?)\s*received")


def _parse_human_num(val: str, unit: str) -> int:
    num = float(val)
    u = unit.lower()
    if u == "k":
        num *= 1000
    elif u == "m":
        num *= 1_000_000
    return int(round(num))


def collect_opencode(home: Path, year: int) -> AgentStats:
    """采集 OpenCode（~/.local/share/opencode/ 或 %LOCALAPPDATA%/opencode/）。"""
    stats = AgentStats(
        agent_id="opencode",
        display_name="OpenCode",
        role="开源终端 AI 编程代理",
        color="#2e6f5e",
        abbr="OC",
    )

    roots = [
        home / ".local" / "share" / "opencode",
        local_appdata_dir(home) / "opencode",
        home / ".opencode",
    ]
    seen_msgs: set[str] = set()
    seen_sessions: set[str] = set()

    for root in roots:
        if not root.is_dir():
            continue
        # 1. 新版 opencode.db（SQLite）
        db_file = root / "opencode.db"
        if db_file.is_file():
            with open_sqlite_readonly(db_file) as conn:
                if conn is not None:
                    tables = {
                        r[0]
                        for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                    }
                    if "message" in tables:
                        for row in conn.execute("SELECT id, session_id, time_created, data FROM message").fetchall():
                            mid, sid, tc, raw = row
                            if mid in seen_msgs:
                                continue
                            dt = parse_timestamp_to_local_dt(tc)
                            if not date_in_year(dt, year):
                                continue
                            seen_msgs.add(str(mid))
                            stats.detected = True
                            if sid and str(sid) not in seen_sessions:
                                seen_sessions.add(str(sid))
                                stats.sessions += 1
                            try:
                                obj = __import__("json").loads(raw) if isinstance(raw, str) else {}
                            except Exception:
                                obj = {}
                            role = str(obj.get("role") or "").lower()
                            if role == "user":
                                stats.user_messages += 1
                                stats.add_daily(dt, messages=1)
                            toks = obj.get("tokens") if isinstance(obj.get("tokens"), dict) else None
                            if toks:
                                inp = max(0, int(toks.get("input") or 0))
                                out = max(0, int(toks.get("output") or 0))
                                cache_obj = toks.get("cache") if isinstance(toks.get("cache"), dict) else {}
                                cr = max(0, int(cache_obj.get("read") or 0))
                                cw = max(0, int(cache_obj.get("write") or 0))
                                prompt = inp + cr + cw
                                tot = prompt + out
                                if tot > 0:
                                    stats.exact_input_tokens += prompt
                                    stats.exact_output_tokens += out
                                    stats.exact_cached_tokens += cr
                                    stats.exact_cache_prompt_tokens += prompt if cr > 0 else 0
                                    stats.exact_total_tokens += tot
                                    stats.requests += 1
                                    model = str(obj.get("modelID") or obj.get("model") or "opencode")
                                    stats.add_model(model, total=tot, prompt=prompt, completion=out, cached=cr, requests=1)
                                    stats.add_daily(dt, exact_tokens=tot, requests=1)

        # 2. 文件版 storage/message/*/*.json
        msg_root = root / "storage" / "message"
        if msg_root.is_dir():
            for mf in msg_root.rglob("*.json"):
                if mf.stem in seen_msgs:
                    continue
                obj = safe_read_json(mf)
                if not isinstance(obj, dict):
                    continue
                tinfo = obj.get("time") if isinstance(obj.get("time"), dict) else {}
                dt = parse_timestamp_to_local_dt(tinfo.get("created") or mf.stat().st_mtime)
                if not date_in_year(dt, year):
                    continue
                seen_msgs.add(mf.stem)
                stats.detected = True
                sid = str(obj.get("sessionID") or mf.parent.name)
                if sid not in seen_sessions:
                    seen_sessions.add(sid)
                    stats.sessions += 1
                if str(obj.get("role") or "").lower() == "user":
                    stats.user_messages += 1
                    stats.add_daily(dt, messages=1)
                toks = obj.get("tokens") if isinstance(obj.get("tokens"), dict) else None
                if toks:
                    inp = max(0, int(toks.get("input") or 0))
                    out = max(0, int(toks.get("output") or 0))
                    cache_obj = toks.get("cache") if isinstance(toks.get("cache"), dict) else {}
                    cr = max(0, int(cache_obj.get("read") or 0))
                    cw = max(0, int(cache_obj.get("write") or 0))
                    prompt = inp + cr + cw
                    tot = prompt + out
                    if tot > 0:
                        stats.exact_input_tokens += prompt
                        stats.exact_output_tokens += out
                        stats.exact_cached_tokens += cr
                        stats.exact_cache_prompt_tokens += prompt if cr > 0 else 0
                        stats.exact_total_tokens += tot
                        stats.requests += 1
                        model = str(obj.get("modelID") or "opencode")
                        stats.add_model(model, total=tot, prompt=prompt, completion=out, cached=cr, requests=1)
                        stats.add_daily(dt, exact_tokens=tot, requests=1)

    return stats


def collect_aider(home: Path, year: int) -> AgentStats:
    """采集 Aider（~/.aider.chat.history.md 与 ~/.aider.analytics.jsonl）。"""
    stats = AgentStats(
        agent_id="aider",
        display_name="Aider",
        role="Git 优先终端 AI 结对编程",
        color="#477a58",
        abbr="AD",
    )

    hist = home / ".aider.chat.history.md"
    if hist.is_file():
        current_dt = None
        in_year = False
        try:
            with open(hist, "r", encoding="utf-8", errors="ignore") as fh:
                for line in fh:
                    m_hdr = _AIDER_HEADER_RE.match(line)
                    if m_hdr:
                        current_dt = parse_timestamp_to_local_dt(m_hdr.group(1))
                        in_year = date_in_year(current_dt, year)
                        if in_year:
                            stats.detected = True
                            stats.sessions += 1
                            stats.touch_dt(current_dt)
                        continue
                    if not in_year or current_dt is None:
                        continue
                    if line.startswith("#### "):
                        stats.user_messages += 1
                        est = estimate_tokens_from_text(line[5:])
                        stats.estimated_tokens += est
                        stats.add_daily(current_dt, est_tokens=est, messages=1)
                    else:
                        m_tok = _AIDER_TOKENS_RE.search(line)
                        if m_tok:
                            sent = _parse_human_num(m_tok.group(1), m_tok.group(2))
                            recv = _parse_human_num(m_tok.group(3), m_tok.group(4))
                            tot = sent + recv
                            stats.exact_input_tokens += sent
                            stats.exact_output_tokens += recv
                            stats.exact_total_tokens += tot
                            stats.requests += 1
                            stats.add_daily(current_dt, exact_tokens=tot, requests=1)
        except OSError:
            pass

    return stats


def collect_zcode(home: Path, year: int) -> AgentStats:
    """采集 ZCode（优先 ~/.zcode/cli/db/db.sqlite 的 model_usage + 早期会话 message.tokens，回退 jsonl）。"""
    stats = AgentStats(
        agent_id="zcode",
        display_name="ZCode",
        role="智谱 ZCode 编程代理",
        color="#4668a6",
        abbr="ZC",
    )

    root = home / ".zcode"
    if not root.is_dir():
        return stats

    db_file = root / "cli" / "db" / "db.sqlite"
    if db_file.is_file():
        with open_sqlite_readonly(db_file) as conn:
            if conn is not None:
                tables = {
                    r[0]
                    for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                }
                if "model_usage" in tables or "message" in tables:
                    import json as _json

                    sess_dir: dict[str, str] = {}
                    sess_title: dict[str, str] = {}
                    if "session" in tables:
                        try:
                            for sid, dpath, title in conn.execute(
                                "SELECT id, directory, title FROM session"
                            ).fetchall():
                                sess_dir[str(sid)] = str(dpath or "")
                                sess_title[str(sid)] = str(title or "")
                        except Exception:
                            pass

                    active_sessions: set[str] = set()
                    sess_tokens: dict[str, int] = {}
                    sess_first_dt: dict[str, object] = {}
                    mu_sessions: set[str] = set()
                    mu_count = 0
                    msg_count = 0

                    # 1) 遥测表 model_usage（高精确）
                    if "model_usage" in tables:
                        try:
                            for row in conn.execute(
                                """
                                SELECT session_id, model_id, status, started_at,
                                       input_tokens, output_tokens,
                                       cache_read_input_tokens,
                                       provider_total_tokens, computed_total_tokens
                                FROM model_usage
                                """
                            ).fetchall():
                                sid, mid, status, started, inp, outp, cr, ptot, ctot = row
                                sid_s = str(sid or "")
                                mu_sessions.add(sid_s)
                                if status != "completed":
                                    continue
                                dt = parse_timestamp_to_local_dt(started)
                                if not date_in_year(dt, year):
                                    continue
                                i = max(0, int(inp or 0))
                                o = max(0, int(outp or 0))
                                c = max(0, int(cr or 0))
                                t = max(0, int(ptot or 0)) or max(0, int(ctot or 0)) or (i + o)
                                if t <= 0:
                                    continue
                                stats.detected = True
                                mu_count += 1
                                active_sessions.add(sid_s)
                                stats.exact_input_tokens += i
                                stats.exact_output_tokens += o
                                stats.exact_cached_tokens += c
                                stats.exact_cache_prompt_tokens += i if c > 0 else 0
                                stats.exact_total_tokens += t
                                stats.requests += 1
                                sess_tokens[sid_s] = sess_tokens.get(sid_s, 0) + t
                                if sid_s not in sess_first_dt:
                                    sess_first_dt[sid_s] = dt
                                mname = str(mid or "zcode")
                                stats.add_model(
                                    mname,
                                    total=t,
                                    prompt=i,
                                    completion=o,
                                    cached=c,
                                    cache_prompt=i if c > 0 else 0,
                                    requests=1,
                                )
                                stats.add_daily(dt, exact_tokens=t, requests=1, context_label=f"在 ZCode 使用 {mname}")
                        except Exception:
                            pass

                    # 2) 未进入 model_usage 的早期会话：直接读取 message.tokens（与 model_usage 同源不重复）
                    if "message" in tables:
                        try:
                            for sid, tc, raw in conn.execute(
                                """
                                SELECT session_id, time_created, data FROM message
                                WHERE json_extract(data, '$.role') = 'assistant'
                                """
                            ).fetchall():
                                sid_s = str(sid or "")
                                if sid_s in mu_sessions:
                                    continue
                                dt = parse_timestamp_to_local_dt(tc)
                                if not date_in_year(dt, year):
                                    continue
                                try:
                                    obj = _json.loads(raw) if isinstance(raw, str) else {}
                                except Exception:
                                    continue
                                tk = obj.get("tokens") if isinstance(obj.get("tokens"), dict) else None
                                if not tk or tk.get("total") is None:
                                    continue
                                i = max(0, int(tk.get("input") or 0))
                                o = max(0, int(tk.get("output") or 0))
                                cache_obj = tk.get("cache") if isinstance(tk.get("cache"), dict) else {}
                                c = max(0, int(cache_obj.get("read") or 0))
                                t = max(0, int(tk.get("total") or 0)) or (i + o)
                                if t <= 0:
                                    continue
                                stats.detected = True
                                msg_count += 1
                                active_sessions.add(sid_s)
                                stats.exact_input_tokens += i
                                stats.exact_output_tokens += o
                                stats.exact_cached_tokens += c
                                stats.exact_cache_prompt_tokens += i if c > 0 else 0
                                stats.exact_total_tokens += t
                                stats.requests += 1
                                sess_tokens[sid_s] = sess_tokens.get(sid_s, 0) + t
                                if sid_s not in sess_first_dt:
                                    sess_first_dt[sid_s] = dt
                                mname = str(obj.get("modelId") or obj.get("modelID") or "zcode")
                                stats.add_model(
                                    mname,
                                    total=t,
                                    prompt=i,
                                    completion=o,
                                    cached=c,
                                    cache_prompt=i if c > 0 else 0,
                                    requests=1,
                                )
                                stats.add_daily(dt, exact_tokens=t, requests=1, context_label=f"在 ZCode 使用 {mname}")
                        except Exception:
                            pass

                        # 用户消息计数
                        um_by_sess: dict[str, int] = {}
                        try:
                            for sid, tc in conn.execute(
                                "SELECT session_id, time_created FROM message WHERE json_extract(data, '$.role') = 'user'"
                            ).fetchall():
                                dt = parse_timestamp_to_local_dt(tc)
                                if not date_in_year(dt, year):
                                    continue
                                sid_s = str(sid or "")
                                stats.user_messages += 1
                                um_by_sess[sid_s] = um_by_sess.get(sid_s, 0) + 1
                                stats.add_daily(dt, messages=1)
                        except Exception:
                            pass
                    else:
                        um_by_sess = {}

                    # 3) 工具执行与工作流自动化
                    if "tool_usage" in tables:
                        try:
                            for tname, st, cnt in conn.execute(
                                "SELECT tool_name, status, COUNT(*) FROM tool_usage GROUP BY tool_name, status"
                            ).fetchall():
                                stats.add_tool(str(tname or "tool"), ok=(st == "completed"), count=int(cnt or 0))
                        except Exception:
                            pass
                    if "dwf_run" in tables:
                        try:
                            stats.automation_runs = int(conn.execute("SELECT COUNT(*) FROM dwf_run").fetchone()[0] or 0)
                        except Exception:
                            pass

                    stats.sessions = len(active_sessions)
                    for sid_s in active_sessions:
                        dpath = sess_dir.get(sid_s, "")
                        if dpath:
                            stats.add_project(
                                dpath,
                                tokens=sess_tokens.get(sid_s, 0),
                                messages=um_by_sess.get(sid_s, 0),
                                sessions=1,
                                dt=sess_first_dt.get(sid_s),
                                sample_title=sess_title.get(sid_s, ""),
                            )

                    if stats.detected:
                        stats.notes.append(
                            f"读取 ~/.zcode/cli/db/db.sqlite（model_usage {mu_count} 次 + 早期会话 message.tokens {msg_count} 次，去重合并）"
                        )
                        return stats

    # 回退：无 db.sqlite 时扫描普通 jsonl
    for jf in root.rglob("*.jsonl"):
        if "log" in jf.name.lower():
            continue
        sess_in_year = False
        for obj in iter_jsonl(jf):
            dt = parse_timestamp_to_local_dt(obj.get("timestamp") or obj.get("created_at") or obj.get("ts"))
            if not date_in_year(dt, year):
                continue
            sess_in_year = True
            stats.detected = True
            role = str(obj.get("role") or "").lower()
            if role == "user":
                stats.user_messages += 1
                est = estimate_tokens_from_text(str(obj.get("content") or ""))
                stats.estimated_tokens += est
                stats.add_daily(dt, est_tokens=est, messages=1)
            usage = obj.get("usage") if isinstance(obj.get("usage"), dict) else None
            if usage:
                inp = max(0, int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0))
                out = max(0, int(usage.get("completion_tokens") or usage.get("output_tokens") or 0))
                tot = max(0, int(usage.get("total_tokens") or 0)) or (inp + out)
                if tot > 0:
                    stats.exact_input_tokens += inp
                    stats.exact_output_tokens += out
                    stats.exact_total_tokens += tot
                    stats.requests += 1
                    stats.add_daily(dt, exact_tokens=tot, requests=1)
        if sess_in_year:
            stats.sessions += 1

    return stats


def collect_goose(home: Path, year: int) -> AgentStats:
    """采集 Block Goose（~/.local/share/goose/sessions/ 或 %APPDATA%/Block/goose/sessions/）。"""
    stats = AgentStats(
        agent_id="goose",
        display_name="Goose",
        role="Block 开源 AI 工程代理",
        color="#64748b",
        abbr="GS",
    )

    roots = [
        home / ".local" / "share" / "goose" / "sessions",
        appdata_dir(home) / "Block" / "goose" / "sessions",
        local_appdata_dir(home) / "Block" / "goose" / "sessions",
    ]
    for r in roots:
        if not r.is_dir():
            continue
        for jf in r.glob("*.jsonl"):
            sess_in_year = False
            for obj in iter_jsonl(jf):
                dt = parse_timestamp_to_local_dt(obj.get("created") or obj.get("timestamp"))
                if not date_in_year(dt, year):
                    continue
                sess_in_year = True
                stats.detected = True
                role = str(obj.get("role") or "").lower()
                est = estimate_tokens_from_text(str(obj.get("content") or ""))
                if role == "user":
                    stats.user_messages += 1
                    stats.estimated_tokens += est
                    stats.add_daily(dt, est_tokens=est, messages=1)
                elif est > 0:
                    stats.estimated_tokens += est
                    stats.requests += 1
                    stats.add_daily(dt, est_tokens=est, requests=1)
            if sess_in_year:
                stats.sessions += 1

    return stats


def collect_amp(home: Path, year: int) -> AgentStats:
    """采集 Sourcegraph Amp（~/.local/share/amp/ 或 ~/.amp/）。"""
    stats = AgentStats(
        agent_id="amp",
        display_name="Amp",
        role="Sourcegraph AI 编程代理",
        color="#7a5c85",
        abbr="AM",
    )

    for root in (home / ".local" / "share" / "amp", home / ".amp"):
        if not root.is_dir():
            continue
        for jf in root.rglob("*.json"):
            dt = parse_timestamp_to_local_dt(jf.stat().st_mtime)
            if not date_in_year(dt, year):
                continue
            data = safe_read_json(jf)
            if not isinstance(data, dict) or not isinstance(data.get("messages"), list):
                continue
            stats.detected = True
            stats.sessions += 1
            for m in data["messages"]:
                if not isinstance(m, dict):
                    continue
                est = estimate_tokens_from_text(str(m.get("content") or ""))
                stats.estimated_tokens += est
                if str(m.get("role") or "").lower() == "user":
                    stats.user_messages += 1
                    stats.add_daily(dt, est_tokens=est, messages=1)
                elif est > 0:
                    stats.requests += 1
                    stats.add_daily(dt, est_tokens=est, requests=1)
    return stats


def collect_openclaw(home: Path, year: int) -> AgentStats:
    """采集 OpenClaw（~/.openclaw/agents/*/sessions/*.jsonl）。"""
    stats = AgentStats(
        agent_id="openclaw",
        display_name="OpenClaw",
        role="本地自主 AI 代理",
        color="#9b4d4d",
        abbr="OW",
    )

    agents_dir = home / ".openclaw" / "agents"
    if not agents_dir.is_dir():
        return stats

    for jf in agents_dir.rglob("*.jsonl"):
        sess_in_year = False
        for obj in iter_jsonl(jf):
            dt = parse_timestamp_to_local_dt(obj.get("timestamp") or obj.get("ts"))
            if not date_in_year(dt, year):
                continue
            sess_in_year = True
            stats.detected = True
            msg = obj.get("message") if isinstance(obj.get("message"), dict) else obj
            role = str(msg.get("role") or "").lower()
            if role == "user":
                stats.user_messages += 1
                stats.add_daily(dt, messages=1)
            usage = msg.get("usage") if isinstance(msg.get("usage"), dict) else None
            if usage:
                inp = max(0, int(usage.get("input") or usage.get("input_tokens") or 0))
                out = max(0, int(usage.get("output") or usage.get("output_tokens") or 0))
                cr = max(0, int(usage.get("cacheRead") or usage.get("cache_read_input_tokens") or 0))
                tot = max(0, int(usage.get("totalTokens") or 0)) or (inp + cr + out)
                if tot > 0:
                    stats.exact_input_tokens += inp + cr
                    stats.exact_output_tokens += out
                    stats.exact_cached_tokens += cr
                    stats.exact_cache_prompt_tokens += inp + cr if cr > 0 else 0
                    stats.exact_total_tokens += tot
                    stats.requests += 1
                    model = str(msg.get("model") or "openclaw")
                    stats.add_model(model, total=tot, prompt=inp + cr, completion=out, cached=cr, requests=1)
                    stats.add_daily(dt, exact_tokens=tot, requests=1)
        if sess_in_year:
            stats.sessions += 1

    return stats

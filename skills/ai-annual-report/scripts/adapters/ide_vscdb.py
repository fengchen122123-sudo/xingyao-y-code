# -*- coding: utf-8 -*-
"""主流 AI IDE 适配器：Cursor / VS Code Copilot Chat / Qoder / Kiro / Windsurf / Trae / Zed。"""

from __future__ import annotations

import json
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


def _extract_text_from_content(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for blk in content:
            if isinstance(blk, str):
                parts.append(blk)
            elif isinstance(blk, dict):
                txt = blk.get("text") or blk.get("content") or blk.get("value")
                if isinstance(txt, str):
                    parts.append(txt)
        return "\n".join(parts)
    if isinstance(content, dict):
        for key in ("text", "content", "value", "message"):
            v = content.get(key)
            if isinstance(v, str):
                return v
    return ""


def collect_cursor(home: Path, year: int) -> AgentStats:
    """采集 Cursor（~/.cursor/ai-tracking/ai-code-tracking.db + workspaceStorage/globalStorage）。"""
    stats = AgentStats(
        agent_id="cursor",
        display_name="Cursor",
        role="AI 原生代码编辑器",
        color="#4d5d73",
        abbr="CU",
    )

    cursor_home = home / ".cursor"
    cursor_app = appdata_dir(home) / "Cursor" / "User"
    if not cursor_home.is_dir() and not cursor_app.is_dir():
        return stats

    seen_convs: set[str] = set()

    # 1. ~/.cursor/ai-tracking/ai-code-tracking.db（Cursor 官方 AI 代码追踪库）
    tracking_db = cursor_home / "ai-tracking" / "ai-code-tracking.db"
    if tracking_db.is_file():
        with open_sqlite_readonly(tracking_db) as conn:
            if conn is not None:
                tables = {
                    r[0]
                    for r in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    ).fetchall()
                }
                if "conversation_summaries" in tables:
                    for row in conn.execute(
                        "SELECT conversationId, title, tldr, overview, model, updatedAt FROM conversation_summaries"
                    ).fetchall():
                        cid, title, tldr, overview, model, updated_at = row
                        dt = parse_timestamp_to_local_dt(updated_at)
                        if not date_in_year(dt, year):
                            continue
                        stats.detected = True
                        if cid and str(cid) not in seen_convs:
                            seen_convs.add(str(cid))
                            stats.sessions += 1
                        est = estimate_tokens_from_text(f"{title or ''}\n{tldr or ''}\n{overview or ''}")
                        # 摘要压缩比按 10x 估算原始上下文，保守下限
                        est_conv = max(est * 8, 1200) if est > 0 else 0
                        stats.estimated_tokens += est_conv
                        stats.user_messages += 1
                        if model:
                            stats.add_model(str(model), total=est_conv, requests=1)
                        stats.add_daily(
                            dt,
                            est_tokens=est_conv,
                            messages=1,
                            context_label=f"在 Cursor 对话「{str(title or '')[:24]}」",
                        )

                if "ai_code_hashes" in tables:
                    req_seen: set[str] = set()
                    for row in conn.execute(
                        "SELECT requestId, conversationId, model, timestamp, createdAt, fileName FROM ai_code_hashes"
                    ).fetchall():
                        req_id, cid, model, ts, created_at, fname = row
                        dt = parse_timestamp_to_local_dt(ts or created_at)
                        if not date_in_year(dt, year):
                            continue
                        stats.detected = True
                        if cid and str(cid) not in seen_convs:
                            seen_convs.add(str(cid))
                            stats.sessions += 1
                        if req_id and str(req_id) not in req_seen:
                            req_seen.add(str(req_id))
                            stats.requests += 1
                            stats.add_tool("edit_file", ok=True)
                            stats.add_daily(dt, requests=1, tools=1)
                        if model:
                            stats.add_model(str(model), total=0, requests=0)

    # 1.5 globalStorage/state.vscdb 的 cursorDiskKV（composerData:* 与 bubbleId:* 单遍高速读取）
    global_vscdb = cursor_app / "globalStorage" / "state.vscdb"
    if global_vscdb.is_file():
        with open_sqlite_readonly(global_vscdb) as conn:
            if conn is not None:
                tables = {
                    r[0]
                    for r in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    ).fetchall()
                }
                if "cursorDiskKV" in tables:
                    comp_meta: dict[str, dict[str, str]] = {}
                    try:
                        for k, v in conn.execute(
                            "SELECT key, value FROM cursorDiskKV WHERE key LIKE 'composerData:%'"
                        ).fetchall():
                            s = v if isinstance(v, str) else (v.decode("utf-8", "ignore") if isinstance(v, bytes) else "")
                            try:
                                o = json.loads(s)
                            except Exception:
                                continue
                            if not isinstance(o, dict):
                                continue
                            cid = str(o.get("composerId") or k.split(":", 1)[1])
                            mc = (o.get("modelConfig") or {}).get("modelName") if isinstance(o.get("modelConfig"), dict) else ""
                            wi = o.get("workspaceIdentifier")
                            uri = ""
                            if isinstance(wi, dict):
                                u = wi.get("uri")
                                uri = str(u.get("fsPath") or "") if isinstance(u, dict) else str(u or "")
                                if not uri:
                                    uri = str(wi.get("fsPath") or (wi.get("workspace") or {}).get("folderUri") or "")
                            comp_meta[cid] = {
                                "model": str(mc or ""),
                                "name": str(o.get("name") or "")[:60],
                                "uri": uri,
                            }
                    except Exception:
                        pass

                    comp_tokens: dict[str, int] = {}
                    comp_msgs: dict[str, int] = {}
                    comp_dt: dict[str, object] = {}
                    try:
                        for k, v in conn.execute(
                            "SELECT key, value FROM cursorDiskKV WHERE key LIKE 'bubbleId:%'"
                        ).fetchall():
                            s = v if isinstance(v, str) else (v.decode("utf-8", "ignore") if isinstance(v, bytes) else "")
                            try:
                                o = json.loads(s)
                            except Exception:
                                continue
                            if not isinstance(o, dict):
                                continue
                            dt = parse_timestamp_to_local_dt(o.get("createdAt"))
                            if not date_in_year(dt, year):
                                continue
                            parts = str(k).split(":")
                            cid = parts[1] if len(parts) > 2 else ""
                            stats.detected = True
                            if cid and cid not in seen_convs:
                                seen_convs.add(cid)
                                stats.sessions += 1
                            btype = o.get("type")
                            txt = str(o.get("text") or "")
                            tok_cnt = o.get("tokenCount") if isinstance(o.get("tokenCount"), dict) else None
                            ex_in = max(0, int((tok_cnt or {}).get("inputTokens") or 0))
                            ex_out = max(0, int((tok_cnt or {}).get("outputTokens") or 0))
                            ex_tot = ex_in + ex_out
                            est = 0 if ex_tot > 0 else (estimate_tokens_from_text(txt) if txt else 0)
                            mdl = comp_meta.get(cid, {}).get("model") or "cursor"
                            if btype == 1:
                                stats.user_messages += 1
                                comp_msgs[cid] = comp_msgs.get(cid, 0) + 1
                                stats.add_daily(dt, exact_tokens=ex_tot, est_tokens=est, messages=1)
                            else:
                                stats.requests += 1
                                stats.add_daily(dt, exact_tokens=ex_tot, est_tokens=est, requests=1)
                            if ex_tot > 0:
                                stats.exact_input_tokens += ex_in
                                stats.exact_output_tokens += ex_out
                                stats.exact_total_tokens += ex_tot
                                comp_tokens[cid] = comp_tokens.get(cid, 0) + ex_tot
                                stats.add_model(mdl, total=ex_tot, prompt=ex_in, completion=ex_out, requests=1)
                            elif est > 0:
                                stats.estimated_tokens += est
                                comp_tokens[cid] = comp_tokens.get(cid, 0) + est
                                stats.add_model(mdl, total=est, requests=0)
                            if cid and cid not in comp_dt:
                                comp_dt[cid] = dt
                            for tr in o.get("toolResults") or []:
                                tname = str(tr.get("toolName") or tr.get("name") or "tool") if isinstance(tr, dict) else "tool"
                                stats.add_tool(tname, ok=True)
                                stats.add_daily(dt, tools=1)
                    except Exception:
                        pass

                    for cid, tok in comp_tokens.items():
                        cm = comp_meta.get(cid, {})
                        if cm.get("uri"):
                            stats.add_project(
                                cm["uri"],
                                tokens=tok,
                                messages=comp_msgs.get(cid, 0),
                                sessions=1,
                                dt=comp_dt.get(cid),
                                sample_title=cm.get("name", ""),
                            )

    # 1.6 ~/.cursor/projects/**/agent-transcripts/*.jsonl（新版本 agent 转写）
    tr_root = cursor_home / "projects"
    if tr_root.is_dir():
        for tf in tr_root.rglob("*.jsonl"):
            try:
                mt = parse_timestamp_to_local_dt(tf.stat().st_mtime)
            except OSError:
                continue
            if not date_in_year(mt, year):
                continue
            sid = tf.stem
            file_est = 0
            file_msgs = 0
            for obj in iter_jsonl(tf):
                msg = obj.get("message") if isinstance(obj.get("message"), dict) else {}
                content = msg.get("content")
                txt = _extract_text_from_content(content)
                if isinstance(content, list):
                    for blk in content:
                        if isinstance(blk, dict) and blk.get("type") == "tool_use":
                            stats.add_tool(str(blk.get("name") or "tool"), ok=True)
                            stats.add_daily(mt, tools=1)
                e = estimate_tokens_from_text(txt)
                if e > 0:
                    file_est += e
                if str(obj.get("role") or "").lower() == "user":
                    file_msgs += 1
            if file_est > 0 or file_msgs > 0:
                stats.detected = True
                if sid not in seen_convs:
                    seen_convs.add(sid)
                    stats.sessions += 1
                stats.estimated_tokens += file_est
                stats.user_messages += file_msgs
                stats.add_daily(mt, est_tokens=file_est, messages=file_msgs)

    # 2. workspaceStorage/*/state.vscdb（读取 aiService.prompts 与工作区目录）
    ws_root = cursor_app / "workspaceStorage"
    if ws_root.is_dir():
        for ws_dir in ws_root.iterdir():
            if not ws_dir.is_dir():
                continue
            ws_json = safe_read_json(ws_dir / "workspace.json")
            folder_uri = ws_json.get("folder") if isinstance(ws_json, dict) else ""
            vscdb = ws_dir / "state.vscdb"
            if not vscdb.is_file():
                continue
            dt_file = parse_timestamp_to_local_dt(vscdb.stat().st_mtime)
            if not date_in_year(dt_file, year):
                continue
            with open_sqlite_readonly(vscdb) as conn:
                if conn is None:
                    continue
                try:
                    row = conn.execute(
                        "SELECT value FROM ItemTable WHERE key='aiService.prompts'"
                    ).fetchone()
                except Exception:
                    row = None
                if not row or not row[0]:
                    continue
                try:
                    prompts = json.loads(row[0])
                except Exception:
                    continue
                if not isinstance(prompts, list) or not prompts:
                    continue
                stats.detected = True
                ws_msgs = 0
                ws_est = 0
                first_txt = ""
                for item in prompts:
                    if not isinstance(item, dict):
                        continue
                    txt = str(item.get("text") or "").strip()
                    if not txt:
                        continue
                    ws_msgs += 1
                    # 仅存用户 prompt 时按 1:3 估测问答往返总量
                    ws_est += estimate_tokens_from_text(txt) * 4
                    if not first_txt:
                        first_txt = txt.splitlines()[0][:60]
                if ws_msgs > 0:
                    stats.user_messages += ws_msgs
                    stats.estimated_tokens += ws_est
                    stats.add_daily(dt_file, est_tokens=ws_est, messages=ws_msgs)
                    if folder_uri:
                        stats.add_project(
                            str(folder_uri),
                            tokens=ws_est,
                            messages=ws_msgs,
                            sessions=1,
                            dt=dt_file,
                            sample_title=first_txt,
                        )

    return stats


def collect_vscode_copilot(home: Path, year: int) -> AgentStats:
    """采集 VS Code GitHub Copilot Chat（workspaceStorage/*/chatSessions/*.json）。"""
    stats = AgentStats(
        agent_id="vscode_copilot",
        display_name="VS Code Copilot",
        role="GitHub Copilot Chat / Agent",
        color="#5b6fa6",
        abbr="CP",
    )

    ws_root = appdata_dir(home) / "Code" / "User" / "workspaceStorage"
    if not ws_root.is_dir():
        return stats

    for ws_dir in ws_root.iterdir():
        if not ws_dir.is_dir():
            continue
        chat_dir = ws_dir / "chatSessions"
        if not chat_dir.is_dir():
            continue
        ws_json = safe_read_json(ws_dir / "workspace.json")
        folder_uri = ws_json.get("folder") if isinstance(ws_json, dict) else ""

        for sf in chat_dir.glob("*.json"):
            data = safe_read_json(sf)
            if not isinstance(data, dict):
                continue
            reqs = data.get("requests")
            if not isinstance(reqs, list) or not reqs:
                continue

            sess_in_year = False
            sess_est = 0
            sess_msgs = 0
            sess_dt = None
            first_q = ""

            fallback_dt = parse_timestamp_to_local_dt(
                data.get("lastMessageDate") or data.get("creationDate") or sf.stat().st_mtime
            )

            for r in reqs:
                if not isinstance(r, dict):
                    continue
                dt = parse_timestamp_to_local_dt(r.get("timestamp")) or fallback_dt
                if not date_in_year(dt, year):
                    continue
                sess_in_year = True
                stats.detected = True
                if sess_dt is None or (dt and dt < sess_dt):
                    sess_dt = dt

                msg_obj = r.get("message") if isinstance(r.get("message"), dict) else {}
                q_text = str(msg_obj.get("text") or "")
                resp_text = _extract_text_from_content(r.get("response"))
                est = estimate_tokens_from_text(q_text) + estimate_tokens_from_text(resp_text)
                stats.estimated_tokens += est
                stats.user_messages += 1
                stats.requests += 1
                sess_est += est
                sess_msgs += 1
                if not first_q and q_text.strip():
                    first_q = q_text.strip().splitlines()[0][:60]
                model = str(r.get("modelId") or "copilot")
                stats.add_model(model, total=est, requests=1)
                stats.add_daily(dt, est_tokens=est, messages=1, requests=1)

            if sess_in_year:
                stats.sessions += 1
                if folder_uri:
                    stats.add_project(
                        str(folder_uri),
                        tokens=sess_est,
                        messages=sess_msgs,
                        sessions=1,
                        dt=sess_dt,
                        sample_title=first_q,
                    )

    return stats


def collect_qoder(home: Path, year: int) -> AgentStats:
    """采集 Qoder（~/.qoder/projects、logs/sessions/**/segments/*.jsonl 与 AppData ai_tracker/main.sqlite）。"""
    stats = AgentStats(
        agent_id="qoder",
        display_name="Qoder",
        role="阿里 Qoder AI 编程工作台",
        color="#6d5da8",
        abbr="QD",
    )

    qoder_dirs = [
        home / ".qoder" / "projects",
        home / ".qoder" / "logs" / "sessions",
        local_appdata_dir(home) / ".qoder" / "shared_cache" / "ai_tracker",
    ]
    jsonl_files: list[Path] = []
    for qd in qoder_dirs:
        if qd.is_dir():
            jsonl_files.extend(qd.rglob("*.jsonl"))

    for jf in jsonl_files:
        sess_in_year = False
        sess_cwd = ""
        sess_tokens = 0
        sess_msgs = 0
        sess_dt = None
        first_title = ""

        for obj in iter_jsonl(jf):
            if not sess_cwd and obj.get("cwd"):
                sess_cwd = str(obj["cwd"])
            dt = parse_timestamp_to_local_dt(obj.get("timestamp"))
            if not date_in_year(dt, year):
                continue
            sess_in_year = True
            stats.detected = True
            if sess_dt is None or (dt and dt < sess_dt):
                sess_dt = dt

            msg = obj.get("message") if isinstance(obj.get("message"), dict) else {}
            role = str(msg.get("role") or obj.get("type") or "").lower()
            content = msg.get("content")
            text = _extract_text_from_content(content)

            if role == "user":
                is_tool_res = isinstance(content, list) and all(
                    isinstance(b, dict) and b.get("type") == "tool_result" for b in content
                )
                if not is_tool_res:
                    stats.user_messages += 1
                    sess_msgs += 1
                    est = estimate_tokens_from_text(text)
                    stats.estimated_tokens += est
                    sess_tokens += est
                    stats.add_daily(dt, est_tokens=est, messages=1)
                    if not first_title and text.strip():
                        first_title = text.strip().splitlines()[0][:60]
            elif role == "assistant":
                if isinstance(content, list):
                    for blk in content:
                        if isinstance(blk, dict) and blk.get("type") == "tool_use":
                            stats.add_tool(str(blk.get("name") or "tool"), ok=True)
                            stats.add_daily(dt, tools=1)
                usage = msg.get("usage") if isinstance(msg.get("usage"), dict) else None
                model = str(msg.get("model") or "qoder")
                if usage and int(usage.get("input_tokens") or 0) + int(usage.get("output_tokens") or 0) > 0:
                    inp = max(0, int(usage.get("input_tokens") or 0))
                    out = max(0, int(usage.get("output_tokens") or 0))
                    cached = max(0, int(usage.get("cache_read_input_tokens") or 0))
                    tot = inp + cached + out
                    stats.exact_input_tokens += inp + cached
                    stats.exact_output_tokens += out
                    stats.exact_cached_tokens += cached
                    stats.exact_cache_prompt_tokens += inp + cached if cached > 0 else 0
                    stats.exact_total_tokens += tot
                    stats.requests += 1
                    sess_tokens += tot
                    stats.add_model(model, total=tot, prompt=inp + cached, completion=out, cached=cached, requests=1)
                    stats.add_daily(dt, exact_tokens=tot, requests=1)
                elif text.strip():
                    est = estimate_tokens_from_text(text)
                    stats.estimated_tokens += est
                    stats.requests += 1
                    sess_tokens += est
                    stats.add_model(model, total=est, requests=1)
                    stats.add_daily(dt, est_tokens=est, requests=1)

        if sess_in_year:
            stats.sessions += 1
            if sess_cwd:
                stats.add_project(
                    sess_cwd,
                    tokens=sess_tokens,
                    messages=sess_msgs,
                    sessions=1,
                    dt=sess_dt,
                    sample_title=first_title,
                )

    # 2. Qoder 桌面版 AppData/Roaming/com.qoder.app.stable/main.sqlite
    qoder_main_db = appdata_dir(home) / "com.qoder.app.stable" / "main.sqlite"
    if qoder_main_db.is_file():
        with open_sqlite_readonly(qoder_main_db) as conn:
            if conn is not None:
                tables = {
                    r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                }
                if "chat_session_messages" in tables:
                    try:
                        sess_seen: set[str] = set()
                        fallback_dt = parse_timestamp_to_local_dt(qoder_main_db.stat().st_mtime)
                        for sid, payload_raw in conn.execute(
                            "SELECT session_id, payload_json FROM chat_session_messages"
                        ).fetchall():
                            if not payload_raw:
                                continue
                            try:
                                obj = json.loads(payload_raw)
                            except Exception:
                                continue
                            if not isinstance(obj, dict):
                                continue
                            dt = parse_timestamp_to_local_dt(
                                obj.get("createdAt") or obj.get("timestamp")
                            ) or fallback_dt
                            if not date_in_year(dt, year):
                                continue
                            txt = _extract_text_from_content(obj.get("content") or obj.get("text") or obj.get("parts"))
                            est = estimate_tokens_from_text(txt)
                            if est <= 0:
                                continue
                            stats.detected = True
                            if sid and str(sid) not in sess_seen:
                                sess_seen.add(str(sid))
                                stats.sessions += 1
                            stats.estimated_tokens += est
                            role = str(obj.get("role") or "").lower()
                            if role == "user":
                                stats.user_messages += 1
                                stats.add_daily(dt, est_tokens=est, messages=1)
                            else:
                                stats.requests += 1
                                stats.add_daily(dt, est_tokens=est, requests=1)
                    except Exception:
                        pass

    return stats


def collect_kiro(home: Path, year: int) -> AgentStats:
    """采集 AWS Kiro（~/.kiro/sessions/*/*/session.json + messages.jsonl）。"""
    stats = AgentStats(
        agent_id="kiro",
        display_name="Kiro",
        role="AWS 规范驱动 AI IDE",
        color="#8a5a8c",
        abbr="KR",
    )

    sess_root = home / ".kiro" / "sessions"
    if not sess_root.is_dir():
        return stats

    for sjson in sess_root.rglob("session.json"):
        meta = safe_read_json(sjson)
        if not isinstance(meta, dict):
            continue
        dt_created = parse_timestamp_to_local_dt(meta.get("createdAt"))
        dt_mod = parse_timestamp_to_local_dt(meta.get("lastModifiedAt"))
        dt_ref = dt_mod or dt_created
        if not (date_in_year(dt_created, year) or date_in_year(dt_mod, year)):
            continue

        stats.detected = True
        stats.sessions += 1
        title = str(meta.get("title") or "").strip()
        model = str(meta.get("modelId") or "kiro")
        ws_paths = meta.get("workspacePaths") or meta.get("rootPaths") or []
        ws = str(ws_paths[0]) if isinstance(ws_paths, list) and ws_paths else ""

        sess_est = 0
        sess_msgs = 0
        msg_file = sjson.parent / "messages.jsonl"
        if msg_file.is_file():
            for obj in iter_jsonl(msg_file):
                mdt = parse_timestamp_to_local_dt(obj.get("timestamp")) or dt_ref
                if not date_in_year(mdt, year):
                    continue
                payload = obj.get("payload") if isinstance(obj.get("payload"), dict) else {}
                role = str(payload.get("role") or obj.get("role") or "").lower()
                text = _extract_text_from_content(payload.get("content") or payload)
                est = estimate_tokens_from_text(text)
                if est > 0:
                    stats.estimated_tokens += est
                    sess_est += est
                if role == "user":
                    stats.user_messages += 1
                    sess_msgs += 1
                    stats.add_daily(mdt, est_tokens=est, messages=1)
                else:
                    if est > 0:
                        stats.requests += 1
                        stats.add_daily(mdt, est_tokens=est, requests=1)

        if sess_est > 0:
            stats.add_model(model, total=sess_est, requests=max(1, sess_msgs))
        elif dt_ref and date_in_year(dt_ref, year):
            stats.touch_dt(dt_ref)

        if ws:
            stats.add_project(
                ws,
                tokens=sess_est,
                messages=sess_msgs,
                sessions=1,
                dt=dt_ref if date_in_year(dt_ref, year) else dt_created,
                sample_title=title,
            )

    return stats


def _collect_vscode_fork_ide(
    home: Path,
    year: int,
    *,
    agent_id: str,
    display_name: str,
    role: str,
    color: str,
    abbr: str,
    appdata_name: str,
    extra_dirs: list[Path] | None = None,
) -> AgentStats:
    """通用 VS Code 衍生 AI IDE 适配器（Windsurf / Trae）。"""
    stats = AgentStats(
        agent_id=agent_id,
        display_name=display_name,
        role=role,
        color=color,
        abbr=abbr,
    )

    ws_root = appdata_dir(home) / appdata_name / "User" / "workspaceStorage"
    if ws_root.is_dir():
        for ws_dir in ws_root.iterdir():
            if not ws_dir.is_dir():
                continue
            chat_dir = ws_dir / "chatSessions"
            if not chat_dir.is_dir():
                continue
            ws_json = safe_read_json(ws_dir / "workspace.json")
            folder_uri = ws_json.get("folder") if isinstance(ws_json, dict) else ""
            for sf in chat_dir.glob("*.json"):
                data = safe_read_json(sf)
                if not isinstance(data, dict):
                    continue
                reqs = data.get("requests") or data.get("messages") or []
                if not isinstance(reqs, list) or not reqs:
                    continue
                fallback_dt = parse_timestamp_to_local_dt(sf.stat().st_mtime)
                sess_in_year = False
                sess_est = 0
                sess_msgs = 0
                for r in reqs:
                    if not isinstance(r, dict):
                        continue
                    dt = parse_timestamp_to_local_dt(r.get("timestamp")) or fallback_dt
                    if not date_in_year(dt, year):
                        continue
                    sess_in_year = True
                    stats.detected = True
                    txt = _extract_text_from_content(r.get("message") or r.get("content")) + "\n" + _extract_text_from_content(r.get("response"))
                    est = estimate_tokens_from_text(txt)
                    stats.estimated_tokens += est
                    stats.user_messages += 1
                    stats.requests += 1
                    sess_est += est
                    sess_msgs += 1
                    stats.add_daily(dt, est_tokens=est, messages=1, requests=1)
                if sess_in_year:
                    stats.sessions += 1
                    if folder_uri:
                        stats.add_project(str(folder_uri), tokens=sess_est, messages=sess_msgs, sessions=1, dt=fallback_dt)

    for ed in extra_dirs or ():
        if not ed.is_dir():
            continue
        for f in ed.rglob("*"):
            if not f.is_file() or f.suffix.lower() not in (".json", ".jsonl", ".pb"):
                continue
            dt = parse_timestamp_to_local_dt(f.stat().st_mtime)
            if not date_in_year(dt, year):
                continue
            stats.detected = True
            if f.suffix.lower() == ".pb":
                stats.sessions += 1
                stats.touch_dt(dt)
            elif f.suffix.lower() == ".json":
                data = safe_read_json(f)
                if isinstance(data, dict):
                    est = estimate_tokens_from_text(_extract_text_from_content(data.get("messages") or ""))
                    stats.sessions += 1
                    if est > 0:
                        stats.estimated_tokens += est
                        stats.add_daily(dt, est_tokens=est, messages=1)
                    else:
                        stats.touch_dt(dt)

    return stats


def collect_windsurf(home: Path, year: int) -> AgentStats:
    return _collect_vscode_fork_ide(
        home,
        year,
        agent_id="windsurf",
        display_name="Windsurf",
        role="Codeium Cascade AI IDE",
        color="#2a8c82",
        abbr="WS",
        appdata_name="Windsurf",
        extra_dirs=[home / ".codeium" / "windsurf" / "cascade"],
    )


def collect_trae(home: Path, year: int) -> AgentStats:
    """采集字节 Trae / Trae CN（自动合并国际版与国内版）。"""
    st_intl = _collect_vscode_fork_ide(
        home,
        year,
        agent_id="trae",
        display_name="Trae / Trae CN",
        role="字节 Trae AI IDE",
        color="#3b6e8c",
        abbr="TR",
        appdata_name="Trae",
        extra_dirs=[home / ".trae"],
    )
    st_cn = _collect_vscode_fork_ide(
        home,
        year,
        agent_id="trae",
        display_name="Trae / Trae CN",
        role="字节 Trae AI IDE",
        color="#3b6e8c",
        abbr="TR",
        appdata_name="Trae CN",
        extra_dirs=[home / ".trae-cn"],
    )
    if not st_intl.detected:
        return st_cn
    if not st_cn.detected:
        return st_intl
    st_intl.estimated_tokens += st_cn.estimated_tokens
    st_intl.user_messages += st_cn.user_messages
    st_intl.requests += st_cn.requests
    st_intl.sessions += st_cn.sessions
    st_intl.active_dates.update(st_cn.active_dates)
    for ds, b in st_cn.daily.items():
        cur = st_intl.daily.setdefault(ds, {"exact_tokens": 0, "est_tokens": 0, "messages": 0, "requests": 0, "tools": 0})
        for k in cur:
            cur[k] += b[k]
    for h in range(24):
        st_intl.hourly[h] += st_cn.hourly[h]
    return st_intl


def collect_zed_ai(home: Path, year: int) -> AgentStats:
    """采集 Zed AI（threads/threads.db）。"""
    stats = AgentStats(
        agent_id="zed_ai",
        display_name="Zed AI",
        role="Zed 编辑器内置 AI 助手",
        color="#366280",
        abbr="ZD",
    )

    db_candidates = [
        local_appdata_dir(home) / "Zed" / "threads" / "threads.db",
        home / ".local" / "share" / "zed" / "threads" / "threads.db",
    ]
    for db_path in db_candidates:
        if not db_path.is_file():
            continue
        with open_sqlite_readonly(db_path) as conn:
            if conn is None:
                continue
            tables = {
                r[0]
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            if "threads" not in tables:
                continue
            cols = {r[1] for r in conn.execute("PRAGMA table_info(threads)").fetchall()}
            ts_col = "updated_at" if "updated_at" in cols else ("created_at" if "created_at" in cols else None)
            data_col = "data" if "data" in cols else None
            if not ts_col:
                continue
            sel = f"{ts_col}, {data_col}" if data_col else f"{ts_col}, NULL"
            for ts_val, raw_data in conn.execute(f"SELECT {sel} FROM threads").fetchall():
                dt = parse_timestamp_to_local_dt(ts_val)
                if not date_in_year(dt, year):
                    continue
                stats.detected = True
                stats.sessions += 1
                est = 0
                if isinstance(raw_data, (bytes, str)):
                    txt = raw_data.decode("utf-8", errors="ignore") if isinstance(raw_data, bytes) else raw_data
                    est = estimate_tokens_from_text(txt[:200000])
                stats.estimated_tokens += est
                stats.user_messages += 1
                stats.add_daily(dt, est_tokens=est, messages=1)
    return stats

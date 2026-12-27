# -*- coding: utf-8 -*-
"""OpenAI Codex CLI 适配器：支持 .jsonl 与 .jsonl.zst 流式极速解析，无 zstd 时自动回退 state_*.sqlite。"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Iterator

from .common import (
    AgentStats,
    date_in_year,
    open_sqlite_readonly,
    parse_timestamp_to_local_dt,
)

_ITEM_RE = re.compile(rb'"item":\{"type":"([A-Za-z]+)"')
_TOOL_ITEM_TYPES = frozenset({
    "CommandExecution",
    "FileChange",
    "McpToolCall",
    "WebSearch",
    "SubAgentActivity",
    "CollabAgentToolCall",
    "imageGeneration",
    "ImageView",
    "Extension",
})
_THREAD_ID_RE = re.compile(r"rollout-[0-9T\-]+-([0-9a-f\-]{36})")


def _detect_zstd_mode() -> str:
    """探测本机可用的 Zstd 解压方式（无需强制安装第三方库）。"""
    try:
        from compression import zstd as _  # type: ignore  # Python 3.14+

        return "stdlib"
    except Exception:
        pass
    try:
        import zstandard as _  # type: ignore

        return "zstandard"
    except Exception:
        pass
    try:
        import pyzstd as _  # type: ignore

        return "pyzstd"
    except Exception:
        pass
    if shutil.which("zstd"):
        return "cli"
    return "none"


def _iter_rollout_bytes(path: Path, zstd_mode: str) -> Iterator[bytes]:
    if path.suffix.lower() != ".zst":
        try:
            with open(path, "rb") as fh:
                for ln in fh:
                    if ln:
                        yield ln
        except OSError:
            return
        return

    if zstd_mode == "stdlib":
        from compression import zstd  # type: ignore

        with zstd.open(path, "rb") as fh:
            for ln in fh:
                if ln:
                    yield ln
        return

    if zstd_mode == "zstandard":
        import zstandard  # type: ignore

        dctx = zstandard.ZstdDecompressor()
        with open(path, "rb") as fh:
            reader = dctx.stream_reader(fh)
            buf = b""
            while True:
                chunk = reader.read(4 * 1024 * 1024)
                if not chunk:
                    break
                buf += chunk
                parts = buf.split(b"\n")
                buf = parts.pop()
                for p in parts:
                    if p:
                        yield p
            if buf:
                yield buf
        return

    if zstd_mode == "pyzstd":
        import pyzstd  # type: ignore

        with pyzstd.open(path, "rb") as fh:
            for ln in fh:
                if ln:
                    yield ln
        return

    if zstd_mode == "cli":
        proc = subprocess.Popen(
            ["zstd", "-dc", "--", str(path)],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        assert proc.stdout is not None
        try:
            for ln in proc.stdout:
                if ln:
                    yield ln
        finally:
            proc.stdout.close()
            proc.wait(timeout=10)


def collect_codex_cli(home: Path, year: int) -> AgentStats:
    stats = AgentStats(
        agent_id="codex_cli",
        display_name="Codex CLI",
        role="OpenAI 终端编码代理",
        color="#2f7f6d",
        abbr="CX",
    )

    root = home / ".codex"
    if not root.is_dir():
        return stats

    rollout_files: list[Path] = []
    for sub in ("sessions", "archived_sessions"):
        sub_dir = root / sub
        if sub_dir.is_dir():
            for fp in sub_dir.rglob("*"):
                if fp.is_file() and (fp.name.endswith(".jsonl") or fp.name.endswith(".jsonl.zst")):
                    rollout_files.append(fp)

    history_file = root / "history.jsonl"
    state_dbs = sorted(root.glob("state_*.sqlite"), reverse=True)
    if not rollout_files and not history_file.is_file() and not state_dbs:
        return stats

    zstd_mode = _detect_zstd_mode()
    has_zst = any(p.name.endswith(".jsonl.zst") for p in rollout_files)
    skipped_zst_count = 0

    seen_files: set[str] = set()
    seen_resp_ids: set[str] = set()
    seen_tc_keys: set[tuple[str, int, int, int]] = set()
    parsed_thread_ids: set[str] = set()
    counted_sessions: set[str] = set()

    for fp in sorted(rollout_files):
        if fp.name in seen_files:
            continue
        seen_files.add(fp.name)

        if fp.name.endswith(".jsonl.zst") and zstd_mode == "none":
            skipped_zst_count += 1
            continue

        m_tid = _THREAD_ID_RE.search(fp.name)
        file_thread = m_tid.group(1) if m_tid else fp.stem

        session_in_year = False
        session_cwd = ""
        session_model = "codex"
        session_msgs = 0
        session_first_dt = None
        first_prompt = ""

        record_usages: list[tuple] = []
        count_usages: list[tuple] = []
        last_total_seen = 0

        try:
            for raw in _iter_rollout_bytes(fp, zstd_mode):
                # 字节级快速预过滤：跳过大体积输出帧，速度提升 ~10x
                is_tur = b'"token_usage_record"' in raw
                is_tc = (not is_tur) and (b'"token_count"' in raw)
                is_item = (not is_tur) and (not is_tc) and (b'"item_completed"' in raw)
                is_meta = (not is_tur) and (not is_tc) and (not is_item) and (
                    b'"session_meta"' in raw
                    or b'"turn_context"' in raw
                    or b'"user_message"' in raw
                    or b'"function_call"' in raw
                    or b'"custom_tool_call"' in raw
                    or (b'"response_item"' in raw and b'"role":"user"' in raw)
                )
                if not (is_tur or is_tc or is_item or is_meta):
                    continue

                if is_item:
                    mm = _ITEM_RE.search(raw)
                    if mm:
                        iname = mm.group(1).decode("ascii", errors="ignore")
                        if iname in _TOOL_ITEM_TYPES:
                            stats.add_tool(iname, ok=True)
                            if iname in ("SubAgentActivity", "CollabAgentToolCall"):
                                stats.subagent_runs += 1
                        elif iname == "UserMessage":
                            stats.user_messages += 1
                            session_msgs += 1
                    continue

                try:
                    obj = json.loads(raw)
                except Exception:
                    continue
                if not isinstance(obj, dict):
                    continue

                otype = str(obj.get("type") or "")
                payload = obj.get("payload") if isinstance(obj.get("payload"), dict) else {}
                dt = parse_timestamp_to_local_dt(obj.get("timestamp") or payload.get("timestamp"))

                if otype == "session_meta":
                    if payload.get("cwd"):
                        session_cwd = str(payload["cwd"])
                    if payload.get("model"):
                        session_model = str(payload["model"])
                    if date_in_year(dt, year):
                        session_in_year = True
                        if session_first_dt is None or (dt and dt < session_first_dt):
                            session_first_dt = dt
                    continue

                if otype == "turn_context":
                    if payload.get("model"):
                        session_model = str(payload["model"])
                    if payload.get("cwd") and not session_cwd:
                        session_cwd = str(payload["cwd"])
                    continue

                if not date_in_year(dt, year):
                    continue

                session_in_year = True
                if session_first_dt is None or (dt and dt < session_first_dt):
                    session_first_dt = dt
                stats.detected = True

                if otype == "token_usage_record":
                    resp_id = str(
                        payload.get("response_id")
                        or f"{payload.get('thread_id', file_thread)}|{obj.get('timestamp', '')}"
                    )
                    if resp_id in seen_resp_ids:
                        continue
                    seen_resp_ids.add(resp_id)
                    usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
                    model = str(payload.get("model") or session_model or "codex")
                    session_model = model
                    inp = max(0, int(usage.get("input_tokens") or 0))
                    cached = max(0, int(usage.get("cached_input_tokens") or 0))
                    out = max(0, int(usage.get("output_tokens") or 0))
                    total = max(0, int(usage.get("total_tokens") or 0)) or (inp + out)
                    if total > 0:
                        record_usages.append((dt, model, inp, out, cached, total))

                elif otype == "event_msg":
                    ptype = str(payload.get("type") or "")
                    if ptype == "token_count":
                        info = payload.get("info") if isinstance(payload.get("info"), dict) else {}
                        last_u = info.get("last_token_usage") if isinstance(info.get("last_token_usage"), dict) else None
                        tot_u = info.get("total_token_usage") if isinstance(info.get("total_token_usage"), dict) else None
                        if last_u:
                            cur_tot = int((tot_u or {}).get("total_tokens") or 0)
                            if cur_tot > 0 and cur_tot == last_total_seen:
                                continue
                            if cur_tot > 0:
                                last_total_seen = cur_tot
                            inp = max(0, int(last_u.get("input_tokens") or 0))
                            cached = max(0, int(last_u.get("cached_input_tokens") or 0))
                            out = max(0, int(last_u.get("output_tokens") or 0))
                            total = max(0, int(last_u.get("total_tokens") or 0)) or (inp + out)
                            tkey = (str(obj.get("timestamp") or ""), inp, cached, out)
                            if total > 0 and tkey not in seen_tc_keys:
                                seen_tc_keys.add(tkey)
                                count_usages.append((dt, session_model, inp, out, cached, total))
                    elif ptype == "user_message":
                        stats.user_messages += 1
                        session_msgs += 1
                        stats.add_daily(dt, messages=1)
                        if not first_prompt and payload.get("message"):
                            first_prompt = str(payload["message"]).strip().splitlines()[0][:60]

                elif otype == "response_item":
                    ptype = str(payload.get("type") or "")
                    if ptype == "message" and str(payload.get("role") or "").lower() == "user":
                        stats.user_messages += 1
                        session_msgs += 1
                        stats.add_daily(dt, messages=1)
                        if not first_prompt:
                            content = payload.get("content")
                            if isinstance(content, list):
                                for blk in content:
                                    if isinstance(blk, dict) and blk.get("text"):
                                        txt = str(blk["text"]).strip()
                                        if txt and not txt.startswith("# AGENTS"):
                                            first_prompt = txt.splitlines()[0][:60]
                                            break
                    elif ptype in ("function_call", "custom_tool_call"):
                        stats.add_tool(str(payload.get("name") or "tool"), ok=True)
                        stats.add_daily(dt, tools=1)
        except Exception:
            continue

        chosen = record_usages if record_usages else count_usages
        session_tokens = 0
        for dt, model, inp, out, cached, total in chosen:
            stats.exact_input_tokens += inp
            stats.exact_output_tokens += out
            stats.exact_cached_tokens += cached
            stats.exact_cache_prompt_tokens += inp if cached > 0 else 0
            stats.exact_total_tokens += total
            stats.requests += 1
            session_tokens += total
            stats.add_model(
                model,
                total=total,
                prompt=inp,
                completion=out,
                cached=cached,
                cache_prompt=inp if cached > 0 else 0,
                requests=1,
            )
            stats.add_daily(
                dt,
                exact_tokens=total,
                requests=1,
                context_label=f"在 Codex CLI 使用 {model}",
            )

        if session_in_year:
            parsed_thread_ids.add(file_thread)
            if file_thread not in counted_sessions:
                counted_sessions.add(file_thread)
                stats.sessions += 1
            if session_cwd:
                stats.add_project(
                    session_cwd,
                    tokens=session_tokens,
                    messages=session_msgs,
                    sessions=1,
                    dt=session_first_dt,
                    sample_title=first_prompt,
                )

    # 若环境无 zstd 解压器导致 .jsonl.zst 被跳过，自动从最新 state_*.sqlite 的 threads 表高速补齐！
    sqlite_fallback_threads = 0
    if skipped_zst_count > 0 and state_dbs:
        with open_sqlite_readonly(state_dbs[0]) as conn:
            if conn is not None:
                try:
                    cols = {r[1] for r in conn.execute("PRAGMA table_info(threads)").fetchall()}
                except Exception:
                    cols = set()
                if {"id", "tokens_used"}.issubset(cols):
                    sel_model = "model" if "model" in cols else "NULL"
                    sel_source = "source" if "source" in cols else "NULL"
                    sel_cwd = "cwd" if "cwd" in cols else "NULL"
                    sel_title = "title" if "title" in cols else "NULL"
                    sel_ts = "updated_at" if "updated_at" in cols else ("created_at" if "created_at" in cols else "NULL")
                    q = (
                        f"SELECT id, {sel_ts}, {sel_cwd}, {sel_title}, tokens_used, {sel_model}, {sel_source} "
                        "FROM threads WHERE tokens_used > 0"
                    )
                    for row in conn.execute(q).fetchall():
                        tid, ts_v, cwd, title, tused, mdl, src = row
                        tid_s = str(tid or "")
                        if tid_s in parsed_thread_ids:
                            continue
                        # 跳过子代理派生线程（避免继承父线程累计基线导致重复放大）
                        src_low = str(src or "").lower()
                        if "subagent" in src_low or "thread_spawn" in src_low or "fork" in src_low:
                            continue
                        dt = parse_timestamp_to_local_dt(ts_v)
                        if not date_in_year(dt, year):
                            continue
                        tok = max(0, int(tused or 0))
                        if tok <= 0:
                            continue
                        stats.detected = True
                        sqlite_fallback_threads += 1
                        if tid_s not in counted_sessions:
                            counted_sessions.add(tid_s)
                            stats.sessions += 1
                        stats.exact_total_tokens += tok
                        stats.exact_input_tokens += tok
                        stats.requests += 1
                        mname = str(mdl or "codex")
                        stats.add_model(mname, total=tok, prompt=tok, requests=1)
                        stats.add_daily(dt, exact_tokens=tok, requests=1, context_label=f"在 Codex CLI 使用 {mname}")
                        if cwd:
                            stats.add_project(
                                str(cwd),
                                tokens=tok,
                                messages=1,
                                sessions=1,
                                dt=dt,
                                sample_title=str(title or "")[:60],
                            )

    if stats.detected:
        if has_zst and zstd_mode != "none":
            stats.notes.append(f"读取 ~/.codex/sessions 与 archived_sessions（含 .jsonl.zst 流式解压，mode={zstd_mode}）")
        elif sqlite_fallback_threads > 0:
            stats.notes.append(
                f"未安装 zstd，已自动结合明文 .jsonl 与 {state_dbs[0].name} threads.tokens_used"
                f"（补齐 {sqlite_fallback_threads} 个压缩会话，已排除子代理派生线程防重复）"
            )
        else:
            stats.notes.append("读取 ~/.codex/sessions 明文 JSONL 精确 usage")

    # 兜底：若 sessions 空但 history.jsonl 有当年记录
    if stats.user_messages == 0 and history_file.is_file():
        try:
            with open(history_file, "r", encoding="utf-8", errors="ignore") as fh:
                for line in fh:
                    if not line.startswith("{"):
                        continue
                    try:
                        obj = json.loads(line)
                    except Exception:
                        continue
                    dt = parse_timestamp_to_local_dt(obj.get("ts") or obj.get("timestamp"))
                    if not date_in_year(dt, year):
                        continue
                    stats.detected = True
                    stats.user_messages += 1
                    stats.add_daily(dt, messages=1)
        except OSError:
            pass

    return stats

# -*- coding: utf-8 -*-
"""星瑶 AI 年度报告内置技能（skills/ai-annual-report）单元测试。"""

from __future__ import annotations

import datetime
import json
import sqlite3
import sys
from pathlib import Path

import pytest

SKILL_ROOT = Path(__file__).resolve().parents[1] / "skills" / "ai-annual-report"
SCRIPTS_DIR = SKILL_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import build_stats as builder  # noqa: E402
import collect_agent_usage as collector  # noqa: E402
import discover_agents as discoverer  # noqa: E402
import render_report as renderer  # noqa: E402


def _make_xingyao_db(db_path: Path, *, include_extra: bool = False) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_name TEXT UNIQUE,
            workdir TEXT,
            created_at TEXT,
            updated_at TEXT,
            session_uuid TEXT,
            memory_summary TEXT
        );
        CREATE TABLE messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id INTEGER,
            role TEXT,
            content TEXT
        );
        CREATE TABLE token_usage (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts INTEGER,
            date TEXT,
            provider TEXT,
            model TEXT,
            prompt_tokens INTEGER,
            completion_tokens INTEGER,
            cached_tokens INTEGER,
            total_tokens INTEGER,
            session_id TEXT
        );
        CREATE TABLE harness_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            turn_id TEXT,
            seq INTEGER,
            kind TEXT,
            tool_name TEXT,
            result_status TEXT,
            created_at TEXT
        );
        CREATE TABLE automation_runs (
            id TEXT PRIMARY KEY,
            started_at TEXT
        );
        """
    )
    conn.execute(
        "INSERT INTO sessions (session_name, workdir, created_at, updated_at, session_uuid) "
        "VALUES (?, ?, ?, ?, ?)",
        ("重构内核", r"E:\proj\demo", "2026-02-10T09:00:00", "2026-08-15T01:30:00", "uuid-1"),
    )
    conn.execute("INSERT INTO messages (session_id, role, content) VALUES (1, 'user', 'hi')")
    conn.execute("INSERT INTO messages (session_id, role, content) VALUES (1, 'user', 'next')")
    # 2026 年内 1 条十亿级精确记录 + 2025 年跨年记录（应被过滤）
    conn.execute(
        "INSERT INTO token_usage (ts, date, provider, model, prompt_tokens, completion_tokens, cached_tokens, total_tokens, session_id) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (1786728600, "2026-08-15", "deepseek", "deepseek-v4-flash", 2_000_000_000, 10_000_000, 1_900_000_000, 2_010_000_000, "重构内核"),
    )
    conn.execute(
        "INSERT INTO token_usage (ts, date, provider, model, prompt_tokens, completion_tokens, cached_tokens, total_tokens, session_id) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (1750000000, "2025-06-15", "deepseek", "deepseek-v3", 999_999, 1_000, 500_000, 1_000_999, "旧年会话"),
    )
    if include_extra:
        conn.execute(
            "INSERT INTO token_usage (ts, date, provider, model, prompt_tokens, completion_tokens, cached_tokens, total_tokens, session_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (1786815000, "2026-08-16", "gemini", "gemini-4-neon", 500_000, 50_000, 400_000, 550_000, "重构内核"),
        )
    conn.execute(
        "INSERT INTO harness_events (turn_id, seq, kind, tool_name, result_status, created_at) "
        "VALUES ('t1', 1, 'tool_finished', 'read_file', 'ok', '2026-08-15T01:31:00')"
    )
    conn.execute(
        "INSERT INTO harness_events (turn_id, seq, kind, tool_name, result_status, created_at) "
        "VALUES ('t1', 2, 'tool_finished', 'run_subagent', 'error', '2026-08-15T01:32:00')"
    )
    conn.execute("INSERT INTO automation_runs (id, started_at) VALUES ('auto-1', '2026-08-15T08:00:00')")
    conn.commit()
    conn.close()


def _seed_other_agents(home: Path, monkeypatch) -> None:
    # 1. Claude Code
    cc_file = home / ".claude" / "projects" / "p1" / "sess-cc.jsonl"
    cc_file.parent.mkdir(parents=True, exist_ok=True)
    cc_lines = [
        json.dumps({
            "type": "user",
            "timestamp": "2026-03-01T10:00:00Z",
            "cwd": str(home / "repos" / "alpha"),
            "message": {"role": "user", "content": "帮我修 bug"},
        }),
        json.dumps({
            "type": "assistant",
            "requestId": "req-1",
            "timestamp": "2026-03-01T10:01:00Z",
            "cwd": str(home / "repos" / "alpha"),
            "message": {
                "role": "assistant",
                "model": "claude-sonnet-4",
                "content": [{"type": "tool_use", "name": "Edit"}],
                "usage": {
                    "input_tokens": 1000,
                    "output_tokens": 500,
                    "cache_read_input_tokens": 3000,
                    "cache_creation_input_tokens": 200,
                },
            },
        }),
        # 相同 requestId 重复流式帧应去重
        json.dumps({
            "type": "assistant",
            "requestId": "req-1",
            "timestamp": "2026-03-01T10:01:02Z",
            "message": {
                "role": "assistant",
                "model": "claude-sonnet-4",
                "usage": {"input_tokens": 1000, "output_tokens": 500, "cache_read_input_tokens": 3000, "cache_creation_input_tokens": 200},
            },
        }),
        "{broken json line",
    ]
    cc_file.write_text("\n".join(cc_lines), encoding="utf-8")

    # 2. Codex CLI（含重复累计 token_count，验证不双计）
    cx_file = home / ".codex" / "sessions" / "2026" / "04" / "05" / "rollout-1.jsonl"
    cx_file.parent.mkdir(parents=True, exist_ok=True)
    cx_lines = [
        json.dumps({"type": "session_meta", "timestamp": "2026-04-05T14:00:00Z", "payload": {"cwd": str(home / "repos" / "beta")}}),
        json.dumps({"type": "response_item", "timestamp": "2026-04-05T14:00:05Z", "payload": {"type": "message", "role": "user", "content": [{"text": "加个单测"}]}}),
        json.dumps({"type": "event_msg", "timestamp": "2026-04-05T14:00:10Z", "payload": {"type": "token_count", "info": {"last_token_usage": {"input_tokens": 2000, "cached_input_tokens": 1000, "output_tokens": 300, "total_tokens": 2300}, "total_token_usage": {"total_tokens": 2300}}}}),
        # 相同 total_tokens 的重复快照不得双计
        json.dumps({"type": "event_msg", "timestamp": "2026-04-05T14:00:11Z", "payload": {"type": "token_count", "info": {"last_token_usage": {"input_tokens": 2000, "cached_input_tokens": 1000, "output_tokens": 300, "total_tokens": 2300}, "total_token_usage": {"total_tokens": 2300}}}}),
    ]
    cx_file.write_text("\n".join(cx_lines), encoding="utf-8")

    # 3. Antigravity
    ag_file = home / ".gemini" / "antigravity" / "brain" / "conv-1" / ".system_generated" / "logs" / "transcript.jsonl"
    ag_file.parent.mkdir(parents=True, exist_ok=True)
    ag_lines = [
        json.dumps({"type": "USER_INPUT", "source": "USER_EXPLICIT", "created_at": "2026-05-02T22:10:00Z", "content": "<USER_REQUEST>生成年度报告</USER_REQUEST>"}),
        json.dumps({"type": "MODEL_STEP", "created_at": "2026-05-02T22:10:15Z", "input_tokens": 500, "cache_read_tokens": 4500, "output_tokens": 600}),
    ]
    ag_file.write_text("\n".join(ag_lines), encoding="utf-8")

    # 4. Kiro
    kiro_dir = home / ".kiro" / "sessions" / "ws1" / "sess-1"
    kiro_dir.mkdir(parents=True, exist_ok=True)
    (kiro_dir / "session.json").write_text(
        json.dumps({
            "id": "sess-1",
            "title": "设计 API",
            "workspacePaths": [str(home / "repos" / "gamma")],
            "createdAt": "2026-06-10T11:00:00Z",
            "lastModifiedAt": "2026-06-10T11:10:00Z",
            "modelId": "claude-sonnet-4",
        }),
        encoding="utf-8",
    )
    (kiro_dir / "messages.jsonl").write_text(
        json.dumps({"id": "m1", "timestamp": "2026-06-10T11:01:00Z", "payload": {"role": "user", "content": "请设计一套优雅的接口方案"}}),
        encoding="utf-8",
    )

    # 5. Cline（放在模拟 APPDATA）
    fake_appdata = home / "AppData" / "Roaming"
    cline_task = fake_appdata / "Code" / "User" / "globalStorage" / "saoudrizwan.claude-dev" / "tasks" / "t1"
    cline_task.mkdir(parents=True, exist_ok=True)
    (cline_task / "ui_messages.json").write_text(
        json.dumps([
            {"ts": 1780272000000, "say": "user_feedback", "text": "重构样式"},
            {"ts": 1780272005000, "say": "api_req_started", "text": json.dumps({"tokensIn": 800, "tokensOut": 200, "cacheWrites": 100, "cacheReads": 900})},
        ]),
        encoding="utf-8",
    )
    monkeypatch.setenv("APPDATA", str(fake_appdata))
    monkeypatch.setenv("LOCALAPPDATA", str(home / "AppData" / "Local"))


def test_default_scope_xingyao_only_never_scans_other_agents(tmp_path, monkeypatch):
    home = tmp_path / "home"
    _make_xingyao_db(home / ".xingyaocode" / "ycode_gui.db")
    # 模拟未清理的旧目录完全相同副本，验证去重不双计
    _make_xingyao_db(home / ".ycode" / "ycode_gui.db")
    _seed_other_agents(home, monkeypatch)

    monkeypatch.delenv("XINGYAOCODE_DATA_DIR", raising=False)
    monkeypatch.delenv("YCODE_DATA_DIR", raising=False)
    monkeypatch.delenv("XINGYAOCODE_ACTIVE_DATA_DIR", raising=False)

    res = collector.collect_all_usage(
        year=2026,
        scope="xingyao-only",
        home=home,
        today=datetime.date(2026, 12, 27),
    )

    assert res["meta"]["scope"] == "xingyao-only"
    assert res["overview"]["detected_agent_count"] == 1
    assert [a["agent_id"] for a in res["agents"]] == ["xingyao"]
    # 跨 .xingyaocode 与 .ycode 相同记录已去重，且过滤掉 2025 记录
    assert res["overview"]["exact_total_tokens"] == 2_010_000_000
    assert res["overview"]["exact_cached_tokens"] == 1_900_000_000
    assert res["overview"]["total_tool_calls"] == 2
    assert res["overview"]["tool_success_calls"] == 1
    assert res["overview"]["total_subagent_runs"] == 1
    assert res["overview"]["total_automation_runs"] == 1
    # 其他 Agent 全部标记未包含在扫描范围
    other_reg = [r for r in res["scanned_registry"] if r["agent_id"] != "xingyao"]
    assert all(r["scope_included"] is False and r["detected"] is False for r in other_reg)


def test_scope_all_collects_multiple_agents_with_exact_and_estimated_split(tmp_path, monkeypatch):
    home = tmp_path / "home"
    _make_xingyao_db(home / ".xingyaocode" / "ycode_gui.db", include_extra=True)
    _seed_other_agents(home, monkeypatch)

    monkeypatch.delenv("XINGYAOCODE_DATA_DIR", raising=False)
    monkeypatch.delenv("YCODE_DATA_DIR", raising=False)
    monkeypatch.delenv("XINGYAOCODE_ACTIVE_DATA_DIR", raising=False)

    res = collector.collect_all_usage(
        year=2026,
        scope="all",
        home=home,
        today=datetime.date(2026, 12, 27),
    )

    ids = {a["agent_id"] for a in res["agents"]}
    assert {"xingyao", "claude_code", "codex_cli", "antigravity", "kiro", "cline"}.issubset(ids)

    by_id = {a["agent_id"]: a for a in res["agents"]}
    assert by_id["xingyao"]["exact_total_tokens"] == 2_010_550_000
    assert by_id["claude_code"]["exact_total_tokens"] == 4700  # 去重后单次 req-1
    assert by_id["codex_cli"]["exact_total_tokens"] == 2300  # 累计快照不双计
    assert by_id["antigravity"]["exact_total_tokens"] == 5600
    assert by_id["cline"]["exact_total_tokens"] == 2000
    assert by_id["kiro"]["accuracy"] == "estimated"
    assert by_id["kiro"]["estimated_tokens"] > 0

    assert res["meta"]["first_active_date"] == "2026-03-01"
    assert res["overview"]["estimated_tokens"] > 0
    assert res["overview"]["total_tokens"] == (
        res["overview"]["exact_total_tokens"] + res["overview"]["estimated_tokens"]
    )


def test_render_report_is_offline_xss_safe_and_contains_disclaimer(tmp_path, monkeypatch):
    home = tmp_path / "home"
    _make_xingyao_db(home / ".xingyaocode" / "ycode_gui.db")
    monkeypatch.delenv("XINGYAOCODE_DATA_DIR", raising=False)
    monkeypatch.delenv("YCODE_DATA_DIR", raising=False)
    monkeypatch.delenv("XINGYAOCODE_ACTIVE_DATA_DIR", raising=False)

    stats = collector.collect_all_usage(
        year=2026,
        scope="xingyao-only",
        home=home,
        today=datetime.date(2026, 12, 27),
    )
    html_out = renderer.render_annual_report(
        stats,
        narrative={
            "annual_title": '架构师</script><img src=x onerror=alert(1)>',
            "closing_letter": "星瑶陪你走过一整年。",
        },
    )

    assert "<!DOCTYPE html>" in html_out
    assert "data:image/webp;base64," in html_out
    assert "并非绝对准确" in html_out
    assert "https://" not in html_out
    assert 'src="http://' not in html_out and 'href="http://' not in html_out
    assert "</script><img" not in html_out
    assert "\\u003c/script\\u003e" in html_out


def test_builtin_skill_is_discoverable_and_contains_mandatory_rules():
    skill_md = SKILL_ROOT / "SKILL.md"
    text = skill_md.read_text(encoding="utf-8")
    assert "name: ai-annual-report" in text
    assert "生成我的年度报告" in text
    assert "ask_user" in text
    assert "无论当前是什么权限模式" in text
    assert "并非绝对准确" in text
    assert "collect_agent_usage.py" in text
    assert "build_stats.py" in text
    assert "plan_write" in text


def test_fast_parallel_adapters_cover_zcode_sqlite_kimi_workbuddy_and_codex_sqlite_fallback(tmp_path, monkeypatch):
    home = tmp_path / "home"
    _make_xingyao_db(home / ".ycode" / "ycode_gui.db")

    # 1. ZCode db.sqlite（model_usage + 早期会话 message.tokens 不重复）
    zc_db = home / ".zcode" / "cli" / "db" / "db.sqlite"
    zc_db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(zc_db)
    conn.executescript(
        """
        CREATE TABLE session (id TEXT PRIMARY KEY, directory TEXT, title TEXT);
        CREATE TABLE model_usage (
            session_id TEXT, model_id TEXT, status TEXT, started_at INTEGER,
            input_tokens INTEGER, output_tokens INTEGER, cache_read_input_tokens INTEGER,
            provider_total_tokens INTEGER, computed_total_tokens INTEGER
        );
        CREATE TABLE message (session_id TEXT, time_created INTEGER, data TEXT);
        CREATE TABLE tool_usage (tool_name TEXT, status TEXT);
        """
    )
    conn.execute("INSERT INTO session VALUES ('s1', 'E:\\\\proj\\\\demo', '新会话')")
    conn.execute("INSERT INTO session VALUES ('s2', 'E:\\\\proj\\\\demo', '旧会话')")
    conn.execute(
        "INSERT INTO model_usage VALUES ('s1', 'glm-5', 'completed', 1789000000000, 10000, 500, 8000, 10500, 10500)"
    )
    # s1 已在 model_usage 中，其 message.tokens 不得重复计入；s2 不在 model_usage 中，应补入
    conn.execute(
        "INSERT INTO message VALUES ('s1', 1789000000000, ?)",
        (json.dumps({"role": "assistant", "modelId": "glm-5", "tokens": {"input": 10000, "output": 500, "total": 10500}}),),
    )
    conn.execute(
        "INSERT INTO message VALUES ('s2', 1785000000000, ?)",
        (json.dumps({"role": "assistant", "modelId": "glm-4.5", "tokens": {"input": 20000, "output": 1000, "cache": {"read": 15000}, "total": 21000}}),),
    )
    conn.execute("INSERT INTO tool_usage VALUES ('read_file', 'completed')")
    conn.commit()
    conn.close()

    # 2. Kimi CLI wire.jsonl（按 message_id 去重）
    km_file = home / ".kimi" / "sessions" / "u1" / "sess1" / "wire.jsonl"
    km_file.parent.mkdir(parents=True, exist_ok=True)
    km_lines = [
        json.dumps({"timestamp": 1782821151.0, "message": {"type": "TurnBegin", "payload": {}}}),
        json.dumps({"timestamp": 1782821152.0, "message": {"type": "StatusUpdate", "payload": {"message_id": "m1", "token_usage": {"input_other": 1000, "input_cache_read": 4000, "input_cache_creation": 0, "output": 200}}}}),
        json.dumps({"timestamp": 1782821153.0, "message": {"type": "StatusUpdate", "payload": {"message_id": "m1", "token_usage": {"input_other": 1000, "input_cache_read": 4000, "input_cache_creation": 0, "output": 200}}}}),
    ]
    km_file.write_text("\n".join(km_lines), encoding="utf-8")

    # 3. WorkBuddy jsonl
    wb_file = home / ".workbuddy" / "projects" / "p1" / "s1.jsonl"
    wb_file.parent.mkdir(parents=True, exist_ok=True)
    wb_file.write_text(
        json.dumps({
            "type": "model-usage",
            "timestamp": 1786000000000,
            "sessionId": "s1",
            "providerData": {
                "model": "hy4-flash",
                "conversationRequestId": "r1",
                "stepSeq": 1,
                "rawUsage": {"prompt_tokens": 5000, "completion_tokens": 300, "total_tokens": 5300},
            },
        }) + "\n",
        encoding="utf-8",
    )

    # 4. Codex 压缩 .jsonl.zst + state_5.sqlite（模拟无 zstd 环境自动回退，且排除 subagent 线程）
    zst_stub = home / ".codex" / "sessions" / "2026" / "08" / "01" / "rollout-2026-08-01T10-00-00-11111111-1111-1111-1111-111111111111.jsonl.zst"
    zst_stub.parent.mkdir(parents=True, exist_ok=True)
    zst_stub.write_bytes(b"fake-zst")
    cx_db = home / ".codex" / "state_5.sqlite"
    conn = sqlite3.connect(cx_db)
    conn.executescript(
        "CREATE TABLE threads (id TEXT PRIMARY KEY, updated_at INTEGER, cwd TEXT, title TEXT, tokens_used INTEGER, model TEXT, source TEXT);"
    )
    conn.execute("INSERT INTO threads VALUES ('t-main', 1786000000, 'E:\\\\proj\\\\demo', '主线程', 500000, 'gpt-6', 'cli')")
    conn.execute("INSERT INTO threads VALUES ('t-sub', 1786000001, 'E:\\\\proj\\\\demo', '子线程', 480000, 'gpt-6', 'subagent_thread_spawn')")
    conn.commit()
    conn.close()

    monkeypatch.delenv("XINGYAOCODE_DATA_DIR", raising=False)
    monkeypatch.delenv("YCODE_DATA_DIR", raising=False)
    monkeypatch.delenv("XINGYAOCODE_ACTIVE_DATA_DIR", raising=False)
    monkeypatch.setenv("APPDATA", str(home / "AppData" / "Roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(home / "AppData" / "Local"))

    import adapters.codex_cli as codex_mod
    monkeypatch.setattr(codex_mod, "_detect_zstd_mode", lambda: "none")

    export_dir = tmp_path / "exported_agents"
    res = collector.collect_all_usage(
        year=2026,
        scope="all",
        home=home,
        today=datetime.date(2026, 12, 27),
        export_agents_dir=export_dir,
    )
    by_id = {a["agent_id"]: a for a in res["agents"]}
    assert by_id["zcode"]["exact_total_tokens"] == 31500
    assert by_id["kimi_cli"]["exact_total_tokens"] == 5200
    assert by_id["workbuddy"]["exact_total_tokens"] == 5300
    assert by_id["codex_cli"]["exact_total_tokens"] == 500000  # 排除了 subagent_thread_spawn
    assert (export_dir / "zcode.json").is_file()
    assert (export_dir / "kimi_cli.json").is_file()

    # 验证导出目录可直接喂给 build_stats.py 做增量合并（模拟 AI 补录 1 个陌生 Agent）
    (export_dir / "my_new_ai.json").write_text(
        json.dumps({"agent_id": "my_new_ai", "display_name": "MyNewAI", "accuracy": "exact", "exact_total_tokens": 99999, "requests": 5, "daily": {"2026-10-01": {"exact_tokens": 99999, "requests": 5}}}),
        encoding="utf-8",
    )
    merged, _ = builder.build_annual_stats(
        year=2026,
        scope="all",
        agent_dicts=builder._load_agent_jsons(export_dir, []),
        include_xingyao=False,
        today=datetime.date(2026, 12, 27),
    )
    merged_ids = {a["agent_id"] for a in merged["agents"]}
    assert {"xingyao", "zcode", "kimi_cli", "workbuddy", "codex_cli", "my_new_ai"}.issubset(merged_ids)
    assert merged["overview"]["exact_total_tokens"] == res["overview"]["exact_total_tokens"] + 99999


def test_discover_local_agents_finds_known_and_unknown_ai_dirs_and_skips_secrets(tmp_path, monkeypatch):
    home = tmp_path / "home"
    _make_xingyao_db(home / ".ycode" / "ycode_gui.db")
    _seed_other_agents(home, monkeypatch)

    # 新增一个未在已知表里的自定义 AI 工具目录 + 凭据文件（必须被过滤）
    custom_dir = home / ".my-new-ai-coder"
    custom_dir.mkdir(parents=True, exist_ok=True)
    (custom_dir / "sessions.jsonl").write_text('{"ts":1}\n', encoding="utf-8")
    (custom_dir / ".env").write_text("SECRET_KEY=topsecret", encoding="utf-8")
    (custom_dir / "auth.json").write_text('{"token":"abc"}', encoding="utf-8")

    # 新增一个普通非 AI 点目录（进入 other_home_dotfiles 供 AI 人工复核）
    (home / ".mystery_tool").mkdir(parents=True, exist_ok=True)

    res = discoverer.discover_local_agents(year=2026, home=home)
    found_ids = {item["agent_id"] for item in res["known_agents_found"]}
    assert {"xingyao", "claude_code", "codex_cli", "antigravity", "kiro", "cline"}.issubset(found_ids)

    extra_names = {item["name"] for item in res["extra_ai_suspects"]}
    assert ".my-new-ai-coder" in extra_names
    custom_entry = next(x for x in res["extra_ai_suspects"] if x["name"] == ".my-new-ai-coder")
    top_rels = {f["rel"] for f in custom_entry["top_data_files"]}
    assert "sessions.jsonl" in top_rels
    assert ".env" not in top_rels
    assert "auth.json" not in top_rels

    other_dots = {item["name"] for item in res["other_home_dotfiles"]}
    assert ".mystery_tool" in other_dots


def test_build_annual_stats_merges_ai_findings_and_warns_unaccounted_dirs(tmp_path, monkeypatch):
    home = tmp_path / "home"
    _make_xingyao_db(home / ".ycode" / "ycode_gui.db")
    monkeypatch.delenv("XINGYAOCODE_DATA_DIR", raising=False)
    monkeypatch.delenv("YCODE_DATA_DIR", raising=False)
    monkeypatch.delenv("XINGYAOCODE_ACTIVE_DATA_DIR", raising=False)

    fake_discovery = {
        "known_agents_found": [
            {"agent_id": "xingyao", "display_name": "星瑶Code", "year_mb": 12.0, "year_file_count": 3},
            {"agent_id": "cursor", "display_name": "Cursor", "year_mb": 18.5, "year_file_count": 20},
            {"agent_id": "trae", "display_name": "Trae / Trae CN", "year_mb": 9.2, "year_file_count": 12},
        ],
        "known_agents_missing": ["Windsurf"],
    }

    ai_agents = [
        {
            "agent_id": "cursor",
            "display_name": "Cursor",
            "role": "AI 原生编辑器",
            "accuracy": "estimated",
            "estimated_tokens": 3_500_000,
            "requests": 140,
            "user_messages": 120,
            "sessions": 22,
            "daily": {"2026-07-01": {"est_tokens": 3_500_000, "messages": 120, "requests": 140}},
            "projects": [{"path": r"E:\proj\demo", "tokens": 3_500_000, "messages": 120, "sessions": 22, "active_days": 5}],
            "note": "读取自 AppData/Roaming/Cursor/User/globalStorage/state.vscdb",
        },
        {
            "agent_id": "my_custom_bot",
            "display_name": "MyCustomBot",
            "accuracy": "metadata_only",
            "sessions": 8,
            "active_dates": ["2026-09-10"],
            "note": "已检测到本地目录，但日志加密未落盘明文 Token",
        },
    ]

    stats, warnings = builder.build_annual_stats(
        year=2026,
        scope="all",
        agent_dicts=ai_agents,
        include_xingyao=True,
        home=home,
        today=datetime.date(2026, 12, 27),
        discovery=fake_discovery,
    )

    ids = {a["agent_id"] for a in stats["agents"]}
    assert ids == {"xingyao", "cursor", "my_custom_bot"}
    assert stats["overview"]["exact_total_tokens"] == 2_010_000_000
    assert stats["overview"]["estimated_tokens"] == 3_500_000
    assert stats["overview"]["total_tokens"] == 2_013_500_000
    # 跨星瑶与 Cursor 同一项目路径 E:\proj\demo 应合并为一个项目
    demo_proj = next(p for p in stats["projects"] if p["name"] == "demo")
    assert set(demo_proj["agents"]) == {"星瑶Code", "Cursor"}
    # Trae 在 discovery 里有 9.2 MB 本年文件却未提供统计，应触发遗漏告警
    assert any("Trae" in w for w in warnings)
    assert not any("Cursor" in w for w in warnings)

    # 验证渲染动态 Agent + metadata_only + note 无报错
    html_out = renderer.render_annual_report(stats)
    assert "MyCustomBot" in html_out
    assert "日志加密未落盘明文 Token" in html_out


def test_annual_report_plugin_registers_in_default_registry_and_enforces_consent_gate(tmp_path, monkeypatch):
    from core.tool_registry import build_default_registry
    from core.turn_undo.service import validate_recorder_coverage

    registry = build_default_registry()
    spec = registry.get("annual_report")
    assert spec is not None
    assert spec.read_only is False
    assert spec.mutates_files is False
    assert spec.requires_permission is True
    # 绝不破坏按回合撤销录制器覆盖契约
    assert validate_recorder_coverage(registry) == []

    # 硬门禁：未显式传入 user_approved_other_agents=True 时，scope='all' 必须被代码层拒绝
    blocked = spec.execute(action="collect", year=2026, scope="all", user_approved_other_agents=False)
    assert blocked.is_error is True
    assert "ask_user" in blocked.content

    # 完整进程内闭环：collect -> merge(extra_agents) -> render(narrative)
    home = tmp_path / "home"
    _make_xingyao_db(home / ".ycode" / "ycode_gui.db")
    _seed_other_agents(home, monkeypatch)
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("XINGYAOCODE_DATA_DIR", raising=False)
    monkeypatch.delenv("YCODE_DATA_DIR", raising=False)
    monkeypatch.delenv("XINGYAOCODE_ACTIVE_DATA_DIR", raising=False)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))

    wdir = tmp_path / "work"
    res_col = spec.execute(
        action="collect",
        year=2026,
        scope="all",
        user_approved_other_agents=True,
        work_dir=str(wdir),
        include_disk_audit=False,
    )
    assert res_col.is_error is False
    col_data = json.loads(res_col.content)
    assert col_data["ok"] is True
    assert col_data["overview"]["exact_total_tokens"] >= 2_010_000_000
    assert Path(col_data["stats_path"]).is_file()

    # 增量合并 AI 补查的陌生 Agent
    res_merge = spec.execute(
        action="merge",
        year=2026,
        scope="all",
        agents_dir=col_data["agents_dir"],
        stats_path=col_data["stats_path"],
        extra_agents=[
            {
                "agent_id": "brand_new_agent",
                "display_name": "BrandNewAgent",
                "accuracy": "exact",
                "exact_total_tokens": 123456,
                "requests": 12,
                "daily": {"2026-11-11": {"exact_tokens": 123456, "requests": 12}},
                "note": "AI 实地补查所得",
            }
        ],
    )
    assert res_merge.is_error is False
    merge_data = json.loads(res_merge.content)
    merged_ids = {a["agent_id"] for a in merge_data["agents"]}
    assert "brand_new_agent" in merged_ids
    assert merge_data["overview"]["exact_total_tokens"] == col_data["overview"]["exact_total_tokens"] + 123456

    # 直接传入 narrative 对象渲染离线单文件 HTML
    out_html = tmp_path / "out" / "星瑶-2026-AI年度报告.html"
    res_ren = spec.execute(
        action="render",
        year=2026,
        stats_path=merge_data["stats_path"],
        output_path=str(out_html),
        narrative={
            "annual_title": "十亿级星轨指挥官",
            "closing_letter": "换了电脑也能一键出年报。",
        },
    )
    assert res_ren.is_error is False
    ren_data = json.loads(res_ren.content)
    assert ren_data["ok"] is True
    assert str(ren_data.get("file_url") or "").startswith("file:///")
    assert out_html.is_file()
    html_text = out_html.read_text(encoding="utf-8")
    assert "BrandNewAgent" in html_text
    assert "十亿级星轨指挥官" in html_text
    assert "并非绝对准确" in html_text


def test_normalize_project_path_strips_windows_extended_prefix():
    from adapters.common import normalize_project_path

    p1, n1 = normalize_project_path(r"\\?\E:\fch\Y-code_tui")
    p2, n2 = normalize_project_path(r"E:\fch\Y-code_tui")
    assert p1 == p2
    assert n1 == n2 == "Y-code_tui"

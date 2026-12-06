from __future__ import annotations

import json
from pathlib import Path

from core.project_prompt_suggestions import build_workspace_prompt_suggestions


def test_empty_and_missing_workdir_return_empty_while_global_returns_free_chat(tmp_path: Path) -> None:
    assert build_workspace_prompt_suggestions("") == []
    assert build_workspace_prompt_suggestions(str(tmp_path / "missing")) == []

    global_items = build_workspace_prompt_suggestions("GLOBAL")
    assert len(global_items) == 3
    assert [item["id"] for item in global_items] == [
        "global-brainstorm",
        "global-writing",
        "global-daily",
    ]

    followup_items = build_workspace_prompt_suggestions(
        "global",
        recent_session_titles=["新会话", "研究一下 AI 工作流优化"],
    )
    assert len(followup_items) == 3
    assert followup_items[0]["id"] == "global-followup"
    assert "研究一下 AI 工作流" in followup_items[0]["label"]
    assert "研究一下 AI 工作流优化" in followup_items[0]["prompt"]


def test_novel_workspace_suggestions_reflect_book_and_chapters(tmp_path: Path) -> None:
    novel_dir = tmp_path / "novel_a"
    novel_dir.mkdir()
    (novel_dir / ".novel.json").write_text(
        json.dumps({"schema": 1, "title": "修仙债主"}, ensure_ascii=False),
        encoding="utf-8",
    )
    body_dir = novel_dir / "正文"
    body_dir.mkdir()
    (body_dir / "第001章_开篇.md").write_text("第一章正文", encoding="utf-8")
    (body_dir / "第002章_入宗.md").write_text("第二章正文", encoding="utf-8")
    track_dir = novel_dir / "追踪"
    track_dir.mkdir()
    (track_dir / "tracking-state.json").write_text("{}", encoding="utf-8")

    items = build_workspace_prompt_suggestions(str(novel_dir))
    assert 2 <= len(items) <= 3
    labels = " | ".join(i["label"] for i in items)
    assert "修仙债主" in labels
    assert "2 章" in labels
    assert items[-1]["id"] == "novel-next"


def test_code_workspace_prefers_git_conflicts_and_dirty_state(tmp_path: Path) -> None:
    (tmp_path / "package.json").write_text('{"scripts":{"test":"vitest"}}', encoding="utf-8")
    (tmp_path / "tests").mkdir()

    dirty_items = build_workspace_prompt_suggestions(
        str(tmp_path),
        git_snapshot={
            "branch_name": "dev",
            "staged": [{"path": "a.ts"}],
            "unstaged": [{"path": "b.ts"}],
            "untracked": [],
            "conflicts": [],
            "ahead": 0,
        },
    )
    assert dirty_items[0]["id"] == "git-dirty"
    assert "2 处未提交改动" in dirty_items[0]["label"]
    assert any(item["id"] == "code-tests" for item in dirty_items)

    conflict_items = build_workspace_prompt_suggestions(
        str(tmp_path),
        git_snapshot={
            "branch_name": "dev",
            "staged": [],
            "unstaged": [],
            "untracked": [],
            "conflicts": [{"path": "x.ts", "kind": "both_modified"}],
            "ahead": 0,
        },
    )
    assert conflict_items[0]["id"] == "git-conflicts"
    assert "1 个 Git 合并冲突" in conflict_items[0]["label"]


def test_general_workspace_uses_files_and_recent_session(tmp_path: Path) -> None:
    empty_dir = tmp_path / "empty_ws"
    empty_dir.mkdir()
    assert build_workspace_prompt_suggestions(str(empty_dir)) == []

    docs_dir = tmp_path / "docs_ws"
    docs_dir.mkdir()
    (docs_dir / "notes.md").write_text("笔记", encoding="utf-8")
    (docs_dir / "plan.txt").write_text("计划", encoding="utf-8")

    items = build_workspace_prompt_suggestions(
        str(docs_dir),
        recent_session_titles=["整理季度汇报重点"],
    )
    ids = [item["id"] for item in items]
    assert "dir-overview" in ids
    assert "dir-docs" in ids
    assert "recent-followup" in ids


def test_code_workspace_tier1_uses_changed_areas_and_recent_session(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "demo"\n', encoding="utf-8")
    (tmp_path / "tests").mkdir()
    (tmp_path / "CHANGELOG.md").write_text("# Changelog\n", encoding="utf-8")

    # 未修改 CHANGELOG 时，第 3 个槽位优先延续最近会话，且 prompt 点出改动模块
    items = build_workspace_prompt_suggestions(
        str(tmp_path),
        git_snapshot={
            "branch_name": "dev",
            "staged": [{"path": "core/tokenrhythm_auth.py"}],
            "unstaged": [{"path": "frontend/TurnGroup.vue"}],
            "untracked": [],
            "conflicts": [],
            "ahead": 0,
        },
        recent_session_titles=["排查登录保活与多账号边界"],
    )
    assert len(items) == 3
    assert items[0]["id"] == "git-dirty"
    assert "tokenrhythm_auth.py" in items[0]["prompt"]
    assert "TurnGroup.vue" in items[0]["prompt"]
    assert "tokenrhythm_auth.py" in items[1]["prompt"]
    assert items[2]["id"] == "recent-followup"
    assert "排查登录保活" in items[2]["label"]

    # 明确修改了 CHANGELOG.md 时，第 3 个槽位优先回归更新日志核对
    release_items = build_workspace_prompt_suggestions(
        str(tmp_path),
        git_snapshot={
            "branch_name": "dev",
            "staged": [{"path": "CHANGELOG.md"}],
            "unstaged": [{"path": "core/a.py"}, {"path": "core/b.py"}, {"path": "tests/t.py"}],
            "untracked": [],
            "conflicts": [],
            "ahead": 0,
        },
        recent_session_titles=["排查登录保活"],
    )
    assert release_items[2]["id"] == "code-release"
    assert "core" in release_items[0]["prompt"]


def test_context_fingerprint_and_prompt_generation(monkeypatch, tmp_path: Path) -> None:
    import core.project_prompt_suggestions as pps

    (tmp_path / "pyproject.toml").write_text('[project]\nname = "demo"\n', encoding="utf-8")
    (tmp_path / "tests").mkdir()

    ctx_a = pps.collect_workspace_prompt_context(
        str(tmp_path),
        git_snapshot={
            "branch_name": "dev",
            "staged": [{"path": "core/auth.py"}],
            "unstaged": [],
            "untracked": [],
            "conflicts": [],
            "ahead": 1,
            "behind": 0,
        },
        recent_sessions=[
            {
                "title": "排查登录保活",
                "user_excerpt": "为什么重新登录会覆盖旧 key",
                "assistant_excerpt": "已改为按账号维度隔离绑定",
            }
        ],
        active_plan_items=["补齐多账号切换单测"],
        recent_commits=["fix: keepalive per-account key binding"],
    )
    fp_a1 = pps.compute_workspace_prompt_fingerprint(str(tmp_path), ctx_a)
    fp_a2 = pps.compute_workspace_prompt_fingerprint(str(tmp_path) + "\\", ctx_a)
    assert fp_a1 == fp_a2
    assert ctx_a["project_kind"] == "code"
    assert ctx_a["git"]["changed_files"] == ["core/auth.py"]

    ctx_b = pps.collect_workspace_prompt_context(
        str(tmp_path),
        git_snapshot={
            "branch_name": "dev",
            "staged": [{"path": "core/other.py"}],
            "unstaged": [],
            "untracked": [],
            "conflicts": [],
            "ahead": 1,
            "behind": 0,
        },
    )
    fp_b = pps.compute_workspace_prompt_fingerprint(str(tmp_path), ctx_b)
    assert fp_a1 != fp_b

    prompt = pps.build_workspace_suggestions_prompt(ctx_a, avoid_labels=["旧建议一"])
    assert "core/auth.py" in prompt
    assert "排查登录保活" in prompt
    assert "补齐多账号切换单测" in prompt
    assert "fix: keepalive per-account key binding" in prompt
    assert "旧建议一" in prompt

    captured: dict = {}

    class _FakeChoice:
        def __init__(self, content: str):
            self.message = type("M", (), {"content": content})()

    class _FakeResp:
        def __init__(self, content: str):
            self.choices = [_FakeChoice(content)]

    def _fake_completion(**kwargs):
        captured.update(kwargs)
        return _FakeResp(
            '<think>思考</think>```json\n'
            '[{"label":"旧建议一","prompt":"应被避开的建议"},'
            '{"label":"核对账号切换测试","prompt":"补齐 tokenrhythm 多账号切换与回收的边界测试用例"},'
            '{"label":"检查 dev 待推提交","prompt":"查看当前领先远端的 1 个提交差异，确认是否缺漏"},'
            '{"label":"梳理认证模块入口","prompt":"整理 core/auth.py 的关键调用链与异常处理"}]\n'
            '```'
        )

    monkeypatch.setattr(pps, "native_completion", _fake_completion)
    ai_items = pps.generate_workspace_prompt_suggestions(
        "glm-5.3",
        "k",
        "https://example.invalid",
        ctx_a,
        avoid_labels=["旧建议一"],
    )
    assert "max_tokens" not in captured
    assert len(ai_items) == 3
    assert [i["id"] for i in ai_items] == ["ai-ws-1", "ai-ws-2", "ai-ws-3"]
    assert all(i["label"] != "旧建议一" for i in ai_items)

    def _broken_completion(**_kwargs):
        raise RuntimeError("network error")

    monkeypatch.setattr(pps, "native_completion", _broken_completion)
    assert pps.generate_workspace_prompt_suggestions("glm-5.3", "k", "", ctx_a) == []


def test_gui_bridge_workspace_prompt_cache_async_and_force_refresh(
    monkeypatch, tmp_path: Path
) -> None:
    import threading
    import gui_bridge
    import core.project_prompt_suggestions as pps

    (tmp_path / "pyproject.toml").write_text('[project]\nname = "demo"\n', encoding="utf-8")
    (tmp_path / "tests").mkdir()

    class _FakeMemory:
        def get_all_sessions(self, **_kwargs):
            return [{"name": "s1", "title": "排查登录保活"}]

        def get_history(self, _name):
            return [
                {"role": "user", "content": "修复掉线问题"},
                {"role": "assistant", "content": "已完成重连与凭证隔离改造"},
            ]

    events: list[tuple[str, dict]] = []
    done = threading.Event()
    calls: list[list[str] | None] = []

    monkeypatch.setattr(gui_bridge, "_WORKSPACE_PROMPT_AI_DEBOUNCE_SECONDS", 0.0)
    monkeypatch.setattr(
        gui_bridge,
        "get_active_model",
        lambda _sess=None: {"litellm_model": "deepseek-chat", "api_key": "k", "base_url": ""},
    )
    monkeypatch.setattr(pps, "collect_recent_git_commits", lambda *_a, **_kw: ["feat: ai prompts"])

    def _fake_generate(_m, _k, _b, _ctx, **kwargs):
        avoid = kwargs.get("avoid_labels")
        calls.append(list(avoid) if avoid else None)
        idx = len(calls)
        return [
            {"id": f"ai-ws-1", "label": f"智能建议{idx}-A", "prompt": f"执行第 {idx} 轮 A 检查"},
            {"id": f"ai-ws-2", "label": f"智能建议{idx}-B", "prompt": f"执行第 {idx} 轮 B 检查"},
            {"id": f"ai-ws-3", "label": f"智能建议{idx}-C", "prompt": f"执行第 {idx} 轮 C 检查"},
        ]

    monkeypatch.setattr(gui_bridge, "generate_workspace_prompt_suggestions", _fake_generate)

    bridge = gui_bridge.ApiBridge.__new__(gui_bridge.ApiBridge)
    bridge._memory = _FakeMemory()
    bridge._current_session = ""
    bridge._shutting_down = False
    bridge.emit_event = lambda ev_type, payload: (
        events.append((ev_type, payload)),
        done.set(),
    )

    snap = {
        "branch_name": "dev",
        "staged": [{"path": "core/auth.py"}],
        "unstaged": [],
        "untracked": [],
        "conflicts": [],
        "ahead": 0,
    }

    # 1. 首次请求立即返回本地启发式结果，同时后台触发 AI 增强
    first = bridge.get_workspace_prompt_suggestions(str(tmp_path), git_snapshot=snap)
    assert first["ok"] is True
    assert first["source"] == "heuristic"
    assert first["refreshing"] is True
    assert first["suggestions"][0]["id"] == "git-dirty"
    assert done.wait(timeout=3.0)

    assert len(events) == 1
    ev_type, payload = events[0]
    assert ev_type == "workspace_prompt_suggestions_updated"
    assert payload["source"] == "ai"
    assert payload["refreshing"] is False
    assert payload["suggestions"][0]["label"] == "智能建议1-A"

    # 2. 同指纹再次请求直接命中缓存，不再调用 AI
    second = bridge.get_workspace_prompt_suggestions(str(tmp_path), git_snapshot=snap)
    assert second["ok"] is True
    assert second["source"] == "ai"
    assert second["refreshing"] is False
    assert second["suggestions"][0]["label"] == "智能建议1-A"
    assert len(calls) == 1

    # 3. 强制换一批：先返回现有 AI 建议并标 refreshing=True，传入 avoid_labels 重新生成
    done.clear()
    third = bridge.get_workspace_prompt_suggestions(
        str(tmp_path), git_snapshot=snap, force_refresh=True
    )
    assert third["refreshing"] is True
    assert third["suggestions"][0]["label"] == "智能建议1-A"
    assert done.wait(timeout=3.0)
    assert len(calls) == 2
    assert calls[1] == ["智能建议1-A", "智能建议1-B", "智能建议1-C"]
    assert events[-1][1]["suggestions"][0]["label"] == "智能建议2-A"


def test_global_free_chat_context_cache_and_async_event(monkeypatch) -> None:
    import threading
    import gui_bridge
    import core.project_prompt_suggestions as pps

    class _FakeMemory:
        def get_all_sessions(self, **_kwargs):
            return [
                {"name": "g1", "title": "周报结构整理", "workdir": "GLOBAL"},
                {"name": "p1", "title": "代码改造", "workdir": "E:\\work\\demo_proj"},
            ]

        def get_history(self, _name):
            return [
                {"role": "user", "content": "帮我定个周报框架"},
                {"role": "assistant", "content": "建议分成进展、风险与下周计划三段"},
            ]

    monkeypatch.setattr(gui_bridge, "_WORKSPACE_PROMPT_AI_DEBOUNCE_SECONDS", 0.0)
    monkeypatch.setattr(
        gui_bridge,
        "get_active_model",
        lambda _sess=None: {"litellm_model": "deepseek-chat", "api_key": "k", "base_url": ""},
    )

    try:
        import core.memory_kairos as mk
        monkeypatch.setattr(mk, "_read_memory_index_for_dream", lambda: "- 偏好简洁清单体输出")
    except Exception:
        pass

    captured_ctx: list[dict] = []
    events: list[tuple[str, dict]] = []
    done = threading.Event()

    def _fake_generate(_m, _k, _b, ctx, **kwargs):
        captured_ctx.append(ctx)
        return [
            {"id": "ai-ws-1", "label": "继续完善周报正文", "prompt": "按上次的三段框架写出这周工作周报"},
            {"id": "ai-ws-2", "label": "拆解下周优先事项", "prompt": "列出下周最需要推进的 3 件事"},
            {"id": "ai-ws-3", "label": "提炼项目进展摘要", "prompt": "帮我总结近期重点思路"},
        ]

    monkeypatch.setattr(gui_bridge, "generate_workspace_prompt_suggestions", _fake_generate)

    bridge = gui_bridge.ApiBridge.__new__(gui_bridge.ApiBridge)
    bridge._memory = _FakeMemory()
    bridge._current_session = ""
    bridge._shutting_down = False
    bridge.emit_event = lambda ev_type, payload: (
        events.append((ev_type, payload)),
        done.set(),
    )

    res = bridge.get_workspace_prompt_suggestions("GLOBAL")
    assert res["ok"] is True
    assert res["workdir"] == "GLOBAL"
    assert res["source"] == "heuristic"
    assert res["refreshing"] is True
    assert res["suggestions"][0]["id"] == "global-followup"
    assert done.wait(timeout=3.0)

    assert len(captured_ctx) == 1
    assert captured_ctx[0]["project_kind"] == "global"
    assert captured_ctx[0].get("memory_notes") == ["偏好简洁清单体输出"]
    assert captured_ctx[0].get("recent_projects") == ["demo_proj"]
    prompt = pps.build_workspace_suggestions_prompt(captured_ctx[0])
    assert "偏好简洁清单体输出" in prompt
    assert "周报结构整理" in prompt

    assert events[-1][0] == "workspace_prompt_suggestions_updated"
    assert events[-1][1]["workdir"] == "GLOBAL"
    assert events[-1][1]["source"] == "ai"
    assert events[-1][1]["suggestions"][0]["label"] == "继续完善周报正文"

    done.clear()
    refresh_res = bridge.get_workspace_prompt_suggestions("GLOBAL", force_refresh=True)
    assert refresh_res["refreshing"] is True
    assert done.wait(timeout=3.0)
    assert len(captured_ctx) == 2

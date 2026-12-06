from __future__ import annotations

import threading
from types import SimpleNamespace

from core import followup_suggestions as fs
import gui_bridge
from gui_bridge import ApiBridge


def test_build_followup_prompt_preserves_head_and_tail_for_long_reply():
    long_assistant = ("开头背景" * 250) + "【中间省略区】" + ("请回复「继续操作电脑」" * 150)

    prompt = fs.build_followup_prompt("帮我定位项目文件", long_assistant)

    assert "开头背景" in prompt
    assert "请回复「继续操作电脑」" in prompt
    assert "【中间省略区】" not in prompt
    assert "..." in prompt


def test_parse_followup_suggestions_valid_json_and_fences_and_think_tags():
    raw = (
        "<think>先分析上下文</think>\n"
        "```json\n"
        '[{"label":"1. 继续操作电脑","prompt":"继续操作电脑，按这 4 步完成修改并验证"},'
        '{"label":"先看改动方案","prompt":"先把三处改动代码列给我确认"},'
        '{"label":"改用本地导出包","prompt":"我发你本地 zip 路径走本地修改"}]\n'
        "```"
    )

    items = fs.parse_followup_suggestions(raw)

    assert items == [
        {"label": "继续操作电脑", "prompt": "继续操作电脑，按这 4 步完成修改并验证"},
        {"label": "先看改动方案", "prompt": "先把三处改动代码列给我确认"},
        {"label": "改用本地导出包", "prompt": "我发你本地 zip 路径走本地修改"},
    ]


def test_parse_followup_suggestions_string_array_and_dedup_and_clamp():
    raw = (
        '["**继续执行修改**", "继续执行修改", '
        '"这是一个非常非常长超过十四个汉字的标签用于测试截断效果是否正常", '
        '"第三条独立建议", "第四条应被截断"]'
    )

    items = fs.parse_followup_suggestions(raw)

    assert len(items) == 3
    assert items[0]["label"] == "继续执行修改"
    assert len(items[1]["label"]) <= 14
    assert items[2]["label"] == "第三条独立建议"


def test_parse_followup_suggestions_invalid_returns_empty():
    assert fs.parse_followup_suggestions(None) == []
    assert fs.parse_followup_suggestions("") == []
    assert fs.parse_followup_suggestions("不是 JSON 内容") == []
    assert fs.parse_followup_suggestions('{"label":"不是数组"}') == []


def test_generate_followup_suggestions_calls_native_completion_and_handles_error(monkeypatch):
    seen = {}

    def _fake_completion(**kwargs):
        seen.update(kwargs)
        return SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(
                        content='[{"label":"跑一次测试","prompt":"请运行单元测试验证改动"}]'
                    )
                )
            ]
        )

    monkeypatch.setattr(fs, "native_completion", _fake_completion)

    ok_items = fs.generate_followup_suggestions(
        "openai/deepseek-chat", "sk-1", "https://api.example.com/v1", "修一下 bug", "已经修好了。"
    )
    assert ok_items == [{"label": "跑一次测试", "prompt": "请运行单元测试验证改动"}]
    assert seen["model"] == "openai/deepseek-chat"
    assert seen["api_key"] == "sk-1"
    assert seen["api_base"] == "https://api.example.com/v1"
    assert "max_tokens" not in seen

    def _boom(**kwargs):
        raise RuntimeError("network error")

    monkeypatch.setattr(fs, "native_completion", _boom)
    assert fs.generate_followup_suggestions("openai/m", "k", "u", "hi", "hello") == []


def test_gui_bridge_followup_job_emits_and_respects_invalidation_and_rename(monkeypatch):
    bridge = object.__new__(ApiBridge)
    bridge._shutting_down = False
    bridge._active_turns = {}
    bridge._goal_runs = {}
    bridge._memory = SimpleNamespace(
        get_history=lambda session: [
            {"role": "user", "content": "帮我看下脚本\n\n[上下文：无关后缀]"},
            {"role": "assistant", "content": "已经看完，请确认是否继续修改。"},
        ]
    )
    emitted = []
    bridge.emit_event = lambda event_type, data: emitted.append((event_type, data))
    monkeypatch.setattr(
        gui_bridge,
        "get_active_model",
        lambda session=None: {
            "litellm_model": "openai/deepseek-chat",
            "api_key": "sk-test",
            "base_url": "https://api.example.com/v1",
        },
    )

    from core import followup_suggestions

    monkeypatch.setattr(
        followup_suggestions,
        "generate_followup_suggestions",
        lambda model, key, base, u, a: [
            {"label": "继续修改", "prompt": "继续按上面的方案修改"},
            {"label": "先列改动点", "prompt": "先把要改的文件列出来"},
            {"label": "补充测试", "prompt": "顺便补一组单元测试"},
        ],
    )

    # 1. 正常生成并跨会话重命名迁移后仍按新会话名发出
    gen1 = bridge._invalidate_followup_suggestions("session_abc123")
    bridge._migrate_followup_state("session_abc123", "看脚本")
    bridge._run_followup_suggestions_job(
        "session_abc123",
        gen1,
        {"litellm_model": "openai/deepseek-chat", "api_key": "sk-test", "base_url": "https://api.example.com/v1"},
        turn_id="turn_1",
    )

    assert len(emitted) == 1
    assert emitted[0][0] == "followup_suggestions"
    assert emitted[0][1]["session_name"] == "看脚本"
    assert emitted[0][1]["turn_id"] == "turn_1"
    assert len(emitted[0][1]["items"]) == 3

    # 2. 生成期间会话被新回合/停止/清空作废时，结果必须被丢弃
    emitted.clear()
    gen2 = bridge._invalidate_followup_suggestions("看脚本")
    bridge._invalidate_followup_suggestions("看脚本")  # 再次自增使 gen2 过期
    bridge._run_followup_suggestions_job(
        "看脚本",
        gen2,
        {"litellm_model": "openai/deepseek-chat", "api_key": "sk-test", "base_url": "https://api.example.com/v1"},
        turn_id="turn_2",
    )
    assert emitted == []

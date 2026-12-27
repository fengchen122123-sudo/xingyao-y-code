# -*- coding: utf-8 -*-
"""正文「复制工具原始输出」护栏的单元测试与回合生成集成测试。"""

from pathlib import Path
from types import SimpleNamespace

import pytest

from core.injection_markers import is_system_injected_user_text
from core.llm import chat_with_model_events
from core.raw_output_echo_guard import (
    RAW_OUTPUT_ECHO_MAX_NUDGES,
    RAW_OUTPUT_ECHO_NUDGE_TEXT,
    REASON_ASCII_ART,
    REASON_VERBATIM_FENCE,
    REASON_VERBATIM_LINES,
    collect_recent_tool_outputs,
    detect_raw_output_echo,
)

REPO_ROOT = Path(__file__).resolve().parent.parent

TOOL_OUTPUT = "\n".join(
    f"RUN_ITEM {i:02d} path=C:\\demo\\asset_{i:02d}.html sha256={i:064x}"
    for i in range(1, 25)
)


def _chunk(content="", tool_calls=None, reasoning="", usage=None):
    delta = SimpleNamespace(
        content=content,
        reasoning_content=reasoning,
        tool_calls=tool_calls,
        provider_specific_fields=None,
    )
    return SimpleNamespace(choices=[SimpleNamespace(delta=delta)], usage=usage)


def _text(events):
    return "".join(
        event.payload["text"] for event in events if event.kind == "assistant_delta"
    )


def test_detects_verbatim_fenced_tool_output():
    reply = "已在本回合重新执行了真实命令，下面是返回结果：\n\n```text\n" + TOOL_OUTPUT + "\n```"
    assert detect_raw_output_echo(reply, [TOOL_OUTPUT]) == REASON_VERBATIM_FENCE


def test_detects_ascii_art_fence_even_below_fence_size_threshold():
    # 10 行、每行 32 字符：不足围栏重合的 12 行 / 800 字符门槛，但色块图特征明确
    art_lines = [
        (".gdx" if i % 2 == 0 else "pRoc") * 8
        for i in range(10)
    ]
    reply = "颜色分布如下：\n```\n" + "\n".join(art_lines) + "\n```"
    assert detect_raw_output_echo(reply, ["无关的工具输出第一行xxxxxxxxxx"]) == REASON_ASCII_ART


def test_detects_bare_verbatim_lines_outside_fences():
    bare = "\n".join(TOOL_OUTPUT.splitlines()[:16])
    reply = "原始记录：\n" + bare
    assert detect_raw_output_echo(reply, [TOOL_OUTPUT]) == REASON_VERBATIM_LINES


def test_bare_line_matching_ignores_lines_inside_fences():
    """两个各自不达围栏命中门槛的小代码块，不能被合并成裸粘贴误判。"""
    lines = TOOL_OUTPUT.splitlines()
    block_a = "```python\n" + "\n".join(lines[:6]) + "\n```"
    block_b = "```python\n" + "\n".join(lines[6:12]) + "\n```"
    reply = f"第一段示例：\n{block_a}\n\n第二段示例：\n{block_b}\n"
    # 每个块只有 6 行（< _FENCE_MIN_MATCHED_LINES=8），围栏级不触发；
    # 围栏外的普通说明文字与工具输出无重合，因此裸行级也不应触发。
    assert detect_raw_output_echo(reply, [TOOL_OUTPUT]) is None


@pytest.mark.parametrize(
    "reply",
    [
        "执行完成，退出码为 0，哈希前缀 8b93c492，详细日志可展开工具卡片查看。",
        "命令跑完了，关键结果只有两行：\n" + "\n".join(TOOL_OUTPUT.splitlines()[:2]),
        "这是一个普通示例：\n```python\n" + "\n".join(f"print('hello {i}')" for i in range(20)) + "\n```",
    ],
)
def test_short_excerpt_and_normal_summary_not_flagged(reply):
    assert detect_raw_output_echo(reply, [TOOL_OUTPUT]) is None


@pytest.mark.parametrize(
    ("reply", "outputs"),
    [
        ("", [TOOL_OUTPUT]),
        (None, [TOOL_OUTPUT]),
        ("整段复述：\n" + TOOL_OUTPUT, []),
        ("整段复述：\n" + TOOL_OUTPUT, None),
    ],
)
def test_empty_or_missing_tool_outputs_return_none(reply, outputs):
    assert detect_raw_output_echo(reply, outputs) is None


def test_collect_recent_tool_outputs_tail_order_limits_and_no_mutation():
    messages = [
        {"role": "tool", "content": "旧工具输出"},
        {"role": "user", "content": "用户消息"},
        {"role": "assistant", "content": "助手正文"},
    ]
    for i in range(20):
        messages.append({"role": "assistant", "content": f"中间 {i}"})
        messages.append({"role": "tool", "content": f"工具输出第 {i} 条 " + "x" * 50})
    snapshot = [dict(m) for m in messages]

    got = collect_recent_tool_outputs(messages, max_messages=3, max_chars=20)
    assert len(got) == 3
    assert got[0].startswith("工具输出第 19 条")
    assert all(len(item) <= 20 for item in got)
    assert messages == snapshot


def test_prompts_forbid_raw_tool_output_paste_variants():
    for name in ("system_prompt.md", "system_prompt_gui.md"):
        text = (REPO_ROOT / name).read_text(encoding="utf-8")
        assert "不要粘贴工具返回的原始输出" in text
        assert "JSON" in text and "哈希清单" in text and "字符画" in text


def test_nudge_text_is_registered_and_capped_once():
    assert RAW_OUTPUT_ECHO_MAX_NUDGES == 1
    assert is_system_injected_user_text(RAW_OUTPUT_ECHO_NUDGE_TEXT) is True
    assert RAW_OUTPUT_ECHO_NUDGE_TEXT.startswith(
        "你刚才的回复把工具返回的原始输出整段搬进了正文"
    )


def _echo_nudges(messages):
    return [
        m for m in messages
        if m.get("role") == "user" and m.get("content") == RAW_OUTPUT_ECHO_NUDGE_TEXT
    ]


def test_llm_generator_nudges_once_on_raw_echo_and_converges(mocker):
    mocker.patch("core.llm._claims_verification_without_evidence", return_value=False)
    bad_reply = "已在本次运行真实命令，下面是原始输出：\n```text\n" + TOOL_OUTPUT + "\n```"
    good_reply = "自检已跑完，退出码为 0，目标文件哈希已核对一致。"
    responses = [iter([_chunk(bad_reply)]), iter([_chunk(good_reply)])]
    completion = mocker.patch("core.llm.completion", side_effect=responses)
    messages = [
        {"role": "user", "content": "跑一下自检并告诉我结果"},
        {"role": "tool", "tool_call_id": "tc-1", "name": "execute_command", "content": TOOL_OUTPUT},
    ]

    events = list(chat_with_model_events(
        "fake-model",
        "fake-key",
        messages,
        persist=False,
        turn_id="turn-raw-echo-converge",
        consume_background_notifications=False,
    ))

    assert len(_echo_nudges(messages)) == 1, "应恰好注入一条原始输出复述催促"
    assert completion.call_count == 2
    assert any(
        event.kind == "notice" and "原始输出" in str(event.payload.get("message") or "")
        for event in events
    )
    assert good_reply in _text(events)


def test_llm_generator_raw_echo_nudge_capped_at_one_retry(mocker):
    mocker.patch("core.llm._claims_verification_without_evidence", return_value=False)
    bad_reply = "```text\n" + TOOL_OUTPUT + "\n```"
    responses = [
        iter([_chunk(bad_reply)]),
        iter([_chunk(bad_reply)]),
        iter([_chunk("这一轮不应被请求")]),
    ]
    completion = mocker.patch("core.llm.completion", side_effect=responses)
    messages = [
        {"role": "user", "content": "跑一下自检"},
        {"role": "tool", "tool_call_id": "tc-1", "name": "execute_command", "content": TOOL_OUTPUT},
    ]

    list(chat_with_model_events(
        "fake-model",
        "fake-key",
        messages,
        persist=False,
        turn_id="turn-raw-echo-cap",
        consume_background_notifications=False,
    ))

    assert len(_echo_nudges(messages)) == 1
    assert completion.call_count == 2

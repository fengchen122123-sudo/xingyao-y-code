import json
from copy import deepcopy
from types import SimpleNamespace

from core.llm import chat_with_model_events
from core.memory import MemoryManager


def _chunk(content="", tool_calls=None):
    delta = SimpleNamespace(
        content=content,
        reasoning_content="",
        tool_calls=tool_calls,
    )
    return SimpleNamespace(choices=[SimpleNamespace(delta=delta)], usage=None)


def _tool_call(call_id, name, arguments):
    return SimpleNamespace(
        index=0,
        id=call_id,
        function=SimpleNamespace(name=name, arguments=json.dumps(arguments)),
    )


def _tool_stream(call_id, name, arguments):
    return iter([_chunk(tool_calls=[_tool_call(call_id, name, arguments)])])


def _fixed_tool_result(tool_call, **_kwargs):
    return {
        "role": "tool",
        "tool_call_id": tool_call["id"],
        "name": tool_call["function"]["name"],
        "content": "ok",
    }


def _contents(messages):
    return [
        str(message.get("content") or "")
        for message in messages
        if isinstance(message, dict)
    ]


def _run_tool_loop(mocker, max_turns):
    manager = MemoryManager(":memory:")
    manager.create_session_explicit("session")
    mocker.patch("core.app_context.get_manager", return_value=manager)
    mocker.patch(
        "core.harness.turn_limits.load_turn_step_limit",
        return_value=max_turns,
    )
    requests = []
    call_number = 0

    def next_tool_stream(**kwargs):
        nonlocal call_number
        call_number += 1
        requests.append(deepcopy(kwargs.get("messages")))
        return _tool_stream(
            f"call-{call_number}",
            "write_file",
            {"file_path": f"file-{call_number}.py", "content": "x"},
        )

    mocker.patch("core.llm.completion", side_effect=next_tool_stream)
    mocker.patch("core.llm._execute_single_tool_call", side_effect=_fixed_tool_result)
    events = list(
        chat_with_model_events(
            "fake-model",
            "key",
            [{"role": "user", "content": "q"}],
            persist=True,
            parent_session="session",
            turn_id="turn-runtime",
        )
    )
    return manager, requests, events, call_number


def test_near_turn_limit_injects_convergence_guidance_before_hard_stop(mocker):
    manager, requests, events, call_number = _run_tool_loop(mocker, max_turns=10)

    assert call_number == 10
    # 上限 10 轮 → 剩 5 轮（第 6 次请求，0-based index 5）开始提示
    assert not any("仅剩" in text for text in _contents(requests[4]))
    assert any(
        "仅剩 5 轮" in text and "收敛" in text
        for text in _contents(requests[5])
    )
    warnings = [
        text
        for text in _contents(requests[-1])
        if "仅剩 5 轮" in text
    ]
    assert len(warnings) == 1
    # 提示也写进会话历史，后续“继续”回合可见
    history = manager.get_history("session")
    assert any(
        "仅剩 5 轮" in str(message.get("content"))
        for message in history
        if message.get("role") == "user"
    )
    # 硬上限行为不变：StepLimitExceeded 失败并保留接续提示
    turn = manager.get_harness_turn("turn-runtime")
    assert turn["status"] == "failed"
    assert turn["error_code"] == "StepLimitExceeded"
    assert [event.kind for event in events].count("turn_error") == 1


def test_small_turn_limit_warns_on_last_round(mocker):
    _manager, requests, _events, call_number = _run_tool_loop(mocker, max_turns=3)

    assert call_number == 3
    assert not any("轮模型调用" in text for text in _contents(requests[1]))
    assert any("仅剩 1 轮" in text for text in _contents(requests[2]))


def test_limit_message_reports_session_for_continuation(mocker):
    manager, _requests, _events, _call_number = _run_tool_loop(mocker, max_turns=3)

    history = manager.get_history("session")
    limit_message = str(history[-1]["content"])
    assert "任务未完成" in limit_message
    assert "session" in limit_message


def test_final_round_warns_model_to_output_summary_without_tools(mocker):
    _manager, requests, _events, call_number = _run_tool_loop(mocker, max_turns=10)

    assert call_number == 10
    last_texts = _contents(requests[-1])
    assert any(
        "最后一轮" in text and "不要再调用任何工具" in text
        for text in last_texts
    )
    assert sum(1 for text in last_texts if "仅剩 5 轮" in text) == 1


def test_model_converges_to_summary_after_final_warning_without_hitting_limit(mocker):
    manager = MemoryManager(":memory:")
    manager.create_session_explicit("session")
    mocker.patch("core.app_context.get_manager", return_value=manager)
    mocker.patch("core.harness.turn_limits.load_turn_step_limit", return_value=10)
    requests = []
    call_number = 0

    def stream(**kwargs):
        nonlocal call_number
        call_number += 1
        requests.append(deepcopy(kwargs.get("messages")))
        if call_number < 10:
            return _tool_stream(
                f"call-{call_number}",
                "write_file",
                {"file_path": f"file-{call_number}.py", "content": "x"},
            )
        return iter([_chunk("结论：已定位问题，剩余事项待下一回合处理。")])

    mocker.patch("core.llm.completion", side_effect=stream)
    mocker.patch("core.llm._execute_single_tool_call", side_effect=_fixed_tool_result)

    events = list(
        chat_with_model_events(
            "fake-model",
            "key",
            [{"role": "user", "content": "q"}],
            persist=True,
            parent_session="session",
            turn_id="turn-runtime",
        )
    )

    assert call_number == 10
    assert any("最后一轮" in text for text in _contents(requests[-1]))
    kinds = [event.kind for event in events]
    assert "turn_finished" in kinds
    assert "turn_error" not in kinds
    turn = manager.get_harness_turn("turn-runtime")
    assert turn["status"] == "completed"
    history = manager.get_history("session")
    assert "结论：已定位问题" in str(history[-1]["content"])

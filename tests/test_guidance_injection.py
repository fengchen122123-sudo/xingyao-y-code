"""llm 主循环的引导注入检查点测试（假 provider）。"""

import json
from types import SimpleNamespace

from core.guidance import guidance_inbox
from core.llm import chat_with_model_events


def _chunk(content="", tool_calls=None):
    delta = SimpleNamespace(content=content, reasoning_content="", tool_calls=tool_calls)
    return SimpleNamespace(choices=[SimpleNamespace(delta=delta)], usage=None)


def _tool_call(index, call_id, name, arguments):
    return SimpleNamespace(
        index=index,
        id=call_id,
        function=SimpleNamespace(name=name, arguments=json.dumps(arguments)),
    )


def _guidance_messages(messages):
    return [
        m for m in messages
        if m.get("role") == "user" and "【用户实时引导" in str(m.get("content", ""))
    ]


def test_guidance_injected_at_next_step(tmp_path, mocker):
    session = "guidance-injection-session"
    guidance_inbox.reset(session)
    seen = []

    def fake_completion(**kwargs):
        seen.append([dict(m) for m in (kwargs.get("messages") or [])])
        if len(seen) == 1:
            guidance_inbox.submit(session, "改用环境变量", source="gui")
            return iter([_chunk(tool_calls=[
                _tool_call(0, "g1", "glob_files", {"pattern": "*.py", "dir_path": str(tmp_path)}),
            ])])
        return iter([_chunk("已按引导调整。")])

    mocker.patch("core.llm.completion", side_effect=fake_completion)
    mocker.patch("core.llm.check_permission_and_ask", side_effect=lambda *a, **k: True)

    events = list(chat_with_model_events(
        "fake-model", "fake-key", [{"role": "user", "content": "执行"}],
        persist=False, turn_id="turn-guidance-e2e", parent_session=session,
    ))

    assert len(seen) == 2
    injected = _guidance_messages(seen[1])
    assert len(injected) == 1
    assert "改用环境变量" in injected[0]["content"]
    assert any(e.kind == "guidance_applied" for e in events)
    assert not guidance_inbox.has_pending(session)
    guidance_inbox.reset(session)


def test_guidance_arriving_during_final_answer_continues_turn(mocker):
    session = "guidance-final-answer-session"
    guidance_inbox.reset(session)
    seen = []

    def fake_completion(**kwargs):
        seen.append([dict(m) for m in (kwargs.get("messages") or [])])
        if len(seen) == 1:
            guidance_inbox.submit(session, "补充约束", source="gui")
            return iter([_chunk("初步结论。")])
        return iter([_chunk("已按引导补充。")])

    mocker.patch("core.llm.completion", side_effect=fake_completion)
    mocker.patch("core.llm.check_permission_and_ask", side_effect=lambda *a, **k: True)

    events = list(chat_with_model_events(
        "fake-model", "fake-key", [{"role": "user", "content": "执行"}],
        persist=False, turn_id="turn-guidance-final", parent_session=session,
    ))

    assert len(seen) == 2
    assert len(_guidance_messages(seen[1])) == 1
    applied = [e for e in events if e.kind == "guidance_applied"]
    assert applied and applied[0].payload.get("round") == 2
    assert events[-1].kind == "turn_finished"
    guidance_inbox.reset(session)

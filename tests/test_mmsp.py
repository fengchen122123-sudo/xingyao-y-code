from copy import deepcopy
import json

import httpx
import pytest

from core import llm, llm_native_transport as native
from core.harness.stream_assembler import StreamAssembler
from core.llm_dialects import _strip_media_and_merge, _provider_request_options
from core.model_selector import _test_model_connection_once

BASE = "https://go.penguin.ooo/api/v1"
MODEL = "mmsp/gemini-4-hydrogen"
USER = {"role": "user", "content": "ping"}
USAGE = {"prompt_tokens": 10, "cached_tokens": 2, "response_tokens": 5, "thoughts_tokens": 3}


def event(item):
    return {"role": "assistant", "event_type": "delta", "content_items": [item]}


def stop(reason="stop"):
    return {"role": "assistant", "event_type": "stop", "finish_reason": reason,
            "content_items": [], "usage_metadata": USAGE}


def group(kind, value, **metadata):
    return [event({"type": kind + ".delta", kind: value}),
            event({"type": kind + ".done", kind: value, **metadata})]


@pytest.fixture
def server(monkeypatch):
    requests = []
    events = [*group("text", "pong"), stop()]

    def send(request):
        requests.append(request)
        data = "".join("data: " + json.dumps(e) + "\n\n" for e in events)
        return httpx.Response(200, text=": keep-alive\n\n" + data + "data: [DONE]\n\n",
                              headers={"Content-Type": "text/event-stream"})

    with httpx.Client(transport=httpx.MockTransport(send)) as client:
        monkeypatch.setattr(native, "_get_shared_client", lambda: client)
        yield requests, events


def request(messages, **options):
    return llm._request_stream("mmsp", dict(
        model=MODEL, api_key="test", api_base=BASE + "/", messages=messages,
        stream=True, **options,
    ), timeout=15)[0]


def test_probe_and_sync_completion_use_stream(server):
    requests, _ = server
    _test_model_connection_once("mmsp", "gemini-4-hydrogen", BASE, "test")
    assert str(requests[0].url) == BASE + "/stream"
    assert requests[0].headers["authorization"] == "Bearer test"
    assert requests[0].extensions["timeout"]["read"] == 40
    assert json.loads(requests[0].content) == {
        "model": "gemini-4-hydrogen", "config": {},
        "messages": [{"role": "user", "content_items": [{"type": "text.done", "text": "ping"}]}],
    }
    response = llm.completion(model=MODEL, api_base=BASE, api_key="test", messages=[USER])
    assert response.choices[0].message.content == "pong"
    assert response.usage.total_tokens == 20


def test_config_multimodal_and_tool_result(server):
    requests, _ = server
    tool = {"name": "lookup", "parameters": {"type": "object"}, "description": "查找"}
    content = [{"type": "text", "text": "看看"},
               {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}]
    messages = [{"role": "system", "content": "a"}, {"role": "system", "content": "b"},
                {"role": "user", "content": content},
                {"role": "assistant", "tool_calls": [{"id": "c", "type": "function",
                                                      "function": {"name": "lookup", "arguments": "{}"}}]},
                {"role": "tool", "tool_call_id": "c", "content": "42"}]
    list(request(messages, tools=[{"type": "function", "function": tool}], tool_choice="auto",
                 reasoning_effort="low", max_tokens=512, temperature=0))
    body = json.loads(requests[0].content)
    assert body["config"] == {"system_prompt": "a\n\nb", "tools": [tool], "tool_choice": "auto",
                              "thinking_level": "low", "max_tokens": 512, "temperature": 0}
    assert body["messages"][0]["content_items"][1] == {
        "type": "image_url.done", "image_url": "data:image/png;base64,AAAA"}
    assert body["messages"][-1] == {"role": "user", "content_items": [
        {"type": "tool_result.done", "tool_call_id": "c", "text": "42"}]}


def test_signed_tool_round_preserves_order_and_usage(server):
    requests, events = server
    args = '{"n": 12345678901234567890}'
    call = {"name": "lookup", "tool_call_id": "c"}
    events[:] = [
        *group("thinking", "想", fidelity={"signature": "sig"}),
        *group("text", "查", fidelity={"phase": "answer"}),
        event({"type": "tool_call.delta", **call, "arguments": args[:3]}),
        event({"type": "tool_call.delta", "name": "", "tool_call_id": "", "arguments": args[3:]}),
        event({"type": "tool_call.done", **call, "arguments": args, "fidelity": {"signature": "xyz"}}),
        stop("tool_call"),
    ]
    stream = request([USER])
    assembler = StreamAssembler()
    for chunk in stream:
        assembler.consume(chunk)
    result = assembler.finish()
    assert (result.content, result.reasoning_content, result.finish_reason) == ("查", "想", "tool_calls")
    assert result.tool_calls[0]["function"]["arguments"] == args
    assert (result.usage.prompt_tokens, result.usage.completion_tokens, result.usage.prompt_cache_hit_tokens) == (12, 8, 2)
    history = [USER, {"role": "assistant", "content": result.content, "tool_calls": result.tool_calls,
                      "_mmsp": stream.replay}, {"role": "tool", "content": "42", "tool_call_id": "c"}]
    cleaned, *_ = _strip_media_and_merge(history, MODEL, BASE)
    list(request(cleaned))
    assert json.loads(requests[-1].content)["messages"][1]["content_items"] == [
        events[i]["content_items"][0] for i in (1, 3, 6)]
    foreign, *_ = _strip_media_and_merge(history, "openai/gemini-4-hydrogen", BASE)
    assert "_mmsp" not in foreign[1]


@pytest.mark.parametrize("events,match", [
    ([{"error": {"type": "UpstreamError", "message": "bad request"}}], "bad request"),
    ([*group("text", "partial")], "stop"),
    ([event({"type": "text.delta", "text": "partial"}), stop()], "done"),
    ([*group("text", "ok"), stop(), stop()], "stop"),
    ([stop("tool_call")], "tool_call"),
    ([stop("bad_reason")], "finish_reason"),
    ([{**stop(), "usage_metadata": {"cached_tokens": -1}}], "usage_metadata"),
])
def test_invalid_stream_fails(server, events, match):
    server[1][:] = events
    with pytest.raises(native.NativeLLMError, match=match):
        list(request([USER]))


def test_reasoning_choice_passes_through(monkeypatch):
    monkeypatch.setattr("core.model_manager.get_model_config_by_litellm_model",
                        lambda *_: {"reasoning_choice": "low"})
    assert _provider_request_options(MODEL, BASE)["reasoning_effort"] == "low"


@pytest.mark.parametrize("choice", ["default", "xhigh"])
def test_gemini_chat_requests_summary_and_emits_thinking_events(server, monkeypatch, choice):
    requests, events = server
    events[:] = [*group("thinking", "摘要", fidelity={"signature": "sig"}),
                 *group("text", "回答"), stop()]
    monkeypatch.setattr(llm, "get_tools_schema", lambda: [])
    monkeypatch.setattr("core.model_manager.get_model_protocol", lambda *_: "mmsp")
    monkeypatch.setattr("core.model_manager.get_model_config_by_litellm_model",
                        lambda *_: {"reasoning_choice": choice})
    history = [USER.copy()]
    output = list(llm.chat_with_model_events(
        MODEL, "test", history, BASE, persist=False, allow_subagents=False,
        consume_background_notifications=False,
    ))
    config = json.loads(requests[0].content)["config"]
    assert config["thinking_summary"] is True
    assert config.get("thinking_level") == (None if choice == "default" else choice)
    assert [e.kind for e in output if e.kind.startswith("thinking_")] == [
        "thinking_started", "thinking_delta", "thinking_finished",
    ]
    assert "".join(e.payload["text"] for e in output if e.kind == "thinking_delta") == "摘要"
    assert history[-1]["content"] == "回答"
    assert history[-1]["_mmsp"]["items"][0]["fidelity"] == {"signature": "sig"}


def test_summary_does_not_override_disabled_thinking_or_other_providers(monkeypatch):
    monkeypatch.setattr("core.model_manager.get_model_config_by_litellm_model",
                        lambda *_: {"reasoning_choice": "off"})
    assert _provider_request_options("mmsp/gemini-2.5-flash", BASE)["thinking_summary"] is False
    assert "thinking_summary" not in _provider_request_options("mmsp/deepseek-flash", BASE)


def test_gemini_full_tool_catalog_keeps_usage_stats_days_and_order(server):
    tools = llm.tool_registry.api_schemas()
    original = deepcopy(tools)
    list(request([USER], tools=tools, tool_choice="auto", reasoning_effort="high"))
    config = json.loads(server[0][0].content)["config"]
    assert config["thinking_level"] == "high"
    assert [f["name"] for f in config["tools"]] == [t["function"]["name"] for t in original]
    stats = next(f for f in config["tools"] if f["name"] == "usage_stats")
    days = stats["parameters"]["properties"]["days"]
    assert "enum" not in days
    assert "type" not in days
    assert days["anyOf"] == [
        {"type": "integer", "minimum": n, "maximum": n} for n in (1, 7, 30, 365)
    ]
    assert tools == original


def test_numeric_enum_in_array_is_specific_to_mmsp_gemini():
    from core.llm_mmsp import prepare_mmsp

    params = {"type": "object", "properties": {
        "weights": {"type": "array", "items": {"type": "number", "enum": [0, 0.5]}},
        "mode": {"type": "string", "enum": ["on", "off"]},
    }}
    tool = {"type": "function", "function": {"name": "test", "parameters": params}}

    def parameters(model):
        kw = dict(model=model, api_base=BASE, messages=[USER], tools=[tool])
        return prepare_mmsp(kw, 40)["config"]["tools"][0]["parameters"]

    original = deepcopy(params)
    fields = parameters("mmsp/google/gemini-4-hydrogen")["properties"]
    assert fields["mode"] == original["properties"]["mode"]
    assert fields["weights"]["items"] == {"anyOf": [
        {"type": "number", "minimum": 0, "maximum": 0},
        {"type": "number", "minimum": 0.5, "maximum": 0.5},
    ]}
    assert parameters("mmsp/deepseek-flash") == original


def test_mmsp_bad_request_is_not_retried(monkeypatch):
    calls = []

    def reject(request):
        calls.append(request)
        if len(calls) > 1:
            return httpx.Response(401, json={"error": {"message": "unexpected retry"}})
        return httpx.Response(400, json={"error": {"type": "InvalidRequestError",
                                                   "message": "Model request failed"}})

    monkeypatch.setattr(llm, "get_tools_schema", lambda: [])
    monkeypatch.setattr("core.model_manager.get_model_protocol", lambda *_: "mmsp")
    with httpx.Client(transport=httpx.MockTransport(reject)) as client:
        monkeypatch.setattr(native, "_get_shared_client", lambda: client)
        events = list(llm.chat_with_model_events(
            MODEL, "test", [USER.copy()], BASE, persist=False, allow_subagents=False,
            consume_background_notifications=False,
        ))
    assert len(calls) == 1
    assert any(e.kind == "turn_error" for e in events)


def test_main_chat_replays_signed_response_only_to_same_route(server, monkeypatch):
    requests, events = server
    events[:] = [*group("text", "pong", fidelity={"signature": "signed"}), stop()]
    monkeypatch.setattr(llm, "get_tools_schema", lambda: [])
    monkeypatch.setattr("core.model_manager.get_model_protocol", lambda *_: "mmsp")
    history = [USER.copy()]
    for base in (BASE, BASE, "https://other.example/v1"):
        responses = list(llm.chat_with_model_events(
            MODEL, "test", history, base, persist=False, allow_subagents=False,
            consume_background_notifications=False,
        ))
        assert not [event for event in responses if event.kind == "turn_error"]
        assert history[-1]["content"] == "pong"
        history.append(USER.copy())
    assert json.loads(requests[1].content)["messages"][1]["content_items"] == [
        {"type": "text.done", "text": "pong", "fidelity": {"signature": "signed"}}]
    assert "signed" not in requests[2].content.decode()


def test_mmsp_request_fingerprints_separate_nested_tools_and_system():
    from core.harness.request_envelope import RequestEnvelope, prepare_stream_request

    def fingerprint(system, tool_name, key):
        prepared = prepare_stream_request("mmsp", {
            "model": MODEL, "api_base": BASE, "api_key": key,
            "messages": [{"role": "system", "content": system}, USER],
            "tools": [{"type": "function", "function": {"name": tool_name}}],
        }, 40)
        snapshot = RequestEnvelope.capture(
            prepared, cache_scope="main", request_reason="test", attempt=1,
            deepseek_generation_id=None, deepseek_message_count=None,
        )
        assert "secret" not in repr(snapshot)
        assert prepared.kwargs["config"]["tools"][0]["name"] == tool_name
        return snapshot.fingerprint

    a = fingerprint("secret prompt", "lookup", "secret key")
    assert a == fingerprint("secret prompt", "lookup", "other key")
    b = fingerprint("other prompt", "fetch", "secret key")
    assert a.system_sha256 != b.system_sha256
    assert a.tools_sha256 != b.tools_sha256
    assert a.messages_sha256 == b.messages_sha256
    assert a.options_sha256 == b.options_sha256

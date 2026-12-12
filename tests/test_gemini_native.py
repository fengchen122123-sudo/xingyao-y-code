"""Gemini 传输、工具回放与模型发现。只替换外部 HTTP 边界。"""
import json

import httpx
import pytest

from core import llm_native_transport as nt
from core.harness.stream_assembler import StreamAssembler
from core.llm_dialects import _strip_media_and_merge
from core.memory import MemoryManager
from core.model_discovery import fetch_model_list
from core.reasoning_capabilities import get_reasoning_capability


BASE = "https://generativelanguage.googleapis.com/v1beta"
MODEL = "gemini/gemini-4-neon"


@pytest.fixture
def exchange(monkeypatch):
    requests = []
    replies = []

    def handle(request):
        requests.append(request)
        if not replies:
            return httpx.Response(200, json={"candidates": [{"finishReason": "STOP"}]})
        data = replies.pop(0)
        if isinstance(data, list):
            return httpx.Response(200, text="".join(f"data: {json.dumps(x)}\n\n" for x in data))
        return httpx.Response(200, json=data)

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        monkeypatch.setattr(nt, "_client_instance", client)
        monkeypatch.setattr(httpx, "get", client.get)
        yield requests, replies


def ask(model=MODEL, **kwargs):
    return nt.native_completion(model=model, api_key="test", api_base=kwargs.pop("api_base", BASE),
                                messages=kwargs.pop("messages", [{"role": "user", "content": "hi"}]),
                                **kwargs)


@pytest.mark.parametrize("stream", [True, False])
def test_missing_ids_survive_two_steps_and_database_replay(exchange, stream):
    requests, replies = exchange
    db = MemoryManager(":memory:")
    try:
        db.add_message("s", "user", "read")
        for path in ("a", "b"):
            reply = {"candidates": [{"finishReason": "STOP", "content": {"parts": [
                {"functionCall": {"name": "read_file", "args": {"file_path": path}},
                 "thoughtSignature": "sig_" + path}
            ]}}]}
            replies.append([reply] if stream else reply)
            result = ask(stream=stream)
            assembler = StreamAssembler(keep_reasoning_fields=False)
            for chunk in result if stream else [result]:
                assembler.consume(chunk)
            calls = assembler.finish().tool_calls
            db.add_message("s", "assistant", {"role": "assistant", "tool_calls": calls})
            db.add_message("s", "tool", {"role": "tool", "tool_call_id": calls[0]["id"], "content": path})
        history = db.get_history_for_llm("s")
    finally:
        db.close()
    ask(messages=_strip_media_and_merge(history, MODEL, BASE)[0])
    turns = json.loads(requests[-1].content)["contents"]
    assert [t["role"] for t in turns] == ["user", "model", "user", "model", "user"]
    for i, path in [(1, "a"), (3, "b")]:
        part = turns[i]["parts"][0]
        assert part["thoughtSignature"] == "sig_" + path
        response = turns[i + 1]["parts"][0]["functionResponse"]
        assert response["id"] == part["functionCall"]["id"]
        assert response["response"]["result"] == path


@pytest.mark.parametrize("stream", [True, False])
@pytest.mark.parametrize("raw,code", [
    ({"promptFeedback": {"blockReason": "SAFETY"}}, "SAFETY"),
    ({"candidates": [{"finishReason": "RECITATION"}]}, "RECITATION"),
    ({"candidates": [{"finishReason": "MALFORMED_FUNCTION_CALL"}]}, "MALFORMED_FUNCTION_CALL"),
    ({"candidates": [{"finishReason": "UNEXPECTED_TOOL_CALL"}]}, "UNEXPECTED_TOOL_CALL"),
])
def test_abnormal_finish_is_not_success(exchange, stream, raw, code):
    exchange[1].append([raw] if stream else raw)
    with pytest.raises(nt.NativeLLMError, match=code):
        response = ask(stream=stream)
        if stream:
            list(response)


def test_openai_google_signature_roundtrip_does_not_mutate_history(exchange):
    requests, replies = exchange
    tc = {"id": "id", "type": "function", "function": {"name": "ls", "arguments": "{}"},
          "extra_content": {"google": {"thought_signature": "signed"}}}
    replies.append([{"choices": [{"delta": {"tool_calls": [tc]}, "finish_reason": "tool_calls"}]}])
    assembler = StreamAssembler()
    for chunk in ask("openai/gemini-4-neon", api_base=BASE + "/openai", stream=True):
        assembler.consume(chunk)
    calls = assembler.finish().tool_calls
    messages = [{"role": "assistant", "tool_calls": calls},
                {"role": "tool", "tool_call_id": "id", "content": "ok"}]
    ask("openai/gemini-4-neon", api_base=BASE + "/openai", messages=messages)
    assert json.loads(requests[-1].content)["messages"][0]["tool_calls"] == [tc]
    assert calls[0]["thought_signature"] == "signed"
    assert "extra_content" not in calls[0]


def test_native_payload_golden(exchange):
    requests, _ = exchange
    schema = {"type": "object", "properties": {"x": {"anyOf": [{"type": "integer"}, {"type": "string"}]}},
              "required": ["x"], "additionalProperties": False}
    ask(tools=[{"type": "function", "function": {"name": "check", "parameters": schema}}],
        response_format={"type": "json_schema", "json_schema": {"name": "answer", "schema": schema}},
        reasoning_effort="xhigh", max_tokens=65536)
    assert str(requests[0].url) == BASE + "/models/gemini-4-neon:generateContent"
    assert requests[0].headers["x-goog-api-key"] == "test"
    assert requests[0].content == (
        b'{"contents":[{"role":"user","parts":[{"text":"hi"}]}],'
        b'"tools":[{"functionDeclarations":[{"name":"check","description":"",'
        b'"parametersJsonSchema":{"type":"object","properties":{"x":{"anyOf":[{"type":"integer"},'
        b'{"type":"string"}]}},"required":["x"],"additionalProperties":false}}]}],'
        b'"toolConfig":{"functionCallingConfig":{"mode":"AUTO"}},'
        b'"generationConfig":{"maxOutputTokens":65536,"responseMimeType":"application/json",'
        b'"responseJsonSchema":{"type":"object","properties":{"x":{"anyOf":[{"type":"integer"},'
        b'{"type":"string"}]}},"required":["x"],"additionalProperties":false},'
        b'"thinkingConfig":{"thinkingLevel":"XHIGH","includeThoughts":true}}}'
    )


def test_json_object_and_invalid_schema(exchange):
    ask(response_format={"type": "json_object"})
    assert json.loads(exchange[0][0].content)["generationConfig"]["responseMimeType"] == "application/json"
    with pytest.raises(ValueError, match="json_schema"):
        ask(response_format={"type": "json_schema", "json_schema": {"name": "invalid"}})


@pytest.mark.parametrize("model,effort,want", [
    ("gemini-4-neon", "xhigh", {"thinkingLevel": "XHIGH", "includeThoughts": True}),
    ("gemini-4-hydrogen", "xhigh", {"thinkingLevel": "XHIGH", "includeThoughts": True}),
    ("gemini-2.5-pro", "low", {"thinkingBudget": 1024, "includeThoughts": True}),
    ("gemini-2.5-flash", "medium", {"thinkingBudget": 8192, "includeThoughts": True}),
    ("gemini-2.5-flash-lite", "high", {"thinkingBudget": 24576, "includeThoughts": True}),
    ("gemini-2.5-flash", "off", {"thinkingBudget": 0}),
    ("gemini-3-flash-preview", "minimal", {"thinkingLevel": "MINIMAL", "includeThoughts": True}),
])
def test_model_specific_thinking(exchange, model, effort, want):
    assert effort in get_reasoning_capability(model).options
    ask("gemini/" + model, reasoning_effort=effort)
    assert json.loads(exchange[0][0].content)["generationConfig"]["thinkingConfig"] == want


@pytest.mark.parametrize("model,choice", [
    ("gemini-4-neon", "off"), ("gemini-4-carbon", "xhigh"), ("gemini-4-argon", "max"),
    ("gemini-3.1-pro-preview", "off"), ("gemini-2.5-pro", "off"),
])
def test_invalid_levels_rejected_before_http(exchange, model, choice):
    assert choice not in get_reasoning_capability(model).options
    with pytest.raises(ValueError, match="思考"):
        ask("gemini/" + model, reasoning_effort=choice)
    assert not exchange[0]


def test_google_discovery_pages_filter_and_limits(exchange):
    requests, replies = exchange
    replies.extend([
        {"models": [{"name": "models/gemini-4-neon", "supportedGenerationMethods": ["generateContent"],
                     "inputTokenLimit": 1048576, "outputTokenLimit": 1048576},
                    {"name": "models/embedding", "supportedGenerationMethods": ["embedContent"]}],
         "nextPageToken": "a+b/="},
        {"models": [{"name": "models/gemini-4-carbon", "supportedGenerationMethods": ["generateContent"]}]},
    ])
    result = fetch_model_list(BASE, "test")
    assert result["ok"] and result["count"] == 2
    assert [m["id"] for m in result["models"]] == ["gemini-4-carbon", "gemini-4-neon"]
    assert all(m["context_window"] == 1048576 and m["supports_vision"] for m in result["models"])
    assert result["models"][0]["max_tokens"] == 65536
    assert result["models"][1]["max_tokens"] == 65536
    assert str(requests[0].url) == BASE + "/models"
    assert requests[1].url.params["pageToken"] == "a+b/="
    for req in requests:
        assert req.headers["x-goog-api-key"] == "test" and "authorization" not in req.headers


def test_discovery_rejects_page_loop(exchange):
    page = {"models": [], "nextPageToken": "dup"}
    exchange[1].extend([page, page])
    result = fetch_model_list("https://generativelanguage.googleapis.com", "test")
    assert not result["ok"] and "分页" in result["msg"]
    assert str(exchange[0][0].url) == BASE + "/models"


def _hop(text, token=None, count=10):
    candidate = {"content": {"parts": [{"text": text}]}, "finishReason": "STOP"}
    if token:
        candidate.update(finishReason="CONTINUATION", continuationToken=token)
    return {"candidates": [candidate],
            "usageMetadata": {"promptTokenCount": count, "candidatesTokenCount": 2,
                              "cachedContentTokenCount": 3, "totalTokenCount": count + 2}}


@pytest.mark.parametrize("stream", [True, False])
def test_long_generation_reuses_exact_payload_and_sums_final_usage_per_hop(exchange, stream):
    requests, replies = exchange
    first, last = _hop("a", "secret-hop"), _hop("b", count=12)
    replies.extend([[{"usageMetadata": {"promptTokenCount": 10}}, first], [last]] if stream else [first, last])
    result = ask(max_tokens=131072, stream=stream)
    if stream:
        assembler = StreamAssembler()
        for chunk in result:
            assembler.consume(chunk)
        answer = assembler.finish()
        assert answer.content == "ab"
    else:
        answer = result
        assert answer.choices[0].delta.content == "ab"
    assert answer.usage.total_tokens == 26
    assert answer.usage.prompt_cache_hit_tokens == 6
    p1, p2 = [json.loads(r.content) for r in requests]
    assert p1["generationConfig"]["maxOutputTokens"] == 131072
    assert p2 == {**p1, "continuationToken": "secret-hop"}


def test_long_generation_rejects_repeated_token(exchange):
    exchange[1].extend([[_hop("", "repeat")], [_hop("", "repeat")]])
    with pytest.raises(nt.APIError, match="重复"):
        list(ask(max_tokens=131072, stream=True))
    assert len(exchange[0]) == 2


def test_long_generation_close_stops_before_next_request(exchange):
    exchange[1].append([_hop("a", "secret-hop")])
    response = ask(max_tokens=131072, stream=True)
    chunks = iter(response)
    assert next(chunks).choices[0].delta.content == "a"
    response.close()
    assert not list(chunks)
    assert len(exchange[0]) == 1


def test_harness_records_a_step_per_hop_and_no_plain_token(exchange, monkeypatch):
    import core.llm as llm

    manager = MemoryManager(":memory:")
    manager.create_session_explicit("gem")
    monkeypatch.setattr("core.app_context.get_manager", lambda: manager)
    monkeypatch.setattr(llm, "_provider_request_options", lambda *a, **kw: {"max_tokens": 131072})
    exchange[1].extend([[_hop("first", "private-token-01")], [_hop("last", count=12)]])
    try:
        events = list(llm.chat_with_model_events(
            MODEL, "test", [{"role": "user", "content": "hi"}], api_base=BASE,
            persist=True, parent_session="gem", turn_id="gem-turn",
            consume_background_notifications=False,
        ))
        rows = manager.conn.execute(
            "SELECT status, options_sha256 FROM harness_steps WHERE turn_id='gem-turn' ORDER BY ordinal"
        ).fetchall()
        assert [r[0] for r in rows] == ["completed", "completed"]
        assert rows[0][1] != rows[1][1]
        assert manager.get_history("gem")[-1]["content"] == "firstlast"
        assert "private-token-01" not in str(events) + str(list(manager.conn.iterdump()))
    finally:
        manager.close()


def test_long_output_counts_repeated_input_for_billing_only(exchange):
    from core.llm_diagnostics import _account_server_usage, get_session_window_usage

    exchange[1].extend([[_hop("a", "secret-hop")], [_hop("b", count=12)]])
    usage = list(ask(max_tokens=131072, stream=True))[-1].usage
    _account_server_usage(usage, model_name=MODEL, api_base=BASE, session_id="gem-window",
                          cache_scope="main", invalidation_reason="")
    assert usage.total_tokens == 26
    assert get_session_window_usage("gem-window")["latest_total"] == 14


def test_model_admin_advertises_gemini_and_discovers_models(exchange, monkeypatch):
    from core import tools_admin_model

    spec = tools_admin_model.build_specs()[0]
    assert "gemini" in spec.input_schema["properties"]["protocol"]["enum"]
    provider = {"id": "g", "name": "Google", "api_key": "test", "protocol": "gemini", "base_url": BASE}
    monkeypatch.setattr(tools_admin_model.model_manager, "load_config", lambda: {"providers": [provider]})
    exchange[1].append({"models": [{"name": "models/gemini-4-neon",
                                    "supportedGenerationMethods": ["generateContent"]}]})
    result = json.loads(tools_admin_model.model_manage("fetch_models", provider="g"))
    assert result["ok"] and result["models"] == ["gemini-4-neon"]


def test_agent_roundtrip_with_parallel_tools_and_followup(exchange, monkeypatch):
    import core.llm as llm

    requests, replies = exchange
    replies.extend([
        [{"candidates": [{"content": {"parts": [
            {"functionCall": {"name": "read_file", "args": {"file_path": "a"}}, "thoughtSignature": "s1"},
            {"functionCall": {"name": "read_file", "args": {"file_path": "b"}}},
        ]}, "finishReason": "STOP"}]}],
        [{"candidates": [{"content": {"parts": [
            {"functionCall": {"name": "read_file", "args": {"file_path": "c"}}, "thoughtSignature": "s2"}
        ]}, "finishReason": "STOP"}]}],
        [_hop("done")],
    ])

    def read(tc, **kwargs):
        return {"role": "tool", "tool_call_id": tc["id"], "name": "read_file",
                "content": json.loads(tc["function"]["arguments"])["file_path"]}

    monkeypatch.setattr(llm, "_execute_single_tool_call", read)
    events = list(llm.chat_with_model_events(
        MODEL, "test", [{"role": "user", "content": "read files"}], api_base=BASE,
        persist=False, turn_id="gem-tool-turn", consume_background_notifications=False,
    ))
    assert len([e for e in events if e.kind == "tool_finished"]) == 3
    assert len(requests) == 3
    turns = json.loads(requests[-1].content)["contents"]
    parts = [p for turn in turns for p in turn["parts"]]
    assert [p["thoughtSignature"] for p in parts if "thoughtSignature" in p] == ["s1", "s2"]
    call_ids = [p["functionCall"]["id"] for p in parts if "functionCall" in p]
    responses = [p["functionResponse"] for p in parts if "functionResponse" in p]
    assert len(set(call_ids)) == 3
    assert [r["id"] for r in responses] == call_ids
    assert [r["response"]["result"] for r in responses] == ["a", "b", "c"]


def test_partial_stream_without_finish_is_not_a_completed_reply(exchange):
    exchange[1].append([{"candidates": [{"content": {"parts": [{"text": "partial"}]}}]}])
    with pytest.raises(nt.APIError, match="结束标记"):
        list(ask(stream=True, max_tokens=131072))


def test_google_resource_name_does_not_duplicate_models_segment(exchange):
    ask("gemini/models/gemini-4-hydrogen")
    assert str(exchange[0][0].url) == BASE + "/models/gemini-4-hydrogen:generateContent"


def test_google_invalid_tool_arguments_are_rejected_before_dispatch(exchange):
    with pytest.raises(ValueError, match="工具参数"):
        ask(messages=[{"role": "assistant", "tool_calls": [
            {"id": "id", "function": {"name": "read_file", "arguments": "broken"}}
        ]}])
    assert not exchange[0]


def test_google_native_key_cannot_be_forwarded_to_relay(exchange, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-google-key")
    nt.native_completion(model=MODEL, messages=[], api_base="https://relay.example/v1")
    assert "authorization" not in exchange[0][0].headers


def test_gemini_25_default_configuration_has_supported_budget(exchange):
    from core.llm_dialects import _provider_request_options
    options = _provider_request_options("gemini/gemini-2.5-pro", BASE)
    assert options["max_tokens"] == 65536

import json
from types import SimpleNamespace

import core.llm_native_transport as nt
from core.harness.stream_assembler import StreamAssembler
from core.llm_dialects import _strip_media_and_merge
from core.reasoning_capabilities import get_reasoning_capability


class _FakeHttpResponse:
    def __init__(self, payload=None, lines=None):
        self.status_code = 200
        self._payload = payload or {}
        self._lines = lines or []
        self.closed = False

    def iter_lines(self):
        for line in self._lines:
            yield line

    def close(self):
        self.closed = True

    def json(self):
        return self._payload


class _FakeClient:
    def __init__(self, response):
        self._response = response
        self.last_payload = None
        self.last_url = None
        self.last_headers = None

    def build_request(self, method, url, headers=None, json=None, timeout=None):
        self.last_payload = json
        self.last_url = url
        self.last_headers = headers or {}
        self.last_timeout = timeout
        return object()

    def send(self, req, stream=False):
        return self._response


def _edit_file_like_tool():
    return {
        "type": "function",
        "function": {
            "name": "edit_file",
            "description": "Edit file",
            "parameters": {
                "type": "object",
                "properties": {
                    "file_path": {"type": "string"},
                    "target_content": {"type": "string"},
                    "replacement_content": {"type": "string"},
                },
                "required": ["file_path", "replacement_content"],
                "allOf": [{
                    "anyOf": [
                        {"type": "object", "required": ["target_content"]},
                        {"type": "object", "required": ["start_line", "end_line"]},
                    ]
                }],
            },
        },
    }


def test_claude_openai_route_strips_forbidden_root_combinators(monkeypatch):
    client = _FakeClient(_FakeHttpResponse(payload={
        "id": "chatcmpl-1",
        "model": "claude-opus-5-5",
        "choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
    }))
    monkeypatch.setattr(nt, "_client_instance", client)

    original_tool = _edit_file_like_tool()
    nt.native_completion(
        model="openai/claude-opus-5-5",
        api_key="k",
        api_base="https://api.openai-next.com/v1",
        messages=[{"role": "user", "content": "hi"}],
        tools=[original_tool],
    )

    sent_params = client.last_payload["tools"][0]["function"]["parameters"]
    assert "allOf" not in sent_params
    assert "anyOf" not in sent_params
    assert "oneOf" not in sent_params
    # Original input schema dict must not be mutated
    assert "allOf" in original_tool["function"]["parameters"]


def test_non_claude_openai_route_preserves_root_combinators(monkeypatch):
    client = _FakeClient(_FakeHttpResponse(payload={
        "id": "chatcmpl-2",
        "model": "gpt-6.2-sol",
        "choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
    }))
    monkeypatch.setattr(nt, "_client_instance", client)

    original_tool = _edit_file_like_tool()
    nt.native_completion(
        model="openai/gpt-6.2-sol",
        api_key="k",
        api_base="https://api.openai-next.com/v1",
        messages=[{"role": "user", "content": "hi"}],
        tools=[original_tool],
    )

    sent_params = client.last_payload["tools"][0]["function"]["parameters"]
    assert "allOf" in sent_params


def test_claude_anthropic_route_strips_forbidden_root_combinators(monkeypatch):
    client = _FakeClient(_FakeHttpResponse(payload={
        "id": "msg-1",
        "model": "claude-sonnet-5-5",
        "content": [{"type": "text", "text": "ok"}],
        "stop_reason": "end_turn",
        "usage": {"input_tokens": 10, "output_tokens": 2},
    }))
    monkeypatch.setattr(nt, "_client_instance", client)

    nt.native_completion(
        model="anthropic/claude-sonnet-5-5",
        api_key="k",
        api_base="https://api.openai-next.com",
        messages=[{"role": "user", "content": "hi"}],
        tools=[_edit_file_like_tool()],
    )

    sent_schema = client.last_payload["tools"][0]["input_schema"]
    assert "allOf" not in sent_schema
    assert sent_schema["required"] == ["file_path", "replacement_content"]


def test_gemini_route_detection_and_openai_next_auto_upgrade():
    assert nt._is_gemini_route("gemini/gemini-4-neon", "https://example.com/v1") is True
    assert nt._is_gemini_route("openai/gemini-4-hydrogen", "https://api.openai-next.com/v1") is True
    assert nt._is_gemini_route("openai/gemini-4-neon", "https://us.api.openai-next.com/v1") is True
    assert nt._is_gemini_route("openai/gemini-4-hydrogen", "https://relay.example.com/v1") is False
    assert nt._is_gemini_route("openai/gpt-6.2-sol", "https://api.openai-next.com/v1") is False
    assert nt._is_gemini_route("anthropic/gemini-4-neon", "https://api.openai-next.com/v1") is False


def test_gemini_resolve_endpoint_and_auth_headers():
    url_next, headers_next = nt._gemini_resolve_endpoint(
        clean_model="gemini-4-neon",
        api_base="https://api.openai-next.com/v1",
        api_key="next-secret",
        is_stream=True,
        extra_headers=None,
    )
    assert url_next == "https://api.openai-next.com/v1beta/models/gemini-4-neon:streamGenerateContent?alt=sse"
    assert headers_next["Authorization"] == "Bearer next-secret"
    assert "x-goog-api-key" not in headers_next

    url_google, headers_google = nt._gemini_resolve_endpoint(
        clean_model="gemini-2.5-pro",
        api_base="https://generativelanguage.googleapis.com/v1beta",
        api_key="goog-secret",
        is_stream=False,
        extra_headers=None,
    )
    assert url_google == "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-pro:generateContent"
    assert headers_google["x-goog-api-key"] == "goog-secret"
    assert "Authorization" not in headers_google


def test_gemini_schema_sanitization_cleans_unsupported_keywords():
    tools = [
        _edit_file_like_tool(),
        {
            "type": "function",
            "function": {
                "name": "novel_wordcount",
                "description": "Count words",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "chapter": {"type": ["integer", "string"], "description": "chapter"},
                    },
                    "additionalProperties": False,
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "list_projects",
                "description": "List projects",
                "parameters": {"type": "object", "properties": {}},
            },
        },
    ]
    translated = nt._gemini_translate_tools(tools)
    decls = translated[0]["functionDeclarations"]
    assert len(decls) == 3
    edit_params = decls[0]["parameters"]
    assert "allOf" not in edit_params
    wc_params = decls[1]["parameters"]
    assert "additionalProperties" not in wc_params
    assert wc_params["properties"]["chapter"]["type"] == "string"
    lp_params = decls[2]["parameters"]
    assert lp_params == {"type": "object"}


def test_gemini_message_translation_and_thought_signature_roundtrip():
    messages = [
        {"role": "system", "content": "sys prompt"},
        {"role": "user", "content": "check dir"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [{
                "id": "call_g1",
                "type": "function",
                "thought_signature": "sig-abc-123",
                "function": {"name": "list_directory", "arguments": '{"dir_path": "."}'},
            }],
        },
        {"role": "tool", "tool_call_id": "call_g1", "content": "main.py"},
    ]
    system_inst, contents = nt._gemini_translate_messages(messages)
    assert system_inst == {"parts": [{"text": "sys prompt"}]}
    assert [c["role"] for c in contents] == ["user", "model", "user"]
    model_part = contents[1]["parts"][0]
    assert model_part["thoughtSignature"] == "sig-abc-123"
    assert model_part["functionCall"] == {
        "name": "list_directory",
        "args": {"dir_path": "."},
        "id": "call_g1",
    }
    tool_resp_part = contents[2]["parts"][0]["functionResponse"]
    assert tool_resp_part == {
        "name": "list_directory",
        "response": {"result": "main.py"},
        "id": "call_g1",
    }


def test_gemini_streaming_normalizer_and_stream_assembler_preserve_thought_signature(monkeypatch):
    sse_lines = [
        'data: {"candidates":[{"content":{"role":"model","parts":[{"thought":true,"text":"Thinking..."}]}}],"modelVersion":"gemini-4-neon"}',
        'data: {"candidates":[{"content":{"role":"model","parts":[{"thoughtSignature":"sig-xyz","functionCall":{"id":"call_9","name":"list_directory","args":{"dir_path":"."}}}]},"finishReason":"STOP"}],"usageMetadata":{"promptTokenCount":100,"cachedContentTokenCount":80,"candidatesTokenCount":12,"thoughtsTokenCount":30,"totalTokenCount":142}}',
    ]
    client = _FakeClient(_FakeHttpResponse(lines=sse_lines))
    monkeypatch.setattr(nt, "_client_instance", client)

    stream = nt.native_completion(
        model="openai/gemini-4-neon",
        api_key="k",
        api_base="https://api.openai-next.com/v1",
        messages=[{"role": "user", "content": "list"}],
        tools=[_edit_file_like_tool()],
        stream=True,
        max_tokens=128000,
        reasoning_effort="high",
    )

    assert client.last_url == "https://api.openai-next.com/v1beta/models/gemini-4-neon:streamGenerateContent?alt=sse"
    assert client.last_payload["generationConfig"]["maxOutputTokens"] == 65536
    assert client.last_payload["generationConfig"]["thinkingConfig"] == {
        "thinkingLevel": "HIGH",
        "includeThoughts": True,
    }

    asm = StreamAssembler(keep_reasoning_fields=True)
    for ch in stream:
        asm.consume(ch)
    res = asm.finish()
    assert res.finish_reason == "tool_calls"
    assert res.reasoning_content == "Thinking..."
    assert len(res.tool_calls) == 1
    assert res.tool_calls[0]["thought_signature"] == "sig-xyz"
    assert res.usage.prompt_tokens == 100
    assert res.usage.completion_tokens == 42
    assert res.usage.prompt_cache_hit_tokens == 80


def test_strip_media_and_merge_strips_thought_signature_for_non_gemini():
    history = [
        {"role": "user", "content": "hi"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [{
                "id": "call_1",
                "type": "function",
                "thought_signature": "sig-only-for-gemini",
                "function": {"name": "list_directory", "arguments": "{}"},
            }],
        },
        {"role": "tool", "tool_call_id": "call_1", "content": "ok"},
    ]
    cleaned_gpt, _, _ = _strip_media_and_merge(history, model_name="openai/gpt-6.2-sol")
    assert "thought_signature" not in cleaned_gpt[1]["tool_calls"][0]

    cleaned_gemini, _, _ = _strip_media_and_merge(history, model_name="gemini/gemini-4-neon")
    assert cleaned_gemini[1]["tool_calls"][0]["thought_signature"] == "sig-only-for-gemini"


def test_stream_assembler_omits_thought_signature_when_absent():
    delta = SimpleNamespace(
        content="",
        reasoning_content="",
        tool_calls=[nt.ChunkToolCall(
            index=0,
            id="call_abc",
            function=nt.ToolCallFunction(name="read_file", arguments='{"file_path":"a.py"}'),
        )],
        provider_specific_fields=None,
    )
    chunk = SimpleNamespace(choices=[SimpleNamespace(delta=delta, finish_reason="tool_calls")], usage=None)
    asm = StreamAssembler()
    asm.consume(chunk)
    res = asm.finish()
    assert "thought_signature" not in res.tool_calls[0]


def test_opendev_models_reasoning_capabilities():
    assert get_reasoning_capability("openai/gpt-6.2-sol").options == (
        "default", "low", "medium", "high", "xhigh", "max"
    )
    assert get_reasoning_capability("openai/grok-4.6").options == (
        "default", "low", "medium", "high"
    )
    assert get_reasoning_capability("openai/claude-opus-5-5").options == (
        "default", "off", "low", "medium", "high", "xhigh", "max"
    )
    assert get_reasoning_capability("openai/claude-sonnet-5-5").options == (
        "default", "off", "low", "medium", "high", "xhigh", "max"
    )
    assert get_reasoning_capability("gemini/gemini-4-hydrogen").options == (
        "default", "low", "medium", "high", "xhigh"
    )
    assert get_reasoning_capability("openai/gemini-4-neon").options == (
        "default", "low", "medium", "high", "xhigh"
    )


def _mock_stream_chunk(content="", reasoning="", tool_calls=None):
    delta = SimpleNamespace(
        content=content,
        reasoning_content=reasoning,
        tool_calls=tool_calls,
        provider_specific_fields=None,
    )
    return SimpleNamespace(
        choices=[SimpleNamespace(delta=delta)],
        usage=None,
    )


def test_claude_openai_route_persists_reasoning_content_without_provider_replay(tmp_path, monkeypatch):
    import core.llm as llm
    from core.memory import MemoryManager

    manager = MemoryManager(str(tmp_path / "claude_reasoning.db"))
    manager.create_session_explicit("sess-claude")
    monkeypatch.setattr("core.app_context.get_manager", lambda: manager)
    monkeypatch.setattr(
        llm,
        "completion",
        lambda **kwargs: iter([
            _mock_stream_chunk(reasoning="step 1"),
            _mock_stream_chunk(content="done"),
        ]),
    )

    messages = [{"role": "user", "content": "hi"}]
    events = list(llm.chat_with_model_events(
        "openai/claude-sonnet-5-5",
        "k",
        messages,
        api_base="https://api.openai-next.com/v1",
        persist=True,
        parent_session="sess-claude",
        turn_id="turn-claude-reasoning",
        consume_background_notifications=False,
    ))

    thinking_deltas = [ev.payload["text"] for ev in events if ev.kind == "thinking_delta"]
    assert "".join(thinking_deltas) == "step 1"

    history = manager.get_history("sess-claude")
    assistant_msgs = [m for m in history if m["role"] == "assistant"]
    assert len(assistant_msgs) == 1
    assert assistant_msgs[0]["reasoning_content"] == "step 1"

    # Cross-turn DB reload must keep stripping reasoning_content from provider payload
    provider_msgs, _, _ = _strip_media_and_merge(
        history,
        model_name="openai/claude-sonnet-5-5",
        api_base="https://api.openai-next.com/v1",
    )
    assert "reasoning_content" not in provider_msgs[-1]


def test_persisted_reasoning_preserves_deepseek_empty_string_contract(tmp_path, monkeypatch):
    import core.llm as llm
    from core.memory import MemoryManager

    manager = MemoryManager(str(tmp_path / "deepseek_reasoning.db"))
    manager.create_session_explicit("sess-ds")
    monkeypatch.setattr("core.app_context.get_manager", lambda: manager)

    tc = nt.ChunkToolCall(
        index=0,
        id="call_ds_1",
        function=nt.ToolCallFunction(name="read_file", arguments='{"file_path":"a.py"}'),
    )
    responses = [
        iter([_mock_stream_chunk(content="", reasoning="", tool_calls=[tc])]),
        iter([_mock_stream_chunk(content="finished")]),
    ]
    monkeypatch.setattr(llm, "completion", lambda **kwargs: responses.pop(0))
    monkeypatch.setattr(
        llm,
        "_execute_single_tool_call",
        lambda *args, **kwargs: {
            "role": "tool",
            "tool_call_id": "call_ds_1",
            "name": "read_file",
            "content": "ok",
        },
    )

    messages = [{"role": "user", "content": "read"}]
    list(llm.chat_with_model_events(
        "deepseek/deepseek-reasoner",
        "k",
        messages,
        api_base="https://api.deepseek.com",
        persist=True,
        parent_session="sess-ds",
        turn_id="turn-ds-empty-reasoning",
        consume_background_notifications=False,
    ))

    persisted_tool_turn = next(
        m for m in manager.get_history("sess-ds")
        if m["role"] == "assistant" and m.get("tool_calls")
    )
    assert persisted_tool_turn["reasoning_content"] == ""


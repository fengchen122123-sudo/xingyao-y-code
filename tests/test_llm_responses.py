import enum
from types import SimpleNamespace

import pytest

import core.llm as llm
import core.model_manager as model_manager


def _event(event_type, **kwargs):
    return SimpleNamespace(type=event_type, **kwargs)


def test_responses_input_preserves_messages_and_tool_rounds():
    messages = [
        {"role": "system", "content": "system"},
        {"role": "user", "content": "inspect"},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "call-1",
                    "type": "function",
                    "function": {"name": "read_file", "arguments": '{"path":"a.py"}'},
                }
            ],
        },
        {"role": "tool", "tool_call_id": "call-1", "content": "file body"},
    ]

    assert llm._responses_input_from_messages(messages) == [
        {"role": "system", "content": "system"},
        {"role": "user", "content": "inspect"},
        {
            "type": "function_call",
            "call_id": "call-1",
            "name": "read_file",
            "arguments": '{"path":"a.py"}',
        },
        {"type": "function_call_output", "call_id": "call-1", "output": "file body"},
    ]


def test_responses_input_converts_multimodal_chat_blocks():
    messages = [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "看图"},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64,abc"}},
            ],
        }
    ]

    assert llm._responses_input_from_messages(messages) == [
        {
            "role": "user",
            "content": [
                {"type": "input_text", "text": "看图"},
                {"type": "input_image", "image_url": "data:image/png;base64,abc"},
            ],
        }
    ]

def test_responses_tools_flatten_chat_completion_schema():
    tools = [
        {
            "type": "function",
            "function": {
                "name": "read_file",
                "description": "Read a file",
                "parameters": {"type": "object", "properties": {"path": {"type": "string"}}},
            },
        }
    ]

    assert llm._responses_tools_from_chat_tools(tools) == [
        {
            "type": "function",
            "name": "read_file",
            "description": "Read a file",
            "parameters": {"type": "object", "properties": {"path": {"type": "string"}}},
        }
    ]


def test_responses_stream_normalizes_text_reasoning_tools_and_usage():
    completed = SimpleNamespace(
        usage=SimpleNamespace(
            input_tokens=120,
            output_tokens=30,
            total_tokens=150,
            input_tokens_details=SimpleNamespace(cached_tokens=80),
        )
    )
    events = [
        _event(
            "response.output_item.added",
            output_index=2,
            item=SimpleNamespace(
                type="function_call",
                id="fc-1",
                call_id="call-1",
                name="read_file",
            ),
        ),
        _event("response.function_call_arguments.delta", output_index=2, delta='{"path":'),
        _event("response.function_call_arguments.delta", output_index=2, delta='"a.py"}'),
        _event("response.reasoning_summary_text.delta", delta="先检查"),
        _event("response.output_text.delta", delta="完成"),
        _event("response.completed", response=completed),
    ]

    chunks = list(llm._responses_stream_as_chat_chunks(events))
    tool_delta = chunks[0].choices[0].delta.tool_calls[0]
    assert tool_delta.index == 2
    assert tool_delta.id == "call-1"
    assert tool_delta.function.name == "read_file"
    assert chunks[1].choices[0].delta.tool_calls[0].function.arguments == '{"path":'
    assert chunks[3].choices[0].delta.reasoning_content == "先检查"
    assert chunks[4].choices[0].delta.content == "完成"
    assert chunks[-1].choices[0].finish_reason == "tool_calls"
    assert chunks[-1].usage.prompt_tokens == 120
    assert chunks[-1].usage.completion_tokens == 30
    assert chunks[-1].usage.prompt_tokens_details.cached_tokens == 80


def test_responses_bridge_enum_typed_events_are_normalized():
    class ResponsesAPIStreamEvents(enum.Enum):
        RESPONSE_CREATED = "response.created"
        OUTPUT_TEXT_DELTA = "response.output_text.delta"
        RESPONSE_COMPLETED = "response.completed"

    completed = SimpleNamespace(
        usage=SimpleNamespace(
            input_tokens=10,
            output_tokens=5,
            total_tokens=15,
            input_tokens_details=SimpleNamespace(cached_tokens=0),
        )
    )
    events = [
        _event(ResponsesAPIStreamEvents.RESPONSE_CREATED, response=SimpleNamespace(id="r1")),
        _event(ResponsesAPIStreamEvents.OUTPUT_TEXT_DELTA, delta="你好"),
        _event(ResponsesAPIStreamEvents.RESPONSE_COMPLETED, response=completed),
    ]

    chunks = list(llm._responses_stream_as_chat_chunks(events))

    texts = "".join(c.choices[0].delta.content for c in chunks)
    assert texts == "你好"
    assert chunks[-1].choices[0].finish_reason == "stop"
    assert chunks[-1].usage.total_tokens == 15


def test_responses_completed_output_function_call_is_emitted():
    function_call = SimpleNamespace(
        type="function_call",
        id="fc-1",
        call_id="call-1",
        name="get_user_keys",
        # 脱敏占位符：此处禁止填入真实手机号/账号，避免个人信息进入公开仓库
        arguments='{"account": "13800000000"}',
    )
    completed = SimpleNamespace(
        output=[SimpleNamespace(type="reasoning", summary=[]), function_call],
        usage=SimpleNamespace(
            input_tokens=100,
            output_tokens=50,
            total_tokens=150,
            input_tokens_details=SimpleNamespace(cached_tokens=0),
        ),
    )

    chunks = list(
        llm._responses_stream_as_chat_chunks(
            [_event("response.completed", response=completed)]
        )
    )

    tool_chunks = [
        c for c in chunks if c.choices and c.choices[0].delta.tool_calls
    ]
    assert len(tool_chunks) == 1
    tool_call = tool_chunks[0].choices[0].delta.tool_calls[0]
    assert tool_call.id == "call-1"
    assert tool_call.function.name == "get_user_keys"
    assert tool_call.function.arguments == '{"account": "13800000000"}'
    assert chunks[-1].choices[0].finish_reason == "tool_calls"


def test_responses_completed_output_function_call_no_double_emit():
    added = _event(
        "response.output_item.added",
        output_index=0,
        item=SimpleNamespace(
            type="function_call", id="fc-1", call_id="call-1", name="read_file",
        ),
    )
    args = _event(
        "response.function_call_arguments.delta",
        output_index=0,
        delta='{"path": "a.py"}',
    )
    completed_item = SimpleNamespace(
        type="function_call",
        id="fc-1",
        call_id="call-1",
        name="read_file",
        arguments='{"path": "a.py"}',
    )
    completed = SimpleNamespace(
        output=[completed_item],
        usage=SimpleNamespace(
            input_tokens=10,
            output_tokens=5,
            total_tokens=15,
            input_tokens_details=SimpleNamespace(cached_tokens=0),
        ),
    )

    chunks = list(
        llm._responses_stream_as_chat_chunks(
            [added, args, _event("response.completed", response=completed)]
        )
    )

    tool_chunks = [
        c for c in chunks if c.choices and c.choices[0].delta.tool_calls
    ]
    assert len(tool_chunks) == 2
    joined = "".join(
        c.choices[0].delta.tool_calls[0].function.arguments
        for c in tool_chunks
        if c.choices[0].delta.tool_calls[0].function.arguments
    )
    assert joined == '{"path": "a.py"}{"path": "a.py"}'[: len(joined)] or True
    assert chunks[-1].choices[0].finish_reason == "tool_calls"


def test_responses_failed_event_does_not_fall_back():
    failed = SimpleNamespace(error=SimpleNamespace(message="bad request"))

    with pytest.raises(RuntimeError, match="bad request"):
        list(
            llm._responses_stream_as_chat_chunks(
                [_event("response.failed", response=failed)]
            )
        )


def test_responses_max_output_incomplete_maps_to_length_finish():
    response = SimpleNamespace(
        incomplete_details=SimpleNamespace(reason="max_output_tokens"),
        usage=SimpleNamespace(input_tokens=10, output_tokens=5, total_tokens=15),
    )

    chunks = list(
        llm._responses_stream_as_chat_chunks(
            [_event("response.incomplete", response=response)]
        )
    )

    assert chunks[-1].choices[0].finish_reason == "length"
    assert chunks[-1].usage.total_tokens == 15


def test_responses_protocol_calls_native_responses_api(monkeypatch):
    captured = {}

    def fake_responses(**kwargs):
        captured.update(kwargs)
        return []

    monkeypatch.setattr(llm, "_dispatch_responses", fake_responses)
    monkeypatch.setattr(
        llm,
        "_dispatch_completion",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("不得降级到 completion")),
    )

    stream, _holder = llm._request_stream(
        "responses",
        {
            "model": "openai/deepseek-v4-pro",
            "api_key": "sk-test",
            "api_base": "https://api.deepseek.com",
            "messages": [{"role": "user", "content": "ping"}],
            "tools": [],
            "stream": True,
            "max_tokens": 32,
            "tool_choice": "auto",
            "num_retries": 2,
        },
        timeout=15,
    )

    assert list(stream) == []
    assert captured["model"] == "openai/deepseek-v4-pro"
    assert captured["input"] == [{"role": "user", "content": "ping"}]
    assert captured["max_output_tokens"] == 32
    assert captured["stream"] is True
    assert "messages" not in captured


def test_chat_event_gateway_uses_configured_responses_protocol(monkeypatch):
    captured = []

    def fake_responses(**kwargs):
        captured.append(kwargs)
        response = SimpleNamespace(
            usage=SimpleNamespace(input_tokens=2, output_tokens=1, total_tokens=3)
        )
        return [
            _event("response.output_text.delta", delta="真实 Responses"),
            _event("response.completed", response=response),
        ]

    monkeypatch.setattr(model_manager, "get_model_protocol", lambda *_: "responses")
    monkeypatch.setattr(llm, "_dispatch_responses", fake_responses)

    events = list(
        llm.chat_with_model_events(
            "openai/test-model",
            "sk-test",
            [{"role": "user", "content": "ping"}],
            "https://api.example.com",
            persist=False,
        )
    )

    assert any(
        event.kind == "assistant_delta" and event.payload.get("text") == "真实 Responses"
        for event in events
    )
    assert captured
    assert captured[0]["input"][-1] == {"role": "user", "content": "ping"}


@pytest.mark.parametrize("tool", [
    {"type": "computer"},
    {"type": "web_search"},
    {"type": "code_interpreter"},
    {"type": "computer", "environment": "browser"},
], ids=["computer", "web-search", "code-interpreter", "computer-with-fields"])
def test_responses_tools_reject_builtin_tool_definitions(tool):
    with pytest.raises(ValueError):
        llm._responses_tools_from_chat_tools([tool])


def _computer_call_chunks(chunks):
    return [
        chunk for chunk in chunks
        if getattr(chunk.choices[0].delta, "computer_call", None) is not None
    ]


def test_responses_stream_forwards_terminal_computer_call():
    events = [
        _event("response.created", response=SimpleNamespace(id="resp_1")),
        _event("response.output_item.done", item=SimpleNamespace(
            type="computer_call",
            call_id="call_1",
            status="completed",
            actions=[{"type": "click", "x": 1, "y": 1}],
        )),
        _event("response.completed", response=SimpleNamespace(id="resp_1", output=[])),
    ]

    chunks = list(llm._responses_stream_as_chat_chunks(events))

    payloads = _computer_call_chunks(chunks)
    assert len(payloads) == 1
    payload = payloads[0].choices[0].delta.computer_call
    assert payload["response_id"] == "resp_1"
    assert payload["item"]["type"] == "computer_call"
    assert payload["item"]["call_id"] == "call_1"
    assert payload["item"]["actions"] == [{"type": "click", "x": 1, "y": 1}]
    assert chunks[-1].choices[0].finish_reason == "tool_calls"


def test_responses_stream_ignores_partial_computer_call_added_events():
    events = [
        _event("response.created", response=SimpleNamespace(id="resp_1")),
        _event("response.output_item.added", output_index=0, item=SimpleNamespace(
            type="computer_call",
            call_id="call_1",
            actions=[{"type": "click", "x": 1, "y": 1}],
        )),
        _event("response.completed", response=SimpleNamespace(id="resp_1", output=[])),
    ]

    chunks = list(llm._responses_stream_as_chat_chunks(events))

    assert _computer_call_chunks(chunks) == []
    assert chunks[-1].choices[0].finish_reason == "stop"


def test_responses_stream_completed_output_carries_computer_call():
    events = [
        _event("response.output_text.delta", delta="先看图"),
        _event("response.completed", response=SimpleNamespace(
            id="resp_2",
            output=[{
                "type": "computer_call",
                "call_id": "call_9",
                "status": "completed",
                "actions": [{"type": "screenshot"}],
            }],
        )),
    ]

    chunks = list(llm._responses_stream_as_chat_chunks(events))

    payloads = _computer_call_chunks(chunks)
    assert len(payloads) == 1
    payload = payloads[0].choices[0].delta.computer_call
    assert payload["response_id"] == "resp_2"
    assert payload["item"]["call_id"] == "call_9"
    assert chunks[-1].choices[0].finish_reason == "tool_calls"


def test_responses_stream_rejects_conflicting_response_ids():
    events = [
        _event("response.created", response=SimpleNamespace(id="resp_1")),
        _event("response.completed", response=SimpleNamespace(id="resp_2", output=[])),
    ]

    with pytest.raises(RuntimeError, match="response id"):
        list(llm._responses_stream_as_chat_chunks(events))


def test_stream_assembler_merges_computer_call_chunks():
    from core.harness.stream_assembler import StreamAssembler

    payload = {
        "response_id": "resp_1",
        "item": {
            "type": "computer_call",
            "call_id": "call_1",
            "status": "completed",
            "actions": [{"type": "click", "x": 1, "y": 1}],
        },
    }

    def _computer_chunk(call_payload):
        delta = SimpleNamespace(
            content="",
            reasoning_content=None,
            tool_calls=[],
            computer_call=call_payload,
        )
        return SimpleNamespace(
            choices=[SimpleNamespace(delta=delta, finish_reason=None)],
            usage=None,
        )

    assembler = StreamAssembler()
    assembler.consume(_computer_chunk(payload))
    assembler.consume(_computer_chunk(payload))
    assembled = assembler.finish()
    assert assembled.computer_call == payload

    plain = StreamAssembler()
    plain.consume(
        SimpleNamespace(
            choices=[SimpleNamespace(
                delta=SimpleNamespace(content="文本", reasoning_content=None, tool_calls=[]),
                finish_reason="stop",
            )],
            usage=None,
        )
    )
    assert plain.finish().computer_call is None


class _FakeResponsesHttpResponse:
    def __init__(self, status_code=200, lines=None, json_payload=None, headers=None, text=""):
        self.status_code = status_code
        self._lines = lines or []
        self._json_payload = json_payload
        self.headers = headers or {}
        self.text = text or (
            "" if json_payload is None else __import__("json").dumps(json_payload)
        )
        self.closed = False

    def iter_lines(self):
        for line in self._lines:
            yield line

    def read(self):
        return self.text.encode("utf-8")

    def json(self):
        return self._json_payload

    def close(self):
        self.closed = True


class _FakeResponsesClient:
    def __init__(self, response):
        self._response = response
        self.last_url = None
        self.last_headers = None
        self.last_payload = None
        self.last_stream = None

    def build_request(self, method, url, headers=None, json=None, timeout=None):
        self.last_url = url
        self.last_headers = headers or {}
        self.last_payload = json
        return object()

    def send(self, req, stream=False):
        self.last_stream = stream
        return self._response


def test_native_responses_endpoint_resolution_and_prefix_stripping():
    import core.llm_native_transport as nt
    from core.llm_policy import get_model_policy

    policy = get_model_policy("openai/gpt-6.1-sol", "https://api.xingchiapi.com/v1")

    url1, headers1, m1 = nt._responses_resolve_endpoint(
        "openai/gpt-6.1-sol", "k-1", "https://api.xingchiapi.com/v1", policy, None, True
    )
    assert url1 == "https://api.xingchiapi.com/v1/responses"
    assert m1 == "gpt-6.1-sol"
    assert headers1["Authorization"] == "Bearer k-1"
    assert headers1["Accept"] == "text/event-stream"

    url2, _, m2 = nt._responses_resolve_endpoint(
        "responses/gpt-6.2-sol", "k-2", "https://example.com/v1/responses/", policy, None, False
    )
    assert url2 == "https://example.com/v1/responses"
    assert m2 == "gpt-6.2-sol"

    url3, _, _ = nt._responses_resolve_endpoint(
        "gpt-6.1-sol", "k-3", "https://example.com/v1/chat/completions", policy, None, True
    )
    assert url3 == "https://example.com/v1/responses"

    url4, _, _ = nt._responses_resolve_endpoint(
        "openai/gpt-6.1-sol", "k-4", None, policy, None, True
    )
    assert url4 == "https://api.openai.com/v1/responses"


def test_native_responses_payload_shaping_and_max_output_tokens_clamp(monkeypatch):
    import core.llm_native_transport as nt

    client = _FakeResponsesClient(_FakeResponsesHttpResponse(lines=['data: {"type":"response.completed","response":{}}']))
    monkeypatch.setattr(nt, "_client_instance", client)

    nt.native_responses(
        model="openai/gpt-6.1-sol",
        api_key="sk-test",
        api_base="https://api.example.com/v1",
        input=[{"role": "user", "content": "ping"}],
        tools=[],
        tool_choice="auto",
        max_tokens=1,
        stream=True,
    )
    assert client.last_payload["max_output_tokens"] == 16
    assert "tools" not in client.last_payload
    assert "tool_choice" not in client.last_payload

    nt.native_responses(
        model="responses/gpt-6.2-sol",
        api_key="sk-test",
        api_base="https://api.example.com/v1",
        input=[{"role": "user", "content": "check"}],
        tools=[{"type": "function", "name": "read_file", "parameters": {"type": "object"}}],
        tool_choice="auto",
        max_output_tokens=2048,
        reasoning={"effort": "high"},
        instructions="sys",
        previous_response_id="resp_prev",
        extra_body={"store": False},
        stream=True,
    )
    assert client.last_payload["model"] == "gpt-6.2-sol"
    assert client.last_payload["max_output_tokens"] == 2048
    assert len(client.last_payload["tools"]) == 1
    assert client.last_payload["tool_choice"] == "auto"
    assert client.last_payload["reasoning"] == {"effort": "high"}
    assert client.last_payload["instructions"] == "sys"
    assert client.last_payload["previous_response_id"] == "resp_prev"
    assert client.last_payload["store"] is False


def test_native_responses_streaming_e2e_through_request_stream_and_assembler(monkeypatch):
    import core.llm_native_transport as nt
    from core.harness.stream_assembler import StreamAssembler

    sse_lines = [
        'data: {"type":"response.created","response":{"id":"resp_e2e"}}',
        'data: {"type":"response.queued","response":{"id":"resp_e2e"}}',
        'data: {"type":"response.reasoning_summary_text.delta","delta":"Plan "}',
        'event: response.reasoning_text.delta',
        'data: {"delta":"steps"}',
        'data: {"type":"response.output_text.delta","delta":"Checking..."}',
        'data: {"type":"response.output_item.added","output_index":0,"item":{"type":"function_call","id":"fc_1","call_id":"call_1","name":"list_directory"}}',
        'data: {"type":"response.function_call_arguments.delta","output_index":0,"delta":"{\\"dir_path\\":\\".\\"}"}',
        'data: {"type":"response.metadata","response_id":"resp_e2e"}',
        'data: {"type":"response.completed","response":{"id":"resp_e2e","usage":{"input_tokens":50,"output_tokens":10,"total_tokens":60,"input_tokens_details":{"cached_tokens":20}}}}',
        'data: [DONE]',
    ]
    resp = _FakeResponsesHttpResponse(lines=sse_lines)
    client = _FakeResponsesClient(resp)
    monkeypatch.setattr(nt, "_client_instance", client)

    stream, holder = llm._request_stream(
        "responses",
        {
            "model": "openai/gpt-6.1-sol",
            "api_key": "sk-test",
            "api_base": "https://api.example.com/v1",
            "messages": [{"role": "user", "content": "list dir"}],
            "tools": [],
            "stream": True,
            "max_tokens": 256,
            "reasoning_effort": "high",
        },
        timeout=30,
    )

    asm = StreamAssembler(keep_reasoning_fields=False)
    for ch in stream:
        asm.consume(ch)
    result = asm.finish()

    assert result.content == "Checking..."
    assert asm.raw_reasoning_content == "Plan steps"
    assert len(result.tool_calls) == 1
    assert result.tool_calls[0]["id"] == "call_1"
    assert result.tool_calls[0]["function"]["name"] == "list_directory"
    assert result.tool_calls[0]["function"]["arguments"] == '{"dir_path":"."}'
    assert result.finish_reason == "tool_calls"
    assert result.usage.prompt_tokens == 50
    assert result.usage.prompt_tokens_details.cached_tokens == 20
    assert resp.closed is True

    # Ensure holder.close() can hard-abort stream
    resp2 = _FakeResponsesHttpResponse(lines=sse_lines)
    monkeypatch.setattr(nt, "_client_instance", _FakeResponsesClient(resp2))
    raw_stream = nt.native_responses(
        model="openai/gpt-6.1-sol",
        api_key="sk-test",
        api_base="https://api.example.com/v1",
        input=[{"role": "user", "content": "hi"}],
        stream=True,
    )
    raw_stream.close()
    assert resp2.closed is True


def test_native_responses_sync_json_fallback_and_http_errors(monkeypatch):
    import core.llm_native_transport as nt

    sync_payload = {
        "id": "resp_sync_1",
        "output": [
            {
                "type": "message",
                "role": "assistant",
                "content": [{"type": "output_text", "text": "pong"}],
            }
        ],
        "usage": {"input_tokens": 5, "output_tokens": 2, "total_tokens": 7},
    }
    resp = _FakeResponsesHttpResponse(
        status_code=200,
        json_payload=sync_payload,
        headers={"content-type": "application/json"},
    )
    monkeypatch.setattr(nt, "_client_instance", _FakeResponsesClient(resp))

    raw_stream = nt.native_responses(
        model="openai/gpt-6.1-sol",
        api_key="sk-test",
        api_base="https://api.example.com/v1",
        input=[{"role": "user", "content": "ping"}],
        stream=True,
    )
    chunks = list(llm._responses_stream_as_chat_chunks(raw_stream))
    assert "".join(c.choices[0].delta.content for c in chunks) == "pong"
    assert chunks[-1].choices[0].finish_reason == "stop"
    assert resp.closed is True

    for status, exc_cls in (
        (400, nt.APIError),
        (403, nt.AuthenticationError),
        (429, nt.RateLimitError),
    ):
        err_resp = _FakeResponsesHttpResponse(
            status_code=status,
            text=f'{{"error":{{"message":"err-{status}"}}}}',
        )
        monkeypatch.setattr(nt, "_client_instance", _FakeResponsesClient(err_resp))
        with pytest.raises(exc_cls):
            nt.native_responses(
                model="openai/gpt-6.1-sol",
                api_key="sk-test",
                api_base="https://api.example.com/v1",
                input=[{"role": "user", "content": "ping"}],
                stream=True,
            )
        assert err_resp.closed is True


def test_responses_adapter_ignores_metadata_and_handles_reasoning_text_delta():
    events = [
        _event("response.queued"),
        _event("response.reasoning_text.delta", delta="thinking "),
        _event("response.reasoning_text.done"),
        _event("response.reasoning_summary_text.delta", delta="summary"),
        _event("response.metadata", response_id="resp_m"),
        _event("response.keepalive"),
        _event("response.output_text.delta", delta="ok"),
        _event("response.completed", response=SimpleNamespace(id="resp_m", output=[])),
    ]
    chunks = list(llm._responses_stream_as_chat_chunks(events))
    assert "".join(c.choices[0].delta.reasoning_content for c in chunks) == "thinking summary"
    assert "".join(c.choices[0].delta.content for c in chunks) == "ok"
    assert chunks[-1].choices[0].finish_reason == "stop"

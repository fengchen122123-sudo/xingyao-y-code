"""手动启用的 Google 原生接口集成测试。只发送固定样例，不加载项目工具或会话。"""
import os

import pytest

from core.harness.stream_assembler import StreamAssembler
from core.llm_native_transport import native_completion


@pytest.mark.skipif(not os.environ.get("YCODE_GEMINI_LIVE_MODEL"),
                    reason="设置 YCODE_GEMINI_LIVE_MODEL 才会调用 Google 计费接口")
def test_live_gemini_function_call_and_response():
    model = os.environ["YCODE_GEMINI_LIVE_MODEL"]
    key = os.environ["GEMINI_API_KEY"]
    messages = [{"role": "user", "content": "Call read_code once, then answer with just the code it returns."}]
    tools = [{"type": "function", "function": {
        "name": "read_code", "description": "Get a short test code.",
        "parameters": {"type": "object", "properties": {}},
    }}]

    def generate(choice):
        response = native_completion(
            model=f"gemini/{model}", api_key=key, messages=messages, tools=tools,
            stream=True, tool_choice=choice, max_tokens=2048, timeout=60,
        )
        assembler = StreamAssembler()
        for chunk in response:
            assembler.consume(chunk)
        return assembler.finish()

    calls = generate("required").tool_calls
    assert len(calls) == 1 and calls[0]["function"]["name"] == "read_code"
    messages.extend([
        {"role": "assistant", "content": "", "tool_calls": calls},
        {"role": "tool", "tool_call_id": calls[0]["id"], "content": "ORBIT-927"},
    ])
    assert "ORBIT-927" in generate("none").content

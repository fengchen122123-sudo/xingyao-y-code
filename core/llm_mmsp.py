"""MMSP /v1/stream 与星瑶消息、原生流的适配。协议见 https://mmsp.penguin.ooo/zh/docs/server/ 。"""
from __future__ import annotations

import hashlib
import json

import httpx

from core import llm_native_transport as native
from core.harness.stream_assembler import StreamAssembler
from core.llm_dialects import _is_gemini_family


def _route(base, model):
    # Gemini 的签名与端点绑定，换厂商或模型后只发送通用历史。
    return hashlib.sha256(f"{base}\n{model}".encode()).hexdigest()


def _content_items(content):
    if isinstance(content, str):
        return [{"type": "text.done", "text": content}]
    items = []
    for part in content or []:
        if part["type"] == "text":
            items.append({"type": "text.done", "text": part["text"]})
        elif part["type"] == "image_url":
            image = part["image_url"]
            url = image.get("url") if isinstance(image, dict) else image
            if not isinstance(url, str) or not url:
                raise ValueError("MMSP 图片缺少 URL")
            items.append({"type": "image_url.done", "image_url": url})
        else:
            raise ValueError(f"MMSP 不支持的输入类型: {part['type']}")
    return items


def _assistant_items(message, route):
    calls = {}
    for call in message.get("tool_calls") or []:
        function = call["function"]
        calls[call["id"]] = {
            "type": "tool_call.done", "tool_call_id": call["id"],
            "name": function["name"], "arguments": function["arguments"],
        }
    replay = message.get("_mmsp")
    if replay and replay["route"] == route:
        # 工具参数只从规范消息取，避免另存一份未脱敏的电脑操控参数。
        items = []
        for item in replay["items"]:
            if item["type"] == "tool_call.done":
                item = {**item, **calls.pop(item["tool_call_id"])}
            items.append(item)
        if calls:
            raise ValueError("MMSP 历史工具调用与签名记录不匹配")
        return items
    items = _content_items(message["content"]) if message.get("content") else []
    return [*items, *calls.values()]


def _translate_messages(messages, route):
    systems, turns = [], []
    for message in messages:
        role = message["role"]
        content = message.get("content")
        if role in ("system", "developer"):
            systems.append("".join(item["text"] for item in _content_items(content)))
            continue
        if role == "assistant":
            items = _assistant_items(message, route)
        elif role == "user":
            items = _content_items(content)
        elif role == "tool":
            role = "user"
            parts = _content_items(content)
            result = {
                "type": "tool_result.done", "tool_call_id": message["tool_call_id"],
                "text": "\n".join(p["text"] for p in parts if "text" in p),
            }
            images = [p["image_url"] for p in parts if "image_url" in p]
            if images:
                result["images"] = images
            items = [result]
        else:
            raise ValueError(f"MMSP 不支持的消息角色: {role}")
        if role == "user" and turns and turns[-1]["role"] == "user":
            turns[-1]["content_items"].extend(items)
        else:
            turns.append({"role": role, "content_items": items})
    return "\n\n".join(systems), turns


def _gemini_parameters(schema):
    """Penguin 的 Gemini 路由拒绝数字 enum，用上下界相等的分支保留每个合法值。"""
    if not isinstance(schema, dict):
        return schema
    result = dict(schema)
    for key in ("properties", "$defs", "definitions"):
        if key in schema:
            result[key] = {name: _gemini_parameters(sub) for name, sub in schema[key].items()}
    for key in ("items", "additionalProperties", "not"):
        if key in schema:
            result[key] = _gemini_parameters(schema[key])
    for key in ("anyOf", "oneOf", "allOf", "prefixItems"):
        if key in schema:
            result[key] = [_gemini_parameters(sub) for sub in schema[key]]

    kind = schema.get("type")
    values = schema.get("enum")
    if kind in ("integer", "number") and values and all(type(v) in (int, float) for v in values):
        del result["enum"], result["type"]
        # 已有的联合约束仍须同时满足，不能用数字分支覆盖。
        if "anyOf" in result:
            result.setdefault("allOf", []).append({"anyOf": result.pop("anyOf")})
        result["anyOf"] = [
            {"type": kind, "minimum": value, "maximum": value} for value in values
        ]
    return result


def prepare_mmsp(kwargs, timeout):
    base = (kwargs.get("api_base") or "").rstrip("/")
    model = kwargs["model"].removeprefix("mmsp/")
    if not base or not model:
        raise ValueError("MMSP 需要 Base URL 和模型名称")
    system, messages = _translate_messages(kwargs["messages"], _route(base, model))
    config = {
        k: kwargs[k] for k in ("temperature", "max_tokens", "thinking_summary")
        if kwargs.get(k) is not None
    }
    if system:
        config["system_prompt"] = system
    if kwargs.get("reasoning_effort"):
        config["thinking_level"] = kwargs["reasoning_effort"]
    if kwargs.get("tools"):
        tools = []
        gemini = _is_gemini_family(model, base)
        for tool in kwargs["tools"]:
            if tool["type"] != "function":
                raise ValueError("MMSP 仅支持 function 工具")
            fn = tool["function"]
            parameters = fn.get("parameters") or {"type": "object", "properties": {}}
            tools.append({
                "name": fn["name"], "description": fn.get("description", ""),
                "parameters": _gemini_parameters(parameters) if gemini else parameters,
            })
        config["tools"] = tools
        choice = kwargs.get("tool_choice")
        if choice is not None:
            config["tool_choice"] = [choice["function"]["name"]] if isinstance(choice, dict) else choice
    return {
        "model": model, "messages": messages, "config": config,
        "api_base": base, "api_key": kwargs.get("api_key"), "timeout": timeout,
    }


def _usage(raw):
    if not isinstance(raw, dict):
        raise ValueError("缺少 usage_metadata")
    for key in ("cached_tokens", "prompt_tokens", "thoughts_tokens", "response_tokens"):
        count = raw.get(key)
        if count is not None and (type(count) is not int or count < 0):
            raise ValueError(f"usage_metadata.{key} 必须是非负整数或 null")
    cached = raw.get("cached_tokens") or 0
    uncached = raw.get("prompt_tokens") or 0
    output = (raw.get("response_tokens") or 0) + (raw.get("thoughts_tokens") or 0)
    return native.ChunkUsage(
        prompt_tokens=cached + uncached, completion_tokens=output,
        total_tokens=cached + uncached + output, prompt_tokens_details={"cached_tokens": cached},
        prompt_cache_hit_tokens=cached, prompt_cache_miss_tokens=uncached,
    )


def _chunk(delta, reason=None, usage=None):
    return native.StreamChunk([native.ChunkChoice(delta, finish_reason=reason)], usage=usage)


class MMSPStream(native.NativeStreamResponse):
    """每组 delta 对应唯一的 done。仅实时输出文本片段，工具以完整的 done 为准。"""

    def __init__(self, response, route):
        super().__init__(response, None)
        self.replay = {"route": route, "items": []}
        self._pending = None
        self._parts = []
        self._calls = set()
        self._stopped = False

    def __iter__(self):
        try:
            for line in self._response.iter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    chunk = self._consume(json.loads(data))
                except (KeyError, TypeError, ValueError, AttributeError) as exc:
                    raise native.NativeLLMError(f"MMSP 无效流事件: {exc}") from exc
                if chunk is not None:
                    self.chunks.append(chunk)
                    yield chunk
            if not self._stopped:
                raise native.NativeLLMError("MMSP 流中断，缺少 stop 事件")
        finally:
            self.close()

    def _consume(self, event):
        if "error" in event:
            error = event["error"]
            raise native.APIError(f"MMSP {error['type']}: {error['message']}")
        if self._stopped or event["role"] != "assistant":
            raise ValueError("stop 后出现事件或响应角色错误")
        items = event["content_items"]
        if event["event_type"] == "stop":
            if self._pending or items:
                raise ValueError("stop 前缺少 done 或 stop 包含内容")
            self._stopped = True
            reason = event["finish_reason"]
            if reason not in ("stop", "length", "tool_call", "unknown"):
                raise ValueError("无效的 finish_reason")
            if reason == "tool_call":
                if not self._calls:
                    raise ValueError("tool_call 结束前缺少工具调用")
                reason = "tool_calls"
            return _chunk(native.ChunkDelta(), reason, _usage(event["usage_metadata"]))
        if event["event_type"] != "delta" or len(items) != 1:
            raise ValueError("delta 必须包含一个内容项")
        item = items[0]
        kind, phase = item["type"].split(".")
        if kind not in ("text", "thinking", "tool_call"):
            raise ValueError(f"不支持的 MMSP 输出类型: {kind}")
        field = "arguments" if kind == "tool_call" else kind
        value = item[field]
        if not isinstance(value, str):
            raise ValueError(f"{field} 必须是字符串")
        if phase == "delta":
            if self._pending and self._pending != kind:
                raise ValueError("上一组缺少 done")
            self._pending = kind
            self._parts.append(value)
            if kind == "text":
                return _chunk(native.ChunkDelta(content=value))
            if kind == "thinking":
                return _chunk(native.ChunkDelta(reasoning_content=value))
            return None
        if phase != "done" or self._pending != kind or "".join(self._parts) != value:
            raise ValueError("done 与 delta 不匹配")
        self._parts.clear()
        self._pending = None
        if kind != "tool_call":
            self.replay["items"].append(item)
            return None
        call_id = item["tool_call_id"]
        if not call_id or call_id in self._calls or not item["name"] or not isinstance(json.loads(value), dict):
            raise ValueError("工具调用 ID、名称或参数无效")
        call = native.ChunkToolCall(
            index=len(self._calls), id=call_id,
            function=native.ToolCallFunction(item["name"], value),
        )
        self._calls.add(call_id)
        self.replay["items"].append({k: v for k, v in item.items() if k != "arguments"})
        return _chunk(native.ChunkDelta(tool_calls=[call]))


def open_mmsp_stream(*, model, messages, config, api_base, api_key, timeout):
    headers = {"Accept": "text/event-stream"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    payload = {"model": model, "messages": messages, "config": config}
    deadline = httpx.Timeout(float(timeout), connect=min(15, float(timeout))) if timeout else None
    response = native._send_request(api_base + "/stream", headers, payload, True, deadline)
    return MMSPStream(response, _route(api_base, model))


def mmsp_completion(**kwargs):
    stream = open_mmsp_stream(**prepare_mmsp(kwargs, kwargs.get("timeout")))
    if kwargs.get("stream"):
        return stream
    # 摘要、学习等同步调用也走同一条流，统一使用 Harness 的工具组装语义。
    assembler = StreamAssembler()
    for chunk in stream:
        assembler.consume(chunk)
    result = assembler.finish()
    usage = result.usage
    raw = {
        "model": kwargs["model"].removeprefix("mmsp/"),
        "choices": [{"finish_reason": result.finish_reason, "message": {
            "role": "assistant", "content": result.content,
            "reasoning_content": result.reasoning_content, "tool_calls": result.tool_calls,
        }}],
        "usage": {key: getattr(usage, key) for key in native.ChunkUsage.__slots__},
    }
    return native.NativeSyncResponse(raw, native.ChunkNormalizer(native.get_model_policy()))

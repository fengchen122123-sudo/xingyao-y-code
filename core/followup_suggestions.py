"""回合结束后生成 3 条上下文追问建议：prompt 构造、JSON 解析与一次性生成。

只做无状态逻辑，不碰数据库与 GUI；异步调度与去重由 gui_bridge 负责。
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

from core.llm_native_transport import native_completion

logger = logging.getLogger("py.warnings")

_USER_MAX_CHARS = 800
_ASSISTANT_HEAD_CHARS = 600
_ASSISTANT_TAIL_CHARS = 1400
_LABEL_MAX_CHARS = 14
_PROMPT_MAX_CHARS = 80
_DEFAULT_LIMIT = 3

_THINK_TAG_RE = re.compile(r"<think>.*?</think>", re.S | re.I)
_FENCE_START_RE = re.compile(r"^```(?:json)?\s*", re.I)
_FENCE_END_RE = re.compile(r"\s*```$")
_LIST_PREFIX_RE = re.compile(r"^\s*(?:[-*•]+|\d+[.)、])\s*")
_MARKDOWN_RE = re.compile(r"[`*_#>\[\]]")
_WS_RE = re.compile(r"\s+")


def _clip_assistant_text(text: str) -> str:
    clean = str(text or "").strip()
    if len(clean) <= _ASSISTANT_HEAD_CHARS + _ASSISTANT_TAIL_CHARS:
        return clean
    return (
        clean[:_ASSISTANT_HEAD_CHARS].rstrip()
        + "\n...\n"
        + clean[-_ASSISTANT_TAIL_CHARS:].lstrip()
    )


def build_followup_prompt(user_text: str, assistant_text: str) -> str:
    user_clip = str(user_text or "").strip()[:_USER_MAX_CHARS]
    assistant_clip = _clip_assistant_text(assistant_text)
    return (
        "你是对话追问建议助手。请站在「用户视角」，根据下面刚完成的一轮对话，生成 3 条用户最可能接着发的下一步指令或追问。\n"
        "要求：\n"
        "1. 必须站在用户角度（向助手提要求/做确认/追问细节），绝不能写成助手对用户的回复。\n"
        "2. 若助手末尾向用户请求确认或给出了明确下一步（例如让用户回复某句确认、选择方案），第 1 条必须直接对应该主确认动作；第 2、3 条提供不同方向的备选或深入一步。\n"
        "3. 每条包含 label（4~12 个汉字的紧凑短标签，不含标点与序号）和 prompt（点击后直接发送给助手的自然中文指令，不超过 50 字）。\n"
        "4. 仅输出一个严格合法的 JSON 数组，不要 Markdown 代码块或任何解释。\n"
        '格式示例：[{"label":"继续执行修改","prompt":"继续执行上面的修改并验证结果"}]\n\n'
        f"用户本轮输入：{user_clip}\n\n"
        f"助手本轮回复：\n{assistant_clip}\n\n"
        "JSON 数组："
    )


def _clean_text(value: Any, *, max_chars: int, strip_quotes: bool = True) -> str:
    text = str(value or "")
    text = _WS_RE.sub(" ", text).strip()
    text = _LIST_PREFIX_RE.sub("", text)
    text = _MARKDOWN_RE.sub("", text)
    if strip_quotes:
        text = text.strip().strip("\"'“”‘’")
    text = text.strip()
    if len(text) > max_chars:
        text = text[:max_chars].rstrip()
    return text


def _strip_thinking_and_fences(raw: Any) -> str:
    text = _THINK_TAG_RE.sub("", str(raw or "")).strip()
    text = _FENCE_START_RE.sub("", text)
    text = _FENCE_END_RE.sub("", text)
    return text.strip()


def _decode_json_array(text: str) -> list[Any] | None:
    if not text:
        return None
    try:
        parsed = json.loads(text)
        if isinstance(parsed, list):
            return parsed
    except Exception:
        pass
    start = text.find("[")
    end = text.rfind("]")
    if start < 0 or end <= start:
        return None
    try:
        parsed = json.loads(text[start : end + 1])
        return parsed if isinstance(parsed, list) else None
    except Exception:
        return None


def parse_followup_suggestions(
    raw: Any,
    *,
    limit: int = _DEFAULT_LIMIT,
    label_max_chars: int = _LABEL_MAX_CHARS,
    prompt_max_chars: int = _PROMPT_MAX_CHARS,
) -> list[dict[str, str]]:
    """解析并清洗模型返回的追问建议数组；任何格式异常返回空列表。"""
    cap = max(1, int(limit))
    label_cap = max(1, int(label_max_chars))
    prompt_cap = max(1, int(prompt_max_chars))
    cleaned_raw = _strip_thinking_and_fences(raw)
    arr = _decode_json_array(cleaned_raw)
    if not arr:
        return []

    items: list[dict[str, str]] = []
    seen_labels: set[str] = set()
    seen_prompts: set[str] = set()

    for entry in arr:
        if isinstance(entry, dict):
            raw_label = (
                entry.get("label")
                or entry.get("title")
                or entry.get("text")
                or ""
            )
            raw_prompt = (
                entry.get("prompt")
                or entry.get("text")
                or entry.get("label")
                or entry.get("title")
                or ""
            )
        elif isinstance(entry, str):
            raw_label = entry
            raw_prompt = entry
        else:
            continue

        prompt = _clean_text(raw_prompt, max_chars=prompt_cap)
        label = _clean_text(raw_label, max_chars=label_cap)
        if not label and prompt:
            label = prompt[:label_cap].rstrip()
        if not prompt and label:
            prompt = label
        if not label or not prompt:
            continue

        norm_label = label.casefold()
        norm_prompt = prompt.casefold()
        if norm_label in seen_labels or norm_prompt in seen_prompts:
            continue
        seen_labels.add(norm_label)
        seen_prompts.add(norm_prompt)
        items.append({"label": label, "prompt": prompt})
        if len(items) >= cap:
            break

    return items


def generate_followup_suggestions(
    model: str,
    api_key: str,
    base_url: str,
    user_text: str,
    assistant_text: str,
    *,
    timeout: float = 12.0,
    limit: int = _DEFAULT_LIMIT,
) -> list[dict[str, str]]:
    """调用当前会话模型生成 3 条追问建议；任何失败静默返回空列表。"""
    model = str(model or "").strip()
    if not model or not str(assistant_text or "").strip():
        return []
    try:
        response = native_completion(
            model=model,
            api_key=str(api_key or ""),
            api_base=str(base_url or ""),
            messages=[
                {
                    "role": "user",
                    "content": build_followup_prompt(user_text, assistant_text),
                }
            ],
            timeout=timeout,
        )
        content = response.choices[0].message.content
    except Exception:
        logger.debug("生成追问建议失败", exc_info=True)
        return []
    return parse_followup_suggestions(content, limit=limit)

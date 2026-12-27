# -*- coding: utf-8 -*-
"""正文「复制工具原始输出」检测护栏。

背景：部分模型（如轻量 flash 档）在长任务收尾时，会把工具返回的整段原始输出
（命令 stdout/stderr、JSON、哈希清单、ASCII 色块图/字符画）原样贴进正文当作
“交付”。系统提示词里已有“不要粘贴命令的原始输出”的软约束，但模型在长回合
末尾注意力稀释时会无视它，因此这里补一道代码层兜底：检测到就注入一次催促，
要求模型改写成简短中文结论后重试。

设计原则（与 core.llm_execution 的验证声明护栏同一套模式）：
  - 纯函数、零 I/O，只看最终正文与最近若干条工具消息文本；
  - 误伤优先于漏检的反面：阈值刻意保守（大块 + 高重合），普通简短摘录、
    几行关键数字、小段示例代码不触发；
  - 只重试一次（RAW_OUTPUT_ECHO_MAX_NUDGES=1），不跟模型反复拉锯。
"""

from __future__ import annotations

import re

# 触发后注入的催促文案（模块级常量便于测试引用，避免文案漂移）。
RAW_OUTPUT_ECHO_NUDGE_TEXT = (
    "你刚才的回复把工具返回的原始输出整段搬进了正文（原始日志/JSON/哈希清单/"
    "字符画或色块图都属于），用户不需要在正文里看到这些内容。"
    "请重写最终回复：用一两句中文给出结论、关键数字和必要的下一步建议，"
    "不要包含代码块、逐行日志、JSON 原文或字符画；"
    "用户需要原文时可以自行展开工具卡片查看。"
)

# 同一条回复最多催促重写一次，避免与模型来回打转。
RAW_OUTPUT_ECHO_MAX_NUDGES = 1

# 代码块级重合判定：块本身要足够大，且多数行能在工具输出里原样找到。
_FENCE_MIN_LINES = 12
_FENCE_MIN_CHARS = 800
_FENCE_MIN_MATCHED_LINES = 8
_FENCE_MATCH_RATIO = 0.6

# 无代码块保护的裸粘贴：命中行数与总字符同时够大才算。
_BARE_MIN_MATCHED_LINES = 12
_BARE_MIN_MATCHED_CHARS = 1200
_BARE_LINE_MIN_LEN = 20

# 字符画/色块图：连续多行只由 ASCII 标点与单字母色标组成、无数字无中文。
_ART_MIN_RUN = 8
_ART_LINE_MIN_LEN = 16
_ART_LINE_RE = re.compile(r"^[ .:,\-_\=+*#@%&|/\\^~oOgGdDxXpPmMrRcClLbByYnNsSkKwWaA]{16,}$")
_ART_COLOR_GLYPHS = frozenset("gdxpmRoc#@%&")

# 最近工具消息的取样上限：只看尾部若干条、每条截断，避免大输出拖慢检测。
_RECENT_TOOL_MESSAGES = 16
_RECENT_TOOL_MAX_CHARS = 12000

REASON_VERBATIM_FENCE = "verbatim_fence"
REASON_ASCII_ART = "ascii_art"
REASON_VERBATIM_LINES = "verbatim_lines"


def collect_recent_tool_outputs(messages, *, max_messages=_RECENT_TOOL_MESSAGES,
                                max_chars=_RECENT_TOOL_MAX_CHARS) -> list[str]:
    """从消息列表尾部收集 role=tool 的文本输出（只读、不改动 messages）。"""
    texts: list[str] = []
    for message in reversed(list(messages or ())):
        if not isinstance(message, dict) or message.get("role") != "tool":
            continue
        content = message.get("content")
        if not isinstance(content, str) or not content.strip():
            continue
        texts.append(content[:max_chars])
        if len(texts) >= max_messages:
            break
    return texts


def _iter_fenced_blocks(text: str):
    """产出 markdown 围栏代码块的正文（不包含首尾围栏行）。"""
    lines = text.splitlines()
    in_block = False
    buffer: list[str] = []
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("```"):
            if in_block:
                yield "\n".join(buffer)
                buffer = []
                in_block = False
            else:
                in_block = True
            continue
        if in_block:
            buffer.append(line)
    if in_block and buffer:
        yield "\n".join(buffer)


def _iter_bare_lines(text: str):
    """产出不处于任何围栏代码块内部的行（围栏标记行本身也不产出）。"""
    in_block = False
    for line in text.splitlines():
        if line.strip().startswith("```"):
            in_block = not in_block
            continue
        if not in_block:
            yield line


def _output_line_set(tool_outputs) -> set[str]:
    lines: set[str] = set()
    for output in tool_outputs or ():
        if not isinstance(output, str):
            continue
        for line in output.splitlines():
            stripped = line.strip()
            if len(stripped) >= 8:
                lines.add(stripped)
    return lines


def _looks_like_ascii_art(lines: list[str]) -> bool:
    """连续多行形如色块图/字符画：纯标点+单字母、够长、含色标字符。"""
    run = 0
    for line in lines:
        stripped = line.strip()
        if (
            len(stripped) >= _ART_LINE_MIN_LEN
            and _ART_LINE_RE.match(stripped)
            and any(ch in _ART_COLOR_GLYPHS for ch in stripped)
            and len(set(stripped)) >= 3
        ):
            run += 1
            if run >= _ART_MIN_RUN:
                return True
        else:
            run = 0
    return False


def detect_raw_output_echo(final_text, tool_outputs) -> str | None:
    """判断最终正文是否在整段复制工具原始输出；命中返回原因标识，否则 None。"""
    text = str(final_text or "")
    if not text.strip() or not tool_outputs:
        return None
    output_lines = _output_line_set(tool_outputs)
    if not output_lines:
        return None

    for block in _iter_fenced_blocks(text):
        block_lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if not block_lines:
            continue
        if _looks_like_ascii_art(block_lines):
            return REASON_ASCII_ART
        if len(block_lines) < _FENCE_MIN_LINES and len(block) < _FENCE_MIN_CHARS:
            continue
        matched = [ln for ln in block_lines if len(ln) >= 8 and ln in output_lines]
        if (
            len(matched) >= _FENCE_MIN_MATCHED_LINES
            and len(matched) / len(block_lines) >= _FENCE_MATCH_RATIO
        ):
            return REASON_VERBATIM_FENCE

    # 裸行粘贴（没有围栏保护）：只看围栏外的行。
    bare_lines = [
        ln.strip()
        for ln in _iter_bare_lines(text)
        if len(ln.strip()) >= _BARE_LINE_MIN_LEN
    ]
    bare_matched = [ln for ln in bare_lines if ln in output_lines]
    if (
        len(bare_matched) >= _BARE_MIN_MATCHED_LINES
        and sum(len(ln) for ln in bare_matched) >= _BARE_MIN_MATCHED_CHARS
    ):
        return REASON_VERBATIM_LINES
    return None

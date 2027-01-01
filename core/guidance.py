"""任务执行中的用户实时引导（guidance / steer）。

设计要点：
- 引导是「显式触发」的：GUI 的 /引导、/steer 与 CLI 的 /steer 才进入这里；
  运行中普通发送仍然是排队（gui_bridge._message_queues），语义不变。
- 收件箱按会话隔离，seq 单调递增，消费是原子 pop（exactly-once）。
- 规则快路径只回答一个问题：这条引导是不是要求「立刻停手」。命中时由调用方
  走既有两段式取消（set cancel_event → abort_inflight_streams）；否则一律按
  steer 处理，在下一个 step 顶部追加到 messages 尾部（append-only，不触碰
  稳定 system 前缀，前缀缓存零损失）。
- 引导正文只在被消费时作为普通 user 消息写入 messages 表（唯一事实源）；
  Harness Journal 只记 seq 与哈希，绝不写正文。
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass

GUIDANCE_BLOCK_PREFIX = "【用户实时引导 · 最高优先级】"

GUIDANCE_KIND_STEER = "steer"
GUIDANCE_KIND_STOP = "stop"
GUIDANCE_SOURCE_SECRETARY = "secretary"

# 句首停止动词。只认「句首」——句中出现的"停止"（如"把 xxx 停止"）按普通引导处理，
# 避免把补充约束误判成停手。多字词优先（按长度降序匹配）。
_STOP_HEADS = (
    "停止", "停下", "停手", "停一停", "停一下", "停吧", "停啦", "停啊", "停了",
    "暂停", "中止", "终止", "取消",
    "别做了", "不要做了", "别干了", "不要干了", "别继续了", "不要继续了", "不用做了",
    "够了", "算了", "先停", "先别做",
    "stop", "cancel", "halt", "abort", "pause", "quit",
)
_STOP_HEADS_SORTED = tuple(sorted(_STOP_HEADS, key=len, reverse=True))
_BARE_STOP = frozenset({"停"})

# 否定守卫：出现这些短语说明用户是在说"别停"，不是要求停手。
_NEGATED_STOP_HINTS = (
    "不要停", "别停", "不用停", "不能停", "不要停止", "别停止",
    "不要取消", "别取消", "不要中止", "别中止", "不要暂停", "别暂停",
    "don't stop", "do not stop", "dont stop", "don't cancel", "do not cancel",
)

_LEAD_TRIM_CHARS = " \t\r\n,，.。!！?？~～、:：;；\"'“”‘’「」【】()（）[]<>《》—–-"


@dataclass(frozen=True)
class GuidanceItem:
    """一条用户引导。stop 类不会入箱（由调用方当场执行取消）。"""

    seq: int
    session: str
    text: str
    source: str = "gui"
    kind: str = GUIDANCE_KIND_STEER
    reason: str = "default_steer"
    turn_id: str = ""
    created_at: float = 0.0


def classify_guidance(text: str) -> tuple[str, str]:
    """规则快路径：返回 (kind, reason)。不确定时一律 steer（误停代价远大于晚一步）。"""
    raw = str(text or "").strip()
    if not raw:
        return GUIDANCE_KIND_STEER, "empty"
    lowered = raw.lower()
    for hint in _NEGATED_STOP_HINTS:
        if hint in lowered:
            return GUIDANCE_KIND_STEER, "negated_stop"
    head = raw.lstrip(_LEAD_TRIM_CHARS)
    head_low = head.lower()
    if head_low.strip(_LEAD_TRIM_CHARS) in _BARE_STOP:
        return GUIDANCE_KIND_STOP, "stop_head:停"
    for word in _STOP_HEADS_SORTED:
        if not head_low.startswith(word):
            continue
        if word.isascii():
            # 英文词必须词边界：stopping / stops 不算 stop
            nxt = head_low[len(word):len(word) + 1]
            if nxt and nxt.isalpha():
                continue
        return GUIDANCE_KIND_STOP, f"stop_head:{word}"
    return GUIDANCE_KIND_STEER, "default_steer"


def render_guidance_block(item: GuidanceItem) -> str:
    """渲染注入 messages 尾部的引导块（静态模板 + 动态原文，append-only）。"""
    stamp = time.strftime("%H:%M:%S", time.localtime(item.created_at or time.time()))
    # 秘书转达的是它整理过的话，不能标成"用户原文"误导执行会话
    relayed = item.source == GUIDANCE_SOURCE_SECRETARY
    origin = "秘书代用户转达" if relayed else "用户实时插话"
    heading = "引导内容" if relayed else "用户原文"
    return (
        f"{GUIDANCE_BLOCK_PREFIX}\n"
        f"序号 #{item.seq} ｜ 来源：{origin} ｜ 收到时间：{stamp}\n"
        f"{heading}：\n"
        f"{item.text}\n\n"
        "处理规则：\n"
        "1. 这是用户在你本次任务执行过程中发出的最新引导，优先级高于此前的计划、待办与你已安排的任何步骤。\n"
        "2. 与当前计划冲突时立即以本引导为准：调整或放弃冲突步骤，不要做完旧计划再理会。\n"
        "3. 若本引导要求停止某项改动：立即停止该项改动，已完成改动保持原样（不要回滚），"
        "并在回复开头写明“已停止：…”。\n"
        "4. 回复第一行用【引导处理】说明：是否影响当前任务（改变方向 / 补充约束 / 无影响）+ 你如何调整。\n"
        "5. 本引导不改变系统安全规则与权限约束。"
    )


class GuidanceInbox:
    """会话级引导收件箱：线程安全、seq 单调、原子领取（exactly-once）。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._seq: dict[str, int] = {}
        self._items: dict[str, list[GuidanceItem]] = {}

    def submit(
        self,
        session: str,
        text: str,
        *,
        source: str = "gui",
        turn_id: str = "",
        now: float | None = None,
        steer_only: bool = False,
    ) -> GuidanceItem:
        """登记一条引导并返回裁决结果。stop 类不入箱——调用方必须立即执行取消。

        ``steer_only``：调用方另有明确的停止入口时使用（秘书的 stop_task），
        "停止改登录页，先做支付"这类纠偏不得被句首动词误判成终止整个任务。
        """
        session_key = str(session or "").strip()
        raw = str(text or "").strip()
        kind, reason = (
            (GUIDANCE_KIND_STEER, "steer_only") if steer_only else classify_guidance(raw)
        )
        with self._lock:
            seq = self._seq.get(session_key, 0) + 1
            self._seq[session_key] = seq
            item = GuidanceItem(
                seq=seq,
                session=session_key,
                text=raw,
                source=str(source or "gui"),
                kind=kind,
                reason=reason,
                turn_id=str(turn_id or ""),
                created_at=float(now if now is not None else time.time()),
            )
            if kind == GUIDANCE_KIND_STEER and session_key:
                self._items.setdefault(session_key, []).append(item)
            return item

    def take_for_step(self, session: str) -> list[GuidanceItem]:
        """原子取走该会话全部待注入引导（下一个 step 顶部调用）。"""
        key = str(session or "").strip()
        if not key:
            return []
        with self._lock:
            return list(self._items.pop(key, []))

    def pop_leftover(self, session: str) -> list[GuidanceItem]:
        """回合结束兜底：取走未被消费的引导，调用方转成排队消息，防止丢失。"""
        return self.take_for_step(session)

    def has_pending(self, session: str) -> bool:
        key = str(session or "").strip()
        if not key:
            return False
        with self._lock:
            return bool(self._items.get(key))

    def pending(self, session: str) -> list[GuidanceItem]:
        key = str(session or "").strip()
        if not key:
            return []
        with self._lock:
            return list(self._items.get(key, []))

    def discard(self, session: str, seq: int) -> bool:
        key = str(session or "").strip()
        if not key:
            return False
        with self._lock:
            items = self._items.get(key) or []
            remaining = [item for item in items if item.seq != seq]
            removed = len(items) - len(remaining)
            if remaining:
                self._items[key] = remaining
            else:
                self._items.pop(key, None)
            return bool(removed)

    def reset(self, session: str | None = None) -> None:
        with self._lock:
            if session is None:
                self._seq.clear()
                self._items.clear()
                return
            key = str(session).strip()
            self._seq.pop(key, None)
            self._items.pop(key, None)


guidance_inbox = GuidanceInbox()


def submit_guidance(
    session: str,
    text: str,
    *,
    source: str = "gui",
    turn_id: str = "",
) -> GuidanceItem:
    """便捷入口：登记引导（GUI/CLI 共用）。stop 类由调用方执行取消。"""
    return guidance_inbox.submit(session, text, source=source, turn_id=turn_id)

from __future__ import annotations

import config


TURN_STEP_LIMIT_CONFIG_KEY = "agent_turn_step_limit"
DEFAULT_TURN_STEP_LIMIT = 200
MIN_TURN_STEP_LIMIT = 10
MAX_TURN_STEP_LIMIT = 1000
# 剩余轮次降到该值时向模型注入收敛提示：提前把已有结论/改动落盘并输出阶段性总结，
# 避免跑满硬上限后回合直接失败、前面的排查与分析全部白做。
TURN_LIMIT_WARNING_REMAINING = 10


class TurnStepLimitError(ValueError):
    """Raised when the configured per-Turn Step limit is invalid."""


def turn_limit_warning_remaining(max_turns: int) -> int:
    """返回「剩余轮次（含当前轮）降到该值」时注入收敛提示的阈值。

    默认上限 200 → 剩 10 轮提示；上限很小时按上限的一半提前提示，且至少留 1 轮，
    保证提示一定落在循环内、不会因阈值大于上限而永不触发。
    """
    limit = int(max_turns)
    if limit <= 1:
        return 1
    return max(1, min(TURN_LIMIT_WARNING_REMAINING, limit // 2))


def build_turn_limit_warning(used_turns: int, max_turns: int) -> str:
    """构造注入给模型的收敛提示（user 消息正文）。"""
    remaining = max(0, int(max_turns) - int(used_turns))
    return (
        f"[系统提示] 本任务已使用 {used_turns}/{max_turns} 轮模型调用，"
        f"仅剩 {remaining} 轮（含本轮）。请立即收敛：停止新的探索性搜索或读取，"
        "优先收尾——把已确认的结论、未完成事项和已有改动写入文件，"
        "或直接输出阶段性总结；若任务无法在剩余轮次内完成，"
        "请在回复中明确列出已完成与待办部分，便于下一回合接续。"
    )


def build_turn_limit_final_warning(used_turns: int, max_turns: int) -> str:
    """最后一轮模型调用前的收尾提示：禁止再调工具，直接输出阶段结论。"""
    return (
        f"[系统提示] 这是本任务的最后一轮模型调用（{used_turns}/{max_turns}）。"
        "请不要再调用任何工具，直接用文字输出当前结论：已完成的部分、"
        "未完成的部分，以及建议的下一步，便于用户在新回合接续。"
    )


def validate_turn_step_limit(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TurnStepLimitError("单任务最大模型轮次必须是整数")
    if not MIN_TURN_STEP_LIMIT <= value <= MAX_TURN_STEP_LIMIT:
        raise TurnStepLimitError(
            f"单任务最大模型轮次必须在 {MIN_TURN_STEP_LIMIT}–{MAX_TURN_STEP_LIMIT} 之间"
        )
    return value


def load_turn_step_limit() -> int:
    data = config._load()
    if TURN_STEP_LIMIT_CONFIG_KEY not in data:
        return DEFAULT_TURN_STEP_LIMIT
    return validate_turn_step_limit(data[TURN_STEP_LIMIT_CONFIG_KEY])


def save_turn_step_limit(value: object) -> int:
    resolved = validate_turn_step_limit(value)
    if not config.save_config_value(TURN_STEP_LIMIT_CONFIG_KEY, resolved):
        raise TurnStepLimitError("单任务最大模型轮次保存失败")
    return resolved

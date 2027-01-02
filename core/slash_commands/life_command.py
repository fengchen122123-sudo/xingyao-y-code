"""`/life` 本地命令：查看她的小日子（时间感 + 她的小目标）与手动操作。"""

from __future__ import annotations

__all__ = ["handle_life"]

USAGE = (
    "用法：/life on|off | /life add <目标> | /life done <编号> | "
    "/life drop <编号> | /life clear --yes"
)


def _status_text() -> str:
    from core import companion_goals, companion_state

    if not companion_state.is_enabled():
        return (
            "她的小日子（未启用）\n"
            "  打开后她会记得认识你多久、你离开多久，并在空闲时惦记自己的小目标。\n"
            "  用法：/life on 开启（或到 设置 → 记忆与成长 打开开关）"
        )
    snap = companion_state.get_snapshot()
    goals = companion_goals.active_goals()
    days = int(snap.get("days_known") or 1)
    parts = [f"认识第 {days} 天"]
    if int(snap.get("turns_seen") or 0) > 0:
        parts.append(f"连续见面 {int(snap.get('streak') or 1)} 天")
    else:
        parts.append("今天第一次见面")
    gap_text = str(snap.get("gap_text") or "").strip()
    if gap_text and str(snap.get("gap_bucket") or "none") != "none":
        parts.append(f"你离开了 {gap_text}")
    lines = ["她的小日子", "  " + " · ".join(parts)]
    last_session = str(snap.get("last_session") or "").strip()
    if last_session:
        at = str(snap.get("last_session_at_text") or "").strip()
        lines.append(f"  上次聊到：{last_session}" + (f"（{at}）" if at else ""))
    if goals:
        lines.append("  她的小目标")
        for index, goal in enumerate(goals, start=1):
            title = str(goal.get("title") or "")
            next_step = str(goal.get("next_step") or "")
            head = f"    {index}. {title}"
            if next_step:
                head += f"（下一步：{next_step}）"
            lines.append(head)
            progress = goal.get("progress") or []
            if progress:
                latest = progress[-1]
                lines.append(f"       进展 {len(progress)}：{latest.get('note')}")
    else:
        lines.append("  她还没有自己的小目标（/life add <目标> 给她定一个）")
    lines.append(f"  {USAGE}")
    return "\n".join(lines)


def handle_life(args: str, ctx=None) -> dict:
    from core import companion_goals, companion_state

    text = str(args or "").strip()
    if not text:
        return {"ok": True, "notice": _status_text()}
    lower = text.lower()
    if lower in ("on", "开"):
        companion_state.set_enabled(True)
        return {"ok": True, "notice": "她的小日子已开启（认识第 1 天从今天开始算）。"}
    if lower in ("off", "关"):
        companion_state.set_enabled(False)
        return {"ok": True, "notice": "她的小日子已关闭。"}
    if lower.startswith("add "):
        if not companion_state.is_enabled():
            return {
                "ok": False,
                "msg": "她的小日子还没打开，先发送 /life on 或到 设置 → 记忆与成长 开启",
            }
        result = companion_goals.add_goal(text[4:].strip())
        if not result.get("ok"):
            return {"ok": False, "msg": str(result.get("msg") or "添加失败")}
        return {"ok": True, "notice": f"已记下她的小目标：{result['goal']['title']}"}
    if lower.startswith("done ") or lower.startswith("drop "):
        action, raw_index = text.split(" ", 1)
        raw_index = raw_index.strip()
        if not raw_index.isdigit():
            return {"ok": False, "msg": USAGE}
        goals = companion_goals.active_goals()
        index = int(raw_index)
        if index < 1 or index > len(goals):
            return {
                "ok": False,
                "msg": f"没有第 {raw_index} 个小目标（当前 {len(goals)} 个）",
            }
        goal = goals[index - 1]
        if action.lower() == "done":
            result = companion_goals.complete_goal(goal["id"])
            if not result.get("ok"):
                return {"ok": False, "msg": str(result.get("msg") or "操作失败")}
            return {"ok": True, "notice": f"「{goal['title']}」完成了，已写入成长记录。"}
        result = companion_goals.drop_goal(goal["id"])
        if not result.get("ok"):
            return {"ok": False, "msg": str(result.get("msg") or "操作失败")}
        return {"ok": True, "notice": f"「{goal['title']}」放下了，已归档。"}
    if lower in ("clear", "clear --yes"):
        if lower == "clear":
            return {
                "ok": True,
                "notice": "将清空她的小日子（认识天数从今天重新开始），确认请发送 /life clear --yes",
            }
        companion_goals.clear_goals()
        companion_state.clear()
        return {"ok": True, "notice": "已清空她的小日子，认识天数从今天重新开始。"}
    return {"ok": False, "msg": USAGE}

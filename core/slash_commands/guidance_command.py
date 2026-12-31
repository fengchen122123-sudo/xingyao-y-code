"""任务执行中的实时引导斜杠命令（GUI 侧 /引导 与 /steer）。"""

from __future__ import annotations

GUIDANCE_USAGE = (
    "用法：/引导 <引导内容>（别名 /steer）\n"
    "任务执行中补充引导：不打断当前执行，下一个步骤生效；\n"
    "若引导要求停止（如“停止当前改动”），会立即中止当前回合并以该引导开启新回合。"
)


def handle_guidance(args, ctx=None) -> dict:
    text = str(args or "").strip()
    if not text:
        return {"ok": False, "msg": GUIDANCE_USAGE}
    return {"ok": True, "action": {"action": "guidance", "text": text}}

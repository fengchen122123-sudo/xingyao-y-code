"""占位注入层：规则注入的入口形状，本阶段一律返回空字符串。

第一阶段约束（重要）：

* 所有函数**直接 ``return ""``**，不读数据库、不读设置、不碰文件系统；
* 入口形状先固定下来，方便第二阶段在不改调用点签名的情况下接入真实渲染；
* 现在返回空串意味着接入后请求字节零变化——前缀缓存与既有回归基线不会
  被动过，符合"先建库、后接线"的分阶段策略。

第二阶段才启用的注入入口：

* ``build_rules_section("gate")`` / ``build_rules_section("prompt")`` 将改为
  读取 store 中的 active 规则、经 compiler 渲染后返回文本。

本模块当前不被任何现有模块 import。
"""

from __future__ import annotations

from typing import Final

#: 已知的规则种类；目前仅用于文档化，第二阶段的真实实现会按它分流。
KNOWN_KINDS: Final[tuple[str, ...]] = ("gate", "prompt")


def build_rules_section(kind: str) -> str:
    """按种类返回规则注入片段。

    占位实现：**恒返回空字符串**，不读数据库、不读设置，保证请求字节零变化。
    ``kind`` 目前仅作为第二阶段的分流键，本阶段不参与任何判断（也不校验，
    以免占位期产生新的失败面）。
    """
    # 第二阶段才启用的注入入口；现在返回空串意味着请求字节零变化。
    return ""

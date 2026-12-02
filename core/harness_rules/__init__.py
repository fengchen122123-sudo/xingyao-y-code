"""规则库门面（``core.harness_rules``）：规则存储与编译层的对外唯一入口。

本阶段只创建能力、不接线：包内任何模块都**不被任何现有模块 import**，因此
导入本包不会改变任何现有行为。

对外导出（只做 re-export，不在此处新增逻辑）：

* :func:`add_proposal` —— 写入一条 shadow 状态的候选规则，返回规则 id 或 None。
* :func:`list_rules` —— 按创建时间倒序读取规则字典列表，可按状态过滤。
* :func:`update_rule_state` —— 迁移规则状态（shadow / active / retired）。
* :func:`count_rules` —— 统计规则条数，可按状态过滤。
* :func:`render_prefix_section` —— 把 active + global 规则渲染成前缀文本段。
* :func:`render_scoped_section` —— 把 active + 目录作用域规则按工作目录渲染。
* :func:`build_rules_section` —— 第二阶段的注入入口，当前恒返回空字符串。
"""

from __future__ import annotations

from core.harness_rules.compiler import (
    render_prefix_section,
    render_scoped_section,
)
from core.harness_rules.injection import build_rules_section
from core.harness_rules.store import (
    add_proposal,
    count_rules,
    list_rules,
    update_rule_state,
)

__all__ = [
    "add_proposal",
    "list_rules",
    "update_rule_state",
    "count_rules",
    "render_prefix_section",
    "render_scoped_section",
    "build_rules_section",
]

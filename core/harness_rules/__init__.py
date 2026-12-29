"""规则库门面（``core.harness_rules``）：规则存储、编译、注入与反馈的对外唯一入口。

对外导出（只做 re-export，不在此处新增逻辑）：

* :func:`add_proposal` —— 写入或去重聚合一条规则提案，返回规则 id 或 None。
* :func:`list_rules` —— 按创建时间倒序读取规则字典列表，可按状态过滤。
* :func:`update_rule_state` —— 迁移规则状态（shadow / active / retired）。
* :func:`delete_rule` —— 删除单条规则。
* :func:`count_rules` —— 统计规则条数，可按状态过滤。
* :func:`bump_hit` —— 累加规则命中或误报次数。
* :func:`evaluate_auto_retire` —— 检查并自动退役高误报率规则。
* :func:`render_prefix_section` —— 把 active + global 规则渲染成前缀文本段。
* :func:`render_scoped_section` —— 把 active + 目录作用域规则按工作目录渲染。
* :func:`build_rules_section` —— 按种类返回 active 规则注入片段。
* :func:`build_global_rules_section` —— 返回 active + global 规则注入片段。
* :func:`build_scoped_rules_section` —— 返回匹配 workdir 的 active 目录规则注入片段。
"""

from __future__ import annotations

from core.harness_rules.compiler import (
    render_prefix_section,
    render_scoped_section,
)
from core.harness_rules.injection import (
    build_global_rules_section,
    build_rules_section,
    build_scoped_rules_section,
)
from core.harness_rules.store import (
    add_proposal,
    bump_hit,
    count_rules,
    delete_rule,
    evaluate_auto_retire,
    list_rules,
    update_rule_state,
)

__all__ = [
    "add_proposal",
    "list_rules",
    "update_rule_state",
    "delete_rule",
    "count_rules",
    "bump_hit",
    "evaluate_auto_retire",
    "render_prefix_section",
    "render_scoped_section",
    "build_rules_section",
    "build_global_rules_section",
    "build_scoped_rules_section",
]

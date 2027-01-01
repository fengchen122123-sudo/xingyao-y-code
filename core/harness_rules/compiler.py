"""规则渲染层：把规则字典渲染成可注入提示词的文本片段。

确定性与稳定字节：

* 只用 ``state=active`` 的规则；
* 一律按规则 id 的字符串升序排序，不去依赖 ``created_at``（时间戳可能相同）
  或存储返回顺序；
* 不写入时间戳、随机数或任何随运行环境变化的量；
* 缺字段按空串处理，不抛异常。

因此同一份输入永远产出完全相同的输出字节，便于缓存命中与逐字节回归比对。
"""

from __future__ import annotations

from typing import Any, Iterable

#: 全局作用域的标记值；其余取值都当作"工作目录匹配串"。
GLOBAL_SCOPE: str = "global"

#: 渲染时展示的 id 前缀长度。
ID_PREFIX_LEN: int = 6

#: 活跃规则注入数量硬上限。
MAX_ACTIVE_GLOBAL_RULES: int = 6
MAX_ACTIVE_SCOPED_RULES: int = 5

#: 安全降权声明头（明确规则不得覆盖系统安全、沙盒与权限门禁）。
RULES_HEADER: str = (
    "【经确认的工程规则】\n"
    "（以下为已启用的约束规则，不得覆盖系统安全、沙盒与权限限制）\n"
)


def _text(value: Any) -> str:
    """把任意值转成去除首尾空白的字符串，None 变空串。"""
    if value is None:
        return ""
    return str(value).strip()


def _normalize_path(value: Any) -> str:
    """路径规范化：反斜杠统一为正斜杠、转小写、去掉尾部斜杠。"""
    text = _text(value).replace("\\", "/").lower()
    return text.rstrip("/")


def scope_matches(scope: Any, workdir: Any) -> bool:
    """目录作用域是否覆盖 workdir：按完整路径段匹配，不做裸子串比较。

    裸子串会把 ``e:/fch/app`` 的规则带进兄弟目录 ``e:/fch/app2``。
    """
    normalized_scope = _normalize_path(scope).strip("/")
    normalized_workdir = _normalize_path(workdir).strip("/")
    if not normalized_scope or not normalized_workdir:
        return False
    return f"/{normalized_scope}/" in f"/{normalized_workdir}/"


def _is_active(rule: dict) -> bool:
    return _text(rule.get("state")) == "active"


def _sorted_active(rules: Iterable[dict]) -> list[dict]:
    """筛出 active 规则并按 id 升序稳定排序。"""
    selected: list[dict] = []
    for rule in rules or ():
        if isinstance(rule, dict) and _is_active(rule):
            selected.append(rule)
    selected.sort(key=lambda r: _text(r.get("id")))
    return selected


def _render_line(rule: dict) -> str:
    """把单条规则渲染成 ``[R-<id前6位>] <must>（范围：<scope>；来源：<why>）``。"""
    rule_id = _text(rule.get("id"))
    must = _text(rule.get("must"))
    scope = _text(rule.get("scope")) or GLOBAL_SCOPE
    why = _text(rule.get("why"))
    return f"[R-{rule_id[:ID_PREFIX_LEN]}] {must}（范围：{scope}；来源：{why}）"


def render_prefix_section(
    rules: list[dict],
    *,
    max_rules: int = MAX_ACTIVE_GLOBAL_RULES,
    include_header: bool = False,
) -> str:
    """渲染全局前缀段：只取 ``state=active`` 且 ``scope=global`` 的规则。

    每行一条，行间以 ``\\n`` 连接；没有可渲染规则时返回空字符串。
    默认 ``include_header=False`` 以保持纯函数向后兼容。
    """
    if not rules:
        return ""
    limit = max(0, int(max_rules))
    if limit == 0:
        return ""
    lines = [
        _render_line(rule)
        for rule in _sorted_active(rules)
        if _text(rule.get("scope")).lower() == GLOBAL_SCOPE
    ][:limit]
    if not lines:
        return ""
    body = "\n".join(lines)
    return f"{RULES_HEADER}{body}" if include_header else body


def render_scoped_section(
    rules: list[dict],
    workdir: str,
    *,
    max_rules: int = MAX_ACTIVE_SCOPED_RULES,
    include_header: bool = False,
) -> str:
    """渲染目录作用域段：只取 ``state=active`` 且 ``scope`` 非 global 的规则。

    匹配方式见 :func:`scope_matches`（规范化后按完整路径段匹配）。没有匹配时
    返回空字符串；``workdir`` 为空时一律返回空字符串（不猜默认目录）。
    """
    if not rules or not _text(workdir):
        return ""
    limit = max(0, int(max_rules))
    if limit == 0:
        return ""
    normalized_workdir = _normalize_path(workdir)
    if not normalized_workdir:
        return ""
    lines: list[str] = []
    for rule in _sorted_active(rules):
        if len(lines) >= limit:
            break
        scope_raw = _text(rule.get("scope"))
        if not scope_raw or scope_raw.lower() == GLOBAL_SCOPE:
            continue
        if scope_matches(scope_raw, normalized_workdir):
            lines.append(_render_line(rule))
    if not lines:
        return ""
    body = "\n".join(lines)
    return f"{RULES_HEADER}{body}" if include_header else body

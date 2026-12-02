"""规则渲染层：把规则字典渲染成可注入提示词的文本片段。

本阶段只提供纯函数，不读数据库、不接任何调用点。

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


def _text(value: Any) -> str:
    """把任意值转成去除首尾空白的字符串，None 变空串。"""
    if value is None:
        return ""
    return str(value).strip()


def _normalize_path(value: Any) -> str:
    """路径规范化：反斜杠统一为正斜杠、转小写、去掉尾部斜杠。"""
    text = _text(value).replace("\\", "/").lower()
    return text.rstrip("/")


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


def render_prefix_section(rules: list[dict]) -> str:
    """渲染全局前缀段：只取 ``state=active`` 且 ``scope=global`` 的规则。

    每行一条，行间以 ``\\n`` 连接；没有可渲染规则时返回空字符串。
    """
    if not rules:
        return ""
    lines = [
        _render_line(rule)
        for rule in _sorted_active(rules)
        if _text(rule.get("scope")).lower() == GLOBAL_SCOPE
    ]
    return "\n".join(lines)


def render_scoped_section(rules: list[dict], workdir: str) -> str:
    """渲染目录作用域段：只取 ``state=active`` 且 ``scope`` 非 global 的规则。

    匹配方式：``scope`` 与 ``workdir`` 都做规范化（反斜杠转正斜杠、转小写、
    去尾部斜杠）后，判断 ``scope`` 是否为 ``workdir`` 的子串。没有匹配时返回
    空字符串；``workdir`` 为空时一律返回空字符串（不猜默认目录）。
    """
    if not rules or not _text(workdir):
        return ""
    normalized_workdir = _normalize_path(workdir)
    if not normalized_workdir:
        return ""
    lines: list[str] = []
    for rule in _sorted_active(rules):
        scope_raw = _text(rule.get("scope"))
        if not scope_raw or scope_raw.lower() == GLOBAL_SCOPE:
            continue
        normalized_scope = _normalize_path(scope_raw)
        if not normalized_scope:
            continue
        if normalized_scope in normalized_workdir:
            lines.append(_render_line(rule))
    return "\n".join(lines)

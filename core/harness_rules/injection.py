"""规则注入层：在开关开启且存在 active 规则时提供稳定渲染文本。

零副作用与字节稳定守卫：

* ``rules_enabled`` 关闭、规则库文件不存在、或没有匹配的 ``active`` 规则时，
  所有入口恒返回 ``""``，绝不建库、绝不产生多余字节；
* 全局规则（``scope=global``）经 :func:`build_global_rules_section` 注入会话
  冻结的稳定前缀，会话中途不漂移；
* 目录规则经 :func:`build_scoped_rules_section` 注入动态上下文段。
"""

from __future__ import annotations

import logging
import os
from typing import Final

from core.harness_rules import compiler, store

logger = logging.getLogger(__name__)

#: 已知的规则种类。
KNOWN_KINDS: Final[tuple[str, ...]] = ("gate", "prompt")


def _rules_enabled() -> bool:
    try:
        from core import identity_store

        return bool(identity_store.get_growth_settings().get("rules_enabled", True))
    except Exception:
        return True


def _load_active_rules() -> list[dict]:
    if not _rules_enabled():
        return []
    if not os.path.exists(store.db_path()):
        return []
    return store.list_rules("active")


def _has_directive(rule: dict) -> bool:
    try:
        from core.memory_kairos import _contains_memory_directive

        return bool(
            _contains_memory_directive(rule.get("must") or "")
            or _contains_memory_directive(rule.get("why") or "")
        )
    except Exception:
        return False


def _safe_active_rules() -> list[dict]:
    rules = _load_active_rules()
    return [r for r in rules if isinstance(r, dict) and not _has_directive(r)]


def build_rules_section(kind: str, *, workdir: str = "") -> str:
    """按种类返回 active 规则注入片段。

    非法 kind、开关关闭、库不存在或无匹配 active 规则时恒返回 ``""``。
    """
    try:
        if kind not in KNOWN_KINDS:
            return ""
        rules = [r for r in _safe_active_rules() if str(r.get("kind") or "") == kind]
        if not rules:
            return ""
        if workdir:
            return compiler.render_scoped_section(
                rules,
                workdir,
                max_rules=compiler.MAX_ACTIVE_SCOPED_RULES,
                include_header=True,
            )
        return compiler.render_prefix_section(
            rules,
            max_rules=compiler.MAX_ACTIVE_GLOBAL_RULES,
            include_header=True,
        )
    except Exception as exc:
        logger.debug("build_rules_section failed: %s", exc)
        return ""


def build_global_rules_section() -> str:
    """渲染全部 active + global 规则（gate + prompt 合并，按 id 升序，上限 6 条）。"""
    try:
        rules = _safe_active_rules()
        if not rules:
            return ""
        return compiler.render_prefix_section(
            rules,
            max_rules=compiler.MAX_ACTIVE_GLOBAL_RULES,
            include_header=True,
        )
    except Exception as exc:
        logger.debug("build_global_rules_section failed: %s", exc)
        return ""


def build_scoped_rules_section(workdir: str) -> str:
    """渲染匹配给定 workdir 的 active 目录级规则（上限 5 条）。"""
    try:
        if not workdir or not str(workdir).strip():
            return ""
        rules = _safe_active_rules()
        if not rules:
            return ""
        return compiler.render_scoped_section(
            rules,
            workdir,
            max_rules=compiler.MAX_ACTIVE_SCOPED_RULES,
            include_header=True,
        )
    except Exception as exc:
        logger.debug("build_scoped_rules_section failed: %s", exc)
        return ""

"""查看 Harness 规则库状态（只读，不创建数据库）。

用法：
    venv\\Scripts\\python scripts/harness_report.py
    venv\\Scripts\\python scripts/harness_report.py shadow   # 只看某个状态

输出：开关状态、规则总数与各状态分布、每条规则的约束/来源/复现/命中统计。
"""

from __future__ import annotations

import os
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.harness_rules import store  # noqa: E402


def _growth_enabled() -> bool:
    try:
        from core import identity_store

        return bool(identity_store.get_growth_settings().get("rules_enabled", False))
    except Exception:
        return False


def main(argv: list[str]) -> int:
    state_filter = argv[1].strip() if len(argv) > 1 else None

    print("Harness 规则采集")
    print("  开关 rules_enabled : %s" % ("开启" if _growth_enabled() else "关闭"))
    print("  数据库路径          : %s" % store.db_path())

    db_file = store.db_path()
    if not os.path.exists(db_file):
        print("  状态                : 规则库尚未创建（还没有采集到任何规则）")
        return 0

    rules = store.list_rules()
    if not rules:
        print("  状态                : 规则库为空")
        return 0

    dist = Counter(str(item.get("state") or "") for item in rules)
    rec_count = sum(1 for item in rules if item.get("recommended"))
    print("  规则总数            : %d  (%s%s)" % (
        len(rules),
        "，".join("%s %d" % (name, count) for name, count in sorted(dist.items())),
        f"，推荐启用 {rec_count}" if rec_count else "",
    ))

    shown = [r for r in rules if state_filter is None or r.get("state") == state_filter]
    if state_filter and not shown:
        print("\n没有 state=%s 的规则。" % state_filter)
        return 0

    print("")
    for item in shown:
        rec_tag = " [推荐启用]" if item.get("recommended") else ""
        print("[%s] %-8s %-6s 复现 %-3s 会话 %-2s 命中 %-3s 误报 %-3s scope=%s%s" % (
            str(item.get("id") or "")[:6],
            item.get("state") or "",
            item.get("kind") or "",
            item.get("evidence_count") or 1,
            item.get("distinct_sessions") or 0,
            item.get("hit_count") or 0,
            item.get("fp_count") or 0,
            item.get("scope") or "",
            rec_tag,
        ))
        print("       约束：%s" % (item.get("must") or ""))
        print("       来源：%s" % (item.get("why") or ""))
        reason = item.get("retire_reason") or ""
        if reason:
            print("       退役原因：%s" % reason)
        src = item.get("source_session") or ""
        if src:
            print("       会话：%s" % src)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))

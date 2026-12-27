# -*- coding: utf-8 -*-
"""将 stats.json 与可选 narrative.json 渲染为星瑶定制离线单文件 HTML 年度报告。"""

from __future__ import annotations

import argparse
import html
import json
import sys
from pathlib import Path
from typing import Any

SKILL_ROOT = Path(__file__).resolve().parent.parent
TEMPLATE_PATH = SKILL_ROOT / "templates" / "annual_report.html"
ASSETS_PATH = SKILL_ROOT / "assets" / "xingyao_assets.json"


def _safe_json_for_script_tag(payload: Any) -> str:
    """转义 </script>、<!-- 与 Unicode 行分隔符，防止内嵌 JSON 逃逸触发 XSS。"""
    raw = json.dumps(payload, ensure_ascii=False)
    return (
        raw.replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _derive_default_title(stats: dict[str, Any]) -> str:
    ov = stats.get("overview") or {}
    ms = stats.get("milestones") or {}
    hourly = stats.get("hourly") or [0] * 24
    late_sum = sum(hourly[22:24]) + sum(hourly[0:4])
    total_h = sum(hourly) or 1
    is_night_owl = (late_sum / total_h) >= 0.22 or bool(ms.get("late_night"))
    tokens = int(ov.get("total_tokens") or 0)
    agents = int(ov.get("detected_agent_count") or 0)

    if tokens >= 1_000_000_000:
        return "深夜十亿级架构师 · 星轨总指挥" if is_night_owl else "十亿级算力架构师 · 星轨领航员"
    if agents >= 4:
        return "多代理编排大师 · 星夜同行者" if is_night_owl else "全栈多代理指挥官 · 星轨同行者"
    if is_night_owl:
        return "深夜极客 · 星光追梦人"
    return "高效实干派 · 星轨同行者"


def render_annual_report(
    stats: dict[str, Any],
    narrative: dict[str, Any] | None = None,
    *,
    template_path: Path = TEMPLATE_PATH,
    assets_path: Path = ASSETS_PATH,
) -> str:
    tpl = template_path.read_text(encoding="utf-8")
    assets = {}
    if assets_path.is_file():
        try:
            assets = json.loads(assets_path.read_text(encoding="utf-8"))
        except Exception:
            assets = {}

    portrait_uri = str(assets.get("portrait_uri") or "")
    icon_uri = str(assets.get("icon_uri") or "")

    merged_narrative = dict(narrative or {})
    if not str(merged_narrative.get("annual_title") or "").strip():
        merged_narrative["annual_title"] = _derive_default_title(stats)

    year = (stats.get("meta") or {}).get("year") or ""
    page_title = f"星瑶Code · {year} AI 年度编年史"

    bundle = {
        "stats": stats,
        "narrative": merged_narrative,
        "assets": {
            "icon_uri": icon_uri,
            "portrait_uri": portrait_uri,
        },
    }

    out = tpl
    out = out.replace("__PAGE_TITLE__", html.escape(page_title))
    out = out.replace("__XINGYAO_PORTRAIT_URI__", portrait_uri)
    out = out.replace("__XINGYAO_ICON_URI__", icon_uri)
    out = out.replace("__REPORT_DATA_JSON__", _safe_json_for_script_tag(bundle))
    return out


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
    parser = argparse.ArgumentParser(
        description="将 stats.json + 可选 narrative.json 渲染为星瑶定制离线单文件 HTML 年度报告。"
    )
    parser.add_argument("--stats", required=True, help="collect_agent_usage.py 生成的 stats.json")
    parser.add_argument("--narrative", default="", help="星瑶生成的叙事总结 narrative.json（可选）")
    parser.add_argument("--out", required=True, help="输出 HTML 文件路径")
    args = parser.parse_args(argv)

    stats_data = json.loads(Path(args.stats).read_text(encoding="utf-8"))
    narrative_data: dict[str, Any] = {}
    if args.narrative and Path(args.narrative).is_file():
        narrative_data = json.loads(Path(args.narrative).read_text(encoding="utf-8"))

    html_text = render_annual_report(stats_data, narrative_data)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(html_text, encoding="utf-8")
    print(f"[OK] 已生成星瑶年度报告 HTML（{out_path.stat().st_size:,} 字节）-> {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

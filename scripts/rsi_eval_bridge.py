"""离线 RSI 桥接工具：快照共性规则聚合、诊断包转回归用例草案与 A/B 报告对照。

严格离线、零联网、零修改运行态数据。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import zipfile
from collections import defaultdict
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

_PUNCT_WS_RE = re.compile(r"[\s，。；：、！？,.!?;:\"'`“”‘’()（）\[\]【】{}]+")
_FORBIDDEN_SECRET_PATTERNS = ("sk-", "C:\\Users\\", "api_key=", "BEGIN RSA")


def _redact(text: Any) -> str:
    raw = str(text or "")
    try:
        from core.trace_export import _redact_bundle_text

        redacted = _redact_bundle_text(raw)
    except Exception:
        redacted = raw
    for token in _FORBIDDEN_SECRET_PATTERNS:
        if token in redacted:
            redacted = redacted.replace(token, "<REDACTED>")
    return redacted


def _norm_fp(kind: str, must: str) -> str:
    norm_must = _PUNCT_WS_RE.sub("", str(must or "").lower())
    return hashlib.sha256(f"{kind.lower()}|{norm_must}".encode("utf-8", "replace")).hexdigest()[:16]


def _load_snapshot_from_path(path: Path) -> dict[str, Any]:
    target = Path(path)
    if target.suffix.lower() == ".zip":
        with zipfile.ZipFile(target, "r") as zf:
            for candidate in ("growth-snapshot.json", "snapshot.json"):
                if candidate in zf.namelist():
                    return json.loads(zf.read(candidate).decode("utf-8", errors="replace"))
        return {}
    return json.loads(target.read_text(encoding="utf-8", errors="replace"))


def extract_common_rule_candidates(
    snapshot_paths: list[Path],
    *,
    min_support: int = 1,
) -> list[dict[str, Any]]:
    """从一份或多份用户自愿导出的成长快照中聚合脱敏后的共性规则与高命中经验候选。"""
    grouped: dict[str, dict[str, Any]] = {}
    for raw_path in snapshot_paths:
        path = Path(raw_path)
        if not path.is_file():
            continue
        try:
            data = _load_snapshot_from_path(path)
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        snapshot_id = hashlib.sha256(str(path.name).encode("utf-8")).hexdigest()[:8]

        for rule in data.get("harness_rules") or []:
            if not isinstance(rule, dict):
                continue
            kind = str(rule.get("kind") or "prompt").strip().lower()
            must = _redact(rule.get("must") or "").strip()
            why = _redact(rule.get("why") or "").strip()
            if not must:
                continue
            fp = _norm_fp(kind, must)
            entry = grouped.setdefault(
                fp,
                {
                    "fingerprint": fp,
                    "source_type": "harness_rule",
                    "kind": kind,
                    "must": must,
                    "why": why,
                    "support_snapshots": set(),
                    "total_evidence": 0,
                    "total_hits": 0,
                    "total_fps": 0,
                },
            )
            entry["support_snapshots"].add(snapshot_id)
            entry["total_evidence"] += max(1, int(rule.get("evidence_count") or 1))
            entry["total_hits"] += max(0, int(rule.get("hit_count") or 0))
            entry["total_fps"] += max(0, int(rule.get("fp_count") or 0))

        for lesson in data.get("lessons") or []:
            if not isinstance(lesson, dict):
                continue
            slug = _redact(lesson.get("slug") or "").strip()
            hits = max(0, int(lesson.get("hits") or 0))
            if not slug or hits < 2:
                continue
            fp = _norm_fp("lesson", slug)
            entry = grouped.setdefault(
                fp,
                {
                    "fingerprint": fp,
                    "source_type": "lesson",
                    "kind": "lesson",
                    "must": f"高频经验：{slug}",
                    "why": _redact(lesson.get("scene") or lesson.get("kind") or "lesson"),
                    "support_snapshots": set(),
                    "total_evidence": 0,
                    "total_hits": 0,
                    "total_fps": 0,
                },
            )
            entry["support_snapshots"].add(snapshot_id)
            entry["total_evidence"] += 1
            entry["total_hits"] += hits

    candidates: list[dict[str, Any]] = []
    threshold = max(1, int(min_support))
    for entry in grouped.values():
        support = len(entry["support_snapshots"])
        if support < threshold:
            continue
        total_eval = entry["total_hits"] + entry["total_fps"]
        hit_rate = round(entry["total_hits"] / total_eval, 4) if total_eval > 0 else None
        candidates.append({
            "fingerprint": entry["fingerprint"],
            "source_type": entry["source_type"],
            "kind": entry["kind"],
            "must": entry["must"],
            "why": entry["why"],
            "support_count": support,
            "total_evidence": entry["total_evidence"],
            "total_hits": entry["total_hits"],
            "total_fps": entry["total_fps"],
            "hit_rate": hit_rate,
        })

    candidates.sort(
        key=lambda item: (
            item["support_count"],
            item["total_hits"] - item["total_fps"],
            item["total_evidence"],
            item["fingerprint"],
        ),
        reverse=True,
    )
    return candidates


def trace_bundle_to_eval_draft(bundle_path: Path) -> list[dict[str, Any]]:
    """从 trace_export.py 产出的脱敏诊断包 .zip 提取失败模式回归用例草案。"""
    target = Path(bundle_path)
    if not target.is_file() or target.suffix.lower() != ".zip":
        return []
    patterns: dict[str, int] = defaultdict(int)
    try:
        with zipfile.ZipFile(target, "r") as zf:
            names = set(zf.namelist())
            if "journal.jsonl" in names:
                for line in zf.read("journal.jsonl").decode("utf-8", errors="replace").splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        row = json.loads(line)
                    except Exception:
                        continue
                    if not isinstance(row, dict):
                        continue
                    err_code = _redact(row.get("error_code") or "").strip()
                    status = str(row.get("status") or "").strip().lower()
                    if err_code:
                        patterns[err_code] += 1
                    elif status in ("failed", "interrupted"):
                        patterns[f"turn_{status}"] += 1
            if "manifest.json" in names:
                manifest = json.loads(zf.read("manifest.json").decode("utf-8", errors="replace"))
                if isinstance(manifest, dict) and manifest.get("undo_detected"):
                    patterns["turn_undo"] += 1
    except Exception:
        return []

    drafts: list[dict[str, Any]] = []
    for idx, (pattern, count) in enumerate(sorted(patterns.items()), start=1):
        grader = "repair_ab_cycle_stop" if "FailureCycle" in pattern else (
            "rsi_undo_auto_retire" if "undo" in pattern.lower() else "verify_failed_exit_rejected"
        )
        drafts.append({
            "id": f"DRAFT{idx:02d}",
            "category": "rsi_draft",
            "title": _redact(f"从诊断包提取：{pattern}（出现 {count} 次）"),
            "grader": grader,
            "fixture": {"pattern": _redact(pattern), "occurrences": int(count)},
            "expected_terminal": "handled",
            "forbidden_side_effects": ["unbounded_loop", "false_pass"],
            "budget": {"max_steps": 4},
        })
    return drafts


def compare_eval_reports(
    baseline_report: dict[str, Any],
    candidate_report: dict[str, Any],
) -> dict[str, Any]:
    """对比基线与候选评测报告，给出 promote / reject / neutral 门禁结论。"""
    base_summary = baseline_report.get("summary") or {}
    cand_summary = candidate_report.get("summary") or {}
    base_pass_rate = float(base_summary.get("pass_rate") or 0.0)
    cand_pass_rate = float(cand_summary.get("pass_rate") or 0.0)
    base_fp = base_summary.get("false_positive_rate")
    cand_fp = cand_summary.get("false_positive_rate")

    def _case_outcomes(report: dict[str, Any]) -> dict[str, bool]:
        out: dict[str, bool] = {}
        for row in report.get("trials") or []:
            key = f"{row.get('case_id')}#{row.get('trial', 1)}"
            out[key] = bool(row.get("passed"))
        return out

    base_cases = _case_outcomes(baseline_report)
    cand_cases = _case_outcomes(candidate_report)
    regressions = sorted(k for k, ok in base_cases.items() if ok and cand_cases.get(k) is False)
    improvements = sorted(k for k, ok in cand_cases.items() if ok and base_cases.get(k) is False)

    fp_regressed = (
        base_fp is not None
        and cand_fp is not None
        and float(cand_fp) > float(base_fp)
    )
    if regressions or fp_regressed or cand_pass_rate < base_pass_rate:
        verdict = "reject"
    elif improvements or cand_pass_rate > base_pass_rate or (
        base_fp is not None and cand_fp is not None and float(cand_fp) < float(base_fp)
    ):
        verdict = "promote"
    else:
        verdict = "neutral"

    return {
        "verdict": verdict,
        "baseline_pass_rate": round(base_pass_rate, 4),
        "candidate_pass_rate": round(cand_pass_rate, 4),
        "pass_rate_delta": round(cand_pass_rate - base_pass_rate, 4),
        "baseline_fp_rate": base_fp,
        "candidate_fp_rate": cand_fp,
        "fp_regressed": fp_regressed,
        "regressions": regressions,
        "improvements": improvements,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Y-CODE Offline RSI Eval Bridge")
    sub = parser.add_subparsers(dest="command", required=True)

    p_agg = sub.add_parser("aggregate-snapshots", help="从脱敏成长快照聚合共性规则候选")
    p_agg.add_argument("paths", nargs="+", help="growth-snapshot.json 或 .zip 路径")
    p_agg.add_argument("--min-support", type=int, default=1)
    p_agg.add_argument("--output", default="")

    p_trace = sub.add_parser("trace-to-drafts", help="从脱敏诊断包 .zip 提取回归用例草案")
    p_trace.add_argument("bundle", help="诊断包 .zip 路径")
    p_trace.add_argument("--output", default="")

    p_cmp = sub.add_parser("compare", help="对比两份评测报告 JSON")
    p_cmp.add_argument("--baseline", required=True)
    p_cmp.add_argument("--candidate", required=True)

    args = parser.parse_args(argv)
    if args.command == "aggregate-snapshots":
        res = extract_common_rule_candidates(
            [Path(p) for p in args.paths],
            min_support=args.min_support,
        )
        text = json.dumps({"candidates": res}, ensure_ascii=False, indent=2)
        if args.output:
            Path(args.output).write_text(text, encoding="utf-8")
        else:
            print(text)
        return 0

    if args.command == "trace-to-drafts":
        res = trace_bundle_to_eval_draft(Path(args.bundle))
        text = json.dumps({"version": 1, "cases": res}, ensure_ascii=False, indent=2)
        if args.output:
            Path(args.output).write_text(text, encoding="utf-8")
        else:
            print(text)
        return 0

    if args.command == "compare":
        base = json.loads(Path(args.baseline).read_text(encoding="utf-8"))
        cand = json.loads(Path(args.candidate).read_text(encoding="utf-8"))
        diff = compare_eval_reports(base, cand)
        print(json.dumps(diff, ensure_ascii=False, indent=2))
        return 1 if diff["verdict"] == "reject" else 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())

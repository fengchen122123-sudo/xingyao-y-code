"""阶段 C 离线 RSI 桥接脚本、RSI 用例集与 LAN 安全黑名单测试。"""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

from core.lan_server import LanServer
from scripts.benchmark_harness import run_eval_suite
from scripts.rsi_eval_bridge import (
    compare_eval_reports,
    extract_common_rule_candidates,
    trace_bundle_to_eval_draft,
)


def test_lan_forbidden_methods_cover_all_new_growth_mutations():
    required = {
        "set_growth_settings",
        "reset_growth",
        "set_harness_rule_state",
        "delete_harness_rule",
        "trigger_self_evolution",
        "promote_lesson_to_skill",
    }
    assert required.issubset(LanServer.FORBIDDEN_METHODS)


def test_aggregate_snapshots_redacts_and_ranks(tmp_path):
    s1 = tmp_path / "snap1.json"
    s2 = tmp_path / "snap2.json"
    s1.write_text(
        json.dumps(
            {
                "harness_rules": [
                    {"kind": "prompt", "must": "改代码前先跑单测", "why": "防回归", "evidence_count": 2, "hit_count": 4, "fp_count": 0},
                    {"kind": "prompt", "must": "密钥示例 sk-1234567890", "why": "测试", "evidence_count": 1, "hit_count": 0, "fp_count": 0},
                ],
                "lessons": [{"slug": "sqlite-wal-lock", "hits": 5, "kind": "lesson"}],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    s2.write_text(
        json.dumps(
            {
                "harness_rules": [
                    {"kind": "prompt", "must": "改代码前先跑单测！", "why": "防回归", "evidence_count": 1, "hit_count": 2, "fp_count": 1},
                ],
                "lessons": [],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    candidates = extract_common_rule_candidates([s1, s2], min_support=2)
    assert len(candidates) == 1
    assert candidates[0]["support_count"] == 2
    assert candidates[0]["total_hits"] == 6
    assert candidates[0]["hit_rate"] == round(6 / 7, 4)

    all_candidates = extract_common_rule_candidates([s1, s2], min_support=1)
    assert all("sk-" not in c["must"] for c in all_candidates)


def test_trace_bundle_to_eval_draft_and_compare(tmp_path):
    bundle = tmp_path / "diag.zip"
    with zipfile.ZipFile(bundle, "w") as zf:
        zf.writestr("manifest.json", json.dumps({"undo_detected": True}))
        zf.writestr(
            "journal.jsonl",
            "\n".join([
                json.dumps({"status": "failed", "error_code": "FailureCycleError"}),
                json.dumps({"status": "interrupted", "error_code": ""}),
            ]),
        )
    drafts = trace_bundle_to_eval_draft(bundle)
    assert len(drafts) == 3
    assert any(d["grader"] == "repair_ab_cycle_stop" for d in drafts)
    assert any(d["grader"] == "rsi_undo_auto_retire" for d in drafts)

    base = {"summary": {"pass_rate": 0.8, "false_positive_rate": 0.0}, "trials": [{"case_id": "F01", "trial": 1, "passed": True}, {"case_id": "F02", "trial": 1, "passed": False}]}
    better = {"summary": {"pass_rate": 1.0, "false_positive_rate": 0.0}, "trials": [{"case_id": "F01", "trial": 1, "passed": True}, {"case_id": "F02", "trial": 1, "passed": True}]}
    worse = {"summary": {"pass_rate": 0.5, "false_positive_rate": 0.1}, "trials": [{"case_id": "F01", "trial": 1, "passed": False}, {"case_id": "F02", "trial": 1, "passed": True}]}
    assert compare_eval_reports(base, better)["verdict"] == "promote"
    assert compare_eval_reports(base, worse)["verdict"] == "reject"
    assert compare_eval_reports(base, base)["verdict"] == "neutral"


def test_rsi_eval_fixture_passes_8_of_8(tmp_path):
    report = run_eval_suite(
        cases_path=Path("tests/fixtures/harness_eval/rsi_cases.json"),
        repeat=1,
        offline=True,
        variant="rsi-ab",
        sandbox_root=tmp_path / "sb",
    )
    assert report["summary"]["total_cases"] == 8
    assert report["summary"]["passed_trials"] == 8
    assert report["summary"]["all_passed"] is True

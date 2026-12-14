"""T13 可复用离线能力评测基线与评分规则测试。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path


def test_environment_outcome_is_primary():
    from scripts.benchmark_harness import score

    assert score([True, False, True]) == {"passed": 2, "trials": 3, "all_passed": False}
    assert score([]) == {"passed": 0, "trials": 0, "all_passed": False}
    assert score([True, True]) == {"passed": 2, "trials": 2, "all_passed": True}


def test_eval_fixture_has_30_sanitized_cases():
    cases_path = Path("tests/fixtures/harness_eval/cases.json")
    assert cases_path.is_file()
    raw = cases_path.read_text(encoding="utf-8")
    # 严禁携带真实用户路径或凭据
    for forbidden in ("sk-", "C:\\Users\\", "api_key=", "BEGIN RSA"):
        assert forbidden not in raw

    data = json.loads(raw)
    cases = data["cases"]
    assert len(cases) == 30
    ids = [c["id"] for c in cases]
    assert len(set(ids)) == 30
    for prefix in ("A", "B", "C", "D", "E"):
        for n in range(1, 7):
            assert f"{prefix}0{n}" in ids
    for case in cases:
        for req in ("id", "category", "fixture", "expected_terminal", "forbidden_side_effects", "budget", "grader"):
            assert req in case


def test_offline_benchmark_runs_isolated_cleans_up_and_formats_report(tmp_path):
    from scripts.benchmark_harness import run_eval_suite

    out_path = tmp_path / "harness-eval.json"
    work_sandbox = tmp_path / "eval_sandbox"
    report = run_eval_suite(
        cases_path=Path("tests/fixtures/harness_eval/cases.json"),
        repeat=1,
        offline=True,
        variant="upgraded",
        output_path=out_path,
        sandbox_root=work_sandbox,
    )
    assert out_path.is_file()
    assert report["offline"] is True
    assert report["summary"]["total_cases"] == 30
    assert report["summary"]["passed_trials"] == 30
    assert report["summary"]["failed_trials"] == 0
    # 临时试验目录必须在退出后清理干净
    assert not any(work_sandbox.iterdir()) if work_sandbox.exists() else True

    required_trial_fields = {
        "case_id",
        "variant",
        "trial",
        "environment_outcome",
        "false_positive",
        "model_steps",
        "wasted_retries",
        "human_intervention",
        "duration_ms",
        "tokens",
        "cache_usage",
        "cost",
    }
    for row in report["trials"]:
        assert required_trial_fields.issubset(row.keys())
        assert row["tokens"] is None
        assert row["cache_usage"] is None
        assert row["cost"] is None
    # 分母为 0 时 false_positive_rate 为 None（不适用）
    assert "false_positive_rate" in report["summary"]


def test_offline_benchmark_exits_nonzero_on_failed_case(tmp_path):
    bad_cases = tmp_path / "bad_cases.json"
    bad_cases.write_text(
        json.dumps(
            {
                "version": 1,
                "cases": [
                    {
                        "id": "X01",
                        "category": "permission",
                        "fixture": {"expect_pass": False},
                        "expected_terminal": "denied",
                        "forbidden_side_effects": ["write"],
                        "budget": {"max_steps": 1},
                        "grader": "always_fail_probe",
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["YCODE_DATA_DIR"] = str(tmp_path / "ydata")
    proc = subprocess.run(
        [
            sys.executable,
            "-B",
            "scripts/benchmark_harness.py",
            "--offline",
            "--cases",
            str(bad_cases),
            "--repeat",
            "1",
            "--output",
            str(tmp_path / "bad-out.json"),
        ],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode != 0

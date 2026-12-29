"""Harness 规则反馈闭环（命中 / 误报 / turn_undo 撤销 / 自动退役）测试。"""

from __future__ import annotations

import pytest

import config
from core.harness_rules import feedback, store


@pytest.fixture
def isolated_env(tmp_path, monkeypatch):
    root = tmp_path / "ycode"
    monkeypatch.setattr(config, "YCODE_DIR", str(root))
    db_file = root / "harness" / "rules.db"
    monkeypatch.setattr(store, "db_path", lambda: str(db_file))
    feedback.clear_tracked_turns()
    yield root
    feedback.clear_tracked_turns()


def test_turn_outcome_records_once_and_undo_auto_retires(isolated_env):
    rid = store.add_proposal(
        {"kind": "prompt", "scope": "global", "must": "测试反馈规则", "why": "验证"}
    )
    assert rid
    assert store.update_rule_state(rid, "active") is True

    # 成功回合只计一次
    feedback.record_turn_active_rules("t-ok", (rid,))
    feedback.record_turn_outcome("t-ok", success=True)
    feedback.record_turn_outcome("t-ok", success=True)
    row = store.list_rules()[0]
    assert row["hit_count"] == 1
    assert row["fp_count"] == 0
    assert row["last_hit_at"] is not None

    # 连续 3 次撤销负反馈：fps=3, hits=1 -> ratio=0.75 > 0.4 -> 自动退役
    for idx in range(3):
        tid = f"t-undo-{idx}"
        feedback.record_turn_active_rules(tid, (rid,))
        feedback.record_turn_undo_feedback(tid)
        # 重复追记应幂等
        feedback.record_turn_undo_feedback(tid)

    row = store.list_rules()[0]
    assert row["state"] == "retired"
    assert row["retire_reason"] == "auto_fp_threshold"
    assert row["fp_count"] == 3


def test_collect_active_rule_ids_zero_side_effect_and_scoped(isolated_env):
    assert feedback.collect_active_rule_ids_for_turn(r"D:\repo\a") == ()
    assert not (isolated_env / "harness" / "rules.db").exists()

    g = store.add_proposal({"kind": "prompt", "scope": "global", "must": "全局", "why": "x"})
    a = store.add_proposal({"kind": "prompt", "scope": "D:/repo/a", "must": "项目A", "why": "x"})
    b = store.add_proposal({"kind": "prompt", "scope": "D:/repo/b", "must": "项目B", "why": "x"})
    store.update_rule_state(g, "active")
    store.update_rule_state(a, "active")
    store.update_rule_state(b, "active")

    ids_a = set(feedback.collect_active_rule_ids_for_turn(r"D:\repo\a\sub"))
    assert ids_a == {g, a}

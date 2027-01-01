"""RSI 反馈闭环：真实回合链路归因、终态判定、经验效果与自我演化淘汰。"""

from __future__ import annotations

import json

import pytest

import config
from core import identity_store, learning, lesson_recall, lesson_skill_promoter
from core.harness.verification import TurnVerificationTracker
from core.harness_rules import compiler, feedback, injection, store
from tests.test_provider_payload_golden import _capture


@pytest.fixture
def ycode_dir(tmp_path, monkeypatch):
    root = tmp_path / "ycode"
    monkeypatch.setattr(config, "YCODE_DIR", str(root))
    monkeypatch.setenv("YCODE_USER", "rsi_tester")
    return root


def _active_rule(must="改完先跑测试", scope="global"):
    rid = store.add_proposal({"kind": "prompt", "scope": scope, "must": must, "why": "防回归"})
    assert store.update_rule_state(rid, "active")
    return rid


def _rule_row(rid):
    return next(r for r in store.list_rules() if r["id"] == rid)


def _run_turn(monkeypatch, messages, **kwargs):
    return _capture(
        monkeypatch,
        model="openai/deepseek-v4-pro",
        api_base="https://api.deepseek.com",
        protocol="openai",
        model_cfg={"enable_thinking": False},
        messages=messages,
        **kwargs,
    )


# --- 真实回合链路 -----------------------------------------------------------


def test_real_turn_attributes_injected_rule_and_lesson(ycode_dir, monkeypatch):
    """走 chat_with_model_events：登记与结算曾因未定义变量被静默吞掉。"""
    rid = _active_rule()
    identity_store.save_lesson("sqlite-wal-lock", "sqlite database locked", "启用 WAL")
    recalled = lesson_recall.build_recalled_lessons_section("sqlite locked")
    messages = [
        {"role": "system", "content": f"stable\n\n{injection.build_global_rules_section()}"},
        {"role": "user", "content": f"sqlite locked\n\n{recalled}\n\n时间：now"},
    ]

    _run_turn(monkeypatch, messages, turn_id="turn-real")

    assert _rule_row(rid)["neutral_count"] == 1
    assert _rule_row(rid)["hit_count"] == 0
    assert store.lesson_feedback()["sqlite-wal-lock"]["neutral"] == 1

    # 撤销把中性改判为负反馈，而不是两头都计
    feedback.record_turn_undo_feedback("turn-real")
    assert (_rule_row(rid)["neutral_count"], _rule_row(rid)["fp_count"]) == (0, 1)
    effect = store.lesson_feedback()["sqlite-wal-lock"]
    assert (effect["neutral"], effect["hurt"]) == (0, 1)


def test_real_turn_ignores_rules_not_in_prompt_and_subagents(ycode_dir, monkeypatch):
    rid = _active_rule()
    plain = [{"role": "system", "content": "stable"}, {"role": "user", "content": "hi"}]
    _run_turn(monkeypatch, plain, turn_id="turn-not-injected")
    with_rule = [
        {"role": "system", "content": injection.build_global_rules_section()},
        {"role": "user", "content": "hi"},
    ]
    _run_turn(monkeypatch, with_rule, turn_id="turn-sub", cache_scope="subagent:test")
    row = _rule_row(rid)
    assert (row["hit_count"], row["fp_count"], row["neutral_count"]) == (0, 0, 0)


def test_turn_without_rules_or_lessons_creates_no_database(ycode_dir, monkeypatch):
    messages = [{"role": "system", "content": "stable"}, {"role": "user", "content": "hi"}]
    _run_turn(monkeypatch, messages, turn_id="turn-empty")
    assert not (ycode_dir / "harness").exists()


def test_recalled_lessons_from_earlier_user_messages_are_not_counted(ycode_dir):
    identity_store.save_lesson("old-lesson", "sqlite database locked", "启用 WAL")
    recalled = lesson_recall.build_recalled_lessons_section("sqlite locked")
    feedback.register_turn(
        "turn-2",
        [
            {"role": "user", "content": f"第一轮\n\n{recalled}"},
            {"role": "assistant", "content": "ok"},
            {"role": "user", "content": "第二轮"},
        ],
    )
    feedback.record_turn_outcome("turn-2", "success")
    assert store.lesson_feedback() == {}


def test_attribution_failures_are_logged_as_warnings(ycode_dir, monkeypatch, caplog):
    rid = _active_rule()

    def boom():
        raise RuntimeError("db down")

    monkeypatch.setattr(store, "_connect", boom)
    with caplog.at_level("WARNING"):
        assert store.record_attribution("t", [rid]) is False
        assert store.settle_attribution("t", "success") == []
    assert sum("db down" in r.getMessage() for r in caplog.records) == 2


# --- 结算语义 ---------------------------------------------------------------


def test_undo_reverses_success_and_blocks_late_outcome(ycode_dir):
    rid = _active_rule()
    store.record_attribution("t1", [rid])
    feedback.record_turn_outcome("t1", "success")
    feedback.record_turn_undo_feedback("t1")
    assert (_rule_row(rid)["hit_count"], _rule_row(rid)["fp_count"]) == (0, 1)

    store.record_attribution("t2", [rid])
    feedback.record_turn_undo_feedback("t2")
    feedback.record_turn_outcome("t2", "success")
    assert (_rule_row(rid)["hit_count"], _rule_row(rid)["fp_count"]) == (0, 2)

    # 失败后再撤销是同一个负面事件，不重复扣分
    store.record_attribution("t3", [rid])
    feedback.record_turn_outcome("t3", "failed")
    feedback.record_turn_undo_feedback("t3")
    assert _rule_row(rid)["fp_count"] == 3


def test_neutral_turns_protect_rule_from_few_undos(ycode_dir):
    rid = _active_rule()
    for index in range(10):
        store.record_attribution(f"n{index}", [rid])
        feedback.record_turn_outcome(f"n{index}", "neutral")
    for index in range(3):
        store.record_attribution(f"u{index}", [rid])
        feedback.record_turn_undo_feedback(f"u{index}")
    assert _rule_row(rid)["state"] == "active"


def _tracker(*, mutate, exit_code=None, command="pytest -q"):
    tracker = TurnVerificationTracker()
    if mutate:
        tracker.record_tool_execution(
            "edit_file", {"path": "a.py"}, started_revision=0, ok=True, metadata={"mutated": True}
        )
    if exit_code is not None:
        tracker.record_tool_execution(
            "execute_command",
            {"command": command},
            started_revision=tracker.current_revision(),
            ok=exit_code == 0,
            metadata={"execution": "finished", "exit_code": exit_code},
        )
    return tracker


@pytest.mark.parametrize(
    "kwargs, expected",
    [
        ({"mutate": True, "exit_code": 0}, "success"),
        ({"mutate": True, "exit_code": 1}, "failed"),
        ({"mutate": True}, "neutral"),
        ({"mutate": False, "exit_code": 1}, "neutral"),
        ({"mutate": False, "exit_code": 0}, "neutral"),
        ({"mutate": True, "exit_code": 0, "command": "python -m py_compile a.py"}, "neutral"),
    ],
)
def test_feedback_outcome_requires_mutation_and_evidence(kwargs, expected):
    assert _tracker(**kwargs).feedback_outcome() == expected


def test_feedback_outcome_ignores_stale_pass():
    tracker = _tracker(mutate=True, exit_code=0)
    tracker.record_tool_execution(
        "edit_file", {"path": "a.py"}, started_revision=1, ok=True, metadata={"mutated": True}
    )
    assert tracker.feedback_outcome() == "neutral"


# --- 作用域 -----------------------------------------------------------------


@pytest.mark.parametrize(
    "scope, workdir, expected",
    [
        ("e:/fch/app", r"E:\fch\app", True),
        ("e:/fch/app", r"E:\fch\app\sub", True),
        ("e:/fch/app", r"E:\fch\app2", False),
        ("e:/fch/app", r"E:\fch", False),
        ("/home/u/app/", "/home/u/app", True),
        ("src/core", "/home/u/src/core/x", True),
        ("src/core", "/home/u/src/core2", False),
        ("", "/home/u", False),
    ],
)
def test_scope_matches_full_path_segments(scope, workdir, expected):
    assert compiler.scope_matches(scope, workdir) is expected


def test_sibling_project_gets_no_rule_in_prompt_or_attribution(ycode_dir):
    rid = _active_rule(scope="e:/fch/app")
    assert injection.build_scoped_rules_section(r"E:\fch\app2") == ""
    assert feedback.collect_active_rule_ids_for_turn(r"E:\fch\app2") == ()
    assert feedback.collect_active_rule_ids_for_turn(r"E:\fch\app") == (rid,)


# --- 经验效果 ---------------------------------------------------------------


def test_lesson_effect_reorders_and_suppresses_recall(ycode_dir):
    for slug in ("lock-alpha", "lock-beta"):
        identity_store.save_lesson(slug, "sqlite database locked", "做法")

    store.record_attribution("good", [], ["lock-alpha"])
    feedback.record_turn_outcome("good", "success")
    assert lesson_recall.recall_lessons("sqlite locked")[0]["slug"] == "lock-alpha"

    for index in range(3):
        store.record_attribution(f"bad{index}", [], ["lock-beta"])
        feedback.record_turn_outcome(f"bad{index}", "failed")
    assert [x["slug"] for x in lesson_recall.recall_lessons("sqlite locked")] == ["lock-alpha"]

    for _ in range(3):
        identity_store.save_lesson("lock-beta", "sqlite database locked", "做法")
    assert lesson_skill_promoter.maybe_generate_skill_draft("lock-beta") is None

    identity_store.reset_all()
    assert store.lesson_feedback() == {}


# --- 抽取去重与自我演化 -----------------------------------------------------


def test_extraction_prompt_lists_known_items_only_when_present(ycode_dir, monkeypatch):
    prompts = []
    monkeypatch.setattr(learning, "_call_llm", lambda prompt, *a: prompts.append(prompt) or "{}")
    history = [{"role": "user", "content": "你好"}]
    cfg = ("m", "sk-test", None)

    learning.extract_turn_lessons("s", history, cfg)
    assert "已经记录过的条目" not in prompts[-1]

    identity_store.save_lesson("sqlite-wal-lock", "sqlite 锁冲突", "启用 WAL")
    _active_rule("全局规则甲")
    _active_rule("本项目规则乙", scope="d:/repo/demo")
    _active_rule("别的项目规则丙", scope="d:/repo/other")
    store.update_rule_state(_active_rule("停用规则丁"), "retired")

    learning.extract_turn_lessons("s", history, cfg, workdir=r"D:\repo\demo")
    prompt = prompts[-1]
    assert "- sqlite-wal-lock：sqlite 锁冲突" in prompt
    assert "- [prompt|global] 全局规则甲" in prompt
    assert "- [prompt|workspace] 本项目规则乙" in prompt
    assert "别的项目规则丙" not in prompt
    assert prompt.index("不要再提出") < prompt.index("停用规则丁")

    identity_store.save_growth_settings(rules_enabled=False)
    learning.extract_turn_lessons("s", history, cfg, workdir=r"D:\repo\demo")
    assert "sqlite-wal-lock" in prompts[-1]
    assert "全局规则甲" not in prompts[-1]


def _evolve(monkeypatch, payload):
    monkeypatch.setattr(
        learning, "_call_llm", lambda *a: json.dumps(payload, ensure_ascii=False)
    )
    return learning.run_self_evolution_sync("m", "sk-test")


def test_evolution_replaces_traits_when_full(ycode_dir, monkeypatch):
    old = [f"特质{i}" for i in range(identity_store.MAX_TRAITS)]
    identity_store.save_self_model({"traits": old})

    summary = _evolve(monkeypatch, {"traits": [*old, "新特质"], "retire_traits": ["特质5", "不存在"]})
    traits = identity_store.get_self_model()["traits"]
    assert traits == [t for t in old if t != "特质5"] + ["新特质"]
    assert "新增 1 条、移除 1 条" in summary

    # 模型没指定淘汰谁时，满额淘汰最旧的一条，新特质不能被静默丢弃
    summary = _evolve(monkeypatch, {"traits": ["更新的特质"]})
    traits = identity_store.get_self_model()["traits"]
    assert len(traits) == identity_store.MAX_TRAITS
    assert traits[-1] == "更新的特质" and "特质0" not in traits
    assert "新增 1 条、移除 1 条" in summary


def test_evolution_caps_trait_removal(ycode_dir, monkeypatch):
    identity_store.save_self_model({"traits": ["甲", "乙", "丙", "丁"]})
    _evolve(monkeypatch, {"traits": [], "retire_traits": ["甲", "乙", "丙"]})
    assert identity_store.get_self_model()["traits"] == ["丙", "丁"]

"""T11 长任务跨压缩结构化交接测试（受 harness_experiments.handoff 门控）。"""

from __future__ import annotations

import hashlib


def test_old_evidence_does_not_become_current():
    from core.harness.handoff import usable_refs

    refs = [(17, 4), (18, 3), (19, 4)]
    assert usable_refs(refs, current=4, visible_ids={17, 18}) == (17,)


def test_cross_turn_evidence_validation_checks_workspace_session_hash_and_permission():
    from core.harness.handoff import EvidenceRef, validate_evidence_refs

    content = "pytest passed 5/5"
    good_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()[:16]
    refs = [
        EvidenceRef(
            msg_id=11,
            revision=2,
            session_name="s-main",
            workspace="/repo/app",
            content_hash=good_hash,
            permission_mode="accept_edits",
        ),
        # 会话不匹配 -> 拦截（防跨会话泄漏）
        EvidenceRef(
            msg_id=12,
            revision=2,
            session_name="s-other",
            workspace="/repo/app",
            content_hash=good_hash,
            permission_mode="accept_edits",
        ),
        # 工作区不匹配 -> 拦截
        EvidenceRef(
            msg_id=13,
            revision=2,
            session_name="s-main",
            workspace="/repo/elsewhere",
            content_hash=good_hash,
            permission_mode="accept_edits",
        ),
        # 哈希不匹配（或正文不可见）-> 标待核实且不可用
        EvidenceRef(
            msg_id=14,
            revision=2,
            session_name="s-main",
            workspace="/repo/app",
            content_hash="0000000000000000",
            permission_mode="accept_edits",
        ),
        # 权限更低且不允许复用高权限副作用证据 -> 降权/不可直接作当前通过
        EvidenceRef(
            msg_id=15,
            revision=2,
            session_name="s-main",
            workspace="/repo/app",
            content_hash=good_hash,
            permission_mode="full",
        ),
    ]
    res = validate_evidence_refs(
        refs,
        current_revision=2,
        visible_hashes={11: good_hash, 12: good_hash, 13: good_hash, 14: good_hash, 15: good_hash},
        session_name="s-main",
        workspace="/repo/app",
        permission_mode="accept_edits",
    )
    assert res["usable_ids"] == (11,)
    assert 14 in res["pending_verification_ids"]
    assert 12 not in res["usable_ids"] and 12 not in res["pending_verification_ids"]


def test_reconstruct_handoff_after_compression_lifecycle_and_no_auto_replay(tmp_path, monkeypatch):
    from core.harness.handoff import build_handoff_snapshot, format_handoff_note
    from core.harness.resume_policy import ReplayDecision, ToolReplayFacts, decide_replay
    from core.memory import MemoryManager

    db_path = tmp_path / "memory.db"
    mm = MemoryManager(str(db_path))
    try:
        mm.create_session_explicit("s1", workdir=str(tmp_path))
        mm.add_message("s1", "user", "修复认证逻辑并保持前后端契约一致")
        mm.add_message("s1", "assistant", "已查看 core/auth.py")
        mm.add_message("s1", "tool", "exit 1: AssertionError")
        m_fail = mm.get_last_message_id("s1")
        mm.add_message("s1", "user", "继续修复剩余失败项")

        # 记录另一会话，严禁泄漏进 s1 交接
        mm.create_session_explicit("s2", workdir=str(tmp_path))
        mm.add_message("s2", "user", "SECRET_SESSION2_TOKEN=xyz123")

        # 写入压缩代数与摘要（复用既有表与 CAS 逻辑，不建第二套正文表）
        mm.archive_summary_generation("s1", "第一段摘要：已完成定位，auth 单测失败", topics="auth", until_msg_id=m_fail)
        cur = mm.conn.cursor()
        cur.execute("SELECT id FROM sessions WHERE session_name = ?", ("s1",))
        sid = cur.fetchone()[0]
        cur.execute(
            "UPDATE sessions SET memory_summary = ?, summarized_until_msg_id = ? WHERE id = ? AND (summarized_until_msg_id IS NULL OR summarized_until_msg_id = 0)",
            ("第一段摘要：已完成定位，auth 单测失败", m_fail, sid),
        )
        assert cur.rowcount == 1
        # CAS 冲突（旧边界 NULL/0 已被改写为 m_fail）：再次按旧边界写必须失败
        cur.execute(
            "UPDATE sessions SET memory_summary = ?, summarized_until_msg_id = ? WHERE id = ? AND (summarized_until_msg_id IS NULL OR summarized_until_msg_id = 0)",
            ("stale", m_fail, sid),
        )
        assert cur.rowcount == 0
        mm.conn.commit()

        snap = build_handoff_snapshot(
            mm,
            "s1",
            workspace=str(tmp_path),
            permission_mode="accept_edits",
            plan_items=[
                {"id": "1", "subject": "定位失败", "status": "completed"},
                {"id": "2", "subject": "修复认证", "status": "in_progress"},
            ],
            current_revision=3,
        )
        assert snap["has_summary_generation"] is True
        assert "修复认证逻辑" in snap["original_request"] or snap["summary_generations"]
        assert snap["pending_plan_items"] == ("修复认证",)
        note = format_handoff_note(snap)
        assert "SECRET_SESSION2_TOKEN" not in note
        assert "待核实" in note or "未决" in note

        # CAS 冲突应拒绝旧水位覆盖
        cursor = mm.conn.cursor()
        assert mm.replace_latest_user_message_content("s1", "wrong expected", "noop") is False

        # 会话重命名迁移
        assert mm.rename_session("s1", "s1-renamed") == (True, "s1-renamed")
        snap_renamed = build_handoff_snapshot(mm, "s1-renamed", workspace=str(tmp_path), permission_mode="accept_edits")
        assert snap_renamed["has_summary_generation"] is True

        # undo 清理压缩代数与旧证据，不留过期状态
        mm.undo_last_interaction("s1-renamed")
        snap_undone = build_handoff_snapshot(mm, "s1-renamed", workspace=str(tmp_path), permission_mode="accept_edits")
        assert snap_undone["has_summary_generation"] is False

        # clear / delete_workdir 不崩溃、无跨会话泄漏
        mm.clear_session_messages("s1-renamed")
        snap_cleared = build_handoff_snapshot(mm, "s1-renamed", workspace=str(tmp_path), permission_mode="accept_edits")
        assert snap_cleared["visible_msg_ids"] == ()

        ws_del = str(tmp_path / "delws")
        mm.create_session_explicit("s-del", workdir=ws_del)
        mm.add_message("s-del", "user", "临时工作区任务")
        mm.archive_summary_generation("s-del", "摘要", topics="tmp", until_msg_id=mm.get_last_message_id("s-del"))
        mm.delete_sessions_by_workdir(ws_del)
        snap_deleted = build_handoff_snapshot(mm, "s-del", workspace=ws_del, permission_mode="accept_edits")
        assert snap_deleted["has_summary_generation"] is False
        assert snap_deleted["visible_msg_ids"] == ()

        # started-not-finished 中断调用必须保持 BLOCK，交接绝不驱动自动重放
        decision, reason = decide_replay(
            ToolReplayFacts(
                tool_name="edit_file",
                side_effect_scope="workspace",
                read_only=False,
                started=True,
                finished=False,
            )
        )
        assert decision == ReplayDecision.BLOCK
        assert reason == "uncertain_state"
    finally:
        mm.close()


def test_agent_service_handoff_gated_and_byte_neutral_when_off(tmp_path, monkeypatch):
    from core import agent_service
    from core.harness.handoff import HANDOFF_CONTEXT_PREFIX
    from core.injection_markers import is_system_injected_user_text
    from core.memory import MemoryManager

    assert is_system_injected_user_text(f"{HANDOFF_CONTEXT_PREFIX}\n- 未决：item-2")

    db_path = tmp_path / "svc.db"
    mm = MemoryManager(str(db_path))
    try:
        mm.create_session_explicit("s-handoff", workdir=str(tmp_path))
        mm.add_message("s-handoff", "user", "长任务目标")
        mm.add_message("s-handoff", "assistant", "第一步完成")
        m1 = mm.get_last_message_id("s-handoff")
        mm.archive_summary_generation("s-handoff", "前段摘要", topics="task", until_msg_id=m1)
        cur = mm.conn.cursor()
        cur.execute(
            "UPDATE sessions SET memory_summary = ?, summarized_until_msg_id = ? WHERE session_name = ?",
            ("前段摘要", m1, "s-handoff"),
        )
        mm.conn.commit()
        mm.add_message("s-handoff", "user", "继续执行")

        monkeypatch.setattr(
            "core.harness.experiments.load_harness_experiments",
            lambda cfg=None: {"handoff": False},
        )
        msgs_off = agent_service.prepare_turn_messages(
            mm,
            "s-handoff",
            "deepseek-chat",
            128000,
            permission_mode="accept_edits",
        )
        assert HANDOFF_CONTEXT_PREFIX not in "\n".join(str(m.get("content", "")) for m in msgs_off)

        monkeypatch.setattr(
            "core.harness.experiments.load_harness_experiments",
            lambda cfg=None: {"handoff": True},
        )
        msgs_on = agent_service.prepare_turn_messages(
            mm,
            "s-handoff",
            "deepseek-chat",
            128000,
            permission_mode="accept_edits",
        )
        assert HANDOFF_CONTEXT_PREFIX in "\n".join(str(m.get("content", "")) for m in msgs_on)
    finally:
        mm.close()

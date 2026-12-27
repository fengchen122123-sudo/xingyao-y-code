"""T11 长任务跨压缩结构化交接模块（受 harness_experiments.handoff 门控）。"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from core.injection_markers import neutralize_reserved_markers

HANDOFF_CONTEXT_PREFIX = "【跨压缩交接上下文】"

_PERMISSION_RANK = {
    "plan": 0,
    "confirm": 1,
    "accept_edits": 2,
    "auto_decision": 3,
    "full": 4,
}


def usable_refs(
    refs: Sequence[tuple[int, int]],
    *,
    current: int,
    visible_ids: set[int],
) -> tuple[int, ...]:
    """仅保留版本等于 current 且仍在当前可见消息集合内的引用 ID。"""
    target_rev = int(current)
    allowed = {int(x) for x in (visible_ids or set())}
    result: list[int] = []
    for raw_id, raw_rev in refs or ():
        msg_id = int(raw_id)
        if int(raw_rev) == target_rev and msg_id in allowed:
            result.append(msg_id)
    return tuple(result)


@dataclass(frozen=True)
class EvidenceRef:
    msg_id: int
    revision: int
    session_name: str
    workspace: str
    content_hash: str
    permission_mode: str = ""


def _norm_path(path: str) -> str:
    raw = str(path or "").strip()
    if not raw:
        return ""
    if raw == "GLOBAL":
        return "GLOBAL"
    return os.path.normcase(os.path.abspath(raw))


def _content_fingerprint(text: Any) -> str:
    return hashlib.sha256(str(text or "").encode("utf-8", errors="replace")).hexdigest()[:16]


def validate_evidence_refs(
    refs: Sequence[EvidenceRef],
    *,
    current_revision: int,
    visible_hashes: Mapping[int, str],
    session_name: str,
    workspace: str,
    permission_mode: str = "",
) -> dict[str, tuple[int, ...]]:
    """跨回合校验工作区、会话、持久内容指纹与权限边界。"""
    usable: list[int] = []
    pending_verification: list[int] = []
    rejected: list[int] = []

    target_session = str(session_name or "").strip()
    target_ws = _norm_path(workspace)
    cur_perm = str(permission_mode or "").strip().lower()
    cur_rank = _PERMISSION_RANK.get(cur_perm, 1)

    for ref in refs or ():
        if str(ref.session_name or "").strip() != target_session:
            rejected.append(int(ref.msg_id))
            continue
        if target_ws and ref.workspace and _norm_path(ref.workspace) != target_ws:
            rejected.append(int(ref.msg_id))
            continue

        ref_perm = str(ref.permission_mode or "").strip().lower()
        if ref_perm and cur_perm and _PERMISSION_RANK.get(ref_perm, 4) > cur_rank:
            # 高权限模式下产生的证据不能在降权后继续当作当前已批准有效证据
            pending_verification.append(int(ref.msg_id))
            continue

        live_hash = visible_hashes.get(int(ref.msg_id))
        if (
            live_hash is None
            or not ref.content_hash
            or str(ref.content_hash) != str(live_hash)
            or int(ref.revision) != int(current_revision)
        ):
            pending_verification.append(int(ref.msg_id))
            continue

        usable.append(int(ref.msg_id))

    return {
        "usable_ids": tuple(usable),
        "pending_verification_ids": tuple(pending_verification),
        "rejected_ids": tuple(rejected),
    }


def _extract_session_meta(manager: Any, session_name: str) -> tuple[int, str, int]:
    """仅从现有 MemoryManager SQLite sessions 表读取摘要水位，不建第二套表。"""
    if manager is None or not hasattr(manager, "conn"):
        return 0, "", 0
    try:
        lock = getattr(manager, "_lock", None)
        if lock is not None:
            lock.acquire()
        cursor = manager.conn.cursor()
        cursor.execute(
            "SELECT id, workdir, memory_summary, summarized_until_msg_id FROM sessions WHERE session_name = ?",
            (session_name,),
        )
        row = cursor.fetchone()
        if not row:
            return 0, "", 0
        return int(row[0] or 0), str(row[2] or "").strip(), int(row[3] or 0)
    except Exception:
        return 0, "", 0
    finally:
        lock = getattr(manager, "_lock", None)
        if lock is not None:
            try:
                lock.release()
            except Exception:
                pass


def build_handoff_snapshot(
    manager: Any,
    session_name: str,
    *,
    workspace: str = "",
    permission_mode: str = "",
    plan_items: Sequence[Mapping[str, Any]] | None = None,
    current_revision: int = 0,
    evidence_refs: Sequence[EvidenceRef] = (),
) -> dict[str, Any]:
    """从现有 messages、计划状态和 session_summary_generations 重建轻量交接快照。"""
    _, memory_summary, summarized_until = _extract_session_meta(manager, session_name)

    gens: list[dict[str, Any]] = []
    try:
        rows, total = manager.get_summary_generation_index(session_name, limit=5)
        gens = list(rows or [])
    except Exception:
        gens = []

    raw_messages: list[dict[str, Any]] = []
    try:
        raw_messages = list(manager.get_history_with_ids(session_name) or [])
    except Exception:
        raw_messages = []

    visible_msgs = [
        m
        for m in raw_messages
        if int(m.get("_msg_id") or 0) > summarized_until
    ]
    visible_hashes = {
        int(m.get("_msg_id") or 0): _content_fingerprint(m.get("content", ""))
        for m in visible_msgs
        if int(m.get("_msg_id") or 0) > 0
    }
    visible_msg_ids = tuple(visible_hashes.keys())

    original_request = ""
    for m in visible_msgs:
        if m.get("role") != "user":
            continue
        raw_content = m.get("content")
        if isinstance(raw_content, list):
            parts = [
                str(part.get("text") or "").strip()
                for part in raw_content
                if isinstance(part, dict) and part.get("type") == "text"
            ]
            text = " ".join(p for p in parts if p).strip()
        else:
            text = str(raw_content or "").strip()
        if text:
            original_request = text[:240]
            break
    if not original_request and memory_summary:
        original_request = memory_summary[:240]

    pending_plan: list[str] = []
    completed_plan: list[str] = []
    if plan_items is None:
        try:
            from pathlib import Path
            from core.plan import PlanManager, get_plan_route

            _route_sess, route_dir = get_plan_route()
            storage_dir = route_dir
            if workspace and str(workspace).strip().upper() != "GLOBAL":
                ws_plan_dir = Path(str(workspace)) / ".ycode" / "plans"
                if ws_plan_dir.is_dir():
                    storage_dir = ws_plan_dir
            plan_items = PlanManager(
                session_id=session_name, storage_dir=storage_dir
            ).snapshot()
        except Exception:
            plan_items = ()
    for item in plan_items or ():
        subj = str(item.get("subject") or "").strip()
        if not subj:
            continue
        status = str(item.get("status") or "pending").strip().lower()
        if status == "completed":
            completed_plan.append(subj[:120])
        elif status in {"pending", "in_progress", "failed", "blocked"}:
            pending_plan.append(subj[:120])

    validation = validate_evidence_refs(
        evidence_refs,
        current_revision=current_revision,
        visible_hashes=visible_hashes,
        session_name=session_name,
        workspace=workspace,
        permission_mode=permission_mode,
    )

    has_summary_generation = bool(gens or summarized_until > 0 or memory_summary)
    return {
        "session_name": session_name,
        "workspace": workspace,
        "has_summary_generation": has_summary_generation,
        "summarized_until_msg_id": summarized_until,
        "summary_generations": tuple(int(g.get("gen") or 0) for g in gens),
        "original_request": neutralize_reserved_markers(original_request),
        "completed_plan_items": tuple(completed_plan[:8]),
        "pending_plan_items": tuple(pending_plan[:8]),
        "visible_msg_ids": visible_msg_ids,
        "usable_evidence_ids": validation["usable_ids"],
        "pending_verification_ids": validation["pending_verification_ids"],
        "current_revision": int(current_revision),
    }


def format_handoff_note(snapshot: Mapping[str, Any]) -> str:
    """格式化一次性有界交接摘要；缺失/版本不符的证据明确标为待核实。"""
    if not snapshot:
        return ""
    lines = [HANDOFF_CONTEXT_PREFIX]
    req = str(snapshot.get("original_request") or "").strip()
    if req:
        lines.append(f"- 原始需求：{neutralize_reserved_markers(req)}")
    pending = tuple(snapshot.get("pending_plan_items") or ())
    if pending:
        lines.append(f"- 未决计划项：{'; '.join(neutralize_reserved_markers(x) for x in pending)}")
    usable_ids = tuple(snapshot.get("usable_evidence_ids") or ())
    pending_ids = tuple(snapshot.get("pending_verification_ids") or ())
    if usable_ids:
        lines.append(f"- 已核验消息引用：{', '.join(f'#{i}' for i in usable_ids)}")
    if pending_ids or not usable_ids:
        detail = ", ".join(f"#{i}" for i in pending_ids) if pending_ids else "压缩前验证结果未见于当前可见证据"
        lines.append(f"- 待核实项（不可当作当前已通过）：{detail}")
    return "\n".join(lines)[:1200]


def build_handoff_note_for_session(
    manager: Any,
    session_name: str,
    *,
    workspace: str = "",
    permission_mode: str = "",
) -> str:
    """仅在已发生压缩或存在摘要代数时生成交接说明，避免普通短会话多余注入。"""
    if manager is None or not session_name:
        return ""
    snap = build_handoff_snapshot(
        manager,
        session_name,
        workspace=workspace,
        permission_mode=permission_mode,
    )
    if not snap.get("has_summary_generation"):
        return ""
    return format_handoff_note(snap)

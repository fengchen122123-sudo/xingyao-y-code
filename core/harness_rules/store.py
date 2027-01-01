"""规则库 SQLite 存储层。

设计要点：

* 数据库独立存放在 ``~/.xingyaocode/harness/rules.db``（尊重 ``config.YCODE_DIR``
  与数据目录环境变量覆盖），**不复用项目内的 ycode.db**，避免任何迁移风险与版本耦合。
* 模块导入与只读查询零副作用：库文件不存在时不建目录、不建库、不建表。
* 每次操作使用独立连接（``sqlite3.connect(path, timeout=5)``），``finally`` 中关闭，
  不跨线程共享连接对象；首次连接时开启 WAL 并做幂等 schema 迁移。
* 所有函数都被 try/except 包裹：异常只记 ``logger.debug``，返回安全默认值，绝不上浮。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sqlite3
import time
import uuid
from collections.abc import Iterable
from typing import Any

logger = logging.getLogger(__name__)

#: 相对用户主目录的数据库路径片段；实际路径由 :func:`db_path` 解析。
DB_RELATIVE_PATH: str = os.path.join(".xingyaocode", "harness", "rules.db")

#: 规则类型：gate 为阻断型约束，prompt 为提示型约束。
VALID_KINDS: tuple[str, ...] = ("gate", "prompt")

#: 规则生命周期状态：shadow（影子，仅记录不注入）/ active（已生效）/ retired（已废弃）。
VALID_STATES: tuple[str, ...] = ("shadow", "active", "retired")

#: ``must`` 字段（一句话约束）允许的最大字符数。
MAX_MUST_CHARS: int = 120

#: 连接超时秒数。
CONNECT_TIMEOUT_SECONDS: float = 5.0

#: 推荐启用门槛：同一指纹在至少 2 个不同会话中累计出现至少 2 次。
RECOMMEND_MIN_EVIDENCE: int = 2
RECOMMEND_MIN_SESSIONS: int = 2

#: 自动退役门槛：误报次数 >= 3 且误报率 > 0.4。
AUTO_RETIRE_MIN_FP: int = 3
AUTO_RETIRE_FP_RATIO: float = 0.4

#: 单条规则最多保留的去重来源会话数。
MAX_SOURCE_SESSIONS: int = 20

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS harness_rule(
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    scope TEXT NOT NULL,
    must TEXT NOT NULL,
    why TEXT NOT NULL,
    state TEXT NOT NULL,
    hit_count INTEGER DEFAULT 0,
    fp_count INTEGER DEFAULT 0,
    created_at REAL NOT NULL,
    activated_at REAL,
    retired_at REAL,
    source_session TEXT,
    source_turn TEXT,
    fingerprint TEXT,
    evidence_count INTEGER DEFAULT 1,
    source_sessions TEXT,
    last_seen_at REAL,
    last_hit_at REAL,
    retire_reason TEXT,
    neutral_count INTEGER DEFAULT 0
)
"""

#: 回合归因表：只存 ID / slug / 终态，绝不存对话正文、工具参数或结果。
_ATTRIBUTION_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS turn_attribution(
    turn_id TEXT PRIMARY KEY,
    rule_ids TEXT NOT NULL,
    lesson_slugs TEXT NOT NULL,
    outcome TEXT,
    undone INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
)
"""

_LESSON_FEEDBACK_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS lesson_feedback(
    slug TEXT PRIMARY KEY,
    helped INTEGER NOT NULL DEFAULT 0,
    hurt INTEGER NOT NULL DEFAULT 0,
    neutral INTEGER NOT NULL DEFAULT 0
)
"""

#: 回合终态 -> (规则计数列, 经验计数列)。
#: success 仅指「改动后检查通过」；没有验证证据的正常结束记 neutral，不算功劳。
_OUTCOME_COLUMNS: dict[str, tuple[str, str]] = {
    "success": ("hit_count", "helped"),
    "failed": ("fp_count", "hurt"),
    "neutral": ("neutral_count", "neutral"),
}

#: 归因表最多保留的回合数（更早的回合不再接受撤销反馈）。
MAX_ATTRIBUTED_TURNS: int = 2000

_MIGRATION_COLUMNS: tuple[tuple[str, str], ...] = (
    ("neutral_count", "INTEGER DEFAULT 0"),
    ("fingerprint", "TEXT"),
    ("evidence_count", "INTEGER DEFAULT 1"),
    ("source_sessions", "TEXT"),
    ("last_seen_at", "REAL"),
    ("last_hit_at", "REAL"),
    ("retire_reason", "TEXT"),
)

_COLUMNS: tuple[str, ...] = (
    "id",
    "kind",
    "scope",
    "must",
    "why",
    "state",
    "hit_count",
    "fp_count",
    "created_at",
    "activated_at",
    "retired_at",
    "source_session",
    "source_turn",
    "fingerprint",
    "evidence_count",
    "source_sessions",
    "last_seen_at",
    "last_hit_at",
    "retire_reason",
    "neutral_count",
)

_PUNCT_WS_RE = re.compile(r"[\s，。；：、！？,.!?;:\"'`“”‘’()（）\[\]【】{}]+")


def db_path() -> str:
    """返回规则库数据库文件的绝对路径（优先尊重 config.YCODE_DIR 与数据目录覆盖）。

    不创建任何目录或文件。
    """
    try:
        import config

        raw = getattr(config, "YCODE_DIR", "") or ""
        if raw and str(raw).strip():
            return os.path.join(str(raw).strip(), "harness", "rules.db")
    except Exception:
        pass
    from core.data_paths import get_data_dir_str

    return os.path.join(get_data_dir_str(), "harness", "rules.db")


def _ensure_schema(conn: sqlite3.Connection) -> None:
    """建表并幂等补齐新增列。"""
    conn.execute(_SCHEMA_SQL)
    existing = {
        str(row[1])
        for row in conn.execute("PRAGMA table_info(harness_rule)").fetchall()
    }
    for col_name, col_type in _MIGRATION_COLUMNS:
        if col_name not in existing:
            conn.execute(
                f"ALTER TABLE harness_rule ADD COLUMN {col_name} {col_type}"
            )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_harness_rule_fingerprint "
        "ON harness_rule(fingerprint)"
    )
    conn.execute(_ATTRIBUTION_SCHEMA_SQL)
    conn.execute(_LESSON_FEEDBACK_SCHEMA_SQL)


def _connect() -> sqlite3.Connection:
    """建立一次操作专属的连接，必要时创建目录与表结构。

    调用方负责在 ``finally`` 中关闭连接；不允许缓存或跨线程复用。
    """
    path = db_path()
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(path, timeout=CONNECT_TIMEOUT_SECONDS)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        _ensure_schema(conn)
        conn.commit()
    except Exception:  # pragma: no cover - 建表失败时关掉连接再上抛
        conn.close()
        raise
    return conn


def _text(value: Any) -> str:
    """把任意值安全地转成去除首尾空白的字符串，None 变空串。"""
    if value is None:
        return ""
    return str(value).strip()


def _normalize_scope(raw: Any) -> str:
    """归一化 scope：global 保留小写；路径统一正斜杠、去尾斜杠、转小写。"""
    text = _text(raw)
    if not text or text.lower() == "global":
        return "global"
    normalized = text.replace("\\", "/").lower()
    while "//" in normalized and not normalized.startswith("//"):
        normalized = normalized.replace("//", "/")
    return normalized.rstrip("/") or "global"


def _rule_fingerprint(kind: str, scope: str, must: str) -> str:
    """按 (kind, normalized_scope, 归一化 must) 计算稳定指纹（16 位 hex）。"""
    norm_kind = _text(kind).lower()
    norm_scope = _normalize_scope(scope)
    norm_must = _PUNCT_WS_RE.sub("", _text(must).lower())
    payload = f"{norm_kind}|{norm_scope}|{norm_must}"
    return hashlib.sha256(payload.encode("utf-8", "replace")).hexdigest()[:16]


def _has_directive(value: Any) -> bool:
    try:
        from core.memory_kairos import _contains_memory_directive

        return bool(_contains_memory_directive(value))
    except Exception:
        return False


def _parse_source_sessions(raw_sessions: Any, fallback_session: Any = None) -> list[str]:
    sessions: list[str] = []
    if isinstance(raw_sessions, str) and raw_sessions.strip():
        try:
            loaded = json.loads(raw_sessions)
            if isinstance(loaded, list):
                for item in loaded:
                    text = _text(item)
                    if text and text not in sessions:
                        sessions.append(text)
        except Exception:
            pass
    elif isinstance(raw_sessions, (list, tuple)):
        for item in raw_sessions:
            text = _text(item)
            if text and text not in sessions:
                sessions.append(text)
    fallback = _text(fallback_session)
    if fallback and fallback not in sessions:
        sessions.append(fallback)
    if len(sessions) > MAX_SOURCE_SESSIONS:
        sessions = sessions[-MAX_SOURCE_SESSIONS:]
    return sessions


def _row_to_dict(row: sqlite3.Row | tuple[Any, ...]) -> dict[str, Any]:
    """把一行结果转成字段名字典，并附带派生字段 distinct_sessions 与 recommended。"""
    keys = set(row.keys()) if isinstance(row, sqlite3.Row) else set()
    data: dict[str, Any] = {}
    for key in _COLUMNS:
        data[key] = row[key] if (not keys or key in keys) else None
    sessions = _parse_source_sessions(data.get("source_sessions"), data.get("source_session"))
    evidence = data.get("evidence_count")
    try:
        evidence_count = max(1, int(evidence)) if evidence is not None else 1
    except (TypeError, ValueError):
        evidence_count = 1
    data["evidence_count"] = evidence_count
    data["source_sessions"] = json.dumps(sessions, ensure_ascii=False)
    data["distinct_sessions"] = len(sessions)
    data["hit_count"] = int(data.get("hit_count") or 0)
    data["fp_count"] = int(data.get("fp_count") or 0)
    data["neutral_count"] = int(data.get("neutral_count") or 0)
    data["recommended"] = bool(
        data.get("state") == "shadow"
        and evidence_count >= RECOMMEND_MIN_EVIDENCE
        and len(sessions) >= RECOMMEND_MIN_SESSIONS
    )
    return data


def _validate(rule: dict) -> dict[str, str] | None:
    """校验候选规则，返回归一化后的必需字段；不合法或含注入返回 None。"""
    if not isinstance(rule, dict):
        return None
    kind = _text(rule.get("kind"))
    if kind not in VALID_KINDS:
        return None
    must = _text(rule.get("must"))
    if not must or len(must) > MAX_MUST_CHARS:
        return None
    why = _text(rule.get("why"))
    if not why:
        return None
    if _has_directive(must) or _has_directive(why):
        return None
    scope = _normalize_scope(rule.get("scope"))
    return {
        "kind": kind,
        "scope": scope,
        "must": must,
        "why": why,
    }


def add_proposal(rule: dict) -> str | None:
    """写入一条 state=shadow 的规则提案（同指纹去重聚合），返回规则 id 或 None。

    - 已存在 ``state='retired'`` 的同指纹规则：不复活、不重复插入，返回 None；
    - 已存在 ``state in ('shadow', 'active')`` 的同指纹规则：累加 evidence_count、
      合并去重 source_sessions、更新 last_seen_at，返回原规则 id；
    - 否则插入新 ``shadow`` 规则。
    """
    conn: sqlite3.Connection | None = None
    try:
        fields = _validate(rule)
        if fields is None:
            logger.debug("harness rule rejected by validation: %r", rule)
            return None
        source_session = _text(rule.get("source_session")) or None
        source_turn = _text(rule.get("source_turn")) or None
        fingerprint = _rule_fingerprint(fields["kind"], fields["scope"], fields["must"])
        now = time.time()

        conn = _connect()
        conn.row_factory = sqlite3.Row
        existing_rows = conn.execute(
            "SELECT * FROM harness_rule WHERE fingerprint = ? ORDER BY created_at DESC",
            (fingerprint,),
        ).fetchall()
        # 兼容升级前的旧行（fingerprint 为 NULL）：按内存指纹比对补齐
        if not existing_rows:
            legacy_rows = conn.execute(
                "SELECT * FROM harness_rule WHERE fingerprint IS NULL"
            ).fetchall()
            for row in legacy_rows:
                row_fp = _rule_fingerprint(row["kind"], row["scope"], row["must"])
                if row_fp == fingerprint:
                    conn.execute(
                        "UPDATE harness_rule SET fingerprint = ? WHERE id = ?",
                        (fingerprint, row["id"]),
                    )
                    existing_rows.append(row)
                    break

        if existing_rows:
            # 优先识别已退役的同指纹规则（不复活），否则聚合到 shadow/active
            live_row = next(
                (r for r in existing_rows if str(r["state"]) in ("shadow", "active")),
                None,
            )
            if live_row is None:
                # 全是 retired
                conn.commit()
                return None
            sessions = _parse_source_sessions(
                live_row["source_sessions"], live_row["source_session"]
            )
            if source_session and source_session not in sessions:
                sessions.append(source_session)
                if len(sessions) > MAX_SOURCE_SESSIONS:
                    sessions = sessions[-MAX_SOURCE_SESSIONS:]
            conn.execute(
                """
                UPDATE harness_rule
                   SET fingerprint = ?,
                       evidence_count = COALESCE(evidence_count, 1) + 1,
                       source_sessions = ?,
                       last_seen_at = ?,
                       source_session = COALESCE(source_session, ?)
                 WHERE id = ?
                """,
                (
                    fingerprint,
                    json.dumps(sessions, ensure_ascii=False),
                    now,
                    source_session,
                    live_row["id"],
                ),
            )
            conn.commit()
            return str(live_row["id"])

        rule_id = uuid.uuid4().hex[:12]
        sessions = [source_session] if source_session else []
        conn.execute(
            """
            INSERT INTO harness_rule(
                id, kind, scope, must, why, state,
                hit_count, fp_count, created_at, activated_at, retired_at,
                source_session, source_turn,
                fingerprint, evidence_count, source_sessions,
                last_seen_at, last_hit_at, retire_reason
            ) VALUES (?, ?, ?, ?, ?, 'shadow', 0, 0, ?, NULL, NULL, ?, ?, ?, 1, ?, ?, NULL, NULL)
            """,
            (
                rule_id,
                fields["kind"],
                fields["scope"],
                fields["must"],
                fields["why"],
                now,
                source_session,
                source_turn,
                fingerprint,
                json.dumps(sessions, ensure_ascii=False),
                now,
            ),
        )
        conn.commit()
        return rule_id
    except Exception as exc:  # noqa: BLE001 - 契约要求永不上浮
        logger.debug("harness rule add_proposal failed: %s", exc)
        return None
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass


def list_rules(state: str | None = None) -> list[dict]:
    """按 created_at 倒序返回规则字典列表；库不存在或非法 state 时返回空列表（零副作用）。"""
    conn: sqlite3.Connection | None = None
    try:
        if state is not None and state not in VALID_STATES:
            return []
        if not os.path.exists(db_path()):
            return []
        conn = _connect()
        conn.row_factory = sqlite3.Row
        if state is None:
            cursor = conn.execute(
                "SELECT * FROM harness_rule ORDER BY created_at DESC, id ASC"
            )
        else:
            cursor = conn.execute(
                "SELECT * FROM harness_rule WHERE state = ? "
                "ORDER BY created_at DESC, id ASC",
                (state,),
            )
        return [_row_to_dict(row) for row in cursor.fetchall()]
    except Exception as exc:  # noqa: BLE001 - 契约要求永不上浮
        logger.debug("harness rule list_rules failed: %s", exc)
        return []
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass


def update_rule_state(
    rule_id: str,
    state: str,
    *,
    retire_reason: str | None = None,
) -> bool:
    """迁移一条规则的状态，成功返回 True；非法状态、库不存在或目标不存在返回 False。"""
    conn: sqlite3.Connection | None = None
    try:
        if state not in VALID_STATES:
            return False
        target = _text(rule_id)
        if not target or not os.path.exists(db_path()):
            return False
        conn = _connect()
        now = time.time()
        activated_at = now if state == "active" else None
        retired_at = now if state == "retired" else None
        reason_value = _text(retire_reason) or None if state == "retired" else None
        cursor = conn.execute(
            """
            UPDATE harness_rule
               SET state = ?,
                   activated_at = COALESCE(?, activated_at),
                   retired_at = COALESCE(?, retired_at),
                   retire_reason = CASE WHEN ? = 'retired' THEN COALESCE(?, retire_reason) ELSE NULL END
             WHERE id = ?
            """,
            (state, activated_at, retired_at, state, reason_value, target),
        )
        conn.commit()
        return cursor.rowcount > 0
    except Exception as exc:  # noqa: BLE001 - 契约要求永不上浮
        logger.debug("harness rule update_rule_state failed: %s", exc)
        return False
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass


def delete_rule(rule_id: str) -> bool:
    """按 id 删除单条规则；库不存在或目标不存在返回 False。"""
    conn: sqlite3.Connection | None = None
    try:
        target = _text(rule_id)
        if not target or not os.path.exists(db_path()):
            return False
        conn = _connect()
        cursor = conn.execute("DELETE FROM harness_rule WHERE id = ?", (target,))
        conn.commit()
        return cursor.rowcount > 0
    except Exception as exc:  # noqa: BLE001 - 契约要求永不上浮
        logger.debug("harness rule delete_rule failed: %s", exc)
        return False
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass


def count_rules(state: str | None = None) -> int:
    """统计规则条数；库不存在、异常或非法 state 返回 0（零副作用）。"""
    conn: sqlite3.Connection | None = None
    try:
        if state is not None and state not in VALID_STATES:
            return 0
        if not os.path.exists(db_path()):
            return 0
        conn = _connect()
        if state is None:
            cursor = conn.execute("SELECT COUNT(1) FROM harness_rule")
        else:
            cursor = conn.execute(
                "SELECT COUNT(1) FROM harness_rule WHERE state = ?", (state,)
            )
        row = cursor.fetchone()
        return int(row[0]) if row else 0
    except Exception as exc:  # noqa: BLE001 - 契约要求永不上浮
        logger.debug("harness rule count_rules failed: %s", exc)
        return 0
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass


def bump_hit(rule_id: str, false_positive: bool = False) -> None:
    """累加一条规则的命中次数或误报次数；库不存在或失败时静默。"""
    conn: sqlite3.Connection | None = None
    try:
        target = _text(rule_id)
        if not target or not os.path.exists(db_path()):
            return
        conn = _connect()
        if false_positive:
            conn.execute(
                "UPDATE harness_rule SET fp_count = COALESCE(fp_count, 0) + 1 WHERE id = ?",
                (target,),
            )
        else:
            conn.execute(
                "UPDATE harness_rule SET hit_count = COALESCE(hit_count, 0) + 1, last_hit_at = ? WHERE id = ?",
                (time.time(), target),
            )
        conn.commit()
    except Exception as exc:  # noqa: BLE001 - 契约要求永不上浮
        logger.debug("harness rule bump_hit failed: %s", exc)
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass


def _is_harmful(helped: int, hurt: int, neutral: int) -> bool:
    """负反馈是否达到退役门槛；中性回合计入分母，避免少量撤销误杀常驻规则。"""
    total = max(helped + hurt + neutral, 1)
    return hurt >= AUTO_RETIRE_MIN_FP and (hurt / total) > AUTO_RETIRE_FP_RATIO


def _bump_attributed(
    conn: sqlite3.Connection,
    rule_ids: list[str],
    lesson_slugs: list[str],
    outcome: str,
    delta: int,
) -> None:
    """在调用方事务内，把一个回合的终态加到（或撤出）规则与经验计数。"""
    rule_column, lesson_column = _OUTCOME_COLUMNS[outcome]
    for rule_id in rule_ids:
        conn.execute(
            f"UPDATE harness_rule SET {rule_column} = "
            f"MAX(COALESCE({rule_column}, 0) + ?, 0) WHERE id = ?",
            (delta, rule_id),
        )
        if outcome == "success" and delta > 0:
            conn.execute(
                "UPDATE harness_rule SET last_hit_at = ? WHERE id = ?",
                (time.time(), rule_id),
            )
    for slug in lesson_slugs:
        conn.execute("INSERT OR IGNORE INTO lesson_feedback(slug) VALUES (?)", (slug,))
        conn.execute(
            f"UPDATE lesson_feedback SET {lesson_column} = "
            f"MAX({lesson_column} + ?, 0) WHERE slug = ?",
            (delta, slug),
        )


def record_attribution(
    turn_id: str, rule_ids: Iterable[str] = (), lesson_slugs: Iterable[str] = ()
) -> bool:
    """落盘登记某回合实际注入的规则与经验；两者皆空时零副作用。"""
    target = _text(turn_id)
    rules = list(dict.fromkeys(_text(x) for x in (rule_ids or ()) if _text(x)))
    slugs = list(dict.fromkeys(_text(x) for x in (lesson_slugs or ()) if _text(x)))
    if not target or not (rules or slugs):
        return False
    conn: sqlite3.Connection | None = None
    try:
        conn = _connect()
        # 同一回合续跑会重复登记：保留首次记录，避免已结算的终态被清掉后重复计数
        conn.execute(
            "INSERT OR IGNORE INTO turn_attribution"
            "(turn_id, rule_ids, lesson_slugs, created_at) VALUES (?, ?, ?, ?)",
            (target, json.dumps(rules), json.dumps(slugs), time.time()),
        )
        conn.execute(
            "DELETE FROM turn_attribution WHERE rowid NOT IN "
            "(SELECT rowid FROM turn_attribution ORDER BY created_at DESC, rowid DESC LIMIT ?)",
            (MAX_ATTRIBUTED_TURNS,),
        )
        conn.commit()
        return True
    except Exception as exc:  # noqa: BLE001 - 契约要求永不上浮
        logger.warning("RSI 回合归因写库失败：%s", exc)
        return False
    finally:
        if conn is not None:
            conn.close()


def settle_attribution(turn_id: str, outcome: str | None = None, *, undone: bool = False) -> list[str]:
    """结算一个回合，返回本次受到负反馈的规则 ID。

    - 终态结算每回合只生效一次；
    - 撤销会把已记的 success / neutral 改判为 failed，而不是两头都计；
    - 已是 failed 的回合再撤销不重复扣分；撤销后到达的终态不再计数。
    """
    target = _text(turn_id)
    if not target or (not undone and outcome not in _OUTCOME_COLUMNS):
        return []
    conn: sqlite3.Connection | None = None
    try:
        if not os.path.exists(db_path()):
            return []
        conn = _connect()
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT rule_ids, lesson_slugs, outcome, undone FROM turn_attribution WHERE turn_id = ?",
            (target,),
        ).fetchone()
        if row is None:
            return []
        rules, slugs = json.loads(row[0]), json.loads(row[1])
        previous, already_undone = row[2], bool(row[3])
        if already_undone or (not undone and previous):
            return []
        final = "failed" if undone else str(outcome)
        if previous != final:
            if previous:
                _bump_attributed(conn, rules, slugs, previous, -1)
            _bump_attributed(conn, rules, slugs, final, 1)
        conn.execute(
            "UPDATE turn_attribution SET outcome = ?, undone = ? WHERE turn_id = ?",
            (final, int(undone), target),
        )
        conn.commit()
        return rules if final == "failed" and previous != final else []
    except Exception as exc:  # noqa: BLE001 - 契约要求永不上浮
        logger.warning("RSI 回合结算写库失败：%s", exc)
        return []
    finally:
        if conn is not None:
            conn.close()


def lesson_feedback() -> dict[str, dict[str, int]]:
    """返回 ``slug -> {helped, hurt, neutral, harmful}``；库不存在时为空（零副作用）。"""
    conn: sqlite3.Connection | None = None
    try:
        if not os.path.exists(db_path()):
            return {}
        conn = _connect()
        return {
            str(slug): {
                "helped": helped,
                "hurt": hurt,
                "neutral": neutral,
                "harmful": _is_harmful(helped, hurt, neutral),
            }
            for slug, helped, hurt, neutral in conn.execute(
                "SELECT slug, helped, hurt, neutral FROM lesson_feedback"
            )
        }
    except Exception as exc:  # noqa: BLE001 - 契约要求永不上浮
        logger.warning("读取经验效果计数失败：%s", exc)
        return {}
    finally:
        if conn is not None:
            conn.close()


def _delete_all(table: str) -> None:
    conn: sqlite3.Connection | None = None
    try:
        if not os.path.exists(db_path()):
            return
        conn = _connect()
        conn.execute(f"DELETE FROM {table}")
        conn.commit()
    except Exception as exc:  # noqa: BLE001 - 契约要求永不上浮
        logger.debug("clear %s failed: %s", table, exc)
    finally:
        if conn is not None:
            conn.close()


def clear_lesson_feedback() -> None:
    """清空经验效果计数（随 lessons 重置一起调用）。"""
    _delete_all("lesson_feedback")


def clear_attribution() -> None:
    """清空回合归因记录（规则与经验的累计计数不受影响）。"""
    _delete_all("turn_attribution")


def evaluate_auto_retire(rule_id: str | None = None) -> list[dict]:
    """检查 active 规则误报率，达标则自动退役并返回被退役规则列表。

    库不存在时直接返回 ``[]``（零副作用）。
    """
    conn: sqlite3.Connection | None = None
    try:
        if not os.path.exists(db_path()):
            return []
        conn = _connect()
        conn.row_factory = sqlite3.Row
        if rule_id is not None:
            target = _text(rule_id)
            if not target:
                return []
            rows = conn.execute(
                "SELECT * FROM harness_rule WHERE id = ? AND state = 'active'",
                (target,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM harness_rule WHERE state = 'active'"
            ).fetchall()

        retired: list[dict] = []
        now = time.time()
        for row in rows:
            hits = int(row["hit_count"] or 0)
            fps = int(row["fp_count"] or 0)
            if _is_harmful(hits, fps, int(row["neutral_count"] or 0)):
                conn.execute(
                    """
                    UPDATE harness_rule
                       SET state = 'retired',
                           retired_at = ?,
                           retire_reason = 'auto_fp_threshold'
                     WHERE id = ? AND state = 'active'
                    """,
                    (now, row["id"]),
                )
                item = _row_to_dict(row)
                item["state"] = "retired"
                item["retired_at"] = now
                item["retire_reason"] = "auto_fp_threshold"
                retired.append(item)
        if retired:
            conn.commit()
        return retired
    except Exception as exc:  # noqa: BLE001 - 契约要求永不上浮
        logger.debug("harness rule evaluate_auto_retire failed: %s", exc)
        return []
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass

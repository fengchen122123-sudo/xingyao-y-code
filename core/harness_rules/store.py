"""规则库 SQLite 存储层。

设计要点：

* 数据库独立存放在 ``~/.ycode/harness/rules.db``，**不复用项目内的 ycode.db**，
  避免任何迁移风险与版本耦合。
* 模块导入时零副作用：不建目录、不建库、不建表；只有真正调用函数时才初始化。
* 每次操作使用独立连接（``sqlite3.connect(path, timeout=5)``），``finally`` 中关闭，
  不跨线程共享连接对象；首次连接时开启 WAL。
* 所有函数都被 try/except 包裹：异常只记 ``logger.debug``，返回安全默认值，绝不上浮。

本模块当前不接任何调用点（第二阶段才启用），只提供能力。
"""

from __future__ import annotations

import logging
import os
import sqlite3
import time
import uuid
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
    source_turn TEXT
)
"""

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
)


def db_path() -> str:
    """返回规则库数据库文件的绝对路径（尊重数据目录覆盖）。不创建任何东西。"""
    from core.data_paths import get_data_dir_str

    return os.path.join(get_data_dir_str(), "harness", "rules.db")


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
        conn.execute(_SCHEMA_SQL)
        conn.commit()
    except Exception:  # pragma: no cover - 建表失败时关掉连接再上抛
        conn.close()
        raise
    return conn


def _row_to_dict(row: sqlite3.Row | tuple[Any, ...]) -> dict[str, Any]:
    """把一行结果转成字段名字典（连接已设置 row_factory 时直接映射）。"""
    return {key: row[key] for key in _COLUMNS}


def _text(value: Any) -> str:
    """把任意值安全地转成去除首尾空白的字符串，None 变空串。"""
    if value is None:
        return ""
    return str(value).strip()


def _validate(rule: dict) -> dict[str, str] | None:
    """校验候选规则，返回归一化后的必需字段；不合法返回 None。"""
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
    return {
        "kind": kind,
        "scope": _text(rule.get("scope")) or "global",
        "must": must,
        "why": why,
    }


def add_proposal(rule: dict) -> str | None:
    """写入一条 state=shadow 的规则提案，成功返回规则 id，失败返回 None。

    规则 id 由 ``uuid4().hex`` 前 12 位构成。入库前校验 ``kind`` 必须是
    gate/prompt、``must`` 非空且不超过 120 字、``why`` 非空；任何异常都只记
    debug 日志并返回 None，绝不上浮。
    """
    conn: sqlite3.Connection | None = None
    try:
        fields = _validate(rule)
        if fields is None:
            logger.debug("harness rule rejected by validation: %r", rule)
            return None
        rule_id = uuid.uuid4().hex[:12]
        created_at = time.time()
        conn = _connect()
        conn.execute(
            """
            INSERT INTO harness_rule(
                id, kind, scope, must, why, state,
                hit_count, fp_count, created_at, activated_at, retired_at,
                source_session, source_turn
            ) VALUES (?, ?, ?, ?, ?, 'shadow', 0, 0, ?, NULL, NULL, ?, ?)
            """,
            (
                rule_id,
                fields["kind"],
                fields["scope"],
                fields["must"],
                fields["why"],
                created_at,
                _text(rule.get("source_session")) or None,
                _text(rule.get("source_turn")) or None,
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
    """按 created_at 倒序返回规则字典列表；state 为 None 时返回全部。

    非法 state 视为查询无结果（返回空列表），不抛异常。
    """
    conn: sqlite3.Connection | None = None
    try:
        if state is not None and state not in VALID_STATES:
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


def update_rule_state(rule_id: str, state: str) -> bool:
    """迁移一条规则的状态，成功返回 True；非法状态或目标不存在返回 False。

    切换到 active 时写入 activated_at，切换到 retired 时写入 retired_at。
    """
    conn: sqlite3.Connection | None = None
    try:
        if state not in VALID_STATES:
            return False
        target = _text(rule_id)
        if not target:
            return False
        conn = _connect()
        now = time.time()
        activated_at = now if state == "active" else None
        retired_at = now if state == "retired" else None
        cursor = conn.execute(
            """
            UPDATE harness_rule
               SET state = ?,
                   activated_at = COALESCE(?, activated_at),
                   retired_at = COALESCE(?, retired_at)
             WHERE id = ?
            """,
            (state, activated_at, retired_at, target),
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


def count_rules(state: str | None = None) -> int:
    """统计规则条数；state 为 None 时统计全部。异常或非法 state 返回 0。"""
    conn: sqlite3.Connection | None = None
    try:
        if state is not None and state not in VALID_STATES:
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
    """累加一条规则的命中次数或误报次数；失败静默（只记 debug）。"""
    conn: sqlite3.Connection | None = None
    try:
        target = _text(rule_id)
        if not target:
            return
        column = "fp_count" if false_positive else "hit_count"
        conn = _connect()
        conn.execute(
            f"UPDATE harness_rule SET {column} = COALESCE({column}, 0) + 1 WHERE id = ?",
            (target,),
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

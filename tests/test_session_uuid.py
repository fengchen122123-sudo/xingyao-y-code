"""会话 UUID（sessions.session_uuid）功能回归测试。

覆盖三层：
1) core/memory.py：新建库建列、旧库 ALTER 补列 + 回填（幂等）、三处 INSERT 兜底写
   uuid4、get_all_sessions 的 "uid" 键、get_session_uuid /
   resolve_session_name_by_uuid 的大小写与空白容错。
2) core/tools.py：read_session / search_sessions 接受完整 UUID 并反查会话名，
   未知 UUID 返回友好错误文本而不抛异常；list_sessions 每项带 session_uuid。
"""

import json
import sqlite3
import uuid

import pytest

import core.app_context as app_context
import core.tools as tools
from core.memory import MemoryManager

# 会话 UUID 的正则形态：36 位标准 uuid4 文本（8-4-4-4-12）
_UUID_LEN = 36


def _assert_is_uuid_text(value):
    assert isinstance(value, str)
    assert len(value) == _UUID_LEN, f"UUID 长度应为 36，实际 {value!r}"
    # uuid.UUID() 可解析即证明是合法 UUID 文本
    parsed = uuid.UUID(value)
    assert str(parsed) == value.lower()


@pytest.fixture
def manager(tmp_path):
    """临时库隔离的 MemoryManager，并把它挂到 app_context 供 tools.* 使用。"""
    m = MemoryManager(str(tmp_path / "session_uuid.db"))
    prev_ctx = app_context.get()
    prev_manager = app_context.get_manager()
    prev_session = app_context.get_current_session()
    app_context.register(None)
    app_context.set_manager(m)
    app_context.set_current_session("")
    try:
        yield m
    finally:
        app_context.set_current_session(prev_session)
        app_context.set_manager(prev_manager)
        app_context.register(prev_ctx)
        m.close()


# --------------------------------------------------------------------------
# A. 数据库层
# --------------------------------------------------------------------------

def test_create_tables_adds_session_uuid_column(tmp_path):
    manager = MemoryManager(str(tmp_path / "fresh.db"))
    try:
        columns = {
            row[1] for row in manager.conn.execute("PRAGMA table_info(sessions)").fetchall()
        }
    finally:
        manager.close()

    assert "session_uuid" in columns


def test_legacy_db_gets_column_and_backfill(tmp_path):
    db_path = tmp_path / "legacy.db"

    # 手搓一个只有旧列的 sessions 表，模拟升级前的存量库
    conn = sqlite3.connect(db_path)
    conn.execute(
        """
        CREATE TABLE sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_name TEXT UNIQUE,
            memory_summary TEXT,
            summarized_until_msg_id INTEGER,
            archived_at TEXT
        )
        """
    )
    conn.execute(
        "INSERT INTO sessions (session_name, memory_summary) VALUES (?, ?)",
        ("legacy-one", "旧摘要一"),
    )
    conn.execute(
        "INSERT INTO sessions (session_name, memory_summary) VALUES (?, ?)",
        ("legacy-two", "旧摘要二"),
    )
    conn.commit()
    conn.close()

    manager = MemoryManager(str(db_path))
    try:
        columns = {
            row[1] for row in manager.conn.execute("PRAGMA table_info(sessions)").fetchall()
        }
        assert "session_uuid" in columns, "旧库打开后应通过 ALTER TABLE 补上 session_uuid 列"

        rows = manager.conn.execute(
            "SELECT session_name, session_uuid FROM sessions ORDER BY id"
        ).fetchall()
        assert [row[0] for row in rows] == ["legacy-one", "legacy-two"]
        first_pass = {}
        for name, uid in rows:
            assert uid, f"存量会话 {name} 的 session_uuid 应被回填，不能为 NULL/空"
            _assert_is_uuid_text(uid)
            first_pass[name] = uid
        assert len(set(first_pass.values())) == 2, "每行应各自生成独立 UUID，不能复用同一个"
    finally:
        manager.close()

    # 二次打开：已有值一律不覆盖（幂等）
    reopened = MemoryManager(str(db_path))
    try:
        second_pass = dict(
            reopened.conn.execute(
                "SELECT session_name, session_uuid FROM sessions"
            ).fetchall()
        )
        assert second_pass == first_pass, "重复打开不能改写已回填的 UUID"
        assert reopened.get_session_uuid("legacy-one") == first_pass["legacy-one"]
    finally:
        reopened.close()


def test_ensure_session_generates_uuid(manager):
    assert manager.ensure_session("ensure-me") is True

    uid = manager.get_session_uuid("ensure-me")
    _assert_is_uuid_text(uid)

    # 重复 ensure_session 不改变 UUID
    manager.ensure_session("ensure-me")
    assert manager.get_session_uuid("ensure-me") == uid


def test_create_session_explicit_generates_uuid(manager):
    manager.create_session_explicit("explicit-me", workdir="GLOBAL", source="GUI")

    uid = manager.get_session_uuid("explicit-me")
    _assert_is_uuid_text(uid)

    # 再次显式建同名会话（INSERT OR IGNORE）同样不改变 UUID
    manager.create_session_explicit("explicit-me", workdir="GLOBAL", source="GUI")
    assert manager.get_session_uuid("explicit-me") == uid


def test_get_all_sessions_returns_uid(manager):
    manager.create_session_explicit("list-a", workdir="GLOBAL", source="GUI")
    manager.add_message("list-a", "user", "列表里的第一条")

    sessions = manager.get_all_sessions(include_empty=True)
    assert sessions, "至少应返回刚建的会话"

    for item in sessions:
        assert "uid" in item, "get_all_sessions 返回字典应新增 uid 键"
        assert item["uid"], "uid 不能为空"
        _assert_is_uuid_text(item["uid"])
        # 整数主键字段必须仍然存在（uid 是新增键，不是替换 id）
        assert "id" in item
        assert isinstance(item["id"], int)


def test_resolve_session_name_by_uuid(manager):
    manager.create_session_explicit("resolve-me", workdir="GLOBAL", source="GUI")
    uid = manager.get_session_uuid("resolve-me")
    _assert_is_uuid_text(uid)

    # 正查
    assert manager.resolve_session_name_by_uuid(uid) == "resolve-me"
    # 大写输入容错
    assert manager.resolve_session_name_by_uuid(uid.upper()) == "resolve-me"
    # 首尾空白容错
    assert manager.resolve_session_name_by_uuid(f"  {uid}\n") == "resolve-me"
    # 未知 uuid
    assert manager.resolve_session_name_by_uuid(str(uuid.uuid4())) is None
    # 空字符串
    assert manager.resolve_session_name_by_uuid("") is None
    assert manager.resolve_session_name_by_uuid(None) is None


def test_read_session_by_uuid(manager):
    manager.create_session_explicit("conv-alpha", workdir="GLOBAL", source="GUI")
    manager.create_session_explicit("conv-beta", workdir="GLOBAL", source="GUI")
    manager.add_message("conv-alpha", "user", "蓝鲸计划的排期是下周三")
    manager.add_message("conv-beta", "user", "赤狐任务的负责人还没定")

    alpha_uuid = manager.get_session_uuid("conv-alpha")
    _assert_is_uuid_text(alpha_uuid)

    raw = tools.read_session(target=alpha_uuid)
    payload = json.loads(raw)
    assert payload.get("ok") is True, raw
    assert payload["session_name"] == "conv-alpha"

    body = json.dumps(payload, ensure_ascii=False)
    assert "蓝鲸计划" in body, "按 UUID 读取应拿到 conv-alpha 的独有内容"
    assert "赤狐任务" not in body, "不能串到 conv-beta 的内容"


def test_search_sessions_by_uuid(manager):
    manager.create_session_explicit("search-alpha", workdir="GLOBAL", source="GUI")
    manager.create_session_explicit("search-beta", workdir="GLOBAL", source="GUI")
    manager.add_message("search-alpha", "user", "蓝鲸计划的排期是下周三")
    manager.add_message("search-beta", "user", "赤狐任务的负责人还没定")

    alpha_uuid = manager.get_session_uuid("search-alpha")
    _assert_is_uuid_text(alpha_uuid)

    # 限定到该会话
    scoped = tools.search_sessions("蓝鲸计划", session=alpha_uuid)
    assert "限定会话" in scoped, scoped
    assert "蓝鲸计划" in scoped
    assert "赤狐任务" not in scoped

    # 另一个会话里没有该关键词 → 用 beta 的 UUID 限定后不命中
    beta_uuid = manager.get_session_uuid("search-beta")
    not_hit = tools.search_sessions("蓝鲸计划", session=beta_uuid)
    assert "未找到匹配消息" in not_hit, not_hit

    # session 传空 → 跨全部会话检索
    cross = tools.search_sessions("蓝鲸计划", session="")
    assert "跨全部会话" in cross, cross
    assert "蓝鲸计划" in cross


def test_unknown_uuid_returns_friendly_error(manager):
    manager.create_session_explicit("known-session", workdir="GLOBAL", source="GUI")
    manager.add_message("known-session", "user", "随便一条消息")
    missing_uuid = str(uuid.uuid4())

    read_out = tools.read_session(target=missing_uuid)
    assert isinstance(read_out, str)
    assert "没有找到 UUID" in read_out, read_out

    search_out = tools.search_sessions("随便", session=missing_uuid)
    assert isinstance(search_out, str)
    assert "没有找到 UUID" in search_out, search_out


def test_list_sessions_includes_uuid(manager):
    manager.create_session_explicit("listed-session", workdir="GLOBAL", source="GUI")
    manager.add_message("listed-session", "user", "让这个会话非空以便出现在列表里")

    payload = json.loads(tools.list_sessions())
    assert payload["count"] >= 1
    assert payload["results"], payload

    for row in payload["results"]:
        assert "session_uuid" in row, f"list_sessions 结果项缺少 session_uuid：{row}"
        assert row["session_uuid"], f"session_uuid 不能为空：{row}"
        _assert_is_uuid_text(row["session_uuid"])


# --------------------------------------------------------------------------
# B. 兜底路径与稳定性
# --------------------------------------------------------------------------

def test_add_messages_fallback_creates_uuid(manager):
    """不预建会话直接写消息（走 add_messages 的兜底 INSERT）也必须拿到 UUID。"""
    manager.add_message("raw-fallback", "user", "没有预先创建会话")
    uid = manager.get_session_uuid("raw-fallback")
    _assert_is_uuid_text(uid)
    assert manager.resolve_session_name_by_uuid(uid) == "raw-fallback"


def test_rename_keeps_uuid(manager):
    """UUID 挂在 sessions 行上，改名不迁移也不应改变它。"""
    manager.create_session_explicit("before-rename", workdir="GLOBAL", source="GUI")
    uid_before = manager.get_session_uuid("before-rename")
    _assert_is_uuid_text(uid_before)

    manager.rename_session("before-rename", "after-rename")

    assert manager.get_session_uuid("after-rename") == uid_before
    assert manager.resolve_session_name_by_uuid(uid_before) == "after-rename"


def test_null_uuid_rows_backfilled_on_open(tmp_path):
    """绕过 INSERT 建出的 NULL 行，在下次打开库时也必须被补上 UUID。"""
    db_path = str(tmp_path / "null_uuid.db")
    first = MemoryManager(db_path)
    first.create_session_explicit("with-uuid", workdir="GLOBAL", source="GUI")
    existing_uuid = first.get_session_uuid("with-uuid")
    first.close()

    # 模拟外部脚本直连 sqlite 插入一行（不带 session_uuid）
    conn = sqlite3.connect(db_path)
    conn.execute(
        "INSERT INTO sessions (session_name, workdir, created_at, updated_at, source) "
        "VALUES (?, ?, ?, ?, ?)",
        ("external-row", "GLOBAL", "2026-01-01 00:00:00", "2026-01-01 00:00:00", "GUI"),
    )
    conn.commit()
    conn.close()

    second = MemoryManager(db_path)
    try:
        filled = second.get_session_uuid("external-row")
        _assert_is_uuid_text(filled)
        # 已有值不能被覆盖
        assert second.get_session_uuid("with-uuid") == existing_uuid
    finally:
        second.close()


def test_read_session_by_id_tool(manager):
    """read_session_by_id 只接受完整 UUID，并能读到目标会话内容。"""
    manager.create_session_explicit("by-id-alpha", workdir="GLOBAL", source="GUI")
    manager.create_session_explicit("by-id-beta", workdir="GLOBAL", source="GUI")
    manager.add_message("by-id-alpha", "user", "蓝鲸计划启动了")
    manager.add_message("by-id-beta", "user", "赤狐任务开始了")

    alpha_uuid = manager.get_session_uuid("by-id-alpha")
    _assert_is_uuid_text(alpha_uuid)

    raw = tools.read_session_by_id(session_uuid=alpha_uuid)
    payload = json.loads(raw)
    assert payload.get("ok") is True, raw
    assert payload["session_name"] == "by-id-alpha"
    body = json.dumps(payload, ensure_ascii=False)
    assert "蓝鲸计划" in body
    assert "赤狐任务" not in body

    # 大写 + 首尾空白同样可用
    upper = tools.read_session_by_id(session_uuid=f"  {alpha_uuid.upper()}  ")
    assert json.loads(upper)["session_name"] == "by-id-alpha"

    # 会话名/非法值/未知 UUID 都被拒绝且不抛异常
    assert "不是合法的会话 UUID" in tools.read_session_by_id(session_uuid="by-id-alpha")
    assert "不能为空" in tools.read_session_by_id(session_uuid="")
    unknown = tools.read_session_by_id(session_uuid=str(uuid.uuid4()))
    assert "没有找到 UUID" in unknown, unknown


def test_read_session_by_id_visible_to_ordinary_sessions(manager):
    """普通会话必须能看到 read_session_by_id（否则用户贴 ID 过来 Agent 读不到）。"""
    from core import llm, secretary, tool_registry as tr

    reg = tr.build_default_registry()
    spec = next((s for s in reg.all() if s.name == "read_session_by_id"), None)
    assert spec is not None, "read_session_by_id 未注册"
    assert spec.read_only is True
    assert spec.side_effect_scope == "none"
    assert spec.requires_permission is False

    ordinary = {
        s["function"]["name"]
        for s in llm._ordinary_tools_schema(secretary.SECRETARY_ONLY_TOOLS)
    }
    assert "read_session_by_id" in ordinary
    # read_session 保持秘书专用，不被顺带放开
    assert "read_session" not in ordinary

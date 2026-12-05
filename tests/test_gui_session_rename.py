import threading

import gui_bridge
from core.memory import MemoryManager


def test_rename_session_to_title_skips_same_name_event(tmp_path):
    mem = MemoryManager(db_path=str(tmp_path / "rename.db"))
    mem.ensure_session("你现在工作空间是什么", workdir=str(tmp_path), source="GUI")

    bridge = gui_bridge.ApiBridge.__new__(gui_bridge.ApiBridge)
    bridge._memory = mem
    bridge._current_session = "你现在工作空间是什么"
    bridge._turn_start_lock = threading.Lock()
    bridge._message_queues = {}
    bridge._goal_runs = {}
    emitted = []
    bridge.emit_event = lambda etype, data: emitted.append((etype, data))
    bridge.get_sessions = lambda: []
    bridge._set_current_session = lambda name: setattr(bridge, "_current_session", name)

    try:
        # AI 总结或兜底标题与当前名称相同时（仅更新 title_source），不应广播同名 session_renamed
        res_same = bridge._rename_session_to_title(
            "你现在工作空间是什么", "你现在工作空间是什么", require_untitled=True
        )
        assert res_same == "你现在工作空间是什么"
        assert emitted == []

        # 名称确实变化时正常广播 session_renamed
        mem.ensure_session("session_123456", workdir=str(tmp_path), source="GUI")
        bridge._current_session = "session_123456"
        res_diff = bridge._rename_session_to_title(
            "session_123456", "实际项目标题", require_untitled=True
        )
        assert res_diff == "实际项目标题"
        assert len(emitted) == 1
        assert emitted[0][0] == "session_renamed"
        assert emitted[0][1]["old"] == "session_123456"
        assert emitted[0][1]["new"] == "实际项目标题"
    finally:
        mem.close()


def test_remote_turn_source_rename_rules(tmp_path):
    """验证远程交互式草稿会话(session_xxxxxx)自动重命名，而 mcp 与显式命名 lan 会话仍受保护。"""
    mem = MemoryManager(db_path=str(tmp_path / "remote_rename.db"))
    bridge = gui_bridge.ApiBridge.__new__(gui_bridge.ApiBridge)
    bridge._memory = mem
    bridge._shutting_down = False
    bridge._current_session = "local-foreground"
    bridge._turn_start_lock = threading.Lock()
    bridge._message_queues = {}
    bridge._goal_runs = {}
    bridge._is_turn_active = lambda _s: False
    bridge._tr_session_gate = lambda _m: None
    bridge._dispatch_slash = lambda *_a, **_kw: None
    bridge._set_current_session = lambda name: setattr(bridge, "_current_session", name)
    bridge.get_sessions = lambda: []
    emitted = []
    spawned = []
    bridge.emit_event = lambda etype, data: emitted.append((etype, data))
    bridge._spawn_turn_worker = lambda *args, **kwargs: spawned.append((args, kwargs))

    wdir = str(tmp_path)
    try:
        # 1) mcp 来源即使会话名形如 session_xxxxxx 也不触发截断命名或标记放行
        res_mcp = bridge.send_user_message(
            "帮我检查状态", session_name="session_111111", workdir=wdir, turn_source="mcp"
        )
        assert res_mcp == {"ok": True}
        assert spawned[-1][0][1] == "session_111111"
        assert bridge._consume_lan_auto_title_eligible("session_111111") is True  # 仅因自身仍匹配草稿正则，但 mcp 分支不会调用它
        # 校验 _run_turn_worker 的 mcp 分支不会被 lan 放行影响
        import pathlib

        src = pathlib.Path(gui_bridge.__file__).read_text(encoding="utf-8")
        assert 'elif turn_source == "mcp" or (' in src

        # 2) lan 来源 + 显式命名的远程协作会话：不触发截断命名，也不允许回合后 AI 改名
        res_named = bridge.send_user_message(
            "请执行构建检查", session_name="peer-from-hostA", workdir=wdir, turn_source="lan"
        )
        assert res_named == {"ok": True}
        assert spawned[-1][0][1] == "peer-from-hostA"
        assert bridge._consume_lan_auto_title_eligible("peer-from-hostA") is False
        assert emitted == []

        # 3) lan 来源 + 交互式新建草稿 session_xxxxxx（带 workdir）：即时截断命名 + 放行 AI 命名，且不抢占本地前台会话
        res_draft = bridge.send_user_message(
            "现在是最新代码吗", session_name="session_222222", workdir=wdir, turn_source="lan"
        )
        assert res_draft == {"ok": True}
        assert spawned[-1][0][1] == "现在是最新代码吗"
        assert bridge._current_session == "local-foreground"
        assert mem.get_session_title_source("现在是最新代码吗") == "default"
        assert len(emitted) == 1
        assert emitted[0][0] == "session_renamed"
        assert emitted[0][1]["old"] == "session_222222"
        assert emitted[0][1]["new"] == "现在是最新代码吗"
        assert bridge._consume_lan_auto_title_eligible("现在是最新代码吗") is True
        # 一次性消费后不再重复标记
        assert bridge._consume_lan_auto_title_eligible("现在是最新代码吗") is False

        # 4) lan 来源 + 移动端 create_session 后未传 workdir 的草稿：同样放行回合结束 AI 命名
        mem.ensure_session("session_333333", workdir=wdir, source="GUI")
        res_mobile = bridge.send_user_message(
            "帮我看看日志", session_name="session_333333", turn_source="lan"
        )
        assert res_mobile == {"ok": True}
        assert bridge._consume_lan_auto_title_eligible("session_333333") is True
    finally:
        mem.close()

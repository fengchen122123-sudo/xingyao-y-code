"""秘书派出之后的掌控：实时进展、中途引导、停止任务与整理会话。"""

import json
import threading
import time

import pytest

import core.secretary as secretary
from core import guidance, secretary_dispatch, tools
from core.secretary_dispatches import DispatchStore
from tests.test_secretary_dispatch_ledger import _clean_singleton, _make_bridge, manager  # noqa: F401


@pytest.fixture(autouse=True)
def _clean_guidance():
    guidance.guidance_inbox.reset()
    yield
    guidance.guidance_inbox.reset()


@pytest.fixture()
def env(manager):  # noqa: F811
    """项目甲 / 项目乙两个工作会话；``busy`` 控制哪些会话正在执行回合。"""
    for name in ("项目甲", "项目乙"):
        manager.create_session_explicit(name, workdir="GLOBAL", source="GUI")
    bridge, spawned, events = _make_bridge(manager)
    busy = set()
    bridge._is_turn_active = lambda s: s in busy
    bridge._active_dispatch_contexts = {}

    def _spawn(text, session, **kwargs):
        spawned.append((text, session, kwargs))
        busy.add(session)
        bridge._active_dispatch_contexts[session] = kwargs.get("secretary_dispatch_context")
        bridge._active_turn_snapshots[session] = {
            "display_text": text, "started_at_ms": int(time.time() * 1000) - 5000, "tool_calls": [],
        }

    bridge._spawn_turn_worker = _spawn
    stopped = []
    bridge.stop_current_turn = lambda s, **kw: stopped.append((s, kw)) or {"ok": True}
    bridge.get_sessions = lambda: {}
    bridge.get_archived_sessions = lambda: {}
    return type("Env", (), dict(
        bridge=bridge, spawned=spawned, events=events, busy=busy, stopped=stopped,
        store=DispatchStore(manager), manager=manager,
    ))


def _dispatch(target="项目甲", prompt="改支付页"):
    return secretary_dispatch.get().dispatch_task(target=target, prompt=prompt)["dispatch_id"]


def _call(tool, **kwargs):
    text = tool(**kwargs)
    return json.loads(text) if text.startswith("{") else text


# --- 引导 -------------------------------------------------------------------


def test_guide_running_task_reaches_inbox_as_steer(env):
    task_id = _dispatch()
    # 句首是"停止"，但这是纠偏，不能误杀整个任务
    res = _call(tools.guide_task, text="停止改登录页，先做支付", dispatch_id=task_id)

    assert res["effect"] == "steered" and res["dispatch_id"] == task_id
    assert env.stopped == []
    [item] = guidance.guidance_inbox.take_for_step("项目甲")
    assert item.kind == "steer"
    block = guidance.render_guidance_block(item)
    assert "秘书代用户转达" in block and "用户原文" not in block


def test_user_guidance_rendering_is_unchanged():
    item = guidance.guidance_inbox.submit("s", "改蓝色")
    block = guidance.render_guidance_block(item)
    assert "来源：用户实时插话" in block and "用户原文：\n改蓝色" in block


def test_guide_works_for_sessions_user_started(env):
    env.busy.add("项目乙")
    res = _call(tools.guide_task, text="补上测试", target="项目乙")
    assert res["effect"] == "steered" and res["dispatch_id"] is None


def test_guide_queued_task_amends_its_text_not_the_running_one(env):
    _dispatch(prompt="先做的")
    queued_id = _dispatch(prompt="后做的")

    res = _call(tools.guide_task, text="用蓝色", dispatch_id=queued_id)

    assert res["effect"] == "amended"
    assert not guidance.guidance_inbox.has_pending("项目甲")
    assert env.bridge._message_queues["项目甲"][0]["text"] == "后做的\n\n【补充要求】\n用蓝色"
    assert env.store.get(queued_id)["prompt"].endswith("用蓝色")


def test_guide_blocked_task_carries_into_later_launch(env):
    batch = secretary_dispatch.get().dispatch_batch(tasks=[
        {"prompt": "上游", "target": "项目甲"},
        {"prompt": "下游", "target": "项目乙", "depends_on": [0]},
    ])
    downstream = batch["items"][1]["dispatch_id"]
    assert _call(tools.guide_task, text="带上截图", dispatch_id=downstream)["effect"] == "amended"

    secretary_dispatch.get().resume_dispatch(downstream)
    assert "带上截图" in env.spawned[-1][0]


def test_guide_finished_or_stale_task_is_rejected(env):
    task_id = _dispatch()
    env.busy.clear()
    assert "已经不在执行" in _call(tools.guide_task, text="x", dispatch_id=task_id)
    env.store.mark_status(task_id, "done")
    assert "dispatch_task" in _call(tools.guide_task, text="x", dispatch_id=task_id)
    # 同一会话换了别的回合在跑时，旧编号不能引导到新任务头上
    env.busy.add("项目甲")
    env.bridge._active_dispatch_contexts["项目甲"] = None
    assert "已结束" in _call(tools.guide_task, text="x", dispatch_id=task_id)
    assert not guidance.guidance_inbox.has_pending("项目甲")


@pytest.mark.parametrize("kwargs, message", [
    ({"text": " ", "dispatch_id": 1}, "不能为空"),
    ({"text": "x"}, "任务编号或会话名"),
    ({"text": "x", "dispatch_id": 999}, "没有找到任务"),
    ({"text": "x", "target": "项目"}, "命中 2 个会话"),
    ({"text": "x", "target": "项目甲"}, "没有正在执行"),
])
def test_guide_reports_readable_errors(env, kwargs, message):
    assert message in _call(tools.guide_task, **kwargs)


def test_control_tools_refuse_secretary_sessions(env):
    env.manager.create_session_explicit(
        "s_sec", workdir="GLOBAL", source="SECRETARY", secretary_name="星河"
    )
    secretary.invalidate_secretary_cache()
    env.busy.add("s_sec")
    for tool, kwargs in (
        (tools.guide_task, {"text": "x"}), (tools.stop_task, {}),
        (tools.organize_session, {"action": "archive"}),
    ):
        assert "秘书会话" in _call(tool, target="s_sec", **kwargs)
    assert env.stopped == []


# --- 停止 -------------------------------------------------------------------


def test_stop_running_task_drops_pending_guidance(env):
    task_id = _dispatch()
    _dispatch(prompt="后面排队的")
    tools.guide_task(text="改蓝色", dispatch_id=task_id)

    res = _call(tools.stop_task, dispatch_id=task_id)

    assert res["effect"] == "stopping" and res["queued_remaining"] == 1
    assert env.stopped == [("项目甲", {"reason": "secretary_stop"})]
    assert not guidance.guidance_inbox.has_pending("项目甲")


def test_stop_queued_task_leaves_running_one_alone(env):
    running_id = _dispatch(prompt="在跑的")
    queued_id = _dispatch(prompt="排队的")

    res = _call(tools.stop_task, dispatch_id=queued_id)

    assert res["effect"] == "cancelled" and res["queued_remaining"] == 0
    assert env.stopped == []
    assert env.store.get(queued_id)["status"] == "cancelled"
    assert env.store.get(running_id)["status"] == "running"


def test_stop_blocked_task(env):
    batch = secretary_dispatch.get().dispatch_batch(tasks=[
        {"prompt": "上游", "target": "项目甲"},
        {"prompt": "下游", "target": "项目乙", "depends_on": [0]},
    ])
    downstream = batch["items"][1]["dispatch_id"]
    assert _call(tools.stop_task, dispatch_id=downstream)["effect"] == "cancelled"
    assert env.store.get(downstream)["status"] == "cancelled"


# --- 排队台账同步 -----------------------------------------------------------


def test_drained_queue_marks_dispatch_running(env):
    _dispatch(prompt="先做的")
    queued_id = _dispatch(prompt="后做的")
    assert env.store.get(queued_id)["status"] == "queued"

    env.busy.clear()
    env.bridge._drain_message_queue("项目甲")

    assert env.store.get(queued_id)["status"] == "running"


def test_dropping_non_dict_queue_placeholder_does_not_crash(env):
    """归档删除的旧用例会把排队项写成字符串；收口时必须跳过，不能让删除失败。"""
    env.bridge._cancel_dropped_automation_runs(["排队消息"], "归档会话已删除")


def test_user_cancelling_queued_message_closes_ledger(env):
    _dispatch(prompt="先做的")
    queued_id = _dispatch(prompt="后做的")
    entry_id = env.bridge._message_queues["项目甲"][0]["id"]

    assert env.bridge.cancel_queued_message("项目甲", entry_id)["removed"] == 1
    assert env.store.get(queued_id)["status"] == "cancelled"


# --- 实时进展 ---------------------------------------------------------------


def test_list_running_tasks_reports_progress_and_waiting(env):
    running_id = _dispatch(prompt="改支付页")
    queued_id = _dispatch(prompt="排队的")
    stale_id = env.store.create(
        secretary_session="s_secretary", target_session="旧会话", target_display="旧会话",
        workdir="GLOBAL", title="重启前的", prompt="x", status="running",
    )
    env.bridge._active_turn_snapshots["项目甲"].update(
        streaming_text="正在看 sk-abcdefghijklmnopqrstuvwx",
        tool_calls=[
            {"name": "read_file", "label": "读取 pay.py", "ok": True},
            {"name": "execute_command", "label": "运行 pytest"},
        ],
    )
    env.bridge._pending_permission_summary = lambda turn_id: "运行 pytest"

    res = _call(tools.list_running_tasks)

    [task] = res["running"]
    assert task["dispatch_id"] == running_id and task["display_name"] == "项目甲"
    assert task["elapsed_seconds"] >= 5 and task["queued_messages"] == 1
    assert [s["state"] for s in task["recent_steps"]] == ["done", "running"]
    assert task["waiting_permission"] == "运行 pytest"
    assert "abcdefghijklmnop" not in task["latest_text"]
    assert [t["dispatch_id"] for t in res["waiting"]] == [queued_id]
    assert [t["dispatch_id"] for t in res["interrupted"]] == [stale_id]


# --- 整理会话 ---------------------------------------------------------------


def test_organize_session_rename_archive_and_move(env, tmp_path):
    env.bridge._migrate_session_aux_state = lambda *a: None
    env.bridge._goal_runs_map = lambda: {}
    res = _call(tools.organize_session, action="rename", target="项目甲", new_name="支付改版")
    assert res["session_name"] == "支付改版" and "sessions" not in res

    res = _call(tools.organize_session, action="archive", target="支付改版")
    assert res["ok"] is True
    assert env.bridge._session_archived_at("支付改版")
    assert _call(tools.organize_session, action="unarchive", target="支付改版")["ok"] is True

    res = _call(tools.organize_session, action="move", target="支付改版", workdir=str(tmp_path))
    assert res["ok"] is True and res["workdir"] != "GLOBAL"


def test_organize_session_guards(env):
    assert "只支持" in _call(tools.organize_session, action="delete", target="项目甲")
    assert "workdir" in _call(tools.organize_session, action="move", target="项目甲")
    assert "new_name" in _call(tools.organize_session, action="rename", target="项目甲")
    env.busy.add("项目甲")
    assert "不能归档" in _call(tools.organize_session, action="archive", target="项目甲")


# --- 工具门控 ---------------------------------------------------------------


def test_control_tools_are_secretary_only():
    names = {"list_running_tasks", "guide_task", "stop_task", "organize_session"}
    assert names <= secretary.SECRETARY_ONLY_TOOLS
    assert all(secretary.secretary_allows_tool(name, "system") for name in names)
    assert secretary.secretary_allows_tool("session_manage", "system") is False


def test_real_spawn_tracks_dispatch_context(manager):  # noqa: F811
    """真实 _spawn_turn_worker 要登记派活上下文，且普通回合会清掉旧上下文。"""
    from gui_bridge import ApiBridge

    bridge, _, _ = _make_bridge(manager)
    del bridge._spawn_turn_worker, bridge._is_turn_active
    bridge._active_dispatch_contexts = {}
    bridge._invalidate_followup_suggestions = lambda s: None
    release = threading.Event()
    bridge._run_turn_worker_serialized = lambda *a, **k: release.wait(5)
    service = secretary_dispatch.get()
    try:
        ApiBridge._spawn_turn_worker(
            bridge, "x", "项目甲", secretary_dispatch_context={"dispatch_id": 7}
        )
        assert service._running_dispatch_id("项目甲") == 7
        ApiBridge._spawn_turn_worker(bridge, "y", "项目甲")
        assert service._running_dispatch_id("项目甲") is None
    finally:
        release.set()


def test_stop_live_task_cancels_while_holding_turn_start_lock(env):
    """stop_current_turn 必须在 _turn_start_lock 锁内调用，防止放锁后误杀刚补发的新任务。"""
    task_id = _dispatch()
    lock_states = []

    def _recording_stop(session_name, **kw):
        lock_states.append(env.bridge._turn_start_lock.locked())
        env.stopped.append((session_name, kw))
        return {"ok": True}

    env.bridge.stop_current_turn = _recording_stop
    res = _call(tools.stop_task, dispatch_id=task_id)

    assert res["effect"] == "stopping"
    assert lock_states == [True]


def test_stale_blocked_snapshot_does_not_overwrite_finished_task(env):
    """锁外读到 blocked 快照、锁内台账已变成 done 时，guide/stop 必须拒绝且不篡改台账。"""
    batch = secretary_dispatch.get().dispatch_batch(tasks=[
        {"prompt": "上游", "target": "项目甲"},
        {"prompt": "下游", "target": "项目乙", "depends_on": [0]},
    ])
    downstream = batch["items"][1]["dispatch_id"]
    service = secretary_dispatch.get()
    original_locate = service._locate_task

    def _locate_and_finish(dispatch_id, target):
        session_name, stale_row = original_locate(dispatch_id, target)
        # 模拟锁外到进锁之间：任务已跑完落 done
        env.store.mark_status(downstream, "done", result_excerpt="已完成")
        return session_name, stale_row

    service._locate_task = _locate_and_finish
    try:
        err_guide = _call(tools.guide_task, text="追加要求", dispatch_id=downstream)
        assert "已结束" in err_guide
        assert "追加要求" not in env.store.get(downstream)["prompt"]

        err_stop = _call(tools.stop_task, dispatch_id=downstream)
        assert "已结束" in err_stop
        assert env.store.get(downstream)["status"] == "done"
    finally:
        service._locate_task = original_locate


def test_organize_rename_syncs_waiting_dispatch_target_session(env):
    """改名后，等待上游或排队的派活台账必须随迁到新会话名，后续引导/取消/启动仍命中。"""
    batch = secretary_dispatch.get().dispatch_batch(tasks=[
        {"prompt": "上游", "target": "项目甲"},
        {"prompt": "下游", "target": "项目乙", "depends_on": [0]},
    ])
    downstream = batch["items"][1]["dispatch_id"]
    env.bridge._goal_runs_map = lambda: {}
    env.bridge._migrate_followup_state = lambda *a: None
    env.bridge._migrate_goal_state = lambda *a: None

    res = _call(tools.organize_session, action="rename", target="项目乙", new_name="支付下游")
    assert res["ok"] is True and res["session_name"] == "支付下游"

    row = env.store.get(downstream)
    assert row["target_session"] == "支付下游"
    assert row["target_display"] == "支付下游"

    # 改名后继续引导与恢复启动，均落在「支付下游」而非已消失的「项目乙」
    assert _call(tools.guide_task, text="补单测", dispatch_id=downstream)["session_name"] == "支付下游"
    secretary_dispatch.get().resume_dispatch(downstream)
    assert env.spawned[-1][1] == "支付下游"
    assert "补单测" in env.spawned[-1][0]


def test_non_spawn_summary_turn_clears_stale_dispatch_context(manager):  # noqa: F811
    """绕过 _spawn_turn_worker 的后台汇总回合必须清掉残留的 _active_dispatch_contexts。"""
    from gui_bridge import ApiBridge

    bridge, _, _ = _make_bridge(manager)
    del bridge._is_turn_active
    bridge._active_dispatch_contexts = {"项目甲": {"dispatch_id": 42}}
    bridge._bg_summary_lock = threading.Lock()
    bridge._bg_summary_triggered = set()
    bridge._bg_summary_pending_sessions = set()
    bridge._user_cancelled_sessions = set()
    bridge._shutting_down = False

    release = threading.Event()
    bridge._run_turn_worker_serialized = lambda *a, **k: release.wait(5)
    try:
        ApiBridge._maybe_start_bg_summary_turn(bridge, "项目甲")
        service = secretary_dispatch.get()
        assert service._running_dispatch_id("项目甲") is None
    finally:
        release.set()


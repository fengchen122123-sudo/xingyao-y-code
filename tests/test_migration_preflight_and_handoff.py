from __future__ import annotations

import json
import os
import threading
import time
from types import SimpleNamespace

import pytest

from core import data_migration
from core.ui_shell import BackendTrayHost, UiShellManager


class _FakePsutilProc:
    def __init__(self, pid: int, name: str, ppid: int = 0, cmdline=None):
        self.info = {"pid": pid, "ppid": ppid, "name": name}
        self._ppid = ppid
        self._cmdline = cmdline

    def ppid(self):
        return self._ppid

    def cmdline(self):
        if isinstance(self._cmdline, Exception):
            raise self._cmdline
        return list(self._cmdline) if self._cmdline is not None else []


@pytest.fixture(autouse=True)
def _isolate_migration_env(monkeypatch):
    monkeypatch.delenv("XINGYAOCODE_DATA_DIR", raising=False)
    monkeypatch.delenv("YCODE_DATA_DIR", raising=False)
    monkeypatch.delenv("XINGYAOCODE_ACTIVE_DATA_DIR", raising=False)
    monkeypatch.delenv("XINGYAOCODE_MIGRATION_STATE_DIR", raising=False)
    data_migration._reset_bootstrap_for_tests()
    yield
    data_migration._reset_bootstrap_for_tests()


def test_detect_active_writer_ignores_own_managed_gui_children_and_pet_when_opted_in(tmp_path, monkeypatch):
    import psutil

    legacy = tmp_path / ".ycode"
    legacy.mkdir()
    (legacy / "config.json").write_text("{}", encoding="utf-8")
    (legacy / "pet.pid").write_text(
        json.dumps({"pid": 51234, "created": 1.0, "pet_dir": "x"}),
        encoding="utf-8",
    )

    my_pid = os.getpid()
    ui_shell_pid = my_pid + 1001
    browser_worker_pid = my_pid + 1002
    other_gui_pid = my_pid + 2001

    monkeypatch.setattr(
        data_migration,
        "_pid_alive",
        lambda pid: pid in {51234, ui_shell_pid, browser_worker_pid, other_gui_pid},
    )

    own_children = [
        _FakePsutilProc(my_pid, "XingYaoCode-Desktop.exe", ppid=os.getppid()),
        _FakePsutilProc(
            ui_shell_pid,
            "XingYaoCode-Desktop.exe",
            ppid=my_pid,
            cmdline=["D:\\app\\XingYaoCode-Desktop.exe", "--ycode-ui-shell", "--url", "http://127.0.0.1:42001/"],
        ),
        _FakePsutilProc(
            browser_worker_pid,
            "XingYaoCode-Desktop.exe",
            ppid=my_pid,
            cmdline=["D:\\app\\XingYaoCode-Desktop.exe", "--ycode-browser-worker"],
        ),
    ]
    monkeypatch.setattr(psutil, "process_iter", lambda attrs=None: list(own_children))

    # 默认严格模式（独立 worker 场景）：桌宠与未豁免进程均必须拦截
    assert "51234" in data_migration._detect_active_legacy_writer(legacy, check_host_processes=True)

    # 仅豁免桌宠但未豁免托管子进程：仍拦截 ui-shell
    assert str(ui_shell_pid) in data_migration._detect_active_legacy_writer(
        legacy,
        check_host_processes=True,
        ignore_pet_pid=True,
    )

    # GUI 预检模式（豁免桌宠 + 豁免本进程托管子进程）：应通过
    assert (
        data_migration._detect_active_legacy_writer(
            legacy,
            check_host_processes=True,
            ignore_pet_pid=True,
            ignore_managed_children=True,
        )
        == ""
    )

    # 通过 ignore_pids 显式传入 UI 壳 PID（即使 cmdline 不可读）也应通过
    unreadable_shell = [
        _FakePsutilProc(
            ui_shell_pid,
            "XingYaoCode-Desktop.exe",
            ppid=my_pid,
            cmdline=PermissionError("denied"),
        ),
    ]
    monkeypatch.setattr(psutil, "process_iter", lambda attrs=None: list(unreadable_shell))
    assert (
        data_migration._detect_active_legacy_writer(
            legacy,
            check_host_processes=True,
            ignore_pet_pid=True,
            ignore_pids={ui_shell_pid},
        )
        == ""
    )

    # 但真正的另一个独立星瑶实例（或 CLI）绝不能被豁免
    with_other_instance = own_children + [
        _FakePsutilProc(
            other_gui_pid,
            "XingYaoCode-Desktop.exe",
            ppid=999999,
            cmdline=["D:\\app\\XingYaoCode-Desktop.exe", "--cli"],
        ),
    ]
    monkeypatch.setattr(psutil, "process_iter", lambda attrs=None: list(with_other_instance))
    reason = data_migration._detect_active_legacy_writer(
        legacy,
        check_host_processes=True,
        ignore_pet_pid=True,
        ignore_managed_children=True,
        ignore_pids={ui_shell_pid},
    )
    assert str(other_gui_pid) in reason


def test_gui_preflight_allows_running_pet_and_own_ui_shell(tmp_path, monkeypatch):
    import psutil
    from gui_bridge import ApiBridge

    home = tmp_path / "home"
    legacy = home / ".ycode"
    legacy.mkdir(parents=True)
    (legacy / "config.json").write_text("{}", encoding="utf-8")
    (legacy / "pet.pid").write_text(json.dumps({"pid": 62345}), encoding="utf-8")

    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("XINGYAOCODE_MIGRATION_STATE_DIR", str(tmp_path / "mig_state"))

    my_pid = os.getpid()
    ui_shell_pid = my_pid + 3001
    monkeypatch.setattr(data_migration, "_pid_alive", lambda pid: pid in {62345, ui_shell_pid})
    monkeypatch.setattr(
        psutil,
        "process_iter",
        lambda attrs=None: [
            _FakePsutilProc(
                ui_shell_pid,
                "XingYaoCode-Desktop.exe",
                ppid=my_pid,
                cmdline=["XingYaoCode-Desktop.exe", "--ycode-ui-shell"],
            )
        ],
    )

    bridge = ApiBridge.__new__(ApiBridge)
    done = threading.Event()
    events = []
    bridge.has_active_turns = lambda: False
    bridge._automation_storage = None
    bridge._get_ui_shell_pid = lambda: ui_shell_pid
    bridge.emit_event = lambda ev, payload: (events.append((ev, payload)), done.set())

    res = bridge.start_migration_preflight()
    assert res["ok"] is True
    assert done.wait(timeout=5.0) is True
    preflight = events[-1][1]["preflight"]
    assert preflight["status"] == "ready", preflight
    assert preflight["can_start"] is True
    assert preflight["blocking_reasons"] == []


def test_gui_start_data_migration_auto_stops_pet_and_handles_stop_failure(tmp_path, monkeypatch):
    import psutil
    from core import pet_manager
    from gui_bridge import ApiBridge

    home = tmp_path / "home"
    legacy = home / ".ycode"
    legacy.mkdir(parents=True)
    (legacy / "config.json").write_text("{}", encoding="utf-8")
    pet_pid_file = legacy / "pet.pid"
    pet_pid_file.write_text(json.dumps({"pid": 63456}), encoding="utf-8")

    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("XINGYAOCODE_MIGRATION_STATE_DIR", str(tmp_path / "mig_state"))

    my_pid = os.getpid()
    ui_shell_pid = my_pid + 3002
    pet_alive = {"v": True}
    monkeypatch.setattr(
        data_migration,
        "_pid_alive",
        lambda pid: (pid == 63456 and pet_alive["v"]) or pid == ui_shell_pid,
    )
    monkeypatch.setattr(
        psutil,
        "process_iter",
        lambda attrs=None: [
            _FakePsutilProc(
                ui_shell_pid,
                "XingYaoCode-Desktop.exe",
                ppid=my_pid,
                cmdline=["XingYaoCode-Desktop.exe", "--ycode-ui-shell"],
            )
        ],
    )

    bridge = ApiBridge.__new__(ApiBridge)
    bridge.has_active_turns = lambda: False
    bridge._automation_storage = None
    bridge._automation_engine = None
    bridge._embedded_browser = None
    bridge._mcp = None
    bridge._memory = None
    bridge._get_ui_shell_pid = lambda: ui_shell_pid
    ran_tx = []
    bridge._migration_worker_runner = lambda tx_id: ran_tx.append(tx_id)

    # 场景 1：桌宠停止失败 -> 干净拒绝，不写排队事务，不进入 quiesced 状态
    monkeypatch.setattr(pet_manager, "stop", lambda: {"ok": False, "msg": "桌宠进程 63456 未能结束"})
    fail_res = bridge.start_data_migration()
    assert fail_res["ok"] is False
    assert "63456" in fail_res["msg"]
    assert not getattr(bridge, "_migration_quiesced", False)
    assert not (tmp_path / "mig_state" / "migration_active.json").exists()

    # 场景 2：桌宠停止成功并清理 pet.pid -> 允许开始迁移
    def _stop_ok():
        pet_alive["v"] = False
        pet_pid_file.unlink(missing_ok=True)
        return {"ok": True, "msg": "桌宠已停止"}

    monkeypatch.setattr(pet_manager, "stop", _stop_ok)
    ok_res = bridge.start_data_migration()
    assert ok_res["ok"] is True, ok_res
    assert ok_res["tx_id"]


def test_gui_start_data_migration_terminates_ui_shell_and_passes_wait_pid(tmp_path, monkeypatch):
    import psutil
    from core import pet_manager
    from gui_bridge import ApiBridge

    home = tmp_path / "home"
    legacy = home / ".ycode"
    legacy.mkdir(parents=True)
    (legacy / "config.json").write_text("{}", encoding="utf-8")

    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("XINGYAOCODE_MIGRATION_STATE_DIR", str(tmp_path / "mig_state"))

    my_pid = os.getpid()
    ui_shell_pid = my_pid + 3003
    monkeypatch.setattr(
        psutil,
        "process_iter",
        lambda attrs=None: [
            _FakePsutilProc(
                ui_shell_pid,
                "XingYaoCode-Desktop.exe",
                ppid=my_pid,
                cmdline=["XingYaoCode-Desktop.exe", "--ycode-ui-shell"],
            )
        ],
    )
    monkeypatch.setattr(pet_manager, "stop", lambda: {"ok": True, "msg": "桌宠未在运行"})

    events = []
    spawned_cmds = []
    done = threading.Event()

    def _fake_popen(cmd, **kwargs):
        spawned_cmds.append(list(cmd))
        events.append("popen")
        return SimpleNamespace(pid=77777)

    monkeypatch.setattr("gui_bridge.subprocess.Popen", _fake_popen)
    monkeypatch.setattr("gui_bridge.time.sleep", lambda _s: None)

    bridge = ApiBridge.__new__(ApiBridge)
    bridge.has_active_turns = lambda: False
    bridge._automation_storage = None
    bridge._automation_engine = None
    bridge._embedded_browser = None
    bridge._mcp = None
    bridge._memory = None
    bridge._get_ui_shell_pid = lambda: ui_shell_pid
    bridge._terminate_ui_shell = lambda: events.append("terminate_ui_shell")
    bridge._exit_application = lambda: (events.append("exit_application"), done.set())

    res = bridge.start_data_migration()
    assert res["ok"] is True
    assert done.wait(timeout=3.0) is True
    assert events == ["terminate_ui_shell", "popen", "exit_application"]
    cmd = spawned_cmds[0]
    assert "--ycode-migrate-worker" in cmd
    assert "--wait-pid" in cmd
    idx = cmd.index("--wait-pid")
    assert cmd[idx + 1] == str(ui_shell_pid)


def test_backend_tray_host_finalize_waits_for_inflight_exit_application():
    stop_evt = threading.Event()
    started = threading.Event()
    release = threading.Event()
    terminated = threading.Event()

    class _SlowUiMgr:
        def terminate_shell(self):
            started.set()
            release.wait(timeout=3.0)
            terminated.set()

    host = BackendTrayHost(
        on_show=lambda: None,
        shutdown=lambda: None,
        stop_event=stop_evt,
        ui_manager=_SlowUiMgr(),  # type: ignore[arg-type]
    )

    host.exit_application()
    assert started.wait(timeout=2.0) is True

    # 模拟 gui_main 主线程被 stop_event 唤醒后立即调用 tray_host.finalize()：
    # 必须等待后台 finalize() 真正完成 terminate_shell()，不能抢跑返回导致主进程退出杀掉 daemon 线程。
    second_done = threading.Event()

    def _main_thread_finalize():
        host.finalize()
        second_done.set()

    t = threading.Thread(target=_main_thread_finalize, daemon=True)
    t.start()
    time.sleep(0.08)
    assert second_done.is_set() is False
    assert terminated.is_set() is False

    release.set()
    assert second_done.wait(timeout=2.0) is True
    assert terminated.is_set() is True


def test_ui_shell_manager_get_pid_and_migration_worker_wait_pids(monkeypatch):
    from core import migration_worker

    class _FakeProc:
        def __init__(self, pid: int):
            self.pid = pid
            self.alive = True

        def poll(self):
            return None if self.alive else 0

        def terminate(self):
            self.alive = False

        def wait(self, timeout=None):
            return 0

    proc = _FakeProc(42488)
    mgr = UiShellManager(
        url_provider=lambda _fast: "http://127.0.0.1:42001/",
        gateway_port_provider=lambda: 42001,
        gateway_token_provider=lambda: "tok",
        spawn_fn=lambda _cmd, _env: proc,
        activate_pid_fn=lambda _pid: True,
    )
    assert mgr.get_pid() is None
    mgr.show_or_spawn()
    assert mgr.get_pid() == 42488
    proc.alive = False
    assert mgr.get_pid() is None

    # migration_worker._wait_parent_exit 支持同时等待 parent_pid 和 wait_pids
    alive_counts = {34052: 1, 42488: 2}

    def _fake_alive(pid: int) -> bool:
        rem = alive_counts.get(pid, 0)
        if rem > 0:
            alive_counts[pid] = rem - 1
            return True
        return False

    monkeypatch.setattr(migration_worker, "_pid_alive", _fake_alive)
    monkeypatch.setattr(migration_worker.time, "sleep", lambda _s: None)
    migration_worker._wait_parent_exit(34052, wait_pids=[42488], timeout=5.0)
    assert alive_counts[34052] == 0
    assert alive_counts[42488] == 0

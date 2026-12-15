from __future__ import annotations

import json
import logging
import os
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

_DAEMON_INFO_FILENAME = "daemon.json"


def _data_dir() -> Path:
    from core.data_paths import get_data_dir

    return get_data_dir()


def daemon_info_path() -> Path:
    return _data_dir() / _DAEMON_INFO_FILENAME


def _pid_running(pid: int) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        if sys.platform == "win32":
            import ctypes

            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            STILL_ACTIVE = 259
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not handle:
                return False
            try:
                exit_code = ctypes.c_ulong()
                if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                    return False
                return exit_code.value == STILL_ACTIVE
            finally:
                kernel32.CloseHandle(handle)
        os.kill(pid, 0)
        return True
    except Exception:
        return False


def write_daemon_info(
    port: int,
    token: str,
    boot_id: str,
    *,
    pid: Optional[int] = None,
    host: str = "127.0.0.1",
    mode: str = "daemon",
) -> Path:
    target = daemon_info_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "pid": int(pid if pid is not None else os.getpid()),
        "host": str(host or "127.0.0.1"),
        "port": int(port),
        "token": str(token),
        "boot_id": str(boot_id),
        "mode": str(mode or "daemon"),
        "started_at": int(time.time()),
    }
    tmp = target.with_suffix(".tmp")
    raw = json.dumps(payload, ensure_ascii=False, indent=2)
    tmp.write_text(raw, encoding="utf-8")
    try:
        if os.name != "nt":
            os.chmod(tmp, 0o600)
    except Exception:
        pass
    os.replace(tmp, target)
    try:
        if os.name != "nt":
            os.chmod(target, 0o600)
    except Exception:
        pass
    return target


def read_daemon_info() -> Optional[Dict[str, Any]]:
    target = daemon_info_path()
    if not target.is_file():
        return None
    try:
        parsed = json.loads(target.read_text(encoding="utf-8"))
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None


def remove_daemon_info(expected_pid: Optional[int] = None) -> None:
    target = daemon_info_path()
    try:
        if expected_pid is not None:
            info = read_daemon_info()
            if not info or info.get("pid") != expected_pid:
                return
        target.unlink(missing_ok=True)
    except Exception:
        pass


def discover_running_daemon(timeout: float = 1.5) -> Optional[Dict[str, Any]]:
    info = read_daemon_info()
    if not info:
        return None
    pid = info.get("pid")
    port = info.get("port")
    boot_id = str(info.get("boot_id") or "")
    token = str(info.get("token") or "")
    host = str(info.get("host") or "127.0.0.1")
    if not isinstance(pid, int) or not _pid_running(pid):
        remove_daemon_info(expected_pid=pid if isinstance(pid, int) else None)
        return None
    if not isinstance(port, int) or port <= 0 or not token:
        return None
    try:
        with urllib.request.urlopen(
            f"http://{host}:{port}/health", timeout=timeout
        ) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None
    if not isinstance(payload, dict) or not payload.get("ok"):
        return None
    if boot_id and payload.get("boot_id") != boot_id:
        return None
    return info


def run_daemon(
    *,
    port: Optional[int] = None,
    with_lan: bool = False,
    lan_port: int = 0,
    stop_event: Optional[threading.Event] = None,
    manage_signals: bool = True,
    mcp_manager=None,
) -> int:
    from core.gateway_server import LocalGateway
    from core.lan_server import PROCESS_BOOT_ID
    from core.media_server import media_server
    from gui_bridge import ApiBridge

    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        except Exception:
            logger.debug("Daemon 设置 Per-Monitor V2 DPI awareness 失败（保持默认）", exc_info=True)

    if mcp_manager is None:
        try:
            from core.mcp_client import mcp_manager as default_mcp
            mcp_manager = default_mcp
        except Exception:
            mcp_manager = None

    stop_evt = stop_event or threading.Event()
    api = ApiBridge(mcp_manager=mcp_manager)
    gw = LocalGateway(
        bridge=api,
        port=port,
        mode="daemon",
        allow_remote_shutdown=True,
        on_shutdown=stop_evt.set,
    )
    gw.start()
    media_server.attach_gateway(gw.base_url(), gw.local_token, path_prefix="/media")
    api.attach_local_gateway(gw, ws_event_primary=True)

    from gui_browser_mixin import wire_embedded_browser_automation

    wire_embedded_browser_automation(api, set_default_browser=False)

    if with_lan:
        try:
            import config
            from core.lan_server import LanServer

            lan_srv = LanServer(bridge=api, port=lan_port)
            data = config._load()
            ttl = data.get(config.REMOTE_TOKEN_TTL_KEY, config.REMOTE_TOKEN_TTL_DEFAULT)
            lan_srv.set_ttl(ttl)
            lan_srv.start()
            api._lan_server = lan_srv
        except Exception:
            logger.exception("Daemon 启动局域网服务失败（保持本地网关运行）")

    try:
        api.start_automation_engine()
    except Exception:
        logger.debug("Daemon 启动自动化引擎失败（已忽略）", exc_info=True)

    write_daemon_info(
        gw.port,
        gw.local_token,
        PROCESS_BOOT_ID,
        pid=os.getpid(),
        host="127.0.0.1",
        mode="daemon",
    )
    try:
        from core.screen_snip_native import prewarm_runtime

        prewarm_runtime()
    except Exception:
        pass
    logger.info("星瑶Code Daemon 已就绪: %s (PID=%s)", gw.base_url(), os.getpid())

    prev_sigint = None
    prev_sigterm = None
    installed_signals = False
    if manage_signals and threading.current_thread() is threading.main_thread():
        def _handle_signal(_signum, _frame):
            stop_evt.set()

        try:
            prev_sigint = signal.getsignal(signal.SIGINT)
            signal.signal(signal.SIGINT, _handle_signal)
            if hasattr(signal, "SIGTERM"):
                prev_sigterm = signal.getsignal(signal.SIGTERM)
                signal.signal(signal.SIGTERM, _handle_signal)
            installed_signals = True
        except Exception:
            installed_signals = False

    try:
        while not stop_evt.is_set():
            stop_evt.wait(timeout=0.5)
    finally:
        if installed_signals:
            try:
                signal.signal(signal.SIGINT, prev_sigint)
                if prev_sigterm is not None and hasattr(signal, "SIGTERM"):
                    signal.signal(signal.SIGTERM, prev_sigterm)
            except Exception:
                pass
        try:
            api.shutdown()
        finally:
            try:
                gw.stop()
            except Exception:
                pass
            try:
                media_server.detach_gateway()
            except Exception:
                pass
            remove_daemon_info(expected_pid=os.getpid())
    return 0


def spawn_daemon_process(
    *,
    port: Optional[int] = None,
    with_lan: bool = False,
    wait_timeout: float = 15.0,
) -> Dict[str, Any]:
    existing = discover_running_daemon()
    if existing is not None:
        return existing

    if getattr(sys, "frozen", False):
        cmd = [sys.executable, "--ycode-daemon"]
    else:
        root_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        cmd = [sys.executable, os.path.join(root_dir, "gui_main.py"), "--ycode-daemon"]
    if port is not None:
        cmd.extend(["--port", str(int(port))])
    if with_lan:
        cmd.append("--lan")

    env = os.environ.copy()
    from core.data_paths import ACTIVE_DATA_DIR_ENV, get_explicit_data_dir

    if get_explicit_data_dir(env) is None:
        env[ACTIVE_DATA_DIR_ENV] = str(_data_dir())
    popen_kwargs: Dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "env": env,
    }
    if sys.platform == "win32":
        flags = (
            getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            | getattr(subprocess, "DETACHED_PROCESS", 0)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        )
        popen_kwargs["creationflags"] = flags
    else:
        popen_kwargs["start_new_session"] = True

    subprocess.Popen(cmd, **popen_kwargs)

    deadline = time.monotonic() + wait_timeout
    while time.monotonic() < deadline:
        info = discover_running_daemon(timeout=1.0)
        if info is not None:
            return info
        time.sleep(0.2)
    raise TimeoutError("后台 Daemon 启动超时")


def stop_running_daemon(timeout: float = 5.0) -> bool:
    info = discover_running_daemon()
    if not info:
        return False
    host = str(info.get("host") or "127.0.0.1")
    port = int(info["port"])
    token = str(info["token"])
    pid = info.get("pid")
    req = urllib.request.Request(
        f"http://{host}:{port}/api/daemon/shutdown",
        method="POST",
        headers={"Authorization": f"Bearer {token}"},
    )
    try:
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            if resp.status != 200:
                return False
    except Exception:
        return False

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not isinstance(pid, int) or not _pid_running(pid):
            remove_daemon_info(expected_pid=pid if isinstance(pid, int) else None)
            return True
        time.sleep(0.1)
    return not _pid_running(pid) if isinstance(pid, int) else True

import os
import sys
import json
import logging
import shutil
import socket
import threading
import time
from pathlib import Path
from typing import Optional


_CLI_FLAG = "--cli"
# CLI 模式自救时打开的 CONOUT$/CONIN$ 流必须持有引用：main.py 会把 sys.stdout
# 重新包一层 TextIOWrapper，旧对象一旦被 GC 回收就会顺带关闭底层 buffer。
_CLI_STDIO_STREAMS = []


def _stream_usable(stream) -> bool:
    """标准流是否真的可用（None 与 runtime hook 的哑对象都应视为不可用）。"""
    if stream is None:
        return False
    try:
        stream.fileno()
        return True
    except Exception:
        return False


def _ensure_cli_stdio() -> None:
    if sys.platform != "win32":
        for name, mode in (("stdin", "r"), ("stdout", "w"), ("stderr", "w")):
            if _stream_usable(getattr(sys, name, None)):
                continue
            try:
                stream = open(os.devnull, mode, encoding="utf-8", errors="replace")
            except Exception:
                continue
            _CLI_STDIO_STREAMS.append(stream)
            setattr(sys, name, stream)
        return

    try:
        import ctypes

        ctypes.windll.kernel32.AttachConsole(-1)
    except Exception:
        pass

    for name, device, mode in (
        ("stdin", "CONIN$", "r"),
        ("stdout", "CONOUT$", "w"),
        ("stderr", "CONOUT$", "w"),
    ):
        if _stream_usable(getattr(sys, name, None)):
            continue
        stream = None
        for target in (device, os.devnull):
            try:
                stream = open(
                    target, mode, encoding="utf-8", errors="replace",
                    buffering=1 if mode == "w" else -1,
                )
                break
            except Exception:
                stream = None
        if stream is None:
            continue
        _CLI_STDIO_STREAMS.append(stream)
        setattr(sys, name, stream)


def _run_cli_entry(cli_main) -> int:
    try:
        from config import UnknownConfigKeysError, audit_config_keys

        audit_config_keys()
    except UnknownConfigKeysError as config_key_error:
        print(f"\n🚨 配置校验失败：{config_key_error}", file=sys.stderr)
        print("请修正 config.json 中的未知键（或删除拼错的键）后重试。", file=sys.stderr)
        return 2
    except Exception:
        # 自检属于 best-effort 诊断，自身故障绝不能反过来阻断启动
        pass

    import argparse

    # 支持子命令形态 `ycode serve`
    serve_subcommand = len(sys.argv) > 1 and sys.argv[1] == "serve"
    if serve_subcommand:
        sys.argv.pop(1)

    parser = argparse.ArgumentParser(
        prog="xingyaocode",
        description="星瑶Code 终端 AI 编程助手",
        add_help=False,
    )
    parser.add_argument("-p", "--prompt", dest="prompt",
                        help="Headless 模式：执行一次性任务后退出（- 读取 stdin）")
    parser.add_argument("--session", dest="session", default=None,
                        help="指定会话名（headless 模式下有效）")
    parser.add_argument("--serve", action="store_true",
                        help="启动独立后台 Daemon 服务（HTTP + WebSocket）")
    parser.add_argument("--port", type=int, default=None,
                        help="Daemon 监听端口（仅 --serve 有效）")
    parser.add_argument("--lan", action="store_true",
                        help="Daemon 同时开启局域网远程访问")
    parser.add_argument("--lan-port", type=int, default=0,
                        help="Daemon 局域网端口")
    parser.add_argument("--attach", action="store_true",
                        help="附着到正在运行的星瑶Code Daemon")
    parser.add_argument("--stop-daemon", action="store_true",
                        help="停止正在运行的星瑶Code Daemon")
    parser.add_argument("-h", "--help", action="help",
                        help="显示帮助信息")

    args, _unknown = parser.parse_known_args()

    if serve_subcommand or args.serve:
        from core.serve.daemon import run_daemon

        return run_daemon(
            port=args.port,
            with_lan=bool(args.lan),
            lan_port=int(args.lan_port or 0),
        )
    if args.stop_daemon:
        from core.serve.daemon import stop_running_daemon

        stopped = stop_running_daemon()
        print("已停止后台 Daemon" if stopped else "未检测到正在运行的后台 Daemon")
        return 0 if stopped else 1
    if args.attach:
        from core.serve.cli_client import run_attached_cli, run_attached_headless

        if args.prompt is not None:
            return run_attached_headless(prompt=args.prompt, session_name=args.session)
        return run_attached_cli(session_name=args.session)

    if args.prompt is not None:
        return cli_main.run_headless(prompt=args.prompt, session_name=args.session)
    cli_main.run_cli()
    return 0


def _dispatch_daemon_argv() -> None:
    if "--ycode-daemon" not in sys.argv:
        return
    try:
        sys.argv.remove("--ycode-daemon")
    except ValueError:
        pass
    import argparse
    from core.serve.daemon import run_daemon

    parser = argparse.ArgumentParser(prog="ycode-daemon", add_help=False)
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--lan", action="store_true")
    parser.add_argument("--lan-port", type=int, default=0)
    args, _ = parser.parse_known_args()
    raise SystemExit(
        run_daemon(
            port=args.port,
            with_lan=bool(args.lan),
            lan_port=int(args.lan_port or 0),
        )
    )


def _dispatch_cli_argv() -> None:
    if _CLI_FLAG not in sys.argv:
        return

    try:
        sys.argv.remove(_CLI_FLAG)
    except ValueError:
        pass
    is_serve_cmd = (
        (len(sys.argv) > 1 and sys.argv[1] == "serve")
        or "--serve" in sys.argv
        or "--stop-daemon" in sys.argv
    )
    # CLI 专属写代码档位（coding）：core.llm 在 import 期按该变量构建工具表（仅保留核心
    # 编程工具）。serve 子命令保留完整 full 档位，供桌面/浏览器/移动客户端共享。
    if not is_serve_cmd:
        os.environ.setdefault("YCODE_TOOL_PROFILE", "coding")
    # 必须先修好标准流：main.py 导入期就会按 isatty() 决定是否打印启动提示。
    _ensure_cli_stdio()

    import main as cli_main

    entry = getattr(cli_main, "main", None)
    if callable(entry):
        raise SystemExit(entry())
    raise SystemExit(_run_cli_entry(cli_main))


def _dispatch_office_convert_argv() -> None:
    if "--ycode-office-convert" not in sys.argv:
        return
    from core.office_preview import (
        WORKER_ARGV_FLAG,
        _write_worker_stderr,
        run_convert_worker,
    )

    if WORKER_ARGV_FLAG not in sys.argv:
        return
    index = sys.argv.index(WORKER_ARGV_FLAG)
    # 标志之后必须正好跟 src / dst 两个参数（顺序即位置参数，不做批量 remove）
    pair = sys.argv[index + 1:index + 3]
    if len(pair) < 2:
        _write_worker_stderr("Office 转换子进程参数不足（需要 SRC 与 DST）")
        raise SystemExit(2)
    raise SystemExit(run_convert_worker(pair[0], pair[1]))


def _dispatch_relay_config_argv() -> None:
    if "--ycode-relay-configure" not in sys.argv and "--ycode-relay-status" not in sys.argv:
        return
    if _CLI_FLAG in sys.argv:
        try:
            sys.argv.remove(_CLI_FLAG)
        except ValueError:
            pass
    _ensure_cli_stdio()

    import argparse
    from core.cloud_relay.service import configure_cloud_relay, read_runtime_status

    if "--ycode-relay-status" in sys.argv:
        print(json.dumps(read_runtime_status(), ensure_ascii=False))
        raise SystemExit(0)

    parser = argparse.ArgumentParser(prog="ycode-relay-configure")
    parser.add_argument("--ycode-relay-configure", action="store_true")
    parser.add_argument("--url", default="")
    parser.add_argument("--device-id", default="")
    parser.add_argument("--token", default="")
    parser.add_argument("--disable", action="store_true")
    args, _unknown = parser.parse_known_args()
    res = configure_cloud_relay(
        args.url,
        args.device_id,
        args.token,
        enabled=not args.disable,
    )
    print(json.dumps(res, ensure_ascii=False))
    raise SystemExit(0 if res.get("ok") else 2)


def _dispatch_ui_shell_argv() -> None:
    if "--ycode-ui-shell" not in sys.argv:
        return
    try:
        sys.argv.remove("--ycode-ui-shell")
    except ValueError:
        pass
    import argparse
    from core.ui_shell import run_ui_shell

    parser = argparse.ArgumentParser(prog="ycode-ui-shell", add_help=False)
    parser.add_argument("--url", required=True)
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--token", default="")
    parser.add_argument("--bg", default="#1a1a18")
    parser.add_argument("--title", default="星瑶Code · 星瑶")
    parser.add_argument("--debug", action="store_true")
    args, _ = parser.parse_known_args()
    token = os.environ.pop("YCODE_UI_SHELL_TOKEN", "") or args.token
    raise SystemExit(
        run_ui_shell(
            url=args.url,
            port=int(args.port or 0),
            token=token,
            host=args.host,
            bg_color=args.bg,
            title=args.title,
            debug=bool(args.debug),
        )
    )


def _dispatch_migrate_worker_argv() -> None:
    if "--ycode-migrate-worker" not in sys.argv:
        return
    try:
        sys.argv.remove("--ycode-migrate-worker")
    except ValueError:
        pass
    from core.migration_worker import run_worker_main

    raise SystemExit(run_worker_main(sys.argv[1:]))


# 必须排在 CLI 分派与引导之前：独立迁移/转换子进程不走主程序常规引导与 GUI 导入。
_dispatch_office_convert_argv()
_dispatch_migrate_worker_argv()
_BOOTSTRAP_ERROR: Optional[str] = None
try:
    from core.data_migration import bootstrap_user_data_dir as _bootstrap_user_data_dir

    _bootstrap_user_data_dir()
except Exception as _boot_exc:
    _BOOTSTRAP_ERROR = f"用户数据目录引导失败: {_boot_exc}"
_dispatch_ui_shell_argv()
_dispatch_relay_config_argv()
_dispatch_daemon_argv()
_dispatch_cli_argv()


def _dispatch_browser_worker_argv() -> bool:
    """PyInstaller 子进程入口；命中后不导入或启动 GUI。"""
    from core.computer.browser_backend import WORKER_ARGV_FLAG

    if WORKER_ARGV_FLAG not in sys.argv:
        return False
    sys.argv.remove(WORKER_ARGV_FLAG)
    from core.computer.browser_worker import main as worker_main

    raise SystemExit(worker_main())


_dispatch_browser_worker_argv()

# 兜底：安装版是 console=False 的 GUI 子系统程序，本进程没有控制台。第三方库
# （mcp SDK 经 anyio 启动 stdio MCP 服务器）启动控制台子进程时无处传
# creationflags，Windows 会弹出可见的控制台窗口；这里尽早统一兜底，且仅在
# 无控制台时生效（源码调试/CLI 版行为不变）。
from core.gui_lifecycle import hide_child_console_windows

hide_child_console_windows()

import webview
from gui_bridge import ApiBridge
from core.gui_lifecycle import ApplicationLifecycle
from core.gui_runtime_check import check_webview2_runtime, warn_render_failure
from core.gui_theme import ThemeError, get_repository as get_gui_theme_repository

logger = logging.getLogger("gui_main")
# 单实例互斥体句柄的模块级引用：句柄一旦被 GC 回收，Windows 会自动释放
# 互斥体，单实例保护即失效，因此必须持有引用直到进程退出。
_SINGLETON_MUTEX = None

_INSTANCE_INFO_NAME = "gui_instance.json"
# faulthandler 的输出流必须由模块级变量持有：一旦被 GC 回收，文件句柄关闭，
# 原生崩溃发生时就再也写不出任何栈（而它恰恰只在崩溃瞬间才写）。
_CRASH_LOG_STREAM = None


def _data_dir() -> Path:
    from core.data_paths import get_data_dir

    return get_data_dir()


_HTTP_PORT_FROZEN = 42001
_HTTP_PORT_SOURCE = 42002


def _frontend_http_port() -> int:
    return _HTTP_PORT_FROZEN if getattr(sys, "frozen", False) else _HTTP_PORT_SOURCE


def _webview_start_options() -> dict:
    return {
        "debug": _debug_enabled(),
        "private_mode": False,
        "storage_path": str(_data_dir() / "webview"),
        "http_port": _frontend_http_port(),
    }


def _write_instance_info():
    try:
        info = {
            "pid": os.getpid(),
            "exe": sys.executable,
            "argv": sys.argv,
            "python": sys.version.split()[0],
            "started_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        target = _data_dir() / _INSTANCE_INFO_NAME
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        logger.debug("写入实例信息文件失败", exc_info=True)


def _read_instance_info() -> Optional[dict]:
    try:
        target = _data_dir() / _INSTANCE_INFO_NAME
        if not target.exists():
            return None
        return json.loads(target.read_text(encoding="utf-8"))
    except Exception:
        return None


def _remove_instance_info():
    try:
        target = _data_dir() / _INSTANCE_INFO_NAME
        info = _read_instance_info()
        # 只有文件仍归属本进程时才删，避免误删新接管实例的信息
        if info and info.get("pid") == os.getpid():
            target.unlink(missing_ok=True)
    except Exception:
        pass


def _configure_runtime_logging():
    try:
        import logging
        from logging.handlers import RotatingFileHandler

        log_dir = _data_dir() / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        target = log_dir / "gui-runtime.log"

        root = logging.getLogger()
        for handler in root.handlers:
            if getattr(handler, "_ycode_gui_runtime_handler", False):
                return
        handler = RotatingFileHandler(
            target, maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8"
        )
        setattr(handler, "_ycode_gui_runtime_handler", True)
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s [%(name)s] %(message)s")
        )
        handler.setLevel(logging.INFO)
        root.addHandler(handler)
        if root.level == logging.NOTSET or root.level > logging.INFO:
            root.setLevel(logging.INFO)

        logger = logging.getLogger("gui_main")

        def _excepthook(exc_type, exc, tb):
            logger.error("未捕获异常", exc_info=(exc_type, exc, tb))

        def _thread_excepthook(args):
            logger.error(
                "线程 %s 未捕获异常",
                getattr(args.thread, "name", "?"),
                exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
            )

        sys.excepthook = _excepthook
        threading.excepthook = _thread_excepthook
        logger.info("GUI 运行日志初始化: %s", target)
        _enable_faulthandler(log_dir)
    except Exception:
        # 日志初始化失败绝不能影响启动
        pass


def _enable_faulthandler(log_dir: Path) -> None:
    """原生层崩溃（段错误/访问违例）唯一能留下痕迹的手段。

    sys.excepthook / threading.excepthook 只覆盖 Python 栈，原生栈崩溃时
    解释器直接消失，一行日志都不会写——这正是「日志戛然而止、无 WER、
    系统日志干净」的典型成因。faulthandler 由解释器在信号处理里直接写栈，
    不经过 logging，因此必须独立持有文件流。
    """
    global _CRASH_LOG_STREAM
    if _CRASH_LOG_STREAM is not None:
        return
    try:
        import faulthandler

        stream = open(log_dir / "gui-crash.log", "a", encoding="utf-8", buffering=1)
        stream.write(
            f"\n===== 进程启动 PID={os.getpid()} {time.strftime('%Y-%m-%d %H:%M:%S')} =====\n"
        )
        stream.flush()
        faulthandler.enable(file=stream, all_threads=True)
        _CRASH_LOG_STREAM = stream
        logger.info("已启用 faulthandler（原生崩溃栈将写入 %s）", stream.name)
    except Exception:
        logger.debug("启用 faulthandler 失败（原生崩溃将无法取证）", exc_info=True)


def _pid_running(pid: int) -> bool:
    """判断进程是否仍存活（区分「上次残留」与「另一实例正在运行」）。"""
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


def _report_previous_run_state() -> None:
    """启动最早期的「上次是否走完退出收尾」判定。

    实例信息文件只在正常退出时删除（_remove_instance_info），因此它残留在
    磁盘上就等价于「上次进程是被从底下抽走的」：原生崩溃、os._exit、外部
    强杀都会留下它。必须在 _acquire_single_instance() 覆盖该文件之前调用。
    """
    try:
        info = _read_instance_info()
        if not info:
            return
        prev_pid = info.get("pid")
        if not isinstance(prev_pid, int) or prev_pid <= 0:
            return
        if prev_pid == os.getpid() or _pid_running(prev_pid):
            return
        logger.warning(
            "检测到上一次运行未正常退出（无退出收尾）: PID=%s exe=%s started_at=%s"
            " —— 原生崩溃/强制结束/安装更新硬退出都会留下该痕迹；"
            "若 gui-crash.log 同时有记录，则基本可判定为原生层崩溃",
            prev_pid,
            info.get("exe"),
            info.get("started_at"),
        )
    except Exception:
        logger.debug("检测上次运行状态失败", exc_info=True)


def _clear_stale_webview_cache():
    try:
        index_path = os.path.join(_get_base_dir(), "frontend", "dist", "index.html")
        if not os.path.exists(index_path):
            return
        stat = os.stat(index_path)
        fingerprint = f"{int(stat.st_mtime)}:{stat.st_size}"
        marker = _data_dir() / "webview" / "dist_fingerprint.txt"
        marker.parent.mkdir(parents=True, exist_ok=True)
        if marker.exists() and marker.read_text(encoding="utf-8").strip() == fingerprint:
            return
        default_root = _data_dir() / "webview" / "EBWebView" / "Default"
        for cache_name in ("Cache", "Code Cache", "GPUCache"):
            shutil.rmtree(default_root / cache_name, ignore_errors=True)
        marker.write_text(fingerprint, encoding="utf-8")
        logger.info("检测到前端产物更新（%s），已清理 WebView2 缓存", fingerprint)
    except Exception:
        logger.debug("清理 WebView2 缓存失败（不影响启动）", exc_info=True)


# 前端产物运行期监控参数：每 2 秒采样一次；发现与基线不同后等 1.5 秒复核
# （vite build 会先清理/覆盖 dist，期间存在"文件缺失或指纹抖动"的中间态，
# 必须等构建落盘、复核指纹稳定后才视为有效变更）。
_DIST_WATCH_INTERVAL_SECONDS = 2.0
_DIST_WATCH_CONFIRM_SECONDS = 1.5


def _frontend_dist_fingerprint():
    try:
        index_path = os.path.join(_get_base_dir(), "frontend", "dist", "index.html")
        stat = os.stat(index_path)
    except OSError:
        return None
    return (int(stat.st_mtime), stat.st_size)


def _frontend_dist_watch_loop(
    sampler=None,
    emit=None,
    stop_event=None,
    sleep_fn=None,
    interval=_DIST_WATCH_INTERVAL_SECONDS,
    confirm_seconds=_DIST_WATCH_CONFIRM_SECONDS,
):
    sampler = sampler or _frontend_dist_fingerprint
    emit = emit if emit is not None else (lambda _fingerprint: None)
    sleep_fn = sleep_fn or time.sleep

    def _stopped() -> bool:
        return stop_event is not None and stop_event.is_set()

    def _wait(seconds: float) -> bool:
        if stop_event is not None:
            return bool(stop_event.wait(seconds))
        sleep_fn(seconds)
        return False

    baseline = sampler()
    while not _stopped():
        if _wait(interval):
            return
        current = sampler()
        if current == baseline:
            continue
        if _wait(confirm_seconds):
            return
        confirmed = sampler()
        if confirmed is None or confirmed != current:
            continue
        baseline = confirmed
        fingerprint = f"{confirmed[0]}:{confirmed[1]}"
        logger.info("检测到前端产物运行期更新（%s），已通知前端刷新", fingerprint)
        try:
            emit(fingerprint)
        except Exception:
            logger.exception("推送前端产物更新事件失败")


def _start_frontend_dist_watchdog(api):
    stop_event = threading.Event()

    def _emit(fingerprint: str) -> None:
        # 后台线程安全：emit_event 内部走 _queue_js_payload 单消费者派发
        api.emit_event("frontend_dist_updated", {"fingerprint": fingerprint})

    def _watch():
        try:
            _frontend_dist_watch_loop(emit=_emit, stop_event=stop_event)
        except Exception:
            # 监控是 best-effort：线程异常绝不能影响 GUI 主流程
            logger.exception("前端产物运行期监控线程异常退出")

    try:
        threading.Thread(target=_watch, daemon=True, name="gui-dist-watchdog").start()
    except Exception:
        logger.exception("启动前端产物监控线程失败（前端将不会感知运行期重建）")
    return stop_event


def is_port_open(host="127.0.0.1", port=5173) -> bool:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.settimeout(0.5)
            return s.connect_ex((host, port)) == 0
        finally:
            s.close()
    except Exception:
        return False

def _is_ycode_vite_dev_server(url: str = "http://127.0.0.1:5173", timeout: float = 1.0) -> bool:
    try:
        from urllib.request import urlopen
        with urlopen(url, timeout=timeout) as resp:
            # 只读取前 8KB，避免大响应拖慢启动
            body = resp.read(8192).decode("utf-8", errors="ignore").lower()
        # 使用应用专属标记；通用的 /@vite/client 不能证明页面属于星瑶Code。
        return (
            '<meta name="application-name" content="xingyaocode"' in body
            or '<meta name="application-name" content="y-code"' in body
        )
    except Exception:
        return False


def _get_base_dir() -> str:
    """获取资源根目录：开发模式为脚本所在目录，PyInstaller 打包后为 _internal 目录。"""
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.dirname(os.path.abspath(__file__))


def _frontend_missing_dialog(message: str) -> bool:
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(
                None,
                message,
                "星瑶Code · 启动失败",
                0x10 | 0x00040000,
            )
            return True
        except Exception:
            logger.exception("前端入口缺失告警弹窗失败（回退 stderr）")
    try:
        print(message, file=sys.stderr)
    except Exception:
        pass
    return False


def get_frontend_url() -> str:
    # 1. 优先检查 Vite 实时热更新开发服务 (http://localhost:5173)
    #    仅限源码开发模式：打包后的安装版绝不能走这条——用户机器上任何
    #    项目的 Vite dev server（含旧版 ycode 自己的）都会被当作前端加载，
    #    表现为“装了新版打开还是旧界面”（_is_ycode_vite_dev_server 的
    #    vite 特征判断任何 Vite 项目都能通过）。
    if not getattr(sys, "frozen", False) and is_port_open("127.0.0.1", 5173) and _is_ycode_vite_dev_server():
        print("Detected Vite dev server running at http://127.0.0.1:5173, loading HMR live version...")
        return "http://127.0.0.1:5173"

    base_dir = _get_base_dir()
    dist_path = os.path.abspath(os.path.join(base_dir, "frontend", "dist", "index.html"))
    if os.path.exists(dist_path):
        print(f"Loading compiled Vue 3 production dist from: {dist_path}")
        return dist_path

    # 3. 两个入口都不存在：启动无法继续。绝不能只 print+exit——打包版没有
    #    控制台（console=False），用户看到的是"双击无反应"。先弹不依赖 WebView
    #    的原生告警（含期望路径与修复建议），再退出。
    print(f"Error: No valid frontend entry point found!", file=sys.stderr)
    logger.error(
        "未找到前端入口（期望 %s）",
        os.path.join(base_dir, "frontend", "dist", "index.html"),
    )
    _frontend_missing_dialog(
        "未找到前端入口文件，星瑶Code 无法启动。\n\n"
        f"期望的前端入口：\n{dist_path}\n"
        "（即程序目录下的 frontend/dist/index.html）\n\n"
        "请重新安装 星瑶Code；如果是源码运行，请在 frontend 目录执行\n"
        "npm install 后 npm run build 重新构建前端产物。\n\n"
        f"运行日志：{_data_dir() / 'logs' / 'gui-runtime.log'}"
    )
    sys.exit(1)


def _initial_gui_theme() -> dict:
    try:
        theme = get_gui_theme_repository().get_active()
        return {
            "appearance": theme["appearance"],
            "background": theme["tokens"]["background_app"],
        }
    except ThemeError as error:
        logger.error("启动 GUI 主题无效: %s", error.as_dict())
        startup_error = error
    except (OSError, IOError) as error:
        logger.exception("启动 GUI 主题读取遇到 I/O 错误")
        startup_error = ThemeError("theme_io_failed", "gui_theme_id", str(error))
    except Exception:
        logger.exception("启动 GUI 主题读取发生未预期错误")
        startup_error = ThemeError(
            "theme_operation_failed", "gui_theme_id", "读取启动 GUI 主题失败",
        )
    return {
        "appearance": "dark",
        "background": "#1a1a18",
        "error": startup_error.as_dict(),
    }


def _build_gui_theme_fragment(gui_theme: dict) -> str:
    fragment = (
        f"theme={gui_theme['appearance']}"
        f"&bg={gui_theme['background'].lstrip('#')}"
    )
    # Win10 无 DWMWA_BORDER_COLOR 可隐藏 frameless 外框（core/frameless.py），
    # 前端据 os=win10 补 1px CSS 内边框勾勒窗口边界；Win11 由 DWM 阴影+圆角
    # 勾勒边界，无需标记。getattr 防御：getwindowsversion 仅 Windows 存在。
    get_win_ver = getattr(sys, "getwindowsversion", None)
    if get_win_ver is not None and get_win_ver().build < 22000:
        fragment += "&os=win10"
    if gui_theme.get("error") is not None:
        fragment += "&gui_theme_error=1"
    return fragment


def _debug_enabled() -> bool:
    """开发者工具开关：设置环境变量 YCODE_GUI_DEBUG=1 即可打开调试控制台。"""
    return os.environ.get("YCODE_GUI_DEBUG", "").strip().lower() in ("1", "true", "yes", "on")


def _start_preload_thread():
    import threading

    def _preload():
        try:
            from core.llm import _token_counter, _supports_vision
            model = None
            try:
                from core.model_manager import get_active_model
                model = (get_active_model() or {}).get("litellm_model")
            except Exception:
                pass
            try:
                _token_counter(
                    model or "openai/gpt-4o-mini",
                    [{"role": "user", "content": "预热"}],
                )
            except Exception:
                pass
            try:
                if model:
                    _supports_vision(model)
            except Exception:
                pass
        except Exception:
            # 预热失败绝不能影响启动：首个回合会按原有惰性路径加载
            pass

    threading.Thread(target=_preload, daemon=True, name="gui-preload").start()


def _acquire_single_instance() -> bool:
    if sys.platform != "win32":
        return False
    import ctypes
    from ctypes import wintypes
    import time

    ERROR_ALREADY_EXISTS = 183
    kernel32 = ctypes.windll.kernel32
    user32 = ctypes.windll.user32

    # Local 域（登录会话内可见）：避免 Global 域需要管理员权限创建互斥体。
    # 命名含项目标识即可，升级安装不改变名字，保证新旧版本互相排斥。
    mutex_name = "Local\\YCODE_GUI_SINGLETON"
    mutex = kernel32.CreateMutexW(None, False, mutex_name)
    if not mutex:
        logger.warning("创建单实例互斥体失败，跳过单实例保护（启动将不受限制）")
        return False

    global _SINGLETON_MUTEX
    _SINGLETON_MUTEX = mutex

    if kernel32.GetLastError() != ERROR_ALREADY_EXISTS:
        _write_instance_info()
        return False

    existing = _read_instance_info()
    if existing:
        logger.warning(
            "检测到已有实例（互斥体被持有）: PID=%s exe=%s python=%s started=%s",
            existing.get("pid"),
            existing.get("exe"),
            existing.get("python"),
            existing.get("started_at"),
        )
    else:
        logger.warning("检测到已有实例（互斥体被持有），但无实例信息文件（可能是旧版本实例）")

    # 优先通过本地网关 /api/ui/show 通知已有后台宿主唤起/重建前端窗口（方案 2 秒开）
    try:
        import urllib.request
        from core.serve.daemon import discover_running_daemon

        running = discover_running_daemon(timeout=1.0)
        if running and running.get("port") and running.get("token"):
            req = urllib.request.Request(
                f"http://{running.get('host', '127.0.0.1')}:{int(running['port'])}/api/ui/show",
                method="POST",
                headers={"Authorization": f"Bearer {running['token']}"},
            )
            with urllib.request.urlopen(req, timeout=2.0) as resp:
                if resp.status == 200:
                    logger.info("检测到已有实例，已通知后台唤起主窗口，本实例退出")
                    return True
    except Exception:
        pass

    def _find_instance_hwnd():
        title = "星瑶Code · 星瑶"
        found = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def _cb(hwnd, lparam):
            length = user32.GetWindowTextLengthW(hwnd)
            if length > 0:
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                if buf.value == title:
                    found.append(hwnd)
                    return False
            return True

        user32.EnumWindows(_cb, 0)
        return found[0] if found else 0

    hwnd = _find_instance_hwnd()
    if hwnd:
        user32.ShowWindow(hwnd, 9)
        user32.SetForegroundWindow(hwnd)
        logger.info("检测到已有实例，已唤起其主窗口，本实例退出")
        return True

    logger.warning("检测到已有实例但主窗口未创建，等待窗口出现或旧实例退出...")
    WAIT_OBJECT_0 = 0
    WAIT_ABANDONED = 0x80
    deadline = time.time() + 20
    while time.time() < deadline:
        hwnd = _find_instance_hwnd()
        if hwnd:
            user32.ShowWindow(hwnd, 9)
            user32.SetForegroundWindow(hwnd)
            logger.info("检测到已有实例（等待后窗口已创建），已唤起其主窗口，本实例退出")
            return True
        wait_result = kernel32.WaitForSingleObject(mutex, 0)
        if wait_result in (WAIT_OBJECT_0, WAIT_ABANDONED):
            logger.info("旧实例已退出并释放互斥锁，本实例接管启动")
            _write_instance_info()
            return False
        time.sleep(0.5)

    # 20 秒后窗口仍未出现且互斥锁未释放：前一个实例很可能卡在加载页。
    # 弹窗提示用户，不要静默退出（避免用户以为"双击没反应"）。
    logger.warning("检测到已有实例但主窗口始终未创建，弹窗提示用户")
    user32.MessageBoxW(
        0,
        "检测到 星瑶Code 已在运行，但主窗口当前不可见。\n\n"
        "如果右下角托盘已有 星瑶Code 图标，请右键托盘图标选择“显示主窗口”。\n"
        "如果程序卡死在启动页面，请稍后从托盘菜单退出后重新启动。",
        "星瑶Code · 星瑶",
        0x40,
    )
    return True


class WindowHostApi:
    """桌面 WebView2 极薄原生窗口壳：仅暴露 9 个无边框窗口方法。"""

    def __init__(self, bridge=None, window=None, lifecycle=None):
        self._bridge = bridge
        self._window = window
        self._lifecycle = lifecycle
        self._frameless_maximized = False
        self._shell = None
        if bridge is None:
            from core.ui_shell import UiShellHostApi

            self._shell = UiShellHostApi(window=window)

    def set_window(self, window) -> None:
        self._window = window
        if self._shell is not None:
            self._shell.attach_window(window)

    def set_lifecycle(self, lifecycle) -> None:
        self._lifecycle = lifecycle

    def window_minimize(self):
        if self._bridge is not None:
            return self._bridge.window_minimize()
        if self._shell is not None:
            return self._shell.window_minimize()
        try:
            if self._window is not None:
                self._window.minimize()
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def window_toggle_maximize(self):
        if self._bridge is not None:
            return self._bridge.window_toggle_maximize()
        if self._shell is not None:
            return self._shell.window_toggle_maximize()
        try:
            if self._window is None:
                return {"ok": False, "error": "窗口未就绪"}
            if self._frameless_maximized:
                self._window.restore()
            else:
                self._window.maximize()
            self._frameless_maximized = not self._frameless_maximized
            return {"ok": True, "maximized": self._frameless_maximized}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def window_native_maximize(self):
        if self._bridge is not None:
            return self._bridge.window_native_maximize()
        if self._shell is not None:
            return self._shell.window_native_maximize()
        return self.window_toggle_maximize()

    def window_close(self):
        if self._bridge is not None:
            return self._bridge.window_close()
        try:
            if self._lifecycle is not None:
                self._lifecycle.exit_application()
            elif self._window is not None:
                self._window.destroy()
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def window_confirm_close(self, choice: str):
        if self._bridge is not None:
            return self._bridge.window_confirm_close(choice)
        if choice in ("exit", "background") and self._lifecycle is not None:
            if choice == "background" and self._window is not None:
                self._window.hide()
            else:
                self._lifecycle.exit_application()
        return {"ok": True}

    def window_is_maximized(self):
        if self._bridge is not None:
            return self._bridge.window_is_maximized()
        if self._shell is not None:
            return self._shell.window_is_maximized()
        return {"ok": True, "maximized": bool(self._frameless_maximized)}

    def window_begin_drag(self):
        if self._bridge is not None:
            return self._bridge.window_begin_drag()
        if self._shell is not None:
            return self._shell.window_begin_drag()
        return {"ok": False, "error": "drag unavailable"}

    def window_begin_resize(self, edge: str):
        if self._bridge is not None:
            return self._bridge.window_begin_resize(edge)
        if self._shell is not None:
            return self._shell.window_begin_resize(edge)
        return {"ok": False, "error": "resize unavailable"}

    def set_titlebar_theme(self, dark: bool):
        if self._bridge is not None:
            return self._bridge.set_titlebar_theme(dark)
        if self._shell is not None:
            return self._shell.set_titlebar_theme(dark)
        return {"ok": True}


def _build_desktop_frontend_url(
    base_url: str,
    token: str,
    gui_theme: dict,
    *,
    fast_open: bool = False,
) -> str:
    clean_base = str(base_url or "").rstrip("/")
    frag = _build_gui_theme_fragment(gui_theme)
    extra = "&fast_open=1" if fast_open else ""
    return f"{clean_base}/?local_token={token}{extra}#{frag}"


def _open_daemon_in_browser(host: str, port: int, token: str) -> None:
    try:
        import webbrowser

        webbrowser.open(f"http://{host}:{port}/?local_token={token}")
    except Exception:
        logger.warning("在浏览器中打开 Daemon 页面失败", exc_info=True)


def _create_main_window(api, url: str, gui_theme: dict):
    """创建主窗口，并从源头禁用 pywebview 的 1px DWM frame 延伸。"""
    return webview.create_window(
        title="星瑶Code · 星瑶",
        url=url,
        js_api=api,
        width=1178,
        height=840,
        min_size=(960, 640),
        text_select=True,
        confirm_close=False,
        background_color=gui_theme["background"],
        frameless=True,
        easy_drag=False,
        # 默认 shadow=True 会先 DwmExtendFrameIntoClientArea(1px)，形成固定灰线。
        # WS_THICKFRAME 稍后仍提供系统阴影、Snap 与动画语义。
        shadow=False,
    )


def _startup_computer_runtime() -> None:
    try:
        from core.computer.runtime import (
            attach_preview_publisher,
            start_computer_runtime,
        )

        attach_preview_publisher(start_computer_runtime())
    except Exception:
        logger.exception("启动电脑操控运行时失败（电脑操控保持不可用）")


def _shutdown_computer_runtime() -> None:
    try:
        from core.computer.runtime import shutdown_process_computer_runtime

        shutdown_process_computer_runtime("gui_exit")
    except Exception:
        logger.exception("退出时关闭电脑操控运行时失败")


def _finalize_gui_exit(lifecycle) -> None:
    logger.info("GUI 退出收尾开始（drain 回合线程与电脑操控运行时）")
    lifecycle.finalize()
    _shutdown_computer_runtime()
    logger.info("GUI 退出收尾完成")


def _audit_config_keys() -> None:
    """T2 配置未知键自检：默认仅写 GUI 运行日志（现有警告通道）；
    strict_config=true 时原生弹窗报错并拒绝启动（严格模式的配置错误必须用户可见）。"""
    try:
        from config import UnknownConfigKeysError, audit_config_keys

        audit_config_keys()
    except UnknownConfigKeysError as error:
        logger.error("配置校验失败（strict_config=true）：%s", error)
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(
                None,
                "config.json 存在未知配置键，且已开启严格校验（strict_config=true），"
                "启动已中止。\n\n"
                f"{error}\n\n"
                "请修正或删除这些键后重新启动。",
                "星瑶Code · 配置错误",
                0x10 | 0x00040000,
            )
        except Exception:
            logger.exception("配置错误告警弹窗失败")
        sys.exit(1)
    except Exception:
        # 自检属于 best-effort 诊断，自身故障绝不能反过来阻断启动
        logger.debug("配置未知键自检失败（忽略）", exc_info=True)


def main():
    if _BOOTSTRAP_ERROR:
        try:
            if sys.platform == "win32":
                import ctypes

                ctypes.windll.user32.MessageBoxW(None, _BOOTSTRAP_ERROR, "星瑶Code · 数据目录异常", 0x10 | 0x00040000)
        except Exception:
            pass
        sys.exit(2)
    try:
        from core.data_migration import bootstrap_user_data_dir

        migration_outcome = bootstrap_user_data_dir()
    except Exception as exc:
        msg = f"用户数据目录检查失败，已暂停启动以免覆盖数据：{exc}"
        try:
            if sys.platform == "win32":
                import ctypes

                ctypes.windll.user32.MessageBoxW(None, msg, "星瑶Code · 数据目录异常", 0x10 | 0x00040000)
        except Exception:
            pass
        sys.exit(2)
    if migration_outcome is not None and migration_outcome.block_writes:
        if migration_outcome.status in (
            "dual_dir_conflict",
            "recovery_needed",
            "target_missing_recovery",
        ):
            try:
                from core.migration_worker import show_startup_recovery_dialog

                if show_startup_recovery_dialog(migration_outcome) == "resolved":
                    migration_outcome = bootstrap_user_data_dir(force=True)
                    # 模块导入期 config/gui_bridge 等已按恢复前目录绑定常量；
                    # 若用户在恢复窗口改选了另一个数据目录，必须以新目录重启进程，
                    # 否则各模块会产生脑裂写入（继续向被拒绝目录写库/配置）。
                    if migration_outcome is not None and not migration_outcome.block_writes:
                        try:
                            import config as _cfg_mod

                            bound_dir = os.path.normcase(os.path.abspath(str(_cfg_mod.YCODE_DIR)))
                            chosen_dir = os.path.normcase(os.path.abspath(str(migration_outcome.active_dir)))
                            if bound_dir != chosen_dir:
                                from core.data_paths import ACTIVE_DATA_DIR_ENV

                                env = os.environ.copy()
                                env[ACTIVE_DATA_DIR_ENV] = str(migration_outcome.active_dir)
                                cmd = (
                                    [sys.executable, *sys.argv[1:]]
                                    if getattr(sys, "frozen", False)
                                    else [sys.executable, os.path.abspath(__file__), *sys.argv[1:]]
                                )
                                subprocess.Popen(cmd, env=env, close_fds=True)
                                sys.exit(0)
                        except SystemExit:
                            raise
                        except Exception:
                            logger.warning("恢复后重启以刷新数据目录绑定失败", exc_info=True)
            except Exception:
                pass
        if migration_outcome is not None and migration_outcome.block_writes:
            msg = migration_outcome.notice or migration_outcome.detail or "用户数据目录需要人工处理，启动已暂停。"
            try:
                if sys.platform == "win32":
                    import ctypes

                    ctypes.windll.user32.MessageBoxW(None, msg, "星瑶Code · 数据迁移提示", 0x30 | 0x00040000)
            except Exception:
                pass
            sys.exit(2)
    _configure_runtime_logging()
    if sys.platform == "win32":
        try:
            import ctypes

            # 必须在 pywebview 调用 SetProcessDPIAware()（锁定为 SYSTEM_AWARE）之前
            # 启用 Per-Monitor V2，否则多显示器不同 DPI 缩放下桌面操控坐标会整体偏移。
            ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        except Exception:
            logger.debug("设置 Per-Monitor V2 DPI awareness 失败（保持默认）", exc_info=True)
    # 内嵌 WebView2 的默认内存参数：进程级环境变量注入（pywebview 的
    # edgechromium 后端以及 core.embedded_browser 直接 new 的控件都会读到它）。
    # 必须用 setdefault——用户系统里已有的 WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS
    # 优先，绝不覆盖；参数串的唯一数据源是 core.embedded_browser 里的常量，这里
    # 不重复写一份字面量，避免两处漂移。只能在此处（任何 WebView2 实例化之前）
    # 注入：WebView2 环境在首次创建控件时就固化了。
    try:
        from core.embedded_browser import _DEFAULT_BROWSER_MEMORY_ARGS

        os.environ.setdefault(
            "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", _DEFAULT_BROWSER_MEMORY_ARGS
        )
    except Exception:
        logger.debug("注入 WebView2 默认内存参数失败（保持浏览器默认行为）", exc_info=True)
    logger.info(
        "GUI 进程启动: PID=%s exe=%s python=%s argv=%s",
        os.getpid(),
        sys.executable,
        sys.version.split()[0],
        sys.argv,
    )
    # 上次运行是否走完了退出收尾（必须在写新实例信息前判定，否则证据被覆盖）
    _report_previous_run_state()
    # 单实例保护：已有实例运行时直接激活其窗口并退出本进程，避免双开
    if _acquire_single_instance():
        sys.exit(0)
    _audit_config_keys()

    from core.serve.daemon import (
        discover_running_daemon,
        remove_daemon_info,
        spawn_daemon_process,
        write_daemon_info,
    )

    attach_daemon = "--attach-daemon" in sys.argv
    spawn_daemon = "--spawn-daemon" in sys.argv
    external_daemon = None
    if spawn_daemon:
        try:
            external_daemon = spawn_daemon_process()
        except Exception:
            logger.exception("拉起独立 Daemon 失败，回落同进程模式")
    elif attach_daemon:
        external_daemon = discover_running_daemon()
    else:
        candidate = discover_running_daemon()
        if candidate and candidate.get("mode") == "daemon":
            external_daemon = candidate

    gui_theme = _initial_gui_theme()
    check_webview2_runtime()

    if external_daemon is not None:
        logger.info(
            "检测到外部 Daemon (%s:%s)，桌面端以薄壳模式附着连接",
            external_daemon.get("host", "127.0.0.1"),
            external_daemon.get("port"),
        )
        d_host = str(external_daemon.get("host") or "127.0.0.1")
        d_port = int(external_daemon["port"])
        d_token = str(external_daemon["token"])
        base_entry = f"http://{d_host}:{d_port}"
        if not getattr(sys, "frozen", False) and is_port_open("127.0.0.1", 5173) and _is_ycode_vite_dev_server():
            base_entry = "http://127.0.0.1:5173"
        url = _build_desktop_frontend_url(base_entry, d_token, gui_theme)
        host_api = WindowHostApi()
        window = _create_main_window(host_api, url, gui_theme)
        host_api.set_window(window)
        lifecycle = ApplicationLifecycle(
            window,
            lambda: None,
            icon_path=os.path.join(_get_base_dir(), "assets", "ycode.ico"),
            open_in_browser=lambda: _open_daemon_in_browser(d_host, d_port, d_token),
        )
        host_api.set_lifecycle(lifecycle)
        lifecycle.start_tray()
        window.events.closing += lifecycle.on_closing

        def _register_daemon_dnd():
            try:
                body = None
                for _ in range(12):
                    if window.events.loaded.wait(timeout=5):
                        body = window.dom.get_element("body")
                        if body:
                            break
                if not body:
                    return

                def _on_body_drop(event):
                    files = event.get("dataTransfer", {}).get("files", [])
                    items = [
                        {
                            "name": f.get("name") or os.path.basename(f.get("pywebviewFullPath") or ""),
                            "path": f.get("pywebviewFullPath"),
                        }
                        for f in files
                        if f.get("pywebviewFullPath")
                    ]
                    if not items:
                        return
                    try:
                        from core.serve.cli_client import DaemonWsClient

                        cli = DaemonWsClient(d_port, d_token, host=d_host, client_kind="desktop_dnd")
                        cli.connect(timeout=2.0)
                        try:
                            cli.call("push_dropped_paths", [items], timeout=3.0)
                        finally:
                            cli.close()
                    except Exception:
                        logger.debug("外部 Daemon 拖放路径转发失败", exc_info=True)

                body.on("drop", _on_body_drop)
            except Exception:
                pass

        threading.Thread(target=_register_daemon_dnd, daemon=True, name="gui-dnd-register").start()
        from core.ui_shell_browser import start_ui_shell_browser_agent

        browser_agent = start_ui_shell_browser_agent(
            window, host=d_host, port=d_port, token=d_token
        )
        try:
            webview.start(**_webview_start_options())
        finally:
            if browser_agent is not None:
                try:
                    browser_agent.stop()
                except Exception:
                    logger.debug("关闭外部 Daemon 附着内置浏览器代理失败", exc_info=True)
            try:
                lifecycle._finalize_once()
            finally:
                _remove_instance_info()
        return

    single_process_mode = (
        "--single-process" in sys.argv
        or os.environ.get("YCODE_SINGLE_PROCESS_GUI", "").strip().lower() in ("1", "true", "yes", "on")
    )

    if not single_process_mode:
        import signal
        from core.gateway_server import LocalGateway
        from core.lan_server import PROCESS_BOOT_ID
        from core.media_server import media_server
        from core.ui_shell import BackendTrayHost, UiShellManager

        try:
            from core.mcp_client import mcp_manager
        except Exception:
            mcp_manager = None

        api = ApiBridge(mcp_manager=mcp_manager)
        _start_preload_thread()

        stop_event = threading.Event()
        local_gw = LocalGateway(bridge=api, port=_frontend_http_port(), mode="desktop_host")
        local_gw.start()
        media_server.attach_gateway(local_gw.base_url(), local_gw.local_token, path_prefix="/media")
        api.attach_local_gateway(local_gw, ws_event_primary=True)
        write_daemon_info(
            local_gw.port,
            local_gw.local_token,
            PROCESS_BOOT_ID,
            pid=os.getpid(),
            host="127.0.0.1",
            mode="desktop_host",
        )

        _clear_stale_webview_cache()
        entry_url = get_frontend_url()
        frontend_base = entry_url if entry_url.startswith("http://127.0.0.1:5173") else local_gw.base_url()

        def _shell_url(fast_open: bool) -> str:
            latest_theme = _initial_gui_theme()
            return _build_desktop_frontend_url(
                frontend_base,
                local_gw.local_token,
                latest_theme,
                fast_open=fast_open,
            )

        ui_manager = UiShellManager(
            url_provider=_shell_url,
            gateway_port_provider=lambda: local_gw.port,
            gateway_token_provider=lambda: local_gw.local_token,
            bg_color_provider=lambda: _initial_gui_theme()["background"],
            debug_provider=_debug_enabled,
        )
        local_gw._on_ui_show = lambda: ui_manager.show_or_spawn(fast_open=True)

        tray_host = BackendTrayHost(
            on_show=lambda: ui_manager.show_or_spawn(fast_open=True),
            on_open_browser=api.open_in_local_browser,
            shutdown=api.shutdown,
            stop_event=stop_event,
            ui_manager=ui_manager,
            icon_path=os.path.join(_get_base_dir(), "assets", "ycode.ico"),
        )
        api._tray_ready_flag = tray_host.is_tray_ready
        api._exit_application = tray_host.exit_application
        api._terminate_ui_shell = ui_manager.terminate_shell
        tray_host.start_tray()

        try:
            api.start_automation_engine()
        except Exception:
            logging.getLogger(__name__).exception("启动自动化调度引擎失败")

        from gui_browser_mixin import wire_embedded_browser_automation

        wire_embedded_browser_automation(api, set_default_browser=True)
        _startup_computer_runtime()
        dist_watchdog_stop = _start_frontend_dist_watchdog(api)

        logger.info("常驻后端宿主就绪 (%s)，首次拉起独立前端窗口壳", local_gw.base_url())
        ui_manager.show_or_spawn(fast_open=True)
        try:
            from core.screen_snip_native import prewarm_runtime

            prewarm_runtime()
        except Exception:
            pass

        prev_sigint = None
        installed_sigint = False
        if threading.current_thread() is threading.main_thread():
            try:
                prev_sigint = signal.getsignal(signal.SIGINT)
                signal.signal(signal.SIGINT, lambda *_a: tray_host.exit_application())
                installed_sigint = True
            except Exception:
                installed_sigint = False

        try:
            while not stop_event.is_set():
                stop_event.wait(timeout=0.5)
        finally:
            if installed_sigint and prev_sigint is not None:
                try:
                    signal.signal(signal.SIGINT, prev_sigint)
                except Exception:
                    pass
            logger.info("常驻后端宿主退出收尾开始")
            if dist_watchdog_stop is not None:
                dist_watchdog_stop.set()
            try:
                tray_host.finalize()
                _shutdown_computer_runtime()
            finally:
                remove_daemon_info(expected_pid=os.getpid())
                _remove_instance_info()
        return

    # 显式传入真正的 MCP 单例，避免桥接层拿到空的 MCP 管理器
    try:
        from core.mcp_client import mcp_manager
    except Exception:
        mcp_manager = None
    # 插件信任校验已由 core/plugin_loader 移除，这里不再注册确认回调：GUI 进程
    # 没有可交互终端，一旦有路径落到控制台 input()，提示用户看不见、等待输入会把
    # 触发刷新的回合线程永久挂住（2026-11-04 实测：plugin_manage 卡死 5.5 小时，
    # 停止按钮也无法中断）。
    api = ApiBridge(mcp_manager=mcp_manager)
    _start_preload_thread()

    from core.gateway_server import LocalGateway
    from core.lan_server import PROCESS_BOOT_ID
    from core.media_server import media_server

    local_gw = LocalGateway(bridge=api, port=_frontend_http_port(), mode="desktop")
    local_gw.start()
    media_server.attach_gateway(local_gw.base_url(), local_gw.local_token, path_prefix="/media")
    api.attach_local_gateway(local_gw, ws_event_primary=True)
    write_daemon_info(
        local_gw.port,
        local_gw.local_token,
        PROCESS_BOOT_ID,
        pid=os.getpid(),
        host="127.0.0.1",
        mode="desktop",
    )

    from gui_browser_mixin import wire_embedded_browser_automation

    wire_embedded_browser_automation(api, set_default_browser=True)

    _clear_stale_webview_cache()
    # 校验前端入口可用（未开 Vite 5173 且缺少 frontend/dist 时弹窗退出）
    entry_url = get_frontend_url()
    if entry_url.startswith("http://127.0.0.1:5173"):
        url = _build_desktop_frontend_url(entry_url, local_gw.local_token, gui_theme)
    else:
        url = _build_desktop_frontend_url(local_gw.base_url(), local_gw.local_token, gui_theme)

    host_api = WindowHostApi(bridge=api)
    window = _create_main_window(host_api, url, gui_theme)
    host_api.set_window(window)

    api.set_window(window)
    lifecycle = ApplicationLifecycle(
        window,
        api.shutdown,
        icon_path=os.path.join(_get_base_dir(), "assets", "ycode.ico"),
        has_running_work=api.has_active_turns,
        open_in_browser=lambda: api.open_in_local_browser(),
    )
    host_api.set_lifecycle(lifecycle)
    api._tray_ready_flag = lambda: lifecycle.is_tray_ready()
    api._exit_application = lifecycle.exit_application
    lifecycle.start_tray()
    window.events.closing += lifecycle.on_closing

    try:
        api.start_automation_engine()
    except Exception:
        logging.getLogger(__name__).exception("启动自动化调度引擎失败")

    _startup_computer_runtime()

    dist_watchdog_stop = _start_frontend_dist_watchdog(api)

    def _register_dnd():
        try:
            # loaded 事件 + 轮询双保险：冻结版冷启动（杀毒扫描）可能超过单次
            # wait 超时；body 拿不到时 5s 重试，最多 60s。订阅成功前
            # _dnd_state['num_listeners'] 为 0，WebView2 不放行系统拖拽（拖入无效），
            # 所以必须保证慢启动下也能完成订阅。
            body = None
            for _ in range(12):
                if window.events.loaded.wait(timeout=5):
                    body = window.dom.get_element('body')
                    if body:
                        break
                logger.info("等待页面就绪以注册拖拽订阅（冷启动慢）...")
            if not body:
                logger.error("60s 内未能注册拖拽订阅：拖放文件功能将不可用")
                return

            def _on_body_drop(event):
                files = event.get('dataTransfer', {}).get('files', [])
                items = [
                    {'name': f.get('name') or os.path.basename(f.get('pywebviewFullPath') or ''),
                     'path': f.get('pywebviewFullPath')}
                    for f in files if f.get('pywebviewFullPath')
                ]
                if not items:
                    return
                api.push_dropped_paths(items)

            body.on('drop', _on_body_drop)
        except Exception:
            pass

    threading.Thread(target=_register_dnd, daemon=True, name="gui-dnd-register").start()

    # 启动 WebView 消息主循环（默认关闭开发者工具，YCODE_GUI_DEBUG=1 时打开）
    logger.info("准备启动 WebView 消息主循环（webview.start）")
    try:
        webview.start(**_webview_start_options())
        logger.info("webview.start 已返回（窗口/消息循环结束）")
    except Exception:
        logger.exception("webview.start 异常退出（GUI 未能启动）")
        warn_render_failure(_data_dir() / "logs" / "gui-runtime.log")
    finally:
        # 退出审计锚点：这行只在 WebView 主循环正常/异常返回后才写；
        # 日志缺这行说明进程被外部强杀或解释器级崩溃，可直接据此定性。
        logger.info("GUI 主循环已退出，开始执行退出收尾（_finalize_gui_exit）")
        # 退出收尾固定顺序（Task 16）：回合级 shutdown（含取消/线程 drain）
        # 先于电脑操控运行时统一关闭；异常路径同样经过本 finally。
        # 前端产物监控线程先停：webview 主循环已结束，无前端可通知
        # （daemon=True 兜底，句柄为 None 时跳过，退出收尾不受影响）。
        if dist_watchdog_stop is not None:
            dist_watchdog_stop.set()
        try:
            _finalize_gui_exit(lifecycle)
        finally:
            remove_daemon_info(expected_pid=os.getpid())
            # 主循环已返回即视为「走到了正常收尾」：无论收尾本身是否抛异常，
            # 都必须清掉实例标记，否则下次启动会被误报为「上次未正常退出」。
            _remove_instance_info()

if __name__ == "__main__":
    try:
        from core.net_env import sanitize_dead_local_proxy

        sanitize_dead_local_proxy()
    except Exception:
        pass
    main()

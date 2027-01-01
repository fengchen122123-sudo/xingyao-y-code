"""星瑶Code 独立用户数据迁移工作进程与启动异常轻量恢复界面。

职责边界：
- 仅依赖 Python 标准库与 core.data_paths / core.data_migration，绝不导入 config / core.memory / webview；
- 只接收 --tx-id（与状态区登记的事务比对），绝不接收任意源/目标路径参数；
- 复用当前普通用户身份运行，绝不请求管理员提权或修改 ACL。
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Optional

from core.data_migration import (
    STAGE_QUEUED,
    _pid_alive,
    _read_tx_marker_lightweight,
    is_migration_cancel_requested,
    recover_interrupted_migration,
    request_migration_cancel,
    run_user_data_migration,
    set_selected_data_root,
    write_migration_progress,
)
from core.data_paths import ACTIVE_DATA_DIR_ENV, get_migration_state_dir

WORKER_ARGV_FLAG = "--ycode-migrate-worker"


def _wait_parent_exit(
    parent_pid: int,
    wait_pids: Optional[list[int]] = None,
    timeout: float = 15.0,
) -> None:
    self_pid = os.getpid()
    pending: list[int] = []
    for raw_pid in (parent_pid, *(wait_pids or ())):
        if isinstance(raw_pid, int) and raw_pid > 0 and raw_pid != self_pid and raw_pid not in pending:
            pending.append(raw_pid)
    if not pending:
        return
    deadline = time.monotonic() + max(1.0, float(timeout))
    while time.monotonic() < deadline:
        if all(not _pid_alive(pid) for pid in pending):
            return
        time.sleep(0.15)


def _relaunch_app() -> None:
    root_dir = Path(__file__).resolve().parent.parent
    if getattr(sys, "frozen", False):
        cmd = [sys.executable]
    else:
        cmd = [sys.executable, str(root_dir / "gui_main.py")]

    env = os.environ.copy()
    env.pop(ACTIVE_DATA_DIR_ENV, None)
    kwargs: dict[str, Any] = {"env": env}
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        )
    else:
        kwargs["start_new_session"] = True
    try:
        subprocess.Popen(cmd, **kwargs)
    except Exception:
        pass


def _run_worker_with_tk(
    tx_id: str,
    parent_pid: int,
    relaunch: bool,
    wait_pids: Optional[list[int]] = None,
) -> int:
    import tkinter as tk
    from tkinter import ttk

    root = tk.Tk()
    root.title("星瑶Code · 数据目录迁移")
    root.geometry("460x210")
    root.resizable(False, False)

    status_var = tk.StringVar(value="正在等待主程序释放文件句柄…")
    detail_var = tk.StringVar(value="迁移期间已暂停后台任务，完成后将自动重启。")
    result_box: dict[str, Any] = {"outcome": None, "code": 0}
    cancel_evt = threading.Event()

    frame = ttk.Frame(root, padding=20)
    frame.pack(fill="both", expand=True)

    ttk.Label(frame, text="正在迁移星瑶用户数据", font=("Microsoft YaHei UI", 12, "bold")).pack(
        anchor="w"
    )
    ttk.Label(frame, textvariable=status_var, wraplength=410).pack(anchor="w", pady=(10, 4))
    ttk.Label(frame, textvariable=detail_var, wraplength=410).pack(anchor="w", pady=(0, 10))

    pbar = ttk.Progressbar(frame, mode="indeterminate", maximum=100)
    pbar.pack(fill="x", pady=(0, 12))
    pbar.start(12)

    btn_row = ttk.Frame(frame)
    btn_row.pack(fill="x")
    cancel_btn = ttk.Button(
        btn_row,
        text="取消迁移",
        command=lambda: (
            cancel_evt.set(),
            request_migration_cancel(tx_id),
            status_var.set("正在安全点取消迁移…"),
            cancel_btn.config(state="disabled"),
        ),
    )
    cancel_btn.pack(side="right")

    def _on_progress(snap: dict[str, Any]) -> None:
        label = str(snap.get("label") or "")
        pct = snap.get("percent")
        cancellable = bool(snap.get("cancellable", True))

        def _apply():
            if label:
                status_var.set(label)
            if isinstance(pct, (int, float)):
                pbar.stop()
                pbar.configure(mode="determinate", value=max(0, min(100, int(pct))))
            if not cancellable:
                cancel_btn.config(state="disabled")

        try:
            root.after(0, _apply)
        except Exception:
            pass

    def _worker_thread() -> None:
        _wait_parent_exit(parent_pid, wait_pids=wait_pids, timeout=15.0)
        outcome = run_user_data_migration(
            tx_id_override=tx_id,
            progress_callback=_on_progress,
            cancel_check=lambda: cancel_evt.is_set() or is_migration_cancel_requested(tx_id),
        )
        result_box["outcome"] = outcome
        result_box["code"] = 0 if not outcome.block_writes else 2

        def _finish_ui():
            pbar.stop()
            if outcome.status in ("migrated", "already_new", "cleanup_pending"):
                status_var.set("迁移已完成，正在重新启动星瑶Code…")
                detail_var.set(str(outcome.active_dir))
                pbar.configure(mode="determinate", value=100)
                cancel_btn.config(state="disabled")
                root.after(450, root.destroy)
            elif outcome.status == "cancelled":
                status_var.set("已取消迁移，原数据保持不变")
                detail_var.set("正在返回原数据目录…")
                cancel_btn.config(text="关闭", state="normal", command=root.destroy)
                root.after(700, root.destroy)
            else:
                status_var.set(outcome.notice or "迁移未能完成，已安全保留原数据")
                detail_var.set(outcome.detail or "")
                cancel_btn.config(text="关闭", state="normal", command=root.destroy)

        try:
            root.after(0, _finish_ui)
        except Exception:
            pass

    threading.Thread(target=_worker_thread, daemon=True, name="migration-worker").start()
    root.mainloop()

    if relaunch and result_box.get("outcome") is not None:
        _relaunch_app()
    return int(result_box.get("code") or 0)


def run_worker_main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="xingyaocode-migrate-worker", add_help=False)
    parser.add_argument("--tx-id", required=True)
    parser.add_argument("--parent-pid", type=int, default=0)
    parser.add_argument("--wait-pid", dest="wait_pids", action="append", type=int, default=[])
    parser.add_argument("--relaunch", action="store_true")
    parser.add_argument("--no-ui", action="store_true")
    args, _unknown = parser.parse_known_args(argv)

    state_dir = get_migration_state_dir()
    marker = _read_tx_marker_lightweight(state_dir)
    if marker is not None:
        marker_tx = str(marker.get("tx_id") or "")
        marker_stage = str(marker.get("stage") or "")
        if marker_tx and marker_tx != args.tx_id and marker_stage == STAGE_QUEUED:
            write_migration_progress(
                {
                    "tx_id": args.tx_id,
                    "stage": "rejected",
                    "label": "迁移事务标识不匹配，已拒绝执行",
                    "in_progress": False,
                    "cancellable": False,
                }
            )
            return 2

    if not args.no_ui:
        try:
            return _run_worker_with_tk(
                args.tx_id,
                int(args.parent_pid or 0),
                bool(args.relaunch),
                wait_pids=list(args.wait_pids or []),
            )
        except Exception:
            pass

    _wait_parent_exit(int(args.parent_pid or 0), wait_pids=list(args.wait_pids or []), timeout=15.0)
    outcome = run_user_data_migration(
        tx_id_override=args.tx_id,
        cancel_check=lambda: is_migration_cancel_requested(args.tx_id),
    )
    if args.relaunch:
        _relaunch_app()
    return 0 if not outcome.block_writes else 2


def show_startup_recovery_dialog(outcome) -> Optional[str]:
    """启动阶段发现真实双目录冲突或中断恢复时展示轻量恢复窗口（绝不自动建空库或删旧数据）。

    返回 'resolved' 表示已恢复/用户已明确选择目录，主进程可重新 select_startup_data_dir；
    返回 None 表示用户取消或无法交互，主进程应安全退出而不写入未确认数据库。
    """
    try:
        import tkinter as tk
        from tkinter import ttk
    except Exception:
        return None

    status = str(getattr(outcome, "status", "") or "")
    detail = str(getattr(outcome, "detail", "") or getattr(outcome, "notice", "") or "")
    decision: dict[str, Optional[str]] = {"action": None}

    root = tk.Tk()
    root.title("星瑶Code · 数据目录核对")
    root.geometry("500x260")
    root.resizable(False, False)

    frame = ttk.Frame(root, padding=20)
    frame.pack(fill="both", expand=True)

    title_text = (
        "发现两份星瑶数据目录"
        if status == "dual_dir_conflict"
        else "检测到未完成或异常的数据迁移"
    )
    ttk.Label(frame, text=title_text, font=("Microsoft YaHei UI", 12, "bold")).pack(anchor="w")
    ttk.Label(
        frame,
        text=detail or "为保护您的对话和配置数据，已暂停写入并保留现有目录。",
        wraplength=450,
    ).pack(anchor="w", pady=(10, 14))

    btn_row = ttk.Frame(frame)
    btn_row.pack(fill="x", pady=(8, 0))

    def _pick(choice: str) -> None:
        try:
            set_selected_data_root(choice)
            decision["action"] = "resolved"
        except Exception:
            decision["action"] = None
        root.destroy()

    def _recover() -> None:
        try:
            res = recover_interrupted_migration()
            decision["action"] = "resolved" if not res.block_writes else None
        except Exception:
            decision["action"] = None
        root.destroy()

    if status == "dual_dir_conflict":
        ttk.Button(btn_row, text="继续使用旧目录 (.ycode)", command=lambda: _pick("legacy")).pack(
            side="left", padx=(0, 8)
        )
        ttk.Button(btn_row, text="使用新目录 (.xingyaocode)", command=lambda: _pick("new")).pack(
            side="left", padx=(0, 8)
        )
    elif status in ("recovery_needed", "target_missing_recovery"):
        ttk.Button(btn_row, text="尝试安全恢复", command=_recover).pack(side="left", padx=(0, 8))

    ttk.Button(btn_row, text="退出", command=root.destroy).pack(side="right")
    root.mainloop()
    return decision["action"]

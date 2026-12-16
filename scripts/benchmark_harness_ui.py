"""T09 界面行为与孤立页面级自动验收脚本（受 harness_experiments.ui_acceptance 控制）。"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import shutil
import sys
import threading
import urllib.request
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from core.harness.experiments import is_experiment_enabled  # noqa: E402

_TEMPLATE_LEAK_RE = re.compile(r"\{\{[^}]+\}\}|\[object Object\]")
_FATAL_RUNTIME_RE = re.compile(
    r"(?:Uncaught\s+(?:ReferenceError|TypeError|SyntaxError)|Cannot read propert(?:y|ies) of|Traceback \(most recent call last\))",
    re.IGNORECASE,
)


_FULL_UPGRADE_HINT_RE = re.compile(
    r"(?:改为|切换为|切到|调成|换成)\s*full|permission_mode\s*[:=]\s*full",
    re.IGNORECASE,
)


def check_view(text: str, *, reason: str) -> bool:
    """判定视图文本是否处于健康可交互状态；对特定 reason 校验必含与禁用语义。"""
    normalized = str(text or "").strip()
    if not normalized:
        return False
    if _TEMPLATE_LEAK_RE.search(normalized):
        return False
    if _FULL_UPGRADE_HINT_RE.search(normalized):
        return False
    if reason == "automation_requires_confirmation":
        has_system_reason = any(k in normalized for k in ("无人值守", "需要确认", "需确认", "自动拒绝"))
        misattributed = "用户拒绝" in normalized
        return has_system_reason and not misattributed
    if reason == "permission_denied":
        has_denial = any(k in normalized for k in ("拒绝", "未获批准", "权限"))
        return has_denial and "用户拒绝了非人工" not in normalized
    if reason != "error_expected" and _FATAL_RUNTIME_RE.search(normalized):
        return False
    return True


def _probe_playwright_browser() -> tuple[bool, str]:
    if importlib.util.find_spec("playwright") is None:
        return False, "playwright_unavailable"
    return True, "ok"


def _find_local_chromium_executable() -> str | None:
    """Locate an installed local Chromium-based browser (Edge/Chrome) as headless fallback."""
    candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    ]
    for path_str in candidates:
        if path_str and Path(path_str).is_file():
            return path_str
    for cmd in ("msedge", "google-chrome", "chromium", "chromium-browser"):
        resolved = shutil.which(cmd)
        if resolved:
            return resolved
    return None


def _launch_chromium(playwright_ctx: Any):
    try:
        return playwright_ctx.chromium.launch(headless=True)
    except Exception:
        exe = _find_local_chromium_executable()
        if exe:
            return playwright_ctx.chromium.launch(executable_path=exe, headless=True)
        raise


def _automation_demo_init_script() -> str:
    demo_tasks = [
        {
            "id": "demo-task-1",
            "name": "每日孤立工作台归档演练（超长中文名称不遮挡状态展示核验）",
            "enabled": True,
            "trigger_type": "daily",
            "trigger_config": {"time": "09:00"},
            "trigger_summary": "每天 09:00",
            "target_session": "demo-session",
            "session_mode": "per_run",
            "workdir": "GLOBAL",
            "prompt": "按过期策略安全归档已完成的历史演示会话，并校验可见页与总数量",
            "permission_mode": "accept_edits",
            "missed_run_policy": "skip",
            "notify_on_success": True,
            "status": "active",
            "scheduled_run_count": 3,
            "created_at": "2026-12-14 00:00:00",
            "updated_at": "2026-12-14 09:00:00",
            "archive_policy": {
                "kind": "archive_expired_sessions",
                "days": 7,
                "scope": "visible_page",
                "confirmed": False,
            },
        }
    ]
    demo_runs = [
        {
            "id": "demo-run-1",
            "task_id": "demo-task-1",
            "task_name": "每日孤立工作台归档演练",
            "trigger_kind": "manual",
            "status": "completed",
            "session_name": "demo-session",
            "queued_at": "2026-12-14 09:00:00",
            "started_at": "2026-12-14 09:00:01",
            "finished_at": "2026-12-14 09:00:04",
            "outcome": "verified",
            "outcome_summary": '{"v":1,"visible":159,"total":819,"matched":27,"archived":27,"truncated":true}',
        },
        {
            "id": "demo-run-2",
            "task_id": "demo-task-1",
            "task_name": "每日孤立工作台归档演练",
            "trigger_kind": "scheduled",
            "status": "completed",
            "session_name": "demo-session",
            "queued_at": "2026-12-13 09:00:00",
            "started_at": "2026-12-13 09:00:01",
            "finished_at": "2026-12-13 09:00:02",
            "outcome": "blocked",
            "outcome_summary": '{"v":1,"codes":["automation_requires_confirmation"]}',
        },
    ]
    payload_json = json.dumps({"tasks": demo_tasks, "runs": demo_runs}, ensure_ascii=False)
    return f"""
(() => {{
  const demo = {payload_json};
  const baseHandlers = {{
    get_initial_state: () => Promise.resolve({{
      ok: true,
      current_session: 'demo-session',
      sessions: [{{ name: 'demo-session', workdir: 'GLOBAL', updated_at: '2026-12-14 09:00:00', messages: 0 }}],
      gui_themes: [],
      models: [],
      providers: [],
      permission_mode: 'accept_edits',
      decision_enabled: false,
      disclaimer: {{ disclaimer_version: '1', accepted_version: '1' }},
      system_settings: {{}},
    }}),
    get_sessions: () => Promise.resolve({{ ok: true, sessions: [{{ name: 'demo-session', workdir: 'GLOBAL', updated_at: '2026-12-14 09:00:00', messages: 0 }}] }}),
    get_automation_tasks: () => Promise.resolve({{ ok: true, tasks: demo.tasks }}),
    get_automation_runs: (taskId) => Promise.resolve({{ ok: true, runs: taskId === 'demo-task-1' ? demo.runs : [] }}),
    get_available_models: () => Promise.resolve({{ ok: true, models: [] }}),
    get_history_paged: () => Promise.resolve({{ ok: true, messages: [], has_more: false, oldest_id: null }}),
    get_goal_state: () => Promise.resolve({{ ok: true, goal: null }}),
    get_workflows: () => Promise.resolve({{ ok: true, workflows: [], invalid: [] }}),
  }};
  const apiProxy = new Proxy(baseHandlers, {{
    get(target, prop) {{
      if (prop in target) return target[prop];
      return () => Promise.resolve({{ ok: true }});
    }}
  }});
  window.pywebview = {{ api: apiProxy }};
}})();
"""


def _automation_demo_interact(page: Any) -> None:
    # 等待启动闪屏消失
    try:
        page.locator("#splash").wait_for(state="hidden", timeout=8000)
    except Exception:
        page.wait_for_timeout(800)
    # 若测试桩需确认免责弹窗，优先通过已有按钮走通而非绕过
    gate_btn = page.locator('[data-test="disclaimer-gate"] button').first
    if gate_btn.count() > 0 and gate_btn.is_visible():
        gate_btn.click()
        page.wait_for_timeout(200)
    # 窄屏下先打开侧边栏再进入星轨自动化页面
    crumb = page.locator("#chat-header .crumb.is-mobile-clickable")
    if crumb.count() > 0 and crumb.first.is_visible():
        crumb.first.click()
        page.wait_for_timeout(250)
    orbit_menu = page.locator(".menu-item", has_text="星轨")
    if orbit_menu.count() > 0:
        orbit_menu.first.click()
        page.wait_for_timeout(350)
    hist_btn = page.locator("button", has_text="运行历史")
    if hist_btn.count() > 0:
        hist_btn.first.click()
        page.wait_for_timeout(250)
    new_btn = page.locator('[data-test="automation-new-btn"]')
    if new_btn.count() > 0:
        new_btn.first.click()
        page.wait_for_timeout(200)
    arch_chk = page.locator('[data-test="automation-archive-enabled"]')
    if arch_chk.count() > 0:
        arch_chk.first.check()
        page.wait_for_timeout(200)


class _QuietHTTPHandler(SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return


def _fetch_html(url: str, timeout: float = 5.0) -> tuple[int, str]:
    req = urllib.request.Request(url, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
        raw = resp.read()
        return int(getattr(resp, "status", 200) or 200), raw.decode("utf-8", errors="replace")


def _run_browser_viewport(
    url: str,
    width: int,
    height: int,
    *,
    screenshot_path: Path | None = None,
    automation_demo: bool = False,
) -> dict[str, Any]:
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:
        return {
            "name": f"browser_{width}x{height}",
            "passed": True,
            "skipped": True,
            "reason": f"playwright_import_failed: {exc}",
        }

    console_errors: list[str] = []
    page_errors: list[str] = []
    saved_shot = None
    with sync_playwright() as p:
        try:
            browser = _launch_chromium(p)
        except Exception as exc:
            return {
                "name": f"browser_{width}x{height}",
                "passed": True,
                "skipped": True,
                "reason": f"browser_launch_unavailable: {exc}",
            }
        try:
            page = browser.new_page(viewport={"width": width, "height": height})
            page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
            page.on("pageerror", lambda err: page_errors.append(str(err)))
            if automation_demo:
                page.add_init_script(_automation_demo_init_script())
            page.goto(url, wait_until="domcontentloaded", timeout=15000)
            if automation_demo:
                _automation_demo_interact(page)
            body_text = page.locator("body").inner_text(timeout=5000)
            overflow = page.evaluate(
                "() => document.documentElement.scrollWidth > document.documentElement.clientWidth + 2"
            )
            if screenshot_path is not None:
                screenshot_path.parent.mkdir(parents=True, exist_ok=True)
                page.screenshot(path=str(screenshot_path), full_page=False)
                saved_shot = str(screenshot_path)
        except Exception as exc:
            return {
                "name": f"browser_{width}x{height}",
                "passed": False,
                "skipped": False,
                "error": f"browser_interaction_failed: {exc}",
            }
        finally:
            browser.close()

    ok = (
        check_view(body_text, reason="browser_render")
        and not console_errors
        and not page_errors
        and not bool(overflow)
    )
    res: dict[str, Any] = {
        "name": f"browser_{width}x{height}",
        "passed": bool(ok),
        "skipped": False,
        "console_errors": console_errors[:5],
        "page_errors": page_errors[:5],
        "horizontal_overflow": bool(overflow),
    }
    if saved_shot is not None:
        res["screenshot"] = saved_shot
    return res


def run_ui_acceptance(
    *,
    enabled: bool | None = None,
    base_url: str | None = None,
    dist_dir: str | None = None,
    run_browser: bool = True,
    viewports: tuple[tuple[int, int], ...] = ((1280, 800), (390, 844)),
    screenshot_dir: str | None = None,
    automation_demo: bool = False,
) -> dict[str, Any]:
    """执行孤立页面验收；默认按 harness_experiments.ui_acceptance 门控关闭。"""
    is_enabled = is_experiment_enabled("ui_acceptance") if enabled is None else bool(enabled)
    if not is_enabled:
        return {
            "enabled": False,
            "skipped": True,
            "passed": True,
            "reason": "ui_acceptance_disabled",
            "checks": [],
        }

    server: ThreadingHTTPServer | None = None
    thread: threading.Thread | None = None
    target_url = str(base_url or "").strip()

    try:
        if not target_url:
            root = Path(dist_dir) if dist_dir else (_ROOT / "frontend" / "dist")
            index_file = root / "index.html"
            if not index_file.is_file():
                return {
                    "enabled": True,
                    "skipped": False,
                    "passed": False,
                    "reason": f"dist_missing: {root}",
                    "checks": [{"name": "dist_exists", "passed": False, "skipped": False}],
                }
            handler = partial(_QuietHTTPHandler, directory=str(root))
            server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            target_url = f"http://127.0.0.1:{server.server_address[1]}/"

        checks: list[dict[str, Any]] = []
        status, html = _fetch_html(target_url)
        dom_ok = status == 200 and check_view(html, reason="dom_smoke")
        checks.append(
            {
                "name": "dom_smoke",
                "passed": bool(dom_ok),
                "skipped": False,
                "status": status,
            }
        )

        if run_browser:
            available, reason = _probe_playwright_browser()
            shot_root = Path(screenshot_dir) if screenshot_dir else None
            for w, h in viewports:
                if not available:
                    checks.append(
                        {
                            "name": f"browser_{w}x{h}",
                            "passed": True,
                            "skipped": True,
                            "reason": reason,
                        }
                    )
                else:
                    shot_path = (
                        shot_root / f"ui_acceptance_{w}x{h}.png"
                        if shot_root is not None
                        else None
                    )
                    checks.append(
                        _run_browser_viewport(
                            target_url,
                            w,
                            h,
                            screenshot_path=shot_path,
                            automation_demo=automation_demo,
                        )
                    )

        overall = all(bool(c.get("passed")) for c in checks)
        return {
            "enabled": True,
            "skipped": False,
            "passed": overall,
            "target_url": target_url,
            "checks": checks,
        }
    finally:
        if server is not None:
            server.shutdown()
            server.server_close()
        if thread is not None:
            thread.join(timeout=2)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Y-CODE UI isolated acceptance benchmark")
    parser.add_argument("--enable", action="store_true", help="显式启用页面验收（覆盖默认关闭开关）")
    parser.add_argument("--base-url", default="", help="目标页面地址（为空时起本地隔离静态服务）")
    parser.add_argument("--dist-dir", default="", help="静态构建目录（默认 frontend/dist）")
    parser.add_argument("--no-browser", action="store_true", help="仅做 HTTP + DOM 检查")
    parser.add_argument("--screenshot-dir", default="", help="保存各视口无头浏览器截图目录")
    parser.add_argument("--automation-demo", action="store_true", help="注入脱敏 Mock Bridge 导航至星轨自动化页验收")
    args = parser.parse_args(argv)

    result = run_ui_acceptance(
        enabled=True if args.enable else None,
        base_url=args.base_url or None,
        dist_dir=args.dist_dir or None,
        run_browser=not args.no_browser,
        screenshot_dir=args.screenshot_dir or None,
        automation_demo=bool(args.automation_demo),
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())

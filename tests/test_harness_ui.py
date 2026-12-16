"""T09 界面行为验收脚本与判定函数测试。"""

from __future__ import annotations

import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import pytest


def test_system_refusal_has_correct_label():
    from scripts.benchmark_harness_ui import check_view

    assert check_view("无人值守需要确认，命令未执行", reason="automation_requires_confirmation")
    assert not check_view("用户拒绝了执行该操作", reason="automation_requires_confirmation")
    assert not check_view("无人值守需要确认，请切换为 full", reason="automation_requires_confirmation")
    assert check_view("操作未获批准：权限策略拦截", reason="permission_denied")
    assert not check_view("操作被拒，建议改为 full", reason="permission_denied")


def test_check_view_rejects_empty_template_leak_and_fatal_markers():
    from scripts.benchmark_harness_ui import check_view

    assert check_view("", reason="automation_render") is False
    assert check_view("   \n\t ", reason="automation_render") is False
    assert check_view("{{ r.outcome }}", reason="automation_render") is False
    assert check_view("Uncaught ReferenceError: foo is not defined", reason="automation_render") is False
    assert check_view("[object Object] 渲染异常", reason="automation_render") is False

    # 预期展示业务错误提示时不应误判为页面崩溃
    assert check_view("⚠ 权限拒绝：工具调用被拦截", reason="error_expected") is True
    assert check_view("星轨自动化任务 已执行 1 次 运行历史", reason="automation_render") is True


def test_ui_acceptance_respects_experiment_flag(monkeypatch):
    from core.harness import experiments
    from scripts.benchmark_harness_ui import run_ui_acceptance

    monkeypatch.setattr(experiments, "load_harness_experiments", lambda cfg=None: {"ui_acceptance": False})
    res = run_ui_acceptance()
    assert res["enabled"] is False
    assert res["skipped"] is True
    assert res["passed"] is True


def test_ui_acceptance_isolated_http_server_checks_html_and_fails_on_broken_view(tmp_path):
    from scripts.benchmark_harness_ui import run_ui_acceptance

    good_dir = tmp_path / "good"
    good_dir.mkdir()
    (good_dir / "index.html").write_text(
        "<!doctype html><html><head><meta charset='utf-8'><title>Y-CODE</title></head>"
        "<body><div id='app'>星瑶 Y-CODE 工作台</div></body></html>",
        encoding="utf-8",
    )

    handler = partial(SimpleHTTPRequestHandler, directory=str(good_dir))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_address[1]
        res = run_ui_acceptance(enabled=True, base_url=f"http://127.0.0.1:{port}", run_browser=False)
        assert res["enabled"] is True
        assert res["passed"] is True
        assert any(c["name"] == "dom_smoke" and c["passed"] is True for c in res["checks"])
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    bad_dir = tmp_path / "bad"
    bad_dir.mkdir()
    (bad_dir / "index.html").write_text(
        "<!doctype html><html><body><div>{{ broken_binding }}</div></body></html>",
        encoding="utf-8",
    )
    bad_handler = partial(SimpleHTTPRequestHandler, directory=str(bad_dir))
    bad_server = ThreadingHTTPServer(("127.0.0.1", 0), bad_handler)
    bad_thread = threading.Thread(target=bad_server.serve_forever, daemon=True)
    bad_thread.start()
    try:
        port = bad_server.server_address[1]
        res = run_ui_acceptance(enabled=True, base_url=f"http://127.0.0.1:{port}", run_browser=False)
        assert res["passed"] is False
    finally:
        bad_server.shutdown()
        bad_server.server_close()
        bad_thread.join(timeout=2)


def test_ui_acceptance_browser_skipped_cleanly_when_unavailable(tmp_path, monkeypatch):
    from scripts.benchmark_harness_ui import run_ui_acceptance
    import scripts.benchmark_harness_ui as ui_mod

    good_dir = tmp_path / "good2"
    good_dir.mkdir()
    (good_dir / "index.html").write_text(
        "<!doctype html><html><body><div id='app'>星瑶自动化</div></body></html>",
        encoding="utf-8",
    )
    monkeypatch.setattr(ui_mod, "_probe_playwright_browser", lambda: (False, "playwright_unavailable"))

    handler = partial(SimpleHTTPRequestHandler, directory=str(good_dir))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_address[1]
        res = run_ui_acceptance(enabled=True, base_url=f"http://127.0.0.1:{port}", run_browser=True)
        assert res["passed"] is True
        browser_checks = [c for c in res["checks"] if c["name"].startswith("browser_")]
        assert browser_checks
        assert all(c["skipped"] is True for c in browser_checks)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_local_chromium_fallback_launch_attempts_edge_or_chrome(monkeypatch):
    import scripts.benchmark_harness_ui as ui_mod

    monkeypatch.setattr(ui_mod, "_find_local_chromium_executable", lambda: r"C:\Mock\msedge.exe")
    calls = []

    class FakeChromium:
        def launch(self, **kwargs):
            calls.append(kwargs)
            if "executable_path" not in kwargs:
                raise RuntimeError("missing bundled")
            return "mock-browser"

    fake_p = type("FakePlaywright", (), {"chromium": FakeChromium()})()
    assert ui_mod._launch_chromium(fake_p) == "mock-browser"
    assert calls == [{"headless": True}, {"executable_path": r"C:\Mock\msedge.exe", "headless": True}]

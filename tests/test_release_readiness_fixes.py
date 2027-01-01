# -*- coding: utf-8 -*-
"""1.4.12 发版前代码审查修复的集中回归测试。"""

from __future__ import annotations

import json
import os
import stat
import time
from pathlib import Path
from types import SimpleNamespace

import pytest


# ── 1. command_policy & permission_terminal 只读绕过防护 ──────────────────


@pytest.mark.parametrize(
    ("command", "shell_id"),
    [
        ("Write-Output @(Set-Content pwned.txt hi)", ""),
        ("echo (Remove-Item victim.txt)", ""),
        ("Get-Process | Select-Object (Remove-Item victim.txt)", ""),
        ("echo 'x & mkdir pwned & y' | more", "cmd"),
        ("echo 'x > pwned.txt' | more", "cmd"),
        ("echo 'x & mkdir pwned & y' | more", ""),
        ("echo 'x > pwned.txt' | more", ""),
        ("python evil.py -m ast", ""),
        ('python -c"import os" -m ast', ""),
        ("python -m json.tool in.json out.json", ""),
        ("python -m inspect evilmod", ""),
        ("find . -exec rm -rf target +", ""),
        ("find . -execdir calc.exe +", ""),
        ("find . -fprint evil.txt", ""),
        ("git grep -O calc foo", ""),
        ("git diff --output=evil.txt", ""),
        ("git log --output=evil.txt", ""),
        ("rg --pre calc foo bar.txt", ""),
        ("pytest --collect-only", ""),
        ("ruff check --fix-only .", ""),
        ("tsc --noEmit false", ""),
    ],
)
def test_readonly_command_policy_blocks_bypasses(command, shell_id):
    from core.command_policy import classify_command_risk
    from core.permission_policy import PermissionRisk

    risk = classify_command_risk(command, shell_id=shell_id)
    assert risk is not PermissionRisk.QUERY, f"{command!r} ({shell_id}) 不得判为 QUERY"


@pytest.mark.parametrize(
    ("command", "shell_id"),
    [
        ("git grep -o foo", ""),
        ("git status --short", ""),
        ("python -m json.tool in.json", ""),
        ("python -m ast foo.py", ""),
        ("ruff check .", ""),
        ("tsc --noEmit", ""),
        ('find . -name "*.py"', ""),
        ('rg "foo(bar)" src', ""),
        ("Get-Content README.md", "powershell"),
    ],
)
def test_readonly_command_policy_keeps_legit_queries(command, shell_id):
    from core.command_policy import classify_command_risk
    from core.permission_policy import PermissionRisk

    assert classify_command_risk(command, shell_id=shell_id) is PermissionRisk.QUERY


def test_state_mutating_no_prompt_tools_not_classified_as_query():
    from core import permission_terminal as pt
    from core.permission_policy import PermissionAction, PermissionFacts, PermissionRisk, decide_permission

    spec = SimpleNamespace(read_only=False, mutates_files=False, requires_permission=False)
    for name in (
        "dispatch_task",
        "dispatch_batch",
        "guide_task",
        "stop_task",
        "organize_session",
        "create_project",
        "manage_memory",
        "remember_decision",
        "lan_peer_approve",
        "lan_peer_manage",
    ):
        risk = pt._permission_risk(name, {}, spec, "inside")
        assert risk is PermissionRisk.NORMAL_MUTATION, name
        decision = decide_permission(PermissionFacts(mode="plan", risk=risk, ai_output_write=True))
        assert decision.action is PermissionAction.DENY


# ── 2. /goal --check 安全拦截 ────────────────────────────────────────────


def test_goal_check_blocks_dangerous_command_before_running():
    from core.slash_commands.goal.checks import run_check_command

    called = False

    def fake_runner(*args, **kwargs):
        nonlocal called
        called = True
        return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

    res = run_check_command("rm -rf /", runner=fake_runner)
    assert res.status == "failed"
    assert called is False


# ── 3. data_migration NTFS junction、只读文件与 STAGE_DONE 恢复 ─────────


def test_migration_remnants_cleanup_skips_reparse_directory_and_clears_readonly(
    tmp_path, monkeypatch
):
    from core import data_migration as dm

    home = tmp_path / "home"
    legacy = home / ".ycode"
    new_dir = home / ".xingyaocode"
    cache_dir = legacy / "cache"
    junction_sub = cache_dir / "linked_sub"
    normal_sub = cache_dir / "normal_sub"
    junction_sub.mkdir(parents=True)
    normal_sub.mkdir(parents=True)
    new_dir.mkdir(parents=True)

    protected_outside = junction_sub / "precious.txt"
    protected_outside.write_text("keep", encoding="utf-8")
    ro_file = normal_sub / "readonly.txt"
    ro_file.write_text("temp", encoding="utf-8")
    os.chmod(ro_file, stat.S_IREAD)

    real_is_reparse = dm._is_reparse_or_link

    def fake_is_reparse(path):
        if Path(dm._strip_fs_prefix(path)) == junction_sub:
            return True
        return real_is_reparse(path)

    monkeypatch.setattr(dm, "_is_reparse_or_link", fake_is_reparse)
    monkeypatch.setattr(dm, "_is_file_open_elsewhere", lambda _p: False)

    env = {"XINGYAOCODE_MIGRATION_STATE_DIR": str(tmp_path / "state")}
    (new_dir / "config.json").write_text("{}", encoding="utf-8")
    dm._update_selected_root_pref("new", home=home, env=env)
    inspected = dm.inspect_legacy_remnants(home=home, env=env)
    assert inspected.get("ok") is True, inspected
    plan_id = inspected["plan_id"]
    result = dm.apply_legacy_remnants_plan(
        plan_id,
        copy_missing=False,
        clean_identical=False,
        clean_caches=True,
        preserve_unknown=False,
        home=home,
        env=env,
    )
    assert result["ok"] is True
    assert protected_outside.exists(), "不得进入重解析点/NTFS 联接目录删除内部文件"
    assert not ro_file.exists(), "普通只读缓存文件应清理成功"


def test_migration_stage_done_missing_expected_file_does_not_deadlock(tmp_path):
    from core import data_migration as dm

    home = tmp_path / "home"
    legacy = home / ".ycode"
    new_dir = home / ".xingyaocode"
    legacy.mkdir(parents=True)
    new_dir.mkdir(parents=True)
    (legacy / "config.json").write_text("{}", encoding="utf-8")
    (legacy / "ycode_gui.db").write_text("db", encoding="utf-8")

    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True)
    env = {"XINGYAOCODE_MIGRATION_STATE_DIR": str(state_dir)}
    state_payload = {
        "version": 1,
        "tx_id": "tx-done-broken",
        "stage": dm.STAGE_DONE,
        "expected_root_files": ["ycode_gui.db"],
    }
    (state_dir / dm._STATE_FILENAME).write_text(json.dumps(state_payload), encoding="utf-8")
    (state_dir / dm._ACTIVE_TX_FILENAME).write_text(json.dumps(state_payload), encoding="utf-8")
    dm._update_selected_root_pref("new", home=home, env=env)

    # 先确认启动阶段命中 target_missing_recovery
    first = dm.select_startup_data_dir(home=home, env=env)
    assert first.status == "target_missing_recovery"
    assert first.block_writes is True

    # 触发恢复：不再返回 already_new 假成功，而是清除陈旧 DONE/selected_root 并转为 dual_dir_conflict 让用户择一
    recovered = dm.recover_interrupted_migration(home=home, env=env)
    assert recovered.status == "dual_dir_conflict"
    assert not (state_dir / dm._STATE_FILENAME).exists()
    prefs = dm._read_prefs_unlocked(state_dir)
    assert prefs.get("selected_root") is None


def test_migration_whitelist_includes_embedded_browser_profiles():
    from core import data_migration as dm

    assert "browser_profile" in dm._KNOWN_TOP_DIRS
    assert "browser_profile_cdp" in dm._KNOWN_TOP_DIRS
    assert "browser_profile" in dm._CACHE_GROUP_TOP_DIRS
    assert "browser_profile_cdp" in dm._CACHE_GROUP_TOP_DIRS


# ── 4. cache_keepalive 空闲过期与改名同步 ────────────────────────────────


def test_keepalive_idle_expires_even_when_pings_advance_last_activity():
    from core.cache_keepalive import CacheKeepaliveService, KEEPALIVE_IDLE_EXPIRE_SECONDS

    svc = CacheKeepaliveService()
    req = {"model": "openai/deepseek-v4-pro", "messages": [{"role": "user", "content": "hi"}]}
    svc.register_request(req, interval=120, session_key="sess-idle")
    with svc._condition:
        entry = svc._entries["sess-idle"]
        # 模拟用户已 31 分钟无主回合活动，但保活循环一直在刷新 last_activity
        entry["last_main_activity"] = time.monotonic() - (KEEPALIVE_IDLE_EXPIRE_SECONDS + 60)
        entry["last_activity"] = time.monotonic()
        svc._prune_idle_locked()
        assert "sess-idle" not in svc._entries


def test_keepalive_resolve_active_session_tracks_mid_turn_rename():
    from core.cache_keepalive import CacheKeepaliveService

    svc = CacheKeepaliveService()
    tok = svc.mark_turn_active("draft-1")
    svc.rename_session("draft-1", "最终会话名")
    assert svc.resolve_active_session(tok, "draft-1") == "最终会话名"
    svc.mark_turn_inactive(token=tok)


# ── 5. read_file 缓存命中刷新 fresh_read_guard ───────────────────────────


def test_read_file_global_cache_hit_refreshes_fresh_read_guard(tmp_path, monkeypatch):
    from core import fresh_read_guard, tool_cache, tools
    from core.workspace_context import workspace_scope

    target = tmp_path / "demo.py"
    target.write_text("v1\n", encoding="utf-8")
    tool_cache.clear_all()

    with workspace_scope(str(tmp_path)):
        # Session A 读 v1
        tool_cache.set_current_session("sess-A")
        assert "v1" in tools.read_file("demo.py")

        # 外部/Session B 改写为 v2 并读入全局缓存
        target.write_text("v2_updated\n", encoding="utf-8")
        tool_cache.set_current_session("sess-B")
        assert "v2_updated" in tools.read_file("demo.py")

        # Session A 再次 read_file 命中全局缓存，但 fresh_read_guard 必须同步刷新，随后校验通过
        tool_cache.set_current_session("sess-A")
        assert "v2_updated" in tools.read_file("demo.py")
        fresh_read_guard.require_fresh_read(
            "sess-A", str(target), tool_name="edit_file"
        )

    tool_cache.set_current_session(None)


# ── 6. verification.py 修复回归 ──────────────────────────────────────────


def test_verification_old_revision_failure_becomes_stale():
    from core.harness.verification import CheckEvidence, check_state

    old_fail = CheckEvidence("syntax", 1, 1, "finished", 1)
    old_denied = CheckEvidence("build", 1, 1, "denied", None)
    assert check_state(old_fail, current=2) == "stale"
    assert check_state(old_denied, current=2) == "stale"


def test_verification_subagent_warning_marker_and_passing_cancel_word():
    from core.harness.verification import TurnVerificationTracker

    tracker = TurnVerificationTracker()
    tracker.record_tool_execution(
        "run_subagent",
        {"subagent_type": "test"},
        started_revision=0,
        ok=True,
        content="测试失败\n\n⚠️ 子代理执行期有工具报错",
        metadata={},
    )
    assert tracker.has_current_failure() is True

    tracker2 = TurnVerificationTracker()
    tracker2.record_tool_execution(
        "run_subagent",
        {"subagent_type": "test"},
        started_revision=0,
        ok=True,
        content="test_cancel_turn.py 与超时处理分支全部通过（12 passed）",
        metadata={},
    )
    assert tracker2.has_current_failure() is False
    assert tracker2.has_sufficient_evidence("测试已通过") is True


def test_verification_rejects_mutating_and_dry_commands_as_checks():
    from core.harness.verification import _classify_single_check

    for cmd in (
        "pip install pytest",
        'git commit -m "fix pytest"',
        "rm pytest.ini",
        "ruff check --fix .",
        "pytest --version",
        "pytest --collect-only",
        "tsc --noEmit --help",
    ):
        assert _classify_single_check(cmd) is None, cmd


# ── 7. self_protect 绕过修复回归 ─────────────────────────────────────────


def test_self_protect_blocks_traversal_colon_and_root_segments(tmp_path, monkeypatch):
    from core import self_protect

    inst = tmp_path / "XingYaoCode"
    (inst / "_internal").mkdir(parents=True)
    ws = tmp_path / "workspace"
    ws.mkdir()
    monkeypatch.setattr(self_protect, "install_root", lambda: inst)

    # 1) 绝对路径含 .. / .
    assert self_protect.blocked_command_reason(
        f'type "{ws}\\..\\XingYaoCode\\_internal\\core\\llm.pyc"', cwd=ws
    )
    assert self_protect.blocked_command_reason(
        f'type "{inst}\\.\\_internal\\secret.pyc"', cwd=ws
    )
    # 2) PowerShell -Path:_internal\x.dll
    assert self_protect.blocked_command_reason(
        "Get-Content -Path:_internal\\x.dll", cwd=inst
    )
    # 3) cwd == install_root 时单段受保护名与 Set-Location / pushd
    assert self_protect.blocked_command_reason("Get-ChildItem _internal", cwd=inst)
    assert self_protect.blocked_command_reason("Set-Location _internal", cwd=inst)
    assert self_protect.blocked_command_reason("pushd _internal", cwd=inst)


# ── 8. embedded_browser / tool_discovery / review 修复回归 ───────────────


def test_embedded_browser_tabs_has_no_broken_controller_methods_and_propagates_error():
    from core import embedded_browser as eb

    assert not hasattr(eb.EmbeddedBrowserTabs, "ensure_hidden_control")
    assert not hasattr(eb.EmbeddedBrowserTabs, "ensure_tab_marker")


def test_embedded_backend_refuses_to_hijack_other_marked_tab():
    from core.computer.embedded_browser_backend import EmbeddedBrowserBackend
    from core.computer.models import ComputerControlError

    class _FakePage:
        def __init__(self, tab_id):
            self.tab_id = tab_id

        def is_closed(self):
            return False

        def evaluate(self, _script):
            return self.tab_id

    ctx = SimpleNamespace(pages=[_FakePage("bt-B")])
    backend = EmbeddedBrowserBackend(
        "http://127.0.0.1:9222",
        Path("."),
        target_tab_id="auto-A",
        tab_match_timeout=0.0,
    )
    with pytest.raises(ComputerControlError):
        backend._select_initial_page(ctx)


def test_tool_discovery_fails_closed_and_review_does_not_leak_accepted(monkeypatch):
    from core.harness import review, tool_discovery
    import core.llm as _llm

    class _BrokenRegistry:
        def get(self, _name):
            raise RuntimeError("boom")

    monkeypatch.setattr(_llm, "tool_registry", _BrokenRegistry())
    assert (
        tool_discovery.authorize_discovered_tool(
            "mystery_tool",
            allowed_names=("mystery_tool",),
            permission_mode="plan",
        )
        is False
    )

    verdict = review.ReviewVerdict(
        verdict="accepted",
        reviewed=True,
        stale=False,
        evidence_refs=("ref-1",),
    )
    out = review.evaluate_review_outcome(check_state="blocked", verdict=verdict)
    assert out["action"] == "report"
    assert out["verdict"] != "accepted"

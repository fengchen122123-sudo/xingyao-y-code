"""ripgrep 可执行文件定位的平台差异（Windows 保留 rg.exe，非 Windows 优先系统 rg）。"""

from __future__ import annotations

import os

from core import lsp


def _fake_repo(tmp_path, monkeypatch):
    """把 core.lsp 伪装成位于 tmp_path/repo 下，仓库根因此不落在真实项目上。"""
    repo_root = tmp_path / "repo"
    (repo_root / "core").mkdir(parents=True, exist_ok=True)
    (repo_root / "core" / "lsp.py").write_text("", encoding="utf-8")
    monkeypatch.setattr(lsp, "__file__", str(repo_root / "core" / "lsp.py"))
    monkeypatch.setattr(lsp.sys, "_MEIPASS", None, raising=False)
    monkeypatch.chdir(tmp_path)
    return repo_root


def _make_executable(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"#!/bin/sh\nexit 0\n")
    path.chmod(0o755)
    return path


def test_windows_prefers_vendored_rg_exe(tmp_path, monkeypatch):
    """Windows 下保持原有候选顺序：优先仓库根 vendor/ripgrep/rg.exe。"""
    repo_root = _fake_repo(tmp_path, monkeypatch)
    vendor_exe = _make_executable(repo_root / "vendor" / "ripgrep" / "rg.exe")

    monkeypatch.setattr(lsp.sys, "platform", "win32")
    # 即便系统 PATH 上有 rg，也必须优先返回 vendor 的 .exe
    monkeypatch.setattr(
        lsp.shutil, "which", lambda name: "/usr/bin/rg" if name == "rg" else None
    )

    assert lsp._get_rg_executable() == str(vendor_exe)


def test_windows_meipass_rg_exe_wins(tmp_path, monkeypatch):
    """Windows 打包态：_MEIPASS 下的 rg.exe 是首选候选。"""
    _fake_repo(tmp_path, monkeypatch)
    meipass = tmp_path / "meipass"
    packed_exe = _make_executable(meipass / "vendor" / "ripgrep" / "rg.exe")

    monkeypatch.setattr(lsp.sys, "platform", "win32")
    monkeypatch.setattr(lsp.sys, "_MEIPASS", str(meipass), raising=False)
    monkeypatch.setattr(lsp.shutil, "which", lambda name: None)

    assert lsp._get_rg_executable() == str(packed_exe)


def test_windows_falls_back_to_which_or_plain_rg(tmp_path, monkeypatch):
    """Windows 找不到任何 vendor .exe 时回退 `shutil.which('rg') or 'rg'`。"""
    _fake_repo(tmp_path, monkeypatch)
    monkeypatch.setattr(lsp.sys, "platform", "win32")

    monkeypatch.setattr(
        lsp.shutil, "which", lambda name: "/usr/bin/rg" if name == "rg" else None
    )
    assert lsp._get_rg_executable() == "/usr/bin/rg"

    monkeypatch.setattr(lsp.shutil, "which", lambda name: None)
    assert lsp._get_rg_executable() == "rg"


def test_posix_prefers_system_rg_and_ignores_vendored_exe(tmp_path, monkeypatch):
    """Linux/macOS：系统 PATH 上的 rg 优先，绝不选 vendor 的 Windows .exe。"""
    repo_root = _fake_repo(tmp_path, monkeypatch)
    # 仓库里只有 Windows 用的 rg.exe，没有可执行的 rg
    _make_executable(repo_root / "vendor" / "ripgrep" / "rg.exe")

    monkeypatch.setattr(lsp.sys, "platform", "linux")
    monkeypatch.setattr(
        lsp.shutil, "which", lambda name: "/usr/bin/rg" if name == "rg" else None
    )

    assert lsp._get_rg_executable() == "/usr/bin/rg"


def test_posix_prefers_vendored_rg_when_no_system_rg(tmp_path, monkeypatch):
    """无系统 rg 但仓库内有可执行的 vendor/ripgrep/rg 时选它。"""
    repo_root = _fake_repo(tmp_path, monkeypatch)
    vendored = _make_executable(repo_root / "vendor" / "ripgrep" / "rg")

    monkeypatch.setattr(lsp.sys, "platform", "linux")
    monkeypatch.setattr(lsp.shutil, "which", lambda name: None)

    assert lsp._get_rg_executable() == str(vendored)


def test_posix_returns_none_without_system_rg(tmp_path, monkeypatch):
    """无系统 rg 且无可执行 vendor rg 时返回 None（调用方走 Python 兜底）。"""
    repo_root = _fake_repo(tmp_path, monkeypatch)
    # 只有 Windows 二进制，不可作为候选
    _make_executable(repo_root / "vendor" / "ripgrep" / "rg.exe")

    monkeypatch.setattr(lsp.sys, "platform", "linux")
    monkeypatch.setattr(lsp.shutil, "which", lambda name: None)

    assert lsp._get_rg_executable() is None


def test_posix_skips_non_executable_vendored_rg(tmp_path, monkeypatch):
    """无执行权限的 vendor/ripgrep/rg 不算候选。"""
    repo_root = _fake_repo(tmp_path, monkeypatch)
    not_exec = repo_root / "vendor" / "ripgrep" / "rg"
    not_exec.parent.mkdir(parents=True, exist_ok=True)
    not_exec.write_bytes(b"not executable")
    not_exec.chmod(0o644)

    monkeypatch.setattr(lsp.sys, "platform", "linux")
    monkeypatch.setattr(lsp.shutil, "which", lambda name: None)
    # Windows 上 os.access(X_OK) 对任意存在的文件恒为 True，chmod 也改不了执行位；
    # 这里显式模拟 POSIX 的无执行权限语义，保证用例在 Windows 开发机上同样验证该分支。
    monkeypatch.setattr(lsp.os, "access", lambda path, mode, *args, **kwargs: False)

    assert os.path.isfile(not_exec)
    assert lsp._get_rg_executable() is None


def test_glob_files_python_fallback_when_rg_missing(tmp_path, monkeypatch):
    """rg 缺失时 glob_files 走纯 Python glob 兜底，不抛异常且结果正确。"""
    import core.tools as tools_mod

    (tmp_path / "alpha.py").write_text("print('alpha')\n", encoding="utf-8")
    (tmp_path / "beta.txt").write_text("beta\n", encoding="utf-8")
    sub = tmp_path / "pkg"
    sub.mkdir()
    (sub / "gamma.py").write_text("print('gamma')\n", encoding="utf-8")

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(tools_mod, "_get_rg_executable", lambda: None)

    result = tools_mod.glob_files("**/*.py", dir_path=str(tmp_path))

    assert "alpha.py" in result
    assert "gamma.py" in result
    assert "beta.txt" not in result


def test_search_code_python_fallback_when_rg_missing(tmp_path, monkeypatch):
    """rg 缺失时 search_code 走纯 Python 兜底，不抛异常且命中正确。"""
    import core.tools as tools_mod

    (tmp_path / "alpha.py").write_text(
        "def hello_world():\n    return 'needle-target'\n", encoding="utf-8"
    )
    (tmp_path / "other.py").write_text("nothing here\n", encoding="utf-8")

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(tools_mod, "_get_rg_executable", lambda: None)

    result = tools_mod.search_code("needle-target", dir_path=str(tmp_path))

    assert "alpha.py" in result
    assert "other.py" not in result


def test_search_code_fallback_reports_no_match(tmp_path, monkeypatch):
    """纯 Python 兜底在无命中时返回提示而不是异常。"""
    import core.tools as tools_mod

    (tmp_path / "alpha.py").write_text("print('alpha')\n", encoding="utf-8")

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(tools_mod, "_get_rg_executable", lambda: None)

    result = tools_mod.search_code("绝不会命中的字符串", dir_path=str(tmp_path))

    assert not result.startswith("🚨")
    assert "🔍" in result


def test_real_environment_resolves_rg_without_raising(tmp_path, monkeypatch):
    """真实环境下 _get_rg_executable 至少不抛异常（不依赖本机是否装了 rg）。"""
    monkeypatch.chdir(tmp_path)
    value = lsp._get_rg_executable()
    assert value is None or isinstance(value, str)


def test_glob_files_fallback_when_real_resolver_returns_none(tmp_path, monkeypatch):
    """真实 _get_rg_executable 返回 None 时 glob_files 仍给出正确结果。"""
    import core.tools as tools_mod

    (tmp_path / "alpha.py").write_text("print('alpha')\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(lsp, "__file__", str(tmp_path / "repo" / "core" / "lsp.py"))
    monkeypatch.setattr(lsp.sys, "_MEIPASS", None, raising=False)
    monkeypatch.setattr(lsp.sys, "platform", "linux")
    monkeypatch.setattr(lsp.shutil, "which", lambda name: None)
    assert lsp._get_rg_executable() is None

    result = tools_mod.glob_files("*.py", dir_path=str(tmp_path))

    assert "alpha.py" in result

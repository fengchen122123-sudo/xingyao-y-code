import os
import winreg

import pytest

import ycode_uninstall
from ycode_uninstall import detect_scope_for_install, run_uninstall


def _fake_install_dir(tmp_path, *, exe_name="XingYaoCode-Desktop.exe"):
    install_dir = tmp_path / "installed"
    (install_dir / "_internal" / "frontend").mkdir(parents=True)
    (install_dir / "cli").mkdir(parents=True)
    (install_dir / "tui").mkdir(parents=True)
    (install_dir / exe_name).write_text("gui", encoding="utf-8")
    (install_dir / "xingyaocode.exe").write_text("cli", encoding="utf-8")
    (install_dir / "ycode.exe").write_text("cli-legacy", encoding="utf-8")
    (install_dir / "ycode_uninstall.exe").write_text("uninst", encoding="utf-8")
    (install_dir / "_internal" / "version.txt").write_text("9.9.9", encoding="utf-8")
    return install_dir


@pytest.fixture()
def patched_env(tmp_path, monkeypatch):
    original_remove_shortcut = ycode_uninstall.remove_shortcut
    calls = {
        "user_path": [], "system_path": [], "shortcut": [], "registry": [],
        "original_remove_shortcut": original_remove_shortcut,
    }
    monkeypatch.setattr(
        ycode_uninstall, "remove_from_user_path",
        lambda d, log=print: calls["user_path"].append(d))
    monkeypatch.setattr(
        ycode_uninstall, "remove_from_system_path",
        lambda d, log=print: calls["system_path"].append(d))
    monkeypatch.setattr(
        ycode_uninstall, "remove_shortcut",
        lambda name, dirs, log=print: calls["shortcut"].append((name, set(dirs))))
    monkeypatch.setattr(
        ycode_uninstall, "remove_uninstall_registry_key",
        lambda name, hive=winreg.HKEY_CURRENT_USER, log=print:
            calls["registry"].append((name, hive)))
    monkeypatch.setattr(
        ycode_uninstall, "get_desktop_dir", lambda: str(tmp_path / "Desktop"))
    monkeypatch.delenv("XINGYAOCODE_DATA_DIR", raising=False)
    monkeypatch.delenv("YCODE_DATA_DIR", raising=False)
    monkeypatch.setattr(
        ycode_uninstall, "get_common_desktop_dir", lambda: str(tmp_path / "PublicDesktop"))
    monkeypatch.setattr(
        ycode_uninstall, "get_start_menu_programs_dir",
        lambda: str(tmp_path / "StartMenu" / "Programs"))
    monkeypatch.setattr(
        ycode_uninstall, "get_common_start_menu_programs_dir",
        lambda: str(tmp_path / "CommonStartMenu" / "Programs"))
    monkeypatch.setattr(
        ycode_uninstall.os.path, "expanduser", lambda p: str(tmp_path / "home"))
    return calls


def test_shortcut_names_cover_new_brand_and_legacy():
    assert "星瑶Code.lnk" in ycode_uninstall.SHORTCUT_NAMES
    assert "星瑶code.lnk" in ycode_uninstall.SHORTCUT_NAMES
    for legacy in ("Y-code.lnk", "Y-code CLI.lnk", "Y-code TUI.lnk"):
        assert legacy in ycode_uninstall.SHORTCUT_NAMES


def test_user_scope_uninstall_removes_everything(tmp_path, patched_env):
    install_dir = _fake_install_dir(tmp_path)
    (tmp_path / "home" / ".xingyaocode").mkdir(parents=True)
    progress_log = []

    res = run_uninstall(str(install_dir), scope="user", delete_config=True,
                        log=lambda m: None, progress=progress_log.append)

    assert res["deleted_config"] is True
    assert not (install_dir / "XingYaoCode-Desktop.exe").exists()
    assert not (install_dir / "xingyaocode.exe").exists()
    assert not (install_dir / "ycode.exe").exists()
    assert not (install_dir / "_internal").exists()
    assert not (install_dir / "cli").exists()
    assert not (install_dir / "tui").exists()
    assert (install_dir / "ycode_uninstall.exe").exists()
    assert not (tmp_path / "home" / ".xingyaocode").exists()
    assert patched_env["user_path"] == [os.path.normpath(str(install_dir))]
    assert patched_env["system_path"] == []
    assert all(hive == winreg.HKEY_CURRENT_USER for _, hive in patched_env["registry"])
    assert {name for name, _ in patched_env["registry"]} == {
        "Y-code", "Y-code-CLI", "Y-code-TUI"}
    assert {name for name, _ in patched_env["shortcut"]} == set(
        ycode_uninstall.SHORTCUT_NAMES)
    for _, dirs in patched_env["shortcut"]:
        assert str(tmp_path / "PublicDesktop") not in dirs
    assert progress_log[-1] == 95.0


def test_user_scope_uninstall_keeps_config_by_default(tmp_path, patched_env):
    install_dir = _fake_install_dir(tmp_path)
    (tmp_path / "home" / ".xingyaocode").mkdir(parents=True)

    res = run_uninstall(str(install_dir), scope="user", delete_config=False,
                        log=lambda m: None)

    assert res["deleted_config"] is False
    assert (tmp_path / "home" / ".xingyaocode").exists()


def test_user_scope_uninstall_also_removes_legacy_exe_names(tmp_path, patched_env):
    install_dir = _fake_install_dir(tmp_path, exe_name="Y-code.exe")
    (tmp_path / "home" / ".xingyaocode").mkdir(parents=True)

    res = run_uninstall(str(install_dir), scope="user", delete_config=False,
                        log=lambda m: None)

    assert not (install_dir / "Y-code.exe").exists()
    assert not (install_dir / "xingyaocode.exe").exists()
    assert not (install_dir / "ycode.exe").exists()
    assert res["deleted_config"] is False
    assert (tmp_path / "home" / ".xingyaocode").exists()


def test_machine_scope_uninstall_uses_system_locations(tmp_path, patched_env):
    install_dir = _fake_install_dir(tmp_path)

    res = run_uninstall(str(install_dir), scope="machine", delete_config=False,
                        log=lambda m: None)

    assert res["scope"] == "machine"
    assert patched_env["system_path"] == [os.path.normpath(str(install_dir))]
    assert patched_env["user_path"] == [os.path.normpath(str(install_dir))]
    hives = {hive for _, hive in patched_env["registry"]}
    assert hives == {winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER}
    all_dirs = set().union(*(dirs for _, dirs in patched_env["shortcut"]))
    assert str(tmp_path / "PublicDesktop") in all_dirs


@pytest.mark.parametrize(
    ("scope", "common_shortcuts_exist"),
    [("user", True), ("machine", False)],
    ids=["user-keeps-common-directory", "machine-cleans-common-directory"],
)
def test_uninstall_removes_start_menu_shortcuts(tmp_path, patched_env, monkeypatch,
                                                scope, common_shortcuts_exist):
    install_dir = _fake_install_dir(tmp_path)
    # 恢复 fixture 替换前的真实删除函数，直接验证快捷方式文件是否被移除。
    monkeypatch.setattr(
        ycode_uninstall, "remove_shortcut", patched_env["original_remove_shortcut"])
    user_start_menu = tmp_path / "StartMenu" / "Programs"
    common_start_menu = tmp_path / "CommonStartMenu" / "Programs"
    for directory in (user_start_menu, common_start_menu):
        directory.mkdir(parents=True)
        for name in ("星瑶code.lnk", "Y-code.lnk"):
            (directory / name).write_text("shortcut", encoding="utf-8")
    unrelated = user_start_menu / "OtherApp.lnk"
    unrelated.write_text("keep", encoding="utf-8")
    monkeypatch.setattr(
        ycode_uninstall, "get_start_menu_programs_dir", lambda: str(user_start_menu))
    monkeypatch.setattr(
        ycode_uninstall, "get_common_start_menu_programs_dir",
        lambda: str(common_start_menu))

    run_uninstall(str(install_dir), scope=scope, delete_config=False,
                  log=lambda m: None)

    for name in ("星瑶code.lnk", "Y-code.lnk"):
        assert not (user_start_menu / name).exists()
        assert (common_start_menu / name).exists() is common_shortcuts_exist
    assert unrelated.read_text(encoding="utf-8") == "keep"


def test_detect_scope_machine_from_registry(tmp_path, monkeypatch):
    install_dir = str(tmp_path / "PF" / "Y-code")
    opened = []

    class _FakeKey:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_open(hive, path):
        opened.append(hive)
        if hive == winreg.HKEY_LOCAL_MACHINE:
            return _FakeKey()
        raise OSError("not found")

    monkeypatch.setattr(ycode_uninstall.winreg, "OpenKey", fake_open)
    monkeypatch.setattr(ycode_uninstall.winreg, "QueryValueEx",
                        lambda key, name: (install_dir, winreg.REG_SZ))

    assert detect_scope_for_install(install_dir) == "machine"
    assert opened[0] == winreg.HKEY_LOCAL_MACHINE


def test_detect_scope_user_from_registry(tmp_path, monkeypatch):
    install_dir = os.path.join(str(tmp_path), "Apps", "Y-code")

    class _FakeKey:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_open(hive, path):
        if hive == winreg.HKEY_CURRENT_USER:
            return _FakeKey()
        raise OSError("not found")

    monkeypatch.setattr(ycode_uninstall.winreg, "OpenKey", fake_open)
    monkeypatch.setattr(ycode_uninstall.winreg, "QueryValueEx",
                        lambda key, name: (install_dir, winreg.REG_SZ))

    assert detect_scope_for_install(install_dir) == "user"


def test_detect_scope_fallback_by_location(tmp_path, monkeypatch):
    def fake_open(hive, path):
        raise OSError("not found")

    monkeypatch.setattr(ycode_uninstall.winreg, "OpenKey", fake_open)
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "Program Files"))

    pf_dir = str(tmp_path / "Program Files" / "Y-code")
    user_dir = str(tmp_path / "Users" / "someone" / "Y-code")
    assert detect_scope_for_install(pf_dir) == "machine"
    assert detect_scope_for_install(user_dir) == "user"


def test_self_destruct_never_recursively_deletes_install_dir(tmp_path, monkeypatch):
    install_dir = str(tmp_path / "Y-code")
    captured = {}
    monkeypatch.setattr(ycode_uninstall.sys, "executable", os.path.join(install_dir, "ycode_uninstall.exe"))
    monkeypatch.setattr(
        ycode_uninstall.subprocess,
        "Popen",
        lambda command, **kwargs: captured.update(command=command, kwargs=kwargs),
    )

    ycode_uninstall.schedule_self_destruct(install_dir)

    argv = captured["command"]
    assert argv[:4] == ["powershell.exe", "-NoProfile", "-NonInteractive", "-File"]
    assert captured["kwargs"]["shell"] is False
    script = open(argv[-1], "r", encoding="utf-8-sig").read()
    assert "Directory]::Delete($installDir, $false)" in script
    assert "$true" not in script
    assert "ycode_uninstall.exe" in script
    os.unlink(argv[-1])


def test_detect_scope_matches_program_files_x86(tmp_path, monkeypatch):
    def fake_open(hive, path):
        raise OSError("not found")

    monkeypatch.setattr(ycode_uninstall.winreg, "OpenKey", fake_open)
    monkeypatch.delenv("ProgramFiles", raising=False)
    monkeypatch.setenv("ProgramFiles(x86)", str(tmp_path / "Program Files (x86)"))

    pf86_dir = str(tmp_path / "Program Files (x86)" / "Y-code")
    user_dir = str(tmp_path / "Users" / "someone" / "Y-code")
    assert detect_scope_for_install(pf86_dir) == "machine"
    assert detect_scope_for_install(user_dir) == "user"


def test_detect_scope_conservative_when_env_missing(tmp_path, monkeypatch):
    def fake_open(hive, path):
        raise OSError("not found")

    monkeypatch.setattr(ycode_uninstall.winreg, "OpenKey", fake_open)
    monkeypatch.delenv("ProgramFiles", raising=False)
    monkeypatch.delenv("ProgramFiles(x86)", raising=False)

    logs = []
    assert detect_scope_for_install(str(tmp_path / "anywhere" / "Y-code"),
                                    log=logs.append) == "machine"
    assert any("Program Files" in m for m in logs)


def test_verify_install_dir_accepts_registry_marker(tmp_path, monkeypatch):
    install_dir = tmp_path / "installed"
    install_dir.mkdir()
    (install_dir / "Y-code.exe").write_text("gui", encoding="utf-8")

    class _FakeKey:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    values = {"InstallLocation": str(install_dir), "YcodeInstallMarker": "Y-code"}
    monkeypatch.setattr(ycode_uninstall.winreg, "OpenKey",
                        lambda hive, path: _FakeKey())
    monkeypatch.setattr(ycode_uninstall.winreg, "QueryValueEx",
                        lambda key, name: (values[name], winreg.REG_SZ))

    assert ycode_uninstall._verify_ycode_install_dir(str(install_dir)) is True

    values["InstallLocation"] = str(tmp_path / "elsewhere")
    assert ycode_uninstall._verify_ycode_install_dir(str(install_dir)) is False

import ast
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

import build_release
from core import command_policy, updater

REPO_ROOT = Path(__file__).resolve().parent.parent


def _extract_js_function(html_text: str, fn_name: str) -> str:
    start = html_text.index(f"function {fn_name}(")
    brace_start = html_text.index("{", start)
    depth = 0
    for idx in range(brace_start, len(html_text)):
        ch = html_text[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return html_text[start : idx + 1]
    raise AssertionError(f"Unclosed JS function {fn_name}")


def test_setup_py_declares_dual_cli_entrypoints():
    setup_source = (REPO_ROOT / "setup.py").read_text(encoding="utf-8")
    tree = ast.parse(setup_source)
    console_scripts = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            for k, v in zip(node.keys, node.values):
                if isinstance(k, ast.Constant) and k.value == "console_scripts":
                    if isinstance(v, ast.List):
                        console_scripts.extend(
                            elt.value for elt in v.elts if isinstance(elt, ast.Constant)
                        )
    assert "xingyaocode = main:run_cli" in console_scripts
    assert "ycode = main:run_cli" in console_scripts


def test_build_release_naming_cleanup_and_bundle_audit(tmp_path):
    assert build_release.versioned_setup_name("ycode_setup", "1.4.9") == "XingYaoCode-1.4.9"
    assert build_release.versioned_setup_name("ycode_cli_setup", "1.4.9") == "XingYaoCode-CLI-1.4.9"

    dist_dir = tmp_path / "dist"
    dist_dir.mkdir()
    for fname in (
        "XingYaoCode-1.4.8.exe",
        "Y-code-1.4.8.exe",
        "ycode_setup_v1.4.8.exe",
        "XingYaoCode-CLI-1.4.9.exe",
    ):
        (dist_dir / fname).write_bytes(b"stub")

    build_release._clean_old_setups(str(dist_dir), "full")
    assert not (dist_dir / "XingYaoCode-1.4.8.exe").exists()
    assert not (dist_dir / "Y-code-1.4.8.exe").exists()
    assert not (dist_dir / "ycode_setup_v1.4.8.exe").exists()
    assert (dist_dir / "XingYaoCode-CLI-1.4.9.exe").exists()

    (dist_dir / "XingYaoCode-1.4.9.exe").write_bytes(b"full")
    (dist_dir / "Y-code-cli-1.4.8.exe").write_bytes(b"legacy-cli")
    build_release._clean_old_setups(str(dist_dir), "cli")
    assert not (dist_dir / "XingYaoCode-CLI-1.4.9.exe").exists()
    assert not (dist_dir / "Y-code-cli-1.4.8.exe").exists()
    assert (dist_dir / "XingYaoCode-1.4.9.exe").exists()

    clean_bundle = tmp_path / "bundle_clean"
    (clean_bundle / "_internal").mkdir(parents=True)
    build_release.audit_bundle_cleanliness(str(clean_bundle))

    bad_xy = tmp_path / "bundle_xy"
    (bad_xy / ".xingyaocode").mkdir(parents=True)
    with pytest.raises(RuntimeError, match="禁止携带"):
        build_release.audit_bundle_cleanliness(str(bad_xy))


def test_brand_metadata_updater_and_command_policy():
    publish_text = (REPO_ROOT / "publish_release.py").read_text(encoding="utf-8")
    assert '星瑶Code (XingYaoCode) v{version}' in publish_text
    assert updater.HTTP_USER_AGENT.startswith("XingYaoCode-Updater/")
    assert "xingyaocode-desktop" in command_policy._PROTECTED_SELF_PROCESS_NAMES


def test_website_and_admin_js_asset_pickers():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js not available in PATH")

    website_html = (REPO_ROOT / "website" / "index.html").read_text(encoding="utf-8")
    admin_html = (REPO_ROOT / "site_admin" / "admin.html").read_text(encoding="utf-8")

    pick_fn = _extract_js_function(website_html, "pickWindowsInstaller")
    admin_fn = _extract_js_function(admin_html, "giteeReleaseFrom")

    script = f"""
{pick_fn}
{admin_fn}
const assert = require('assert');

// 1. CLI-only release must NEVER be chosen as desktop installer
assert.strictEqual(
  pickWindowsInstaller([{{name: 'XingYaoCode-CLI-1.4.9.exe', browser_download_url: 'https://example.com/cli.exe'}}], 'v1.4.9'),
  null
);
assert.strictEqual(
  giteeReleaseFrom({{tag_name: 'v1.4.9', assets: [{{name: 'XingYaoCode-CLI-1.4.9.exe', browser_download_url: 'https://example.com/cli.exe'}}]}}),
  null
);
assert.strictEqual(
  pickWindowsInstaller([{{name: 'Y-code-cli-1.4.8.exe', browser_download_url: 'https://example.com/legacy-cli.exe'}}], 'v1.4.8'),
  null
);

// 2. Mixed assets must pick desktop installer, even when CLI comes first
const mixed = [
  {{name: 'XingYaoCode-CLI-1.4.9.exe', browser_download_url: 'https://example.com/cli.exe'}},
  {{name: 'XingYaoCode-1.4.9.exe', browser_download_url: 'https://example.com/desktop.exe'}},
];
assert.strictEqual(pickWindowsInstaller(mixed, 'v1.4.9').name, 'XingYaoCode-1.4.9.exe');
assert.strictEqual(giteeReleaseFrom({{tag_name: 'v1.4.9', assets: mixed}}).fileName, 'XingYaoCode-1.4.9.exe');

// 3. Split-part desktop must fall back to tag URL and never CLI exe
const splitAssets = [
  {{name: 'XingYaoCode-CLI-1.4.9.exe', browser_download_url: 'https://example.com/cli.exe'}},
  {{name: 'XingYaoCode-1.4.9.exe.part1', browser_download_url: 'https://example.com/p1'}},
];
const webSplit = pickWindowsInstaller(splitAssets, 'v1.4.9');
assert.strictEqual(webSplit.name, 'XingYaoCode-1.4.9.exe');
assert(webSplit.browser_download_url.includes('/releases/tag/v1.4.9'));
const admSplit = giteeReleaseFrom({{tag_name: 'v1.4.9', assets: splitAssets}});
assert.strictEqual(admSplit.fileName, 'XingYaoCode-1.4.9.exe');
assert(admSplit.windowsUrl.includes('/releases/tag/v1.4.9'));

// 4. Legacy Y-code desktop still supported when new name absent
const legacyAssets = [
  {{name: 'Y-code-cli-1.4.8.exe', browser_download_url: 'https://example.com/cli.exe'}},
  {{name: 'Y-code-1.4.8.exe', browser_download_url: 'https://example.com/legacy.exe'}},
];
assert.strictEqual(pickWindowsInstaller(legacyAssets, 'v1.4.8').name, 'Y-code-1.4.8.exe');
assert.strictEqual(giteeReleaseFrom({{tag_name: 'v1.4.8', assets: legacyAssets}}).fileName, 'Y-code-1.4.8.exe');
console.log('JS_PICKERS_OK');
"""
    res = subprocess.run([node, "-e", script], capture_output=True, text=True, encoding="utf-8")
    assert res.returncode == 0, res.stderr or res.stdout
    assert "JS_PICKERS_OK" in res.stdout


def test_csc_launcher_e2e_desktop_exe_and_cli_alias(tmp_path):
    csc = build_release.find_csc()
    if not csc:
        pytest.skip("csc.exe not available")

    app_dir = tmp_path / "app"
    app_dir.mkdir()
    workdir = tmp_path / "user_project"
    workdir.mkdir()

    mock_cs = tmp_path / "mock_desktop.cs"
    mock_cs.write_text(
        """
using System;
using System.Text;

class MockDesktop {
    static int Main(string[] args) {
        Console.InputEncoding = Encoding.UTF8;
        Console.OutputEncoding = Encoding.UTF8;
        string stdinLine = Console.ReadLine() ?? "";
        Console.WriteLine("CWD=" + Environment.CurrentDirectory);
        Console.WriteLine("STDIN=" + stdinLine);
        Console.WriteLine("ARGC=" + args.Length);
        for (int i = 0; i < args.Length; i++) {
            string b64 = Convert.ToBase64String(Encoding.UTF8.GetBytes(args[i]));
            Console.WriteLine("ARG=" + b64);
        }
        return 42;
    }
}
""",
        encoding="utf-8",
    )
    desktop_exe = app_dir / "XingYaoCode-Desktop.exe"
    r1 = subprocess.run(
        [csc, "/nologo", "/target:exe", "/platform:anycpu", f"/out:{desktop_exe}", str(mock_cs)],
        capture_output=True,
        text=True,
    )
    assert r1.returncode == 0, r1.stdout + r1.stderr

    xingyaocode_exe = app_dir / "xingyaocode.exe"
    r2 = subprocess.run(
        [
            csc,
            "/nologo",
            "/target:exe",
            "/platform:anycpu",
            "/optimize+",
            f"/out:{xingyaocode_exe}",
            str(REPO_ROOT / "packaging" / "ycode_launcher.cs"),
        ],
        capture_output=True,
        text=True,
    )
    assert r2.returncode == 0, r2.stdout + r2.stderr
    ycode_exe = app_dir / "ycode.exe"
    shutil.copy2(xingyaocode_exe, ycode_exe)

    test_args = ["--help", "hello world", 'key="quoted"', "你好星瑶"]
    for exe in (xingyaocode_exe, ycode_exe):
        proc = subprocess.run(
            [str(exe), *test_args],
            cwd=str(workdir),
            input="ping-stdin\n".encode("utf-8"),
            capture_output=True,
        )
        assert proc.returncode == 42
        lines = proc.stdout.decode("utf-8", errors="strict").splitlines()
        assert f"CWD={workdir}" in lines
        assert "STDIN=ping-stdin" in lines
        decoded_args = [
            base64.b64decode(line[4:]).decode("utf-8")
            for line in lines
            if line.startswith("ARG=")
        ]
        assert decoded_args == ["--cli", *test_args]

    # Legacy fallback when only Y-code.exe is present
    legacy_dir = tmp_path / "legacy_app"
    legacy_dir.mkdir()
    shutil.copy2(desktop_exe, legacy_dir / "Y-code.exe")
    shutil.copy2(xingyaocode_exe, legacy_dir / "xingyaocode.exe")
    proc_legacy = subprocess.run(
        [str(legacy_dir / "xingyaocode.exe"), "fallback-arg"],
        cwd=str(workdir),
        input=b"ok\n",
        capture_output=True,
    )
    assert proc_legacy.returncode == 42
    decoded_legacy = [
        base64.b64decode(line[4:]).decode("utf-8")
        for line in proc_legacy.stdout.decode("utf-8").splitlines()
        if line.startswith("ARG=")
    ]
    assert decoded_legacy == ["--cli", "fallback-arg"]


def test_inno_iss_compile_and_isolated_silent_install_uninstall(tmp_path):
    iscc = build_release._find_iscc()
    if not iscc:
        pytest.skip("ISCC.exe (Inno Setup) not available")

    repo_copy = tmp_path / "repo"
    pkg_dir = repo_copy / "packaging"
    pkg_dir.mkdir(parents=True)
    shutil.copytree(REPO_ROOT / "assets", repo_copy / "assets")
    for fname in ("ycode_inno.iss", "ChineseSimplified.isl", "LICENSE_DISCLAIMER.txt"):
        shutil.copy2(REPO_ROOT / "packaging" / fname, pkg_dir / fname)

    iss_text = (pkg_dir / "ycode_inno.iss").read_text(encoding="utf-8-sig")
    assert "SeedUserConfig" not in iss_text
    assert "PrivilegesRequired=lowest" in iss_text
    assert "PrivilegesRequiredOverridesAllowed=dialog" in iss_text
    assert r"DefaultDirName={autopf}\XingYaoCode" in iss_text
    assert "runasoriginaluser" in iss_text

    dist_app = repo_copy / "dist" / "ycode"
    (dist_app / "_internal").mkdir(parents=True)
    (dist_app / "XingYaoCode-Desktop.exe").write_bytes(b"MZ-desktop")
    (dist_app / "xingyaocode.exe").write_bytes(b"MZ-cli")
    (dist_app / "ycode.exe").write_bytes(b"MZ-cli-alias")
    (dist_app / "_internal" / "version.txt").write_text("9.9.9\n", encoding="utf-8")

    build_release.generate_inno_wizard_bitmaps(str(repo_copy), "9.9.9")

    # 1. Compile untouched packaging/ycode_inno.iss for full & cli modes
    for mode, out_base in (("full", "XingYaoCode-9.9.9"), ("cli", "XingYaoCode-CLI-9.9.9")):
        comp = subprocess.run(
            [
                iscc,
                "/DAppVersion=9.9.9",
                "/DVersionInfoVersion=9.9.9.0",
                f"/DInstallMode={mode}",
                f"/DOutputBaseFilename={out_base}",
                str(pkg_dir / "ycode_inno.iss"),
            ],
            cwd=str(pkg_dir),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        assert comp.returncode == 0, comp.stdout + comp.stderr
        assert (repo_copy / "dist" / f"{out_base}.exe").is_file()

    # 2. Isolated throwaway-AppId silent non-elevated install & uninstall test:
    #    - throwaway GUID AppId so host HKCU/HKLM production keys are untouched
    #    - remove [Icons] so no real Desktop / Start Menu shortcuts are written
    #    - no-op StopRunningYCode / PATH / legacy registry mutators so running host processes & PATH stay untouched
    isolated_iss_text = iss_text
    throwaway_guid = str(uuid.uuid4()).upper()
    isolated_iss_text = isolated_iss_text.replace(
        "AppId={{F2C3B7A4-93B8-49E7-8F6F-9C5C5E9C143E}",
        f"AppId={{{{{throwaway_guid}}}",
    )
    isolated_iss_text = re.sub(
        r"(?ms)^\[Icons\]\r?\n.*?(?=^\[Run\]\r?\n)",
        "",
        isolated_iss_text,
    )
    isolated_iss_text = isolated_iss_text.replace(
        "  StopRunningYCode;\n  Result := '';",
        "  Result := '';",
    ).replace(
        "  StopRunningYCode;\r\n  Result := '';",
        "  Result := '';",
    ).replace(
        "  StopRunningYCode;\n  Result := True;",
        "  Result := True;",
    ).replace(
        "  StopRunningYCode;\r\n  Result := True;",
        "  Result := True;",
    )
    isolated_iss_text = re.sub(
        r"(?m)^\s+(DeleteLegacyShortcuts|DeleteLegacyUninstallKeys|ConfigureCliPath|RefreshIconCache|RemoveConfiguredCliPath|DeleteCliPathState);\s*$",
        "      Log('disabled in isolated test');",
        isolated_iss_text,
    )

    isolated_iss = pkg_dir / "ycode_inno_isolated.iss"
    isolated_iss.write_text(isolated_iss_text, encoding="utf-8-sig")

    comp_iso = subprocess.run(
        [
            iscc,
            "/DAppVersion=9.9.9",
            "/DVersionInfoVersion=9.9.9.0",
            "/DInstallMode=full",
            "/DOutputBaseFilename=XingYaoCode-IsolatedTest-9.9.9",
            str(isolated_iss),
        ],
        cwd=str(pkg_dir),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert comp_iso.returncode == 0, comp_iso.stdout + comp_iso.stderr

    setup_exe = repo_copy / "dist" / "XingYaoCode-IsolatedTest-9.9.9.exe"
    install_dir = tmp_path / "installed_app"
    install_log = tmp_path / "install.log"
    uninst_log = tmp_path / "uninstall.log"
    isolated_home = tmp_path / "isolated_home"
    isolated_home.mkdir()
    # Pre-seed user data that uninstall MUST preserve
    user_data = isolated_home / ".xingyaocode"
    user_data.mkdir()
    (user_data / "config.json").write_text('{"active_model_id": "keep-me"}', encoding="utf-8")

    env = os.environ.copy()
    env["USERPROFILE"] = str(isolated_home)
    env["HOME"] = str(isolated_home)

    inst = subprocess.run(
        [
            str(setup_exe),
            "/VERYSILENT",
            "/SUPPRESSMSGBOXES",
            "/NORESTART",
            "/CURRENTUSER",
            f"/DIR={install_dir}",
            f"/LOG={install_log}",
        ],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    try:
        assert inst.returncode == 0, install_log.read_text(encoding="utf-8", errors="replace")
        log_text = install_log.read_text(encoding="utf-8", errors="replace")
        assert "User privileges: None" in log_text
        assert "Administrative install mode: No" in log_text
        assert (install_dir / "XingYaoCode-Desktop.exe").is_file()
        assert not (isolated_home / ".ycode").exists()
        assert (install_dir / "unins000.exe").is_file()
    finally:
        unins = install_dir / "unins000.exe"
        if unins.is_file():
            u_proc = subprocess.run(
                [
                    str(unins),
                    "/VERYSILENT",
                    "/SUPPRESSMSGBOXES",
                    "/NORESTART",
                    f"/LOG={uninst_log}",
                ],
                env=env,
                capture_output=True,
                timeout=60,
            )
            assert u_proc.returncode == 0

    assert not (install_dir / "XingYaoCode-Desktop.exe").exists()
    assert json.loads((user_data / "config.json").read_text(encoding="utf-8"))["active_model_id"] == "keep-me"

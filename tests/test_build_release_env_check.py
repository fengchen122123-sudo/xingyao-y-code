import importlib.util

import build_release


def _patch_find_spec(monkeypatch, missing_names):
    real_find_spec = importlib.util.find_spec

    def fake_find_spec(name, *args, **kwargs):
        if name in missing_names:
            return None
        return real_find_spec(name, *args, **kwargs)

    monkeypatch.setattr(importlib.util, "find_spec", fake_find_spec)


def test_collect_all_targets_from_spec_parses_quote_styles_and_dedupes(tmp_path):
    spec = tmp_path / "ycode.spec"
    spec.write_text(
        "a = collect_all('litellm')\n"
        "b = collect_all(  'litellm'  )\n"
        'c = collect_all("tiktoken_ext")\n',
        encoding="utf-8",
    )
    assert build_release.collect_all_targets_from_spec(str(spec)) == [
        "litellm",
        "tiktoken_ext",
    ]


def test_collect_all_targets_from_spec_skips_comment_lines(tmp_path):
    spec = tmp_path / "ycode.spec"
    spec.write_text(
        "# 以前这里写过 collect_all('fake_comment_pkg')\n"
        "d, e, f = collect_all('winpty')  # 行尾注释 collect_all('also_fake')\n",
        encoding="utf-8",
    )
    assert build_release.collect_all_targets_from_spec(str(spec)) == ["winpty"]


def test_missing_target_is_reported(monkeypatch):
    _patch_find_spec(monkeypatch, {"winpty"})
    assert build_release.find_missing_collect_all_targets(["litellm", "winpty"]) == [
        "winpty"
    ]


def test_all_present_reports_nothing(monkeypatch):
    _patch_find_spec(monkeypatch, set())
    assert build_release.find_missing_collect_all_targets(["litellm", "winpty"]) == []


def test_find_spec_import_error_counts_as_missing(monkeypatch):
    def raising_find_spec(name, *args, **kwargs):
        raise ImportError("No module named 'parent'")

    monkeypatch.setattr(importlib.util, "find_spec", raising_find_spec)
    assert build_release.find_missing_collect_all_targets(["parent.child"]) == [
        "parent.child"
    ]


def test_real_spec_targets_importable_in_build_env():
    import os

    project_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    targets = build_release.collect_all_targets_from_spec(
        os.path.join(project_dir, "ycode.spec")
    )
    assert "winpty" in targets
    assert build_release.find_missing_collect_all_targets(targets) == []


def test_find_missing_core_bundle_files_catches_missing_webview_arch(tmp_path):
    for rel_path in build_release.REQUIRED_CORE_BUNDLE_FILES:
        target = tmp_path / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"dll")

    assert build_release.find_missing_core_bundle_files(str(tmp_path)) == []

    arm64_dll = tmp_path / "_internal" / "webview" / "lib" / "runtimes" / "win-arm64" / "native" / "WebView2Loader.dll"
    arm64_dll.unlink()
    missing = build_release.find_missing_core_bundle_files(str(tmp_path))
    assert len(missing) == 1
    assert "win-arm64" in missing[0]


def test_verify_core_bundle_files_exits_when_incomplete(tmp_path):
    import pytest

    with pytest.raises(SystemExit) as exc_info:
        build_release.verify_core_bundle_files(str(tmp_path))
    assert exc_info.value.code == 1


def test_to_four_part_version_formats_standard_and_short_versions():
    assert build_release._to_four_part_version("1.4.4") == "1.4.4.0"
    assert build_release._to_four_part_version("1.4.4.2") == "1.4.4.2"
    assert build_release._to_four_part_version("2.0-beta3") == "2.0.3.0"


def test_find_iscc_prefers_localappdata_inno_dir(tmp_path, monkeypatch):
    local_app = tmp_path / "LocalAppData"
    iscc = local_app / "Programs" / "Inno" / "ISCC.exe"
    iscc.parent.mkdir(parents=True)
    iscc.write_bytes(b"MZ")
    monkeypatch.setenv("LOCALAPPDATA", str(local_app))
    assert build_release._find_iscc() == str(iscc)


def test_audit_bundle_cleanliness_rejects_root_config_and_ycode_dir(tmp_path):
    import pytest

    bundle = tmp_path / "ycode"
    (bundle / "_internal").mkdir(parents=True)
    build_release.audit_bundle_cleanliness(str(bundle))

    cfg = bundle / "config.json"
    cfg.write_text("{}", encoding="utf-8")
    with pytest.raises(RuntimeError):
        build_release.audit_bundle_cleanliness(str(bundle))
    cfg.unlink()

    leaked = bundle / "_internal" / ".ycode"
    leaked.mkdir()
    with pytest.raises(RuntimeError):
        build_release.audit_bundle_cleanliness(str(bundle))


def test_generate_inno_wizard_bitmaps_creates_24bit_bmps(tmp_path):
    import os
    import shutil
    from PIL import Image

    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    assets_dir = tmp_path / "assets"
    assets_dir.mkdir()
    shutil.copy2(os.path.join(repo_root, "assets", "ycode_rounded.png"), assets_dir / "ycode_rounded.png")

    banner_path, small_path = build_release.generate_inno_wizard_bitmaps(str(tmp_path), "1.4.4")
    with Image.open(banner_path) as banner:
        assert banner.format == "BMP"
        assert banner.mode == "RGB"
        assert banner.size == (328, 628)
    with Image.open(small_path) as small:
        assert small.format == "BMP"
        assert small.mode == "RGB"
        assert small.size == (110, 116)


def test_inno_iss_and_chinese_isl_ready():
    import os

    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    iss_path = os.path.join(repo_root, "packaging", "ycode_inno.iss")
    isl_path = os.path.join(repo_root, "packaging", "ChineseSimplified.isl")
    assert os.path.isfile(isl_path)
    iss_text = open(iss_path, encoding="utf-8-sig").read()
    for token in (
        "Compression=lzma2/max",
        "WizardImageFile=wizard_banner.bmp",
        "WizardSmallImageFile=wizard_small.bmp",
        'MessagesFile: "ChineseSimplified.isl"',
        "StopRunningYCode",
        "PrepareToInstall",
        "InitializeUninstall",
        "DeleteLegacyUninstallKeys",
    ):
        assert token in iss_text


def test_component_zip_matches_abi_handles_all_cases(tmp_path):
    import json
    import zipfile

    matched = tmp_path / "matched.zip"
    with zipfile.ZipFile(matched, "w") as zf:
        zf.writestr("COMPONENT.json", json.dumps({"abi": "cp314"}))
    assert build_release._component_zip_matches_abi(str(matched), "cp314") is True
    assert build_release._component_zip_matches_abi(str(matched), "cp312") is False

    missing_abi = tmp_path / "missing_abi.zip"
    with zipfile.ZipFile(missing_abi, "w") as zf:
        zf.writestr("COMPONENT.json", json.dumps({"search_version": "9.14.4"}))
    assert build_release._component_zip_matches_abi(str(missing_abi), "cp314") is False

    corrupt = tmp_path / "corrupt.zip"
    corrupt.write_bytes(b"not-a-zip")
    assert build_release._component_zip_matches_abi(str(corrupt), "cp314") is False


def test_component_build_repacks_when_existing_zip_has_wrong_abi(tmp_path):
    import json
    import sys
    import zipfile

    expected_abi = f"cp{sys.version_info.major}{sys.version_info.minor}"
    site_packages = tmp_path / "venv" / "Lib" / "site-packages"
    for pkg in ("playwright", "greenlet", "pyee", "ddgs", "primp", "lxml", "fake_useragent"):
        (site_packages / pkg).mkdir(parents=True, exist_ok=True)
        (site_packages / pkg / "__init__.py").write_text("", encoding="utf-8")
    (site_packages / "playwright" / "_repo_version.py").write_text(
        'version = "1.62.0"\n', encoding="utf-8"
    )
    (site_packages / "ddgs" / "__init__.py").write_text(
        '__version__ = "9.14.4"\n', encoding="utf-8"
    )

    dist_dir = tmp_path / "dist"
    dist_dir.mkdir()
    old_pw_zip = dist_dir / "playwright-component-1.62.0.zip"
    with zipfile.ZipFile(old_pw_zip, "w") as zf:
        zf.writestr("COMPONENT.json", json.dumps({"playwright_version": "1.62.0", "abi": "cp399"}))
    old_search_zip = dist_dir / "search-component-9.14.4.zip"
    with zipfile.ZipFile(old_search_zip, "w") as zf:
        zf.writestr("COMPONENT.json", json.dumps({"search_version": "9.14.4"}))

    pw_out = build_release.step0b_build_playwright_component(str(tmp_path))
    search_out = build_release.step0e_build_search_component(str(tmp_path))

    with zipfile.ZipFile(pw_out, "r") as zf:
        pw_manifest = json.loads(zf.read("COMPONENT.json").decode("utf-8"))
    with zipfile.ZipFile(search_out, "r") as zf:
        search_manifest = json.loads(zf.read("COMPONENT.json").decode("utf-8"))

    assert pw_manifest["abi"] == expected_abi
    assert search_manifest["abi"] == expected_abi
    assert search_manifest["python_version"] == f"{sys.version_info.major}.{sys.version_info.minor}"


def test_inno_iss_excludes_anchor_to_root():
    import os
    import re

    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    iss_path = os.path.join(repo_root, "packaging", "ycode_inno.iss")
    iss_text = open(iss_path, encoding="utf-8-sig").read()

    exclude_lines = [
        line.strip()
        for line in iss_text.splitlines()
        if "recursesubdirs" in line.lower() and "excludes:" in line.lower()
    ]
    assert exclude_lines, "expected recursesubdirs entries with Excludes in ycode_inno.iss"
    for line in exclude_lines:
        m = re.search(r'Excludes:\s*"([^"]+)"', line, re.IGNORECASE)
        assert m, f"failed to parse Excludes in line: {line}"
        patterns = [p.strip() for p in m.group(1).split(",") if p.strip()]
        assert patterns
        for pat in patterns:
            assert pat.startswith("\\"), (
                f"Inno Setup recursesubdirs Excludes pattern {pat!r} must start with '\\\\' "
                "so nested files like _internal\\pets\\xingyao_pet\\src\\renderer\\config.json "
                "are not accidentally excluded"
            )


def test_verify_inno_included_files_catches_missing_pet_config():
    import pytest

    ok_stdout = "\n".join([
        r"   Compressing: E:\fch\Y-code_tui\dist\ycode\Y-code.exe",
        r"   Compressing: E:\fch\Y-code_tui\dist\ycode\_internal\pets\xingyao_pet\src\main.js",
        r"   Compressing: E:\fch\Y-code_tui\dist\ycode\_internal\pets\xingyao_pet\src\renderer\config.json",
    ])
    build_release._verify_inno_included_files(ok_stdout)

    missing_cfg_stdout = "\n".join([
        r"   Compressing: E:\fch\Y-code_tui\dist\ycode\Y-code.exe",
        r"   Compressing: E:\fch\Y-code_tui\dist\ycode\_internal\pets\xingyao_pet\src\main.js",
    ])
    with pytest.raises(RuntimeError, match="config.json"):
        build_release._verify_inno_included_files(missing_cfg_stdout)

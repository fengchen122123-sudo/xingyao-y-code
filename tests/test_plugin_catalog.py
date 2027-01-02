from __future__ import annotations

import hashlib
import io
import json
import time
import zipfile
from pathlib import Path

import pytest

import config
from core import plugin_catalog


class _FakeResponse:
    def __init__(self, data: bytes) -> None:
        self._data = data
        self._offset = 0
        self.headers = {"Content-Length": str(len(data))}

    def read(self, size: int = -1) -> bytes:
        if size is None or size < 0:
            chunk = self._data[self._offset:]
            self._offset = len(self._data)
            return chunk
        chunk = self._data[self._offset:self._offset + size]
        self._offset += len(chunk)
        return chunk

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, *exc_info) -> bool:
        return False


def _build_plugin_zip(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def _good_plugin_zip(version: str = "0.1.0") -> bytes:
    return _build_plugin_zip(
        {
            "plugin.json": json.dumps(
                {"name": "novel_workspace", "version": version, "enabled": True}
            ).encode("utf-8"),
            "plugin.py": b"def register(registry):\n    pass\n",
            "vendor/note.txt": b"vendored",
        }
    )


@pytest.fixture()
def catalog_env(tmp_path, monkeypatch):
    root = tmp_path / "ycode-data"
    monkeypatch.setattr(config, "YCODE_DIR", str(root))
    monkeypatch.delenv("YCODE_PLUGIN_NOVEL_WORKSPACE_URL", raising=False)
    reloaded = []
    monkeypatch.setattr(plugin_catalog, "_reload_plugins", lambda: reloaded.append(1))
    with plugin_catalog._states_lock:
        plugin_catalog._states.clear()
        plugin_catalog._cancel_events.clear()
        plugin_catalog._threads.clear()
    yield root, reloaded
    with plugin_catalog._states_lock:
        plugin_catalog._states.clear()
        plugin_catalog._cancel_events.clear()
        plugin_catalog._threads.clear()


def _wait_until(predicate, timeout: float = 5.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return predicate()


def test_catalog_lists_novel_workspace_as_not_installed(catalog_env):
    items = plugin_catalog.list_downloadable_plugins()
    assert [item["name"] for item in items] == ["novel_workspace"]
    status = items[0]
    assert status["display_name"] == "小说工作台"
    assert status["installed"] is False
    assert status["downloading"] is False


def test_download_installs_into_user_plugin_dir_and_reloads(catalog_env, monkeypatch):
    root, reloaded = catalog_env
    payload = _good_plugin_zip()
    monkeypatch.setenv("YCODE_PLUGIN_NOVEL_WORKSPACE_URL", "https://example.invalid/plugin.zip")
    monkeypatch.setattr(
        plugin_catalog.urllib.request, "urlopen", lambda request, timeout=None: _FakeResponse(payload)
    )

    events = []
    assert plugin_catalog.start_download("novel_workspace", on_event=events.append) is True
    assert _wait_until(lambda: not plugin_catalog.get_plugin_status("novel_workspace")["downloading"])
    status = plugin_catalog.get_plugin_status("novel_workspace")
    assert status["stage"] == "done"
    assert status["installed"] is True
    assert status["version"] == "0.1.0"
    assert (root / "plugins" / "novel_workspace" / "plugin.json").is_file()
    assert (root / "plugins" / "novel_workspace" / "vendor" / "note.txt").is_file()
    assert reloaded
    assert any(event.get("stage") == "done" for event in events)


def test_download_verifies_sha256(catalog_env, monkeypatch):
    root, _reloaded = catalog_env
    payload = _good_plugin_zip()
    monkeypatch.setattr(
        plugin_catalog, "_resolve_source", lambda spec: ("https://example.invalid/plugin.zip", "0" * 64)
    )
    monkeypatch.setattr(
        plugin_catalog.urllib.request, "urlopen", lambda request, timeout=None: _FakeResponse(payload)
    )

    assert plugin_catalog.start_download("novel_workspace") is True
    assert _wait_until(lambda: not plugin_catalog.get_plugin_status("novel_workspace")["downloading"])
    status = plugin_catalog.get_plugin_status("novel_workspace")
    assert status["stage"] == "error"
    assert "SHA256" in status["error"]
    assert status["installed"] is False
    assert not (root / "plugins" / "novel_workspace").exists()


def test_download_accepts_matching_sha256(catalog_env, monkeypatch):
    payload = _good_plugin_zip()
    expected = hashlib.sha256(payload).hexdigest()
    monkeypatch.setattr(
        plugin_catalog, "_resolve_source", lambda spec: ("https://example.invalid/plugin.zip", expected)
    )
    monkeypatch.setattr(
        plugin_catalog.urllib.request, "urlopen", lambda request, timeout=None: _FakeResponse(payload)
    )
    assert plugin_catalog.start_download("novel_workspace") is True
    assert _wait_until(lambda: not plugin_catalog.get_plugin_status("novel_workspace")["downloading"])
    assert plugin_catalog.get_plugin_status("novel_workspace")["installed"] is True


def test_rejects_unsafe_zip_member_paths(catalog_env, monkeypatch):
    root, _reloaded = catalog_env
    payload = _build_plugin_zip(
        {
            "plugin.json": b'{"name":"novel_workspace","version":"0.1.0"}',
            "plugin.py": b"def register(registry): pass",
            "../evil.txt": b"nope",
        }
    )
    monkeypatch.setenv("YCODE_PLUGIN_NOVEL_WORKSPACE_URL", "https://example.invalid/plugin.zip")
    monkeypatch.setattr(
        plugin_catalog.urllib.request, "urlopen", lambda request, timeout=None: _FakeResponse(payload)
    )
    assert plugin_catalog.start_download("novel_workspace") is True
    assert _wait_until(lambda: not plugin_catalog.get_plugin_status("novel_workspace")["downloading"])
    status = plugin_catalog.get_plugin_status("novel_workspace")
    assert status["stage"] == "error"
    assert status["installed"] is False
    assert not (root / "plugins" / "novel_workspace").exists()


def test_requires_plugin_files_in_archive(catalog_env, monkeypatch):
    payload = _build_plugin_zip({"plugin.json": b'{"name":"novel_workspace"}'})
    monkeypatch.setenv("YCODE_PLUGIN_NOVEL_WORKSPACE_URL", "https://example.invalid/plugin.zip")
    monkeypatch.setattr(
        plugin_catalog.urllib.request, "urlopen", lambda request, timeout=None: _FakeResponse(payload)
    )
    assert plugin_catalog.start_download("novel_workspace") is True
    assert _wait_until(lambda: not plugin_catalog.get_plugin_status("novel_workspace")["downloading"])
    status = plugin_catalog.get_plugin_status("novel_workspace")
    assert status["stage"] == "error"
    assert "缺少必需文件" in status["error"]


def test_uninstall_removes_installed_plugin(catalog_env):
    root, reloaded = catalog_env
    target = root / "plugins" / "novel_workspace"
    target.mkdir(parents=True)
    (target / "plugin.json").write_text('{"name":"novel_workspace","version":"0.1.0"}', encoding="utf-8")
    (target / "plugin.py").write_text("def register(registry): pass", encoding="utf-8")
    assert plugin_catalog.get_plugin_status("novel_workspace")["installed"] is True

    ok, msg = plugin_catalog.uninstall("novel_workspace")
    assert ok is True
    assert "卸载" in msg
    assert not target.exists()
    assert plugin_catalog.get_plugin_status("novel_workspace")["installed"] is False
    assert reloaded


def test_unknown_plugin_rejected(catalog_env):
    assert plugin_catalog.start_download("not_a_plugin") is False
    ok, _msg = plugin_catalog.uninstall("not_a_plugin")
    assert ok is False


def test_resolve_source_uses_release_asset_and_digest(catalog_env, monkeypatch):
    from core import components

    digest = "a" * 64
    entry = {
        "body": f"plugin-novel-workspace-0.1.0.zip  SHA256={digest}",
        "assets": [
            {
                "name": "XingYaoCode-1.4.12.exe",
                "browser_download_url": "https://gitee.com/demo/repo/releases/download/v1/app.exe",
            },
            {
                "name": "plugin-novel-workspace-0.1.0.zip",
                "browser_download_url": "https://gitee.com/demo/repo/releases/download/v1/plugin-novel-workspace-0.1.0.zip",
            },
        ],
    }
    monkeypatch.setattr(components, "_fetch_latest_release_entry", lambda: entry)

    url, sha = plugin_catalog._resolve_source(
        plugin_catalog.get_spec("novel_workspace")
    )
    assert url.endswith("plugin-novel-workspace-0.1.0.zip")
    assert sha == digest


def test_resolve_source_raises_without_release_asset(catalog_env, monkeypatch):
    from core import components

    monkeypatch.setattr(
        components,
        "_fetch_latest_release_entry",
        lambda: {"body": "", "assets": [{"name": "XingYaoCode.exe"}]},
    )
    with pytest.raises(plugin_catalog.PluginDownloadError):
        plugin_catalog._resolve_source(plugin_catalog.get_spec("novel_workspace"))


def test_build_release_ships_plugin_package_with_components(tmp_path):
    import build_release

    assert any(
        prefix == "plugin-novel-workspace"
        for prefix, _title, _size in build_release.RELEASE_COMPONENTS
    )
    src = tmp_path / "plugin_packages" / "novel_workspace"
    src.mkdir(parents=True)
    (src / "plugin.json").write_text(
        json.dumps({"name": "novel_workspace", "version": "9.9.9"}), encoding="utf-8"
    )
    (src / "plugin.py").write_text("def register(registry): pass", encoding="utf-8")
    produced = build_release.step0f_build_plugin_packages(str(tmp_path))
    assert produced and produced[0].endswith("plugin-novel-workspace-9.9.9.zip")
    with zipfile.ZipFile(produced[0]) as archive:
        names = archive.namelist()
    assert "plugin.json" in names and "plugin.py" in names
    assert (
        build_release.find_component_archive(str(tmp_path), "plugin-novel-workspace")
        == produced[0]
    )

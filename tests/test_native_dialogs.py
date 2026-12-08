from __future__ import annotations

import base64
import io
import os
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

import core.native_dialogs as native_dialogs
import gui_bridge
from gui_bridge import ApiBridge


def _make_png_data_url() -> str:
    buf = io.BytesIO()
    Image.new("RGB", (4, 4), color=(10, 20, 30)).save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/png;base64,{b64}"


def _make_separated_bridge(tmp_path: Path) -> ApiBridge:
    bridge = ApiBridge.__new__(ApiBridge)
    bridge._window = None
    bridge._local_gateway = object()
    bridge._lan_server = None
    bridge._lan_lock = None
    bridge._current_session = "chat"
    bridge._session_workdir = lambda name: "GLOBAL"
    bridge._get_file_tree = lambda path: []
    bridge.get_sessions = lambda: []
    bridge._build_skill_list = lambda: []

    class _StubMemory:
        def __init__(self):
            self.added: list[str] = []

        def add_workspace(self, path: str) -> None:
            self.added.append(path)

    bridge._memory = _StubMemory()
    return bridge


def _make_bare_bridge() -> ApiBridge:
    bridge = ApiBridge.__new__(ApiBridge)
    bridge._window = None
    bridge._local_gateway = None
    bridge._memory = None
    return bridge


def test_parse_file_types_and_default_extension():
    assert native_dialogs.parse_file_types(None) == [("所有文件 (*.*)", "*.*")]
    assert native_dialogs.parse_file_types([]) == [("所有文件 (*.*)", "*.*")]
    assert native_dialogs.parse_file_types(["   ", "invalid"]) == [("所有文件 (*.*)", "*.*")]

    parsed = native_dialogs.parse_file_types([
        "星瑶Code GUI Theme (*.zip)",
        "Images (*.png;*.jpg;*.jpeg;*.webp)",
        "Workflow (*.dwf.ts;*.ts)",
        "*.txt;*.md",
    ])
    assert parsed == [
        ("星瑶Code GUI Theme (*.zip)", "*.zip"),
        ("Images (*.png;*.jpg;*.jpeg;*.webp)", "*.png;*.jpg;*.jpeg;*.webp"),
        ("Workflow (*.dwf.ts;*.ts)", "*.dwf.ts;*.ts"),
        ("*.txt;*.md", "*.txt;*.md"),
    ]

    assert native_dialogs.extract_default_extension("theme.zip", ()) == "zip"
    assert native_dialogs.extract_default_extension("noext", ("Images (*.png;*.jpg)",)) == "png"
    assert native_dialogs.extract_default_extension("", ("所有文件 (*.*)",)) == ""
    assert native_dialogs.extract_default_extension("", ("Workflow (*.dwf.ts;*.ts)",)) == "dwf.ts"


def test_open_native_file_dialog_validation_dispatch_and_single_flight(monkeypatch):
    with pytest.raises(ValueError):
        native_dialogs.open_native_file_dialog("invalid_kind")

    calls: list[dict] = []
    entered = threading.Event()
    release = threading.Event()

    def fake_runner(**kwargs):
        calls.append(kwargs)
        entered.set()
        release.wait(timeout=2.0)
        return ("C:\\picked\\demo.txt",)

    target_attr = "_run_windows_dialog" if sys.platform == "win32" else "_run_non_windows_dialog"
    monkeypatch.setattr(native_dialogs, target_attr, fake_runner)
    focused = []
    monkeypatch.setattr(native_dialogs, "_focus_active_dialog_win32", lambda hwnd: focused.append(hwnd))

    results: list[object] = []

    def _t1():
        results.append(native_dialogs.open_native_file_dialog("open", allow_multiple=True))

    t1 = threading.Thread(target=_t1)
    t1.start()
    assert entered.wait(timeout=2.0)

    # Concurrent second call must fail fast without stacking another modal
    second = native_dialogs.open_native_file_dialog("folder")
    assert second is None
    assert len(focused) == 1

    release.set()
    t1.join(timeout=2.0)
    assert results == [("C:\\picked\\demo.txt",)]
    assert len(calls) == 1
    assert calls[0]["kind"] == "open"
    assert calls[0]["allow_multiple"] is True


@pytest.mark.skipif(sys.platform != "win32", reason="Windows COM probe only runs on win32")
def test_windows_com_dialog_setup_probe():
    cwd = os.getcwd()
    assert native_dialogs._probe_windows_com_dialog_setup("folder", directory=cwd) is True
    assert (
        native_dialogs._probe_windows_com_dialog_setup(
            "open",
            directory=cwd,
            file_types=("Images (*.png;*.jpg)", "Workflow (*.dwf.ts;*.ts)"),
        )
        is True
    )
    assert (
        native_dialogs._probe_windows_com_dialog_setup(
            "save",
            directory=cwd,
            file_types=("星瑶Code GUI Theme (*.zip)",),
            save_filename="theme.zip",
        )
        is True
    )


def test_separated_mode_dialogs_use_native_helper(tmp_path, monkeypatch):
    bridge = _make_separated_bridge(tmp_path)
    proj_dir = tmp_path / "proj"
    proj_dir.mkdir()
    sample_file = tmp_path / "sample.txt"
    sample_file.write_text("hi", encoding="utf-8")
    media_src = tmp_path / "media.png"
    media_src.write_bytes(b"\x89PNG\r\n\x1a\npayload")
    media_dest = tmp_path / "saved_media.png"
    snip_dest = tmp_path / "snip_out"
    theme_zip = tmp_path / "theme.zip"
    theme_zip.write_bytes(b"zip")
    theme_export = tmp_path / "exported"
    theme_img = tmp_path / "bg.png"
    theme_img.write_bytes(b"png")
    video_file = tmp_path / "clip.mp4"
    video_file.write_bytes(b"mp4")
    out_dir = tmp_path / "out_dir"
    out_dir.mkdir()

    calls: list[tuple[str, dict]] = []

    def fake_open_native(kind: str, **kwargs):
        calls.append((kind, kwargs))
        if kind == "folder":
            return (str(out_dir if "桌面" in str(kwargs.get("directory", "")) or len(calls) > 2 else proj_dir),)
        if kind == "open":
            ft = tuple(kwargs.get("file_types") or ())
            if any("Workflow" in item for item in ft):
                return (str(tmp_path / "a.dwf.ts"),)
            if any("Theme" in item for item in ft):
                return (str(theme_zip),)
            if any("Images" in item for item in ft):
                return (str(theme_img),)
            if any("视频文件" in item for item in ft):
                return (str(video_file),)
            return (str(sample_file),)
        if kind == "save":
            sf = kwargs.get("save_filename", "")
            if sf.endswith(".zip"):
                return (str(theme_export),)
            if sf.startswith("ycode截图"):
                return (str(snip_dest),)
            return (str(media_dest),)
        return None

    monkeypatch.setattr(native_dialogs, "open_native_file_dialog", fake_open_native)
    monkeypatch.setattr(gui_bridge.media_server, "local_path_for_url", lambda _url: str(media_src))

    class _StubRepo:
        def import_zip(self, src):
            return {"id": "imported", "src": str(src)}

        def export_zip(self, theme_id, dest):
            return dest

        def import_image(self, theme_id, region, src):
            return f"assets/{region}.png"

    monkeypatch.setattr(gui_bridge, "get_gui_theme_repository", lambda: _StubRepo())
    monkeypatch.setattr(bridge, "describe_background_video", lambda src: {"path": src, "can_convert": True})

    res_ws = bridge.select_workspace_folder()
    assert res_ws["ok"] is True
    assert os.path.normpath(res_ws["workdir"]) == os.path.normpath(str(proj_dir))

    res_folder = bridge.pick_folder_dialog()
    assert res_folder["ok"] is True
    assert os.path.normpath(res_folder["path"]) == os.path.normpath(str(proj_dir))

    res_files = bridge.pick_files()
    assert res_files == {"ok": True, "paths": [str(sample_file)]}

    res_wf = bridge.pick_workflow_files()
    assert res_wf == {"ok": True, "paths": [str(tmp_path / "a.dwf.ts")]}

    res_media = bridge.save_media_image("http://127.0.0.1:5000/m/" + "a" * 64 + ".png", "img")
    assert res_media == {"ok": True, "path": str(media_dest)}
    assert media_dest.read_bytes() == media_src.read_bytes()

    res_imp_theme = bridge.import_gui_theme()
    assert res_imp_theme["ok"] is True and res_imp_theme["theme"]["id"] == "imported"

    res_exp_theme = bridge.export_gui_theme("dark")
    assert res_exp_theme["ok"] is True and res_exp_theme["path"].endswith(".zip")

    res_imp_img = bridge.import_gui_theme_image("dark", "workspace")
    assert res_imp_img == {"ok": True, "asset_path": "assets/workspace.png"}

    res_vid = bridge.pick_background_video()
    assert res_vid["ok"] is True and res_vid["path"] == str(video_file)

    res_out_dir = bridge.pick_background_output_dir()
    assert res_out_dir["ok"] is True and res_out_dir["path"] == str(out_dir)

    res_snip = bridge.snip_save_image(_make_png_data_url(), "ycode截图_test.png")
    assert res_snip["ok"] is True and res_snip["path"].endswith("snip_out.png")
    assert Path(res_snip["path"]).read_bytes().startswith(b"\x89PNG")

    assert len(calls) == 11


def test_bare_bridge_without_window_or_gateway_degrades_safely(tmp_path, monkeypatch):
    bridge = _make_bare_bridge()
    called = []
    monkeypatch.setattr(native_dialogs, "open_native_file_dialog", lambda *a, **k: called.append(a))
    media_src = tmp_path / "m.png"
    media_src.write_bytes(b"x")
    monkeypatch.setattr(gui_bridge.media_server, "local_path_for_url", lambda _url: str(media_src))

    assert bridge.select_workspace_folder() == {"ok": False, "msg": "窗口尚未就绪"}
    assert bridge.pick_folder_dialog() == {"ok": False, "msg": "窗口尚未就绪"}
    assert bridge.pick_files() == {"ok": False, "msg": "窗口尚未就绪"}
    assert bridge.pick_workflow_files() == {"ok": False, "msg": "窗口尚未就绪"}
    assert bridge.save_media_image("http://127.0.0.1:5000/m/" + "a" * 64 + ".png", "img") == {
        "ok": False,
        "msg": "窗口尚未就绪，无法打开保存对话框",
    }
    assert bridge.import_gui_theme()["ok"] is False
    assert bridge.export_gui_theme("dark")["ok"] is False
    assert bridge.import_gui_theme_image("dark", "workspace")["ok"] is False
    assert bridge.pick_background_video()["ok"] is False
    assert bridge.pick_background_output_dir()["ok"] is False
    assert bridge.snip_save_image(_make_png_data_url()) == {"ok": False, "msg": "窗口尚未就绪"}
    assert called == []

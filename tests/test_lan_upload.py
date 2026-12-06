import base64
import os

import pytest

from gui_bridge import ApiBridge


@pytest.fixture
def bridge():
    return ApiBridge()


def test_upload_file_ok(bridge, tmp_path, monkeypatch):
    monkeypatch.setenv("TEMP", str(tmp_path))
    data = base64.b64encode(b"hello-image-bytes").decode()
    res = bridge.upload_file("photo.jpg", data)
    assert res["ok"] is True
    assert os.path.isfile(res["path"])
    assert os.path.basename(res["path"]) == "photo.jpg"
    assert res["path"].endswith(".jpg")
    with open(res["path"], "rb") as f:
        assert f.read() == b"hello-image-bytes"


def test_upload_file_preserves_name_and_avoids_collisions(bridge, tmp_path, monkeypatch):
    monkeypatch.setenv("TEMP", str(tmp_path))
    data1 = base64.b64encode(b"@echo one\n").decode()
    data2 = base64.b64encode(b"@echo two\n").decode()
    r1 = bridge.upload_file("verify_ycode.bat", data1)
    r2 = bridge.upload_file("verify_ycode.bat", data2)
    assert r1["ok"] is True and r2["ok"] is True
    assert os.path.basename(r1["path"]) == "verify_ycode.bat"
    assert os.path.basename(r2["path"]) == "verify_ycode.bat"
    assert r1["path"] != r2["path"]
    from core.tools import is_trusted_paste_path
    assert is_trusted_paste_path(r1["path"]) is True


def test_upload_file_sanitizes_traversal_and_reserved_names(bridge, tmp_path, monkeypatch):
    monkeypatch.setenv("TEMP", str(tmp_path))
    data = base64.b64encode(b"safe").decode()
    r_trav = bridge.upload_file("../../evil:file?.txt", data)
    assert r_trav["ok"] is True
    assert os.path.basename(r_trav["path"]) == "evil_file_.txt"

    r_res = bridge.upload_file("CON.bat", data)
    assert r_res["ok"] is True
    assert os.path.basename(r_res["path"]) == "_CON.bat"


def test_get_clipboard_files_forbidden_on_lan():
    from core.lan_server import LanServer
    assert "get_clipboard_files" in LanServer.FORBIDDEN_METHODS


def test_upload_file_over_50mb_rejected(bridge):
    big = base64.b64encode(b"x" * (50 * 1024 * 1024 + 1)).decode()
    res = bridge.upload_file("big.bin", big)
    assert res["ok"] is False
    assert "50MB" in res["msg"]


def test_upload_file_invalid_base64(bridge):
    res = bridge.upload_file("x.png", "!!!not-base64!!!")
    assert res["ok"] is False

# -*- coding: utf-8 -*-
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from gui_bridge import ApiBridge


def _make_bridge_with_workdir(workdir: str, permission_mode: str = "confirm") -> ApiBridge:
    bridge = ApiBridge(mcp_manager=None)
    bridge._session_workdir = lambda session_name="": workdir  # type: ignore[method-assign]
    bridge._current_session = "test-session"
    bridge._current_permission_mode = permission_mode
    return bridge


def test_preview_directory_returns_folder_message():
    with tempfile.TemporaryDirectory() as tmp:
        sub = os.path.join(tmp, "subdir")
        os.makedirs(sub)
        bridge = _make_bridge_with_workdir(tmp)
        res = bridge.read_file_preview(sub)
        assert res["ok"] is False
        assert "文件夹" in res["msg"] or "目录" in res["msg"]


def test_preview_missing_file_keeps_missing_message():
    with tempfile.TemporaryDirectory() as tmp:
        bridge = _make_bridge_with_workdir(tmp)
        res = bridge.read_file_preview(os.path.join(tmp, "no_such.md"))
        assert res["ok"] is False


def test_preview_trailing_slash_directory():
    with tempfile.TemporaryDirectory() as tmp:
        sub = os.path.join(tmp, "dist")
        os.makedirs(sub)
        bridge = _make_bridge_with_workdir(tmp)
        # 模型常输出带尾反斜杠的目录路径：E:\xxx\dist\
        res = bridge.read_file_preview(sub.rstrip("\\/") + "\\")
        assert res["ok"] is False
        assert "文件夹" in res["msg"] or "目录" in res["msg"]


def test_check_paths_kind_classifies_file_dir_missing():
    with tempfile.TemporaryDirectory() as tmp:
        f = os.path.join(tmp, "a.md")
        with open(f, "w", encoding="utf-8") as fh:
            fh.write("x")
        d = os.path.join(tmp, "sub")
        os.makedirs(d)
        bridge = _make_bridge_with_workdir(tmp)
        res = bridge.check_paths_kind([f, d, os.path.join(tmp, "nope.md")])
        assert [r["kind"] for r in res] == ["file", "dir", "missing"]


# ---------------------------------------------------------------------------
# 预览工作区限制放宽：GLOBAL 放行 + 沙盒开关跟随 + 凭据文件永久拒绝
# 通过 core.gui_path_policy 的注入口控制状态，绝不触碰用户真实 ~/.ycode
# ---------------------------------------------------------------------------
import core.gui_path_policy as gpp


def _inject_ycode_data_dir(monkeypatch, tmp_path):
    monkeypatch.setattr(gpp, "_ycode_dir_override", str(tmp_path / "ydata"))


def test_preview_global_session_allows_file(tmp_path, monkeypatch):
    _inject_ycode_data_dir(monkeypatch, tmp_path)
    f = tmp_path / "hello.txt"
    f.write_text("hello", encoding="utf-8")
    bridge = _make_bridge_with_workdir("GLOBAL")
    res = bridge.read_file_preview(str(f))
    assert res["ok"] is True
    assert "hello" in res["content"]


def test_preview_outside_workspace_allowed_when_full_mode(tmp_path, monkeypatch):
    _inject_ycode_data_dir(monkeypatch, tmp_path)
    workspace = tmp_path / "ws"
    workspace.mkdir()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    f = elsewhere / "note.txt"
    f.write_text("outside", encoding="utf-8")
    bridge = _make_bridge_with_workdir(str(workspace), permission_mode="full")
    res = bridge.read_file_preview(str(f))
    assert res["ok"] is True


def test_preview_outside_workspace_denied_when_confirm_mode(tmp_path, monkeypatch):
    _inject_ycode_data_dir(monkeypatch, tmp_path)
    workspace = tmp_path / "ws"
    workspace.mkdir()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    f = elsewhere / "note.txt"
    f.write_text("outside", encoding="utf-8")
    bridge = _make_bridge_with_workdir(str(workspace), permission_mode="confirm")
    res = bridge.read_file_preview(str(f))
    assert res["ok"] is False
    assert "工作区" in res["msg"]


def test_preview_credential_config_always_denied(tmp_path, monkeypatch):
    ydata = tmp_path / "ydata"
    ydata.mkdir()
    monkeypatch.setattr(gpp, "_ycode_dir_override", str(ydata))
    f = ydata / "config.json"
    f.write_text('{"api_key": "secret"}', encoding="utf-8")
    bridge = _make_bridge_with_workdir("GLOBAL", permission_mode="full")
    res = bridge.read_file_preview(str(f))
    assert res["ok"] is False


_PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


def _make_global_bridge(tmp_path, monkeypatch):
    _inject_ycode_data_dir(monkeypatch, tmp_path)
    return _make_bridge_with_workdir("GLOBAL", permission_mode="full")


def test_preview_png_returns_image_data_url(tmp_path, monkeypatch):
    f = tmp_path / "pic.png"
    f.write_bytes(_PNG_BYTES)
    bridge = _make_global_bridge(tmp_path, monkeypatch)
    res = bridge.read_file_preview(str(f))
    assert res["ok"] is True
    assert res["kind"] == "image"
    assert res["data_url"].startswith("data:image/png;base64,")
    import base64
    decoded = base64.b64decode(res["data_url"].split(",", 1)[1])
    assert decoded == _PNG_BYTES


def test_preview_jpg_uses_jpeg_mime(tmp_path, monkeypatch):
    f = tmp_path / "photo.jpg"
    f.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 16)
    bridge = _make_global_bridge(tmp_path, monkeypatch)
    res = bridge.read_file_preview(str(f))
    assert res["ok"] is True
    assert res["data_url"].startswith("data:image/jpeg;base64,")


def test_preview_svg_rendered_as_image(tmp_path, monkeypatch):
    f = tmp_path / "icon.svg"
    f.write_text('<svg xmlns="http://www.w3.org/2000/svg"></svg>', encoding="utf-8")
    bridge = _make_global_bridge(tmp_path, monkeypatch)
    res = bridge.read_file_preview(str(f))
    assert res["ok"] is True
    assert res["kind"] == "image"
    assert res["data_url"].startswith("data:image/svg+xml;base64,")


def test_preview_oversized_image_rejected(tmp_path, monkeypatch):
    import gui_bridge as gb
    f = tmp_path / "big.png"
    f.write_bytes(_PNG_BYTES)
    monkeypatch.setattr(gb, "IMAGE_PREVIEW_MAX_BYTES", 1)
    bridge = _make_global_bridge(tmp_path, monkeypatch)
    res = bridge.read_file_preview(str(f))
    assert res["ok"] is False
    assert "过大" in res["msg"]


def test_preview_non_image_binary_still_rejected(tmp_path, monkeypatch):
    f = tmp_path / "app.exe"
    f.write_bytes(b"MZ\x90\x00" + b"\x00" * 16)
    bridge = _make_global_bridge(tmp_path, monkeypatch)
    res = bridge.read_file_preview(str(f))
    assert res["ok"] is False
    assert "系统中打开" in res["msg"]


_PDF_BYTES = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n1 0 obj\n<<>>\nendobj\n%%EOF\n"


def test_preview_pdf_returns_pdf_data_url(tmp_path, monkeypatch):
    f = tmp_path / "plan.pdf"
    f.write_bytes(_PDF_BYTES)
    bridge = _make_global_bridge(tmp_path, monkeypatch)
    res = bridge.read_file_preview(str(f))
    assert res["ok"] is True
    assert res["kind"] == "pdf"
    assert res["data_url"].startswith("data:application/pdf;base64,")
    assert res["size"] == len(_PDF_BYTES)
    import base64
    assert base64.b64decode(res["data_url"].split(",", 1)[1]) == _PDF_BYTES


def test_preview_oversized_pdf_rejected(tmp_path, monkeypatch):
    import gui_bridge as gb
    f = tmp_path / "huge.pdf"
    f.write_bytes(_PDF_BYTES)
    monkeypatch.setattr(gb, "PDF_PREVIEW_MAX_BYTES", 1)
    bridge = _make_global_bridge(tmp_path, monkeypatch)
    res = bridge.read_file_preview(str(f))
    assert res["ok"] is False
    assert "过大" in res["msg"]


def test_office_cached_pdf_allowed_when_confirm_mode(tmp_path, monkeypatch):
    from core import web_preview
    _inject_ycode_data_dir(monkeypatch, tmp_path)
    preview_dir = tmp_path / "ydata" / "exports" / "preview"
    preview_dir.mkdir(parents=True)
    monkeypatch.setattr(web_preview, "get_preview_dir", lambda: preview_dir)
    cached = preview_dir / "office_abc123.pdf"
    cached.write_bytes(_PDF_BYTES)
    workspace = tmp_path / "ws"
    workspace.mkdir()

    bridge = _make_bridge_with_workdir(str(workspace), permission_mode="confirm")
    res = bridge.read_file_preview(str(cached))

    assert res["ok"] is True
    assert res["kind"] == "pdf"


def test_pdf_outside_preview_dir_still_denied_when_confirm_mode(tmp_path, monkeypatch):
    from core import web_preview
    _inject_ycode_data_dir(monkeypatch, tmp_path)
    preview_dir = tmp_path / "ydata" / "exports" / "preview"
    preview_dir.mkdir(parents=True)
    monkeypatch.setattr(web_preview, "get_preview_dir", lambda: preview_dir)
    outside = tmp_path / "ydata" / "loose.pdf"
    outside.write_bytes(_PDF_BYTES)
    workspace = tmp_path / "ws"
    workspace.mkdir()

    bridge = _make_bridge_with_workdir(str(workspace), permission_mode="confirm")
    res = bridge.read_file_preview(str(outside))

    assert res["ok"] is False
    assert "工作区" in res["msg"]

_DOCX_BYTES = b"PK\x03\x04" + b"\x00" * 24


def test_preview_docx_returns_docx_data_url(tmp_path, monkeypatch):
    f = tmp_path / "report.docx"
    f.write_bytes(_DOCX_BYTES)
    bridge = _make_global_bridge(tmp_path, monkeypatch)
    res = bridge.read_file_preview(str(f))
    assert res["ok"] is True
    assert res["kind"] == "docx"
    assert res["data_url"].startswith(
        "data:application/vnd.openxmlformats-officedocument.wordprocessingml.document;base64,"
    )
    assert res["size"] == len(_DOCX_BYTES)
    import base64
    assert base64.b64decode(res["data_url"].split(",", 1)[1]) == _DOCX_BYTES


def test_preview_oversized_docx_rejected(tmp_path, monkeypatch):
    import gui_bridge as gb
    f = tmp_path / "huge.docx"
    f.write_bytes(_DOCX_BYTES)
    monkeypatch.setattr(gb, "DOCX_PREVIEW_MAX_BYTES", 1)
    bridge = _make_global_bridge(tmp_path, monkeypatch)
    res = bridge.read_file_preview(str(f))
    assert res["ok"] is False
    assert "过大" in res["msg"]

def test_preview_docx_extension_but_pdf_content_falls_back_to_pdf(tmp_path, monkeypatch):
    f = tmp_path / "renamed.docx"
    f.write_bytes(_PDF_BYTES)
    bridge = _make_global_bridge(tmp_path, monkeypatch)
    res = bridge.read_file_preview(str(f))
    assert res["ok"] is True
    assert res["kind"] == "pdf"
    assert res["data_url"].startswith("data:application/pdf;base64,")


def test_preview_broken_docx_reports_chinese_message(tmp_path, monkeypatch):
    f = tmp_path / "broken.docx"
    f.write_bytes(bytes(range(256)) * 4)
    sibling = tmp_path / "broken.pdf"
    sibling.write_bytes(_PDF_BYTES)
    bridge = _make_global_bridge(tmp_path, monkeypatch)
    res = bridge.read_file_preview(str(f))
    assert res["ok"] is False
    assert "不是有效的 Word 文档" in res["msg"]
    assert "broken.pdf" in res["msg"]


def test_preview_utf16_le_powershell_log_succeeds(tmp_path, monkeypatch):
    f = tmp_path / "publish_1.3.7.log"
    text = "✅ 令牌有效\r\nRelease v1.3.7 完成\r\n"
    f.write_bytes(text.encode("utf-16"))
    bridge = _make_global_bridge(tmp_path, monkeypatch)
    res = bridge.read_file_preview(str(f))
    assert res["ok"] is True
    assert "令牌有效" in res["content"]
    assert "Release v1.3.7" in res["content"]
    assert not res["content"].startswith("\ufeff")


def test_preview_utf16_be_and_utf8_bom_succeeds(tmp_path, monkeypatch):
    f_be = tmp_path / "be.log"
    f_be.write_bytes(b"\xfe\xff" + "中文日志".encode("utf-16-be"))
    f_bom = tmp_path / "bom.txt"
    f_bom.write_bytes(b"\xef\xbb\xbf" + "带BOM的UTF8".encode("utf-8"))
    bridge = _make_global_bridge(tmp_path, monkeypatch)

    r_be = bridge.read_file_preview(str(f_be))
    assert r_be["ok"] is True
    assert r_be["content"] == "中文日志"

    r_bom = bridge.read_file_preview(str(f_bom))
    assert r_bom["ok"] is True
    assert r_bom["content"] == "带BOM的UTF8"


def test_preview_mixed_gbk_and_utf8_log_succeeds(tmp_path, monkeypatch):
    f = tmp_path / "task_mixed.log"
    raw = (
        "[turn:1] 后台任务启动\n".encode("gbk")
        + "✅ 令牌有效（UTF-8 行）\n".encode("utf-8")
    )
    f.write_bytes(raw)
    bridge = _make_global_bridge(tmp_path, monkeypatch)

    res = bridge.read_file_preview(str(f))
    assert res["ok"] is True
    assert "后台任务启动" in res["content"]
    assert "令牌有效" in res["content"]


def test_preview_avif_and_audio_video_return_media_data_urls(tmp_path, monkeypatch):
    bridge = _make_global_bridge(tmp_path, monkeypatch)

    avif = tmp_path / "hero.avif"
    avif.write_bytes(b"\x00\x00\x00\x1cftypavif")
    r_img = bridge.read_file_preview(str(avif))
    assert r_img["ok"] is True
    assert r_img["kind"] == "image"
    assert r_img["data_url"].startswith("data:image/avif;base64,")

    mp3 = tmp_path / "voice.mp3"
    mp3.write_bytes(b"ID3\x03\x00\x00\x00")
    r_aud = bridge.read_file_preview(str(mp3))
    assert r_aud["ok"] is True
    assert r_aud["kind"] == "audio"
    assert r_aud["data_url"].startswith("data:audio/mpeg;base64,")

    mp4 = tmp_path / "demo.mp4"
    mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42")
    r_vid = bridge.read_file_preview(str(mp4))
    assert r_vid["ok"] is True
    assert r_vid["kind"] == "video"
    assert r_vid["data_url"].startswith("data:video/mp4;base64,")


def test_preview_zip_and_tar_gz_return_archive_entries(tmp_path, monkeypatch):
    import io
    import tarfile
    import zipfile

    bridge = _make_global_bridge(tmp_path, monkeypatch)

    zp = tmp_path / "bundle.zip"
    with zipfile.ZipFile(zp, "w") as zf:
        zf.writestr("src/app.py", "print('hi')\n")
        zf.writestr("README.md", "# Demo\n")
    r_zip = bridge.read_file_preview(str(zp))
    assert r_zip["ok"] is True
    assert r_zip["kind"] == "archive"
    assert r_zip["format"] == "zip"
    assert r_zip["total_files"] == 2
    assert {e["name"] for e in r_zip["entries"]} == {"src/app.py", "README.md"}

    tp = tmp_path / "pkg.tar.gz"
    with tarfile.open(tp, "w:gz") as tf:
        data = b"hello tar"
        info = tarfile.TarInfo("dir/hello.txt")
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
    r_tar = bridge.read_file_preview(str(tp))
    assert r_tar["ok"] is True
    assert r_tar["kind"] == "archive"
    assert r_tar["format"] == "tar"
    assert r_tar["entries"][0]["name"] == "dir/hello.txt"


def test_preview_csv_and_xlsx_return_table_sheets(tmp_path, monkeypatch):
    import zipfile

    bridge = _make_global_bridge(tmp_path, monkeypatch)

    csv_file = tmp_path / "scores.csv"
    csv_file.write_text("姓名,分数\n星瑶,100\n", encoding="utf-8-sig")
    r_csv = bridge.read_file_preview(str(csv_file))
    assert r_csv["ok"] is True
    assert r_csv["kind"] == "table"
    assert r_csv["format"] == "csv"
    assert r_csv["sheets"][0]["rows"] == [["姓名", "分数"], ["星瑶", "100"]]
    assert "星瑶,100" in r_csv["content"]

    xlsx_file = tmp_path / "sales.xlsx"
    with zipfile.ZipFile(xlsx_file, "w") as zf:
        zf.writestr(
            "xl/workbook.xml",
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<sheets><sheet name="销售" sheetId="1" r:id="rId1"/></sheets></workbook>',
        )
        zf.writestr(
            "xl/_rels/workbook.xml.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>',
        )
        zf.writestr(
            "xl/sharedStrings.xml",
            '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<si><t>产品</t></si><si><t>销量</t></si><si><t>星瑶Code</t></si></sst>',
        )
        zf.writestr(
            "xl/worksheets/sheet1.xml",
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<sheetData>'
            '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c></row>'
            '<row r="2"><c r="A2" t="s"><v>2</v></c><c r="B2"><v>42</v></c></row>'
            '</sheetData></worksheet>',
        )
    r_xlsx = bridge.read_file_preview(str(xlsx_file))
    assert r_xlsx["ok"] is True
    assert r_xlsx["kind"] == "table"
    assert r_xlsx["format"] == "xlsx"
    assert r_xlsx["sheets"][0]["name"] == "销售"
    assert r_xlsx["sheets"][0]["rows"] == [["产品", "销量"], ["星瑶Code", "42"]]

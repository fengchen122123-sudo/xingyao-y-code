import os
import threading

from core.input_parser import MAX_TEXT_BYTES, extract_user_message_display, parse_user_input
from core.memory import MemoryManager
from gui_bridge import ApiBridge


def _bare_bridge():
    bridge = ApiBridge.__new__(ApiBridge)
    bridge._memory = MemoryManager(":memory:")
    bridge._current_session = "s"
    bridge._turn_start_lock = threading.RLock()
    bridge._message_queues = {}
    bridge._active_turns = {}
    bridge._session_last_errors = {}
    bridge._session_last_errors_lock = threading.Lock()
    return bridge


def test_extract_display_text_file_only_hides_default_prompt(tmp_path):
    bat = tmp_path / "verify_ycode.bat"
    bat.write_text("@echo off\necho hello\n", encoding="utf-8")

    parsed, _ = parse_user_input("", explicit_paths=[str(bat)], session_id="s1")
    clean, atts = extract_user_message_display(parsed)

    assert clean == ""
    assert len(atts) == 1
    assert atts[0]["name"] == "verify_ycode.bat"
    assert atts[0]["ext"] == "bat"
    assert atts[0]["size"] == bat.stat().st_size
    assert "@echo off" in atts[0]["inline_content"]


def test_extract_display_preserves_user_text_and_nested_code_fences(tmp_path):
    md = tmp_path / "README.md"
    md_body = "# Title\n```python\nprint(1)\n```\nDone\n"
    md.write_text(md_body, encoding="utf-8")

    parsed, _ = parse_user_input("帮我检查这份文档", explicit_paths=[str(md)], session_id="s1")
    clean, atts = extract_user_message_display(parsed)

    assert clean == "帮我检查这份文档"
    assert len(atts) == 1
    assert atts[0]["name"] == "README.md"
    assert atts[0]["ext"] == "md"
    assert atts[0]["size"] == md.stat().st_size


def test_extract_display_binary_file_keeps_path_and_size(tmp_path):
    pdf = tmp_path / "report.pdf"
    raw = b"%PDF-1.4\x00\x01binary-body"
    pdf.write_bytes(raw)

    parsed, _ = parse_user_input("总结一下", explicit_paths=[str(pdf)], session_id="s1")
    clean, atts = extract_user_message_display(parsed)

    assert clean == "总结一下"
    assert len(atts) == 1
    assert atts[0]["name"] == "report.pdf"
    assert atts[0]["ext"] == "pdf"
    assert os.path.samefile(atts[0]["path"], str(pdf))
    assert atts[0]["size"] == len(raw)


def test_extract_display_strips_image_marker_when_inline_image_exists():
    content = [
        {
            "type": "text",
            "text": (
                "请分析附带的文件。\n\n"
                "[附带图片文件: paste_01.png]\n"
                "完整路径: D:\\temp\\ycode_paste\\paste_01.png（需要改图/垫图时，把此路径传给生图插件的 image 参数）\n"
            ),
        },
        {
            "type": "image_url",
            "image_url": {"url": "data:image/png;base64,AAA"},
        },
    ]
    cleaned, atts = extract_user_message_display(content)
    assert atts == []
    assert isinstance(cleaned, list)
    assert len(cleaned) == 1
    assert cleaned[0]["type"] == "image_url"


def test_load_session_messages_returns_structured_user_attachments(tmp_path):
    bridge = _bare_bridge()
    bat = tmp_path / "deploy.bat"
    bat.write_text("@echo deploy\n", encoding="utf-8")
    parsed, _ = parse_user_input("检查脚本", explicit_paths=[str(bat)], session_id="s")
    bridge._memory.add_message("s", "user", parsed)

    msgs, _, _ = bridge._load_session_messages("s")
    assert len(msgs) == 1
    assert msgs[0]["content"] == "检查脚本"
    assert msgs[0]["attachments"][0]["name"] == "deploy.bat"
    assert msgs[0]["attachments"][0]["ext"] == "bat"


def test_extract_display_oversized_text_keeps_real_path_and_size(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    path = tmp_path / "scripts.sql"
    path.write_bytes(b"b" * (MAX_TEXT_BYTES + 50))

    parsed, _ = parse_user_input("统计表 @scripts.sql")
    clean, atts = extract_user_message_display(parsed)

    assert clean == "统计表"
    assert len(atts) == 1
    assert os.path.samefile(atts[0]["path"], str(path))
    assert atts[0]["size"] == path.stat().st_size
    assert atts[0]["truncated"] is True
    assert "已截断" in atts[0]["inline_content"]


def test_build_attachment_metas_marks_oversized_text_truncated(tmp_path):
    big = tmp_path / "scripts.sql"
    big.write_bytes(b"a" * (MAX_TEXT_BYTES + 10))
    small = tmp_path / "note.txt"
    small.write_text("hi", encoding="utf-8")
    pdf = tmp_path / "report.pdf"
    pdf.write_bytes(b"%PDF-1.4\x00" + b"a" * (MAX_TEXT_BYTES + 10))

    metas = ApiBridge._build_attachment_metas([str(big), str(small), str(pdf)])
    by_name = {item["name"]: item for item in metas}

    assert by_name["scripts.sql"]["truncated"] is True
    assert by_name["scripts.sql"]["size"] == big.stat().st_size
    assert "truncated" not in by_name["note.txt"]
    assert "truncated" not in by_name["report.pdf"]


def test_large_attachment_card_ignores_the_extra_size_probe_byte(tmp_path):
    path = tmp_path / "attachment.log"
    path.write_bytes(b"a" * MAX_TEXT_BYTES + b"\0")
    parsed, _ = parse_user_input("Inspect", explicit_paths=[str(path)])
    _, attachments = extract_user_message_display(parsed)

    assert attachments[0]["truncated"] is True
    assert ApiBridge._build_attachment_metas([str(path)])[0].get("truncated") is True


def test_live_attachment_metadata_describes_the_excerpt_that_was_parsed(tmp_path):
    path = tmp_path / "attachment.log"
    path.write_bytes(b"a" * (MAX_TEXT_BYTES + 1))
    file_metadata = {}
    content, _ = parse_user_input("Inspect", explicit_paths=[str(path)], explicit_file_metadata=file_metadata)
    path.write_text("changed during the turn", encoding="utf-8")

    card = ApiBridge._build_attachment_metas([str(path)], file_metadata)[0]
    assert card.get("truncated") is True
    assert card["size"] == MAX_TEXT_BYTES + 1
    _, history_cards = extract_user_message_display(content)
    assert history_cards[0]["size"] == card["size"]


def test_build_attachment_metas_skips_images_and_keeps_files(tmp_path):
    bat = tmp_path / "run.bat"
    bat.write_text("@echo hi\n", encoding="utf-8")
    img = tmp_path / "shot.png"
    img.write_bytes(b"\x89PNG\r\n")

    metas = ApiBridge._build_attachment_metas([str(bat), str(img), str(bat)])
    assert len(metas) == 1
    assert metas[0]["name"] == "run.bat"
    assert metas[0]["ext"] == "bat"
    assert metas[0]["size"] == bat.stat().st_size
    assert metas[0]["path"] == str(bat)


def test_message_queue_snapshot_keeps_empty_text_for_file_only_items():
    bridge = _bare_bridge()
    bridge._message_queues["s"] = [{
        "id": "q1",
        "text": "@D:\\temp\\verify.bat",
        "display_text": "",
        "attachments": ["D:\\temp\\verify.bat"],
    }]
    snap = bridge._message_queue_snapshot("s")
    assert snap == [{
        "id": "q1",
        "text": "",
        "attachments": ["D:\\temp\\verify.bat"],
    }]


def test_extract_display_strips_folded_image_placeholders_without_duplicates():
    content = [
        {
            "type": "text",
            "text": (
                "我可以上传这张吗\n\n"
                "[附带图片文件: paste_01.png]\n"
                "完整路径: D:\\temp\\ycode_paste\\paste_01.png（需要改图/垫图时…）\n"
            ),
        },
        {
            "type": "text",
            "text": "[图片已折叠以节省 Token；原图路径: D:\\temp\\ycode_paste\\paste_01.png]",
        },
    ]
    cleaned, atts = extract_user_message_display(content)
    assert cleaned == [{"type": "text", "text": "我可以上传这张吗"}]
    assert len(atts) == 1
    assert atts[0]["name"] == "paste_01.png"
    assert atts[0]["kind"] == "image"


def test_nav_index_uses_clean_file_label_for_file_only_messages(tmp_path):
    bridge = _bare_bridge()
    bat = tmp_path / "verify_ycode.bat"
    bat.write_text("@echo off\n", encoding="utf-8")
    parsed, _ = parse_user_input("", explicit_paths=[str(bat)], session_id="s")
    bridge._memory.add_message("s", "user", parsed)

    res = bridge.get_session_nav_index("s")
    assert res["ok"] is True
    assert res["items"][0]["preview"] == "[文件] verify_ycode.bat"


def test_parse_user_input_inlines_utf16_log_as_text(tmp_path):
    log = tmp_path / "publish_1.3.7.log"
    log.write_bytes("✅ 发布成功\r\nDone\r\n".encode("utf-16"))
    parsed, notes = parse_user_input("看日志", explicit_paths=[str(log)], session_id="s1")
    assert "[附带上下文: publish_1.3.7.log]" in parsed
    assert "发布成功" in parsed
    assert any("UTF-16" in n for n in notes)

import json

from core.share import export_session_html, export_session_json, export_session_markdown


class FakeMemory:
    def get_history(self, _session):
        return [
            {"role": "system", "content": "hidden"},
            {
                "role": "user",
                "content": "Bearer abc.def.ghi sk-live-1234567890",
                "reasoning_content": "private reasoning",
            },
        ]


def test_json_share_export_removes_reasoning_and_common_secrets(tmp_path, monkeypatch):
    monkeypatch.setattr("core.model_manager.load_config", lambda: {"providers": []})
    output = tmp_path / "share.json"

    export_session_json("session", manager=FakeMemory(), output_path=output)

    raw = output.read_text(encoding="utf-8")
    data = json.loads(raw)
    assert "reasoning_content" not in data["messages"][0]
    for secret in ("abc.def.ghi", "sk-live-1234567890", "private reasoning"):
        assert secret not in raw


def test_markdown_and_html_share_exports_redact_common_secrets(tmp_path, monkeypatch):
    monkeypatch.setattr("core.model_manager.load_config", lambda: {"providers": []})
    markdown = tmp_path / "share.md"
    html = tmp_path / "share.html"

    export_session_markdown("session", manager=FakeMemory(), output_path=markdown)
    export_session_html("session", manager=FakeMemory(), output_path=html)

    for output in (markdown, html):
        raw = output.read_text(encoding="utf-8")
        assert "abc.def.ghi" not in raw
        assert "sk-live-1234567890" not in raw


class FakeMemoryWithUuid(FakeMemory):
    def __init__(self, uuid_value):
        self._uuid = uuid_value

    def get_session_uuid(self, _session):
        return self._uuid


def test_json_share_export_carries_session_uuid(tmp_path, monkeypatch):
    """导出物必须带上会话 UUID，别人拿到 JSON 也能反查原会话。"""
    monkeypatch.setattr("core.model_manager.load_config", lambda: {"providers": []})
    output = tmp_path / "share_uuid.json"
    uuid_value = "11111111-2222-4333-8444-555555555555"

    export_session_json("session", manager=FakeMemoryWithUuid(uuid_value), output_path=output)

    data = json.loads(output.read_text(encoding="utf-8"))
    assert data["session_uuid"] == uuid_value
    assert data["session_name"] == "session"


def test_json_share_export_tolerates_missing_uuid_api(tmp_path, monkeypatch):
    """管理器没有 get_session_uuid（老库/测试桩）时导出仍成功，UUID 留空。"""
    monkeypatch.setattr("core.model_manager.load_config", lambda: {"providers": []})
    output = tmp_path / "share_no_uuid.json"

    export_session_json("session", manager=FakeMemory(), output_path=output)

    data = json.loads(output.read_text(encoding="utf-8"))
    assert data["session_uuid"] == ""


def test_json_share_export_uuid_failure_does_not_break_export(tmp_path, monkeypatch):
    """get_session_uuid 抛异常时不能连带导出失败。"""
    monkeypatch.setattr("core.model_manager.load_config", lambda: {"providers": []})
    output = tmp_path / "share_uuid_boom.json"

    class Boom(FakeMemory):
        def get_session_uuid(self, _session):
            raise RuntimeError("boom")

    export_session_json("session", manager=Boom(), output_path=output)

    data = json.loads(output.read_text(encoding="utf-8"))
    assert data["session_uuid"] == ""
    assert data["messages"]

import pytest

from core import fresh_read_guard
from core.fresh_read_guard import (
    StaleReadError,
    is_guard_enabled,
    record_read,
    record_write,
    require_fresh_read,
)


@pytest.fixture(autouse=True)
def _clear_read_state():
    with fresh_read_guard._LOCK:
        fresh_read_guard._READ_STATE.clear()
    yield
    with fresh_read_guard._LOCK:
        fresh_read_guard._READ_STATE.clear()


def test_write_without_read_passes_in_lenient_mode(tmp_path):
    target = tmp_path / "a.txt"
    target.write_text("hello\n", encoding="utf-8")

    require_fresh_read("s1", str(target), tool_name="write_file")


def test_strict_mode_without_read_raises(tmp_path):
    target = tmp_path / "a.txt"
    target.write_text("hello\n", encoding="utf-8")

    with pytest.raises(StaleReadError) as excinfo:
        require_fresh_read(
            "s1", str(target), tool_name="write_file", require_read=True
        )

    message = str(excinfo.value)
    assert "write_file" in message
    assert str(target) in message


def test_read_then_write_passes(tmp_path):
    target = tmp_path / "a.txt"
    target.write_text("hello\n", encoding="utf-8")

    record_read("s2", str(target), full_read=True)
    require_fresh_read("s2", str(target), tool_name="edit_file")


def test_file_changed_after_read_raises(tmp_path):
    target = tmp_path / "a.txt"
    target.write_text("hello\n", encoding="utf-8")
    record_read("s3", str(target), full_read=True)

    target.write_text("hello world\n", encoding="utf-8")

    with pytest.raises(StaleReadError):
        require_fresh_read("s3", str(target), tool_name="write_file")


def test_partial_read_is_not_registered(tmp_path):
    target = tmp_path / "a.txt"
    target.write_text("hello\n", encoding="utf-8")

    record_read("s4", str(target), full_read=False)

    with pytest.raises(StaleReadError):
        require_fresh_read(
            "s4", str(target), tool_name="edit_file", require_read=True
        )


def test_skip_bypasses_guard(tmp_path):
    target = tmp_path / "a.txt"
    target.write_text("hello\n", encoding="utf-8")

    require_fresh_read("s5", str(target), tool_name="write_file", skip=True)


def test_missing_target_passes(tmp_path):
    target = tmp_path / "not_exists.txt"

    require_fresh_read("s6", str(target), tool_name="write_file")


def test_guard_enabled_switch(monkeypatch):
    monkeypatch.setenv("XINGYAO_FRESH_READ_GUARD", "0")
    assert is_guard_enabled() is False

    for value in ("off", "FALSE", "False", " OFF "):
        monkeypatch.setenv("XINGYAO_FRESH_READ_GUARD", value)
        assert is_guard_enabled() is False

    monkeypatch.setenv("XINGYAO_FRESH_READ_GUARD", "1")
    assert is_guard_enabled() is True

    monkeypatch.delenv("XINGYAO_FRESH_READ_GUARD", raising=False)
    assert is_guard_enabled() is True


def test_stat_fast_path_skips_rehash(tmp_path, monkeypatch):
    target = tmp_path / "a.txt"
    target.write_text("hello\n", encoding="utf-8")
    record_read("s7", str(target), full_read=True)

    calls = []
    original = fresh_read_guard._fingerprint

    def counting(path):
        calls.append(path)
        return original(path)

    monkeypatch.setattr(fresh_read_guard, "_fingerprint", counting)

    require_fresh_read("s7", str(target), tool_name="write_file")
    assert calls == [], "stat 未变时不应重算整文件 sha256"


def test_same_size_external_edit_still_detected(tmp_path):
    target = tmp_path / "a.txt"
    target.write_text("hello\n", encoding="utf-8")
    record_read("s8", str(target), full_read=True)

    target.write_text("HELLO\n", encoding="utf-8")

    with pytest.raises(StaleReadError):
        require_fresh_read("s8", str(target), tool_name="write_file")


def test_record_write_with_known_sha_skips_hashing(tmp_path, monkeypatch):
    import hashlib

    target = tmp_path / "a.txt"
    target.write_text("hello\n", encoding="utf-8")
    sha = hashlib.sha256(target.read_bytes()).hexdigest()

    calls = []
    original = fresh_read_guard._fingerprint

    def counting(path):
        calls.append(path)
        return original(path)

    monkeypatch.setattr(fresh_read_guard, "_fingerprint", counting)
    record_write("s9", str(target), sha256=sha)

    assert calls == [], "已知写入后 sha256 时不应再整文件哈希"
    require_fresh_read("s9", str(target), tool_name="edit_file")

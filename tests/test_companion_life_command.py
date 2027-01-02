from datetime import datetime

import pytest

import config
from core import companion_goals as cg
from core import companion_state as cs
from core.slash_commands.life_command import handle_life


@pytest.fixture
def ycode_dir(tmp_path, monkeypatch):
    root = tmp_path / "ycode-data"
    monkeypatch.setattr(config, "YCODE_DIR", str(root))
    monkeypatch.setenv("YCODE_USER", "tester")
    return root


def test_life_disabled_shows_enable_hint(ycode_dir):
    result = handle_life("")
    assert result["ok"] is True
    assert "未启用" in result["notice"]
    assert "/life on" in result["notice"]


def test_life_on_off_and_add_done_drop_clear(ycode_dir):
    on = handle_life("on")
    assert on["ok"] is True
    assert cs.is_enabled() is True

    added = handle_life("add 整理常用调试命令速查")
    assert added["ok"] is True
    assert "整理常用调试命令速查" in added["notice"]
    assert len(cg.active_goals()) == 1

    status = handle_life("")
    assert "她的小日子" in status["notice"]
    assert "1. 整理常用调试命令速查" in status["notice"]

    done = handle_life("done 1")
    assert done["ok"] is True
    assert "完成了" in done["notice"]
    assert cg.active_goals() == []

    handle_life("add 目标 A")
    dropped = handle_life("drop 1")
    assert dropped["ok"] is True
    assert "放下" in dropped["notice"]

    confirm = handle_life("clear")
    assert confirm["ok"] is True
    assert "--yes" in confirm["notice"]
    cleared = handle_life("clear --yes")
    assert cleared["ok"] is True
    assert cg.active_goals() == []

    off = handle_life("off")
    assert off["ok"] is True
    assert cs.is_enabled() is False


def test_life_add_requires_enabled(ycode_dir):
    result = handle_life("add 目标 A")
    assert result["ok"] is False
    assert "还没打开" in result["msg"]


def test_life_done_invalid_index(ycode_dir):
    handle_life("on")
    result = handle_life("done 2")
    assert result["ok"] is False
    assert "没有第 2 个小目标" in result["msg"]
    assert handle_life("done abc")["ok"] is False


def test_life_unknown_subcommand_returns_usage(ycode_dir):
    result = handle_life("whatever")
    assert result["ok"] is False
    assert "用法" in result["msg"]

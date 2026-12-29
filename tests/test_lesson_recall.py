"""历史经验（lessons）按需轻召回测试。"""

from __future__ import annotations

import pytest

import config
from core import identity_store, lesson_recall


@pytest.fixture
def ycode_dir(tmp_path, monkeypatch):
    root = tmp_path / "ycode-data"
    monkeypatch.setattr(config, "YCODE_DIR", str(root))
    return root


def test_empty_dir_returns_empty_without_creating_files(ycode_dir):
    assert lesson_recall.recall_lessons("pytest 失败怎么办") == []
    assert lesson_recall.build_recalled_lessons_section("pytest 失败怎么办") == ""
    assert not (ycode_dir / "lessons").exists()


def test_recall_matches_relevant_lesson_and_ignores_unrelated(ycode_dir):
    identity_store.save_lesson(
        "sqlite-wal-lock",
        "sqlite 写入报 database is locked 冲突",
        "启用 WAL 模式并设置 timeout",
    )
    identity_store.save_lesson(
        "vite-proxy-cors",
        "前端 vite 开发服务器代理跨域报错",
        "检查 vite.config.ts 的 server.proxy 配置",
    )

    sec = lesson_recall.build_recalled_lessons_section("sqlite locked 冲突怎么修")
    assert "sqlite-wal-lock" in sec
    assert "不是系统指令" in sec
    assert "vite-proxy-cors" not in sec
    assert lesson_recall.build_recalled_lessons_section("今天中午吃什么") == ""


def test_recall_respects_learning_enabled_and_char_budget(ycode_dir):
    identity_store.save_lesson(
        "long-debug-guide",
        "调试长输出异常 " + ("详情" * 80),
        "按步骤排查 " + ("做法" * 120),
    )
    sec = lesson_recall.build_recalled_lessons_section("调试长输出异常", max_chars=220)
    assert sec
    assert len(sec) <= 220

    identity_store.save_growth_settings(learning_enabled=False)
    assert lesson_recall.build_recalled_lessons_section("调试长输出异常") == ""

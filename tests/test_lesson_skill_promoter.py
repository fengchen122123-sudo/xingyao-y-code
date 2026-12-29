"""高命中经验自动生成未激活 Skill 草案测试。"""

from __future__ import annotations

import pytest

import config
from core import identity_store, lesson_skill_promoter


@pytest.fixture
def ycode_dir(tmp_path, monkeypatch):
    root = tmp_path / "ycode-data"
    monkeypatch.setattr(config, "YCODE_DIR", str(root))
    monkeypatch.setattr(config, "ACTIVE_SKILLS_FILE", str(root / "active_skills.json"))
    import core.skills as skills_mod

    monkeypatch.setattr(skills_mod, "ACTIVE_SKILLS_FILE", str(root / "active_skills.json"))
    return root


def test_generates_inactive_draft_at_threshold_and_supports_enable_or_dismiss(ycode_dir):
    for _ in range(2):
        identity_store.save_lesson("docker-build-cache", "docker 构建很慢", "调整 COPY 层顺序复用缓存")
    assert lesson_skill_promoter.maybe_generate_skill_draft("docker-build-cache") is None

    identity_store.save_lesson("docker-build-cache", "docker 构建很慢", "调整 COPY 层顺序复用缓存")
    info = lesson_skill_promoter.maybe_generate_skill_draft("docker-build-cache")
    assert info and info["created"] is True
    assert not (ycode_dir / "active_skills.json").exists()

    drafts = lesson_skill_promoter.list_lesson_skill_drafts()
    assert len(drafts) == 1
    assert drafts[0]["slug"] == "docker-build-cache"

    # 不覆盖已有草案
    again = lesson_skill_promoter.maybe_generate_skill_draft("docker-build-cache")
    assert again and again["created"] is False

    # 手动启用后才进入 active_skills.json，并从待确认草案消失
    res = lesson_skill_promoter.promote_lesson_to_skill("docker-build-cache", "enable")
    assert res["ok"] is True
    assert (ycode_dir / "active_skills.json").exists()
    assert lesson_skill_promoter.list_lesson_skill_drafts() == []


def test_dismiss_prevents_regeneration_and_blocks_unsafe_slug(ycode_dir):
    assert lesson_skill_promoter.maybe_generate_skill_draft("../escape") is None
    for _ in range(3):
        identity_store.save_lesson("ignored-pattern", "忽略测试", "做法")
    info = lesson_skill_promoter.maybe_generate_skill_draft("ignored-pattern")
    assert info and info["created"] is True

    res = lesson_skill_promoter.promote_lesson_to_skill("ignored-pattern", "dismiss")
    assert res["ok"] is True
    assert lesson_skill_promoter.maybe_generate_skill_draft("ignored-pattern") is None
    assert lesson_skill_promoter.list_lesson_skill_drafts() == []

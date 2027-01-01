"""高命中经验（lesson）自动生成未激活 Skill 草案。

安全原则：
- 只在 ``hits >= SKILL_DRAFT_MIN_HITS``、未忽略、通过防投毒检查时生成
  ``<YCODE_DIR>/skills/learned-<slug>/SKILL.md``；
- 绝不覆盖已有同名 ``SKILL.md``；
- 绝不自动写入 ``active_skills.json``，必须经用户显式调用启用。
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

SKILL_DRAFT_MIN_HITS = 3
LEARNED_SKILL_PREFIX = "learned-"

_SAFE_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


def _data_dir() -> Path:
    try:
        import config

        raw = getattr(config, "YCODE_DIR", "") or ""
        if raw and str(raw).strip():
            return Path(str(raw).strip()).expanduser()
    except Exception:
        pass
    from core.data_paths import get_data_dir

    return get_data_dir()


def _skills_root() -> Path:
    return _data_dir() / "skills"


def _state_path() -> Path:
    return _data_dir() / "self" / "skill_drafts.json"


def _is_safe_slug(slug: Any) -> bool:
    text = str(slug or "").strip()
    if not text or ".." in text or "/" in text or "\\" in text:
        return False
    return bool(_SAFE_SLUG_RE.fullmatch(text))


def _has_directive(value: Any) -> bool:
    try:
        from core.memory_kairos import _contains_memory_directive

        return bool(_contains_memory_directive(value))
    except Exception:
        return False


def _read_dismissed() -> set[str]:
    path = _state_path()
    if not path.is_file():
        return set()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        items = data.get("dismissed") if isinstance(data, dict) else []
        if isinstance(items, list):
            return {str(x).strip() for x in items if _is_safe_slug(x)}
    except Exception as exc:
        logger.debug("读取 skill_drafts.json 失败：%s", exc)
    return set()


def _write_dismissed(dismissed: set[str]) -> bool:
    try:
        from core import identity_store

        payload = json.dumps({"dismissed": sorted(dismissed)}, ensure_ascii=False, indent=2)
        return identity_store.write_text_atomic(_state_path(), payload)
    except Exception as exc:
        logger.debug("写入 skill_drafts.json 失败：%s", exc)
        return False


def _yaml_single_line(text: Any, limit: int = 160) -> str:
    cleaned = re.sub(r"\s+", " ", str(text or "")).strip()[:limit]
    return cleaned.replace('"', "'")


def _draft_dir(slug: str) -> Path:
    return _skills_root() / f"{LEARNED_SKILL_PREFIX}{slug}"


def _find_lesson(slug: str) -> dict | None:
    try:
        from core import identity_store

        for item in identity_store.iter_lessons():
            if str(item.get("slug") or "") == slug:
                return item
    except Exception:
        pass
    return None


def _render_skill_md(lesson: dict) -> str:
    slug = str(lesson.get("slug") or "").strip()
    scene = _yaml_single_line(lesson.get("scene") or "", 180)
    how = str(lesson.get("how") or "").strip()[:1200]
    name = f"{LEARNED_SKILL_PREFIX}{slug}"
    desc = scene or f"从历史经验 {slug} 沉淀的做法"
    triggers = slug.replace("-", " ")
    return (
        "---\n"
        f'name: "{name}"\n'
        f'description: "{_yaml_single_line(desc, 200)}"\n'
        f'triggers: "{_yaml_single_line(triggers, 120)}"\n'
        f'generated_from_lesson: "{slug}"\n'
        "---\n\n"
        f"# {name}\n\n"
        "## 适用场景\n\n"
        f"{scene or '遇到与该经验同类的问题时参考。'}\n\n"
        "## 推荐做法\n\n"
        f"{how or '参考既往成功步骤执行并验证。'}\n"
    )


def maybe_generate_skill_draft(slug: str) -> dict | None:
    """当 lesson 命中 >= SKILL_DRAFT_MIN_HITS 时生成未激活 SKILL.md 草案。"""
    try:
        clean_slug = str(slug or "").strip()
        if not _is_safe_slug(clean_slug):
            return None
        if clean_slug in _read_dismissed():
            return None
        lesson = _find_lesson(clean_slug)
        if not lesson:
            return None
        hits = int(lesson.get("hits") or 0)
        if hits < SKILL_DRAFT_MIN_HITS:
            return None
        from core.harness_rules.store import lesson_feedback

        if (lesson_feedback().get(clean_slug) or {}).get("harmful"):
            return None
        scene = str(lesson.get("scene") or "")
        how = str(lesson.get("how") or "")
        if _has_directive(clean_slug) or _has_directive(scene) or _has_directive(how):
            return None

        target_dir = _draft_dir(clean_slug)
        skill_file = target_dir / "SKILL.md"
        if skill_file.is_file():
            return {
                "slug": clean_slug,
                "skill_id": str(skill_file),
                "name": f"{LEARNED_SKILL_PREFIX}{clean_slug}",
                "created": False,
                "hits": hits,
            }

        from core import identity_store

        content = _render_skill_md(lesson)
        if _has_directive(content):
            return None
        written = identity_store.write_text_atomic(skill_file, content)
        if not written:
            return None
        identity_store.append_changelog(
            "skill_draft", f"生成技能草案 {LEARNED_SKILL_PREFIX}{clean_slug}（hits={hits}）"
        )
        return {
            "slug": clean_slug,
            "skill_id": str(skill_file),
            "name": f"{LEARNED_SKILL_PREFIX}{clean_slug}",
            "created": True,
            "hits": hits,
        }
    except Exception as exc:
        logger.debug("maybe_generate_skill_draft failed: %s", exc)
        return None


def _active_skill_id_keys() -> set[str]:
    try:
        from core.skills import get_active_skill_ids

        return {
            os.path.normcase(os.path.abspath(str(p)))
            for p in (get_active_skill_ids() or [])
            if str(p).strip()
        }
    except Exception:
        return set()


def list_lesson_skill_drafts() -> list[dict]:
    """列出全部未激活且未忽略的经验技能草案（只读，不创建目录）。"""
    try:
        root = _skills_root()
        if not root.is_dir():
            return []
        dismissed = _read_dismissed()
        active_keys = _active_skill_id_keys()
        drafts: list[dict] = []
        for entry in sorted(root.iterdir(), key=lambda p: p.name):
            if not entry.is_dir() or not entry.name.startswith(LEARNED_SKILL_PREFIX):
                continue
            slug = entry.name[len(LEARNED_SKILL_PREFIX) :]
            if not _is_safe_slug(slug) or slug in dismissed:
                continue
            skill_file = entry / "SKILL.md"
            if not skill_file.is_file():
                continue
            norm_id = os.path.normcase(os.path.abspath(str(skill_file)))
            if norm_id in active_keys:
                continue
            lesson = _find_lesson(slug) or {}
            description = str(lesson.get("scene") or "").strip()
            how = str(lesson.get("how") or "").strip()
            hits = int(lesson.get("hits") or 0)
            if not description:
                try:
                    raw = skill_file.read_text(encoding="utf-8", errors="replace")
                    m = re.search(r'^description:\s*"?([^"\n]+)"?', raw, re.MULTILINE)
                    if m:
                        description = m.group(1).strip()
                except Exception:
                    pass
            drafts.append({
                "slug": slug,
                "skill_id": str(skill_file),
                "name": entry.name,
                "description": description,
                "scene": description,
                "how": how,
                "hits": hits,
            })
        return drafts
    except Exception as exc:
        logger.debug("list_lesson_skill_drafts failed: %s", exc)
        return []


def promote_lesson_to_skill(slug: str, action: str) -> dict:
    """对技能草案执行启用或忽略操作。"""
    clean_slug = str(slug or "").strip()
    act = str(action or "").strip().lower()
    if not _is_safe_slug(clean_slug):
        return {"ok": False, "msg": "非法的经验标识"}
    if act not in ("enable", "dismiss"):
        return {"ok": False, "msg": "action 仅支持 enable 或 dismiss"}

    target_dir = _draft_dir(clean_slug)
    skill_file = target_dir / "SKILL.md"
    from core import identity_store

    if act == "enable":
        if not skill_file.is_file():
            return {"ok": False, "msg": "未找到对应的技能草案文件"}
        try:
            content = skill_file.read_text(encoding="utf-8", errors="replace")
            if _has_directive(content):
                return {"ok": False, "msg": "草案内容未通过安全检查，无法启用"}
        except Exception as exc:
            return {"ok": False, "msg": f"读取草案失败：{exc}"}
        from core.skills import get_active_skill_ids, save_active_skill_ids

        active = list(get_active_skill_ids() or [])
        norm_target = os.path.normcase(os.path.abspath(str(skill_file)))
        if not any(os.path.normcase(os.path.abspath(str(p))) == norm_target for p in active):
            active.append(str(skill_file))
            save_active_skill_ids(active)
        dismissed = _read_dismissed()
        if clean_slug in dismissed:
            dismissed.discard(clean_slug)
            _write_dismissed(dismissed)
        identity_store.append_changelog(
            "skill_draft", f"启用技能草案 {LEARNED_SKILL_PREFIX}{clean_slug}"
        )
        return {
            "ok": True,
            "action": "enable",
            "slug": clean_slug,
            "skill_id": str(skill_file),
        }

    # dismiss：记录忽略并仅移除未激活的 learned-<slug> 草案目录
    dismissed = _read_dismissed()
    dismissed.add(clean_slug)
    _write_dismissed(dismissed)
    if target_dir.is_dir():
        norm_id = os.path.normcase(os.path.abspath(str(skill_file)))
        if norm_id not in _active_skill_id_keys():
            try:
                shutil.rmtree(target_dir)
            except Exception as exc:
                logger.debug("清理已忽略草案目录失败：%s", exc)
    identity_store.append_changelog(
        "skill_draft", f"忽略技能草案 {LEARNED_SKILL_PREFIX}{clean_slug}"
    )
    return {"ok": True, "action": "dismiss", "slug": clean_slug}

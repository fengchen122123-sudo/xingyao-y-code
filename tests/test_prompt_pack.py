"""packaging/prompt_pack.py 与 core/prompt_loader.py 的往返与一致性测试。

注意 packaging/ 目录没有 __init__.py，venv 里还装着 PyPA 的同名 packaging 包，
所以这里一律按文件路径加载 prompt_pack.py（与 build_release.py 的做法一致）。
"""

import importlib.util
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
PACK_MODULE_PATH = REPO_ROOT / "packaging" / "prompt_pack.py"

PROMPT_FILENAMES = (
    "system_prompt.md",
    "system_prompt_gui.md",
    "system_prompt_secretary_gui.md",
)


def _load_prompt_pack():
    spec = importlib.util.spec_from_file_location(
        "_ycode_prompt_pack_under_test", PACK_MODULE_PATH
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def prompt_pack():
    return _load_prompt_pack()


@pytest.fixture(scope="module")
def packed(tmp_path_factory, prompt_pack):
    out_dir = tmp_path_factory.mktemp("prompt-pack")
    out_path = out_dir / "prompts.bin"
    prompt_pack.pack_prompts(REPO_ROOT, out_path)
    return out_path


def test_roundtrip_preserves_prompt_text(prompt_pack, packed):
    """① pack → unpack 往返内容与仓库根三份 md 完全一致。"""
    restored = prompt_pack.unpack_prompts(packed.read_bytes())
    assert set(restored) == set(PROMPT_FILENAMES)
    for name in PROMPT_FILENAMES:
        assert restored[name] == (REPO_ROOT / name).read_text(encoding="utf-8")


def test_container_does_not_store_plaintext(prompt_pack, packed):
    """容器里不应出现 md 正文片段（这是混淆的唯一承诺，顺手锁住）。"""
    blob = packed.read_bytes()
    assert blob.startswith(prompt_pack.MAGIC)
    sample = (REPO_ROOT / "system_prompt.md").read_text(encoding="utf-8")[:200]
    assert sample.encode("utf-8") not in blob


def test_flipped_byte_raises_value_error(prompt_pack, packed):
    """② 翻转容器中间一个字节后 unpack 抛 ValueError（且消息不含明文）。"""
    blob = bytearray(packed.read_bytes())
    middle = len(blob) // 2
    blob[middle] ^= 0xFF
    with pytest.raises(ValueError) as excinfo:
        prompt_pack.unpack_prompts(bytes(blob))
    message = str(excinfo.value)
    assert "校验" in message or "格式" in message
    assert "顶尖的代码编程助手" not in message


def test_bad_magic_raises_value_error(prompt_pack):
    with pytest.raises(ValueError):
        prompt_pack.unpack_prompts(b"NOPE!" + b"\x00" * 40)


def test_truncated_blob_raises_value_error(prompt_pack):
    with pytest.raises(ValueError):
        prompt_pack.unpack_prompts(prompt_pack.MAGIC + b"\x00" * 8)


def test_load_prompt_matches_repo_md_in_source_env(packed):
    """③ 源码环境 load_prompt 读出的内容与仓库根 md 完全一致。"""
    from core import prompt_loader

    assert prompt_loader._is_frozen() is False
    assert prompt_loader._pack_path() == REPO_ROOT / "packaging" / "prompts.bin"
    for name in PROMPT_FILENAMES:
        expected = (REPO_ROOT / name).read_text(encoding="utf-8")
        assert prompt_loader.load_prompt(name) == expected


def test_load_prompt_raises_when_missing(tmp_path):
    from core import prompt_loader

    with pytest.raises(FileNotFoundError):
        prompt_loader.load_prompt("system_prompt.none.md", source_dir=tmp_path)


def test_frozen_loader_decodes_pack_without_md(tmp_path, monkeypatch, packed):
    """跨实现一致性：pack 产物能被 core/prompt_loader 在打包语义下解出。"""
    from core import prompt_loader

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(packed.parent), raising=False)
    monkeypatch.setattr(prompt_loader, "_PACK_CACHE_KEY", None)
    monkeypatch.setattr(prompt_loader, "_PACK_CACHE_PROMPTS", None)
    try:
        for name in PROMPT_FILENAMES:
            expected = (REPO_ROOT / name).read_text(encoding="utf-8")
            assert prompt_loader.load_prompt(name, source_dir=tmp_path) == expected
    finally:
        monkeypatch.setattr(prompt_loader, "_PACK_CACHE_KEY", None)
        monkeypatch.setattr(prompt_loader, "_PACK_CACHE_PROMPTS", None)


def test_prompt_md_sources_still_exist():
    """④ 三份 md 仍留在仓库根（开发环境与既有测试直接读它们）。"""
    for name in PROMPT_FILENAMES:
        path = REPO_ROOT / name
        assert path.is_file(), f"{name} 不应被删除"
        assert path.read_text(encoding="utf-8").strip(), f"{name} 不应为空"

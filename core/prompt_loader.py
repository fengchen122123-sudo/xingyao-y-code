# -*- coding: utf-8 -*-
"""系统提示词的统一读取入口：打包环境从混淆容器解到内存，源码环境读 .md。

背景：安装包（PyInstaller onedir）历史上把 system_prompt*.md 三份明文直接放进
_internal，用户随手就能 `cat` 出来。现在改为随包分发一个混淆容器
packaging/prompts.bin（构建期由 packaging/prompt_pack.py 生成），运行时在这里
解码到内存，磁盘上不再有明文提示词。

【这是混淆，不是加密】容器格式与密钥在 packaging/prompt_pack.py 里完全公开，
只能挡住"随手看一眼"，不是安全边界，也不能用来保护真正的秘密。

为什么解码逻辑在这里重写了一份、而不是 import packaging/prompt_pack：
  1. packaging/ 目录没有 __init__.py，`import packaging.prompt_pack` 会解析到
     站点包里 PyPA 的同名 packaging 包（实测本机 venv 就是如此）；
  2. 打包产物只带 prompts.bin 这一个数据文件，packaging/prompt_pack.py 不在
     _MEIPASS 里，运行时按文件路径也加载不到。
因此运行时只保留最小解码实现，两侧一致性由 tests/test_prompt_pack.py 的
跨实现用例（pack 产物 → 本模块解码）锁住，改格式必须同时改两处。
"""

import hashlib
import logging
import sys
import zlib
from pathlib import Path

logger = logging.getLogger(__name__)

MAGIC = b"YCPP1"
_OBFUSCATION_KEY = b"ycode-prompts-obfuscation-key-1!"
_DIGEST_SIZE = 32
_KEYSTREAM_BLOCK = 32

# 容器内容的模块级缓存：键为 (容器路径, st_mtime_ns)，容器被重新生成后自动失效。
# 不用 functools.lru_cache 是因为它按调用参数缓存、无法感知文件更新，也无法在
# 测试里替换 _pack_path 后失效。
_PACK_CACHE_KEY = None
_PACK_CACHE_PROMPTS = None


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def _pack_path() -> Path:
    """打包环境为 _MEIPASS/prompts.bin，源码环境为 <repo>/packaging/prompts.bin。"""
    if _is_frozen():
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass) / "prompts.bin"
    return _repo_root() / "packaging" / "prompts.bin"


def _keystream(key: bytes, length: int) -> bytes:
    if length <= 0:
        return b""
    blocks = []
    counter = 0
    remaining = length
    while remaining > 0:
        blocks.append(hashlib.sha256(key + counter.to_bytes(8, "big")).digest())
        remaining -= _KEYSTREAM_BLOCK
        counter += 1
    return b"".join(blocks)[:length]


def _xor(data: bytes, stream: bytes) -> bytes:
    return bytes(left ^ right for left, right in zip(data, stream))


def _decode_pack(blob: bytes) -> dict:
    header = len(MAGIC) + _DIGEST_SIZE
    if len(blob) < header or not blob.startswith(MAGIC):
        raise ValueError("提示词容器格式无效：magic 不匹配或数据长度不足")
    digest = blob[len(MAGIC):header]
    body = blob[header:]
    compressed = _xor(body, _keystream(_OBFUSCATION_KEY, len(body)))
    if hashlib.sha256(compressed).digest() != digest:
        raise ValueError("提示词容器校验失败：摘要不匹配（内容可能被改动或损坏）")
    try:
        data = __import__("json").loads(zlib.decompress(compressed).decode("utf-8"))
    except Exception as exc:  # zlib/unicode/json 任一失败都视为容器损坏
        raise ValueError("提示词容器内容无法解析") from exc
    if not isinstance(data, dict):
        raise ValueError("提示词容器内容格式无效：期望 JSON 对象")
    return {str(key): str(value) for key, value in data.items()}


def _load_pack_prompts() -> dict | None:
    """读取并缓存容器内容；容器缺失或损坏时返回 None（由调用方回退源码 md）。"""
    global _PACK_CACHE_KEY, _PACK_CACHE_PROMPTS
    path = _pack_path()
    try:
        stat = path.stat()
    except OSError:
        return None
    key = (str(path), stat.st_mtime_ns)
    if key == _PACK_CACHE_KEY:
        return _PACK_CACHE_PROMPTS
    try:
        prompts = _decode_pack(path.read_bytes())
    except Exception as exc:
        logger.warning("提示词容器不可用（%s）：%s", path, exc)
        return None
    _PACK_CACHE_KEY = key
    _PACK_CACHE_PROMPTS = prompts
    return prompts


def load_prompt(filename: str, source_dir=None) -> str:
    """读取一份系统提示词正文；取不到抛 FileNotFoundError。

    查找顺序：
      1. 打包环境：先取混淆容器（安装目录里本来就没有 .md），取不到再回退
         源码目录同名 .md（例如把 exe 放到源码树里跑的调试场景）；
      2. 源码环境：只读 source_dir（默认仓库根）下的同名 .md。

    源码环境刻意**不**回退容器，哪怕 packaging/prompts.bin 存在：
      - 开发期改完 .md 忘了重新生成容器时，读容器会拿到过期正文，属于最难查
        的一类问题；
      - 既有测试（如 tests/test_secretary_identity.py）依赖"把 _repo_root 指到
        空目录后必须走兜底提示词"的语义，源码环境读容器会让它们静默失效。
    """
    base = Path(source_dir) if source_dir is not None else _repo_root()
    if _is_frozen():
        prompts = _load_pack_prompts()
        if prompts is not None and filename in prompts:
            return prompts[filename]
        md_path = base / filename
        if md_path.is_file():
            return md_path.read_text(encoding="utf-8")
        raise FileNotFoundError(
            f"提示词不可用：{filename}（既不在提示词容器 {_pack_path()}，也不在 {base}）"
        )
    md_path = base / filename
    if md_path.is_file():
        return md_path.read_text(encoding="utf-8")
    raise FileNotFoundError(f"提示词不可用：{md_path}")

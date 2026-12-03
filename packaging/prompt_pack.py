# -*- coding: utf-8 -*-
"""提示词混淆容器（packaging/prompts.bin）的打包与解包。

【这是混淆，不是加密】容器只是把三份明文提示词从安装目录里挪进一个需要几步
才能还原的二进制文件，目的是让用户不能随手 `cat` 出提示词正文；格式（MAGIC +
固定密钥 XOR + sha256 校验）在代码里完全公开，任何人都能还原。真正的秘密
（API Key 之类）绝不能放进来，也不能把它当安全边界对外宣传。

容器布局::

    MAGIC (5B, b"YCPP1")
    sha256(压缩后的明文) (32B)
    XOR(压缩后的明文, keystream) (剩余全部)

为什么模块放在 packaging/ 而不是 core/：它是构建期与测试期使用的普通模块，
不参与运行时解码（运行时解码见 core/prompt_loader.py，原因见那里的注释）。
注意本目录没有 __init__.py，`import packaging.prompt_pack` 会解析到站点包里
PyPA 的同名 packaging 包，因此调用方一律用 importlib 按文件路径加载本模块
（build_release.py 与 tests/test_prompt_pack.py 都这么做）。
"""

import hashlib
import json
import os
import zlib
from pathlib import Path

MAGIC = b"YCPP1"

# 32 字节固定密钥：只用于混淆，不承担任何密钥管理职责
_OBFUSCATION_KEY = b"ycode-prompts-obfuscation-key-1!"

# 随包分发的三份系统提示词（仓库根同名文件为唯一事实源）
PROMPT_FILENAMES = (
    "system_prompt.md",
    "system_prompt_gui.md",
    "system_prompt_secretary_gui.md",
)

_DIGEST_SIZE = 32
_KEYSTREAM_BLOCK = 32  # sha256 摘要长度


def _keystream(key: bytes, length: int) -> bytes:
    """按 sha256(key + 8 字节大端计数器) 反复串接，截断到 length 字节。"""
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


def pack_prompts(src_dir, out_path) -> Path:
    """把 src_dir 下三份提示词打成混淆容器写到 out_path（原子替换）。

    先写同目录临时文件再 os.replace，避免中途失败留下半截容器——
    半截容器在打包流程里会被当成"已生成"，最终打进安装包。
    """
    src = Path(src_dir)
    out = Path(out_path)
    payload = {}
    for name in PROMPT_FILENAMES:
        path = src / name
        if not path.is_file():
            raise FileNotFoundError(f"缺少提示词源文件: {path}")
        payload[name] = path.read_text(encoding="utf-8")

    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    compressed = zlib.compress(raw, 9)
    digest = hashlib.sha256(compressed).digest()
    body = _xor(compressed, _keystream(_OBFUSCATION_KEY, len(compressed)))
    blob = MAGIC + digest + body

    out.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out.with_name(out.name + ".tmp")
    with open(tmp_path, "wb") as handle:
        handle.write(blob)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp_path, out)
    return out


def unpack_prompts(blob: bytes) -> dict:
    """校验并还原容器内容，返回 {文件名: 正文}。

    校验失败一律抛 ValueError（消息里只描述失败原因，绝不回显明文片段）。
    """
    header = len(MAGIC) + _DIGEST_SIZE
    if len(blob) < header or not blob.startswith(MAGIC):
        raise ValueError("提示词容器格式无效：magic 不匹配或数据长度不足")

    digest = blob[len(MAGIC):header]
    body = blob[header:]
    compressed = _xor(body, _keystream(_OBFUSCATION_KEY, len(body)))
    if hashlib.sha256(compressed).digest() != digest:
        raise ValueError("提示词容器校验失败：摘要不匹配（内容可能被改动或损坏）")

    try:
        data = json.loads(zlib.decompress(compressed).decode("utf-8"))
    except (zlib.error, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("提示词容器内容无法解析") from exc
    if not isinstance(data, dict):
        raise ValueError("提示词容器内容格式无效：期望 JSON 对象")
    return {str(key): str(value) for key, value in data.items()}

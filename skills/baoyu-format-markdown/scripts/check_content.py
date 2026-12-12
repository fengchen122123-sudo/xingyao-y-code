"""检查原始文字是否按顺序保留在排版文件中；不判断语义是否被改写。"""

import sys
import unicodedata
from pathlib import Path


def normalize(text):
    """NFKC 规范化后，仅保留 Unicode 字母和数字字符。"""
    normalized = unicodedata.normalize("NFKC", text)
    return "".join(
        char for char in normalized if unicodedata.category(char)[0] in {"L", "N"}
    )


def read_utf8(path, label):
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise ValueError(f"{label}文件不存在：{path}") from None
    except UnicodeDecodeError as error:
        raise ValueError(f"{label}文件不是有效的 UTF-8 文本：{path}（{error}）") from None
    except OSError as error:
        raise ValueError(f"无法读取{label}文件：{path}（{error}）") from None


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 2:
        print(
            "用法：python check_content.py <原文件> <排版文件>",
            file=sys.stderr,
        )
        return 2

    original_path, formatted_path = map(Path, args)
    try:
        original = read_utf8(original_path, "原始")
        formatted = read_utf8(formatted_path, "排版")
    except ValueError as error:
        print(f"错误：{error}", file=sys.stderr)
        return 2

    source = normalize(original)
    target = normalize(formatted)
    if not source:
        print(
            "错误：原始文件规范化后为空（没有字母、数字或 CJK 等文字字符）。",
            file=sys.stderr,
        )
        return 2

    target_index = 0
    for source_index, char in enumerate(source):
        target_index = target.find(char, target_index)
        if target_index == -1:
            print(
                "内容保护检查失败：原始文件规范化序列位置 "
                f"{source_index + 1} 的字符 {char!r} 未能按顺序在排版文件中找到。",
                file=sys.stderr,
            )
            return 1
        target_index += 1

    print("内容保护检查通过：原始规范化字符序列均按顺序保留（不代表语义未改写）。")
    return 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8")
    sys.exit(main())

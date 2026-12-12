# -*- coding: utf-8 -*-
"""Word COM 通道（plugins/office/word_com.py）与 office 插件 COM 侧的测试。

硬性约束：本文件绝不启动 Word 进程。
- 加密判定只读文件头（纯 Python，不需要 COM）；
- 读写通道统一换成假对象（_FakeWordCom），真实 _WordSession 一律被桩替换或根本走不到；
因此没有安装 Office / pywin32 的机器也能跑通。
"""

import importlib.util
import os
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.workspace_context import workspace_scope  # noqa: E402

PLUGIN_DIR = Path(__file__).resolve().parent.parent / "plugins" / "office"
ZIP_HEAD = b"PK\x03\x04"
CIPHER_HEAD = b"\xed\xfa\x27\x0b\x2d\x53\xc9\xed"  # 本机透明加密驱动输出的密文头
OLE_HEAD = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"  # 老版 .doc/.xls 的 OLE 复合文档头


# ---------------------------------------------------------------- 公共辅助


def _word_com_module():
    """取插件实际使用的 word_com 模块（走插件加载器的缓存，与插件内是同一实例）。"""
    from core.plugin_loader import import_sibling

    return import_sibling(str(PLUGIN_DIR / "plugin.py"), "word_com")


@pytest.fixture()
def plugin_module():
    """按路径加载 office 插件模块，拿到可单独 monkeypatch 的模块实例。"""
    entry = PLUGIN_DIR / "plugin.py"
    spec = importlib.util.spec_from_file_location("_test_office_word_com_plugin", entry)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _plugin_spec(module, name):
    """把插件注册进独立注册表后取指定工具 spec（不污染全局默认注册表）。"""
    from core.tool_registry import ToolRegistry

    registry = ToolRegistry()
    module.register(registry)
    specs = [spec for spec in registry.all() if spec.name == name]
    assert specs, "插件没有注册工具 %s" % name
    return specs[0]


def _default_spec(name):
    """从默认注册表取工具 spec（默认注册表会自动加载 plugins/ 下的插件）。"""
    from core.tool_registry import build_default_registry

    specs = [spec for spec in build_default_registry().all() if spec.name == name]
    assert specs, "%s 未注册进默认注册表" % name
    return specs[0]


def _trap_word_session(monkeypatch, wc):
    """把 _WordSession 换成「一被进入就失败」的桩，证明校验发生在启动 Word 之前。"""

    def _boom(*args, **kwargs):
        raise AssertionError("非法参数时不应该启动 Word COM 会话")

    monkeypatch.setattr(wc, "_WordSession", _boom)


def _write_head(path: Path, head: bytes) -> Path:
    """写一个只有文件头特征、内容不完整的占位文件（足以让文件头判定工作）。"""
    path.write_bytes(head + b"placeholder")
    return path


_DOCX_DOCUMENT_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
    "<w:body>"
    "<w:p><w:pPr><w:pStyle w:val=\"Heading1\"/></w:pPr>"
    "<w:r><w:t>季度汇报</w:t></w:r></w:p>"
    "<w:p><w:r><w:t>这是正文第一段。</w:t></w:r></w:p>"
    "<w:p><w:r><w:t>这是正文第二段。</w:t></w:r></w:p>"
    "</w:body></w:document>"
)


def _make_minimal_docx(path: Path) -> Path:
    """用 zipfile 造最小明文 docx（只含 word/document.xml）。"""
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("word/document.xml", _DOCX_DOCUMENT_XML)
    return path


class _FakeWordCom:
    """假 Word COM 通道：只实现插件会调用到的接口，任何路径都不会碰真实 Word。"""

    def __init__(
        self,
        *,
        encrypted=False,
        read_text="",
        edit_result=None,
        edit_error=None,
        com_import_error="",
    ):
        real = _word_com_module()  # 借真实异常类型，让插件里的 except wc.WordUnavailableError 生效
        self.WordComError = real.WordComError
        self.WordUnavailableError = real.WordUnavailableError
        self._COM_IMPORT_ERROR = com_import_error
        self._encrypted = bool(encrypted)
        self._read_text = read_text
        self._edit_result = dict(edit_result or {})
        self._edit_error = edit_error
        self.read_calls = []
        self.edit_calls = []

    def is_transparently_encrypted(self, path):
        return self._encrypted

    def read_word(self, path, max_chars=None):
        self.read_calls.append((str(path), max_chars))
        return self._read_text

    def edit_word(self, path, operations, backup=True, verify=True):
        self.edit_calls.append(
            {
                "path": str(path),
                "operations": list(operations),
                "backup": backup,
                "verify": verify,
            }
        )
        if self._edit_error is not None:
            raise self._edit_error
        return dict(self._edit_result)


# ---------------------------------------------------------------- 1. 加密判定


def test_is_transparently_encrypted_detects_ciphertext_docx(tmp_path):
    """docx：明文 ZIP 头判为未加密，密文头（ed fa 27 0b）判为已加密。"""
    wc = _word_com_module()

    plain = _write_head(tmp_path / "明文.docx", ZIP_HEAD)
    assert wc.is_transparently_encrypted(plain) is False

    cipher = _write_head(tmp_path / "密文.docx", CIPHER_HEAD)
    assert wc.is_transparently_encrypted(cipher) is True


def test_is_transparently_encrypted_handles_legacy_doc_and_xlsx(tmp_path):
    """老版 .doc 以 OLE 头为明文；.doc 与 .xlsx 拿到密文头都算加密。"""
    wc = _word_com_module()

    assert wc.is_transparently_encrypted(_write_head(tmp_path / "老版.doc", OLE_HEAD)) is False
    assert wc.is_transparently_encrypted(_write_head(tmp_path / "密文.doc", CIPHER_HEAD)) is True
    assert wc.is_transparently_encrypted(_write_head(tmp_path / "密文表.xlsx", CIPHER_HEAD)) is True


def test_is_transparently_encrypted_returns_false_for_missing_file(tmp_path):
    """路径不存在时读不到文件头，按未加密处理（不能抛错）。"""
    wc = _word_com_module()

    assert wc.is_transparently_encrypted(tmp_path / "不存在.docx") is False


# -------------------------------------------- 2. read_word / edit_word 前置校验


def test_read_word_rejects_non_word_extension_before_com(tmp_path, monkeypatch):
    """read_word 传 .pdf：扩展名校验必须在启动 Word 之前就抛中文错误。"""
    wc = _word_com_module()
    target = tmp_path / "报告.pdf"
    target.write_bytes(b"%PDF-1.4 placeholder")
    _trap_word_session(monkeypatch, wc)

    with pytest.raises(wc.WordComError) as excinfo:
        wc.read_word(str(target))

    assert "只支持" in str(excinfo.value)


@pytest.mark.parametrize(
    "operations, keyword",
    [
        ([], "非空数组"),
        ("not-a-list", "非空数组"),
        (["不是对象"], "必须是对象"),
        ([{"op": "rewrite_everything"}], "不支持"),
        ([{"op": "set_paragraph", "index": 0, "text": "新文本"}], "必须 >= 1"),
        ([{"op": "set_paragraph", "index": 1}], "text 必须是非空字符串"),
        ([{"op": "add_comment", "index": 1}], "text 必须是非空字符串"),
        ([{"op": "append_table_row"}], "cells 必须是非空数组"),
        ([{"op": "append_paragraph", "text": "  "}], "text 必须是非空字符串"),
    ],
    ids=[
        "空数组",
        "不是数组",
        "非对象项",
        "非法op",
        "index为0",
        "set缺text",
        "add_comment缺text",
        "append_table_row缺cells",
        "纯空白text",
    ],
)
def test_edit_word_validates_operations_before_com(tmp_path, monkeypatch, operations, keyword):
    """edit_word 的参数非法项统一抛中文 WordComError，且不启动 Word。"""
    wc = _word_com_module()
    target = _write_head(tmp_path / "文档.docx", ZIP_HEAD)
    _trap_word_session(monkeypatch, wc)

    with pytest.raises(wc.WordComError) as excinfo:
        wc.edit_word(str(target), operations)

    assert keyword in str(excinfo.value)


# ---------------------------------------------------- 3. 插件层 office_read


def test_office_read_parses_plaintext_docx_natively(plugin_module, tmp_path, monkeypatch):
    """明文 docx 走纯 Python 解析：返回标题与正文，且不带 Word COM 提示文案。"""
    target = _make_minimal_docx(tmp_path / "汇报.docx")
    # 固定「未加密」判定：本机若装透明加密驱动，临时文件也可能被判成密文，
    # 这里只测原生解析分支，不允许回落 Word 通道。
    monkeypatch.setattr(plugin_module, "word_com", _FakeWordCom(encrypted=False))
    spec = _plugin_spec(plugin_module, "office_read")

    with workspace_scope(str(tmp_path)):
        result = spec.execute(path=str(target))

    assert not result.is_error, result.content
    assert "# 季度汇报" in result.content  # Heading1 段被渲染成一级标题
    assert "这是正文第一段。" in result.content
    assert "这是正文第二段。" in result.content
    assert "透明加密" not in result.content
    assert "白名单进程" not in result.content


def test_office_read_uses_word_channel_for_encrypted_docx(plugin_module, tmp_path, monkeypatch):
    """判定为透明加密的 docx 走 read_word，插件把内容（含加密提示前缀）原样返回。"""
    wc = _word_com_module()
    target = _make_minimal_docx(tmp_path / "加密汇报.docx")
    fake = _FakeWordCom(
        encrypted=True,
        # 真 read_word 的固定前缀就是 READ_NOTE（自带透明加密说明），此处照抄模拟
        read_text=wc.READ_NOTE + "\n\n[p1] 假 Word 正文",
    )
    monkeypatch.setattr(plugin_module, "word_com", fake)
    spec = _plugin_spec(plugin_module, "office_read")

    with workspace_scope(str(tmp_path)):
        result = spec.execute(path=str(target))

    assert not result.is_error, result.content
    assert "透明加密" in result.content
    assert "假 Word 正文" in result.content
    assert fake.read_calls, "加密 docx 必须交给 word_com.read_word 读取"


def test_office_read_hints_word_only_for_encrypted_xlsx(plugin_module, tmp_path, monkeypatch):
    """加密 xlsx 解析失败时给「只支持 Word 文档」的替代建议，不暴露 Python 异常原文。"""
    target = _write_head(tmp_path / "加密表.xlsx", CIPHER_HEAD)
    monkeypatch.setattr(plugin_module, "word_com", _FakeWordCom(encrypted=True))

    def _raise_badzip(*args, **kwargs):
        raise zipfile.BadZipFile("File is not a zip file")

    monkeypatch.setattr(plugin_module, "_read_xlsx", _raise_badzip)
    spec = _plugin_spec(plugin_module, "office_read")

    with workspace_scope(str(tmp_path)):
        result = spec.execute(path=str(target))

    assert result.is_error
    assert "透明加密" in result.content
    assert "只支持 Word 文档" in result.content
    assert "BadZipFile" not in result.content


# -------------------------------------------------- 4. office_word_edit


def _edit_result(target: Path, backup: Path) -> dict:
    """模拟 word_com.edit_word 的返回结构（字段与真实实现保持一致）。"""
    return {
        "path": str(target),
        "operations": ["append_paragraph：末尾追加一段（3→4 段）"],
        "paragraphs_before": 3,
        "paragraphs_after": 4,
        "size_before": 1024,
        "size_after": 2048,
        "encrypted_before": True,
        "encrypted_after": True,
        "backup_path": str(backup),
        "warnings": [],
        "verified": True,
        "verify_paragraphs": 4,
    }


def test_office_word_edit_summary_reports_details(plugin_module, tmp_path, monkeypatch):
    """成功摘要必须包含段落数、文件大小、加密状态、备份路径与冷启动复核结果。"""
    target = _write_head(tmp_path / "文档.docx", CIPHER_HEAD)
    backup = tmp_path / "文档.星瑶备份-20250101-000000.docx"
    fake = _FakeWordCom(edit_result=_edit_result(target, backup))
    monkeypatch.setattr(plugin_module, "word_com", fake)
    spec = _plugin_spec(plugin_module, "office_word_edit")

    with workspace_scope(str(tmp_path)):
        result = spec.execute(
            path=str(target), operations=[{"op": "append_paragraph", "text": "新段落"}]
        )

    assert not result.is_error, result.content
    assert "段落数：3 → 4" in result.content
    assert "文件大小：1024 → 2048 B" in result.content
    assert "加密状态：保存前 密文 / 保存后 密文" in result.content
    assert str(backup) in result.content
    assert "冷启动复核" in result.content
    # 操作列表必须原样交给 edit_word，不能被插件吞掉或改写
    assert len(fake.edit_calls) == 1
    assert fake.edit_calls[0]["operations"] == [{"op": "append_paragraph", "text": "新段落"}]


@pytest.mark.parametrize(
    "file_name, head, operations, keyword",
    [
        ("表格.xlsx", ZIP_HEAD, [{"op": "append_paragraph", "text": "新段落"}], "只支持"),
        ("文档.docx", ZIP_HEAD, [], "非空数组"),
        ("文档.docx", ZIP_HEAD, [{"op": "append_paragraph", "text": "新段落"}] * 51, "最多 50 项"),
    ],
    ids=["非Word扩展名", "operations为空", "operations超上限"],
)
def test_office_word_edit_rejects_bad_arguments(
    plugin_module, tmp_path, monkeypatch, file_name, head, operations, keyword
):
    """参数错误直接 is_error + 中文提示，且不进入 edit_word。"""
    target = _write_head(tmp_path / file_name, head)
    fake = _FakeWordCom()
    monkeypatch.setattr(plugin_module, "word_com", fake)
    spec = _plugin_spec(plugin_module, "office_word_edit")

    with workspace_scope(str(tmp_path)):
        result = spec.execute(path=str(target), operations=operations)

    assert result.is_error
    assert keyword in result.content
    assert fake.edit_calls == []


def test_office_word_edit_reports_missing_pywin32(plugin_module, tmp_path, monkeypatch):
    """edit_word 抛 WordUnavailableError 时返回缺 pywin32 的安装指引。"""
    wc = _word_com_module()
    target = _write_head(tmp_path / "文档.docx", ZIP_HEAD)
    fake = _FakeWordCom(
        com_import_error="ImportError: No module named 'win32com'",
        edit_error=wc.WordUnavailableError("缺少 pywin32"),
    )
    monkeypatch.setattr(plugin_module, "word_com", fake)
    spec = _plugin_spec(plugin_module, "office_word_edit")

    with workspace_scope(str(tmp_path)):
        result = spec.execute(
            path=str(target), operations=[{"op": "append_paragraph", "text": "新段落"}]
        )

    assert result.is_error
    assert "缺少依赖 pywin32" in result.content
    assert "pip install pywin32" in result.content


# ------------------------------------------------- 5. 注册与声明契约


def test_office_word_edit_declaration_in_default_registry():
    """office_word_edit 必须进默认注册表，且声明为需授权的写类工具（不进按回合撤销）。"""
    spec = _default_spec("office_word_edit")

    assert spec.read_only is False
    assert spec.requires_permission is True
    assert spec.parallel_safe is False
    assert spec.side_effect_scope == "workspace"
    assert spec.mutates_files is False


def test_default_registry_coverage_and_office_read_declaration():
    """录制覆盖检查必须干净；office_read 仍保持只读声明（不能被 COM 化带偏）。"""
    from core.tool_registry import build_default_registry
    from core.turn_undo.service import validate_recorder_coverage

    registry = build_default_registry()
    assert validate_recorder_coverage(registry) == []

    read_spec = _default_spec("office_read")
    assert read_spec.read_only is True
    assert read_spec.side_effect_scope == "none"

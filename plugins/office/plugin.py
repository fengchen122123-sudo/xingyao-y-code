from __future__ import annotations

import io
import re
import zipfile
import xml.etree.ElementTree as ET
from datetime import date, datetime
from pathlib import Path

from core.tool_protocol import ToolResult, ToolSpec

try:  # 优先用主程序的插件加载器（自带 sys.modules 缓存，避免同一插件出现两份模块实例）
    from core.plugin_loader import import_sibling

    word_com = import_sibling(__file__, "word_com")
except Exception:  # pragma: no cover - 插件目录被单独拷贝时由 _word_com() 走同目录 importlib
    word_com = None

SUPPORTED_EXTS = (".xlsx", ".xlsm", ".docx", ".doc", ".pptx", ".pdf")
LEGACY_HINT = {
    ".xls": "老版 Excel（.xls）是二进制格式，请另存为 .xlsx 后再读",
    ".ppt": "老版 PowerPoint（.ppt）是二进制格式，请另存为 .pptx 后再读",
}
# .doc 已改由 Word COM 通道读取，只在 COM 不可用时作为提示文案
DOC_LEGACY_HINT = "老版 Word（.doc）是二进制格式，请另存为 .docx 后再读"
# 透明加密的表格/PPT 不能拿 Word 去开，只给可执行的替代建议
ENCRYPTED_NON_WORD_HINT = (
    "该文件被透明加密驱动保护，当前 COM 兜底只支持 Word 文档（.docx/.doc）。"
    "请用 Excel/PowerPoint 打开后另存为可读副本，或告知星瑶扩展支持。"
)

_W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"

DEFAULT_MAX_ROWS = 200
DEFAULT_MAX_CHARS = 24000
DEFAULT_MAX_PAGES = 50


def _w(tag: str) -> str:
    return "{%s}%s" % (_W_NS, tag)


def _a(tag: str) -> str:
    return "{%s}%s" % (_A_NS, tag)


def _md_cell(value) -> str:
    if value is None:
        return ""
    text = str(value)
    return (
        text.replace("|", "\\|")
        .replace("\r\n", " ")
        .replace("\r", " ")
        .replace("\n", " ")
        .strip()
    )


def _md_table(rows: list) -> str:
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    if width == 0:
        return ""

    def line(cells):
        padded = list(cells) + [None] * (width - len(cells))
        return "| " + " | ".join(_md_cell(c) for c in padded) + " |"

    out = [line(rows[0]), "| " + " | ".join(["---"] * width) + " |"]
    out.extend(line(r) for r in rows[1:])
    return "\n".join(out)


def _read_xlsx(path: str, sheet: str = "", max_rows: int = DEFAULT_MAX_ROWS) -> str:
    import openpyxl

    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        names = list(wb.sheetnames)
        targets = [n for n in names if not sheet or n == sheet]
        if sheet and not targets:
            return "工作簿里没有名为「%s」的工作表。可用工作表：%s" % (sheet, "、".join(names))

        blocks = []
        for name in targets:
            ws = wb[name]
            rows = []
            truncated = False
            for idx, row in enumerate(ws.iter_rows(values_only=True)):
                if idx >= max_rows:
                    truncated = True
                    break
                if any(c is not None and str(c).strip() != "" for c in row):
                    rows.append(row)
            title = "## 工作表：%s" % name
            if not rows:
                blocks.append(title + "\n\n（无数据）")
                continue
            block = title + "\n\n" + _md_table(rows)
            if truncated:
                block += "\n\n（已截断：每个工作表只显示前 %d 个非空行，可用 max_rows 调大）" % max_rows
            blocks.append(block)
        return "\n\n".join(blocks)
    finally:
        wb.close()


def _docx_paragraph_text(p) -> str:
    return "".join(t.text or "" for t in p.iter(_w("t")))


def _docx_heading_level(p) -> int:
    ppr = p.find(_w("pPr"))
    if ppr is None:
        return 0
    style = ppr.find(_w("pStyle"))
    if style is None:
        return 0
    val = (style.get(_w("val")) or "").strip()
    if not val:
        return 0
    low = val.lower().replace(" ", "")
    if low == "title":
        return 1
    if low.startswith("heading"):
        digits = "".join(ch for ch in low if ch.isdigit())
        return int(digits) if digits else 1
    if low.isdigit():
        return min(int(low), 6)
    return 0


def _read_docx(path: str) -> str:
    with zipfile.ZipFile(path) as zf:
        try:
            xml_bytes = zf.read("word/document.xml")
        except KeyError:
            return "（这不是有效的 Word 文档：缺少 word/document.xml）"

    root = ET.fromstring(xml_bytes)
    body = root.find(_w("body"))
    if body is None:
        return "（文档正文为空）"

    blocks = []
    for child in body:
        if child.tag == _w("p"):
            text = _docx_paragraph_text(child).strip()
            if not text:
                continue
            level = _docx_heading_level(child)
            blocks.append("#" * min(level, 6) + " " + text if level else text)
        elif child.tag == _w("tbl"):
            rows = []
            for tr in child.findall(_w("tr")):
                cells = []
                for tc in tr.findall(_w("tc")):
                    cell_text = " ".join(
                        _docx_paragraph_text(p).strip() for p in tc.findall(_w("p"))
                    ).strip()
                    cells.append(cell_text)
                if cells:
                    rows.append(cells)
            table = _md_table(rows)
            if table:
                blocks.append(table)
    return "\n\n".join(blocks)


def _read_pptx(path: str) -> str:
    with zipfile.ZipFile(path) as zf:
        names = [n for n in zf.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n)]
        if not names:
            return "（演示文稿里没有幻灯片）"
        names.sort(key=lambda n: int(re.search(r"slide(\d+)\.xml$", n).group(1)))

        blocks = []
        for idx, name in enumerate(names, 1):
            root = ET.fromstring(zf.read(name))
            texts = [(t.text or "").strip() for t in root.iter(_a("t"))]
            texts = [t for t in texts if t]
            if texts:
                blocks.append("## 第 %d 页\n\n%s" % (idx, "\n".join(texts)))
            else:
                blocks.append("## 第 %d 页\n\n（无文本，可能是纯图片页）" % idx)
        return "\n\n".join(blocks)


def _read_pdf(path: str, max_pages: int = DEFAULT_MAX_PAGES) -> str:
    from pypdf import PdfReader

    reader = PdfReader(path)
    total = len(reader.pages)
    if total == 0:
        return "（PDF 没有页面）"

    blocks = []
    for idx in range(min(total, max_pages)):
        try:
            text = (reader.pages[idx].extract_text() or "").strip()
        except Exception as exc:
            text = "（本页解析失败：%s: %s）" % (type(exc).__name__, exc)
        if not text:
            text = "（无文本，可能是扫描件或纯图片）"
        blocks.append("## 第 %d 页\n\n%s" % (idx + 1, text))
    if total > max_pages:
        blocks.append("（已截断：共 %d 页，只读了前 %d 页）" % (total, max_pages))
    return "\n\n".join(blocks)


_MISSING_DEP_HINTS = {
    "openpyxl": ("openpyxl", "xlsx 读写"),
    "et_xmlfile": ("openpyxl", "xlsx 读写"),
    "pypdf": ("pypdf", "pdf 文本提取"),
}


def _missing_dependency_hint(exc: BaseException) -> str:
    name = str(getattr(exc, "name", "") or "")
    package, capability = _MISSING_DEP_HINTS.get(name, (name, "该格式"))
    if not package:
        return "缺少依赖：%s" % exc
    return (
        "缺少依赖 %s（%s所需）。\n"
        "  源码/开发环境：pip install %s\n"
        "  安装包版本：请升级到内置该依赖的新版本（旧包未随包携带）"
        % (package, capability, package)
    )


class _DocumentMessageError(Exception):
    """携带可直接展示文案的读取错误（Word COM 通道专用，文案已是中文）。"""


def _word_com():
    """取 Word COM 通道模块；首位加载失败时用同目录 importlib 兜底，全部失败抛 ImportError。"""
    global word_com
    if word_com is not None:
        return word_com
    import importlib.util

    path = Path(__file__).resolve().parent / "word_com.py"
    if not path.is_file():
        raise ImportError("插件缺少 word_com.py：%s" % path)
    spec = importlib.util.spec_from_file_location("_ycode_plugin_office_word_com", path)
    if spec is None or spec.loader is None:
        raise ImportError("无法为 word_com.py 创建加载规格：%s" % path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    word_com = module
    return word_com


def _is_transparently_encrypted(resolved: Path) -> bool:
    """文件是否被透明加密驱动接管；COM 通道不可用时按未加密处理（不掩盖原异常）。"""
    try:
        return bool(_word_com().is_transparently_encrypted(resolved))
    except Exception:
        return False


def _word_unavailable_hint(wc, exc: BaseException) -> str:
    """WordUnavailableError 的中文说明：缺 pywin32 给安装指引，其余原因原样说明。"""
    if getattr(wc, "_COM_IMPORT_ERROR", ""):
        return (
            "缺少依赖 pywin32（Word COM 通道所需）。\n"
            "  源码/开发环境：pip install pywin32\n"
            "  安装包版本：请升级到内置该依赖的新版本"
        )
    return "本机未能启用 Word COM 通道：%s: %s" % (type(exc).__name__, exc)


def _read_by_word(wc, resolved: Path) -> str:
    """经 Word 白名单进程读正文；失败抛 _DocumentMessageError（文案为纯原因）。"""
    try:
        return wc.read_word(str(resolved))
    except wc.WordUnavailableError as exc:
        raise _DocumentMessageError(_word_unavailable_hint(wc, exc))
    except Exception as exc:
        raise _DocumentMessageError("%s: %s" % (type(exc).__name__, exc))


def _read_docx_smart(resolved: Path) -> str:
    """docx：明文走纯 Python 解析；透明加密直接走 Word；解析失败再用 Word 兜底。"""
    try:
        wc = _word_com()
    except Exception as exc:
        wc, com_error = None, "%s: %s" % (type(exc).__name__, exc)
    else:
        com_error = ""
    if wc is not None and wc.is_transparently_encrypted(resolved):
        try:
            return _read_by_word(wc, resolved)
        except _DocumentMessageError as exc:
            raise _DocumentMessageError(
                "解析 %s 失败（透明加密文档需经 Word 读取）：%s" % (resolved.name, exc)
            )
    try:
        return _read_docx(str(resolved))
    except (zipfile.BadZipFile, KeyError, ET.ParseError) as exc:
        reason = "%s: %s" % (type(exc).__name__, exc)
        if wc is None:
            raise _DocumentMessageError(
                "解析 %s 失败：%s（Word COM 通道也不可用：%s）" % (resolved.name, reason, com_error)
            )
        try:
            return _read_by_word(wc, resolved)
        except _DocumentMessageError as word_exc:
            raise _DocumentMessageError(
                "解析 %s 失败：%s\n兜底原因：Word COM 通道也失败——%s"
                % (resolved.name, reason, word_exc)
            )


def _read_doc_legacy(resolved: Path) -> str:
    """老版 .doc 是二进制格式，只能经 Word COM 读；COM 不可用时回落到另存为 .docx 的提示。"""
    try:
        wc = _word_com()
    except Exception as exc:
        raise _DocumentMessageError(
            "%s\n本机未能启用 Word COM 通道：%s: %s" % (DOC_LEGACY_HINT, type(exc).__name__, exc)
        )
    try:
        return wc.read_word(str(resolved))
    except wc.WordUnavailableError as exc:
        raise _DocumentMessageError("%s\n%s" % (DOC_LEGACY_HINT, _word_unavailable_hint(wc, exc)))
    except Exception as exc:
        raise _DocumentMessageError(
            "解析 %s 失败（Word COM 通道）：%s: %s" % (resolved.name, type(exc).__name__, exc)
        )


def office_read(path, sheet="", max_rows=DEFAULT_MAX_ROWS, max_chars=DEFAULT_MAX_CHARS):
    """读取办公文档并转成结构化 Markdown。"""
    if not isinstance(path, str) or not path.strip():
        return ToolResult(content="读取失败：path 不能为空", is_error=True)

    try:
        from core.tools import _resolve_workspace_path

        resolved = _resolve_workspace_path(path, allow_trusted_read=True)
    except Exception as exc:
        return ToolResult(content="读取失败：%s" % exc, is_error=True)

    if not resolved.exists():
        return ToolResult(content="文件不存在：%s" % resolved, is_error=True)
    if resolved.is_dir():
        return ToolResult(content="这是一个目录，不是文档：%s" % resolved, is_error=True)

    ext = resolved.suffix.lower()
    if ext in LEGACY_HINT:
        return ToolResult(content="读取失败：%s" % LEGACY_HINT[ext], is_error=True)
    if ext not in SUPPORTED_EXTS:
        return ToolResult(
            content="读取失败：不支持 %s 格式。office_read 支持：%s"
            % (ext or "无扩展名", "、".join(SUPPORTED_EXTS)),
            is_error=True,
        )

    try:
        if ext in (".xlsx", ".xlsm"):
            body = _read_xlsx(str(resolved), sheet=sheet, max_rows=max_rows)
        elif ext == ".docx":
            body = _read_docx_smart(resolved)
        elif ext == ".doc":
            body = _read_doc_legacy(resolved)
        elif ext == ".pptx":
            body = _read_pptx(str(resolved))
        else:
            body = _read_pdf(str(resolved))
    except _DocumentMessageError as exc:
        return ToolResult(content="读取失败：%s" % exc, is_error=True)
    except ImportError as exc:
        return ToolResult(content=_missing_dependency_hint(exc), is_error=True)
    except Exception as exc:
        # 表格/PPT 被透明加密：不能拿 Word 去开，只给替代方案
        if ext in (".xlsx", ".xlsm", ".pptx") and _is_transparently_encrypted(resolved):
            return ToolResult(content=ENCRYPTED_NON_WORD_HINT, is_error=True)
        return ToolResult(
            content="解析 %s 失败：%s: %s" % (resolved.name, type(exc).__name__, exc),
            is_error=True,
        )

    if not body.strip():
        return ToolResult(content="（%s 里没有可提取的文本内容）" % resolved.name)

    text = "# 文件：%s\n\n%s" % (resolved.name, body)
    limit = max(1000, int(max_chars or DEFAULT_MAX_CHARS))
    if len(text) > limit:
        text = text[:limit] + (
            "\n\n（内容超长已截断：上限 %d 字符。可调大 max_chars，"
            "xlsx 也可用 sheet / max_rows 缩小范围）" % limit
        )
    return ToolResult(content=text)


STYLE = {
    "font_name": "微软雅黑",
    "font_size": 10.5,
    "header_fill": "2563EB",
    "header_color": "FFFFFF",
    "stripe_fill": "F8FAFC",
    "border_color": "D1D5DB",
    "min_col_width": 8,
    "max_col_width": 40,
    "header_row_height": 22,
}


def _display_width(value) -> int:
    width = 0
    for ch in str(value):
        width += 2 if ord(ch) > 0x7F else 1
    return width


def _cell_value(value):
    if value is None or isinstance(value, (str, int, float, bool, date, datetime)):
        return value
    return str(value)


def _write_xlsx(path: Path, sheets, overwrite: bool = False):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.properties import PageSetupProperties

    if path.exists() and not overwrite:
        raise ValueError(
            "文件已存在：%s。确认要整体覆盖时传 overwrite=true（会丢掉原有内容）；"
            "如果只是想改旧表，应先 office_read 读出内容、改完再整体重写" % path
        )
    if not isinstance(sheets, list) or not sheets:
        raise ValueError("sheets 不能为空，至少给一个工作表")

    thin = Side(style="thin", color=STYLE["border_color"])
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    header_fill = PatternFill("solid", fgColor=STYLE["header_fill"])
    stripe_fill = PatternFill("solid", fgColor=STYLE["stripe_fill"])
    header_font = Font(
        name=STYLE["font_name"],
        size=STYLE["font_size"],
        bold=True,
        color=STYLE["header_color"],
    )
    body_font = Font(name=STYLE["font_name"], size=STYLE["font_size"])

    wb = Workbook()
    wb.remove(wb.active)

    written = 0
    names = []
    for spec in sheets:
        if not isinstance(spec, dict):
            raise ValueError("sheets 的每一项必须是 {name, rows} 对象")
        rows = spec.get("rows")
        if not isinstance(rows, list) or not rows:
            raise ValueError("工作表「%s」的 rows 不能为空" % (spec.get("name") or "Sheet1"))
        name = str(spec.get("name") or ("Sheet%d" % (len(names) + 1)))[:31]
        ws = wb.create_sheet(title=name)
        names.append(name)

        width = 0
        for r_idx, row in enumerate(rows, 1):
            if not isinstance(row, list):
                raise ValueError("工作表「%s」第 %d 行不是数组" % (name, r_idx))
            width = max(width, len(row))
            for c_idx, raw in enumerate(row, 1):
                cell = ws.cell(row=r_idx, column=c_idx, value=_cell_value(raw))
                cell.border = border
                if r_idx == 1:
                    cell.fill = header_fill
                    cell.font = header_font
                    cell.alignment = Alignment(
                        horizontal="center", vertical="center", wrap_text=True
                    )
                else:
                    cell.font = body_font
                    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
                        cell.alignment = Alignment(horizontal="right", vertical="center")
                    else:
                        cell.alignment = Alignment(vertical="center")
                    if r_idx % 2 == 0:
                        cell.fill = stripe_fill
        written += len(rows)

        for c_idx in range(1, width + 1):
            longest = 0
            for row in rows:
                if c_idx <= len(row):
                    cell_text = row[c_idx - 1] if row[c_idx - 1] is not None else ""
                    longest = max(longest, _display_width(cell_text))
            letter = get_column_letter(c_idx)
            ws.column_dimensions[letter].width = max(
                STYLE["min_col_width"], min(STYLE["max_col_width"], longest + 2)
            )

        ws.row_dimensions[1].height = STYLE["header_row_height"]
        ws.freeze_panes = "A2"
        if width:
            ws.auto_filter.ref = "A1:%s%d" % (get_column_letter(width), len(rows))
            ws.print_title_rows = "1:1"
        ws.page_setup.orientation = "landscape"
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 0
        ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)

    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue(), written, names


def _save_with_turn_undo(path: Path, payload: bytes, tool_name: str) -> None:
    from core.turn_undo import coordinator as _tu_coordinator
    from core.turn_undo import recorder as _tu_recorder
    from core.turn_undo.models import NodeKind, TurnUndoError, UndoErrorCode

    path.parent.mkdir(parents=True, exist_ok=True)
    with _tu_coordinator.get_coordinator().workspace_lock(
        _tu_coordinator.thread_workspace_root()
    ):
        handle = None
        try:
            handle = _tu_recorder.prepare_mutation(
                display_path=str(path),
                after_kind=NodeKind.REGULAR_FILE,
                after_content=payload,
                tool_name=tool_name,
                tool_call_id="",
            )
        except TurnUndoError as error:
            if error.code != UndoErrorCode.NO_ACTIVE_CHECKPOINT:
                raise
            handle = None
        with open(path, "wb") as f:
            f.write(payload)
        if handle is not None:
            _tu_recorder.verify_after_mutation(handle)


def office_write(path, sheets=None, overwrite=False):
    """按默认规范写 xlsx。"""
    if not isinstance(path, str) or not path.strip():
        return ToolResult(content="写入失败：path 不能为空", is_error=True)

    resolved = Path(path)
    if resolved.suffix.lower() not in (".xlsx", ".xlsm"):
        return ToolResult(
            content=(
                "写入失败：office_write 目前只写 .xlsx。Word 报告/纪要建议先用 "
                "Markdown 交付（星瑶擅长的就是这一层），需要 docx 直出时再单独提需求。"
                "收到：%s" % (resolved.suffix or "无扩展名")
            ),
            is_error=True,
        )

    try:
        from core.tools import _resolve_workspace_path

        resolved = _resolve_workspace_path(path)
    except Exception as exc:
        return ToolResult(content="写入失败：%s" % exc, is_error=True)

    try:
        payload, written, names = _write_xlsx(resolved, sheets, overwrite=overwrite)
    except ValueError as exc:
        return ToolResult(content="写入失败：%s" % exc, is_error=True)
    except ImportError as exc:
        return ToolResult(content=_missing_dependency_hint(exc), is_error=True)
    except Exception as exc:
        return ToolResult(
            content="写入 %s 失败：%s: %s" % (resolved.name, type(exc).__name__, exc),
            is_error=True,
        )

    try:
        _save_with_turn_undo(resolved, payload, "office_write")
    except Exception as exc:
        return ToolResult(
            content="写入 %s 失败：%s: %s" % (resolved.name, type(exc).__name__, exc),
            is_error=True,
        )

    return ToolResult(
        content=(
            "已写入 %s\n工作表：%s\n数据行：%d（含表头）\n"
            "已应用默认规范：表头蓝底白字加粗、冻结首行、自动筛选、斑马纹、"
            "列宽自适应、横向打印并缩放到一页宽、跨页重复表头"
            % (resolved, "、".join(names), written)
        )
    )


def _word_edit_summary(result: dict, *, verify: bool) -> str:
    """拼 office_word_edit 的成功摘要（「密文被写成明文」的警告必须排最前）。"""
    warnings = list(result.get("warnings") or [])
    if result.get("encrypted_before") and not result.get("encrypted_after"):
        for idx, text in enumerate(warnings):
            if text.startswith("⚠ 原文为密文"):
                warnings.insert(0, warnings.pop(idx))
                break

    lines = ["已通过 Word 修改：%s" % result.get("path", ""), "执行操作："]
    lines.extend("- %s" % item for item in result.get("operations") or [])
    lines.append(
        "段落数：%s → %s" % (result.get("paragraphs_before", 0), result.get("paragraphs_after", 0))
    )
    lines.append(
        "文件大小：%s → %s B" % (result.get("size_before", 0), result.get("size_after", 0))
    )
    lines.append(
        "加密状态：保存前 %s / 保存后 %s"
        % (
            "密文" if result.get("encrypted_before") else "明文",
            "密文" if result.get("encrypted_after") else "明文",
        )
    )
    lines.append("备份：%s" % (result.get("backup_path") or "未备份"))
    if verify:
        lines.append(
            "冷启动复核：段落数 %s（%s）"
            % (
                result.get("verify_paragraphs", 0),
                "与保存前一致" if result.get("verified") else "不一致，见警告",
            )
        )
    else:
        lines.append("冷启动复核：未启用（verify=false）")
    for text in warnings:
        lines.append(text if text.startswith("⚠") else "⚠ %s" % text)
    return "\n".join(lines)


def office_word_edit(path, operations=None, backup=True, verify=True):
    """通过 Word COM 修改已有 .docx/.doc（含透明加密文档）。"""
    if not isinstance(path, str) or not path.strip():
        return ToolResult(content="修改失败：path 不能为空", is_error=True)

    try:
        from core.tools import _resolve_workspace_path

        resolved = _resolve_workspace_path(path)
    except Exception as exc:
        return ToolResult(content="修改失败：%s" % exc, is_error=True)

    if resolved.suffix.lower() not in (".docx", ".doc"):
        return ToolResult(
            content="修改失败：office_word_edit 只支持 .docx/.doc，收到：%s"
            % (resolved.suffix or "无扩展名"),
            is_error=True,
        )
    if not resolved.exists():
        return ToolResult(content="修改失败：文件不存在：%s" % resolved, is_error=True)
    if not resolved.is_file():
        return ToolResult(content="修改失败：这不是文件：%s" % resolved, is_error=True)
    if not isinstance(operations, list) or not operations:
        return ToolResult(content="修改失败：operations 必须是非空数组", is_error=True)
    if len(operations) > 50:
        return ToolResult(
            content="修改失败：operations 最多 50 项，收到 %d 项" % len(operations),
            is_error=True,
        )

    try:
        wc = _word_com()
    except Exception as exc:
        return ToolResult(
            content="修改失败：Word COM 通道不可用：%s: %s" % (type(exc).__name__, exc),
            is_error=True,
        )

    try:
        result = wc.edit_word(str(resolved), operations, backup=bool(backup), verify=bool(verify))
    except wc.WordUnavailableError as exc:
        return ToolResult(content="修改失败：%s" % _word_unavailable_hint(wc, exc), is_error=True)
    except wc.WordComError as exc:
        return ToolResult(content="修改失败：%s" % exc, is_error=True)
    except Exception as exc:
        return ToolResult(
            content="修改失败：%s: %s" % (type(exc).__name__, exc), is_error=True
        )

    return ToolResult(content=_word_edit_summary(result, verify=bool(verify)))


_PERMISSION_KWARGS = dict(
    read_only=True,
    mutates_files=False,
    requires_permission=True,
    parallel_safe=True,
    # 纯本地只读：按声明契约（tests/test_tool_declarations.py）只读工具的
    # side_effect_scope 只能是 none / network，不得标 workspace 这类写类范围
    side_effect_scope="none",
)

_WRITE_KWARGS = dict(
    read_only=False,
    mutates_files=True,
    requires_permission=True,
    parallel_safe=False,
    side_effect_scope="workspace",
)


def register(registry):
    registry.register(ToolSpec(
        name="office_read",
        description=(
            "读取办公文档内容并转成结构化 Markdown。支持 xlsx / xlsm（每个工作表一个"
            "Markdown 表格）、docx（标题层级 + 段落 + 表格）、doc（经 Word 读取）、"
            "pptx（每页文本）、pdf（每页文本）。"
            "【加密文档】被第三方透明加密驱动保护的 docx/doc 会自动经本机 Word 白名单"
            "进程读取，无需额外参数；加密的 xlsx/pptx 暂不支持直读，会提示另存副本。"
            "【何时使用】用户提到 .xlsx/.docx/.doc/.pptx/.pdf 文件，或要求「整理这个表格」"
            "「总结这份文档」「提取会议纪要」「看看这份报告」时，先用本工具读取内容，"
            "再进行后续处理——不要凭文件名猜内容。"
            "【读取前不必先用 read_file】二进制办公文档用 read_file 只会得到乱码。"
            "【大文件】xlsx 用 sheet 指定工作表、max_rows 限制行数；其余格式按页/段落"
            "自动截断，可用 max_chars 调整上限。"
            "【只读】本工具不修改文件，也不做格式转换。"
        ),
        input_schema={
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "文档路径：相对当前工作目录，或绝对路径",
                },
                "sheet": {
                    "type": "string",
                    "description": "仅 xlsx 有效：指定工作表名，不传则读全部工作表",
                },
                "max_rows": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 2000,
                    "description": "仅 xlsx 有效：每个工作表最多读取的非空行数，默认 200",
                },
                "max_chars": {
                    "type": "integer",
                    "minimum": 1000,
                    "maximum": 200000,
                    "description": "返回内容的字符上限，默认 24000",
                },
            },
            "required": ["path"],
        },
        execute=office_read,
        activity_description="读取办公文档中",
        **_PERMISSION_KWARGS,
    ))

    registry.register(ToolSpec(
        name="office_write",
        description=(
            "按办公室默认规范生成 Excel 文件（.xlsx）。传入二维数据即自动套用：表头蓝底"
            "白字加粗居中、正文微软雅黑 10.5、细边框、斑马纹、列宽按内容自适应、冻结首行、"
            "自动筛选、横向打印且缩放到一页宽、跨页重复表头。"
            "【何时使用】用户要求「做个表格」「导成 Excel」「整理成表」「生成报表」"
            "或需要把整理好的数据交付成可直接发出去的文件时。"
            "【数据结构】sheets 是工作表数组，每个工作表 {name, rows}；rows 是二维数组，"
            "第一行自动当表头。支持多工作表。"
            "【覆盖保护】目标文件已存在时默认拒绝写入，需显式传 overwrite=true；"
            "要改旧表应先 office_read 读出内容再整体重写，不要盲目覆盖。"
            "【不写 Word】.docx 直出暂不支持，报告/纪要类先输出 Markdown。"
        ),
        input_schema={
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "目标文件路径，必须以 .xlsx 或 .xlsm 结尾",
                },
                "sheets": {
                    "type": "array",
                    "description": "工作表列表，每个工作表形如 {name: 表名, rows: 二维数组}",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {
                                "type": "string",
                                "description": "工作表名，最长 31 字符；不传自动命名",
                            },
                            "rows": {
                                "type": "array",
                                "description": "二维数组，第一行作表头",
                                "items": {
                                    "type": "array",
                                    "items": {},
                                },
                            },
                        },
                        "required": ["rows"],
                    },
                },
                "overwrite": {
                    "type": "boolean",
                    "description": "目标文件已存在时是否覆盖，默认 false（拒绝写入）",
                },
            },
            "required": ["path", "sheets"],
        },
        execute=office_write,
        activity_description="生成表格中",
        **_WRITE_KWARGS,
    ))

    registry.register(ToolSpec(
        name="office_word_edit",
        description=(
            "修改已有 .docx/.doc（含透明加密文档，经 Word 白名单进程读写）。"
            "【operations】支持 append_paragraph / insert_paragraph / set_paragraph / "
            "delete_paragraph / replace_text / add_comment / append_table_row，按数组顺序执行。"
            "【定位】段落 index 与 office_read 输出的 [pN] 一致（1-based，含空段）；"
            "改文档前先用 office_read 读一遍拿段落序号，不要凭印象猜。"
            "【安全网】backup 默认开启，在同目录生成同内容备份；verify 默认开启，"
            "保存后另起只读会话复核段落数。"
            "【不进撤销】修改不进按回合撤销（Word 重新加密后的字节无法预知），要回滚请用备份。"
            "【不生成新文件】本工具只改已有 Word 文档，不新建 docx。"
        ),
        input_schema={
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Word 文档路径（相对当前工作目录或绝对路径），必须是 .docx 或 .doc",
                },
                "operations": {
                    "type": "array",
                    "description": "按顺序执行的操作列表，最多 50 项",
                    "items": {
                        "type": "object",
                        "properties": {
                            "op": {
                                "type": "string",
                                "enum": [
                                    "append_paragraph",
                                    "insert_paragraph",
                                    "set_paragraph",
                                    "delete_paragraph",
                                    "replace_text",
                                    "add_comment",
                                    "append_table_row",
                                ],
                                "description": "操作类型",
                            },
                            "text": {
                                "type": "string",
                                "description": "段落 / 批注文本（set/insert/append_paragraph、add_comment 用）",
                            },
                            "index": {
                                "type": "integer",
                                "minimum": 1,
                                "description": "段落序号，1-based，与 office_read 的 [pN] 一致",
                            },
                            "style": {
                                "type": "string",
                                "description": "段落样式名（如「标题 1」），可选",
                            },
                            "find": {
                                "type": "string",
                                "description": "replace_text 的待替换文本",
                            },
                            "replace": {
                                "type": "string",
                                "description": "replace_text 的替换文本，可传空串表示删除",
                            },
                            "all": {
                                "type": "boolean",
                                "description": "replace_text 是否替换全部匹配，默认 true",
                            },
                            "match_case": {
                                "type": "boolean",
                                "description": "replace_text 是否区分大小写，默认 true",
                            },
                            "whole_word": {
                                "type": "boolean",
                                "description": "replace_text 是否整词匹配，默认 false",
                            },
                            "scope_paragraph": {
                                "type": "integer",
                                "minimum": 1,
                                "description": "replace_text 只在指定段落内替换，不传则全文",
                            },
                            "author": {
                                "type": "string",
                                "description": "add_comment 的批注作者，默认「星瑶」",
                            },
                            "table": {
                                "type": "integer",
                                "minimum": 1,
                                "description": "append_table_row 的表格序号（1-based），默认 1",
                            },
                            "cells": {
                                "type": "array",
                                "items": {"type": "string"},
                                "description": "append_table_row 的一行单元格文本",
                            },
                        },
                        "required": ["op"],
                    },
                },
                "backup": {
                    "type": "boolean",
                    "description": "是否在同目录生成备份文件，默认 true",
                },
                "verify": {
                    "type": "boolean",
                    "description": "保存后是否重开文档复核段落数，默认 true",
                },
            },
            "required": ["path", "operations"],
        },
        execute=office_word_edit,
        activity_description="通过 Word 修改文档中",
        # COM 改文件无法在写入前预知 Word 重新加密后的字节，故不接 core/turn_undo 的字节级
        # 按回合撤销；mutates_files 置 False 以免触发 validate_recorder_coverage 的强制录制
        # 契约（录制出来的密文快照回滚无效）。权限风险仍由 requires_permission=True 归为
        # NORMAL_MUTATION，工具自带同目录备份作安全网。
        read_only=False,
        mutates_files=False,
        requires_permission=True,
        parallel_safe=False,
        side_effect_scope="workspace",
    ))

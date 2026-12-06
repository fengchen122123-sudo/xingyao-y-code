# -*- coding: utf-8 -*-
"""文件预览解析器：压缩包目录清单（ZIP/TAR）与纯标准库表格解析（XLSX/CSV/TSV）。

全部基于 Python 标准库，无额外三方依赖，不解压文件到磁盘。
"""

from __future__ import annotations

import csv
import io
import os
import re
import tarfile
import xml.etree.ElementTree as ET
import zipfile
from typing import Any, Dict, List, Optional

ARCHIVE_PREVIEW_MAX_BYTES = 200 * 1024 * 1024
ARCHIVE_PREVIEW_MAX_ENTRIES = 500

XLSX_PREVIEW_MAX_BYTES = 20 * 1024 * 1024
TABLE_PREVIEW_MAX_SHEETS = 20
TABLE_PREVIEW_MAX_ROWS = 200
TABLE_PREVIEW_MAX_COLS = 50

_ZIP_EXTENSIONS = frozenset({".zip"})
_TAR_EXTENSIONS = frozenset({".tar", ".tgz", ".tbz2", ".txz"})
_TAR_DOUBLE_SUFFIXES = (".tar.gz", ".tar.bz2", ".tar.xz")

_CELL_COL_RE = re.compile(r"^([A-Za-z]+)")


def is_archive_preview_path(path: str) -> bool:
    low = str(path or "").lower()
    if low.endswith(_TAR_DOUBLE_SUFFIXES):
        return True
    ext = os.path.splitext(low)[1]
    return ext in _ZIP_EXTENSIONS or ext in _TAR_EXTENSIONS


def _decode_zip_entry_name(info: zipfile.ZipInfo) -> str:
    name = info.filename
    # Windows/微信常见未设 UTF-8 标志位（bit 11）的 ZIP：Python 默认按 cp437 解码，
    # 这里还原原始字节后依次尝试 UTF-8 / GBK，避免中文目录名乱码。
    if not (info.flag_bits & 0x800):
        try:
            raw = name.encode("cp437")
            for enc in ("utf-8", "gbk"):
                try:
                    return raw.decode(enc)
                except UnicodeDecodeError:
                    continue
        except UnicodeEncodeError:
            pass
    return name


def parse_archive_preview(
    real_path: str,
    *,
    max_entries: int = ARCHIVE_PREVIEW_MAX_ENTRIES,
) -> Dict[str, Any]:
    size = os.path.getsize(real_path)
    if size > ARCHIVE_PREVIEW_MAX_BYTES:
        return {
            "ok": False,
            "msg": (
                f"压缩包过大（{size / 1024 / 1024:.1f} MB，"
                f"上限 {ARCHIVE_PREVIEW_MAX_BYTES // 1024 // 1024} MB），请使用「在系统中打开」"
            ),
        }

    low = real_path.lower()
    entries: List[Dict[str, Any]] = []
    total_entries = 0
    total_files = 0
    total_dirs = 0
    total_uncompressed = 0

    if low.endswith(".zip"):
        fmt = "zip"
        try:
            with zipfile.ZipFile(real_path, "r") as zf:
                infos = zf.infolist()
                total_entries = len(infos)
                for info in infos:
                    is_dir = info.is_dir() or info.filename.endswith("/")
                    if is_dir:
                        total_dirs += 1
                    else:
                        total_files += 1
                        total_uncompressed += int(info.file_size or 0)
                    if len(entries) < max_entries:
                        entries.append({
                            "name": _decode_zip_entry_name(info),
                            "is_dir": is_dir,
                            "size": int(info.file_size or 0),
                            "compressed_size": int(info.compress_size or 0),
                        })
        except zipfile.BadZipFile:
            return {"ok": False, "msg": "不是有效的 ZIP 压缩包，无法预览"}
        except Exception as e:
            return {"ok": False, "msg": f"读取 ZIP 目录失败: {e}"}
    else:
        fmt = "tar"
        try:
            with tarfile.open(real_path, "r:*") as tf:
                for member in tf:
                    total_entries += 1
                    is_dir = member.isdir()
                    if is_dir:
                        total_dirs += 1
                    else:
                        total_files += 1
                        total_uncompressed += int(member.size or 0)
                    if len(entries) < max_entries:
                        entries.append({
                            "name": member.name,
                            "is_dir": is_dir,
                            "size": int(member.size or 0),
                            "compressed_size": None,
                        })
        except tarfile.TarError:
            return {"ok": False, "msg": "不是有效的 TAR 压缩包，无法预览"}
        except Exception as e:
            return {"ok": False, "msg": f"读取 TAR 目录失败: {e}"}

    entries.sort(key=lambda item: (0 if item["is_dir"] else 1, item["name"].lower()))
    return {
        "ok": True,
        "kind": "archive",
        "format": fmt,
        "path": real_path,
        "size": size,
        "total_entries": total_entries,
        "total_files": total_files,
        "total_dirs": total_dirs,
        "total_uncompressed": total_uncompressed,
        "truncated": total_entries > max_entries,
        "entries": entries,
    }


def _col_letters_to_index(letters: str) -> int:
    idx = 0
    for ch in letters.upper():
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return max(0, idx - 1)


def _strip_ns(tag: str) -> str:
    if "}" in tag:
        return tag.split("}", 1)[1]
    return tag


def _read_xlsx_shared_strings(zf: zipfile.ZipFile) -> List[str]:
    if "xl/sharedStrings.xml" not in zf.namelist():
        return []
    strings: List[str] = []
    try:
        root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
    except Exception:
        return []
    for si in root:
        if _strip_ns(si.tag) != "si":
            continue
        parts: List[str] = []
        for elem in si.iter():
            if _strip_ns(elem.tag) == "t" and elem.text:
                parts.append(elem.text)
        strings.append("".join(parts))
    return strings


def _resolve_xlsx_sheets(zf: zipfile.ZipFile) -> List[tuple[str, str]]:
    names_set = set(zf.namelist())
    rel_map: Dict[str, str] = {}
    if "xl/_rels/workbook.xml.rels" in names_set:
        try:
            rels_root = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
            for rel in rels_root:
                if _strip_ns(rel.tag) != "Relationship":
                    continue
                rid = rel.attrib.get("Id", "")
                target = rel.attrib.get("Target", "").lstrip("/")
                if target and not target.startswith("xl/"):
                    target = f"xl/{target}"
                if rid and target:
                    rel_map[rid] = target
        except Exception:
            rel_map = {}

    sheets: List[tuple[str, str]] = []
    if "xl/workbook.xml" in names_set:
        try:
            wb_root = ET.fromstring(zf.read("xl/workbook.xml"))
            for elem in wb_root.iter():
                if _strip_ns(elem.tag) != "sheet":
                    continue
                title = elem.attrib.get("name") or f"Sheet{len(sheets) + 1}"
                rid = ""
                for k, v in elem.attrib.items():
                    if k.endswith("}id") or k == "r:id":
                        rid = v
                        break
                target = rel_map.get(rid, "")
                if target and target in names_set:
                    sheets.append((title, target))
        except Exception:
            sheets = []

    if not sheets:
        sheet_paths = sorted(
            n for n in names_set
            if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")
        )
        sheets = [(f"Sheet{i + 1}", p) for i, p in enumerate(sheet_paths)]
    return sheets[:TABLE_PREVIEW_MAX_SHEETS]


def _parse_xlsx_sheet_xml(
    xml_bytes: bytes,
    shared_strings: List[str],
    *,
    max_rows: int = TABLE_PREVIEW_MAX_ROWS,
    max_cols: int = TABLE_PREVIEW_MAX_COLS,
) -> Dict[str, Any]:
    rows: List[List[str]] = []
    total_rows = 0
    max_seen_cols = 0
    cols_truncated = False

    root = ET.fromstring(xml_bytes)
    sheet_data = None
    for elem in root:
        if _strip_ns(elem.tag) == "sheetData":
            sheet_data = elem
            break
    if sheet_data is None:
        return {"rows": [], "total_rows": 0, "total_cols": 0, "truncated": False}

    for row_el in sheet_data:
        if _strip_ns(row_el.tag) != "row":
            continue
        total_rows += 1
        if len(rows) >= max_rows:
            continue

        row_cells: Dict[int, str] = {}
        next_col = 0
        for cell in row_el:
            if _strip_ns(cell.tag) != "c":
                continue
            ref = cell.attrib.get("r", "")
            m_col = _CELL_COL_RE.match(ref)
            col_idx = _col_letters_to_index(m_col.group(1)) if m_col else next_col
            next_col = col_idx + 1

            cell_type = cell.attrib.get("t", "")
            val = ""
            if cell_type == "inlineStr":
                parts = [
                    e.text for e in cell.iter()
                    if _strip_ns(e.tag) == "t" and e.text
                ]
                val = "".join(parts)
            else:
                v_text: Optional[str] = None
                for child in cell:
                    if _strip_ns(child.tag) == "v":
                        v_text = child.text or ""
                        break
                if v_text is not None:
                    if cell_type == "s":
                        try:
                            s_idx = int(v_text)
                            val = shared_strings[s_idx] if 0 <= s_idx < len(shared_strings) else v_text
                        except ValueError:
                            val = v_text
                    elif cell_type == "b":
                        val = "TRUE" if v_text in ("1", "true", "TRUE") else "FALSE"
                    else:
                        val = v_text

            if col_idx >= max_cols:
                cols_truncated = True
                continue
            if col_idx + 1 > max_seen_cols:
                max_seen_cols = col_idx + 1
            row_cells[col_idx] = val

        width = max(row_cells.keys()) + 1 if row_cells else 0
        row_list = [row_cells.get(i, "") for i in range(width)]
        rows.append(row_list)

    # 对齐各行列宽，便于前端表格渲染
    for row in rows:
        if len(row) < max_seen_cols:
            row.extend([""] * (max_seen_cols - len(row)))

    return {
        "rows": rows,
        "total_rows": total_rows,
        "total_cols": max_seen_cols,
        "truncated": total_rows > max_rows or cols_truncated,
    }


def parse_xlsx_preview(
    real_path: str,
    *,
    max_rows: int = TABLE_PREVIEW_MAX_ROWS,
    max_cols: int = TABLE_PREVIEW_MAX_COLS,
) -> Dict[str, Any]:
    size = os.path.getsize(real_path)
    if size > XLSX_PREVIEW_MAX_BYTES:
        return {
            "ok": False,
            "msg": (
                f"Excel 文件过大（{size / 1024 / 1024:.1f} MB，"
                f"上限 {XLSX_PREVIEW_MAX_BYTES // 1024 // 1024} MB），请使用「在系统中打开」"
            ),
        }
    try:
        with zipfile.ZipFile(real_path, "r") as zf:
            shared_strings = _read_xlsx_shared_strings(zf)
            sheet_defs = _resolve_xlsx_sheets(zf)
            if not sheet_defs:
                return {"ok": False, "msg": "Excel 文件中未找到工作表，无法预览"}
            sheets: List[Dict[str, Any]] = []
            any_truncated = False
            for title, target in sheet_defs:
                parsed = _parse_xlsx_sheet_xml(
                    zf.read(target),
                    shared_strings,
                    max_rows=max_rows,
                    max_cols=max_cols,
                )
                if parsed["truncated"]:
                    any_truncated = True
                sheets.append({"name": title, **parsed})
    except zipfile.BadZipFile:
        return {"ok": False, "msg": "不是有效的 .xlsx 表格文件，无法预览"}
    except Exception as e:
        return {"ok": False, "msg": f"解析 Excel 表格失败: {e}"}

    return {
        "ok": True,
        "kind": "table",
        "format": "xlsx",
        "path": real_path,
        "size": size,
        "truncated": any_truncated,
        "sheets": sheets,
    }


def parse_csv_preview(
    real_path: str,
    *,
    max_bytes: int = 256 * 1024,
    max_rows: int = TABLE_PREVIEW_MAX_ROWS,
    max_cols: int = TABLE_PREVIEW_MAX_COLS,
) -> Dict[str, Any]:
    from core.input_parser import decode_text_bytes

    size = os.path.getsize(real_path)
    bytes_truncated = size > max_bytes
    with open(real_path, "rb") as f:
        raw = f.read(max_bytes)

    content, enc_tag = decode_text_bytes(raw, truncated=bytes_truncated)
    if content is None:
        if enc_tag == "binary":
            return {"ok": False, "msg": "二进制文件不支持预览，可在系统中打开"}
        return {"ok": False, "msg": "无法识别表格文件编码（支持 UTF-8 / UTF-16 / GBK）"}

    ext = os.path.splitext(real_path)[1].lower()
    delimiter = "\t" if ext == ".tsv" else ","
    if ext != ".tsv":
        sample = content[:4096]
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
            delimiter = dialect.delimiter
        except csv.Error:
            delimiter = ","

    rows: List[List[str]] = []
    total_rows = 0
    max_seen_cols = 0
    cols_truncated = False
    reader = csv.reader(io.StringIO(content), delimiter=delimiter)
    for row in reader:
        total_rows += 1
        if len(rows) >= max_rows:
            continue
        if len(row) > max_cols:
            cols_truncated = True
            row = row[:max_cols]
        if len(row) > max_seen_cols:
            max_seen_cols = len(row)
        rows.append(row)

    for row in rows:
        if len(row) < max_seen_cols:
            row.extend([""] * (max_seen_cols - len(row)))

    truncated = bytes_truncated or total_rows > max_rows or cols_truncated
    return {
        "ok": True,
        "kind": "table",
        "format": "tsv" if ext == ".tsv" else "csv",
        "path": real_path,
        "size": size,
        "content": content,
        "truncated": truncated,
        "sheets": [{
            "name": os.path.basename(real_path),
            "rows": rows,
            "total_rows": total_rows,
            "total_cols": max_seen_cols,
            "truncated": truncated,
        }],
    }

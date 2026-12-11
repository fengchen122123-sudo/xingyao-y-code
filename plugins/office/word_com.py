"""通过 Word COM 读写 Office 文档的通道（供 plugins/office/plugin.py 调用）。

本机有透明加密驱动：python 直读 .docx 拿到密文（头部 ``ed fa 27 0b``），Word（WINWORD.EXE）是白名单
进程，COM 里看到明文、保存后由驱动重新加密。所以读取走 read_word、写入只能走 edit_word；本模块不打印
stdout、不写日志文件，失败统一抛 WordComError。

已实测定论、不要「优化」掉的坑：
1. ``Documents.Open`` / ``Find.Execute`` 只能用位置参数——命名参数会被 pywin32 静默忽略（实测
   ``ReadOnly=True`` 被忽略导致只读文件被写；Find 命名参数返回 True 却不替换）。
2. 段落赋值必须排除段落标记 ``doc.Range(p.Start, p.End - 1).Text``，否则吞标记并与下段合并。
3. 末尾追加先 ``Content.InsertParagraphAfter()`` 再取最后一段；不要 ``Content.InsertAfter("...\\r")``。
4. ``Comments.Add`` 不接受 Author，建完再赋值；禁止设置 ``app.UserName``（写注册表且无效）。
5. 自有 Word 的 PID 以「DispatchEx 前后 WINWORD.PID 差集」为准（``ActiveWindow.Hwnd`` 反查实测
   会拿到已消失的 PID，只作补充校验）；Quit 后先等自然退出（约 2~3 秒），超时才强杀「自有差集内
   + 创建时间不早于本会话 + 进程名 WINWORD.EXE」的进程，绝不碰用户已开的 Word。
"""

from __future__ import annotations

import logging, re, shutil, sys, threading, time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

logger = logging.getLogger(__name__)

try:  # pywin32 只在 Windows 可用；导入失败不影响本模块被安全 import（调用时才报错）
    import pythoncom, win32api, win32com.client, win32con, win32process

    _COM_IMPORT_ERROR = ""
except Exception as _import_exc:  # pragma: no cover
    pythoncom = win32api = win32com = win32con = win32process = None  # type: ignore[assignment]
    _COM_IMPORT_ERROR = "%s: %s" % (type(_import_exc).__name__, _import_exc)

WORD_EXTENSIONS = (".docx", ".doc")
DEFAULT_MAX_CHARS = 24000
_QUIT_TIMEOUT, _QUIT_POLL = 6.0, 0.3  # Quit 后等待自然退出的上限与轮询间隔
_OWN_PID_WAIT, _OWN_PID_POLL = 2.0, 0.2  # DispatchEx 后等新 WINWORD 出现的上限与轮询间隔
_CREATE_TIME_TOLERANCE = 2.0  # 强杀前的创建时间下界容差（秒）
_ZIP_MAGICS = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")
_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_OOXML_EXTS = (".docx", ".docm", ".pptx", ".xlsx", ".xlsm")
_OLE_EXTS = (".doc", ".xls", ".ppt")
READ_NOTE = "（该文档被透明加密驱动保护，已通过 Word 白名单进程读取；段落序号 [pN] 可直接用于 office_word_edit 定位）"
_ALL_OPS = ("append_paragraph", "insert_paragraph", "set_paragraph", "delete_paragraph", "replace_text", "add_comment", "append_table_row")
_OP_TYPES = frozenset(_ALL_OPS)
_INDEX_OPS = frozenset({"insert_paragraph", "set_paragraph", "delete_paragraph", "add_comment"})
_TEXT_OPS = frozenset({"append_paragraph", "insert_paragraph", "set_paragraph", "add_comment"})
_ADD_OPS = frozenset({"append_paragraph", "insert_paragraph"})
_HEADING_RE = re.compile(r"^\s*(?:标题|heading)\s*([1-9])", re.IGNORECASE)
_COM_LOCK = threading.RLock()  # 串行化所有 COM 会话：Word 是单实例模型，多线程同时进去会互相干扰


class WordComError(Exception):
    """Word COM 通道错误（消息均为中文，可直接展示给用户）。"""


class WordUnavailableError(WordComError):
    """缺少 pywin32 或本机无法启动 Word。"""


def _try(fn: Callable[[], Any], default: Any = None) -> Any:
    """执行一次 COM 取值并吞异常（Word 对合并单元格、个别样式会抛错）。"""
    try:
        return fn()
    except Exception:
        logger.debug("忽略 Word COM 取值异常", exc_info=True)
        return default


def _read_head(path: Any, size: int = 8) -> bytes:
    try:
        with open(path, "rb") as fh:
            return fh.read(size)
    except OSError:
        return b""


def looks_like_zip(path: Any) -> bool:
    """前 4 字节是否属于 ZIP 魔数（OOXML 明文的正常头）。"""
    return _read_head(path, 4) in _ZIP_MAGICS


def looks_like_ole(path: Any) -> bool:
    """前 8 字节是否为 OLE 复合文档魔数（老版 .doc/.xls/.ppt 明文的正常头）。"""
    return _read_head(path, 8) == _OLE_MAGIC


def is_transparently_encrypted(path: Any) -> bool:
    """文件头与扩展名应有的格式不符即视为被透明加密驱动接管；读不到文件返回 False。"""
    suffix = _try(lambda: Path(path).suffix.lower(), "") or ""
    if suffix in _OOXML_EXTS:
        head = _read_head(path, 4)
        return bool(head) and head not in _ZIP_MAGICS
    if suffix in _OLE_EXTS:
        head = _read_head(path, 8)
        return bool(head) and head != _OLE_MAGIC
    return False


def word_available() -> bool:
    """当前环境能否用 Word COM（只查平台与依赖，不启动 Word）。"""
    return sys.platform == "win32" and not _COM_IMPORT_ERROR


def _exc_text(exc: BaseException) -> str:
    detail = str(exc).strip()
    return "%s: %s" % (type(exc).__name__, detail) if detail else type(exc).__name__


def _resolve_path(path: Any) -> Path:
    if not isinstance(path, str) or not path.strip():
        raise WordComError("path 不能为空")
    return Path(path).expanduser()


def _clean_text(value: Any) -> str:
    """清掉 Word 段落标记 / 单元格结束符（``\\r``、``\\x07``），换行压成空格。"""
    text = ("" if value is None else str(value)).replace("\r\x07", "").replace("\x07", "").replace("\r", "")
    return text.replace("\x0b", " ").replace("\n", " ").strip()


def _md_table(rows: Sequence[Sequence[Any]]) -> str:
    """二维数据转 Markdown 表格（``|`` 转义、换行变空格）。"""
    if not rows:
        return ""
    width = max(len(row) for row in rows)
    if not width:
        return ""

    def line(cells: Sequence[Any]) -> str:
        padded = list(cells) + [""] * (width - len(cells))
        return "| " + " | ".join(_clean_text(c).replace("|", "\\|") for c in padded) + " |"

    return "\n".join([line(rows[0]), "| " + " | ".join(["---"] * width) + " |"] + [line(r) for r in rows[1:]])


def _heading_label(style_name: str) -> str:
    match = _HEADING_RE.match(style_name or "")
    return "（标题 %s）" % match.group(1) if match else ""


def _find_lock_file(path: Path) -> str:
    """同目录找 ``~$`` 锁文件（说明该文档正被 Word 打开），命中返回文件名。"""
    for candidate in _try(lambda: list(path.parent.glob("~$*")), []) or []:
        rest = candidate.name[2:]
        if rest and (rest == path.name[2:] or path.name.endswith(rest)):
            return candidate.name
    return ""


def _psutil() -> Any:
    return _try(lambda: __import__("psutil"))


def _winword_pids() -> set[int]:
    """当前所有 WINWORD.EXE 的 PID（基线：用户原本开着的 Word 不能当成自有进程）。"""
    psutil = _psutil()
    if psutil is None:
        return set()
    pids: set[int] = set()
    for proc in _try(lambda: list(psutil.process_iter(["pid", "name"])), []) or []:
        info = _try(lambda: proc.info, None) or {}
        if str(info.get("name") or "").upper() == "WINWORD.EXE" and int(info.get("pid") or 0) > 0:
            pids.add(int(info["pid"]))
    return pids


def _alive_pids(pids: Iterable[int]) -> set[int]:
    """在给定 PID 里筛出仍存活的（拿不到 psutil 时返回空集，宁可不动任何进程）。"""
    psutil = _psutil()
    if psutil is None:
        return set()
    return {int(pid) for pid in pids if _try(lambda: psutil.pid_exists(int(pid)), False)}


def _proc_identity(pid: int) -> tuple[float, str]:
    """返回 (创建时间, 进程名)；任一项取不到就返回 (0.0, "")，调用方据此放弃强杀。"""
    psutil = _psutil()
    if psutil is None:
        return 0.0, ""
    proc = _try(lambda: psutil.Process(int(pid)), None)
    if proc is None:
        return 0.0, ""
    created = _try(lambda: float(proc.create_time()), 0.0) or 0.0
    name = _try(lambda: str(proc.name()), "") or ""
    return created, name


class _WordSession:
    """一次 Word COM 会话：进入 CoInitialize + DispatchEx，退出时 Quit 并清理自有进程。"""

    def __init__(self) -> None:
        self.app: Any = None
        self.doc: Any = None
        self.path = ""
        self._baseline_pids: set[int] = set()
        self._own_pids: set[int] = set()
        self._started_at: float = 0.0
        self._com_ready = False
        self._locked = False

    def __enter__(self) -> "_WordSession":
        _COM_LOCK.acquire()
        self._locked = True
        try:
            self._start()
        except BaseException:
            self._shutdown()
            raise
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        try:
            self._shutdown()
        finally:
            if self._locked:
                self._locked = False
                _COM_LOCK.release()
        return False  # 不吞异常

    def _start(self) -> None:
        if sys.platform != "win32":
            raise WordUnavailableError("当前系统不是 Windows，无法使用 Word COM")
        if _COM_IMPORT_ERROR:
            raise WordUnavailableError("缺少 pywin32（win32com / pythoncom），无法通过 Word 处理文档：%s" % _COM_IMPORT_ERROR)
        try:
            pythoncom.CoInitialize()
            self._com_ready = True
        except Exception as exc:
            raise WordUnavailableError("初始化 COM 失败：%s" % _exc_text(exc)) from exc
        self._baseline_pids = _winword_pids()  # 先记录基线，之后只对自己新建的 PID 动手
        self._started_at = time.time()  # 强杀时的创建时间下界（自有进程必然晚于它）
        try:
            self.app = win32com.client.DispatchEx("Word.Application")  # DispatchEx 新起独立实例
        except Exception as exc:
            raise WordUnavailableError("启动 Word 失败（请确认本机已安装 Microsoft Word）：%s" % _exc_text(exc)) from exc
        _try(lambda: setattr(self.app, "Visible", False))
        _try(lambda: setattr(self.app, "DisplayAlerts", 0))  # wdAlertsNone
        self._resolve_own_pids()  # DispatchEx 前后差集才是自有进程的可靠来源

    def _shutdown(self) -> None:
        """关文档 -> 退 Word -> 等自有 PID 消失（超时只杀自有 PID）-> CoUninitialize。"""
        if self.doc is not None:
            _try(lambda: self.doc.Close(0))  # 位置参数 SaveChanges=0（wdDoNotSaveChanges）
            self.doc = None
        if self.app is not None:
            _try(lambda: self.app.Quit())
            self.app = None
        self._wait_own_pids()
        if self._com_ready:
            _try(pythoncom.CoUninitialize)
            self._com_ready = False

    def _resolve_own_pids(self) -> None:
        """DispatchEx 后轮询「当前 − 基线」差集作为自有 PID；取不到就安全退化（不强杀）。"""
        if _psutil() is None:  # 无 psutil 时 _winword_pids 恒空，直接短路，别白等
            return
        deadline = time.monotonic() + _OWN_PID_WAIT
        while True:
            fresh = _winword_pids() - self._baseline_pids
            if fresh:
                self._own_pids = fresh  # 整体赋值，避免后续掺入非差集元素
                logger.debug("自有 Word PID：%s（基线 %s）", sorted(fresh), sorted(self._baseline_pids))
                return
            if time.monotonic() >= deadline:
                logger.debug("未发现新增 WINWORD（基线 %s），退出时不强杀", sorted(self._baseline_pids))
                return
            time.sleep(_OWN_PID_POLL)

    def _wait_own_pids(self) -> None:
        pids = set(self._own_pids)
        if not pids:
            return
        # 先给 Quit 留时间自然退出（实测约 2~3 秒）
        deadline = time.monotonic() + _QUIT_TIMEOUT
        while time.monotonic() < deadline and _alive_pids(pids):
            time.sleep(_QUIT_POLL)
        survivors = _alive_pids(pids)
        if not survivors:
            return
        # 超时只强杀「自有差集内 + 创建时间不早于本会话 + 进程名 WINWORD.EXE」的进程
        lower_bound = self._started_at - _CREATE_TIME_TOLERANCE
        for pid in sorted(survivors):
            created, name = _proc_identity(pid)
            if not name.upper().endswith("WINWORD.EXE"):
                logger.debug("残留 PID %s 不是 WINWORD.EXE（%r），跳过", pid, name)
                continue
            if not created or created < lower_bound:
                logger.debug("残留 PID %s 创建时间 %s 早于本会话 %s，判定非自有，跳过", pid, created, self._started_at)
                continue
            self._terminate(pid)
        leftover = _alive_pids(pids)
        if leftover:
            logger.warning("Word 在 Quit 后仍未退出，残留 PID：%s", sorted(leftover))

    def _terminate(self, pid: int) -> bool:
        """强杀单个自有 PID；每步独立兜底，失败只记 debug。"""
        handle = _try(lambda: win32api.OpenProcess(win32con.PROCESS_TERMINATE, False, int(pid)))
        if handle is None:
            logger.debug("打开进程 %s 失败，放弃强杀", pid)
            return False
        try:
            win32api.TerminateProcess(handle, 1)
            logger.debug("已强制结束残留 Word 进程 %s", pid)
            return True
        except Exception:
            logger.debug("终止残留 Word 进程 %s 失败", pid, exc_info=True)
            return False
        finally:
            _try(lambda: win32api.CloseHandle(handle))

    def _remember_own_pid(self) -> None:
        """ActiveWindow.Hwnd 反查仅作补充校验；实测可能拿到已消失的 PID，绝不写入 _own_pids。"""
        pid = _try(lambda: int(win32process.GetWindowThreadProcessId(self.doc.ActiveWindow.Hwnd)[0]), 0)
        if not pid:
            logger.debug("ActiveWindow.Hwnd 反查 PID 失败，忽略")
            return
        psutil = _psutil()
        if psutil is not None and not _try(lambda: psutil.pid_exists(int(pid)), False):
            logger.debug("ActiveWindow 反查 PID %s 已不存在，忽略", pid)
            return
        if pid not in self._own_pids:
            logger.debug("ActiveWindow 反查 PID %s 不在自有差集 %s 中，忽略", pid, sorted(self._own_pids))
            return
        logger.debug("ActiveWindow 反查 PID %s 与自有差集一致", pid)

    def open(self, path: Any, read_only: bool = True) -> Any:
        """用位置参数打开文档；失败时检查 ``~$`` 锁文件给出可执行提示。"""
        if self.app is None:
            raise WordComError("Word 会话尚未建立")
        target = Path(path).expanduser()
        resolved = _try(lambda: str(target.resolve()), str(target))
        try:
            # 位置参数：FileName, ConfirmConversions, ReadOnly, AddToRecentFiles
            doc = self.app.Documents.Open(resolved, False, bool(read_only), False)
        except Exception as exc:
            lock_name = _find_lock_file(target)
            if lock_name:
                raise WordComError("文档可能正被 Word 打开（存在锁文件 %s），请先关闭 Word 后重试" % lock_name) from exc
            raise WordComError("打开 %s 失败：%s" % (target.name, _exc_text(exc))) from exc
        self.doc = doc
        self.path = resolved
        self._remember_own_pid()
        return doc


def _paragraph_at(doc: Any, index: int) -> Any:
    """按 1-based 序号取段落，越界给出清楚报错。"""
    count = int(doc.Paragraphs.Count)
    if index > count:
        raise WordComError("段落序号越界：文档当前只有 %d 段，收到 [p%d]" % (count, index))
    return doc.Paragraphs(index)


def _set_paragraph_text(doc: Any, paragraph: Any, text: str) -> None:
    """给段落赋值：排除段落标记，否则会与下一段合并。"""
    rng = paragraph.Range
    start, end = int(rng.Start), int(rng.End)
    doc.Range(start, end - 1 if end > start else start).Text = text


def _apply_style(paragraph: Any, style: Any) -> None:
    if not style:
        return
    try:
        paragraph.Style = style
    except Exception as exc:
        raise WordComError("设置段落样式「%s」失败：%s" % (style, _exc_text(exc))) from exc


def read_word(path: str, max_chars: int = DEFAULT_MAX_CHARS) -> str:
    """用 Word COM 只读打开，返回带 ``[pN]`` 段落序号的 Markdown 文本。"""
    target = _resolve_path(path)
    suffix = target.suffix.lower()
    if suffix not in WORD_EXTENSIONS:
        raise WordComError("read_word 只支持 %s，收到：%s" % ("/".join(WORD_EXTENSIONS), suffix or "无扩展名"))
    if not target.is_file():
        raise WordComError("文件不存在：%s" % target)
    limit = max_chars if isinstance(max_chars, int) and max_chars > 0 else DEFAULT_MAX_CHARS
    try:
        with _WordSession() as session:
            doc = session.open(target, read_only=True)
            lines: list[str] = [READ_NOTE, ""]
            for index in range(1, int(doc.Paragraphs.Count) + 1):
                paragraph = doc.Paragraphs(index)
                label = _heading_label(_try(lambda: str(paragraph.Style.NameLocal), "") or "")
                lines.append("[p%d] %s%s" % (index, _clean_text(paragraph.Range.Text) or "（空段）", label))
            lines = _render_tables(lines, doc)
            lines = _render_comments(lines, doc)
            text = "\n".join(lines)
    except WordComError:
        raise
    except Exception as exc:
        raise WordComError("读取 %s 失败：%s" % (target.name, _exc_text(exc))) from exc
    if len(text) > limit:
        text = text[:limit] + "\n\n（内容超长已截断：上限 %d 字符）" % limit
    return text


def _render_tables(lines: list[str], doc: Any) -> list[str]:
    """追加表格章节：``## 表格 N（R 行 × C 列）`` + markdown 表格。"""
    for t_index in range(1, int(_try(lambda: doc.Tables.Count, 0) or 0) + 1):
        table = doc.Tables(t_index)
        row_count = int(_try(lambda: table.Rows.Count, 0) or 0)
        col_count = int(_try(lambda: table.Columns.Count, 0) or 0)
        if not row_count or not col_count:
            continue
        rows = [[_clean_text(_try(lambda: table.Cell(r, c).Range.Text, "")) for c in range(1, col_count + 1)] for r in range(1, row_count + 1)]
        lines.extend(["", "## 表格 %d（%d 行 × %d 列）" % (t_index, row_count, col_count), "", _md_table(rows)])
    return lines


def _render_comments(lines: list[str], doc: Any) -> list[str]:
    """追加批注章节：``- 作者：X ｜ 锚定：[pN] 文本 ｜ 内容：Y``。"""
    comment_count = int(_try(lambda: doc.Comments.Count, 0) or 0)
    if comment_count:
        lines.extend(["", "## 批注"])
    for c_index in range(1, comment_count + 1):
        comment = doc.Comments(c_index)
        scope = _try(lambda: comment.Scope)
        anchor_no = int(_try(lambda: doc.Range(0, int(scope.Start)).Paragraphs.Count, 0) or 0)
        author = _clean_text(_try(lambda: comment.Author, "")) or "未知"
        anchor_text = _clean_text(_try(lambda: scope.Text, "")) if scope is not None else ""
        content = _clean_text(_try(lambda: comment.Range.Text, ""))
        lines.append("- 作者：%s ｜ 锚定：[p%d] %s ｜ 内容：%s" % (author, anchor_no if scope is not None else 0, anchor_text, content))
    return lines


def _validate_operations(operations: Any) -> list[dict]:
    """校验并规范化 operations，任何不合法项都抛中文 WordComError。"""

    def need_index(position: int, value: Any, field: str = "index") -> int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise WordComError("第 %d 项 %s 必须是整数" % (position, field))
        if value < 1:
            raise WordComError("第 %d 项 %s 必须 >= 1（Word 段落 / 表格从 1 开始计数）" % (position, field))
        return value

    def need_text(position: int, value: Any, field: str = "text") -> str:
        if not isinstance(value, str) or not value.strip():
            raise WordComError("第 %d 项 %s 必须是非空字符串" % (position, field))
        return value

    if not isinstance(operations, list) or not operations:
        raise WordComError("operations 必须是非空数组")
    validated: list[dict] = []
    for position, raw in enumerate(operations, start=1):
        if not isinstance(raw, dict):
            raise WordComError("第 %d 项 operation 必须是对象，收到 %s" % (position, type(raw).__name__))
        op = raw.get("op")
        if op not in _OP_TYPES:
            raise WordComError("第 %d 项 operation 的 op 不支持：%r（可选：%s）" % (position, op, "、".join(_ALL_OPS)))
        item = dict(raw, op=op)
        if op in _INDEX_OPS:
            item["index"] = need_index(position, raw.get("index"))
        if op in _TEXT_OPS:
            item["text"] = need_text(position, raw.get("text"))
        if op == "replace_text":
            item["find"] = need_text(position, raw.get("find"), field="find")
            replacement = raw.get("replace", "")
            if not isinstance(replacement, str):
                raise WordComError("第 %d 项 replace 必须是字符串" % position)
            item["replace"] = replacement
            if raw.get("scope_paragraph") is not None:
                item["scope_paragraph"] = need_index(position, raw.get("scope_paragraph"), field="scope_paragraph")
        if op == "append_table_row":
            cells = raw.get("cells")
            if not isinstance(cells, list) or not cells:
                raise WordComError("第 %d 项 cells 必须是非空数组" % position)
            if not all(isinstance(cell, str) for cell in cells):
                raise WordComError("第 %d 项 cells 必须全部是字符串" % position)
            item["cells"] = list(cells)
            item["table"] = need_index(position, raw.get("table", 1), field="table")
        style = raw.get("style")
        if style is not None and (not isinstance(style, str) or not style.strip()):
            raise WordComError("第 %d 项 style 必须是非空字符串" % position)
        validated.append(item)
    return validated


def _do_replace(doc: Any, item: dict, warnings: list[str]) -> str:
    """Find/Replace：只能用位置参数，未找到记 warning 不抛错。"""
    find, replacement = item["find"], item["replace"]
    replace_all = bool(item.get("all", True))
    scope_paragraph = item.get("scope_paragraph")
    if scope_paragraph is None:
        rng, where = doc.Content, "全文"
    else:
        rng, where = _paragraph_at(doc, scope_paragraph).Range, "第 %d 段" % scope_paragraph
    finder = rng.Find
    _try(finder.ClearFormatting)
    _try(finder.Replacement.ClearFormatting)
    # 位置参数：FindText, MatchCase, MatchWholeWord, MatchWildcards, MatchSoundsLike, MatchAllWordForms,
    # Forward, Wrap(=wdFindContinue), Format, ReplaceWith, Replace
    found = finder.Execute(find, bool(item.get("match_case", True)), bool(item.get("whole_word", False)), False, False, False, True, 1, False, replacement, 2 if replace_all else 1)
    if not found:
        warnings.append("未找到：%s（%s）" % (find, where))
        return "replace_text：未找到「%s」（%s）" % (find, where)
    return "replace_text：「%s」→「%s」（%s，%s）" % (find, replacement, where, "全部" if replace_all else "首个")


def _do_append_table_row(doc: Any, item: dict) -> str:
    """给表格追加一行：Rows.Add() 后对最后一个 Row 的 Cells 逐个赋值。"""
    table_index, cells = item.get("table", 1), item["cells"]
    table_count = int(_try(lambda: doc.Tables.Count, 0) or 0)
    if table_count < table_index:
        raise WordComError("文档中没有第 %d 个表格（共 %d 个）" % (table_index, table_count))
    table = doc.Tables(table_index)
    column_count = int(_try(lambda: table.Columns.Count, 0) or 0)
    if not column_count:
        raise WordComError("读取第 %d 个表格列数失败" % table_index)
    if len(cells) > column_count:
        raise WordComError("第 %d 个表格只有 %d 列，收到 %d 个单元格" % (table_index, column_count, len(cells)))
    try:
        table.Rows.Add()
        row = table.Rows(int(table.Rows.Count))
        for offset, value in enumerate(cells, start=1):
            row.Cells(offset).Range.Text = value
    except Exception as exc:
        raise WordComError("第 %d 个表格追加行失败：%s" % (table_index, _exc_text(exc))) from exc
    return "append_table_row：第 %d 个表格追加一行（写入 %d 列）" % (table_index, len(cells))


def _run_operation(doc: Any, item: dict, warnings: list[str]) -> str:
    """按数组顺序执行单条 operation，返回中文执行描述。"""
    op = item["op"]
    if op in _ADD_OPS:
        before = int(doc.Paragraphs.Count)
        if op == "append_paragraph":
            doc.Content.InsertParagraphAfter()  # 先加空段，再往最后一段写
            paragraph = doc.Paragraphs(doc.Paragraphs.Count)
        else:
            _paragraph_at(doc, item["index"]).Range.InsertParagraphBefore()
            paragraph = _paragraph_at(doc, item["index"])
        _set_paragraph_text(doc, paragraph, item["text"])
        _apply_style(paragraph, item.get("style"))
        after = int(doc.Paragraphs.Count)
        if op == "append_paragraph":
            return "append_paragraph：末尾追加一段（%d→%d 段）" % (before, after)
        return "insert_paragraph：在第 %d 段前插入（%d→%d 段）" % (item["index"], before, after)
    if op == "set_paragraph":
        index = item["index"]
        _set_paragraph_text(doc, _paragraph_at(doc, index), item["text"])
        return "set_paragraph：改写第 %d 段" % index
    if op == "delete_paragraph":
        index, count = item["index"], int(doc.Paragraphs.Count)
        if count <= 1:
            raise WordComError("文档只有 1 段，不允许删除段落（删除后 Word 无法保存）")
        _paragraph_at(doc, index).Range.Delete()
        return "delete_paragraph：删除第 %d 段（%d→%d 段）" % (index, count, int(doc.Paragraphs.Count))
    if op == "replace_text":
        return _do_replace(doc, item, warnings)
    if op == "add_comment":
        index, author = item["index"], str(item.get("author") or "星瑶")
        paragraph = _paragraph_at(doc, index)
        try:
            comment = doc.Comments.Add(Range=paragraph.Range, Text=item["text"])
        except Exception as exc:
            raise WordComError("在第 %d 段添加批注失败：%s" % (index, _exc_text(exc))) from exc
        # Comments.Add 不接受 Author 参数，只能建完再赋值（也不能动 app.UserName）
        _try(lambda: setattr(comment, "Author", author))
        _try(lambda: setattr(comment, "Initial", "XY"))
        return "add_comment：在第 %d 段添加批注（作者 %s）" % (index, author)
    return _do_append_table_row(doc, item)


def _make_backup(path: Path) -> Path:
    """同目录复制备份（shutil.copy2 保留字节与时间戳），重名追加 -2、-3 序号。"""
    base = "%s.星瑶备份-%s" % (path.stem, datetime.now().strftime("%Y%m%d-%H%M%S"))
    for n in range(1, 100):
        candidate = path.with_name(base + (path.suffix if n == 1 else "-%d%s" % (n, path.suffix)))
        if not candidate.exists():
            shutil.copy2(path, candidate)
            return candidate
    raise WordComError("备份文件重名过多，已放弃修改：%s" % path.name)


def _verify_saved(target: Path, expected: int) -> tuple[bool, int]:
    """新开只读会话重开文档读 Paragraphs.Count，与保存前最后一次实际统计值比对。

    不能用 before + append + insert − delete 推算预期值：Paragraphs.Count 含表格单元格段落，
    append_table_row 会改变总段数，推算值会系统性误报。
    """
    with _WordSession() as session:
        actual = int(session.open(target, read_only=True).Paragraphs.Count)
    return actual == expected, actual


def edit_word(path: str, operations: Sequence[dict], *, backup: bool = True, verify: bool = True) -> dict:
    """按顺序批量修改 Word 文档并保存，返回结果摘要 dict。"""
    target = _resolve_path(path)
    suffix = target.suffix.lower()
    if suffix not in WORD_EXTENSIONS:
        raise WordComError("edit_word 只支持 %s，收到：%s" % ("/".join(WORD_EXTENSIONS), suffix or "无扩展名"))
    if not target.is_file():
        raise WordComError("文件不存在：%s" % target)
    ops = _validate_operations(operations)
    size_before = int(_try(lambda: target.stat().st_size, 0) or 0)
    encrypted_before = is_transparently_encrypted(target)
    backup_path = ""
    if backup:
        try:
            backup_path = str(_make_backup(target))
        except WordComError:
            raise
        except Exception as exc:
            raise WordComError("创建备份失败：%s" % _exc_text(exc)) from exc

    warnings: list[str] = []
    executed: list[str] = []
    paragraphs_before = paragraphs_after = 0
    try:
        with _WordSession() as session:
            doc = session.open(target, read_only=False)
            paragraphs_before = int(doc.Paragraphs.Count)
            for item in ops:
                executed.append(_run_operation(doc, item, warnings))
            paragraphs_after = int(doc.Paragraphs.Count)
            try:
                doc.Save()
            except Exception as exc:
                raise WordComError("保存 %s 失败：%s" % (target.name, _exc_text(exc))) from exc
    except WordComError:
        raise  # 会话 __exit__ 已负责关文档、退 Word、清自有进程
    except Exception as exc:
        raise WordComError("修改 %s 失败：%s" % (target.name, _exc_text(exc))) from exc

    size_after = int(_try(lambda: target.stat().st_size, 0) or 0)
    encrypted_after = is_transparently_encrypted(target)
    if encrypted_before and not encrypted_after:
        warnings.append("⚠ 原文为密文，保存后变成明文头：加密保护可能已被破坏，请立即用备份核对")
    elif not encrypted_before and encrypted_after:
        warnings.append("⚠ 原文为明文，保存后变成密文头：本机加密驱动已接管该文件")

    verified, verify_paragraphs = False, 0
    if verify:
        try:
            # 预期值取保存前最后一次实际统计的段数（Paragraphs.Count 含表格单元格段落，
            # 用 append/insert/delete 计数推算会被表格改动带偏）
            verified, verify_paragraphs = _verify_saved(target, paragraphs_after)
            if not verified:
                warnings.append("⚠ 段落数校验不一致：保存前 %d 段，重新打开后实际 %d 段" % (paragraphs_after, verify_paragraphs))
        except Exception as exc:
            warnings.append("⚠ 重新打开校验失败：%s" % _exc_text(exc))

    return {
        "path": str(target),
        "operations": executed,
        "paragraphs_before": paragraphs_before,
        "paragraphs_after": paragraphs_after,
        "size_before": size_before,
        "size_after": size_after,
        "encrypted_before": encrypted_before,
        "encrypted_after": encrypted_after,
        "backup_path": backup_path,
        "warnings": warnings,
        "verified": verified,
        "verify_paragraphs": verify_paragraphs,
    }

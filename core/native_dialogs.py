from __future__ import annotations

import ctypes
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
from typing import Any, Callable, Dict, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

_DIALOG_LOCK = threading.Lock()
_ACTIVE_OWNER_HWND: int = 0

_VALID_DIALOG_KINDS = ("folder", "open", "save")
_FILE_TYPE_RE = re.compile(r"^(.*?)\s*\(([^()]+)\)\s*$")

# COM / Win32 constants
_COINIT_APARTMENTTHREADED = 0x2
_COINIT_DISABLE_OLE1DDE = 0x4
_CLSCTX_INPROC_SERVER = 0x1
_SIGDN_FILESYSPATH = 0x80058000
_HRESULT_CANCELLED = 0x800704C7

# FILEOPENDIALOGOPTIONS
_FOS_OVERWRITEPROMPT = 0x00000002
_FOS_PICKFOLDERS = 0x00000020
_FOS_FORCEFILESYSTEM = 0x00000040
_FOS_PATHMUSTEXIST = 0x00000800
_FOS_FILEMUSTEXIST = 0x00001000
_FOS_ALLOWMULTISELECT = 0x00000200

# Window styles for invisible topmost owner
_WS_POPUP = 0x80000000
_WS_EX_TOPMOST = 0x00000008
_WS_EX_TOOLWINDOW = 0x00000080

# COM vtable indices
_VT_IUNKNOWN_RELEASE = 2
_VT_IMODALWINDOW_SHOW = 3
_VT_IFILEDIALOG_SETFILETYPES = 4
_VT_IFILEDIALOG_SETOPTIONS = 9
_VT_IFILEDIALOG_GETOPTIONS = 10
_VT_IFILEDIALOG_SETFOLDER = 12
_VT_IFILEDIALOG_SETFILENAME = 15
_VT_IFILEDIALOG_SETTITLE = 17
_VT_IFILEDIALOG_GETRESULT = 20
_VT_IFILEDIALOG_SETDEFAULTEXTENSION = 22
_VT_IFILEOPENDIALOG_GETRESULTS = 27
_VT_ISHELLITEM_GETDISPLAYNAME = 5
_VT_ISHELLITEMARRAY_GETCOUNT = 7
_VT_ISHELLITEMARRAY_GETITEMAT = 8

_CLSID_FILE_OPEN_DIALOG_STR = "{DC1C5A9C-E88A-4dde-A5A1-60F82A20AEF7}"
_IID_IFILE_OPEN_DIALOG_STR = "{d57c7288-d4ad-4768-be02-9d969532d960}"
_CLSID_FILE_SAVE_DIALOG_STR = "{C0B4E2F3-BA21-4773-8DBA-335EC946EB8B}"
_IID_IFILE_SAVE_DIALOG_STR = "{84bccd23-5fde-4cdb-aea4-af64b83d78ab}"
_IID_ISHELL_ITEM_STR = "{43826d1e-e718-42ee-bc55-a1e261c37bfe}"


def parse_file_types(file_types: Optional[Sequence[str]]) -> list[tuple[str, str]]:
    """Parse pywebview-style file filter strings into (label, spec) tuples."""
    parsed: list[tuple[str, str]] = []
    for raw in file_types or ():
        if not isinstance(raw, str):
            continue
        item = raw.strip()
        if not item:
            continue
        match = _FILE_TYPE_RE.match(item)
        if match:
            desc = match.group(1).strip()
            spec = ";".join(part.strip() for part in match.group(2).split(";") if part.strip())
            if spec:
                label = f"{desc} ({spec})" if desc else spec
                parsed.append((label, spec))
                continue
        if "*" in item:
            spec = ";".join(part.strip() for part in item.split(";") if part.strip())
            if spec:
                parsed.append((spec, spec))
    if not parsed:
        parsed.append(("所有文件 (*.*)", "*.*"))
    return parsed


def extract_default_extension(
    save_filename: str = "",
    file_types: Optional[Sequence[str]] = None,
) -> str:
    """Extract default extension (without leading dot) from filename or filters."""
    name = os.path.basename(str(save_filename or "").strip())
    if name:
        _, ext = os.path.splitext(name)
        clean = ext.lstrip(".").strip()
        if clean:
            return clean
    for _label, spec in parse_file_types(file_types):
        for pattern in spec.split(";"):
            pat = pattern.strip()
            if not pat or pat in ("*", "*.*"):
                continue
            if pat.startswith("*."):
                ext = pat[2:].strip()
                if ext and "*" not in ext and "?" not in ext:
                    return ext
            elif "." in pat:
                ext = pat.rsplit(".", 1)[-1].strip()
                if ext and "*" not in ext and "?" not in ext:
                    return ext
    return ""


def _focus_active_dialog_win32(owner_hwnd: int) -> None:
    if sys.platform != "win32" or not owner_hwnd:
        return
    try:
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        user32.GetLastActivePopup.argtypes = [wintypes.HWND]
        user32.GetLastActivePopup.restype = wintypes.HWND
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.SetForegroundWindow.restype = wintypes.BOOL
        target = user32.GetLastActivePopup(wintypes.HWND(owner_hwnd)) or owner_hwnd
        user32.SetForegroundWindow(wintypes.HWND(target))
    except Exception:
        pass


if sys.platform == "win32":
    from ctypes import wintypes

    class _GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", wintypes.DWORD),
            ("Data2", wintypes.WORD),
            ("Data3", wintypes.WORD),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    class _COMDLG_FILTERSPEC(ctypes.Structure):
        _fields_ = [
            ("pszName", wintypes.LPCWSTR),
            ("pszSpec", wintypes.LPCWSTR),
        ]

    def _configure_win32_apis():
        ole32 = ctypes.windll.ole32
        shell32 = ctypes.windll.shell32
        user32 = ctypes.windll.user32

        ole32.CoInitializeEx.argtypes = [wintypes.LPVOID, wintypes.DWORD]
        ole32.CoInitializeEx.restype = ctypes.c_long
        ole32.CoUninitialize.argtypes = []
        ole32.CoUninitialize.restype = None
        ole32.CLSIDFromString.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(_GUID)]
        ole32.CLSIDFromString.restype = ctypes.c_long
        ole32.CoCreateInstance.argtypes = [
            ctypes.POINTER(_GUID),
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(_GUID),
            ctypes.POINTER(ctypes.c_void_p),
        ]
        ole32.CoCreateInstance.restype = ctypes.c_long
        ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
        ole32.CoTaskMemFree.restype = None

        shell32.SHCreateItemFromParsingName.argtypes = [
            wintypes.LPCWSTR,
            ctypes.c_void_p,
            ctypes.POINTER(_GUID),
            ctypes.POINTER(ctypes.c_void_p),
        ]
        shell32.SHCreateItemFromParsingName.restype = ctypes.c_long

        user32.CreateWindowExW.argtypes = [
            wintypes.DWORD,
            wintypes.LPCWSTR,
            wintypes.LPCWSTR,
            wintypes.DWORD,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.HWND,
            wintypes.HMENU,
            wintypes.HINSTANCE,
            wintypes.LPVOID,
        ]
        user32.CreateWindowExW.restype = wintypes.HWND
        user32.DestroyWindow.argtypes = [wintypes.HWND]
        user32.DestroyWindow.restype = wintypes.BOOL
        user32.GetForegroundWindow.argtypes = []
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        user32.GetWindowRect.restype = wintypes.BOOL
        user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
        user32.GetCursorPos.restype = wintypes.BOOL
        user32.GetLastActivePopup.argtypes = [wintypes.HWND]
        user32.GetLastActivePopup.restype = wintypes.HWND
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.SetForegroundWindow.restype = wintypes.BOOL

        return ole32, shell32, user32

    def _guid_from_string(ole32, text: str) -> _GUID:
        guid = _GUID()
        hr = ole32.CLSIDFromString(text, ctypes.byref(guid))
        if hr < 0:
            raise OSError(f"CLSIDFromString failed for {text}: 0x{hr & 0xFFFFFFFF:08X}")
        return guid

    def _com_vcall(ptr: ctypes.c_void_p, index: int, restype, argtypes, *args):
        vtable = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        fn_type = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
        return fn_type(vtable[index])(ptr, *args)

    def _com_release(ptr: Optional[ctypes.c_void_p]) -> None:
        if ptr and getattr(ptr, "value", None):
            try:
                _com_vcall(ptr, _VT_IUNKNOWN_RELEASE, wintypes.ULONG, [])
            except Exception:
                pass

    def _check_hr(hr: int, op: str) -> None:
        if hr < 0:
            raise OSError(f"{op} failed: 0x{hr & 0xFFFFFFFF:08X}")

    def _shell_item_to_path(ole32, item_ptr: ctypes.c_void_p) -> str:
        raw_ptr = ctypes.c_void_p()
        hr = _com_vcall(
            item_ptr,
            _VT_ISHELLITEM_GETDISPLAYNAME,
            ctypes.c_long,
            [wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)],
            _SIGDN_FILESYSPATH,
            ctypes.byref(raw_ptr),
        )
        _check_hr(hr, "IShellItem::GetDisplayName")
        try:
            return ctypes.wstring_at(raw_ptr.value) if raw_ptr.value else ""
        finally:
            if raw_ptr.value:
                ole32.CoTaskMemFree(raw_ptr)

    def _owner_anchor_pos(user32) -> tuple[int, int]:
        try:
            fg = user32.GetForegroundWindow()
            if fg:
                rect = wintypes.RECT()
                if user32.GetWindowRect(fg, ctypes.byref(rect)):
                    x = (rect.left + rect.right) // 2
                    y = (rect.top + rect.bottom) // 2
                    return int(x), int(y)
        except Exception:
            pass
        try:
            pt = wintypes.POINT()
            if user32.GetCursorPos(ctypes.byref(pt)):
                return int(pt.x), int(pt.y)
        except Exception:
            pass
        return 0, 0

    def _create_temp_owner_window(user32) -> int:
        x, y = _owner_anchor_pos(user32)
        hwnd = user32.CreateWindowExW(
            _WS_EX_TOPMOST | _WS_EX_TOOLWINDOW,
            "STATIC",
            "",
            _WS_POPUP,
            x,
            y,
            1,
            1,
            None,
            None,
            None,
            None,
        )
        return int(hwnd) if hwnd else 0

    def _build_configured_com_dialog(
        ole32,
        shell32,
        *,
        kind: str,
        directory: str = "",
        allow_multiple: bool = False,
        save_filename: str = "",
        file_types: Sequence[str] = (),
        title: str = "",
    ) -> tuple[ctypes.c_void_p, Optional[object]]:
        if kind == "save":
            clsid = _guid_from_string(ole32, _CLSID_FILE_SAVE_DIALOG_STR)
            iid = _guid_from_string(ole32, _IID_IFILE_SAVE_DIALOG_STR)
        else:
            clsid = _guid_from_string(ole32, _CLSID_FILE_OPEN_DIALOG_STR)
            iid = _guid_from_string(ole32, _IID_IFILE_OPEN_DIALOG_STR)

        dlg = ctypes.c_void_p()
        hr = ole32.CoCreateInstance(
            ctypes.byref(clsid),
            None,
            _CLSCTX_INPROC_SERVER,
            ctypes.byref(iid),
            ctypes.byref(dlg),
        )
        _check_hr(hr, "CoCreateInstance")
        keepalive = None
        try:
            opts = wintypes.DWORD()
            _check_hr(
                _com_vcall(
                    dlg,
                    _VT_IFILEDIALOG_GETOPTIONS,
                    ctypes.c_long,
                    [ctypes.POINTER(wintypes.DWORD)],
                    ctypes.byref(opts),
                ),
                "IFileDialog::GetOptions",
            )
            new_opts = opts.value | _FOS_FORCEFILESYSTEM
            if kind == "folder":
                new_opts |= _FOS_PICKFOLDERS | _FOS_PATHMUSTEXIST
                if allow_multiple:
                    new_opts |= _FOS_ALLOWMULTISELECT
            elif kind == "open":
                new_opts |= _FOS_FILEMUSTEXIST
                if allow_multiple:
                    new_opts |= _FOS_ALLOWMULTISELECT
            else:
                new_opts |= _FOS_OVERWRITEPROMPT | _FOS_PATHMUSTEXIST

            _check_hr(
                _com_vcall(
                    dlg,
                    _VT_IFILEDIALOG_SETOPTIONS,
                    ctypes.c_long,
                    [wintypes.DWORD],
                    wintypes.DWORD(new_opts),
                ),
                "IFileDialog::SetOptions",
            )

            # CRITICAL: Never call SetFileTypes when FOS_PICKFOLDERS is set (Windows returns E_UNEXPECTED).
            if kind != "folder":
                filters = parse_file_types(file_types)
                specs = (_COMDLG_FILTERSPEC * len(filters))(
                    *(_COMDLG_FILTERSPEC(label, spec) for label, spec in filters)
                )
                keepalive = specs
                _check_hr(
                    _com_vcall(
                        dlg,
                        _VT_IFILEDIALOG_SETFILETYPES,
                        ctypes.c_long,
                        [wintypes.UINT, ctypes.POINTER(_COMDLG_FILTERSPEC)],
                        wintypes.UINT(len(filters)),
                        specs,
                    ),
                    "IFileDialog::SetFileTypes",
                )

            if kind == "save":
                clean_name = os.path.basename(str(save_filename or "").strip())
                if clean_name:
                    _check_hr(
                        _com_vcall(
                            dlg,
                            _VT_IFILEDIALOG_SETFILENAME,
                            ctypes.c_long,
                            [wintypes.LPCWSTR],
                            clean_name,
                        ),
                        "IFileDialog::SetFileName",
                    )
                default_ext = extract_default_extension(clean_name, file_types)
                if default_ext:
                    _check_hr(
                        _com_vcall(
                            dlg,
                            _VT_IFILEDIALOG_SETDEFAULTEXTENSION,
                            ctypes.c_long,
                            [wintypes.LPCWSTR],
                            default_ext,
                        ),
                        "IFileDialog::SetDefaultExtension",
                    )

            clean_title = str(title or "").strip()
            if clean_title:
                _check_hr(
                    _com_vcall(
                        dlg,
                        _VT_IFILEDIALOG_SETTITLE,
                        ctypes.c_long,
                        [wintypes.LPCWSTR],
                        clean_title,
                    ),
                    "IFileDialog::SetTitle",
                )

            clean_dir = str(directory or "").strip()
            if clean_dir and os.path.isdir(clean_dir):
                iid_shell = _guid_from_string(ole32, _IID_ISHELL_ITEM_STR)
                folder_item = ctypes.c_void_p()
                hr_dir = shell32.SHCreateItemFromParsingName(
                    os.path.abspath(clean_dir),
                    None,
                    ctypes.byref(iid_shell),
                    ctypes.byref(folder_item),
                )
                if hr_dir >= 0 and folder_item.value:
                    try:
                        _check_hr(
                            _com_vcall(
                                dlg,
                                _VT_IFILEDIALOG_SETFOLDER,
                                ctypes.c_long,
                                [ctypes.c_void_p],
                                folder_item,
                            ),
                            "IFileDialog::SetFolder",
                        )
                    finally:
                        _com_release(folder_item)
            return dlg, keepalive
        except Exception:
            _com_release(dlg)
            raise

    def _run_windows_dialog_in_sta(
        *,
        kind: str,
        directory: str = "",
        allow_multiple: bool = False,
        save_filename: str = "",
        file_types: Sequence[str] = (),
        title: str = "",
    ) -> Optional[Tuple[str, ...]]:
        global _ACTIVE_OWNER_HWND
        ole32, shell32, user32 = _configure_win32_apis()
        hr_init = ole32.CoInitializeEx(
            None, _COINIT_APARTMENTTHREADED | _COINIT_DISABLE_OLE1DDE
        )
        co_initialized = hr_init in (0, 1)
        if not co_initialized:
            raise OSError(f"CoInitializeEx failed: 0x{hr_init & 0xFFFFFFFF:08X}")

        owner_hwnd = 0
        dlg = None
        _keepalive = None
        try:
            owner_hwnd = _create_temp_owner_window(user32)
            _ACTIVE_OWNER_HWND = owner_hwnd
            dlg, _keepalive = _build_configured_com_dialog(
                ole32,
                shell32,
                kind=kind,
                directory=directory,
                allow_multiple=allow_multiple,
                save_filename=save_filename,
                file_types=file_types,
                title=title,
            )
            hr_show = _com_vcall(
                dlg,
                _VT_IMODALWINDOW_SHOW,
                ctypes.c_long,
                [wintypes.HWND],
                wintypes.HWND(owner_hwnd) if owner_hwnd else None,
            )
            if (hr_show & 0xFFFFFFFF) == _HRESULT_CANCELLED:
                return None
            if hr_show < 0:
                raise OSError(f"原生文件对话框调用失败: 0x{hr_show & 0xFFFFFFFF:08X}")

            if kind == "save":
                item = ctypes.c_void_p()
                _check_hr(
                    _com_vcall(
                        dlg,
                        _VT_IFILEDIALOG_GETRESULT,
                        ctypes.c_long,
                        [ctypes.POINTER(ctypes.c_void_p)],
                        ctypes.byref(item),
                    ),
                    "IFileDialog::GetResult",
                )
                try:
                    path = _shell_item_to_path(ole32, item)
                finally:
                    _com_release(item)
                return (path,) if path else None

            results = ctypes.c_void_p()
            _check_hr(
                _com_vcall(
                    dlg,
                    _VT_IFILEOPENDIALOG_GETRESULTS,
                    ctypes.c_long,
                    [ctypes.POINTER(ctypes.c_void_p)],
                    ctypes.byref(results),
                ),
                "IFileOpenDialog::GetResults",
            )
            paths: list[str] = []
            try:
                count = wintypes.DWORD()
                _check_hr(
                    _com_vcall(
                        results,
                        _VT_ISHELLITEMARRAY_GETCOUNT,
                        ctypes.c_long,
                        [ctypes.POINTER(wintypes.DWORD)],
                        ctypes.byref(count),
                    ),
                    "IShellItemArray::GetCount",
                )
                for idx in range(int(count.value)):
                    item = ctypes.c_void_p()
                    _check_hr(
                        _com_vcall(
                            results,
                            _VT_ISHELLITEMARRAY_GETITEMAT,
                            ctypes.c_long,
                            [wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)],
                            wintypes.DWORD(idx),
                            ctypes.byref(item),
                        ),
                        "IShellItemArray::GetItemAt",
                    )
                    try:
                        p = _shell_item_to_path(ole32, item)
                        if p:
                            paths.append(p)
                    finally:
                        _com_release(item)
            finally:
                _com_release(results)
            return tuple(paths) if paths else None
        finally:
            _com_release(dlg)
            _ACTIVE_OWNER_HWND = 0
            if owner_hwnd:
                try:
                    user32.DestroyWindow(wintypes.HWND(owner_hwnd))
                except Exception:
                    pass
            if co_initialized:
                ole32.CoUninitialize()

    def _run_windows_dialog(
        *,
        kind: str,
        directory: str = "",
        allow_multiple: bool = False,
        save_filename: str = "",
        file_types: Sequence[str] = (),
        title: str = "",
    ) -> Optional[Tuple[str, ...]]:
        box: Dict[str, Any] = {"result": None, "error": None}

        def _worker() -> None:
            try:
                box["result"] = _run_windows_dialog_in_sta(
                    kind=kind,
                    directory=directory,
                    allow_multiple=allow_multiple,
                    save_filename=save_filename,
                    file_types=file_types,
                    title=title,
                )
            except BaseException as exc:
                box["error"] = exc

        thread = threading.Thread(
            target=_worker,
            daemon=True,
            name="ycode-native-dialog",
        )
        thread.start()
        thread.join()
        if box["error"] is not None:
            raise box["error"]
        return box["result"]

    def _probe_windows_com_dialog_setup(
        kind: str,
        directory: str = "",
        file_types: Sequence[str] = (),
        save_filename: str = "",
    ) -> bool:
        """Non-interactive test probe: run full COM dialog setup & cleanup without Show()."""
        if kind not in _VALID_DIALOG_KINDS:
            raise ValueError(f"Unsupported dialog kind: {kind!r}")
        box: Dict[str, Any] = {"ok": False, "error": None}

        def _worker() -> None:
            ole32, shell32, _user32 = _configure_win32_apis()
            hr_init = ole32.CoInitializeEx(
                None, _COINIT_APARTMENTTHREADED | _COINIT_DISABLE_OLE1DDE
            )
            co_initialized = hr_init in (0, 1)
            if not co_initialized:
                box["error"] = OSError(f"CoInitializeEx failed: 0x{hr_init & 0xFFFFFFFF:08X}")
                return
            dlg = None
            try:
                dlg, _keepalive = _build_configured_com_dialog(
                    ole32,
                    shell32,
                    kind=kind,
                    directory=directory,
                    allow_multiple=(kind == "open"),
                    save_filename=save_filename,
                    file_types=file_types,
                    title="Probe",
                )
                box["ok"] = bool(dlg and dlg.value)
            except BaseException as exc:
                box["error"] = exc
            finally:
                _com_release(dlg)
                ole32.CoUninitialize()

        thread = threading.Thread(
            target=_worker,
            daemon=True,
            name="ycode-native-dialog-probe",
        )
        thread.start()
        thread.join()
        if box["error"] is not None:
            raise box["error"]
        return bool(box["ok"])
else:

    def _run_windows_dialog(**_kwargs) -> Optional[Tuple[str, ...]]:
        raise RuntimeError("Windows dialog backend is only available on win32")

    def _probe_windows_com_dialog_setup(
        kind: str,
        directory: str = "",
        file_types: Sequence[str] = (),
        save_filename: str = "",
    ) -> bool:
        return False


def _run_macos_dialog(
    *,
    kind: str,
    directory: str = "",
    allow_multiple: bool = False,
    save_filename: str = "",
    title: str = "",
) -> Optional[Tuple[str, ...]]:
    prompt = title or ("选择文件夹" if kind == "folder" else "选择文件")
    loc_clause = ""
    clean_dir = str(directory or "").strip()
    if clean_dir and os.path.isdir(clean_dir):
        escaped_dir = clean_dir.replace("\\", "\\\\").replace('"', '\\"')
        loc_clause = f' default location POSIX file "{escaped_dir}"'
    escaped_prompt = prompt.replace("\\", "\\\\").replace('"', '\\"')
    if kind == "folder":
        script = (
            f'set chosen to choose folder with prompt "{escaped_prompt}"{loc_clause}\n'
            'return POSIX path of chosen'
        )
    elif kind == "save":
        default_name = os.path.basename(str(save_filename or "").strip())
        name_clause = ""
        if default_name:
            escaped_name = default_name.replace("\\", "\\\\").replace('"', '\\"')
            name_clause = f' default name "{escaped_name}"'
        script = (
            f'set chosen to choose file name with prompt "{escaped_prompt}"{loc_clause}{name_clause}\n'
            'return POSIX path of chosen'
        )
    else:
        multi_clause = " with multiple selections allowed" if allow_multiple else ""
        script = (
            f'set chosen to choose file with prompt "{escaped_prompt}"{loc_clause}{multi_clause}\n'
            'if class of chosen is list then\n'
            '  set out to ""\n'
            '  repeat with f in chosen\n'
            '    set out to out & POSIX path of f & linefeed\n'
            '  end repeat\n'
            '  return out\n'
            'else\n'
            '  return POSIX path of chosen\n'
            'end if'
        )
    proc = subprocess.run(
        ["osascript", "-e", script],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return None
    lines = [line.strip() for line in (proc.stdout or "").splitlines() if line.strip()]
    return tuple(lines) if lines else None


def _run_linux_dialog(
    *,
    kind: str,
    directory: str = "",
    allow_multiple: bool = False,
    save_filename: str = "",
    file_types: Sequence[str] = (),
    title: str = "",
) -> Optional[Tuple[str, ...]]:
    clean_dir = str(directory or "").strip()
    if shutil.which("zenity"):
        cmd = ["zenity", "--file-selection"]
        if title:
            cmd.extend(["--title", title])
        if kind == "folder":
            cmd.append("--directory")
        elif kind == "save":
            cmd.extend(["--save", "--confirm-overwrite"])
        if allow_multiple and kind != "save":
            cmd.append("--multiple")
        start_path = clean_dir if (clean_dir and os.path.isdir(clean_dir)) else ""
        if kind == "save" and save_filename:
            base = os.path.basename(save_filename)
            start_path = os.path.join(start_path, base) if start_path else base
        if start_path:
            cmd.extend(["--filename", start_path])
        if kind != "folder" and file_types:
            for label, spec in parse_file_types(file_types):
                patterns = " ".join(part.strip() for part in spec.split(";") if part.strip())
                if patterns:
                    cmd.extend(["--file-filter", f"{label} | {patterns}"])
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            return None
        raw = (proc.stdout or "").strip()
        if not raw:
            return None
        parts = [p for p in raw.split("|") if p] if allow_multiple else [raw]
        return tuple(parts) if parts else None

    if shutil.which("kdialog"):
        start_dir = clean_dir if (clean_dir and os.path.isdir(clean_dir)) else os.getcwd()
        if kind == "folder":
            cmd = ["kdialog", "--getexistingdirectory", start_dir]
        elif kind == "save":
            target = (
                os.path.join(start_dir, os.path.basename(save_filename))
                if save_filename
                else start_dir
            )
            cmd = ["kdialog", "--getsavefilename", target]
        else:
            cmd = ["kdialog", "--getopenfilename", start_dir]
            if allow_multiple:
                cmd.extend(["--multiple", "--separate-output"])
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            return None
        lines = [line.strip() for line in (proc.stdout or "").splitlines() if line.strip()]
        return tuple(lines) if lines else None

    return _run_tkinter_dialog(
        kind=kind,
        directory=directory,
        allow_multiple=allow_multiple,
        save_filename=save_filename,
        file_types=file_types,
        title=title,
    )


def _run_tkinter_dialog(
    *,
    kind: str,
    directory: str = "",
    allow_multiple: bool = False,
    save_filename: str = "",
    file_types: Sequence[str] = (),
    title: str = "",
) -> Optional[Tuple[str, ...]]:
    import tkinter as tk
    from tkinter import filedialog

    root = tk.Tk()
    root.withdraw()
    try:
        root.attributes("-topmost", True)
    except Exception:
        pass
    try:
        kwargs: Dict[str, Any] = {}
        if directory and os.path.isdir(directory):
            kwargs["initialdir"] = directory
        if title:
            kwargs["title"] = title
        if kind == "folder":
            chosen = filedialog.askdirectory(**kwargs)
            return (chosen,) if chosen else None

        tk_types = [
            (label, " ".join(part.strip() for part in spec.split(";") if part.strip()))
            for label, spec in parse_file_types(file_types)
        ]
        if tk_types:
            kwargs["filetypes"] = tk_types
        if kind == "save":
            if save_filename:
                kwargs["initialfile"] = os.path.basename(save_filename)
            default_ext = extract_default_extension(save_filename, file_types)
            if default_ext:
                kwargs["defaultextension"] = f".{default_ext}"
            chosen = filedialog.asksaveasfilename(**kwargs)
            return (chosen,) if chosen else None

        if allow_multiple:
            chosen = filedialog.askopenfilenames(**kwargs)
            return tuple(chosen) if chosen else None
        chosen = filedialog.askopenfilename(**kwargs)
        return (chosen,) if chosen else None
    finally:
        try:
            root.destroy()
        except Exception:
            pass


def _run_non_windows_dialog(
    *,
    kind: str,
    directory: str = "",
    allow_multiple: bool = False,
    save_filename: str = "",
    file_types: Sequence[str] = (),
    title: str = "",
) -> Optional[Tuple[str, ...]]:
    if sys.platform == "darwin":
        return _run_macos_dialog(
            kind=kind,
            directory=directory,
            allow_multiple=allow_multiple,
            save_filename=save_filename,
            title=title,
        )
    return _run_linux_dialog(
        kind=kind,
        directory=directory,
        allow_multiple=allow_multiple,
        save_filename=save_filename,
        file_types=file_types,
        title=title,
    )


def open_native_file_dialog(
    kind: str,
    *,
    directory: str = "",
    allow_multiple: bool = False,
    save_filename: str = "",
    file_types: Sequence[str] = (),
    title: str = "",
) -> Optional[Tuple[str, ...]]:
    """Open a native OS file/folder dialog without requiring a pywebview window."""
    if kind not in _VALID_DIALOG_KINDS:
        raise ValueError(f"Unsupported dialog kind: {kind!r}")

    if not _DIALOG_LOCK.acquire(blocking=False):
        _focus_active_dialog_win32(_ACTIVE_OWNER_HWND)
        return None

    try:
        runner: Callable[..., Optional[Tuple[str, ...]]] = (
            _run_windows_dialog if sys.platform == "win32" else _run_non_windows_dialog
        )
        return runner(
            kind=kind,
            directory=directory,
            allow_multiple=allow_multiple,
            save_filename=save_filename,
            file_types=file_types,
            title=title,
        )
    finally:
        _DIALOG_LOCK.release()

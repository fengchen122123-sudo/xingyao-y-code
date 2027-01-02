"""按需下载插件：可下载清单、下载、校验、安装、卸载与状态。

与 core/components.py 同一套 Release 资产机制：插件包（zip）与安装包挂在同一个
Release 下，发布说明里带 ``<资产名>.zip  SHA256=<hex>`` 校验行。下载后安装到
用户级插件目录 ``~/.xingyaocode/plugins/<name>/``，随后热重载插件注册表。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import threading
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path

import config

logger = logging.getLogger("ycode.plugin_catalog")

_CHUNK_SIZE = 256 * 1024
_DOWNLOAD_PERCENT_MAX = 90
_EXTRACT_PERCENT = 95
_HTTP_TIMEOUT = 60.0
_USER_AGENT = "ycode-plugin-catalog/1.0 (Windows)"
_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:")


@dataclass(frozen=True)
class DownloadablePlugin:
    name: str
    display_name: str
    description: str
    asset_hint: str
    env_url_var: str
    required_files: tuple[str, ...] = ("plugin.json", "plugin.py")
    size_hint_mb: int = 0


#: 可下载插件清单：不进安装包，用户在「设置 → 高级 → 插件设置」按需下载。
DOWNLOADABLE_PLUGINS: dict[str, DownloadablePlugin] = {
    "novel_workspace": DownloadablePlugin(
        name="novel_workspace",
        display_name="小说工作台",
        description="小说项目工具：建书、进度、大纲、追踪、字数与审查（novel_* 工具）",
        asset_hint="plugin-novel-workspace",
        env_url_var="YCODE_PLUGIN_NOVEL_WORKSPACE_URL",
        size_hint_mb=1,
    ),
}


class PluginDownloadError(Exception):
    pass


class _Cancelled(Exception):
    pass


_states_lock = threading.Lock()
_states: dict[str, dict] = {}
_cancel_events: dict[str, threading.Event] = {}
_threads: dict[str, threading.Thread] = {}


def get_spec(name: str) -> DownloadablePlugin | None:
    return DOWNLOADABLE_PLUGINS.get(str(name or "").strip())


def _plugins_root() -> Path:
    return Path(str(config.YCODE_DIR)) / "plugins"


def plugin_install_dir(name: str) -> Path:
    return _plugins_root() / str(name)


def _tmp_root() -> Path:
    return _plugins_root() / ".tmp"


def _default_state() -> dict:
    return {
        "stage": "idle",
        "downloading": False,
        "percent": 0,
        "downloaded_bytes": 0,
        "total_bytes": 0,
        "error": "",
    }


def _state_for(name: str) -> dict:
    with _states_lock:
        return _states.setdefault(name, _default_state())


def _update_state(name: str, **fields) -> None:
    with _states_lock:
        state = _states.setdefault(name, _default_state())
        state.update(fields)


def _read_installed_meta(install_dir: Path) -> tuple[bool, bool, str]:
    """返回 (是否已安装, 是否启用, 版本)。"""
    if not (install_dir / "plugin.json").is_file():
        return False, False, ""
    try:
        meta = json.loads((install_dir / "plugin.json").read_text(encoding="utf-8"))
    except Exception:
        return False, False, ""
    if not isinstance(meta, dict):
        return False, False, ""
    enabled = meta.get("enabled", True) is not False
    return True, enabled, str(meta.get("version") or "")


def get_plugin_status(name: str) -> dict:
    spec = get_spec(name)
    if spec is None:
        raise KeyError(name)
    install_dir = plugin_install_dir(spec.name)
    installed, enabled, version = _read_installed_meta(install_dir)
    required_ok = all((install_dir / item).is_file() for item in spec.required_files)
    installed = bool(installed and required_ok)
    with _states_lock:
        state = dict(_states.get(spec.name) or _default_state())
    return {
        "name": spec.name,
        "display_name": spec.display_name,
        "description": spec.description,
        "installed": installed,
        "enabled": bool(enabled) if installed else False,
        "version": version,
        "size_hint_mb": spec.size_hint_mb,
        "dir": str(install_dir),
        "downloading": bool(state.get("downloading")),
        "stage": str(state.get("stage") or "idle"),
        "percent": int(state.get("percent") or 0),
        "downloaded_bytes": int(state.get("downloaded_bytes") or 0),
        "total_bytes": int(state.get("total_bytes") or 0),
        "error": str(state.get("error") or ""),
    }


def list_downloadable_plugins() -> list[dict]:
    return [get_plugin_status(name) for name in DOWNLOADABLE_PLUGINS]


def _emit(name: str, on_event, stage: str) -> None:
    if on_event is None:
        return
    try:
        payload = get_plugin_status(name)
        payload["stage"] = stage
        on_event(payload)
    except Exception:
        logger.debug("插件下载事件回调异常（已忽略）", exc_info=True)


def _resolve_source(spec: DownloadablePlugin) -> tuple[str, str]:
    """返回 (下载地址, 期望 SHA256)；环境变量优先，其次 Release 资产。"""
    env_url = (os.environ.get(spec.env_url_var) or "").strip()
    if env_url:
        return env_url, ""
    try:
        from core.components import _fetch_latest_release_entry, _parse_component_digest
    except Exception as exc:  # pragma: no cover - 极端环境
        raise PluginDownloadError("下载源解析组件不可用") from exc
    entry = _fetch_latest_release_entry() or {}
    notes = str(entry.get("body") or "")
    for asset in entry.get("assets") or []:
        if not isinstance(asset, dict):
            continue
        name = str(asset.get("name") or "").strip()
        lowered = name.lower()
        if spec.asset_hint not in lowered or not lowered.endswith(".zip"):
            continue
        link = str(
            asset.get("download_url") or asset.get("browser_download_url") or ""
        ).strip()
        if link:
            return link, _parse_component_digest(notes, name)
    raise PluginDownloadError("未找到插件下载源")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(_CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _download_file(url: str, dest: Path, name: str, on_event) -> None:
    cancel_event = _cancel_events.get(name)
    request = urllib.request.Request(
        url, headers={"User-Agent": _USER_AGENT}
    )
    try:
        response = urllib.request.urlopen(request, timeout=_HTTP_TIMEOUT)
    except Exception as exc:
        raise PluginDownloadError(f"下载失败：{exc}") from exc
    with response:
        try:
            total = int(response.headers.get("Content-Length") or 0)
        except Exception:
            total = 0
        downloaded = 0
        _update_state(name, total_bytes=total)
        with open(dest, "wb") as handle:
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    raise _Cancelled()
                chunk = response.read(_CHUNK_SIZE)
                if not chunk:
                    break
                handle.write(chunk)
                downloaded += len(chunk)
                percent = 0
                if total > 0:
                    percent = min(_DOWNLOAD_PERCENT_MAX, int(downloaded * 100 / total))
                _update_state(
                    name,
                    downloaded_bytes=downloaded,
                    total_bytes=total,
                    percent=percent,
                )
                _emit(name, on_event, "downloading")


def _safe_member(name: str) -> bool:
    text = str(name or "").replace("\\", "/")
    if not text or text.startswith("/") or _WINDOWS_DRIVE_RE.match(text):
        return False
    parts = [part for part in text.split("/") if part not in ("", ".")]
    if any(part == ".." for part in parts):
        return False
    return True


def _extract_to_staging(spec: DownloadablePlugin, archive_path: Path, tmp_root: Path) -> Path:
    staging = tmp_root / f"extract-{spec.name}-{os.getpid()}-{threading.get_ident()}"
    if staging.exists():
        shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(archive_path, "r") as archive:
            for member in archive.infolist():
                if member.is_dir():
                    continue
                if not _safe_member(member.filename):
                    raise PluginDownloadError("插件包内含不安全路径，已拒绝安装")
                target = staging / member.filename
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(member) as source, open(target, "wb") as sink:
                    shutil.copyfileobj(source, sink, _CHUNK_SIZE)
    except PluginDownloadError:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    except Exception as exc:
        shutil.rmtree(staging, ignore_errors=True)
        raise PluginDownloadError(f"插件包解压失败：{exc}") from exc

    # 定位插件根目录：zip 根直接是插件目录，或只包了一层顶层目录
    if all((staging / item).is_file() for item in spec.required_files):
        return staging
    for child in sorted(p for p in staging.iterdir() if p.is_dir()):
        if all((child / item).is_file() for item in spec.required_files):
            return child
    shutil.rmtree(staging, ignore_errors=True)
    raise PluginDownloadError("插件包缺少必需文件（plugin.json / plugin.py）")


def _install_from_staging(spec: DownloadablePlugin, root: Path) -> None:
    target = plugin_install_dir(spec.name)
    target.parent.mkdir(parents=True, exist_ok=True)
    backup = None
    if target.exists():
        backup = target.with_name(f".old-{spec.name}-{os.getpid()}-{threading.get_ident()}")
        if backup.exists():
            shutil.rmtree(backup, ignore_errors=True)
        shutil.move(str(target), str(backup))
    try:
        shutil.move(str(root), str(target))
    except Exception:
        if backup is not None and backup.exists() and not target.exists():
            shutil.move(str(backup), str(target))
        raise
    if backup is not None:
        shutil.rmtree(backup, ignore_errors=True)


def _reload_plugins() -> None:
    try:
        from core import plugin_loader

        plugin_loader.refresh_plugins()
    except Exception:
        logger.debug("插件热重载失败（已忽略）", exc_info=True)


def _worker(spec: DownloadablePlugin, on_event) -> None:
    tmp_root = _tmp_root()
    archive_path = tmp_root / f"{spec.name}-{os.getpid()}-{threading.get_ident()}.zip"
    try:
        url, expected_sha256 = _resolve_source(spec)
        tmp_root.mkdir(parents=True, exist_ok=True)
        _update_state(
            spec.name,
            stage="downloading",
            downloading=True,
            percent=0,
            downloaded_bytes=0,
            total_bytes=0,
            error="",
        )
        _emit(spec.name, on_event, "downloading")
        _download_file(url, archive_path, spec.name, on_event)
        if expected_sha256:
            actual = _sha256_file(archive_path)
            if actual.lower() != expected_sha256.lower():
                raise PluginDownloadError("插件包 SHA256 校验失败")
        _update_state(spec.name, stage="extracting", percent=_EXTRACT_PERCENT)
        _emit(spec.name, on_event, "extracting")
        root = _extract_to_staging(spec, archive_path, tmp_root)
        try:
            _install_from_staging(spec, root)
        finally:
            if root.exists():
                shutil.rmtree(root, ignore_errors=True)
        _update_state(spec.name, stage="done", downloading=False, percent=100, error="")
        _emit(spec.name, on_event, "done")
        _reload_plugins()
    except _Cancelled:
        _update_state(spec.name, stage="cancelled", downloading=False, error="")
        _emit(spec.name, on_event, "cancelled")
    except Exception as exc:
        logger.warning("下载插件 %s 失败：%s", spec.name, exc)
        _update_state(
            spec.name, stage="error", downloading=False, error=str(exc) or "下载失败"
        )
        _emit(spec.name, on_event, "error")
    finally:
        try:
            archive_path.unlink(missing_ok=True)
        except Exception:
            pass
        with _states_lock:
            _threads.pop(spec.name, None)
            _cancel_events.pop(spec.name, None)


def start_download(name: str, on_event=None) -> bool:
    spec = get_spec(name)
    if spec is None:
        return False
    with _states_lock:
        thread = _threads.get(spec.name)
        if thread is not None and thread.is_alive():
            return False
        cancel_event = threading.Event()
        _cancel_events[spec.name] = cancel_event
        _states[spec.name] = dict(
            _default_state(), stage="downloading", downloading=True
        )
        worker = threading.Thread(
            target=_worker,
            args=(spec, on_event),
            name=f"plugin-download-{spec.name}",
            daemon=True,
        )
        _threads[spec.name] = worker
    worker.start()
    return True


def cancel_download(name: str) -> None:
    with _states_lock:
        event = _cancel_events.get(str(name or "").strip())
    if event is not None:
        event.set()


def uninstall(name: str) -> tuple[bool, str]:
    """卸载按需下载的插件（只删用户插件目录里的安装副本）。"""
    spec = get_spec(name)
    if spec is None:
        return False, "该插件不支持按需卸载"
    with _states_lock:
        thread = _threads.get(spec.name)
        if thread is not None and thread.is_alive():
            return False, "插件正在下载中，请先取消"
    target = plugin_install_dir(spec.name)
    if not target.exists():
        return False, "插件未安装"
    try:
        shutil.rmtree(target)
    except Exception as exc:
        logger.warning("卸载插件 %s 失败：%s", spec.name, exc)
        return False, f"卸载失败：{exc}"
    _update_state(spec.name, stage="idle", downloading=False, percent=0, error="")
    _reload_plugins()
    return True, "已卸载"

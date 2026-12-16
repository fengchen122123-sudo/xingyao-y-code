"""星瑶Code 用户数据目录统一解析模块（导入期零副作用）。

职责边界：
- 仅依赖 Python 标准库，绝不导入 config / core.memory / core.credentials 等业务模块；
- 绝不在导入期或路径解析函数内创建目录、初始化配置或打开数据库；
- 优先级：XINGYAOCODE_DATA_DIR > YCODE_DATA_DIR > 迁移引导已选定目录 > 默认 ~/.xingyaocode。
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Optional

NEW_DATA_DIR_ENV = "XINGYAOCODE_DATA_DIR"
LEGACY_DATA_DIR_ENV = "YCODE_DATA_DIR"
ACTIVE_DATA_DIR_ENV = "XINGYAOCODE_ACTIVE_DATA_DIR"
MIGRATION_STATE_DIR_ENV = "XINGYAOCODE_MIGRATION_STATE_DIR"

NEW_DIR_NAME = ".xingyaocode"
LEGACY_DIR_NAME = ".ycode"

_ACTIVE_DATA_DIR: Optional[Path] = None


@dataclass(frozen=True)
class DataDirResolution:
    path: Path
    source: str  # "env_new" | "env_legacy" | "active" | "default"
    is_custom: bool
    legacy_path: Path
    default_path: Path


def get_user_home() -> Path:
    return Path(os.path.expanduser("~"))


def get_default_data_dir(home: Optional[Path] = None) -> Path:
    base = Path(home) if home is not None else get_user_home()
    return base / NEW_DIR_NAME


def get_legacy_data_dir(home: Optional[Path] = None) -> Path:
    base = Path(home) if home is not None else get_user_home()
    return base / LEGACY_DIR_NAME


def get_explicit_data_dir(
    env: Optional[Mapping[str, str]] = None,
) -> Optional[tuple[Path, str]]:
    source_env = os.environ if env is None else env
    raw_new = str(source_env.get(NEW_DATA_DIR_ENV) or "").strip()
    if raw_new:
        return Path(os.path.expanduser(raw_new)), "env_new"
    raw_legacy = str(source_env.get(LEGACY_DATA_DIR_ENV) or "").strip()
    if raw_legacy:
        return Path(os.path.expanduser(raw_legacy)), "env_legacy"
    return None


def set_active_data_dir(path: Path | str | None) -> None:
    global _ACTIVE_DATA_DIR
    if path is None:
        _ACTIVE_DATA_DIR = None
    else:
        _ACTIVE_DATA_DIR = Path(path)


def get_active_data_dir() -> Optional[Path]:
    return _ACTIVE_DATA_DIR


def resolve_data_dir(
    home: Optional[Path] = None,
    env: Optional[Mapping[str, str]] = None,
) -> DataDirResolution:
    legacy_path = get_legacy_data_dir(home)
    default_path = get_default_data_dir(home)
    explicit = get_explicit_data_dir(env)
    if explicit is not None:
        explicit_path, source = explicit
        return DataDirResolution(
            path=explicit_path,
            source=source,
            is_custom=True,
            legacy_path=legacy_path,
            default_path=default_path,
        )
    if home is None and env is None and _ACTIVE_DATA_DIR is not None:
        return DataDirResolution(
            path=_ACTIVE_DATA_DIR,
            source="active",
            is_custom=False,
            legacy_path=legacy_path,
            default_path=default_path,
        )
    if home is None:
        source_env = os.environ if env is None else env
        inherited = str(source_env.get(ACTIVE_DATA_DIR_ENV) or "").strip()
        if inherited:
            return DataDirResolution(
                path=Path(os.path.expanduser(inherited)),
                source="inherited_active",
                is_custom=False,
                legacy_path=legacy_path,
                default_path=default_path,
            )
    return DataDirResolution(
        path=default_path,
        source="default",
        is_custom=False,
        legacy_path=legacy_path,
        default_path=default_path,
    )


def get_data_dir(
    home: Optional[Path] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Path:
    return resolve_data_dir(home=home, env=env).path


def get_data_dir_str(
    home: Optional[Path] = None,
    env: Optional[Mapping[str, str]] = None,
) -> str:
    return os.fspath(get_data_dir(home=home, env=env))


def get_migration_state_dir(
    home: Optional[Path] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Path:
    """迁移元数据独立存放在当前用户状态目录，不随被清理的旧目录消失。"""
    source_env = os.environ if env is None else env
    override = str(source_env.get(MIGRATION_STATE_DIR_ENV) or "").strip()
    if override:
        return Path(os.path.expanduser(override))

    real_home = get_user_home()
    if home is not None:
        home_path = Path(home)
        try:
            same_home = os.path.normcase(os.path.abspath(home_path)) == os.path.normcase(
                os.path.abspath(real_home)
            )
        except Exception:
            same_home = False
        if not same_home:
            return home_path / ".xingyaocode_migration_state"

    if sys.platform == "win32":
        local_app = str(source_env.get("LOCALAPPDATA") or "").strip()
        if local_app:
            return Path(local_app) / "XingYaoCode" / "migration"
        return real_home / "AppData" / "Local" / "XingYaoCode" / "migration"

    xdg_state = str(source_env.get("XDG_STATE_HOME") or "").strip()
    if xdg_state:
        return Path(os.path.expanduser(xdg_state)) / "xingyaocode" / "migration"
    return real_home / ".local" / "state" / "xingyaocode" / "migration"

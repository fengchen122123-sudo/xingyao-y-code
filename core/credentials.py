from __future__ import annotations

import base64
import ctypes
import getpass
import hashlib
import os
import platform
import sys
import threading

DPAPI_PREFIX = "dpapi:"
KEYRING_PREFIX = "keyring:"
LOCAL_PREFIX = "local:"
PROTECTED_PREFIXES = (DPAPI_PREFIX, KEYRING_PREFIX, LOCAL_PREFIX)
KEYRING_SERVICE = "Y-CODE API Keys"
CRYPTPROTECT_UI_FORBIDDEN = 0x1
_LOCAL_KEY_LOCK = threading.Lock()

# 应用级额外熵（pOptionalEntropy）：把密文绑定到 Y-CODE 自身，同一 Windows 用户
# 下的其它进程仅用裸 DPAPI 无法解密本应用保存的密钥。
# 迁移策略：写入一律带 derive_entropy() 派生的熵（v2 格式）；读取依次尝试
# v2 熵 → 旧常量熵 → 无熵，保证升级前保存的密钥仍可解密（protect/unprotect
# 接口签名不变）。
# 旧常量熵会随代码编译进 exe，反编译即可得到，因此只保留用于解密旧密文。
_LEGACY_ENTROPY = b"Y-CODE-DPAPI-Entropy-v1"

_ENTROPY_CACHE: bytes | None = None


def _reset_entropy_cache() -> None:
    """清空进程内熵缓存（仅供测试使用）。"""
    global _ENTROPY_CACHE
    _ENTROPY_CACHE = None


def _machine_id() -> str:
    """读取本机 MachineGuid；失败返回空串（winreg 仅在此处导入）。"""
    if sys.platform == "win32":
        try:
            import winreg

            access = winreg.KEY_READ
            access |= getattr(winreg, "KEY_WOW64_64KEY", 0)
            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"SOFTWARE\Microsoft\Cryptography",
                0,
                access,
            ) as key:
                value, _ = winreg.QueryValueEx(key, "MachineGuid")
            machine = str(value or "").strip()
            if machine:
                return machine
        except Exception:
            pass
    try:
        return str(platform.node() or "")
    except Exception:
        return ""


def _user_identity() -> str:
    """当前 Windows 用户标识（域\用户名）；环境变量缺失时回退 getpass。"""
    domain = os.environ.get("USERDOMAIN", "") or ""
    user = os.environ.get("USERNAME", "") or ""
    if domain or user:
        return f"{domain}\\{user}" if domain else user
    try:
        return str(getpass.getuser() or "")
    except Exception:
        return ""


def derive_entropy() -> bytes:
    """按本机 + 当前用户派生 DPAPI 额外熵，避免常量熵被反编译复用。"""
    global _ENTROPY_CACHE
    if _ENTROPY_CACHE is None:
        material = (
            b"Y-CODE-DPAPI-Entropy-v2|"
            + _machine_id().encode("utf-8", "surrogatepass")
            + b"|"
            + _user_identity().encode("utf-8", "surrogatepass")
        )
        _ENTROPY_CACHE = hashlib.sha256(material).digest()
    return _ENTROPY_CACHE


if sys.platform == "win32":
    from ctypes import wintypes

    class _DataBlob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_byte))]
else:
    _DataBlob = None


def _crypt32():
    if sys.platform != "win32":
        raise RuntimeError("API Key 安全存储需要 Windows DPAPI")
    library = ctypes.windll.crypt32
    library.CryptProtectData.argtypes = [
        ctypes.POINTER(_DataBlob), wintypes.LPCWSTR, ctypes.POINTER(_DataBlob),
        wintypes.LPVOID, wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(_DataBlob),
    ]
    library.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DataBlob), ctypes.POINTER(wintypes.LPWSTR), ctypes.POINTER(_DataBlob),
        wintypes.LPVOID, wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(_DataBlob),
    ]
    return library


def _blob(data: bytes):
    buffer = ctypes.create_string_buffer(data)
    return _DataBlob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_byte))), buffer


def _protect_dpapi(plain: str, entropy: bytes | None) -> str:
    """用给定额外熵加密，返回 dpapi: + base64（entropy 为 None 时使用裸 DPAPI）。"""
    source, source_buffer = _blob(plain.encode("utf-8"))
    entropy_blob, entropy_buffer = (None, None)
    if entropy is not None:
        entropy_blob, entropy_buffer = _blob(entropy)
    output = _DataBlob()
    try:
        if not _crypt32().CryptProtectData(
            ctypes.byref(source), "Y-CODE API Key",
            ctypes.byref(entropy_blob) if entropy_blob is not None else None,
            None, None,
            CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(output),
        ):
            raise ctypes.WinError()
        try:
            encrypted = ctypes.string_at(output.pbData, output.cbData)
            return DPAPI_PREFIX + base64.b64encode(encrypted).decode("ascii")
        finally:
            ctypes.windll.kernel32.LocalFree(output.pbData)
    finally:
        del source_buffer
        if entropy_buffer is not None:
            del entropy_buffer


def _local_key_path() -> str:
    """无桌面凭据环时的本机对称密钥路径（优先读取 YCODE_DATA_DIR）。"""
    data_dir = (os.environ.get("YCODE_DATA_DIR") or "").strip()
    if not data_dir:
        data_dir = os.path.join(os.path.expanduser("~"), ".ycode")
    return os.path.join(data_dir, "secrets", ".master.key")


def _load_or_create_local_key(create: bool) -> bytes:
    key_path = _local_key_path()
    with _LOCAL_KEY_LOCK:
        if os.path.isfile(key_path):
            with open(key_path, "rb") as f:
                existing = f.read().strip()
            if existing:
                return existing
        if not create:
            raise RuntimeError("本地凭据密钥文件缺失，无法解密 星瑶Code API Key")
        parent = os.path.dirname(key_path)
        os.makedirs(parent, exist_ok=True)
        if os.name == "posix":
            try:
                os.chmod(parent, 0o700)
            except OSError:
                pass
        from cryptography.fernet import Fernet

        key = Fernet.generate_key()
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        try:
            fd = os.open(key_path, flags, 0o600)
        except FileExistsError:
            with open(key_path, "rb") as f:
                existing = f.read().strip()
            if existing:
                return existing
            raise
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(key)
        except BaseException:
            try:
                os.close(fd)
            except OSError:
                pass
            raise
        return key


def _protect_local(plain: str) -> str:
    from cryptography.fernet import Fernet

    key = _load_or_create_local_key(create=True)
    token = Fernet(key).encrypt(plain.encode("utf-8"))
    return LOCAL_PREFIX + token.decode("ascii")


def _unprotect_local(token: str) -> str:
    from cryptography.fernet import Fernet

    key = _load_or_create_local_key(create=False)
    plain = Fernet(key).decrypt(token.encode("ascii"))
    return plain.decode("utf-8")


def protect_secret(value: str) -> str:
    text = str(value or "")
    if not text or text.startswith(PROTECTED_PREFIXES):
        return text
    if sys.platform != "win32":
        try:
            import keyring

            account = hashlib.sha256(text.encode("utf-8")).hexdigest()
            keyring.set_password(KEYRING_SERVICE, account, text)
            return KEYRING_PREFIX + account
        except Exception:
            return _protect_local(text)
    return _protect_dpapi(text, derive_entropy())


def _unprotect_dpapi(encrypted: bytes, entropy: bytes | None = None) -> str:
    if isinstance(entropy, bool):
        # 兼容旧的 use_entropy 布尔调用方式（True 等价于旧常量熵）
        entropy = _LEGACY_ENTROPY if entropy else None
    source, source_buffer = _blob(encrypted)
    entropy_blob, entropy_buffer = (None, None)
    if entropy is not None:
        entropy_blob, entropy_buffer = _blob(entropy)
    output = _DataBlob()
    try:
        if not _crypt32().CryptUnprotectData(
            ctypes.byref(source), None,
            ctypes.byref(entropy_blob) if entropy_blob is not None else None,
            None, None,
            CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(output),
        ):
            raise ctypes.WinError()
        try:
            return ctypes.string_at(output.pbData, output.cbData).decode("utf-8")
        finally:
            ctypes.windll.kernel32.LocalFree(output.pbData)
    finally:
        del source_buffer
        if entropy_buffer is not None:
            del entropy_buffer


def unprotect_secret(value: str) -> str:
    text = str(value or "")
    if text.startswith(LOCAL_PREFIX):
        return _unprotect_local(text[len(LOCAL_PREFIX):])
    if text.startswith(KEYRING_PREFIX):
        import keyring

        account = text[len(KEYRING_PREFIX):]
        secret = keyring.get_password(KEYRING_SERVICE, account)
        if secret is None:
            raise RuntimeError("系统凭据存储中缺少对应的 星瑶Code API Key")
        return secret
    if not text or not text.startswith(DPAPI_PREFIX):
        return text
    encrypted = base64.b64decode(text[len(DPAPI_PREFIX):], validate=True)
    try:
        return _unprotect_dpapi(encrypted, derive_entropy())
    except OSError:
        pass
    try:
        # 升级前写入的密文：熵为硬编码常量
        return _unprotect_dpapi(encrypted, _LEGACY_ENTROPY)
    except OSError:
        # 更早的裸 DPAPI 密文（无额外熵）回退：保证历史密钥仍可解密
        return _unprotect_dpapi(encrypted, None)

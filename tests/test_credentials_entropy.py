# -*- coding: utf-8 -*-
"""core.credentials 运行时派生 DPAPI 额外熵的行为验证。

覆盖：派生熵的稳定性与长度、机器/用户身份变化导致熵变化、
Windows 真 DPAPI 往返、旧密文（常量熵 / 无熵）回退兼容、以及短路行为不变。
"""
import sys

import pytest

from core import credentials
from core.credentials import (
    DPAPI_PREFIX,
    _LEGACY_ENTROPY,
    _reset_entropy_cache,
    derive_entropy,
    protect_secret,
    unprotect_secret,
)

WINDOWS_ONLY = pytest.mark.skipif(
    sys.platform != "win32", reason="DPAPI 仅在 Windows 平台可用"
)


@pytest.fixture(autouse=True)
def _isolate_entropy_cache():
    """每个用例前后都清空熵缓存，避免缓存把 monkeypatch 的效果吃掉。"""
    _reset_entropy_cache()
    yield
    _reset_entropy_cache()


class TestDeriveEntropy:

    def test_returns_32_bytes(self):
        assert len(derive_entropy()) == 32

    def test_stable_within_process(self):
        assert derive_entropy() == derive_entropy()

    def test_differs_from_legacy_constant(self):
        assert derive_entropy() != _LEGACY_ENTROPY
        assert _LEGACY_ENTROPY == b"Y-CODE-DPAPI-Entropy-v1"

    def test_cached_value_is_reused_until_reset(self):
        first = derive_entropy()
        second = derive_entropy()
        assert first is second
        _reset_entropy_cache()
        assert derive_entropy() is not first

    def test_machine_id_change_changes_entropy(self, monkeypatch):
        baseline = derive_entropy()
        monkeypatch.setattr(credentials, "_machine_id", lambda: "machine-other")
        _reset_entropy_cache()
        assert derive_entropy() != baseline

    def test_user_identity_change_changes_entropy(self, monkeypatch):
        baseline = derive_entropy()
        monkeypatch.setattr(credentials, "_user_identity", lambda: r"OTHERDOMAIN\otheruser")
        _reset_entropy_cache()
        assert derive_entropy() != baseline

    def test_both_inputs_change_changes_entropy(self, monkeypatch):
        monkeypatch.setattr(credentials, "_machine_id", lambda: "machine-a")
        monkeypatch.setattr(credentials, "_user_identity", lambda: "domain\\user-a")
        _reset_entropy_cache()
        first = derive_entropy()
        monkeypatch.setattr(credentials, "_machine_id", lambda: "machine-b")
        monkeypatch.setattr(credentials, "_user_identity", lambda: "domain\\user-b")
        _reset_entropy_cache()
        assert derive_entropy() != first


class TestIdentityHelpers:

    def test_machine_id_returns_str_without_raising(self):
        value = credentials._machine_id()
        assert isinstance(value, str)

    def test_user_identity_returns_str_without_raising(self):
        value = credentials._user_identity()
        assert isinstance(value, str)

    def test_machine_id_falls_back_to_platform_node(self, monkeypatch):
        if sys.platform == "win32":
            # Windows 上让 winreg 分支失败，验证回退到 platform.node()
            monkeypatch.setattr(sys, "platform", "linux")
        monkeypatch.setattr(credentials.platform, "node", lambda: "fallback-node")
        assert credentials._machine_id() == "fallback-node"

    def test_user_identity_uses_env_vars(self, monkeypatch):
        monkeypatch.setenv("USERDOMAIN", "TESTDOMAIN")
        monkeypatch.setenv("USERNAME", "testuser")
        assert credentials._user_identity() == r"TESTDOMAIN\testuser"

    def test_user_identity_falls_back_to_getpass(self, monkeypatch):
        monkeypatch.delenv("USERDOMAIN", raising=False)
        monkeypatch.delenv("USERNAME", raising=False)
        monkeypatch.setattr(credentials.getpass, "getuser", lambda: "fallback-user")
        assert credentials._user_identity() == "fallback-user"


class TestShortCircuitBehaviour:

    def test_protect_empty_returns_empty(self):
        assert protect_secret("") == ""
        assert protect_secret(None) == ""

    def test_protect_keeps_existing_prefixes(self):
        assert protect_secret("dpapi:abc") == "dpapi:abc"
        assert protect_secret("keyring:abc") == "keyring:abc"
        assert protect_secret("local:abc") == "local:abc"

    def test_unprotect_empty_returns_empty(self):
        assert unprotect_secret("") == ""
        assert unprotect_secret(None) == ""

    def test_unprotect_plain_value_returns_as_is(self):
        assert unprotect_secret("sk-plain-text-key") == "sk-plain-text-key"


@WINDOWS_ONLY
class TestDpapiRoundTrip:

    def test_protect_unprotect_round_trip(self):
        token = protect_secret("sk-test-123")
        assert token.startswith(DPAPI_PREFIX)
        assert unprotect_secret(token) == "sk-test-123"

    def test_round_trip_unicode_value(self):
        secret = "密钥-中文🔑"
        assert unprotect_secret(protect_secret(secret)) == secret

    def test_each_protect_produces_different_ciphertext(self):
        assert protect_secret("sk-test-123") != protect_secret("sk-test-123")


@WINDOWS_ONLY
class TestLegacyCiphertextCompatibility:

    def test_ciphertext_with_legacy_constant_entropy_still_decrypts(self):
        # 模拟升级前写入的密文：显式使用旧常量熵加密
        legacy_token = credentials._protect_dpapi("sk-legacy-123", _LEGACY_ENTROPY)
        assert legacy_token.startswith(DPAPI_PREFIX)
        assert unprotect_secret(legacy_token) == "sk-legacy-123"

    def test_ciphertext_without_entropy_still_decrypts(self):
        # 模拟更早的裸 DPAPI 密文：无额外熵
        naked_token = credentials._protect_dpapi("sk-naked-123", None)
        assert naked_token.startswith(DPAPI_PREFIX)
        assert unprotect_secret(naked_token) == "sk-naked-123"

    def test_new_ciphertext_is_not_legacy_encrypted(self):
        # 新密文用派生熵：用旧常量熵解密必须失败
        import base64

        token = protect_secret("sk-new-123")
        encrypted = base64.b64decode(token[len(DPAPI_PREFIX):], validate=True)
        with pytest.raises(OSError):
            credentials._unprotect_dpapi(encrypted, _LEGACY_ENTROPY)
        # 但走 unprotect_secret 仍能解出
        assert unprotect_secret(token) == "sk-new-123"


class TestHeadlessLocalFallback:

    def test_falls_back_to_local_fernet_when_keyring_missing(self, tmp_path, monkeypatch):
        monkeypatch.setattr(credentials.sys, "platform", "linux")
        monkeypatch.setenv("YCODE_DATA_DIR", str(tmp_path))
        monkeypatch.setitem(sys.modules, "keyring", None)

        protected = protect_secret("sk-headless-123")

        assert protected.startswith(credentials.LOCAL_PREFIX)
        assert "sk-headless-123" not in protected
        key_file = tmp_path / "secrets" / ".master.key"
        assert key_file.is_file()
        assert unprotect_secret(protected) == "sk-headless-123"

    def test_falls_back_to_local_fernet_when_keyring_raises(self, tmp_path, monkeypatch):
        class BrokenKeyring:
            @staticmethod
            def set_password(*_args, **_kwargs):
                raise RuntimeError("no backend")

        monkeypatch.setattr(credentials.sys, "platform", "linux")
        monkeypatch.setenv("YCODE_DATA_DIR", str(tmp_path))
        monkeypatch.setitem(sys.modules, "keyring", BrokenKeyring)

        protected = protect_secret("sk-headless-456")

        assert protected.startswith(credentials.LOCAL_PREFIX)
        assert unprotect_secret(protected) == "sk-headless-456"

    def test_config_recognizes_local_prefix_as_protected(self):
        import config

        assert config._is_protected_secret("local:abc") is True

from pathlib import Path

import pytest

from core.computer.controller import ComputerControlService, _default_backend_factory
from core.computer.embedded_browser_backend import EmbeddedBrowserBackend
from core.computer.models import (
    BackendIdentity,
    ComputerCapability,
    ComputerControlError,
    ComputerProtocol,
)


def _capability(browser: str = "embedded") -> ComputerCapability:
    return ComputerCapability(
        enabled=True,
        protocol=ComputerProtocol.GENERIC.value,
        targets=("browser",),
        browser=browser,
        settings_generation=0,
    )


def _service(provider=None) -> ComputerControlService:
    return ComputerControlService(embedded_endpoint_provider=provider)


def test_identity_without_provider_fails_explicitly():
    service = ComputerControlService()
    with pytest.raises(ComputerControlError) as excinfo:
        service._resolve_backend_identity("browser", _capability())
    assert excinfo.value.code == "computer_embedded_unavailable"


def test_identity_carries_endpoint_and_project_viewport(tmp_path, monkeypatch):
    from core.computer.settings import set_project_browser_viewport
    from core.workspace_context import workspace_scope

    workdir = tmp_path / "proj"
    workdir.mkdir()
    set_project_browser_viewport(str(workdir), 1024, 768)
    service = _service(provider=lambda session_id: "http://127.0.0.1:9333")
    with workspace_scope(str(workdir)):
        identity = service._resolve_backend_identity("browser", _capability())
    assert identity.browser == "embedded"
    assert identity.cdp_endpoint == "http://127.0.0.1:9333"
    assert (identity.viewport_width, identity.viewport_height) == (1024, 768)
    assert identity.profile_path.replace("\\", "/").endswith("browser_profile")


def test_provider_receives_owner_session_id():
    seen: list[str] = []
    service = _service(provider=lambda session_id: (seen.append(session_id), "http://127.0.0.1:9334")[1])
    service._resolve_backend_identity("browser", _capability(), "sess-A")
    assert seen == ["sess-A"]
    service._resolve_backend_identity("browser", _capability())
    assert seen == ["sess-A", ""]


def test_provider_failure_maps_to_embedded_unavailable():
    def _boom(_session_id: str = ""):
        raise RuntimeError("form not ready")

    service = _service(provider=_boom)
    with pytest.raises(ComputerControlError) as excinfo:
        service._resolve_backend_identity("browser", _capability())
    assert excinfo.value.code == "computer_embedded_unavailable"


def test_factory_builds_embedded_backend_from_identity():
    identity = BackendIdentity(
        platform="win32",
        target="browser",
        browser="embedded",
        profile_path=str(Path(".")),
        cdp_endpoint="http://127.0.0.1:9444",
        viewport_width=800,
        viewport_height=600,
    )
    backend = _default_backend_factory("browser", identity)
    assert isinstance(backend, EmbeddedBrowserBackend)
    assert backend.cdp_endpoint == "http://127.0.0.1:9444"
    assert (backend._viewport_width, backend._viewport_height) == (800, 600)


def test_factory_embedded_requires_endpoint():
    identity = BackendIdentity(
        platform="win32",
        target="browser",
        browser="embedded",
        profile_path=str(Path(".")),
    )
    with pytest.raises(ComputerControlError) as excinfo:
        _default_backend_factory("browser", identity)
    assert excinfo.value.code == "computer_embedded_unavailable"


def test_factory_external_browser_honors_project_viewport():
    identity = BackendIdentity(
        platform="win32",
        target="browser",
        browser="edge",
        profile_path=str(Path(".")),
        viewport_width=1024,
        viewport_height=768,
    )
    backend = _default_backend_factory("browser", identity)
    assert (backend._viewport_width, backend._viewport_height) == (1024, 768)
    assert backend._use_process_worker is True
    assert backend._owns_context is True


def test_rename_session_migrates_active_run_owner():
    import threading

    from core.computer.controller import ComputerControlService
    from core.computer.models import ComputerCapability, ComputerOwner

    service = ComputerControlService()
    owner = ComputerOwner(
        session_id="session_old",
        turn_id="turn-1",
        session_label="session_old",
        cancel_event=threading.Event(),
    )
    cap = ComputerCapability(enabled=True, protocol="generic", targets=("browser",), browser="embedded")
    service.start_run(owner, cap, target=None)
    assert service.snapshot().owner_session_id == "session_old"

    service.rename_session("session_old", "查看指定站点页面")
    assert service.snapshot().owner_session_id == "查看指定站点页面"


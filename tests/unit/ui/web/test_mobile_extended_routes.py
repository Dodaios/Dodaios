"""Contract tests for 11.1 extended phone companion routes."""

from __future__ import annotations

import hashlib
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.mobile.devices import MobileDevices, set_devices
from dodaios.mobile.transfers import MobileTransferStore, set_transfer_store
from dodaios.ui.web.mobile_routes import router as mobile_router


def _make_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    devices = MobileDevices(tmp_path / "devices.json")
    transfers = MobileTransferStore(tmp_path / "transfers")
    set_devices(devices)
    set_transfer_store(transfers)

    app = FastAPI()
    app.include_router(mobile_router)

    class _FakeBrain:
        def __init__(self) -> None:
            self.active_provider = "openai"
            self.active_model = "gpt-5"
            self.switches: list[tuple[str, str | None]] = []

        def available_providers(self) -> list[str]:
            return ["openai", "gemini"]

        async def switch(self, provider: str, model: str | None = None) -> bool:
            self.active_provider = provider
            if model:
                self.active_model = model
            self.switches.append((provider, model))
            return True

        def set_model(self, model: str) -> None:
            self.active_model = model

    brain = _FakeBrain()
    app.state.brain = brain
    app.state.config = SimpleNamespace(
        brain=SimpleNamespace(
            active_provider="openai",
            providers={
                "openai": SimpleNamespace(model="gpt-5", enabled=True),
                "gemini": SimpleNamespace(model="gemini-3-flash", enabled=True),
            },
        )
    )
    client = TestClient(app)
    code = devices.issue_code()["code"]
    device, token = devices.redeem(code, "Phone A")
    return client, devices, device, token, brain


def _hdr(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_opt_in_capabilities_fail_closed_and_off_edge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _devices, device, token, _brain = _make_client(tmp_path, monkeypatch)
    # Fresh V1 pairing does NOT get files.transfer or brain.switch by default.
    assert client.get("/api/mobile/app/transfers", headers=_hdr(token)).status_code == 403
    assert client.get("/api/mobile/app/brain", headers=_hdr(token)).status_code == 403

    # Edge-forwarded desktop capability grant is refused (ADR-0045).
    edge = client.patch(
        f"/api/mobile/devices/{device.id}/capabilities",
        json={"capabilities": {"files.transfer": True}},
        headers={"X-Forwarded-For": "203.0.113.10"},
    )
    assert edge.status_code == 403

    # Unknown capability rejected with 422.
    bad = client.patch(
        f"/api/mobile/devices/{device.id}/capabilities",
        json={"capabilities": {"admin.root": True}},
    )
    assert bad.status_code == 422

    # Granting both capabilities succeeds on direct desktop loopback.
    ok = client.patch(
        f"/api/mobile/devices/{device.id}/capabilities",
        json={"capabilities": {"files.transfer": True, "brain.switch": True}},
    )
    assert ok.status_code == 200
    assert "files.transfer" in ok.json()["capabilities"]
    assert "brain.switch" in ok.json()["capabilities"]


def test_transfer_lifecycle_with_range_download(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, devices, device, token, _brain = _make_client(tmp_path, monkeypatch)
    devices.set_opt_in_capabilities(device.id, {"files.transfer": True})

    data = b"0123456789ABCDEF"
    digest = hashlib.sha256(data).hexdigest()
    created = client.post(
        "/api/mobile/app/transfers",
        json={"filename": "sample.bin", "total_bytes": len(data), "sha256": digest},
        headers=_hdr(token),
    )
    assert created.status_code == 201
    tid = created.json()["id"]

    # First half, mismatch retry, second half, complete.
    c1 = client.put(
        f"/api/mobile/app/transfers/{tid}/chunk",
        content=data[:8],
        headers={**_hdr(token), "X-Upload-Offset": "0"},
    )
    assert c1.status_code == 200 and c1.json()["received_bytes"] == 8

    gap = client.put(
        f"/api/mobile/app/transfers/{tid}/chunk",
        content=data[10:],
        headers={**_hdr(token), "X-Upload-Offset": "10"},
    )
    assert gap.status_code == 409 and gap.json()["expected_offset"] == 8

    c2 = client.put(
        f"/api/mobile/app/transfers/{tid}/chunk",
        content=data[8:],
        headers={**_hdr(token), "X-Upload-Offset": "8"},
    )
    assert c2.status_code == 200 and c2.json()["received_bytes"] == len(data)

    done = client.post(f"/api/mobile/app/transfers/{tid}/complete", headers=_hdr(token))
    assert done.status_code == 200 and done.json()["state"] == "complete"

    # Full & partial Range downloads.
    partial = client.get(
        f"/api/mobile/app/transfers/{tid}/download",
        headers={**_hdr(token), "Range": "bytes=2-5"},
    )
    assert partial.status_code == 206
    assert partial.content == b"2345"
    assert partial.headers["content-range"] == f"bytes 2-5/{len(data)}"
    assert partial.headers["x-content-type-options"] == "nosniff"

    invalid = client.get(
        f"/api/mobile/app/transfers/{tid}/download",
        headers={**_hdr(token), "Range": "bytes=99-120"},
    )
    assert invalid.status_code == 416

    assert client.delete(f"/api/mobile/app/transfers/{tid}", headers=_hdr(token)).status_code == 200


def test_remote_brain_get_and_switch_uses_shared_seam(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import dodaios.brain.app_control as app_control

    client, devices, device, token, brain = _make_client(tmp_path, monkeypatch)
    devices.set_opt_in_capabilities(device.id, {"brain.switch": True})

    captured: list[dict[str, Any]] = []

    async def fake_switch(tier: str, provider: str, *, cfg: Any, persist: bool, manager: Any):
        captured.append({"tier": tier, "provider": provider, "persist": persist})
        manager.active_provider = provider
        return {
            "ok": True,
            "old_provider": "openai",
            "new_provider": provider,
            "persisted": persist,
            "applied_live": True,
        }

    monkeypatch.setattr(app_control, "apply_provider_switch", fake_switch)

    state = client.get("/api/mobile/app/brain", headers=_hdr(token))
    assert state.status_code == 200
    assert state.json()["active_provider"] == "openai"
    assert "api_key" not in state.text

    sw = client.put(
        "/api/mobile/app/brain",
        json={"provider": "gemini", "model": "gemini-3-pro", "persist": False},
        headers=_hdr(token),
    )
    assert sw.status_code == 200
    assert sw.json()["provider"] == "gemini"
    assert sw.json()["model"] == "gemini-3-pro"
    assert brain.active_model == "gemini-3-pro"
    assert captured == [{"tier": "brain", "provider": "gemini", "persist": False}]

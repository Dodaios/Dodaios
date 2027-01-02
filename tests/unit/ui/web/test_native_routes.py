"""Native companion routes over the real outer boundary."""

from __future__ import annotations

import base64
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.mobile import devices as devices_mod
from dodaios.mobile.devices import MobileDevices
from dodaios.mobile.native_grants import PAIR_CONTEXT, NativeGrantStore
from dodaios.ui.web import mobile_routes, native_listener, native_routes
from dodaios.ui.web.missions_auth import issue_token, reset_tokens
from dodaios.ui.web.surface_security import COOKIE_NAME, SurfaceSecurity

pytestmark = pytest.mark.no_auto_web_auth

SESSION = str(uuid.UUID(int=1))
ORIGIN = "https://192.168.1.20:47822"


def _key() -> dict[str, str]:
    return {"Idempotency-Key": str(uuid.uuid4())}


@pytest.fixture
def harness(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    native_routes.set_native_grants(NativeGrantStore(tmp_path / "grants.sqlite3"))
    monkeypatch.setattr(
        native_listener, "_LISTENER", SimpleNamespace(origin=ORIGIN, sha256="b" * 64)
    )
    devices_mod.set_devices(MobileDevices(tmp_path / "devices.json"))
    app = FastAPI()
    app.include_router(mobile_routes.router)
    app.state.agent_chat = None
    app.state.config = None
    secured = SurfaceSecurity(app, control_key_validator=lambda value: value == "owner-key")
    desktop = TestClient(
        secured, base_url="http://127.0.0.1:47821", headers={"origin": "http://127.0.0.1:47821"}
    )
    desktop.cookies.set(COOKIE_NAME, issue_token())
    # The phone reaches only the listener's app; ``lan`` is the same LAN peer
    # talking to the desktop app instead.
    phone = TestClient(
        native_listener.phone_app(), base_url=ORIGIN, client=("192.168.1.55", 5000)
    )
    lan = TestClient(
        secured, base_url="http://192.168.1.20:47821", client=("192.168.1.55", 5000)
    )
    yield SimpleNamespace(desktop=desktop, phone=phone, lan=lan)
    native_routes.set_native_grants(None)
    devices_mod.set_devices(None)
    reset_tokens()


def _challenge(harness, **body) -> dict:
    payload = {"scopes": ["conversation.read"], "session_ids": [SESSION], **body}
    response = harness.desktop.post(
        "/api/nelson/native/pair/challenge", json=payload, headers=_key()
    )
    assert response.status_code == 200, response.text
    return response.json()


def _redeem(client: TestClient, issued: dict):
    key = ec.generate_private_key(ec.SECP256R1())
    der = key.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    message = "\x1f".join((PAIR_CONTEXT, issued["challenge_id"], issued["challenge"])).encode()
    proof = key.sign(message, ec.ECDSA(hashes.SHA256()))
    return client.post(
        "/api/nelson/native/pair/redeem",
        json={
            "challenge_id": issued["challenge_id"],
            "challenge": issued["challenge"],
            "device_public_key": base64.b64encode(der).decode(),
            "proof": base64.b64encode(proof).decode(),
        },
        headers=_key(),
    )


def test_pairing_over_local_https_lists_the_phone_without_its_token(harness) -> None:
    issued = _challenge(harness, subject="member-1")
    assert issued["origin"] == ORIGIN
    assert issued["certificate_sha256"] == "b" * 64

    credential = _redeem(harness.phone, issued)

    assert credential.status_code == 200, credential.text
    body = credential.json()
    assert set(body) == {"device_id", "access_token", "expires_ms", "scopes"}
    listed = harness.desktop.get("/api/nelson/native/devices").json()["devices"]
    assert [d["device_id"] for d in listed] == [body["device_id"]]
    assert listed[0]["subject"] == "member-1"
    assert body["access_token"] not in str(listed)


def test_owner_routes_need_the_owner_session(harness) -> None:
    lan = harness.lan
    assert lan.get("/api/nelson/native/devices").status_code == 401
    assert lan.get("/api/nelson/native/listener").status_code == 401
    assert lan.put("/api/nelson/native/listener", json={"enabled": True}).status_code == 401
    assert lan.post(
        "/api/nelson/native/pair/challenge",
        json={"scopes": ["conversation.read"], "session_ids": []},
        headers=_key(),
    ).status_code == 401


def test_the_listener_serves_no_owner_route(harness) -> None:
    for method, path in (
        ("get", "/api/nelson/native/devices"),
        ("post", "/api/nelson/native/pair/challenge"),
        ("get", "/api/nelson/native/listener"),
        ("get", "/api/mobile/devices"),
        ("get", "/docs"),
        ("get", "/openapi.json"),
    ):
        assert getattr(harness.phone, method)(path).status_code in {404, 405}, path


def test_the_desktop_app_does_not_redeem(harness) -> None:
    issued = _challenge(harness)

    assert _redeem(harness.lan, issued).status_code == 401


def test_a_cross_site_owner_request_is_refused(harness) -> None:
    response = harness.desktop.post(
        "/api/nelson/native/pair/challenge",
        json={"scopes": ["conversation.read"], "session_ids": []},
        headers={**_key(), "origin": "https://evil.example"},
    )

    assert response.status_code == 403


def test_a_native_token_opens_no_owner_or_pwa_route(harness) -> None:
    token = _redeem(harness.phone, _challenge(harness)).json()["access_token"]
    auth = {"Authorization": f"Bearer {token}"}

    assert harness.lan.get("/api/nelson/native/devices", headers=auth).status_code == 401
    assert harness.lan.get("/api/mobile/app/me", headers=auth).status_code == 401
    assert harness.lan.get("/api/mobile/devices", headers=auth).status_code == 401


@pytest.mark.parametrize(
    ("base_url", "client"),
    [
        ("http://192.168.1.20:47821", ("192.168.1.55", 5000)),
        (ORIGIN, ("8.8.8.8", 5000)),
    ],
    ids=["plain-http", "off-lan"],
)
def test_redeem_needs_https_from_the_local_network(harness, base_url, client) -> None:
    issued = _challenge(harness)
    outsider = TestClient(native_listener.phone_app(), base_url=base_url, client=client)

    response = _redeem(outsider, issued)

    assert response.status_code == 403
    assert response.json()["code"] == "local_https_required"
    assert _redeem(harness.phone, issued).status_code == 200


def test_a_reused_challenge_is_gone(harness) -> None:
    issued = _challenge(harness)
    assert _redeem(harness.phone, issued).status_code == 200

    again = _redeem(harness.phone, issued)

    assert again.status_code == 410
    assert set(again.json()) == {"code", "message", "trace_id"}


def test_no_challenge_while_the_listener_is_off(harness, monkeypatch) -> None:
    monkeypatch.setattr(native_listener, "_LISTENER", None)

    response = harness.desktop.post(
        "/api/nelson/native/pair/challenge",
        json={"scopes": ["conversation.read"], "session_ids": []},
        headers=_key(),
    )

    assert response.status_code == 503


def test_idempotency_key_is_required(harness) -> None:
    response = harness.desktop.post(
        "/api/nelson/native/pair/challenge",
        json={"scopes": ["conversation.read"], "session_ids": []},
    )

    assert response.status_code == 400
    assert response.json()["code"] == "idempotency_key_required"


def test_revoke_is_owner_only_and_per_phone(harness) -> None:
    first = _redeem(harness.phone, _challenge(harness)).json()
    second = _redeem(harness.phone, _challenge(harness)).json()
    path = f"/api/nelson/native/devices/{first['device_id']}"

    assert harness.lan.delete(path, headers=_key()).status_code == 401
    assert harness.phone.delete(path, headers=_key()).status_code in {404, 405}
    assert harness.desktop.delete(path, headers=_key()).status_code == 200
    assert harness.desktop.delete(path, headers=_key()).status_code == 200
    unknown = f"/api/nelson/native/devices/{uuid.uuid4()}"
    assert harness.desktop.delete(unknown, headers=_key()).status_code == 404
    store = native_routes.get_native_grants()
    assert store.authenticate(first["access_token"]) is None
    assert store.authenticate(second["access_token"]) is not None


def test_a_pwa_pairing_code_cannot_redeem_a_native_grant(harness) -> None:
    code = harness.desktop.post("/api/mobile/pair/code").json()["code"]

    response = _redeem(harness.phone, {"challenge_id": str(uuid.uuid4()), "challenge": code})

    assert response.status_code == 410


def test_the_owner_turns_the_listener_on_and_off(harness, monkeypatch) -> None:
    calls: list[str] = []

    async def enable(hosts, context):
        calls.append("on")

    async def disable():
        calls.append("off")
        monkeypatch.setattr(native_listener, "_LISTENER", None)

    monkeypatch.setattr(native_listener, "enable", enable)
    monkeypatch.setattr(native_listener, "disable", disable)

    on = harness.desktop.put("/api/nelson/native/listener", json={"enabled": True}).json()
    off = harness.desktop.put("/api/nelson/native/listener", json={"enabled": False}).json()

    assert calls == ["on", "off"]
    assert on == {"enabled": True, "origin": ORIGIN, "certificate_sha256": "b" * 64}
    assert off == {"enabled": False, "origin": None, "certificate_sha256": None}
    assert harness.desktop.get("/api/nelson/native/listener").json()["enabled"] is False


@pytest.mark.parametrize(
    ("failure", "code"),
    [(LookupError("no_local_network"), "no_local_network"), (OSError("in use"), "listener_failed")],
)
def test_a_listener_that_cannot_start_says_why(harness, monkeypatch, failure, code) -> None:
    async def enable(hosts, context):
        raise failure

    monkeypatch.setattr(native_listener, "enable", enable)

    response = harness.desktop.put("/api/nelson/native/listener", json={"enabled": True})

    assert response.status_code == 503
    assert response.json()["code"] == code

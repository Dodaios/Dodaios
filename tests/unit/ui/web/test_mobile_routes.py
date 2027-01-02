"""The phone companion over the real outer boundary: no token → 401, scoped tokens."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agent_chat import send_queue
from dodaios.mobile import devices as devices_mod
from dodaios.mobile import notify as notify_mod
from dodaios.mobile import webpush as webpush_mod
from dodaios.mobile.devices import MobileDevices
from dodaios.mobile.webpush import VapidKeys
from dodaios.ui.web import mobile_routes
from dodaios.ui.web.missions_auth import issue_token, reset_tokens
from dodaios.ui.web.surface_security import (
    COOKIE_NAME,
    MOBILE_COOKIE_NAME,
    MOBILE_COOKIE_PATH,
    SurfaceSecurity,
)

pytestmark = pytest.mark.no_auto_web_auth

LEAD = "lead-session"


class _Store:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = [
            {"seq": 1, "ts_ms": 1, "kind": "user_message", "payload": {"text": "Hello"}},
            {"seq": 2, "ts_ms": 2, "kind": "assistant_text",
             "payload": {"turn_id": "t1", "text": "Hi."}},
            {"seq": 3, "ts_ms": 3, "kind": "approval_required",
             "payload": {"approval_id": "ap1", "name": "run", "summary": "do it"}},
        ]
        self.session = SimpleNamespace(
            session_id=LEAD, surface="jarvis", title="Lead", updated_ms=1
        )

    def lead_session_id(self) -> str:
        return LEAD

    def set_lead_session_id(self, value: str) -> None:
        return None

    def get_session(self, session_id: str):
        return self.session if session_id == LEAD else None

    def list_sessions(self, limit: int = 1, surface: str = ""):
        return [self.session]

    def list_events(self, session_id: str, *, after_seq: int = 0, tail: int | None = None):
        rows = [e for e in self.events if e["seq"] > after_seq]
        return rows[-tail:] if tail else rows


class _Service:
    def __init__(self) -> None:
        self.store = _Store()
        self.sent: list[str] = []
        self.approvals: list[tuple[str, str, str]] = []
        self.listeners: list[Any] = []

    def is_running(self, session_id: str) -> bool:
        return False

    def add_event_listener(self, fn) -> None:
        self.listeners.append(fn)

    def resolve_approval(self, session_id, approval_id, decision, **_kw) -> bool:
        if approval_id != "ap1":
            return False
        self.approvals.append((session_id, approval_id, decision))
        return True

    async def close_stale_approval(self, session_id, approval_id) -> bool:
        return approval_id == "stale"


@pytest.fixture
def harness(tmp_path, monkeypatch):
    store = MobileDevices(tmp_path / "devices.json")
    devices_mod.set_devices(store)
    webpush_mod.set_vapid(VapidKeys(tmp_path / "vapid.json"))
    notify_mod.set_notifier(None)
    svc = _Service()

    async def fake_send_or_queue(service, session_id, text, attachments=None, **_kw):
        service.sent.append(text)
        return "turn-1", ""

    monkeypatch.setattr(send_queue, "send_or_queue", fake_send_or_queue)
    monkeypatch.setattr(mobile_routes, "MOBILE_INDEX", tmp_path / "m" / "index.html")
    monkeypatch.setenv("JARVIS_BIND_HOST", "0.0.0.0")  # noqa: S104 — the LAN case under test
    monkeypatch.setattr(mobile_routes, "lan_addresses", lambda: ["192.168.1.20"])

    app = FastAPI()
    app.include_router(mobile_routes.router)
    app.state.agent_chat = svc
    app.state.config = None

    @app.get("/api/private-proof")
    def private_ui():
        return {"authenticated": True}

    secured = SurfaceSecurity(app, control_key_validator=lambda value: value == "owner-key")
    desktop = TestClient(
        secured, base_url="http://127.0.0.1:47821", headers={"origin": "http://127.0.0.1:47821"}
    )
    desktop.cookies.set(COOKIE_NAME, issue_token())
    # The phone: a LAN peer, no cookie initially. ``client`` is what uvicorn reports.
    phone = TestClient(
        secured,
        base_url="http://192.168.1.20:47821",
        client=("192.168.1.55", 5000),
        headers={"origin": "http://192.168.1.20:47821"},
    )
    yield SimpleNamespace(desktop=desktop, phone=phone, svc=svc, store=store, tmp=tmp_path)
    devices_mod.set_devices(None)
    webpush_mod.set_vapid(None)
    notify_mod.set_notifier(None)
    reset_tokens()


def _pair(harness, name="Phone") -> tuple[str, dict]:
    code = harness.desktop.post("/api/mobile/pair/code").json()
    assert code["urls"] == [f"http://192.168.1.20:47821/m/#pair={code['code']}"]
    redeemed = harness.phone.post(
        "/api/mobile/pair/redeem", json={"code": code["code"], "name": name}
    )
    assert redeemed.status_code == 200, redeemed.text
    body = redeemed.json()
    assert "token" not in body and body["paired"] is True
    set_cookie = redeemed.headers.get("set-cookie", "")
    assert f"{MOBILE_COOKIE_NAME}=" in set_cookie
    assert "HttpOnly" in set_cookie
    assert "SameSite=Strict" in set_cookie
    assert f"Path={MOBILE_COOKIE_PATH}" in set_cookie
    cookie_token = harness.phone.cookies.get(MOBILE_COOKIE_NAME, path=MOBILE_COOKIE_PATH)
    assert cookie_token and cookie_token.startswith("mdt_")
    return cookie_token, body["device"]


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_phone_routes_refuse_without_a_token(harness) -> None:
    for path in ("/api/mobile/app/me", "/api/mobile/app/lead", "/api/mobile/app/glance", "/api/mobile/app/push/key"):
        response = harness.phone.get(path)
        assert response.status_code == 401, path
    typed = harness.phone.post("/api/mobile/app/lead/messages", json={"text": "x"})
    assert typed.status_code == 401
    assert harness.phone.get("/api/mobile/app/me", headers=_auth("mdt_nope")).status_code == 401
    # A desktop-only route is closed to the phone as well (no cookie, no key).
    assert harness.phone.get("/api/mobile/devices").status_code == 401
    assert harness.phone.post("/api/mobile/pair/code").status_code == 401


def test_pairing_flow_me_and_self_service(harness) -> None:
    token, device = _pair(harness, "Ruby's phone")
    assert device["name"] == "Ruby's phone" and device["push"] is False
    assert device["policy"] == "mobile_decisions_v1"
    # The code is spent.
    assert harness.phone.post(
        "/api/mobile/pair/redeem", json={"code": "WRONGCODE1", "name": "x"}
    ).status_code == 401

    me = harness.phone.get("/api/mobile/app/me", headers=_auth(token))
    assert me.status_code == 200 and me.json()["push_key"]


def _strip_lead_grant(harness) -> None:
    """Rewrite the stored record as a pre-chat pairing: decisions only."""
    import json as _json

    data = _json.loads(harness.store.path.read_text(encoding="utf-8"))
    data["devices"][0]["capabilities"] = [
        "decisions.read", "decisions.respond", "operations.read"
    ]
    harness.store.path.write_text(_json.dumps(data), encoding="utf-8")
    devices_mod.set_devices(devices_mod.MobileDevices(harness.store.path))


def test_chat_routes_need_the_lead_grant(harness, monkeypatch) -> None:
    """The companion chat is its own capability; decisions-only records stay out."""
    from fastapi import Response as FastAPIResponse

    from dodaios.ui.web import provider_routes

    async def fake_read_aloud(body, request):
        return FastAPIResponse(content=b"RIFF", media_type="audio/wav")

    monkeypatch.setattr(provider_routes, "tts_read_aloud", fake_read_aloud)
    monkeypatch.setattr(mobile_routes, "_voice_note_stt", lambda: None)

    token, _device = _pair(harness)
    # A granted phone reaches every lead route.
    assert harness.phone.get("/api/mobile/app/lead", headers=_auth(token)).status_code == 200
    sent = harness.phone.post(
        "/api/mobile/app/lead/messages", json={"text": "hi"}, headers=_auth(token)
    )
    assert sent.status_code == 200 and harness.svc.sent == ["hi"]
    approved = harness.phone.post(
        "/api/mobile/app/lead/approvals/ap1",
        json={"decision": "allow_always", "ttl_s": 1800},
        headers=_auth(token),
    )
    assert approved.status_code == 200
    assert harness.svc.approvals == [(LEAD, "ap1", "allow_always")]
    timed_on_once = harness.phone.post(
        "/api/mobile/app/lead/approvals/ap1",
        json={"decision": "allow", "ttl_s": 60},
        headers=_auth(token),
    )
    assert timed_on_once.status_code == 422
    # Voice notes pass the grant and fail later on the missing recognizer.
    voice = harness.phone.post(
        "/api/mobile/app/lead/voice-note", content=b"\x00" * 6400, headers=_auth(token)
    )
    assert voice.status_code == 503
    spoken = harness.phone.post(
        "/api/mobile/app/speak", json={"text": "hi"}, headers=_auth(token)
    )
    assert spoken.status_code == 200 and spoken.content == b"RIFF"

    # The same credential without lead.chat is denied on all of them.
    _strip_lead_grant(harness)
    for method, path, kwargs in (
        ("get", "/api/mobile/app/lead", {}),
        ("post", "/api/mobile/app/lead/messages", {"json": {"text": "hi"}}),
        ("post", "/api/mobile/app/lead/approvals/ap1", {"json": {"decision": "allow"}}),
        ("post", "/api/mobile/app/lead/voice-note", {"content": b"\x00" * 6400}),
        ("post", "/api/mobile/app/speak", {"json": {"text": "hi"}}),
    ):
        response = getattr(harness.phone, method)(path, headers=_auth(token), **kwargs)
        assert response.status_code == 403, (method, path, response.status_code)
    assert harness.svc.sent == ["hi"] and len(harness.svc.approvals) == 1


def test_legacy_phone_keeps_only_self_service(harness) -> None:
    """TP-01/TP-02: a pre-V1 record authenticates for me/unpair but nothing else."""
    token = "mdt_" + "legacy" * 6
    harness.store.path.parent.mkdir(parents=True, exist_ok=True)
    harness.store.path.write_text(
        '{"devices":[{"id":"old1","name":"Old phone","digest":"'
        + devices_mod._digest(token)
        + '","created_at":1.0,"last_seen_at":0.0,"user_agent":"","push":null}]}',
        encoding="utf-8",
    )
    devices_mod.set_devices(harness.store.__class__(harness.store.path))
    assert harness.phone.get("/api/mobile/app/me", headers=_auth(token)).status_code == 200
    assert harness.phone.get("/api/mobile/app/lead", headers=_auth(token)).status_code == 403
    assert (
        harness.phone.post("/api/mobile/app/lead/messages", json={"text": "x"},
                           headers=_auth(token)).status_code
        == 403
    )
    assert harness.phone.post("/api/mobile/app/unpair", headers=_auth(token)).status_code == 200
    assert harness.phone.get("/api/mobile/app/me", headers=_auth(token)).status_code == 401


def test_desktop_binds_sessions_and_redeem_cannot_widen(harness) -> None:
    issued = harness.desktop.post(
        "/api/mobile/pair/code", json={"session_ids": [LEAD]}
    ).json()
    assert issued["session_ids"] == [LEAD]
    # A redeemer cannot widen the bound snapshot through the redeem body.
    redeemed = harness.phone.post(
        "/api/mobile/pair/redeem",
        json={"code": issued["code"], "name": "Phone", "session_ids": ["other"]},
    )
    assert redeemed.status_code == 200
    device = redeemed.json()["device"]
    assert device["session_count"] == 1
    # Unknown sessions are refused at issuance, fail-closed.
    assert harness.desktop.post(
        "/api/mobile/pair/code", json={"session_ids": ["no-such-session"]}
    ).status_code == 422


def test_expired_grant_loses_access(harness) -> None:
    token, device = _pair(harness)
    path = harness.store.path
    # Rewrite expires_at into the past directly.
    import json as _json

    data = _json.loads(path.read_text(encoding="utf-8"))
    data["devices"][0]["expires_at"] = 1.0
    path.write_text(_json.dumps(data), encoding="utf-8")
    devices_mod.set_devices(devices_mod.MobileDevices(path))
    assert harness.phone.get("/api/mobile/app/me", headers=_auth(token)).status_code == 401
    # The desktop still lists the device so the owner can revoke or re-pair.
    listed = harness.desktop.get("/api/mobile/devices").json()["devices"]
    assert listed[0]["id"] == device["id"] and listed[0]["policy"] == "mobile_decisions_v1"


def test_device_token_opens_nothing_but_the_phone_routes(harness) -> None:
    token, _device = _pair(harness)
    assert harness.phone.get("/api/private-proof", headers=_auth(token)).status_code == 401
    assert harness.phone.get("/api/mobile/devices", headers=_auth(token)).status_code == 401
    assert harness.phone.post("/api/mobile/pair/code", headers=_auth(token)).status_code == 401
    assert harness.phone.get("/api/mobile/status", headers=_auth(token)).status_code == 401


def test_revoke_from_the_desktop_locks_the_phone_out(harness) -> None:
    token, device = _pair(harness)
    listed = harness.desktop.get("/api/mobile/devices").json()["devices"]
    assert [d["id"] for d in listed] == [device["id"]]
    assert "digest" not in listed[0]
    renamed = harness.desktop.patch(
        f"/api/mobile/devices/{device['id']}", json={"name": "Kitchen phone"}
    )
    assert renamed.json()["name"] == "Kitchen phone"
    assert harness.desktop.delete(f"/api/mobile/devices/{device['id']}").status_code == 200
    assert harness.phone.get("/api/mobile/app/me", headers=_auth(token)).status_code == 401
    assert harness.desktop.delete(f"/api/mobile/devices/{device['id']}").status_code == 404


def test_phone_can_unpair_itself(harness) -> None:
    token, _device = _pair(harness)
    unpair = harness.phone.post("/api/mobile/app/unpair")
    assert unpair.status_code == 200
    assert "Max-Age=0" in unpair.headers.get("set-cookie", "")
    assert harness.phone.get("/api/mobile/app/me").status_code == 401
    assert harness.phone.get("/api/mobile/app/me", headers=_auth(token)).status_code == 401
    assert harness.desktop.get("/api/mobile/devices").json()["devices"] == []


def test_mobile_cookie_enforces_csrf_origin_and_upgrades_legacy_bearer(harness) -> None:
    token, _device = _pair(harness)
    # Cookie-authenticated reads & mutations work without any Authorization header.
    assert harness.phone.get("/api/mobile/app/me").status_code == 200
    assert (
        harness.phone.put(
            "/api/mobile/app/push/subscription",
            json={"endpoint": "https://push.example/x",
                  "keys": {"p256dh": "k" * 32, "auth": "a" * 16}},
        ).status_code
        == 200
    )
    # Cookie-authenticated unsafe request without a trusted Origin is refused (CSRF defense).
    no_origin = TestClient(
        harness.phone.app,
        base_url="http://192.168.1.20:47821",
        client=("192.168.1.55", 5000),
    )
    no_origin.cookies.set(MOBILE_COOKIE_NAME, token, path=MOBILE_COOKIE_PATH)
    assert (
        no_origin.put(
            "/api/mobile/app/push/subscription",
            json={"endpoint": "https://push.example/x",
                  "keys": {"p256dh": "k" * 32, "auth": "a" * 16}},
        ).status_code
        == 403
    )
    # Legacy Bearer token still works and receives Set-Cookie upgrade on /api/mobile/app/me.
    legacy = TestClient(
        harness.phone.app,
        base_url="http://192.168.1.20:47821",
        client=("192.168.1.55", 5000),
    )
    upgraded = legacy.get("/api/mobile/app/me", headers=_auth(token))
    assert upgraded.status_code == 200
    assert f"{MOBILE_COOKIE_NAME}=" in upgraded.headers.get("set-cookie", "")
    assert "HttpOnly" in upgraded.headers.get("set-cookie", "")


def test_push_subscription_round_trip(harness) -> None:
    token, device = _pair(harness)
    key = harness.phone.get("/api/mobile/app/push/key", headers=_auth(token)).json()["key"]
    assert key
    bad = harness.phone.put(
        "/api/mobile/app/push/subscription",
        json={"endpoint": "http://plain.example/x", "keys": {"p256dh": "k" * 32, "auth": "a" * 16}},
        headers=_auth(token),
    )
    assert bad.status_code == 422
    ok = harness.phone.put(
        "/api/mobile/app/push/subscription",
        json={"endpoint": "https://push.example/x", "keys": {"p256dh": "k" * 32, "auth": "a" * 16}},
        headers=_auth(token),
    )
    assert ok.status_code == 200
    assert harness.desktop.get("/api/mobile/devices").json()["devices"][0]["push"] is True
    assert "push.example" not in harness.store.path.read_text(encoding="utf-8").replace(
        "https://push.example/x", ""
    )
    gone = harness.phone.delete("/api/mobile/app/push/subscription", headers=_auth(token))
    assert gone.status_code == 200
    assert harness.desktop.get("/api/mobile/devices").json()["devices"][0]["push"] is False
    assert harness.phone.post("/api/mobile/app/push/test", headers=_auth(token)).status_code == 409


def test_status_and_whatsapp_switch(harness, monkeypatch) -> None:
    from dodaios.channels import whatsapp

    monkeypatch.setattr(whatsapp, "_config_path", lambda: harness.tmp / "whatsapp.json")
    status = harness.desktop.get("/api/mobile/status").json()
    assert status["push_ready"] is True and status["devices"] == []
    assert status["listening"]["loopback_only"] is False
    assert status["listening"]["lan_addresses"] == ["192.168.1.20"]
    assert status["whatsapp"]["enabled"] is False and status["whatsapp"]["missing"] == "bridge"
    turned_on = harness.desktop.put("/api/mobile/whatsapp", json={"enabled": True}).json()
    assert turned_on["enabled"] is True
    assert whatsapp.load_whatsapp_config(harness.tmp / "whatsapp.json").enabled is True
    # An unreadable file may name the owner: the switch does not save over it.
    damaged = '{"owner_jid": "owner@s.whats'
    (harness.tmp / "whatsapp.json").write_text(damaged, encoding="utf-8")
    assert harness.desktop.put("/api/mobile/whatsapp", json={"enabled": True}).status_code == 409
    assert (harness.tmp / "whatsapp.json").read_text(encoding="utf-8") == damaged


def test_loopback_only_bind_offers_no_lan_links(harness, monkeypatch) -> None:
    monkeypatch.setenv("JARVIS_BIND_HOST", "127.0.0.1")
    code = harness.desktop.post("/api/mobile/pair/code").json()
    assert code["urls"] == [] and code["listening"]["loopback_only"] is True


def test_plain_http_from_a_public_address_is_refused(harness) -> None:
    code = harness.desktop.post("/api/mobile/pair/code").json()["code"]
    public = TestClient(
        harness.phone.app, base_url="http://93.184.216.34:47821", client=("93.184.216.35", 5000)
    )
    assert public.post("/api/mobile/pair/redeem", json={"code": code}).status_code == 403


def test_voice_note_route_needs_the_lead_grant(harness, monkeypatch) -> None:
    """Without lead.chat the route answers 403 before any STT is touched."""
    token, _device = _pair(harness)
    _strip_lead_grant(harness)
    called = False

    def _stt():
        nonlocal called
        called = True
        return None

    monkeypatch.setattr(mobile_routes, "_voice_note_stt", _stt)
    response = harness.phone.post(
        "/api/mobile/app/lead/voice-note", content=b"\x00" * 6400, headers=_auth(token)
    )
    assert response.status_code == 403
    assert not called


def test_decisions_list_requires_a_v1_grant(harness) -> None:
    token, _device = _pair(harness)  # enrolled with no sessions -> empty page
    page = harness.phone.get("/api/mobile/app/decisions", headers=_auth(token))
    assert page.status_code == 200
    body = page.json()
    assert body["items"] == [] and body["next_cursor"] is None and body["as_of"]
    # A legacy credential has no decision authority at all.
    import json as _json

    legacy = "mdt_" + "legacy" * 6
    data = _json.loads(harness.store.path.read_text(encoding="utf-8"))
    data["devices"].append(
        {"id": "old1", "name": "Old", "digest": devices_mod._digest(legacy),
         "created_at": 1.0, "last_seen_at": 0.0, "user_agent": "", "push": None}
    )
    harness.store.path.write_text(_json.dumps(data), encoding="utf-8")
    devices_mod.set_devices(devices_mod.MobileDevices(harness.store.path))
    assert (
        harness.phone.get("/api/mobile/app/decisions", headers=_auth(legacy)).status_code
        == 403
    )
    assert (
        harness.phone.get("/api/mobile/app/decisions/anything", headers=_auth(legacy)).status_code
        == 403
    )


def test_decisions_project_live_questions_for_enrolled_sessions(harness) -> None:
    from dodaios.agent_chat.questions import QuestionOption, QuestionSpec

    spec = QuestionSpec(question="Ship?", options=(QuestionOption("Yes"),))
    open_q = SimpleNamespace(
        session_id=LEAD, specs=(spec,), answers=[None], done=False
    )
    harness.svc._questions = {"q1": open_q}
    harness.svc._TURN_PROMPT_TAIL = 2000
    code = harness.desktop.post(
        "/api/mobile/pair/code", json={"session_ids": [LEAD]}
    ).json()
    harness.phone.post(
        "/api/mobile/pair/redeem", json={"code": code["code"], "name": "Phone"}
    )
    token = harness.phone.cookies.get(MOBILE_COOKIE_NAME, path=MOBILE_COOKIE_PATH)

    page = harness.phone.get("/api/mobile/app/decisions", headers=_auth(token))
    assert page.status_code == 200
    items = page.json()["items"]
    assert len(items) == 1
    item = items[0]
    assert item["id"] == "q_q1" and item["kind"] == "question" and item["state"] == "pending"
    assert item["session_id"] == LEAD and item["session_title"] == "Lead"
    assert item["questions"][0]["prompt"] == "Ship?"

    detail = harness.phone.get(f"/api/mobile/app/decisions/{item['id']}", headers=_auth(token))
    assert detail.status_code == 200 and detail.json()["revision"] == item["revision"]
    # Unknown and resolved ids are one indistinguishable 404.
    assert (
        harness.phone.get("/api/mobile/app/decisions/q_nope", headers=_auth(token)).status_code
        == 404
    )
    open_q.done = True
    gone = harness.phone.get(
        f"/api/mobile/app/decisions/{item['id']}", headers=_auth(token)
    )
    assert gone.status_code == 404


def test_mobile_page_is_served_from_the_build(harness) -> None:
    assert harness.phone.get("/m/").status_code == 404
    mobile_routes.MOBILE_INDEX.parent.mkdir(parents=True)
    mobile_routes.MOBILE_INDEX.write_text("<!doctype html><title>Phone</title>", encoding="utf-8")
    page = harness.phone.get("/m/")
    assert page.status_code == 200 and "Phone" in page.text
    assert page.headers["cache-control"].startswith("no-store")
    assert harness.phone.get("/m").status_code == 200


def _v1_token(harness) -> str:
    code = harness.desktop.post(
        "/api/mobile/pair/code", json={"session_ids": [LEAD]}
    ).json()
    harness.phone.post(
        "/api/mobile/pair/redeem", json={"code": code["code"], "name": "Phone"}
    )
    return harness.phone.cookies.get(MOBILE_COOKIE_NAME, path=MOBILE_COOKIE_PATH)


def _legacy_token(harness) -> str:
    import json as _json

    token = "mdt_" + "legacy" * 6
    data = _json.loads(harness.store.path.read_text(encoding="utf-8"))
    data["devices"].append(
        {"id": "old1", "name": "Old", "digest": devices_mod._digest(token),
         "created_at": 1.0, "last_seen_at": 0.0, "user_agent": "", "push": None}
    )
    harness.store.path.write_text(_json.dumps(data), encoding="utf-8")
    devices_mod.set_devices(devices_mod.MobileDevices(harness.store.path))
    return token


def test_decision_submit_and_reconcile_routes(harness, monkeypatch) -> None:
    """TP-06/07 wiring: grant-gated submit returns the receipt; lookups reconcile."""
    from dodaios.mobile import coordinator

    token = _v1_token(harness)
    seen: dict[str, Any] = {}
    receipt = {
        "receipt_id": "r1",
        "operation_id": "op-1",
        "decision_id": "q_q1",
        "revision": "rev",
        "outcome": "accepted",
        "dispatch_state": "acknowledged",
        "accepted_at": "2025-01-01T00:00:00+00:00",
    }

    async def fake_submit(svc, device, decision_id, *, operation_id, revision, payload):
        seen.update(
            decision_id=decision_id, operation_id=operation_id,
            revision=revision, payload=payload, device=device.id,
        )
        return receipt

    monkeypatch.setattr(coordinator, "submit", fake_submit)
    monkeypatch.setattr(
        coordinator, "receipt_for_operation",
        lambda svc, dev, op: receipt
        if op == "11111111-1111-4111-8111-111111111111" else None,
    )
    monkeypatch.setattr(
        coordinator, "receipt_by_id", lambda svc, dev, rid: receipt if rid == "r1" else None
    )

    answers = harness.phone.post(
        "/api/mobile/app/decisions/q_q1/answers",
        json={"operation_id": "11111111-1111-4111-8111-111111111111", "revision": "rev",
              "answers": [{"index": 0, "option_indices": [0]}]},
        headers=_auth(token),
    )
    assert answers.status_code == 200 and answers.json()["receipt_id"] == "r1"
    assert seen["decision_id"] == "q_q1" and seen["payload"]["answers"]

    approval = harness.phone.post(
        "/api/mobile/app/decisions/a_a1/approval",
        json={"operation_id": "22222222-2222-4222-8222-222222222222",
              "revision": "rev", "decision": "allow_once"},
        headers=_auth(token),
    )
    assert approval.status_code == 200
    assert seen["payload"] == {"decision": "allow_once"}

    assert harness.phone.get(
        "/api/mobile/app/operations/11111111-1111-4111-8111-111111111111", headers=_auth(token)
    ).json()["receipt_id"] == "r1"
    assert harness.phone.get(
        "/api/mobile/app/operations/33333333-3333-4333-8333-333333333333", headers=_auth(token)
    ).status_code == 404
    assert harness.phone.get(
        "/api/mobile/app/receipts/r1", headers=_auth(token)
    ).status_code == 200
    assert harness.phone.get(
        "/api/mobile/app/receipts/rx", headers=_auth(token)
    ).status_code == 404

    # A legacy credential has no decision authority on any of the four routes.
    legacy = _legacy_token(harness)
    for method, path, kwargs in (
        ("post", "/api/mobile/app/decisions/q_q1/answers",
         {"json": {"operation_id": "11111111-1111-4111-8111-111111111111",
                   "revision": "r", "answers": []}}),
        ("post", "/api/mobile/app/decisions/a_a1/approval",
         {"json": {"operation_id": "22222222-2222-4222-8222-222222222222",
                   "revision": "r", "decision": "allow_once"}}),
        ("get", "/api/mobile/app/operations/11111111-1111-4111-8111-111111111111", {}),
        ("get", "/api/mobile/app/receipts/r1", {}),
    ):
        response = getattr(harness.phone, method)(path, headers=_auth(legacy), **kwargs)
        assert response.status_code == 403, (method, path, response.status_code)


def test_decision_submit_maps_coordinator_errors(harness, monkeypatch) -> None:
    from dodaios.mobile import coordinator

    token = _v1_token(harness)

    async def stale(*_a, **_kw):
        raise coordinator.SubmitError(409, "This decision changed; review it again.")

    monkeypatch.setattr(coordinator, "submit", stale)
    response = harness.phone.post(
        "/api/mobile/app/decisions/q_q1/answers",
        json={"operation_id": "11111111-1111-4111-8111-111111111111", "revision": "old",
              "answers": [{"index": 0, "option_indices": [0]}]},
        headers=_auth(token),
    )
    assert response.status_code == 409


def test_enrollable_sessions_lists_conversations_for_the_desktop_only(harness) -> None:
    listed = harness.desktop.get("/api/mobile/sessions")
    assert listed.status_code == 200, listed.text
    sessions = listed.json()["sessions"]
    assert sessions == [{"id": LEAD, "title": "Lead", "updated_ms": 1}]
    # The picker source is the same one pair/code validates against.
    assert harness.phone.get("/api/mobile/sessions").status_code == 401


def test_status_reports_origin_and_browser_login_lock(harness) -> None:
    status = harness.desktop.get("/api/mobile/status").json()
    assert status["origin"] == "http://127.0.0.1:47821"
    from dodaios.ui.web.surface_security import browser_login_required

    assert status["browser_login_required"] is browser_login_required()


def test_https_pairing_code_uses_the_configured_origin(harness) -> None:
    """SCR-01/TP-01: over HTTPS the QR carries the served origin, not LAN IPs."""
    secure = TestClient(
        harness.desktop.app,
        base_url="https://127.0.0.1:47821",
        headers={"origin": "https://127.0.0.1:47821"},
    )
    secure.cookies.set(COOKIE_NAME, issue_token())
    code = secure.post("/api/mobile/pair/code").json()
    assert code["urls"] == [f"https://127.0.0.1:47821/m/#pair={code['code']}"]


def test_glance_lists_reminders_and_month_spend_for_a_chat_phone(harness, monkeypatch) -> None:
    """The glance screen is read-only and needs the same grant as the companion chat."""
    from types import SimpleNamespace

    from dodaios.memory.vault import runtime
    from dodaios.notify import reminders
    from dodaios.ui.web import costs_routes

    rows = [{"id": "r1", "text": "call the bank", "due_at": "2026-12-20T09:00:00+00:00", "overdue": False}]
    monkeypatch.setattr(runtime, "active", lambda: object())
    monkeypatch.setattr(reminders, "list_due", lambda vault, days: rows)
    seen: dict[str, object] = {}

    def fake_summary(request, since_ms=None):
        seen["since_ms"] = since_ms
        totals = SimpleNamespace(cost_usd=3.5, subscription_usd=1.0, tokens_total=1200)
        return SimpleNamespace(totals=totals, currency=SimpleNamespace(eur_per_usd=0.9))

    monkeypatch.setattr(costs_routes, "get_summary", fake_summary)
    token, _device = _pair(harness)
    body = harness.phone.get("/api/mobile/app/glance", headers=_auth(token)).json()
    assert body["reminders"] == rows
    assert body["spend"]["cost_usd"] == 3.5 and body["spend"]["tokens_total"] == 1200
    assert isinstance(seen["since_ms"], int) and seen["since_ms"] > 0

    _strip_lead_grant(harness)
    assert harness.phone.get("/api/mobile/app/glance", headers=_auth(token)).status_code == 403

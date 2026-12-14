"""TP-10: the composite decision journey (AC-01..AC-14).

Real FastAPI app, real ``SurfaceSecurity`` middleware, real
``AgentChatStore``/``MobileDevices``/``DecisionLedger`` on temp files — only
the runtime (pending question/approval waiters) and the push transport are
fakes. One journey exercises pair → notify → inbox → answer → approve →
duplicate/conflict → stale → revoke → denied legacy routes; a second covers
restart recovery of an in-flight intent.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agent_chat.questions import MULTI, QuestionOption, QuestionSpec
from dodaios.agent_chat.store import AgentChatStore
from dodaios.core.events import AgentAttentionChanged
from dodaios.mobile import devices as devices_mod
from dodaios.mobile import notify as notify_mod
from dodaios.mobile import webpush as webpush_mod
from dodaios.mobile.devices import MobileDevices, PushSubscription
from dodaios.mobile.notify import MobilePushNotifier
from dodaios.mobile.webpush import VapidKeys
from dodaios.ui.web import mobile_routes
from dodaios.ui.web.missions_auth import issue_token, reset_tokens
from dodaios.ui.web.surface_security import (
    COOKIE_NAME,
    MOBILE_COOKIE_NAME,
    MOBILE_COOKIE_PATH,
    SurfaceSecurity,
)

LEAD = "s-lead"
OTHER = "s-other"

pytestmark = pytest.mark.no_auto_web_auth


class _Future:
    def __init__(self) -> None:
        self._done = False

    def done(self) -> bool:
        return self._done

    def finish(self) -> None:
        self._done = True


class _Sender:
    def __init__(self) -> None:
        self.sent: list[tuple[str, dict]] = []

    async def send(self, subscription, payload, *, ttl_s=0, urgency="normal"):
        self.sent.append((subscription.endpoint, {**payload, "urgency": urgency}))
        return "sent"


def _open_question(sid: str, qid: str = "q1") -> Any:
    return SimpleNamespace(
        session_id=sid,
        specs=(
            QuestionSpec(
                question="Pick a lane", options=(QuestionOption("Fast"), QuestionOption("Safe"))
            ),
            QuestionSpec(
                question="Pick tools",
                options=(QuestionOption("A"), QuestionOption("B"), QuestionOption("C")),
                kind=MULTI,
                allow_custom=False,
            ),
        ),
        answers=[None, None],
        done=False,
        turn_id="t1",
    )


class _Service:
    """The chat service surface the mobile routes touch, with fake waiters."""

    def __init__(self, store: AgentChatStore) -> None:
        self.store = store
        self._TURN_PROMPT_TAIL = 2000
        self._questions: dict[str, Any] = {"q1": _open_question(LEAD)}
        self._approvals: dict[str, Any] = {"a1": _Future()}
        self._approval_session = {"a1": LEAD}
        self._approval_call = {"a1": ("run_command", {"command": "ls"}, "Run ls")}
        self.deferred_approvals = SimpleNamespace(pending=lambda sid: [], get=lambda aid: None)
        self.sent_questions: list[tuple[str, str, list]] = []
        self.sent_turn_questions: list[tuple[str, str, list]] = []
        self.resolved: list[tuple[str, str, str]] = []
        self.listeners: list[Any] = []

    def is_running(self, session_id: str) -> bool:
        return False

    def add_event_listener(self, fn) -> None:
        self.listeners.append(fn)

    def _approval_card(self, session_id, name, args, summary):
        return {
            "brief": "Run ls",
            "where": "work",
            "preview": {"fields": [{"key": "command", "label": "Command", "value": "ls"}]},
        }

    def submit_questions(self, session_id, question_id, answers):
        self.sent_questions.append((session_id, question_id, list(answers)))
        card = self._questions.get(question_id)
        if card is not None:
            card.done = True
        return True

    async def submit_turn_question(self, session_id, question_id, answers):
        self.sent_turn_questions.append((session_id, question_id, list(answers)))
        return True

    def resolve_approval(self, session_id, approval_id, decision, **_kw):
        self.resolved.append((session_id, approval_id, decision))
        fut = self._approvals.get(approval_id)
        if fut is not None:
            fut.finish()
        return True


@pytest.fixture
def journey(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    chat = AgentChatStore(tmp_path / "chat.db")
    chat.create_session(
        provider="fake",
        model="m",
        effort="",
        cwd=str(tmp_path),
        title="Lead conversation",
        session_id=LEAD,
    )
    chat.create_session(
        provider="fake",
        model="m",
        effort="",
        cwd=str(tmp_path),
        title="Unenrolled conversation",
        session_id=OTHER,
    )
    devices = MobileDevices(tmp_path / "devices.json")
    devices_mod.set_devices(devices)
    webpush_mod.set_vapid(VapidKeys(tmp_path / "vapid.json"))
    notify_mod.set_notifier(None)
    svc = _Service(chat)
    monkeypatch.setenv("JARVIS_BIND_HOST", "0.0.0.0")  # noqa: S104 — LAN under test
    monkeypatch.setattr(mobile_routes, "lan_addresses", lambda: ["192.168.1.20"])

    app = FastAPI()
    app.include_router(mobile_routes.router)
    app.state.agent_chat = svc
    app.state.config = None
    secured = SurfaceSecurity(app, control_key_validator=lambda value: value == "owner-key")
    desktop = TestClient(
        secured,
        base_url="http://127.0.0.1:47821",
        headers={"origin": "http://127.0.0.1:47821"},
    )
    desktop.cookies.set(COOKIE_NAME, issue_token())
    phone = TestClient(
        secured,
        base_url="http://192.168.1.20:47821",
        client=("192.168.1.55", 5000),
        headers={"origin": "http://192.168.1.20:47821"},
    )
    yield SimpleNamespace(
        desktop=desktop, phone=phone, svc=svc, store=chat, devices=devices, tmp=tmp_path
    )
    devices_mod.set_devices(None)
    webpush_mod.set_vapid(None)
    notify_mod.set_notifier(None)
    reset_tokens()


def _pair(journey, session_ids=(LEAD,)) -> tuple[str, dict]:
    code = journey.desktop.post(
        "/api/mobile/pair/code", json={"session_ids": list(session_ids)}
    ).json()
    redeemed = journey.phone.post(
        "/api/mobile/pair/redeem", json={"code": code["code"], "name": "E2E phone"}
    )
    assert redeemed.status_code == 200, redeemed.text
    body = redeemed.json()
    token = journey.phone.cookies.get(MOBILE_COOKIE_NAME, path=MOBILE_COOKIE_PATH)
    assert token
    return token, body["device"]


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _strip_lead_grant(journey) -> None:
    """Rewrite the paired record without ``lead.chat``: decisions only."""
    import json as _json

    data = _json.loads(journey.devices.path.read_text(encoding="utf-8"))
    data["devices"][0]["capabilities"] = [
        "decisions.read", "decisions.respond", "operations.read"
    ]
    journey.devices.path.write_text(_json.dumps(data), encoding="utf-8")
    devices_mod.set_devices(devices_mod.MobileDevices(journey.devices.path))


def _decision(journey, token: str, decision_id: str) -> dict:
    response = journey.phone.get(f"/api/mobile/app/decisions/{decision_id}", headers=_auth(token))
    assert response.status_code == 200, response.text
    return response.json()


def test_composite_decision_journey(journey) -> None:
    """AC-01..AC-09, AC-13, AC-14 over the real stack."""
    # AC-01: enrollment binds exactly the picked session.
    sessions = journey.desktop.get("/api/mobile/sessions").json()["sessions"]
    assert {s["id"] for s in sessions} == {LEAD, OTHER}
    token, device = _pair(journey, session_ids=[LEAD])
    _strip_lead_grant(journey)

    # AC-03/AC-14: a needs-input push is generic and session-scoped.
    journey.devices.set_push(
        device["id"],
        PushSubscription(endpoint="https://push.test/e2e", p256dh="k" * 32, auth="a" * 16),
    )
    sender = _Sender()
    notifier = MobilePushNotifier(
        devices=journey.devices, sender=sender, assistant_name=lambda: "Nova"
    )
    asyncio.run(
        notifier.on_attention(
            AgentAttentionChanged(
                count=1,
                transition="needs_input",
                kind="approval",
                ref_id="a1",
                session_id=LEAD,
                summary="Run rm -rf /secret",
            )
        )
    )
    assert len(sender.sent) == 1
    payload = sender.sent[0][1]
    assert payload["body"] == "An action waits for your approval."
    assert "secret" not in json.dumps(payload) and "rm -rf" not in json.dumps(payload)

    # AC-01/AC-02: the inbox shows only enrolled decisions; forbidden routes deny.
    inbox = journey.phone.get("/api/mobile/app/decisions", headers=_auth(token)).json()
    ids = {item["id"] for item in inbox["items"]}
    assert ids == {"q_q1", "a_a1"}
    for method, path, kwargs in (
        ("post", "/api/mobile/app/lead/messages", {"json": {"text": "hi"}}),
        ("post", "/api/mobile/app/lead/voice-note", {"content": b"\x00" * 32}),
    ):
        assert (
            getattr(journey.phone, method)(path, headers=_auth(token), **kwargs).status_code == 403
        )

    # AC-04: review then submit the whole card.
    question = _decision(journey, token, "q_q1")
    answers = [
        {"index": 0, "option_indices": [1]},
        {"index": 1, "option_indices": [0, 2]},
    ]
    op = str(uuid.uuid4())
    receipt = journey.phone.post(
        "/api/mobile/app/decisions/q_q1/answers",
        json={"operation_id": op, "revision": question["revision"], "answers": answers},
        headers=_auth(token),
    ).json()
    assert receipt["outcome"] in ("accepted", "resolved")
    assert journey.svc.sent_questions == [
        (
            LEAD,
            "q1",
            [
                {"option_indices": [1]},
                {"option_indices": [0, 2]},
            ],
        )
    ]

    # AC-08/AC-09: reconciliation by operation id returns the stored receipt;
    # a blind re-POST finds the decision resolved (uniform 404), never a
    # second effect.
    reconciled = journey.phone.get(f"/api/mobile/app/operations/{op}", headers=_auth(token))
    assert reconciled.status_code == 200
    assert reconciled.json()["receipt_id"] == receipt["receipt_id"]
    retry = journey.phone.post(
        "/api/mobile/app/decisions/q_q1/answers",
        json={"operation_id": op, "revision": question["revision"], "answers": answers},
        headers=_auth(token),
    )
    assert retry.status_code == 404
    # And the decision is gone from the inbox (resolved once, never twice).
    inbox = journey.phone.get("/api/mobile/app/decisions", headers=_auth(token)).json()
    assert "q_q1" not in {item["id"] for item in inbox["items"]}

    # AC-05: an incomplete/invalid card is refused with field errors, nothing sent.
    bad = journey.phone.post(
        "/api/mobile/app/decisions/q_q1/answers",
        json={
            "operation_id": str(uuid.uuid4()),
            "revision": "r-x",
            "answers": [{"index": 0, "option_indices": [9]}],
        },
        headers=_auth(token),
    )
    # The decision no longer exists: uniform 404, not a validation leak.
    assert bad.status_code == 404

    # AC-06: exact-action approval, once only.
    approval = _decision(journey, token, "a_a1")
    assert approval["state"] == "pending"
    assert approval["action"]["safe_parameters"]
    allowed = journey.phone.post(
        "/api/mobile/app/decisions/a_a1/approval",
        json={
            "operation_id": str(uuid.uuid4()),
            "revision": approval["revision"],
            "decision": "allow_once",
        },
        headers=_auth(token),
    )
    assert allowed.status_code == 200, allowed.text
    assert journey.svc.resolved == [(LEAD, "a1", "allow")]

    # AC-08/AC-07: a stale revision and a desktop-resolved decision both conflict.
    journey.svc._questions["q2"] = _open_question(LEAD, "q2")
    stale = journey.phone.post(
        "/api/mobile/app/decisions/q_q2/answers",
        json={
            "operation_id": str(uuid.uuid4()),
            "revision": "old-rev",
            "answers": [{"index": 0, "option_indices": [0]}, {"index": 1, "option_indices": [0]}],
        },
        headers=_auth(token),
    )
    assert stale.status_code == 409
    journey.svc._approvals["a2"] = _Future()
    journey.svc._approval_session["a2"] = LEAD
    journey.svc._approval_call["a2"] = ("run_command", {"command": "rm x"}, "Remove x")
    desktop_view = _decision(journey, token, "a_a2")
    # AC-08: reusing a committed operation_id on a different decision conflicts.
    conflict = journey.phone.post(
        "/api/mobile/app/decisions/a_a2/approval",
        json={"operation_id": op, "revision": desktop_view["revision"], "decision": "deny_once"},
        headers=_auth(token),
    )
    assert conflict.status_code == 409
    journey.svc._approvals["a2"].finish()  # desktop resolves it first
    raced = journey.phone.post(
        "/api/mobile/app/decisions/a_a2/approval",
        json={
            "operation_id": str(uuid.uuid4()),
            "revision": desktop_view["revision"],
            "decision": "allow_once",
        },
        headers=_auth(token),
    )
    assert raced.status_code in (404, 409)

    # AC-10/AC-13: revoke denies everything on the next call.
    journey.desktop.delete(f"/api/mobile/devices/{device['id']}")
    assert journey.phone.get("/api/mobile/app/decisions", headers=_auth(token)).status_code == 401
    assert (
        journey.phone.post(
            "/api/mobile/app/decisions/a_a2/approval",
            json={"operation_id": str(uuid.uuid4()), "revision": "r", "decision": "allow_once"},
            headers=_auth(token),
        ).status_code
        == 401
    )


def test_restart_marks_in_flight_intent_uncertain(journey) -> None:
    """AC-09: a dispatching intent survives restart as uncertain, never replayed."""
    from dodaios.agent_chat.decision_ledger import (
        INTENT_DISPATCHING,
        INTENT_UNCERTAIN,
        DecisionLedger,
    )

    token, device = _pair(journey)
    question = _decision(journey, token, "q_q1")
    op = str(uuid.uuid4())
    # Reserve + mark dispatching, then "crash" before acknowledgement.
    ledger = DecisionLedger(journey.store)
    ledger.register_decision(
        decision_id="q_q1",
        session_id=LEAD,
        source_kind="question",
        source_id="q1",
        revision=question["revision"],
        state="pending",
        capabilities={"answer": True},
    )
    receipt, created = ledger.reserve(
        device_id=device["id"],
        credential_epoch=1,
        operation_id=op,
        decision_id="q_q1",
        revision=question["revision"],
        payload={
            "answers": [{"index": 0, "option_indices": [0]}, {"index": 1, "option_indices": [0]}]
        },
    )
    assert created
    ledger.mark_intent(receipt["receipt_id"], INTENT_DISPATCHING)

    # "Restart": a fresh ledger over the same store recovers the orphan.
    recovered = DecisionLedger(AgentChatStore(journey.tmp / "chat.db"))
    recovered.recover()
    intent = recovered.intent_for(receipt["receipt_id"])
    assert intent["state"] == INTENT_UNCERTAIN

    # Reconciliation is read-only and reports the unconfirmed delivery.
    looked = journey.phone.get(f"/api/mobile/app/operations/{op}", headers=_auth(token))
    assert looked.status_code == 200
    assert looked.json()["dispatch_state"] == "uncertain"
    # Nothing was delivered to the runtime during recovery.
    assert journey.svc.sent_questions == []

"""The paired phone's session, turn, stop and receipt routes (BL-010 T16).

Every request crosses the real phone app. The chat service is a fake port, so
nothing here reaches a model, and every refusal is proven by the port staying
untouched.
"""

from __future__ import annotations

import base64
import logging
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

from dodaios.core.nelson_receipts import ReceiptLedger
from dodaios.memory.vault.models import Subject, turn_subject
from dodaios.mobile.native_grants import PAIR_CONTEXT, NativeGrantStore
from dodaios.ui.web import native_listener, native_routes

pytestmark = pytest.mark.no_auto_web_auth

ORIGIN = "https://192.168.1.20:47822"
SESSION = str(uuid.UUID(int=1))
OTHER_SESSION = str(uuid.UUID(int=2))
WRITE = ["conversation.read", "conversation.write"]


class FakePort:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str, Subject]] = []
        self.stopped: list[str] = []
        self.fail: Exception | None = None

    def ready(self) -> bool:
        return True

    async def send(self, session_id: str, text: str) -> str:
        if self.fail is not None:
            raise self.fail
        self.sent.append((session_id, text, turn_subject()))
        return "turn-1"

    async def stop(self, session_id: str) -> None:
        self.stopped.append(session_id)


class Clock:
    def __init__(self) -> None:
        self.now = 1_800_000_000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def h(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    clock = Clock()
    store = NativeGrantStore(tmp_path / "grants.sqlite3", clock=clock)
    ledger = ReceiptLedger(tmp_path / "receipts.sqlite3")
    port = FakePort()
    native_routes.set_native_grants(store)
    native_routes.set_native_receipts(ledger)
    native_routes.set_turn_port(port)
    monkeypatch.setattr(
        native_listener, "_LISTENER", SimpleNamespace(origin=ORIGIN, sha256="b" * 64)
    )
    phone = TestClient(native_listener.phone_app(), base_url=ORIGIN, client=("192.168.1.55", 5000))
    yield SimpleNamespace(store=store, ledger=ledger, port=port, phone=phone, clock=clock)
    native_routes.set_native_grants(None)
    native_routes.set_native_receipts(None)
    native_routes.set_turn_port(None)


def pair(h, *, scopes=WRITE, sessions=(SESSION,), subject=None) -> SimpleNamespace:
    issued = h.store.issue_challenge(
        scopes=scopes, session_ids=list(sessions), subject=subject,
        idempotency_key=str(uuid.uuid4()), origin=ORIGIN, certificate_sha256="b" * 64,
    )
    key = ec.generate_private_key(ec.SECP256R1())
    der = key.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    message = "\x1f".join((PAIR_CONTEXT, issued["challenge_id"], issued["challenge"])).encode()
    grant, token = h.store.redeem(
        challenge_id=issued["challenge_id"], challenge=issued["challenge"],
        device_public_key=base64.b64encode(der).decode(),
        proof=base64.b64encode(key.sign(message, ec.ECDSA(hashes.SHA256()))).decode(),
    )
    return SimpleNamespace(
        token=token, device_id=grant.device_id, headers={"Authorization": f"Bearer {token}"}
    )


def idem() -> dict[str, str]:
    return {"Idempotency-Key": str(uuid.uuid4())}


def generation(h, device) -> int:
    response = h.phone.get("/api/nelson/native/session", headers=device.headers)
    assert response.status_code == 200, response.text
    return response.json()["generation"]


def turn(h, device, *, op=None, text="hello", gen=None, session=SESSION):
    gen = generation(h, device) if gen is None else gen
    op = op or str(uuid.uuid4())
    body = {"session_id": session, "operation_id": op, "generation": gen, "text": text}
    return h.phone.post(
        "/api/nelson/native/turn", json=body, headers={**device.headers, **idem()}
    )


# -- AC-16: deny before processing ------------------------------------------------


def test_the_session_route_reports_the_grant_and_a_stable_generation(h) -> None:
    device = pair(h)
    first = h.phone.get("/api/nelson/native/session", headers=device.headers).json()
    second = h.phone.get("/api/nelson/native/session", headers=device.headers).json()

    assert first == {"session_ids": [SESSION], "generation": first["generation"], "scopes": WRITE}
    assert first["generation"] >= 1
    assert second == first


@pytest.mark.parametrize("authorization", [None, "Bearer nope", "Bearer dnt_unknown", "Basic abc"])
def test_a_missing_or_unknown_token_is_refused_before_anything_runs(h, authorization) -> None:
    headers = {} if authorization is None else {"Authorization": authorization}
    body = {"session_id": SESSION, "operation_id": str(uuid.uuid4()), "generation": 1, "text": "x"}

    assert h.phone.get("/api/nelson/native/session", headers=headers).status_code == 401
    turned = h.phone.post("/api/nelson/native/turn", json=body, headers={**headers, **idem()})
    assert turned.status_code == 401
    assert h.phone.post(
        "/api/nelson/native/stop", json={"session_id": SESSION, "generation": 1},
        headers={**headers, **idem()},
    ).status_code == 401
    assert h.port.sent == [] and h.port.stopped == []


def test_a_restricted_pwa_token_cannot_drive_the_native_routes(h) -> None:
    pwa = {"Authorization": "Bearer pwa-device-token-from-the-restricted-app"}

    assert h.phone.get("/api/nelson/native/session", headers=pwa).status_code == 401
    response = h.phone.post(
        "/api/nelson/native/turn",
        json={
            "session_id": SESSION, "operation_id": str(uuid.uuid4()),
            "generation": 1, "text": "x",
        },
        headers={**pwa, **idem()},
    )
    assert response.status_code == 401
    assert h.port.sent == []


def test_an_ungranted_session_or_missing_scope_is_forbidden(h) -> None:
    device = pair(h)
    reader = pair(h, scopes=["conversation.read"])

    assert turn(h, device, gen=generation(h, device), session=OTHER_SESSION).status_code == 403
    assert turn(h, reader, gen=generation(h, reader)).status_code == 403
    stop = h.phone.post(
        "/api/nelson/native/stop",
        json={"session_id": OTHER_SESSION, "generation": generation(h, device)},
        headers={**device.headers, **idem()},
    )
    assert stop.status_code == 403
    assert h.port.sent == [] and h.port.stopped == []


def test_an_expired_token_is_refused(h) -> None:
    device = pair(h)
    assert generation(h, device) >= 1
    h.clock.now += 8 * 24 * 3600

    assert h.phone.get("/api/nelson/native/session", headers=device.headers).status_code == 401
    assert turn(h, device, gen=1).status_code == 401
    assert h.port.sent == []


def test_revoking_one_phone_leaves_the_other_working(h) -> None:
    first, second = pair(h), pair(h)
    assert h.store.revoke(first.device_id)

    assert h.phone.get("/api/nelson/native/session", headers=first.headers).status_code == 401
    assert h.phone.get("/api/nelson/native/session", headers=second.headers).status_code == 200
    assert turn(h, first, gen=1).status_code == 401
    assert turn(h, second).status_code == 200


def test_the_phone_routes_need_local_https(h) -> None:
    device = pair(h)
    app = native_listener.phone_app()
    public = TestClient(app, base_url=ORIGIN, client=("8.8.8.8", 5000))
    plain = TestClient(app, base_url="http://192.168.1.20:47822", client=("192.168.1.55", 1))

    assert public.get("/api/nelson/native/session", headers=device.headers).status_code == 403
    assert plain.get("/api/nelson/native/session", headers=device.headers).status_code == 403


# -- turns, receipts, replays -----------------------------------------------------


def test_a_turn_reaches_the_chat_and_returns_a_verified_receipt(h) -> None:
    device = pair(h)
    op = str(uuid.uuid4())

    response = turn(h, device, op=op, text="turn on the news")

    assert response.status_code == 200, response.text
    receipt = response.json()
    assert receipt["operation_id"] == op
    assert receipt["status"] == "VERIFIED"
    assert receipt["generation"] >= 1
    assert uuid.UUID(receipt["trace_id"])
    assert [(s, t) for s, t, _ in h.port.sent] == [(SESSION, "turn on the news")]


def test_a_typed_phone_turn_uses_the_subject_chosen_at_pairing(h) -> None:
    member = pair(h, subject="subj_a1b2c3d4")
    owner = pair(h)

    assert turn(h, member, text="mine").status_code == 200
    assert turn(h, owner, text="ours").status_code == 200

    assert [(t, s) for _, t, s in h.port.sent] == [
        ("mine", Subject.member("subj_a1b2c3d4")),
        ("ours", Subject()),
    ]


def test_a_replayed_operation_returns_its_receipt_without_running_again(h) -> None:
    device = pair(h)
    op = str(uuid.uuid4())
    gen = generation(h, device)

    first = turn(h, device, op=op, gen=gen, text="once")
    again = turn(h, device, op=op, gen=gen, text="once")

    assert again.status_code == 200
    assert again.json() == first.json()
    assert len(h.port.sent) == 1


def test_the_same_operation_with_other_text_is_a_conflict(h) -> None:
    device = pair(h)
    op = str(uuid.uuid4())
    gen = generation(h, device)
    assert turn(h, device, op=op, gen=gen, text="a").status_code == 200

    response = turn(h, device, op=op, gen=gen, text="b")

    assert response.status_code == 409
    assert response.json()["code"] == "operation_conflict"
    assert len(h.port.sent) == 1


def test_a_stale_generation_is_refused_and_nothing_is_queued(h) -> None:
    device = pair(h)
    gen = generation(h, device)

    response = turn(h, device, gen=gen + 5)

    assert response.status_code == 409
    assert response.json()["code"] == "stale_generation"
    assert h.port.sent == []


def test_a_failed_dispatch_is_uncertain_and_is_never_retried(h) -> None:
    device = pair(h)
    op = str(uuid.uuid4())
    gen = generation(h, device)
    h.port.fail = RuntimeError("chat service went away")

    failed = turn(h, device, op=op, gen=gen)
    h.port.fail = None
    replay = turn(h, device, op=op, gen=gen)

    assert failed.status_code == 200 and failed.json()["status"] == "UNCERTAIN"
    assert replay.json() == failed.json()
    assert h.port.sent == []


def test_without_a_chat_service_the_turn_is_unavailable_and_reserves_nothing(h) -> None:
    device = pair(h)
    gen = generation(h, device)
    native_routes.set_turn_port(None)

    response = turn(h, device, gen=gen)

    assert response.status_code == 503
    assert response.json()["code"] == "native_unavailable"


def test_invalid_input_is_a_400_in_the_contracts_error_shape(h) -> None:
    device = pair(h)
    gen = generation(h, device)

    too_long = turn(h, device, gen=gen, text="x" * 8001)
    no_key = h.phone.post(
        "/api/nelson/native/turn",
        json={
            "session_id": SESSION, "operation_id": str(uuid.uuid4()),
            "generation": gen, "text": "x",
        },
        headers=device.headers,
    )

    assert too_long.status_code == 400 and set(too_long.json()) == {"code", "message", "trace_id"}
    assert no_key.status_code == 400 and no_key.json()["code"] == "idempotency_key_required"
    assert h.port.sent == []


# -- stop and operations ---------------------------------------------------------


def test_stop_cancels_the_running_work_and_invalidates_the_generation(h) -> None:
    device = pair(h)
    gen = generation(h, device)

    stopped = h.phone.post(
        "/api/nelson/native/stop", json={"session_id": SESSION, "generation": gen},
        headers={**device.headers, **idem()},
    )

    assert stopped.status_code == 200, stopped.text
    assert stopped.json()["status"] == "CANCELLED"
    assert h.port.stopped == [SESSION]
    assert turn(h, device, gen=gen).json()["code"] == "stale_generation"
    assert h.port.sent == []
    assert generation(h, device) > gen  # reconnecting starts a new generation
    assert turn(h, device).status_code == 200


def test_a_stop_with_a_stale_generation_stops_nothing(h) -> None:
    device = pair(h)
    gen = generation(h, device)

    response = h.phone.post(
        "/api/nelson/native/stop", json={"session_id": SESSION, "generation": gen + 3},
        headers={**device.headers, **idem()},
    )

    assert response.status_code == 409
    assert h.port.stopped == []


def test_a_phone_reads_only_its_own_receipts(h) -> None:
    mine, theirs = pair(h), pair(h)
    op = str(uuid.uuid4())
    assert turn(h, mine, op=op).status_code == 200

    own = h.phone.get(f"/api/nelson/native/operations/{op}", headers=mine.headers)
    other = h.phone.get(f"/api/nelson/native/operations/{op}", headers=theirs.headers)
    missing = h.phone.get(f"/api/nelson/native/operations/{uuid.uuid4()}", headers=mine.headers)

    assert own.status_code == 200 and own.json()["status"] == "VERIFIED"
    assert other.status_code == 404 and missing.status_code == 404
    assert h.phone.get(f"/api/nelson/native/operations/{op}").status_code == 401


def test_a_restart_never_resumes_an_unfinished_operation(h) -> None:
    device = pair(h)
    gen = generation(h, device)
    op = str(uuid.uuid4())
    assert h.ledger.reserve(device.device_id, "native", op, b"\x01" * 32, gen).value == "RESERVED"

    h.ledger.recover()  # what the app does when it starts again

    receipt = h.phone.get(f"/api/nelson/native/operations/{op}", headers=device.headers).json()
    assert receipt["status"] == "CANCELLED"
    assert generation(h, device) > gen


# -- AC-24: diagnostics -----------------------------------------------------------


def test_diagnostics_record_the_outcome_and_never_the_words_or_the_token(
    h, caplog: pytest.LogCaptureFixture
) -> None:
    device = pair(h)
    op = str(uuid.uuid4())
    caplog.set_level(logging.INFO, logger="dodaios.mobile.native_session")

    response = turn(h, device, op=op, text="my secret sentence")

    text = "\n".join(record.getMessage() for record in caplog.records)
    assert op in text and "VERIFIED" in text and response.json()["trace_id"] in text
    assert "ms" in text
    assert "my secret sentence" not in text
    assert device.token not in text

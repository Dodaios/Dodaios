"""Native phone grants: one-use challenges, device-key proof, per-phone tokens."""

from __future__ import annotations

import base64
import hashlib
import sqlite3
import uuid
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa

from dodaios.mobile import native_tls
from dodaios.mobile.native_grants import (
    CHALLENGE_TTL_S,
    MAX_CHALLENGE_ATTEMPTS,
    MAX_FAILURES_PER_MINUTE,
    PAIR_CONTEXT,
    REFRESH_CONTEXT,
    TOKEN_TTL_MS,
    NativeGrantError,
    NativeGrantStore,
)
from tests.fakes.fake_secret_store import FakeSecretStore

SESSION = str(uuid.UUID(int=1))


class Clock:
    def __init__(self) -> None:
        self.wall = 1_800_000_000.0
        self.mono = 100.0

    def advance(self, seconds: float) -> None:
        self.wall += seconds
        self.mono += seconds


class Phone:
    def __init__(self) -> None:
        self.key = ec.generate_private_key(ec.SECP256R1())

    @property
    def public(self) -> str:
        der = self.key.public_key().public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
        )
        return base64.b64encode(der).decode()

    def sign(self, *parts: str) -> str:
        message = "\x1f".join(parts).encode()
        return base64.b64encode(self.key.sign(message, ec.ECDSA(hashes.SHA256()))).decode()


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def store(tmp_path: Path, clock: Clock) -> NativeGrantStore:
    return NativeGrantStore(
        tmp_path / "grants.sqlite3", clock=lambda: clock.wall, monotonic=lambda: clock.mono
    )


def challenge(store: NativeGrantStore, key: str | None = None, **kw: object) -> dict:
    return store.issue_challenge(
        scopes=kw.get("scopes", ["conversation.read", "conversation.write"]),  # type: ignore[arg-type]
        session_ids=kw.get("session_ids", [SESSION]),  # type: ignore[arg-type]
        subject=kw.get("subject"),  # type: ignore[arg-type]
        idempotency_key=key or str(uuid.uuid4()),
        origin="https://192.168.1.20:47822",
        certificate_sha256="a" * 64,
    )


def redeem(store: NativeGrantStore, issued: dict, phone: Phone | None = None, **kw: str):
    phone = phone or Phone()
    secret = kw.get("challenge", issued["challenge"])
    return store.redeem(
        challenge_id=issued["challenge_id"],
        challenge=secret,
        device_public_key=kw.get("key", phone.public),
        proof=kw.get("proof", phone.sign(PAIR_CONTEXT, issued["challenge_id"], secret)),
    )


def _code(excinfo: pytest.ExceptionInfo[NativeGrantError]) -> tuple[str, int]:
    return excinfo.value.code, excinfo.value.status


def test_a_redeemed_challenge_gives_a_scoped_per_phone_token(store: NativeGrantStore) -> None:
    issued = challenge(store, subject="member-1")

    grant, token = redeem(store, issued)

    assert issued["certificate_sha256"] == "a" * 64
    assert token.startswith("dnt_")
    assert grant.scopes == ("conversation.read", "conversation.write")
    assert grant.session_ids == (SESSION,)
    assert grant.subject_ref == "member-1"
    assert grant.expires_ms - grant.issued_ms == TOKEN_TTL_MS
    assert store.authenticate(token) == grant


def test_only_the_token_hash_is_stored(store: NativeGrantStore) -> None:
    _, token = redeem(store, challenge(store))

    assert token.encode() not in store.path.read_bytes()


def test_a_challenge_is_used_once(store: NativeGrantStore) -> None:
    issued = challenge(store)
    redeem(store, issued)

    with pytest.raises(NativeGrantError) as excinfo:
        redeem(store, issued)

    assert _code(excinfo) == ("challenge_gone", 410)


def test_an_expired_challenge_is_refused(store: NativeGrantStore, clock: Clock) -> None:
    issued = challenge(store)
    clock.advance(CHALLENGE_TTL_S + 1)

    with pytest.raises(NativeGrantError) as excinfo:
        redeem(store, issued)

    assert _code(excinfo) == ("challenge_gone", 410)


def test_guessing_burns_the_challenge(store: NativeGrantStore) -> None:
    issued = challenge(store)
    for _ in range(MAX_CHALLENGE_ATTEMPTS):
        with pytest.raises(NativeGrantError) as excinfo:
            redeem(store, issued, challenge="guess")
        assert _code(excinfo) == ("invalid_challenge", 401)

    with pytest.raises(NativeGrantError) as excinfo:
        redeem(store, issued)

    assert _code(excinfo) == ("challenge_gone", 410)


def test_many_failures_are_rate_limited(store: NativeGrantStore, clock: Clock) -> None:
    for _ in range(MAX_FAILURES_PER_MINUTE):
        with pytest.raises(NativeGrantError):
            redeem(store, {"challenge_id": str(uuid.uuid4()), "challenge": "x"})
    issued = challenge(store)

    with pytest.raises(NativeGrantError) as excinfo:
        redeem(store, issued)
    assert _code(excinfo) == ("rate_limited", 429)

    clock.advance(61)
    assert redeem(store, issued)[1]


def test_a_proof_from_another_key_is_refused(store: NativeGrantStore) -> None:
    issued = challenge(store)
    other = Phone()

    with pytest.raises(NativeGrantError) as excinfo:
        redeem(store, issued, proof=other.sign(PAIR_CONTEXT, issued["challenge_id"],
                                                issued["challenge"]))

    assert _code(excinfo) == ("invalid_proof", 401)


def test_only_p256_device_keys_are_accepted(store: NativeGrantStore) -> None:
    rsa_key = rsa.generate_private_key(public_exponent=65537, key_size=2048).public_key()
    der = rsa_key.public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    for key in (base64.b64encode(der).decode(), "not base64!"):
        with pytest.raises(NativeGrantError) as excinfo:
            redeem(store, challenge(store), key=key)
        assert _code(excinfo) == ("invalid_device_key", 401)


@pytest.mark.parametrize(
    ("kw", "code"),
    [
        ({"scopes": []}, "invalid_scopes"),
        ({"scopes": ["desktop.control"]}, "invalid_scopes"),
        ({"scopes": ["conversation.read", "conversation.read"]}, "invalid_scopes"),
        ({"session_ids": ["not-a-uuid"]}, "invalid_sessions"),
        ({"session_ids": [str(uuid.uuid4()) for _ in range(21)]}, "invalid_sessions"),
        ({"subject": "has space"}, "invalid_subject"),
        ({"subject": "x" * 65}, "invalid_subject"),
    ],
)
def test_a_challenge_request_outside_the_contract_is_refused(
    store: NativeGrantStore, kw: dict, code: str
) -> None:
    with pytest.raises(NativeGrantError) as excinfo:
        challenge(store, **kw)

    assert _code(excinfo) == (code, 400)


def test_the_same_idempotency_key_returns_the_same_challenge(store: NativeGrantStore) -> None:
    key = str(uuid.uuid4())
    first = challenge(store, key)

    assert challenge(store, key) == first
    with pytest.raises(NativeGrantError) as excinfo:
        challenge(store, key, subject="member-1")
    assert _code(excinfo) == ("idempotency_conflict", 409)


def test_revoking_one_phone_keeps_the_other(store: NativeGrantStore) -> None:
    first, first_token = redeem(store, challenge(store))
    second, second_token = redeem(store, challenge(store))

    assert store.revoke(first.device_id) is True
    assert store.revoke(first.device_id) is False

    assert store.authenticate(first_token) is None
    assert store.authenticate(second_token) == second
    listed = {g.device_id: g.revoked_ms for g in store.devices()}
    assert listed[first.device_id] is not None and listed[second.device_id] is None


def test_an_expired_token_is_refused(store: NativeGrantStore, clock: Clock) -> None:
    _, token = redeem(store, challenge(store))
    clock.advance(TOKEN_TTL_MS / 1000 + 1)

    assert store.authenticate(token) is None


def test_a_pwa_token_is_not_a_native_token(store: NativeGrantStore) -> None:
    redeem(store, challenge(store))

    assert store.authenticate("mdt_" + "x" * 43) is None
    assert store.authenticate(None) is None


def test_refresh_rotates_with_device_proof(store: NativeGrantStore) -> None:
    phone = Phone()
    grant, token = redeem(store, challenge(store), phone)
    digest = hashlib.sha256(token.encode()).hexdigest()

    with pytest.raises(NativeGrantError):
        store.refresh(
            token, grant.device_id, Phone().sign(REFRESH_CONTEXT, grant.device_id, digest)
        )
    fresh_grant, fresh = store.refresh(
        token, grant.device_id, phone.sign(REFRESH_CONTEXT, grant.device_id, digest)
    )

    assert fresh != token
    assert store.authenticate(token) is None
    assert store.authenticate(fresh) == fresh_grant
    with pytest.raises(NativeGrantError) as excinfo:
        store.refresh(token, grant.device_id, phone.sign(REFRESH_CONTEXT, grant.device_id, digest))
    assert _code(excinfo) == ("unauthenticated", 401)


def test_a_restart_ends_open_challenges(tmp_path: Path, clock: Clock) -> None:
    path = tmp_path / "grants.sqlite3"
    issued = challenge(NativeGrantStore(path))

    with pytest.raises(NativeGrantError) as excinfo:
        redeem(NativeGrantStore(path), issued)

    assert _code(excinfo) == ("challenge_gone", 410)


def test_the_schema_holds_no_raw_token_column(store: NativeGrantStore) -> None:
    with sqlite3.connect(store.path) as db:
        columns = {row[1] for row in db.execute("PRAGMA table_info(native_device_grant)")}

    assert "token" not in columns and "token_hash" in columns


# -- desktop certificate -------------------------------------------------------


def test_the_certificate_is_stable_and_its_key_stays_in_the_credential_store(
    tmp_path: Path,
) -> None:
    secrets = FakeSecretStore()
    first = native_tls.load_or_create(tmp_path, secrets)

    again = native_tls.load_or_create(tmp_path, secrets)

    assert again.sha256 == first.sha256
    assert len(first.sha256) == 64
    assert b"PRIVATE KEY" not in (tmp_path / native_tls.CERT_NAME).read_bytes()
    assert "PRIVATE KEY" in secrets.values[native_tls.KEY_SLOT]


def test_a_lost_key_makes_a_new_certificate(tmp_path: Path) -> None:
    secrets = FakeSecretStore()
    first = native_tls.load_or_create(tmp_path, secrets)
    secrets.values.clear()

    assert native_tls.load_or_create(tmp_path, secrets).sha256 != first.sha256


def test_a_refused_key_write_creates_no_certificate(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError):
        native_tls.load_or_create(tmp_path, FakeSecretStore(refuse=True))

    assert not (tmp_path / native_tls.CERT_NAME).exists()

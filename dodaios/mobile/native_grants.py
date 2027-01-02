"""Native phone grants for the Nelson companion (BL-010 T15).

A separate registry from the PWA phones in :mod:`dodaios.mobile.devices`: a
PWA token is never a native grant and a native token is never a PWA device,
and no desktop Control Key is ever handed out.

The owner mints a five-minute, one-use challenge bound to scopes, sessions and
the subject whose memory the phone's typed turns use. The phone redeems it
once over the pinned local HTTPS origin, proving it holds the device key it
registers. Each phone gets its own token; only the token's hash is stored, and
revoking or rotating one phone touches no other. Challenges live in memory:
a restart ends every open one.

Synchronous SQLite; async callers use ``asyncio.to_thread``.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import logging
import re
import secrets
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

log = logging.getLogger("dodaios.mobile.native_grants")

SCOPES = frozenset({"conversation.read", "conversation.write", "voice.foreground", "pilot.propose"})
CHALLENGE_TTL_S = 300.0
TOKEN_TTL_MS = 7 * 24 * 3600 * 1000
MAX_CHALLENGE_ATTEMPTS = 5
MAX_FAILURES_PER_MINUTE = 30
MAX_SESSIONS = 20
TOKEN_PREFIX = "dnt_"  # noqa: S105 — a public prefix, not a secret
PAIR_CONTEXT = "dodaios-native-pair"
REFRESH_CONTEXT = "dodaios-native-refresh"
_SUBJECT = re.compile(r"[A-Za-z0-9_-]{1,64}")
#: Writing last-seen on every call would turn reads into writes.
_SEEN_EVERY_MS = 60_000

_SCHEMA = """CREATE TABLE IF NOT EXISTS native_device_grant (
    device_id TEXT PRIMARY KEY NOT NULL, scope_id TEXT NOT NULL,
    subject_ref TEXT CHECK(subject_ref IS NULL OR length(subject_ref) BETWEEN 1 AND 64),
    label TEXT NOT NULL,
    token_hash BLOB NOT NULL UNIQUE CHECK(length(token_hash) = 32),
    public_key BLOB NOT NULL, scopes_json TEXT NOT NULL, sessions_json TEXT NOT NULL,
    issued_ms INTEGER NOT NULL, expires_ms INTEGER NOT NULL, last_seen_ms INTEGER NOT NULL,
    revision INTEGER NOT NULL CHECK(revision >= 1), revoked_ms INTEGER,
    CHECK(expires_ms > issued_ms), CHECK(last_seen_ms >= issued_ms),
    CHECK(revoked_ms IS NULL OR revoked_ms >= issued_ms))"""


class NativeGrantError(Exception):
    """A refused request: ``code`` is stable, ``status`` the HTTP status."""

    def __init__(self, code: str, status: int) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


@dataclass(frozen=True, slots=True)
class Grant:
    device_id: str
    subject_ref: str | None
    label: str
    scopes: tuple[str, ...]
    session_ids: tuple[str, ...]
    issued_ms: int
    expires_ms: int
    last_seen_ms: int
    revoked_ms: int | None

    def public(self) -> dict[str, Any]:
        """The ``Device`` contract: never a token or a key."""
        return {
            "device_id": self.device_id,
            "label": self.label,
            "scopes": list(self.scopes),
            "issued_ms": self.issued_ms,
            "expires_ms": self.expires_ms,
            "last_seen_ms": self.last_seen_ms,
            "revoked_ms": self.revoked_ms,
            "subject": self.subject_ref,
        }


@dataclass(slots=True)
class _Challenge:
    secret: str
    expires_at: float
    expires_ms: int
    scopes: tuple[str, ...]
    session_ids: tuple[str, ...]
    subject: str | None
    payload: dict[str, Any]
    attempts: int = 0


def _hash(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


def _message(*parts: str) -> bytes:
    return "\x1f".join(parts).encode()


def _device_key(encoded: str) -> tuple[ec.EllipticCurvePublicKey, bytes]:
    try:
        der = base64.b64decode(encoded, validate=True)
        key = serialization.load_der_public_key(der)
    except (binascii.Error, ValueError, UnsupportedAlgorithm) as exc:
        raise NativeGrantError("invalid_device_key", 401) from exc
    if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1):
        raise NativeGrantError("invalid_device_key", 401)
    return key, der


def _verify(key: ec.EllipticCurvePublicKey, proof: str, message: bytes) -> None:
    try:
        key.verify(base64.b64decode(proof, validate=True), message, ec.ECDSA(hashes.SHA256()))
    except (binascii.Error, ValueError, InvalidSignature) as exc:
        raise NativeGrantError("invalid_proof", 401) from exc


def _clean_request(
    scopes: Sequence[str], session_ids: Sequence[str], subject: str | None
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    if not scopes or len(set(scopes)) != len(scopes) or not set(scopes) <= SCOPES:
        raise NativeGrantError("invalid_scopes", 400)
    if len(session_ids) > MAX_SESSIONS or len(set(session_ids)) != len(session_ids):
        raise NativeGrantError("invalid_sessions", 400)
    for session_id in session_ids:
        try:
            uuid.UUID(session_id)
        except ValueError as exc:
            raise NativeGrantError("invalid_sessions", 400) from exc
    if subject is not None and not _SUBJECT.fullmatch(subject):
        raise NativeGrantError("invalid_subject", 400)
    return tuple(sorted(scopes)), tuple(session_ids)


class NativeGrantStore:
    def __init__(
        self,
        path: Path,
        *,
        scope_id: str = "local",
        clock: Callable[[], float] = time.time,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.path = path
        self._scope = scope_id
        self._clock = clock
        self._monotonic = monotonic
        self._lock = threading.Lock()
        self._challenges: dict[str, _Challenge] = {}
        self._by_key: dict[str, str] = {}
        self._failures: list[float] = []
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._write() as db:
            db.execute(_SCHEMA)

    # -- pairing ---------------------------------------------------------------

    def issue_challenge(
        self,
        *,
        scopes: Sequence[str],
        session_ids: Sequence[str],
        subject: str | None,
        idempotency_key: str,
        origin: str,
        certificate_sha256: str,
    ) -> dict[str, Any]:
        clean_scopes, clean_sessions = _clean_request(scopes, session_ids, subject)
        with self._lock:
            self._sweep()
            existing = self._challenges.get(self._by_key.get(idempotency_key, ""))
            if existing is not None:
                if (existing.scopes, existing.session_ids, existing.subject) != (
                    clean_scopes, clean_sessions, subject,
                ):
                    raise NativeGrantError("idempotency_conflict", 409)
                return dict(existing.payload)
            challenge_id = str(uuid.uuid4())
            secret = secrets.token_urlsafe(32)
            expires_ms = self._now_ms() + int(CHALLENGE_TTL_S * 1000)
            payload = {
                "challenge_id": challenge_id,
                "challenge": secret,
                "expires_ms": expires_ms,
                "origin": origin,
                "certificate_sha256": certificate_sha256,
            }
            self._challenges[challenge_id] = _Challenge(
                secret, self._monotonic() + CHALLENGE_TTL_S, expires_ms,
                clean_scopes, clean_sessions, subject, payload,
            )
            self._by_key[idempotency_key] = challenge_id
        log.info("Native pairing challenge %s issued.", challenge_id)
        return dict(payload)

    def redeem(
        self, *, challenge_id: str, challenge: str, device_public_key: str, proof: str
    ) -> tuple[Grant, str]:
        with self._lock:
            self._sweep()
            if self._throttled():
                raise NativeGrantError("rate_limited", 429)
            pending = self._challenges.get(challenge_id)
            if pending is None:
                self._failed()
                raise NativeGrantError("challenge_gone", 410)
            try:
                if not hmac.compare_digest(pending.secret, challenge):
                    raise NativeGrantError("invalid_challenge", 401)
                key, der = _device_key(device_public_key)
                _verify(key, proof, _message(PAIR_CONTEXT, challenge_id, challenge))
            except NativeGrantError:
                self._failed()
                pending.attempts += 1
                if pending.attempts >= MAX_CHALLENGE_ATTEMPTS:
                    self._drop(challenge_id)
                raise
            self._drop(challenge_id)
        token = TOKEN_PREFIX + secrets.token_urlsafe(32)
        now = self._now_ms()
        device_id = str(uuid.uuid4())
        grant = Grant(
            device_id, pending.subject, f"Phone {device_id[:4]}", pending.scopes,
            pending.session_ids, now, now + TOKEN_TTL_MS, now, None,
        )
        with self._write() as db:
            db.execute(
                "INSERT INTO native_device_grant VALUES (?,?,?,?,?,?,?,?,?,?,?,1,NULL)",
                (device_id, self._scope, grant.subject_ref, grant.label, _hash(token), der,
                 json.dumps(grant.scopes), json.dumps(grant.session_ids),
                 now, grant.expires_ms, now),
            )
        log.info("Native device %s paired from challenge %s.", device_id, challenge_id)
        return grant, token

    # -- credentials -----------------------------------------------------------

    def authenticate(self, token: str | None) -> Grant | None:
        if not token or not token.startswith(TOKEN_PREFIX):
            return None
        now = self._now_ms()
        with self._read() as db:
            row = db.execute(
                "SELECT * FROM native_device_grant WHERE token_hash = ? AND scope_id = ?",
                (_hash(token), self._scope),
            ).fetchone()
        if row is None:
            return None
        grant = self._grant(row)
        if grant.revoked_ms is not None or grant.expires_ms <= now:
            return None
        if now - grant.last_seen_ms >= _SEEN_EVERY_MS:
            with self._write() as db:
                db.execute(
                    "UPDATE native_device_grant SET last_seen_ms = ? WHERE device_id = ?",
                    (now, grant.device_id),
                )
        return grant

    def refresh(self, token: str | None, device_id: str, proof: str) -> tuple[Grant, str]:
        """Rotate one phone's token; the old one stops working at once."""
        grant = self.authenticate(token)
        if grant is None or grant.device_id != device_id or token is None:
            raise NativeGrantError("unauthenticated", 401)
        with self._read() as db:
            (der,) = db.execute(
                "SELECT public_key FROM native_device_grant WHERE device_id = ?", (device_id,)
            ).fetchone()
        key = serialization.load_der_public_key(der)
        if not isinstance(key, ec.EllipticCurvePublicKey):
            raise NativeGrantError("invalid_device_key", 401)
        _verify(key, proof, _message(REFRESH_CONTEXT, device_id, _hash(token).hex()))
        fresh = TOKEN_PREFIX + secrets.token_urlsafe(32)
        now = self._now_ms()
        with self._write() as db:
            changed = db.execute(
                """UPDATE native_device_grant SET token_hash = ?, expires_ms = ?,
                   last_seen_ms = ?, revision = revision + 1
                   WHERE device_id = ? AND token_hash = ? AND revoked_ms IS NULL""",
                (_hash(fresh), now + TOKEN_TTL_MS, now, device_id, _hash(token)),
            ).rowcount
        if changed != 1:
            raise NativeGrantError("unauthenticated", 401)
        log.info("Native device %s rotated its token.", device_id)
        return self.authenticate(fresh) or grant, fresh

    def revoke(self, device_id: str) -> bool:
        with self._write() as db:
            changed = db.execute(
                """UPDATE native_device_grant SET revoked_ms = max(?, issued_ms),
                   revision = revision + 1
                   WHERE device_id = ? AND scope_id = ? AND revoked_ms IS NULL""",
                (self._now_ms(), device_id, self._scope),
            ).rowcount
        if changed:
            log.info("Native device %s revoked.", device_id)
        return changed == 1

    def devices(self) -> list[Grant]:
        with self._read() as db:
            rows = db.execute(
                "SELECT * FROM native_device_grant WHERE scope_id = ? ORDER BY issued_ms",
                (self._scope,),
            ).fetchall()
        return [self._grant(row) for row in rows]

    # -- internals ---------------------------------------------------------------

    def _now_ms(self) -> int:
        return int(self._clock() * 1000)

    def _sweep(self) -> None:
        now = self._monotonic()
        for challenge_id in [c for c, v in self._challenges.items() if v.expires_at <= now]:
            self._drop(challenge_id)
        self._failures = [t for t in self._failures if now - t < 60.0]

    def _drop(self, challenge_id: str) -> None:
        self._challenges.pop(challenge_id, None)
        for key in [k for k, v in self._by_key.items() if v == challenge_id]:
            del self._by_key[key]

    def _failed(self) -> None:
        self._failures.append(self._monotonic())

    def _throttled(self) -> bool:
        return len(self._failures) >= MAX_FAILURES_PER_MINUTE

    @staticmethod
    def _grant(row: sqlite3.Row) -> Grant:
        return Grant(
            device_id=row["device_id"],
            subject_ref=row["subject_ref"],
            label=row["label"],
            scopes=tuple(json.loads(row["scopes_json"])),
            session_ids=tuple(json.loads(row["sessions_json"])),
            issued_ms=row["issued_ms"],
            expires_ms=row["expires_ms"],
            last_seen_ms=row["last_seen_ms"],
            revoked_ms=row["revoked_ms"],
        )

    @contextmanager
    def _read(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=2)
        db.row_factory = sqlite3.Row
        try:
            yield db
        finally:
            db.close()

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=2, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:  # broad-except: rolled back, then re-raised
            db.rollback()
            raise
        finally:
            db.close()


__all__ = [
    "CHALLENGE_TTL_S",
    "PAIR_CONTEXT",
    "REFRESH_CONTEXT",
    "SCOPES",
    "TOKEN_TTL_MS",
    "Grant",
    "NativeGrantError",
    "NativeGrantStore",
]

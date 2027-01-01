"""Voice profiles for speaker recognition (BL-010), encrypted at rest.

Each profile has its own AES-256-GCM key in the credential store, never in
SQL, so erasing the key makes the ciphertext useless in every copy of the
database, backups included. The associated data binds scope, profile, speaker,
model and revision, so a row edited or moved is never decrypted.

A revocation leaves a tombstone. A profile whose key is gone or whose row no
longer decrypts is revoked on read: its state is uncertain, and only fresh
consent brings a voice back. Revoking never touches memory.

Explicitly constructed, never at boot. Calls are synchronous SQLite and
credential-store I/O; async callers use ``asyncio.to_thread``.
"""

from __future__ import annotations

import base64
import binascii
import logging
import math
import os
import sqlite3
import struct
import time
import uuid
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

if TYPE_CHECKING:
    from dodaios.society.credentials import SecretStore

log = logging.getLogger("dodaios.speech.voice_profiles")

ALGORITHM = "AES-256-GCM"
DIMENSIONS = 256
_KEY_SLOT = "nelson-voice-key:{}"
_PACK = struct.Struct(f"<{DIMENSIONS}f")

_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS voice_profile (
        id TEXT PRIMARY KEY NOT NULL, scope_id TEXT NOT NULL,
        subject_ref TEXT NOT NULL CHECK(length(subject_ref) BETWEEN 1 AND 64),
        model_version TEXT NOT NULL, consent_version TEXT NOT NULL,
        revision INTEGER NOT NULL CHECK(revision >= 1),
        state TEXT NOT NULL CHECK(state IN ('ACTIVE', 'REVOKED')),
        created_ms INTEGER NOT NULL, revoked_ms INTEGER,
        CHECK((state = 'ACTIVE' AND revoked_ms IS NULL)
            OR (state = 'REVOKED' AND revoked_ms IS NOT NULL AND revoked_ms >= created_ms)))""",
    """CREATE UNIQUE INDEX IF NOT EXISTS voice_profile_active
        ON voice_profile(scope_id, subject_ref, model_version) WHERE state = 'ACTIVE'""",
    """CREATE TABLE IF NOT EXISTS voice_template (
        profile_id TEXT PRIMARY KEY NOT NULL
            REFERENCES voice_profile(id) ON DELETE CASCADE,
        ciphertext BLOB NOT NULL CHECK(length(ciphertext) > 16),
        nonce BLOB NOT NULL CHECK(length(nonce) = 12),
        algorithm TEXT NOT NULL CHECK(algorithm = 'AES-256-GCM'),
        dimensions INTEGER NOT NULL CHECK(dimensions = 256),
        created_ms INTEGER NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS voice_revocation (
        profile_id TEXT PRIMARY KEY NOT NULL, scope_id TEXT NOT NULL,
        revision INTEGER NOT NULL CHECK(revision >= 1), revoked_ms INTEGER NOT NULL)""",
)


class ProfileConflict(ValueError):
    """This speaker already has an active profile for this model."""


@dataclass(frozen=True, slots=True)
class Template:
    profile_id: str
    subject_ref: str
    vector: tuple[float, ...]


def _now_ms() -> int:
    return time.time_ns() // 1_000_000


def _associated(scope: str, profile_id: str, subject: str, model: str, revision: int) -> bytes:
    fields = ("nelson-voice", scope, profile_id, subject, model, str(revision))
    return "\x1f".join(fields).encode()


def _checked_vector(vector: Sequence[float]) -> tuple[float, ...]:
    values = tuple(float(v) for v in vector)
    if len(values) != DIMENSIONS:
        raise ValueError(f"A voiceprint has {DIMENSIONS} values, not {len(values)}.")
    if not all(math.isfinite(v) for v in values) or not any(values):
        raise ValueError("A voiceprint must be finite and not all zero.")
    return values


class VoiceProfileStore:
    def __init__(self, path: Path, secrets: SecretStore) -> None:
        self.path = path
        self._secrets = secrets
        self._listeners: list[Callable[[str], None]] = []
        with self._write() as db:
            for statement in _SCHEMA:
                db.execute(statement)

    def on_revoke(self, listener: Callable[[str], None]) -> None:
        """Called with the profile id after it stopped matching, before ``revoke`` returns."""
        self._listeners.append(listener)

    def enroll(
        self,
        *,
        scope: str,
        subject_ref: str,
        model_version: str,
        consent_version: str,
        vector: Sequence[float],
    ) -> str:
        values = _checked_vector(vector)
        if not 1 <= len(subject_ref) <= 64:
            raise ValueError("A speaker reference is 1 to 64 characters.")
        profile_id = uuid.uuid4().hex
        key = AESGCM.generate_key(bit_length=256)
        nonce = os.urandom(12)
        ciphertext = AESGCM(key).encrypt(
            nonce,
            _PACK.pack(*values),
            _associated(scope, profile_id, subject_ref, model_version, 1),
        )
        slot = _KEY_SLOT.format(profile_id)
        if not self._secrets.set(slot, base64.b64encode(key).decode()):
            raise RuntimeError("The credential store refused the voice profile key.")
        now = _now_ms()
        try:
            with self._write() as db:
                db.execute(
                    "INSERT INTO voice_profile VALUES (?, ?, ?, ?, ?, 1, 'ACTIVE', ?, NULL)",
                    (profile_id, scope, subject_ref, model_version, consent_version, now),
                )
                db.execute(
                    "INSERT INTO voice_template VALUES (?, ?, ?, ?, ?, ?)",
                    (profile_id, ciphertext, nonce, ALGORITHM, DIMENSIONS, now),
                )
        except sqlite3.IntegrityError as exc:
            self._drop_key(profile_id)
            raise ProfileConflict("This speaker already has an active voice profile.") from exc
        except BaseException:  # broad-except: the key is removed, then re-raised
            self._drop_key(profile_id)
            raise
        log.info("Voice profile %s enrolled.", profile_id)
        return profile_id

    def templates(self, scope: str, model_version: str) -> list[Template]:
        """Active, decryptable templates; anything else is revoked on the way."""
        with self._read() as db:
            rows = db.execute(
                """SELECT p.id, p.subject_ref, p.revision, t.ciphertext, t.nonce
                   FROM voice_profile p JOIN voice_template t ON t.profile_id = p.id
                   WHERE p.scope_id = ? AND p.model_version = ? AND p.state = 'ACTIVE'
                   ORDER BY p.created_ms, p.id""",
                (scope, model_version),
            ).fetchall()
        found: list[Template] = []
        for profile_id, subject, revision, ciphertext, nonce in rows:
            key = self._key(profile_id)
            if key is None:
                log.info("Voice profile %s has no usable key; revoking it.", profile_id)
                self.revoke(scope, profile_id)
                continue
            try:
                plain = AESGCM(key).decrypt(
                    nonce,
                    ciphertext,
                    _associated(scope, profile_id, subject, model_version, revision),
                )
                vector = _checked_vector(_PACK.unpack(plain))
            except (InvalidTag, struct.error, ValueError):
                log.warning("Voice profile %s does not decrypt; revoking it.", profile_id)
                self.revoke(scope, profile_id)
                continue
            found.append(Template(profile_id, subject, vector))
        return found

    def revoke(self, scope: str, profile_id: str) -> bool:
        """Erase one voiceprint. False when it was not active in *scope* (a replay)."""
        now = _now_ms()
        with self._write() as db:
            row = db.execute(
                "SELECT revision, created_ms FROM voice_profile"
                " WHERE id = ? AND scope_id = ? AND state = 'ACTIVE'",
                (profile_id, scope),
            ).fetchone()
            if row is not None:
                revision = row[0] + 1
                db.execute(
                    "INSERT OR IGNORE INTO voice_revocation VALUES (?, ?, ?, ?)",
                    (profile_id, scope, revision, now),
                )
                db.execute(
                    "UPDATE voice_profile SET state = 'REVOKED', revision = ?, revoked_ms = ?"
                    " WHERE id = ?",
                    (revision, max(now, row[1]), profile_id),
                )
                db.execute("DELETE FROM voice_template WHERE profile_id = ?", (profile_id,))
        if row is None:
            return False
        for listener in self._listeners:
            listener(profile_id)
        self._drop_key(profile_id)
        log.info("Voice profile %s revoked.", profile_id)
        return True

    def reconcile(self, scope: str, revoked: Iterable[str]) -> int:
        """Apply tombstones kept outside this database; returns how many were still active."""
        return sum(self.revoke(scope, profile_id) for profile_id in revoked)

    def tombstones(self, scope: str) -> set[str]:
        with self._read() as db:
            rows = db.execute(
                "SELECT profile_id FROM voice_revocation WHERE scope_id = ?", (scope,)
            ).fetchall()
        return {profile_id for (profile_id,) in rows}

    def _key(self, profile_id: str) -> bytes | None:
        stored = self._secrets.get(_KEY_SLOT.format(profile_id))
        if not stored:
            return None
        try:
            key = base64.b64decode(stored, validate=True)
        except (binascii.Error, ValueError):
            log.warning("The key of voice profile %s is not valid base64.", profile_id)
            return None
        return key if len(key) == 32 else None

    def _drop_key(self, profile_id: str) -> None:
        if not self._secrets.delete(_KEY_SLOT.format(profile_id)):
            log.warning(
                "The key of voice profile %s could not be deleted; its template is gone.",
                profile_id,
            )

    @contextmanager
    def _read(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=2)
        try:
            yield db
        finally:
            db.close()

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=2, isolation_level=None)
        try:
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:  # broad-except: rolled back, then re-raised
            db.rollback()
            raise
        finally:
            db.close()


__all__ = ["ALGORITHM", "DIMENSIONS", "ProfileConflict", "Template", "VoiceProfileStore"]

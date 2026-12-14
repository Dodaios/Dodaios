"""Owner WebAuthn / Passkey approval verification (ES256 / ECDSA P-256).

Implements WebAuthn Level 2/3 registration and assertion verification using only
the Python standard library and the already-installed ``cryptography`` package
(zero additional third-party dependencies):

* Single-use, time-bounded cryptographic challenges (``secrets.token_urlsafe(32)``).
* Strict ``clientDataJSON`` type, challenge, and exact origin verification.
* Constant-time RP ID SHA-256 hash verification against ``authenticatorData``.
* User Presence (UP) and optional User Verification (UV) flag enforcement.
* ECDSA P-256 (ES256, COSE alg -7) signature verification over
  ``authenticatorData || SHA-256(clientDataJSON)`` (DER or raw 64-byte IEEE P1363).
* Monotonic ``sign_count`` replay / cloned-authenticator protection.
* Thread-safe SQLite persistence for registered owner passkeys and challenges.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import secrets
import sqlite3
import struct
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

log = logging.getLogger(__name__)

#: Default single-use challenge lifetime in seconds.
DEFAULT_CHALLENGE_TTL_S = 120.0
#: Minimum valid WebAuthn authenticatorData length (32 rpIdHash + 1 flags + 4 signCount).
_MIN_AUTH_DATA_LEN = 37
#: AuthenticatorData flag bits (WebAuthn spec §6.1).
_FLAG_UP = 0x01  # User Present
_FLAG_UV = 0x04  # User Verified
#: COSE constants for ES256 (ECDSA with SHA-256 over NIST P-256).
COSE_ALG_ES256 = -7
_COSE_KTY_EC2 = 2
_COSE_CRV_P256 = 1


class WebAuthnError(ValueError):
    """Base error for WebAuthn registration and assertion failures."""


class WebAuthnChallengeError(WebAuthnError):
    """Challenge is missing, expired, wrong purpose, or already consumed."""


class WebAuthnVerificationError(WebAuthnError):
    """Cryptographic, origin, RP ID, or flag verification failed."""


class WebAuthnReplayError(WebAuthnVerificationError):
    """Authenticator sign-count did not advance (suspected replay or clone)."""


@dataclass(frozen=True)
class WebAuthnCredential:
    """Public metadata for a registered owner WebAuthn credential."""

    credential_id: str
    label: str
    rp_id: str
    sign_count: int
    transports: tuple[str, ...]
    created_at: float
    last_used_at: float | None

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "credential_id": self.credential_id,
            "label": self.label,
            "rp_id": self.rp_id,
            "sign_count": self.sign_count,
            "transports": list(self.transports),
            "created_at": self.created_at,
            "last_used_at": self.last_used_at,
        }


@dataclass(frozen=True)
class WebAuthnVerifyResult:
    """Result of a verified owner approval assertion."""

    verified: bool
    credential_id: str
    label: str
    rp_id: str
    sign_count: int
    user_verified: bool
    action_summary: str


def b64url_encode(data: bytes) -> str:
    """Encode bytes as unpadded base64url ASCII."""
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64url_decode(value: str) -> bytes:
    """Decode base64url (padded or unpadded) into bytes."""
    cleaned = (value or "").strip()
    if not cleaned:
        raise WebAuthnError("empty base64url value")
    pad = "=" * ((4 - len(cleaned) % 4) % 4)
    try:
        return base64.urlsafe_b64decode(cleaned + pad)
    except (ValueError, TypeError) as exc:
        raise WebAuthnError("invalid base64url encoding") from exc


def _normalize_origin(origin: str) -> str:
    """Normalize an HTTP origin for strict comparison (strip trailing slash)."""
    return (origin or "").strip().rstrip("/")


def _cbor_read_uint(data: bytes, offset: int, addl: int) -> tuple[int, int]:
    if addl < 24:
        return addl, offset
    sizes = {24: (1, ">B"), 25: (2, ">H"), 26: (4, ">I"), 27: (8, ">Q")}
    if addl not in sizes:
        raise WebAuthnError("unsupported CBOR integer width")
    width, fmt = sizes[addl]
    if offset + width > len(data):
        raise WebAuthnError("truncated CBOR integer")
    return int(struct.unpack_from(fmt, data, offset)[0]), offset + width


def _cbor_decode_one(data: bytes, offset: int = 0) -> tuple[Any, int]:
    """Minimal deterministic CBOR decoder sufficient for COSE EC2 P-256 keys."""
    if offset >= len(data):
        raise WebAuthnError("truncated CBOR payload")
    head = data[offset]
    major = head >> 5
    addl = head & 0x1F
    val, pos = _cbor_read_uint(data, offset + 1, addl)
    if major == 0:
        return val, pos
    if major == 1:
        return -1 - val, pos
    if major == 2:
        end = pos + val
        if end > len(data):
            raise WebAuthnError("truncated CBOR byte string")
        return data[pos:end], end
    if major == 3:
        end = pos + val
        if end > len(data):
            raise WebAuthnError("truncated CBOR text string")
        return data[pos:end].decode("utf-8"), end
    if major == 4:
        arr: list[Any] = []
        for _ in range(val):
            item, pos = _cbor_decode_one(data, pos)
            arr.append(item)
        return arr, pos
    if major == 5:
        out: dict[Any, Any] = {}
        for _ in range(val):
            k, pos = _cbor_decode_one(data, pos)
            v, pos = _cbor_decode_one(data, pos)
            out[k] = v
        return out, pos
    raise WebAuthnError(f"unsupported CBOR major type {major}")


def _decode_cose_p256_key(raw: bytes) -> ec.EllipticCurvePublicKey:
    """Decode a COSE EC2 P-256 (ES256) public key."""
    obj, _ = _cbor_decode_one(raw, 0)
    if not isinstance(obj, dict):
        raise WebAuthnError("COSE public key must be a CBOR map")
    if obj.get(1) != _COSE_KTY_EC2:
        raise WebAuthnError("COSE key must have kty=EC2 (2)")
    if obj.get(3) != COSE_ALG_ES256:
        raise WebAuthnError("COSE key must declare alg=ES256 (-7)")
    if obj.get(-1) != _COSE_CRV_P256:
        raise WebAuthnError("COSE key must use curve P-256 (1)")
    x = obj.get(-2)
    y = obj.get(-3)
    if not isinstance(x, bytes) or not isinstance(y, bytes) or len(x) != 32 or len(y) != 32:
        raise WebAuthnError("COSE P-256 coordinates must be 32-byte values")
    return ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), b"\x04" + x + y)


def load_p256_public_key(raw: bytes) -> ec.EllipticCurvePublicKey:
    """Load and validate an EC P-256 public key from SPKI DER, SEC1, or COSE CBOR."""
    if not raw:
        raise WebAuthnError("public key bytes are empty")
    if len(raw) == 65 and raw[0] == 0x04:
        try:
            return ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw)
        except ValueError as exc:
            raise WebAuthnError("invalid uncompressed P-256 point") from exc
    if raw[0] == 0x30:
        try:
            loaded = serialization.load_der_public_key(raw)
        except (ValueError, TypeError) as exc:
            raise WebAuthnError("invalid DER SPKI public key") from exc
        if not isinstance(loaded, ec.EllipticCurvePublicKey) or not isinstance(
            loaded.curve, ec.SECP256R1
        ):
            raise WebAuthnError("public key must be an ECDSA P-256 (SECP256R1) key")
        return loaded
    return _decode_cose_p256_key(raw)


def _public_key_to_spki(key: ec.EllipticCurvePublicKey) -> bytes:
    return key.public_bytes(
        encoding=serialization.Encoding.DER,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )


def _normalize_es256_signature(signature: bytes) -> bytes:
    """Accept ASN.1 DER (WebAuthn default) or raw 64-byte IEEE P1363 (r || s)."""
    if len(signature) == 64 and signature[0] != 0x30:
        r = int.from_bytes(signature[:32], "big")
        s = int.from_bytes(signature[32:], "big")
        return encode_dss_signature(r, s)
    return signature


def _parse_auth_data(
    auth_data: bytes,
    *,
    expected_rp_id: str,
    require_uv: bool = False,
) -> tuple[int, bool]:
    """Validate RP ID hash and flags; return ``(sign_count, user_verified)``."""
    if len(auth_data) < _MIN_AUTH_DATA_LEN:
        raise WebAuthnVerificationError("authenticatorData is shorter than 37 bytes")
    expected_hash = hashlib.sha256(expected_rp_id.encode("utf-8")).digest()
    if not hmac.compare_digest(auth_data[:32], expected_hash):
        raise WebAuthnVerificationError("RP ID hash mismatch")
    flags = auth_data[32]
    if not (flags & _FLAG_UP):
        raise WebAuthnVerificationError("user presence (UP) flag is not set")
    user_verified = bool(flags & _FLAG_UV)
    if require_uv and not user_verified:
        raise WebAuthnVerificationError("user verification (UV) flag is required")
    sign_count = int(struct.unpack(">I", auth_data[33:37])[0])
    return sign_count, user_verified


def _parse_client_data(
    client_data_bytes: bytes,
    *,
    expected_type: str,
    expected_origin: str,
) -> tuple[str, dict[str, Any]]:
    """Parse ``clientDataJSON`` and verify ``type`` and ``origin``; return ``(challenge, obj)``."""
    try:
        obj = json.loads(client_data_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise WebAuthnVerificationError("clientDataJSON is not valid UTF-8 JSON") from exc
    if not isinstance(obj, dict):
        raise WebAuthnVerificationError("clientDataJSON must be a JSON object")
    if obj.get("type") != expected_type:
        raise WebAuthnVerificationError(
            f"clientDataJSON.type must be {expected_type!r}"
        )
    origin = _normalize_origin(str(obj.get("origin") or ""))
    if not origin or origin != _normalize_origin(expected_origin):
        raise WebAuthnVerificationError("clientDataJSON.origin mismatch")
    challenge = str(obj.get("challenge") or "").strip()
    if not challenge:
        raise WebAuthnChallengeError("clientDataJSON.challenge is missing")
    return challenge, obj


class WebAuthnStore:
    """SQLite-backed WebAuthn passkey registry and challenge verifier."""

    def __init__(
        self,
        db_path: Path | str,
        *,
        challenge_ttl_s: float = DEFAULT_CHALLENGE_TTL_S,
        clock: Any = time.time,
    ) -> None:
        self._db_path = Path(db_path)
        self._challenge_ttl_s = max(5.0, float(challenge_ttl_s))
        self._clock = clock
        self._lock = threading.Lock()
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self._db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS webauthn_credentials (
                    credential_id TEXT PRIMARY KEY,
                    label TEXT NOT NULL,
                    rp_id TEXT NOT NULL,
                    public_key_spki BLOB NOT NULL,
                    sign_count INTEGER NOT NULL DEFAULT 0,
                    transports TEXT NOT NULL DEFAULT '[]',
                    created_at REAL NOT NULL,
                    last_used_at REAL
                );
                CREATE TABLE IF NOT EXISTS webauthn_challenges (
                    challenge TEXT PRIMARY KEY,
                    purpose TEXT NOT NULL,
                    rp_id TEXT NOT NULL,
                    origin TEXT NOT NULL,
                    action_summary TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL,
                    expires_at REAL NOT NULL,
                    consumed INTEGER NOT NULL DEFAULT 0
                );
                """
            )

    def _issue_challenge(
        self,
        *,
        purpose: str,
        rp_id: str,
        origin: str,
        action_summary: str = "",
    ) -> tuple[str, float]:
        now = float(self._clock())
        expires_at = now + self._challenge_ttl_s
        challenge = secrets.token_urlsafe(32)
        with self._lock, self._connect() as conn:
            conn.execute(
                "DELETE FROM webauthn_challenges WHERE expires_at < ? OR consumed = 1",
                (now - 60.0,),
            )
            conn.execute(
                """
                INSERT INTO webauthn_challenges (
                    challenge, purpose, rp_id, origin,
                    action_summary, created_at, expires_at, consumed
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, 0)
                """,
                (
                    challenge,
                    purpose,
                    rp_id,
                    _normalize_origin(origin),
                    action_summary[:240],
                    now,
                    expires_at,
                ),
            )
        return challenge, expires_at

    def _consume_challenge(
        self,
        challenge: str,
        *,
        purpose: str,
        rp_id: str,
        origin: str,
    ) -> str:
        """Atomically consume a single-use challenge; return its ``action_summary``."""
        now = float(self._clock())
        norm_origin = _normalize_origin(origin)
        with self._lock, self._connect() as conn:
            row = conn.execute(
                """
                SELECT purpose, rp_id, origin, action_summary, expires_at, consumed
                FROM webauthn_challenges
                WHERE challenge = ?
                """,
                (challenge,),
            ).fetchone()
            if row is None:
                raise WebAuthnChallengeError("unknown challenge")
            if int(row["consumed"]) != 0:
                raise WebAuthnChallengeError("challenge already consumed")
            if float(row["expires_at"]) < now:
                conn.execute(
                    "UPDATE webauthn_challenges SET consumed = 1 WHERE challenge = ?",
                    (challenge,),
                )
                raise WebAuthnChallengeError("challenge expired")
            if row["purpose"] != purpose:
                raise WebAuthnChallengeError("challenge purpose mismatch")
            if row["rp_id"] != rp_id:
                raise WebAuthnChallengeError("challenge rp_id mismatch")
            if row["origin"] != norm_origin:
                raise WebAuthnChallengeError("challenge origin mismatch")
            updated = conn.execute(
                "UPDATE webauthn_challenges SET consumed = 1 WHERE challenge = ? AND consumed = 0",
                (challenge,),
            ).rowcount
            if updated != 1:
                raise WebAuthnChallengeError("challenge already consumed")
            return str(row["action_summary"] or "")

    def list_credentials(self) -> list[WebAuthnCredential]:
        """List all registered owner credentials (public metadata only)."""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT credential_id, label, rp_id, sign_count, transports, created_at, last_used_at
                FROM webauthn_credentials
                ORDER BY created_at DESC
                """
            ).fetchall()
        out: list[WebAuthnCredential] = []
        for row in rows:
            try:
                transports = tuple(str(x) for x in json.loads(row["transports"] or "[]"))
            except json.JSONDecodeError as exc:
                log.warning(
                    "webauthn: ignoring corrupt transports JSON for credential %s (%s)",
                    row["credential_id"],
                    exc,
                )
                transports = ()
            out.append(
                WebAuthnCredential(
                    credential_id=str(row["credential_id"]),
                    label=str(row["label"]),
                    rp_id=str(row["rp_id"]),
                    sign_count=int(row["sign_count"]),
                    transports=transports,
                    created_at=float(row["created_at"]),
                    last_used_at=(
                        float(row["last_used_at"]) if row["last_used_at"] is not None else None
                    ),
                )
            )
        return out

    def delete_credential(self, credential_id: str) -> bool:
        """Delete one registered credential by id; return True if removed."""
        with self._lock, self._connect() as conn:
            deleted = conn.execute(
                "DELETE FROM webauthn_credentials WHERE credential_id = ?",
                (credential_id,),
            ).rowcount
        return deleted > 0

    def begin_registration(
        self,
        *,
        rp_id: str,
        rp_name: str = "Dodaios",
        origin: str,
        user_name: str = "owner",
        user_display_name: str = "Owner",
    ) -> dict[str, Any]:
        """Issue WebAuthn registration options with a single-use challenge."""
        challenge, expires_at = self._issue_challenge(
            purpose="register",
            rp_id=rp_id,
            origin=origin,
        )
        existing = self.list_credentials()
        return {
            "challenge": challenge,
            "expires_at": expires_at,
            "rp": {"id": rp_id, "name": rp_name},
            "user": {
                "id": b64url_encode(hashlib.sha256(user_name.encode("utf-8")).digest()[:16]),
                "name": user_name,
                "displayName": user_display_name,
            },
            "pubKeyCredParams": [{"type": "public-key", "alg": COSE_ALG_ES256}],
            "timeout": int(self._challenge_ttl_s * 1000),
            "attestation": "none",
            "authenticatorSelection": {
                "residentKey": "preferred",
                "userVerification": "preferred",
            },
            "excludeCredentials": [
                {
                    "type": "public-key",
                    "id": cred.credential_id,
                    "transports": list(cred.transports),
                }
                for cred in existing
                if cred.rp_id == rp_id
            ],
        }

    def complete_registration(
        self,
        *,
        credential_id: str,
        client_data_json_b64: str,
        public_key_b64: str,
        expected_rp_id: str,
        expected_origin: str,
        label: str = "Owner Passkey",
        authenticator_data_b64: str | None = None,
        transports: list[str] | None = None,
    ) -> WebAuthnCredential:
        """Verify registration response and persist the owner passkey."""
        cred_id = (credential_id or "").strip()
        if not cred_id or len(cred_id) > 512:
            raise WebAuthnError("credential_id must be a non-empty base64url string")
        # Validate credential_id is well-formed base64url.
        b64url_decode(cred_id)

        client_data_bytes = b64url_decode(client_data_json_b64)
        challenge, _ = _parse_client_data(
            client_data_bytes,
            expected_type="webauthn.create",
            expected_origin=expected_origin,
        )
        self._consume_challenge(
            challenge,
            purpose="register",
            rp_id=expected_rp_id,
            origin=expected_origin,
        )

        sign_count = 0
        if authenticator_data_b64:
            auth_data = b64url_decode(authenticator_data_b64)
            sign_count, _ = _parse_auth_data(auth_data, expected_rp_id=expected_rp_id)

        pub_key = load_p256_public_key(b64url_decode(public_key_b64))
        spki_bytes = _public_key_to_spki(pub_key)
        clean_label = (label or "Owner Passkey").strip()[:80] or "Owner Passkey"
        clean_transports = [str(t).strip()[:32] for t in (transports or []) if str(t).strip()]
        now = float(self._clock())

        with self._lock, self._connect() as conn:
            try:
                conn.execute(
                    """
                    INSERT INTO webauthn_credentials (
                        credential_id, label, rp_id, public_key_spki,
                        sign_count, transports, created_at, last_used_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, NULL)
                    """,
                    (
                        cred_id,
                        clean_label,
                        expected_rp_id,
                        spki_bytes,
                        sign_count,
                        json.dumps(clean_transports),
                        now,
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise WebAuthnError("credential_id is already registered") from exc

        return WebAuthnCredential(
            credential_id=cred_id,
            label=clean_label,
            rp_id=expected_rp_id,
            sign_count=sign_count,
            transports=tuple(clean_transports),
            created_at=now,
            last_used_at=None,
        )

    def begin_challenge(
        self,
        *,
        rp_id: str,
        origin: str,
        action_summary: str = "",
    ) -> dict[str, Any]:
        """Issue an assertion challenge for an owner approval step."""
        challenge, expires_at = self._issue_challenge(
            purpose="verify",
            rp_id=rp_id,
            origin=origin,
            action_summary=action_summary,
        )
        allowed = [
            {
                "type": "public-key",
                "id": cred.credential_id,
                "transports": list(cred.transports),
            }
            for cred in self.list_credentials()
            if cred.rp_id == rp_id
        ]
        return {
            "challenge": challenge,
            "expires_at": expires_at,
            "rpId": rp_id,
            "timeout": int(self._challenge_ttl_s * 1000),
            "userVerification": "preferred",
            "allowCredentials": allowed,
            "action_summary": action_summary[:240],
        }

    def verify_assertion(
        self,
        *,
        credential_id: str,
        client_data_json_b64: str,
        authenticator_data_b64: str,
        signature_b64: str,
        expected_rp_id: str,
        expected_origin: str,
        require_user_verification: bool = False,
    ) -> WebAuthnVerifyResult:
        """Verify an ES256 WebAuthn assertion with single-use challenge & sign-count protection."""
        client_data_bytes = b64url_decode(client_data_json_b64)
        challenge, _ = _parse_client_data(
            client_data_bytes,
            expected_type="webauthn.get",
            expected_origin=expected_origin,
        )
        # Consume challenge BEFORE verifying signature so failures cannot replay it.
        action_summary = self._consume_challenge(
            challenge,
            purpose="verify",
            rp_id=expected_rp_id,
            origin=expected_origin,
        )

        auth_data = b64url_decode(authenticator_data_b64)
        signature = _normalize_es256_signature(b64url_decode(signature_b64))
        sign_count, user_verified = _parse_auth_data(
            auth_data,
            expected_rp_id=expected_rp_id,
            require_uv=require_user_verification,
        )

        with self._lock, self._connect() as conn:
            row = conn.execute(
                """
                SELECT credential_id, label, rp_id, public_key_spki, sign_count
                FROM webauthn_credentials
                WHERE credential_id = ?
                """,
                (credential_id,),
            ).fetchone()
            if row is None:
                raise WebAuthnVerificationError("unknown credential_id")
            if row["rp_id"] != expected_rp_id:
                raise WebAuthnVerificationError("credential rp_id mismatch")

            pub_key = load_p256_public_key(bytes(row["public_key_spki"]))
            signed_payload = auth_data + hashlib.sha256(client_data_bytes).digest()
            try:
                pub_key.verify(signature, signed_payload, ec.ECDSA(hashes.SHA256()))
            except InvalidSignature as exc:
                raise WebAuthnVerificationError("invalid assertion signature") from exc

            stored_count = int(row["sign_count"])
            if (stored_count > 0 or sign_count > 0) and sign_count <= stored_count:
                raise WebAuthnReplayError(
                    f"authenticator sign_count did not advance ({sign_count} <= {stored_count})"
                )

            now = float(self._clock())
            conn.execute(
                """
                UPDATE webauthn_credentials
                SET sign_count = ?, last_used_at = ?
                WHERE credential_id = ?
                """,
                (sign_count, now, credential_id),
            )
            label = str(row["label"])

        return WebAuthnVerifyResult(
            verified=True,
            credential_id=credential_id,
            label=label,
            rp_id=expected_rp_id,
            sign_count=sign_count,
            user_verified=user_verified,
            action_summary=action_summary,
        )

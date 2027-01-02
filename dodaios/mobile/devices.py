"""Paired phones: one-time pairing codes, revocable device tokens, push subscriptions.

A pairing code is minted on the desktop (shown as a QR code), lives five minutes
in memory and is spent by exactly one redemption. The redemption answers with a
device token the phone keeps; only its SHA-256 digest is stored here, so the
devices file never holds a usable credential. Revoking a device deletes its
digest and its push subscription; the phone's next call answers 401.

The file lives in the app's data directory (``mobile/devices.json``) and is
written atomically. Codes and failed attempts are process-local.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from dodaios.core.paths import user_data_dir

#: How long a shown pairing code can be redeemed.
CODE_TTL_S = 300.0
#: Wrong codes before every open code is dropped (a LAN guesser gets nowhere).
MAX_FAILED_ATTEMPTS = 20
#: Codes are typeable: no 0/O or 1/I, upper case only.
_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_CODE_LENGTH = 10
#: A phone that called within this window counts as open: the app is polling,
#: so a lock-screen push would only repeat what the screen already shows.
PRESENCE_TTL_S = 45.0
#: Marks a phone token apart from the control key and session tokens (not a secret).
_TOKEN_PREFIX = "mdt_"  # noqa: S105 — a format marker, not a credential
#: The only grant version this build enforces. Anything else has no decision
#: authority (AC-13): legacy records keep self-service, unknown versions deny.
POLICY_VERSION = "mobile_decisions_v1"
#: What a V1 grant may do. Fixed at redeem time; a phone cannot widen it.
DECISION_CAPABILITIES = ("decisions.read", "decisions.respond", "operations.read")
#: The companion-chat grant: lead timeline, messages, voice notes, card
#: approvals and read-aloud. New pairings carry it; records paired before it
#: existed keep decisions only until they pair again.
LEAD_CAPABILITIES = ("lead.chat",)
GRANTED_CAPABILITIES = DECISION_CAPABILITIES + LEAD_CAPABILITIES
#: Extended capabilities denied by default; the owner enables them per device at
#: the desktop (off-edge). Legacy pre-V1 records can never hold them.
OPT_IN_CAPABILITIES: tuple[str, ...] = ("files.transfer", "brain.switch")
#: Seven days absolute, one day idle (spec A-02 / NFR-04).
GRANT_TTL_S = 7 * 24 * 3600.0
GRANT_IDLE_S = 24 * 3600.0
#: Enrollment bounds (data-model: 100 sessions per device).
MAX_SESSION_IDS = 100
_MAX_SESSION_ID_LEN = 128


class PairingError(Exception):
    """A pairing or token problem with the HTTP status it maps to."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


class PushSubscription(BaseModel):
    endpoint: str = Field(min_length=8, max_length=2048)
    p256dh: str = Field(min_length=16, max_length=256)
    auth: str = Field(min_length=8, max_length=128)


class PairedDevice(BaseModel):
    id: str
    name: str = Field(max_length=120)
    digest: str
    created_at: float
    last_seen_at: float = 0.0
    user_agent: str = Field(default="", max_length=300)
    push: PushSubscription | None = None
    # V1 restricted grant. Defaults keep pre-V1 records readable: an empty
    # policy_version is a legacy credential with self-service only.
    policy_version: str = Field(default="", max_length=64)
    capabilities: list[str] = Field(default_factory=list)
    session_ids: list[str] = Field(default_factory=list)
    credential_epoch: int = 0
    issued_at: float = 0.0
    expires_at: float = 0.0
    last_activity_at: float = 0.0

    def is_restricted(self) -> bool:
        """Whether this record carries the V1 decision grant."""
        return self.policy_version == POLICY_VERSION

    def has_decision_grant(self) -> bool:
        """Whether decision routes may trust this credential at all."""
        return self.is_restricted()

    def has_lead_chat(self) -> bool:
        """Whether this phone may open the companion chat (its own grant)."""
        return "lead.chat" in (self.capabilities or [])

    def has_capability(self, capability: str) -> bool:
        """Whether this restricted V1 device explicitly holds *capability*."""
        return self.is_restricted() and capability in (self.capabilities or [])

    def public(self) -> dict[str, Any]:
        """What the settings page shows: never the digest, never the endpoint."""
        return {
            "id": self.id,
            "name": self.name,
            "created_at": self.created_at,
            "last_seen_at": self.last_seen_at,
            "push": self.push is not None,
            "policy": self.policy_version if self.is_restricted() else "legacy",
            "capabilities": list(self.capabilities),
            "session_count": len(self.session_ids),
            "expires_at": self.expires_at or None,
        }


class DevicesState(BaseModel):
    devices: list[PairedDevice] = Field(default_factory=list)


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _new_code() -> str:
    return "".join(secrets.choice(_CODE_ALPHABET) for _ in range(_CODE_LENGTH))


def normalize_code(code: str) -> str:
    """What the person typed or the QR carried, as the store spells it."""
    return "".join(ch for ch in code.upper() if ch.isalnum())


class MobileDevices:
    """Durable device records plus process-local pairing codes."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or user_data_dir() / "mobile" / "devices.json"
        self._lock = threading.RLock()
        # code -> (monotonic expiry, wall expiry, enrolled session snapshot)
        self._codes: dict[str, tuple[float, float, tuple[str, ...]]] = {}
        self._failed = 0
        # device id -> monotonic time of the last authenticated call
        self._presence: dict[str, float] = {}

    # ------------------------------------------------------------ storage

    def _read(self) -> DevicesState:
        try:
            return DevicesState.model_validate_json(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:  # no phone paired yet is the first-run state
            return DevicesState()
        except (ValueError, OSError) as exc:
            raise PairingError("The paired phones could not be read.", 500) from exc

    def _write(self, state: DevicesState) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(prefix=".devices-", dir=self.path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(state.model_dump_json(indent=2))
            os.replace(name, self.path)
        except OSError:
            try:
                os.unlink(name)
            except OSError:  # the temp file is already gone; nothing to clean
                pass
            raise

    # ------------------------------------------------------------- codes

    def _sweep_codes(self, now: float | None = None) -> None:
        mono = time.monotonic() if now is None else now
        wall = time.time()
        for code, (expires, wall_expires, _sessions) in list(self._codes.items()):
            if expires <= mono or wall_expires <= wall:
                self._codes.pop(code, None)

    @staticmethod
    def _clean_session_ids(value: Any) -> tuple[str, ...]:
        """The enrollment snapshot a code carries into the grant, or 422."""
        if value is None:
            return ()
        if not isinstance(value, (list, tuple)):
            raise PairingError("session_ids must be a list of session ids.", 422)
        out: list[str] = []
        for item in value:
            if not isinstance(item, str):
                raise PairingError("session_ids must be a list of session ids.", 422)
            session_id = item.strip()
            if not session_id or len(session_id) > _MAX_SESSION_ID_LEN:
                raise PairingError("A session id is empty or too long.", 422)
            if session_id not in out:
                out.append(session_id)
        if len(out) > MAX_SESSION_IDS:
            raise PairingError("Too many sessions for one phone.", 422)
        return tuple(out)

    def issue_code(self, session_ids: Any = None) -> dict[str, Any]:
        """A fresh five-minute code bound to ``session_ids``; older codes stay valid."""
        sessions = self._clean_session_ids(session_ids)
        with self._lock:
            now = time.monotonic()
            self._sweep_codes(now)
            code = _new_code()
            self._codes[code] = (now + CODE_TTL_S, time.time() + CODE_TTL_S, sessions)
            return {
                "code": code,
                "expires_in": int(CODE_TTL_S),
                "session_ids": list(sessions),
            }

    def open_codes(self) -> int:
        with self._lock:
            self._sweep_codes()
            return len(self._codes)

    def redeem(
        self, code: str, name: str, *, user_agent: str = "", old_token: str | None = None
    ) -> tuple[PairedDevice, str]:
        """Spend ``code`` for a new device and its token (returned once, never stored).

        ``old_token`` is what the phone holds from an earlier pairing; that record
        goes, or removing the phone would leave it behind.
        """
        wanted = normalize_code(code)
        with self._lock:
            self._sweep_codes()
            if not wanted or wanted not in self._codes:
                self._failed += 1
                if self._failed >= MAX_FAILED_ATTEMPTS:
                    self._codes.clear()
                    self._failed = 0
                raise PairingError("This pairing code is wrong or has expired.", 401)
            _expires, _wall_expires, sessions = self._codes.pop(wanted)
            if not self._codes:  # guesses against a code that is still open keep counting
                self._failed = 0
            token = _TOKEN_PREFIX + secrets.token_urlsafe(32)
            issued_at = time.time()
            device = PairedDevice(
                id=secrets.token_hex(8),
                name=(name or "Phone").strip()[:120] or "Phone",
                digest=_digest(token),
                created_at=issued_at,
                last_seen_at=issued_at,
                user_agent=(user_agent or "")[:300],
                policy_version=POLICY_VERSION,
                capabilities=list(GRANTED_CAPABILITIES),
                session_ids=list(sessions),
                credential_epoch=1,
                issued_at=issued_at,
                expires_at=issued_at + GRANT_TTL_S,
                last_activity_at=issued_at,
            )
            state = self._read()
            old = _digest(old_token or "")
            state.devices = [d for d in state.devices if d.digest != old] + [device]
            self._write(state)
            return device, token

    # ------------------------------------------------------------ tokens

    def authenticate(self, token: str | None) -> PairedDevice | None:
        """The device a token belongs to, or ``None``. Constant-time per digest.

        A V1 grant is rechecked here on every call: past ``expires_at`` or idle
        longer than ``GRANT_IDLE_S`` answers ``None`` — the record stays so the
        desktop can still list and revoke it (AC-10). Legacy records carry no
        grant fields and skip the check entirely.
        """
        if not token or not token.startswith(_TOKEN_PREFIX) or len(token) > 128:
            return None
        wanted = _digest(token)
        now = time.time()
        with self._lock:
            state = self._read()
            for device in state.devices:
                if not hmac.compare_digest(device.digest, wanted):
                    continue
                if device.is_restricted() and self._grant_expired(device, now):
                    return None
                return device
        return None

    @staticmethod
    def _grant_expired(device: PairedDevice, now: float) -> bool:
        if device.expires_at and now >= device.expires_at:
            return True
        return bool(
            device.last_activity_at and now - device.last_activity_at > GRANT_IDLE_S
        )

    def touch(self, device_id: str) -> None:
        """Remember when a phone last called (shown in settings; coarse).

        Also the idle clock for a V1 grant: any authenticated call is activity.
        """
        with self._lock:
            state = self._read()
            for device in state.devices:
                if device.id == device_id:
                    now = time.time()
                    if now - device.last_seen_at < 60:
                        return
                    device.last_seen_at = now
                    if device.is_restricted():
                        device.last_activity_at = now
                    self._write(state)
                    return

    def rename(self, device_id: str, name: str) -> PairedDevice:
        with self._lock:
            state = self._read()
            for device in state.devices:
                if device.id == device_id:
                    device.name = name.strip()[:120] or device.name
                    self._write(state)
                    return device
        raise PairingError("No such phone.", 404)

    def set_opt_in_capabilities(
        self, device_id: str, updates: dict[str, bool]
    ) -> PairedDevice:
        """Grant or revoke opt-in capabilities on a restricted V1 device."""
        if not updates:
            raise PairingError("No capability updates supplied.", 422)
        for key in updates:
            if key not in OPT_IN_CAPABILITIES:
                raise PairingError("Unknown or non-configurable capability.", 422)
        with self._lock:
            state = self._read()
            for device in state.devices:
                if device.id != device_id:
                    continue
                if not device.is_restricted():
                    raise PairingError(
                        "Re-pair this phone to grant extended capabilities.", 409
                    )
                base = [c for c in device.capabilities if c not in OPT_IN_CAPABILITIES]
                active_opt_in = {
                    c for c in device.capabilities if c in OPT_IN_CAPABILITIES
                }
                for cap, enabled in updates.items():
                    if enabled:
                        active_opt_in.add(cap)
                    else:
                        active_opt_in.discard(cap)
                ordered = [c for c in OPT_IN_CAPABILITIES if c in active_opt_in]
                device.capabilities = base + ordered
                self._write(state)
                return device
        raise PairingError("No such phone.", 404)

    def revoke(self, device_id: str) -> bool:
        """Forget a phone: its token and its push subscription stop working."""
        with self._lock:
            state = self._read()
            gone = next((d for d in state.devices if d.id == device_id), None)
            if gone is None:
                return False
            state.devices = [d for d in state.devices if d.id != device_id]
            self._drop_endpoint(state, gone.push)
            self._write(state)
            return True

    def devices(self) -> list[PairedDevice]:
        with self._lock:
            return list(self._read().devices)

    def public_devices(self) -> list[dict[str, Any]]:
        return [d.public() for d in self.devices()]

    # -------------------------------------------------------------- push

    @staticmethod
    def _drop_endpoint(state: DevicesState, subscription: PushSubscription | None) -> None:
        """One browser has one endpoint: another record that holds it is the same phone."""
        for device in state.devices:
            if subscription and device.push and device.push.endpoint == subscription.endpoint:
                device.push = None

    def set_push(self, device_id: str, subscription: PushSubscription | None) -> None:
        with self._lock:
            state = self._read()
            self._drop_endpoint(state, subscription)
            for device in state.devices:
                if device.id == device_id:
                    device.push = subscription
                    self._write(state)
                    return
        raise PairingError("No such phone.", 404)

    def push_targets(self) -> list[PairedDevice]:
        return [d for d in self.devices() if d.push is not None]

    # ---------------------------------------------------------- presence

    def note_presence(self, device_id: str) -> None:
        """Mark a phone as open. Every authenticated call counts: the app polls.

        Process-local on purpose — presence is a hint for "don't buzz the
        pocket of someone already looking", never authority, so it does not
        survive a restart (and a restart means every app reloads anyway).
        """
        with self._lock:
            now = time.monotonic()
            self._presence[device_id] = now
            if len(self._presence) > 64:
                cutoff = now - PRESENCE_TTL_S
                for key, seen in list(self._presence.items()):
                    if seen < cutoff:
                        self._presence.pop(key, None)

    def is_present(self, device_id: str) -> bool:
        """Whether the phone called within ``PRESENCE_TTL_S`` (still open)."""
        with self._lock:
            seen = self._presence.get(device_id)
            return seen is not None and time.monotonic() - seen < PRESENCE_TTL_S


_DEVICES: MobileDevices | None = None
_DEVICES_LOCK = threading.Lock()


def get_devices() -> MobileDevices:
    """The process-wide device store (built on first use)."""
    global _DEVICES
    with _DEVICES_LOCK:
        if _DEVICES is None:
            _DEVICES = MobileDevices()
        return _DEVICES


def set_devices(devices: MobileDevices | None) -> None:
    """Test hook: swap the process-wide store."""
    global _DEVICES
    with _DEVICES_LOCK:
        _DEVICES = devices


def device_token_valid(token: str | None) -> bool:
    """Whether ``token`` is a live paired-phone token (for the outer boundary)."""
    try:
        return get_devices().authenticate(token) is not None
    except Exception:  # noqa: BLE001 — an unreadable store denies, never crashes the boundary
        return False


__all__ = [
    "CODE_TTL_S",
    "DECISION_CAPABILITIES",
    "GRANTED_CAPABILITIES",
    "GRANT_IDLE_S",
    "GRANT_TTL_S",
    "MAX_SESSION_IDS",
    "LEAD_CAPABILITIES",
    "OPT_IN_CAPABILITIES",
    "PRESENCE_TTL_S",
    "MobileDevices",
    "POLICY_VERSION",
    "PairedDevice",
    "PairingError",
    "PushSubscription",
    "device_token_valid",
    "get_devices",
    "normalize_code",
    "set_devices",
]

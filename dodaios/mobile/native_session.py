"""The paired phone's session, turns, stop and receipts (BL-010 T16).

Every call authorizes first (the device's scopes and granted sessions) and only
then touches the receipt ledger or the chat. One ledger session per device
carries the generation: a stop or a restart invalidates it, so a stale turn is
refused and a replayed operation returns its receipt without running again.
Nothing is queued while the phone is away and nothing is retried after an
uncertain dispatch. Diagnostics hold the trace, operation, outcome and
duration, never the text, a token or a key.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
import uuid
from dataclasses import dataclass
from typing import Any, Protocol

from dodaios.core.nelson_receipts import ReceiptConflict, ReceiptLedger, State
from dodaios.memory.vault.models import OWNER, Subject, for_turn
from dodaios.mobile.native_grants import Grant, NativeGrantError

log = logging.getLogger("dodaios.mobile.native_session")

#: The one ledger session of a device: its generation fences every operation.
DEVICE_SESSION = "native"

_REASONS = {
    State.RESERVED: "queued",
    State.DISPATCHING: "running",
    State.VERIFIED: "accepted",
    State.DENIED: "denied",
    State.CANCELLED: "cancelled",
    State.UNCERTAIN: "uncertain",
}


class TurnPort(Protocol):
    """What the phone's turns reach: the desktop's chat, or a fake in tests."""

    def ready(self) -> bool: ...

    async def send(self, session_id: str, text: str) -> str: ...

    async def stop(self, session_id: str) -> None: ...


class ChatServiceTurnPort:
    """The desktop chat service, built on first use like every other route does."""

    def __init__(self, state: Any) -> None:
        self._state = state

    def ready(self) -> bool:
        return (
            getattr(self._state, "agent_chat", None) is not None
            or getattr(self._state, "agent_chat_factory", None) is not None
        )

    async def _service(self) -> Any:
        from dodaios.agent_chat.app_service import service_from_state

        service = await asyncio.to_thread(service_from_state, self._state)
        if service is None:
            raise RuntimeError("chat_unavailable")
        return service

    async def send(self, session_id: str, text: str) -> str:
        from dodaios.agent_chat.send_queue import send_or_queue

        turn_id, queue_id = await send_or_queue(await self._service(), session_id, text)
        return turn_id or queue_id

    async def stop(self, session_id: str) -> None:
        await (await self._service()).cancel(session_id)


@dataclass(frozen=True, slots=True)
class Receipt:
    operation_id: str
    status: State
    generation: int
    trace_id: str

    def public(self) -> dict[str, Any]:
        """The ``Receipt`` contract."""
        return {
            "operation_id": self.operation_id,
            "status": self.status.value,
            "reason": _REASONS[self.status],
            "generation": self.generation,
            "trace_id": self.trace_id,
        }


def _trace(device_id: str, operation_id: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"dodaios-native:{device_id}:{operation_id}"))


def _diagnose(receipt: Receipt, device_id: str, started: float) -> None:
    log.info(
        "native op=%s trace=%s device=%s outcome=%s generation=%d ms=%d",
        receipt.operation_id, receipt.trace_id, device_id[:8], receipt.status.value,
        receipt.generation, int((time.monotonic() - started) * 1000),
    )


def authorize(grant: Grant, scope: str | None = None, session_id: str | None = None) -> None:
    """Deny before any processing: an ungranted scope or session is forbidden."""
    if scope is not None and scope not in grant.scopes:
        raise NativeGrantError("scope_not_granted", 403)
    if session_id is not None and session_id not in grant.session_ids:
        raise NativeGrantError("session_not_granted", 403)


def _conflict(exc: ReceiptConflict) -> NativeGrantError:
    stale = str(exc) in {"inactive_generation", "missing_session"}
    code = "stale_generation" if stale else str(exc)
    return NativeGrantError(code, 409)


async def read_session(ledger: ReceiptLedger, grant: Grant) -> dict[str, Any]:
    """The granted sessions and the device's generation; a fresh or ended one starts anew."""
    state = await asyncio.to_thread(ledger.current, grant.device_id, DEVICE_SESSION)
    if state is None or not state[1]:
        generation = await asyncio.to_thread(ledger.activate, grant.device_id, DEVICE_SESSION)
    else:
        generation = state[0]
    return {
        "session_ids": list(grant.session_ids),
        "generation": generation,
        "scopes": list(grant.scopes),
    }


def _subject(grant: Grant) -> Subject:
    """A phone's typed turns use the subject chosen at pairing; none means the owner."""
    return Subject.member(grant.subject_ref) if grant.subject_ref else OWNER


async def submit_turn(
    ledger: ReceiptLedger,
    port: TurnPort,
    grant: Grant,
    *,
    session_id: str,
    operation_id: str,
    generation: int,
    text: str,
) -> Receipt:
    authorize(grant, "conversation.write", session_id)
    started = time.monotonic()
    device = grant.device_id
    digest = hashlib.sha256(f"{session_id}\x1f{text}".encode()).digest()
    try:
        state = await asyncio.to_thread(
            ledger.reserve, device, DEVICE_SESSION, operation_id, digest, generation
        )
    except ReceiptConflict as exc:
        raise _conflict(exc) from exc
    if state is State.RESERVED and await asyncio.to_thread(
        ledger.claim, device, DEVICE_SESSION, operation_id, generation
    ):
        outcome = State.VERIFIED
        try:
            with for_turn(_subject(grant)):
                await port.send(session_id, text)
        except Exception:  # broad-except: the chat state is unknown, so the receipt says uncertain
            log.warning("native op=%s dispatch failed", operation_id, exc_info=True)
            outcome = State.UNCERTAIN
        await asyncio.to_thread(
            ledger.complete, device, DEVICE_SESSION, operation_id, generation, outcome
        )
    receipt = await read_receipt(ledger, grant, operation_id)
    if receipt is None:  # the row vanished under us: never claim a result
        raise NativeGrantError("operation_unknown", 409)
    _diagnose(receipt, device, started)
    return receipt


async def stop(
    ledger: ReceiptLedger,
    port: TurnPort,
    grant: Grant,
    *,
    session_id: str,
    operation_id: str,
    generation: int,
) -> Receipt:
    """End the phone's running work: the generation moves on, then the chat is stopped."""
    authorize(grant, "conversation.write", session_id)
    started = time.monotonic()
    cancelled = await asyncio.to_thread(ledger.cancel, grant.device_id, DEVICE_SESSION, generation)
    if not cancelled:
        raise NativeGrantError("stale_generation", 409)
    outcome = State.CANCELLED
    try:
        await port.stop(session_id)
    except Exception:  # broad-except: whether the chat stopped is unknown: uncertain
        log.warning("native op=%s stop failed", operation_id, exc_info=True)
        outcome = State.UNCERTAIN
    receipt = Receipt(
        operation_id, outcome, generation + 1, _trace(grant.device_id, operation_id)
    )
    _diagnose(receipt, grant.device_id, started)
    return receipt


async def read_receipt(
    ledger: ReceiptLedger, grant: Grant, operation_id: str
) -> Receipt | None:
    """Only this device's own operations; another device's id is simply unknown."""
    found = await asyncio.to_thread(ledger.receipt, grant.device_id, operation_id)
    if found is None:
        return None
    _session, generation, state = found
    return Receipt(operation_id, state, generation, _trace(grant.device_id, operation_id))


__all__ = [
    "DEVICE_SESSION",
    "ChatServiceTurnPort",
    "Receipt",
    "TurnPort",
    "authorize",
    "read_receipt",
    "read_session",
    "stop",
    "submit_turn",
]

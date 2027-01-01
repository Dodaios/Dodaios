"""Incremental parser for Pilot model output (BL-010 T09).

Pilot streams one JSON object per line, each shaped like one step of the
``computer`` tool, and this parser turns every complete line into the same
:class:`~dodaios.cu.direct.Step` the direct computer already executes. Parsing
is not permission: dispatch, approval and verification stay with the existing
computer-use path. The model output is untrusted, so any malformed line ends
the stream, and errors never echo its text.

After the first step that can change the screen, the rest of that response is
dropped: it was planned against a screen that no longer exists, and the next
step must be asked for against a fresh observation.

:class:`PilotRunner` (T10) runs that one step through
:meth:`DirectComputer.run_steps`, so the frame, window, desktop lock and
landing checks are the ones the ``computer`` tool already uses, and wraps it in
an operation receipt: a retried turn never presses twice.
"""

from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import json
import logging
import uuid
from collections.abc import AsyncIterable, Awaitable, Callable
from typing import Any

from dodaios.control.cancel import CancelToken
from dodaios.core.events import CUControlEnded, CUControlStarted
from dodaios.core.nelson_receipts import ReceiptConflict, ReceiptLedger, State
from dodaios.cu.direct import (
    ACTIONS,
    MAX_STEPS_PER_CALL,
    DirectComputer,
    Step,
    StepError,
    parse_steps,
)

log = logging.getLogger("dodaios.cu.pilot")

MAX_LINE = 4096
#: Non-mutating lines (screenshot, wait) one response may hold before its mutation.
MAX_OBSERVATIONS = MAX_STEPS_PER_CALL
APPROVAL_TIMEOUT_S = 60.0
FINISH = "finish"
_OBSERVE = frozenset({"screenshot", "wait"})
_APPROVAL_ACTIONS = frozenset({
    "click", "double_click", "right_click", "middle_click", "drag", "type", "key",
})
_FIELDS = frozenset(
    {"action", "x", "y", "to_x", "to_y", "text", "keys", "direction", "amount", "seconds"}
)


class PilotProtocolError(ValueError):
    """The model stream is invalid; nothing from it may run."""


@dataclasses.dataclass(frozen=True, slots=True)
class PilotApprovalRequest:
    owner: str
    session: str
    generation: int
    frame_id: str
    digest: bytes
    step: Step


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise PilotProtocolError("duplicate_field")
        result[key] = value
    return result


def _no_constant(_name: str) -> None:
    raise PilotProtocolError("invalid_number")


class PilotStream:
    """One parser per model response. An invalid line makes it terminal."""

    def __init__(self, allowed: frozenset[str] = frozenset(ACTIONS)) -> None:
        if not allowed <= frozenset(ACTIONS):
            raise ValueError("the Pilot allowlist can only narrow the computer-use actions")
        self._allowed = allowed
        self._buffer = bytearray()
        self._observations = 0
        self._failed = False
        self.finished = False
        self.mutated = False

    def feed(self, chunk: bytes) -> list[Step]:
        if self._failed or self.finished:
            raise PilotProtocolError("stream_closed")
        steps: list[Step] = []
        try:
            for byte in chunk:
                if self.mutated:
                    break
                if self.finished:
                    raise PilotProtocolError("stream_closed")
                if byte != 0x0A:
                    if len(self._buffer) >= MAX_LINE:
                        raise PilotProtocolError("line_size")
                    self._buffer.append(byte)
                    continue
                step = self._parse(bytes(self._buffer))
                self._buffer.clear()
                if step is None:
                    self.finished = True
                    continue
                if step.action in _OBSERVE:
                    if self._observations >= MAX_OBSERVATIONS:
                        raise PilotProtocolError("observation_limit")
                    self._observations += 1
                else:
                    self.mutated = True
                steps.append(step)
        except PilotProtocolError:
            self._failed = True
            self._buffer.clear()
            raise
        if self.mutated:
            self._buffer.clear()
        return steps

    def finish(self) -> None:
        """End of the response: a partial last line is an error unless a mutation ended it."""
        if self._failed or (self._buffer and not self.mutated):
            self._failed = True
            self._buffer.clear()
            raise PilotProtocolError("incomplete_stream")
        self.finished = True

    def _parse(self, raw: bytes) -> Step | None:
        if not raw:
            raise PilotProtocolError("empty_line")
        try:
            item = json.loads(
                raw.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_no_constant
            )
        except (UnicodeError, ValueError, RecursionError):
            raise PilotProtocolError("invalid_json") from None
        if not isinstance(item, dict) or not set(item) <= _FIELDS:
            raise PilotProtocolError("invalid_envelope")
        if item.get("action") == FINISH and set(item) == {"action"}:
            return None
        if item.get("action") not in self._allowed:
            raise PilotProtocolError("action_not_allowed")
        try:
            (step,) = parse_steps({"steps": [item]})
        except StepError:
            raise PilotProtocolError("invalid_step") from None
        return step


def _failure(code: str, error: str) -> dict[str, Any]:
    return {"success": False, "executed": [], "error_code": code, "error": error}


class PilotRunner:
    """Reads one model response and runs at most one mutation from it."""

    def __init__(
        self,
        computer: DirectComputer,
        ledger: ReceiptLedger,
        *,
        scope: str,
        enabled: Callable[[], bool],
        allowed: frozenset[str] = frozenset(ACTIONS),
        approval: Callable[[PilotApprovalRequest], Awaitable[bool]] | None = None,
    ) -> None:
        self._computer = computer
        self._ledger = ledger
        self._scope = scope
        self._enabled = enabled
        self._allowed = allowed
        self._approval = approval

    @staticmethod
    def digest(step: Step, frame_id: str) -> bytes:
        payload = {"frame_id": frame_id, "step": dataclasses.asdict(step)}
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).digest()

    async def run(
        self,
        *,
        owner: str,
        session: str,
        generation: int,
        turn_id: str,
        chunks: AsyncIterable[bytes],
        frame_id: str,
        bus: Any = None,
    ) -> dict[str, Any]:
        """``turn_id`` names the model response; a retry of it must reuse the id."""
        if not self._enabled():
            result = _failure("pilot_disabled", "Pilot is off, so nothing was done.")
            result["blocked"] = "pilot_disabled"
            return result
        from dodaios.harness.computer_use_context import (  # noqa: PLC0415
            register_active_cu_token,
            unregister_active_cu_token,
        )

        token = CancelToken()
        register_active_cu_token(token)
        mission_id = "pilot-" + uuid.uuid4().hex[:10]
        announced = False
        try:
            if bus is not None:
                announced = True
                await bus.publish(CUControlStarted(mission_id=mission_id))
            stream = PilotStream(self._allowed)
            try:
                steps = await self._read(stream, chunks, token)
            except PilotProtocolError as exc:
                log.info("[pilot] response refused: %s", exc)
                return _failure(str(exc), "The Pilot response was invalid, so nothing was done.")
            if steps is None or token.is_cancelled():
                await asyncio.to_thread(self._ledger.cancel, self._scope, session, generation)
                result = _failure("pilot_stopped", "The user stopped Pilot; nothing more was done.")
                result["stopped"] = True
                return result
            mutation = next((s for s in steps if s.action not in _OBSERVE), None)
            waits = [s for s in steps[: steps.index(mutation) if mutation else None]
                     if s.action == "wait"]
            if waits or mutation is None:
                # A wait changes the screen the rest was planned on: run it, then re-plan.
                result = await self._computer.run_steps(
                    owner, waits or [Step("screenshot")], frame_id=frame_id, bus=bus
                )
            else:
                result = await self._mutate(owner, session, generation, turn_id, mutation,
                                            frame_id, bus, token)
            if token.is_cancelled():
                await asyncio.to_thread(self._ledger.cancel, self._scope, session, generation)
                result["stopped"] = True
            finished = stream.finished and mutation is None
            result["finished"] = finished
            result["replan"] = not finished
            return result
        finally:
            unregister_active_cu_token(token)
            if announced:
                await bus.publish(CUControlEnded(
                    mission_id=mission_id, reason=token.reason or "finished"
                ))

    async def _read(
        self, stream: PilotStream, chunks: AsyncIterable[bytes], token: CancelToken
    ) -> list[Step] | None:
        steps: list[Step] = []
        iterator = aiter(chunks)
        stop = asyncio.create_task(token.wait_until_cancelled())
        next_chunk: asyncio.Future[bytes] | None = None
        try:
            while not token.is_cancelled():
                next_chunk = asyncio.ensure_future(anext(iterator))
                done, _ = await asyncio.wait(
                    {next_chunk, stop}, return_when=asyncio.FIRST_COMPLETED
                )
                if stop in done:
                    await self._drop_pending_chunk(next_chunk)
                    return None
                try:
                    chunk = next_chunk.result()
                except StopAsyncIteration:  # The model ended normally; validate its final line.
                    stream.finish()
                    break
                steps += stream.feed(chunk)
                if stream.mutated or stream.finished:
                    break
            return None if token.is_cancelled() else steps
        finally:
            stop.cancel()
            if next_chunk is not None and not next_chunk.done():
                await self._drop_pending_chunk(next_chunk)
            close = getattr(iterator, "aclose", None)
            if close is not None:
                await close()

    @staticmethod
    async def _drop_pending_chunk(chunk: asyncio.Future[bytes]) -> None:
        chunk.cancel()
        (outcome,) = await asyncio.gather(chunk, return_exceptions=True)
        if isinstance(outcome, asyncio.CancelledError):
            log.debug("[pilot] pending model chunk cancelled after Stop")
        elif isinstance(outcome, BaseException):
            log.warning("[pilot] pending model chunk failed during Stop: %s", outcome)

    async def _mutate(
        self,
        owner: str,
        session: str,
        generation: int,
        op: str,
        step: Step,
        frame_id: str,
        bus: Any,
        token: CancelToken,
    ) -> dict[str, Any]:
        ledger, scope = self._ledger, self._scope
        try:
            state = await asyncio.to_thread(
                ledger.reserve, scope, session, op, self.digest(step, frame_id), generation
            )
        except ReceiptConflict as exc:
            log.info("[pilot] operation %s refused: %s", op, exc)
            return _failure(str(exc), "This Pilot operation cannot run, so nothing was done.")
        if state is not State.RESERVED:
            result = await self._computer.run_steps(
                owner, [Step("screenshot")], frame_id=frame_id, bus=bus
            )
            result.update(success=state is State.VERIFIED, executed=[], replayed=True,
                          receipt=state.value)
            return result
        gate = {"called": False, "claimed": False, "approved": step.action not in _APPROVAL_ACTIONS}
        digest = self.digest(step, frame_id)

        async def approve() -> bool:
            gate["called"] = True
            if self._approval is None:
                return False
            try:
                gate["approved"] = await asyncio.wait_for(
                    self._approval(
                        PilotApprovalRequest(owner, session, generation, frame_id, digest, step)
                    ),
                    timeout=APPROVAL_TIMEOUT_S,
                )
            except TimeoutError:
                log.info("[pilot] approval timed out")
                return False
            return gate["approved"]

        async def claim() -> bool:
            gate["called"] = True
            if token.is_cancelled():
                return False
            gate["claimed"] = await asyncio.to_thread(ledger.claim, scope, session, op, generation)
            return gate["claimed"] and not token.is_cancelled()

        try:
            result = await self._computer.run_steps(
                owner, [step], frame_id=frame_id,
                pre_gate=approve if step.action in _APPROVAL_ACTIONS else None,
                gate=claim, bus=bus,
            )
        except BaseException:  # broad-except: the receipt is settled, then re-raised
            await self._settle(session, op, generation, gate, success=False)
            raise
        result["receipt"] = (
            await self._settle(session, op, generation, gate, success=bool(result.get("success")))
        ).value
        if gate["called"] and not gate["approved"] and step.action in _APPROVAL_ACTIONS:
            if self._approval is None:
                result["approval_required"] = True
                result["error_code"] = "approval_required"
            else:
                result["error_code"] = "approval_denied"
        return result

    async def _settle(
        self, session: str, op: str, generation: int, gate: dict[str, bool], *, success: bool
    ) -> State:
        ledger, scope = self._ledger, self._scope
        if not gate["claimed"]:
            await asyncio.to_thread(ledger.deny, scope, session, op, generation)
            return State.DENIED
        state = State.VERIFIED if success else State.UNCERTAIN
        await asyncio.to_thread(ledger.complete, scope, session, op, generation, state)
        return state

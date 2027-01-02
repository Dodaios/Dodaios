"""Yield Folio's background model calls (research, the reviewer of a missed goal) to the
interactive sessions sharing their seat."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any, Final

from dodaios.core.trigger_context import CapacityDeferred
from dodaios.self_build import brain

#: The slowest seat research still waits for, a local model on a CPU alone: it reads
#: a prompt at about this many tokens a second, and writes about this many.
SLOW_READ_TOKENS_PER_S: Final[float] = 20.0
SLOW_WRITE_TOKENS_PER_S: Final[float] = 5.0
#: Characters of a prompt to a token, counted low so the time is never short.
PROMPT_CHARS_PER_TOKEN: Final[int] = 3


class ForegroundActive(CapacityDeferred):
    """Only the person's own sessions kept research from an answer: retry at the next
    research pass, without counting this as a provider failure."""


def occupied(chat: Any) -> set[str]:
    from dodaios.agent_chat.service import session_runner
    from dodaios.self_build.code.seat import SEATS

    result: set[str] = set()
    for sid in chat.running_session_ids():
        session = chat.store.get_session(sid)
        if session is None:
            result.add("*")
            continue
        runner = session_runner(session)
        result.add(session.provider)
        if runner in SEATS:
            result.add(SEATS[runner][0])
        elif not session.provider or runner == "unknown":
            result.add("*")
    return result


def seconds_for(system: str, prompt: str, max_tokens: int) -> float:
    """How long one call may run before its seat is given up: the self-build loop's
    own limit (:data:`brain.TIMEOUT_S`), and the time the slowest seat needs to read
    ``system`` and ``prompt`` and write all of ``max_tokens``. The time reaches the seat
    itself (``ask_seat`` sends it as ``BrainRequest.timeout_s``): a local server may stay
    silent that long, a subscription CLI may run that long. A faster seat answers sooner;
    only one that stopped is waited for this long."""
    read = (len(system) + len(prompt)) / PROMPT_CHARS_PER_TOKEN / SLOW_READ_TOKENS_PER_S
    return brain.TIMEOUT_S + read + max_tokens / SLOW_WRITE_TOKENS_PER_S


async def answer(
    config: Any,
    system: str,
    prompt: str,
    *,
    occupied_seats: Callable[[], set[str]],
    max_tokens: int,
    avoid: frozenset[str] = frozenset(),
) -> tuple[str, str, bool]:
    """The first reply of a subscription or local seat (``brain.seats``) that is not in
    ``avoid`` and that the person is not using: ``(the reply, its seat, whether a seat was
    left to the person)``. A seat the person takes while it answers is left within about a
    second. When no seat answered, the reply is empty and the seat is the last free one
    that failed, could not be built or ran out of time (empty when none was asked)."""
    seats = await asyncio.to_thread(brain.seats, config)
    timeout_s = seconds_for(system, prompt, max_tokens)
    deferred, failed = False, ""
    for seat in seats:
        if seat.provider in avoid:
            continue

        def busy(provider: str = seat.provider) -> bool:
            active = occupied_seats()
            return "*" in active or provider in active

        if busy():
            deferred = True
            continue
        work = asyncio.create_task(
            brain.ask_seat(seat, system, prompt, max_tokens=max_tokens, timeout_s=timeout_s)
        )
        try:
            while not work.done() and not busy():
                await asyncio.wait({work}, timeout=1)
            if work.done():
                reply = await work
                if reply:
                    return reply, seat.provider, deferred
                failed = seat.provider
            else:
                deferred = True
        finally:
            work.cancel()
            await asyncio.gather(work, return_exceptions=True)
    return "", failed, deferred


async def complete(
    config: Any,
    system: str,
    prompt: str,
    *,
    occupied_seats: Callable[[], set[str]],
    max_tokens: int,
) -> str:
    reply, failed, deferred = await answer(
        config, system, prompt, occupied_seats=occupied_seats, max_tokens=max_tokens
    )
    if reply:
        return reply
    # A free seat that gave nothing is a failure even while another seat is the
    # person's: waiting for them would only repeat the call it could not answer.
    if deferred and not failed:
        raise ForegroundActive("foreground work occupies research capacity")
    raise CapacityDeferred("no subscription or local seat answered")

"""Yield Folio's background model calls (research, the reviewer of a missed goal) to the
interactive sessions sharing their seat."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from dodaios.core.trigger_context import CapacityDeferred
from dodaios.self_build import brain


class ForegroundActive(CapacityDeferred):
    """Retry at the next research pass, without counting this as a provider failure."""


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
        work = asyncio.create_task(brain.ask_seat(seat, system, prompt, max_tokens=max_tokens))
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
    reply, _, deferred = await answer(
        config, system, prompt, occupied_seats=occupied_seats, max_tokens=max_tokens
    )
    if reply:
        return reply
    if deferred:
        raise ForegroundActive("foreground work occupies research capacity")
    raise CapacityDeferred("no subscription or local seat answered")

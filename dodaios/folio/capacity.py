"""Yield the research model to interactive sessions sharing its seat."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from dodaios.core.trigger_context import CapacityDeferred
from dodaios.self_build import brain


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


async def complete(
    config: Any,
    system: str,
    prompt: str,
    *,
    occupied_seats: Callable[[], set[str]],
    max_tokens: int,
) -> str:
    seats = await asyncio.to_thread(brain.seats, config)
    deferred = False  # a seat was the person's, before or during its call
    failed = False  # a seat research had to itself was asked and gave nothing
    for seat in seats:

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
                    return reply
                failed = True
            else:
                deferred = True
        finally:
            work.cancel()
            await asyncio.gather(work, return_exceptions=True)
    # A free seat that gave nothing is a failure even while another seat is the
    # person's: waiting for them would only repeat the call it could not answer.
    if deferred and not failed:
        raise ForegroundActive("foreground work occupies research capacity")
    raise CapacityDeferred("no subscription or local seat answered")

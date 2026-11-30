"""Keep a Devin Cloud relay open after its turn, without keeping the thread busy.

A cloud session can say nothing for a long time. After :data:`QUIET_LIMIT_S`
the turn ends as still working and the relay goes on being read, so what Devin
says later still reaches the thread. The relay is closed (never the cloud
session) by the next message, by Dodaios closing, or after
:data:`WATCH_LIMIT_S`; only the person's Stop cancels the cloud reply.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Coroutine
from typing import Any

from dodaios.agent_chat.events import make_event

log = logging.getLogger(__name__)

#: News-free time after which a cloud turn frees its thread.
QUIET_LIMIT_S: float = 600.0
#: The longest a relay is watched after its turn.
WATCH_LIMIT_S: float = 6 * 3600.0
TICK_S: float = 1.0

_Keep = Callable[[str, Callable[[asyncio.Event], Awaitable[None]]], None]


async def follow(
    handle: Any,
    acp: Any,
    driving: Coroutine[Any, Any, Any],
    *,
    keep: _Keep,
    still_working: Callable[[str | None], Any],
) -> Any:
    """Run a turn's CLI; hand a quiet cloud relay over and end the turn.

    ``keep`` registers the watch so the thread's next turn can close it, and
    ``still_working`` builds the outcome of the turn that is handed over.
    """
    if not getattr(acp, "cloud", False):
        return await driving
    relay = asyncio.ensure_future(driving)
    try:
        while not relay.done() and acp.quiet_for() < QUIET_LIMIT_S:
            await asyncio.wait({relay}, timeout=TICK_S)
    except asyncio.CancelledError:
        await _close(relay)
        raise
    if relay.done():
        return relay.result()
    session_id = handle.session.session_id
    payload = {
        "kind": "devin_cloud_still_working",
        "turn_id": handle.turn_id,
        "text": "Devin Cloud still working.",
        "cloud_url": acp.link,
    }
    await handle.emit(make_event("notice", payload))
    log.info("module=devin turn=%s cloud relay handed to the watcher", handle.turn_id)
    keep(session_id, lambda hurry: _watch(handle.turn_id, relay, hurry))
    return still_working(acp.vendor_session)


async def _watch(turn_id: str, relay: asyncio.Future[Any], hurry: asyncio.Event) -> None:
    hurried = asyncio.ensure_future(hurry.wait())
    try:
        await asyncio.wait(
            {relay, hurried}, timeout=WATCH_LIMIT_S, return_when=asyncio.FIRST_COMPLETED
        )
    finally:
        hurried.cancel()
        reason = "relay ended" if relay.done() else "next message" if hurry.is_set() else "closed"
        await _close(relay)
        log.info("module=devin turn=%s cloud watch over: %s", turn_id, reason)


async def _close(relay: asyncio.Future[Any]) -> None:
    """End the relay process; without a Stop it sends the cloud nothing."""
    if not relay.done():
        relay.cancel()
    results = await asyncio.gather(relay, return_exceptions=True)
    if isinstance(results[0], Exception):
        log.warning("module=devin cloud relay failed: %s", type(results[0]).__name__)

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
from dataclasses import dataclass, field
from typing import Any, Final

from dodaios.agent_chat.events import make_event

log = logging.getLogger(__name__)

#: News-free time after which a cloud turn frees its thread.
QUIET_LIMIT_S: float = 600.0
#: The longest a relay is watched after its turn.
WATCH_LIMIT_S: float = 6 * 3600.0
TICK_S: float = 1.0
#: How long Stop waits for a watched relay to wind down.
STOP_LIMIT_S: float = 15.0

_STOP_WARNING: Final[str] = (
    "The reply was cancelled. The Devin Cloud session may keep working and using "
    "credit; end it on its page to be sure."
)


@dataclass(slots=True)
class _Watched:
    handle: Any
    relay: asyncio.Future[Any]
    finished: asyncio.Event = field(default_factory=asyncio.Event)


#: Relays still read after their turn ended, one per thread at most.
_WATCHED: dict[str, _Watched] = {}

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
    warner = asyncio.ensure_future(_warn_on_stop(handle, acp))
    try:
        while not relay.done() and acp.quiet_for() < QUIET_LIMIT_S:
            await asyncio.wait({relay}, timeout=TICK_S)
    except asyncio.CancelledError:
        await _close(relay)
        await _settle(handle, warner)
        raise
    if relay.done():
        await _settle(handle, warner)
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
    watched = _WATCHED[session_id] = _Watched(handle, relay)
    keep(session_id, lambda hurry: _watch(watched, warner, hurry))
    return still_working(acp.vendor_session)


def is_watched(session_id: str) -> bool:
    watched = _WATCHED.get(session_id)
    return watched is not None and not watched.relay.done()


async def stop(session_id: str) -> bool:
    """The person's Stop on a watched relay: cancel the cloud reply and warn."""
    watched = _WATCHED.get(session_id)
    if watched is None or watched.relay.done():
        return False
    watched.handle.cancel.set()
    try:
        async with asyncio.timeout(STOP_LIMIT_S):
            await watched.finished.wait()
    except TimeoutError:
        log.warning("module=devin cloud relay did not stop in time")
        watched.relay.cancel()
    return True


def close(session_id: str) -> None:
    """Stop reading a thread's relay; nothing is sent to the cloud session."""
    watched = _WATCHED.get(session_id)
    if watched is not None:
        watched.relay.cancel()


async def _warn_on_stop(handle: Any, acp: Any) -> None:
    await handle.cancel.wait()
    if not acp.acp_session:
        return  # no cloud session was opened, so none can go on
    payload = {
        "kind": "devin_cloud_stop_warning",
        "turn_id": handle.turn_id,
        "text": _STOP_WARNING,
        "cloud_url": acp.link,
    }
    await handle.emit(make_event("notice", payload))


async def _settle(handle: Any, warner: asyncio.Future[Any]) -> None:
    """Let a pressed Stop show its warning; otherwise there is none to show."""
    if not handle.cancel.is_set():
        warner.cancel()
    results = await asyncio.gather(warner, return_exceptions=True)
    if isinstance(results[0], Exception):
        log.warning("module=devin stop warning failed: %s", type(results[0]).__name__)


async def _watch(watched: _Watched, warner: asyncio.Future[Any], hurry: asyncio.Event) -> None:
    handle, relay = watched.handle, watched.relay
    hurried = asyncio.ensure_future(hurry.wait())
    try:
        await asyncio.wait(
            {relay, hurried}, timeout=WATCH_LIMIT_S, return_when=asyncio.FIRST_COMPLETED
        )
    finally:
        hurried.cancel()
        reason = "relay ended" if relay.done() else "next message" if hurry.is_set() else "closed"
        await _close(relay)
        await _settle(handle, warner)
        session_id = handle.session.session_id
        if _WATCHED.get(session_id) is watched:
            del _WATCHED[session_id]
        watched.finished.set()
        log.info("module=devin turn=%s cloud watch over: %s", handle.turn_id, reason)


async def _close(relay: asyncio.Future[Any]) -> None:
    """End the relay process; without a Stop it sends the cloud nothing."""
    if not relay.done():
        relay.cancel()
    results = await asyncio.gather(relay, return_exceptions=True)
    if isinstance(results[0], Exception):
        log.warning("module=devin cloud relay failed: %s", type(results[0]).__name__)

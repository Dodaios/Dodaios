"""Keep native thread title commits ordered without blocking the serving loop."""

from __future__ import annotations

import asyncio
import weakref
from collections.abc import Callable

_locks: weakref.WeakValueDictionary[tuple[asyncio.AbstractEventLoop, str], asyncio.Lock] = (
    weakref.WeakValueDictionary()
)


async def persist_title(write: Callable[[str, str], bool], session_id: str, title: str) -> bool:
    """Multiple title sources can race. Only serialize the same conversation."""
    key = (asyncio.get_running_loop(), session_id)
    async with _locks.setdefault(key, asyncio.Lock()):
        pending = asyncio.create_task(asyncio.to_thread(write, session_id, title))
        try:
            return await asyncio.shield(pending)
        except asyncio.CancelledError:
            # A worker already writing cannot be cancelled. Keep its place in
            # line until the commit finishes, even when its watcher was closed.
            await pending
            raise

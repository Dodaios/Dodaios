"""Debounced BrainToolsChanged subscriber helper for BrainManager."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

log = logging.getLogger(__name__)

_DEBOUNCE_S = 0.5


def make_debounced_tools_handler(
    refresh: Callable[[], Awaitable[Any]],
) -> Callable[[Any], Awaitable[None]]:
    """Coalesce rapid BrainToolsChanged bursts into a single tool refresh."""
    pending: asyncio.Task[None] | None = None

    async def _on_tools_changed(ev: Any) -> None:
        nonlocal pending
        if pending is not None and not pending.done():
            pending.cancel()

        async def _run(reason: str) -> None:
            await asyncio.sleep(_DEBOUNCE_S)
            log.info("BrainToolsChanged received (reason=%s); refreshing tools", reason)
            await refresh()

        pending = asyncio.create_task(
            _run(str(getattr(ev, "reason", ""))),
            name="brain-tools-refresh-debounce",
        )

    return _on_tools_changed

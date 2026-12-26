"""Short blocking steps on the way from a voice gesture to usable audio."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from functools import cache
from typing import TYPE_CHECKING, ParamSpec, TypeVar

if TYPE_CHECKING:
    from anyio import CapacityLimiter
    from anyio.lowlevel import RunVar

_P = ParamSpec("_P")
_T = TypeVar("_T")
log = logging.getLogger(__name__)


@cache
def _capacity() -> RunVar[CapacityLimiter]:
    from anyio.lowlevel import RunVar

    return RunVar("voice_startup_io")


async def run_startup_io(
    fn: Callable[_P, _T], /, *args: _P.args, **kwargs: _P.kwargs,
) -> _T:
    """Keep local call setup independent of background jobs in the default pool."""
    from anyio import CapacityLimiter, to_thread

    # Share the loop's warm workers, with independent capacity for parallel
    # history, session assembly, deadline discovery and recorder writes.
    key = _capacity()
    limit = key.get(None)
    if limit is None:
        limit = CapacityLimiter(4)
        key.set(limit)
    queued = time.monotonic()

    def run() -> _T:
        started = time.monotonic()
        try:
            return fn(*args, **kwargs)
        finally:
            finished = time.monotonic()
            if finished - queued >= 0.2:
                # Never log arguments, conversation text or account details.
                log.info(
                    "Voice startup work=%s queue_ms=%.0f run_ms=%.0f",
                    getattr(fn, "__name__", type(fn).__name__),
                    (started - queued) * 1000, (finished - started) * 1000,
                )

    return await to_thread.run_sync(run, limiter=limit)

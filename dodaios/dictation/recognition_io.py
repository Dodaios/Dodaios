"""Reserve bounded worker capacity for dictation, independent of desktop I/O."""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections.abc import Callable
from functools import cache
from typing import TYPE_CHECKING, Literal, ParamSpec, TypeVar

if TYPE_CHECKING:
    from anyio import CapacityLimiter
    from anyio.lowlevel import RunVar

_T = TypeVar("_T")
_P = ParamSpec("_P")
_Lane = Literal["setup", "decode", "recovery", "delivery"]
log = logging.getLogger(__name__)


@cache
def _key(lane: _Lane) -> RunVar[CapacityLimiter]:
    from anyio.lowlevel import RunVar

    return RunVar(f"dictation_{lane}")


def _limit(lane: _Lane) -> CapacityLimiter:
    """Reuse the server's workers. Each loop owns and retires its own workers."""
    from anyio import CapacityLimiter

    key = _key(lane)
    limit = key.get(None)
    if limit is None:
        # A cold build cannot occupy the slot that must read an already warm
        # worker. A blocked pipe read must never prevent its own recovery.
        limit = CapacityLimiter(1 if lane == "recovery" else 2)
        key.set(limit)
    return limit


def observe_abandoned(done: asyncio.Task[object]) -> None:
    """Consume late errors without writing audio or transcript content to the log."""
    if not done.cancelled() and (error := done.exception()) is not None:
        log.debug("Abandoned dictation I/O finished with %s", type(error).__name__)


async def _run(lane: _Lane, fn: Callable[_P, _T], *args: _P.args, **kwargs: _P.kwargs) -> _T:
    from anyio.to_thread import run_sync

    abandoned = threading.Event()

    def execute() -> _T:
        if abandoned.is_set() and lane != "recovery":
            raise asyncio.CancelledError
        return fn(*args, **kwargs)

    # A cancelled asyncio waiter cannot stop an already running device or file
    # operation. Keep its capacity reserved until it actually returns.
    task = asyncio.create_task(run_sync(execute, limiter=_limit(lane)))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        abandoned.set()
        task.add_done_callback(observe_abandoned)
        raise


async def run_recognizer_setup(fn: Callable[_P, _T], *args: _P.args, **kwargs: _P.kwargs) -> _T:
    """Resolve recognition settings or warm the engine off the shared work queue."""
    return await _run("setup", fn, *args, **kwargs)


async def run_delivery_io(fn: Callable[_P, _T], *args: _P.args, **kwargs: _P.kwargs) -> _T:
    """Deliver or save recognized words without waiting on cold model loads."""
    return await _run("delivery", fn, *args, **kwargs)


async def run_decode(fn: Callable[[], _T]) -> _T:
    """Run a guarded pipe exchange, separate from model preparation."""
    from anyio.to_thread import run_sync

    queued = time.perf_counter()

    def timed_read() -> tuple[_T, float, float]:
        started = time.perf_counter()
        return fn(), started, time.perf_counter()

    result, started, finished = await run_sync(timed_read, limiter=_limit("decode"))
    dispatch, delivery = started - queued, time.perf_counter() - finished
    if max(dispatch, delivery) >= 0.1:
        log.info(
            "Local dictation I/O delayed: dispatch=%.0f ms, worker=%.0f ms, resume=%.0f ms",
            dispatch * 1000,
            (finished - started) * 1000,
            delivery * 1000,
        )
    return result


async def run_recovery(fn: Callable[[], None]) -> None:
    """Drop a failed worker even when every reader is blocked on a response."""
    await _run("recovery", fn)

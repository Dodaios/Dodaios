"""Reserve bounded worker capacity for dictation, independent of desktop I/O."""

from __future__ import annotations

import asyncio
import logging
import queue
import threading
import time
import weakref
from collections.abc import Callable
from concurrent.futures import Future
from contextvars import copy_context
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


def observe_abandoned(done: asyncio.Future[object]) -> None:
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


class DecodeReader:
    """One pipe reader per model. Never join a wedged decoder at Python exit."""

    def __init__(self) -> None:
        self._jobs: queue.SimpleQueue[Callable[[], None] | None] = queue.SimpleQueue()
        self._lock = threading.Lock()
        self._retire = weakref.finalize(self, self._jobs.put, None)
        # Neither the thread nor a completed job may retain the model owner.
        threading.Thread(
            target=self._serve, args=(self._jobs,), name="dictation-reader", daemon=True
        ).start()

    @staticmethod
    def _serve(jobs: queue.SimpleQueue[Callable[[], None] | None]) -> None:
        while (job := jobs.get()) is not None:
            job()
            del job

    def close(self) -> None:
        with self._lock:
            self._retire()

    def submit(self, fn: Callable[[], _T]) -> asyncio.Future[_T]:
        future: Future[_T] = Future()
        context = copy_context()

        def execute() -> None:
            if not future.set_running_or_notify_cancel():
                return
            try:
                future.set_result(context.run(fn))
            except BaseException as exc:  # broad-except: forward cancellation and pipe errors
                future.set_exception(exc)

        with self._lock:
            if not self._retire.alive:
                raise RuntimeError("The dictation reader has been retired")
            self._jobs.put(execute)
        return asyncio.wrap_future(future)


def prepare_reader() -> DecodeReader | None:
    """Start the reader on the model loader's thread, never at desktop boot."""
    try:
        return DecodeReader()
    except RuntimeError:
        log.warning("Dedicated reader unavailable, using the shared decode lane")
        return None


def dispatch_decode(
    reader: DecodeReader | None, fn: Callable[[], _T]
) -> asyncio.Future[_T]:
    """Queue warm reads immediately, before yielding to a busy desktop loop."""
    if reader is None:
        return asyncio.create_task(run_decode(fn))
    queued = time.perf_counter()
    started = finished = queued

    def read() -> _T:
        nonlocal started, finished
        started = time.perf_counter()
        try:
            return fn()
        finally:
            finished = time.perf_counter()

    def report(_done: asyncio.Future[_T]) -> None:
        _report_delay(queued, started, finished)

    work = reader.submit(read)
    work.add_done_callback(report)
    return work


async def run_decode(fn: Callable[[], _T]) -> _T:
    """Run a cold pipe exchange, separate from model preparation."""
    from anyio.to_thread import run_sync

    queued = time.perf_counter()

    def timed_read() -> tuple[_T, float, float]:
        started = time.perf_counter()
        return fn(), started, time.perf_counter()

    result, started, finished = await run_sync(timed_read, limiter=_limit("decode"))
    _report_delay(queued, started, finished)
    return result


def _report_delay(queued: float, started: float, finished: float) -> None:
    dispatch, delivery = started - queued, time.perf_counter() - finished
    if max(dispatch, delivery) >= 0.1:
        log.info(
            "Local dictation I/O delayed: dispatch=%.0f ms, worker=%.0f ms, resume=%.0f ms",
            dispatch * 1000,
            (finished - started) * 1000,
            delivery * 1000,
        )


async def run_recovery(fn: Callable[[], None]) -> None:
    """Drop a failed worker even when every reader is blocked on a response."""
    await _run("recovery", fn)

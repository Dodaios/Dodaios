"""One queue for the start-up work that waits behind the wake-model gate.

When the wake model has loaded (or the bounded wait for it ran out), a start
used to release everything at once: the brain build, the ambient loops, the
registry scans, the route imports, the cache warm-up and a file-index walk per
restored workspace. Each of those holds the interpreter lock for hundreds of
milliseconds, and together they kept the window's first clicks waiting for
seconds (ADR-0049, "Keep the boot path empty").

This queue runs that work one item at a time, in priority order and then in
the order it was handed in, with a short gap between two items. Before each
item it gives way to the requests the window is making, for a bounded moment
(``requests_first``), so a click is answered before the next item starts.

Nothing here waits forever:

* the gate is ``runtime_refs.await_wake_model_ready``, a no-op without a wake
  model (headless, voice off, tests) and bounded otherwise;
* ``requests_first`` is bounded by its own owner (``FastBootstrap.wait_quiet``);
* a caller that is cancelled cancels its item, queued or running;
* :func:`close_boot_queue` (called by ``WebServer.stop``) cancels what is left.

An item keeps its own logic and its own error handling. An exception that
escapes it is logged here with its traceback, handed to the caller that awaits
it, and never stops the items behind it.
"""

from __future__ import annotations

import asyncio
import heapq
import itertools
import weakref
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, TypeVar

from loguru import logger

T = TypeVar("T")

# The pause between the end of one item and the start of the next. Long enough
# for the loop to answer what queued up behind an item; short enough that a
# start with a dozen items finishes within a few seconds of the gate.
DEFAULT_GAP_S = 0.3

# How long an item gives way to an open request before it starts anyway. A
# stream or a long poll keeps a request open, so this is a bound, not a wait.
REQUESTS_FIRST_MAX_S = 0.5

# How long the gate waits for the wake model before the queue starts anyway.
GATE_TIMEOUT_S = 12.0

# Priorities: lower runs first. Equal priorities run in the order handed in.
FIRST = 0  # what a person's first action waits for (the brain, voice warm-up)
# The services a first chat reaches right after the brain (the ambient loops'
# bus subscribers, MCP servers, workflows): ahead of route imports and scans.
EARLY = 5
NORMAL = 10  # everything else
# Work nobody waits for at start: a restored workspace's file-index walk is
# built on demand when a person searches before it ran (``file_index``).
LATER = 20


@dataclass(order=True)
class _Item:
    priority: int
    seq: int
    name: str = field(compare=False)
    work: Callable[[], Awaitable[Any]] = field(compare=False)
    future: asyncio.Future[Any] = field(compare=False)


class BootQueue:
    """Run post-gate start-up work serially, with gaps, behind the window's requests."""

    def __init__(
        self,
        *,
        gap_s: float | None = None,
        gate: Callable[[], Awaitable[Any]] | None = None,
        requests_first: Callable[[], Awaitable[Any]] | None = None,
    ) -> None:
        self.gap_s = DEFAULT_GAP_S if gap_s is None else gap_s
        self._gate = gate if gate is not None else _wake_model_gate
        # Set by the desktop boot to ``FastBootstrap.wait_quiet``; None elsewhere.
        self.requests_first = requests_first
        self._heap: list[_Item] = []
        self._seq = itertools.count()
        self._worker: asyncio.Task[None] | None = None
        self._running: asyncio.Task[Any] | None = None
        self._gate_passed = False
        self._last_finished: float | None = None
        self._closed = False

    # ---- handing work in -------------------------------------------------

    def submit(
        self, name: str, work: Callable[[], Awaitable[T]], *, priority: int = NORMAL
    ) -> asyncio.Future[T]:
        """Queue ``work`` (a callable returning an awaitable) and return its future.

        Cancelling the future takes the item out of the queue, or cancels it if
        it is already running. After :meth:`close` the future comes back
        cancelled: a stopping app starts no new start-up work.
        """
        loop = asyncio.get_running_loop()
        future: asyncio.Future[T] = loop.create_future()
        # An escaped exception is logged by the worker; a caller that never
        # awaits the future must not add asyncio's "never retrieved" on top.
        future.add_done_callback(_mark_retrieved)
        if self._closed:
            # A stopping app starts no new start-up work: a late caller (a
            # file-index timer firing during teardown) gets a cancelled future.
            logger.debug("Boot queue: closed; {} not queued", name)
            future.cancel()
            return future
        heapq.heappush(self._heap, _Item(priority, next(self._seq), name, work, future))
        if self._worker is None or self._worker.done():
            self._worker = loop.create_task(self._drain(), name="boot-queue")
        return future

    def pending_names(self) -> list[str]:
        """The names still waiting, in the order they would run (diagnostics, tests)."""
        return [item.name for item in sorted(self._heap) if not item.future.done()]

    @property
    def closed(self) -> bool:
        return self._closed

    # ---- running it ------------------------------------------------------

    async def _drain(self) -> None:
        loop = asyncio.get_running_loop()
        if not self._gate_passed:
            try:
                await self._gate()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001  # broad-except: a broken gate must not hold the start
                logger.opt(exception=exc).warning("Boot queue: gate failed; starting anyway")
            self._gate_passed = True
        while True:
            self._drop_cancelled()
            if not self._heap:
                # Idle: the next submit starts a new worker, so no task lingers.
                return
            if self._last_finished is not None:
                wait = self.gap_s - (loop.time() - self._last_finished)
                if wait > 0:
                    await asyncio.sleep(wait)
            if self.requests_first is not None:
                await self._give_way()
            # Popped only now: an item handed in during the gap with a higher
            # priority goes first.
            self._drop_cancelled()
            if not self._heap:
                return
            item = heapq.heappop(self._heap)
            await self._run_one(item)
            self._last_finished = loop.time()

    async def _give_way(self) -> None:
        hook = self.requests_first
        if hook is None:
            return
        try:
            await asyncio.wait_for(hook(), timeout=REQUESTS_FIRST_MAX_S)
        except TimeoutError:
            # A request stays open (a stream): go on, the wait is only a courtesy.
            return
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001  # broad-except: a broken hook must not stop the start
            logger.opt(exception=exc).warning("Boot queue: request check failed; going on")

    async def _run_one(self, item: _Item) -> None:
        loop = asyncio.get_running_loop()
        try:
            awaitable = item.work()
        except Exception as exc:  # noqa: BLE001  # broad-except: logged and handed to the caller
            logger.opt(exception=exc).warning("Boot queue: {} failed to start", item.name)
            if not item.future.done():
                item.future.set_exception(exc)
            return
        task: asyncio.Task[Any] = loop.create_task(_as_coro(awaitable), name=f"boot:{item.name}")
        self._running = task

        def _caller_gave_up(fut: asyncio.Future[Any]) -> None:
            if fut.cancelled() and not task.done():
                task.cancel()

        item.future.add_done_callback(_caller_gave_up)
        try:
            await asyncio.wait({task})
        finally:
            self._running = None
            if not task.done():
                # The worker itself was cancelled (shutdown): take the item
                # down too, and release whoever waits for it.
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                if not item.future.done():
                    item.future.cancel()
        if task.cancelled():
            if not item.future.done():
                item.future.cancel()
            return
        failure = task.exception()
        if failure is not None:
            logger.opt(exception=failure).warning("Boot queue: {} failed", item.name)
            if not item.future.done():
                item.future.set_exception(failure)
            return
        if not item.future.done():
            item.future.set_result(task.result())

    def _drop_cancelled(self) -> None:
        if any(item.future.done() for item in self._heap):
            self._heap = [item for item in self._heap if not item.future.done()]
            heapq.heapify(self._heap)

    # ---- stopping --------------------------------------------------------

    async def close(self) -> None:
        """Cancel what waits and what runs; the queue takes nothing new afterwards."""
        self._closed = True
        pending, self._heap = self._heap, []
        for item in pending:
            item.future.cancel()
        worker, self._worker = self._worker, None
        if worker is not None and not worker.done():
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)


async def _as_coro(awaitable: Awaitable[T]) -> T:
    return await awaitable


def _mark_retrieved(future: asyncio.Future[Any]) -> None:
    if not future.cancelled():
        future.exception()


async def _wake_model_gate() -> None:
    from dodaios.core import runtime_refs

    if not await runtime_refs.await_wake_model_ready(timeout=GATE_TIMEOUT_S):
        logger.info(
            "Boot queue: wake model not ready after {:.0f} s; starting the queued work anyway.",
            GATE_TIMEOUT_S,
        )


# One queue per event loop: the app runs one loop, tests run many.
_QUEUES: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, BootQueue] = (
    weakref.WeakKeyDictionary()
)


def get_boot_queue() -> BootQueue:
    """The boot queue of the running loop, created on first use."""
    loop = asyncio.get_running_loop()
    queue = _QUEUES.get(loop)
    if queue is None:
        queue = BootQueue()
        _QUEUES[loop] = queue
    return queue


def submit(
    name: str, work: Callable[[], Awaitable[T]], *, priority: int = NORMAL
) -> asyncio.Future[T]:
    """Queue ``work`` on the running loop's boot queue; see :meth:`BootQueue.submit`."""
    return get_boot_queue().submit(name, work, priority=priority)


async def run(name: str, work: Callable[[], Awaitable[T]], *, priority: int = NORMAL) -> T:
    """Queue ``work``, wait for its turn and its end, and return its result.

    Raises what the item raised (already logged by the queue), and
    ``CancelledError`` when the queue was closed before the item ran.
    """
    return await submit(name, work, priority=priority)


async def run_in_turn(
    name: str, work: Callable[[], Awaitable[Any]], *, priority: int = NORMAL
) -> None:
    """Like :func:`run` for fire-and-forget callers: an item's failure is not re-raised.

    The queue has already logged it with its traceback, and a caller that only
    wanted the work done has nothing to add to it.
    """
    try:
        await submit(name, work, priority=priority)
    except asyncio.CancelledError:
        raise
    except Exception:  # noqa: BLE001  # broad-except: logged with its traceback by the queue (_run_one)
        return


async def close_boot_queue() -> None:
    """Close the running loop's boot queue (``WebServer.stop``).

    The closed queue stays registered for the loop, so a ``submit`` that comes
    after it (a timer that fires during teardown) gets a cancelled future
    instead of silently opening a new queue that nobody closes.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:  # no running loop: no queue was ever made for it, nothing to close
        return
    await get_boot_queue().close()


async def reset_boot_queue_for_tests() -> None:
    """Close the running loop's queue and forget it, so the next use builds a fresh one."""
    await close_boot_queue()
    _QUEUES.pop(asyncio.get_running_loop(), None)


__all__ = [
    "DEFAULT_GAP_S",
    "EARLY",
    "FIRST",
    "LATER",
    "NORMAL",
    "BootQueue",
    "close_boot_queue",
    "get_boot_queue",
    "reset_boot_queue_for_tests",
    "run",
    "run_in_turn",
    "submit",
]

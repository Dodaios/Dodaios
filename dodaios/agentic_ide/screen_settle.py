"""Replay a live pane's output onto its emulators off the event loop.

A pane's output reaches two terminal emulators written in Python — the
readable screen (:class:`~dodaios.agentic_ide.transcript.Transcript`) and the
scrollback mirror behind the next viewer's replay
(:class:`~dodaios.agentic_ide.transcript.ReplayBuffer`). Both are fed per
character or per token, and an agent's TUI repaints its spinner several times a
second: replayed chunk by chunk on the event loop, a workspace of twenty panes
kept the loop busy doing nothing anyone was looking at (ADR 0049, item 15).

So the emulators only QUEUE what they are fed, and the output a pane printed is
replayed in one batch, at most :data:`SETTLE_DELAY_S` after it arrived, on one
worker thread shared by every pane. Nothing waits for that: any read of a
screen replays what is still queued first, so a reader never sees a screen
older than the output fed so far. What stays on the loop, per chunk, is cheap
and latency-sensitive: forwarding the bytes to the viewers, the terminal
question watch, and the replay's own bookkeeping (modes, clears, kept chunks).
"""

from __future__ import annotations

import asyncio
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from loguru import logger

#: How long a pane's output may wait before it is replayed in the background.
SETTLE_DELAY_S = 0.1

_pool: ThreadPoolExecutor | None = None
_pool_lock = threading.Lock()


def _executor() -> ThreadPoolExecutor:
    """The one worker every pane's batches run on, started on first use.

    One thread, not the loop's default executor: batches are short, serialize
    naturally, and must not queue behind (or crowd out) the file and git work
    that executor exists for.
    """
    global _pool
    with _pool_lock:
        if _pool is None:
            _pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ide-screen")
        return _pool


def settle_soon(term: Any) -> None:
    """Replay ``term``'s queued output within :data:`SETTLE_DELAY_S`.

    Called from the event loop for every chunk; schedules at most one pending
    batch per pane.
    """
    if term.settle_scheduled:
        return
    term.settle_scheduled = True
    asyncio.get_running_loop().call_later(SETTLE_DELAY_S, _submit, term)


def _submit(term: Any) -> None:
    term.settle_scheduled = False
    try:
        _executor().submit(_settle_in_background, term)
    except RuntimeError as exc:
        # The interpreter is shutting down. Nothing is lost: the next read of
        # the screen replays what is queued itself.
        logger.debug("Agentic IDE: {}'s screen is left to settle on read: {}", term.name, exc)


def _settle_in_background(term: Any) -> None:
    settle_now(term)
    # Hand the interpreter lock back between panes. Without it the worker keeps
    # it for a whole switch interval (5 ms) while the loop waits to run.
    time.sleep(0)


def settle_now(term: Any) -> None:
    """Replay everything ``term`` has queued, on the calling thread."""
    try:
        term.transcript.settle()
        term.replay.settle()
    except Exception:  # noqa: BLE001  # broad-except: a worker has no caller to raise to
        logger.exception(
            "Agentic IDE: {}'s output could not be replayed onto its screen", term.name
        )


__all__ = ["SETTLE_DELAY_S", "settle_now", "settle_soon"]

"""Did the app's own window take a dictation that was routed into it?

A dictation into this app's own window is not pasted with a keystroke: the
transcript is published and the window that has the keyboard writes it into
the focused field. That hand-over used to be unacknowledged, so a window that
could not take the text (the keyboard was in an embedded page, or in no page
at all) dropped it without a word and the dictation ended up nowhere but the
history.

Each window now answers what it did with the transcript:

* ``field`` / ``terminal`` / ``composer``: the text is in the app.
* ``inactive``: this window does not have the keyboard.
* ``none``: it has the keyboard, but nowhere to put text; it tells the person.

:class:`DeliveryWait` collects the answers for one transcript and reduces them
to one verdict. ``undelivered`` (no window had the keyboard) is the one the
pipeline acts on: the keyboard is somewhere a page cannot reach, so the text is
pasted there with the ordinary paste route instead.

A window that never answers is an interface from before this hand-shake. It
may well have inserted the text, so silence is never treated as a failure:
pasting on top of it would insert the dictation twice.
"""

from __future__ import annotations

import asyncio
import threading
import time
import uuid
from typing import Literal

#: Answers that mean the text is in the app.
DELIVERED_RESULTS: frozenset[str] = frozenset({"field", "terminal", "composer"})
#: Every answer a window may give.
DELIVERY_RESULTS: frozenset[str] = DELIVERED_RESULTS | {"inactive", "none"}

DeliveryVerdict = Literal["delivered", "undelivered", "nowhere", "silent"]

#: How long the answers of the app's windows are waited for. Felt only when no
#: window takes the text; a window that does answers within a few milliseconds.
DELIVERY_WAIT_S: float = 0.6
#: After a first "not here", how long another window may still say "here".
DELIVERY_GRACE_S: float = 0.15


class DeliveryWait:
    """The answers of the app's windows to one routed transcript."""

    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self.id = uuid.uuid4().hex
        self._loop = loop
        self._lock = threading.Lock()
        self._results: list[str] = []
        self._changed = asyncio.Event()

    def report(self, result: str) -> None:
        """Record one window's answer. Safe to call from any thread."""
        if result not in DELIVERY_RESULTS:
            return
        with self._lock:
            self._results.append(result)
        try:
            self._loop.call_soon_threadsafe(self._changed.set)
        except RuntimeError:
            # The loop is closed: nobody is waiting for this answer any more.
            return

    def _snapshot(self) -> list[str]:
        with self._lock:
            return list(self._results)

    async def verdict(
        self,
        *,
        timeout_s: float | None = None,
        grace_s: float | None = None,
    ) -> DeliveryVerdict:
        """Wait for the windows and say what became of the text."""
        if timeout_s is None:
            timeout_s = DELIVERY_WAIT_S
        if grace_s is None:
            grace_s = DELIVERY_GRACE_S
        deadline = time.monotonic() + timeout_s
        graced = False
        while True:
            results = self._snapshot()
            if any(result in DELIVERED_RESULTS for result in results):
                return "delivered"
            if results and not graced:
                # Somebody said "not here". The window that has the keyboard
                # answers at the same moment, so a short wait is enough.
                graced = True
                deadline = min(deadline, time.monotonic() + grace_s)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                if not results:
                    return "silent"
                # A window with the keyboard and no field has told the person.
                return "nowhere" if "none" in results else "undelivered"
            self._changed.clear()
            # An answer between the snapshot and the clear is found by the
            # check right below, not lost.
            if self._snapshot() != results:
                continue
            try:
                await asyncio.wait_for(self._changed.wait(), timeout=remaining)
            except TimeoutError:  # the deadline check at the top decides what silence means
                continue


__all__ = [
    "DELIVERED_RESULTS",
    "DELIVERY_GRACE_S",
    "DELIVERY_RESULTS",
    "DELIVERY_WAIT_S",
    "DeliveryVerdict",
    "DeliveryWait",
]

"""How long the serving loop makes ready work wait, measured all the time.

:mod:`dodaios.core.loop_watchdog` reports a loop that stopped for good (15 s and
more). A loop can also keep running and still answer every click late: when a
background thread holds the interpreter with pure Python work, the loop gets the
interpreter back only in short slices. On 2026-12-16 one status thread did this
with about twenty agents at work, and clicks took seconds while no stall was
ever reported.

This probe asks the loop, from a thread of its own, to run a callback twice a
second, and keeps how long each one waited. The wait is what any request that
is ready to run waits too. The last two minutes give a p50, a p95 and a
maximum; a p95 above :data:`SLOW_P95_MS` is logged at most every five minutes.
``GET /api/diagnostics/event-loop-lag`` shows the same numbers. The
WebServer starts it for every serving mode: desktop, headless and browser.

A probe that has not run yet counts with its age so far: a loop that stops
answering shows its lag growing instead of no samples at all.
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover - typing only
    import asyncio

#: Seconds between two probes. A probe costs one callback on the loop.
INTERVAL_S = 0.5
#: Samples kept: two minutes at the default interval.
WINDOW = 240
#: A p95 above this many milliseconds is a loop that answers clicks late.
SLOW_P95_MS = 100.0
#: The fewest samples a p95 is reported for.
MIN_SAMPLES = 20
#: The slow-loop warning is repeated at most this often.
REPORT_EVERY_S = 300.0


def percentile(values: list[float], share: float) -> float:
    """The nearest-rank percentile of ``values`` (``share`` in 0..1); 0 for none."""
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(1, math.ceil(share * len(ordered)))
    return ordered[min(rank, len(ordered)) - 1]


class LoopLagProbe:
    """Measure, from off the loop, how long the loop keeps a ready callback waiting.

    Args:
        loop: The loop to measure.
        interval_s: Seconds between probes.
        window: How many of the last samples the numbers cover.
        slow_p95_ms: A p95 above this is reported through ``on_slow``.
        report_every_s: The shortest time between two reports.
        on_slow: Receives the snapshot of a slow window. Defaults to a warning.
    """

    def __init__(
        self,
        loop: asyncio.AbstractEventLoop,
        *,
        interval_s: float = INTERVAL_S,
        window: int = WINDOW,
        slow_p95_ms: float = SLOW_P95_MS,
        report_every_s: float = REPORT_EVERY_S,
        on_slow: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self._loop = loop
        self._interval_s = max(0.01, float(interval_s))
        self._slow_p95_ms = float(slow_p95_ms)
        self._report_every_s = float(report_every_s)
        self._on_slow = on_slow or _log_slow
        self._lock = threading.Lock()
        self._lags_ms: deque[float] = deque(maxlen=max(1, int(window)))
        # perf_counter of the probe the loop has not run yet; None when none waits.
        self._pending: float | None = None
        self._reported_at: float | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        """Begin measuring. Idempotent."""
        if self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="dodaios-loop-lag", daemon=True)
        self._thread.start()

    def stop(self, *, timeout: float = 2.0) -> None:
        self._stop.set()
        thread = self._thread
        self._thread = None
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)

    def snapshot(self) -> dict[str, Any]:
        """p50, p95 and maximum lag of the window in milliseconds, and the sample count."""
        with self._lock:
            lags = list(self._lags_ms)
            pending = self._pending
        if pending is not None:
            lags.append((time.perf_counter() - pending) * 1000)
        return {
            "samples": len(lags),
            "p50_ms": round(percentile(lags, 0.50), 2),
            "p95_ms": round(percentile(lags, 0.95), 2),
            "max_ms": round(max(lags, default=0.0), 2),
            "interval_s": self._interval_s,
        }

    def _landed(self, sent: float) -> None:
        """Runs ON the loop: the probe's wait ends here."""
        lag_ms = (time.perf_counter() - sent) * 1000
        with self._lock:
            self._lags_ms.append(lag_ms)
            self._pending = None

    def _run(self) -> None:
        while not self._stop.wait(self._interval_s):
            if self._loop.is_closed():
                return
            with self._lock:
                waiting = self._pending is not None
            if not waiting:
                sent = time.perf_counter()
                with self._lock:
                    self._pending = sent
                try:
                    self._loop.call_soon_threadsafe(self._landed, sent)
                except RuntimeError:
                    return  # the loop closed: a shutdown, not lag
            self._maybe_report()

    def _maybe_report(self) -> None:
        now = time.monotonic()
        if self._reported_at is not None and now - self._reported_at < self._report_every_s:
            return
        snapshot = self.snapshot()
        if snapshot["samples"] < MIN_SAMPLES or snapshot["p95_ms"] <= self._slow_p95_ms:
            return
        self._reported_at = now
        try:
            self._on_slow(snapshot)
        except Exception:  # noqa: BLE001  # broad-except: a report must never end the probe
            from loguru import logger

            logger.opt(exception=True).debug("Loop lag: the slow-loop report failed")


def _log_slow(snapshot: dict[str, Any]) -> None:
    from loguru import logger

    logger.warning(
        "Event loop is SLOW: ready requests waited p95 {p95_ms:.0f} ms (p50 {p50_ms:.0f} ms, "
        "max {max_ms:.0f} ms) over the last {samples} probes. Background work in this "
        "process is holding the interpreter; clicks answer late.",
        **snapshot,
    )


_current: LoopLagProbe | None = None


def install(probe: LoopLagProbe | None) -> None:
    """Make ``probe`` the one the diagnostics route reports; None removes it."""
    global _current
    _current = probe


def start(loop: asyncio.AbstractEventLoop) -> None:
    """Measure ``loop`` from now on, once per process; the diagnostics route reports it.

    The probe's thread ends by itself when the loop closes.
    """
    probe = _current
    if probe is not None and not probe._loop.is_closed():
        return
    probe = LoopLagProbe(loop)
    probe.start()
    install(probe)


def current_snapshot() -> dict[str, Any] | None:
    """The serving loop's recent lag, or None when no probe runs in this process."""
    probe = _current
    return None if probe is None else probe.snapshot()


__all__ = [
    "INTERVAL_S",
    "SLOW_P95_MS",
    "LoopLagProbe",
    "current_snapshot",
    "install",
    "percentile",
    "start",
]

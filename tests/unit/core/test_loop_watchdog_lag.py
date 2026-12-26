"""The loop watchdog also measures how long a ready callback waits (ADR-0049, item 19)."""

from __future__ import annotations

import asyncio
import time
from typing import Any

from dodaios.core import loop_watchdog
from dodaios.core.loop_watchdog import EventLoopWatchdog, percentile


def test_percentile_is_nearest_rank():
    assert percentile([], 0.95) == 0.0
    assert percentile([5.0], 0.95) == 5.0
    values = [float(n) for n in range(1, 101)]
    assert percentile(values, 0.95) == 95.0
    assert percentile(values, 0.50) == 50.0


def _measured(work_s: float, rounds: int, monkeypatch, *, min_samples: int = 0) -> dict[str, Any]:
    monkeypatch.setattr(loop_watchdog, "LAG_PROBE_S", 0.01)

    async def main() -> dict[str, Any]:
        watchdog = EventLoopWatchdog(
            asyncio.get_running_loop(), on_block=lambda *_: None, on_stall=lambda *_: None
        )
        watchdog.start()
        for _ in range(rounds):
            if work_s:
                # The loop is held, as by a thread that has the interpreter.
                time.sleep(work_s)  # noqa: ASYNC251
            await asyncio.sleep(0.01)
        # A busy CI host wakes the sampler thread late (macOS runners: one
        # probe per 60-120 ms), so the probe count follows the clock, not the
        # rounds. Idle on until enough probes landed, for at most ten seconds.
        for _ in range(1000):
            if watchdog.lag_snapshot()["samples"] >= min_samples:
                break
            await asyncio.sleep(0.01)
        watchdog.stop()
        return watchdog.lag_snapshot()

    return asyncio.run(main())


def test_an_idle_loop_answers_quickly(monkeypatch):
    snapshot = _measured(0, 50, monkeypatch, min_samples=10)
    assert snapshot["samples"] >= 10
    assert snapshot["p95_ms"] < 100


def test_a_held_loop_shows_its_lag(monkeypatch):
    snapshot = _measured(0.08, 30, monkeypatch)
    assert snapshot["samples"] >= 5
    assert snapshot["p95_ms"] >= 40


def test_a_probe_still_waiting_counts_with_its_age():
    loop = asyncio.new_event_loop()
    try:
        watchdog = EventLoopWatchdog(loop)
        watchdog._lag_sent = time.perf_counter() - 2.0  # sent two seconds ago, never run
        assert watchdog.lag_snapshot()["max_ms"] >= 2000
    finally:
        loop.close()


def test_one_watchdog_per_loop_and_diagnostics_reads_it():
    assert loop_watchdog.lag_snapshot() is None
    loop = asyncio.new_event_loop()
    try:
        first = loop_watchdog.ensure_watching(loop)
        assert loop_watchdog.ensure_watching(loop) is first
        assert loop_watchdog.lag_snapshot() == first.lag_snapshot()
        loop_watchdog.forget(first)
        assert loop_watchdog.lag_snapshot() is None
    finally:
        loop.close()

"""The loop lag probe measures how long a ready callback waits, from off the loop."""

from __future__ import annotations

import asyncio
import time
from typing import Any

from dodaios.core import loop_lag
from dodaios.core.loop_lag import LoopLagProbe, percentile


def test_percentile_is_nearest_rank():
    assert percentile([], 0.95) == 0.0
    assert percentile([5.0], 0.95) == 5.0
    values = [float(n) for n in range(1, 101)]
    assert percentile(values, 0.95) == 95.0
    assert percentile(values, 0.50) == 50.0


def test_an_idle_loop_answers_quickly():
    async def main() -> dict[str, Any]:
        probe = LoopLagProbe(asyncio.get_running_loop(), interval_s=0.01)
        probe.start()
        await asyncio.sleep(0.5)
        probe.stop()
        return probe.snapshot()

    snapshot = asyncio.run(main())
    assert snapshot["samples"] >= 10
    assert snapshot["p95_ms"] < 100


def test_a_blocked_loop_shows_its_lag_and_is_reported():
    reports: list[dict[str, Any]] = []

    async def main() -> dict[str, Any]:
        probe = LoopLagProbe(
            asyncio.get_running_loop(),
            interval_s=0.01,
            slow_p95_ms=50,
            report_every_s=0,
            on_slow=reports.append,
        )
        probe.start()
        for _ in range(30):
            # The loop is held, as by a thread that has the interpreter.
            time.sleep(0.08)  # noqa: ASYNC251
            await asyncio.sleep(0)
        probe.stop()
        return probe.snapshot()

    snapshot = asyncio.run(main())
    assert snapshot["p95_ms"] >= 50
    assert reports and reports[0]["p95_ms"] > 50


def test_a_probe_still_waiting_counts_with_its_age():
    loop = asyncio.new_event_loop()
    try:
        probe = LoopLagProbe(loop, interval_s=0.01)
        probe._pending = time.perf_counter() - 2.0  # sent two seconds ago, never run
        assert probe.snapshot()["max_ms"] >= 2000
    finally:
        loop.close()


def test_the_installed_probe_is_what_diagnostics_reports():
    assert loop_lag.current_snapshot() is None
    loop = asyncio.new_event_loop()
    try:
        probe = LoopLagProbe(loop)
        loop_lag.install(probe)
        assert loop_lag.current_snapshot() == probe.snapshot()
    finally:
        loop_lag.install(None)
        loop.close()


def test_a_closed_loop_ends_the_probe():
    loop = asyncio.new_event_loop()
    probe = LoopLagProbe(loop, interval_s=0.01)
    loop.close()
    probe.start()
    deadline = time.monotonic() + 2
    while probe._thread is not None and probe._thread.is_alive() and time.monotonic() < deadline:
        time.sleep(0.01)
    thread = probe._thread
    assert thread is None or not thread.is_alive()
    probe.stop()


def test_start_installs_one_probe_per_loop():
    loop = asyncio.new_event_loop()
    try:
        loop_lag.start(loop)
        first = loop_lag._current
        loop_lag.start(loop)
        assert loop_lag._current is first is not None
    finally:
        if loop_lag._current is not None:
            loop_lag._current.stop()
        loop_lag.install(None)
        loop.close()

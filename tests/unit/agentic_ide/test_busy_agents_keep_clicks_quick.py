"""Clicks stay quick while twenty busy agents' pull request status is read (ADR-0049, item 19).

The serving loop and every background thread of the backend share one
interpreter lock. On 2026-12-16 the status reader, run in background threads,
took the lock from the loop with about twenty agents at work, and clicks took
seconds. This test drives the same reads the way the app does (each thread's
status board asked for every second from a worker thread, as the route does)
while twenty threads' own records grow, and measures two things on the loop:

* lag: how long a ready callback waited, measured by the app's own probe
  (:meth:`dodaios.core.loop_watchdog.EventLoopWatchdog.lag_snapshot`), and
* a click: a ready request plus a small JSON answer, from the moment it was
  ready until it was answered.

Both must stay under :data:`BUDGET_MS` at the 95th percentile. Reading the
evidence in this process misses that budget (``test_reading_here_misses_the_budget``,
not run in CI because a machine fast enough could pass it); the evidence
worker keeps it.

Nothing reaches GitHub (no credential) or a paid provider. The worker reads a
record again after two seconds instead of fifteen, so twelve seconds cover
several rounds of growth.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from dodaios.agentic_ide import evidence_worker_client, github_link, github_status
from dodaios.agentic_ide import session_branches as branches
from dodaios.core import loop_watchdog
from dodaios.core.loop_watchdog import EventLoopWatchdog, percentile
from tests.fakes.busy_agent_threads import BusyThread, busy_threads

#: Milliseconds a ready request may wait, and a click may take, at the 95th percentile.
BUDGET_MS = 100.0
AGENTS = 20
#: Calls in each record before the test starts; each grows by three a second.
CALLS = 1500
SECONDS = 12.0
REREAD_S = 2.0
#: The longest the first read of every board may take before the measurement.
WARM_S = 90.0

_WORKER = (
    "from dodaios.agentic_ide import session_branches as s, evidence_worker as w; "
    f"s._REREAD_S = {REREAD_S}; raise SystemExit(w.main())"
)

#: What a click answers: a sidebar's worth of rows.
_ROWS = [{"id": f"thread-{n}", "title": "x" * 40, "status": "working"} for n in range(300)]


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    for args in (("init", "-q", "-b", "main"), ("commit", "-q", "--allow-empty", "-m", "seed")):
        subprocess.run(
            ["git", "-c", "user.email=t@example.invalid", "-c", "user.name=T", *args],
            cwd=tmp_path,
            check=True,
            capture_output=True,
        )
    return tmp_path


@pytest.fixture
def quiet_reader(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """No GitHub, fresh caches, and records read again after ``REREAD_S``."""
    monkeypatch.setattr(github_link, "credential", lambda: None)
    monkeypatch.setattr(branches, "_REREAD_S", REREAD_S)
    branches._cache.clear()
    github_status._boards.clear()
    yield
    evidence_worker_client.disable()
    branches._cache.clear()
    github_status._boards.clear()


def _warm(threads: list[BusyThread]) -> None:
    """Every board read once, as after the app has shown each thread."""
    deadline = time.monotonic() + WARM_S
    with ThreadPoolExecutor(max_workers=AGENTS) as pool:
        for thread in threads:
            record = thread.record()
            key = f"thread:{thread.session_id}"

            def first(key: str = key, record: object = record) -> None:
                while time.monotonic() < deadline:
                    github_status.board(key, [record], wait=5)  # type: ignore[list-item]
                    if github_status._boards[key].read_at is not None:
                        return

            pool.submit(first)


def _read_since(threads: list[BusyThread], since: float) -> int:
    """How many boards were read again after ``since`` (wall clock)."""
    entries = [github_status._boards.get(f"thread:{t.session_id}") for t in threads]
    return sum(1 for e in entries if e is not None and (e.read_at or 0) >= since)


def _drive(
    threads: list[BusyThread], seconds: float, monkeypatch: pytest.MonkeyPatch
) -> tuple[dict[str, float], list[float]]:
    """Grow the records and read their boards; the loop's lag and the clicks' times."""
    clicks: list[float] = []
    # Twenty lag probes a second, all of them kept, for the whole run.
    monkeypatch.setattr(loop_watchdog, "LAG_PROBE_S", 0.05)
    monkeypatch.setattr(loop_watchdog, "LAG_WINDOW", 100_000)

    async def main() -> dict[str, float]:
        loop = asyncio.get_running_loop()
        probe = EventLoopWatchdog(loop, on_block=lambda *_: None, on_stall=lambda *_: None)
        pool = ThreadPoolExecutor(max_workers=16, thread_name_prefix="route")
        deadline = time.monotonic() + seconds
        stop = threading.Event()

        def click() -> None:
            # A request that became ready off the loop, as a socket read does.
            while not stop.wait(0.05):
                ready = time.perf_counter()
                answered = threading.Event()

                def answer(ready: float = ready, answered: threading.Event = answered) -> None:
                    json.dumps(_ROWS)
                    clicks.append((time.perf_counter() - ready) * 1000)
                    answered.set()

                loop.call_soon_threadsafe(answer)
                answered.wait(30)

        async def agents() -> None:
            while time.monotonic() < deadline:
                for thread in threads:
                    thread.grow(3)
                await asyncio.sleep(1)

        async def header(thread: BusyThread) -> None:
            record = thread.record()
            key = f"thread:{thread.session_id}"
            while time.monotonic() < deadline:
                await loop.run_in_executor(pool, lambda: github_status.board(key, [record]))
                await asyncio.sleep(1)

        probe.start()
        clicker = threading.Thread(target=click, daemon=True)
        clicker.start()
        try:
            await asyncio.gather(agents(), *(header(thread) for thread in threads))
        finally:
            stop.set()
            probe.stop()
            pool.shutdown(wait=False, cancel_futures=True)
        return probe.lag_snapshot()

    lag = asyncio.run(main())
    return lag, clicks


def _verdict(lag: dict[str, float], clicks: list[float]) -> str:
    return (
        f"loop lag p95 {lag['p95_ms']:.0f} ms (max {lag['max_ms']:.0f} ms, "
        f"{lag['samples']} probes); click p95 {percentile(clicks, 0.95):.0f} ms "
        f"(max {max(clicks, default=0):.0f} ms, {len(clicks)} clicks)"
    )


@pytest.mark.timeout(120)
def test_clicks_stay_quick_while_twenty_agents_work(
    repository: Path, quiet_reader: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    evidence_worker_client.enable(
        [sys.executable, "-c", _WORKER], log_path=tmp_path / "evidence_worker.log"
    )
    threads = busy_threads(repository, AGENTS, calls=CALLS)
    _warm(threads)
    measured_from = time.time()

    lag, clicks = _drive(threads, SECONDS, monkeypatch)

    verdict = _verdict(lag, clicks)
    assert lag["samples"] >= 50, verdict
    assert lag["p95_ms"] <= BUDGET_MS, verdict
    assert percentile(clicks, 0.95) <= BUDGET_MS, verdict
    # Grown records were read again meanwhile: no idle loop was measured.
    assert _read_since(threads, measured_from) >= AGENTS // 2, verdict


@pytest.mark.slow
@pytest.mark.timeout(120)
def test_reading_here_misses_the_budget(
    repository: Path, quiet_reader: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The guard bites: the same load with the evidence read in this process.

    Run by hand (``pytest -m slow -k reading_here``) to see the budget fail
    as it did before ADR-0049, item 19. Not in CI: how far it misses depends on the
    machine.
    """
    threads = busy_threads(repository, AGENTS, calls=CALLS)
    _warm(threads)

    lag, clicks = _drive(threads, SECONDS, monkeypatch)

    assert lag["p95_ms"] > BUDGET_MS, _verdict(lag, clicks)

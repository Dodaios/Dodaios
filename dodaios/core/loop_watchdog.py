"""Notice when the serving event loop stops serving — and say what is holding it.

Every WebSocket, every HTTP route and every brain turn shares one asyncio loop.
A single synchronous call on it stops all of them at once, and the symptom the
user reports is never "the loop is blocked": it is that the window says "Not
responding", that clicks land late, and that characters typed into an
Agentic-IDE pane appear seconds after they were typed — because a keystroke is
a WebSocket frame waiting behind whatever is running.

The diagnostics route ``/api/diagnostics/event-loop-lag`` already measures this,
but it cannot report the case that matters: it runs ON the loop, so a loop that
has stopped answers nothing at all. On 2026-07-28 the backend sat inside
``tomllib`` for over ten minutes and every probe from the outside — health
included — timed out with no explanation anywhere. Finding out what it was
required attaching a sampling profiler to a live process.

So this watchdog lives OFF the loop, in a plain daemon thread, and asks the one
question that survives a stall: did the loop run anything since I last looked?
When it did not, the offending Python stack goes into the log, which is where
the next person to hit this will actually look.

Short blocks matter too (ADR-0049, item 18). A 300 ms parse on the loop is no
wedge, but twenty of them a minute are what makes typing lag. A heartbeat timer
on the loop and a sampler thread off it catch every block over
``BLOCK_REPORT_S``: the sampler takes the loop thread's stack while the block
is still running, and reports it once the loop is back, with its length. Reports
are rate limited; the blocks in between are counted into the next one.

How late the loop answers, not only when it stops (ADR-0049, item 19): with
about twenty agents at work, background threads held the interpreter so often
that ready requests waited hundreds of milliseconds without any single block.
The same sampler thread asks the loop twice a second to run a callback and
keeps how long it waited, measured with ``perf_counter`` across threads, so
Windows' 15.6 ms timer steps do not round it. The last two minutes give p50,
p95 and the maximum (:func:`lag_snapshot`, shown by
``GET /api/diagnostics/event-loop-lag`` under ``recent``). One watchdog runs per
serving loop (:func:`ensure_watching`), in every serving mode.
"""
from __future__ import annotations

import math
import sys
import threading
import time
import traceback
from collections import deque
from collections.abc import Callable
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover - typing only
    import asyncio
    from typing import Any

#: How often the watchdog asks the loop to prove it is alive.
DEFAULT_INTERVAL_S = 5.0

#: Silence beyond this is reported. Well above an ordinary slow moment — a
#: garbage collection pause, a big JSON response, a burst of terminal output —
#: because a watchdog that cries wolf gets muted, and the failure it exists for
#: lasts minutes, not milliseconds.
DEFAULT_STALL_S = 15.0

#: A stall that persists is logged again at this interval rather than once per
#: check, so a loop wedged for ten minutes leaves a readable trail instead of
#: 120 identical blocks.
DEFAULT_REPEAT_S = 60.0

#: A loop that could not run its heartbeat for longer than this is reported
#: with the stack it was blocked in (ADR-0049, item 18).
BLOCK_REPORT_S = 0.1

#: How often the heartbeat timer runs on the loop. One timer callback per
#: period is the whole on-loop cost of short-block detection.
BLOCK_HEARTBEAT_S = 0.05

#: How often the sampler thread checks the heartbeat. Its stack is taken once
#: the heartbeat is half the threshold late, so a block just over the
#: threshold has outlasted at least one check and still gets its stack.
BLOCK_SAMPLE_S = 0.025

#: At most one short-block report per this many seconds; the blocks in
#: between are counted and summarized in the next report.
BLOCK_REPORT_EVERY_S = 10.0

#: How often the sampler asks the loop how long a ready callback waits.
LAG_PROBE_S = 0.5

#: Lag samples kept: two minutes at :data:`LAG_PROBE_S`.
LAG_WINDOW = 240


class EventLoopWatchdog:
    """Watch one asyncio loop from a thread that the loop cannot block.

    The mechanism is deliberately the cheapest thing that still proves
    liveness: schedule a callback, see whether it ran. A loop executing
    anything at all drains its ready queue and the beat comes back within
    milliseconds; a loop stuck inside one synchronous call never reaches it, no
    matter how healthy the process looks from the outside.

    Args:
        loop: The loop to watch.
        interval_s: Seconds between liveness probes.
        stall_s: Silence beyond this is reported.
        repeat_s: How often an ongoing stall is re-reported.
        on_stall: Receives ``(stalled_seconds, stack_text)``. Defaults to a
            loguru warning. Injected so the behaviour is testable without
            asserting on log output.
        block_s: Blocks longer than this are reported with their stack;
            ``None`` turns short-block reports off.
        on_block: Receives ``(blocked_seconds, stack_text, skipped)``, where
            ``skipped`` counts the blocks the rate limit held back since the
            last report. Defaults to a loguru warning.
        block_report_every_s: Minimum seconds between two short-block reports.
    """

    def __init__(
        self,
        loop: asyncio.AbstractEventLoop,
        *,
        interval_s: float = DEFAULT_INTERVAL_S,
        stall_s: float = DEFAULT_STALL_S,
        repeat_s: float = DEFAULT_REPEAT_S,
        on_stall: Callable[[float, str], None] | None = None,
        block_s: float | None = BLOCK_REPORT_S,
        on_block: Callable[[float, str, int], None] | None = None,
        block_report_every_s: float = BLOCK_REPORT_EVERY_S,
    ) -> None:
        self._loop = loop
        self._interval_s = max(0.1, float(interval_s))
        self._stall_s = max(self._interval_s, float(stall_s))
        self._repeat_s = max(self._interval_s, float(repeat_s))
        self._on_stall = on_stall or _log_stall
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        # Guards the two timestamps below, which the loop thread writes and the
        # watchdog thread reads.
        self._lock = threading.Lock()
        self._last_beat = time.monotonic()
        #: Thread id of the loop, learned from the loop itself rather than
        #: assumed — the backend loop does not run on the thread that built it.
        self._loop_thread_id: int | None = None
        self._reported_at: float | None = None
        # Short-block detection: when the heartbeat is next due (None until it
        # first runs) and the latest it ran since the sampler last asked.
        self._block_s = None if block_s is None else max(BLOCK_HEARTBEAT_S, float(block_s))
        self._on_block = on_block or _log_block
        self._block_every_s = max(0.0, float(block_report_every_s))
        self._heartbeat_due: float | None = None
        self._worst_late = 0.0
        self._sampler: threading.Thread | None = None
        # The heartbeat chain of the current start(): its pending timer, and a
        # generation that retires a chain started before the last stop().
        self._heartbeat_handle: asyncio.TimerHandle | None = None
        self._generation = 0
        # How long ready callbacks waited (ms), and the probe the loop has not
        # run yet (its perf_counter when sent).
        self._lags_ms: deque[float] = deque(maxlen=LAG_WINDOW)
        self._lag_sent: float | None = None

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    def start(self) -> None:
        """Begin watching. Idempotent; safe to call on a loop already running."""
        if self._thread is not None:
            return
        self._stop.clear()
        with self._lock:
            self._last_beat = time.monotonic()
            # Nothing from an earlier start counts: a heartbeat due before a
            # stop() would read as a block the length of the pause.
            self._heartbeat_due = None
            self._worst_late = 0.0
            self._generation += 1
            generation = self._generation
        self._thread = threading.Thread(
            target=self._run,
            name="jarvis-loop-watchdog",
            daemon=True,
        )
        self._thread.start()
        if self._block_s is not None:
            try:
                self._loop.call_soon_threadsafe(self._heartbeat, generation)
            except RuntimeError:
                return  # a closed loop has nothing to block
            self._sampler = threading.Thread(
                target=self._sample_blocks,
                name="jarvis-loop-block-sampler",
                daemon=True,
            )
            self._sampler.start()

    def stop(self, *, timeout: float = 2.0) -> None:
        """Stop watching and wait briefly for the thread to unwind."""
        self._stop.set()
        with self._lock:
            # Retires the running heartbeat chain even if start() follows
            # before its pending timer fires (it would clear _stop again).
            self._generation += 1
            handle, self._heartbeat_handle = self._heartbeat_handle, None
            self._heartbeat_due = None
            self._worst_late = 0.0
        if handle is not None:
            self._cancel_on_loop(handle)
        for thread in (self._thread, self._sampler):
            if thread is not None and thread.is_alive():
                thread.join(timeout=timeout)
        self._thread = None
        self._sampler = None

    def _cancel_on_loop(self, handle: Any) -> None:
        """Cancel a loop timer from any thread; a closed loop runs nothing anyway."""
        if self._loop.is_closed():
            return
        if threading.get_ident() == self._loop_thread_id or not self._loop.is_running():
            handle.cancel()
            return
        try:
            self._loop.call_soon_threadsafe(handle.cancel)
        except RuntimeError:  # closed meanwhile: the timer will never run
            return

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------
    def _beat(self) -> None:
        """Runs ON the loop — the proof that it is still executing callbacks."""
        with self._lock:
            self._last_beat = time.monotonic()
            self._reported_at = None
        # Learned here rather than at construction: whoever built the watchdog
        # is usually not the thread the loop ends up running on.
        self._loop_thread_id = threading.get_ident()

    def _heartbeat(self, generation: int) -> None:
        """Runs ON the loop every ``BLOCK_HEARTBEAT_S``; notes how late it ran."""
        now = time.monotonic()
        self._loop_thread_id = threading.get_ident()
        with self._lock:
            if generation != self._generation or self._stop.is_set():
                return  # a chain from before the last stop()
            due = self._heartbeat_due
            if due is not None:
                self._worst_late = max(self._worst_late, now - due)
            self._heartbeat_due = now + BLOCK_HEARTBEAT_S
            self._heartbeat_handle = self._loop.call_later(
                BLOCK_HEARTBEAT_S, self._heartbeat, generation
            )

    def _sample_blocks(self) -> None:
        """Off the loop: take the stack of a block while it runs, report it after."""
        threshold = self._block_s
        if threshold is None:
            return
        stack: str | None = None
        last_report = float("-inf")
        skipped = 0
        was_running = True
        next_probe = time.monotonic()
        while not self._stop.wait(BLOCK_SAMPLE_S):
            now = time.monotonic()
            running = self._loop.is_running()
            if running and now >= next_probe:
                next_probe = now + LAG_PROBE_S
                self._probe_lag()
            if not (running and was_running):
                # Paused (stop / run_until_complete at shutdown), or resumed
                # since the last sample: the heartbeat is late because the
                # loop ran nothing, not because a call held it. Start over.
                with self._lock:
                    self._heartbeat_due = None
                    self._worst_late = 0.0
                stack = None
                was_running = running
                continue
            with self._lock:
                due = self._heartbeat_due
            if due is None:
                continue  # the heartbeat has not run yet
            if now - due >= threshold / 2:
                if stack is None:
                    stack = self._loop_stack()
                    with self._lock:
                        self._worst_late = 0.0  # what the resuming beat writes is this block
                continue
            with self._lock:
                late, self._worst_late = self._worst_late, 0.0
            if stack is None or late < threshold:
                stack = None
                continue
            if now - last_report < self._block_every_s:
                skipped += 1
            else:
                last_report = now
                self._report_block(late, stack, skipped)
                skipped = 0
            stack = None

    def _probe_lag(self) -> None:
        """Off the loop: ask it to run a callback now, unless the last one still waits."""
        with self._lock:
            if self._lag_sent is not None:
                return
            sent = self._lag_sent = time.perf_counter()
        try:
            self._loop.call_soon_threadsafe(self._lag_landed, sent)
        except RuntimeError:  # closed: a shutdown, so no lag to measure
            with self._lock:
                self._lag_sent = None

    def _lag_landed(self, sent: float) -> None:
        """Runs ON the loop: the probe's wait ends here."""
        waited_ms = (time.perf_counter() - sent) * 1000
        with self._lock:
            self._lags_ms.append(waited_ms)
            self._lag_sent = None

    def lag_snapshot(self) -> dict[str, float]:
        """p50, p95 and maximum wait of a ready callback (ms) and the sample count.

        A probe the loop has not run yet counts with its age so far, so a loop
        that stops shows its lag growing instead of no new samples.
        """
        with self._lock:
            lags = list(self._lags_ms)
            sent = self._lag_sent
        if sent is not None:
            lags.append((time.perf_counter() - sent) * 1000)
        return {
            "samples": len(lags),
            "p50_ms": round(percentile(lags, 0.50), 2),
            "p95_ms": round(percentile(lags, 0.95), 2),
            "max_ms": round(max(lags, default=0.0), 2),
            "interval_s": LAG_PROBE_S,
        }

    def _report_block(self, late: float, stack: str, skipped: int) -> None:
        try:
            self._on_block(late, stack, skipped)
        except Exception as exc:  # noqa: BLE001  # broad-except: a failing reporter must not kill the watchdog
            sys.stderr.write(f"loop watchdog: block report failed: {exc!r}\n")

    def _run(self) -> None:
        while not self._stop.is_set():
            # A closing loop rejects the callback; that is a shutdown, not a
            # stall, and the watchdog simply retires with it.
            try:
                self._loop.call_soon_threadsafe(self._beat)
            except RuntimeError:
                return
            except Exception:  # noqa: BLE001 - a watchdog never takes the app down
                return

            if self._stop.wait(self._interval_s):
                return

            with self._lock:
                silent_for = time.monotonic() - self._last_beat
                reported_at = self._reported_at

            if silent_for < self._stall_s:
                continue
            # A wedged loop is still running inside one callback. A loop that
            # is stopping or not started yet runs nothing, which is no stall.
            if self._loop.is_closed():
                return
            if not self._loop.is_running():
                continue
            now = time.monotonic()
            if reported_at is not None and now - reported_at < self._repeat_s:
                continue
            with self._lock:
                self._reported_at = now
            try:
                self._on_stall(silent_for, self._loop_stack())
            except Exception:  # noqa: BLE001, S110 - reporting never kills the watchdog
                pass

    def _loop_stack(self) -> str:
        """The Python stack of the loop thread, as of now.

        This is the whole value of the watchdog: not that something is slow,
        but which call it is sitting in. ``sys._current_frames`` reads it
        without a debugger, a profiler, or cooperation from the wedged thread.
        """
        thread_id = self._loop_thread_id
        if thread_id is None:
            return "<loop thread never identified — it has not run a callback yet>"
        frame = sys._current_frames().get(thread_id)
        if frame is None:
            return f"<no frame for loop thread {thread_id}>"
        return "".join(traceback.format_stack(frame))


def percentile(values: list[float], share: float) -> float:
    """The nearest-rank percentile of ``values`` (``share`` in 0..1); 0 for none."""
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(1, math.ceil(share * len(ordered)))
    return ordered[min(rank, len(ordered)) - 1]


_current: EventLoopWatchdog | None = None
_current_lock = threading.Lock()


def ensure_watching(loop: asyncio.AbstractEventLoop) -> EventLoopWatchdog:
    """The one watchdog of ``loop``, made and started on first call.

    The desktop backend arms it before its loop runs; the WebServer startup
    asks again for every serving mode, and gets the same watchdog back.
    """
    global _current
    with _current_lock:
        watchdog = _current
        if watchdog is None or watchdog._loop is not loop or loop.is_closed():
            watchdog = _current = EventLoopWatchdog(loop)
        watchdog.start()
        return watchdog


def forget(watchdog: EventLoopWatchdog) -> None:
    """Stop ``watchdog`` and drop it as this process's one, if it is."""
    global _current
    with _current_lock:
        if _current is watchdog:
            _current = None
    watchdog.stop()


def lag_snapshot() -> dict[str, float] | None:
    """The serving loop's recent lag, or None while no watchdog runs here."""
    watchdog = _current
    return None if watchdog is None else watchdog.lag_snapshot()


def _log_block(blocked_s: float, stack_text: str, skipped: int) -> None:
    """Default short-block reporter: one rate-limited warning with the stack."""
    from loguru import logger

    held_back = (
        f" {skipped} more block(s) over {BLOCK_REPORT_S * 1000:.0f} ms were not "
        f"reported in the last {BLOCK_REPORT_EVERY_S:.0f}s."
        if skipped
        else ""
    )
    logger.warning(
        "Event loop blocked for {:.0f} ms — clicks, keystrokes and WebSocket "
        "frames waited behind this call.{} Stack of the loop thread while blocked:\n{}",
        blocked_s * 1000,
        held_back,
        stack_text,
    )


def _memory_pressure_note() -> str:
    """One sentence on system memory when it is nearly gone, else ``""``.

    A process whose memory the OS has paged out stalls at whatever line touches
    memory next. On 2026-09-30 three 15 s stalls landed in a log call, a
    ``CreateProcess`` and an SSL context load while the machine had 1.5 GB of
    32 GB free and paged in ~4,000 pages a second; each stack read like the
    culprit and none was. This line says when the stack is only where the
    thread waited.
    """
    try:
        import psutil

        memory = psutil.virtual_memory()
    except Exception:  # noqa: BLE001 - no reading means no claim, not a failure
        return ""
    gib = 1024**3
    if memory.available >= max(2 * gib, memory.total * 0.10):
        return ""
    return (
        f" System memory is nearly exhausted ({memory.available / gib:.1f} GB of "
        f"{memory.total / gib:.0f} GB free): the OS is likely paging this process, "
        "so the stack may show where the loop waited, not what caused the stall."
    )


def _log_stall(stalled_s: float, stack_text: str) -> None:
    """Default reporter: one warning naming the duration and the guilty stack."""
    from loguru import logger

    logger.warning(
        "Event loop STALLED for {:.1f}s — every WebSocket, HTTP route and "
        "brain turn is blocked behind this call.{} Stack of the loop thread:\n{}",
        stalled_s,
        _memory_pressure_note(),
        stack_text,
    )


__all__ = [
    "BLOCK_REPORT_EVERY_S",
    "BLOCK_REPORT_S",
    "DEFAULT_INTERVAL_S",
    "LAG_PROBE_S",
    "DEFAULT_REPEAT_S",
    "DEFAULT_STALL_S",
    "EventLoopWatchdog",
    "ensure_watching",
    "forget",
    "lag_snapshot",
    "percentile",
]

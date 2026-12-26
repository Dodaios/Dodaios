"""The off-loop watchdog that names whatever is blocking the serving loop.

The failure it exists for is not hypothetical: on 2026-07-28 the backend loop
sat inside a synchronous TOML parse for over ten minutes, every probe from
outside timed out, and nothing in the log said why. These tests pin the two
properties that make the difference — it must fire while the loop is genuinely
wedged, and it must not fire for a loop that is merely busy or idle.
"""
from __future__ import annotations

import asyncio
import threading
import time
from types import SimpleNamespace

import pytest

from dodaios.core.loop_watchdog import EventLoopWatchdog
from tests.fakes.fake_watchdog_clock import ScriptedWatchdogClock


class _Recorder:
    """Collects stall reports without going anywhere near the logger."""

    def __init__(self) -> None:
        self.calls: list[tuple[float, str]] = []
        self.seen = threading.Event()

    def __call__(self, stalled_s: float, stack: str) -> None:
        self.calls.append((stalled_s, stack))
        self.seen.set()


def _run_loop_in_thread() -> tuple[asyncio.AbstractEventLoop, threading.Thread]:
    """A real loop on its own thread — the shape the backend actually runs."""
    loop = asyncio.new_event_loop()
    ready = threading.Event()

    def _serve() -> None:
        asyncio.set_event_loop(loop)
        loop.call_soon(ready.set)
        loop.run_forever()

    thread = threading.Thread(target=_serve, name="test-loop", daemon=True)
    thread.start()
    assert ready.wait(5.0), "the test loop never started"
    return loop, thread


@pytest.fixture
def live_loop():
    loop, thread = _run_loop_in_thread()
    yield loop
    loop.call_soon_threadsafe(loop.stop)
    thread.join(timeout=5.0)
    loop.close()


def test_a_healthy_loop_is_never_reported(live_loop):
    """An idle loop answers every beat, so nothing is logged."""
    recorder = _Recorder()
    watchdog = EventLoopWatchdog(
        live_loop, interval_s=0.05, stall_s=0.5, on_stall=recorder
    )
    watchdog.start()
    try:
        time.sleep(1.2)  # comfortably longer than the stall threshold
    finally:
        watchdog.stop()
    assert recorder.calls == [], "a responsive loop must stay silent"


def test_a_blocked_loop_is_reported(live_loop):
    """A synchronous call on the loop is exactly what must be caught."""
    recorder = _Recorder()
    watchdog = EventLoopWatchdog(
        live_loop, interval_s=0.05, stall_s=0.4, on_stall=recorder
    )
    watchdog.start()
    release = threading.Event()

    def _wedge() -> None:
        # Stands in for the real thing: one synchronous call the loop cannot
        # yield out of. time.sleep holds the loop exactly as a slow parse does.
        release.wait(3.0)

    try:
        live_loop.call_soon_threadsafe(_wedge)
        assert recorder.seen.wait(4.0), "a wedged loop went unreported"
    finally:
        release.set()
        watchdog.stop()

    stalled_s, stack = recorder.calls[0]
    assert stalled_s >= 0.4
    assert "_wedge" in stack, f"the report must name the blocking call, got:\n{stack}"


def test_an_ongoing_stall_is_not_repeated_every_check(live_loop):
    """A wedged loop leaves a readable trail, not one block per interval."""
    recorder = _Recorder()
    watchdog = EventLoopWatchdog(
        live_loop,
        interval_s=0.05,
        stall_s=0.2,
        repeat_s=30.0,  # far beyond the test's lifetime
        on_stall=recorder,
    )
    watchdog.start()
    release = threading.Event()

    try:
        live_loop.call_soon_threadsafe(lambda: release.wait(2.0))
        assert recorder.seen.wait(3.0)
        time.sleep(0.6)  # many further checks, all inside the same stall
    finally:
        release.set()
        watchdog.stop()

    assert len(recorder.calls) == 1, (
        f"an ongoing stall must be reported once per repeat window, "
        f"got {len(recorder.calls)}"
    )


def test_recovery_re_arms_the_report(monkeypatch):
    """After the loop frees itself, a LATER stall is reported again."""
    from dodaios.core import loop_watchdog

    clock = ScriptedWatchdogClock([True, False, False, False, True, False, False, False])
    monkeypatch.setattr(loop_watchdog, "time", SimpleNamespace(monotonic=clock.monotonic))
    recorder = _Recorder()
    watchdog = EventLoopWatchdog(
        clock, interval_s=0.25, stall_s=0.5, repeat_s=30.0, on_stall=recorder
    )
    # Real-loop tests above cover thread scheduling. This case controls the
    # recovery boundary so CI load cannot introduce an unrelated third stall.
    watchdog._stop = clock
    watchdog._run()
    assert [duration for duration, _stack in recorder.calls] == [0.5, 0.5]


def test_stop_is_idempotent_and_start_does_not_double_up(live_loop):
    """Lifecycle calls are safe to repeat — boot paths retry things."""
    watchdog = EventLoopWatchdog(live_loop, interval_s=0.05, stall_s=5.0)
    watchdog.start()
    watchdog.start()  # must not spawn a second thread
    watchdog.stop()
    watchdog.stop()  # must not raise


def test_a_closed_loop_retires_the_watchdog_quietly():
    """Shutdown is not a stall — the watchdog goes down with the loop."""
    loop, thread = _run_loop_in_thread()
    recorder = _Recorder()
    watchdog = EventLoopWatchdog(
        loop, interval_s=0.05, stall_s=0.2, on_stall=recorder
    )
    watchdog.start()

    loop.call_soon_threadsafe(loop.stop)
    thread.join(timeout=5.0)
    loop.close()

    time.sleep(0.5)
    watchdog.stop()
    assert recorder.calls == [], "a closed loop must not be reported as stalled"


def test_stack_is_reported_even_before_any_beat_landed(live_loop):
    """The reporter never raises, even asked before the loop identified itself."""
    watchdog = EventLoopWatchdog(live_loop, interval_s=5.0, stall_s=5.0)
    text = watchdog._loop_stack()
    assert isinstance(text, str) and text

def _fake_psutil(monkeypatch, *, available_gb: float, total_gb: float = 32.0) -> None:
    import sys
    from types import ModuleType, SimpleNamespace

    fake = ModuleType("psutil")
    fake.virtual_memory = lambda: SimpleNamespace(  # type: ignore[attr-defined]
        available=int(available_gb * 1024**3), total=int(total_gb * 1024**3)
    )
    monkeypatch.setitem(sys.modules, "psutil", fake)


def test_a_stall_on_a_machine_out_of_memory_says_so(monkeypatch):
    """2026-09-30: three stalls, three unrelated stacks, 1.5 GB of 32 GB free.
    The report must point at the paging, not only at the random stack."""
    from dodaios.core.loop_watchdog import _memory_pressure_note

    _fake_psutil(monkeypatch, available_gb=1.5)

    note = _memory_pressure_note()

    assert "1.5 GB of 32 GB free" in note
    assert "paging" in note


def test_a_stall_with_memory_to_spare_blames_only_the_stack(monkeypatch):
    from dodaios.core.loop_watchdog import _memory_pressure_note

    _fake_psutil(monkeypatch, available_gb=12.0)

    assert _memory_pressure_note() == ""


# ------------------------------------------------- short blocks (ADR-0049, 18)


class _BlockRecorder:
    """Collects short-block reports: ``(blocked_s, stack, skipped)``."""

    def __init__(self) -> None:
        self.calls: list[tuple[float, str, int]] = []
        self.seen = threading.Event()

    def __call__(self, blocked_s: float, stack: str, skipped: int) -> None:
        self.calls.append((blocked_s, stack, skipped))
        self.seen.set()


async def _parse_a_big_file(seconds: float) -> None:
    # A synchronous call inside a coroutine: the loop runs nothing else meanwhile.
    time.sleep(seconds)  # noqa: ASYNC251 - the block under test


def _block(loop: asyncio.AbstractEventLoop, seconds: float) -> None:
    asyncio.run_coroutine_threadsafe(_parse_a_big_file(seconds), loop).result(timeout=5.0)


def _short_block_watchdog(loop, recorder, **changes):
    # The long-stall check is pushed out of the way; only short blocks matter here.
    settings = {"interval_s": 5.0, "stall_s": 60.0, "block_s": 0.1, "on_block": recorder}
    settings.update(changes)
    watchdog = EventLoopWatchdog(loop, **settings)
    watchdog.start()
    time.sleep(0.2)  # the heartbeat runs and the sampler finds it
    return watchdog


def test_a_short_block_is_reported_with_its_length_and_stack(live_loop):
    recorder = _BlockRecorder()
    watchdog = _short_block_watchdog(live_loop, recorder)
    try:
        _block(live_loop, 0.3)
        assert recorder.seen.wait(2.0), "a 300 ms block went unreported"
    finally:
        watchdog.stop()

    blocked_s, stack, skipped = recorder.calls[0]
    assert 0.2 <= blocked_s < 2.0
    assert "_parse_a_big_file" in stack, f"the report must name the blocking call:\n{stack}"
    assert skipped == 0


def test_a_loop_that_only_awaits_reports_no_block(live_loop):
    recorder = _BlockRecorder()
    watchdog = _short_block_watchdog(live_loop, recorder, block_s=0.3)

    async def _busy_but_polite() -> None:
        for _ in range(40):
            time.sleep(0.01)  # noqa: ASYNC251 - short synchronous work, under the threshold
            await asyncio.sleep(0.005)

    try:
        asyncio.run_coroutine_threadsafe(_busy_but_polite(), live_loop).result(timeout=5.0)
        time.sleep(0.1)
    finally:
        watchdog.stop()
    assert recorder.calls == []


def test_short_block_reports_are_rate_limited_and_count_the_rest(live_loop):
    recorder = _BlockRecorder()
    watchdog = _short_block_watchdog(live_loop, recorder, block_report_every_s=1.0)
    try:
        _block(live_loop, 0.2)
        assert recorder.seen.wait(2.0)
        _block(live_loop, 0.2)  # inside the window: counted, not logged
        time.sleep(1.1)
        recorder.seen.clear()
        _block(live_loop, 0.2)
        assert recorder.seen.wait(2.0)
    finally:
        watchdog.stop()

    assert [skipped for _blocked, _stack, skipped in recorder.calls] == [0, 1]


def test_short_block_reports_can_be_turned_off(live_loop):
    recorder = _BlockRecorder()
    watchdog = _short_block_watchdog(live_loop, recorder, block_s=None)
    try:
        assert watchdog._sampler is None, "no sampler thread when reports are off"
        _block(live_loop, 0.3)
        time.sleep(0.2)
    finally:
        watchdog.stop()
    assert recorder.calls == []


def test_a_paused_loop_is_not_reported_as_a_block_when_it_resumes():
    """Shutdown stops the loop, then runs it again with run_until_complete.

    The heartbeat could not run during the pause; the first thing the resumed
    loop does is the shutdown coroutine. That lateness is no block, and the
    shutdown coroutine's stack is not its cause.
    """
    recorder = _BlockRecorder()
    loop = asyncio.new_event_loop()
    ready = threading.Event()
    stopped = threading.Event()
    resume = threading.Event()

    async def _shutdown_work() -> None:
        time.sleep(0.08)  # noqa: ASYNC251 - ordinary teardown work, under the threshold

    def _serve() -> None:
        asyncio.set_event_loop(loop)
        loop.call_soon(ready.set)
        loop.run_forever()
        stopped.set()
        resume.wait(5.0)
        loop.run_until_complete(_shutdown_work())

    thread = threading.Thread(target=_serve, name="test-loop", daemon=True)
    thread.start()
    assert ready.wait(5.0)
    watchdog = _short_block_watchdog(loop, recorder)
    try:
        loop.call_soon_threadsafe(loop.stop)
        assert stopped.wait(5.0)
        time.sleep(0.5)  # the loop runs nothing: its heartbeat falls far behind
        resume.set()
        thread.join(timeout=5.0)
        time.sleep(0.2)
    finally:
        watchdog.stop()
        loop.close()
    assert recorder.calls == [], f"a paused loop was reported as blocked: {recorder.calls}"


def _blocked_for(loop: asyncio.AbstractEventLoop, seconds: float) -> threading.Thread:
    """Hold ``loop`` in one synchronous call from a helper thread."""
    blocker = threading.Thread(target=_block, args=(loop, seconds), daemon=True)
    blocker.start()
    time.sleep(0.05)  # the call is running on the loop now
    return blocker


def test_a_stop_and_start_leave_one_heartbeat_chain(live_loop, monkeypatch):
    beats: list[float] = []
    real_heartbeat = EventLoopWatchdog._heartbeat

    def _counting(self, *args):
        beats.append(time.monotonic())
        return real_heartbeat(self, *args)

    monkeypatch.setattr(EventLoopWatchdog, "_heartbeat", _counting)
    watchdog = _short_block_watchdog(live_loop, _BlockRecorder())
    # While the loop is busy, the old chain's next beat is still pending when
    # stop() and start() both run; it must not live on beside the new chain.
    blocker = _blocked_for(live_loop, 0.2)
    watchdog.stop()
    watchdog.start()
    blocker.join(timeout=5.0)
    try:
        time.sleep(0.1)
        beats.clear()
        time.sleep(1.0)
    finally:
        watchdog.stop()
    # One chain beats every 50 ms: about 20 in a second; two chains about 40.
    assert len(beats) <= 26, f"{len(beats)} heartbeats in one second: two chains run"


def test_a_restart_does_not_report_the_time_it_was_stopped(live_loop):
    recorder = _BlockRecorder()
    watchdog = _short_block_watchdog(live_loop, recorder)
    watchdog.stop()
    time.sleep(0.5)  # the last heartbeat's due time is long past
    # The loop is busy for a moment as watching starts again, so the sampler
    # looks before the new chain's first beat has run.
    blocker = _blocked_for(live_loop, 0.15)
    watchdog.start()
    blocker.join(timeout=5.0)
    try:
        time.sleep(0.3)
    finally:
        watchdog.stop()
    reported = [blocked_s for blocked_s, _stack, _skipped in recorder.calls]
    assert all(blocked_s < 0.3 for blocked_s in reported), (
        f"the stopped half second was reported as a block: {reported}"
    )


def test_stop_cancels_the_pending_heartbeat(live_loop):
    watchdog = _short_block_watchdog(live_loop, _BlockRecorder())
    handle = watchdog._heartbeat_handle
    assert handle is not None
    watchdog.stop()
    time.sleep(0.05)  # the cancel is handed to the loop thread
    assert handle.cancelled()
    assert watchdog._heartbeat_handle is None

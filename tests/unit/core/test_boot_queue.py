"""The boot queue runs post-gate start-up work one item at a time (ADR-0049)."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from dodaios.core import boot_queue
from dodaios.core.boot_queue import BootQueue


async def _open_gate() -> None:
    return None


def _recorder(log: list[str], name: str, *, hold_s: float = 0.0) -> Any:
    async def _work() -> str:
        log.append(f"start:{name}")
        if hold_s:
            await asyncio.sleep(hold_s)
        log.append(f"end:{name}")
        return name

    return _work


async def test_items_run_one_at_a_time_in_the_order_handed_in() -> None:
    queue = BootQueue(gap_s=0.0, gate=_open_gate)
    log: list[str] = []
    futures = [queue.submit(n, _recorder(log, n, hold_s=0.01)) for n in ("a", "b", "c")]

    assert await asyncio.gather(*futures) == ["a", "b", "c"]
    assert log == ["start:a", "end:a", "start:b", "end:b", "start:c", "end:c"]


async def test_a_first_priority_item_goes_ahead_of_what_still_waits() -> None:
    queue = BootQueue(gap_s=0.0, gate=_open_gate)
    log: list[str] = []
    running = queue.submit("routes", _recorder(log, "routes", hold_s=0.02))
    later = queue.submit("scan", _recorder(log, "scan"))
    await asyncio.sleep(0.005)
    brain = queue.submit("brain", _recorder(log, "brain"), priority=boot_queue.FIRST)

    await asyncio.gather(running, later, brain)
    # The running item is not interrupted; the brain is next, then the rest.
    assert [entry for entry in log if entry.startswith("start:")] == [
        "start:routes",
        "start:brain",
        "start:scan",
    ]


async def test_items_are_separated_by_the_gap() -> None:
    loop = asyncio.get_running_loop()
    queue = BootQueue(gap_s=0.1, gate=_open_gate)
    starts: list[float] = []

    async def _work() -> None:
        starts.append(loop.time())

    await asyncio.gather(*(queue.submit(str(i), _work) for i in range(3)))

    assert len(starts) == 3
    assert starts[1] - starts[0] >= 0.09
    assert starts[2] - starts[1] >= 0.09


async def test_an_idle_queue_starts_the_next_item_without_a_gap() -> None:
    loop = asyncio.get_running_loop()
    queue = BootQueue(gap_s=0.05, gate=_open_gate)
    starts: list[float] = []

    async def _work() -> None:
        starts.append(loop.time())

    await queue.submit("first", _work)
    await asyncio.sleep(0.1)
    before = loop.time()
    await queue.submit("second", _work)

    assert starts[1] - before < 0.04


async def test_nothing_runs_before_the_gate_opens() -> None:
    gate = asyncio.Event()

    async def _gate() -> None:
        await gate.wait()

    queue = BootQueue(gap_s=0.0, gate=_gate)
    log: list[str] = []
    future = queue.submit("a", _recorder(log, "a"))
    await asyncio.sleep(0.02)
    assert log == []
    assert queue.pending_names() == ["a"]

    gate.set()
    await future
    assert log == ["start:a", "end:a"]


async def test_a_failing_item_is_logged_and_the_rest_still_run() -> None:
    from loguru import logger

    messages: list[str] = []
    sink = logger.add(lambda message: messages.append(str(message)), level="WARNING")
    try:
        queue = BootQueue(gap_s=0.0, gate=_open_gate)
        log: list[str] = []

        async def _broken() -> None:
            raise RuntimeError("scan exploded")

        broken = queue.submit("scan", _broken)
        after = queue.submit("after", _recorder(log, "after"))

        with pytest.raises(RuntimeError, match="scan exploded"):
            await broken
        assert await after == "after"
    finally:
        logger.remove(sink)
    assert any("scan failed" in message and "scan exploded" in message for message in messages)


async def test_a_failing_fire_and_forget_item_does_not_raise_in_its_caller() -> None:
    log: list[str] = []

    async def _broken() -> None:
        raise RuntimeError("mcp exploded")

    await boot_queue.run_in_turn("mcp", _broken)
    assert await boot_queue.run("after", _recorder(log, "after")) == "after"
    await boot_queue.close_boot_queue()


async def test_a_cancelled_caller_takes_its_item_out_of_the_queue() -> None:
    queue = BootQueue(gap_s=0.0, gate=_open_gate)
    log: list[str] = []
    release = asyncio.Event()

    async def _blocker() -> None:
        await release.wait()

    blocker = queue.submit("blocker", _blocker)
    waiter = asyncio.create_task(boot_queue._as_coro(queue.submit("skipped", _recorder(log, "x"))))
    await asyncio.sleep(0.01)
    waiter.cancel()
    await asyncio.gather(waiter, return_exceptions=True)
    release.set()
    await blocker
    await asyncio.sleep(0.01)

    assert log == []


async def test_a_cancelled_caller_cancels_its_running_item() -> None:
    queue = BootQueue(gap_s=0.0, gate=_open_gate)
    started = asyncio.Event()
    stopped: list[str] = []

    async def _long() -> None:
        started.set()
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            stopped.append("long")
            raise

    future = queue.submit("long", _long)
    await started.wait()
    future.cancel()
    await asyncio.sleep(0.01)

    assert stopped == ["long"]
    # The queue goes on with what comes next.
    assert await queue.submit("next", _recorder([], "next")) == "next"


async def test_close_cancels_what_waits_and_what_runs_and_nobody_waits_forever() -> None:
    queue = BootQueue(gap_s=0.0, gate=_open_gate)
    started = asyncio.Event()

    async def _long() -> None:
        started.set()
        await asyncio.sleep(10)

    running = queue.submit("long", _long)
    waiting = queue.submit("waiting", _recorder([], "waiting"))
    await started.wait()

    await asyncio.wait_for(queue.close(), timeout=1.0)

    assert running.cancelled()
    assert waiting.cancelled()
    # A stopping app starts no new start-up work.
    assert queue.submit("late", _recorder([], "late")).cancelled()


async def test_the_default_gate_does_not_wait_without_a_wake_model() -> None:
    """Headless and voice-off starts have no wake model: the queue must still move."""
    from dodaios.core import runtime_refs

    assert not runtime_refs.is_wake_model_expected()
    queue = BootQueue(gap_s=0.0)
    assert await asyncio.wait_for(queue.submit("a", _recorder([], "a")), timeout=1.0) == "a"


async def test_the_window_s_requests_go_first_for_a_bounded_moment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    async def _requests_first() -> None:
        calls.append("asked")

    queue = BootQueue(gap_s=0.0, gate=_open_gate, requests_first=_requests_first)
    await queue.submit("a", _recorder([], "a"))
    assert calls == ["asked"]

    async def _never_quiet() -> None:
        await asyncio.sleep(10)

    queue.requests_first = _never_quiet
    monkeypatch.setattr(boot_queue, "REQUESTS_FIRST_MAX_S", 0.05)
    assert await asyncio.wait_for(queue.submit("b", _recorder([], "b")), timeout=1.0) == "b"


async def test_each_loop_has_its_own_queue_and_the_test_reset_forgets_it() -> None:
    first = boot_queue.get_boot_queue()
    assert boot_queue.get_boot_queue() is first
    await boot_queue.reset_boot_queue_for_tests()
    assert first.closed
    assert boot_queue.get_boot_queue() is not first
    await boot_queue.reset_boot_queue_for_tests()


async def test_a_submit_after_close_is_cancelled_and_opens_no_new_queue() -> None:
    """``WebServer.stop`` closes the queue; a file-index timer that fires after
    it must not open a fresh queue that nobody closes (and run its walk)."""
    first = boot_queue.get_boot_queue()
    await boot_queue.close_boot_queue()
    log: list[str] = []

    late = boot_queue.submit("file-index:w1", _recorder(log, "late"), priority=boot_queue.LATER)
    await asyncio.sleep(0.02)

    assert late.cancelled()
    assert log == []
    assert boot_queue.get_boot_queue() is first
    assert first.closed
    with pytest.raises(asyncio.CancelledError):
        await boot_queue.run("late-run", _recorder(log, "late-run"))
    assert log == []


async def test_close_without_a_queue_still_refuses_later_work() -> None:
    await boot_queue.close_boot_queue()
    assert boot_queue.submit("late", _recorder([], "late")).cancelled()


async def test_later_items_run_after_every_normal_and_early_item() -> None:
    queue = BootQueue(gap_s=0.0, gate=_open_gate)
    log: list[str] = []
    futures = [
        queue.submit("walk", _recorder(log, "walk"), priority=boot_queue.LATER),
        queue.submit("routes", _recorder(log, "routes")),
        queue.submit("ambient", _recorder(log, "ambient"), priority=boot_queue.EARLY),
        queue.submit("brain", _recorder(log, "brain"), priority=boot_queue.FIRST),
    ]
    await asyncio.gather(*futures)
    assert [entry for entry in log if entry.startswith("start:")] == [
        "start:brain",
        "start:ambient",
        "start:routes",
        "start:walk",
    ]


async def test_the_brain_starts_before_a_backlog_of_walks_routes_and_ambient_items() -> None:
    """The start-up backlog as a restart builds it (review repro, ADR-0049).

    Restored workspaces queue their file-index walks at once, route groups and
    the ambient loops each rejoin the queue when their previous item ended, and
    the desktop boot hands the brain in when the wake-model gate opens. The
    first chat waits for the brain, so it must not wait for that backlog.
    """
    gate = asyncio.Event()

    async def _wake_model_gate() -> None:
        await gate.wait()

    queue = BootQueue(gap_s=0.0, gate=_wake_model_gate)
    log: list[str] = []
    later, early = boot_queue.LATER, boot_queue.EARLY
    walks = [
        queue.submit(f"file-index:{i}", _recorder(log, f"walk{i}", hold_s=0.05), priority=later)
        for i in range(3)
    ]

    async def _ambient() -> None:
        for step in range(5):
            work = _recorder(log, f"ambient{step}", hold_s=0.005)
            await queue.submit(f"ambient:{step}", work, priority=early)

    async def _routes() -> None:
        for group in range(5):
            await queue.submit(f"routes:{group}", _recorder(log, f"routes{group}", hold_s=0.01))

    ambient = asyncio.create_task(_ambient())
    routes = asyncio.create_task(_routes())
    await asyncio.sleep(0.01)  # everything is queued while the wake model loads
    # The gate opens; the desktop boot hands the brain in right away.
    gate.set()
    brain = queue.submit("brain", _recorder(log, "brain"), priority=boot_queue.FIRST)
    await asyncio.gather(ambient, routes, brain, *walks)

    starts = [entry.removeprefix("start:") for entry in log if entry.startswith("start:")]
    assert starts[0] == "brain"
    # The walks run last of all, after every ambient step and route group.
    assert starts[-3:] == ["walk0", "walk1", "walk2"]

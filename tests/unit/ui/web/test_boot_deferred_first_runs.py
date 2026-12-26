"""The board aggregator and the screenshot sweep wait before their first run (ADR-0049).

Both read a lot from disk (the event history; a blob folder that can hold
90,000 files) and used to start the moment the server did, in the middle of
the start's own work. They now wait a minute first.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.core.bus import EventBus
from dodaios.core.config import JarvisConfig
from dodaios.telemetry import retention
from dodaios.ui.web.server import WebServer
from dodaios.ui.web.server_parts import boot_stacks, lifecycle
from tests.unit.ui.web.test_server_boot_and_route_order import _server_with_recorded_boot


def test_the_first_runs_wait_a_minute() -> None:
    assert lifecycle.BOARD_FIRST_RUN_DELAY_S >= 60.0
    assert boot_stacks.SCREENSHOT_SWEEP_FIRST_RUN_DELAY_S >= 60.0


class _FakeAggregator:
    def __init__(self) -> None:
        self.runs: list[float] = []

    async def run_forever(self, *, interval_s: float) -> None:
        self.runs.append(interval_s)
        await asyncio.sleep(3600)

    def close(self) -> None:
        return None


@pytest.mark.asyncio
async def test_the_board_aggregator_waits_before_its_first_run(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(lifecycle, "BOARD_FIRST_RUN_DELAY_S", 0.2)
    server, _calls = _server_with_recorded_boot(monkeypatch, tmp_path)
    aggregator = _FakeAggregator()
    server._board_aggregator = aggregator

    await server.start(start_serving=False)
    await server._channel_stack_task
    task = server._board_aggregator_task
    assert task is not None
    try:
        await asyncio.sleep(0.05)
        assert aggregator.runs == []
        for _ in range(100):
            if aggregator.runs:
                break
            await asyncio.sleep(0.01)
        assert aggregator.runs == [6 * 3600]
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_a_stop_inside_the_board_delay_ends_the_task(monkeypatch, tmp_path) -> None:
    server, _calls = _server_with_recorded_boot(monkeypatch, tmp_path)
    aggregator = _FakeAggregator()
    server._board_aggregator = aggregator

    await server.start(start_serving=False)
    await server._channel_stack_task
    task = server._board_aggregator_task
    assert task is not None
    task.cancel()
    await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), timeout=1.0)
    assert aggregator.runs == []


class _RetentionStub:
    _init_screenshot_retention: Any = boot_stacks.BootStacksMixin._init_screenshot_retention

    def __init__(self) -> None:
        self.cfg = SimpleNamespace(telemetry=SimpleNamespace(flight_recorder_retention_days=10))
        self._screenshot_retention_task: asyncio.Task[None] | None = None


@pytest.mark.asyncio
async def test_the_screenshot_sweep_waits_before_its_first_run(monkeypatch) -> None:
    monkeypatch.setattr(boot_stacks, "SCREENSHOT_SWEEP_FIRST_RUN_DELAY_S", 0.2)
    swept: list[Any] = []

    async def _sweep(**kwargs: Any) -> dict[str, int]:
        swept.append(kwargs)
        return {"removed": 0, "bytes_freed": 0}

    async def _retain(**_kwargs: Any) -> None:
        await asyncio.sleep(3600)

    monkeypatch.setattr(retention, "sweep_old_blobs", _sweep)
    monkeypatch.setattr(retention, "retention_task", _retain)
    stub = _RetentionStub()

    await stub._init_screenshot_retention()
    task = stub._screenshot_retention_task
    assert task is not None
    try:
        await asyncio.sleep(0.05)
        assert swept == []
        for _ in range(100):
            if swept:
                break
            await asyncio.sleep(0.01)
        assert len(swept) == 1
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_the_ambient_loops_start_through_the_boot_queue(monkeypatch, tmp_path) -> None:
    from dodaios.core import boot_queue

    queued: list[str] = []
    priorities: set[Any] = set()
    real_submit = boot_queue.submit

    def _recording_submit(name: str, work: Any, **kwargs: Any) -> Any:
        queued.append(name)
        priorities.add(kwargs.get("priority"))
        return real_submit(name, work, **kwargs)

    monkeypatch.setattr(boot_queue, "submit", _recording_submit)
    monkeypatch.setattr(boot_queue, "DEFAULT_GAP_S", 0.0)
    await boot_queue.reset_boot_queue_for_tests()
    cfg = JarvisConfig()
    cfg.memory.data_dir = str(tmp_path)
    server = WebServer(cfg, bus=EventBus())
    steps: list[str] = []

    stand_ins: dict[str, Any] = {
        "_install_self_change_sync": (None, None),
        "_install_self_build_sync": SimpleNamespace(start_sweeper=lambda: None),
        "_import_learning": lambda _cfg, _bus: None,
        "_import_notify_and_triggers": (None, None, None),
    }

    async def _noop_to_thread(func: Any, /, *args: Any, **kwargs: Any) -> Any:
        steps.append(func.__name__)
        return stand_ins[func.__name__]

    monkeypatch.setattr(lifecycle.asyncio, "to_thread", _noop_to_thread)
    await server._init_ambient_loops_bg()
    await boot_queue.close_boot_queue()

    assert queued == [
        "ambient:learning",
        "ambient:notify-and-triggers",
        "ambient:self-change",
        "ambient:self-improvement",
        "ambient:self-build",
    ]
    # Ahead of route imports, scans and file-index walks: each step rejoins
    # the queue when the one before it ended, and at NORMAL waited behind all
    # of them. The bus subscribers go at FIRST: the brain waits for them.
    assert priorities == {boot_queue.FIRST, boot_queue.EARLY}
    # Nothing was installed for real; self-change came back empty, so the
    # nights step had nothing to measure.
    assert steps == [
        "_import_learning",
        "_import_notify_and_triggers",
        "_install_self_change_sync",
        "_install_self_build_sync",
    ]


@pytest.mark.asyncio
async def test_learning_and_notify_listen_before_the_brain_and_the_brain_skips_the_backlog(
    monkeypatch, tmp_path
) -> None:
    """A first chat's events must reach learning, notify and triggers.

    The desktop boot hands the brain in after ``wait_ambient_subscribers``.
    That wait covers the two subscriber steps only, not the route groups and
    file-index walks already queued, which the brain still goes ahead of.
    """
    from dodaios.core import boot_queue

    await boot_queue.reset_boot_queue_for_tests()
    gate = asyncio.Event()

    async def _wake_model_gate() -> None:
        await gate.wait()

    boot_queue._QUEUES[asyncio.get_running_loop()] = boot_queue.BootQueue(
        gap_s=0.0, gate=_wake_model_gate
    )
    cfg = JarvisConfig()
    cfg.memory.data_dir = str(tmp_path)
    server = WebServer(cfg, bus=EventBus())
    subscribed: list[str] = []
    log: list[str] = []

    def _start_learning(_cfg: Any, _bus: Any) -> None:
        subscribed.append("learning")

    def _install_notify(_mods: Any) -> None:
        subscribed.append("notify-and-triggers")

    stand_ins: dict[str, Any] = {
        "_install_self_change_sync": (None, None),
        "_install_self_build_sync": SimpleNamespace(start_sweeper=lambda: None),
        "_import_learning": _start_learning,
        "_import_notify_and_triggers": (None, None, None),
    }

    async def _noop_to_thread(func: Any, /, *args: Any, **kwargs: Any) -> Any:
        return stand_ins[func.__name__]

    monkeypatch.setattr(lifecycle.asyncio, "to_thread", _noop_to_thread)
    monkeypatch.setattr(server, "_install_notify_and_triggers_on_loop", _install_notify)

    def _item(name: str, hold_s: float = 0.0) -> Any:
        async def _work() -> None:
            log.append(name)
            await asyncio.sleep(hold_s)

        return _work

    # The backlog a restart builds before the gate opens.
    backlog = [
        boot_queue.submit(f"file-index:{i}", _item(f"walk{i}", 0.02), priority=boot_queue.LATER)
        for i in range(3)
    ] + [boot_queue.submit(f"routes:{g}", _item(f"routes{g}", 0.02)) for g in range(3)]
    server._ambient_subscribers_event()
    server._ambient_loops_task = asyncio.create_task(server._init_ambient_loops_bg())
    await asyncio.sleep(0.1)  # server.start queued the ambient loops before the gate
    gate.set()

    await asyncio.wait_for(server.wait_ambient_subscribers(), timeout=5)
    assert subscribed == ["learning", "notify-and-triggers"]
    brain = boot_queue.submit("brain", _item("brain"), priority=boot_queue.FIRST)
    await asyncio.wait_for(asyncio.gather(brain, *backlog, server._ambient_loops_task), 5)
    await boot_queue.reset_boot_queue_for_tests()

    # At most the one item already running when the subscribers were queued.
    assert log.index("brain") <= 1
    assert all(log.index("brain") < log.index(f"walk{i}") for i in range(3))

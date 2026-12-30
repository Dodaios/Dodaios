"""TaskScheduler When-Then behaviour — event passthrough + fire-once dedup.

The scheduler must hand the triggering event's flat fields to the runner as
``trigger_event`` and must never fire the same standing rule twice for the same
event subject (one mission's terminal event).
"""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from dodaios.core.bus import EventBus
from dodaios.core.events import MissionCompleted, TaskCompleted
from dodaios.tasks.runner import TaskRunner
from dodaios.tasks.scheduler import TaskScheduler
from dodaios.tasks.schema import AgentAction, SpeakAction, TaskSpec, TriggerOnEvent
from dodaios.tasks.store import TaskStore


class CapturingRunner:
    """Records every ``run()`` call with its ``trigger_event`` context."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any] | None]] = []

    async def run(
        self,
        task_id: str,
        cancel_token: Any = None,
        *,
        trigger_event: dict[str, Any] | None = None,
    ) -> None:
        self.calls.append((task_id, trigger_event))


@pytest.fixture
async def store(tmp_path: Path):
    s = TaskStore(tmp_path / "sched-wt.db")
    await s.init()
    try:
        yield s
    finally:
        await s.close()


async def _standing_rule(store: TaskStore, scheduler: TaskScheduler) -> str:
    spec = TaskSpec(
        title="whenever a mission finishes",
        trigger=TriggerOnEvent(
            event_name="MissionCompleted",
            filter_expr="status == 'approved'",
            max_firings=None,  # standing rule: fires for every matching mission
        ),
        action=SpeakAction(text="done"),
    )
    return await scheduler.schedule(spec)


async def test_event_fields_passthrough_to_runner(store: TaskStore) -> None:
    bus = EventBus()
    cap = CapturingRunner()
    scheduler = TaskScheduler(store=store, bus=bus, runner=cap)
    scheduler.bind_bus()
    await _standing_rule(store, scheduler)

    await bus.publish(
        MissionCompleted(mission_id="m1", status="approved", result_uri="/out/r.md")
    )
    await asyncio.sleep(0.05)

    assert len(cap.calls) == 1
    _tid, ctx = cap.calls[0]
    assert ctx is not None
    assert ctx["result_uri"] == "/out/r.md"
    assert ctx["status"] == "approved"
    assert ctx["mission_id"] == "m1"


async def test_dedup_same_mission_fires_once(store: TaskStore) -> None:
    bus = EventBus()
    cap = CapturingRunner()
    scheduler = TaskScheduler(store=store, bus=bus, runner=cap)
    scheduler.bind_bus()
    await _standing_rule(store, scheduler)

    # Same mission re-published — must fire exactly once.
    await bus.publish(MissionCompleted(mission_id="m1", status="approved"))
    await bus.publish(MissionCompleted(mission_id="m1", status="approved"))
    await asyncio.sleep(0.05)
    assert len(cap.calls) == 1

    # A different mission is a distinct subject — fires again.
    await bus.publish(MissionCompleted(mission_id="m2", status="approved"))
    await asyncio.sleep(0.05)
    assert len(cap.calls) == 2


async def test_filter_blocks_non_approved(store: TaskStore) -> None:
    bus = EventBus()
    cap = CapturingRunner()
    scheduler = TaskScheduler(store=store, bus=bus, runner=cap)
    scheduler.bind_bus()
    await _standing_rule(store, scheduler)

    await bus.publish(MissionCompleted(mission_id="m1", status="failed"))
    await asyncio.sleep(0.05)
    assert cap.calls == []


async def test_two_when_a_task_completes_rules_do_not_trigger_each_other_forever(
    store: TaskStore,
) -> None:
    bus, runs = EventBus(), []

    class Brain:
        async def run_task(self, *, prompt: str, **_: Any) -> str:
            runs.append(prompt)
            if len(runs) >= 20:
                scheduler._on_event_index.clear()  # end the runaway loop of a failing run
            return "ok"

    scheduler = TaskScheduler(store, bus, TaskRunner(store, bus, agent_brain=Brain()))
    scheduler.bind_bus()
    for name in "AB":
        await scheduler.schedule(TaskSpec(
            title=name, action=AgentAction(prompt=name),
            trigger=TriggerOnEvent(event_name="TaskCompleted", max_firings=None),
        ))
    await bus.publish(TaskCompleted(task_id="another-task"))
    while pending := tuple(scheduler._runner_tasks):
        await asyncio.wait_for(asyncio.gather(*pending), timeout=5)
    # Each runs for the event, and at most once because the other did.
    assert set(runs) == {"A", "B"} and len(runs) <= 4

"""Pins what a mission run writes, in what order, and how runs share the cap.

Written before the orchestrator was split into mixins; it must pass unchanged on
both sides of that move. Fakes only: no worker, model, Git remote or app data.
"""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from dodaios.missions.manager import MissionManager
from dodaios.missions.state_machine import MissionState
from tests.missions.controller.test_loop import (
    FakeCriticRunner,
    FakeWorker,
    _make_approve_verdict,
    _make_controller,
    _make_revise_verdict,
)


@pytest.fixture
async def manager(tmp_missions_db: Path):
    m = MissionManager(tmp_missions_db)
    await m.start()
    yield m
    await m.stop()


async def _event_names(manager: MissionManager, mission_id: str) -> list[str]:
    events = await manager.store.events_for_mission(mission_id)
    return [e.payload.event_type for e in events]


async def _transitions(manager: MissionManager, mission_id: str) -> list[tuple[str, str]]:
    events = await manager.store.events_for_mission(mission_id)
    payloads: list[Any] = [e.payload for e in events]
    return [
        (p.from_state, p.to_state) for p in payloads if p.event_type == "MissionStateChanged"
    ]


async def test_revise_then_approve_stores_states_and_events_in_order(
    manager: MissionManager, tmp_path: Path
) -> None:
    critic = FakeCriticRunner(_make_revise_verdict(), _make_approve_verdict())
    k = _make_controller(manager=manager, tmp_path=tmp_path, critic=critic)
    mid = await manager.dispatch(prompt="build X")
    final = await k.run_mission(mid)
    assert final == MissionState.APPROVED

    transitions = await _transitions(manager, mid)
    assert transitions == [
        ("PENDING", "RUNNING"),
        ("RUNNING", "CRITIQUING"),
        ("CRITIQUING", "LOOPING"),
        ("LOOPING", "RUNNING"),
        ("RUNNING", "CRITIQUING"),
        ("CRITIQUING", "APPROVED"),
    ]

    names = await _event_names(manager, mid)
    assert names.index("MissionPlanReady") < names.index("WorkerSpawned")
    verdicts = [i for i, n in enumerate(names) if n == "CriticVerdictReady"]
    assert len(verdicts) == 2
    assert names.index("MissionApproved") > verdicts[1]
    # The run leaves no in-flight task or per-mission scratch state behind.
    assert k.running_mission_ids() == []
    assert mid not in k._mission_failure_context
    assert mid not in k._capacity_wait


class _GatedWorker(FakeWorker):
    """Counts workers that run at the same moment."""

    def __init__(self, tracker: dict[str, int]) -> None:
        super().__init__()
        self._tracker = tracker

    async def spawn(self, prompt: str, **kwargs: Any):
        self._tracker["now"] += 1
        self._tracker["peak"] = max(self._tracker["peak"], self._tracker["now"])
        try:
            await asyncio.sleep(0.05)
            async for ev in super().spawn(prompt, **kwargs):
                yield ev
        finally:
            self._tracker["now"] -= 1


@pytest.mark.parametrize(("cap", "expected_peak"), [(1, 1), (2, 2)])
async def test_missions_share_the_concurrency_cap(
    manager: MissionManager, tmp_path: Path, cap: int, expected_peak: int
) -> None:
    tracker = {"now": 0, "peak": 0}
    k = _make_controller(
        manager=manager,
        tmp_path=tmp_path,
        critic=FakeCriticRunner(_make_approve_verdict(), _make_approve_verdict()),
        worker_factory_fn=lambda step: _GatedWorker(tracker),
    )
    k._mission_sem = asyncio.Semaphore(cap)
    a = await manager.dispatch(prompt="build A")
    b = await manager.dispatch(prompt="build B")
    results = await asyncio.gather(k.run_mission(a), k.run_mission(b))
    assert results == [MissionState.APPROVED, MissionState.APPROVED]
    assert tracker["peak"] == expected_peak
    assert k.running_mission_ids() == []
    assert (await _transitions(manager, a))[-1] == ("CRITIQUING", "APPROVED")
    assert (await _transitions(manager, b))[-1] == ("CRITIQUING", "APPROVED")


async def test_cancel_in_flight_leaves_no_task_and_no_approval(
    manager: MissionManager, tmp_path: Path
) -> None:
    started = asyncio.Event()

    class _Hang(FakeWorker):
        async def spawn(self, prompt: str, **kwargs: Any):
            started.set()
            await asyncio.sleep(30)
            yield None

    k = _make_controller(
        manager=manager,
        tmp_path=tmp_path,
        critic=FakeCriticRunner(_make_approve_verdict()),
        worker_factory_fn=lambda step: _Hang(),
    )
    mid = await manager.dispatch(prompt="build X")
    task = asyncio.create_task(k.run_mission(mid))
    await asyncio.wait_for(started.wait(), 10)
    assert mid in k.running_mission_ids()
    assert k.cancel_running_mission(mid) is True
    await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), 20)
    assert k.running_mission_ids() == []
    assert "MissionApproved" not in await _event_names(manager, mid)

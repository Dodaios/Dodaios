import asyncio
from dataclasses import replace

import pytest

from dodaios.missions.controller.decomposer import MissionPlan, Step
from dodaios.orchestrator import jobs, mission_jobs


@pytest.mark.asyncio
async def test_cancelled_mission_settles_open_child_jobs(tmp_path):
    from dodaios.missions.controller.orchestrator_parts.mission_run import _MissionRunMixin

    class Host(_MissionRunMixin):
        def __init__(self):
            self._running_missions = {}

        async def _run_mission_inner(self, mission_id):
            raise asyncio.CancelledError

    ledger = jobs.JobLedger(tmp_path / "jobs.db")
    jobs.set_ledger(ledger)
    try:
        ledger.create("mission", job_id="parent", ref="mission-1")
        plan = MissionPlan(steps=[Step(task_id="task-a", slug="a", prompt="first")], n_workers=1)
        mission_jobs.record_plan("mission-1", plan)
        mission_jobs.record_task_started("mission-1", "task-a")
        host = Host()
        with pytest.raises(asyncio.CancelledError):
            await host.run_mission("mission-1")
        child = ledger.get(jobs.job_id_for("mission_task", "mission-1:task-a"))
        assert child.state == "interrupted"
        assert not host._running_missions
    finally:
        ledger.close()
        jobs.set_ledger(None)


def test_mission_plan_creates_durable_child_graph(tmp_path):
    ledger = jobs.JobLedger(tmp_path / "jobs.db")
    jobs.set_ledger(ledger)
    try:
        parent = ledger.create("mission", job_id="parent", ref="mission-1")
        plan = MissionPlan(steps=[
            Step(task_id="task-a", slug="a", prompt="first"),
            Step(task_id="task-b", slug="b", prompt="second", dependencies=("a",)),
        ], n_workers=2)
        mission_jobs.record_plan("mission-1", plan)
        mission_jobs.record_plan("mission-1", plan)
        first = ledger.get(jobs.job_id_for("mission_task", "mission-1:task-a"))
        second = ledger.get(jobs.job_id_for("mission_task", "mission-1:task-b"))
        assert first is not None and second is not None
        assert first.parent_span_id == parent.span_id
        assert first.root_span_id == parent.root_span_id
        assert second.meta == {"mission_id": "mission-1", "task_id": "task-b", "slug": "b"}
        assert ledger.dependencies(second.id) == [first.id]
        assert len(ledger.in_root(parent.root_span_id)) == 3
        mission_jobs.record_task_outcome("mission-1", "task-a", "approved")
        mission_jobs.record_task_outcome("mission-1", "task-b", "error")
        ledger.close()
        reopened = jobs.JobLedger(tmp_path / "jobs.db")
        assert reopened.get(first.id).state == "done"
        assert reopened.get(second.id).state == "failed"
        assert reopened.dependencies(second.id) == [first.id]
        reopened.close()
    finally:
        jobs.set_ledger(None)


def test_mission_task_records_require_linked_parent(tmp_path):
    ledger = jobs.JobLedger(tmp_path / "jobs.db")
    jobs.set_ledger(ledger)
    try:
        plan = MissionPlan(steps=[Step(task_id="task-a", slug="a", prompt="first")], n_workers=1)
        mission_jobs.record_plan("missing", plan)
        assert ledger.recent() == []
    finally:
        ledger.close()
        jobs.set_ledger(None)


def test_ten_task_plan_keeps_parent_discoverable_for_cleanup(tmp_path):
    ledger = jobs.JobLedger(tmp_path / "jobs.db")
    jobs.set_ledger(ledger)
    try:
        ledger.create("mission", job_id="parent", ref="mission-1")
        plan = MissionPlan(steps=[
            Step(task_id=f"task-{i}", slug=f"step-{i}", prompt="work") for i in range(10)
        ], n_workers=3)
        mission_jobs.record_plan("mission-1", plan)
        for step in plan.steps:
            mission_jobs.record_task_started("mission-1", step.task_id)
        mission_jobs.interrupt_unfinished_tasks("mission-1", "cancelled")
        assert all(
            ledger.get(jobs.job_id_for("mission_task", f"mission-1:{step.task_id}")).state
            == "interrupted" for step in plan.steps
        )
    finally:
        ledger.close()
        jobs.set_ledger(None)


def test_unsuccessful_prerequisite_marks_child_blocked(tmp_path):
    ledger = jobs.JobLedger(tmp_path / "jobs.db")
    jobs.set_ledger(ledger)
    try:
        ledger.create("mission", job_id="parent", ref="mission-1")
        plan = MissionPlan(steps=[Step(task_id="task-a", slug="a", prompt="first")], n_workers=1)
        mission_jobs.record_plan("mission-1", plan)
        mission_jobs.record_task_outcome(
            "mission-1", "task-a", "error", blocked_by_dependency=True,
        )
        child = ledger.get(jobs.job_id_for("mission_task", "mission-1:task-a"))
        assert child is not None
        assert child.state == "blocked"
        assert child.detail == "error"
    finally:
        ledger.close()
        jobs.set_ledger(None)


def test_terminal_mission_interrupts_unfinished_children(tmp_path):
    ledger = jobs.JobLedger(tmp_path / "jobs.db")
    jobs.set_ledger(ledger)
    try:
        ledger.create("mission", job_id="parent", ref="mission-1")
        plan = MissionPlan(steps=[
            Step(task_id="task-a", slug="a", prompt="first"),
            Step(task_id="task-b", slug="b", prompt="second"),
        ], n_workers=2)
        mission_jobs.record_plan("mission-1", plan)
        mission_jobs.record_task_outcome("mission-1", "task-a", "approved")
        mission_jobs.interrupt_unfinished_tasks("mission-1", "attempts_timed_out")
        first = ledger.get(jobs.job_id_for("mission_task", "mission-1:task-a"))
        second = ledger.get(jobs.job_id_for("mission_task", "mission-1:task-b"))
        assert first.state == "done"
        assert second.state == "interrupted"
        assert second.detail == "attempts_timed_out"
    finally:
        ledger.close()
        jobs.set_ledger(None)


@pytest.mark.asyncio
async def test_unfinished_child_is_interrupted_after_restart(tmp_path):
    ledger = jobs.JobLedger(tmp_path / "jobs.db")
    jobs.set_ledger(ledger)
    try:
        ledger.create("mission", job_id="parent", ref="mission-1")
        plan = MissionPlan(steps=[Step(task_id="task-a", slug="a", prompt="first")], n_workers=1)
        mission_jobs.record_plan("mission-1", plan)
        mission_jobs.record_task_started("mission-1", "task-a")
        child_id = jobs.job_id_for("mission_task", "mission-1:task-a")
        stale = replace(ledger.get(child_id), boot_id="earlier-boot")
        refreshed = await jobs.refresh(stale)
        assert refreshed.state == "interrupted"
        assert "outcome is unknown" in refreshed.summary
    finally:
        ledger.close()
        jobs.set_ledger(None)

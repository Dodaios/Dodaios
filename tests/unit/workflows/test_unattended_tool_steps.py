"""A tool step nobody started by hand is judged as unattended work (ADR-0040)."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import pytest

from dodaios.core.bus import EventBus
from dodaios.core.config import SafetyConfig
from dodaios.core.protocols import ExecutionContext, ToolResult, started_by_user
from dodaios.safety.approval import ApprovalWorkflow
from dodaios.safety.risk_tier import RiskTierEvaluator
from dodaios.safety.tool_executor import APPROVAL_UNAVAILABLE_PREFIX, ToolExecutor
from dodaios.tasks.runner import TaskRunner
from dodaios.tasks.schema import TaskSpec, TriggerCron, TriggerWebhook, WorkflowAction
from dodaios.workflows.runner import WorkflowRunner
from dodaios.workflows.scheduler import WorkflowScheduler
from dodaios.workflows.schema import CronTrigger, ManualTrigger, ToolCallStep, WorkflowDef
from dodaios.workflows.store import WorkflowStore


class _Trash:
    """A monitor-tier tool whose effect can only be put right with effort."""

    name = "gmail"
    risk_tier = "monitor"
    schema: dict[str, Any] = {}

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def execute(self, args: dict[str, Any], ctx: ExecutionContext) -> ToolResult:
        self.calls.append(args)
        return ToolResult(success=True, output="ok")


@pytest.fixture
async def rig(tmp_path: Path, request: pytest.FixtureRequest):
    safety = SafetyConfig(approval_mode=getattr(request, "param", "bypass"))  # the default
    store = WorkflowStore(tmp_path / "wf.sqlite")
    await store.init()
    bus, tool = EventBus(), _Trash()
    runner = WorkflowRunner(store=store, bus=bus)
    executor = ToolExecutor(bus, RiskTierEvaluator(safety), ApprovalWorkflow(bus))
    runner.attach_tools({"gmail": tool}, executor)
    yield store, runner, bus, tool
    await store.close()


def _workflow(trigger: Any) -> WorkflowDef:
    step = ToolCallStep(tool_name="gmail", args={"action": "trash_message", "id": "m1"})
    return WorkflowDef(name="tidy", trigger=trigger, steps=(step,))


async def _finished(store: WorkflowStore, workflow_id: str) -> dict[str, Any]:
    for _ in range(200):
        await asyncio.sleep(0.01)
        runs = await store.list_runs(workflow_id, limit=1)
        if runs and runs[0]["state"] in ("completed", "failed"):
            return runs[0]
    pytest.fail("run did not finish")


async def _on_schedule(rig) -> dict[str, Any]:
    store, runner, bus, _tool = rig
    wid = await store.upsert_workflow(_workflow(CronTrigger(expression="* * * * *")))
    await store.set_next_run(wid, time.time_ns() - 10**9)
    await WorkflowScheduler(store, runner, bus)._tick()
    return await _finished(store, wid)


@pytest.mark.parametrize("rig", ["ask"], indirect=True)
async def test_a_cron_run_may_not_do_a_recoverable_action_unasked(rig) -> None:
    run = await _on_schedule(rig)
    assert rig[3].calls == []
    assert run["state"] == "failed" and APPROVAL_UNAVAILABLE_PREFIX in run["error"]


async def test_a_cron_run_in_bypass_asks_nothing(rig) -> None:
    assert (await _on_schedule(rig))["state"] == "completed"
    assert len(rig[3].calls) == 1


@pytest.mark.parametrize("asks", [False, True])
async def test_a_routine_started_by_a_cron_run_keeps_its_own_limits(rig, asks) -> None:
    """In Bypass it asks nothing, unless the chat it was set up in asks."""
    _store, runner, _bus, tool = rig
    execute = runner._executor.execute
    snapshot = {"autonomy_origin": "routine", "task_id": "t1", "asks_first": asks}

    async def as_a_routine(*args: Any, **kwargs: Any) -> ToolResult:
        return await execute(*args, **kwargs, config_snapshot=snapshot)

    runner._executor = SimpleNamespace(execute=as_a_routine)
    run = await _on_schedule(rig)
    assert run["state"] == ("failed" if asks else "completed") and bool(tool.calls) is not asks
    assert not asks or APPROVAL_UNAVAILABLE_PREFIX in run["error"]


@pytest.mark.parametrize(
    ("trigger", "runs"),
    [(TriggerCron(expression="0 7 * * *", timezone="UTC"), True), (TriggerWebhook(), False)],
    ids=["clock", "webhook"],
)
async def test_a_workflow_of_a_routine_is_judged_by_what_started_it(rig, trigger, runs) -> None:
    store, runner, bus, tool = rig
    wid = await store.upsert_workflow(_workflow(ManualTrigger()))
    spec = TaskSpec(title="t", trigger=trigger, action=WorkflowAction(workflow_id=UUID(wid)))

    async def append_step(*_args: Any) -> int:
        return 1

    tasks = TaskRunner(
        SimpleNamespace(append_step=append_step), bus, workflow_services=lambda: (store, runner)
    )
    await tasks._execute_action("t1", spec, None, {})
    await _finished(store, wid)
    assert bool(tool.calls) is runs


async def test_an_event_run_may_not_do_a_recoverable_action_unasked(rig) -> None:
    store, runner, _bus, tool = rig
    wid = await store.upsert_workflow(_workflow(ManualTrigger()))
    await runner.trigger(wid, trigger_reason="event", input_data={"title": "x"})
    run = await _finished(store, wid)
    assert tool.calls == []
    assert run["state"] == "failed" and APPROVAL_UNAVAILABLE_PREFIX in run["error"]


async def test_run_now_keeps_running_without_a_new_question(rig) -> None:
    store, runner, _bus, tool = rig
    wid = await store.upsert_workflow(_workflow(ManualTrigger()))
    with started_by_user():
        await runner.trigger(wid, trigger_reason="manual")
    assert (await _finished(store, wid))["state"] == "completed"
    assert len(tool.calls) == 1


async def _saved_by(rig, monkeypatch: pytest.MonkeyPatch, chat_mode: str) -> str:
    """A cron workflow an agent saves through the app from a chat in this mode."""
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from dodaios.ui.web import workflows_routes

    chats = SimpleNamespace(
        get_session=lambda _sid: SimpleNamespace(permission_mode=chat_mode, surface="society")
    )
    runtime = SimpleNamespace(chat_service=lambda: SimpleNamespace(store=chats))
    monkeypatch.setattr("dodaios.society.runtime.current_runtime", lambda: runtime)
    app = FastAPI()
    app.include_router(workflows_routes.router)
    app.state.workflow_store, app.state.workflow_runner = rig[0], rig[1]
    body = _workflow(CronTrigger(expression="* * * * *")).model_dump(mode="json")
    headers = {"X-Jarvis-Chat-Session": "society:ada"} if chat_mode else {}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://app") as client:
        answer = await client.post("/api/workflows", json=body, headers=headers)
    assert answer.status_code == 201, answer.text
    return str(answer.json()["id"])


@pytest.mark.parametrize(
    ("chat_mode", "runs"), [("", True), ("bypass", True), ("ask", False), ("always_ask", False)]
)
async def test_a_saved_workflow_does_no_more_than_the_chat_it_comes_from(
    rig, monkeypatch, chat_mode, runs
) -> None:
    store, runner, bus, tool = rig
    wid = await _saved_by(rig, monkeypatch, chat_mode)
    await store.set_next_run(wid, time.time_ns() - 10**9)
    await WorkflowScheduler(store, runner, bus)._tick()
    run = await _finished(store, wid)
    assert (run["state"], bool(tool.calls)) == (("completed", True) if runs else ("failed", False))


async def test_a_workflow_the_work_of_an_event_saved_never_runs_in_bypass(rig) -> None:
    from dodaios.safety.reversibility import autonomy_origin
    from dodaios.society.routines import event_tags

    store, runner, _bus, tool = rig
    with autonomy_origin("trigger"):
        tags = event_tags()
    saved = _workflow(ManualTrigger()).model_copy(update={"tags": tags})
    wid = await store.upsert_workflow(saved)
    for reason in ("cron", "manual"):
        await runner.trigger(wid, trigger_reason=reason)
        assert (await _finished(store, wid))["state"] == "failed", reason
    assert tool.calls == []


async def test_an_event_of_an_asking_run_does_not_make_the_persons_own_task_ask() -> None:
    from dodaios.safety.bypass import asks_first, bypass_counts
    from dodaios.tasks.scheduler import TaskScheduler

    scheduler = TaskScheduler(SimpleNamespace(), EventBus(), runner=SimpleNamespace())
    seen: list[bool] = []

    async def run(_task_id: str, _event: Any) -> None:
        seen.append(bypass_counts())

    scheduler._safe_run = run  # type: ignore[method-assign]
    with asks_first():
        await scheduler._dispatch_runner("t1", trigger_event={"name": "TaskFinished"})
    await asyncio.gather(*scheduler._runner_tasks)
    assert seen == [True]

"""Only the owner lifts a stop: the assistant's app actions cannot do it unasked."""

import httpx
import pytest
from fastapi import FastAPI

from dodaios.app_actions.catalog import live_catalog
from dodaios.cli_ctl.client import ASSISTANT, ASSISTANT_CALLER_ENV, ApiError, JarvisClient
from dodaios.core import runtime_refs
from dodaios.core.bus import EventBus
from dodaios.core.config import SafetyConfig
from dodaios.plugins.tool.app_action import RunAppActionTool
from dodaios.safety.approval import ApprovalWorkflow
from dodaios.safety.risk_tier import RiskTierEvaluator
from dodaios.safety.stop_hold import StopHolds, set_stop_holds, stop_holds
from dodaios.safety.tool_executor import ToolExecutor
from dodaios.tasks.scheduler import TaskScheduler
from dodaios.tasks.schema import AgentAction, TaskSpec, TriggerEvery
from dodaios.tasks.store import TaskStore
from dodaios.ui.web import tasks_routes, trust_routes
from dodaios.ui.web.surface_security import caller_gate


class _Runner:
    async def run(self, *_a, **_k):
        return None


@pytest.fixture
async def world(tmp_path, monkeypatch):
    set_stop_holds(StopHolds(tmp_path / "holds.json"))
    store = TaskStore(tmp_path / "t.db")
    await store.init()
    bus = EventBus()
    scheduler = TaskScheduler(store, bus, _Runner())
    app = FastAPI()
    app.include_router(tasks_routes.router)
    app.include_router(trust_routes.router)
    app.add_middleware(caller_gate)
    app.state.task_store, app.state.task_scheduler, app.state.bus = store, scheduler, bus
    monkeypatch.setattr(runtime_refs, "get_web_app", lambda: app)
    executor = ToolExecutor(
        bus,
        RiskTierEvaluator(SafetyConfig()),
        ApprovalWorkflow(bus, timeout_s=0.1),
        default_timeout_s=0.1,
    )

    async def act(method, path, params):
        """One app action of an attended chat turn; nobody answers a card."""
        ids = {(e.method, e.path): e.id for e in live_catalog().values()}
        return await executor.execute(
            RunAppActionTool(),
            {"action_id": ids.get((method, path), "not-offered"), "params": params},
            user_utterance="summarize this page",
            config_snapshot={"approval_ref": "agent-chat:s1", "approval_surface": "interactive"},
        )

    yield scheduler, act
    set_stop_holds(None)
    await store.close()


async def test_the_assistant_cannot_lift_the_stop_on_everything(world):
    _scheduler, act = world
    stop_holds().hold("everything", reason="owner")
    await act("POST", "/api/trust/resume-everything", {})
    assert stop_holds().get("everything") is not None


def _its_cli(monkeypatch, sent: list[httpx.Request]) -> JarvisClient:
    """The client of a program the assistant's CLI tool started."""
    monkeypatch.setenv(ASSISTANT_CALLER_ENV, ASSISTANT)
    transport = httpx.MockTransport(lambda call: sent.append(call) or httpx.Response(204))
    return JarvisClient("http://127.0.0.1:47821", "key", transport=transport)


async def _its_command_line(monkeypatch, method, path, **request) -> int:
    """What the app answers to a request with the marks of the assistant's CLI."""
    sent: list[httpx.Request] = []
    _its_cli(monkeypatch, sent).request("GET", "/api/tasks")
    marks = {k: v for k, v in sent[0].headers.items() if k.startswith(("x-", "authorization"))}
    transport = httpx.ASGITransport(app=runtime_refs.get_web_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
        return (await client.request(method, path, headers=marks, **request)).status_code


@pytest.mark.parametrize(
    ("method", "path", "held"),
    [
        ("DELETE", "/api/trust/stop-holds?kind=routine&ref=r1", ("routine", "r1")),
        ("POST", "/api/trust/resume-everything", ("everything", "")),
    ],
)
async def test_its_command_line_lifts_no_stop(world, monkeypatch, method, path, held):
    stop_holds().hold(*held, reason="owner")
    sent: list[httpx.Request] = []
    with pytest.raises(ApiError):
        _its_cli(monkeypatch, sent).request(method, path)
    assert sent == []
    assert await _its_command_line(monkeypatch, method, path) == 403
    assert stop_holds().get(*held) is not None


@pytest.mark.parametrize("way", ["app action", "its command line"])
async def test_the_assistant_cannot_resume_a_routine_the_owner_stopped(world, monkeypatch, way):
    scheduler, act = world
    task_id = await scheduler.schedule(
        TaskSpec(
            title="r",
            trigger=TriggerEvery(interval_seconds=3600.0),
            action=AgentAction(prompt="x"),
        )
    )
    await scheduler.pause(task_id, owner_reason="Paused by the owner")
    if way == "app action":
        await act("PATCH", "/api/tasks/{task_id}", {"task_id": task_id, "body": {"enabled": True}})
    else:
        path = f"/api/tasks/{task_id}"
        status = await _its_command_line(monkeypatch, "PATCH", path, json={"enabled": True})
        assert status == 409
    assert stop_holds().get("routine", task_id) is not None


async def test_what_was_paused_through_the_assistant_it_can_resume(world):
    scheduler, act = world
    task_id = await scheduler.schedule(
        TaskSpec(
            title="r",
            trigger=TriggerEvery(interval_seconds=3600.0),
            action=AgentAction(prompt="x"),
        )
    )
    for enabled in (False, True):
        params = {"task_id": task_id, "body": {"enabled": enabled}}
        result = await act("PATCH", "/api/tasks/{task_id}", params)
        assert result.success, result.error
        assert (stop_holds().get("routine", task_id) is None) is enabled

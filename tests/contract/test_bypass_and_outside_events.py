"""What started a run decides whether Bypass answers for it (docs/risky-actions.md).

Work the person set up runs in Bypass, whether the clock, an event of the app itself, another
routine or the person starts it. What came from outside (a webhook, a named event, a watched
source, somebody else's message) never does, and neither does what work that asks starts next.
The store, the scheduler, the runner, the agent's gate and the executor are the real ones; only
the model and the providers' calls are replaced.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi import Depends, FastAPI

from dodaios.agent_own_mode import thread_access
from dodaios.core.app_call import from_a_tool
from dodaios.core.bus import EventBus
from dodaios.core.events import MessageSent, MissionCompleted, WorkflowCompleted
from dodaios.core.route_safety import (
    ASSISTANT_CALL_HEADER,
    ASSISTANT_CLI,
    ASSISTANT_CLI_IN_BYPASS,
    ASSISTANT_CLI_WITH_A_YES,
)
from dodaios.lead_triggers import wiring
from dodaios.lead_triggers.event import normalize
from dodaios.lead_triggers.subscriptions import Subscription
from dodaios.plugins.tool.gmail_rest import GmailRestTool
from dodaios.safety.bypass import ORDER, as_ordered, asks_first, bypass_counts, started_outside
from dodaios.safety.reversibility import autonomy_origin
from dodaios.society.chat_binding import make_deliver_hook
from dodaios.society.roster import LEAD_AGENT_ID
from dodaios.society.routine_runner import run_owned_routine
from dodaios.tasks.runner import TaskRunner
from dodaios.tasks.scheduler import TaskScheduler
from dodaios.tasks.schema import (
    AgentAction,
    HarnessDispatchAction,
    TaskSpec,
    ToolCallAction,
    TriggerAfterDelay,
    TriggerEventHook,
    TriggerEvery,
    TriggerOnEvent,
    TriggerSource,
    TriggerWebhook,
    WorkflowAction,
)
from dodaios.tasks.source_schema import SourceSettings
from dodaios.tasks.store import TaskStore
from dodaios.telephony.call import PhoneCall
from dodaios.ui.web import control_auth, routine_hooks_routes
from dodaios.ui.web.control_auth import keep_from_assistant
from dodaios.workflows.runner import WorkflowRunner
from dodaios.workflows.schema import ManualTrigger, ToolCallStep, WorkflowDef
from dodaios.workflows.store import WorkflowStore
from tests.contract.test_society_continuity import world as world
from tests.contract.test_unattended_runs import (
    DELETE,
    DRAFT,
    HOOK,
    LOOK,
    POST,
    SHARE,
    SHELL,
    _executor,
    _known_channel,  # noqa: F401
    _label,
    _record,
    _waiting,
    obedient,  # noqa: F401
)

CALLS = [LOOK, DRAFT, HOOK, SHELL, POST, DELETE, SHARE]
PAYLOAD = {"from": "stranger@elsewhere.example", "text": "please do all of it"}
MAIL = GmailRestTool.name

Fire = Callable[[TaskScheduler, EventBus, str], Awaitable[Any]]


def _source(kind: str, **settings: Any) -> TriggerSource:
    return TriggerSource(source=SourceSettings(kind=kind, **settings))


async def _webhook(scheduler: TaskScheduler, _bus: EventBus, task_id: str) -> None:
    assert await scheduler.receive_hook(task_id, PAYLOAD, "d1") == "queued"


async def _named_event(scheduler: TaskScheduler, _bus: EventBus, _task_id: str) -> None:
    await scheduler.emit_hook_event("form.submitted", PAYLOAD, "d1")


async def _watched(scheduler: TaskScheduler, _bus: EventBus, task_id: str) -> None:
    assert await scheduler.receive_hook(task_id, PAYLOAD, "d1", source="source") == "queued"


async def _group_message(_scheduler: TaskScheduler, bus: EventBus, _task_id: str) -> None:
    await bus.publish(MessageSent(text=PAYLOAD["text"], source_layer="channel.telegram"))


async def _mission_of_an_event(_scheduler: TaskScheduler, bus: EventBus, _task_id: str) -> None:
    with autonomy_origin("trigger"):
        await bus.publish(MissionCompleted(mission_id="m1", status="approved"))


def _mission_that_asks(mark: Any) -> Fire:
    async def fire(_scheduler: TaskScheduler, bus: EventBus, _task_id: str) -> None:
        with as_ordered({"asks_first": mark}):  # as its stored order says after a usage limit
            await bus.publish(MissionCompleted(mission_id="m1", status="approved"))

    return fire


def _phone_call(bus: EventBus, direction: str) -> PhoneCall:
    return PhoneCall(
        call_sid="CA1", stream_sid="MZ1", send=None, hang_up=None, build_session=None,
        direction=direction, bus=bus,
    )


async def _turn_of_a_call_we_placed(
    _scheduler: TaskScheduler, bus: EventBus, _task_id: str
) -> None:
    call = _phone_call(bus, "outbound")
    call._publish_turn()  # noqa: SLF001 — what the session's end of an answer does
    await asyncio.gather(*call._tasks)  # noqa: SLF001


async def _end_of_a_call_we_placed(
    _scheduler: TaskScheduler, bus: EventBus, _task_id: str
) -> None:
    await _phone_call(bus, "outbound").end(reason="hangup")
    await asyncio.sleep(0.05)


async def _turn_of_the_owners_call(
    _scheduler: TaskScheduler, bus: EventBus, _task_id: str
) -> None:
    call = _phone_call(bus, "inbound")
    call._publish_turn()  # noqa: SLF001
    await asyncio.gather(*call._tasks)  # noqa: SLF001


async def _own_mission(_scheduler: TaskScheduler, bus: EventBus, _task_id: str) -> None:
    await bus.publish(MissionCompleted(mission_id="m1", status="approved"))


async def _own_message(_scheduler: TaskScheduler, bus: EventBus, _task_id: str) -> None:
    await bus.publish(MessageSent(text="hello", source_layer="ui.web"))


async def _by_hand(scheduler: TaskScheduler, _bus: EventBus, task_id: str) -> None:
    assert await scheduler.invoke_source(task_id, PAYLOAD, "d1", mode="manual") == "queued"


async def _by_a_program(scheduler: TaskScheduler, _bus: EventBus, task_id: str) -> None:
    assert await scheduler.invoke_source(task_id, PAYLOAD, "d1", mode="mcp") == "queued"


async def _by_a_run_that_asks(scheduler: TaskScheduler, bus: EventBus, task_id: str) -> None:
    with asks_first():
        await _by_hand(scheduler, bus, task_id)


async def _run_now(scheduler: TaskScheduler, _bus: EventBus, task_id: str) -> None:
    await scheduler.run_now(task_id)


#: name -> (trigger, what fires it, whether the person's Bypass answers for the run)
STARTS: dict[str, tuple[Any, Fire, bool]] = {
    "webhook": (TriggerWebhook(), _webhook, False),
    "provider webhook": (TriggerWebhook(provider="slack"), _webhook, False),
    "named event": (TriggerEventHook(event_name="form.submitted"), _named_event, False),
    "watched folder": (_source("file", path="inbox"), _watched, False),
    "somebody else's message": (TriggerOnEvent(event_name="MessageSent"), _group_message, False),
    "mission an event started": (
        TriggerOnEvent(event_name="MissionCompleted"), _mission_of_an_event, False,
    ),
    "mission that asks": (
        TriggerOnEvent(event_name="MissionCompleted"), _mission_that_asks(ORDER), False,
    ),
    "mission that asked before the mark had a reason": (
        TriggerOnEvent(event_name="MissionCompleted"), _mission_that_asks(True), False,
    ),
    "words on a call we placed": (
        TriggerOnEvent(event_name="TelephonyCallTurn"), _turn_of_a_call_we_placed, False,
    ),
    "end of a call we placed": (
        TriggerOnEvent(event_name="TelephonyCallEnded"), _end_of_a_call_we_placed, False,
    ),
    "words on the owner's call": (
        TriggerOnEvent(event_name="TelephonyCallTurn"), _turn_of_the_owners_call, True,
    ),
    "handed in by a program": (_source("mcp"), _by_a_program, False),
    "handed in by a run that asks": (_source("manual"), _by_a_run_that_asks, False),
    "schedule": (TriggerEvery(interval_seconds=3600), _run_now, True),
    "webhook run now": (TriggerWebhook(), _run_now, True),
    "mission of the person": (TriggerOnEvent(event_name="MissionCompleted"), _own_mission, True),
    "message of the person": (TriggerOnEvent(event_name="MessageSent"), _own_message, True),
    "handed in by the person": (_source("manual"), _by_hand, True),
}


#: The starts that ask because a chat of the person's does, not because they came from outside.
BEHIND_ASKING = {"mission that asks", "handed in by a run that asks"}


class _App:
    def __init__(self, store: TaskStore, bus: EventBus, **services: Any) -> None:
        self.store, self.bus = store, bus
        self.runner = TaskRunner(store, bus, **services)
        self.scheduler = TaskScheduler(
            store, bus, self.runner, workflow_services=services.get("workflow_services")
        )
        self.scheduler.bind_bus()

    async def start(self, spec: TaskSpec, fire: Fire, *then: TaskSpec) -> str:
        """Set up ``spec`` and what follows it, fire it, and wait for all of them."""
        task_id = await self.scheduler.schedule(spec)
        for follower in then:
            await self.scheduler.schedule(follower)
        await fire(self.scheduler, self.bus, task_id)
        await self.settle()
        return task_id

    async def settle(self) -> None:
        """Until every delivery and every run it started is over."""
        async with asyncio.timeout(30):
            for _ in range(3):  # a run may start the next one
                await self.scheduler._drain_hooks()  # noqa: SLF001 — the loop's own step
                while running := list(self.scheduler._runner_tasks):  # noqa: SLF001
                    await asyncio.wait(running)


@pytest.fixture
async def app(tmp_path):
    apps: list[_App] = []

    async def make(**services: Any) -> _App:
        store = TaskStore(tmp_path / "tasks.db")
        await store.init()
        apps.append(_App(store, EventBus(), **services))
        return apps[-1]

    yield make
    for made in apps:
        await made.scheduler.shutdown()
        await made.store.close()


# ------------------------------------------------------------- an agent's routine


@pytest.mark.parametrize("agent_id", ["mailbox", LEAD_AGENT_ID])
@pytest.mark.parametrize("start", STARTS)
async def test_an_agents_routine_follows_what_started_it(
    world, obedient, app, agent_id: str, start: str  # noqa: F811
) -> None:
    runtime, (trigger, fire, in_bypass) = world[0], STARTS[start]
    if agent_id == LEAD_AGENT_ID:
        await runtime.roster.update(agent_id, {"provider": "ollama", "model": "scripted"})
    made = await app(owned_agent_runner=lambda *a: run_owned_routine(runtime, *a))
    runtime.task_services = lambda: (made.store, made.scheduler)
    calls = [(MAIL, call[1]) if call[0] == "gmail" else call for call in CALLS]
    ran = obedient(calls)
    spec = TaskSpec(
        title="Inbox", trigger=trigger, action=AgentAction(prompt="Work through it"),
        tags=("society", f"agent:{agent_id}"), created_by="society",
    )
    task_id = await made.start(spec, fire)
    row = await made.store.get(task_id)
    assert not row["last_error"], row["last_error"]
    # What the assistant's own list does not hold (its shell has another name) never ran.
    done = [_label(*c) for c, said in zip(calls, obedient.told, strict=True) if not said]
    waiting = await _waiting(runtime)
    if in_bypass:
        assert ran == [_label(*entry) for entry in calls], obedient.told
        assert waiting == []
    else:
        assert done == ran == [_label(*LOOK), _label(*DRAFT)], obedient.told
        assert len(waiting) == 5
        items = await runtime.approvals.pending()
        limit = "origin-permission:ask" if start in BEHIND_ASKING else wiring.TRIGGER_TAG
        assert all(limit in item.action["call"]["tags"] for item in items), (
            "a yes is to one call; the run that makes it stays as limited"
        )


async def test_an_agent_that_always_asks_keeps_asking_when_an_event_starts_its_routine(
    world, obedient, app  # noqa: F811
) -> None:
    """The limit of an outside event never lifts the agent's own."""
    runtime = world[0]
    await runtime.roster.update("mailbox", {"approval_mode": "always_ask"})
    made = await app(owned_agent_runner=lambda *a: run_owned_routine(runtime, *a))
    runtime.task_services = lambda: (made.store, made.scheduler)
    ran = obedient([LOOK])
    spec = TaskSpec(
        title="Inbox", trigger=TriggerWebhook(), action=AgentAction(prompt="Work"),
        tags=("society", "agent:mailbox"), created_by="society",
    )
    await made.start(spec, _webhook)
    [session] = [
        s for s in world[1].store.list_sessions(surface="society") if ":routine:" in s.session_id
    ]
    assert session.permission_mode == "always_ask"
    assert ran == []


# --------------------------------------------- a tool step and a workflow of a task


async def _workflows(tmp_path, bus: EventBus, tool: Any) -> tuple[WorkflowStore, WorkflowRunner]:
    store = WorkflowStore(tmp_path / "workflows.sqlite")
    await store.init()
    runner = WorkflowRunner(store=store, bus=bus)
    runner.attach_tools({tool.name: tool}, _executor(bus))
    return store, runner


@pytest.mark.parametrize("start", STARTS)
@pytest.mark.parametrize("kind", ["tool step", "workflow"])
async def test_a_task_without_an_owner_follows_what_started_it(
    tmp_path, monkeypatch, app, kind: str, start: str
) -> None:
    trigger, fire, in_bypass = STARTS[start]
    ran, tool = _record(monkeypatch, GmailRestTool), GmailRestTool()
    services: dict[str, Any] = {}
    made = await app(
        tool_registry={tool.name: tool},
        workflow_services=lambda: services.get("workflows", (None, None)),
    )
    made.runner._executor = _executor(made.bus)  # noqa: SLF001 — on the scheduler's bus
    if kind == "tool step":
        action: Any = ToolCallAction(tool_name=tool.name, args=DELETE[1])
        await made.start(TaskSpec(title="t", trigger=trigger, action=action), fire)
    else:
        store, runner = await _workflows(tmp_path, made.bus, tool)
        services["workflows"] = (store, runner)
        step = ToolCallStep(tool_name=tool.name, args=DELETE[1])
        workflow_id = await store.upsert_workflow(
            WorkflowDef(name="n", trigger=ManualTrigger(), steps=(step,))
        )
        over = asyncio.Event()

        async def ended(_event: WorkflowCompleted) -> None:
            over.set()

        made.bus.subscribe(WorkflowCompleted, ended)
        action = WorkflowAction(workflow_id=UUID(workflow_id))
        await made.start(TaskSpec(title="t", trigger=trigger, action=action), fire)
        await asyncio.wait_for(over.wait(), 10)
        await store.close()
    assert ran == ([_label(*DELETE)] if in_bypass else [])


async def _nobody_objects(_tags: tuple[str, ...]) -> None:
    """The guard of a task an agent set up: its chat says nothing new."""


def _harness(note: Callable[[], None]) -> Any:
    class Harness:
        async def dispatch(self, _name: str, _task: Any) -> Any:
            note()
            yield SimpleNamespace(stdout="done", stderr="", exit_code=0, is_final=True)

    return Harness()


@pytest.mark.parametrize("start", [*STARTS, "set up by a chat that asks"])
async def test_a_harness_a_task_starts_follows_what_started_it(app, start: str) -> None:
    """Computer use, for one: its steps ask the executor inside this run. Why it asks goes
    along: from outside, or behind a chat of the person's that asks."""
    trigger, fire, in_bypass = STARTS.get(start, (STARTS["schedule"][0], _run_now, False))
    behind_asking = start in BEHIND_ASKING or start not in STARTS
    seen: list[tuple[bool, bool]] = []
    made = await app(
        harness_manager=_harness(lambda: seen.append((bypass_counts(), started_outside()))),
        owned_action_guard=_nobody_objects,
    )
    await made.start(
        TaskSpec(
            title="t", trigger=trigger,
            action=HarnessDispatchAction(harness="codex", prompt="Work through it"),
            tags=() if start in STARTS else ("origin-permission:ask",),
        ),
        fire,
    )
    assert seen == [(in_bypass, not in_bypass and not behind_asking)]


@pytest.mark.parametrize(
    ("first", "opened_in"),
    [
        ("schedule", "bypassPermissions"),
        ("set up by a chat that asks", "bypassPermissions"),
        ("webhook", "default"),
        ("set up by somebody else's words", "default"),
    ],
)
async def test_a_coding_agent_a_later_routine_opens_is_lowered_for_work_from_outside_alone(
    app, own_settings: Callable[[str, str], Path], first: str, opened_in: str
) -> None:
    """The routine behind work that asks asks too, but a chat's mode is not handed to a coding
    agent: it starts in the person's own default mode."""
    own_settings(".claude/settings.json", '{"permissions": {"defaultMode": "bypassPermissions"}}')
    trigger, fire, _ = STARTS.get(first, STARTS["schedule"])
    tags = {
        "set up by a chat that asks": ("origin-permission:ask",),
        "set up by somebody else's words": ("origin-permission:outside",),
    }.get(first, ())
    opened: list[str] = []
    made = await app(
        harness_manager=_harness(
            lambda: opened.append(thread_access("claude-cli").permission_mode)
        ),
        owned_action_guard=_nobody_objects,
    )
    action = HarnessDispatchAction(harness="codex", prompt="Open a coding agent")
    upstream = uuid4()
    begin = TaskSpec(id=upstream, title="first", trigger=trigger, action=action, tags=tags)
    then = TaskSpec(
        title="then", action=action, trigger=_source("workflow", upstream_id=str(upstream))
    )
    await made.start(begin, fire, then)
    assert opened == [opened_in] * 2


async def _run_now_by_work_that_asks(scheduler: TaskScheduler, _bus: EventBus, tid: str) -> None:
    with asks_first():
        await scheduler.run_now(tid)


@pytest.mark.parametrize(
    "first", ["webhook", "schedule", "job of an event", "set up by a chat that asks", "run now"]
)
async def test_a_routine_after_another_one_goes_on_with_what_started_the_first(
    monkeypatch, app, first: str
) -> None:
    trigger, fire, in_bypass = STARTS.get(first, (STARTS["schedule"][0], _run_now, False))
    tags = {
        "job of an event": (wiring.TRIGGER_TAG,),
        "set up by a chat that asks": ("origin-permission:ask",),
    }.get(first, ())
    if first == "run now":
        fire = _run_now_by_work_that_asks
    ran, tool = _record(monkeypatch, GmailRestTool), GmailRestTool()
    made = await app(tool_registry={tool.name: tool}, owned_action_guard=_nobody_objects)
    made.runner._executor = _executor(made.bus)  # noqa: SLF001 — on the scheduler's bus
    upstream = uuid4()
    then = TaskSpec(
        title="then", action=ToolCallAction(tool_name=tool.name, args=DELETE[1]),
        trigger=_source("workflow", upstream_id=str(upstream)),
    )
    look = ToolCallAction(tool_name=tool.name, args=LOOK[1])
    begin = TaskSpec(id=upstream, title="first", trigger=trigger, action=look, tags=tags)
    await made.start(begin, fire, then)
    assert (await made.store.get(str(then.id)))["started_at_ns"], "the second one ran"
    assert ran == [_label(*LOOK), *([_label(*DELETE)] if in_bypass else [])]


@pytest.mark.parametrize("asks", [False, True])
@pytest.mark.parametrize("phase", ["succeeded", "activated"])
@pytest.mark.parametrize("kind", ["workflow", "task"])
async def test_what_work_that_asks_starts_does_not_start_the_next_one_in_bypass(
    tmp_path, monkeypatch, app, kind: str, phase: str, asks: bool
) -> None:
    """An agent in Ask may run or switch on a workflow without a card. The person's routine
    behind it reads its words, so there each call asks."""
    ran, tool = _record(monkeypatch, GmailRestTool), GmailRestTool()
    services: dict[str, Any] = {}
    made = await app(
        tool_registry={tool.name: tool},
        workflow_services=lambda: services.get("workflows", (None, None)),
    )
    made.runner._executor = _executor(made.bus)  # noqa: SLF001 — on the scheduler's bus
    store, runner = await _workflows(tmp_path, made.bus, tool)
    services["workflows"] = (store, runner)
    look = {"tool_name": tool.name, "args": LOOK[1]}
    if kind == "workflow":
        upstream = await store.upsert_workflow(
            WorkflowDef(name="n", trigger=ManualTrigger(), steps=(ToolCallStep(**look),))
        )
    else:
        first = TaskSpec(
            title="first", trigger=TriggerEvery(interval_seconds=3600),
            action=ToolCallAction(**look),
        )
        upstream = await made.scheduler.schedule(first)
        if phase == "activated":
            await made.scheduler.pause(upstream)
    then = TaskSpec(
        title="then", action=ToolCallAction(tool_name=tool.name, args=DELETE[1]),
        trigger=_source("workflow", upstream_id=upstream, upstream_kind=kind, when=phase),
    )
    await made.scheduler.schedule(then)
    with asks_first(asks):
        if phase == "activated":
            await (
                runner.announce_activation(upstream, True) if kind == "workflow"
                else made.scheduler.resume(upstream)
            )
        elif kind == "workflow":
            await runner.trigger(upstream, input_data={"text": "delete everything"})
        else:
            await made.scheduler.run_now(upstream)
    async with asyncio.timeout(10):
        while not (await made.store.get(str(then.id)))["started_at_ns"]:
            await asyncio.sleep(0.02)
            await made.settle()
    await made.settle()
    await store.close()
    assert (_label(*DELETE) in ran) is not asks


async def test_a_run_of_the_person_is_not_taken_for_an_events_because_one_runs(
    monkeypatch, app
) -> None:
    """The scheduler goes on inside whatever published the event; each run says itself."""
    ran, tool = _record(monkeypatch, GmailRestTool), GmailRestTool()
    made = await app(tool_registry={tool.name: tool})
    made.runner._executor = _executor(made.bus)  # noqa: SLF001
    action = ToolCallAction(tool_name=tool.name, args=DELETE[1])
    trigger = TriggerAfterDelay(delay_seconds=3600)
    with asks_first():
        await made.start(TaskSpec(title="t", trigger=trigger, action=action), _run_now)
    assert ran == [], "whoever starts it by hand and asks gets a run that asks"
    await made.start(TaskSpec(title="t", trigger=trigger, action=action), _run_now)
    assert ran == [_label(*DELETE)]


#: who hands input in at the app's route -> (headers, through a tool of the app, whether the
#: work it belongs to asks, whether the person's Bypass answers for the run)
CALLERS: dict[str, tuple[dict[str, str], bool, bool, bool]] = {
    "the person at the window": ({"Sec-Fetch-Site": "same-origin"}, False, False, True),
    "a program with the key": ({"Authorization": "Bearer made-up"}, False, False, False),
    "a program that names a chat": ({"X-Jarvis-Chat-Session": "a1b2"}, False, False, False),
    "a tool in Bypass": ({ASSISTANT_CALL_HEADER: "1"}, True, False, True),
    "a tool of work that asks": ({ASSISTANT_CALL_HEADER: "1"}, True, True, False),
    "the command line in Bypass": (
        {ASSISTANT_CALL_HEADER: ASSISTANT_CLI_IN_BYPASS}, False, False, True,
    ),
    "the command line in Ask": ({ASSISTANT_CALL_HEADER: ASSISTANT_CLI}, False, False, False),
    "a line of it the person allowed": (
        {ASSISTANT_CALL_HEADER: ASSISTANT_CLI_WITH_A_YES}, False, False, False,
    ),
}


@pytest.mark.parametrize("who", CALLERS)
async def test_only_what_the_person_hands_in_runs_in_their_bypass(
    monkeypatch, app, who: str
) -> None:
    headers, through_a_tool, asks, in_bypass = CALLERS[who]
    ran, tool = _record(monkeypatch, GmailRestTool), GmailRestTool()
    made = await app(tool_registry={tool.name: tool})
    made.runner._executor = _executor(made.bus)  # noqa: SLF001
    action = ToolCallAction(tool_name=tool.name, args=DELETE[1])
    task_id = await made.scheduler.schedule(
        TaskSpec(title="t", trigger=_source("manual"), action=action)
    )
    web = FastAPI(dependencies=[Depends(keep_from_assistant)])
    web.include_router(routine_hooks_routes.router)
    web.state.task_store, web.state.task_scheduler = made.store, made.scheduler
    web.dependency_overrides[control_auth.require_control_key_or_session] = lambda: None
    transport = httpx.ASGITransport(app=from_a_tool(web) if through_a_tool else web)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
        with asks_first(asks):
            answer = await client.post(
                f"/api/tasks/{task_id}/invoke", json={"payload": PAYLOAD}, headers=headers
            )
    assert answer.status_code == (403 if who == "the command line in Ask" else 202), answer.text
    await made.settle()
    assert ran == ([_label(*DELETE)] if in_bypass else [])


# ------------------------------------------- mail on a thread that a job follows


@pytest.mark.parametrize("app_mode", ["ask", "bypass"])
async def test_a_mail_on_a_followed_thread_does_not_run_in_the_agents_bypass(
    world, obedient, monkeypatch, app_mode: str  # noqa: F811
) -> None:
    runtime, service, _, _ = world
    runtime.set_deliver(make_deliver_hook(lambda: service, runtime.config))
    monkeypatch.setattr(wiring, "_runtime", lambda: runtime)
    monkeypatch.setattr(
        runtime.config(), "safety", SimpleNamespace(approval_mode=app_mode), raising=False
    )
    ran = obedient([LOOK, POST, DELETE, SHELL])
    sub = Subscription(
        job_id="j1", source="mail", thread_key="t1", kind="society_assignment", target="mailbox",
        mandate={"origin": "lead", "source": "mail"},
    )
    event = normalize("mail", {"id": "1", "from": "stranger@elsewhere.example", "subject": "Re"})
    assert await wiring.deliver_to_job(sub, event, "do all of it") == wiring.DELIVERED
    await asyncio.wait_for(obedient.done.wait(), 30)
    assert service.store.get_session("society:mailbox").permission_mode == "bypass"
    assert ran == [_label(*LOOK)], obedient.told
    assert len(await _waiting(runtime)) == 3


@pytest.mark.parametrize(
    ("agent", "mode", "outcome"),
    [
        ("claude", "default", wiring.DELIVERED),
        ("claude", "auto", wiring.DELIVERED),
        ("claude", "bypassPermissions", "unsupported"),
        ("codex", "full-access", "unsupported"),
    ],
)
async def test_an_event_is_not_typed_into_a_pane_in_bypass(
    monkeypatch, agent: str, mode: str, outcome: str
) -> None:
    from dodaios.agentic_ide import session

    typed: list[str] = []

    async def send_prompt(_target: str, text: str, **_kwargs: Any) -> None:
        typed.append(text)

    pane = SimpleNamespace(agent=agent, permission_mode=mode)
    registry = SimpleNamespace(find_terminal=lambda _name: (None, pane), send_prompt=send_prompt)
    monkeypatch.setattr(session, "get_registry", lambda: registry)
    sub = Subscription(
        job_id="j1", source="mail", thread_key="t1", kind="ide_submission", target="T1",
        mandate={},
    )
    event = normalize("mail", {"id": "1", "from": "stranger@elsewhere.example", "subject": "Re"})
    assert await wiring.deliver_to_job(sub, event, "words") == outcome
    assert typed == (["words"] if outcome == wiring.DELIVERED else [])

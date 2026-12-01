"""A chat start repeated by accident opens no second agent; a new order does.

Every MCP call of a chat has a trace of its own, so a repeated start used to
open another agent. These calls go through the real MCP tool server and the
real lead gateway; the registry and the coding sessions are fakes.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import mcp.types as types
import pytest

from dodaios.agent_chat.delegation_wait import run_with_delegates
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.questions import parse_questions
from dodaios.agent_chat.service import AgentChatService, _Running
from dodaios.agent_chat.store import AgentChatStore
from dodaios.agent_chat.tool_context import (
    creation_order,
    note_input,
    register_turn,
    unregister_turn,
)
from dodaios.agentic_ide.dispatch_intent import dispatch_context
from dodaios.brain.tool_gateway import BrainSupervisorToolGateway
from dodaios.brain.workspace_tool import WorkspaceOrchestrationTool
from dodaios.core import runtime_refs
from dodaios.core.delegated_work import DelegatedWork, register_delegated_work
from dodaios.core.protocols import ChatTurn, ExecutionContext, current_chat_turn
from dodaios.mcp.dodaios_tools_server import CHAT_SESSION_REF, build_server
from dodaios.safety.reversibility import autonomy_origin
from tests.contract import test_workspace_orchestration as support

rig = support.rig
runnable = support.runnable


class Executor:
    async def execute(self, tool, args, **kwargs):
        ctx = ExecutionContext(
            kwargs["trace_id"], kwargs["user_utterance"], kwargs["config_snapshot"], None
        )
        return await tool.execute(args, ctx)


class Chat:
    """One lead chat whose CLI calls Dodaios tools over MCP."""

    def __init__(self, session: str) -> None:
        self.session = session
        self.server = build_server()
        self.registered: Any = None

    def begin(self, turn_id: str) -> None:
        """Start a CLI run of ``turn_id``; a turn can have several."""
        self.end()
        turn = ChatTurn(self.session, turn_id, "Fix the mute.", True, str(uuid4()))
        token = current_chat_turn.set(turn)
        try:
            self.registered = register_turn(self.session)
        finally:
            current_chat_turn.reset(token)

    def end(self) -> None:
        unregister_turn(self.session, self.registered)
        self.registered = None

    async def call(self, args: dict[str, Any]) -> dict[str, Any]:
        token = CHAT_SESSION_REF.set(self.session)
        try:
            params = types.CallToolRequestParams(name="workspace-orchestrate", arguments=args)
            result = await self.server.request_handlers[types.CallToolRequest](
                types.CallToolRequest(method="tools/call", params=params)
            )
        finally:
            CHAT_SESSION_REF.reset(token)
        # A refusal explains itself behind this prefix.
        return json.loads(result.root.content[0].text.removeprefix("Tool failed: "))


@pytest.fixture
def chat(rig, runnable):
    gateway = BrainSupervisorToolGateway(
        SimpleNamespace(_tools={}, _tool_executor=Executor()),
        workspace_tool=WorkspaceOrchestrationTool(rig[0]),
        lead_session=lambda session: session.startswith("lead-"),
    )
    before = runtime_refs.get_supervisor_tool_gateway()
    runtime_refs.set_supervisor_tool_gateway(gateway)
    lead = Chat(f"lead-{uuid4().hex}")
    lead.begin("turn-1")
    try:
        yield lead
    finally:
        lead.end()
        runtime_refs.set_supervisor_tool_gateway(before)


def start(**extra: Any) -> dict[str, Any]:
    return {
        "action": "create", "project": "Personal Jarvis", "mode": "grid", "cli": "codex",
        "name": "Mute", "prompt": "Fix the mute", **extra,
    }


def panes(rig) -> int:
    return sum(len(owner.terminals) for owner in rig[1].sessions)


def ids(result: dict[str, Any]) -> list[str]:
    return [agent["terminal_id"] for agent in result["agents"]]


async def test_a_repeated_start_opens_one_agent_and_says_so(rig, chat):
    before = panes(rig)
    first = await chat.call(start())
    assert first["status"] == "created" and "already_started" not in first
    again = await chat.call(start(count=1))
    assert ids(again) == ids(first)
    assert again["already_started"] is True
    assert "started nothing" in again["note"]
    assert panes(rig) == before + 1
    assert len(rig[2].calls) == 1


async def test_parallel_repeats_open_one_agent(rig, chat):
    before = panes(rig)
    results = await asyncio.gather(*(chat.call(start()) for _ in range(4)))
    # A repeat that comes before the first one's result is told not to start again.
    assert {result["status"] for result in results} <= {"created", "uncertain"}
    assert all("Do not recreate" in r["reason"] for r in results if r["status"] == "uncertain")
    assert panes(rig) == before + 1
    assert len(rig[2].calls) == 1


async def test_an_unconfirmed_start_tells_the_chat_not_to_start_again(rig, chat):
    """It read "Tool failed: no reason given", which invites a second start."""
    before = panes(rig)
    rig[2].fail = True
    first = await chat.call(start())
    assert first["deliveries"][0]["status"] == "uncertain"
    again = await chat.call(start(model="gpt-6.2-sol", request_id="retry-b"))
    assert again["status"] == "request_conflict"
    assert ids(again["creation"]) == ids(first)
    assert panes(rig) == before + 1


async def test_another_run_of_the_same_turn_repeats_nothing(rig, chat):
    """A retry after a crash and the app's own correction run the CLI again."""
    before = panes(rig)
    first = await chat.call(start())
    chat.begin("turn-1")
    assert ids(await chat.call(start())) == ids(first)
    assert panes(rig) == before + 1


async def test_a_repeated_open_workspace_opens_one(rig, chat):
    home = next(p for p in rig[0].graph()["projects"] if p["name"] == "Other project")
    args = {"action": "open_workspace", "folder": home["path"], "mode": "grid", "cli": "codex"}
    spaces = len(rig[1].sessions)
    first = await chat.call(args)
    assert first["status"] == "opened", first
    assert ids(await chat.call(args)) == ids(first)
    assert len(rig[1].sessions) == spaces + 1


async def test_different_tasks_still_start_their_own_agents(rig, chat):
    before = panes(rig)
    results = await asyncio.gather(
        chat.call(start()),
        chat.call(start(name="Page", prompt="Update the page")),
        chat.call(start(project="Other project")),
        chat.call(start(cli="claude")),
    )
    assert [result["status"] for result in results] == ["created"] * 4, results
    assert panes(rig) == before + 4


async def test_the_same_order_in_a_new_message_is_a_new_agent(rig, chat):
    before = panes(rig)
    first = await chat.call(start())
    chat.begin("turn-2")
    second = await chat.call(start())
    assert "already_started" not in second
    assert ids(second) != ids(first)
    assert panes(rig) == before + 2


async def test_the_same_order_in_another_chat_is_a_new_agent(rig, chat):
    before = panes(rig)
    await chat.call(start())
    other = Chat(f"lead-{uuid4().hex}")
    other.begin("turn-1")
    try:
        assert "already_started" not in await other.call(start())
    finally:
        other.end()
    assert panes(rig) == before + 2


async def test_something_new_told_to_the_turn_allows_the_same_start(rig, chat):
    before = panes(rig)
    await chat.call(start())
    note_input(chat.session, "turn-1")
    assert "already_started" not in await chat.call(start())
    assert (await chat.call(start()))["already_started"] is True
    assert panes(rig) == before + 2


@dataclass(frozen=True)
class Session:
    session_id: str
    vendor_session: str | None = None


@dataclass(frozen=True)
class Handle:
    session: Session
    turn_id: str
    emit: Any
    cancel: asyncio.Event = field(default_factory=asyncio.Event)
    history: tuple = ()
    continuation: bool = False


async def test_the_result_of_an_agent_allows_the_same_start(rig, chat):
    """ "It failed, start it again" is a new decision within the same turn."""
    before = panes(rig)
    repeated: list[bool] = []

    async def emit(_event: dict[str, Any]) -> None:
        return None

    async def failed() -> dict[str, Any]:
        return {"status": "failed", "report": "The agent crashed."}

    async def attempt(handle: Handle, _prompt: str) -> None:
        chat.begin("turn-1")
        for _ in range(2):
            repeated.append((await chat.call(start())).get("already_started", False))
        if not handle.continuation:
            register_delegated_work(DelegatedWork("job-1", "Codex", failed))
        done = {"turn_id": "turn-1", "status": "done", "usage": {}}
        await handle.emit(make_event("turn_finished", done))

    store = SimpleNamespace(get_session=lambda _sid: None, list_events=lambda _sid: ())
    turn = ChatTurn(chat.session, "turn-1", "Fix the mute.", True, str(uuid4()))
    token = current_chat_turn.set(turn)
    try:
        handle = Handle(Session(chat.session), "turn-1", emit)
        await run_with_delegates(SimpleNamespace(store=store), handle, "Fix it.", attempt)
    finally:
        current_chat_turn.reset(token)
    assert repeated == [False, True, False, True]
    assert panes(rig) == before + 2


@pytest.mark.parametrize("whole_card", [True, False], ids=["card", "one-question"])
async def test_the_answer_to_a_question_allows_the_same_start(tmp_path, whole_card):
    service = AgentChatService(AgentChatStore(":memory:"), assistant_name=lambda: "Test")
    session = service.store.create_session(
        provider="fake", model="m", effort="high", cwd=str(tmp_path)
    )
    sid = session.session_id
    run = _Running("turn-1", asyncio.Event())
    run.task = asyncio.create_task(asyncio.sleep(30))
    service._running[sid] = run
    specs = parse_questions({"questions": [{
        "question": "Start it once more?",
        "options": [{"label": "Yes", "description": "again"},
                    {"label": "No", "description": "leave it"}],
    }]})
    token = current_chat_turn.set(ChatTurn(sid, "turn-1", "Fix it.", True, "trace"))
    events = service.subscribe(sid)
    asking = asyncio.create_task(service.ask_questions(sid, specs))
    try:
        async with asyncio.timeout(5):
            while (await events.get())["kind"] != "question_required":
                pass
        [card] = service.pending_questions(sid)
        before = creation_order()
        if whole_card:
            assert service.submit_questions(sid, card, [{"option_index": 0}])
        else:
            assert service.resolve_question(sid, card, option_index=0)
        assert creation_order() != before
        await asyncio.wait_for(asking, 5)
    finally:
        asking.cancel()
        run.task.cancel()
        current_chat_turn.reset(token)


@pytest.mark.parametrize("nudge", [False, True], ids=["person", "watchdog"])
async def test_a_message_into_the_turn_is_new_but_a_watchdog_nudge_is_not(rig, chat, nudge):
    service = AgentChatService.__new__(AgentChatService)
    service._running, service._preparing, service._steerers = {}, {}, {}

    async def ignore(*_args: Any) -> None:
        return None

    async def writer(_text: str) -> bool:
        return True

    service._emit = ignore
    run = _Running("turn-1", asyncio.Event())
    run.task = asyncio.create_task(asyncio.sleep(30))
    service._running[chat.session] = run
    service._set_steerer(chat.session, "turn-1", writer)
    before = panes(rig)
    try:
        await chat.call(start())
        if nudge:
            with autonomy_origin("watchdog", session_id=chat.session):
                assert await service.steer(chat.session, "Keep going.")
        else:
            assert await service.steer(chat.session, "Start one more of these.")
        repeated = (await chat.call(start())).get("already_started", False)
    finally:
        run.task.cancel()
    assert repeated is nudge
    assert panes(rig) == before + (1 if nudge else 2)


async def test_a_start_in_a_chat_does_not_restrict_messages_to_other_agents(rig, chat):
    """The voice guards on existing agents must not reach chats with this."""
    await chat.call(start())
    owner = next(w for w in rig[1].sessions if w.name == "Other project")
    sent = await chat.call({
        "action": "send",
        "project_id": owner.project_id,
        "workspace_id": owner.id,
        "terminal_id": "pane:" + owner.terminals[0].history_id,
        "prompt": "Update the page",
    })
    assert sent["status"] == "accepted", sent


def test_only_the_host_can_name_the_order():
    assert creation_order() == {}
    plain = dispatch_context("Fix it.", {}, "trace")
    assert "_creation_scope" not in plain
    ordered = dispatch_context("Fix it.", {"creation_order": "chat:turn:0"}, "trace")
    assert ordered["_creation_scope"]
    assert ordered["_dispatch_scope"] == plain["_dispatch_scope"]

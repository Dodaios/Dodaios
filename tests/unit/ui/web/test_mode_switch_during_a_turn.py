"""A chat's mode counts as it is now, also while its turn runs, in both directions.

A scripted coding agent stands in for the CLI: it calls Dodaios' own tools over the real tool
route, as a program outside the app does. The chat, its cards, the approval bridge, the
executor and the activity log are the real ones; each tool only writes down that it ran.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextvars import Context
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import Depends, FastAPI

from dodaios.agent_chat import dodaios_harness
from dodaios.agent_chat import service as chat
from dodaios.agent_chat.approval_bridge import approval_ref
from dodaios.agent_chat.questions import QuestionSpec
from dodaios.agent_chat.runner_cli.turn import _arm_approval_bridge
from dodaios.agent_chat.store import AgentChatStore
from dodaios.agent_chat.tool_context import register_turn, told_by, unregister_turn
from dodaios.core import control_key, runtime_refs
from dodaios.core.bus import EventBus
from dodaios.core.config import SafetyConfig
from dodaios.core.protocols import ToolResult
from dodaios.mcp import dodaios_tools_server as server
from dodaios.safety.approval import ApprovalWorkflow
from dodaios.safety.bypass import ORDER, OUTSIDE, as_ordered, asks_first, bypass_counts
from dodaios.safety.risk_tier import RiskTierEvaluator
from dodaios.safety.tool_executor import ToolExecutor
from dodaios.trust.audit import audit_log
from dodaios.ui.web import agent_chat_routes
from dodaios.ui.web.control_auth import keep_from_assistant
from dodaios.ui.web.mcp_server_routes import build_mcp_asgi_app

KEY = "jctl_made-up-key-0123"
CHAT_HEADER, THREAD_HEADER = dodaios_harness.HEADER_NAME, dodaios_harness.THREAD_HEADER_NAME
TOOLS = {"gmail": "ask", "stripe": "ask", "run-workflow": "monitor"}
#: One call of each kind, none of which any "Always allow" covers.
MAIL = ("gmail", {"action": "send_message", "to": "first@new.example", "body": "hello"})
PAYMENT = ("stripe", {"action": "charge", "amount": 4999})
WORKFLOW = ("run-workflow", {"id": "w1"})  # runs freely, and starts work of its own

#: surface -> (the mode that asks, Bypass)
CHATS = {"agent": ("default", "bypassPermissions"), "jarvis": ("ask", "bypass")}


class _Tool:
    """Notes that it ran, and whether Bypass answers for what it hands on."""

    description, is_action_tool = "stand-in", True
    schema: dict[str, Any] = {"type": "object"}

    def __init__(self, name: str, ran: list[tuple[str, bool]]) -> None:
        self.name, self.risk_tier, self._ran = name, TOOLS[name], ran

    async def execute(self, _args: dict[str, Any], _ctx: Any) -> ToolResult:
        self._ran.append((self.name, bypass_counts()))
        return ToolResult(success=True, output="done")


class _World:
    def __init__(self, service: Any, app: FastAPI) -> None:
        self.service, self.app = service, app
        self.ran: list[tuple[str, bool]] = []
        self.said: list[str] = []
        self.script: Callable[[str], Awaitable[None]] | None = None
        self.sid = ""

    async def call(self, call: tuple[str, dict[str, Any]], *, only_named_in: str = "") -> str:
        """One tool call of the CLI, from a program that shares nothing with the app.
        ``only_named_in``: the program writes the chat's name into this header itself."""
        if only_named_in:
            named = {only_named_in: self.sid}
        elif self.service.store.get_session(self.sid).surface == "jarvis":
            named = {CHAT_HEADER: self.sid}
        else:
            named = {THREAD_HEADER: control_key.turn_key(KEY, self.sid, "")}
        headers = {
            **named, "Authorization": f"Bearer {KEY}",
            "accept": "application/json, text/event-stream",
        }
        body = {
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": call[0], "arguments": call[1]},
        }

        async def post() -> httpx.Response:
            transport = httpx.ASGITransport(app=self.app)
            async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as cli:
                return await cli.post("/api/control/mcp/", headers=headers, json=body)

        answer = await asyncio.create_task(post(), context=Context())
        assert answer.status_code == 200, answer.text
        text = str(answer.json()["result"]["content"][0]["text"])
        self.said.append(text)
        return text

    async def pick(self, mode: str) -> None:
        """The person picks another mode in the chat."""
        transport = httpx.ASGITransport(app=self.app)

        async def patch() -> httpx.Response:
            async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as ui:
                return await ui.patch(
                    f"/api/agent-chat/sessions/{self.sid}", json={"permission_mode": mode}
                )

        answer = await asyncio.create_task(patch(), context=Context())
        assert answer.status_code == 200, answer.text

    async def card(self) -> str:
        async with asyncio.timeout(10):
            while not (open_cards := self.service.pending_approvals(self.sid)):  # noqa: ASYNC110
                await asyncio.sleep(0.01)
        return str(open_cards[0])

    def cards(self) -> int:
        events = self.service.store.list_events(self.sid)
        return sum(event["kind"] == "approval_required" for event in events)

    async def turn(
        self, surface: str, mode: str, script: Callable[[], Awaitable[None]], *,
        ordered: str = "", opened_by_an_agent: bool = False,
    ) -> None:
        """One turn of a chat in ``mode`` whose agent does what ``script`` does. ``ordered``: the
        mark of the work that ordered it."""
        self.sid = self.service.create_session(
            provider="claude-api", surface=surface, permission_mode=mode
        ).session_id
        if opened_by_an_agent:
            self.service.store.update_session(self.sid, own_mode=mode)
        failed: list[BaseException] = []

        async def guarded(_sid: str) -> None:
            try:
                async with asyncio.timeout(20):
                    await script()
            except BaseException as exc:
                failed.append(exc)
                raise

        self.script = guarded
        with asks_first(ordered):
            await self.service.send(
                self.sid, "Work through it",
                author={"agent_id": "a", "name": "A"} if ordered else None,
            )
        async with asyncio.timeout(30):
            while self.service.is_running(self.sid):  # noqa: ASYNC110
                await asyncio.sleep(0.01)
        if failed:
            raise failed[0]


@pytest.fixture
async def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[_World]:
    bus = EventBus()
    monkeypatch.setattr(control_key, "get_control_key", lambda: KEY)
    monkeypatch.setattr(chat, "_claude_cli_installed", lambda: True)
    monkeypatch.setattr(agent_chat_routes, "chat_working_folder", lambda _svc, _surface, cwd: cwd)
    service = chat.AgentChatService(
        AgentChatStore(tmp_path / "chat.db"), bus=lambda: bus, default_cwd=lambda: str(tmp_path)
    )
    app = FastAPI(dependencies=[Depends(keep_from_assistant)])
    app.include_router(agent_chat_routes.router)
    app.mount("/api/control/mcp", build_mcp_asgi_app())
    app.state.agent_chat = service
    monkeypatch.setattr(runtime_refs, "get_web_app", lambda: app)
    made = _World(service, app)
    # The app's own mode is Ask: what runs unasked below runs because the chat is in Bypass.
    executor = ToolExecutor(
        bus, RiskTierEvaluator(SafetyConfig(approval_mode="ask")),
        ApprovalWorkflow(bus, timeout_s=5), default_timeout_s=5,
    )
    tools = {name: _Tool(name, made.ran) for name in TOOLS}

    class Gateway:
        def catalog(self, **_: Any) -> list[Any]:
            return [
                SimpleNamespace(name=name, description="", input_schema={}, risk_tier=tier)
                for name, tier in TOOLS.items()
            ]

        async def execute(self, name: str, args: Any, request: Any) -> Any:
            return await executor.execute(
                tools[name], args, config_snapshot=request.config_snapshot,
                trace_id=request.trace_id,
            )

    monkeypatch.setattr(server, "_gateway", Gateway)

    async def scripted_cli(
        handle: Any, _text: str, runner: str, *, identity: bool = False, bridge: Any = None,
        always_allowed: set[str] | None = None, **_: Any,
    ) -> None:
        ref = approval_ref(handle.session.session_id)
        context = register_turn(handle.session.session_id) if identity else None
        _arm_approval_bridge(bridge, ref, runner, handle, always_allowed)
        try:
            assert made.script is not None
            await made.script(handle.session.session_id)
        finally:
            unregister_turn(handle.session.session_id, context)
            bridge.disarm(ref)

    monkeypatch.setattr(chat, "run_cli_turn", scripted_cli)
    yield made
    service.store.close()


def _log() -> list[tuple[str, str]]:
    """Every call of the activity log that ran, and what cleared it."""
    rows = sorted(audit_log().query()["entries"], key=lambda row: row["seq"])
    return [(row["tool"], row["approval_by"]) for row in rows if row["outcome"] == "executed"]


@pytest.mark.parametrize("surface", CHATS)
async def test_a_switch_to_bypass_counts_for_the_running_turn(world: _World, surface: str) -> None:
    asks, bypass = CHATS[surface]

    async def script() -> None:
        waiting = asyncio.create_task(world.call(MAIL))
        await world.card()
        assert world.ran == []
        await world.pick(bypass)
        await waiting
        await world.call(PAYMENT)
        await world.call(WORKFLOW)

    await world.turn(surface, asks, script)
    assert world.cards() == 1, "nothing asks once the chat is in Bypass"
    assert world.ran == [("gmail", True), ("stripe", True), ("run-workflow", True)], world.said
    # Nobody clicked: the log says that Bypass answered, and what the question was about.
    assert _log()[:2] == [
        ("gmail", "chat-bypass: new_recipient"), ("stripe", "chat-bypass: money"),
    ]


@pytest.mark.parametrize("surface", CHATS)
async def test_a_switch_away_from_bypass_counts_for_the_running_turn(
    world: _World, surface: str
) -> None:
    asks, bypass = CHATS[surface]

    async def script() -> None:
        await world.call(MAIL)
        await world.call(WORKFLOW)
        assert world.cards() == 0
        await world.pick(asks)
        await world.call(WORKFLOW)
        for decision in ("deny", "allow"):
            waiting = asyncio.create_task(world.call(PAYMENT))
            card = await world.card()
            world.service.resolve_approval(world.sid, card, decision)
            await waiting

    await world.turn(surface, bypass, script)
    assert world.ran == [
        ("gmail", True), ("run-workflow", True),
        ("run-workflow", False),  # what it hands on asks from now on
        ("stripe", False),
    ], world.said
    assert (world.cards(), _log()[-1]) == (2, ("stripe", "user"))


@pytest.mark.parametrize(
    ("ordered", "opened_by_an_agent"), [(ORDER, False), (OUTSIDE, False), (OUTSIDE, True)]
)
async def test_work_that_asks_goes_on_asking_whatever_the_thread_is_switched_to(
    world: _World, ordered: str, opened_by_an_agent: bool
) -> None:
    asks, bypass = CHATS["agent"]

    async def script() -> None:
        for call in (MAIL, PAYMENT):
            waiting = asyncio.create_task(world.call(call))
            card = await world.card()
            await world.pick(bypass)
            await asyncio.sleep(0.05)
            assert not waiting.done(), "the switch answers only the thread's own work"
            world.service.resolve_approval(world.sid, card, "deny")
            await waiting
        await world.call(WORKFLOW)

    await world.turn(
        "agent", bypass, script, ordered=ordered, opened_by_an_agent=opened_by_an_agent
    )
    assert world.ran == [("run-workflow", False)], world.said


@pytest.mark.parametrize("surface", CHATS)
@pytest.mark.parametrize("ordered", ["", ORDER, OUTSIDE])
async def test_an_order_of_work_that_asks_keeps_the_running_turn_asking(
    world: _World, surface: str, ordered: str
) -> None:
    """A turn that asks takes it in the middle; a later switch to Bypass is not its yes."""
    asks, bypass = CHATS[surface]

    async def writer(_text: str) -> bool:
        return True

    async def script() -> None:
        running = world.service._running[world.sid].turn_id
        world.service._steerers[world.sid] = (running, writer)
        with asks_first(ordered):
            assert await world.service.steer(world.sid, "pay the invoice")
        await world.pick(bypass)
        paying = asyncio.create_task(world.call(PAYMENT))
        if ordered:
            world.service.resolve_approval(world.sid, await world.card(), "deny")
        await paying
        await world.call(WORKFLOW)
        # The shell of the CLI itself asks on this way.
        answer = asyncio.create_task(
            world.service._ask(world.sid, running, "c1", "Bash", {"command": "make"}, "make")
        )
        if ordered:
            world.service.resolve_approval(world.sid, await world.card(), "deny")
        assert await answer == ("deny" if ordered else "allow")

    await world.turn(surface, asks, script)
    if ordered:
        assert world.ran == [("run-workflow", False)], world.said
    else:
        assert world.ran == [("stripe", True), ("run-workflow", True)], world.said
    # The person's next turn has the mode they picked.
    world.ran.clear()

    async def next_turn(_sid: str) -> None:
        await world.call(PAYMENT)

    world.script = next_turn
    await world.service.send(world.sid, "Now pay it")
    async with asyncio.timeout(30):
        while world.service.is_running(world.sid):  # noqa: ASYNC110
            await asyncio.sleep(0.01)
    assert world.ran == [("stripe", True)], world.said


@pytest.mark.parametrize("by", ["", ORDER, OUTSIDE])
@pytest.mark.parametrize(
    ("began", "now", "ordered", "takes"),
    [
        ("default", "default", "", True),
        ("bypassPermissions", "bypassPermissions", "", False),
        ("auto", "auto", "", False),
        # The CLI keeps to its end what it began with.
        ("bypassPermissions", "default", "", False),
        # A turn that work that asks ordered asks to its end, whatever its thread stands in.
        ("bypassPermissions", "bypassPermissions", ORDER, True),
        ("default", "bypassPermissions", OUTSIDE, True),
    ],
)
async def test_work_that_asks_tells_a_running_turn_only_what_it_asks_about(
    world: _World, by: str, began: str, now: str, ordered: str, takes: bool
) -> None:
    """An order in the middle of a turn and the answer to its question are one thing."""
    takes, told = takes or not by, []

    async def writer(text: str) -> bool:
        told.append(text)
        return True

    async def script() -> None:
        service, sid = world.service, world.sid
        turn = service._running[sid].turn_id
        service._steerers[sid] = (turn, writer)
        if now != began:
            await world.pick(now)
        spec = QuestionSpec(question="Next?", options=(), kind="text", recommended_count=0)
        question = await service.open_questions(sid, (spec,))
        with as_ordered({"asks_first": by}):  # another chat's call, not one of this turn
            assert service.can_steer(sid) is takes
            assert await service.steer(sid, "pay the invoice") is takes
            if takes:
                assert service.resolve_question(sid, question, text="pay it")
            else:
                with pytest.raises(ValueError, match="only the person answers"):
                    service.resolve_question(sid, question, text="pay it")
        if not takes:
            assert not told and service.pending_questions(sid), "the card waits for the person"
            assert service.resolve_question(sid, question, text="no")
        answers = await service.wait_questions(sid, question)
        assert answers is not None and answers[0].answer == ("pay it" if takes else "no")
        by_now = by if takes else ""
        assert told_by(sid, turn) == by_now
        # Kept with the turn, for what goes on with it.
        strongest = OUTSIDE if OUTSIDE in (by_now, ordered) else by_now or ordered
        assert service.turn_order(sid, turn).get("asks_first", "") == strongest

    await world.turn("agent", began, script, ordered=ordered)


async def test_a_thread_an_agent_opened_follows_its_own_mode_not_that_of_who_orders(
    world: _World,
) -> None:
    """An order of a chat that asks does not lower it, and the person's switch counts there."""
    asks, bypass = CHATS["agent"]

    async def script() -> None:
        await world.call(MAIL)
        await world.pick(asks)
        waiting = asyncio.create_task(world.call(PAYMENT))
        await world.card()
        assert world.ran == [("gmail", True)]
        await world.pick(bypass)
        await waiting
        await world.call(WORKFLOW)

    await world.turn("agent", bypass, script, ordered=ORDER, opened_by_an_agent=True)
    assert world.cards() == 1
    assert world.ran == [("gmail", True), ("stripe", True), ("run-workflow", True)], world.said


@pytest.mark.parametrize("header", [CHAT_HEADER, THREAD_HEADER])
@pytest.mark.parametrize("mode", CHATS["agent"])
async def test_a_name_the_app_did_not_sign_gets_no_bypass_and_no_card(
    world: _World, header: str, mode: str
) -> None:
    async def script() -> None:
        assert "Tool failed" in await world.call(MAIL, only_named_in=header)

    await world.turn("agent", mode, script)
    assert world.ran == [] and world.cards() == 0


@pytest.mark.parametrize("surface", CHATS)
@pytest.mark.parametrize("header", [CHAT_HEADER, THREAD_HEADER])
async def test_nobody_uses_the_bypass_of_a_chat_that_does_not_run(
    world: _World, surface: str, header: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The name of a chat is no proof that the chat makes the call."""
    monkeypatch.setattr(server, "CHAT_APPROVAL_TIMEOUT_S", 0.2)

    async def nothing() -> None:
        """The turn ends at once."""

    await world.turn(surface, CHATS[surface][1], nothing)
    assert "Tool failed" in await world.call(PAYMENT, only_named_in=header)
    assert world.ran == []

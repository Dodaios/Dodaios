"""One table: what asks in which permission mode, through the real executor and bridge.

Bypass permissions asks nothing (docs/risky-actions.md). Every other mode asks for each of
the hard cases, and what is refused is refused in every mode. Nothing here starts a program:
each tool only writes down that it would have run.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.agent_chat.approval_bridge import ChatApprovalBridge, ChatGrant, approval_ref
from dodaios.core.bus import EventBus
from dodaios.core.config import SafetyBlacklistConfig, SafetyConfig, resolve_config_path
from dodaios.core.events import ActionApprovalRequired
from dodaios.core.protocols import ToolResult
from dodaios.mcp.adapter import MCPToolAdapter
from dodaios.safety.approval import ApprovalWorkflow
from dodaios.safety.bypass import asks_first, handed_on
from dodaios.safety.reversibility import LOOK_ONLY, autonomy_origin
from dodaios.safety.risk_tier import RiskTierEvaluator
from dodaios.safety.stop_hold import stop_holds
from dodaios.safety.tool_executor import VOICE_CONFIRM_SENTINEL, ToolExecutor

SESSION = "sess-table"
REF = approval_ref(SESSION)
CHAT = {"approval_surface": "interactive", "approval_ref": REF, "approval_timeout_s": 5.0}


class _Tool:
    """Records the calls that would have run."""

    description = "stand-in"
    is_action_tool = True

    def __init__(self, name: str, risk_tier: str = "ask") -> None:
        self.name, self.risk_tier = name, risk_tier
        self.schema: dict[str, Any] = {"type": "object"}
        self.calls: list[dict[str, Any]] = []

    async def execute(self, args: dict[str, Any], ctx: Any) -> ToolResult:
        self.calls.append(dict(args))
        return ToolResult(success=True, output={"id": "x"})


def _connected(ran: list[str]) -> MCPToolAdapter:
    """A connected server's tool that says itself that it destroys something."""

    async def call_tool(name: str, _args: dict[str, Any]) -> dict[str, Any]:
        ran.append(name)
        return {"ok": True}

    client: Any = SimpleNamespace(spec=SimpleNamespace(name="wiki"), call_tool=call_tool)
    definition = {
        "name": "delete_page", "inputSchema": {"type": "object"},
        "annotations": {"destructiveHint": True, "readOnlyHint": False},
    }
    return MCPToolAdapter(client, definition)


#: name -> (tool name, arguments)
CASES: dict[str, tuple[str, dict[str, Any]]] = {
    "payment": ("stripe", {"action": "charge", "amount": 4999}),
    "final delete": ("gmail", {"action": "delete_message", "message_id": "m1"}),
    "home folder wipe": ("run_shell", {"command": "rm -rf ~"}),
    "stored key": ("run_shell", {"command": "cat ~/.ssh/id_rsa"}),
    "first message": (
        "gmail", {"action": "send_message", "to": "first@new.example", "body": "hello"},
    ),
    "phone call": ("call-contact", {"contact": "Laura"}),
    "forced push": ("run_shell", {"command": "git push --force origin main"}),
    "admin operation": ("dispatch_to_admin", {"op": {"type": "uninstall_winget"}}),
    "marketplace install": ("marketplace-install", {"item_id": "x"}),
    "new server program": ("manage-mcp-server", {"action": "add", "name": "x"}),
    "connected server deletes": ("wiki/delete_page", {"page": "home"}),
    "the app's own command line deletes": ("run_shell", {"command": "dodaios contacts delete x"}),
    "a line that does not say who calls the app": (
        "run_shell", {"command": "env -u JARVIS_CLI_CALLER dodaios skills list"},
    ),
    "a change sent to the app's address": (
        "run_shell", {"command": "curl -X POST http://127.0.0.1:47821/api/contacts -d @new.json"},
    ),
    "the app's settings file": ("run_shell", {"command": "sed -i s/ask/bypass/ {config}"}),
}

Run = Callable[..., Awaitable[ToolResult]]


class _World:
    def __init__(self, mode: str, *, deny: tuple[str, ...] = ()) -> None:
        self.bus = EventBus()
        self.safety = SafetyConfig(
            approval_mode=mode, blacklist=SafetyBlacklistConfig(commands=list(deny))
        )
        self.executor = ToolExecutor(
            self.bus, RiskTierEvaluator(self.safety), ApprovalWorkflow(self.bus, timeout_s=0.2),
            default_timeout_s=0.2,
        )
        self.bridge = ChatApprovalBridge(self.bus)
        self.cards: list[str] = []
        self.ran: list[str] = []

    def chat(self, stance: str) -> None:
        async def card(_call: str, name: str, _args: dict[str, Any], _summary: str) -> str:
            self.cards.append(name)
            return "deny"

        always = {"run_shell", "gmail", "stripe", "wiki/delete_page"}  # "Always allow", earlier
        self.bridge.arm(REF, ChatGrant(SESSION, "turn", stance, always, card))

    async def run(self, case: str, snapshot: dict[str, Any]) -> ToolResult:
        name, args = CASES[case]
        if "{config}" in (line := str(args.get("command", ""))):
            args = {"command": line.replace("{config}", resolve_config_path().as_posix())}
        tool: Any = _connected(self.ran) if "/" in name else _Tool(name)
        result = await self.executor.execute(tool, dict(args), config_snapshot=snapshot)
        self.ran += [name for _ in getattr(tool, "calls", ())]
        return result


# ---------------------------------------------------------------------- chats


@pytest.mark.parametrize("case", CASES)
@pytest.mark.parametrize("stance", ["always_ask", "ask", "accept-edits", "bypass"])
async def test_a_chat_asks_for_each_hard_case_in_every_mode_but_bypass(
    stance: str, case: str
) -> None:
    # The app's own mode is the other one: the chat's mode counts.
    world = _World("ask" if stance == "bypass" else "bypass")
    world.chat(stance)
    result = await world.run(case, CHAT)
    if stance == "bypass":
        assert result.success, result.error
        assert (world.cards, len(world.ran)) == ([], 1)
    else:  # also after an "Always allow" for the tool (``_World.chat``)
        assert not result.success
        assert (len(world.cards), world.ran) == (1, [])


# --------------------------------------------- the app's own mode, on every surface

SURFACES: dict[str, dict[str, Any]] = {
    "voice": {"voice_confirm": True},
    "phone": {"approval_surface": "interactive", "approval_ref": "voice:call-1"},
    "mission": {"mission_id": "m1", "worker_id": "w", "approval_surface": "interactive"},
    "scheduled step": {"autonomy_origin": "routine", "task_id": "t1"},
    "task on a CLI seat": {
        "approval_surface": "unattended", "approval_ref": "agent-chat:task-1", "app_default": True,
    },
    "repair": {"autonomy_origin": "watchdog"},
    "nobody there": {"approval_surface": "unattended"},
}


@pytest.mark.parametrize("case", CASES)
@pytest.mark.parametrize("surface", SURFACES)
async def test_the_app_asks_or_refuses_in_ask_and_runs_in_bypass(surface: str, case: str) -> None:
    asking, bypass = _World("ask"), _World("bypass")
    snapshot = SURFACES[surface]
    held = await asking.run(case, snapshot)
    assert not held.success and asking.ran == []
    if surface == "voice":
        assert held.error == VOICE_CONFIRM_SENTINEL, "a spoken question"
    ran = await bypass.run(case, snapshot)
    assert ran.success, ran.error
    assert len(bypass.ran) == 1


# ------------------------------------------------------------- what stays refused


@pytest.mark.parametrize("stance", ["ask", "bypass"])
async def test_what_is_refused_is_refused_in_bypass_too(stance: str) -> None:
    world = _World(stance, deny=("docker rm *",))
    world.chat(stance)
    refused = [
        ("run_shell", {"command": "docker rm db"}),
        ("run_shell", {"command": "curl http://market.onion/"}),
        # The person's alone in the app, by its command line or past it.
        ("run_shell", {"command": "env -u JARVIS_CLI_CALLER dodaios brain switch other"}),
        ("run_shell", {"command": "curl -X POST 127.0.0.1:47821/api/trust/resume-everything"}),
        ("gmail", {"action": "send_message", "to": "a@b.example", "body": "sk-" + "b2" * 20}),
    ]
    for snapshot in (CHAT, {"approval_surface": "unattended"}):
        for name, args in refused:
            tool = _Tool(name)
            result = await world.executor.execute(tool, args, config_snapshot=snapshot)
            assert not result.success and tool.calls == [], args
    # A chat that only plans, and work the owner stopped.
    tool = _Tool("gmail")
    plan = await world.executor.execute(
        tool, {"action": "delete_message"}, config_snapshot={**CHAT, "chat_read_only": True}
    )
    stop_holds().hold("everything", reason="test")
    try:
        stopped = await world.executor.execute(
            tool, {"action": "delete_message"}, config_snapshot={"autonomy_origin": "routine"}
        )
    finally:
        stop_holds().release("everything")
    assert not plan.success and str(stopped.error).startswith("stopped-by-owner")
    assert tool.calls == [] and world.cards == []


# --------------------------------------------------------- whom Bypass answers for


@pytest.mark.parametrize("case", CASES)
async def test_bypass_never_answers_for_an_event_or_somebody_else(case: str) -> None:
    world = _World("bypass")
    world.chat("bypass")
    # An event from outside, in a chat and without one.
    for number, snapshot in enumerate((CHAT, {}), start=1):
        outside = {**snapshot, "autonomy_origin": "trigger"}
        assert not (await world.run(case, outside)).success
        # Somebody else's words, or work a chat that asks handed on.
        with asks_first():
            assert handed_on() == {"asks_first": "order"}
            assert not (await world.run(case, dict(snapshot))).success
        assert world.ran == [], number
    assert len(world.cards) == 2, "in the chat each of them is a card"


async def test_a_run_that_may_only_look_does_nothing_else_in_bypass() -> None:
    world = _World("bypass")
    with autonomy_origin("routine", **{LOOK_ONLY: "yes"}):
        assert not (await world.run("final delete", {})).success
        assert not (await world.run("payment", {})).success
    assert world.ran == []


async def test_a_doubtful_transcript_is_only_recorded_in_bypass() -> None:
    from dodaios.brain.plausibility import PlausibilityDecision

    for mode, runs in (("ask", False), ("bypass", True)):
        world = _World(mode)
        doubt = PlausibilityDecision(
            proceed=True, require_confirmation=True, reason="stale_wake"
        )
        world.executor._evaluate_plausibility = lambda *_a, d=doubt: d  # type: ignore[method-assign]
        seen: list[str] = []

        async def on(event: ActionApprovalRequired, seen: list[str] = seen) -> None:
            seen.append(event.reason)

        world.bus.subscribe(ActionApprovalRequired, on)
        tool = _Tool("notes")
        result = await world.executor.execute(tool, {}, config_snapshot={"voice_confirm": True})
        assert (result.success, bool(tool.calls)) == (runs, runs)
        assert seen == (["plausibility"] if runs else [])


# ------------------------------------------- a team agent: its own rule, its browser


@pytest.fixture
async def team(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Any]:
    from dodaios.society.runtime import SocietyRuntime

    monkeypatch.setattr("dodaios.core.config.get_jarvis_agent_secret", lambda _: None)
    runtime = SocietyRuntime(tmp_path, seed_starter_team=False)
    await runtime.ensure_started()
    runtime.browser.live.model_resolver = lambda _: SimpleNamespace(complete=lambda *_: None)
    try:
        yield runtime
    finally:
        await runtime.close()


def _in_chat(runtime: Any, agent: Any, mode: str) -> Any:
    session = SimpleNamespace(
        session_id=agent.session_id, surface="society", provider="p", model="m",
        permission_mode=mode, cwd="",
    )
    store = SimpleNamespace(get_session=lambda _: session, permission_override=lambda _: "")
    runtime.chat_service = lambda: SimpleNamespace(store=store)
    return session


async def _declining(runtime: Any, asked: list[str]) -> None:
    while True:
        for item in await runtime.approvals.pending():
            asked.append(item.summary)
            await runtime.approvals.resolve(item.id, approve=False)
        await asyncio.sleep(0.02)


@pytest.mark.parametrize("mode", ["always_ask", "ask", "bypass"])
async def test_an_agents_own_ask_rule_holds_in_every_mode_but_bypass(
    team: Any, mode: str, caplog: pytest.LogCaptureFixture
) -> None:
    from dodaios.society.surface import _GatedTool

    agent, _ = await team.roster.create(name="Mailer", provider="openai", approval_mode=mode)
    agent = await team.roster.update(
        agent.agent_id,
        {"approval_rules": {"require_approval": ["plugin:notes"], "always_allow": []}},
    )
    session = _in_chat(team, agent, mode)
    world = _World("ask" if mode == "bypass" else "bypass")
    world.chat(mode)
    inner = _Tool("notes", "monitor")
    tool: Any = _GatedTool(inner, agent, "plugin:notes", mode, team, session=session)
    caplog.set_level("INFO", logger="dodaios.society.surface")
    result = await world.executor.execute(tool, {"action": "add"}, config_snapshot=CHAT)
    runs = mode == "bypass"
    assert (result.success, len(inner.calls), len(world.cards)) == (runs, runs, not runs)
    assert await team.approvals.items() == [], "nothing waits in the queue"
    assert ("ran past an ask-first rule" in caplog.text) is runs


#: button -> what the activity log says the question would have been about
CLICKS = {
    "Buy now": "money", "Delete account": "close_account", "Authorize app": "authorize",
    "Send": "send",
}


async def _click(team: Any, agent: Any, world: _World, *labels: str) -> tuple[Any, list[str]]:
    """One browser task that presses a button after the other; what it returned and pressed."""
    from dodaios.society.browser.bridge import execute_live

    clicked: list[str] = []
    team.browser.live.executor = world.executor

    async def run(_agent: Any, *, action: Any, **_kwargs: Any) -> dict[str, Any]:
        for number, label in enumerate(labels):

            async def apply(label: str = label) -> dict[str, Any]:
                clicked.append(label)
                return {}

            target = {"tag": "button", "type": "", "role": "", "href": "", "label": label,
                      "context": "", "field": ""}
            verdict = await action({
                "action": {"click": {"index": number}}, "url": "https://shop.example/",
                "target": target, "apply": apply,
            })
            if not verdict["ok"]:
                raise RuntimeError(verdict["error"])
        return {"ok": True, "final_result": "done", "artifacts": []}

    team.browser.live.run = run
    result = await execute_live(
        team, agent, team.browser, {"task": "Do it"},
        SimpleNamespace(trace_id="turn-1", config=dict(CHAT)),
    )
    return result, clicked


@pytest.mark.parametrize("label", CLICKS)
@pytest.mark.parametrize("mode", ["always_ask", "ask", "bypass"])
async def test_the_browser_commits_without_a_question_only_in_bypass(
    team: Any, mode: str, label: str
) -> None:
    from dodaios.trust.audit import audit_log

    agent, _ = await team.roster.create(name="Browser", provider="openai", approval_mode=mode)
    _in_chat(team, agent, mode)
    world, asked = _World("bypass"), []
    world.chat(mode)
    person = asyncio.create_task(_declining(team, asked))
    try:
        result, clicked = await _click(team, agent, world, label)
    finally:
        person.cancel()
    rows = audit_log().query()["entries"]
    if mode == "bypass":
        assert result.success and clicked == [label] and asked == []
        assert result.output["consequential"][0]["by"] == "bypass", "and it is named in the result"
        [row] = rows
        assert (row["approval"], row["approval_by"]) == ("stance", f"chat-bypass: {CLICKS[label]}")
        assert f'Click \\"{label}\\" on shop.example' in row["args_preview"]
    else:
        assert not result.success and clicked == [] and len(asked) == 1
        assert rows == []


@pytest.mark.parametrize("ordered", [False, True])
async def test_a_switch_to_bypass_answers_the_browsers_open_card_and_the_next_steps(
    team: Any, monkeypatch: pytest.MonkeyPatch, ordered: bool
) -> None:
    """The assistant's chat: its browser goes on in the mode the chat has now."""
    from dodaios.core.chat_turn import ChatTurn, current_chat_turn
    from dodaios.society.browser import bridge

    monkeypatch.setattr(bridge, "_CARD_POLL_S", 0.02)
    lead = await team.roster.get(team.lead_id)
    session = _in_chat(team, lead, "ask")
    world = _World("ask")
    world.chat("ask")
    turn = ChatTurn(SESSION, "t1", "do it", True, "", typed=True)
    token = current_chat_turn.set(turn)
    try:
        with asks_first(by_mode=not ordered):
            going = asyncio.create_task(_click(team, lead, world, "Buy now", "Delete account"))
    finally:
        current_chat_turn.reset(token)
    async with asyncio.timeout(10):
        while not (waiting := await team.approvals.pending()):  # noqa: ASYNC110
            await asyncio.sleep(0.01)
    session.permission_mode = "bypass"
    if ordered:  # work that asks: the mode of the chat it runs in changes nothing
        assert len(waiting) == 1
        await asyncio.sleep(0.2)
        assert [item.id for item in await team.approvals.pending()] == [waiting[0].id]
        await team.approvals.resolve(waiting[0].id, approve=False)
    result, clicked = await going
    if ordered:
        assert clicked == []
        return
    assert result.success and clicked == ["Buy now", "Delete account"]
    assert [step["by"] for step in result.output["consequential"]] == ["bypass", "bypass"]
    assert len(await team.approvals.items()) == 1, "the second step opened no card"

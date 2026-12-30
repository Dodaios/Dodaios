"""A question that still reaches a chat in Bypass is answered there, whichever runner sent it."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.agent_chat import runner_api
from dodaios.agent_chat.approval_bridge import approval_ref
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.permissions import is_bypass, permission_modes
from dodaios.agent_chat.runner_api import _ALWAYS_ALLOWED, _evaluate_tool_gate
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.core.bus import EventBus
from dodaios.core.chat_turn import current_chat_turn
from dodaios.core.config import SafetyConfig
from dodaios.core.protocols import ChatTurn, ToolResult
from dodaios.safety.approval import ApprovalWorkflow
from dodaios.safety.bypass import asks_first
from dodaios.safety.risk_tier import RiskTierEvaluator
from dodaios.safety.tool_executor import ToolExecutor

KEY = "sk-" + "b2" * 20
MAIL = {"to": "first@new.example", "subject": "s", "body": "hello"}


async def _answer(
    tmp_path: Path, mode: str, name: str, args: dict[str, Any], *, ordered: bool = False
) -> tuple[str, int]:
    """What the chat says to one question, and how many cards it opened."""
    service = AgentChatService(AgentChatStore(":memory:"))
    try:
        session = service.create_session(
            provider="claude-api", cwd=str(tmp_path), permission_mode=mode
        )
        with asks_first(ordered):
            asked = asyncio.create_task(
                service._ask(session.session_id, "turn", "call", name, args, name)  # noqa: SLF001
            )
        while not asked.done():
            for approval_id in service.pending_approvals(session.session_id):
                service.resolve_approval(session.session_id, approval_id, "deny")
            await asyncio.sleep(0.01)
        events = service.store.list_events(session.session_id)
        return asked.result(), sum(event["kind"] == "approval_required" for event in events)
    finally:
        service.store.close()


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("Bash", {"command": "rm -rf ~"}),
        ("Bash", {"command": "git push --force origin main"}),
        ("Read", {"file_path": "/home/me/.ssh/id_rsa"}),
        ("mcp__mail__send_message", MAIL),
        ("ExitPlanMode", {"plan": "1. Build it"}),  # a plan the agent made on its own
        ("CloudStartupPrompt", {"question": "Do you trust the files in this folder?"}),
    ],
)
@pytest.mark.parametrize("mode", ["default", "acceptEdits", "bypassPermissions"])
async def test_only_a_chat_in_bypass_answers_a_question_itself(
    tmp_path: Path, mode: str, name: str, args: dict[str, Any]
) -> None:
    said, cards = await _answer(tmp_path, mode, name, args)
    assert (said, cards) == (("allow", 0) if mode == "bypassPermissions" else ("deny", 1))


async def test_what_bypass_does_not_answer(tmp_path: Path) -> None:
    mode = "bypassPermissions"
    # A key in a message is refused, not asked about.
    letter = {**MAIL, "body": f"the key is {KEY}"}
    assert await _answer(tmp_path, mode, "mcp__mail__send_message", letter) == ("deny", 0)
    # Only the person can go to a sign-in page.
    page = {"url": "https://login.example/", "message": "Sign in"}
    assert await _answer(tmp_path, mode, "CloudElicitation", page) == ("deny", 1)
    # Work that a chat that asks handed on.
    wipe = {"command": "rm -rf ~"}
    assert await _answer(tmp_path, mode, "Bash", wipe, ordered=True) == ("deny", 1)


async def _switched(tmp_path: Path, name: str, args: dict[str, Any], *, ordered: bool) -> str:
    """What becomes of an open card when the person switches its chat from Ask to Bypass."""
    service = AgentChatService(AgentChatStore(":memory:"))
    try:
        sessions = [
            service.create_session(
                provider="claude-api", cwd=str(tmp_path), permission_mode="default"
            ).session_id
            for _ in range(2)
        ]
        with asks_first(ordered):
            asked, other = (
                asyncio.create_task(service._ask(sid, "turn", "call", name, args, name))  # noqa: SLF001
                for sid in sessions
            )
        while not all(service.pending_approvals(sid) for sid in sessions):  # noqa: ASYNC110
            await asyncio.sleep(0.01)
        for mode in ("auto", "bypassPermissions"):  # another mode that asks answers nothing
            service.store.update_session(sessions[0], permission_mode=mode)
            await service._emit(  # noqa: SLF001
                sessions[0], make_event("session_updated", {"permission_mode": mode})
            )
            await asyncio.sleep(0.02)
            assert mode == "bypassPermissions" or not asked.done()
        assert not other.done(), "another chat's card is not touched"
        other.cancel()
        if asked.done():
            assert service.pending_approvals(sessions[0]) == []
            return asked.result()
        asked.cancel()
        return "open"
    finally:
        service.store.close()


async def test_a_switch_to_bypass_answers_the_open_card(tmp_path: Path) -> None:
    async def card(name: str, args: dict[str, Any], *, ordered: bool = False) -> str:
        return await _switched(tmp_path, name, args, ordered=ordered)

    assert await card("Bash", {"command": "rm -rf ~"}) == "allow"
    assert await card("mcp__mail__send_message", MAIL) == "allow"
    letter = {**MAIL, "body": f"the key is {KEY}"}
    assert await card("mcp__mail__send_message", letter) == "deny", "a refusal stays one"
    # The person reads a plan, only they can sign in, and work that asks goes on asking.
    assert await card("ExitPlanMode", {"plan": "1. Build it"}) == "open"
    assert await card("CloudElicitation", {"url": "https://login.example/"}) == "open"
    assert await card("Bash", {"command": "rm -rf ~"}, ordered=True) == "open"


@pytest.mark.parametrize("ordered", [False, True])
async def test_a_switch_to_bypass_answers_a_card_that_was_set_aside(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ordered: bool
) -> None:
    """The person wrote on while it was open: its call runs in a turn of its own now."""
    service = AgentChatService(AgentChatStore(":memory:"))
    sent: list[str] = []

    async def send(_sid: str, prompt: str, **_kwargs: Any) -> None:
        sent.append(prompt)

    monkeypatch.setattr(service, "send", send)
    try:
        sid = service.create_session(
            provider="openai", surface="jarvis", cwd=str(tmp_path), permission_mode="ask"
        ).session_id
        with asks_first(ordered):
            asked = asyncio.create_task(service._ask(sid, "turn", "call", "gmail", MAIL, "Mail"))  # noqa: SLF001
        while not service.pending_approvals(sid):  # noqa: ASYNC110
            await asyncio.sleep(0.01)
        service.defer_open_approvals(sid)
        assert await asked == "deny" and service.deferred_approvals.pending(sid)
        service.store.update_session(sid, permission_mode="bypass")
        await service._emit(  # noqa: SLF001
            sid, make_event("session_updated", {"permission_mode": "bypass"})
        )
        await asyncio.gather(*service.deferred_approvals._tasks)  # noqa: SLF001
        assert bool(service.deferred_approvals.pending(sid)) == ordered
        assert [MAIL["body"] in prompt for prompt in sent] == ([] if ordered else [True])
    finally:
        service.store.close()


@pytest.mark.parametrize(
    ("mode", "ordered", "made_by", "runs"),
    [
        ("bypass", False, "the chat", True), ("bypass", True, "the chat", False),
        ("ask", False, "the chat", False), ("plan", False, "the chat", False),
        # Whoever only names the chat is not its work.
        ("bypass", False, "another chat", False), ("bypass", False, "", False),
    ],
)
async def test_a_call_that_outlived_its_turn_follows_the_chats_mode(
    tmp_path: Path, mode: str, ordered: bool, made_by: str, runs: bool
) -> None:
    """A browser task goes on in the background: no turn answers for its steps any more."""

    class Step:
        name, description, risk_tier = "society_browser_action", "one step", "monitor"
        schema: dict[str, Any] = {"type": "object"}
        ran = 0

        async def execute(self, _args: dict[str, Any], _ctx: Any) -> ToolResult:
            self.ran += 1
            return ToolResult(success=True, output=None)

    bus = EventBus()
    # The app asks, and also about changes that can be taken back; the chat's mode counts.
    safety = SafetyConfig(approval_mode="ask", always_confirm_tiers=["ask", "monitor"])
    executor = ToolExecutor(
        bus, RiskTierEvaluator(safety), ApprovalWorkflow(bus, timeout_s=0.2), default_timeout_s=0.2
    )
    service = AgentChatService(AgentChatStore(":memory:"), bus=lambda: bus)
    try:
        chat = service.store.create_session(
            provider="claude-api", model="", effort="", cwd=str(tmp_path), surface="jarvis",
            permission_mode=mode,
        )
        bridge = service._bridge_for(bus)  # noqa: SLF001 — its last turn is over
        assert bridge is not None and not bridge.is_armed(approval_ref(chat.session_id))
        step = Step()
        snapshot = {
            "approval_surface": "interactive", "approval_ref": approval_ref(chat.session_id),
            "approval_timeout_s": 0.2,
        }
        going_on: list[asyncio.Task[ToolResult]] = []

        class Browser(Step):
            """Starts its steps as a task and answers at once, as a long tool call does."""

            name, risk_tier = "society_browser", "safe"

            async def execute(self, _args: dict[str, Any], _ctx: Any) -> ToolResult:
                steps = executor.execute(step, {"click": 3}, config_snapshot=snapshot)
                going_on.append(asyncio.create_task(steps))
                return ToolResult(success=True, output="started")

        named = chat.session_id if made_by == "the chat" else made_by
        turn = ChatTurn(named, "t1", "do it", True, "", typed=True) if made_by else None
        token = current_chat_turn.set(turn)
        try:
            with asks_first(ordered):
                assert (await executor.execute(Browser(), {}, config_snapshot=snapshot)).success
        finally:
            current_chat_turn.reset(token)
        result = await going_on[0]
        assert (result.success, step.ran) == (runs, int(runs)), result.error
    finally:
        service.store.close()


async def test_an_api_model_asks_again_once_full_access_is_taken_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its turn began in Full access; the person's switch counts for the next call."""
    ran: list[str] = []

    async def recorder(_name: str, args: dict[str, Any], **_: Any) -> tuple[str, bool]:
        ran.append(args["command"])
        return "done", False

    monkeypatch.setattr(runner_api, "execute_tool", recorder)
    service = AgentChatService(AgentChatStore(":memory:"))
    try:
        session = service.create_session(
            provider="claude-api", cwd=str(tmp_path), permission_mode="bypassPermissions"
        )
        sid, asked = session.session_id, []

        async def deny(_call: str, name: str, _args: dict[str, Any], _summary: str) -> str:
            asked.append(name)
            return "deny"

        handle: Any = SimpleNamespace(
            session=session, control_service=service, request_approval=deny, by_agent=False
        )

        async def call(command: str) -> None:
            await runner_api._run_gated_tool(  # noqa: SLF001
                handle, "auto", "c", "RunCommand", {"command": command}, tmp_path
            )

        await call("echo one")
        service.store.update_session(sid, permission_mode="default")
        await call("echo two")
        service.store.update_session(sid, permission_mode="bypassPermissions")
        await call("echo three")
        assert (ran, asked) == (["echo one", "echo three"], ["RunCommand"])
    finally:
        service.store.close()


@pytest.mark.parametrize("command", ["rm -rf ~", "cat ~/.ssh/id_rsa", "dd if=x of=/dev/sda"])
def test_an_api_model_asks_for_the_hard_cases_outside_full_access(
    tmp_path: Path, command: str
) -> None:
    def gate(mode: str) -> str:
        return _evaluate_tool_gate(mode, "RunCommand", {"command": command}, tmp_path)[0]

    assert gate("auto") == "run"
    assert {gate(mode) for mode in ("ask", "accept-edits", _ALWAYS_ALLOWED)} == {"confirm"}


def test_an_api_model_in_full_access_is_still_refused_what_nobody_may_do(tmp_path: Path) -> None:
    for command in ("curl http://market.onion/", "torsocks curl example.com"):
        assert _evaluate_tool_gate("auto", "RunCommand", {"command": command}, tmp_path)[0] == (
            "block"
        )


@pytest.mark.parametrize(
    "runner",
    ["claude-cli", "glm-cli", "codex-cli", "agy-cli", "grok-cli", "opencode-cli", "kimi-cli",
     "cursor-cli", "devin-cli", "dsh-cli", "custom-cli", "api", "jarvis", "society"],
)
def test_the_menu_says_plainly_what_bypass_includes(runner: str) -> None:
    [top] = [mode for mode in permission_modes(runner) if is_bypass(runner, mode.id)]
    assert "pays, deletes for good and writes to new people without asking" in top.description

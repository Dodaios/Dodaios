"""Whom "Bypass permissions" answers for: work handed on never does more unasked than the
run it comes from, and nobody but the person puts anything into Bypass."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.agent_chat.permissions import asking_mode, is_bypass
from dodaios.agent_chat.service import turn_asks
from dodaios.core.bus import EventBus
from dodaios.core.chat_turn import ChatTurn, current_chat_turn
from dodaios.core.config import SafetyConfig
from dodaios.core.protocols import ToolResult
from dodaios.core.trigger_context import from_outside
from dodaios.safety.approval import ApprovalWorkflow
from dodaios.safety.bypass import (
    ASKS_FIRST_KEY,
    ORDER,
    OUTSIDE,
    as_ordered,
    asks_first,
    asks_kind,
    bypass_counts,
    follows_chat,
    handed_on,
    made_in,
    started_outside,
)
from dodaios.safety.reversibility import AUTONOMY_ORIGIN_KEY, autonomy_origin
from dodaios.safety.risk_tier import RiskTierEvaluator
from dodaios.safety.tool_executor import ToolExecutor


def test_bypass_counts_for_the_owners_work_alone() -> None:
    assert bypass_counts() and handed_on() == {}
    for origin in ("routine", "watchdog", "agent"):
        with autonomy_origin(origin):
            assert bypass_counts() and handed_on() == {}, origin
    with autonomy_origin("trigger"):
        assert not bypass_counts() and handed_on() == {ASKS_FIRST_KEY: OUTSIDE}
    for mark in (ORDER, OUTSIDE, True):  # a plain one was stored before there were two
        assert not bypass_counts({ASKS_FIRST_KEY: mark})
    assert not bypass_counts({"autonomy_origin": "trigger"})
    with asks_first(False):
        assert bypass_counts()
    with asks_first():
        with asks_first(False):
            assert not bypass_counts(), "an inner block never lifts the mark"
        assert not bypass_counts()


def test_a_message_or_job_says_itself_whether_it_asks() -> None:
    """The app may pick it up inside another run, so neither run answers for the other."""
    with asks_first():
        with as_ordered({}):
            assert bypass_counts()
        with as_ordered(handed_on()):
            assert not bypass_counts()
    with as_ordered({ASKS_FIRST_KEY: True}):
        assert not bypass_counts()


def test_the_mark_keeps_why_the_work_asks() -> None:
    """Work from outside stays that wherever it goes on; an order of a chat that asks is the
    person's own work."""
    assert not started_outside()
    with asks_first():
        assert not started_outside() and handed_on() == {ASKS_FIRST_KEY: ORDER}
    with from_outside(), asks_first():
        assert started_outside() and handed_on() == {ASKS_FIRST_KEY: OUTSIDE}
    for stored, outside in ((ORDER, False), (OUTSIDE, True), (True, True)):
        for block in (as_ordered, asks_first):
            with block({ASKS_FIRST_KEY: stored}):
                assert started_outside() is outside, stored
                assert handed_on() == {ASKS_FIRST_KEY: OUTSIDE if outside else ORDER}
    with as_ordered({ASKS_FIRST_KEY: OUTSIDE}), asks_first():
        assert started_outside(), "an inner block never lifts it"


def _turn(session_id: str, *, typed: bool) -> ChatTurn:
    return ChatTurn(session_id, "turn", "hi", typed, "trace")


def test_the_mode_a_chat_had_yields_to_the_one_it_has_now() -> None:
    token = current_chat_turn.set(_turn("chat-1", typed=False))
    try:
        with asks_first(by_mode=True):
            assert asks_kind() == "mode" and not bypass_counts()
            assert bypass_counts(in_chat="chat-1"), "the person switched this very chat"
            assert not bypass_counts(in_chat="chat-2")
            with asks_first(by_mode=True), asks_first():
                assert not bypass_counts(in_chat="chat-1"), "whoever ordered it still asks"
            inner = current_chat_turn.set(_turn("chat-2", typed=True))
            try:
                assert bypass_counts(), "the owner typed: a turn with a mode of its own"
            finally:
                current_chat_turn.reset(inner)
    finally:
        current_chat_turn.reset(token)


def test_a_turn_that_goes_on_after_a_restart_still_follows_its_chats_switch() -> None:
    """The app has no chat turn at hand then; the mark names the chat itself."""
    chat = SimpleNamespace(
        session_id="chat-1", permission_mode="default", build_mode="", permission_picked="",
        provider="claude-api", surface="agent", account_id="", permission_ladder="claude-cli",
    )
    assert current_chat_turn.get() is None
    with turn_asks(chat, {}):
        assert not bypass_counts() and bypass_counts(in_chat="chat-1")
        assert made_in("chat-1") and not made_in("chat-2")
    with turn_asks(chat, {ASKS_FIRST_KEY: ORDER}):
        assert not bypass_counts(in_chat="chat-1"), "the order asks, not the chat"


def test_what_a_call_hands_on_follows_the_chat_as_it_is_now() -> None:
    token = current_chat_turn.set(_turn("chat-1", typed=False))
    try:
        for stance, unasked in (("bypass", True), ("ask", False), ("always_ask", False)):
            for began_asking in (True, False):
                with asks_first(began_asking, by_mode=True), follows_chat("chat-1", stance):
                    assert bypass_counts() is unasked, (stance, began_asking)
        with asks_first(by_mode=True):
            with follows_chat("chat-2", "bypass"):
                assert not bypass_counts(), "another chat's switch is not this one's"
            with follows_chat("chat-1", ""):
                assert not bypass_counts(), "a stance nobody knows changes nothing"
        with asks_first(), follows_chat("chat-1", "bypass"):
            assert not bypass_counts(), "whoever ordered it still asks"
    finally:
        current_chat_turn.reset(token)


async def test_what_a_marked_call_starts_is_marked_too() -> None:
    """A tool that hands work on inside a call that asks passes the mark along."""
    seen: list[dict[str, Any]] = []

    class _Look:
        name, description, risk_tier = "notes", "notes", "safe"
        schema: dict[str, Any] = {"type": "object"}

        async def execute(self, _args: dict[str, Any], _ctx: Any) -> ToolResult:
            seen.append(handed_on())
            return ToolResult(success=True, output=None)

    bus = EventBus()
    executor = ToolExecutor(
        bus, RiskTierEvaluator(SafetyConfig(approval_mode="bypass")), ApprovalWorkflow(bus)
    )
    for snapshot in ({}, {ASKS_FIRST_KEY: ORDER}, {"autonomy_origin": "trigger"}):
        assert (await executor.execute(_Look(), {}, config_snapshot=snapshot)).success
    assert seen == [{}, {ASKS_FIRST_KEY: ORDER}, {ASKS_FIRST_KEY: OUTSIDE}]
    assert bypass_counts(), "and only for as long as the call runs"


# ------------------------------------------------------------- what a run hands on


async def test_a_message_to_a_teammate_keeps_the_mark(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dodaios.society.chat_binding import carried_origin
    from dodaios.society.events import MsgType
    from dodaios.society.runtime import SocietyRuntime

    monkeypatch.setattr("dodaios.core.config.get_jarvis_agent_secret", lambda _: None)
    runtime = SocietyRuntime(tmp_path, seed_starter_team=False)
    await runtime.ensure_started()
    try:
        agent, _ = await runtime.roster.create(name="Mailer", provider="openai")

        async def say(kind: MsgType = MsgType.SAY, to: str | None = None) -> Any:
            return await runtime.say(
                from_agent=runtime.lead_id, to_agent=agent.agent_id, text="hi", msg_type=kind,
                parent_event_id=to,
            )

        requests = {"": (await say(MsgType.QUERY))}
        assert ASKS_FIRST_KEY not in requests[""].payload
        for mark in (ORDER, OUTSIDE):
            with asks_first(mark):
                requests[mark] = await say(MsgType.QUERY)
        with asks_first():
            asking = (await say()).payload
        assert asking[ASKS_FIRST_KEY] == ORDER
        # An answer goes on with the work of whoever asked, in a teammate's Bypass chat, in one
        # that asks (the mode of a chat is no mark of the work), and in work from outside.
        for answers, given in (("", {}), (ORDER, {"by_mode": True}), (OUTSIDE, {})):
            for mark, request in requests.items():
                with asks_first(answers, **given):
                    answer = (await say(MsgType.ANSWER, request.event_id)).payload
                expected = OUTSIDE if OUTSIDE in (answers, mark) else mark
                assert answer.get(ASKS_FIRST_KEY, "") == expected, (answers, mark)
        with autonomy_origin("trigger"):
            event = await say(MsgType.QUERY)
        carried = (await say(MsgType.ANSWER, event.event_id)).payload
        assert (carried[AUTONOMY_ORIGIN_KEY], carried[ASKS_FIRST_KEY]) == ("trigger", OUTSIDE)
        with carried_origin(asking, agent.agent_id):
            assert not bypass_counts()
        with asks_first(), carried_origin({}, agent.agent_id):
            assert bypass_counts()
    finally:
        await runtime.close()


async def test_an_answer_leaves_the_mode_of_the_chat_that_asked_to_that_chat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The person may have switched it since. What ordered its turn goes on asking there."""
    from dodaios.society.chat_binding import carried_origin
    from dodaios.society.events import MsgType
    from dodaios.society.runtime import ANSWER_ORDER_KEY, SocietyRuntime

    monkeypatch.setattr("dodaios.core.config.get_jarvis_agent_secret", lambda _: None)
    runtime = SocietyRuntime(tmp_path, seed_starter_team=False)
    await runtime.ensure_started()
    try:
        nova, _ = await runtime.roster.create(name="Nova", provider="openai")
        mira, _ = await runtime.roster.create(name="Mira", provider="openai")

        async def answered(chat: str, order: dict[str, Any], **said: Any) -> dict[str, Any]:
            asks = SimpleNamespace(
                session_id=chat, permission_mode="ask", build_mode="", permission_picked="",
                provider="openai", surface="society", account_id="", permission_ladder="society",
            )
            with turn_asks(asks, order):
                request = await runtime.say(
                    from_agent=nova.agent_id, to_agent=mira.agent_id, text="Which one?",
                    msg_type=MsgType.QUERY, **said,
                )
            assert request.payload[ASKS_FIRST_KEY], "her teammate's work asks all the same"
            with carried_origin(request.payload, mira.agent_id):
                answer = await runtime.say(
                    from_agent=mira.agent_id, to_agent=nova.agent_id, text="Blue",
                    msg_type=MsgType.ANSWER, parent_event_id=request.event_id,
                )
            return answer.payload

        payload = await answered(nova.session_id, {})
        with carried_origin(payload, nova.agent_id):
            assert bypass_counts() and ASKS_FIRST_KEY not in payload
        for mark in (ORDER, OUTSIDE):
            payload = await answered(nova.session_id, {ASKS_FIRST_KEY: mark})
            assert payload[ASKS_FIRST_KEY] == mark
        # The answer lands in her chat, not in the one of a routine that asked, and a message
        # does not say itself what its answer may do.
        for chat, said in (
            (nova.session_id + ":routine:1", {}), ("chat-1", {"payload": {ANSWER_ORDER_KEY: {}}}),
        ):
            assert (await answered(chat, {}, **said))[ASKS_FIRST_KEY] == ORDER, chat
    finally:
        await runtime.close()


def test_a_routine_or_task_an_asking_run_sets_up_asks() -> None:
    from dodaios.society.autonomous_routines import ORIGIN_PERMISSION_TAG
    from dodaios.society.routine_runner import set_up_by_asking
    from dodaios.society.routines import TRIGGER_TAG, event_tags
    from dodaios.tasks.runner import _started_by

    assert event_tags() == ()
    with asks_first():
        assert event_tags() == (ORIGIN_PERMISSION_TAG + "ask",)
        assert set_up_by_asking(event_tags()) == ORDER
    with from_outside(), asks_first():  # somebody else's message
        assert set_up_by_asking(event_tags()) == OUTSIDE
    with autonomy_origin("trigger"):
        assert event_tags() == (TRIGGER_TAG,)
    assert _started_by({}, ()) == "routine" and not set_up_by_asking(())
    assert _started_by({}, (TRIGGER_TAG,)) == "trigger"
    assert _started_by({"hook_payload": "{}"}, ()) == "trigger"
    assert not set_up_by_asking((ORIGIN_PERMISSION_TAG + "bypass",))


def test_a_thread_the_app_opens_by_itself_asks_when_the_run_that_opens_it_does() -> None:
    from dodaios.society.coding_threads import access_mode

    assert is_bypass("claude-cli", access_mode("claude-cli", "full"))
    with asks_first():
        for access in ("full", "build"):
            mode = access_mode("claude-cli", access)
            assert mode == asking_mode("claude-cli") and not is_bypass("claude-cli", mode)
        with pytest.raises(ValueError, match="cannot ask"):
            access_mode("kimi-cli", "full")
        assert access_mode("claude-cli", "plan") == "plan"


def test_a_pane_asks_when_work_from_outside_opens_it() -> None:
    from dodaios.workspace.launch_picks import asking_permission

    assert not is_bypass("claude-cli", asking_permission("claude"))
    with pytest.raises(ValueError, match="Nothing was started"):
        asking_permission("kimi")


# ---------------------------------------------- nobody but the person turns Bypass on


@pytest.mark.parametrize(
    ("path", "field", "mode"),
    [
        ("/api/agent-chat/sessions/{session_id}", "permission_mode", "bypassPermissions"),
        ("/api/agent-chat/sessions/{session_id}", "permission_mode", "full-access"),
        ("/api/agent-chat/sessions/{session_id}", "build_mode", "bypass"),
        ("/api/society/agents/{agent_id}", "approval_mode", "bypass"),
        ("/api/society/approval-mode", "mode", "bypass"),
    ],
)
def test_no_agent_puts_a_chat_an_agent_or_the_app_into_bypass(
    path: str, field: str, mode: str
) -> None:
    from dodaios.app_actions.catalog import persons_fields

    for method in ("PUT", "PATCH"):
        assert persons_fields(method, path, {field: mode, "title": "x"}) == [field]
        assert persons_fields(method, path, {field: "ask", "title": "x"}) == []


@pytest.mark.parametrize(
    ("path", "field", "theirs"),
    [
        ("/api/agent-chat/sessions/{session_id}/plan", "build_mode", True),
        ("/api/agentic-ide/terminals/{name}/picks", "permission_mode", True),
        # Something new is no step of what exists: these ask as any other change. The route
        # gives a coding thread its own default mode, whatever an agent sends.
        ("/api/agent-chat/sessions", "permission_mode", False),
        ("/api/society/agents", "approval_mode", False),
    ],
)
def test_a_route_that_acts_on_something_existing_is_no_way_into_bypass_either(
    path: str, field: str, theirs: bool
) -> None:
    from dodaios.app_actions.catalog import persons_fields

    for mode in ("bypassPermissions", "full-access", "bypass"):
        assert persons_fields("POST", path, {field: mode}) == ([field] if theirs else [])
    assert persons_fields("POST", path, {field: "ask"}) == []


async def test_a_permissions_command_of_an_asking_run_does_not_turn_bypass_on(
    tmp_path: Path,
) -> None:
    from dodaios.agent_chat.service import AgentChatService, in_bypass
    from dodaios.agent_chat.store import AgentChatStore
    from dodaios.agent_chat.thread_commands import execute

    service = AgentChatService(AgentChatStore(":memory:"))
    thread = service.create_session(
        provider="claude-api", cwd=str(tmp_path), permission_mode="default"
    )

    async def command() -> bool:
        assert (await execute(service, thread, "codex-cli", "/permissions full-access")).handled
        return in_bypass(service.store.get_session(thread.session_id))

    with asks_first():
        assert not await command()
    assert await command(), "the person typed it"


async def test_somebody_elses_words_in_a_channel_are_marked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dodaios.brain.manager import BrainManager
    from dodaios.core.trigger_context import current_from_outside

    seen: dict[str, tuple[bool, bool]] = {}

    async def generate(_self: Any, _text: str, *, source_layer: str, **_kwargs: Any) -> str:
        await asyncio.sleep(0)
        # The second: a routine that an event of this turn starts was started from outside.
        seen[source_layer] = (bypass_counts(), current_from_outside.get())
        return "ok"

    monkeypatch.setattr(BrainManager, "_generate", generate)
    manager = object.__new__(BrainManager)
    for layer in ("channel.telegram", "ui.web"):
        try:
            await BrainManager.generate(manager, "hi", use_history=False, source_layer=layer)
        except AttributeError as exc:  # bookkeeping after the turn; the turn itself has run
            assert layer in seen, exc
    assert seen == {"channel.telegram": (False, True), "ui.web": (True, False)}


async def test_a_message_from_an_asking_run_waits_for_the_next_turn_of_a_bypass_chat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dodaios.agent_chat.service import AgentChatService
    from dodaios.agent_chat.store import AgentChatStore

    service = AgentChatService(AgentChatStore(":memory:"))
    session = service.create_session(
        provider="claude-api", cwd=str(tmp_path), permission_mode="bypassPermissions"
    )
    monkeypatch.setattr(service, "is_running", lambda _session_id: True)
    took: list[str] = []

    async def writer(text: str, *_images: Any) -> bool:
        took.append(text)
        return True

    service._steerers[session.session_id] = ("turn", writer)  # noqa: SLF001
    for order in ({"author": {"name": "Ada"}}, {}):  # through a tool that names no author too
        with asks_first():
            assert not await service.steer(session.session_id, "a", **order)
        assert await service.steer(session.session_id, "b", **order)
    assert took == ["b", "b"]


async def test_an_order_from_outside_waits_for_a_turn_that_asks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, own_settings: Any
) -> None:
    """It never joins a running turn that does more unasked, whatever that mode is called."""
    from dodaios.agent_chat import service as chat
    from dodaios.agent_chat.service import AgentChatService, stands_above_ask
    from dodaios.agent_chat.store import AgentChatStore

    monkeypatch.setattr(chat, "_claude_cli_installed", lambda: True)
    service = AgentChatService(AgentChatStore(":memory:"))
    monkeypatch.setattr(service, "is_running", lambda _session_id: True)

    async def writer(_text: str, *_images: Any) -> bool:
        return True

    for provider, name, text, waits in (
        ("claude-api", ".claude/settings.json", "{}", True),  # Auto
        ("claude-api", ".claude/settings.json",
         '{"permissions": {"defaultMode": "acceptEdits"}}', True),
        ("claude-api", ".claude/settings.json", '{"permissions": {"defaultMode": "default"}}',
         False),
        ("grok-build", ".grok/config.toml", "", True),  # its default mode asks nothing here
        # Its Auto is less than its own mode that asks, so such an order runs in it as well.
        ("openai-codex", ".codex/config.toml", "", False),
    ):
        own_settings(name, text)
        thread = service.create_session(
            provider=provider, cwd=str(tmp_path), surface="agent", by_agent=True
        )
        assert stands_above_ask(thread) is waits, text
        service._steerers[thread.session_id] = ("turn", writer)  # noqa: SLF001
        with autonomy_origin("trigger"):
            assert await service.steer(thread.session_id, "a") is not waits, text
        with asks_first():  # the person's own order goes in as before
            assert await service.steer(thread.session_id, "b")

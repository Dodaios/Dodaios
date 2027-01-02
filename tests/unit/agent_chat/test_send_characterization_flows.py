"""Characterization of ``SendMixin.send``: what each surface composes and how a turn ends.

Companion of ``test_send_characterization``. Everything runs against the scripted rig in
``send_rig``; no runner, provider, CLI, login, browser or vault is reached.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.agent_chat import service as svc_mod
from dodaios.agent_chat.service import SessionBusy
from dodaios.agent_chat.tool_catalog import ToolChoice
from dodaios.agent_chat.turn_host_client import TurnHandedOver
from dodaios.core.tool_read_only import chat_is_read_only
from dodaios.society.delivery import IncomingMessage
from tests.unit.agent_chat.send_rig import Rig

LOGGER = "dodaios.agent_chat.service"


@pytest.fixture
def rig(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Rig]:
    made = Rig(monkeypatch, tmp_path)
    try:
        yield made
    finally:
        made.close()


def _payload(rig: Rig, sid: str, kind: str) -> dict[str, Any]:
    return [e for e in rig.stored(sid) if e["kind"] == kind][-1]["payload"]


def _choice(id_: str, *tools: str) -> ToolChoice:
    return ToolChoice(
        id=id_, label=id_, description="", category="cli", group="g", tool_names=tuple(tools)
    )


# ----------------------------------------------------------------- the lead chat


async def test_a_lead_chat_brain_turn_gets_its_stance_and_options(rig: Rig) -> None:
    session = rig.session("jarvis", provider="openai")
    sid = session.session_id
    await rig.turn(session, "hello")
    call = rig.calls[0]
    handle = call["handle"]
    assert call["kind"] == "brain" and call["prompt"] == "hello"
    assert set(call) == {"kind", "handle", "prompt", "bridge", "always_allowed"}
    assert call["bridge"] is None and call["always_allowed"] is rig.svc.always_allowed(sid)
    assert (handle.surface, handle.stance, handle.tools_disabled) == ("jarvis", "ask", False)
    assert handle.output_language == "xx" and handle.opened_by == ""
    assert rig.marks("resolve_language") == [("resolve_language", "hello", 0, "auto")]
    # The completion wrapper and the end-of-turn work of the lead chat.
    assert rig.marks("completion.new") == [("completion.new", "hello", True, "hello", True)]
    assert rig.marks("compaction") == [("compaction", sid)]
    assert rig.marks("stop_browser") == [("stop_browser", sid)]
    assert rig.marks("completion.publish") == [("completion.publish",)]
    chosen = rig.store.chat_selection()
    assert (chosen.provider, chosen.model, chosen.effort) == ("openai", "m", "high")
    assert rig.marks("note_turn_start") == [("note_turn_start", 0, {"start_seq": 0, "spill": True})]


async def test_the_lead_chat_saves_its_pick_only_for_a_message_the_person_typed(rig: Rig) -> None:
    from dodaios.agent_chat.store import ChatSelection

    session = rig.session("jarvis", provider="openai")
    seed = ChatSelection("seed", "seed-model", "low", "")
    rig.store.save_chat_selection(seed)
    await rig.turn(session, "from a routine", direct_user=False)
    assert rig.store.chat_selection() == seed
    await rig.turn(session, "hidden", control_owned=True)
    assert rig.store.chat_selection() == seed
    await rig.turn(session, "typed")
    assert rig.store.chat_selection() == ChatSelection("openai", "m", "high", "")


async def test_the_tool_scope_goes_to_the_stored_message_and_the_runner(rig: Rig) -> None:
    rig.cli_installed = False
    session = rig.session("jarvis", provider="openai")
    sid = session.session_id
    asked: list[Any] = []

    def catalog(brain: Any, *, cwd: str = "", stance: str = "ask") -> list[ToolChoice]:
        asked.append((cwd, stance))
        return [_choice("tool:a", "a1"), _choice("tool:society_browser", "browser")]

    import dodaios.agent_chat.tool_catalog as catalog_mod

    rig.mp.setattr(catalog_mod, "live_catalog", catalog)
    await rig.turn(
        session,
        "use it\n[tools: core:browser, x]",
        tool_choices=["tool:a"],
    )
    assert asked == [(rig.cwd, "ask")]
    names = [row["id"] for row in _payload(rig, sid, "user_message")["tool_choices"]]
    assert names == ["tool:a", "tool:society_browser"]
    assert [row.id for row in rig.calls[0]["tool_choices"]] == names


async def test_a_tool_scope_is_refused_outside_the_lead_chat(rig: Rig) -> None:
    session = rig.session("agent")
    with pytest.raises(ValueError, match="Tool selections are supported by the Dodaios chat"):
        await rig.svc.send(session.session_id, "hello", tool_choices=["tool:a"])
    assert rig.journal == [] and not rig.svc._preparing and rig.stored(session.session_id) == []


async def test_an_unavailable_tool_scope_is_refused_and_the_reservation_released(rig: Rig) -> None:
    rig.controls()
    session = rig.session("jarvis", provider="openai")
    rig.mp.setattr(
        "dodaios.agent_chat.tool_catalog.live_catalog", lambda *a, **k: [_choice("tool:a", "a1")]
    )
    with pytest.raises(ValueError, match="Selected tool is unavailable: tool:zzz"):
        await rig.svc.send(session.session_id, "hello", tool_choices=["tool:zzz"])
    assert rig.marks("controls.message_rejected") == [
        ("controls.message_rejected", session.session_id, "hello", 7)
    ]
    assert not rig.svc._preparing and not rig.svc._running
    assert rig.stored(session.session_id) == []


async def test_another_send_that_wins_the_seat_during_tool_discovery_makes_this_one_busy(
    rig: Rig,
) -> None:
    session = rig.session("jarvis", provider="openai")
    sid = session.session_id

    def catalog(*args: Any, **kw: Any) -> list[ToolChoice]:
        rig.svc._running[sid] = svc_mod._Running("other", asyncio.Event())
        return [_choice("tool:a", "a1")]

    rig.mp.setattr("dodaios.agent_chat.tool_catalog.live_catalog", catalog)
    with pytest.raises(SessionBusy):
        await rig.svc.send(sid, "hello", tool_choices=["tool:a"])
    assert not rig.svc._preparing
    assert rig.svc._running[sid].turn_id == "other"
    assert rig.calls == [] and rig.stored(sid) == []


async def test_a_node_request_chip_expands_for_the_turn_but_keeps_the_words(rig: Rig) -> None:
    session = rig.session("jarvis", provider="openai")
    sid = session.session_id
    await rig.turn(session, "[node: slides]\nmake a deck")
    prompt = rig.calls[0]["prompt"]
    assert prompt.startswith('The person chose "New ')
    assert prompt.endswith("Description: make a deck")
    stored = _payload(rig, sid, "user_message")
    assert stored["text"] == prompt and stored["typed"] == "[node: slides]\nmake a deck"
    await rig.turn(session, "[node: slides]\nagain", control_owned=True)
    assert rig.calls[1]["prompt"] == "[node: slides]\nagain"


async def test_thread_mentions_expand_for_a_coding_thread_off_the_loop(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.cli_installed = True
    session = rig.session("agent")
    sid = session.session_id
    seen: list[Any] = []

    def expand(store: Any, text: str, *, own_session_id: str, is_running: Any) -> str | None:
        import threading

        seen.append((store is rig.store, text, own_session_id, is_running == rig.svc.is_running))
        seen.append(threading.current_thread() is threading.main_thread())
        return "CARDS" if "link" in text else None

    monkeypatch.setattr("dodaios.agent_chat.thread_mentions.expand_thread_mentions", expand)
    await rig.turn(session, "see link")
    await rig.turn(session, "plain")
    await rig.turn(session, "see link", control_owned=True)
    assert [c["prompt"] for c in rig.calls] == ["CARDS", "plain", "see link"]
    assert seen == [(True, "see link", sid, True), False, (True, "plain", sid, True), False]
    first = [e for e in rig.stored(sid) if e["kind"] == "user_message"][0]["payload"]
    assert first == {"text": "CARDS", "typed": "see link"}


async def test_a_society_agent_gets_decisions_in_front_of_a_message_but_not_a_command(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.cli_installed = True
    session = rig.session("society", session_id="society:scout")
    monkeypatch.setattr("dodaios.society.proposals.decision_context", lambda events: "DECIDED")
    await rig.turn(session, "what next")
    await rig.turn(session, "/status", control_owned=True)
    assert [c["prompt"] for c in rig.calls] == ["DECIDED\n\nwhat next", "/status"]
    first = [e for e in rig.stored("society:scout") if e["kind"] == "user_message"][0]["payload"]
    assert first == {"text": "DECIDED\n\nwhat next", "typed": "what next"}


async def test_the_phone_style_rides_in_the_brain_context_or_the_cli_prompt(rig: Rig) -> None:
    from dodaios.agent_chat.screen_reference import away_from_screen
    from dodaios.channels.output_contract import STYLE_BLOCK

    brain = rig.session("jarvis", provider="openai")
    cli = rig.session("jarvis", provider="openai-codex")
    with away_from_screen():
        await rig.turn(brain, "hi")
        await rig.turn(cli, "hi")
    assert rig.calls[0]["prompt"] == "hi" and rig.calls[0]["handle"].channel_style == STYLE_BLOCK
    assert rig.calls[1]["prompt"] == "PRE|hi\n\n" + STYLE_BLOCK + "\n\nREPO-NOTE"
    assert rig.calls[1]["handle"].channel_style == ""
    assert _payload(rig, cli.session_id, "user_message")["typed"] == "hi"
    assert "typed" not in _payload(rig, brain.session_id, "user_message")
    await rig.turn(brain, "at the desk")
    assert rig.calls[2]["handle"].channel_style == ""


async def test_the_screen_block_joins_a_typed_lead_message_only(rig: Rig) -> None:
    rig.screen_block = "SCREEN"
    session = rig.session("jarvis", provider="openai")
    sid = session.session_id
    await rig.turn(session, "what is this", output_language="fr")
    assert rig.calls[0]["prompt"] == "what is this\n\nSCREEN"
    assert rig.marks("screen") == [("screen", "what is this", sid, "fr")]
    assert _payload(rig, sid, "user_message")["typed"] == "what is this"
    await rig.turn(session, "again", control_owned=True)
    await rig.turn(session, "again", direct_user=False)
    assert len(rig.marks("screen")) == 1


async def test_pictures_of_a_plain_chat_go_to_the_model_with_a_note(rig: Rig) -> None:
    from dodaios.agent_chat import plain_chat

    rig.cli_installed = True
    rig.images = [Path(rig.cwd) / "a.png"]
    session = rig.session("side")
    shot = {
        "name": "a.png",
        "reference": "@a.png",
        "kind": "image",
        "detail": "a cat",
        "described_by": "vision",
    }
    await rig.turn(session, "what is it", attachments=[shot])
    handle = rig.calls[0]["handle"]
    assert handle.images == (str(Path(rig.cwd) / "a.png"),)
    assert handle.tools_disabled is True and handle.plain_system == "PLAIN-SYSTEM"
    assert rig.calls[0]["prompt"].endswith("\n\n" + plain_chat.IMAGES_NOTE)
    assert rig.marks("image_paths") == [("image_paths", True, 1, {})]
    assert rig.marks("kit.plain_chat") == [("kit.plain_chat", "what is it", "Testo")]


async def test_a_coding_thread_cli_that_sees_pictures_gets_them_directly(rig: Rig) -> None:
    rig.cli_installed = True
    image = Path(rig.cwd) / "a.png"
    rig.images = [image]
    session = rig.session("agent")
    shot = {
        "name": "a.png",
        "reference": "a.png",
        "kind": "image",
        "detail": "a cat",
        "described_by": "vision",
    }
    await rig.turn(session, "look", attachments=[shot])
    handle = rig.calls[0]["handle"]
    assert handle.images == (str(image),)
    assert "Attached to this message as an image; look at it directly." in rig.calls[0]["prompt"]
    assert "a cat" not in rig.calls[0]["prompt"]
    assert rig.marks("image_paths") == [("image_paths", True, 1, {"limit": None})]
    # A runner that cannot take pictures keeps the description and asks for no files.
    other = rig.session("agent", provider="kimi")
    await rig.turn(other, "look", attachments=[shot])
    assert rig.calls[1]["handle"].images == ()
    assert "a cat" in rig.calls[1]["prompt"] and len(rig.marks("image_paths")) == 1


@pytest.mark.parametrize(
    ("how", "persons"),
    [
        ({}, True),
        # A set-aside card was answered, a delegate finished, a plugin was connected:
        # the text on show is a model's title or a teammate's assignment.
        ({"background_result": True, "display_text": "Email Bob: look after my inbox"}, False),
    ],
)
async def test_only_what_the_person_typed_is_their_message(rig: Rig, how, persons) -> None:
    from dodaios.core.protocols import current_chat_turn

    turns: list[Any] = []

    async def note(_ns: Any) -> None:
        turns.append(current_chat_turn.get())

    rig.on_run = note
    await rig.turn(rig.session("jarvis", provider="openai"), "look after my inbox", **how)
    (turn,) = turns
    assert turn.direct_user, "the turn keeps the person's standing either way"
    assert turn.persons_message is persons


async def test_a_message_that_may_only_read_says_so_to_the_next_app_process(rig: Rig) -> None:
    """The thread's own mode does not say it, and a restart knew nothing else."""
    session = rig.session("agent", provider="openai")
    stored: list[Any] = []

    async def note(ns: Any) -> None:
        ns.handle.on_remote_turn("ssh", {"runner": "claude-cli"})
        stored.append(rig.store.get_remote_turn(session.session_id, ns.handle.turn_id))

    rig.on_run = note
    await rig.turn(session, "look only", read_only=True)
    await rig.turn(session, "now build it")
    assert [run["handle"].stance for run in rig.calls] == ["plan", ""]
    assert [row["state"].get("stance") for row in stored] == ["plan", None]


async def test_an_agent_on_another_computer_gets_the_description_of_a_picture(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its computer stands in the roster: Codex there got this computer's file path."""
    rig.cli_installed = True
    rig.images = [Path(rig.cwd) / "a.png"]
    session = rig.session("society", provider="openai-codex", session_id="society:scout")
    rig.bound = lambda n: session

    async def elsewhere(_session: Any) -> tuple[str, str]:
        return "pc", "scout"

    monkeypatch.setattr("dodaios.society.remote.placement_for_session", elsewhere)
    shot = {
        "name": "a.png",
        "reference": "a.png",
        "kind": "image",
        "detail": "a cat",
        "described_by": "vision",
    }
    await rig.turn(session, "look", attachments=[shot])
    assert rig.calls[0]["handle"].images == ()
    assert "a cat" in rig.calls[0]["prompt"]


async def test_the_lead_chat_registers_pictures_and_keeps_their_references(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dodaios.agent_chat import attachments as chat_attachments

    seen: list[Any] = []

    def context(cwd: str, attached: list[Any], *, session_id: str) -> str:
        seen.append((cwd, len(attached), session_id))
        return "HANDOFF"

    monkeypatch.setattr(chat_attachments, "handoff_context", context)
    session = rig.session("jarvis", provider="openai")
    sid = session.session_id
    shot = {
        "name": "a.png",
        "reference": "@a.png",
        "kind": "image",
        "detail": "a cat",
        "described_by": "vision",
    }
    await rig.turn(session, "what is it", attachments=[shot])
    assert seen == [(rig.cwd, 1, sid)]
    assert rig.calls[0]["prompt"].endswith("\n\nHANDOFF")
    stored = _payload(rig, sid, "user_message")
    assert stored["visual_references"] == ["@a.png"] and stored["text"] == rig.calls[0]["prompt"]
    assert rig.marks("refresh_handoffs") == [("refresh_handoffs", sid)]
    order = [e[0] for e in rig.journal if e[0] in {"refresh_handoffs", "screen", "read_only"}]
    assert order[0] == "refresh_handoffs"


# ----------------------------------------------------------------- the CLI seat of the lead


async def test_the_lead_cli_turn_gets_the_contract_the_notes_and_the_identity(rig: Rig) -> None:
    rig.cli_installed = True
    session = rig.session("jarvis")
    await rig.turn(session, "hello")
    call = rig.calls[0]
    assert call["kind"] == "cli" and call["runner"] == "claude-cli"
    assert call["prompt"] == "PRE|hello\n\nREPO-NOTE"
    assert call["identity"] is True and call["bridge"] is None
    assert rig.marks("lead_prepare") == [("lead_prepare", "hello", True)]
    assert call["handle"].output_language == "xx"
    assert rig.marks("resolve_language") == [("resolve_language", "hello", 0, "auto")]


async def test_a_background_result_skips_the_contract_and_the_language_comes_from_history(
    rig: Rig,
) -> None:
    rig.cli_installed = True
    session = rig.session("jarvis")
    await rig.turn(session, "RESULT TEXT", background_result=True)
    assert rig.marks("lead_prepare") == []
    assert rig.marks("resolve_language") == [("resolve_language", "", 0, "auto")]
    assert rig.calls[0]["prompt"] == "RESULT TEXT\n\nREPO-NOTE"
    assert rig.marks("trace")[0][2:4] == ("chat", True)


async def test_an_explicit_reply_language_is_not_resolved_again(rig: Rig) -> None:
    session = rig.session("jarvis", provider="openai")
    await rig.turn(session, "hallo", output_language="de")
    assert rig.marks("resolve_language") == []
    assert rig.calls[0]["handle"].output_language == "de"


async def test_no_lead_contract_for_a_routine_or_a_goal_or_a_control_runner(rig: Rig) -> None:
    session = rig.session("jarvis", provider="openai")
    await rig.turn(session, "a", direct_user=False)
    await rig.turn(session, "b", native_goal=True)
    assert rig.marks("resolve_language") == [] and rig.marks("completion.new") == []
    assert [c["handle"].goal_turn for c in rig.calls] == [False, True]

    async def control(handle: Any, text: str) -> str:
        rig.mark("control_runner", text, handle.turn_id)
        return "ctl-vendor"

    await rig.turn(session, "c", control_runner=control)
    assert rig.marks("control_runner")[0][1] == "c" and len(rig.calls) == 2
    assert rig.store.get_session(session.session_id).vendor_session == "ctl-vendor"
    assert rig.marks("completion.new") == []


async def test_a_side_thread_runs_with_the_lead_contract_only_when_it_speaks_as_the_lead(
    rig: Rig,
) -> None:
    session = rig.session("jarvis", provider="openai")
    rig.speaks_lead = False
    await rig.turn(session, "hi")
    assert rig.marks("resolve_language") == [] and rig.marks("completion.new") == []


# ----------------------------------------------------------------- the control layer


async def test_the_controls_see_the_reservation_and_the_end_of_a_lead_turn(rig: Rig) -> None:
    ctrl = rig.controls()
    session = rig.session("jarvis", provider="openai")
    sid = session.session_id
    turn_id = await rig.turn(session, " hello ")
    assert rig.marks("controls.user_message") == [
        ("controls.user_message", sid, " hello ", [sid], [])
    ]
    assert rig.marks("controls.turn_completed") == [
        ("controls.turn_completed", sid, True, "hello", True, False)
    ]
    assert rig.last_turn == turn_id and ctrl.revision == 7
    kinds = [e[0] for e in rig.journal]
    assert kinds.index("controls.user_message") < kinds.index("run")
    assert kinds.index("run") < kinds.index("controls.turn_completed")


async def test_a_refused_message_closes_its_control_status_and_frees_the_reservation(
    rig: Rig,
) -> None:
    rig.controls()
    session = rig.session("jarvis", provider="openai")
    sid = session.session_id
    with pytest.raises(ValueError, match="empty message"):
        await rig.svc.send(sid, "   ")
    assert rig.journal == [
        ("seat", "openai"),
        ("controls.user_message", sid, "   ", [sid], []),
        ("controls.message_rejected", sid, "   ", 7),
    ]
    assert not rig.svc._preparing and not rig.svc._running


async def test_a_control_status_that_cannot_close_is_logged_and_the_error_still_surfaces(
    rig: Rig, caplog: pytest.LogCaptureFixture
) -> None:
    ctrl = rig.controls()
    ctrl.reject_error = RuntimeError("status store down")
    session = rig.session("jarvis", provider="openai")
    with caplog.at_level(logging.ERROR, logger=LOGGER), pytest.raises(ValueError, match="empty"):
        await rig.svc.send(session.session_id, " ")
    assert [r.getMessage() for r in caplog.records] == [
        f"chat control status could not close rejected message in {session.session_id}"
    ]
    assert not rig.svc._preparing


@pytest.mark.parametrize("error", [RuntimeError("down"), asyncio.CancelledError()])
async def test_a_control_layer_that_fails_before_the_reservation_is_held_releases_it(
    rig: Rig, error: BaseException
) -> None:
    ctrl = rig.controls()

    async def fail() -> None:
        raise error

    ctrl.on_user_message = fail
    session = rig.session("jarvis", provider="openai")
    with pytest.raises(type(error)):
        await rig.svc.send(session.session_id, "hello")
    assert not rig.svc._preparing and not rig.svc._running
    assert rig.marks("controls.message_rejected") == []
    assert rig.stored(session.session_id) == []


async def test_a_message_steers_an_active_goal_when_the_old_turn_pauses(rig: Rig) -> None:
    ctrl = rig.controls()
    ctrl.goal = SimpleNamespace(status="active")
    rig.hold = asyncio.Event()
    session = rig.session("jarvis", provider="openai")
    sid = session.session_id
    first = await rig.svc.send(sid, "work on it")
    old = rig.svc._running[sid]

    async def pause() -> None:
        # user_message pauses the old turn: its seat is free before the new one is prepared.
        old.task.cancel()
        await asyncio.gather(old.task, return_exceptions=True)
        rig.svc._running.pop(sid, None)

    ctrl.on_user_message = pause
    rig.hold = None
    second = await rig.svc.send(sid, "change course")
    await rig.svc._running[sid].task
    assert first != second
    assert [c["prompt"] for c in rig.calls][-1] == "change course"


async def test_a_running_lead_chat_without_an_active_goal_stays_busy(rig: Rig) -> None:
    ctrl = rig.controls()
    rig.hold = asyncio.Event()
    session = rig.session("jarvis", provider="openai")
    sid = session.session_id
    await rig.svc.send(sid, "first")
    for goal in (None, SimpleNamespace(status="paused")):
        ctrl.goal = goal
        with pytest.raises(SessionBusy):
            await rig.svc.send(sid, "second")
    assert rig.marks("controls.user_message") == [
        ("controls.user_message", sid, "first", [sid], [])
    ]
    # An active goal does not help a message that is not the person's own.
    ctrl.goal = SimpleNamespace(status="active")
    with pytest.raises(SessionBusy):
        await rig.svc.send(sid, "second", direct_user=False)
    rig.hold.set()
    await rig.svc._running[sid].task


async def test_an_active_goal_whose_turn_did_not_pause_still_refuses_at_the_seat(rig: Rig) -> None:
    ctrl = rig.controls()
    ctrl.goal = SimpleNamespace(status="active")
    rig.hold = asyncio.Event()
    session = rig.session("jarvis", provider="openai")
    sid = session.session_id
    await rig.svc.send(sid, "first")
    with pytest.raises(SessionBusy):
        await rig.svc.send(sid, "second")
    assert rig.marks("controls.message_rejected") == [
        ("controls.message_rejected", sid, "second", 7)
    ]
    assert list(rig.svc._running) == [sid] and not rig.svc._preparing
    rig.hold.set()
    await rig.svc._running[sid].task


# ----------------------------------------------------------------- permissions


async def test_read_only_turns_run_in_plan_stance_and_the_flag_is_set_before_the_history(
    rig: Rig,
) -> None:
    rig.cli_installed = True
    session = rig.session("jarvis")
    sid = session.session_id
    seen: list[bool] = []

    async def observe(run: Any) -> None:
        seen.append(chat_is_read_only(sid))

    rig.on_run = observe
    await rig.turn(session, "look only", read_only=True)
    handle = rig.calls[0]["handle"]
    assert handle.session.permission_mode == "plan" and handle.stance == "plan"
    assert seen == [True]
    tags = [e[0] for e in rig.journal]
    assert tags.index("read_only") < tags.index("note_turn_start")
    assert rig.journal[tags.index("read_only")] == ("read_only", sid, True)
    assert ("read_only", sid, False) in rig.journal and not chat_is_read_only(sid)
    assert rig.store.get_session(sid).permission_mode == "ask"
    # Only a lead or society chat applies the mode to the session it sends with.
    agent = rig.session("agent", provider="openai-codex")
    await rig.turn(agent, "look only", read_only=True)
    assert rig.calls[1]["handle"].session.permission_mode == "plan"


async def test_a_runner_that_cannot_enforce_read_only_is_refused_before_anything_is_stored(
    rig: Rig,
) -> None:
    rig.controls()
    session = rig.session("jarvis", provider="kimi")
    sid = session.session_id
    with pytest.raises(ValueError, match="cannot enforce read-only mode"):
        await rig.svc.send(sid, "hello", read_only=True)
    assert rig.journal == [
        ("seat", "kimi"),
        ("controls.user_message", sid, "hello", [sid], []),
        ("controls.message_rejected", sid, "hello", 7),
    ]
    plan = rig.session("jarvis", provider="kimi", permission_mode="plan")
    with pytest.raises(ValueError, match="cannot enforce read-only mode"):
        await rig.svc.send(plan.session_id, "hello")
    assert rig.stored(sid) == [] and not rig.svc._preparing


async def test_a_society_roster_change_during_preparation_is_rechecked_for_read_only(
    rig: Rig,
) -> None:
    session = rig.session("society", provider="openai", session_id="society:scout")
    sid = session.session_id
    rig.cli_installed = True
    rig.controls()
    rig.bound = lambda n: (
        session if n == 1 else replace(session, provider="kimi", permission_mode="plan")
    )
    with pytest.raises(ValueError, match="cannot enforce read-only mode"):
        await rig.svc.send(sid, "hello")
    assert [m[0] for m in rig.journal if m[0] in {"bind"}] == ["bind", "bind"]
    assert not rig.svc._preparing and rig.stored(sid) == []
    # The caller's read-only choice is kept across the rebind.
    rig.bound = lambda n: session
    await rig.turn(session, "again", read_only=True, routine_run=True)
    assert rig.calls[0]["handle"].session.permission_mode == "plan"
    assert rig.marks("bind")[-2:] == [("bind", sid, True), ("bind", sid, True)]


async def test_the_read_only_flag_is_restored_from_the_stored_session_when_the_turn_ends(
    rig: Rig,
) -> None:
    rig.cli_installed = True
    session = rig.session("agent", permission_mode="plan")
    sid = session.session_id
    await rig.turn(session, "plan it")
    assert chat_is_read_only(sid) is True
    rig.store.update_session(sid, permission_mode="ask")
    await rig.turn(session, "now do it")
    assert chat_is_read_only(sid) is False
    assert [m for m in rig.journal if m[0] == "read_only"] == [
        ("read_only", sid, True),
        ("read_only", sid, True),
        ("read_only", sid, False),
        ("read_only", sid, False),
    ]


async def test_the_surface_decides_whether_the_stance_reaches_the_runner(rig: Rig) -> None:
    rig.cli_installed = True
    for surface, expected in (("agent", ""), ("jarvis", "ask"), ("side", "")):
        session = rig.session(surface, provider="openai-codex")
        await rig.turn(session, "hi")
        assert rig.calls[-1]["handle"].stance == expected


# ----------------------------------------------------------------- society


async def test_a_society_agent_turn_checks_its_environment_and_uses_its_history_start(
    rig: Rig,
) -> None:
    rig.history_start = 2
    session = rig.session("society", provider="openai", session_id="society:scout")
    sid = session.session_id
    for n in range(4):
        rig.store.append_event(sid, svc_mod.make_event("assistant_text", {"text": f"t{n}"}))
    await rig.turn(session, "hello", routine_run=True, direct_user=False)
    assert rig.marks("environment") == [("environment", sid)]
    assert rig.marks("bind") == [("bind", sid, True), ("bind", sid, True)]
    assert [e["kind"] for e in rig.calls[0]["handle"].history] == ["assistant_text"] * 2
    assert rig.marks("note_turn_start") == [
        ("note_turn_start", 2, {"start_seq": 2, "spill": False})
    ]
    assert rig.marks("trace")[0][2:4] == ("routine", False)
    assert rig.marks("completion.new") == [("completion.new", "hello", False, "hello", False)]


@pytest.mark.parametrize(
    ("environment", "provider", "runs", "error"),
    [
        (None, "openai", True, None),
        (None, "claude-api", False, "Agent execution environment is unavailable"),
        ("sandbox", "openai", True, None),
        ("sandbox", "claude-api", False, "The sandbox requires a Dodaios API or local model"),
        ("local", "claude-api", True, None),
    ],
)
async def test_the_society_sandbox_never_hands_a_turn_to_a_native_runner(
    rig: Rig, environment: str | None, provider: str, runs: bool, error: str | None
) -> None:
    rig.cli_installed = True
    rig.environment = environment
    session = rig.session("society", provider=provider, session_id="society:scout")
    await rig.turn(session, "hello")
    assert bool(rig.calls) is runs
    finished = _payload(rig, "society:scout", "turn_finished")
    if error is None:
        assert finished["status"] == "done"
    else:
        assert finished["status"] == "error" and finished["error"].startswith(
            f"ValueError: {error}"
        )


async def test_a_society_chat_whose_agent_already_runs_elsewhere_is_busy(rig: Rig) -> None:
    rig.cli_installed = True
    rig.hold = asyncio.Event()
    first = rig.session("society", provider="openai", session_id="society:scout")
    second = rig.session("society", provider="openai", session_id="society:scout:with:jarvis")
    rig.owners = {first.session_id: "scout", second.session_id: "scout"}
    await rig.svc.send(first.session_id, "one")
    with pytest.raises(SessionBusy):
        await rig.svc.send(second.session_id, "two")
    assert not rig.svc._preparing and list(rig.svc._running) == [first.session_id]
    rig.hold.set()
    await rig.svc._running[first.session_id].task


async def test_a_society_chat_is_busy_when_the_owner_starts_elsewhere_during_preparation(
    rig: Rig,
) -> None:
    first = rig.session("society", provider="openai", session_id="society:scout")
    second = rig.session("society", provider="openai", session_id="society:scout:with:jarvis")
    rig.owners = {first.session_id: "scout", second.session_id: "scout"}

    async def other_starts(session_id: str) -> Any:
        rig.svc._running[first.session_id] = svc_mod._Running("other", asyncio.Event())
        return rig.store.get_session(session_id)

    rig.mp.setattr(
        "dodaios.society.chat_binding.bind_society_session", lambda s, sid, **k: other_starts(sid)
    )
    with pytest.raises(SessionBusy):
        await rig.svc.send(second.session_id, "two")
    assert not rig.svc._preparing


# ----------------------------------------------------------------- incoming messages


def _incoming(**kw: Any) -> IncomingMessage:
    base = {
        "message_id": "m1",
        "sender_id": "x",
        "sender_name": "X",
        "sender_kind": "agent",
        "text": "hi",
        "prompt": "hi",
        "trace_id": "tr1",
    }
    return IncomingMessage(**{**base, **kw})


async def test_an_internal_message_is_received_then_marked_delivered_with_its_turn(
    rig: Rig,
) -> None:
    rig.cli_installed = True
    session = rig.session("society", provider="claude-api", session_id="society:scout")
    sid = session.session_id
    turn_id = await rig.turn(session, "hi", incoming=_incoming(), direct_user=False)
    assert rig.kinds(sid)[:3] == ["agent_message", "agent_message_status", "turn_started"]
    status = _payload(rig, sid, "agent_message_status")
    assert status == {"message_id": "m1", "status": "delivered", "turn_id": turn_id, "error": ""}
    assert "user_message" not in rig.kinds(sid)
    assert rig.marks("trace")[0][2:4] == ("agent", False)
    assert rig.marks("trace")[0][6] == "m1"
    assert rig.marks("controls.user_message") == []


async def test_a_message_already_delivered_returns_its_turn_without_starting_another(
    rig: Rig,
) -> None:
    ctrl = rig.controls()
    session = rig.session("society", provider="claude-api", session_id="society:scout")
    sid = session.session_id
    done = _incoming(status="delivered", turn_id="t-9").model_dump()
    rig.store.append_event(sid, svc_mod.make_event("agent_message", done))
    assert await rig.svc.send(sid, "hi", incoming=_incoming()) == "t-9"
    assert rig.calls == [] and not rig.svc._preparing and not rig.svc._running
    assert ctrl.revision == 7 and rig.marks("controls.user_message") == []
    assert rig.kinds(sid) == []  # the pre-stored receipt was written without the listener


async def test_a_message_that_already_failed_is_not_run_again(rig: Rig) -> None:
    session = rig.session("society", provider="claude-api", session_id="society:scout")
    sid = session.session_id
    failed = _incoming(status="failed", error="no").model_dump()
    rig.store.append_event(sid, svc_mod.make_event("agent_message", failed))
    with pytest.raises(ValueError, match="already failed"):
        await rig.svc.send(sid, "hi", incoming=_incoming())
    assert rig.calls == [] and not rig.svc._preparing


# ----------------------------------------------------------------- how a turn ends


async def test_a_crashing_runner_ends_the_turn_with_an_error_and_full_cleanup(
    rig: Rig, caplog: pytest.LogCaptureFixture
) -> None:
    ctrl = rig.controls()
    rig.cli_installed = True
    rig.run_error = RuntimeError("boom")
    session = rig.session("agent")
    sid = session.session_id
    with caplog.at_level(logging.INFO, logger=LOGGER):
        await rig.turn(session, "go")
    finished = _payload(rig, sid, "turn_finished")
    assert finished["status"] == "error" and finished["error"] == "RuntimeError: boom"
    assert [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR] == [
        f"agent chat turn {rig.last_turn} crashed"
    ]
    tags = [e[0] for e in rig.journal if e[0] != "event"]
    assert tags[-3:] == ["kit.turn_completed", "open_turn_prompts", "controls.turn_completed"]
    assert ctrl and not rig.svc._running and not rig.svc._preparing


async def test_a_cancelled_turn_task_publishes_cancelled_and_reraises(
    rig: Rig, caplog: pytest.LogCaptureFixture
) -> None:
    rig.cli_installed = True
    rig.hold = asyncio.Event()
    session = rig.session("agent")
    sid = session.session_id
    await rig.svc.send(sid, "go")
    run = rig.svc._running[sid]
    await asyncio.sleep(0.01)
    with caplog.at_level(logging.INFO, logger=LOGGER):
        run.task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run.task
    finished = _payload(rig, sid, "turn_finished")
    assert finished["status"] == "cancelled" and finished["error"] is None
    assert finished["usage"] == {} and isinstance(finished["duration_ms"], int)
    assert any("task was cancelled (stop flag NOT set)" in r.getMessage() for r in caplog.records)
    assert not rig.svc._running
    assert [m[0] for m in rig.journal if m[0] in {"kit.turn_completed", "open_turn_prompts"}] == [
        "kit.turn_completed",
        "open_turn_prompts",
    ]


async def test_a_cancelled_lead_turn_reports_the_completion_usage_and_cost(rig: Rig) -> None:
    rig.completion_cost = 0.25
    rig.hold = asyncio.Event()
    session = rig.session("jarvis", provider="openai")
    sid = session.session_id
    await rig.svc.send(sid, "go")
    run = rig.svc._running[sid]
    await asyncio.sleep(0.01)
    run.cancel.set()
    run.task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await run.task
    finished = _payload(rig, sid, "turn_finished")
    assert finished["status"] == "cancelled"
    assert finished["usage"] == {"input_tokens": 3} and finished["cost_usd"] == 0.25


async def test_a_detached_turn_stays_open_and_skips_the_end_of_turn_work(rig: Rig) -> None:
    ctrl = rig.controls()
    rig.cli_installed = True
    rig.hold = asyncio.Event()
    session = rig.session("agent")
    sid = session.session_id
    await rig.svc.send(sid, "go")
    run = rig.svc._running[sid]
    await asyncio.sleep(0.01)
    run.detached = True
    run.task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await run.task
    assert "turn_finished" not in " ".join(rig.kinds(sid))
    assert [m[0] for m in rig.journal if m[0] in {"kit.turn_completed", "open_turn_prompts"}] == []
    assert ctrl and len(rig.marks("controls.turn_completed")) == 1


async def test_a_turn_handed_to_another_process_is_left_open(
    rig: Rig, caplog: pytest.LogCaptureFixture
) -> None:
    rig.cli_installed = True
    rig.run_error = TurnHandedOver()
    session = rig.session("jarvis")
    sid = session.session_id
    seen: list[bool] = []

    async def peek(run: Any) -> None:
        seen.append(rig.svc._running[sid].detached)

    rig.on_run = peek
    with caplog.at_level(logging.INFO, logger=LOGGER):
        await rig.turn(session, "go")
    assert seen == [False]
    assert "turn_finished" not in " ".join(rig.kinds(sid))
    assert any("handed over to another app process" in r.getMessage() for r in caplog.records)
    assert rig.marks("compaction") == [] and rig.marks("kit.turn_completed") == []
    assert rig.marks("stop_browser") == [("stop_browser", sid)]


async def test_the_end_of_turn_work_runs_in_its_order_and_each_hook_failure_is_contained(
    rig: Rig, caplog: pytest.LogCaptureFixture
) -> None:
    rig.controls()
    rig.cli_installed = True
    rig.kit_done_error = RuntimeError("hook down")
    session = rig.session("agent")
    sid = session.session_id

    async def approval(run: Any) -> None:
        fut = asyncio.get_running_loop().create_future()
        rig.svc._approvals["ap1"] = fut
        rig.svc._approval_session["ap1"] = sid
        rig.fut = fut

    async def failing_prompts(session_id: str, turn_id: str, runner: str) -> None:
        raise RuntimeError("card down")

    rig.on_run = approval
    rig.mp.setattr(rig.svc, "_open_turn_prompts", failing_prompts)
    with caplog.at_level(logging.ERROR, logger=LOGGER):
        await rig.turn(session, "go")
    assert rig.fut.result() == "cancel" and "ap1" not in rig.svc._approvals
    assert "ap1" not in rig.svc._approval_session
    messages = [r.getMessage() for r in caplog.records]
    assert messages == [
        f"chat completion hook failed for {rig.last_turn}",
        f"agent chat: end-of-turn card failed for {rig.last_turn}",
    ]
    assert len(rig.marks("controls.turn_completed")) == 1


async def test_a_failing_completion_report_of_the_controls_ends_the_task_with_that_error(
    rig: Rig,
) -> None:
    ctrl = rig.controls()
    ctrl.completed_error = RuntimeError("controls down")
    rig.cli_installed = True
    session = rig.session("agent")
    sid = session.session_id
    await rig.svc.send(sid, "go")
    run = rig.svc._running[sid]
    with pytest.raises(RuntimeError, match="controls down"):
        await run.task
    assert not rig.svc._running and _payload(rig, sid, "turn_finished")["status"] == "done"


async def test_the_runner_streams_its_events_to_subscribers_as_they_are_emitted(rig: Rig) -> None:
    rig.cli_installed = True
    session = rig.session("agent")
    sid = session.session_id
    queue = rig.svc.subscribe(sid)
    seen: list[str] = []

    async def stream(run: Any) -> None:
        await run.handle.emit(
            svc_mod.make_event("text_delta", {"turn_id": run.handle.turn_id, "text": "a"})
        )
        seen.append(queue.get_nowait()["kind"] if not queue.empty() else "")
        while not queue.empty():
            seen.append(queue.get_nowait()["kind"])
        await run.handle.emit(
            svc_mod.make_event("assistant_text", {"turn_id": run.handle.turn_id, "text": "a"})
        )
        seen.append(queue.get_nowait()["kind"])

    rig.on_run = stream
    await rig.turn(session, "go")
    assert seen[0] == "user_message"  # the earlier events were queued before the runner started
    assert seen[-2:] == ["text_delta", "assistant_text"]


async def test_the_handle_callbacks_reach_the_service_with_the_ids_of_this_turn(rig: Rig) -> None:
    rig.cli_installed = True
    session = rig.session("agent")
    sid = session.session_id
    asked: list[Any] = []

    async def ask(
        session_id: str, turn_id: str, call_id: str, name: str, args: Any, summary: str
    ) -> str:
        asked.append((session_id, turn_id, call_id, name, args, summary))
        return "allow"

    rig.mp.setattr(rig.svc, "_ask", ask)

    async def use(run: Any) -> None:
        handle = run.handle
        assert await handle.request_approval("c1", "Write", {"a": 1}, "sum") == "allow"
        writer = object()
        handle.on_steer(writer)
        run.rig.mark("steerer", rig.svc._steerers.get(sid) == (handle.turn_id, writer))
        handle.on_steer(None)
        run.rig.mark("steerer", sid in rig.svc._steerers)

    rig.on_run = use
    await rig.turn(session, "go")
    assert asked == [(sid, rig.last_turn, "c1", "Write", {"a": 1}, "sum")]
    assert rig.marks("steerer") == [("steerer", True), ("steerer", False)]


async def test_a_second_turn_continues_when_the_completion_asks_for_one(rig: Rig) -> None:
    rig.next_prompts = ["please fix", None]
    session = rig.session("jarvis", provider="openai")
    sid = session.session_id
    await rig.turn(session, "first", output_language="en")
    assert [c["prompt"] for c in rig.calls] == ["first", "please fix"]
    second = rig.calls[1]["handle"]
    assert second.continuation is True and second.images == ()
    assert [e["kind"] for e in second.history][-1] == "turn_finished"
    assert rig.calls[0]["handle"].continuation is False
    tags = [
        m[0] for m in rig.journal if m[0] in {"run", "completion.next_prompt", "completion.publish"}
    ]
    assert tags == [
        "run",
        "completion.next_prompt",
        "run",
        "completion.next_prompt",
        "completion.publish",
    ]
    assert rig.store.get_session(sid) is not None


async def test_the_delegate_wait_wraps_only_a_turn_the_person_started_on_the_lead_chats(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    used: list[tuple[Any, str]] = []

    async def wait(service: Any, handle: Any, prompt: str, attempt: Any) -> None:
        used.append((service is rig.svc, prompt))
        await attempt(handle, prompt)

    monkeypatch.setattr("dodaios.agent_chat.delegation_wait.run_with_delegates", wait)
    lead = rig.session("jarvis", provider="openai")
    agent = rig.session("agent", provider="openai-codex")
    await rig.turn(lead, "a")
    await rig.turn(lead, "b", direct_user=False)
    await rig.turn(lead, "c", native_goal=True)
    await rig.turn(agent, "d")
    assert used == [(True, "a")]
    assert [c["prompt"] for c in rig.calls] == ["a", "b", "c", "d"]


async def test_a_background_note_and_selection_briefing_follow_the_prompt_of_a_cli_turn(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.cli_installed = True
    session = rig.session("jarvis")
    monkeypatch.setattr("dodaios.agent_chat.side_threads.is_side_thread", lambda svc, sid: True)
    monkeypatch.setattr("dodaios.agent_chat.side_threads.context_note", lambda svc, sid: "SIDE")
    monkeypatch.setattr("dodaios.agent_chat.side_threads.running_note", lambda svc, sid: "RUNNING")
    monkeypatch.setattr(rig.svc.parked_work, "context_note", lambda sid: "PARKED", raising=False)
    await rig.turn(session, "hello")
    assert rig.calls[0]["prompt"] == "PRE|hello\n\nPARKED\n\nSIDE\n\nRUNNING"


async def test_the_conversation_id_of_a_cli_turn_is_kept_only_when_it_changed(rig: Rig) -> None:
    rig.cli_installed = True
    session = rig.session("agent")
    sid = session.session_id
    calls: list[str] = []
    real = rig.store.keep_vendor_session
    rig.mp.setattr(rig.store, "keep_vendor_session", lambda s, v: (calls.append(v), real(s, v))[1])
    await rig.turn(session, "one")
    assert calls == ["vendor-1"] and rig.store.get_session(sid).vendor_session == "vendor-1"
    await rig.turn(session, "two")
    assert calls == ["vendor-1"]
    rig.vendor = None
    await rig.turn(session, "three")
    assert calls == ["vendor-1"]

"""Characterization of ``SendMixin.send``, branch by branch.

These tests pin what one ``send`` does today: which seat and runner it picks, what the runner
is given, the order of stored events, state changes, hooks and runner start, and how every
failure or cancellation is rolled back. They were written against the single long ``send``
and must pass unchanged on the phase methods that replace it.

Nothing real runs: the rig in ``send_rig`` replaces every runner, the seat probe, the surface
kits and the other collaborators of ``send`` with scripted fakes that write one journal.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.agent_chat import service as svc_mod
from dodaios.agent_chat.service import NoSuchSession, SessionBusy
from tests.unit.agent_chat.send_rig import Rig


@pytest.fixture
def rig(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Rig]:
    made = Rig(monkeypatch, tmp_path)
    try:
        yield made
    finally:
        made.close()


def _event_tail(rig: Rig, sid: str, kind: str) -> dict[str, Any]:
    return [e for e in rig.stored(sid) if e["kind"] == kind][-1]["payload"]


# ----------------------------------------------------------------- order and shape


async def test_a_coding_thread_turn_on_a_cli_seat_runs_in_this_order(rig: Rig) -> None:
    rig.cli_installed = True
    session = rig.session("agent")
    turn_id = await rig.turn(session, "  fix the bug  ")
    sid = session.session_id
    assert rig.journal[:5] == [
        ("read_only", sid, False),
        ("note_turn_start", 0, {"start_seq": 0, "spill": False}),
        ("event", sid, "user_message"),
        ("event", sid, "turn_started"),
        (
            "trace",
            sid,
            "chat",
            True,
            "fix the bug",
            {"provider": "claude-api", "model": "m", "runner": ""},
            "",
        ),
    ]
    assert rig.journal[5:] == [
        ("run", "cli", "claude-cli", "-", "running"),
        ("event", sid, "turn_finished:done"),
        ("read_only", sid, False),
        ("kit.turn_completed", "agent", True, ["user_message", "turn_started", "turn_finished"]),
        ("open_turn_prompts", sid, "claude-cli"),
    ]
    started = _event_tail(rig, sid, "turn_started")
    assert started == {
        "turn_id": turn_id,
        "provider": "claude-api",
        "model": "m",
        "effort": "high",
        "runner": "claude-cli",
        "surface": "agent",
        "cwd": session.cwd,
        "permission_mode": "ask",
    }
    assert _event_tail(rig, sid, "user_message") == {"text": "fix the bug"}
    assert not rig.svc._running and not rig.svc._preparing
    assert rig.store.get_session(sid).vendor_session == "vendor-1"


async def test_the_runner_gets_the_prompt_the_options_and_the_history(rig: Rig) -> None:
    rig.cli_installed = True
    session = rig.session("agent")
    sid = session.session_id
    rig.store.append_event(sid, svc_mod.make_event("assistant_text", {"text": "earlier"}))
    await rig.turn(session, "next", author={"agent_id": "a1", "name": "Ann"})
    call = rig.calls[0]
    handle = call["handle"]
    assert call["kind"] == "cli" and call["runner"] == "claude-cli"
    assert call["prompt"] == "next"
    assert call["identity"] is False and call["bridge"] is None
    assert call["always_allowed"] is rig.svc.always_allowed(sid)
    assert handle.session.session_id == sid
    assert [e["kind"] for e in handle.history] == ["assistant_text"]
    assert handle.surface == "agent" and handle.stance == ""
    assert handle.tools_disabled is False and handle.plain_system == ""
    assert handle.images == () and handle.assistant_name == "Testo"
    assert handle.output_language == "de" and handle.channel_style == ""
    assert rig.marks("person_language") == [
        ("person_language", sid, {"agent_id": "a1", "name": "Ann"})
    ]
    assert handle.goal_turn is False and handle.control_service is rig.svc
    assert handle.cancel.is_set() is False and handle.continuation is False
    assert _event_tail(rig, sid, "user_message")["author"] == {"agent_id": "a1", "name": "Ann"}


async def test_an_empty_message_is_refused_and_leaves_nothing_behind(rig: Rig) -> None:
    session = rig.session("agent")
    for text in ("", "   \n\t "):
        with pytest.raises(ValueError, match="empty message"):
            await rig.svc.send(session.session_id, text)
    assert rig.journal == []
    assert rig.stored(session.session_id) == []
    assert not rig.svc._running and not rig.svc._preparing


async def test_a_message_with_only_an_attachment_is_a_complete_message(rig: Rig) -> None:
    rig.cli_installed = True
    session = rig.session("agent")
    attachment = {
        "name": "notes.txt",
        "reference": "@notes.txt",
        "kind": "text",
        "detail": "the body",
        "described_by": "extraction",
    }
    await rig.turn(session, "  ", attachments=[attachment])
    prompt = rig.calls[0]["prompt"]
    assert prompt.startswith("Files the user attached to this message are below.")
    assert '<attachment name="notes.txt" kind="text" reference="@notes.txt">' in prompt
    stored = _event_tail(rig, session.session_id, "user_message")
    assert stored["text"] == prompt
    assert stored["typed"] == ""
    assert stored["attachments"] == [
        {"name": "notes.txt", "kind": "text", "described_by": "extraction", "note": ""}
    ]


async def test_a_very_long_message_reaches_the_runner_and_the_store_unchanged(rig: Rig) -> None:
    rig.cli_installed = True
    session = rig.session("agent")
    text = ("long line " * 30_000).strip()
    await rig.turn(session, text)
    assert rig.calls[0]["prompt"] == text
    assert _event_tail(rig, session.session_id, "user_message")["text"] == text


async def test_display_text_is_kept_as_what_the_person_typed(rig: Rig) -> None:
    rig.cli_installed = True
    session = rig.session("agent")
    await rig.turn(session, "do it", display_text="shown words")
    sid = session.session_id
    assert rig.calls[0]["prompt"] == "do it"
    assert _event_tail(rig, sid, "user_message") == {"text": "do it", "typed": "shown words"}
    assert rig.marks("trace")[0][4] == "shown words"


async def test_origin_and_author_markers_ride_on_the_stored_message(rig: Rig) -> None:
    rig.cli_installed = True
    session = rig.session("agent")
    await rig.turn(session, "from a routine", direct_user=False, control_owned=True)
    sid = session.session_id
    assert _event_tail(rig, sid, "user_message")["origin"] == "control"
    assert rig.marks("trace")[0][2:4] == ("system", False)
    await rig.turn(session, "from a result", background_result=True)
    last = _event_tail(rig, sid, "user_message")
    assert last["origin"] == svc_mod.BACKGROUND_ORIGIN


async def test_the_turn_origin_names_who_caused_the_turn(rig: Rig) -> None:
    rig.cli_installed = True
    session = rig.session("agent")
    await rig.turn(session, "routine", routine_run=True)
    await rig.turn(session, "typed")
    await rig.turn(session, "result", background_result=True, direct_user=False)
    assert [m[2:4] for m in rig.marks("trace")] == [
        ("routine", True),
        ("chat", True),
        ("chat", False),
    ]


# ----------------------------------------------------------------- sessions


async def test_a_missing_session_raises_before_anything_happens(rig: Rig) -> None:
    with pytest.raises(NoSuchSession):
        await rig.svc.send("nobody", "hello")
    assert rig.journal == []
    assert not rig.svc._preparing and not rig.svc._running


async def test_a_running_session_refuses_a_second_message(rig: Rig) -> None:
    rig.cli_installed = True
    rig.hold = asyncio.Event()
    session = rig.session("agent")
    sid = session.session_id
    await rig.svc.send(sid, "first")
    with pytest.raises(SessionBusy):
        await rig.svc.send(sid, "second")
    assert rig.kinds(sid) == ["user_message", "turn_started"]
    rig.hold.set()
    await rig.svc._running[sid].task


async def test_two_sends_at_the_same_time_start_exactly_one_turn(rig: Rig) -> None:
    rig.cli_installed = True
    rig.hold = asyncio.Event()
    session = rig.session("agent")
    sid = session.session_id
    results = await asyncio.gather(
        rig.svc.send(sid, "one"), rig.svc.send(sid, "two"), return_exceptions=True
    )
    started = [r for r in results if isinstance(r, str)]
    refused = [r for r in results if isinstance(r, SessionBusy)]
    assert len(started) == 1 and len(refused) == 1
    assert rig.kinds(sid) == ["user_message", "turn_started"]
    rig.hold.set()
    await rig.svc._running[sid].task
    assert len(rig.calls) == 1


async def test_sends_to_different_sessions_run_side_by_side(rig: Rig) -> None:
    rig.cli_installed = True
    rig.hold = asyncio.Event()
    first, second = rig.session("agent"), rig.session("agent")
    t1, t2 = await asyncio.gather(
        rig.svc.send(first.session_id, "a"), rig.svc.send(second.session_id, "b")
    )
    assert t1 != t2
    assert set(rig.svc._running) == {first.session_id, second.session_id}
    assert rig.svc._running[first.session_id] is not rig.svc._running[second.session_id]
    rig.hold.set()
    await asyncio.gather(*(rig.svc._running[s].task for s in (first.session_id, second.session_id)))
    by_session = {c["handle"].session.session_id: c["prompt"] for c in rig.calls}
    assert by_session == {first.session_id: "a", second.session_id: "b"}
    assert not rig.svc._running


async def test_a_finished_turn_that_only_cleans_up_makes_the_next_send_wait(rig: Rig) -> None:
    rig.cli_installed = True
    session = rig.session("agent")
    sid = session.session_id
    gate = asyncio.Event()

    async def linger() -> None:
        await gate.wait()

    run = svc_mod._Running("old", asyncio.Event())
    run.finished = True
    run.task = asyncio.create_task(linger())
    rig.svc._running[sid] = run
    sender = asyncio.create_task(rig.svc.send(sid, "after"))
    await asyncio.sleep(0.05)
    assert not sender.done() and sid not in rig.svc._preparing
    gate.set()
    await run.task
    rig.svc._running.pop(sid)
    assert await sender
    assert [c["prompt"] for c in rig.calls] == ["after"]


async def test_a_session_preparing_another_turn_is_busy(rig: Rig) -> None:
    session = rig.session("agent")
    sid = session.session_id
    rig.svc._preparing[sid] = svc_mod._Running("other", asyncio.Event())
    with pytest.raises(SessionBusy):
        await rig.svc.send(sid, "hello")
    assert rig.journal == []
    assert list(rig.svc._preparing) == [sid] and rig.svc._preparing[sid].turn_id == "other"


# ----------------------------------------------------------------- slash commands


async def test_clear_on_a_coding_thread_clears_and_starts_no_turn(rig: Rig) -> None:
    session = rig.session("agent")
    sid = session.session_id
    result = await rig.svc.send(sid, "/clear")
    assert result == ""
    assert rig.kinds(sid) == ["thread_clear", "session_updated"] or "session_updated" in rig.kinds(
        sid
    )
    assert rig.calls == [] and not rig.svc._running


async def test_a_thread_command_that_finishes_locally_starts_no_turn(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.cli_installed = True
    session = rig.session("agent")
    seen: list[Any] = []

    async def execute(service: Any, sess: Any, runner: str, text: str, attachments: Any) -> Any:
        seen.append((runner, text, attachments))
        return SimpleNamespace(handled=True, prompt=None, display_text=None)

    monkeypatch.setattr("dodaios.agent_chat.thread_commands.handles", lambda *a, **k: True)
    monkeypatch.setattr("dodaios.agent_chat.thread_commands.execute", execute)
    assert await rig.svc.send(session.session_id, "/model sonnet") == ""
    assert seen == [("claude-cli", "/model sonnet", None)]
    assert rig.journal == []


async def test_a_thread_command_may_rewrite_the_prompt_for_a_normal_turn(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.cli_installed = True
    session = rig.session("agent")

    async def execute(service: Any, sess: Any, runner: str, text: str, attachments: Any) -> Any:
        return SimpleNamespace(handled=True, prompt="REWRITTEN", display_text="/review")

    monkeypatch.setattr("dodaios.agent_chat.thread_commands.handles", lambda *a, **k: True)
    monkeypatch.setattr("dodaios.agent_chat.thread_commands.execute", execute)
    await rig.turn(session, "/review")
    assert rig.calls[0]["prompt"] == "REWRITTEN"
    assert _event_tail(rig, session.session_id, "user_message") == {
        "text": "REWRITTEN",
        "typed": "/review",
    }


async def test_a_command_the_thread_does_not_own_is_a_plain_message(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.cli_installed = True
    session = rig.session("agent")
    asked: list[str] = []

    async def execute(*args: Any) -> Any:
        asked.append("execute")
        return SimpleNamespace(handled=False, prompt=None, display_text=None)

    monkeypatch.setattr("dodaios.agent_chat.thread_commands.handles", lambda *a, **k: True)
    monkeypatch.setattr("dodaios.agent_chat.thread_commands.execute", execute)
    await rig.turn(session, "/unknown thing")
    assert asked == ["execute"] and rig.calls[0]["prompt"] == "/unknown thing"


async def test_commands_are_not_parsed_for_control_owned_or_authored_messages(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.cli_installed = True
    session = rig.session("agent")

    async def execute(*args: Any) -> Any:
        raise AssertionError("must not run")

    monkeypatch.setattr("dodaios.agent_chat.thread_commands.handles", lambda *a, **k: True)
    monkeypatch.setattr("dodaios.agent_chat.thread_commands.execute", execute)
    await rig.turn(session, "/model x", control_owned=True)
    await rig.turn(session, "/model y", author={"agent_id": "a", "name": "A"})
    await rig.turn(session, "/model z", background_result=True)
    assert [c["prompt"] for c in rig.calls] == ["/model x", "/model y", "/model z"]


@pytest.mark.parametrize("surface", ["jarvis", "society"])
async def test_a_control_command_typed_into_a_lead_chat_is_refused(rig: Rig, surface: str) -> None:
    from dodaios.agent_chat.control_types import COMMANDS

    name = COMMANDS[0]["name"]
    session = rig.session(surface, session_id="society:scout" if surface == "society" else None)
    with pytest.raises(ValueError, match="Use the chat command endpoint"):
        await rig.svc.send(session.session_id, f"/{name} now")
    assert rig.kinds() == [] and not rig.svc._preparing
    # Not a command word, or a message of another kind: it goes through.
    rig.cli_installed = True
    await rig.turn(session, f"/{name}x now")
    await rig.turn(session, f"/{name} again", control_owned=True)
    assert len(rig.calls) == 2


# ----------------------------------------------------------------- seat and runner


@pytest.mark.parametrize(
    ("provider", "account", "installed", "seat", "runner", "kind", "reseated"),
    [
        ("claude-api", "", True, None, "claude-cli", "cli", None),
        ("claude-api", "", False, None, "brain", "brain", None),
        ("claude-api", "api-key", True, None, "brain", "brain", None),
        ("claude-api", "subscription", True, None, "claude-cli", "cli", None),
        ("claude-api", "", False, ("claude-api", "claude-cli"), "claude-cli", "cli", None),
        ("openai", "", True, ("openai-codex", "codex-cli"), "codex-cli", "cli", "openai-codex"),
        ("openai", "", True, None, "brain", "brain", None),
        ("openai-codex", "", False, None, "codex-cli", "cli", None),
        ("nobody-knows", "", True, None, "unknown", None, None),
    ],
)
async def test_the_seat_and_runner_follow_the_saved_choice(
    rig: Rig,
    provider: str,
    account: str,
    installed: bool,
    seat: Any,
    runner: str,
    kind: str | None,
    reseated: str | None,
) -> None:
    rig.cli_installed = installed
    rig.seat = seat
    session = rig.session("jarvis", provider=provider, account_id=account, vendor_session="old")
    await rig.turn(session, "hello", output_language="en")
    sid = session.session_id
    assert rig.marks("seat") == [("seat", provider)]
    assert _event_tail(rig, sid, "turn_started")["runner"] == runner
    stored = rig.store.get_session(sid)
    if reseated is not None:
        assert stored.provider == reseated
        assert stored.model == "m"
    else:
        assert stored.provider == provider
    if kind is None:
        # Nothing answers: an error ends the turn and no runner (paid or not) starts.
        assert rig.calls == []
        assert _event_tail(rig, sid, "turn_finished")["status"] == "error"
        assert "No runner for provider" in _event_tail(rig, sid, "turn_finished")["error"]
    else:
        assert [c["kind"] for c in rig.calls] == [kind]
        handle = rig.calls[0]["handle"]
        assert handle.session.provider == (reseated or provider)
    # The chat's saved pick is rewritten with the session as it was sent, never a default.
    assert rig.store.chat_selection().provider == (reseated or provider)


@pytest.mark.parametrize("surface", ["agent", "society", "side"])
async def test_only_the_lead_chat_probes_the_subscription_seat(rig: Rig, surface: str) -> None:
    rig.cli_installed = True
    rig.seat = ("openai-codex", "codex-cli")
    session = rig.session(surface, session_id="society:scout" if surface == "society" else None)
    await rig.turn(session, "hello", direct_user=surface != "society")
    assert rig.marks("seat") == []
    assert rig.store.get_session(session.session_id).provider == "claude-api"


async def test_a_seat_that_moves_the_chat_resets_its_conversation_and_keeps_the_model(
    rig: Rig,
) -> None:
    rig.seat = ("openai-codex", "codex-cli")
    session = rig.session("jarvis", provider="openai", vendor_session="resume-me")
    await rig.turn(session, "hello")
    stored = rig.store.get_session(session.session_id)
    assert (stored.provider, stored.model) == ("openai-codex", "m")
    assert not stored.vendor_session or stored.vendor_session == "vendor-1"
    handle = rig.calls[0]["handle"]
    assert handle.session.vendor_session is None
    # The conversation id the CLI reports is written to the reseated session.
    handle.on_conversation("seen-later")
    assert rig.store.get_session(session.session_id).vendor_session == "seen-later"


async def test_a_runner_choice_never_falls_back_to_a_paid_api_by_itself(rig: Rig) -> None:
    # A subscription CLI row with no CLI installed still answers on its own CLI runner.
    rig.cli_installed = False
    session = rig.session("agent", provider="openai-codex")
    await rig.turn(session, "hello")
    assert [c["kind"] for c in rig.calls] == ["cli"] and rig.calls[0]["runner"] == "codex-cli"
    # An unknown provider ends in an error, with no runner of any kind.
    other = rig.session("agent", provider="nobody-knows")
    await rig.turn(other, "hello")
    assert [c["kind"] for c in rig.calls] == ["cli"]
    assert _event_tail(rig, other.session_id, "turn_finished")["status"] == "error"

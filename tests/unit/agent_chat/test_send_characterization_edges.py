"""Characterization of ``SendMixin.send``: the late refusals and the rarer branches.

Companion of ``test_send_characterization`` and ``test_send_characterization_flows``; the same
scripted rig, no runner, provider, CLI, login, browser or vault is reached.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from dodaios.agent_chat import service as svc_mod
from dodaios.agent_chat.service import SessionBusy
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


def _other_run() -> Any:
    return svc_mod._Running("other", asyncio.Event())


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


async def test_a_seat_taken_during_preparation_makes_the_send_busy_at_the_hand_over(
    rig: Rig,
) -> None:
    ctrl = rig.controls()
    session = rig.session("jarvis", provider="openai", session_id="chat-1")

    async def rival() -> None:
        rig.svc._running["chat-1"] = _other_run()

    ctrl.on_user_message = rival
    with pytest.raises(SessionBusy):
        await rig.svc.send("chat-1", "hello")
    assert rig.svc._running["chat-1"].turn_id == "other" and not rig.svc._preparing
    assert rig.marks("controls.message_rejected") == [
        ("controls.message_rejected", "chat-1", "hello", 7)
    ]
    assert rig.stored(session.session_id) == [] and rig.calls == []


async def test_a_reservation_replaced_during_preparation_is_not_ours_to_release(rig: Rig) -> None:
    ctrl = rig.controls()
    rig.session("jarvis", provider="openai", session_id="chat-1")
    rival = _other_run()

    async def replace_reservation() -> None:
        rig.svc._preparing["chat-1"] = rival

    ctrl.on_user_message = replace_reservation
    with pytest.raises(SessionBusy):
        await rig.svc.send("chat-1", "hello")
    assert rig.svc._preparing["chat-1"] is rival
    assert not rig.svc._running and rig.calls == []


async def test_a_stop_flag_set_during_preparation_cancels_the_send(rig: Rig) -> None:
    ctrl = rig.controls()
    rig.session("jarvis", provider="openai", session_id="chat-1")

    async def stop() -> None:
        rig.svc._preparing["chat-1"].cancel.set()

    ctrl.on_user_message = stop
    with pytest.raises(asyncio.CancelledError):
        await rig.svc.send("chat-1", "hello")
    assert not rig.svc._preparing and not rig.svc._running
    assert rig.marks("controls.message_rejected") == [
        ("controls.message_rejected", "chat-1", "hello", 7)
    ]
    assert rig.stored("chat-1") == []


async def test_a_reservation_that_appears_while_a_finishing_turn_is_awaited_makes_it_busy(
    rig: Rig,
) -> None:
    rig.session("agent", session_id="chat-1")

    async def finishing(session_id: str) -> None:
        rig.svc._preparing[session_id] = _other_run()

    rig.mp.setattr(rig.svc, "_await_finishing", finishing)
    with pytest.raises(SessionBusy):
        await rig.svc.send("chat-1", "hello")
    assert rig.svc._preparing["chat-1"].turn_id == "other" and rig.journal == []


async def test_a_society_agent_that_starts_elsewhere_late_makes_this_chat_busy(rig: Rig) -> None:
    first = rig.session("society", provider="openai", session_id="society:scout")
    second = rig.session("society", provider="openai", session_id="society:scout:with:jarvis")
    rig.owners = {first.session_id: "scout", second.session_id: "scout"}

    def late(n: int) -> Any:
        if n == 2:
            rig.svc._running[first.session_id] = _other_run()
        return rig.store.get_session(second.session_id)

    rig.bound = late
    with pytest.raises(SessionBusy):
        await rig.svc.send(second.session_id, "two")
    assert rig.binds == 2 and not rig.svc._preparing
    assert rig.stored(second.session_id) == [] and rig.calls == []


async def test_a_failed_start_tells_the_controls_and_survives_their_failure(
    rig: Rig, caplog: pytest.LogCaptureFixture
) -> None:
    ctrl = rig.controls()
    session = rig.session("jarvis", provider="openai", session_id="chat-1")
    rig.fail["note_turn_start"] = RuntimeError("boom")
    with pytest.raises(RuntimeError, match="boom"):
        await rig.svc.send(session.session_id, " hello ", display_text="shown", read_only=True)
    assert rig.marks("controls.turn_completed") == [
        ("controls.turn_completed", "chat-1", False, "shown", True, True)
    ]
    assert not rig.svc._running and not rig.svc._preparing
    ctrl.completed_error = RuntimeError("controls down")
    rig.mark("again")
    with caplog.at_level(logging.ERROR, logger=LOGGER), pytest.raises(RuntimeError, match="boom"):
        await rig.svc.send(session.session_id, "hello")
    assert [r.getMessage() for r in caplog.records][-1].startswith(
        "chat completion hook failed for aborted start "
    )


async def test_a_second_stop_during_the_close_of_a_failed_start_still_frees_the_seat(
    rig: Rig,
) -> None:
    rig.cli_installed = True
    rig.session("agent", session_id="chat-1")
    rig.hook_emit("turn_started", "emit_started")
    rig.hook_emit("turn_finished", "emit_finished")
    rig.fail["emit_started"] = RuntimeError("boom")
    rig.fail["emit_finished"] = asyncio.CancelledError()
    with pytest.raises(RuntimeError, match="boom"):
        await rig.svc.send("chat-1", "hello")
    assert not rig.svc._preparing and not rig.svc._running
    assert rig.kinds("chat-1") == ["user_message"]


async def test_a_message_from_the_person_through_the_internal_path_is_a_root_turn(
    rig: Rig,
) -> None:
    rig.cli_installed = True
    session = rig.session("society", provider="claude-api", session_id="society:scout")
    await rig.turn(session, "hi", incoming=_incoming(sender_kind="user"), direct_user=False)
    assert rig.marks("trace")[0][2:4] == ("system", False)
    assert rig.marks("trace")[0][6] == ""


async def test_a_plain_chat_on_an_api_row_runs_the_api_runner(rig: Rig) -> None:
    session = rig.session("side", provider="openai", session_id="chat-1")
    await rig.turn(session, "hello")
    assert [c["kind"] for c in rig.calls] == ["api"]
    assert rig.calls[0]["handle"].plain_system == "PLAIN-SYSTEM"
    rig.mp.setattr(svc_mod, "supports_api_runner", lambda provider: False)
    await rig.turn(session, "again")
    assert [c["kind"] for c in rig.calls] == ["api"]
    assert (
        "No runner for provider 'openai'"
        in [e for e in rig.stored("chat-1") if e["kind"] == "turn_finished"][-1]["payload"]["error"]
    )


async def test_a_control_runner_that_names_no_conversation_keeps_the_stored_one(rig: Rig) -> None:
    session = rig.session("agent", session_id="chat-1", vendor_session="keep-me")

    async def control(handle: Any, text: str) -> str | None:
        return None

    await rig.turn(session, "hello", control_runner=control)
    assert rig.store.get_session("chat-1").vendor_session == "keep-me"
    assert rig.calls == []


async def test_a_side_thread_reads_the_language_of_its_parent_conversation(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.cli_installed = True
    parent = rig.session("jarvis", session_id="chat-parent")
    for n in range(3):
        rig.store.append_event(parent.session_id, svc_mod.make_event("assistant_text", {"n": n}))
    session = rig.session("jarvis", session_id="chat-side")
    monkeypatch.setattr(
        "dodaios.agent_chat.side_threads.parent_of",
        lambda svc, sid: "chat-parent" if sid == "chat-side" else "",
    )
    await rig.turn(session, "hello")
    assert rig.marks("resolve_language") == [("resolve_language", "hello", 3, "auto")]


async def test_a_completion_that_always_asks_for_more_stops_at_the_cap(rig: Rig) -> None:
    session = rig.session("jarvis", provider="openai", session_id="chat-1")
    rig.next_prompts = [f"again {n}" for n in range(50)]
    await rig.turn(session, "first", output_language="en")
    assert len(rig.calls) == svc_mod.MAX_ASKS_PER_TURN + 2
    assert rig.marks("completion.publish") == [("completion.publish",)]


async def test_a_replaced_session_object_is_what_the_runner_and_the_hooks_read(rig: Rig) -> None:
    # The seat probe re-seats the session; the handle, the stored start event and the end of
    # the turn all see the new provider, never the stored old one.
    rig.seat = ("openai-codex", "codex-cli")
    session = rig.session("jarvis", provider="openai", session_id="chat-1")
    await rig.turn(session, "hello")
    handle = rig.calls[0]["handle"]
    started = [e for e in rig.stored("chat-1") if e["kind"] == "turn_started"][0]["payload"]
    assert handle.session.provider == "openai-codex" == started["provider"]

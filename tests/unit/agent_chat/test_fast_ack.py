"""Unit tests for fast confirmation messages in Dodaios Chat."""

from __future__ import annotations

import asyncio

import pytest

from dodaios.agent_chat.fast_ack import (
    FastAckGuard,
    compose_fast_ack_line,
    should_fast_ack,
)
from dodaios.agent_chat.side_threads import _outcome


def test_should_fast_ack_skips_trivial_and_slash_commands() -> None:
    assert not should_fast_ack("")
    assert not should_fast_ack("   ")
    assert not should_fast_ack("/clear")
    assert not should_fast_ack("ok")
    assert not should_fast_ack("Thanks!")
    assert not should_fast_ack("Hi")
    assert should_fast_ack("Tell all interrupted agents to continue working.")
    assert should_fast_ack("Check my calendar for tomorrow morning.")


@pytest.mark.asyncio
async def test_fast_ack_emits_after_delay_when_turn_is_quiet() -> None:
    emitted: list[str] = []

    async def _emit(line: str) -> None:
        emitted.append(line)

    guard = FastAckGuard(
        text="Please check the interrupted agents.",
        language="de",
        emit_ack=_emit,
        delay_s=0.02,
    )
    guard.start()
    await asyncio.sleep(0.08)
    await guard.close()

    assert len(emitted) == 1
    assert emitted[0].strip()
    assert guard.emitted is True


@pytest.mark.asyncio
async def test_fast_ack_suppressed_when_assistant_replies_before_delay() -> None:
    emitted: list[str] = []

    async def _emit(line: str) -> None:
        emitted.append(line)

    guard = FastAckGuard(
        text="Check the status of the running job.",
        language="en",
        emit_ack=_emit,
        delay_s=0.15,
    )
    guard.start()
    await asyncio.sleep(0.02)
    guard.on_event({"kind": "assistant_text", "payload": {"text": "Already done."}})
    await asyncio.sleep(0.2)
    await guard.close()

    assert emitted == []
    assert guard.emitted is False


@pytest.mark.asyncio
async def test_fast_ack_suppressed_on_cancel_event() -> None:
    emitted: list[str] = []
    cancel = asyncio.Event()

    async def _emit(line: str) -> None:
        emitted.append(line)

    guard = FastAckGuard(
        text="Search for flights tomorrow.",
        language="en",
        emit_ack=_emit,
        cancel_event=cancel,
        delay_s=0.05,
    )
    guard.start()
    cancel.set()
    await asyncio.sleep(0.1)
    await guard.close()

    assert emitted == []


@pytest.mark.asyncio
async def test_compose_fast_ack_line_respects_locale() -> None:
    de_line = await compose_fast_ack_line("Check the workspace status.", language="de", brain=None)
    en_line = await compose_fast_ack_line("Check the workspace status.", language="en", brain=None)
    assert de_line
    assert en_line
    assert de_line != en_line


def test_side_thread_outcome_keeps_fast_ack_in_messages_but_not_final_answer() -> None:
    events = [
        {
            "kind": "assistant_text",
            "ts_ms": 1000,
            "payload": {"text": "On it, taking a look right now.", "fast_ack": True},
        },
        {
            "kind": "assistant_text",
            "ts_ms": 5000,
            "payload": {"text": "All five agents are running again."},
        },
        {
            "kind": "turn_finished",
            "ts_ms": 5100,
            "payload": {"status": "done"},
        },
    ]
    status, answer, error, messages, times = _outcome(events)
    assert status == "done"
    assert error == ""
    assert answer == "All five agents are running again."
    assert messages == ["On it, taking a look right now.", "All five agents are running again."]
    assert times == [1000, 5000]

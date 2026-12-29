""""What's this?" in the lead conversation resolves against the screen."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest

from dodaios.agent_chat import screen_reference
from dodaios.agent_chat.screen_reference import (
    away_from_screen,
    refers_to_screen,
    screen_context_block,
)
from dodaios.screen_context.turn import TurnScreenContext


@pytest.mark.parametrize(
    "text",
    [
        "what's this?",
        "What is that?",
        "turn this mail into a calendar event and a task, and draft the reply",
        "summarize this",
        "translate that for me",
        "reply to this message politely",
        "keep a page that tracks the parcels in this list",
        "was ist das?",  # i18n-allow: German input sample
        "fass das mal zusammen",  # i18n-allow: German input sample
        "mach aus dieser Mail einen Termin",  # i18n-allow: German input sample
        "übersetz das",  # i18n-allow: German input sample
        "resume esto",
        "convierte este correo en un evento",  # i18n-allow: Spanish input sample
        "o que é isto?",  # i18n-allow: Portuguese input sample
        "summarize this email from Anna",
        "read this out loud please",
        "explain this like I am five",
        "explain that error",
        "translate this sentence",
        "übersetz das ins Englische",  # i18n-allow: German input sample
        "traduce esto al alemán",  # i18n-allow: Spanish input sample
        # Any thing after "this", also one no list holds.
        "rewrite this more politely",
        "rewrite this shorter",
        "reply to this saying no",
        "check this before I send it",
        "answer this question",
        "explain this warning",
        "explain this letter",
        "check this contract",
        "copy this address",
        "check these numbers",
        "convert this price to euros",
        "erklär mir diese Grafik",  # i18n-allow: German input sample
        "prüf diesen Vertrag",  # i18n-allow: German input sample
        "beantworte diese Mail höflich",  # i18n-allow: German input sample
        "erklär mir das hier",  # i18n-allow: German input sample
        "forward this email to bob.smith@example.com",
        "is this right?",
        "explain this chart: why does it drop?",
        "what does that page say?",
        "copy the text from that window",
        "was ist das denn?",  # i18n-allow: German input sample
        "reply to this mail: I cannot make it",
        # The window by its name, without "this".
        "what's in the current window?",
        "summarize the current page",
        "What's on the current tab?",
        "what does the open document say?",
        "explain the active window",
        "What's in that window?",
        "What does that dialog say?",
        "Fass das offene Dokument zusammen",  # i18n-allow: German input sample
        "was steht auf der aktuellen Seite?",  # i18n-allow: German input sample
        "was steht in dem Fenster?",  # i18n-allow: German input sample
        "¿Qué dice esa página?",
        "resume la ventana actual",  # i18n-allow: Spanish input sample
        "O que diz essa página?",  # i18n-allow: Portuguese input sample
        "traduz o documento aberto",  # i18n-allow: Portuguese input sample
    ],
)
def test_deictic_messages_point_at_the_screen(text: str) -> None:
    assert refers_to_screen(text)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "how are you?",
        "add milk to my shopping list",
        "this is great, thanks",
        "that was a good idea",
        "remind me tomorrow at 9",
        "click this button",
        "what's the weather in Berlin?",
        "this " * 80,
        # Verb and pronoun, but the thing is in the message or in the last answer.
        "remember that my sister is called Ana",
        "check that the tests pass",
        "check that tests pass",
        "check that npm is installed",
        "check this week",
        "translate this: good morning everyone",
        "read this article https://example.com/a",
        "explain that in more detail",
        "erkläre das nochmal",  # i18n-allow: German input sample
        "übersetz das: guten Morgen",  # i18n-allow: German input sample
        "explica eso otra vez",  # i18n-allow: Spanish input sample
        "explica isso de novo",  # i18n-allow: Portuguese input sample
        "remember that",
        "remember this",
        "note that",
        "save that for later",
        "merk dir das",  # i18n-allow: German input sample
        "guarda eso",  # i18n-allow: Spanish input sample
        # "that" is the last answer, or anything; "turn this off" is no look either.
        "turn that off",
        "turn this off",
        "turn this music down to 20",
        "check that out",
        "copy that",
        "forward that to Bob",
        "answer that with yes",
        "why is that?",
        "what does that mean?",
        "can you check?",
        "read that file",
        "add a line to that page",
        "check that file exists",
        "check this one more time",
        "summarize this chat",
        "beantworte das bitte auf Deutsch",  # i18n-allow: German input sample
        "stimmt das?",  # i18n-allow: German input sample
        # The thing is in the message.
        "convert this amount to euros: 50 USD",
        "summarize these files: a.txt, b.txt",
        "check this file src/app.py",
        "translate this\nGuten Morgen zusammen",  # i18n-allow: German input sample
        # The words say which one, wherever it is.
        "check that email from Bob",
        "explain this function to me please",
        "explain this concept",
        "erkläre das Konzept der Vererbung",  # i18n-allow: German input sample
        "lee ese correo de Ana",  # i18n-allow: Spanish input sample
        "erkläre diese Funktion",  # i18n-allow: German input sample
        "erkläre das Wetter",  # i18n-allow: German input sample
        # "current" and "open" of something else.
        "what's the current status of the build?",
        "list the open issues",
        "close the current tab",
        "wie ist das aktuelle Wetter?",  # i18n-allow: German input sample
        "das Fenster ist offen",  # i18n-allow: German input sample
        "¿cuál es la hora actual?",  # i18n-allow: Spanish input sample
        "añade una línea a esa página",  # i18n-allow: Spanish input sample
    ],
)
def test_ordinary_messages_do_not(text: str) -> None:
    assert not refers_to_screen(text)


@pytest.fixture
def captured(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    calls: list[dict] = []

    async def fake_turn(utterance, **kwargs):
        calls.append({"utterance": utterance, **kwargs})
        return TurnScreenContext(
            status="captured",
            image=b"\x89PNG\r\n\x1a\nfake",
            mime="image/png",
            note="<SCREEN_EVIDENCE>Mail from Anna</SCREEN_EVIDENCE>",
        )

    monkeypatch.setattr("dodaios.screen_context.turn.screen_context_for_turn", fake_turn)
    monkeypatch.setattr(screen_reference, "_switch_on", lambda: True)
    return calls


async def test_a_deictic_turn_carries_one_capture(tmp_path: Path, captured) -> None:
    block = await screen_context_block(
        "turn this mail into an event", session_id="lead-1", cwd=str(tmp_path), locale="en"
    )
    assert len(captured) == 1 and captured[0]["force"] is True
    assert captured[0]["allow_pending_appshot"] is False
    assert "Screen Context is on" in block
    assert "<SCREEN_EVIDENCE>Mail from Anna</SCREEN_EVIDENCE>" in block
    assert "saved in this chat's folder as" in block
    saved = await asyncio.to_thread(lambda: list(tmp_path.rglob("*.png")))
    assert len(saved) == 1
    if os.name == "posix":
        assert saved[0].stat().st_mode & 0o077 == 0, "nobody else on the computer reads it"


async def test_nothing_is_captured_without_a_deictic(tmp_path: Path, captured) -> None:
    assert await screen_context_block("hello there", session_id="s", cwd=str(tmp_path)) == ""
    assert captured == []


async def test_the_switch_off_means_no_look(
    tmp_path: Path, captured, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(screen_reference, "_switch_on", lambda: False)
    assert await screen_context_block("what's this?", session_id="s", cwd=str(tmp_path)) == ""
    assert captured == []


async def test_a_message_from_away_never_looks(tmp_path: Path, captured) -> None:
    with away_from_screen():
        block = await screen_context_block("what's this?", session_id="s", cwd=str(tmp_path))
    assert block == "" and captured == []


async def test_a_privacy_refusal_is_said_and_a_failure_is_quiet(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(screen_reference, "_switch_on", lambda: True)

    async def refused(utterance, **kwargs):
        return TurnScreenContext(status="refused", message="That window is on the denylist.")

    monkeypatch.setattr("dodaios.screen_context.turn.screen_context_for_turn", refused)
    block = await screen_context_block("what's this?", session_id="s", cwd=str(tmp_path))
    assert "denylist" in block

    async def broken(utterance, **kwargs):
        raise RuntimeError("no display")

    monkeypatch.setattr("dodaios.screen_context.turn.screen_context_for_turn", broken)
    assert await screen_context_block("what's this?", session_id="s", cwd=str(tmp_path)) == ""

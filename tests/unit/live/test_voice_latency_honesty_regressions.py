"""Regression tests for voice latency, TUI permission deadlocks, and honesty guards."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from dodaios.brain.action_honesty import has_unbacked_action_claim
from dodaios.core.events import RealtimeSessionReady, VoiceSessionStarted
from dodaios.live.antigravity_handoff import (
    _DISMISS,
    _follow,
    _is_duplicate_paragraph,
    _Screen,
)
from dodaios.sessions.recorder import SessionRecorder
from dodaios.sessions.store import SessionStore
from dodaios.speech.google_call_captions import CallCaptions
from dodaios.speech.google_call_standby import Standby
from dodaios.speech.google_voice_tools import _DIRECT, _RULES, GoogleVoiceTools


def test_screen_filters_tui_permission_prompt_from_exchange() -> None:
    screen = _Screen()
    screen.active = True
    chunk = (
        "Started voice chat\r\n"
        "> What is the status?\r\n"
        "  All quiet.\r\n"
        "> 1. Yes, allow access\r\n"
        "  2. Yes, and always allow non-workspace access\r\n"
        "  3. No, deny access\r\n"
        "  ↑/↓ Navigate · ctrl+r Review\r\n"
    )
    screen.reply(chunk)
    asyncio.run(screen.output("tid-1", chunk))
    said, answer = screen.exchange()
    assert "allow access" not in said.lower()
    assert "deny access" not in answer.lower()
    assert "ctrl+r review" not in answer.lower()
    assert said == "What is the status?"
    assert answer == "All quiet."
    assert screen.permission_prompt is True


def test_follow_auto_dismisses_unexpected_permission_prompt() -> None:
    async def _run() -> list[tuple[str, str]]:
        screen = _Screen()
        screen.active = True
        screen.permission_prompt = True
        writes: list[tuple[str, str]] = []

        class _FakeManager:
            def write(self, tid: str, data: str) -> bool:
                writes.append((tid, data))
                screen.finished.set()
                return True

        await _follow(
            screen,
            None,
            None,
            None,
            manager=_FakeManager(),  # type: ignore[arg-type]
            tid="tid-perm",
        )
        return writes

    writes = asyncio.run(_run())
    assert writes == [("tid-perm", _DISMISS)]


def test_is_duplicate_paragraph_deduplicates_paraphrased_echo() -> None:
    first = (
        "There are no urgent issues, terminal T2 in the Personal Jarvis workspace "
        "is waiting for input because the weekly limit was reached."
    )
    second = (
        "There are no urgent issues, but terminal T2 in the Personal Jarvis workspace "
        "is waiting for input because your weekly limit was reached."
    )
    assert _is_duplicate_paragraph(first, second) is True
    assert _is_duplicate_paragraph(first, "The music has started.") is False


def test_google_voice_tools_denies_builtin_filesystem_and_shell_tools(tmp_path: Path) -> None:
    tools = GoogleVoiceTools(cfg=SimpleNamespace(), call_id="c1", language="de", bridge=None)
    tools.url = "http://127.0.0.1:9999/mcp"
    options: dict[str, object] = {}
    tools.configure(tmp_path, options)
    deny = set(options["permissions"]["deny"])  # type: ignore[index]
    for required in (
        "command(*)",
        "run_command(*)",
        "write_file(*)",
        "edit_file(*)",
        "read_file(*)",
        "list_dir(*)",
        "grep_search(*)",
        "find_by_name(*)",
    ):
        assert required in deny
    assert "Never confirm, promise or imply" in _DIRECT
    assert "STRICT HONESTY & EXECUTION RULE" in _RULES


def test_call_captions_fallback_turns_preserve_nonzero_ended_ns() -> None:
    async def _publish(_event: object) -> None:
        return None

    async def _run() -> tuple[object, ...]:
        captions = CallCaptions(_publish, "call-1")
        await captions.show("", "Hallo", "Alles klar.")
        return captions.fallback_turns()

    turns = asyncio.run(_run())
    assert len(turns) == 1
    turn = turns[0]
    assert turn.started_ns > 0
    assert turn.ended_ns >= turn.started_ns


@pytest.mark.parametrize(
    "utterance",
    [
        "Um die Prüfung fortzusetzen, übermittle ich jetzt die nötige Freigabe.",  # i18n-allow: DE
        "Ich richte die Statusanzeige für deinen Call ein.",  # i18n-allow: DE
        "Ich mache mich sofort an die Arbeit.",  # i18n-allow: DE
        "Ich kümmere mich darum.",  # i18n-allow: DE
        "Ich habe den Agent weitergeführt.",  # i18n-allow: DE
        "I'm submitting the approval now.",
        "I have continued the agent.",
    ],
)
def test_action_honesty_catches_premature_confirmations(utterance: str) -> None:
    assert has_unbacked_action_claim(utterance) is True


def test_session_recorder_updates_language_on_realtime_ready(tmp_path: Path) -> None:
    store = SessionStore(tmp_path / "sessions.db")
    store.open()
    recorder = SessionRecorder(store=store)
    recorder._on_session_started(
        VoiceSessionStarted(session_id="sess-lang", language="en", wake_keyword="chat_resume")
    )
    recorder._on_realtime_ready(
        RealtimeSessionReady(
            session_id="sess-lang",
            provider="gemini-live",
            model="gemini-4-hydrogen-low",
            language="de",
        )
    )
    session = store.get_session("sess-lang")
    assert session is not None
    assert session.language == "de"
    store.close()


def test_standby_skips_rebuild_when_tools_fingerprint_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    standby = Standby()
    standby._ready = SimpleNamespace(  # type: ignore[assignment]
        terms=SimpleNamespace(tools_fingerprint="fp-same")
    )
    scheduled = MagicMock()
    standby._schedule_tools_refresh = scheduled  # type: ignore[method-assign]
    monkeypatch.setattr(
        "dodaios.speech.google_voice_tools.current_tools_fingerprint",
        lambda: "fp-same",
    )
    asyncio.run(standby._on_tools_changed(SimpleNamespace(reason="plugin_connected:onedrive")))
    scheduled.assert_not_called()

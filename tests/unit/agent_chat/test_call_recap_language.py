"""The call card is written in the language the call was held in."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from dodaios.agent_chat import call_recap


def _turn(user: str, lang: str, reply: str = "ok") -> SimpleNamespace:
    return SimpleNamespace(user_text=user, jarvis_text=reply, user_lang=lang)


def test_the_language_most_of_the_call_was_in_wins_over_the_last_turn():
    turns = [
        _turn(
            "Kannst du bitte nachschauen, welche Agenten noch laufen?",  # i18n-allow: test data
            "de",
        ),
        _turn("Und sind die Pull Requests von gestern gemergt?", "de"),  # i18n-allow: test data
        _turn("Okay thanks", "en"),
    ]
    lang, text = call_recap._call_language(turns)
    assert lang == "de"
    assert text.startswith("Kannst du bitte nachschauen")


def test_a_call_without_a_recognized_language_falls_back_to_its_last_turn():
    turns = [_turn("", "de"), _turn("Hallo", "")]
    assert call_recap._call_language(turns) == ("", "Hallo")


def test_the_writer_is_asked_for_what_was_wanted_and_what_came_of_it(monkeypatch):
    seen: list[str] = []

    async def fake_write(prompt: str) -> str:
        seen.append(prompt)
        return '{"recap": "Sechs Agenten laufen, keiner wartet."}'  # i18n-allow: test data

    monkeypatch.setattr(call_recap, "seat_write", fake_write)
    turns = [
        _turn(
            "Welche Agenten laufen gerade und braucht mich einer?",  # i18n-allow: test data
            "de",
            "Sechs laufen.",  # i18n-allow: test data
        ),
        _turn("Okay", "en", "Alles klar."),
    ]
    outcome = asyncio.run(call_recap._summarize(turns))
    assert outcome["status"] == "done"
    prompt = seen[0]
    assert "first what the caller wanted, then what came of it" in prompt
    assert "still open or unconfirmed" in prompt
    assert "No quotes from the dialogue" in prompt
    assert "language de" in prompt

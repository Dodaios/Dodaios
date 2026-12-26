"""Vocabulary, live rendering and final records agree without changing control input."""
from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from dodaios.core.events import VoiceTranscriptUpdated, VoiceTurnCompleted
from dodaios.live.antigravity_handoff import _follow, _Screen
from dodaios.live.client_record import Turn
from dodaios.speech import stt_dictionary
from dodaios.speech.google_call_captions import CallCaptions
from dodaios.speech.google_call_hangup import GoogleCallHangup
from dodaios.speech.google_subscription_call import _file_turns
from dodaios.speech.live_words import display_caption, stable_spelling, user_words


@pytest.fixture(autouse=True)
def glossary(tmp_path: Path, monkeypatch):
    path = tmp_path / "vocabulary.json"
    monkeypatch.setattr(stt_dictionary, "stt_dictionary_path", lambda: path)
    return stt_dictionary.DictionaryStore(path)


def test_snapshot_corrections_keep_the_model_number_and_the_control_text():
    raw = "Doda iOS, Git Hub, G P T 6,3 Astra"
    event = VoiceTranscriptUpdated(segment_id="1", text=raw, revision=3)
    result = display_caption(event)
    assert result.text == "Dodaios, GitHub, GPT-6.3 Astra"
    assert event.text == raw and result.revision == 3
    for untouched in ("6,3", "GPT 6", "GPT 6,3,2", "Dietmar", "Astra", "git status"):
        assert user_words(untouched) == untouched
    assert user_words("GPT 5,12") == "GPT-5.12"
    assert display_caption(VoiceTranscriptUpdated(role="assistant", text=raw)).text == raw
    assert display_caption(VoiceTranscriptUpdated(segment_id="typed-2", text=raw)).text == raw


def test_live_vocabulary_respects_overrides_and_opt_out(glossary):
    glossary.add("MyRemote", ["Git Hub"])
    glossary.delete(f"{stt_dictionary.DEFAULT_ID_PREFIX}gpt")
    assert user_words("Git Hub GPT 6,3") == "MyRemote GPT 6,3"
    assert stt_dictionary.dictionary_bias_words(glossary) == ["MyRemote"]


def test_dictionary_failure_keeps_the_words(monkeypatch):
    def broken():
        raise OSError("unavailable")

    monkeypatch.setattr(stt_dictionary, "get_corrector", broken)
    assert user_words("Git Hub") == "Git Hub"


def test_explicit_user_model_spelling_wins(glossary):
    glossary.add("GPT 5,12")
    assert user_words("GPT 5,12") == "GPT 5,12"


async def test_user_display_and_archived_turn_use_one_pass_and_keep_the_answer():
    events = []

    async def publish(event):
        events.append(event)

    pipe = SimpleNamespace(_publish_event=publish, _brain=SimpleNamespace(reply_language="auto"))
    captions = CallCaptions(publish, "call")
    control = GoogleCallHangup(pipe, captions, "de")
    raw = "Open Doda iOS on Git Hub"
    await control.observe_words(raw, "", "", desk=None)
    for answer in ("Git", "Git Hub", "Git Hub here"):
        await control.observe_words("", raw, answer, desk=None)
    assert control._last_observed == (0, raw)
    assert [t.user for t in captions.fallback_turns()] == [raw]
    turns = (Turn(raw, "Git Hub here"),)
    await captions.settle(turns)
    await _file_turns(pipe, "call", "de", turns, [])
    shown = [e for e in events if isinstance(e, VoiceTranscriptUpdated) and e.role == "user"]
    assert {e.segment_id for e in shown} == {"call:u0"}
    assert {e.text for e in shown} == {"Open Dodaios on GitHub"}
    archived, = [e for e in events if isinstance(e, VoiceTurnCompleted)]
    assert archived.user_text == shown[-1].text
    assert archived.jarvis_text == "Git Hub here"


async def test_repeated_alias_survives_a_late_onset_revision_and_the_call_record():
    events = []

    async def publish(event):
        events.append(event)

    captions = CallCaptions(publish, "call")
    await captions.show("Open Githab with", "", "")
    await captions.show("Open Githab with my", "", "")
    raw = "Open Dithab with my browser."
    expected = "Open GitHub with my browser."
    await captions.show("", raw, "")
    assert events[-1].text == expected
    assert captions.fallback_turns()[0].user == raw
    turns = (Turn(raw, "Dithab"),)
    await captions.settle(turns)
    await _file_turns(
        SimpleNamespace(_publish_event=publish), "call", "en", turns, [], captions=captions,
    )
    assert events[-1].user_text == expected
    assert events[-1].jarvis_text == "Dithab"
    assert captions.archived_words(0, "Open a different site") == "Open a different site"
    await captions.show("Open Dithab with friends", raw, "Dithab")
    assert events[-1].text == "Open Dithab with friends"


def test_revision_requires_consensus_and_respects_the_current_dictionary(glossary):
    a, b = "Use Githab for", "Use Githab for our"
    raw = "Use Dithab for our project"
    assert stable_spelling("", b, raw) == raw
    assert stable_spelling(a, a, raw) == raw
    assert stable_spelling(a, b, "Use Dithab on Monday") == "Use Dithab on Monday"
    assert stable_spelling(a, b, "Use other for now") == "Use other for now"
    glossary.add("Dithab")
    assert stable_spelling(a, b, raw) == raw


async def test_status_repaints_wake_the_reader_and_keep_revised_sliding_windows():
    screen = _Screen()
    screen.active = True
    observed = []

    async def publish(event):
        observed.append(event.text)

    captions = CallCaptions(publish, "call")

    async def draw(state):
        frame = f"\x1b[1;1H\x1b[2K● Live 00:11 · {state} · f6 mute · esc hang up"
        screen.reply(frame)
        await screen.output("", frame)

    async def words(heard, _line, _answer):
        await captions.show(heard, "", "")
        if len(observed) == 1:
            await draw("You: …working copy on Git Hub")

    follow = asyncio.create_task(_follow(screen, None, words=words))
    try:
        await asyncio.sleep(0)
        await draw("You: Groß, check the working copy on Friday")  # i18n-allow: speech
        for _ in range(3):
            await asyncio.sleep(0)
        assert observed == [
            "Groß, check the working copy on Friday",  # i18n-allow: speech
            "Groß, check the working copy on GitHub",  # i18n-allow: speech
        ]
        await draw("thinking")
        assert not screen.heard
        await draw("You: Start again")
        assert screen.heard == "Start again"
    finally:
        await screen.closed("", 0)
        await follow

"""The captions of a Google subscription call, from what its client draws."""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from dodaios.core.events import VoiceTranscriptUpdated
from dodaios.speech.google_call_captions import CallCaptions


def _captions() -> tuple[CallCaptions, list[VoiceTranscriptUpdated]]:
    shown: list[VoiceTranscriptUpdated] = []

    async def publish(event: Any) -> None:
        shown.append(event)

    return CallCaptions(publish, "call-1"), shown


async def test_the_persons_words_and_the_answer_are_shown_while_they_are_said():
    captions, shown = _captions()
    await captions.show("Hallo wie", "", "")
    await captions.show("Hallo, wie viel ist 2 + 2?", "", "")
    await captions.show("", "Hallo, wie viel ist 2 + 2?", "")
    await captions.show("", "Hallo, wie viel ist 2 + 2?", "Zwei plus zwei")
    await captions.show("", "Hallo, wie viel ist 2 + 2?", "Zwei plus zwei ist vier.")

    assert [(c.segment_id, c.role, c.text, c.revision) for c in shown] == [
        ("call-1:u0", "user", "Hallo wie", 1),
        ("call-1:u0", "user", "Hallo, wie viel ist 2 + 2?", 2),
        # The understood line is the same text: nothing new to show.
        ("call-1:a0", "assistant", "Zwei plus zwei", 1),
        ("call-1:a0", "assistant", "Zwei plus zwei ist vier.", 2),
    ]
    assert all(c.session_id == "call-1" for c in shown)
    # The answer follows the person's line on the call's clock.
    assert shown[2].start_ms >= shown[0].start_ms


async def test_the_next_turn_gets_segments_of_its_own():
    captions, shown = _captions()
    await captions.show("", "Wie spät ist es?", "Es ist zwölf Uhr.")
    await captions.show("Und morgen", "Wie spät ist es?", "Es ist zwölf Uhr.")
    await captions.show("", "Und morgen?", "Morgen ist Samstag.")

    assert [(c.segment_id, c.text) for c in shown] == [
        ("call-1:u0", "Wie spät ist es?"),
        ("call-1:a0", "Es ist zwölf Uhr."),
        ("call-1:u1", "Und morgen"),
        ("call-1:u1", "Und morgen?"),
        ("call-1:a1", "Morgen ist Samstag."),
    ]


async def test_the_clients_record_replaces_the_captions_when_the_call_is_over():
    """The chat keeps exactly what the client wrote down, also for a turn the
    screen never showed."""
    captions, shown = _captions()
    await captions.show("", "Wie spat ist es", "Es ist zwölf")
    shown.clear()
    await captions.settle((
        SimpleNamespace(user="Wie spät ist es?", voice="Es ist zwölf Uhr.", started_ns=0),
        SimpleNamespace(user="Danke.", voice="Gern.", started_ns=0),
    ))

    assert [(c.segment_id, c.text, c.revision) for c in shown] == [
        ("call-1:u0", "Wie spät ist es?", 2),
        ("call-1:a0", "Es ist zwölf Uhr.", 2),
        ("call-1:u1", "Danke.", 1),
        ("call-1:a1", "Gern.", 1),
    ]

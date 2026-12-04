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
    await captions.show("Hello what", "", "")
    await captions.show("Hello, what is 2 + 2?", "", "")
    await captions.show("", "Hello, what is 2 + 2?", "")
    await captions.show("", "Hello, what is 2 + 2?", "Two plus two")
    await captions.show("", "Hello, what is 2 + 2?", "Two plus two is four.")

    assert [(c.segment_id, c.role, c.text, c.revision) for c in shown] == [
        ("call-1:u0", "user", "Hello what", 1),
        ("call-1:u0", "user", "Hello, what is 2 + 2?", 2),
        # The understood line is the same text: nothing new to show.
        ("call-1:a0", "assistant", "Two plus two", 1),
        ("call-1:a0", "assistant", "Two plus two is four.", 2),
    ]
    assert all(c.session_id == "call-1" for c in shown)
    # The answer follows the person's line on the call's clock.
    assert shown[2].start_ms >= shown[0].start_ms


async def test_the_next_turn_gets_segments_of_its_own():
    captions, shown = _captions()
    await captions.show("", "What time is it?", "It is twelve o'clock.")
    await captions.show("And tomorrow", "What time is it?", "It is twelve o'clock.")
    await captions.show("", "And tomorrow?", "Tomorrow is Saturday.")

    assert [(c.segment_id, c.text) for c in shown] == [
        ("call-1:u0", "What time is it?"),
        ("call-1:a0", "It is twelve o'clock."),
        ("call-1:u1", "And tomorrow"),
        ("call-1:u1", "And tomorrow?"),
        ("call-1:a1", "Tomorrow is Saturday."),
    ]


async def test_the_clients_record_replaces_the_captions_when_the_call_is_over():
    """The chat keeps exactly what the client wrote down, also for a turn the
    screen never showed."""
    captions, shown = _captions()
    await captions.show("", "What time is it", "It is twelve")
    shown.clear()
    await captions.settle((
        SimpleNamespace(user="What time is it?", voice="It is twelve o'clock.", started_ns=0),
        SimpleNamespace(user="Thanks.", voice="Sure.", started_ns=0),
    ))

    assert [(c.segment_id, c.text, c.revision) for c in shown] == [
        ("call-1:u0", "What time is it?", 2),
        ("call-1:a0", "It is twelve o'clock.", 2),
        ("call-1:u1", "Thanks.", 1),
        ("call-1:a1", "Sure.", 1),
    ]

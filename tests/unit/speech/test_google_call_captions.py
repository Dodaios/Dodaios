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


async def test_a_line_that_grows_while_the_person_goes_on_stays_one_turn():
    """The client extends the person's line as they keep speaking; each longer
    line became a turn of its own (a real call, December 2026)."""
    captions, shown = _captions()
    await captions.show("", "Hello.", "All good here.")
    await captions.show("What's up", "Hello.", "All good here.")
    await captions.show("", "What's up?", "")
    await captions.show("", "What's up? Okay.", "")
    await captions.show("", "What's up? Okay.", "Tell me what you need.")
    await captions.show("", "Help me.", "")
    await captions.show("", "Help me. I would like", "")
    await captions.show("", "Help me. I would like", "How can I help?")

    final = {}
    for caption in shown:
        final[caption.segment_id] = caption.text
    assert final == {
        "call-1:u0": "Hello.", "call-1:a0": "All good here.",
        "call-1:u1": "What's up? Okay.", "call-1:a1": "Tell me what you need.",
        "call-1:u2": "Help me. I would like", "call-1:a2": "How can I help?",
    }


async def test_the_same_words_after_an_answer_are_a_new_turn():
    captions, shown = _captions()
    await captions.show("", "Yes.", "Shall I send it?")
    await captions.show("", "Yes.", "")
    await captions.show("", "Yes.", "Sent.")
    assert [(c.segment_id, c.text) for c in shown][-2:] == [
        ("call-1:u1", "Yes."), ("call-1:a1", "Sent."),
    ]


async def test_turns_the_record_does_not_have_are_emptied_when_the_call_is_over():
    captions, shown = _captions()
    await captions.show("", "Hello.", "Hi.")
    await captions.show("", "Stray line", "")
    await captions.show("", "Stray line", "Stray answer")
    shown.clear()
    await captions.settle((SimpleNamespace(user="Hello.", voice="Hi.", started_ns=0),))
    emptied = {c.segment_id: c.text for c in shown if c.segment_id.endswith(("u1", "a1"))}
    assert emptied == {"call-1:u1": "", "call-1:a1": ""}


async def test_device_audio_advances_only_the_current_answer():
    captions, shown = _captions()
    await captions.show("", "How many?", "Seven plus five is twelve.", timed=True)
    assert shown[-1].estimated_spoken_chars == 0
    await captions.advance(0.55)
    assert shown[-1].estimated_spoken_chars == len("Seven")
    await captions.advance(5.0)
    assert shown[-1].estimated_spoken_chars == len("Seven plus five is")
    await captions.complete()
    assert shown[-1].estimated_spoken_chars == len("Seven plus five is twelve.")
    await captions.show("Next", "How many?", "Seven plus five is twelve.", timed=True)
    count = len(shown)
    await captions.advance(10)
    await captions.complete()
    assert len(shown) == count
    await captions.show("", "Next question?", "Another answer.", timed=True)
    assert (shown[-1].segment_id, shown[-1].estimated_spoken_chars) == ("call-1:a1", 0)

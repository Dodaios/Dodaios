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
    await captions.advance(0.10)
    assert shown[-1].estimated_spoken_chars == len("Seven")
    await captions.advance(0.55)
    assert shown[-1].estimated_spoken_chars == len("Seven plus five")
    await captions.advance(1.50)
    assert shown[-1].estimated_spoken_chars == len("Seven plus five is twelve.")
    await captions.complete()
    assert shown[-1].estimated_spoken_chars == len("Seven plus five is twelve.")
    await captions.show("Next", "How many?", "Seven plus five is twelve.", timed=True)
    count = len(shown)
    await captions.advance(10)
    await captions.complete()
    assert len(shown) == count
    await captions.show("", "Next question?", "Another answer.", timed=True)
    assert (shown[-1].segment_id, shown[-1].estimated_spoken_chars) == ("call-1:a1", 0)


async def test_sliding_window_heard_is_stitched_into_a_full_paragraph():
    """The CLI status row clips live speech to one ~60-char ``…`` window;
    captions stitch consecutive windows so a long spoken paragraph never loses words."""
    captions, shown = _captions()
    frames = [
        "Hello, could you please start a Gemini Neon agent for me now?",
        "…could you please start a Gemini Neon agent for me now? Which",
        "…please start a Gemini Neon agent for me now? Which runs a",
        "…now? Which runs a quick deep dive over the recent voice",
        "…runs a quick deep dive over the recent voice calls and",
        "…deep dive over the recent voice calls and checks why they",
        "…the recent voice calls and checks why they took so",
        "…the recent voice calls and checks why they took so long today.",
    ]
    for frame in frames:
        await captions.show(frame, "", "")

    assert all(c.segment_id == "call-1:u0" and c.role == "user" for c in shown)
    final = shown[-1].text
    assert not final.startswith("…")
    assert final == (
        "Hello, could you please start a Gemini Neon agent for me now? "
        "Which runs a quick deep dive over the recent voice calls and "
        "checks why they took so long today."
    )


async def test_live_heard_continues_after_a_partial_user_commit():
    """After a mid-paragraph pause commits a short prefix, continued live speech
    must keep updating the same user turn instead of freezing until the end."""
    captions, shown = _captions()
    await captions.show("", "What is up?", "")
    await captions.show("Could you please start an agent right now?", "What is up?", "")
    await captions.show(
        "…please start an agent right now? And inspect the recent calls.",
        "What is up?",
        "",
    )

    assert all(c.segment_id == "call-1:u0" for c in shown)
    assert shown[-1].text == (
        "What is up? Could you please start an agent right now? "
        "And inspect the recent calls."
    )


async def test_lingering_ellipsized_heard_does_not_steal_focus_from_the_answer():
    """When the client commits a long user line and begins answering while the
    status row still holds the old ``…`` tail for one tick, no spurious next turn opens."""
    captions, shown = _captions()
    said = (
        "What is up? Could you briefly spawn an agent? "
        "It is about what happens when you speak with Dodaios "
        "and you are in a voice call right now"
    )
    stale = "…when you speak with and you are in a voice call right now"
    await captions.show(
        stale, said, "I am checking the options for your call right now.", timed=True,
    )

    assert [(c.segment_id, c.role) for c in shown] == [
        ("call-1:u0", "user"),
        ("call-1:a0", "assistant"),
    ]


async def test_multi_utterance_turn_anchors_second_utterance_and_preserves_unspoken_text():
    """When the thinking model prints a second paragraph before the first spoken
    preamble drains, ``complete`` stops at the first sentence and the second
    utterance's playhead highlights from that anchor instead of restarting at 0."""
    captions, shown = _captions()
    first = "I am setting up the status indicator for your call now."
    second = (
        "In this call I currently do not have access to the agent tools, "
        "so I cannot spawn the requested worker directly from here."
    )
    full = f"{first} {second}"
    await captions.show("", "Please do that.", full, timed=True)
    await captions.advance(1.5, utterance_id=1)
    assert 0 < shown[-1].estimated_spoken_chars < len(first)

    # First utterance (2.5 s) drains: only the first sentence was spoken.
    await captions.complete(audio_seconds=2.5)
    assert shown[-1].estimated_spoken_chars == len(first)

    # Second utterance starts with played_seconds resetting near 0.
    await captions.advance(0.10, utterance_id=2)
    assert shown[-1].estimated_spoken_chars == len(f"{first} In")
    await captions.complete(audio_seconds=6.0)
    assert shown[-1].estimated_spoken_chars == len(full)


async def test_hangup_observe_words_keeps_single_turn_and_cursor_while_streaming():
    """Regression for real call f2368aee: streaming answer growth and next-turn
    live speech through GoogleCallHangup must not spawn fake turns or reset cursor."""
    from dodaios.speech.google_call_hangup import GoogleCallHangup

    captions, shown = _captions()
    pipe = SimpleNamespace(
        _brain=None,
        _config=SimpleNamespace(brain=SimpleNamespace(reply_language="en")),
    )
    desk = SimpleNamespace(
        carries=True,
        _suppress_answer=False,
        unsuppress_answer=lambda: None,
    )
    hangup = GoogleCallHangup(pipe, captions, "en")

    await hangup.observe_words("", "Hello.", "Everything is", desk=desk)
    await captions.advance(0.50, utterance_id=1)
    cursor_before = shown[-1].estimated_spoken_chars
    assert cursor_before is not None and cursor_before > 0

    await hangup.observe_words(
        "", "Hello.", "Everything is great here, I am ready to go.", desk=desk,
    )
    await hangup.observe_words(
        "", "Hello.", "Everything is great here, I am ready to go. How about you?", desk=desk,
    )

    # Still turn 0 only, and the spoken cursor never dropped back to 0.
    assert {c.segment_id for c in shown} == {"call-1:u0", "call-1:a0"}
    assistant_cursors = [c.estimated_spoken_chars for c in shown if c.segment_id == "call-1:a0"]
    assert assistant_cursors == sorted(assistant_cursors)
    assert assistant_cursors[-1] == cursor_before

    # Next turn live speech updates u1 without re-emitting u0/a0 or flashing old turns.
    shown.clear()
    await hangup.observe_words(
        "Dodaios Bar had those visual effects",
        "Hello.",
        "Everything is great here, I am ready to go. How about you?",
        desk=desk,
    )
    await hangup.observe_words(
        "…Bar had those visual effects, when Dodaios is thinking",
        "Hello.",
        "Everything is great here, I am ready to go. How about you?",
        desk=desk,
    )
    assert [(c.segment_id, c.role) for c in shown] == [
        ("call-1:u1", "user"),
        ("call-1:u1", "user"),
    ]
    assert shown[-1].text == "Dodaios Bar had those visual effects, when Dodaios is thinking"

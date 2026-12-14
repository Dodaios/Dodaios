"""Tests for incremental sentence-by-sentence streaming TTS chunking."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import pytest

from dodaios.speech.pipeline import SpeechPipeline
from dodaios.voice.sentence_stream import (
    SentenceSpeechBuffer,
    split_speakable_sentences,
    stream_sentences,
)


def test_incremental_streaming_emits_each_sentence_as_soon_as_complete() -> None:
    buf = SentenceSpeechBuffer()
    assert buf.feed("Hello ") == []
    assert buf.feed("world.") == []  # waits for trailing space or flush
    assert buf.feed(" How are ") == ["Hello world."]
    assert buf.feed("you? I am ") == ["How are you?"]
    assert buf.feed("great!") == []
    assert buf.pending == "I am great!"
    assert buf.flush() == ["I am great!"]
    assert buf.pending == ""
    assert buf.flush() == []


def test_abbreviations_initials_decimals_and_urls_do_not_split_prematurely() -> None:
    text = (
        "Dr. Smith met Prof. Miller at 3.14 p.m. to check e.g. https://example.com/v1.2.3 "
        "and J. K. Rowling's notes. Next sentence starts here!"
    )
    sentences = split_speakable_sentences(text)
    assert sentences == [
        "Dr. Smith met Prof. Miller at 3.14 p.m. to check e.g. "
        "https://example.com/v1.2.3 and J. K. Rowling's notes.",
        "Next sentence starts here!",
    ]


def test_multilingual_abbreviations_and_punctuation() -> None:
    # German / Portuguese / Spanish abbreviations
    text = (
        "Sra. Ana trouxe p.ex. R$12.99 e o Dr. Silva confirmou. "
        "Tudo pronto! Vamos?"
    )
    assert split_speakable_sentences(text) == [
        "Sra. Ana trouxe p.ex. R$12.99 e o Dr. Silva confirmou.",
        "Tudo pronto!",
        "Vamos?",
    ]

    # CJK emits immediately on 。！？ without requiring whitespace
    buf = SentenceSpeechBuffer()
    assert buf.feed("今天天气很好。") == ["今天天气很好。"]
    assert buf.feed("我们要出门吗？好的！") == ["我们要出门吗？", "好的！"]
    assert buf.flush() == []


def test_closing_quotes_and_ellipsis() -> None:
    text = 'She said "Wait..." Then she smiled. "Ready?" Yes!'
    assert split_speakable_sentences(text) == [
        'She said "Wait..."',
        "Then she smiled.",
        '"Ready?"',
        "Yes!",
    ]


def test_min_chars_and_max_chars_clause_splitting() -> None:
    assert split_speakable_sentences("Hi. How are you doing today?", min_chars=10) == [
        "Hi. How are you doing today?"
    ]
    long_run_on = "alpha beta gamma, delta epsilon zeta eta theta iota"
    parts = split_speakable_sentences(long_run_on, max_chars=25)
    assert len(parts) >= 2
    assert parts[0] == "alpha beta gamma,"
    assert " ".join(parts) == long_run_on


def test_reset_clears_buffered_text() -> None:
    buf = SentenceSpeechBuffer()
    buf.feed("Unfinished thought")
    assert buf.pending == "Unfinished thought"
    buf.reset()
    assert buf.pending == ""
    assert buf.flush() == []


@pytest.mark.asyncio
async def test_stream_sentences_yields_incrementally() -> None:
    async def _deltas() -> AsyncIterator[str]:
        for piece in ("First ", "sentence.", " Second ", "one!"):
            yield piece

    collected = [s async for s in stream_sentences(_deltas())]
    assert collected == ["First sentence.", "Second one!"]


@pytest.mark.asyncio
async def test_pipeline_speak_stream_starts_on_first_sentence_and_stops_on_barge() -> None:
    pipe = SpeechPipeline.__new__(SpeechPipeline)
    pipe._hangup_event = asyncio.Event()
    spoken: list[str] = []
    gate = asyncio.Event()

    async def _fake_speak(
        text: str, language: str | None = None, *, kind: str = "reply"
    ) -> bool:
        spoken.append(text)
        if len(spoken) == 1:
            gate.set()
            return False
        # Barge-in on the second sentence stops the stream.
        return True

    pipe._speak = _fake_speak  # type: ignore[method-assign]

    async def _deltas() -> AsyncIterator[str]:
        yield "First sentence. "
        await asyncio.wait_for(gate.wait(), timeout=2.0)
        yield "Second sentence. "
        yield "Third sentence should never play."

    full_text, barged = await pipe._speak_stream(_deltas(), language="en")
    assert barged is True
    assert spoken == ["First sentence.", "Second sentence."]
    assert full_text == "First sentence. Second sentence."

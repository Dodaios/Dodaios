"""Pane output reaches its emulators in batches, and no reader can tell (ADR 0049, item 15)."""

from __future__ import annotations

import asyncio
import threading
from typing import Any

import pytest

from dodaios.agentic_ide.pane_state import Terminal
from dodaios.agentic_ide.screen import ScreenBuffer
from dodaios.agentic_ide.screen_settle import SETTLE_DELAY_S, settle_soon
from dodaios.agentic_ide.scrollback import ScrollbackMirror
from dodaios.agentic_ide.transcript import SETTLE_BACKLOG_CHARS, ReplayBuffer, Transcript

# Normal-buffer rows that scroll, an escape cut across reads, then a full-screen
# TUI that erases and repaints (each erase starts a new replay epoch), then back.
_STREAM = [
    *(f"line {n}\r\n" for n in range(40)),
    "\x1b]0;agent title\x07\x1b[3",
    "8;5;214mcoloured\x1b[0m\r\n",
    "\x1b[?1049h\x1b[?1000;1006h",
    "\x1b[H\x1b[2Jframe one\r\n",
    "\x1b[2;1Hspinner ⠋",
    "\x1b[H\x1b",
    "[2Jframe two\r\n",
    "\x1b[2;1Hspinner ⠙",
    "\x1b[?1049l",
    *(f"after {n}\r\n" for n in range(40)),
]


def _transcript(settle_each: bool) -> Transcript:
    transcript = Transcript(cols=40, rows=10)
    for chunk in _STREAM:
        transcript.feed(chunk)
        if settle_each:
            transcript.settle()
    return transcript


def _replay(settle_each: bool, *, resize_at: int | None = None) -> ReplayBuffer:
    replay = ReplayBuffer(limit=600)
    replay.resize(40, 10)
    for index, chunk in enumerate(_STREAM):
        replay.feed(chunk)
        if settle_each:
            replay.settle()
        if index == resize_at:
            replay.rebase_for_resize()
    return replay


def test_a_batched_screen_reads_exactly_like_one_fed_chunk_by_chunk() -> None:
    batched, reference = _transcript(False), _transcript(True)

    assert batched.lines() == reference.lines()
    assert batched.screen.title == reference.screen.title == "agent title"
    assert batched.raw_chars == reference.raw_chars


def test_every_read_sees_the_output_fed_before_it() -> None:
    transcript = Transcript(cols=40, rows=5)
    transcript.feed("hello\r\n")
    assert transcript.backlog_chars > 0, "queued, not replayed on the spot"

    assert transcript.tail(1) == ["hello"]
    before = transcript.generation
    transcript.feed("world")
    assert transcript.generation != before
    assert transcript.screen.row_text(1) == "world"


def test_a_resize_lays_out_what_came_before_it_at_the_old_size() -> None:
    batched, reference = Transcript(cols=20, rows=4), Transcript(cols=20, rows=4)
    for transcript, settle_each in ((batched, False), (reference, True)):
        transcript.feed("x" * 30 + "\r\n")
        if settle_each:
            transcript.settle()
        transcript.resize(10, 4)
        transcript.feed("after")
    assert batched.lines() == reference.lines()


def test_a_large_backlog_is_replayed_without_waiting_for_a_reader() -> None:
    transcript = Transcript()
    transcript.feed("y" * (SETTLE_BACKLOG_CHARS + 1))
    assert transcript.backlog_chars == 0


def test_clearing_for_a_fresh_process_keeps_nothing_queued() -> None:
    transcript = Transcript(cols=20, rows=4)
    transcript.feed("old agent\r\n")
    transcript.clear()
    transcript.feed("new agent")
    assert transcript.lines() == ["new agent"]
    assert transcript.raw_chars == len("new agent")


def test_a_batched_replay_hands_a_viewer_the_same_bytes() -> None:
    batched, reference = _replay(False), _replay(True)

    assert batched.text() == reference.text()
    assert batched.history_rows == reference.history_rows > 0
    assert batched.clears == reference.clears == 2
    assert batched.rebase_for_resize() == reference.rebase_for_resize()
    assert batched.text() == reference.text()


def test_the_history_mark_of_a_rebase_lands_where_the_erase_was() -> None:
    """A full-screen erase rebases while the mirror still has output queued."""
    for resize_at in (5, 45, 50):
        batched, reference = _replay(False, resize_at=resize_at), _replay(True, resize_at=resize_at)
        assert batched.text() == reference.text(), resize_at
        assert batched.history_rows == reference.history_rows, resize_at


def test_clearing_a_replay_drops_what_its_mirror_had_queued() -> None:
    replay = ReplayBuffer()
    replay.resize(20, 3)
    for n in range(10):
        replay.feed(f"old {n}\r\n")
    replay.clear()
    replay.feed("new agent")

    assert replay.history_rows == 0
    assert replay.text() == "new agent"


def test_a_live_pane_is_replayed_in_the_background_shortly_after() -> None:
    async def scenario() -> Terminal:
        term = Terminal(key="t1", name="T1", agent="claude", display_name="Agent", index=0)
        for n in range(5):
            term.transcript.feed(f"row {n}\r\n")
            term.replay.feed(f"row {n}\r\n")
            settle_soon(term)
        assert term.settle_scheduled, "one batch scheduled for the five chunks"
        deadline = asyncio.get_running_loop().time() + 5.0
        while term.transcript.backlog_chars or term.replay._backlog.items:
            assert asyncio.get_running_loop().time() < deadline
            await asyncio.sleep(SETTLE_DELAY_S / 2)
        return term

    term = asyncio.run(scenario())
    assert not term.settle_scheduled
    assert term.transcript.tail(1) == ["row 4"]


class _PausedFeed:
    """Hold the first replay of a batch mid-way until the test lets it go."""

    def __init__(self, original: Any) -> None:
        self.original = original
        self.started = threading.Event()
        self.release = threading.Event()

    def as_method(self) -> Any:
        def feed(emulator: Any, chunk: str) -> None:
            self(emulator, chunk)

        return feed

    def __call__(self, emulator: Any, chunk: str) -> None:
        if not self.started.is_set():
            self.started.set()
            assert self.release.wait(5.0), "the test never let the batch go"
        self.original(emulator, chunk)


def _while_a_batch_is_replayed(paused: _PausedFeed, settle: Any, read: Any) -> Any:
    """Run ``read`` on another thread while ``settle`` is stuck inside its batch."""
    worker = threading.Thread(target=settle)
    worker.start()
    assert paused.started.wait(5.0)
    result: list[Any] = []
    reader = threading.Thread(target=lambda: result.append(read()))
    reader.start()
    reader.join(0.1)  # A reader that does not wait for the batch is done by now.
    paused.release.set()
    worker.join(5.0)
    reader.join(5.0)
    return result[0]


@pytest.mark.parametrize(
    "read",
    [
        lambda t: t.screen.display(),
        lambda t: _rows_while_reading(t),
        lambda t: t.lines(),
    ],
    ids=["screen", "reading", "lines"],
)
def test_a_read_waits_for_the_batch_the_worker_is_replaying(
    monkeypatch: pytest.MonkeyPatch, read: Any
) -> None:
    """The settle worker took the last batch: nothing is queued, the screen is not done."""
    paused = _PausedFeed(ScreenBuffer.feed)
    monkeypatch.setattr(ScreenBuffer, "feed", paused.as_method())
    transcript = Transcript(cols=40, rows=5)
    transcript.feed("".join(f"line {n}\r\n" for n in range(20)) + "FINAL")

    rows = _while_a_batch_is_replayed(paused, transcript.settle, lambda: read(transcript))

    assert any("FINAL" in row for row in rows)


def _rows_while_reading(transcript: Transcript) -> list[str]:
    with transcript.reading() as screen:
        return screen.display()


def test_the_generation_is_not_read_before_the_batch_lands(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paused = _PausedFeed(ScreenBuffer.feed)
    monkeypatch.setattr(ScreenBuffer, "feed", paused.as_method())
    transcript = Transcript(cols=40, rows=5)
    before = transcript.generation
    transcript.feed("new output")

    seen = _while_a_batch_is_replayed(paused, transcript.settle, lambda: transcript.generation)

    assert seen == before + 1


def test_a_resize_waits_for_the_output_printed_at_the_old_size(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Rows wider than the new size: laid out after the resize, they would wrap.
    stream = "".join(f"{n:03d}" + "x" * 60 + "\r\n" for n in range(200))
    reference = ReplayBuffer()
    reference.resize(80, 24)
    reference.feed(stream)
    reference.settle()
    reference.resize(40, 10)

    paused = _PausedFeed(ScrollbackMirror.feed)
    monkeypatch.setattr(ScrollbackMirror, "feed", paused.as_method())
    replay = ReplayBuffer()
    replay.resize(80, 24)
    replay.feed(stream)

    _while_a_batch_is_replayed(paused, replay.settle, lambda: replay.resize(40, 10))

    assert replay.history_rows == reference.history_rows
    assert replay.text() == reference.text()


@pytest.mark.parametrize("read", ["text", "history_rows", "rebase_for_resize"])
def test_a_replay_read_waits_for_the_batch_the_worker_is_replaying(
    monkeypatch: pytest.MonkeyPatch, read: str
) -> None:
    stream = "".join(f"y{n}\r\n" for n in range(200))
    reference = ReplayBuffer()
    reference.resize(80, 24)
    reference.feed(stream)
    reference.settle()
    expected = getattr(reference, read)
    expected = expected() if callable(expected) else expected

    paused = _PausedFeed(ScrollbackMirror.feed)
    monkeypatch.setattr(ScrollbackMirror, "feed", paused.as_method())
    replay = ReplayBuffer()
    replay.resize(80, 24)
    replay.feed(stream)

    def look() -> Any:
        value = getattr(replay, read)
        return value() if callable(value) else value

    assert _while_a_batch_is_replayed(paused, replay.settle, look) == expected

"""Pane output reaches its emulators in batches, and no reader can tell (ADR 0049, item 15)."""

from __future__ import annotations

import asyncio

from dodaios.agentic_ide.pane_state import Terminal
from dodaios.agentic_ide.screen_settle import SETTLE_DELAY_S, settle_soon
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

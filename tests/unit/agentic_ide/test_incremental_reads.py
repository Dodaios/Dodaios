"""Background reads cost what changed, not what exists (ADR-0049, items 1 and 5).

A transcript that grew by one line is read for that line; a pane that printed
nothing since the last sweep is not walked again; a record that is not there
yet is not globbed for on every sweep. Each of these must answer exactly what
the full read answered.
"""

from __future__ import annotations

import json
import os
import time
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.agentic_ide import agent_transcript, notifications, recap, task_state
from dodaios.agentic_ide.pane_state import Terminal


@pytest.fixture(autouse=True)
def _clean() -> Any:
    task_state.reset()
    notifications.reset()
    yield
    task_state.reset()
    notifications.reset()


def _stamp(at: float) -> str:
    return datetime.fromtimestamp(at, UTC).isoformat()


def _claude_rows(start: float) -> list[dict[str, Any]]:
    """A Claude Code session: a prompt, a background shell, a question, an end."""
    at = iter(start + step for step in range(100))
    return [
        {"timestamp": _stamp(next(at)), "type": "user", "message": {"content": "Fix the test"}},
        {
            "timestamp": _stamp(next(at)),
            "type": "assistant",
            "message": {
                "content": [
                    {
                        "type": "tool_use",
                        "id": "c1",
                        "name": "Bash",
                        "input": {"command": "pytest", "run_in_background": True},
                    }
                ]
            },
        },
        {
            "timestamp": _stamp(next(at)),
            "type": "user",
            "toolUseResult": {"backgroundTaskId": "b1"},
            "message": {"content": [{"type": "tool_result", "tool_use_id": "c1"}]},
        },
        {
            "timestamp": _stamp(next(at)),
            "type": "assistant",
            "message": {
                "content": [{"type": "text", "text": "Waiting."}],
                "stop_reason": "end_turn",
            },
        },
        {"timestamp": _stamp(next(at)), "type": "system", "subtype": "turn_duration"},
        {"timestamp": _stamp(next(at)), "type": "user", "message": {"content": "Next step"}},
        {
            "timestamp": _stamp(next(at)),
            "type": "assistant",
            "message": {
                "content": [
                    {"type": "tool_use", "id": "q1", "name": "AskUserQuestion", "input": {}}
                ]
            },
        },
    ]


def _lines(rows: list[dict[str, Any]]) -> bytes:
    return b"".join(json.dumps(row).encode("utf-8") + b"\n" for row in rows)


def _key(agent: str, submitted_at: float) -> tuple:
    return (agent, None, "session", 1, "pty", submitted_at, "")


@pytest.fixture
def record(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    path = tmp_path / "session.jsonl"
    path.write_bytes(b"")
    calls: list[str] = []

    def finder(session_id: str, _home: Any) -> Path | None:
        calls.append(session_id)
        return path if path.exists() else None

    monkeypatch.setattr(agent_transcript, "_claude_file", finder)
    monkeypatch.setattr(agent_transcript, "_codex_file", finder)
    return SimpleNamespace(path=path, calls=calls)


def _full(agent: str, path: Path, submitted_at: float, now: float) -> task_state.Evidence:
    with path.open("rb") as handle:
        return task_state._fold(agent, task_state._rows_of(handle), submitted_at, now)


def _same(left: task_state.Evidence, right: task_state.Evidence) -> None:
    assert (left.state, left.at, left.before) == (right.state, right.at, right.before)
    moment = int(time.time() * 1000)
    if left.waits is None or right.waits is None:
        assert left.waits is right.waits is None
        return
    assert left.waits.background(moment) == right.waits.background(moment)
    assert left.waits.commands(moment) == right.waits.commands(moment)


@pytest.mark.parametrize("cut", [1, 7, 33, 120, 500])
def test_incremental_read_answers_what_a_full_read_answers(record: Any, cut: int) -> None:
    start = time.time() - 200
    submitted = start + 4.5  # between the two turns: both "before" and a state
    data = _lines(_claude_rows(start))
    key = _key("claude", submitted)
    # Written in arbitrary pieces, read after each one, lines split mid-way.
    for offset in range(0, len(data), cut):
        with record.path.open("ab") as handle:
            handle.write(data[offset : offset + cut])
        now = time.time()
        _same(task_state._read(key, now), _full("claude", record.path, submitted, now))
    final = task_state._read(key, time.time())
    assert final.state == "asking"
    assert final.before == "completed"
    assert final.waits is not None and final.waits.background(int(time.time() * 1000)) == ["pytest"]


def test_appended_lines_are_the_only_lines_parsed(
    record: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    start = time.time() - 50
    row = {"timestamp": _stamp(start), "type": "event_msg", "payload": {"type": "task_started"}}
    record.path.write_bytes(_lines([row] * 200))
    key = _key("codex", start - 1)
    assert task_state._read(key, time.time()).state == "working"

    seen: list[Any] = []
    real = task_state.transition
    monkeypatch.setattr(
        task_state, "transition", lambda agent, item: seen.append(item) or real(agent, item)
    )
    done = {
        "timestamp": _stamp(start + 1),
        "type": "event_msg",
        "payload": {"type": "task_complete"},
    }
    with record.path.open("ab") as handle:
        handle.write(_lines([done]))
    assert task_state._read(key, time.time()).state == "completed"
    assert seen == [done]


def test_a_truncated_or_replaced_record_is_read_from_scratch(record: Any) -> None:
    start = time.time() - 50
    key = _key("codex", start - 1)
    rows = [
        {"timestamp": _stamp(start + i), "type": "event_msg", "payload": {"type": kind}}
        for i, kind in enumerate(["task_started", "task_complete"] * 20)
    ]
    record.path.write_bytes(_lines(rows))
    assert task_state._read(key, time.time()).state == "completed"

    # Shrunk: the old offset lies past the end.
    record.path.write_bytes(_lines(rows[:1]))
    assert task_state._read(key, time.time()).state == "working"

    # Replaced by a new file at least as long (rotation): a new identity.
    replacement = record.path.with_suffix(".new")
    replacement.write_bytes(_lines([rows[1]] * 30))
    os.replace(replacement, record.path)
    now = time.time()
    _same(task_state._read(key, now), _full("codex", record.path, start - 1, now))
    assert task_state._read(key, time.time()).state == "completed"


def test_a_half_written_line_counts_once_finished(record: Any) -> None:
    start = time.time() - 50
    key = _key("codex", start - 1)
    done = _lines(
        [{"timestamp": _stamp(start), "type": "event_msg", "payload": {"type": "task_complete"}}]
    )
    started = _lines(
        [{"timestamp": _stamp(start + 1), "type": "event_msg", "payload": {"type": "task_started"}}]
    )
    record.path.write_bytes(done + started[:10])
    assert task_state._read(key, time.time()).state == "unknown"
    with record.path.open("ab") as handle:
        handle.write(started[10:])
    assert task_state._read(key, time.time()).state == "working"


def test_the_record_path_is_resolved_once_per_session_not_per_prompt(record: Any) -> None:
    start = time.time() - 50
    record.path.write_bytes(
        _lines(
            [{"timestamp": _stamp(start), "type": "event_msg", "payload": {"type": "task_started"}}]
        )
    )
    for submitted in (start - 3, start - 2, start - 1):
        task_state._read(_key("codex", submitted), time.time())
    assert record.calls == ["session"]


def test_a_missing_record_is_looked_for_with_backoff(record: Any) -> None:
    record.path.unlink()

    def look(at: float, epoch: object = 1.0) -> Path | None:
        return agent_transcript.locate("claude", "session", None, epoch=epoch, now=at)

    assert look(0.0) is None
    assert look(1.0) is None and look(4.9) is None
    assert len(record.calls) == 1
    look(5.0)  # due: looks again, then waits twice as long
    assert len(record.calls) == 2
    look(14.9)
    assert len(record.calls) == 2
    look(15.0)
    assert len(record.calls) == 3
    at = 15.0
    for _ in range(6):  # 20, 40, then capped at 60
        at += agent_transcript.MISS_MAX_S
        look(at)
    assert agent_transcript._misses[("claude", "session", "")][1] == agent_transcript.MISS_MAX_S
    calls = len(record.calls)
    # A new prompt is what makes a record appear: it is looked for at once.
    record.path.write_bytes(b"")
    assert look(at + 1.0, epoch=2.0) == record.path
    assert len(record.calls) == calls + 1
    assert ("claude", "session", "") not in agent_transcript._misses


def _pane() -> Terminal:
    term = Terminal("T1", "T1", "claude", "Claude Code", 0, status="live")
    for i in range(700):
        term.transcript.feed(f"step {i}: edited module_{i}.py and ran its tests\r\n")
    return term


def test_an_unchanged_pane_is_not_walked_again(monkeypatch: pytest.MonkeyPatch) -> None:
    term = _pane()
    first = term.transcript.lines()
    recap.summarize(term, lines=first)

    def walked(*_: Any) -> Any:
        pytest.fail("a pane that printed nothing was read again")

    monkeypatch.setattr(type(term.transcript.screen), "history", walked)
    monkeypatch.setattr(recap, "_activity", walked)
    monkeypatch.setattr(recap, "_typed_request", walked)
    again = term.transcript.lines()
    assert again == first
    assert recap.summarize(term, lines=again).detail


def test_new_output_is_read_and_answers_like_a_cold_read() -> None:
    term = _pane()
    recap.summarize(term, lines=term.transcript.lines())
    generation = term.transcript.generation
    term.transcript.feed("final: all tests pass\r\n")
    assert term.transcript.generation > generation
    warm = recap.summarize(term, lines=term.transcript.lines())
    term.transcript.derived = None
    cold = recap.summarize(term, lines=term.transcript.lines())
    assert warm == cold
    assert "all tests pass" in warm.detail
    # Rows that are not the pane's own are never answered from its memory.
    other = recap.summarize(term, lines=["somebody else's row with words"])
    assert "somebody else" in other.detail


def test_the_sweep_hashes_a_screen_only_after_it_changed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    term = _pane()
    registry = SimpleNamespace(sessions=[SimpleNamespace(id="w", name="W", terminals=[term])])
    hashed: list[int] = []
    real = notifications.screen_digest
    monkeypatch.setattr(notifications, "screen_digest", lambda pane: hashed.append(1) or real(pane))
    watcher = notifications.ActivityWatcher(notifications.NotificationCenter())
    now = time.time()
    watcher.poll(registry, now=now, emit=False)
    watcher.poll(registry, now=now + 2, emit=False)
    watcher.poll(registry, now=now + 4, emit=False)
    assert len(hashed) == 1
    term.transcript.feed("more output\r\n")
    watcher.poll(registry, now=now + 6, emit=False)
    assert len(hashed) == 2
    watch = next(iter(watcher._panes.values()))
    assert watch.digest == real(term)

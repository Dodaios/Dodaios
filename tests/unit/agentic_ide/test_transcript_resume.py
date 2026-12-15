"""A record is read from where the last read stopped, with the same answer.

The contract under test: whatever was appended since the last read, in pieces
of any size, a resumed read answers exactly what a read from the first line
answers, and it parses only what was added.
"""

from __future__ import annotations

import json
import os
import random
from pathlib import Path
from typing import Any

import pytest

from dodaios.agentic_ide import agent_transcript, transcript_resume


@pytest.fixture(autouse=True)
def _no_kept_places() -> Any:
    agent_transcript._RESUMER.forget()
    yield
    agent_transcript._RESUMER.forget()


def _at(n: int) -> str:
    return f"2026-08-26T{10 + n // 3600:02d}:{n // 60 % 60:02d}:{n % 60:02d}.000Z"


def _claude_rows(turns: int, seed: int) -> list[dict[str, Any]]:
    """A long session with every record kind the reader knows, in a random mix."""
    rng = random.Random(seed)  # noqa: S311 - a repeatable mix, not a secret
    rows: list[dict[str, Any]] = [{"type": "permission-mode", "permissionMode": "acceptEdits"}]
    clock = 0
    for turn in range(turns):
        clock += 1
        rows.append(
            {
                "type": "user",
                "timestamp": _at(clock),
                "uuid": f"u{turn}",
                "message": {
                    "role": "user",
                    "content": [{"type": "text", "text": f"ask {turn} ä€"}],
                },
            }
        )
        for step in range(rng.randint(1, 5)):
            clock += 1
            mid = f"msg_{turn}_{step}"
            kind = rng.choice(["thinking", "text", "tool", "tool", "meta", "sidechain", "plain"])
            if kind == "thinking":
                block: dict[str, Any] = {"type": "thinking", "thinking": f"think {turn}.{step}"}
            elif kind == "text":
                block = {"type": "text", "text": f"say {turn}.{step} " + "x" * rng.randint(0, 9000)}
            elif kind == "meta":
                rows.append(
                    {
                        "type": "user",
                        "isMeta": True,
                        "timestamp": _at(clock),
                        "message": {"role": "user", "content": "caveat"},
                    }
                )
                continue
            elif kind == "sidechain":
                rows.append(
                    {
                        "type": "assistant",
                        "isSidechain": True,
                        "timestamp": _at(clock),
                        "uuid": f"s{turn}{step}",
                        "message": {"id": mid, "content": [{"type": "text", "text": "sub"}]},
                    }
                )
                continue
            elif kind == "plain":
                rows.append({"type": "system", "subtype": "note", "timestamp": _at(clock)})
                continue
            else:
                block = {
                    "type": "tool_use",
                    "id": f"call_{turn}_{step}",
                    "name": "Bash",
                    "input": {"command": f"ls {step}"},
                }
            rows.append(
                {
                    "type": "assistant",
                    "timestamp": _at(clock),
                    "uuid": f"a{turn}_{step}",
                    "effort": "high",
                    "message": {
                        "id": mid,
                        "model": "claude-x",
                        "role": "assistant",
                        "content": [block],
                        "usage": {"input_tokens": 3, "output_tokens": 7},
                    },
                }
            )
            if kind == "tool":
                clock += 1
                rows.append(
                    {
                        "type": "user",
                        "timestamp": _at(clock),
                        "uuid": f"r{turn}_{step}",
                        "message": {
                            "role": "user",
                            "content": [
                                {
                                    "type": "tool_result",
                                    "tool_use_id": f"call_{turn}_{step}",
                                    "content": "out " * rng.randint(1, 50),
                                    "is_error": step == 3,
                                }
                            ],
                        },
                    }
                )
        clock += 1
        end = rng.choice(["end_turn", "duration", "interrupt", "queued", "open"])
        if end == "end_turn":
            rows.append(
                {
                    "type": "assistant",
                    "timestamp": _at(clock),
                    "uuid": f"e{turn}",
                    "message": {
                        "id": f"end_{turn}",
                        "role": "assistant",
                        "stop_reason": "end_turn",
                        "content": [{"type": "text", "text": f"done {turn}"}],
                    },
                }
            )
        elif end == "duration":
            rows.append({"type": "system", "subtype": "turn_duration", "timestamp": _at(clock)})
        elif end == "interrupt":
            rows.append(
                {
                    "type": "user",
                    "timestamp": _at(clock),
                    "uuid": f"i{turn}",
                    "message": {"role": "user", "content": "[Request interrupted by user]"},
                }
            )
        elif end == "queued":
            rows.append(
                {
                    "type": "attachment",
                    "timestamp": _at(clock),
                    "attachment": {
                        "type": "queued_command",
                        "commandMode": "prompt",
                        "prompt": f"also {turn}",
                        "origin": {"kind": "human"},
                    },
                }
            )
    return rows


def _codex_rows(turns: int, seed: int) -> list[dict[str, Any]]:
    rng = random.Random(seed)  # noqa: S311 - a repeatable mix, not a secret
    rows: list[dict[str, Any]] = []
    clock = 0

    def item(payload: dict[str, Any]) -> dict[str, Any]:
        return {"timestamp": _at(clock), "type": "response_item", "payload": payload}

    for turn in range(turns):
        clock += 1
        rows.append(
            {
                "timestamp": _at(clock),
                "type": "turn_context",
                "payload": {"turn_id": f"t{turn}", "model": "gpt-x"},
            }
        )
        rows.append(
            item(
                {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": f"ask {turn}"}],
                }
            )
        )
        for step in range(rng.randint(1, 4)):
            clock += 1
            rows.append(
                item(
                    {
                        "type": "reasoning",
                        "id": f"rs_{turn}_{step}",
                        "summary": [{"type": "summary_text", "text": "hm"}],
                    }
                )
            )
            rows.append(
                item(
                    {
                        "type": "function_call",
                        "call_id": f"fc_{turn}_{step}",
                        "name": "shell",
                        "arguments": json.dumps({"command": ["ls"]}),
                    }
                )
            )
            clock += 1
            rows.append(
                item(
                    {
                        "type": "function_call_output",
                        "call_id": f"fc_{turn}_{step}",
                        "output": "files " * rng.randint(1, 30),
                    }
                )
            )
        clock += 1
        rows.append(
            item(
                {
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": f"answer {turn}"}],
                }
            )
        )
        if rng.random() < 0.7:
            rows.append(
                {
                    "timestamp": _at(clock),
                    "type": "event_msg",
                    "payload": {"type": "task_complete", "turn_id": f"t{turn}"},
                }
            )
    return rows


def _blob(rows: list[dict[str, Any]]) -> bytes:
    lines = [json.dumps(row, ensure_ascii=False) for row in rows]
    lines.insert(len(lines) // 2, "plain text a CLI printed between records")
    return ("\n".join(lines) + "\n").encode("utf-8")


def _claude_path(home: Path, sid: str) -> Path:
    path = home / "projects" / "C--some--folder" / f"{sid}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _codex_path(home: Path, sid: str) -> Path:
    path = home / "sessions" / "2026" / "08" / "25" / f"rollout-2026-08-25T16-50-19-{sid}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _from_the_first_line(agent: str, home: Path, sid: str, live: bool) -> Any:
    agent_transcript._RESUMER.forget()
    return agent_transcript.read_timeline(agent, sid, home=home, live=live)


@pytest.mark.parametrize(
    ("agent", "rows", "place"),
    [
        ("claude", _claude_rows(90, seed=1), _claude_path),
        ("claude", _claude_rows(25, seed=2), _claude_path),
        ("codex", _codex_rows(90, seed=3), _codex_path),
    ],
)
def test_a_resumed_read_answers_what_a_read_from_the_first_line_answers(
    tmp_path: Path, agent: str, rows: list[dict[str, Any]], place: Any
) -> None:
    blob = _blob(rows)
    rng = random.Random(len(blob))  # noqa: S311 - a repeatable mix, not a secret
    grown, whole = place(tmp_path / "grown", "sess"), place(tmp_path / "whole", "sess")
    written = 0
    steps = 0
    while written < len(blob):
        # Pieces of any size: half a line, half a multi-byte character, many lines.
        piece = blob[written : written + rng.choice([1, 7, 300, 2_000, 40_000])]
        written += len(piece)
        with grown.open("ab") as handle:
            handle.write(piece)
        whole.write_bytes(blob[:written])
        for live in (False, True):
            resumed = agent_transcript.read_timeline(
                agent, "sess", home=tmp_path / "grown", live=live
            )
            kept = dict(agent_transcript._RESUMER._places)
            fresh = _from_the_first_line(agent, tmp_path / "whole", "sess", live)
            agent_transcript._RESUMER._places.update(kept)
            assert resumed == fresh, f"differs after {written} bytes (live={live})"
        steps += 1
    assert steps > 20
    assert resumed is not None and resumed.events


def test_only_what_was_added_is_parsed(tmp_path: Path) -> None:
    path = _claude_path(tmp_path, "sess")
    rows = _claude_rows(60, seed=4)
    path.write_bytes(_blob(rows[:-1]))
    agent_transcript.read_events("claude", "sess", home=tmp_path)
    assert agent_transcript._RESUMER.parsed_bytes == path.stat().st_size

    agent_transcript.read_events("claude", "sess", home=tmp_path)
    assert agent_transcript._RESUMER.parsed_bytes == 0

    line = (json.dumps(rows[-1]) + "\n").encode()
    with path.open("ab") as handle:
        handle.write(line)
    agent_transcript.read_events("claude", "sess", home=tmp_path)
    assert agent_transcript._RESUMER.parsed_bytes == len(line)


def test_a_line_still_being_written_is_read_again_when_it_is_whole(tmp_path: Path) -> None:
    path = _claude_path(tmp_path, "sess")
    first = {
        "type": "user",
        "timestamp": _at(1),
        "uuid": "u",
        "message": {"role": "user", "content": "hello"},
    }
    second = {
        "type": "assistant",
        "timestamp": _at(2),
        "uuid": "a",
        "message": {"id": "m", "content": [{"type": "text", "text": "the answer"}]},
    }
    half = json.dumps(second).encode()
    path.write_bytes((json.dumps(first) + "\n").encode() + half[:40])
    kinds = [e["kind"] for e in agent_transcript.read_events("claude", "sess", home=tmp_path) or []]
    assert "assistant_text" not in kinds

    with path.open("ab") as handle:
        handle.write(half[40:])  # whole, but the CLI has not ended the line yet
    for _ in range(2):  # twice: the unterminated line must not be kept and counted twice
        events = agent_transcript.read_events("claude", "sess", home=tmp_path) or []
        assert [e["payload"].get("text") for e in events if e["kind"] == "assistant_text"] == [
            "the answer"
        ]
    with path.open("ab") as handle:
        handle.write(b"\n")
    events = agent_transcript.read_events("claude", "sess", home=tmp_path) or []
    assert sum(1 for e in events if e["kind"] == "assistant_text") == 1


def test_a_record_that_was_replaced_or_cut_is_read_from_its_first_line(tmp_path: Path) -> None:
    path = _claude_path(tmp_path, "sess")
    path.write_bytes(_blob(_claude_rows(8, seed=5)))
    agent_transcript.read_timeline("claude", "sess", home=tmp_path)

    # Rewritten in place and longer than before: same file, other content.
    other = _blob(_claude_rows(12, seed=6))
    with path.open("r+b") as handle:
        handle.write(other)
        handle.truncate()
    assert agent_transcript.read_timeline("claude", "sess", home=tmp_path) == _from_the_first_line(
        "claude", tmp_path, "sess", False
    )

    # Cut short.
    short = _blob(_claude_rows(3, seed=7))
    with path.open("r+b") as handle:
        handle.write(short)
        handle.truncate()
    agent_transcript.read_timeline("claude", "sess", home=tmp_path)
    assert agent_transcript._RESUMER.parsed_bytes == len(short)

    # Replaced by another file under the same name.
    newer = path.with_suffix(".new")
    newer.write_bytes(_blob(_claude_rows(5, seed=8)))
    os.replace(newer, path)
    assert agent_transcript.read_timeline("claude", "sess", home=tmp_path) == _from_the_first_line(
        "claude", tmp_path, "sess", False
    )


def test_what_a_caller_does_to_its_answer_stays_with_the_caller(tmp_path: Path) -> None:
    path = _claude_path(tmp_path, "sess")
    path.write_bytes(_blob(_claude_rows(6, seed=9)))
    first = agent_transcript.read_events("claude", "sess", home=tmp_path) or []
    untouched = json.loads(json.dumps(first))
    first[0]["payload"]["text"] = "changed by the caller"
    first.clear()
    assert agent_transcript.read_events("claude", "sess", home=tmp_path) == untouched


def test_a_live_read_does_not_change_what_a_settled_read_answers(tmp_path: Path) -> None:
    path = _claude_path(tmp_path, "sess")
    rows = [
        {
            "type": "user",
            "timestamp": _at(1),
            "uuid": "u",
            "message": {"role": "user", "content": "go"},
        },
        {
            "type": "assistant",
            "timestamp": _at(2),
            "uuid": "a",
            "message": {"id": "m", "content": [{"type": "thinking", "thinking": "working on it"}]},
        },
    ]
    path.write_bytes(_blob(rows))
    live = [
        e["kind"]
        for e in agent_transcript.read_events("claude", "sess", home=tmp_path, live=True) or []
    ]
    settled = [
        e["kind"] for e in agent_transcript.read_events("claude", "sess", home=tmp_path) or []
    ]
    again = [
        e["kind"]
        for e in agent_transcript.read_events("claude", "sess", home=tmp_path, live=True) or []
    ]
    assert live == again
    assert live[-1] == "reasoning_delta" and settled[-1] == "turn_finished"


def test_only_so_many_records_keep_their_place() -> None:
    resumer: transcript_resume.Resumer[list[Any]] = transcript_resume.Resumer(kept=2)
    assert list(transcript_resume.rows_of(b'{"a": 1}\nnot json\n[1]\n{"b": 2}')) == [
        {"a": 1},
        {"b": 2},
    ]
    assert resumer._kept == 2


def test_the_oldest_place_is_given_up_first(tmp_path: Path) -> None:
    resumer: transcript_resume.Resumer[list[Any]] = transcript_resume.Resumer(kept=2)
    for name in ("a", "b", "c"):
        path = tmp_path / name
        path.write_text('{"n": 1}\n', encoding="utf-8")
        got = resumer.read(
            path, "k", new_log=list, feed=lambda log, row: log.append(row), copy_of=list
        )
        assert got == [{"n": 1}]
    assert [Path(slot[0]).name for slot in resumer._places] == ["b", "c"]

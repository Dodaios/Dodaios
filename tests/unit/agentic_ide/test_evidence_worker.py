"""The evidence worker answers what an in-process read answers, and sends only what is new."""

from __future__ import annotations

import io
import json
import subprocess
import sys
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from dodaios.agentic_ide import evidence_worker, evidence_worker_client
from dodaios.agentic_ide import session_branches as branches
from dodaios.agentic_ide.evidence_worker import _Thread, apply
from dodaios.agentic_ide.session_branches import CreatedBranch, _Found
from dodaios.agentic_ide.session_pull_requests import Mention
from tests.fakes.busy_agent_threads import BusyThread

#: The worker, reading every record again on each request (no 15 s window).
_EAGER = [
    sys.executable,
    "-c",
    "from dodaios.agentic_ide import session_branches as s, evidence_worker as w; "
    "s._REREAD_S = 0; raise SystemExit(w.main())",
]


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    for args in (("init", "-q", "-b", "main"), ("commit", "-q", "--allow-empty", "-m", "seed")):
        subprocess.run(
            ["git", "-c", "user.email=t@example.invalid", "-c", "user.name=T", *args],
            cwd=tmp_path,
            check=True,
            capture_output=True,
        )
    return tmp_path


@pytest.fixture
def worker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(branches, "_REREAD_S", 0)
    branches._cache.clear()
    evidence_worker_client.enable(_EAGER, log_path=tmp_path / "worker.log")
    yield
    evidence_worker_client.disable()
    branches._cache.clear()


def _call(seq: int, kind: str, call_id: str) -> dict[str, Any]:
    return {"seq": seq, "ts_ms": seq * 1000, "kind": kind, "payload": {"call_id": call_id}}


# ------------------------------------------------------------- the protocol


def test_a_thread_takes_only_tool_calls_and_follows_its_cursor():
    thread = _Thread()
    first = [
        _call(1, "tool_call", "a"),
        _call(2, "assistant_text", "x"),
        _call(3, "tool_result", "a"),
    ]
    assert apply(thread, {"full": True, "after": 0, "to": 3, "events": first})
    assert [event["seq"] for event in thread.events] == [1, 3]
    assert thread.after == 3

    assert not apply(thread, {"after": 2, "to": 4, "events": [_call(4, "tool_call", "b")]})
    assert apply(thread, {"after": 3, "to": 4, "events": [_call(4, "tool_call", "b")]})
    assert [event["seq"] for event in thread.events] == [1, 3, 4]


def test_a_cleared_conversation_drops_the_calls_before_it():
    thread = _Thread()
    calls = [_call(1, "tool_call", "a"), _call(2, "tool_result", "a")]
    apply(thread, {"full": True, "to": 2, "events": calls})
    version = thread.version
    cleared = [_call(5, "conversation_cleared", ""), _call(6, "tool_call", "b")]
    assert apply(thread, {"after": 2, "to": 6, "events": cleared})
    assert [event["seq"] for event in thread.events] == [6]
    assert thread.version > version


def test_found_survives_the_trip_through_json():
    found = _Found(
        candidates=[CreatedBranch("agent/x", "/repo", 12.5, called_at=10.0, confirmed=False)],
        worked=[("/repo", 3.0)],
        pull_requests=[Mention("o/r", 7, ((1.0, 2.0),), (("agent/x", 3.0),))],
        opening_times=(4.0,),
        single_pr_calls=(("o/r", 7, 1.0, 2.0),),
    )
    sent = json.loads(json.dumps(evidence_worker.found_to_json(found)))
    assert evidence_worker_client.found_from_json(sent) == found


def test_a_worker_of_another_protocol_ends_at_once():
    out = io.BytesIO()
    assert evidence_worker.serve(io.BytesIO(b'{"protocol": 999}\n'), out) == 2
    assert out.getvalue() == b""


def test_an_unknown_record_asks_for_the_whole_of_it():
    requests = [
        {"protocol": evidence_worker.PROTOCOL},
        {"id": 1, "op": "evidence", "record": {"history_id": "t"}, "own": True, "after": 4},
    ]
    source = io.BytesIO(b"".join(json.dumps(line).encode() + b"\n" for line in requests))
    out = io.BytesIO()
    assert evidence_worker.serve(source, out) == 0
    replies = [json.loads(line) for line in out.getvalue().splitlines()]
    assert replies == [
        {"ready": True, "protocol": evidence_worker.PROTOCOL},
        {"id": 1, "resend": True},
    ]


# ----------------------------------------------------- the worker process


@pytest.mark.timeout(120)
def test_the_worker_answers_what_a_read_here_answers(repository: Path, worker: None):
    thread = BusyThread("same-answer", repository)
    thread.grow(60)
    record = thread.record()
    for _ in range(3):
        here = branches.local_evidence(record)
        there = branches._evidence(record)
        assert there == here
        assert here.worked  # the record says something, so the comparison does
        thread.grow(5)


@pytest.mark.timeout(120)
def test_a_grown_record_sends_only_its_new_rows(repository: Path, worker: None):
    thread = BusyThread("only-new", repository)
    thread.grow(40)
    asked: list[int] = []
    original = thread.list_events

    def following(after_seq: int = 0) -> list[dict[str, Any]]:
        asked.append(after_seq)
        return original(after_seq)

    record = replace(thread.record(), events_after=following)
    branches._evidence(record)
    thread.grow(2)
    branches._evidence(record)

    assert asked == [0, 80]


@pytest.mark.parametrize("incremental", [True, False])
def test_one_board_refresh_uses_one_consistent_worker_read(
    repository: Path, worker: None, monkeypatch: pytest.MonkeyPatch, incremental: bool,
) -> None:
    from dodaios.agentic_ide import github_link, github_status

    monkeypatch.setattr(github_link, "credential", lambda: None)
    thread = BusyThread("shared-evidence", repository)
    thread.grow(40)
    reads = []

    def follow(after_seq: int = 0) -> list[dict[str, Any]]:
        reads.append(after_seq)
        return thread.list_events(after_seq)

    record = replace(thread.record(), events=follow, events_after=follow if incremental else None)
    github_status.statuses([record])
    assert reads == [0]
    thread.grow(2)
    github_status.statuses([record])
    assert reads == [0, 80 if incremental else 0]


def test_without_a_worker_the_read_happens_here(repository: Path, tmp_path: Path):
    evidence_worker_client.enable(
        [sys.executable, "-c", "raise SystemExit(3)"], log_path=tmp_path / "worker.log"
    )
    try:
        thread = BusyThread("no-worker", repository)
        thread.grow(10)
        record = thread.record()
        assert branches._evidence(record) == branches.local_evidence(record)
    finally:
        evidence_worker_client.disable()
    assert branches.offload is None


@pytest.mark.skipif(sys.platform != "win32", reason="a windowed build without streams is Windows")
def test_a_windowed_build_without_streams_still_answers():
    script = (
        "import sys; sys.stdin = None; sys.stdout = None; "
        "from dodaios.agentic_ide import evidence_worker as w; raise SystemExit(w.main())"
    )
    hello = json.dumps({"protocol": evidence_worker.PROTOCOL}) + "\n"
    done = subprocess.run(
        [sys.executable, "-c", script],
        input=(hello + '{"id": 1, "op": "nope"}\n').encode(),
        capture_output=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout.splitlines()[0])["ready"] is True

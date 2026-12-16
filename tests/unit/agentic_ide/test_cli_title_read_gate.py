"""A CLI's title record is read only when it changed (ADR-0049, item 2).

With twenty agents, reading every record on every check was about a fifth of
the serving process's time. These tests pin the gates that stop that: an
unchanged record is not read again, a missing one is looked up on a backoff
that resets once it appears, a pane and a thread on the same conversation share
one read, Antigravity's shared metadata file is parsed once per change, and a
synchronous read waits for one already in flight instead of reading twice.
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from dodaios.agentic_ide import cli_title
from dodaios.agentic_ide.agent_sessions import ResumeHandle
from dodaios.agentic_ide.session import Terminal

SID = "9a1b2c3d-0000-4000-8000-00000000abcd"
_OLD = time.time() - 3600  # well outside the "just written" window


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(cli_title, "RECHECK_S", 0.0)
    cli_title.reset_for_tests()
    yield
    cli_title.reset_for_tests()


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _count_reads(monkeypatch: pytest.MonkeyPatch, agent: str) -> dict[str, int]:
    """Wrap ``agent``'s resolver and reader so a test can count disk work."""
    counts = {"resolve": 0, "read": 0}
    resolver, reader = cli_title._AGENT_IO[agent]

    def counting_resolver(session_id: str, home: Path | None) -> tuple[Path, ...]:
        counts["resolve"] += 1
        return resolver(session_id, home)

    def counting_reader(source: cli_title._Source, session_id: str, home: Path | None) -> None:
        counts["read"] += 1
        reader(source, session_id, home)

    monkeypatch.setitem(cli_title._AGENT_IO, agent, (counting_resolver, counting_reader))
    return counts


def _write_old(path: Path, text: str, mtime: float = _OLD) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    os.utime(path, (mtime, mtime))


def _grok(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(cli_title.agent_sessions, "_grok_home", lambda home=None: tmp_path)
    monkeypatch.setattr(cli_title, "_account_home", lambda agent, account: None)
    return tmp_path / "sessions" / "proj" / SID / "summary.json"


def test_an_unchanged_record_is_not_read_again(tmp_path, monkeypatch) -> None:
    summary = _grok(tmp_path, monkeypatch)
    _write_old(summary, json.dumps({"session_summary": "First title"}))
    counts = _count_reads(monkeypatch, "grok-build")

    for _ in range(5):
        assert cli_title.read_session_title_now("grok-build", SID) == "First title"
    assert counts == {"resolve": 1, "read": 1}

    # Same size, new mtime: the signature moved, so it is read again.
    _write_old(summary, json.dumps({"session_summary": "Other title"}), mtime=_OLD + 60)
    assert cli_title.read_session_title_now("grok-build", SID) == "Other title"
    assert counts == {"resolve": 1, "read": 2}


def test_a_record_written_just_now_is_not_trusted_by_signature(tmp_path, monkeypatch) -> None:
    summary = _grok(tmp_path, monkeypatch)
    summary.parent.mkdir(parents=True)
    summary.write_text(json.dumps({"session_summary": "Fresh title"}), encoding="utf-8")
    counts = _count_reads(monkeypatch, "grok-build")

    assert cli_title.read_session_title_now("grok-build", SID) == "Fresh title"
    # A rewrite within the filesystem's timestamp granularity can keep size and
    # mtime, so a file this new is read again rather than answered from cache.
    summary.write_text(json.dumps({"session_summary": "Fresh other"}), encoding="utf-8")
    assert cli_title.read_session_title_now("grok-build", SID) == "Fresh other"
    assert counts["read"] == 2


def test_an_unchanged_record_is_read_again_on_the_slow_clock(tmp_path, monkeypatch) -> None:
    summary = _grok(tmp_path, monkeypatch)
    _write_old(summary, json.dumps({"session_summary": "Kept title"}))
    clock = _Clock()
    monkeypatch.setattr(cli_title, "_clock", clock)
    counts = _count_reads(monkeypatch, "grok-build")

    cli_title.read_session_title_now("grok-build", SID)
    clock.now += cli_title.SIG_TTL_S - 1
    cli_title.read_session_title_now("grok-build", SID)
    assert counts["read"] == 1
    clock.now += 2
    cli_title.read_session_title_now("grok-build", SID)
    assert counts["read"] == 2


def test_a_missing_record_backs_off_and_is_found_once_it_appears(tmp_path, monkeypatch) -> None:
    summary = _grok(tmp_path, monkeypatch)
    (tmp_path / "sessions").mkdir()
    clock = _Clock()
    monkeypatch.setattr(cli_title, "_clock", clock)
    counts = _count_reads(monkeypatch, "grok-build")
    source = cli_title._source_for("grok-build", SID, None)

    def check() -> None:
        with source.lock:
            cli_title._refresh(source, "grok-build", SID, None)

    check()
    assert counts["resolve"] == 1
    assert source.backoff == cli_title.MISS_BACKOFF_S

    clock.now += cli_title.MISS_BACKOFF_S - 1
    check()
    assert counts["resolve"] == 1  # still inside the backoff: no glob

    clock.now += 2
    check()
    assert counts["resolve"] == 2
    assert source.backoff == 2 * cli_title.MISS_BACKOFF_S  # doubled

    for _ in range(20):
        clock.now += source.backoff + 1
        check()
    assert source.backoff == cli_title.MISS_BACKOFF_MAX_S  # capped

    _write_old(summary, json.dumps({"session_summary": "Found at last"}))
    clock.now += cli_title.MISS_BACKOFF_MAX_S + 1
    check()
    assert source.title == "Found at last"
    assert (source.backoff, source.retry_at) == (0.0, 0.0)  # reset by the hit


def test_a_synchronous_read_skips_the_backoff(tmp_path, monkeypatch) -> None:
    summary = _grok(tmp_path, monkeypatch)
    (tmp_path / "sessions").mkdir()
    clock = _Clock()
    monkeypatch.setattr(cli_title, "_clock", clock)

    assert cli_title.read_session_title_now("grok-build", SID) == ""
    _write_old(summary, json.dumps({"session_summary": "Named a moment later"}))
    # The turn-end read must find a record the CLI wrote a moment ago.
    assert cli_title.read_session_title_now("grok-build", SID) == "Named a moment later"


def test_an_empty_lookup_re_resolves_only_after_the_backoff(tmp_path, monkeypatch) -> None:
    summary = _grok(tmp_path, monkeypatch)
    _write_old(summary, json.dumps({"session_summary": ""}))
    clock = _Clock()
    monkeypatch.setattr(cli_title, "_clock", clock)
    counts = _count_reads(monkeypatch, "grok-build")
    source = cli_title._source_for("grok-build", SID, None)

    def check() -> None:
        with source.lock:
            cli_title._refresh(source, "grok-build", SID, None)

    check()
    check()
    assert counts == {"resolve": 1, "read": 1}
    clock.now += cli_title.MISS_BACKOFF_S + 1
    check()
    assert counts == {"resolve": 2, "read": 1}  # looked again, file unchanged: not read
    assert source.backoff == 2 * cli_title.MISS_BACKOFF_S

    # A change to the record is read at once, whatever the backoff.
    _write_old(summary, json.dumps({"session_summary": "Now named"}), mtime=_OLD + 60)
    check()
    assert source.title == "Now named"


def test_a_pane_and_a_thread_on_one_conversation_share_one_read(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(cli_title, "_home", lambda term: tmp_path)
    monkeypatch.setattr(cli_title, "_account_home", lambda agent, account: tmp_path)
    record = tmp_path / "projects" / "proj" / f"{SID}.jsonl"
    _write_old(record, json.dumps({"type": "ai-title", "aiTitle": "Shared title"}) + "\n")
    counts = _count_reads(monkeypatch, "claude")
    term = Terminal(
        key="t1", name="T1", agent="claude", display_name="Claude Code", index=0, status="live"
    )
    term.resume = ResumeHandle(kind="claude_session", id=SID, captured_at=0.0)

    assert cli_title.title_for(term) == "Shared title"
    assert cli_title.read_session_title_now("claude", SID) == "Shared title"
    assert counts == {"resolve": 1, "read": 1}

    # Each cache keeps its own eviction: closing the pane leaves the thread's title.
    cli_title.forget(term.key)
    assert cli_title.read_session_title_now("claude", SID) == "Shared title"
    assert counts["read"] == 1


def test_antigravity_metadata_is_parsed_once_for_every_session(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(cli_title, "_account_home", lambda agent, account: tmp_path)
    root = tmp_path / "antigravity-cli"
    (root / "annotations").mkdir(parents=True)
    conversations = {f"agy-{n}": {"summary": {"Title": f"Conversation {n}"}} for n in range(5)}
    _write_old(
        root / "cache" / "conversation_metadata.json",
        json.dumps({"conversations": conversations}),
    )
    parsed = 0
    real_loads = cli_title.json.loads

    def counting_loads(raw: str | bytes, *args: object, **kwargs: object) -> object:
        nonlocal parsed
        if isinstance(raw, str) and '"conversations"' in raw:
            parsed += 1
        return real_loads(raw, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(cli_title.json, "loads", counting_loads)
    for n in range(5):
        assert cli_title.read_session_title_now("antigravity", f"agy-{n}") == f"Conversation {n}"
    assert parsed == 1


def test_a_synchronous_read_waits_for_the_one_in_flight(tmp_path, monkeypatch) -> None:
    summary = _grok(tmp_path, monkeypatch)
    _write_old(summary, json.dumps({"session_summary": "Read once"}))
    started, release = threading.Event(), threading.Event()
    resolver, reader = cli_title._AGENT_IO["grok-build"]
    reads = 0

    def slow_reader(source: cli_title._Source, session_id: str, home: Path | None) -> None:
        nonlocal reads
        reads += 1
        started.set()
        release.wait(5)
        reader(source, session_id, home)

    monkeypatch.setitem(cli_title._AGENT_IO, "grok-build", (resolver, slow_reader))
    results: list[str] = []
    first = threading.Thread(
        target=lambda: results.append(cli_title.read_session_title_now("grok-build", SID))
    )
    first.start()
    assert started.wait(5)
    second = threading.Thread(
        target=lambda: results.append(cli_title.read_session_title_now("grok-build", SID))
    )
    second.start()
    time.sleep(0.05)
    release.set()
    first.join(5)
    second.join(5)

    assert results == ["Read once", "Read once"]
    assert reads == 1

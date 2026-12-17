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
from collections.abc import Callable, Iterator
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
    assert counts["resolve"] == 1  # backoff over, but nothing was added under the root: no glob
    assert source.backoff == 2 * cli_title.MISS_BACKOFF_S  # doubled

    clock.now += cli_title.RESOLVE_FALLBACK_S
    check()
    assert counts["resolve"] == 2  # the long fallback looks anyway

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


def test_an_empty_lookup_never_re_resolves_a_path_that_names_the_session(
    tmp_path, monkeypatch
) -> None:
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
    # The path names the session, so it is never searched again; the file is unchanged: not read.
    assert counts == {"resolve": 1, "read": 1}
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


def _idle_then_prompt(
    monkeypatch: pytest.MonkeyPatch,
    agent: str,
    session_id: str,
    home: Path,
    write_record: Callable[[], None],
) -> float:
    """A pane idle for twenty minutes, then a prompt; when its title showed.

    The pane knows its session id from launch, but the CLI writes its record
    only after the first prompt. The pane is polled every ``RECHECK_S`` the
    way ``title_for`` polls it; it never forces a read.
    """
    clock = _Clock()
    clock.now = 0.0
    monkeypatch.setattr(cli_title, "_clock", clock)
    source = cli_title._source_for(agent, session_id, home)

    def check(epoch: float | None) -> None:
        with source.lock:
            cli_title._refresh(source, agent, session_id, home, epoch=epoch)

    for step in range(0, 1200, 15):
        clock.now = float(step)
        check(None)
    assert source.backoff == cli_title.MISS_BACKOFF_MAX_S  # the idle misses backed off

    write_record()  # the CLI writes its record in answer to the prompt
    for step in range(1200, 1900, 15):
        clock.now = float(step)
        check(1_700_000_000.0)  # the pane's last_submit_at since the prompt
        if source.title:
            return clock.now - 1200
    raise AssertionError("the title never showed")


def test_a_prompt_ends_the_idle_backoff_for_claude(tmp_path, monkeypatch) -> None:
    project = cli_title.agent_sessions._claude_home(tmp_path) / "projects" / "f"
    project.mkdir(parents=True)

    def _write() -> None:
        _write_old(
            project / f"{SID}.jsonl",
            json.dumps({"type": "ai-title", "aiTitle": "Fix login"}) + "\n",
        )

    delay = _idle_then_prompt(monkeypatch, "claude", SID, tmp_path, _write)
    assert delay <= cli_title.MISS_BACKOFF_S  # one poll, not the 600 s idle backoff


def test_a_prompt_ends_the_idle_backoff_for_antigravity(tmp_path, monkeypatch) -> None:
    root = tmp_path / "antigravity-cli"

    def _write() -> None:
        _write_old(root / "annotations" / "agy-1.pbtxt", 'title: "Plan the release"\n')

    delay = _idle_then_prompt(monkeypatch, "antigravity", "agy-1", tmp_path, _write)
    assert delay <= cli_title.MISS_BACKOFF_S


def test_after_a_prompt_misses_stay_on_the_short_backoff(tmp_path, monkeypatch) -> None:
    """A CLI may write its record a while after the prompt: no doubling meanwhile."""
    summary = _grok(tmp_path, monkeypatch)
    (tmp_path / "sessions").mkdir()
    clock = _Clock()
    monkeypatch.setattr(cli_title, "_clock", clock)
    source = cli_title._source_for("grok-build", SID, None)

    def check() -> None:
        with source.lock:
            cli_title._refresh(source, "grok-build", SID, None, epoch=42.0)

    while clock.now < 1000.0 + cli_title.SUBMISSION_WATCH_S - cli_title.MISS_BACKOFF_S:
        check()
        assert source.backoff == cli_title.MISS_BACKOFF_S
        clock.now += cli_title.MISS_BACKOFF_S

    # Long after the prompt, a pane whose CLI wrote nothing backs off again.
    for _ in range(4):
        clock.now += source.backoff + 1
        check()
    assert source.backoff > cli_title.MISS_BACKOFF_S

    _write_old(summary, json.dumps({"session_summary": "Named after a while"}))
    clock.now += source.backoff + 1
    check()
    assert source.title == "Named after a while"


def test_a_pane_passes_its_last_submission_to_the_title_read(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(cli_title, "_home", lambda term: tmp_path)
    clock = _Clock()
    monkeypatch.setattr(cli_title, "_clock", clock)
    term = Terminal(
        key="t1", name="T1", agent="claude", display_name="Claude Code", index=0, status="live"
    )
    term.resume = ResumeHandle(kind="claude_session", id=SID, captured_at=0.0)
    (tmp_path / "projects").mkdir()
    for _ in range(80):  # idle: the misses back off
        assert cli_title.title_for(term) == ""
        clock.now += 15.0

    _write_old(
        tmp_path / "projects" / "proj" / f"{SID}.jsonl",
        json.dumps({"type": "ai-title", "aiTitle": "After the prompt"}) + "\n",
    )
    term.last_submit_at = time.time()
    assert cli_title.title_for(term) == "After the prompt"


def test_warm_thread_title_skips_the_account_store(tmp_path, monkeypatch) -> None:
    summary = _grok(tmp_path, monkeypatch)
    _write_old(summary, json.dumps({"session_summary": "First title"}))
    assert cli_title.read_session_title_now("grok-build", SID) == "First title"
    seats = []
    monkeypatch.setattr(cli_title._reader, "submit", lambda read: read())
    monkeypatch.setattr(cli_title, "_account_home", lambda agent, seat: seats.append(seat))
    monkeypatch.setattr(cli_title, "RECHECK_S", 30.0)
    assert cli_title.session_title("grok-build", SID, "work") == "First title"
    assert seats == []
    monkeypatch.setattr(cli_title, "RECHECK_S", 0.0)
    assert cli_title.session_title("grok-build", SID, "work") == "First title"
    assert seats == ["work"]


def test_sparse_title_scan_keeps_complete_records_in_order(tmp_path) -> None:
    path = tmp_path / "transcript.jsonl"
    source = cli_title._Source(paths=(path,))
    first = (
        b'{"type":"ai-title","aiTitle":"First -title"}\r\n'
        b'{"text":"example ai-title"}\n'
        b'broken-title\n'
        b'{"type":"ai-title","aiTitle":"Second"}\r'
        b'{"type":"custom-title","customTitle":"Mine"}\n'
    )
    tail = b'{"type":"ai-title","aiTitle":"Next"}'
    path.write_bytes(first + tail)
    cli_title._read_claude(source, SID, None)
    assert (source.offset, source.ai_title, source.custom_title) == (len(first), "Second", "Mine")
    with path.open("ab") as handle:
        handle.write(b"\n")
    cli_title._read_claude(source, SID, None)
    assert (source.ai_title, source.custom_title) == ("Next", "Mine")
    path.write_bytes(b'{"type":"custom-title","customTitle":""}\n')
    cli_title._read_claude(source, SID, None)
    assert source.custom_title == ""

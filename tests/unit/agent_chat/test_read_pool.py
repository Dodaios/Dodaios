"""Reads of the chat database run beside its writes.

A starting window asks for the thread list, the newest events and a
conversation's history while running threads append events. With one
connection behind one lock each of these waited for the others.
"""

from __future__ import annotations

import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.read_pool import READERS, ReadPool
from dodaios.agent_chat.store import AgentChatStore


def _store(tmp_path: Path) -> tuple[AgentChatStore, str]:
    store = AgentChatStore(tmp_path / "agent_chat.db")
    sid = store.create_session(provider="claude", model="m", effort="", cwd="/code").session_id
    store.append_event(sid, make_event("user_message", {"text": "first"}))
    store.append_event(sid, make_event("assistant_text", {"text": "answer"}))
    return store, sid


def test_reads_answer_while_a_write_holds_the_store(tmp_path: Path) -> None:
    store, sid = _store(tmp_path)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool, store._lock:
            # The writer's lock is held, as during a long history read or a commit.
            answers = pool.submit(
                lambda: (
                    [s.session_id for s in store.list_sessions()],
                    [e["kind"] for e in store.list_events(sid)],
                    [e["kind"] for e in store.list_events(sid, tail=1)],
                    [e["kind"] for e in store.list_events_of(sid, ("user_message",))],
                    [e["kind"] for e in store.list_events_for_voice_history(sid)],
                    store.last_seqs([sid]),
                    store.last_seq(sid),
                )
            ).result(timeout=10)
        assert answers == (
            [sid],
            ["user_message", "assistant_text"],
            ["assistant_text"],
            ["user_message"],
            ["user_message", "assistant_text"],
            {sid: 2},
            2,
        )
    finally:
        store.close()


def test_a_read_sees_every_write_that_returned(tmp_path: Path) -> None:
    store, sid = _store(tmp_path)
    try:
        for n in range(3, 40):
            store.append_event(sid, make_event("assistant_text", {"text": f"line {n}"}))
            assert store.last_seq(sid) == n
            assert store.list_events(sid, tail=1)[0]["payload"]["text"] == f"line {n}"
        assert store.set_cli_title(sid, "Named by the CLI")
        assert store.list_sessions()[0].cli_title == "Named by the CLI"
    finally:
        store.close()


def test_a_cleared_conversation_starts_at_its_clear_for_a_pooled_read(tmp_path: Path) -> None:
    store, sid = _store(tmp_path)
    try:
        store.append_event(sid, make_event("conversation_cleared"))
        store.append_event(sid, make_event("user_message", {"text": "again"}))
        assert [e["kind"] for e in store.list_events(sid)] == [
            "conversation_cleared",
            "user_message",
        ]
        assert len(store.list_events(sid, include_cleared=True)) == 4
        assert [e["payload"]["text"] for e in store.list_events_of(sid, ("user_message",))] == [
            "again"
        ]
    finally:
        store.close()


def test_many_readers_and_a_writer_at_once(tmp_path: Path) -> None:
    store, sid = _store(tmp_path)
    stop = threading.Event()
    seen: list[int] = []

    def read() -> None:
        while not stop.is_set():
            seen.append(len(store.list_events(sid)))
            store.list_sessions(limit=5, surface="agent")

    try:
        with ThreadPoolExecutor(max_workers=READERS + 3) as pool:
            readers = [pool.submit(read) for _ in range(READERS + 3)]
            for n in range(200):
                store.append_event(sid, make_event("assistant_text", {"text": str(n)}))
            stop.set()
            for reader in readers:
                reader.result(timeout=10)
        assert len(store.list_events(sid)) == 202
        assert seen and all(2 <= count <= 202 for count in seen)
        assert len(store._reads._all) <= READERS
    finally:
        stop.set()
        store.close()


def test_a_database_in_memory_reads_through_its_writer() -> None:
    store = AgentChatStore(":memory:")
    try:
        assert store._reads.separate is False
        sid = store.create_session(provider="claude", model="m", effort="", cwd="/c").session_id
        store.append_event(sid, make_event("user_message", {"text": "hello"}))
        assert [e["kind"] for e in store.list_events(sid)] == ["user_message"]
        with store._reads.reading() as conn:
            assert conn is store._conn
            assert store._lock.locked()
    finally:
        store.close()


def test_a_pooled_connection_cannot_write_and_closes_with_the_store(tmp_path: Path) -> None:
    store, sid = _store(tmp_path)
    with store._reads.reading() as conn:
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("DELETE FROM agent_chat_events")
    store.close()
    with pytest.raises(sqlite3.ProgrammingError):
        store.list_events(sid)


def test_the_pool_reuses_one_connection_for_reads_in_turn(tmp_path: Path) -> None:
    path = tmp_path / "p.db"
    writer = sqlite3.connect(path, check_same_thread=False)
    writer.execute("PRAGMA journal_mode=WAL")
    writer.execute("CREATE TABLE t (n INTEGER)")
    writer.commit()
    pool = ReadPool(str(path), writer, threading.Lock())
    try:
        with pool.reading() as first:
            pass
        with pool.reading() as second:
            assert second is first
    finally:
        pool.close()
        writer.close()

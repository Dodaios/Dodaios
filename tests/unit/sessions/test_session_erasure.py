"""Tests for SessionStore hard erasure (Art. 17 GDPR) and SQLite secure_delete."""

from __future__ import annotations

from pathlib import Path

from dodaios.sessions.store import SessionStore


def test_delete_session_erases_header_turns_and_events(tmp_path: Path) -> None:
    store = SessionStore(tmp_path / "sessions.db")
    store.open()
    try:
        assert store._c.execute("PRAGMA secure_delete").fetchone()[0] == 1

        store.upsert_session(session_id="s-erase", started_ms=1000)
        store.upsert_turn(turn_id="t-1", session_id="s-erase", idx=0, started_ms=1100)
        store.append_event(
            session_id="s-erase",
            turn_id="t-1",
            ts_ms=1200,
            kind="SpeechSpoken",
            payload={"text": "private voice line"},
        )
        store.upsert_session(session_id="s-keep", started_ms=2000)
        store.upsert_turn(turn_id="t-2", session_id="s-keep", idx=0, started_ms=2100)

        assert store.delete_session("s-erase") is True
        assert store.delete_session("s-erase") is False
        assert store.delete_session("") is False

        assert store.get_session("s-erase") is None
        assert store.get_turns("s-erase") == []
        assert store.get_events("s-erase") == []
        assert store.get_session("s-keep") is not None
        assert len(store.get_turns("s-keep")) == 1
    finally:
        store.close()

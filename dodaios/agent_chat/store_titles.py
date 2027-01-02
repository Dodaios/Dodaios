"""Persist a runner's title without overwriting a concurrent manual rename."""

from __future__ import annotations

from typing import Any


def set_cli_title(store: Any, session_id: str, title: str) -> bool:
    cleaned = " ".join(str(title or "").split()).strip()[:120]
    if not cleaned:
        return False
    session = store.get_session(session_id)
    if session is None or session.cli_title == cleaned or not store.title_is_automatic(session):
        return False
    with store._lock:
        updated = store._conn.execute(
            "UPDATE agent_chat_sessions SET cli_title = ? WHERE session_id = ? "
            "AND title = ? AND cleared_seq = ? AND cli_title = ? "
            "AND COALESCE(vendor_session, '') = ? AND created_ms = ?",
            (
                cleaned, session_id, session.title, session.cleared_seq,
                session.cli_title, session.vendor_session or "", session.created_ms,
            ),
        )
        store._conn.commit()
    return updated.rowcount > 0

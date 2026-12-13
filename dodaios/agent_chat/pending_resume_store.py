"""Pending-resume persistence for ``AgentChatStore`` (limit-auto-resume).

One ``agent_chat_pending_resumes`` row per conversation that stopped on a
usage limit: the record is the source of truth (``decision`` defaults to
``'wait'`` at insert, so silence resumes), the deferred card only overrides
it. Same lock/commit discipline as every other chat write.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from typing import Any

from dodaios.agent_chat.events import now_ms


class PendingResumeStoreMixin:
    """SQLite helpers for ``agent_chat_pending_resumes`` rows."""

    _conn: sqlite3.Connection
    _lock: threading.Lock

    @staticmethod
    def _pending_row(r: sqlite3.Row) -> dict[str, Any]:
        try:
            options = json.loads(r["options"] or "[]")
        except (ValueError, TypeError):
            # A damaged options blob must not lose the resume: the card's
            # decision map degrades to "wait", the safe default.
            options = []
        try:
            retry_state = json.loads(r["retry_state"] or "{}")
        except (ValueError, TypeError, KeyError, IndexError):
            # Same rule: a damaged retry blob degrades to "no retry ran".
            retry_state = {}
        return {
            "id": str(r["id"]),
            "session_id": str(r["session_id"]),
            "turn_id": str(r["turn_id"]),
            "provider": str(r["provider"] or ""),
            "runner": str(r["runner"] or ""),
            "seat": str(r["seat"] or ""),
            "model": str(r["model"] or ""),
            "resets_at": float(r["resets_at"]) if r["resets_at"] is not None else None,
            "decision": str(r["decision"] or "wait"),
            "status": str(r["status"] or "waiting"),
            "question_id": str(r["question_id"] or ""),
            "options": options if isinstance(options, list) else [],
            "retry_state": retry_state if isinstance(retry_state, dict) else {},
            "created_ms": int(r["created_ms"]),
            "updated_ms": int(r["updated_ms"]),
        }

    def save_pending_resume(self, record: dict[str, Any]) -> None:
        """Insert one pending resume; ``decision`` defaults to ``'wait'``."""
        ts = now_ms()
        with self._lock:
            self._conn.execute(
                "INSERT INTO agent_chat_pending_resumes "
                "(id, session_id, turn_id, provider, runner, seat, model, "
                "resets_at, decision, status, question_id, options, retry_state, "
                "created_ms, updated_ms) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    str(record["id"]),
                    str(record.get("session_id") or ""),
                    str(record.get("turn_id") or ""),
                    str(record.get("provider") or ""),
                    str(record.get("runner") or ""),
                    str(record.get("seat") or ""),
                    str(record.get("model") or ""),
                    record.get("resets_at"),
                    str(record.get("decision") or "wait"),
                    str(record.get("status") or "waiting"),
                    str(record.get("question_id") or ""),
                    json.dumps(record.get("options") or [], ensure_ascii=False),
                    json.dumps(
                        record.get("retry_state") or {}, ensure_ascii=False
                    ),
                    int(record.get("created_ms") or ts),
                    ts,
                ),
            )
            self._conn.commit()

    def pending_resume(self, resume_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM agent_chat_pending_resumes WHERE id = ?", (resume_id,)
            ).fetchone()
        return self._pending_row(row) if row is not None else None

    def pending_resume_by_question(self, question_id: str) -> dict[str, Any] | None:
        """The pending resume an end-of-turn card belongs to, if any."""
        if not question_id:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM agent_chat_pending_resumes WHERE question_id = ? "
                "ORDER BY updated_ms DESC LIMIT 1",
                (question_id,),
            ).fetchone()
        return self._pending_row(row) if row is not None else None

    def waiting_pending_resume(self, session_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM agent_chat_pending_resumes "
                "WHERE session_id = ? AND status = 'waiting' LIMIT 1",
                (session_id,),
            ).fetchone()
        return self._pending_row(row) if row is not None else None

    def pending_resumes_waiting(self) -> list[dict[str, Any]]:
        """Every resume still waiting, oldest first — the boot re-arm scan."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM agent_chat_pending_resumes WHERE status = 'waiting' "
                "ORDER BY created_ms, rowid"
            ).fetchall()
        return [self._pending_row(r) for r in rows]

    def update_pending_resume(self, resume_id: str, **fields: Any) -> None:
        allowed = {"resets_at", "decision", "status", "question_id", "retry_state"}
        updates = {k: v for k, v in fields.items() if k in allowed}
        if not updates:
            return
        updates["updated_ms"] = now_ms()
        values = []
        for k, v in updates.items():
            if k == "retry_state" and not isinstance(v, str):
                v = json.dumps(v if isinstance(v, dict) else {}, ensure_ascii=False)
            values.append(v)
        with self._lock:
            cols = ", ".join(f"{k} = ?" for k in updates)
            self._conn.execute(
                f"UPDATE agent_chat_pending_resumes SET {cols} WHERE id = ?",  # noqa: S608 — allow-list above
                (*values, resume_id),
            )
            self._conn.commit()

    def supersede_pending_resumes(self, session_id: str, keep_id: str = "") -> None:
        """Mark every OTHER waiting resume of the session stale (one waits at a time)."""
        with self._lock:
            self._conn.execute(
                "UPDATE agent_chat_pending_resumes SET status = 'stale', updated_ms = ? "
                "WHERE session_id = ? AND status = 'waiting' AND id != ?",
                (now_ms(), session_id, keep_id),
            )
            self._conn.commit()

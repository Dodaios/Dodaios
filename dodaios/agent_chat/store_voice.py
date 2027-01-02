"""Bounded voice-call history reads, kept out of ``store.py`` (size ratchet).

Voice calls only keep the newest prose and a short summary of each tool
result. Reading the lead's entire endless conversation with multi-megabyte
tool payloads added seconds to every call start, so this read truncates in
SQL before anything leaves the database.
"""

from __future__ import annotations

from typing import Any

from dodaios.agent_chat import blob_offload, session_reader


class VoiceStoreMixin:
    """Voice-history reads for :class:`~dodaios.agent_chat.store.AgentChatStore`."""

    blobs: blob_offload.BlobStore | None
    _voice: session_reader.ReadConnection

    def list_events_for_voice_history(
        self,
        session_id: str,
        *,
        after_seq: int = 0,
        tail: int = 800,
        tool_result_chars: int = 1024,
    ) -> list[dict[str, Any]]:
        """Bounded tail of events for voice-call context, truncating tool outputs in SQL."""
        cap = max(64, int(tool_result_chars))
        limit = max(0, int(tail))
        with self._voice.read() as conn:
            floor = max(int(after_seq), session_reader.cleared_seq(conn, session_id) - 1)
            rows = conn.execute(
                "SELECT seq, ts_ms, kind, payload FROM ("
                "SELECT seq, ts_ms, kind, "
                "CASE WHEN kind = 'tool_result' AND length(payload) > ? THEN json_object("
                "'call_id', json_extract(payload, '$.call_id'), "
                "'name', json_extract(payload, '$.name'), "
                "'is_error', json_extract(payload, '$.is_error'), "
                "'output', substr(CAST("
                "COALESCE(json_extract(payload, '$.output'), '') AS TEXT), 1, ?)"
                ") ELSE payload END AS payload "
                "FROM agent_chat_events "
                "WHERE session_id = ? AND seq > ? "
                "AND kind IN ("
                "'user_message', 'assistant_text', 'tool_call', 'tool_result', "
                "'turn_started', 'turn_finished', 'agent_message', 'agent_message_status', 'notice'"
                ") "
                "ORDER BY seq DESC LIMIT ?"
                ") ORDER BY seq ASC",
                (cap, cap, session_id, floor, limit),
            ).fetchall()
        return self._decode_event_rows(rows, hydrate=False)

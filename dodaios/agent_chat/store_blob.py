"""Blob-offload integration for the fork's agent-chat store."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from typing import Any

from dodaios.agent_chat import blob_offload, session_reader


class BlobStoreMixin:
    """Hydration and paged history reads for :class:`AgentChatStore`."""

    blobs: blob_offload.BlobStore | None
    _scans: session_reader.ReadConnection
    _opening: session_reader.HistoryReader
    _history: session_reader.HistoryReader

    def preload_events(self, session_id: str) -> list[dict[str, Any]] | None:
        """Only complete small transcripts can seed the sidebar cache."""
        rows = self._opening.preload(session_id)
        return self._decode_event_rows(rows) if rows is not None else None

    def recent_chat_events(self, session_id: str) -> list[dict[str, Any]]:
        """Display-only rows. Never use these to resume a subscription."""
        return self._decode_event_rows(self._opening.recent(session_id))

    def _decode_event_rows(
        self, rows: Sequence[sqlite3.Row], *, hydrate: bool = True
    ) -> list[dict[str, Any]]:
        """Events from rows; ``hydrate=False`` leaves offloaded text as its preview."""
        out: list[dict[str, Any]] = []
        for r in rows:
            try:
                payload = json.loads(r["payload"])
            except (TypeError, ValueError):
                session_reader.log.warning(
                    "agent chat: corrupt event payload at seq %s", r["seq"], exc_info=True
                )
                payload = {}
            if hydrate and isinstance(payload, dict):
                payload = blob_offload.hydrate(payload, self.blobs)
            out.append(
                {
                    "seq": int(r["seq"]),
                    "ts_ms": int(r["ts_ms"]),
                    "kind": r["kind"],
                    "payload": payload,
                }
            )
        return out

    def snapshot_page(self, session_id: str, after: int, through: int) -> tuple[str, int]:
        """One ordered part of a coding thread's initial WebSocket snapshot."""
        return self._history.page(session_id, after, through)

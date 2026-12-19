"""The last explicit chat pick, kept apart from the store's event log.

Moved out of ``store.py`` (which stands at its size limit) together with the
ordered save: a pick saved from the serving loop is written on a worker thread,
and a slow worker must not put an older pick back over a newer one.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
from collections.abc import Iterator
from dataclasses import asdict, dataclass


@dataclass(frozen=True, slots=True)
class ChatSelection:
    """The last explicit Jarvis chat pick, independent of viewed history or voice."""

    provider: str
    model: str = ""
    effort: str = ""
    account_id: str = ""

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


class SelectionMixin:
    """``chat_selection`` and its saves, for :class:`~dodaios.agent_chat.store.AgentChatStore`."""

    _conn: sqlite3.Connection
    _lock: threading.Lock
    _selection_order: Iterator[int]
    #: The order number of the newest pick written; an older one is dropped.
    _last_selection = 0

    def chat_selection(self) -> ChatSelection | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM jarvis_chat_selection WHERE id = 1").fetchone()
            if row is None:
                # Upgrade installs whose last choice exists only in chat history.
                # Agent replies and automatic control turns must not win recency.
                history = self._conn.execute(
                    "SELECT s.provider, s.model, s.effort, s.account_id, e.payload "
                    "FROM agent_chat_sessions s JOIN agent_chat_events e USING (session_id) "
                    "WHERE s.surface = 'jarvis' AND e.kind = 'user_message' "
                    "ORDER BY e.ts_ms DESC, e.seq DESC"
                )
                for previous in history:
                    if (
                        previous["provider"]
                        and json.loads(previous["payload"]).get("origin") != "control"
                    ):
                        row = previous
                        break
        if row is None:
            return None
        return ChatSelection(
            **{key: row[key] for key in ("provider", "model", "effort", "account_id")}
        )

    def save_chat_selection(self, selection: ChatSelection) -> None:
        self._save_selection(selection, next(self._selection_order))

    async def save_chat_selection_async(self, selection: ChatSelection) -> None:
        # Assign order before queuing. A slow worker must not revert a newer pick.
        await asyncio.to_thread(self._save_selection, selection, next(self._selection_order))

    def _save_selection(self, selection: ChatSelection, order: int) -> None:
        if not selection.provider.strip():
            raise ValueError("A chat selection needs a provider")
        with self._lock:
            if order <= self._last_selection:
                return
            self._conn.execute(
                "INSERT INTO jarvis_chat_selection (id, provider, model, effort, account_id) "
                "VALUES (1, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET "
                "provider=excluded.provider, model=excluded.model, "
                "effort=excluded.effort, account_id=excluded.account_id",
                (selection.provider, selection.model, selection.effort, selection.account_id),
            )
            self._conn.commit()
            self._last_selection = order

"""Durable Devin thread and folder-trust persistence helpers for ``AgentChatStore``."""

from __future__ import annotations

import sqlite3
import threading
from dataclasses import dataclass

from dodaios.agent_chat.events import now_ms


@dataclass(frozen=True, slots=True)
class DevinThreadState:
    """Durable Devin choices for one chat, without prompts or credentials."""

    session_id: str
    mode: str = "ask"
    cloud_session_id: str = ""
    cloud_url: str = ""
    cloud_end_confirmed_ms: int = 0
    history_choice: str = ""
    history_decided_through_seq: int = 0
    cloud_git_consent_digest: str = ""
    #: The mode the Devin session was created under; "" predates the column.
    session_mode: str = ""
    updated_ms: int = 0


@dataclass(frozen=True, slots=True)
class DevinFolderTrust:
    """A folder trust decision bound to the exact project-settings digest."""

    folder_key: str
    settings_digest: str
    trusted_ms: int


class DevinStoreMixin:
    """SQLite helpers for Devin thread state and folder-settings trust."""

    _conn: sqlite3.Connection
    _lock: threading.Lock

    @staticmethod
    def _devin_state_from_row(row: sqlite3.Row | None, session_id: str) -> DevinThreadState:
        if row is None:
            return DevinThreadState(session_id=session_id)
        return DevinThreadState(
            session_id=str(row["session_id"]),
            mode=str(row["mode"]),
            cloud_session_id=str(row["cloud_session_id"]),
            cloud_url=str(row["cloud_url"]),
            cloud_end_confirmed_ms=int(row["cloud_end_confirmed_ms"]),
            history_choice=str(row["history_choice"]),
            history_decided_through_seq=int(row["history_decided_through_seq"]),
            cloud_git_consent_digest=str(row["cloud_git_consent_digest"]),
            session_mode=str(row["session_mode"]),
            updated_ms=int(row["updated_ms"]),
        )

    def _migrate_devin_schema(self) -> None:
        """Create the Devin state tables and add columns older ones lack."""
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS devin_thread_state (
                session_id                  TEXT PRIMARY KEY,
                mode                        TEXT NOT NULL DEFAULT 'ask',
                cloud_session_id            TEXT NOT NULL DEFAULT '',
                cloud_url                   TEXT NOT NULL DEFAULT '',
                cloud_end_confirmed_ms      INTEGER NOT NULL DEFAULT 0,
                history_choice              TEXT NOT NULL DEFAULT '',
                history_decided_through_seq INTEGER NOT NULL DEFAULT 0,
                cloud_git_consent_digest    TEXT NOT NULL DEFAULT '',
                session_mode                TEXT NOT NULL DEFAULT '',
                updated_ms                  INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS devin_folder_trust (
                folder_key      TEXT PRIMARY KEY,
                settings_digest TEXT NOT NULL,
                trusted_ms      INTEGER NOT NULL
            );
            """
        )
        cols = {
            row["name"]
            for row in self._conn.execute("PRAGMA table_info(devin_thread_state)").fetchall()
        }
        if "session_mode" not in cols:
            # The mode the Devin session was created under; its toolset is
            # fixed then, so a later mode switch cannot be trusted to widen it.
            self._conn.execute(
                "ALTER TABLE devin_thread_state ADD COLUMN session_mode "
                "TEXT NOT NULL DEFAULT ''"
            )

    def devin_thread_state(self, session_id: str) -> DevinThreadState:
        """Return durable Devin state, using the documented defaults when absent."""
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM devin_thread_state WHERE session_id = ?", (session_id,)
            ).fetchone()
        return self._devin_state_from_row(row, session_id)

    def save_devin_thread_state(
        self,
        session_id: str,
        *,
        mode: str | None = None,
        cloud_session_id: str | None = None,
        cloud_url: str | None = None,
        cloud_end_confirmed_ms: int | None = None,
        history_choice: str | None = None,
        history_decided_through_seq: int | None = None,
        cloud_git_consent_digest: str | None = None,
        session_mode: str | None = None,
    ) -> DevinThreadState:
        """Upsert supplied fields without inferring an end for a cloud session."""
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM devin_thread_state WHERE session_id = ?", (session_id,)
            ).fetchone()
            current = self._devin_state_from_row(row, session_id)
            updated = DevinThreadState(
                session_id=session_id,
                mode=mode if mode is not None else current.mode,
                cloud_session_id=(
                    cloud_session_id if cloud_session_id is not None else current.cloud_session_id
                ),
                cloud_url=cloud_url if cloud_url is not None else current.cloud_url,
                cloud_end_confirmed_ms=(
                    cloud_end_confirmed_ms
                    if cloud_end_confirmed_ms is not None
                    else current.cloud_end_confirmed_ms
                ),
                history_choice=(
                    history_choice if history_choice is not None else current.history_choice
                ),
                history_decided_through_seq=(
                    history_decided_through_seq
                    if history_decided_through_seq is not None
                    else current.history_decided_through_seq
                ),
                cloud_git_consent_digest=(
                    cloud_git_consent_digest
                    if cloud_git_consent_digest is not None
                    else current.cloud_git_consent_digest
                ),
                session_mode=session_mode if session_mode is not None else current.session_mode,
                updated_ms=now_ms(),
            )
            self._conn.execute(
                "INSERT INTO devin_thread_state "
                "(session_id, mode, cloud_session_id, cloud_url, cloud_end_confirmed_ms, "
                "history_choice, history_decided_through_seq, cloud_git_consent_digest, "
                "session_mode, updated_ms) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(session_id) DO UPDATE SET "
                "mode = excluded.mode, cloud_session_id = excluded.cloud_session_id, "
                "cloud_url = excluded.cloud_url, "
                "cloud_end_confirmed_ms = excluded.cloud_end_confirmed_ms, "
                "history_choice = excluded.history_choice, "
                "history_decided_through_seq = excluded.history_decided_through_seq, "
                "cloud_git_consent_digest = excluded.cloud_git_consent_digest, "
                "session_mode = excluded.session_mode, "
                "updated_ms = excluded.updated_ms",
                (
                    updated.session_id,
                    updated.mode,
                    updated.cloud_session_id,
                    updated.cloud_url,
                    updated.cloud_end_confirmed_ms,
                    updated.history_choice,
                    updated.history_decided_through_seq,
                    updated.cloud_git_consent_digest,
                    updated.session_mode,
                    updated.updated_ms,
                ),
            )
            self._conn.commit()
        return updated

    def confirm_devin_cloud_end(self, session_id: str, *, confirmed_ms: int | None = None) -> None:
        """Record an end only after the remote provider explicitly confirms it."""
        self.save_devin_thread_state(
            session_id,
            cloud_end_confirmed_ms=confirmed_ms if confirmed_ms is not None else now_ms(),
        )

    def devin_folder_trust(self, folder_key: str) -> DevinFolderTrust | None:
        """Return the exact settings digest previously trusted for a folder key."""
        with self._lock:
            row = self._conn.execute(
                "SELECT folder_key, settings_digest, trusted_ms FROM devin_folder_trust "
                "WHERE folder_key = ?",
                (folder_key,),
            ).fetchone()
        if row is None:
            return None
        return DevinFolderTrust(
            folder_key=str(row["folder_key"]),
            settings_digest=str(row["settings_digest"]),
            trusted_ms=int(row["trusted_ms"]),
        )

    def save_devin_folder_trust(
        self, folder_key: str, settings_digest: str, *, trusted_ms: int | None = None
    ) -> DevinFolderTrust:
        """Upsert a trust decision for exactly one project-settings digest."""
        trust = DevinFolderTrust(
            folder_key=folder_key,
            settings_digest=settings_digest,
            trusted_ms=trusted_ms if trusted_ms is not None else now_ms(),
        )
        with self._lock:
            self._conn.execute(
                "INSERT INTO devin_folder_trust (folder_key, settings_digest, trusted_ms) "
                "VALUES (?, ?, ?) ON CONFLICT(folder_key) DO UPDATE SET "
                "settings_digest = excluded.settings_digest, trusted_ms = excluded.trusted_ms",
                (trust.folder_key, trust.settings_digest, trust.trusted_ms),
            )
            self._conn.commit()
        return trust

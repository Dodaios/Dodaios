"""The mobile decisions ledger: pending decisions, receipts, dispatch intents.

One SQLite store (``agent_chat/store.py``) holds three tables this module owns:

``mobile_decisions``
    The authoritative pending decision, keyed by opaque ``decision_id`` and
    unique on ``(session_id, source_kind, source_id, generation)`` — the
    source identity plus generation the data model requires, so a re-projected
    card updates in place and a new generation never collides with the old.

``mobile_receipts``
    The once-only reservation: ``(device_id, credential_epoch, operation_id)``
    is unique, so a retried submission returns the SAME receipt and a reused
    operation id with a different payload is a conflict, never a second effect.

``mobile_dispatch_intents``
    What happened after acceptance: ``ready`` → ``dispatching`` →
    ``acknowledged`` | ``uncertain`` | ``expired``. ``recover()`` runs the
    restart rule from the data model: a ``ready`` intent becomes ``expired``
    (nothing may execute later on its own) and a ``dispatching`` one becomes
    ``uncertain`` (reconcile, never blindly replay).

All writes happen inside the store's lock and transaction, so desktop and
phone submissions contend on the same rows (AC-08).
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import uuid
from typing import TYPE_CHECKING, Any

from dodaios.agent_chat.events import now_ms

if TYPE_CHECKING:
    from dodaios.agent_chat.store import AgentChatStore

log = logging.getLogger(__name__)

_MOBILE_SCHEMA = """
-- Mobile decisions V1 (docs/features/mobile-decisions-v1/data-model.md):
-- the authoritative record behind GET /api/mobile/app/decisions. A decision
-- row is registered by source identity + generation; a receipt is the
-- once-only reservation a phone's operation_id buys; the intent tracks what
-- happened to the dispatch after acceptance.
CREATE TABLE IF NOT EXISTS mobile_decisions (
    decision_id    TEXT PRIMARY KEY,
    session_id     TEXT NOT NULL,
    source_kind    TEXT NOT NULL,
    source_id      TEXT NOT NULL,
    generation     INTEGER NOT NULL DEFAULT 0,
    revision       TEXT NOT NULL,
    state          TEXT NOT NULL,
    expires_ms     INTEGER,
    capabilities   TEXT NOT NULL DEFAULT '{}',
    created_ms     INTEGER NOT NULL,
    updated_ms     INTEGER NOT NULL,
    UNIQUE (session_id, source_kind, source_id, generation)
);
CREATE TABLE IF NOT EXISTS mobile_receipts (
    receipt_id       TEXT PRIMARY KEY,
    device_id        TEXT NOT NULL,
    credential_epoch INTEGER NOT NULL,
    operation_id     TEXT NOT NULL,
    decision_id      TEXT NOT NULL,
    revision         TEXT NOT NULL,
    payload_digest   TEXT NOT NULL,
    outcome          TEXT NOT NULL,
    dispatch_state   TEXT NOT NULL,
    accepted_ms      INTEGER NOT NULL,
    UNIQUE (device_id, credential_epoch, operation_id)
);
CREATE TABLE IF NOT EXISTS mobile_dispatch_intents (
    receipt_id        TEXT PRIMARY KEY,
    adapter_identity  TEXT NOT NULL DEFAULT '',
    state             TEXT NOT NULL,
    created_ms        INTEGER NOT NULL,
    updated_ms        INTEGER NOT NULL
);
"""


def ensure_mobile_decision_schema(conn: sqlite3.Connection) -> None:
    """Create the mobile decision, receipt and intent tables when absent."""
    conn.executescript(_MOBILE_SCHEMA)

#: Decision states (contract Decision.state minus transient page states).
DECISION_PENDING = "pending"
DECISION_RESOLVED = "resolved"
DECISION_EXPIRED = "expired"
DECISION_DESKTOP_REQUIRED = "desktop_required"

#: Dispatch intent states (contract Receipt.dispatch_state).
INTENT_READY = "ready"
INTENT_DISPATCHING = "dispatching"
INTENT_ACKNOWLEDGED = "acknowledged"
INTENT_UNCERTAIN = "uncertain"
INTENT_EXPIRED = "expired"

_INTENT_TRANSITIONS = {
    INTENT_READY: {INTENT_DISPATCHING, INTENT_EXPIRED},
    INTENT_DISPATCHING: {INTENT_ACKNOWLEDGED, INTENT_UNCERTAIN, INTENT_EXPIRED},
    INTENT_ACKNOWLEDGED: set(),
    INTENT_UNCERTAIN: set(),
    INTENT_EXPIRED: set(),
}


class LedgerError(Exception):
    """A ledger refusal with the category the route maps to an HTTP status."""

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind  # not_found | conflict | stale | expired


def _digest(payload: Any) -> str:
    """Canonical payload digest: sorted JSON, so key order never matters."""
    try:
        body = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        log.debug("mobile decision_ledger: payload not JSON-serializable, using repr fallback")
        body = repr(payload)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def _row_to_decision(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "decision_id": row["decision_id"],
        "session_id": row["session_id"],
        "source_kind": row["source_kind"],
        "source_id": row["source_id"],
        "generation": row["generation"],
        "revision": row["revision"],
        "state": row["state"],
        "expires_ms": row["expires_ms"],
        "capabilities": json.loads(row["capabilities"] or "{}"),
        "created_ms": row["created_ms"],
        "updated_ms": row["updated_ms"],
    }


def _row_to_receipt(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "receipt_id": row["receipt_id"],
        "device_id": row["device_id"],
        "credential_epoch": row["credential_epoch"],
        "operation_id": row["operation_id"],
        "decision_id": row["decision_id"],
        "revision": row["revision"],
        "payload_digest": row["payload_digest"],
        "outcome": row["outcome"],
        "dispatch_state": row["dispatch_state"],
        "accepted_ms": row["accepted_ms"],
    }


class DecisionLedger:
    """Receipt/intent persistence over an ``AgentChatStore``'s connection."""

    def __init__(self, store: AgentChatStore) -> None:
        self._store = store

    # ------------------------------------------------------------ decisions

    def register_decision(
        self,
        *,
        decision_id: str,
        session_id: str,
        source_kind: str,
        source_id: str,
        revision: str,
        generation: int = 0,
        state: str = DECISION_PENDING,
        expires_ms: int | None = None,
        capabilities: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Upsert the pending decision for one source identity + generation.

        Re-registering the same source with a new ``revision`` updates the row
        in place (the phone's next read sees the new revision and its stale
        submission conflicts). A different ``generation`` is a different row.
        """
        now = now_ms()
        with self._store._lock, self._store._conn:
            self._store._conn.execute(
                """
                INSERT INTO mobile_decisions (
                    decision_id, session_id, source_kind, source_id, generation,
                    revision, state, expires_ms, capabilities, created_ms, updated_ms
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (session_id, source_kind, source_id, generation)
                DO UPDATE SET
                    decision_id = excluded.decision_id,
                    revision = excluded.revision,
                    state = excluded.state,
                    expires_ms = excluded.expires_ms,
                    capabilities = excluded.capabilities,
                    updated_ms = excluded.updated_ms
                """,
                (
                    decision_id,
                    session_id,
                    source_kind,
                    source_id,
                    generation,
                    revision,
                    state,
                    expires_ms,
                    json.dumps(capabilities or {}, sort_keys=True),
                    now,
                    now,
                ),
            )
        found = self.get_decision(decision_id)
        assert found is not None
        return found

    def get_decision(self, decision_id: str) -> dict[str, Any] | None:
        with self._store._lock:
            row = self._store._conn.execute(
                "SELECT * FROM mobile_decisions WHERE decision_id = ?", (decision_id,)
            ).fetchone()
        return _row_to_decision(row) if row else None

    def decision_for_source(
        self, session_id: str, source_kind: str, source_id: str, generation: int = 0
    ) -> dict[str, Any] | None:
        with self._store._lock:
            row = self._store._conn.execute(
                "SELECT * FROM mobile_decisions WHERE session_id = ? "
                "AND source_kind = ? AND source_id = ? AND generation = ?",
                (session_id, source_kind, source_id, generation),
            ).fetchone()
        return _row_to_decision(row) if row else None

    def set_decision_state(self, decision_id: str, state: str) -> bool:
        with self._store._lock, self._store._conn:
            cur = self._store._conn.execute(
                "UPDATE mobile_decisions SET state = ?, updated_ms = ? "
                "WHERE decision_id = ?",
                (state, now_ms(), decision_id),
            )
        return cur.rowcount > 0

    # ------------------------------------------------------------- receipts

    def reserve(
        self,
        *,
        device_id: str,
        credential_epoch: int,
        operation_id: str,
        decision_id: str,
        revision: str,
        payload: Any,
    ) -> tuple[dict[str, Any], bool]:
        """Reserve ``operation_id`` for ``decision_id``; returns ``(receipt, created)``.

        Idempotent on ``(device_id, credential_epoch, operation_id)``: the same
        payload digest returns the existing receipt untouched; a different
        digest is a ``conflict``. Every check and both inserts share one
        transaction under the store lock, so a desktop resolution or a second
        phone cannot slip between validation and commit (AC-08).
        """
        digest = _digest(payload)
        with self._store._lock, self._store._conn:
            existing = self._receipt_row(device_id, credential_epoch, operation_id)
            if existing is not None:
                if existing["payload_digest"] != digest:
                    raise LedgerError(
                        "conflict", "This operation id was already used differently."
                    )
                return _row_to_receipt(existing), False
            decision = self._decision_row(decision_id)
            if decision is None:
                raise LedgerError("not_found", "No such pending decision.")
            if decision["state"] != DECISION_PENDING:
                raise LedgerError("conflict", "This decision is already resolved.")
            if (
                decision["expires_ms"] is not None
                and decision["expires_ms"] <= now_ms()
            ):
                # Inline: the store lock is not reentrant. Commit before
                # raising so the expiry mark survives the rollback.
                self._store._conn.execute(
                    "UPDATE mobile_decisions SET state = ?, updated_ms = ? "
                    "WHERE decision_id = ?",
                    (DECISION_EXPIRED, now_ms(), decision_id),
                )
                self._store._conn.commit()
                raise LedgerError("expired", "This decision expired.")
            if decision["revision"] != revision:
                raise LedgerError("stale", "This decision changed; review it again.")
            receipt_id = uuid.uuid4().hex
            now = now_ms()
            try:
                self._store._conn.execute(
                    """
                    INSERT INTO mobile_receipts (
                        receipt_id, device_id, credential_epoch, operation_id,
                        decision_id, revision, payload_digest, outcome,
                        dispatch_state, accepted_ms
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 'accepted', ?, ?)
                    """,
                    (
                        receipt_id,
                        device_id,
                        credential_epoch,
                        operation_id,
                        decision_id,
                        revision,
                        digest,
                        INTENT_READY,
                        now,
                    ),
                )
                self._store._conn.execute(
                    "INSERT INTO mobile_dispatch_intents "
                    "(receipt_id, state, created_ms, updated_ms) VALUES (?, ?, ?, ?)",
                    (receipt_id, INTENT_READY, now, now),
                )
            except sqlite3.IntegrityError:
                # Lost a race with another writer on the same operation id.
                row = self._receipt_row(device_id, credential_epoch, operation_id)
                if row is not None and row["payload_digest"] == digest:
                    return _row_to_receipt(row), False
                raise LedgerError(
                    "conflict", "This operation id was already used differently."
                ) from None
            row = self._store._conn.execute(
                "SELECT * FROM mobile_receipts WHERE receipt_id = ?", (receipt_id,)
            ).fetchone()
            assert row is not None
            return _row_to_receipt(row), True

    def receipt_for_operation(
        self, device_id: str, credential_epoch: int, operation_id: str
    ) -> dict[str, Any] | None:
        """Read-only reconciliation lookup; never starts a dispatch (AC-09)."""
        with self._store._lock:
            row = self._receipt_row(device_id, credential_epoch, operation_id)
        return _row_to_receipt(row) if row else None

    def get_receipt(self, receipt_id: str) -> dict[str, Any] | None:
        with self._store._lock:
            row = self._store._conn.execute(
                "SELECT * FROM mobile_receipts WHERE receipt_id = ?", (receipt_id,)
            ).fetchone()
        return _row_to_receipt(row) if row else None

    def _receipt_row(
        self, device_id: str, credential_epoch: int, operation_id: str
    ) -> sqlite3.Row | None:
        return self._store._conn.execute(
            "SELECT * FROM mobile_receipts WHERE device_id = ? "
            "AND credential_epoch = ? AND operation_id = ?",
            (device_id, credential_epoch, operation_id),
        ).fetchone()

    def _decision_row(self, decision_id: str) -> sqlite3.Row | None:
        return self._store._conn.execute(
            "SELECT * FROM mobile_decisions WHERE decision_id = ?", (decision_id,)
        ).fetchone()

    # -------------------------------------------------------------- intents

    def intent_for(self, receipt_id: str) -> dict[str, Any] | None:
        with self._store._lock:
            row = self._store._conn.execute(
                "SELECT * FROM mobile_dispatch_intents WHERE receipt_id = ?",
                (receipt_id,),
            ).fetchone()
        if row is None:
            return None
        return {
            "receipt_id": row["receipt_id"],
            "adapter_identity": row["adapter_identity"],
            "state": row["state"],
            "created_ms": row["created_ms"],
            "updated_ms": row["updated_ms"],
        }

    def set_receipt_outcome(self, receipt_id: str, outcome: str) -> bool:
        """Correct the recorded outcome when delivery never happened (422 path)."""
        with self._store._lock, self._store._conn:
            cur = self._store._conn.execute(
                "UPDATE mobile_receipts SET outcome = ? WHERE receipt_id = ?",
                (outcome, receipt_id),
            )
        return cur.rowcount > 0

    def mark_intent(
        self,
        receipt_id: str,
        state: str,
        *,
        adapter_identity: str = "",
        expected: str | None = None,
    ) -> bool:
        """Move an intent along ``_INTENT_TRANSITIONS``; False when not allowed."""
        with self._store._lock, self._store._conn:
            row = self._store._conn.execute(
                "SELECT state FROM mobile_dispatch_intents WHERE receipt_id = ?",
                (receipt_id,),
            ).fetchone()
            if row is None:
                return False
            current = row["state"]
            if state not in _INTENT_TRANSITIONS.get(current, set()):
                return False
            if expected is not None and current != expected:
                return False
            self._store._conn.execute(
                "UPDATE mobile_dispatch_intents SET state = ?, "
                "adapter_identity = CASE WHEN ? != '' THEN ? ELSE adapter_identity END, "
                "updated_ms = ? WHERE receipt_id = ?",
                (state, adapter_identity, adapter_identity, now_ms(), receipt_id),
            )
            self._store._conn.execute(
                "UPDATE mobile_receipts SET dispatch_state = ? WHERE receipt_id = ?",
                (state, receipt_id),
            )
        return True

    def recover(self) -> dict[str, int]:
        """The restart rule: ``ready`` → ``expired``, ``dispatching`` → ``uncertain``.

        A reserved-but-never-dispatched intent must not execute later on its
        own; an interrupted dispatch is reconciled by the caller, never
        blindly replayed. Idempotent — safe to run on every boot.
        """
        now = now_ms()
        with self._store._lock, self._store._conn:
            ready = self._store._conn.execute(
                "SELECT receipt_id FROM mobile_dispatch_intents WHERE state = ?",
                (INTENT_READY,),
            ).fetchall()
            dispatching = self._store._conn.execute(
                "SELECT receipt_id FROM mobile_dispatch_intents WHERE state = ?",
                (INTENT_DISPATCHING,),
            ).fetchall()
            for (receipt_id,) in ready:
                self._store._conn.execute(
                    "UPDATE mobile_dispatch_intents SET state = ?, updated_ms = ? "
                    "WHERE receipt_id = ?",
                    (INTENT_EXPIRED, now, receipt_id),
                )
                self._store._conn.execute(
                    "UPDATE mobile_receipts SET dispatch_state = ? WHERE receipt_id = ?",
                    (INTENT_EXPIRED, receipt_id),
                )
            for (receipt_id,) in dispatching:
                self._store._conn.execute(
                    "UPDATE mobile_dispatch_intents SET state = ?, updated_ms = ? "
                    "WHERE receipt_id = ?",
                    (INTENT_UNCERTAIN, now, receipt_id),
                )
                self._store._conn.execute(
                    "UPDATE mobile_receipts SET dispatch_state = ? WHERE receipt_id = ?",
                    (INTENT_UNCERTAIN, receipt_id),
                )
        return {"expired": len(ready), "uncertain": len(dispatching)}

    def purge(self, older_than_ms: int) -> int:
        """Bounded cleanup: receipts (and their intents) accepted before the cutoff."""
        with self._store._lock, self._store._conn:
            stale = self._store._conn.execute(
                "SELECT receipt_id FROM mobile_receipts WHERE accepted_ms < ?",
                (older_than_ms,),
            ).fetchall()
            for (receipt_id,) in stale:
                self._store._conn.execute(
                    "DELETE FROM mobile_dispatch_intents WHERE receipt_id = ?",
                    (receipt_id,),
                )
                self._store._conn.execute(
                    "DELETE FROM mobile_receipts WHERE receipt_id = ?", (receipt_id,)
                )
        return len(stale)


__all__ = [
    "DECISION_DESKTOP_REQUIRED",
    "DECISION_EXPIRED",
    "DECISION_PENDING",
    "DECISION_RESOLVED",
    "INTENT_ACKNOWLEDGED",
    "INTENT_DISPATCHING",
    "INTENT_EXPIRED",
    "INTENT_READY",
    "INTENT_UNCERTAIN",
    "DecisionLedger",
    "LedgerError",
    "ensure_mobile_decision_schema",
]

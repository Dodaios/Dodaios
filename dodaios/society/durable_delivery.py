"""Atomic SQLite-WAL durable delivery queue with coalesced FIFO drain.

Guarantees:
- Atomic claim-and-ack via ``BEGIN IMMEDIATE`` SQLite transactions (no duplicate
  claims across concurrent workers; claim tokens guard ack/nack against stale
  workers).
- Strict FIFO ordering via monotonic sequence numbers (``seq``), preserved even
  across requeues and stale-claim recoveries.
- Coalesced drain (``drain_coalesced``): arrivals during an in-flight drain
  coalesce into subsequent passes under a single drain loop without dropping or
  reordering messages.
- Post-wait kill-switch recheck: ``kill_switch_check`` is checked before each
  claim AND immediately after every await/backoff before dispatching the next
  message.
- Stale-claim recovery (``recover_stale_claims``) and finalized-room guard
  (``finalize_room``) so closed rooms cannot leak orphaned pending deliveries.
"""
from __future__ import annotations

import asyncio
import inspect
import json
import logging
import sqlite3
import threading
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Literal, cast
from uuid import uuid4

log = logging.getLogger(__name__)

DeliveryStatus = Literal["pending", "claimed", "acked", "failed", "cancelled"]
_VALID_STATUSES: Final[frozenset[str]] = frozenset(
    {"pending", "claimed", "acked", "failed", "cancelled"}
)

KillSwitchCheck = Callable[[], bool | Awaitable[bool]]
DeliverFn = Callable[["DeliveryRecord"], Awaitable[None]]


class RoomFinalizedError(RuntimeError):
    """Raised when attempting to enqueue a delivery into an already finalized room."""

    def __init__(self, room_id: str) -> None:
        self.room_id = room_id
        super().__init__(f"Room {room_id!r} is finalized and cannot accept new deliveries")


@dataclass(frozen=True, slots=True)
class DeliveryRecord:
    """Persisted row in the durable FIFO delivery queue."""

    delivery_id: str
    seq: int
    room_id: str
    sender_id: str
    recipient_id: str
    payload: dict[str, Any]
    status: DeliveryStatus
    claim_token: str | None
    claimed_at: float | None
    attempts: int
    created_at: float
    error: str = ""


@dataclass(frozen=True, slots=True)
class DrainReport:
    """Summary of one coalesced drain execution."""

    delivered_ids: tuple[str, ...]
    failed_ids: tuple[str, ...]
    skipped_finalized_ids: tuple[str, ...]
    halted_by_kill_switch: bool
    passes: int


_SCHEMA_SQL: Final[str] = """
CREATE TABLE IF NOT EXISTS durable_deliveries (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    delivery_id TEXT NOT NULL UNIQUE,
    room_id TEXT NOT NULL,
    sender_id TEXT NOT NULL,
    recipient_id TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    claim_token TEXT,
    claimed_at REAL,
    attempts INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    error TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_durable_deliveries_status_seq
    ON durable_deliveries (status, seq);

CREATE INDEX IF NOT EXISTS idx_durable_deliveries_room_status
    ON durable_deliveries (room_id, status);

CREATE TABLE IF NOT EXISTS finalized_rooms (
    room_id TEXT PRIMARY KEY,
    finalized_at REAL NOT NULL,
    reason TEXT NOT NULL DEFAULT ''
);
"""


def _row_to_record(row: sqlite3.Row) -> DeliveryRecord:
    raw_status = str(row["status"])
    status: DeliveryStatus = (
        cast(DeliveryStatus, raw_status) if raw_status in _VALID_STATUSES else "pending"
    )
    try:
        parsed_payload = json.loads(row["payload_json"])
    except (TypeError, ValueError):
        log.warning(
            "durable_delivery: invalid payload JSON for %s; using empty dict",
            row["delivery_id"],
            exc_info=True,
        )
        parsed_payload = {}
    payload = parsed_payload if isinstance(parsed_payload, dict) else {"value": parsed_payload}
    return DeliveryRecord(
        delivery_id=str(row["delivery_id"]),
        seq=int(row["seq"]),
        room_id=str(row["room_id"]),
        sender_id=str(row["sender_id"]),
        recipient_id=str(row["recipient_id"]),
        payload=payload,
        status=status,
        claim_token=str(row["claim_token"]) if row["claim_token"] is not None else None,
        claimed_at=float(row["claimed_at"]) if row["claimed_at"] is not None else None,
        attempts=int(row["attempts"]),
        created_at=float(row["created_at"]),
        error=str(row["error"] or ""),
    )


async def _check_kill_switch(check: KillSwitchCheck | None) -> bool:
    if check is None:
        return False
    res = check()
    return bool(await res if inspect.isawaitable(res) else res)


class DurableDeliveryQueue:
    """SQLite-WAL backed atomic claim/ack FIFO delivery queue."""

    def __init__(
        self,
        db_path: Path,
        *,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._db_path = Path(db_path)
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._clock = clock
        self._db_lock = threading.RLock()
        self._conn = sqlite3.connect(
            str(self._db_path),
            timeout=10.0,
            isolation_level=None,
            check_same_thread=False,
        )
        self._conn.row_factory = sqlite3.Row
        with self._db_lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.execute("PRAGMA busy_timeout=5000")
            self._conn.executescript(_SCHEMA_SQL)

        self._drain_lock: asyncio.Lock | None = None
        self._drain_loop: asyncio.AbstractEventLoop | None = None
        self._drain_requested = False

    def close(self) -> None:
        """Close the underlying SQLite connection cleanly."""
        with self._db_lock:
            self._conn.close()

    def _ensure_drain_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._drain_lock is None or self._drain_loop is not loop:
            self._drain_lock = asyncio.Lock()
            self._drain_loop = loop
        return self._drain_lock

    def _begin_immediate(self) -> None:
        self._conn.execute("BEGIN IMMEDIATE")

    def enqueue(
        self,
        *,
        room_id: str,
        sender_id: str,
        recipient_id: str,
        payload: Mapping[str, Any],
        delivery_id: str | None = None,
    ) -> DeliveryRecord:
        """Atomically append a pending delivery in strict FIFO order.

        Raises :class:`RoomFinalizedError` if ``room_id`` has been finalized.
        """
        did = (delivery_id or uuid4().hex).strip()
        rid = room_id.strip()
        if not rid:
            raise ValueError("room_id must be non-empty")
        now = float(self._clock())
        payload_json = json.dumps(dict(payload), ensure_ascii=False, sort_keys=True)
        with self._db_lock:
            self._begin_immediate()
            try:
                finalized = self._conn.execute(
                    "SELECT 1 FROM finalized_rooms WHERE room_id = ?", (rid,)
                ).fetchone()
                if finalized is not None:
                    self._conn.execute("ROLLBACK")
                    raise RoomFinalizedError(rid)
                self._conn.execute(
                    """
                    INSERT INTO durable_deliveries (
                        delivery_id, room_id, sender_id, recipient_id,
                        payload_json, status, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, 'pending', ?)
                    """,
                    (did, rid, sender_id.strip(), recipient_id.strip(), payload_json, now),
                )
                row = self._conn.execute(
                    "SELECT * FROM durable_deliveries WHERE delivery_id = ?", (did,)
                ).fetchone()
                self._conn.execute("COMMIT")
            except BaseException:
                if self._conn.in_transaction:
                    self._conn.execute("ROLLBACK")
                raise
        assert row is not None
        return _row_to_record(row)

    def is_room_finalized(self, room_id: str) -> bool:
        """Return True when ``room_id`` has been finalized."""
        with self._db_lock:
            row = self._conn.execute(
                "SELECT 1 FROM finalized_rooms WHERE room_id = ?", (room_id.strip(),)
            ).fetchone()
            return row is not None

    def finalize_room(self, room_id: str, *, reason: str = "closed") -> int:
        """Mark ``room_id`` finalized and cancel all pending/claimed deliveries for it."""
        rid = room_id.strip()
        now = float(self._clock())
        with self._db_lock:
            self._begin_immediate()
            try:
                self._conn.execute(
                    """
                    INSERT INTO finalized_rooms (room_id, finalized_at, reason)
                    VALUES (?, ?, ?)
                    ON CONFLICT(room_id) DO UPDATE SET
                        finalized_at = excluded.finalized_at,
                        reason = excluded.reason
                    """,
                    (rid, now, reason.strip()),
                )
                cur = self._conn.execute(
                    """
                    UPDATE durable_deliveries
                    SET status = 'cancelled',
                        claim_token = NULL,
                        claimed_at = NULL,
                        error = ?
                    WHERE room_id = ? AND status IN ('pending', 'claimed')
                    """,
                    (f"room_finalized:{reason.strip() or 'closed'}", rid),
                )
                cancelled = int(cur.rowcount)
                self._conn.execute("COMMIT")
            except BaseException:
                if self._conn.in_transaction:
                    self._conn.execute("ROLLBACK")
                raise
        return cancelled

    def claim_next(
        self,
        *,
        room_id: str | None = None,
        worker_id: str = "drain",
    ) -> tuple[DeliveryRecord | None, list[str]]:
        """Atomically claim the next pending FIFO delivery.

        Any pending rows belonging to a finalized room are cancelled in-place
        and returned in ``skipped_finalized_ids`` so they never leak or deliver.
        """
        skipped_finalized: list[str] = []
        now = float(self._clock())
        with self._db_lock:
            self._begin_immediate()
            try:
                while True:
                    if room_id is not None:
                        row = self._conn.execute(
                            """
                            SELECT * FROM durable_deliveries
                            WHERE status = 'pending' AND room_id = ?
                            ORDER BY seq ASC
                            LIMIT 1
                            """,
                            (room_id.strip(),),
                        ).fetchone()
                    else:
                        row = self._conn.execute(
                            """
                            SELECT * FROM durable_deliveries
                            WHERE status = 'pending'
                            ORDER BY seq ASC
                            LIMIT 1
                            """
                        ).fetchone()
                    if row is None:
                        self._conn.execute("COMMIT")
                        return None, skipped_finalized

                    candidate_room = str(row["room_id"])
                    candidate_id = str(row["delivery_id"])
                    fin = self._conn.execute(
                        "SELECT reason FROM finalized_rooms WHERE room_id = ?",
                        (candidate_room,),
                    ).fetchone()
                    if fin is not None:
                        self._conn.execute(
                            """
                            UPDATE durable_deliveries
                            SET status = 'cancelled',
                                claim_token = NULL,
                                claimed_at = NULL,
                                error = ?
                            WHERE delivery_id = ? AND status = 'pending'
                            """,
                            (f"room_finalized:{fin['reason'] or 'closed'}", candidate_id),
                        )
                        skipped_finalized.append(candidate_id)
                        continue

                    token = f"{worker_id}:{uuid4().hex}"
                    self._conn.execute(
                        """
                        UPDATE durable_deliveries
                        SET status = 'claimed',
                            claim_token = ?,
                            claimed_at = ?,
                            attempts = attempts + 1
                        WHERE delivery_id = ? AND status = 'pending'
                        """,
                        (token, now, candidate_id),
                    )
                    claimed_row = self._conn.execute(
                        "SELECT * FROM durable_deliveries WHERE delivery_id = ?",
                        (candidate_id,),
                    ).fetchone()
                    self._conn.execute("COMMIT")
                    assert claimed_row is not None
                    return _row_to_record(claimed_row), skipped_finalized
            except BaseException:
                if self._conn.in_transaction:
                    self._conn.execute("ROLLBACK")
                raise

    def ack(self, delivery_id: str, *, claim_token: str) -> bool:
        """Atomically mark a claimed delivery as acknowledged (only if token matches)."""
        with self._db_lock:
            self._begin_immediate()
            try:
                cur = self._conn.execute(
                    """
                    UPDATE durable_deliveries
                    SET status = 'acked', error = ''
                    WHERE delivery_id = ? AND status = 'claimed' AND claim_token = ?
                    """,
                    (delivery_id, claim_token),
                )
                ok = int(cur.rowcount) == 1
                self._conn.execute("COMMIT")
            except BaseException:
                if self._conn.in_transaction:
                    self._conn.execute("ROLLBACK")
                raise
        return ok

    def nack(
        self,
        delivery_id: str,
        *,
        claim_token: str,
        error: str = "",
        requeue: bool = True,
    ) -> bool:
        """Release a claimed delivery back to pending (keeping FIFO seq) or mark failed."""
        next_status = "pending" if requeue else "failed"
        with self._db_lock:
            self._begin_immediate()
            try:
                cur = self._conn.execute(
                    """
                    UPDATE durable_deliveries
                    SET status = ?,
                        claim_token = NULL,
                        claimed_at = NULL,
                        error = ?
                    WHERE delivery_id = ? AND status = 'claimed' AND claim_token = ?
                    """,
                    (next_status, error.strip(), delivery_id, claim_token),
                )
                ok = int(cur.rowcount) == 1
                self._conn.execute("COMMIT")
            except BaseException:
                if self._conn.in_transaction:
                    self._conn.execute("ROLLBACK")
                raise
        return ok

    def recover_stale_claims(self, timeout_s: float) -> list[str]:
        """Recover claims older than ``timeout_s`` (requeue or cancel if room finalized)."""
        cutoff = float(self._clock()) - max(0.0, float(timeout_s))
        recovered: list[str] = []
        with self._db_lock:
            self._begin_immediate()
            try:
                rows = self._conn.execute(
                    """
                    SELECT d.delivery_id, d.room_id, f.reason AS finalized_reason
                    FROM durable_deliveries d
                    LEFT JOIN finalized_rooms f ON f.room_id = d.room_id
                    WHERE d.status = 'claimed'
                      AND d.claimed_at IS NOT NULL
                      AND d.claimed_at <= ?
                    ORDER BY d.seq ASC
                    """,
                    (cutoff,),
                ).fetchall()
                for row in rows:
                    did = str(row["delivery_id"])
                    if row["finalized_reason"] is not None:
                        self._conn.execute(
                            """
                            UPDATE durable_deliveries
                            SET status = 'cancelled',
                                claim_token = NULL,
                                claimed_at = NULL,
                                error = ?
                            WHERE delivery_id = ? AND status = 'claimed'
                            """,
                            (f"room_finalized:{row['finalized_reason'] or 'closed'}", did),
                        )
                    else:
                        self._conn.execute(
                            """
                            UPDATE durable_deliveries
                            SET status = 'pending',
                                claim_token = NULL,
                                claimed_at = NULL
                            WHERE delivery_id = ? AND status = 'claimed'
                            """,
                            (did,),
                        )
                    recovered.append(did)
                self._conn.execute("COMMIT")
            except BaseException:
                if self._conn.in_transaction:
                    self._conn.execute("ROLLBACK")
                raise
        return recovered

    def get(self, delivery_id: str) -> DeliveryRecord | None:
        """Fetch a single delivery record by ID."""
        with self._db_lock:
            row = self._conn.execute(
                "SELECT * FROM durable_deliveries WHERE delivery_id = ?", (delivery_id,)
            ).fetchone()
            return _row_to_record(row) if row is not None else None

    def pending_count(self, *, room_id: str | None = None) -> int:
        """Count currently pending deliveries."""
        with self._db_lock:
            if room_id is not None:
                row = self._conn.execute(
                    "SELECT COUNT(*) FROM durable_deliveries "
                    "WHERE status = 'pending' AND room_id = ?",
                    (room_id.strip(),),
                ).fetchone()
            else:
                row = self._conn.execute(
                    "SELECT COUNT(*) FROM durable_deliveries WHERE status = 'pending'"
                ).fetchone()
            return int(row[0]) if row is not None else 0

    def list_records(self, *, status: DeliveryStatus | None = None) -> list[DeliveryRecord]:
        """Return persisted delivery records in strict FIFO sequence order."""
        with self._db_lock:
            if status is not None:
                rows = self._conn.execute(
                    "SELECT * FROM durable_deliveries WHERE status = ? ORDER BY seq ASC",
                    (status,),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM durable_deliveries ORDER BY seq ASC"
                ).fetchall()
            return [_row_to_record(r) for r in rows]

    async def drain_coalesced(
        self,
        deliver_fn: DeliverFn,
        *,
        room_id: str | None = None,
        kill_switch_check: KillSwitchCheck | None = None,
        backoff_s: float = 0.0,
        stale_claim_timeout_s: float | None = None,
        sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
        worker_id: str = "drain",
    ) -> DrainReport:
        """Drain pending deliveries in strict FIFO order with coalescing and kill-switch checks.

        When another caller triggers ``drain_coalesced`` while a drain is active,
        it marks ``_drain_requested`` and returns immediately; the active owner
        loops again after finishing its pass so no message is dropped or reordered.
        After every await/backoff, ``kill_switch_check`` is re-checked before
        claiming or dispatching the next delivery.
        """
        lock = self._ensure_drain_lock()
        self._drain_requested = True
        if lock.locked():
            return DrainReport(
                delivered_ids=(),
                failed_ids=(),
                skipped_finalized_ids=(),
                halted_by_kill_switch=False,
                passes=0,
            )

        delivered: list[str] = []
        failed: list[str] = []
        skipped_finalized: list[str] = []
        halted = False
        passes = 0

        async with lock:
            while self._drain_requested:
                self._drain_requested = False
                passes += 1
                if stale_claim_timeout_s is not None:
                    self.recover_stale_claims(stale_claim_timeout_s)

                while True:
                    if await _check_kill_switch(kill_switch_check):
                        halted = True
                        break

                    record, skipped = self.claim_next(room_id=room_id, worker_id=worker_id)
                    skipped_finalized.extend(skipped)
                    if record is None:
                        break
                    assert record.claim_token is not None

                    if backoff_s > 0.0:
                        await sleep_fn(backoff_s)
                        if await _check_kill_switch(kill_switch_check):
                            # Requeue preserving original FIFO seq before halting.
                            self.nack(
                                record.delivery_id,
                                claim_token=record.claim_token,
                                error="kill_switch_engaged",
                                requeue=True,
                            )
                            halted = True
                            break

                    if self.is_room_finalized(record.room_id):
                        self.finalize_room(record.room_id)
                        skipped_finalized.append(record.delivery_id)
                        continue

                    try:
                        await deliver_fn(record)
                    except Exception as exc:  # noqa: BLE001 — persist failure and keep draining
                        log.warning(
                            "durable_delivery: delivery %s failed: %s",
                            record.delivery_id,
                            exc,
                            exc_info=True,
                        )
                        self.nack(
                            record.delivery_id,
                            claim_token=record.claim_token,
                            error=str(exc),
                            requeue=False,
                        )
                        failed.append(record.delivery_id)
                    else:
                        self.ack(record.delivery_id, claim_token=record.claim_token)
                        delivered.append(record.delivery_id)

                    # Post-wait kill-switch recheck before advancing to next item.
                    if await _check_kill_switch(kill_switch_check):
                        halted = True
                        break

                if halted:
                    self._drain_requested = False
                    break

        return DrainReport(
            delivered_ids=tuple(delivered),
            failed_ids=tuple(failed),
            skipped_finalized_ids=tuple(skipped_finalized),
            halted_by_kill_switch=halted,
            passes=passes,
        )


__all__ = [
    "DeliverFn",
    "DeliveryRecord",
    "DeliveryStatus",
    "DrainReport",
    "DurableDeliveryQueue",
    "KillSwitchCheck",
    "RoomFinalizedError",
]

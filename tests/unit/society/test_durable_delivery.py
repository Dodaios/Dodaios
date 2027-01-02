"""Tests for SQLite-WAL atomic durable delivery queue and coalesced FIFO drain."""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from dodaios.society.durable_delivery import (
    DeliveryRecord,
    DurableDeliveryQueue,
    RoomFinalizedError,
)


def test_atomic_claim_ack_nack_and_wal_persistence(tmp_path: Path) -> None:
    now = [1000.0]
    db = tmp_path / "durable.db"
    q = DurableDeliveryQueue(db, clock=lambda: now[0])
    try:
        r1 = q.enqueue(room_id="room-1", sender_id="a", recipient_id="b", payload={"n": 1})
        r2 = q.enqueue(room_id="room-1", sender_id="a", recipient_id="b", payload={"n": 2})
        assert r1.seq < r2.seq
        assert q.pending_count() == 2

        claimed1, skipped1 = q.claim_next(worker_id="w1")
        assert skipped1 == []
        assert claimed1 is not None
        assert claimed1.delivery_id == r1.delivery_id
        assert claimed1.attempts == 1
        assert claimed1.claim_token is not None

        # Wrong token cannot ack or nack
        bad_token = "wrong-token"  # noqa: S105
        assert q.ack(claimed1.delivery_id, claim_token=bad_token) is False
        assert q.nack(claimed1.delivery_id, claim_token=bad_token) is False

        # Second claim gets r2, never double-claims r1
        claimed2, _ = q.claim_next(worker_id="w2")
        assert claimed2 is not None
        assert claimed2.delivery_id == r2.delivery_id

        # Requeue r1 preserves original FIFO seq ahead of r2 if r2 is also requeued
        assert q.nack(claimed1.delivery_id, claim_token=claimed1.claim_token, requeue=True) is True
        assert q.ack(claimed2.delivery_id, claim_token=claimed2.claim_token or "") is True
    finally:
        q.close()

    # Reopen from disk — WAL persistence keeps exact states
    reopened = DurableDeliveryQueue(db, clock=lambda: now[0])
    try:
        rec1 = reopened.get(r1.delivery_id)
        rec2 = reopened.get(r2.delivery_id)
        assert rec1 is not None and rec1.status == "pending"
        assert rec2 is not None and rec2.status == "acked"
    finally:
        reopened.close()


def test_recover_stale_claims_and_finalized_room_guard(tmp_path: Path) -> None:
    now = [2000.0]
    q = DurableDeliveryQueue(tmp_path / "stale.db", clock=lambda: now[0])
    try:
        r1 = q.enqueue(room_id="room-live", sender_id="a", recipient_id="b", payload={"n": 1})
        r2 = q.enqueue(room_id="room-live", sender_id="a", recipient_id="b", payload={"n": 2})
        r3 = q.enqueue(room_id="room-closed", sender_id="a", recipient_id="b", payload={"n": 3})

        c1, _ = q.claim_next(room_id="room-live")
        assert c1 is not None and c1.delivery_id == r1.delivery_id

        # Before timeout: not stale yet
        now[0] = 2020.0
        assert q.recover_stale_claims(timeout_s=30.0) == []

        # After timeout: r1 returns to pending with original FIFO seq ahead of r2
        now[0] = 2035.0
        recovered = q.recover_stale_claims(timeout_s=30.0)
        assert recovered == [r1.delivery_id]

        next_claim, _ = q.claim_next(room_id="room-live")
        assert next_claim is not None
        assert next_claim.delivery_id == r1.delivery_id
        assert next_claim.attempts == 2
        assert q.get(r2.delivery_id) is not None

        # Finalize room-closed -> cancels pending r3 and rejects new enqueues
        cancelled = q.finalize_room("room-closed", reason="settled")
        assert cancelled == 1
        rec3 = q.get(r3.delivery_id)
        assert rec3 is not None and rec3.status == "cancelled"
        assert q.is_room_finalized("room-closed") is True

        with pytest.raises(RoomFinalizedError):
            q.enqueue(room_id="room-closed", sender_id="a", recipient_id="b", payload={"n": 4})
    finally:
        q.close()


@pytest.mark.asyncio
async def test_coalesced_fifo_drain_never_drops_or_reorders_concurrent_arrivals(
    tmp_path: Path,
) -> None:
    q = DurableDeliveryQueue(tmp_path / "coalesce.db")
    try:
        q.enqueue(room_id="r1", sender_id="s", recipient_id="t", payload={"i": 1}, delivery_id="m1")
        q.enqueue(room_id="r1", sender_id="s", recipient_id="t", payload={"i": 2}, delivery_id="m2")

        delivered_order: list[str] = []
        second_trigger_report = None

        async def deliver(rec: DeliveryRecord) -> None:
            nonlocal second_trigger_report
            delivered_order.append(rec.delivery_id)
            if rec.delivery_id == "m1":
                # New messages arrive while drain is active, and another caller triggers drain
                q.enqueue(
                    room_id="r1",
                    sender_id="s",
                    recipient_id="t",
                    payload={"i": 3},
                    delivery_id="m3",
                )
                q.enqueue(
                    room_id="r1",
                    sender_id="s",
                    recipient_id="t",
                    payload={"i": 4},
                    delivery_id="m4",
                )
                second_trigger_report = await q.drain_coalesced(deliver)
            await asyncio.sleep(0)

        report = await q.drain_coalesced(deliver)

        assert second_trigger_report is not None
        assert second_trigger_report.passes == 0  # coalesced into active drain
        assert delivered_order == ["m1", "m2", "m3", "m4"]
        assert report.delivered_ids == ("m1", "m2", "m3", "m4")
        assert report.passes >= 2
        assert q.pending_count() == 0
    finally:
        q.close()


@pytest.mark.asyncio
async def test_post_wait_kill_switch_recheck_halts_before_next_dispatch(
    tmp_path: Path,
) -> None:
    q = DurableDeliveryQueue(tmp_path / "kill.db")
    try:
        q.enqueue(room_id="r1", sender_id="s", recipient_id="t", payload={"i": 1}, delivery_id="k1")
        q.enqueue(room_id="r1", sender_id="s", recipient_id="t", payload={"i": 2}, delivery_id="k2")
        q.enqueue(room_id="r1", sender_id="s", recipient_id="t", payload={"i": 3}, delivery_id="k3")

        kill_engaged = [False]
        dispatched: list[str] = []

        async def sleep_and_trip(_delay: float) -> None:
            # Trip kill switch DURING backoff wait for k2 (after k1 succeeded)
            if len(dispatched) == 1:
                kill_engaged[0] = True

        async def deliver(rec: DeliveryRecord) -> None:
            dispatched.append(rec.delivery_id)

        report = await q.drain_coalesced(
            deliver,
            kill_switch_check=lambda: kill_engaged[0],
            backoff_s=0.05,
            sleep_fn=sleep_and_trip,
        )

        assert report.halted_by_kill_switch is True
        assert dispatched == ["k1"]
        assert report.delivered_ids == ("k1",)
        # k2 was requeued cleanly in pending state preserving FIFO order ahead of k3
        k2 = q.get("k2")
        k3 = q.get("k3")
        assert k2 is not None and k2.status == "pending"
        assert k3 is not None and k3.status == "pending"
        assert k2.seq < k3.seq
    finally:
        q.close()

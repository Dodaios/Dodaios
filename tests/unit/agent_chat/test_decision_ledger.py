"""TP-06/TP-07: unique operations, transactional reservation, recovery, cleanup."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from dodaios.agent_chat.decision_ledger import (
    INTENT_ACKNOWLEDGED,
    INTENT_DISPATCHING,
    INTENT_EXPIRED,
    INTENT_READY,
    INTENT_UNCERTAIN,
    DecisionLedger,
    LedgerError,
)
from dodaios.agent_chat.events import now_ms
from dodaios.agent_chat.store import AgentChatStore


@pytest.fixture
def ledger(tmp_path: Path) -> DecisionLedger:
    return DecisionLedger(AgentChatStore(tmp_path / "chat.db"))


def _decision(ledger: DecisionLedger, **over) -> dict:
    kwargs = {
        "decision_id": "d1",
        "session_id": "s1",
        "source_kind": "question",
        "source_id": "q1",
        "revision": "r1",
        "capabilities": {"answer": True},
    }
    kwargs.update(over)
    return ledger.register_decision(**kwargs)


def _reserve(ledger: DecisionLedger, **over):
    kwargs = {
        "device_id": "dev1",
        "credential_epoch": 1,
        "operation_id": "op-1",
        "decision_id": "d1",
        "revision": "r1",
        "payload": {"answers": [{"index": 0}]},
    }
    kwargs.update(over)
    return ledger.reserve(**kwargs)


def test_tables_survive_a_reopen(tmp_path: Path) -> None:
    path = tmp_path / "chat.db"
    first = DecisionLedger(AgentChatStore(path))
    _decision(first)
    receipt, _ = _reserve(first)
    again = DecisionLedger(AgentChatStore(path))
    assert again.get_decision("d1")["revision"] == "r1"
    assert again.get_receipt(receipt["receipt_id"])["operation_id"] == "op-1"
    assert again.intent_for(receipt["receipt_id"])["state"] == INTENT_READY


def test_register_upserts_by_source_identity(ledger: DecisionLedger) -> None:
    _decision(ledger)
    _decision(ledger, decision_id="d2", revision="r2")
    rows = ledger._store._conn.execute(
        "SELECT COUNT(*) AS n FROM mobile_decisions"
    ).fetchone()
    assert rows["n"] == 1
    assert ledger.get_decision("d2")["revision"] == "r2"
    # A new generation is a different decision, not an overwrite.
    _decision(ledger, decision_id="d3", generation=1)
    assert ledger.get_decision("d3")["generation"] == 1


def test_reserve_is_idempotent_and_conflicts_on_a_different_payload(
    ledger: DecisionLedger,
) -> None:
    _decision(ledger)
    receipt, created = _reserve(ledger)
    assert created and receipt["outcome"] == "accepted"
    assert receipt["dispatch_state"] == INTENT_READY
    # Same operation + same payload: the same receipt, no second effect.
    again, created_again = _reserve(ledger)
    assert not created_again and again["receipt_id"] == receipt["receipt_id"]
    # Same operation + different payload: conflict, never a second reservation.
    with pytest.raises(LedgerError) as exc:
        _reserve(ledger, payload={"answers": [{"index": 1}]})
    assert exc.value.kind == "conflict"
    # A different operation id on the same decision reserves independently.
    other, _ = _reserve(ledger, operation_id="op-2")
    assert other["receipt_id"] != receipt["receipt_id"]


def test_reserve_rejects_unknown_stale_resolved_and_expired(
    ledger: DecisionLedger,
) -> None:
    with pytest.raises(LedgerError) as missing:
        _reserve(ledger)
    assert missing.value.kind == "not_found"

    _decision(ledger)
    with pytest.raises(LedgerError) as stale:
        _reserve(ledger, revision="old")
    assert stale.value.kind == "stale"

    ledger.set_decision_state("d1", "resolved")
    with pytest.raises(LedgerError) as resolved:
        _reserve(ledger)
    assert resolved.value.kind == "conflict"

    _decision(ledger, decision_id="d2", source_id="q2", expires_ms=now_ms() - 1)
    with pytest.raises(LedgerError) as expired:
        _reserve(ledger, decision_id="d2")
    assert expired.value.kind == "expired"
    assert ledger.get_decision("d2")["state"] == "expired"


def test_concurrent_reserves_produce_exactly_one_receipt(
    ledger: DecisionLedger,
) -> None:
    _decision(ledger)
    results: list[tuple[dict, bool]] = []
    errors: list[LedgerError] = []

    def worker() -> None:
        try:
            results.append(_reserve(ledger))
        except LedgerError as exc:
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    receipt_ids = {r["receipt_id"] for r, _ in results}
    assert len(receipt_ids) == 1
    assert sum(1 for _, created in results if created) == 1


def test_intent_transitions_and_recover(ledger: DecisionLedger) -> None:
    _decision(ledger)
    receipt, _ = _reserve(ledger)
    rid = receipt["receipt_id"]
    # ready -> dispatching -> acknowledged; no skipping, no resurrection.
    assert ledger.mark_intent(rid, INTENT_ACKNOWLEDGED) is False
    assert ledger.mark_intent(rid, INTENT_DISPATCHING, adapter_identity="cli")
    assert ledger.intent_for(rid)["adapter_identity"] == "cli"
    assert ledger.mark_intent(rid, INTENT_ACKNOWLEDGED)
    assert ledger.mark_intent(rid, INTENT_READY) is False
    assert ledger.get_receipt(rid)["dispatch_state"] == INTENT_ACKNOWLEDGED

    # A second reservation left ready simulates a crash before dispatch.
    _reserve(ledger, operation_id="op-2")
    receipt2 = ledger.receipt_for_operation("dev1", 1, "op-2")
    # A third one interrupted mid-dispatch.
    _reserve(ledger, operation_id="op-3")
    receipt3 = ledger.receipt_for_operation("dev1", 1, "op-3")
    ledger.mark_intent(receipt3["receipt_id"], INTENT_DISPATCHING)

    counts = ledger.recover()
    assert counts == {"expired": 1, "uncertain": 1}
    assert ledger.intent_for(receipt2["receipt_id"])["state"] == INTENT_EXPIRED
    assert ledger.intent_for(receipt3["receipt_id"])["state"] == INTENT_UNCERTAIN
    # The acknowledged one is untouched; recover is idempotent.
    assert ledger.intent_for(rid)["state"] == INTENT_ACKNOWLEDGED
    assert ledger.recover() == {"expired": 0, "uncertain": 0}


def test_receipt_lookup_is_read_only(ledger: DecisionLedger) -> None:
    _decision(ledger)
    receipt, _ = _reserve(ledger)
    found = ledger.receipt_for_operation("dev1", 1, "op-1")
    assert found is not None and found["receipt_id"] == receipt["receipt_id"]
    # Wrong epoch or device sees nothing — receipts are scoped to the grant.
    assert ledger.receipt_for_operation("dev1", 2, "op-1") is None
    assert ledger.receipt_for_operation("dev2", 1, "op-1") is None
    assert ledger.receipt_for_operation("dev1", 1, "nope") is None


def test_purge_removes_only_old_receipts(ledger: DecisionLedger) -> None:
    _decision(ledger)
    _reserve(ledger, operation_id="old-op")
    old = ledger.receipt_for_operation("dev1", 1, "old-op")
    ledger._store._conn.execute(
        "UPDATE mobile_receipts SET accepted_ms = 1 WHERE receipt_id = ?",
        (old["receipt_id"],),
    )
    ledger._store._conn.commit()
    _reserve(ledger, operation_id="new-op")
    assert ledger.purge(now_ms()) == 1
    assert ledger.receipt_for_operation("dev1", 1, "old-op") is None
    assert ledger.intent_for(old["receipt_id"]) is None
    assert ledger.receipt_for_operation("dev1", 1, "new-op") is not None

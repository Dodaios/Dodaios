import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest

from dodaios.core.nelson_receipts import ReceiptConflict, ReceiptLedger, State


@pytest.fixture
def ledger(tmp_path):
    return ReceiptLedger(tmp_path / "receipts.sqlite3")


DIGEST = bytes(32)


def reserve(ledger, generation, op="op"):
    return ledger.reserve("scope", "session", op, DIGEST, generation)


def test_duplicate_reservation_and_conflict(ledger):
    gen = ledger.activate("scope", "session")
    assert reserve(ledger, gen) is State.RESERVED
    assert ledger.claim("scope", "session", "op", gen)
    assert reserve(ledger, gen) is State.DISPATCHING
    assert not ledger.claim("scope", "session", "op", gen)
    with pytest.raises(ReceiptConflict):
        ledger.reserve("scope", "session", "op", bytes([1]) * 32, gen)


def test_cancel_invalidates_pending_and_dispatched(ledger):
    gen = ledger.activate("scope", "session")
    reserve(ledger, gen, "queued")
    reserve(ledger, gen, "sent")
    assert ledger.claim("scope", "session", "sent", gen)
    assert ledger.cancel("scope", "session", gen)
    assert reserve(ledger, gen, "queued") is State.CANCELLED
    assert reserve(ledger, gen, "sent") is State.UNCERTAIN
    assert not ledger.claim("scope", "session", "queued", gen)
    assert not ledger.complete("scope", "session", "sent", gen, State.VERIFIED)
    with pytest.raises(ReceiptConflict):
        reserve(ledger, gen, "new")


def test_reopen_and_reactivate_do_not_replay(ledger):
    gen = ledger.activate("scope", "session")
    reserve(ledger, gen)
    assert ledger.claim("scope", "session", "op", gen)
    reopened = ReceiptLedger(ledger.path)
    new = reopened.activate("scope", "session")
    assert new > gen
    assert reserve(reopened, gen) is State.UNCERTAIN
    assert not reopened.claim("scope", "session", "op", new)
    assert not reopened.cancel("scope", "session", gen)
    assert reserve(reopened, new, "new") is State.RESERVED


def test_single_claim_under_contention(ledger):
    gen = ledger.activate("scope", "session")
    reserve(ledger, gen)
    with ThreadPoolExecutor(max_workers=8) as pool:
        outcomes = list(pool.map(lambda _: ledger.claim("scope", "session", "op", gen), range(16)))
    assert sum(outcomes) == 1
    assert ledger.complete("scope", "session", "op", gen, State.VERIFIED)
    assert reserve(ledger, gen) is State.VERIFIED
    assert not ledger.claim("scope", "session", "op", gen)


def test_scope_and_session_isolation(ledger):
    gen = ledger.activate("scope", "session")
    reserve(ledger, gen)
    other = ledger.activate("other", "session")
    assert not ledger.claim("other", "session", "op", other)
    assert not ledger.claim("scope", "wrong", "op", gen)
    ledger.activate("scope", "wrong")
    with pytest.raises(ReceiptConflict):
        ledger.reserve("scope", "wrong", "op", DIGEST, gen)


def test_recover_after_crash_marks_dispatched_uncertain_and_queued_cancelled(ledger):
    gen = ledger.activate("scope", "session")
    reserve(ledger, gen, "queued")
    reserve(ledger, gen, "sent")
    assert ledger.claim("scope", "session", "sent", gen)
    # The process dies here: nothing was completed or cancelled.
    restarted = ReceiptLedger(ledger.path)
    assert restarted.recover() == 2
    assert reserve(restarted, gen, "queued") is State.CANCELLED
    assert reserve(restarted, gen, "sent") is State.UNCERTAIN
    assert not restarted.claim("scope", "session", "sent", gen)
    with pytest.raises(ReceiptConflict):
        reserve(restarted, gen, "new")
    assert restarted.recover() == 0


def test_denied_operation_is_terminal_and_never_dispatches(ledger):
    gen = ledger.activate("scope", "session")
    reserve(ledger, gen)
    assert ledger.deny("scope", "session", "op", gen)
    assert reserve(ledger, gen) is State.DENIED
    assert not ledger.claim("scope", "session", "op", gen)
    assert not ledger.deny("scope", "session", "op", gen)
    assert not ledger.complete("scope", "session", "op", gen, State.VERIFIED)


def test_deny_after_claim_is_refused(ledger):
    gen = ledger.activate("scope", "session")
    reserve(ledger, gen)
    assert ledger.claim("scope", "session", "op", gen)
    assert not ledger.deny("scope", "session", "op", gen)
    assert reserve(ledger, gen) is State.DISPATCHING


def test_corrupt_store_fails_closed(tmp_path):
    path = tmp_path / "receipts.sqlite3"
    path.write_bytes(b"not a database" * 64)
    with pytest.raises(sqlite3.DatabaseError):
        ReceiptLedger(path)


def test_concurrent_duplicate_reservations_insert_once(ledger):
    gen = ledger.activate("scope", "session")
    with ThreadPoolExecutor(max_workers=8) as pool:
        states = list(pool.map(lambda _: reserve(ledger, gen), range(16)))
    assert states == [State.RESERVED] * 16
    assert ledger.claim("scope", "session", "op", gen)
    assert not ledger.claim("scope", "session", "op", gen)

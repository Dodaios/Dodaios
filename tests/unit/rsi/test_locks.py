"""A locked change costs no measurement, and a lock never stops the checks of the others.

The made-up world of :mod:`fakeworld` (no network, no model); real registries in ``tmp_path``.
"""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from typing import Any

import pytest

from dodaios.rsi import night as nights
from dodaios.rsi import params
from dodaios.rsi.bench.model import Domain
from dodaios.rsi.gate.alpha import AlphaLedger
from dodaios.self_change import Draft, State, Surface
from dodaios.self_change.store import DB_NAME

from . import fakeworld
from .fakeworld import BLIND, LIMIT, SCORE

FETCH = "recall.fetch_factor"


@pytest.fixture
def box(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Two nights in: ``recall.min_score`` let in and confirmed, ``recall.turn_limit`` on trial."""
    built = fakeworld.sandbox(tmp_path, monkeypatch, plant={SCORE: BLIND})
    built.night.run()
    built.night.run()
    yield built
    built.close()


class Spy:
    """What the measured gate was asked to measure."""

    def __init__(self, gate: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        self.compared: list[str] = []
        self.decided: list[str] = []
        self.spent: list[Any] = []
        compare, decide, spend = gate.compare, gate.decide, gate._alpha.spend

        def counting_compare(domain: Any, split: Any, baseline: Any, candidate: Any, **more: Any):
            self.compared.append(f"{baseline.label} | {candidate.label}")
            return compare(domain, split, baseline, candidate, **more)

        def counting_decide(change: Any):
            self.decided.append(change.target)
            return decide(change)

        def counting_spend(*args: Any, **more: Any):
            self.spent.append(args)
            return spend(*args, **more)

        monkeypatch.setattr(gate, "compare", counting_compare)
        monkeypatch.setattr(gate, "decide", counting_decide)
        monkeypatch.setattr(AlphaLedger, "spend", lambda _self, *a, **k: counting_spend(*a, **k))


def change_of(box: Any, target: str) -> Any:
    (found,) = [c for c in box.registry.learned() if c.target == target]
    return found


# ---------------------------------------------------------------- what is in effect


def test_a_locked_change_is_not_checked_and_the_others_still_are(box, monkeypatch) -> None:
    score, limit = change_of(box, SCORE), change_of(box, LIMIT)
    assert (score.state, limit.state) == (State.LIVE, State.TRIAL)
    box.registry.lock(Surface.PARAMETER, SCORE)
    spy = Spy(box.night.gate, monkeypatch)

    decisions = box.night.gate.settle_all()

    assert [d.target for d in decisions] == [LIMIT]  # the locked one is no part of the round
    assert spy.compared and all(f"without:{limit.id}" in line for line in spy.compared)
    assert not any(f"without:{score.id}" in line for line in spy.compared)
    assert params.get(SCORE) == 8.0 and box.registry.store.get(score.id).state is State.LIVE
    assert [r["step"] for r in box.registry.store.evidence(score.id)] == ["admit", "settle"]


def test_a_round_on_locked_changes_spends_no_task_and_no_budget(box, monkeypatch) -> None:
    box.registry.lock(Surface.PARAMETER, SCORE)
    box.registry.lock(Surface.PARAMETER, LIMIT)
    spy = Spy(box.night.gate, monkeypatch)
    evidence_before = {
        c.id: len(box.registry.store.evidence(c.id)) for c in box.registry.store.list()
    }

    assert box.night.gate.settle_all() == []
    assert box.night.gate.settle(change_of(box, SCORE)).outcome == "waiting"
    assert spy.compared == [] and spy.decided == [] and spy.spent == []
    assert evidence_before == {
        c.id: len(box.registry.store.evidence(c.id)) for c in box.registry.store.list()
    }
    assert params.get(SCORE) == 8.0 and params.get(LIMIT) == 2  # exactly as they were


def test_a_locked_newest_live_change_does_not_take_the_place_of_another(box, monkeypatch) -> None:
    box.registry.promote(change_of(box, LIMIT).id)  # now two live changes, LIMIT the newest
    box.registry.lock(Surface.PARAMETER, LIMIT)
    spy = Spy(box.night.gate, monkeypatch)

    decisions = box.night.gate.settle_all(newest=1)

    assert [d.target for d in decisions] == [SCORE]  # the one place goes to the next change
    assert spy.compared


def test_a_whole_round_leaves_locked_changes_exactly_as_they_are(box) -> None:
    box.registry.lock(Surface.PARAMETER, SCORE)
    box.registry.lock(Surface.PARAMETER, LIMIT)
    report = box.night.run()
    assert report.settled == []
    assert params.get(SCORE) == 8.0 and params.get(LIMIT) == 2
    assert {c.state for c in box.registry.learned()} == {State.LIVE, State.TRIAL}


# ------------------------------------------------------------------ candidates


def _candidate(box: Any, name: str, value: Any, author: str = "tuner") -> Any:
    text = params.text_for(params.INDEX.by_name(name), value)
    return box.registry.propose(Draft(Surface.PARAMETER, name, text, author=author))


def test_only_the_candidates_of_unlocked_targets_are_measured(box, monkeypatch) -> None:
    waiting = _candidate(box, FETCH, 8)
    other = _candidate(box, "recall.recency_days", 90)
    assert [c.id for c in box.registry.candidates()] == [waiting.id, other.id]
    box.registry.lock(Surface.PARAMETER, FETCH)
    spy = Spy(box.night.gate, monkeypatch)

    decisions = box.night.gate.consider_all()

    assert [d.target for d in decisions] == ["recall.recency_days"]
    assert spy.decided == ["recall.recency_days"]
    assert box.registry.store.get(waiting.id).state is State.BLOCKED
    assert params.get(FETCH) == 4


def test_a_lock_set_while_a_candidate_is_measured_wins(box, monkeypatch) -> None:
    box.registry.rollback(change_of(box, SCORE).id)  # back to the plainly bad value
    text = params.text_for(params.INDEX.by_name(SCORE), 8.0)
    change = box.registry.propose(Draft(Surface.PARAMETER, SCORE, text, author="tuner"))
    assert change.state is State.PROPOSED
    gate = box.night.gate
    real = gate.decide

    def measured_then_locked(found: Any) -> Any:
        result = real(found)  # the measurement is done: it says "better"
        assert result.accepted
        racer = threading.Thread(target=box.registry.lock, args=(Surface.PARAMETER, SCORE))
        racer.start()
        racer.join(30)
        return result

    monkeypatch.setattr(gate, "decide", measured_then_locked)

    decision = gate.consider(change)

    assert decision.outcome == "waiting"
    assert params.get(SCORE) == BLIND
    assert box.registry.store.get(change.id).state is State.BLOCKED
    assert [row["step"] for row in box.registry.store.evidence(change.id)] == []


def test_without_a_lock_the_same_candidate_is_let_in(box) -> None:
    """The control of the test above: only the lock made the difference."""
    box.registry.rollback(change_of(box, SCORE).id)
    text = params.text_for(params.INDEX.by_name(SCORE), 8.0)
    change = box.registry.propose(Draft(Surface.PARAMETER, SCORE, text, author="tuner"))
    assert box.night.gate.consider(change).outcome == "admitted"
    assert params.get(SCORE) == 8.0


# --------------------------------------------------------------- the learners


def test_the_nights_never_try_a_locked_parameter(tmp_path: Path, monkeypatch) -> None:
    built = fakeworld.sandbox(tmp_path, monkeypatch, plant={SCORE: BLIND})
    try:
        built.registry.lock(Surface.PARAMETER, SCORE)
        for _ in range(3):
            built.night.run()
        assert not any(c.target == SCORE for c in built.registry.store.list())
        assert params.get(SCORE) == BLIND  # stays exactly as it is, however bad
    finally:
        built.close()


def test_a_domain_with_every_parameter_locked_spends_no_practice_task(box, monkeypatch) -> None:
    calls: list[int] = []
    real = nights.run.measure

    def counting(*args: Any, **more: Any) -> Any:
        calls.append(1)
        return real(*args, **more)

    monkeypatch.setattr(nights.run, "measure", counting)
    box.night._propose(Domain.RECALL)
    assert calls  # unlocked, it practises
    del calls[:]
    for param in params.INDEX.params:
        if "recall" in param.domains:
            box.registry.lock(Surface.PARAMETER, param.name)

    assert box.night._propose(Domain.RECALL) is None
    assert calls == []


def test_the_lock_holds_even_when_the_learner_ignores_it(box) -> None:
    """The nights check locks to save work; the registry is what refuses."""
    box.registry.lock(Surface.PARAMETER, FETCH)
    for author in ("tuner", "lines"):
        found = _candidate(box, FETCH, 9, author=author)
        assert found.state is State.BLOCKED
    assert box.registry.candidates() == []


# ------------------------------------------------------------ a damaged record


def test_a_round_with_an_unreadable_lock_record_changes_nothing_that_could_be_locked(
    box, monkeypatch
) -> None:
    score, limit = change_of(box, SCORE), change_of(box, LIMIT)
    waiting = _candidate(box, FETCH, 8)
    box.registry.locks()
    conn = sqlite3.connect(box.registry.store._path)
    conn.execute("DROP TABLE locks")
    conn.execute("CREATE TABLE locks (garbage TEXT)")
    conn.commit()
    conn.close()
    spy = Spy(box.night.gate, monkeypatch)

    report = box.night.run()

    assert report.settled == [] and report.decided == []
    assert spy.compared == [] and spy.decided == []
    assert not [e for e in report.proposed]
    assert box.registry.store.get(waiting.id).state is State.PROPOSED  # waits, not applied
    assert (params.get(SCORE), params.get(LIMIT), params.get(FETCH)) == (8.0, 2, 4)
    assert {c.id for c in box.registry.learned()} == {score.id, limit.id}


def test_the_lock_file_is_the_registrys_own(box) -> None:
    assert Path(box.registry.store._path).name == DB_NAME


def test_a_proposal_the_lock_refused_is_not_remembered_as_one_the_gate_declined(box) -> None:
    from dodaios.rsi.gate.evidence import Evidence, Verdict
    from dodaios.rsi.night import TUNER

    box.registry.lock(Surface.PARAMETER, FETCH)
    assert _candidate(box, FETCH, 9).state is State.BLOCKED
    box.registry.unlock(Surface.PARAMETER, FETCH)
    refused = _candidate(box, FETCH, 10)  # a candidate, now that it is unlocked
    box.registry.decline(refused.id, Evidence(Verdict.REJECT, reason="not better"))
    skipped = box.night._recently_declined(TUNER)
    assert (FETCH, 9) not in skipped  # it was never measured: the value may be tried again
    assert (FETCH, 10) in skipped  # a real decline is still remembered

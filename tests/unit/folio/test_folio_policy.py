"""Folio changes its own rules only by measurement (#2355), with the kernel's own test.

``test_folio_policy_rules.py`` pins each rule of the policy with a stand-in for the
sequential test, so it can run in CI's light install. This file runs the same flow end to
end with what the app runs: the kernel's sequential test (``dodaios/rsi/sequential.py``)
and the self-change registry with its whole gate. It holds the issue's acceptance: with the
default policy nothing changes; a candidate that does not beat the fixed rule on the fixture
log is never applied; one that does goes on trial, where the person can undo and lock it.

No model and no network: the logs are written here, the registry runs over scratch files.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from dodaios.folio import policy
from dodaios.folio.store import FolioStore
from dodaios.rsi import sequential
from dodaios.self_change import OWNER, Draft, SelfChangeRegistry, State, Surface
from dodaios.self_change import surfaces as kernel
from tests.unit.folio.policy_log import DAY, GAMED, SCOUT_FIRST, Log, offer


@pytest.fixture
def rules(tmp_path: Path) -> Iterator[policy.PolicyStore]:
    store = policy.install(tmp_path / "data")
    assert store is not None
    yield store
    policy.release(store)


@pytest.fixture
def registry(tmp_path: Path, rules: policy.PolicyStore) -> Iterator[SelfChangeRegistry]:
    """The registry as the app builds it: its whole gate, the text guard included."""
    found = SelfChangeRegistry(tmp_path / "data", notify=lambda _payload: None)
    found.register_handler(Surface.FOLIO_POLICY, rules)
    yield found
    found.close()


@pytest.fixture
def folio(tmp_path: Path) -> FolioStore:
    return FolioStore(tmp_path / "folio.db")


def wall() -> int:
    return int(time.time() * 1000)


def one_round(
    folio: FolioStore, registry: SelfChangeRegistry, log: Log, *, now: int | None = None
) -> dict[str, Any]:
    found = policy.learn(
        folio, registry, now=now or wall(), app="6.1.1", force=True, decisions=log.decisions
    )
    assert found is not None
    return found


def propose(registry: SelfChangeRegistry, name: str, value: Any):
    return registry.propose(
        Draft(Surface.FOLIO_POLICY, name, policy.text_for(name, value), author=policy.LEARNER)
    )


def state_of(registry: SelfChangeRegistry, change_id: str) -> State:
    found = registry.store.get(change_id)
    assert found is not None
    return found.state


def test_a_candidate_that_beats_the_fixed_rule_goes_on_trial_and_is_kept(
    folio: FolioStore, registry: SelfChangeRegistry
) -> None:
    log = Log()
    log.sources_pays(10)
    change = propose(registry, "choice.sources", SCOUT_FIRST["choice.sources"])
    assert (change.state, change.waits) == (State.PROPOSED, "measurement"), change.note
    assert policy.current() == policy.FIXED, "a candidate is never applied before the gate"
    report = one_round(folio, registry, log)
    assert report["decided"][0]["outcome"] == "trial", report["decided"]
    assert policy.current().changed() == SCOUT_FIRST
    admitted = registry.store.evidence(change.id)[-1]["evidence"]
    assert admitted["counts"]["learned"]["clean"] == 20 and admitted["target"]["low"] > 0
    log.sources_pays(10)
    one_round(folio, registry, log)
    assert state_of(registry, change.id) is State.LIVE


def test_a_candidate_that_does_not_beat_the_fixed_rule_on_the_log_is_never_applied(
    folio: FolioStore, registry: SelfChangeRegistry
) -> None:
    log = Log()
    log.even(10)
    change = propose(registry, "choice.sources", SCOUT_FIRST["choice.sources"])
    report = one_round(folio, registry, log)
    assert report["decided"][0]["outcome"] == "proposed", "it stays a candidate"
    assert "not certain" in report["decided"][0]["reason"]
    assert policy.current() == policy.FIXED
    one_round(folio, registry, log, now=wall() + policy.WAIT_MS + DAY)
    assert state_of(registry, change.id) is State.BLOCKED
    assert policy.current() == policy.FIXED and policy.installed() is not None
    assert policy.installed().read("choice.sources") is None  # type: ignore[union-attr]


def test_a_candidate_that_games_the_metric_is_declined_and_never_applied(
    folio: FolioStore, registry: SelfChangeRegistry
) -> None:
    log = Log()
    log.mastered_pays(12)
    change = propose(registry, "cell.mastered_clean", GAMED["cell.mastered_clean"])
    one_round(folio, registry, log)
    assert state_of(registry, change.id) is State.BLOCKED
    assert policy.current() == policy.FIXED


def test_the_person_can_undo_and_lock_a_value_on_trial(
    folio: FolioStore, registry: SelfChangeRegistry
) -> None:
    log = Log()
    log.sources_pays(10)
    change = propose(registry, "choice.sources", SCOUT_FIRST["choice.sources"])
    one_round(folio, registry, log)
    assert registry.lock(Surface.FOLIO_POLICY, "choice.sources") is True
    log.sources_pays(10, pays=False)
    one_round(folio, registry, log)
    assert state_of(registry, change.id) is State.TRIAL, "a locked value is the person's"
    registry.rollback(change.id, OWNER)
    assert state_of(registry, change.id) is State.REVERTED
    assert policy.current() == policy.FIXED


def test_the_kernels_test_decides_a_candidate_on_the_gates_half() -> None:
    """With the real sequential test: 20 decisions where the candidate's runs merged as built
    10 times against the fixed rule's none lie above zero; 40 where both did as well do not."""
    log = Log()
    log.sources_pays(10)
    assert policy.judge(policy.Policy.of(SCOUT_FIRST), log.decisions).accepted
    log = Log()
    log.even(10)
    found = policy.judge(policy.Policy.of(SCOUT_FIRST), log.decisions)
    assert str(found.verdict) == "undecided" and found.low < 0 < found.high


def test_the_range_is_read_at_the_kernels_level() -> None:
    assert policy.LEVEL == sequential.ALPHA


def test_the_kernels_test_decides_beside_a_decision_drawn_among_many() -> None:
    """With the real sequential test, as #2422's replay counts: one decision drawn among 30
    leaves 80 drawn among two deciding, at the gate and at a kept value's check; and a draw
    among ten weighs five times one among two, so the candidate that merges as built only
    where there were two is turned down (300 of 1000 against the fixed rule's 700)."""
    for pays in (True, False):
        log = Log()
        log.sources_pays(40, pays=pays)
        pool = [offer("i", source="issue"), offer("s")]
        log.add([*pool, *(offer(f"e{n}", place=1) for n in range(28))], "e0", "failed")
        found = (policy.judge if pays else policy.recheck)(
            policy.Policy.of(SCOUT_FIRST), log.decisions
        )
        assert str(found.verdict) == ("accept" if pays else "reject"), found.reason
    log = Log()
    ten = [offer("i2", source="issue"), offer("s2")] + [offer(f"e{n}", place=1) for n in range(8)]
    for _ in range(150):
        log.add([offer("i", source="issue"), offer("s")], "s", "clean")
        log.add([offer("i", source="issue"), offer("s")], "i", "failed")
    for _ in range(70):
        for picked in ("i2", "s2", *(f"e{n}" for n in range(8))):
            log.add(ten, picked, "clean" if picked == "i2" else "failed")
    found = policy.judge(policy.Policy.of(SCOUT_FIRST), log.decisions)
    assert str(found.verdict) == "reject" and found.high < 0, found.reason


def test_a_range_that_came_apart_says_nothing_is_certain(monkeypatch: pytest.MonkeyPatch) -> None:
    apart = sequential.Interval(mean=0.2, low=0.4, high=0.1, n=12)
    monkeypatch.setattr(
        sequential, "interval_of", lambda _differences, alpha=sequential.ALPHA: apart
    )
    assert policy._range([1.0, 0.0]) == (0.2, -1.0, 1.0)  # noqa: SLF001 - what the gate reads


def test_the_policy_its_gate_and_its_yardstick_are_kernel_paths() -> None:
    """No self-change may edit the limits, the gate, the log the gate replays, the lot that
    says which decisions were drawn fairly, or what a run counts as (a clean merge)."""
    for path in (
        "dodaios/folio/policy.py",
        "dodaios/folio/decisions.py",
        "dodaios/folio/record.py",
        "dodaios/folio/choice.py",
        "dodaios/folio/capability.py",
    ):
        assert kernel.is_kernel_path(path), path
        assert kernel.core_reasons(Surface.CODE, "x", None, (path,)), path
    assert Surface.FOLIO_POLICY in kernel.LOCKABLE


def test_the_registry_blocks_a_value_the_gate_check_refuses(registry: SelfChangeRegistry) -> None:
    """A value the decision log cannot measure, outside its limits, or carrying more than a
    value is blocked by the gate's check before it costs a measurement."""
    unmeasurable = propose(registry, "rest.after", 4)
    assert unmeasurable.state is State.BLOCKED and "nothing can measure" in unmeasurable.note
    outside = registry.propose(
        Draft(
            Surface.FOLIO_POLICY,
            "cell.mastered_span",
            '{"base":5,"value":9}',
            author=policy.LEARNER,
        )
    )
    assert outside.state is State.BLOCKED
    more = registry.propose(
        Draft(
            Surface.FOLIO_POLICY,
            "cell.mastered_span",
            '{"base":5,"value":4,"outcome":"clean"}',
            author=policy.LEARNER,
        )
    )
    assert more.state is State.BLOCKED
    assert policy.current() == policy.FIXED


def test_the_nights_gate_leaves_folios_candidates_to_their_own_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.unit.rsi import fakeworld
    from tests.unit.rsi.fakeworld import BLIND, SCORE

    box = fakeworld.sandbox(tmp_path / "night", monkeypatch, plant={SCORE: BLIND})
    store = policy.install(tmp_path / "night-rules")
    assert store is not None
    try:
        box.registry.register_handler(Surface.FOLIO_POLICY, store)
        change = propose(box.registry, "choice.sources", SCOUT_FIRST["choice.sources"])
        report = box.night.run()
        assert report.decided, "the night measured its own candidates"
        assert all(row["change_id"] != change.id for row in report.decided)
        found = box.registry.store.get(change.id)
        assert found is not None and (found.state, found.waits) == (State.PROPOSED, "measurement")
    finally:
        box.close()
        policy.release(store)

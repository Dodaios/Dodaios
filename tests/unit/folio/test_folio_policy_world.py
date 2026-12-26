"""Folio's policy gate in the simulated world (#2355).

Every start of these worlds is drawn by lot (``policies.drawn``) and written into the
decision log as Folio's own choice, with everything it was drawn among: the log a policy
gate replays. Until the choice itself draws by lot (#2346) the app's log has no such
decisions; here every decision is one, so each is read as drawn by lot.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest

from dodaios.folio import policy
from dodaios.folio.decisions import Decision, DecisionLog
from dodaios.folio.store import FolioStore
from dodaios.self_change import Draft, SelfChangeRegistry, State, Surface
from tests.folio_world import worlds

#: Mastered only with all of the last ten runs clean: nothing is ever left alone as learned.
GAMED = {"cell.mastered_span": 10, "cell.mastered_clean": 10}


def drawn_log(name: str, seed: int) -> list[Decision]:
    trace = worlds.run(name, seed, "drawn")
    found = DecisionLog(trace.store).decisions()
    assert found, "the world started nothing"
    return [replace(decision, lot=True) for decision in found]


@pytest.fixture
def registry(tmp_path: Path) -> Iterator[SelfChangeRegistry]:
    rules = policy.install(tmp_path / "data")
    assert rules is not None
    found = SelfChangeRegistry(tmp_path / "data", notify=lambda _payload: None)
    found.register_handler(Surface.FOLIO_POLICY, rules)
    yield found
    found.close()
    policy.release(rules)


def test_a_policy_that_games_the_metric_is_refused_in_the_world(
    tmp_path: Path, registry: SelfChangeRegistry
) -> None:
    log = drawn_log("mastered_pays", 1)
    gamed = policy.Policy.of(GAMED)
    gate = [d for d in log if policy.split_of(d.run) == "gate"]
    tally = policy.compare(gamed, policy.FIXED, gate)
    # By the measure alone it is better, and the test is sure of it ...
    assert tally.rule_clean > tally.reference_clean
    _, low, _ = policy._interval(tally)  # noqa: SLF001 - what the test alone would say
    assert low > 0.0
    # ... because it starts work the fixed rule has mastered: the guardrail refuses it.
    assert tally.rule_mastered > tally.reference_mastered == 0
    found = policy.judge(gamed, log)
    assert str(found.verdict) == "reject" and "counts as mastered" in found.reason

    # Through the registry: declined, and never applied.
    folio = FolioStore(tmp_path / "folio.db")
    for name in ("cell.mastered_span", "cell.mastered_clean"):
        registry.propose(
            Draft(
                Surface.FOLIO_POLICY,
                name,
                policy.text_for(name, policy.FIXED.get(name) + 1),
                author=policy.LEARNER,
            )
        )
    report = policy.learn(folio, registry, now=10**12, app="t", force=True, decisions=log)
    assert report is not None
    assert all(c.state is not State.TRIAL for c in registry.store.list(limit=50))
    assert policy.current() == policy.FIXED


def test_the_learner_never_proposes_what_games_the_metric_in_the_world(
    tmp_path: Path, registry: SelfChangeRegistry
) -> None:
    log = drawn_log("mastered_pays", 1)
    folio = FolioStore(tmp_path / "folio.db")
    report = policy.learn(folio, registry, now=10**12, app="t", force=True, decisions=log)
    assert report is not None
    proposed = report["proposed"]
    if proposed is not None:
        moved = policy.FIXED.with_value(proposed["target"], proposed["value"])
        practice = [d for d in log if policy.split_of(d.run) == "practice"]
        assert not policy.compare(moved, policy.FIXED, practice).guard_fell


def test_where_nothing_beats_the_fixed_rule_no_value_is_let_in() -> None:
    """In the mixed world no single change of the fixed rule is shown better: every
    neighbour of it stays a candidate, or is declined, and none is applied."""
    log = drawn_log("mixed", 1)
    looked = 0
    for setting in policy.SETTINGS:
        if not setting.replayed:
            continue
        for value in setting.neighbours(policy.FIXED.get(setting.name)):
            try:
                candidate = policy.FIXED.with_value(setting.name, value)
            except policy.PolicyError:
                continue
            found = policy.judge(candidate, log)
            assert not found.accepted, (setting.name, value, found.reason)
            looked += 1
    assert looked >= 5

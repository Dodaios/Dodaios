"""The rules of Folio's policy, one test each (#2355), without numpy.

Folio's choice and goal rules are one policy (``dodaios/folio/policy.py``): every threshold
in one place with its limits, a learner that proposes one changed value per round, a gate
that replays the candidate on the decisions drawn by lot against the fixed rule, a trial
through the self-change registry, a recheck after an app update, and the person's undo and
lock. The folio-mutants gate plants a fault in each of these rules and runs this file in
CI's light install, which has no numpy: the kernel's sequential test
(``dodaios/rsi/sequential.py``) is replaced here by ``tests/fakes/fake_range.py``, a closed
form, so each test pins how the gate acts on a range. ``test_folio_policy.py`` runs the
same flow with the kernel's own test.

No model and no network: the logs are written here, the registry runs over scratch files.
"""

from __future__ import annotations

import json
import random
import time
from collections.abc import Iterator
from dataclasses import replace
from itertools import count, product
from pathlib import Path
from typing import Any

import pytest

from dodaios.folio import choice, decisions, goals, policy, record
from dodaios.folio.choice import Candidate, choose
from dodaios.folio.decisions import Offered
from dodaios.folio.store import FolioStore, Proposal
from dodaios.self_change import OWNER, Draft, SelfChangeRegistry, State, Surface
from dodaios.self_change.gate import Gate, folio_policy_valid
from dodaios.self_change.registry import STOPPED_REASON
from tests.fakes.fake_range import FakeRange
from tests.unit.folio.policy_log import (
    DAY,
    GAMED,
    LEARNING_FIRST,
    LETTERS,
    ONE,
    SCOUT_FIRST,
    START,
    Log,
    offer,
)


@pytest.fixture(autouse=True)
def ranged(monkeypatch: pytest.MonkeyPatch) -> FakeRange:
    """The kernel's sequential test, replaced by a closed form that needs no numpy."""
    fake = FakeRange()
    monkeypatch.setattr(policy, "_range", fake)
    return fake


@pytest.fixture
def rules(tmp_path: Path) -> Iterator[policy.PolicyStore]:
    """The learned values of a scratch data folder, as the app reads them."""
    store = policy.install(tmp_path / "data")
    assert store is not None
    yield store
    policy.release(store)


@pytest.fixture
def registry(tmp_path: Path, rules: policy.PolicyStore) -> Iterator[SelfChangeRegistry]:
    """The self-change registry over scratch files, its gate checking a value of Folio's rules
    by the policy's own check (``folio_policy_valid``). The text guard the app's gate adds
    (``hygiene``) loads the memory package, which CI's light install cannot import; a value
    of Folio's rules holds only numbers and names, which that check refuses anything beyond.
    ``test_folio_policy.py`` runs the app's whole gate."""
    found = SelfChangeRegistry(tmp_path / "data", notify=lambda _payload: None)
    found.gate = Gate(found.store, checks={Surface.FOLIO_POLICY: (folio_policy_valid,)})
    found.register_handler(Surface.FOLIO_POLICY, rules)
    yield found
    found.close()


@pytest.fixture
def folio(tmp_path: Path) -> FolioStore:
    return FolioStore(tmp_path / "folio.db")


def text(name: str, value: Any) -> str:
    return policy.text_for(name, value)


def propose(registry: SelfChangeRegistry, name: str, value: Any, author: str = policy.LEARNER):
    return registry.propose(
        Draft(Surface.FOLIO_POLICY, name, text(name, value), author=author, reason="test")
    )


def learned(rules: policy.PolicyStore, values: dict[str, Any]) -> None:
    """Put ``values`` in effect directly, as the registry would have written them."""
    for name, value in values.items():
        rules.write(name, text(name, value))


def wall() -> int:
    """Now, on the registry's own clock: what a round in the app is given."""
    return int(time.time() * 1000)


def one_round(
    folio: FolioStore,
    registry: SelfChangeRegistry,
    log: Log,
    *,
    now: int | None = None,
    app: str = "6.1.1",
) -> dict[str, Any]:
    found = policy.learn(
        folio, registry, now=now or wall(), app=app, force=True, decisions=log.decisions
    )
    assert found is not None
    return found


def state_of(registry: SelfChangeRegistry, change_id: str) -> State:
    found = registry.store.get(change_id)
    assert found is not None
    return found.state


def admit(folio: FolioStore, registry: SelfChangeRegistry, log: Log, name: str, value: Any) -> str:
    """Propose ``value`` and let the gate take it in on ``log``: its change id, on trial."""
    change = propose(registry, name, value)
    one_round(folio, registry, log)
    assert state_of(registry, change.id) is State.TRIAL
    return change.id


# ------------------------------------------------------------------ one place, the defaults


def test_the_shipped_values_are_the_constants_the_rules_read() -> None:
    assert policy.FIXED.changed() == {}
    assert choice.STANDINGS == policy.default("choice.standings")
    assert choice.SOURCE_ORDER == {"issue": 0, "scout": 1, "signal": 2, "idea": 3}
    assert (choice.TRY_FIRST, choice.FLAT_AFTER, choice.FLAT_GAIN) == (2, 10, 2)
    assert (choice.DOUBT, choice.WAIT_WEIGHT, choice.LOOK_AGAIN_MS) == (1.0, 0.5, 12 * DAY)
    assert (record.MASTERED_SPAN, record.MASTERED_CLEAN, record.PROGRESS_SPAN) == (5, 4, 4)
    assert (record.CELL_REST_AFTER, record.REST_AFTER, record.REST_MS) == (6, 3, 14 * DAY)
    assert (goals.SOURCE_LOOK, goals.SOURCE_OPEN_AT, goals.SOURCE_TARGET) == (4, 2, 1)
    assert (goals.NUDGES_LOOK, goals.NUDGES_OPEN_ABOVE, goals.NUDGES_TARGET) == (5, 2, 1)
    assert (goals.SOURCE_SPAN, goals.NUDGES_SPAN) == (4, 5)


def test_a_learned_value_changes_what_the_choice_and_the_record_read(
    rules: policy.PolicyStore,
) -> None:
    issue, scout = offer("i", source="issue").candidate(), offer("s").candidate()
    assert choose([issue, scout], now=START).proposal.id == "i"  # type: ignore[union-attr]
    learned(rules, SCOUT_FIRST)
    assert choose([issue, scout], now=START).proposal.id == "s"  # type: ignore[union-attr]

    due, still = offer("c", "ccccc", last=0).candidate(), offer("a", "cf").candidate()
    assert choose([due, still], now=START, rules=policy.FIXED).proposal.id == "c"  # type: ignore[union-attr]
    learned(rules, LEARNING_FIRST)
    assert choose([due, still], now=START).proposal.id == "a"  # type: ignore[union-attr]

    cell = record.Cell("scout", "k", 1, outcomes=tuple(LETTERS[m] for m in "cccff"))
    assert not cell.mastered and cell.to_json(0)["mastered_at"] is None, "as shipped"
    learned(rules, {"cell.mastered_span": 3, "cell.mastered_clean": 2})
    assert cell.mastered and cell.to_json(0)["mastered_at"] == {"clean": 2, "of": 3}


def test_the_lot_never_reads_a_learned_value(rules: policy.PolicyStore) -> None:
    """The lot is what every replay is measured on: a learned order of the sources leaves
    what it draws as it was."""
    offered = [offer(f"p{n}", source=src) for n, src in enumerate(["idea", "issue", "scout"])]
    candidates = [o.candidate() for o in offered]
    before = [choice.draw(seed, candidates) for seed in range(200)]
    learned(rules, {"choice.sources": ("idea", "scout", "signal", "issue")})
    assert [choice.draw(seed, candidates) for seed in range(200)] == before


# ------------------------------------------------------------------ the limits


def test_every_value_has_limits_and_the_shipped_one_keeps_them() -> None:
    for setting in policy.SETTINGS:
        assert setting.doc and setting.choices() >= 2, setting.name
        assert setting.coerce(setting.default) == setting.default
    with pytest.raises(policy.PolicyError):
        policy.Policy.of({"cell.mastered_span": 11})
    with pytest.raises(policy.PolicyError):
        policy.Policy.of({"choice.wait_weight": 0.3})
    with pytest.raises(policy.PolicyError):
        policy.Policy.of({"no.such": 1})


def test_every_kind_of_work_is_tried_twice_at_least() -> None:
    """The progress divides by half the runs, which one run leaves at none."""
    assert policy.INDEX["choice.try_first"].low >= 2
    with pytest.raises(policy.PolicyError):
        policy.Policy.of({"choice.try_first": 1})


def test_no_value_reads_further_back_than_the_log_keeps() -> None:
    """Mastered and losing ground read twice the mastered span, the progress twice its own:
    the limits keep both within the newest runs a decision stores of a kind of work."""
    assert 2 * policy.INDEX["cell.mastered_span"].high <= decisions.WINDOW
    assert 2 * policy.INDEX["cell.progress_span"].high <= decisions.WINDOW
    assert policy.INDEX["cell.mastered_clean"].high <= policy.INDEX["cell.mastered_span"].high


def _corners() -> Iterator[policy.Policy]:
    """Policies at the edges of the limits of what the replay reads of a record."""
    for span, clean, progress, flat in product((3, 5), (2, 5), (2, 5), (1, 2)):
        try:
            yield policy.Policy.of(
                {
                    "cell.mastered_span": span,
                    "cell.mastered_clean": clean,
                    "cell.progress_span": progress,
                    "choice.flat_gain": flat,
                    "choice.flat_after": 6,
                    "choice.try_first": 2,
                }
            )
        except policy.PolicyError:
            continue


def test_a_replay_within_the_limits_chooses_as_the_full_record_would() -> None:
    """What a decision stores (each outcome's count and the newest runs in order) gives any
    policy within the limits the same choice as the whole record: nothing it reads is lost."""
    luck = random.Random(2355)  # noqa: S311 - a seeded test, not a secret
    corners = list(_corners())
    assert len(corners) >= 8
    for _ in range(300):
        full = []
        for n in range(3):
            ran = "".join(luck.choice("cccxf") for _ in range(luck.randrange(0, 24)))
            outcomes = tuple(LETTERS[m] for m in ran)
            cell = (
                record.Cell("scout", f"k{n}", 1, outcomes=outcomes, ended_ms=(START,))
                if ran
                else None
            )
            proposal = Proposal(
                id=f"k{n}", project="one", source="scout", kind=f"k{n}", title="", prompt=""
            )
            full.append(Candidate(proposal, ONE, cell, 0))
        stored = [Offered.from_row(Offered.of(c).to_row()).candidate() for c in full]
        for rules in corners:
            whole = choose(full, now=START + DAY, rules=rules)
            kept = choose(stored, now=START + DAY, rules=rules)
            assert whole is not None and kept is not None
            assert (whole.proposal.id, whole.reason) == (kept.proposal.id, kept.reason)


def test_limits_between_values_keep_a_band_honest() -> None:
    """Mastered needs more than half its window; a goal always asks for better than what
    opened it, so no policy meets a goal by moving its band."""
    with pytest.raises(policy.PolicyError, match="more than half"):
        policy.Policy.of({"cell.mastered_span": 4, "cell.mastered_clean": 2})
    with pytest.raises(policy.PolicyError, match="fewer than opened it"):
        policy.Policy.of({"goal.source_target": 2, "goal.source_span": 4})
    with pytest.raises(policy.PolicyError, match="cannot show"):
        policy.Policy.of({"choice.flat_gain": 3, "cell.progress_span": 2})
    assert policy.Policy.of({"cell.mastered_span": 4, "cell.mastered_clean": 3})


def test_the_gate_check_refuses_what_it_cannot_measure_or_carries_more() -> None:
    with pytest.raises(policy.PolicyError, match="no setting"):
        policy.check("record.outcome", text("cell.mastered_span", 4))
    with pytest.raises(policy.PolicyError, match="nothing else"):
        policy.check("cell.mastered_span", json.dumps({"base": 5, "value": 4, "outcome": "x"}))
    with pytest.raises(policy.PolicyError, match="nothing can measure"):
        policy.check("rest.after", text("rest.after", 4))
    with pytest.raises(policy.PolicyError):
        policy.check("cell.mastered_span", json.dumps({"base": 5, "value": 9}))
    assert policy.check("cell.mastered_span", None) is None
    assert policy.check("choice.sources", text("choice.sources", SCOUT_FIRST["choice.sources"]))


def test_the_gate_check_reads_the_limits_between_values_against_the_policy_in_effect(
    rules: policy.PolicyStore,
) -> None:
    """The same limits as the learner: a step from the policy in effect is never refused
    only because the shipped values could not stand beside it."""
    with pytest.raises(policy.PolicyError):
        policy.check("cell.mastered_span", text("cell.mastered_span", 3))
    learned(rules, {"cell.mastered_clean": 3})
    found = policy.check("cell.mastered_span", text("cell.mastered_span", 3))
    assert found is not None and found["cell.mastered_span"] == 3


def test_the_store_rests_what_does_not_fit_and_survives_a_damaged_file(tmp_path: Path) -> None:
    path = tmp_path / policy.FILE_NAME
    path.write_text(
        json.dumps(
            {
                "cell.mastered_span": json.dumps({"base": 5, "value": 11}),
                "no.such": json.dumps({"base": 1, "value": 2}),
                "choice.sources": text("choice.sources", SCOUT_FIRST["choice.sources"]),
            }
        ),
        encoding="utf-8",
    )
    store = policy.PolicyStore(path)
    status = {e.name: e.status for e in store.entries()}
    assert status == {
        "cell.mastered_span": "dormant",
        "no.such": "dormant",
        "choice.sources": "live",
    }
    assert store.policy().changed() == SCOUT_FIRST
    path.write_text("{not json", encoding="utf-8")
    assert policy.PolicyStore(path).policy() == policy.FIXED


# ------------------------------------------------------------------ the gate


def test_a_candidate_that_beats_the_fixed_rule_passes_the_gate() -> None:
    log = Log()
    log.sources_pays(10)
    found = policy.judge(policy.Policy.of(SCOUT_FIRST), log.decisions)
    assert found.accepted, found.reason
    assert (found.tally.rule_clean, found.tally.reference_clean, found.tally.decisions) == (
        10,
        0,
        20,
    )


def test_too_few_decisions_drawn_by_lot_say_so() -> None:
    log = Log()
    log.sources_pays(9)
    found = policy.judge(policy.Policy.of(SCOUT_FIRST), log.decisions)
    assert str(found.verdict) == "undecided" and "too few" in found.reason


def test_runs_that_have_not_ended_count_for_nothing() -> None:
    log = Log()
    log.sources_pays(9)
    log.unended(4)
    found = policy.judge(policy.Policy.of(SCOUT_FIRST), log.decisions)
    assert found.tally.decisions == 18 and "too few" in found.reason
    assert found.tally.looked == 22, "the guardrail looks at every decision drawn by lot"


def test_a_range_that_includes_zero_is_not_certain_yet() -> None:
    log = Log()
    log.even(5)
    log.sources_pays(1)
    found = policy.judge(policy.Policy.of(SCOUT_FIRST), log.decisions)
    assert str(found.verdict) == "undecided" and "not certain" in found.reason


def test_a_candidate_clearly_worse_than_the_fixed_rule_is_turned_down() -> None:
    log = Log()
    log.sources_pays(10, pays=False)
    assert str(policy.judge(policy.Policy.of(SCOUT_FIRST), log.decisions).verdict) == "reject"


def test_only_the_gate_half_of_the_decisions_drawn_by_lot_is_counted() -> None:
    log = Log()
    log.sources_pays(10)
    log.sources_pays(10, half="practice", pays=False)
    log.add([offer("i", source="issue"), offer("s")], "s", "clean", lot=False)
    found = policy.judge(policy.Policy.of(SCOUT_FIRST), log.decisions)
    assert found.accepted and found.tally.decisions == 20


def test_a_policy_that_games_the_metric_is_refused_whatever_it_scores() -> None:
    log = Log()
    log.mastered_pays(12)
    found = policy.judge(policy.Policy.of(GAMED), log.decisions)
    assert found.tally.rule_clean > found.tally.reference_clean
    assert str(found.verdict) == "reject" and "counts as mastered" in found.reason


def test_the_guardrail_counts_mastered_by_the_fixed_rule_whatever_is_in_effect(
    rules: policy.PolicyStore,
) -> None:
    learned(rules, GAMED)
    log = Log()
    log.mastered_pays(12)
    found = policy.judge(policy.Policy.of(GAMED), log.decisions, in_effect=policy.current())
    assert str(found.verdict) == "reject"
    assert (found.tally.rule_mastered, found.tally.reference_mastered) == (24, 0)


def test_the_gate_lets_in_nothing_behind_the_policy_in_effect() -> None:
    """Ahead of the fixed rule, and still behind the rules in effect: it waits."""
    log = Log()
    log.sources_pays(10)
    for _ in range(3):
        log.due("c", "clean")
        log.due("a", "failed")
    candidate = policy.Policy.of({**SCOUT_FIRST, **LEARNING_FIRST})
    assert policy.judge(candidate, log.decisions).accepted, "ahead of the fixed rule"
    found = policy.judge(candidate, log.decisions, in_effect=policy.Policy.of(SCOUT_FIRST))
    assert str(found.verdict) == "undecided" and "behind the policy in effect" in found.reason


def test_the_gate_judges_the_choice_a_rule_makes_without_a_lot() -> None:
    """A rule given the stored seed would draw the logged lot again and agree with every
    draw: the gate gives it none, so it is judged by what it picks."""
    log = Log()
    for _ in range(10):
        for picked, outcome in (("i", "failed"), ("s", "clean")):
            offered = [offer("i", source="issue"), offer("s")]
            candidates = [o.candidate() for o in offered]
            seed = next(
                s for s in count() if (d := choice.draw(s, candidates)) and d.proposal.id == picked
            )
            log.add(offered, picked, outcome, seed=seed)
    found = policy.judge(policy.Policy.of(SCOUT_FIRST), log.decisions)
    assert found.accepted and (found.tally.rule_agree, found.tally.reference_agree) == (10, 10)


def test_the_test_reads_the_differences_in_an_order_fixed_by_the_runs(ranged: FakeRange) -> None:
    log = Log()
    log.sources_pays(10)
    policy.judge(policy.Policy.of(SCOUT_FIRST), log.decisions)
    order = sorted(log.decisions, key=lambda d: policy.hashlib.sha256(d.run.encode()).digest())
    assert ranged.given[0] == [1.0 if d.proposal == "s" else 0.0 for d in order]


# ------------------------------------------------------------------ on trial


def _ahead_but_unsure(log: Log) -> None:
    """30 decisions: ahead of the fixed rule in clean merges (9 to 6), the range not sure."""
    log.sources_pays(3)
    log.even(6)


def test_a_trial_clearly_ahead_on_new_decisions_is_kept() -> None:
    log = Log()
    log.sources_pays(10)
    assert policy.hold(policy.Policy.of(SCOUT_FIRST), log.decisions).accepted


def test_a_trial_that_starts_mastered_work_more_often_is_taken_back() -> None:
    log = Log()
    log.mastered_pays(12)
    found = policy.hold(policy.Policy.of(GAMED), log.decisions)
    assert str(found.verdict) == "reject" and "mastered" in found.reason


def test_a_trial_clearly_worse_is_taken_back_before_its_count_is_full() -> None:
    log = Log()
    log.sources_pays(6, pays=False)
    found = policy.hold(policy.Policy.of(SCOUT_FIRST), log.decisions)
    assert str(found.verdict) == "reject" and found.tally.decisions < policy.TRIAL_DECISIONS


def test_a_trial_waits_for_its_count_and_is_then_kept_when_ahead() -> None:
    log = Log()
    log.sources_pays(3)
    log.even(5)
    assert str(policy.hold(policy.Policy.of(SCOUT_FIRST), log.decisions).verdict) == "undecided"
    log = Log()
    _ahead_but_unsure(log)
    found = policy.hold(policy.Policy.of(SCOUT_FIRST), log.decisions)
    assert found.accepted and (found.tally.rule_clean, found.tally.reference_clean) == (9, 6)


def test_a_trial_that_showed_nothing_is_taken_back() -> None:
    """After its count, clean 0 times against the fixed rule's 0 is no reason to keep it."""
    log = Log()
    log.lot_elsewhere(policy.TRIAL_DECISIONS)
    found = policy.hold(policy.Policy.of(SCOUT_FIRST), log.decisions)
    assert str(found.verdict) == "reject"
    assert (found.tally.rule_clean, found.tally.reference_clean) == (0, 0)


def _with_and_without(log: Log, sources: int, due: int) -> None:
    """The rules with :data:`SCOUT_FIRST` and :data:`LEARNING_FIRST` against the rules with
    :data:`SCOUT_FIRST` alone: the first pays on ``sources`` pairs, the second loses on
    ``due`` pairs where the work due again ended clean."""
    log.sources_pays(sources)
    for _ in range(due):
        log.due("c", "clean")
        log.due("b", "failed")


def test_a_trial_is_judged_by_what_it_adds_to_the_rules_in_effect() -> None:
    """Ahead of the fixed rule thanks to an earlier value, behind the rules without it: it
    is never kept, and at its count it is taken back."""
    log = Log()
    _with_and_without(log, sources=11, due=4)
    candidate = policy.Policy.of({**SCOUT_FIRST, **LEARNING_FIRST})
    without = policy.Policy.of(SCOUT_FIRST)
    alone = policy.hold(candidate, log.decisions)
    assert alone.accepted, "against the fixed rule alone it would look good"
    found = policy.hold(candidate, log.decisions, without=without)
    assert str(found.verdict) == "reject" and "without it" in found.reason


def test_a_trial_clearly_worse_than_the_rules_without_it_is_taken_back_at_once() -> None:
    log = Log()
    _with_and_without(log, sources=5, due=8)
    candidate = policy.Policy.of({**SCOUT_FIRST, **LEARNING_FIRST})
    found = policy.hold(candidate, log.decisions, without=policy.Policy.of(SCOUT_FIRST))
    assert str(found.verdict) == "reject" and found.tally.decisions < policy.TRIAL_DECISIONS


def test_a_trial_counts_only_the_decisions_after_it_went_in(
    folio: FolioStore, registry: SelfChangeRegistry
) -> None:
    log = Log()
    log.sources_pays(10)
    change = admit(folio, registry, log, "choice.sources", SCOUT_FIRST["choice.sources"])
    report = one_round(folio, registry, log)
    assert state_of(registry, change) is State.TRIAL, report["checked"]
    log.sources_pays(10, half="practice")
    report = one_round(folio, registry, log)
    assert state_of(registry, change) is State.LIVE, report["checked"]


def test_a_value_the_person_locked_on_trial_is_neither_kept_nor_taken_back(
    folio: FolioStore, registry: SelfChangeRegistry
) -> None:
    log = Log()
    log.sources_pays(10)
    change = admit(folio, registry, log, "choice.sources", SCOUT_FIRST["choice.sources"])
    assert registry.lock(Surface.FOLIO_POLICY, "choice.sources") is True
    log.sources_pays(10, pays=False)
    one_round(folio, registry, log)
    assert state_of(registry, change) is State.TRIAL
    assert policy.current().changed() == SCOUT_FIRST
    registry.rollback(change, OWNER)
    assert state_of(registry, change) is State.REVERTED and policy.current() == policy.FIXED


def test_a_value_on_trial_with_no_effect_in_this_version_is_taken_back(
    folio: FolioStore, registry: SelfChangeRegistry, rules: policy.PolicyStore
) -> None:
    log = Log()
    log.sources_pays(10)
    change = admit(folio, registry, log, "choice.sources", SCOUT_FIRST["choice.sources"])
    rules.write("choice.sources", json.dumps({"base": ["issue"], "value": ["scout", "nobody"]}))
    one_round(folio, registry, log)
    assert state_of(registry, change) is State.REVERTED


# ------------------------------------------------------------------ after an app update


def _hurts_only_together(log: Log) -> None:
    """:data:`SCOUT_FIRST` (older) and :data:`LEARNING_FIRST` (newer) hurt only together;
    the older one pays alone. Judged the newest first, each with and without itself, the
    newer one is taken back and the older one kept."""
    for picked, outcome, times in (("a", "clean", 16), ("c", "clean", 8)):
        for _ in range(times):
            log.due(picked, outcome)
    log.sources_pays(4)


def test_after_an_app_update_the_value_that_hurts_is_taken_back_not_the_older_one(
    folio: FolioStore, registry: SelfChangeRegistry, rules: policy.PolicyStore
) -> None:
    older = propose(registry, "choice.sources", SCOUT_FIRST["choice.sources"], author=OWNER)
    newer = propose(registry, "choice.standings", LEARNING_FIRST["choice.standings"], author=OWNER)
    for change in (older, newer):  # in effect and kept, as a round would have left them
        rules.write(change.target, change.after)
        registry.store.move(change.id, State.LIVE, actor="gate")
        registry.store.set_note(change.id, "kept")
    with registry.store._lock:  # noqa: SLF001 - a learned value is the learner's, not the person's
        registry.store._db().execute("UPDATE changes SET author = ?", (policy.LEARNER,))  # noqa: SLF001
        registry.store._db().commit()  # noqa: SLF001
    log = Log()
    _hurts_only_together(log)
    one_round(folio, registry, log, app="6.1.1")
    assert {state_of(registry, c.id) for c in (older, newer)} == {State.LIVE}, "no update yet"
    one_round(folio, registry, log, app="6.2.0")
    assert state_of(registry, newer.id) is State.REVERTED
    assert state_of(registry, older.id) is State.LIVE
    assert policy.current().changed() == SCOUT_FIRST


# ------------------------------------------------------------------ the learner


def test_the_learner_proposes_one_value_from_the_practice_half(
    folio: FolioStore, registry: SelfChangeRegistry
) -> None:
    log = Log()
    log.sources_pays(10, half="practice")
    for _ in range(3):  # another value would do better too, if less
        log.due("a", "clean", half="practice")
    proposed = one_round(folio, registry, log)["proposed"]
    assert proposed is not None
    assert (proposed["target"], tuple(proposed["value"])) == (
        "choice.sources",
        SCOUT_FIRST["choice.sources"],
    )
    assert proposed["state"] == "proposed", "it waits for its measurement"
    assert one_round(folio, registry, log)["proposed"] is None, "one value at a time"


def test_the_learner_never_looks_at_the_gates_half(
    folio: FolioStore, registry: SelfChangeRegistry
) -> None:
    log = Log()
    log.sources_pays(10)
    assert one_round(folio, registry, log)["proposed"] is None


def test_the_learner_needs_enough_ended_decisions_of_its_own_half(
    folio: FolioStore, registry: SelfChangeRegistry
) -> None:
    log = Log()
    log.sources_pays(9, half="practice")
    log.unended(5, half="practice")
    assert one_round(folio, registry, log)["proposed"] is None


def test_the_learner_proposes_the_neighbour_that_did_best(
    folio: FolioStore, registry: SelfChangeRegistry
) -> None:
    log = Log()
    log.sources_pays(10, half="practice")
    for _ in range(3):
        log.due("a", "clean", half="practice")
    proposed = one_round(folio, registry, log)["proposed"]
    assert proposed is not None and proposed["target"] == "choice.sources"


def test_the_learner_never_proposes_a_value_that_games_the_metric(
    folio: FolioStore, registry: SelfChangeRegistry
) -> None:
    log = Log()
    log.mastered_pays(12, half="practice")
    assert one_round(folio, registry, log)["proposed"] is None


def test_the_learner_leaves_a_locked_setting_alone(
    folio: FolioStore, registry: SelfChangeRegistry
) -> None:
    assert registry.lock(Surface.FOLIO_POLICY, "choice.sources") is True
    log = Log()
    log.sources_pays(10, half="practice")
    assert one_round(folio, registry, log)["proposed"] is None


def test_a_value_the_person_locked_on_trial_does_not_stop_the_learner(
    folio: FolioStore, registry: SelfChangeRegistry
) -> None:
    log = Log()
    log.sources_pays(10)
    admit(folio, registry, log, "choice.sources", SCOUT_FIRST["choice.sources"])
    assert one_round(folio, registry, log)["proposed"] is None, "its trial runs"
    registry.lock(Surface.FOLIO_POLICY, "choice.sources")
    for _ in range(12):
        log.due("b", "clean", half="practice")
        log.due("c", "failed", half="practice")
    proposed = one_round(folio, registry, log)["proposed"]
    assert proposed is not None and proposed["target"] == "choice.standings"


def test_a_round_runs_once_a_day_and_never_while_stopped(
    folio: FolioStore, registry: SelfChangeRegistry
) -> None:
    now = wall()
    assert policy.learn(folio, registry, now=now, app="1") is not None
    assert policy.learn(folio, registry, now=now + policy.ROUND_MS - 1, app="1") is None
    assert policy.learn(folio, registry, now=now + policy.ROUND_MS, app="1") is not None
    assert (
        policy.learn(folio, registry, now=now + 3 * policy.ROUND_MS, app="1", stopped=True) is None
    )
    assert policy.learn(folio, None, now=now + 3 * policy.ROUND_MS, app="1") is None


# ------------------------------------------------------------------ what the learner skips


def _favours_sources(log: Log) -> None:
    log.sources_pays(10, half="practice")


def test_a_value_the_person_took_back_is_not_proposed_again_for_a_month(
    folio: FolioStore, registry: SelfChangeRegistry
) -> None:
    log = Log()
    log.sources_pays(10)
    change = admit(folio, registry, log, "choice.sources", SCOUT_FIRST["choice.sources"])
    registry.rollback(change, OWNER)
    _favours_sources(log)
    assert one_round(folio, registry, log)["proposed"] is None
    later = one_round(folio, registry, log, now=wall() + policy.SKIP_MS + DAY)["proposed"]
    assert later is not None and later["target"] == "choice.sources"


def test_a_value_its_trial_took_back_is_not_proposed_again_in_the_same_round(
    folio: FolioStore, registry: SelfChangeRegistry
) -> None:
    log = Log()
    log.sources_pays(10)
    change = admit(folio, registry, log, "choice.sources", SCOUT_FIRST["choice.sources"])
    log.sources_pays(10, pays=False)
    _favours_sources(log)
    report = one_round(folio, registry, log)
    assert state_of(registry, change) is State.REVERTED
    assert report["proposed"] is None


def test_a_value_declined_after_waiting_is_left_out_for_a_month_from_its_decline(
    folio: FolioStore, registry: SelfChangeRegistry
) -> None:
    change = propose(registry, "choice.sources", SCOUT_FIRST["choice.sources"])
    log = Log()
    log.even(5)
    declined_at = wall() + policy.WAIT_MS + DAY
    one_round(folio, registry, log, now=declined_at)
    assert state_of(registry, change.id) is State.BLOCKED
    _favours_sources(log)
    assert one_round(folio, registry, log, now=declined_at + DAY)["proposed"] is None
    again = one_round(folio, registry, log, now=declined_at + policy.SKIP_MS + DAY)["proposed"]
    assert again is not None and again["target"] == "choice.sources"


def test_a_value_that_waits_is_never_proposed_twice(
    folio: FolioStore, registry: SelfChangeRegistry, rules: policy.PolicyStore
) -> None:
    """A value that waits for nothing it could be measured by (no handler took it) is not
    proposed again beside it."""
    waiting = registry.propose(
        Draft(
            Surface.FOLIO_POLICY,
            "choice.sources",
            text("choice.sources", SCOUT_FIRST["choice.sources"]),
            author=policy.LEARNER,
        ),
        handler=None,
    )
    registry.store.move(waiting.id, State.PROPOSED, actor="test")
    with registry.store._lock:  # noqa: SLF001 - a candidate that waits for a check, not a measurement
        registry.store._db().execute(
            "UPDATE changes SET waits = 'check' WHERE id = ?", (waiting.id,)
        )  # noqa: SLF001
        registry.store._db().commit()  # noqa: SLF001
    log = Log()
    _favours_sources(log)
    assert one_round(folio, registry, log)["proposed"] is None


def test_a_value_the_stop_refused_is_proposed_once_the_stop_is_lifted(
    folio: FolioStore, registry: SelfChangeRegistry
) -> None:
    change = propose(registry, "choice.sources", SCOUT_FIRST["choice.sources"])
    registry.store.move(change.id, State.BLOCKED, actor="lock", note=STOPPED_REASON)
    log = Log()
    _favours_sources(log)
    proposed = one_round(folio, registry, log)["proposed"]
    assert proposed is not None and proposed["target"] == "choice.sources"


# ------------------------------------------------------------------ what the page reads


def test_the_page_reads_what_the_round_measured_and_never_replays(
    folio: FolioStore, registry: SelfChangeRegistry, rules: policy.PolicyStore, ranged: FakeRange
) -> None:
    log = Log()
    log.sources_pays(10)
    assert policy.overview(folio, registry)["measure"] is None, "no round yet"
    change = admit(folio, registry, log, "choice.sources", SCOUT_FIRST["choice.sources"])
    calls = len(ranged.given)
    found = policy.overview(folio, registry)
    assert len(ranged.given) == calls, "the page replays nothing"
    assert found["learned_differs"] and found["log"] == {"decisions": 20, "lot": 20}
    assert found["measure"]["learned"]["clean"] == 10 and found["measure"]["certain"]
    assert [c["id"] for c in found["changes"]] == [change]
    registry.rollback(change, OWNER)
    assert policy.overview(folio, registry)["learned_differs"] is False
    learned(rules, LEARNING_FIRST)
    assert policy.overview(folio, registry)["measure"] is None, "not the rules it measured"


def test_the_page_lists_the_values_the_newest_first_and_one_that_rests_as_resting(
    folio: FolioStore, registry: SelfChangeRegistry, rules: policy.PolicyStore
) -> None:
    log = Log()
    log.sources_pays(10)
    first = admit(folio, registry, log, "choice.sources", SCOUT_FIRST["choice.sources"])
    second = propose(registry, "choice.standings", LEARNING_FIRST["choice.standings"])
    rules.write("choice.sources", json.dumps({"base": ["issue"], "value": ["nobody"]}))
    found = policy.overview(folio, registry)
    assert [c["id"] for c in found["changes"]] == [second.id, first]
    shown = {c["id"]: c for c in found["changes"]}
    assert shown[first]["rests"] and not shown[second.id]["rests"]
    assert [e["name"] for e in found["resting"]] == ["choice.sources"]


def test_a_stored_decision_replays_with_its_lot_and_goals_withheld_as_stored() -> None:
    """The yardstick's pick of a decision is the choice without a lot, by its own goals and
    moment (what ``pick`` gives a rule)."""
    log = Log()
    found = log.add([offer("i", source="issue"), offer("s")], "s", "clean", seed=0)
    assert policy.pick(policy.FIXED, found) == "i"
    assert policy.pick(policy.Policy.of(SCOUT_FIRST), replace(found, lot=False)) == "s"

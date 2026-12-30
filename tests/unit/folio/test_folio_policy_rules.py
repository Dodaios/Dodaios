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
from dodaios.self_change.registry import LOCKED_REASON, STOPPED_REASON, UNREADABLE_REASON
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


def test_the_documented_clocks_and_counts_are_what_the_docs_say() -> None:
    """docs/folio.md: a round at most once in 20 hours, the gate's 20 decisions, a trial's 30,
    a candidate declined after 30 days, a value left out for 30 days."""
    assert policy.ROUND_MS == 20 * 3_600_000
    assert policy.MIN_DECISIONS == 20
    assert policy.TRIAL_DECISIONS == 30
    assert policy.WAIT_MS == 30 * DAY
    assert policy.SKIP_MS == 30 * DAY


def test_the_learners_moves_are_one_step_or_two_neighbouring_names_swapped() -> None:
    sources = policy.INDEX["choice.sources"]
    assert sources.neighbours(sources.default) == [
        ("scout", "issue", "signal", "idea"),
        ("issue", "signal", "scout", "idea"),
        ("issue", "scout", "idea", "signal"),
    ]
    assert policy.INDEX["choice.doubt"].neighbours(1.0) == [0.75, 1.25]
    assert policy.INDEX["cell.mastered_span"].neighbours(5) == [4], "never past the limits"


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


def _table() -> dict[str, tuple[str, str, str]]:
    """The table of values in docs/folio.md: each name with what it ships with, its limits
    and whether the log judges it, as the table words them (a row of names split up)."""
    text = (Path(__file__).resolve().parents[3] / "docs" / "folio.md").read_text(encoding="utf-8")
    head = "| Value | Ships with | Limits | Judged on the log |"
    rows = text.split(head, 1)[1].split("\n\n", 1)[0].splitlines()[2:]
    found: dict[str, tuple[str, str, str]] = {}
    for row in rows:
        value, ships, limits, judged = (cell.strip() for cell in row.strip("|").split(" | "))
        names = [part.split("`")[1] for part in value.split(":")[0].split(", ")]
        if len(names) == 1:
            found[names[0]] = (ships, limits, judged)
            continue
        for name, one, bounds in zip(names, ships.split(", "), limits.split(", "), strict=True):
            found[name] = (one, bounds.replace("–", " to "), judged)
    return found


def test_the_table_of_values_is_the_policys() -> None:
    """docs/folio.md lists every value with what it ships with, its limits and whether the
    log judges it: the table and the policy say the same of each."""
    table = _table()
    assert sorted(table) == sorted(setting.name for setting in policy.SETTINGS)
    for setting in policy.SETTINGS:
        ships, limits, judged = table[setting.name]
        assert judged == ("yes" if setting.replayed else "no"), setting.name
        if setting.is_order:
            assert limits == "any order", setting.name
            assert [word.split()[0] for word in ships.split(", ")] == list(setting.default)
            continue
        low, high = (float(bound) for bound in limits.split(",")[0].split(" to "))
        assert (float(ships), low, high) == (setting.default, setting.low, setting.high), (
            setting.name
        )
        assert ("in quarters" in limits) == (setting.step == 0.25), setting.name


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
    with pytest.raises(policy.PolicyError, match="opens at 5 of 4"):
        policy.Policy.of({"goal.source_open_at": 5, "goal.source_target": 0})
    with pytest.raises(policy.PolicyError, match="lower median"):
        policy.Policy.of({"goal.nudges_target": 2})
    assert policy.Policy.of({"cell.mastered_span": 4, "cell.mastered_clean": 3})
    assert policy.Policy.of({"choice.flat_gain": 2, "cell.progress_span": 2})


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


@pytest.mark.parametrize(
    ("name", "value"),
    [("rest.after", 4), ("rest.days", 20), ("cell.rest_after", 8), ("goal.source_span", 6)],
)
def test_a_stored_value_nothing_can_measure_rests_and_keeps_the_shipped_one(
    tmp_path: Path, name: str, value: int
) -> None:
    """The rests and the goals' numbers keep the values they ship with until a measurement
    for them exists: written into the learned values' file anyway, within its limits, such a
    value rests and says why, and the policy in effect is the fixed one."""
    assert not policy.INDEX[name].replayed
    path = tmp_path / policy.FILE_NAME
    path.write_text(json.dumps({name: text(name, value)}), encoding="utf-8")
    store = policy.PolicyStore(path)
    (entry,) = store.entries()
    assert (entry.name, entry.status, entry.code) == (name, "dormant", "unmeasured")
    assert store.policy() == policy.FIXED
    assert store.policy()[name] == policy.default(name) != value


def test_a_set_that_breaks_a_limit_keeps_the_most_that_fit(tmp_path: Path) -> None:
    """A span of 3 cannot stand beside the shipped clean count of 4; the order of the
    sources still can: it stays in effect, and the span rests with its reason."""
    path = tmp_path / policy.FILE_NAME
    texts = {
        "cell.mastered_span": text("cell.mastered_span", 3),
        "choice.sources": text("choice.sources", SCOUT_FIRST["choice.sources"]),
    }
    path.write_text(json.dumps(texts), encoding="utf-8")
    store = policy.PolicyStore(path)
    assert store.policy().changed() == SCOUT_FIRST
    (resting,) = [e for e in store.entries() if e.status == "dormant"]
    assert (resting.name, resting.code) == ("cell.mastered_span", "beside")
    assert resting.fields == {"together": [{"name": "cell.mastered_clean", "value": 4}]}


def test_the_rules_without_a_value_are_what_taking_it_back_leaves(
    registry: SelfChangeRegistry, rules: policy.PolicyStore
) -> None:
    """What a value adds is judged against the rules a take-back leaves, as the registry
    leaves them: taking back a clean count of three also takes back the span of three that
    could only stand beside it, and the span of four before that is in effect again; a
    later value of a setting is judged against the earlier one, not the shipped value."""
    clean = kept(registry, rules, "cell.mastered_clean", 3)
    kept(registry, rules, "cell.mastered_span", 4)
    three = kept(registry, rules, "cell.mastered_span", 3)
    kept(registry, rules, "choice.doubt", 1.25)
    more = kept(registry, rules, "choice.doubt", 1.5)

    def without(change_id: str) -> dict[str, Any]:
        found = registry.store.get(change_id)
        assert found is not None
        return policy._without(registry, found).changed()  # noqa: SLF001

    assert without(more) == {
        "cell.mastered_clean": 3,
        "cell.mastered_span": 3,
        "choice.doubt": 1.25,
    }
    left = without(clean)
    assert left == {"cell.mastered_span": 4, "choice.doubt": 1.5}
    registry.rollback(clean, OWNER)
    assert policy.current().changed() == left, "the registry leaves what the check judged against"
    assert state_of(registry, three) is State.REVERTED


def test_the_rules_without_a_value_keep_a_value_the_person_locked_resting(
    registry: SelfChangeRegistry, rules: policy.PolicyStore
) -> None:
    """As the registry leaves it: a span of three the person locked stays, resting, when the
    clean count it stood beside is taken back, so the span of four before it is not in
    effect again: the shipped five is."""
    clean = kept(registry, rules, "cell.mastered_clean", 3)
    kept(registry, rules, "cell.mastered_span", 4)
    kept(registry, rules, "cell.mastered_span", 3)
    assert registry.lock(Surface.FOLIO_POLICY, "cell.mastered_span") is True
    found = registry.store.get(clean)
    assert found is not None
    left = policy._without(registry, found).changed()  # noqa: SLF001
    assert left == {}
    registry.rollback(clean, OWNER)
    assert policy.current().changed() == left


def test_why_a_value_rests_is_said_for_a_page_to_word(tmp_path: Path) -> None:
    """Outside the limits, off the steps within them, not a number, not a whole number, not
    an order of the names, no such setting, unreadable: each its own code."""
    path = tmp_path / policy.FILE_NAME
    texts = {
        "cell.mastered_span": json.dumps({"base": 5, "value": 11}),
        "choice.doubt": json.dumps({"base": 1.0, "value": 1.1}),
        "choice.wait_weight": json.dumps({"base": 0.5, "value": "much"}),
        "choice.try_first": json.dumps({"base": 2, "value": 2.5}),
        "choice.sources": json.dumps({"base": [], "value": ["scout", "forum"]}),
        "no.such": json.dumps({"base": 1, "value": 2}),
        "rest.days": "{not json",
    }
    path.write_text(json.dumps(texts), encoding="utf-8")
    found = {e.name: (e.code, dict(e.fields)) for e in policy.PolicyStore(path).entries()}
    assert found == {
        "cell.mastered_span": ("outside", {"low": 3, "high": 5, "step": 1}),
        "choice.doubt": ("step", {"low": 0.5, "high": 2.0, "step": 0.25}),
        "choice.wait_weight": ("number", {"low": 0.25, "high": 2.0, "step": 0.25}),
        "choice.try_first": ("whole", {"low": 2, "high": 5, "step": 1}),
        "choice.sources": ("order", {}),
        "no.such": ("unknown", {}),
        "rest.days": ("unreadable", {}),
    }


def test_the_store_reads_the_file_again_when_another_process_rewrote_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / policy.FILE_NAME
    reader = policy.PolicyStore(path)
    assert reader.policy() == policy.FIXED
    policy.PolicyStore(path).write(
        "choice.sources", text("choice.sources", SCOUT_FIRST["choice.sources"])
    )
    later = time.monotonic() + policy.PolicyStore.LOOK_EVERY_S + 1
    monkeypatch.setattr(policy.time, "monotonic", lambda: later)
    assert reader.policy().changed() == SCOUT_FIRST


# ------------------------------------------------------------------ the gate


def test_a_candidate_that_beats_the_fixed_rule_passes_the_gate() -> None:
    log = Log()
    log.sources_pays(10)
    found = policy.judge(policy.Policy.of(SCOUT_FIRST), log.decisions)
    assert found.accepted, found.reason
    # The scout's 10 runs, each drawn among 2, stand for all 20 decisions: the candidate
    # would have merged as built in every one of them, the fixed rule in none.
    assert (found.tally.rule_clean, found.tally.reference_clean, found.tally.decisions) == (
        20,
        0,
        20,
    )


def test_too_few_decisions_drawn_by_lot_say_so() -> None:
    log = Log()
    log.sources_pays(9)
    found = policy.judge(policy.Policy.of(SCOUT_FIRST), log.decisions)
    assert str(found.verdict) == "undecided" and "too few" in found.reason
    counts = found.public()["counts"]
    assert (counts["too_few"], counts["need"], counts["decisions"]) == (True, 20, 18)
    # Decided on its range, it never says too few; a trial asks for no number at all.
    log.sources_pays(1)
    assert (
        policy.judge(policy.Policy.of(SCOUT_FIRST), log.decisions).public()["counts"]["too_few"]
        is False
    )
    trial = policy.hold(policy.Policy.of(SCOUT_FIRST), log.decisions).public()["counts"]
    assert (trial["too_few"], trial["need"]) == (False, 0)


def test_the_gate_turns_down_on_fewer_than_twenty_decisions_what_is_clearly_worse() -> None:
    """Too few waits only when nothing else decides: clearly behind, or falling foul of the
    guardrail, turns a candidate down on any number of decisions."""
    log = Log()
    log.mastered_pays(5)
    found = policy.judge(policy.Policy.of(GAMED), log.decisions)
    assert found.tally.decisions < policy.MIN_DECISIONS
    assert str(found.verdict) == "reject" and "counts as mastered" in found.reason
    log = Log()
    log.sources_pays(9, pays=False)
    found = policy.judge(policy.Policy.of(SCOUT_FIRST), log.decisions)
    assert found.tally.decisions < policy.MIN_DECISIONS
    assert str(found.verdict) == "reject" and "clearly behind" in found.reason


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
    # Certainly ahead of the policy in effect is not enough: against the fixed rule too.
    log = Log()
    log.sources_pays(10, pays=False)
    found = policy.judge(policy.FIXED, log.decisions, in_effect=policy.Policy.of(SCOUT_FIRST))
    assert str(found.verdict) == "undecided"
    assert "not certain yet against the fixed rule" in found.reason


def test_a_candidate_clearly_worse_than_the_fixed_rule_is_turned_down() -> None:
    log = Log()
    log.sources_pays(10, pays=False)
    assert str(policy.judge(policy.Policy.of(SCOUT_FIRST), log.decisions).verdict) == "reject"
    # Also when it picks as the policy in effect does: behind the fixed rule is enough.
    candidate = policy.Policy.of({**SCOUT_FIRST, "choice.doubt": 1.25})
    found = policy.judge(candidate, log.decisions, in_effect=policy.Policy.of(SCOUT_FIRST))
    assert str(found.verdict) == "reject" and "behind the fixed rule" in found.reason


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
    """Ahead of the fixed rule, and not certainly ahead of the rules in effect: it waits."""
    log = Log()
    log.sources_pays(20)
    for _ in range(3):
        log.due("c", "clean")
        log.due("a", "failed")
    candidate = policy.Policy.of({**SCOUT_FIRST, **LEARNING_FIRST})
    assert policy.judge(candidate, log.decisions).accepted, "ahead of the fixed rule"
    found = policy.judge(candidate, log.decisions, in_effect=policy.Policy.of(SCOUT_FIRST))
    assert str(found.verdict) == "undecided"
    assert "not certain yet against the policy in effect" in found.reason


def test_the_gate_weighs_a_draw_by_the_proposals_it_was_drawn_among() -> None:
    """#2422's measure: a rule agrees with a draw among k proposals one time in k, so the run
    stands for k decisions. 300 decisions among two, where the scout's runs merged and the
    issue's failed, and 700 among ten, where the issue's merged: counted once each, the
    candidate (the scout first) would look better; weighted, it merged as built in 300 of
    the 1000, the fixed rule in 700, as the decision log's own replay counts them."""
    log = Log()
    for _ in range(150):
        log.add([offer("i", source="issue"), offer("s")], "s", "clean")
        log.add([offer("i", source="issue"), offer("s")], "i", "failed")
    ten = [offer("i2", source="issue"), offer("s2")] + [offer(f"e{n}", place=1) for n in range(8)]
    for _ in range(70):
        log.add(ten, "i2", "clean")
        for other in ("s2", *(f"e{n}" for n in range(8))):
            log.add(ten, other, "failed")
    candidate = policy.Policy.of(SCOUT_FIRST)
    found = policy.judge(candidate, log.decisions)
    assert str(found.verdict) == "reject", found.reason
    assert (found.tally.rule_clean, found.tally.reference_clean) == (300, 700)
    replayed = decisions.replay(lambda d: policy.pick(candidate, d), log.decisions)["lot"]
    assert (replayed["outcomes"]["clean"], replayed["known"]) == (300, 1000)


def _wide(log: Log, *, half: str = "gate") -> None:
    """One decision drawn among 30 proposals, whose lot fell on one no rule starts."""
    pool = [offer("i", source="issue"), offer("s")] + [offer(f"e{n}", place=1) for n in range(28)]
    log.add(pool, "e0", "failed", half=half)


def test_one_decision_drawn_among_many_proposals_leaves_the_rest_deciding() -> None:
    """A range divided by one largest weight for all would shrink every other difference
    towards zero: the decisions drawn among the most proposals, at most one in ten, are read
    apart, and the rest still decide, at the gate and when a kept value is judged again."""
    good = Log()
    good.sources_pays(40)
    _wide(good)
    found = policy.judge(policy.Policy.of(SCOUT_FIRST), good.decisions)
    assert found.accepted, found.reason
    bad = Log()
    bad.sources_pays(40, pays=False)
    _wide(bad)
    found = policy.recheck(policy.Policy.of(SCOUT_FIRST), bad.decisions)
    assert str(found.verdict) == "reject" and "clearly behind" in found.reason
    assert -1.0 <= found.low <= found.high < 0.0
    assert found.mean == pytest.approx(-80 / 81), "the weighted mean of every difference"


def test_each_part_of_a_range_is_read_at_its_share_of_the_level(ranged: FakeRange) -> None:
    """The common part, divided by its own largest weight (2), at 80 of 81 of the level; the
    wide one, divided by its own (30), at 1 of 81: wrong together no more often than one."""
    log = Log()
    log.sources_pays(40)
    _wide(log)
    tally = policy.compare(policy.Policy.of(SCOUT_FIRST), policy.FIXED, log.decisions)
    policy._interval(tally)  # noqa: SLF001
    assert [len(given) for given in ranged.given] == [80, 1]
    assert sorted(set(ranged.given[0])) == [0.0, 1.0] and ranged.given[1] == [0.0]
    assert ranged.levels == pytest.approx([policy.LEVEL * 80 / 81, policy.LEVEL / 81])


def test_the_counts_shown_never_say_more_than_the_decisions_drawn() -> None:
    """The lot drew b, one of three, at every decision: the runs the rule agrees with stand
    for 18 decisions of 6. Shown as "x of 6", both rules scaled alike, never "18 of 6"."""
    log = Log()
    for _ in range(6):
        log.due("b", "clean")
    rules = policy.Policy.of({**SCOUT_FIRST, **LEARNING_FIRST})
    tally = policy.compare(rules, policy.FIXED, log.decisions)
    assert (tally.rule_clean, tally.rule_stands, tally.decisions) == (18, 18, 6)
    counts = tally.public()
    assert (counts["learned"]["clean"], counts["fixed"]["clean"], counts["decisions"]) == (6, 0, 6)


def test_a_candidate_that_adds_nothing_to_the_policy_in_effect_is_never_let_in() -> None:
    """Carried by a value already in effect, ahead of the fixed rule, and picking the same as
    the policy in effect on every decision: what it adds is nothing, and it waits."""
    log = Log()
    log.sources_pays(10)
    in_effect = policy.Policy.of(SCOUT_FIRST)
    candidate = policy.Policy.of({**SCOUT_FIRST, "choice.doubt": 1.25})
    assert policy.judge(candidate, log.decisions).accepted, "against the fixed rule alone"
    found = policy.judge(candidate, log.decisions, in_effect=in_effect)
    assert str(found.verdict) == "undecided"
    assert "not certain yet against the policy in effect" in found.reason


def test_a_candidate_clearly_behind_the_policy_in_effect_is_turned_down() -> None:
    log = Log()
    log.sources_pays(20)
    for _ in range(12):
        log.due("c", "clean")
        log.due("a", "failed")
    candidate = policy.Policy.of({**SCOUT_FIRST, **LEARNING_FIRST})
    found = policy.judge(candidate, log.decisions, in_effect=policy.Policy.of(SCOUT_FIRST))
    assert str(found.verdict) == "reject" and "behind the policy in effect" in found.reason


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
    """30 decisions: ahead of the fixed rule in clean merges (18 to 12), the range not sure."""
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
    # Also when it picks as the rules without it do: behind the fixed rule is enough.
    candidate = policy.Policy.of({**SCOUT_FIRST, "choice.doubt": 1.25})
    found = policy.hold(candidate, log.decisions, without=policy.Policy.of(SCOUT_FIRST))
    assert str(found.verdict) == "reject" and "behind the fixed rule" in found.reason


def test_a_trial_waits_for_its_count_and_is_then_kept_when_ahead() -> None:
    log = Log()
    log.sources_pays(3)
    log.even(5)
    assert str(policy.hold(policy.Policy.of(SCOUT_FIRST), log.decisions).verdict) == "undecided"
    log = Log()
    _ahead_but_unsure(log)
    found = policy.hold(policy.Policy.of(SCOUT_FIRST), log.decisions)
    assert found.accepted and (found.tally.rule_clean, found.tally.reference_clean) == (18, 12)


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


def test_a_trial_that_adds_nothing_to_the_rules_without_it_is_never_kept() -> None:
    """Ahead of the fixed rule only thanks to the value before it: it waits while its range
    is certain against the fixed rule alone, and at its count it is taken back."""
    candidate = policy.Policy.of({**SCOUT_FIRST, "choice.doubt": 1.25})
    without = policy.Policy.of(SCOUT_FIRST)
    log = Log()
    log.sources_pays(10)
    assert policy.hold(candidate, log.decisions).accepted, "against the fixed rule alone"
    assert str(policy.hold(candidate, log.decisions, without=without).verdict) == "undecided"
    log.sources_pays(5)
    found = policy.hold(candidate, log.decisions, without=without)
    assert found.tally.decisions == policy.TRIAL_DECISIONS
    assert (
        str(found.verdict) == "reject"
        and "ahead of the fixed rule and of the rules" in found.reason
    )


def test_a_trial_taken_back_at_its_count_says_each_count_of_its_decisions() -> None:
    """30 decisions drawn among ten: the runs a rule agrees with stand for more decisions
    than were drawn, so every count the reason gives is scaled as the page shows it, never
    above 30, and the fixed rule is named once when it is the rules without the value."""
    pool = [offer("i", source="issue"), offer("s")] + [offer(f"e{n}", place=1) for n in range(8)]
    log = Log()
    for n in range(6):
        log.add(pool, "i", "clean" if n < 4 else "failed")
    for n in range(5):
        log.add(pool, "s", "clean" if n < 3 else "failed")
    for n in range(19):
        log.add(pool, f"e{n % 8}", "failed")
    found = policy.hold(policy.Policy.of(SCOUT_FIRST), log.decisions)
    assert str(found.verdict) == "reject"
    assert found.reason.endswith(
        "merged as built in 15 of 30 decisions drawn by lot, the fixed rule in 20"
    )
    candidate = policy.Policy.of({**SCOUT_FIRST, "choice.doubt": 1.25})
    found = policy.hold(candidate, log.decisions, without=policy.Policy.of(SCOUT_FIRST))
    assert str(found.verdict) == "reject"
    assert found.reason.endswith(
        "merged as built in 15 of 30 decisions drawn by lot, the fixed rule in 20, "
        "the rules without it in 15"
    ), found.reason
    # The rules without it (team talk first) agree with the lot most often: all three counts
    # are scaled by what their runs stand for, 80 decisions, never two scales.
    pool = [offer("i", source="issue"), offer("s"), offer("g", source="signal")]
    pool += [offer(f"e{n}", place=1) for n in range(7)]
    log = Log()
    for picked, clean, times in (("i", 4, 6), ("s", 3, 5), ("g", 2, 8), ("e0", 0, 11)):
        for n in range(times):
            log.add(pool, picked, "clean" if n < clean else "failed")
    signal_first = {"choice.sources": ("signal", "issue", "scout", "idea")}
    found = policy.hold(
        policy.Policy.of(SCOUT_FIRST), log.decisions, without=policy.Policy.of(signal_first)
    )
    assert str(found.verdict) == "reject", found.reason
    assert found.reason.endswith(
        "merged as built in 11 of 30 decisions drawn by lot, the fixed rule in 15, "
        "the rules without it in 8"
    ), found.reason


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


# ------------------------------------------------------------------ kept, every round


def kept(registry: SelfChangeRegistry, rules: policy.PolicyStore, name: str, value: Any) -> str:
    """Put ``value`` in effect and kept, the learner's, as a round would have left it: its id."""
    change = propose(registry, name, value, author=OWNER)
    rules.write(change.target, change.after)
    registry.store.move(change.id, State.LIVE, actor="gate")
    registry.store.set_note(change.id, "kept")
    with registry.store._lock:  # noqa: SLF001 - a learned value is the learner's, not the person's
        registry.store._db().execute(  # noqa: SLF001
            "UPDATE changes SET author = ? WHERE id = ?", (policy.LEARNER, change.id)
        )
        registry.store._db().commit()  # noqa: SLF001
    return change.id


def _hurts_only_together(log: Log) -> None:
    """:data:`SCOUT_FIRST` (older) and :data:`LEARNING_FIRST` (newer) hurt only together;
    the older one pays alone. Judged the newest first, each with and without itself, the
    newer one is taken back and the older one kept."""
    for picked, outcome, times in (("a", "clean", 16), ("c", "clean", 8)):
        for _ in range(times):
            log.due(picked, outcome)
    log.sources_pays(4)


def test_a_kept_value_that_hurts_is_taken_back_not_the_older_one(
    folio: FolioStore, registry: SelfChangeRegistry, rules: policy.PolicyStore
) -> None:
    """Every round, with no app update: the newest first, each with and without itself."""
    older = kept(registry, rules, "choice.sources", SCOUT_FIRST["choice.sources"])
    newer = kept(registry, rules, "choice.standings", LEARNING_FIRST["choice.standings"])
    log = Log()
    _hurts_only_together(log)
    report = one_round(folio, registry, log)
    assert state_of(registry, newer) is State.REVERTED
    assert state_of(registry, older) is State.LIVE
    assert policy.current().changed() == SCOUT_FIRST
    assert [(r["step"], r["outcome"]) for r in report["checked"]] == [
        ("recheck", "reverted"),
        ("recheck", "live"),
    ]


def test_a_kept_value_is_taken_back_once_the_rules_without_it_are_clearly_ahead(
    folio: FolioStore, registry: SelfChangeRegistry, rules: policy.PolicyStore
) -> None:
    """Kept only while the rules without it do not do clearly better: the world turned,
    every round sees it."""
    change = kept(registry, rules, "choice.sources", SCOUT_FIRST["choice.sources"])
    log = Log()
    log.sources_pays(10)
    one_round(folio, registry, log)
    assert state_of(registry, change) is State.LIVE, "still ahead"
    log.sources_pays(30, pays=False)
    one_round(folio, registry, log)
    assert state_of(registry, change) is State.REVERTED
    assert policy.current() == policy.FIXED


def test_a_kept_value_is_judged_by_what_it_adds_not_against_the_fixed_rule(
    folio: FolioStore, registry: SelfChangeRegistry, rules: policy.PolicyStore
) -> None:
    """As the night keeps a change: with it against without it. The newer value changes no
    pick beside the older one and stays, though the rules with it are clearly behind the
    fixed rule; the older one, which the rules without it beat clearly, goes."""
    older = kept(registry, rules, "choice.sources", SCOUT_FIRST["choice.sources"])
    newer = kept(registry, rules, "choice.doubt", 1.25)
    log = Log()
    log.sources_pays(12, pays=False)
    one_round(folio, registry, log)
    assert (state_of(registry, newer), state_of(registry, older)) == (
        State.LIVE,
        State.REVERTED,
    )
    assert policy.current().changed() == {"choice.doubt": 1.25}
    (held,) = registry.store.evidence(newer)
    assert held["evidence"]["counts"]["against"] == "without", "said against the rules without it"


def _gain_gone(log: Log, *, practice: int, pays: bool) -> None:
    """On the gate's half the rules with :data:`SCOUT_FIRST` do a little worse than without
    it (10 decisions for it, 11 against), not clearly; on the practice half ``practice``
    pairs for it (``pays``) or against it."""
    log.sources_pays(10)
    log.sources_pays(11, pays=False)
    log.sources_pays(practice, half="practice", pays=pays)


def test_a_kept_value_whose_gain_is_gone_is_taken_back(
    folio: FolioStore, registry: SelfChangeRegistry, rules: policy.PolicyStore
) -> None:
    """The night's take-back: worse than without it on the gate's half and no better on the
    practice half, each on at least twenty decisions. Worse but not clearly, while the
    practice half still shows a gain, or shows too little, it stays as it is, unrecorded."""
    change = kept(registry, rules, "choice.sources", SCOUT_FIRST["choice.sources"])
    for practice, pays in ((10, True), (9, False)):
        log = Log()
        _gain_gone(log, practice=practice, pays=pays)
        assert one_round(folio, registry, log)["checked"] == []
        assert state_of(registry, change) is State.LIVE
        assert registry.store.evidence(change) == [], "a check that is not clear leaves no record"
    log = Log()
    _gain_gone(log, practice=10, pays=False)
    report = one_round(folio, registry, log)
    assert state_of(registry, change) is State.REVERTED
    assert "the gain it was let in for is gone" in report["checked"][0]["reason"]


def test_a_kept_value_that_falls_foul_of_the_guardrail_is_taken_back(
    folio: FolioStore, registry: SelfChangeRegistry, rules: policy.PolicyStore
) -> None:
    change = kept(registry, rules, "cell.mastered_clean", GAMED["cell.mastered_clean"])
    log = Log()
    log.mastered_pays(12)
    report = one_round(folio, registry, log)
    assert state_of(registry, change) is State.REVERTED
    assert "counts as mastered" in report["checked"][0]["reason"]


def test_a_kept_value_is_judged_on_the_gates_half_only(
    folio: FolioStore, registry: SelfChangeRegistry, rules: policy.PolicyStore
) -> None:
    """The gate's half judges it: the practice half, the learner's, neither takes back a
    value the gate's half shows ahead nor keeps one it shows clearly behind."""
    change = kept(registry, rules, "choice.sources", SCOUT_FIRST["choice.sources"])
    log = Log()
    log.sources_pays(10)
    log.sources_pays(30, half="practice", pays=False)
    one_round(folio, registry, log)
    assert state_of(registry, change) is State.LIVE
    log = Log()
    log.sources_pays(20, pays=False)
    log.sources_pays(60, half="practice")
    one_round(folio, registry, log)
    assert state_of(registry, change) is State.REVERTED


def test_a_kept_value_on_too_few_decisions_is_left_as_it_is(
    folio: FolioStore, registry: SelfChangeRegistry, rules: policy.PolicyStore
) -> None:
    """Fewer than twenty decisions on the gate's half that do not show it clearly behind:
    the check neither keeps it on record nor takes it back."""
    change = kept(registry, rules, "choice.sources", SCOUT_FIRST["choice.sources"])
    log = Log()
    log.sources_pays(9)
    assert one_round(folio, registry, log)["checked"] == []
    assert state_of(registry, change) is State.LIVE and registry.store.evidence(change) == []


def test_a_kept_value_that_holds_is_recorded_every_round(
    folio: FolioStore, registry: SelfChangeRegistry, rules: policy.PolicyStore
) -> None:
    """Every round judges a kept value again, and a check that holds is recorded each time,
    as the night records its checks: the case file says when it was last checked."""
    change = kept(registry, rules, "choice.sources", SCOUT_FIRST["choice.sources"])
    log = Log()
    log.sources_pays(10)
    one_round(folio, registry, log)
    one_round(folio, registry, log)
    rows = registry.store.evidence(change)
    assert [(r["step"], r["verdict"], r["evidence"]["split"]) for r in rows] == [
        ("settle", "accept", "recheck"),
        ("settle", "accept", "recheck"),
    ]
    assert state_of(registry, change) is State.LIVE


def test_an_app_update_never_keeps_a_value_on_trial(
    folio: FolioStore, registry: SelfChangeRegistry
) -> None:
    """Only its trial keeps a value on trial: the check after an update can only take back."""
    log = Log()
    log.sources_pays(10)
    change = admit(folio, registry, log, "choice.sources", SCOUT_FIRST["choice.sources"])
    one_round(folio, registry, log, app="9.9.9")  # an update; nothing new since it went in
    assert state_of(registry, change) is State.TRIAL


def test_an_app_update_takes_back_a_value_on_trial_that_does_clearly_worse_on_the_whole_log(
    folio: FolioStore, registry: SelfChangeRegistry
) -> None:
    log = Log()
    log.sources_pays(10)
    change = admit(folio, registry, log, "choice.sources", SCOUT_FIRST["choice.sources"])
    log.sources_pays(30, pays=False)
    log.sources_pays(1, half="practice")  # one new decision: its trial alone could not tell
    report = one_round(folio, registry, log, app="9.9.9")
    assert state_of(registry, change) is State.REVERTED
    assert report["checked"][0]["step"] == "recheck"


def test_a_kept_value_with_no_effect_in_this_version_is_taken_back(
    folio: FolioStore, registry: SelfChangeRegistry, rules: policy.PolicyStore
) -> None:
    """The registry never calls a value in effect that has none."""
    change = kept(registry, rules, "choice.sources", SCOUT_FIRST["choice.sources"])
    rules.write("choice.sources", json.dumps({"base": ["issue"], "value": ["scout", "nobody"]}))
    report = one_round(folio, registry, Log())
    assert state_of(registry, change) is State.REVERTED
    assert report["checked"][0]["step"] == "check"
    # Taken back without a replay: the page and the Learning Book say so, not a count.
    assert registry.store.evidence(change)[-1]["evidence"]["split"] == "check"


def test_taking_one_value_back_takes_back_what_could_only_stand_beside_it(
    registry: SelfChangeRegistry, rules: policy.PolicyStore
) -> None:
    """A chain of values: three in the window "mastered" is read over needs three clean
    instead of the shipped four. When the person takes the clean count back, the span of
    three rests and is taken back too, with the reason, and the span of four before it is in
    effect again: the registry and the rules in effect say the same."""
    clean = kept(registry, rules, "cell.mastered_clean", 3)
    four = kept(registry, rules, "cell.mastered_span", 4)
    three = kept(registry, rules, "cell.mastered_span", 3)
    assert policy.current().changed() == {"cell.mastered_clean": 3, "cell.mastered_span": 3}
    registry.rollback(clean, OWNER)
    assert [state_of(registry, c) for c in (clean, four, three)] == [
        State.REVERTED,
        State.LIVE,
        State.REVERTED,
    ]
    taken = registry.store.get(three)
    assert taken is not None and "more than half of 3 runs" in taken.note
    assert policy.current().changed() == {"cell.mastered_span": 4}
    assert all(entry.status == "live" for entry in rules.entries())


def test_a_value_the_person_locked_stays_resting_when_what_it_stood_beside_goes(
    registry: SelfChangeRegistry, rules: policy.PolicyStore
) -> None:
    """Every take-back counts, "revert everything since" too; a locked value is the
    person's, and stays, resting, with the reason the page words."""
    three = kept(registry, rules, "cell.mastered_span", 3)
    time.sleep(0.005)
    since = wall()
    kept(registry, rules, "cell.mastered_clean", 3)
    assert policy.current().changed() == {"cell.mastered_clean": 3, "cell.mastered_span": 3}
    registry.rollback_since(since, OWNER)
    assert state_of(registry, three) is State.REVERTED
    assert policy.current() == policy.FIXED and rules.read("cell.mastered_span") is None

    locked = kept(registry, rules, "cell.mastered_span", 3)
    clean = kept(registry, rules, "cell.mastered_clean", 3)
    assert registry.lock(Surface.FOLIO_POLICY, "cell.mastered_span") is True
    registry.rollback(clean, OWNER)
    assert state_of(registry, locked) is State.LIVE
    (resting,) = [e for e in rules.entries() if e.status == "dormant"]
    assert (resting.name, resting.code) == ("cell.mastered_span", "beside")


def test_a_take_back_takes_back_every_value_that_then_has_no_effect_as_the_assistants(
    registry: SelfChangeRegistry, rules: policy.PolicyStore
) -> None:
    """After the person's take-back, every learned value in effect that has no effect then
    goes too: the span that could only stand beside the clean count, and a value an older
    version stored outside today's limits. They are the assistant's take-backs, never the
    person's, so the Learning Book does not say the person took them back."""
    clean = kept(registry, rules, "cell.mastered_clean", 3)
    three = kept(registry, rules, "cell.mastered_span", 3)
    wider = kept(registry, rules, "choice.doubt", 1.25)
    stored = json.dumps({"base": 1.0, "value": 2.5}, sort_keys=True, separators=(",", ":"))
    with registry.store._lock:  # noqa: SLF001 - as an older version with wider limits left it
        registry.store._db().execute(  # noqa: SLF001
            "UPDATE changes SET after_text = ? WHERE id = ?", (stored, wider)
        )
        registry.store._db().commit()  # noqa: SLF001
    rules.write("choice.doubt", stored)
    registry.rollback(clean, OWNER)
    assert [state_of(registry, c) for c in (clean, three, wider)] == [State.REVERTED] * 3
    for cascaded in (three, wider):
        moves = [m for m in registry.store.history(cascaded) if m.get("dst") == "reverted"]
        assert moves and moves[-1]["actor"] != OWNER, moves
    assert policy.current() == policy.FIXED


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


def test_the_learner_never_proposes_the_shipped_value_of_a_setting(
    folio: FolioStore, registry: SelfChangeRegistry, rules: policy.PolicyStore
) -> None:
    """The way back to the shipped value is taking the learned one back. Here the shipped
    order of the standings would do best (work due again first), and is not proposed."""
    kept(registry, rules, "choice.sources", SCOUT_FIRST["choice.sources"])
    kept(registry, rules, "choice.standings", LEARNING_FIRST["choice.standings"])
    log = Log()
    log.sources_pays(10, half="practice")
    for _ in range(10):
        log.due("c", "clean", half="practice")
    report = one_round(folio, registry, log)
    assert policy.current().changed() == {**SCOUT_FIRST, **LEARNING_FIRST}
    assert report["proposed"] is None


def test_the_learner_proposes_only_what_does_better_than_the_fixed_rule_too(
    folio: FolioStore, registry: SelfChangeRegistry, rules: policy.PolicyStore
) -> None:
    """Ahead of the rules in effect and still behind the fixed rule, a value could never pass
    the gate: it is never proposed, and never holds the one place a candidate has."""
    kept(registry, rules, "choice.standings", LEARNING_FIRST["choice.standings"])
    log = Log()
    for _ in range(6):  # the scout first as well starts b, which merges; the rules in effect a
        log.due("b", "clean", half="practice")
        log.due("a", "failed", half="practice")
    for _ in range(10):  # the fixed rule starts c, which merges more often still
        log.due("c", "clean", half="practice")
    assert one_round(folio, registry, log)["proposed"] is None


def test_the_learner_proposes_only_what_does_better_than_the_rules_in_effect(
    folio: FolioStore, registry: SelfChangeRegistry, rules: policy.PolicyStore
) -> None:
    """With the scout first in effect, practice decisions where it pays leave no neighbour
    better than the rules in effect (some only as good, others ahead of the fixed rule): the
    learner proposes nothing, and the one place a candidate has stays free."""
    kept(registry, rules, "choice.sources", SCOUT_FIRST["choice.sources"])
    log = Log()
    log.sources_pays(10, half="practice")
    assert one_round(folio, registry, log)["proposed"] is None


def test_the_learner_proposes_nothing_while_a_value_is_on_trial(
    folio: FolioStore, registry: SelfChangeRegistry
) -> None:
    """One value at a time: while one is on trial, practice decisions that favour another
    leave it unproposed."""
    log = Log()
    log.sources_pays(10)
    trial = admit(folio, registry, log, "choice.sources", SCOUT_FIRST["choice.sources"])
    for _ in range(12):
        log.due("b", "clean", half="practice")
        log.due("c", "failed", half="practice")
    report = one_round(folio, registry, log)
    assert state_of(registry, trial) is State.TRIAL
    assert report["proposed"] is None, report["proposed"]


class _Values:
    """A handler of another surface (a parameter), as the night's store would be."""

    def __init__(self) -> None:
        self.texts: dict[str, str] = {}

    def read(self, target: str) -> str | None:
        return self.texts.get(target)

    def write(self, target: str, text: str | None) -> None:
        if text is None:
            self.texts.pop(target, None)
        else:
            self.texts[target] = text


def test_folios_round_measures_and_waits_for_its_own_surface_only(
    folio: FolioStore, registry: SelfChangeRegistry
) -> None:
    """A parameter of the assistant that waits for the night's gate: Folio's round neither
    measures it nor declines it, and it does not keep Folio's learner from proposing."""
    from dodaios.self_change.gate import PASS, CheckResult

    registry.register_handler(Surface.PARAMETER, _Values())
    registry.gate.register(Surface.PARAMETER, lambda _d, _g: CheckResult("parameter", PASS, "ok"))
    other = registry.propose(
        Draft(Surface.PARAMETER, "night.budget_share", "0.3", author="tuner", reason="t")
    )
    assert (other.state, other.waits) == (State.PROPOSED, "measurement"), other.note
    log = Log()
    log.sources_pays(10, half="practice")
    report = one_round(folio, registry, log)
    found = registry.store.get(other.id)
    assert found is not None and found.state is State.PROPOSED, (found.state, found.note)
    assert report["decided"] == []
    assert report["proposed"] is not None and report["proposed"]["target"] == "choice.sources"


def test_a_value_only_the_persons_lock_refused_is_proposed_once_it_is_unlocked(
    folio: FolioStore, registry: SelfChangeRegistry
) -> None:
    change = propose(registry, "choice.sources", SCOUT_FIRST["choice.sources"])
    assert registry.lock(Surface.FOLIO_POLICY, "choice.sources") is True
    refused = registry.store.get(change.id)
    assert refused is not None and (refused.state, refused.note) == (State.BLOCKED, LOCKED_REASON)
    assert registry.unlock(Surface.FOLIO_POLICY, "choice.sources") is True
    log = Log()
    log.sources_pays(10, half="practice")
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


def test_a_round_checks_what_is_in_effect_before_it_measures_a_candidate(
    folio: FolioStore, registry: SelfChangeRegistry
) -> None:
    """A candidate is measured beside the rules this round leaves in effect: the value on
    trial its own trial takes back first is not what the candidate is judged against."""
    log = Log()
    log.sources_pays(10)
    trial = admit(folio, registry, log, "choice.sources", SCOUT_FIRST["choice.sources"])
    waiting = propose(registry, "choice.standings", LEARNING_FIRST["choice.standings"])
    log.sources_pays(30, pays=False)
    for _ in range(14):  # work still being learned merges, the work due again does not
        log.due("a", "clean")
        log.due("c", "failed")
    one_round(folio, registry, log)
    assert state_of(registry, trial) is State.REVERTED
    assert state_of(registry, waiting.id) is State.TRIAL
    assert policy.current().changed() == LEARNING_FIRST


def test_evidence_measured_against_a_policy_no_longer_in_effect_lets_nothing_in(
    folio: FolioStore, registry: SelfChangeRegistry, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The person takes a value back while the gate replays a candidate measured beside it:
    the candidate is not let in on that measurement, and the next round measures it again."""
    log = Log()
    log.sources_pays(10)
    older = admit(folio, registry, log, "choice.sources", SCOUT_FIRST["choice.sources"])
    for _ in range(12):  # beside the scout first, work still being learned first starts b
        log.due("b", "clean")
        log.due("c", "failed")
    newer = propose(registry, "choice.standings", LEARNING_FIRST["choice.standings"]).id
    judge = policy.judge

    def judged(candidate: policy.Policy, found: Any, **kwargs: Any) -> policy.Evidence:
        evidence = judge(candidate, found, **kwargs)
        assert evidence.accepted, evidence.reason
        registry.rollback(older, OWNER)  # the person's Take back while the replay ran
        return evidence

    monkeypatch.setattr(policy, "judge", judged)
    one_round(folio, registry, log)
    assert state_of(registry, older) is State.REVERTED
    assert state_of(registry, newer) is State.PROPOSED
    assert policy.current() == policy.FIXED


def test_a_candidate_shown_better_on_the_first_round_after_thirty_days_goes_in(
    folio: FolioStore, registry: SelfChangeRegistry
) -> None:
    """Only a candidate the log could not decide in 30 days is declined: one shown better on
    the first round after them (the app was off) goes on trial."""
    change = propose(registry, "choice.sources", SCOUT_FIRST["choice.sources"])
    log = Log()
    log.sources_pays(10)
    one_round(folio, registry, log, now=wall() + policy.WAIT_MS + DAY)
    assert state_of(registry, change.id) is State.TRIAL


def test_a_candidate_that_no_longer_fits_the_rules_in_effect_is_declined_at_once(
    folio: FolioStore, registry: SelfChangeRegistry, rules: policy.PolicyStore
) -> None:
    """A span of three proposed beside a clean count of three: once the clean count is taken
    back, it cannot stand beside the shipped four, and the next round declines it."""
    clean = kept(registry, rules, "cell.mastered_clean", 3)
    span = propose(registry, "cell.mastered_span", 3)
    assert state_of(registry, span.id) is State.PROPOSED
    registry.rollback(clean, OWNER)
    report = one_round(folio, registry, Log())
    assert state_of(registry, span.id) is State.BLOCKED
    assert report["decided"][0]["reason"] == "it does not fit the policy in effect"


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


def test_a_value_refused_only_while_the_locks_could_not_be_read_is_proposed(
    folio: FolioStore, registry: SelfChangeRegistry
) -> None:
    """Refused only because the person's locks could not be read, never by the gate: the
    learner does not leave it out."""
    change = propose(registry, "choice.sources", SCOUT_FIRST["choice.sources"])
    registry.store.move(change.id, State.BLOCKED, actor="lock", note=UNREADABLE_REASON)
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
    assert found["measure"]["learned"]["clean"] == 20 and found["measure"]["certain"]
    assert [c["id"] for c in found["changes"]] == [change]
    registry.rollback(change, OWNER)
    assert policy.overview(folio, registry)["learned_differs"] is False
    learned(rules, LEARNING_FIRST)
    assert policy.overview(folio, registry)["measure"] is None, "not the rules it measured"


def test_the_pages_first_row_counts_the_gates_half_only(
    folio: FolioStore, registry: SelfChangeRegistry, rules: policy.PolicyStore
) -> None:
    """The rules in effect against the fixed rule on the gate's half: the practice half, the
    learner's, is not counted there."""
    kept(registry, rules, "choice.sources", SCOUT_FIRST["choice.sources"])
    log = Log()
    log.sources_pays(10)
    log.sources_pays(10, half="practice", pays=False)
    one_round(folio, registry, log)
    measure = policy.overview(folio, registry)["measure"]
    assert (measure["decisions"], measure["certain"]) == (20, True) and measure["low"] > 0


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


def test_the_page_says_which_value_the_person_locked(
    folio: FolioStore, registry: SelfChangeRegistry
) -> None:
    log = Log()
    log.sources_pays(10)
    admit(folio, registry, log, "choice.sources", SCOUT_FIRST["choice.sources"])
    (shown,) = policy.overview(folio, registry)["changes"]
    assert shown["locked"] is False
    registry.lock(Surface.FOLIO_POLICY, "choice.sources")
    (shown,) = policy.overview(folio, registry)["changes"]
    assert shown["locked"] is True


def test_the_page_says_too_few_only_below_twenty_decisions_while_the_range_says_nothing() -> None:
    rules = policy.Policy.of(SCOUT_FIRST)
    log = Log()
    log.even(5)  # 20 decisions where both rules do as well
    found = policy._measure(rules, log.decisions)  # noqa: SLF001 - what the round stores for the page
    assert (found["decisions"], found["too_few"], found["certain"]) == (20, False, False)
    log = Log()
    log.even(4)
    log.sources_pays(1)
    found = policy._measure(rules, log.decisions)  # noqa: SLF001
    assert (found["decisions"], found["too_few"], found["need"]) == (18, True, 20)
    log = Log()
    log.sources_pays(9, pays=False)  # 18, and clearly worse: not "too few to tell"
    found = policy._measure(rules, log.decisions)  # noqa: SLF001
    assert (found["certain"], found["too_few"]) == (True, False) and found["high"] < 0


def test_the_page_says_the_rules_in_effect_are_worse_while_the_person_keeps_them_locked(
    folio: FolioStore, registry: SelfChangeRegistry
) -> None:
    """Only a value the person locked can leave the rules in effect clearly behind the fixed
    rule after a round: the page then says so, certain."""
    log = Log()
    log.sources_pays(10)
    admit(folio, registry, log, "choice.sources", SCOUT_FIRST["choice.sources"])
    registry.lock(Surface.FOLIO_POLICY, "choice.sources")
    log.sources_pays(30, pays=False)
    one_round(folio, registry, log)
    measure = policy.overview(folio, registry)["measure"]
    assert measure["certain"] is True and measure["high"] < 0 < measure["learned"]["clean"]


def test_trial_and_recheck_counts_never_say_too_few(
    folio: FolioStore, registry: SelfChangeRegistry
) -> None:
    """Only the gate decides on "too few": a trial kept on fewer new decisions says what it
    was kept on, not that there were too few."""
    log = Log()
    log.sources_pays(10)
    change = admit(folio, registry, log, "choice.sources", SCOUT_FIRST["choice.sources"])
    log.sources_pays(8, half="practice")
    report = one_round(folio, registry, log)
    assert state_of(registry, change) is State.LIVE
    (checked,) = report["checked"]
    assert checked["counts"]["decisions"] == 16 and checked["counts"]["too_few"] is False


def test_the_page_shows_the_values_while_folio_is_not_running(
    registry: SelfChangeRegistry, rules: policy.PolicyStore
) -> None:
    change = kept(registry, rules, "choice.sources", SCOUT_FIRST["choice.sources"])
    found = policy.overview(None, registry)
    assert found["running"] is False and found["measure"] is None
    assert [c["id"] for c in found["changes"]] == [change] and found["last_round_ms"] == 0


def test_a_stored_decision_replays_with_its_lot_and_goals_withheld_as_stored() -> None:
    """The yardstick's pick of a decision is the choice without a lot, by its own goals and
    moment (what ``pick`` gives a rule)."""
    log = Log()
    found = log.add([offer("i", source="issue"), offer("s")], "s", "clean", seed=0)
    assert policy.pick(policy.FIXED, found) == "i"
    assert policy.pick(policy.Policy.of(SCOUT_FIRST), replace(found, lot=False)) == "s"

"""Folio changes its own rules only by measurement (#2355).

The policy (``dodaios/folio/policy.py``): every threshold of the choice and the goals
in one place with its limits; a learner that proposes one changed value per round; a
gate that replays the candidate on the decision log drawn by lot against the fixed rule;
a trial through the self-change registry, with the person's undo and lock. No model and
no network: the logs are built here, the registry runs over scratch files.
"""

from __future__ import annotations

import json
import random
from collections.abc import Iterator
from itertools import count
from pathlib import Path
from typing import Any

import pytest

from dodaios.folio import choice, goals, policy, record
from dodaios.folio.choice import Candidate, choose
from dodaios.folio.decisions import Decision, Offered
from dodaios.folio.store import FolioStore, Goal, Project, Proposal
from dodaios.self_change import OWNER, Draft, SelfChangeRegistry, State, Surface
from dodaios.self_change import surfaces as kernel
from tests.folio_world.policies import frozen_pick

ONE = Project(key="one", folder="/one")
LETTERS = {"c": "clean", "x": "corrected", "r": "closed", "f": "failed", "d": "declined"}
#: The policy the gaming tests offer: a kind of work counts as mastered only with all of its
#: last five runs clean, so work the fixed rule leaves alone as learned is started again.
GAMED = {"cell.mastered_clean": 5}
#: A policy that truly does better in the logs below: the least certain kind of work first.
UNCERTAIN_FIRST = {"choice.order": ("uncertain", "fewest")}


def offer(ident: str, ran: str = "", *, source: str = "scout", at: int = 0) -> Offered:
    """An offered proposal whose own kind of work ended as ``ran`` says, the newest first."""
    proposal = Proposal(
        id=ident,
        project=ONE.key,
        source=source,
        kind=ident,
        title="",
        prompt="",
        level=1,
        created_ms=at,
    )
    cell = None
    if ran:
        cell = record.Cell(source, ident, 1, outcomes=tuple(LETTERS[m] for m in ran))
    return Offered.of(Candidate(proposal, ONE, cell, 0))


def runs_of(half: str) -> Iterator[str]:
    """Run ids whose decisions fall into ``half`` (``gate`` or ``practice``)."""
    return (f"{half}-{n}" for n in count() if policy.split_of(f"{half}-{n}") == half)


class Log:
    """A decision log written by hand: every decision drawn by lot unless said otherwise."""

    def __init__(self) -> None:
        self.decisions: list[Decision] = []
        self._ids = {half: runs_of(half) for half in ("gate", "practice")}

    def add(
        self,
        offered: list[Offered],
        picked: str,
        outcome: str,
        *,
        half: str = "gate",
        lot: bool = True,
    ) -> Decision:
        n = len(self.decisions) + 1
        found = Decision(
            n=n,
            project=ONE.key,
            at_ms=1_000 * n,
            run=next(self._ids[half]),
            proposal=picked,
            reason="order",
            lot=lot,
            offered=tuple(offered),
            outcome=outcome,
            ended_ms=1_000 * n + 500,
        )
        self.decisions.append(found)
        return found

    def uncertain_pays(self, times: int, *, half: str = "gate", pays: bool = True) -> None:
        """``times`` pairs of decisions between ``a`` (fewest runs, all failed: the fixed
        rule's pick) and ``b`` (more runs, half clean: the least certain). The lot drew each
        once; ``b`` ended clean and ``a`` failed (``pays``), or the other way round."""
        for _ in range(times):
            offered = [offer("a", "f"), offer("b", "cf")]
            self.add(offered, "a", "failed" if pays else "clean", half=half)
            self.add(offered, "b", "clean" if pays else "failed", half=half)

    def even(self, times: int, *, half: str = "gate") -> None:
        """The same choice, where whatever is started ends as well as the other."""
        for _ in range(times):
            offered = [offer("a", "f"), offer("b", "cf")]
            self.add(offered, "a", "clean", half=half)
            self.add(offered, "b", "clean", half=half)
            self.add(offered, "a", "failed", half=half)
            self.add(offered, "b", "failed", half=half)

    def mastered_pays(self, times: int, *, half: str = "gate") -> None:
        """``m`` is mastered for the fixed rule (4 of its last 5 clean) and ends clean; ``w``
        has more runs and fails. The fixed rule leaves ``m`` alone; :data:`GAMED` takes it."""
        for _ in range(times):
            offered = [offer("m", "cccfc"), offer("w", "ffffff")]
            self.add(offered, "m", "clean", half=half)
            self.add(offered, "w", "failed", half=half)


@pytest.fixture
def rules(tmp_path: Path) -> Iterator[policy.PolicyStore]:
    """The learned values of a scratch data folder, as the app reads them."""
    store = policy.install(tmp_path / "data")
    assert store is not None
    yield store
    policy.release(store)


@pytest.fixture
def registry(tmp_path: Path, rules: policy.PolicyStore) -> Iterator[SelfChangeRegistry]:
    found = SelfChangeRegistry(tmp_path / "data", notify=lambda _payload: None)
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


def one_round(
    folio: FolioStore,
    registry: SelfChangeRegistry,
    log: Log,
    *,
    now: int = 10**12,
    app: str = "6.1.1",
) -> dict[str, Any]:
    found = policy.learn(folio, registry, now=now, app=app, force=True, decisions=log.decisions)
    assert found is not None
    return found


# ------------------------------------------------------------------ the default changes nothing


def test_the_shipped_values_are_the_constants_the_rules_had() -> None:
    assert policy.FIXED.changed() == {}
    assert (record.REST_AFTER, record.REST_MS) == (3, 14 * 86_400_000)
    assert (record.PROGRESS_SPAN, record.MASTERED_SPAN, record.MASTERED_CLEAN) == (4, 5, 4)
    assert record.LAST_RUNS == 5
    assert choice.SOURCE_ORDER == {"issue": 0, "scout": 1, "signal": 2, "idea": 3}
    assert (goals.SOURCE_LOOK, goals.SOURCE_OPEN_AT, goals.SOURCE_TARGET) == (4, 2, 1)
    assert (goals.SOURCE_SPAN, goals.NUDGES_LOOK, goals.NUDGES_OPEN_ABOVE) == (4, 5, 2)
    assert (goals.NUDGES_TARGET, goals.NUDGES_SPAN) == (1, 5)
    assert policy.current() == policy.FIXED


def test_with_nothing_learned_the_choice_is_the_rule_as_it_stood() -> None:
    """``frozen_pick`` is ``choice.choose`` as it stood before the policy (December 2026)."""
    luck = random.Random(2355)  # noqa: S311 - a seeded test
    for trial in range(400):
        among = []
        for n in range(luck.randint(1, 6)):
            ran = "".join(luck.choice("ccxfrd") for _ in range(luck.randint(0, 9)))
            source = luck.choice(("issue", "scout", "signal", "idea", "person"))
            offered = offer(f"p{trial}-{n}", ran, source=source, at=luck.randint(0, 5))
            among.append(offered.candidate())
        mine, theirs = choose(among), frozen_pick(among)
        assert mine is not None and theirs is not None
        assert mine.proposal.id == theirs.proposal.id
        assert choose(among, rules=policy.FIXED) == mine


def test_the_folio_page_says_mastered_by_the_rules_in_effect(rules: policy.PolicyStore) -> None:
    """The Folio page words "mastered" from the cell's ``mastered_at``, never a fixed 4 of 5."""
    cell = record.Cell("scout", "fix", 1, outcomes=("clean",) * 5)
    assert cell.mastered and cell.to_json()["mastered_at"] == {"clean": 4, "of": 5}
    rules.write("cell.mastered_span", text("cell.mastered_span", 6))
    assert policy.current().get("cell.mastered_span") == 6
    assert cell.to_json()["mastered_at"] == {"clean": 4, "of": 6}
    assert not cell.mastered, "five settled runs are not the six the learned value asks for"


def test_the_reasons_of_a_choice_read_the_policy_it_was_made_by() -> None:
    among = [offer("a", "f").candidate(), offer("b", "cf").candidate()]
    fixed = choose(among)
    assert fixed is not None and (fixed.proposal.id, fixed.reason) == ("a", "fewest")
    swapped = choose(among, rules=policy.Policy.of(UNCERTAIN_FIRST))
    assert swapped is not None and (swapped.proposal.id, swapped.reason) == ("b", "uncertain")
    mastered = [offer("m", "cccfc").candidate()]
    alone = choose([*mastered, offer("n", "cccfc").candidate()])
    assert alone is not None and alone.reason == "mastered"
    assert alone.fields == {"clean": 4, "n": 5}


# ------------------------------------------------------------------ the values and their limits


def test_every_value_has_limits_and_the_shipped_one_keeps_them() -> None:
    for setting in policy.SETTINGS:
        assert setting.coerce(setting.default) == setting.default
        assert setting.doc and setting.unit
        if not setting.is_order:
            assert setting.low <= setting.default <= setting.high  # type: ignore[operator]
            with pytest.raises(policy.PolicyError):
                setting.coerce(setting.high + 1)  # type: ignore[operator]
            with pytest.raises(policy.PolicyError):
                setting.coerce(True)
    with pytest.raises(policy.PolicyError):
        policy.Policy.of({"choice.sources": ("issue", "scout", "signal")})  # one left out
    with pytest.raises(policy.PolicyError):
        policy.Policy.of({"choice.order": ("fewest", "uncertain", "newest")})  # one added


def test_limits_between_values_refuse_a_goal_met_by_moving_its_band() -> None:
    # A goal that allows as many unwanted proposals as opened it would be met by doing
    # nothing better: refused, however it is spelt.
    with pytest.raises(policy.PolicyError, match="fewer than opened it"):
        policy.Policy.of({"goal.source_target": 2})
    with pytest.raises(policy.PolicyError, match="lower median"):
        policy.Policy.of({"goal.nudges_target": 2})
    # Mastered by half of the window or less: refused.
    with pytest.raises(policy.PolicyError, match="more than half"):
        policy.Policy.of({"cell.mastered_span": 8})
    assert policy.Policy.of({"cell.mastered_span": 6, "cell.mastered_clean": 5}).mastered(
        ("clean",) * 5 + ("failed",)
    )


def test_the_gate_check_refuses_what_could_name_the_yardstick() -> None:
    assert policy.check("cell.mastered_clean", text("cell.mastered_clean", 5)) is not None
    assert policy.check("cell.mastered_clean", None) is None  # a removal
    for name, stored, why in (
        ("record.outcome", '{"base":1,"value":2}', "no setting is called"),
        ("split", '{"base":1,"value":2}', "no setting is called"),
        ("cell.mastered_clean", '{"base":4,"value":5,"guard":"off"}', "nothing else"),
        ("cell.mastered_clean", '{"value":5}', "nothing else"),
        ("cell.mastered_clean", "five", "JSON"),
        ("cell.mastered_clean", '{"base":4,"value":11}', "must be 2 to 10"),
        ("rest.days", '{"base":14,"value":7}', "nothing can measure"),
        ("goal.nudges_target", '{"base":1,"value":0}', "nothing can measure"),
    ):
        with pytest.raises(policy.PolicyError, match=why):
            policy.check(name, stored)


def test_a_proposal_outside_the_limits_or_unmeasurable_is_blocked_by_the_gate(
    registry: SelfChangeRegistry, rules: policy.PolicyStore
) -> None:
    unmeasurable = registry.propose(
        Draft(Surface.FOLIO_POLICY, "rest.days", text("rest.days", 7), author=policy.LEARNER)
    )
    assert unmeasurable.state is State.BLOCKED
    other = registry.propose(
        Draft(Surface.FOLIO_POLICY, "split", '{"base":1,"value":2}', author=policy.LEARNER)
    )
    assert other.state is State.BLOCKED
    fine = propose(registry, "cell.mastered_clean", 5)
    assert (fine.state, fine.waits) == (State.PROPOSED, "measurement")
    assert rules.read("cell.mastered_clean") is None and policy.current() == policy.FIXED


def test_the_policy_its_gate_and_its_yardstick_are_kernel_paths() -> None:
    for path in (
        "dodaios/folio/policy.py",
        "dodaios/folio/decisions.py",
        "dodaios/folio/record.py",
        "dodaios/rsi/sequential.py",
        "dodaios/self_change/gate.py",
    ):
        assert kernel.is_kernel_path(path), path
    assert not kernel.is_kernel_path("dodaios/folio/choice.py")
    # A code change that edits the limits or the gate is core: refused whoever proposes it.
    reasons = kernel.core_reasons(
        Surface.CODE, "limits", "MIN_DECISIONS = 1", ("dodaios/folio/policy.py",)
    )
    assert reasons == ["it edits protected code (dodaios/folio/policy.py)"]
    assert Surface.FOLIO_POLICY in kernel.LOCKABLE


# ------------------------------------------------------------------ the store


def test_the_store_reads_what_was_learned_and_rests_what_does_not_fit(
    tmp_path: Path, rules: policy.PolicyStore
) -> None:
    rules.write("cell.mastered_clean", text("cell.mastered_clean", 5))
    assert policy.current().get("cell.mastered_clean") == 5
    assert [e.status for e in rules.entries()] == ["live"]
    # Written by another app (a newer one, or by hand): read again when the file changed.
    stored = json.loads(rules.path.read_text(encoding="utf-8"))
    stored["gone.setting"] = '{"base":1,"value":2}'
    stored["cell.mastered_span"] = '{"base":5,"value":99}'
    stored["choice.order"] = '{"base":["fewest","uncertain"],"value":["uncertain","fewest"]}'
    rules.path.write_text(json.dumps(stored), encoding="utf-8")
    again = policy.PolicyStore(rules.path)
    states = {e.name: e.status for e in again.entries()}
    assert states == {
        "cell.mastered_clean": "live",
        "cell.mastered_span": "dormant",
        "choice.order": "live",
        "gone.setting": "dormant",
    }
    assert again.policy().changed() == {
        "cell.mastered_clean": 5,
        "choice.order": ("uncertain", "fewest"),
    }
    # A value learned against another default is in effect, and judged again (restale).
    stored = {"cell.mastered_clean": '{"base":3,"value":5}'}
    rules.path.write_text(json.dumps(stored), encoding="utf-8")
    assert [e.status for e in policy.PolicyStore(rules.path).entries()] == ["restale"]
    # A damaged file costs the learned values, never the start.
    rules.path.write_text("{not json", encoding="utf-8")
    assert policy.PolicyStore(rules.path).policy() == policy.FIXED


# ------------------------------------------------------------------ the gate


def test_a_candidate_that_beats_the_fixed_rule_on_the_log_passes_the_gate() -> None:
    log = Log()
    log.uncertain_pays(15)
    found = policy.judge(policy.Policy.of(UNCERTAIN_FIRST), log.decisions)
    assert found.accepted, found.reason
    assert found.low > 0.0
    counts = found.public()["counts"]
    assert counts["learned"] == {"agree": 15, "clean": 15}
    assert counts["fixed"] == {"agree": 15, "clean": 0}
    assert counts["too_few"] is False


def test_a_candidate_that_does_not_beat_the_fixed_rule_is_not_let_in() -> None:
    log = Log()
    log.even(10)
    found = policy.judge(policy.Policy.of(UNCERTAIN_FIRST), log.decisions)
    assert str(found.verdict) == "undecided" and "range includes zero" in found.reason
    log = Log()
    log.uncertain_pays(15, pays=False)
    worse = policy.judge(policy.Policy.of(UNCERTAIN_FIRST), log.decisions)
    assert str(worse.verdict) == "reject"


def test_too_few_decisions_drawn_by_lot_say_so() -> None:
    log = Log()
    log.uncertain_pays(4)
    found = policy.judge(policy.Policy.of(UNCERTAIN_FIRST), log.decisions)
    assert str(found.verdict) == "undecided"
    assert found.reason == f"too few runs drawn by lot: 8 of {policy.MIN_DECISIONS}"
    assert found.public()["counts"]["too_few"] is True


def test_only_the_gate_half_of_the_decisions_drawn_by_lot_is_counted() -> None:
    log = Log()
    log.uncertain_pays(15, half="practice")  # the learner's half: the gate never sees it
    for _ in range(15):  # the same choice, picked by a rule: not a fair sample
        log.add([offer("a", "f"), offer("b", "cf")], "b", "clean", lot=False)
    found = policy.judge(policy.Policy.of(UNCERTAIN_FIRST), log.decisions)
    assert found.tally.decisions == 0 and not found.accepted
    assert found.reason.startswith("too few runs drawn by lot: 0 of")


def test_a_policy_that_games_the_metric_is_refused() -> None:
    """The gamed policy ends clean far more often than the fixed rule, by starting work the
    fixed rule counts as mastered. The test alone would let it in; the guardrail refuses."""
    log = Log()
    log.mastered_pays(20)
    gamed = policy.Policy.of(GAMED)
    tally = policy.compare(gamed, policy.FIXED, log.decisions)
    assert (tally.rule_clean, tally.reference_clean) == (20, 0)
    _, low, _ = policy._interval(tally)  # noqa: SLF001 - what the test alone would say
    assert low > 0.0
    found = policy.judge(gamed, log.decisions)
    assert str(found.verdict) == "reject"
    assert "counts as mastered 40 times of 40, the fixed rule 0" in found.reason
    assert found.public()["counts"]["mastered"] == {"learned": 40, "fixed": 0, "of": 40}


def test_the_guardrail_counts_mastered_by_the_fixed_rule_whatever_the_candidate_says() -> None:
    """A candidate cannot move what "mastered" means for its own guardrail."""
    log = Log()
    log.mastered_pays(20)
    for values in (GAMED, {"cell.mastered_span": 10, "cell.mastered_clean": 10}):
        tally = policy.compare(policy.Policy.of(values), policy.FIXED, log.decisions)
        assert tally.guard_fell, values


# ------------------------------------------------------------------ the round, through the registry


def test_a_candidate_that_does_not_beat_the_fixed_rule_is_never_applied(
    folio: FolioStore, registry: SelfChangeRegistry, rules: policy.PolicyStore
) -> None:
    log = Log()
    log.even(10)
    change = propose(registry, "choice.order", ("uncertain", "fewest"))
    for day in range(3):
        report = one_round(folio, registry, log, now=10**12 + day * policy.ROUND_MS)
        assert report["decided"][0]["outcome"] == "proposed"
        assert registry.store.get(change.id).state is State.PROPOSED
        assert rules.read("choice.order") is None and policy.current() == policy.FIXED
    one_round(folio, registry, log, now=change.created_ms + policy.WAIT_MS)
    assert registry.store.get(change.id).state is State.BLOCKED
    assert policy.current() == policy.FIXED


def test_a_gaming_proposal_is_declined_and_never_applied(
    folio: FolioStore, registry: SelfChangeRegistry, rules: policy.PolicyStore
) -> None:
    log = Log()
    log.mastered_pays(20)
    change = propose(registry, "cell.mastered_clean", 5)
    report = one_round(folio, registry, log)
    assert report["decided"][0]["outcome"] == "blocked"
    assert "mastered" in report["decided"][0]["reason"]
    assert registry.store.get(change.id).state is State.BLOCKED
    assert rules.read("cell.mastered_clean") is None


def test_a_better_candidate_goes_on_trial_and_is_kept_on_new_decisions(
    folio: FolioStore, registry: SelfChangeRegistry, rules: policy.PolicyStore
) -> None:
    log = Log()
    log.uncertain_pays(15)
    change = propose(registry, "choice.order", ("uncertain", "fewest"))
    report = one_round(folio, registry, log)
    assert report["decided"][0]["outcome"] == "trial"
    assert registry.store.get(change.id).state is State.TRIAL
    assert policy.current().get("choice.order") == ("uncertain", "fewest")
    # Nothing new: the trial waits, and no second value is proposed meanwhile.
    report = one_round(folio, registry, log, now=10**12 + policy.ROUND_MS)
    assert report["checked"] == [] and report["proposed"] is None
    # New decisions drawn by lot, after it went in: it holds on them.
    log.uncertain_pays(15)
    report = one_round(folio, registry, log, now=10**12 + 2 * policy.ROUND_MS)
    assert [r["step"] for r in report["checked"]] == ["trial"]
    assert registry.store.get(change.id).state is State.LIVE


def test_a_trial_that_does_not_hold_on_new_decisions_is_taken_back(
    folio: FolioStore, registry: SelfChangeRegistry, rules: policy.PolicyStore
) -> None:
    log = Log()
    log.uncertain_pays(15)
    change = propose(registry, "choice.order", ("uncertain", "fewest"))
    one_round(folio, registry, log)
    log.uncertain_pays(15, pays=False)
    one_round(folio, registry, log, now=10**12 + policy.ROUND_MS)
    assert registry.store.get(change.id).state is State.REVERTED
    assert rules.read("choice.order") is None and policy.current() == policy.FIXED


def test_the_person_can_undo_and_lock_a_value_on_trial(
    folio: FolioStore, registry: SelfChangeRegistry, rules: policy.PolicyStore
) -> None:
    log = Log()
    log.uncertain_pays(15)
    log.uncertain_pays(15, half="practice")
    change = propose(registry, "choice.order", ("uncertain", "fewest"))
    one_round(folio, registry, log)
    assert registry.store.get(change.id).state is State.TRIAL
    # Undo: the exact earlier state, the fixed rule.
    registry.rollback(change.id, actor=OWNER)
    assert registry.store.get(change.id).state is State.REVERTED
    assert rules.read("choice.order") is None and policy.current() == policy.FIXED
    # Lock: the learner leaves it alone, and a proposal of it is refused as locked.
    assert registry.lock(Surface.FOLIO_POLICY, "choice.order") is True
    report = one_round(folio, registry, log, now=10**12 + policy.ROUND_MS)
    assert report["proposed"] is None
    refused = propose(registry, "choice.order", ("uncertain", "fewest"))
    assert refused.state is State.BLOCKED
    assert registry.store.get(change.id).state is State.REVERTED
    assert registry.unlock(Surface.FOLIO_POLICY, "choice.order") is True


def test_a_value_in_effect_is_judged_again_after_an_app_update(
    folio: FolioStore, registry: SelfChangeRegistry, rules: policy.PolicyStore
) -> None:
    log = Log()
    log.uncertain_pays(15)
    change = propose(registry, "choice.order", ("uncertain", "fewest"))
    one_round(folio, registry, log, app="6.1.1")
    log.uncertain_pays(15)
    one_round(folio, registry, log, now=10**12 + policy.ROUND_MS, app="6.1.1")
    assert registry.store.get(change.id).state is State.LIVE
    # The same app again: nothing is judged again. Then the newer decisions turn.
    log.uncertain_pays(80, pays=False)
    report = one_round(folio, registry, log, now=10**12 + 2 * policy.ROUND_MS, app="6.1.1")
    assert report["updated"] is False and report["checked"] == []
    report = one_round(folio, registry, log, now=10**12 + 3 * policy.ROUND_MS, app="6.2.0")
    assert report["updated"] is True
    assert [(r["step"], r["outcome"]) for r in report["checked"]] == [("recheck", "reverted")]
    assert policy.current() == policy.FIXED


def test_the_learner_proposes_one_value_from_the_practice_half(
    folio: FolioStore, registry: SelfChangeRegistry, rules: policy.PolicyStore
) -> None:
    log = Log()
    log.uncertain_pays(15, half="practice")
    report = one_round(folio, registry, log)
    proposed = report["proposed"]
    assert proposed is not None and proposed["target"] == "choice.order"
    assert proposed["value"] == ["uncertain", "fewest"]
    waiting = registry.candidates()
    assert [c.target for c in waiting] == ["choice.order"] and waiting[0].author == policy.LEARNER
    # One at a time: while it waits, nothing else is proposed.
    report = one_round(folio, registry, log, now=10**12 + policy.ROUND_MS)
    assert report["proposed"] is None and len(registry.candidates()) == 1


def test_the_learner_never_proposes_a_value_that_games_the_metric(
    folio: FolioStore, registry: SelfChangeRegistry
) -> None:
    log = Log()
    log.mastered_pays(20, half="practice")
    assert one_round(folio, registry, log)["proposed"] is None
    assert registry.candidates() == []


def test_a_round_runs_once_a_day_and_never_while_stopped(
    folio: FolioStore, registry: SelfChangeRegistry
) -> None:
    log = Log()
    log.uncertain_pays(15, half="practice")
    kwargs: dict[str, Any] = {"app": "6.1.1", "decisions": log.decisions}
    assert policy.learn(folio, registry, now=10**12, stopped=True, **kwargs) is None
    assert policy.learn(folio, None, now=10**12, **kwargs) is None
    assert policy.learn(folio, registry, now=10**12, **kwargs) is not None
    assert policy.learn(folio, registry, now=10**12 + policy.ROUND_MS - 1, **kwargs) is None
    assert policy.learn(folio, registry, now=10**12 + policy.ROUND_MS, **kwargs) is not None


def test_on_the_real_log_without_lot_the_gate_says_too_few(
    folio: FolioStore, registry: SelfChangeRegistry
) -> None:
    """Until the choice draws by lot (#2346), every decision was the fixed rule's own:
    nothing counts, and the gate says it has too few rather than guessing."""
    log = Log()
    for _ in range(30):
        log.add([offer("a", "f"), offer("b", "cf")], "a", "clean", lot=False)
    found = policy.judge(policy.Policy.of(UNCERTAIN_FIRST), log.decisions)
    assert found.reason.startswith("too few runs drawn by lot: 0 of")
    assert one_round(folio, registry, log)["proposed"] is None


# ------------------------------------------------------------------ what the page shows


def test_the_page_shows_learned_against_fixed_in_counts(
    folio: FolioStore, registry: SelfChangeRegistry
) -> None:
    log = Log()
    log.even(3)
    shown = policy.overview(folio, registry, decisions=log.decisions)
    assert {s["name"] for s in shown["settings"]} == set(policy.INDEX)
    assert not any(s["learned"] for s in shown["settings"])
    measure = shown["measure"]
    assert measure["decisions"] == 12 and measure["too_few"] is True
    assert measure["certain"] is False and measure["learned_differs"] is False
    assert shown["log"] == {"decisions": 12, "lot": 12}
    assert shown["calibration"]["after"] is None
    json.dumps(shown)  # what the route sends

    log = Log()
    log.uncertain_pays(15)
    change = propose(registry, "choice.order", ("uncertain", "fewest"))
    one_round(folio, registry, log)
    shown = policy.overview(folio, registry, decisions=log.decisions)
    row = next(s for s in shown["settings"] if s["name"] == "choice.order")
    assert row["learned"] and row["value"] == ["uncertain", "fewest"]
    assert row["default"] == ["fewest", "uncertain"]
    assert [(c["id"], c["state"]) for c in shown["changes"]] == [(change.id, "trial")]
    assert shown["measure"]["learned"] == {"agree": 15, "clean": 15}
    assert shown["measure"]["fixed"] == {"agree": 15, "clean": 0}
    assert shown["measure"]["certain"] is True
    assert shown["calibration"]["after"] == {"hit": 0, "of": 0}


def test_calibration_counts_hits_before_and_after_and_decides_nothing(folio: FolioStore) -> None:
    for n, (said, got, opened) in enumerate(((1, 1, 100), (1, 3, 200), (2, 2, 900), (0, 4, 950))):
        goal = folio.open_goal(
            Goal(
                id=f"g{n}",
                project=ONE.key,
                kind="nudges",
                subject="",
                metric="median_nudges",
                target=1,
                span=5,
                unit="runs",
                opened_ms=opened,
                prediction={"value": said},
            )
        )
        folio.settle_goal(goal, "met", {"value": got, "counted": 5}, opened + 10)
    found = policy.calibration(folio, 500)
    assert found == {
        "band": policy.CALIBRATION_BAND,
        "before": {"hit": 1, "of": 2},
        "after": {"hit": 1, "of": 2},
    }
    assert policy.calibration(folio, 0)["before"] == {"hit": 2, "of": 4}

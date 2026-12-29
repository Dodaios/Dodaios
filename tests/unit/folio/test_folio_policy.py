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
import time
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
#: Proposals found in the code before issues, among equal work (``Log.sources_pays``).
SCOUT_FIRST = {"choice.sources": ("scout", "issue", "signal", "idea")}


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

    def sources_pays(self, times: int, *, half: str = "gate", pays: bool = True) -> None:
        """``times`` pairs between ``i`` (an issue) and ``s`` (found in the code) with the
        same record: the fixed rule starts the issue, :data:`SCOUT_FIRST` the other. The lot
        drew each once; ``s`` ended clean and ``i`` failed (``pays``), or the other way."""
        for _ in range(times):
            offered = [offer("i", "f", source="issue"), offer("s", "f", source="scout")]
            self.add(offered, "i", "failed" if pays else "clean", half=half)
            self.add(offered, "s", "clean" if pays else "failed", half=half)

    def unended(self, times: int, *, half: str = "gate") -> None:
        """``times`` decisions drawn by lot whose run has not ended yet."""
        for _ in range(times):
            self.add([offer("a", "f"), offer("b", "cf")], "b", "", half=half)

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


def wall_ms() -> int:
    """Now, on the registry's own clock: what a round in the app is given."""
    return int(time.time() * 1000)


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


def test_the_learner_leaves_a_locked_setting_alone(
    folio: FolioStore, registry: SelfChangeRegistry, rules: policy.PolicyStore
) -> None:
    """Its own half favours another order, but the person locked the setting: nothing is
    proposed, until they unlock it."""
    log = Log()
    log.uncertain_pays(15, half="practice")
    assert registry.lock(Surface.FOLIO_POLICY, "choice.order") is True
    assert one_round(folio, registry, log)["proposed"] is None
    assert registry.store.list(limit=10) == []
    assert registry.unlock(Surface.FOLIO_POLICY, "choice.order") is True
    proposed = one_round(folio, registry, log, now=10**12 + policy.ROUND_MS)["proposed"]
    assert proposed is not None and proposed["target"] == "choice.order"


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


def _goal(
    folio: FolioStore,
    n: int,
    said: float | None,
    got: float,
    opened: int,
    *,
    state: str = "met",
    cause: str = "",
) -> None:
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
    reason = {"code": state, "cause": cause} if cause else None
    folio.settle_goal(goal, state, {"value": got, "counted": 5}, opened + 10, reason=reason)


def test_calibration_counts_hits_before_and_after_and_decides_nothing(folio: FolioStore) -> None:
    for n, (said, got, opened) in enumerate(((1, 1, 100), (1, 3, 200), (2, 2, 900), (0, 4, 950))):
        _goal(folio, n, said, got, opened)
    found = policy.calibration(folio, 500)
    assert found == {
        "close": policy.CALIBRATION_CLOSE,
        "before": {"hit": 1, "of": 2},
        "after": {"hit": 1, "of": 2},
        "at_ms": 960,
    }
    assert policy.calibration(folio, 0)["before"] == {"hit": 2, "of": 4}
    assert policy.calibration(folio, 0)["after"] is None


def test_calibration_counts_goals_as_the_folio_page_does(folio: FolioStore) -> None:
    """The measure of #2353: right within half a run of the result, and only goals measured
    to the end whose miss the surroundings did not cause. Both pages count alike."""
    _goal(folio, 0, 1.5, 1, 100)  # half a run off: right
    _goal(folio, 1, 1, 2, 110)  # a whole run off: wrong
    _goal(folio, 2, 1, 4, 120, state="missed", cause="surroundings")  # says nothing
    _goal(folio, 3, 1, 4, 130, state="given_up")  # never measured to the end
    _goal(folio, 4, None, 1, 140)  # predicted nothing
    _goal(folio, 5, 2, 5, 150, state="missed")  # missed, and the bet's own fault: counted
    assert policy.calibration(folio, 0)["before"] == {"hit": 1, "of": 3}


def test_calibration_matches_the_folio_pages_own_measure(folio: FolioStore) -> None:
    """Once the Folio page's calibration (#2353) is in, both count every goal the same."""
    measure = pytest.importorskip("dodaios.folio.calibration")
    for n, (said, got, state, cause) in enumerate(
        (
            (1.5, 1, "met", ""),
            (1, 2, "met", ""),
            (1, 4, "missed", "surroundings"),
            (2, 5, "missed", ""),
            (3, 3, "met_at_a_cost", ""),
        )
    ):
        _goal(folio, n, said, got, 100 + n, state=state, cause=cause)
    goals_ = folio.goals(limit=100)
    scored = [g for g in goals_ if measure.scored(g)]
    assert policy.calibration(folio, 0)["before"] == {
        "hit": sum(1 for g in scored if measure.right(g)),
        "of": len(scored),
    }


# ------------------------------------------------------------------ the gate, more of its rules


def test_the_gate_lets_in_nothing_behind_the_policy_in_effect() -> None:
    """Ahead of the fixed rule is not enough: a candidate behind the rules in effect on the
    same decisions waits, and is never applied."""
    log = Log()
    log.sources_pays(15)
    log.uncertain_pays(20)
    scout_first = policy.Policy.of(SCOUT_FIRST)
    assert policy.judge(scout_first, log.decisions).accepted
    found = policy.judge(scout_first, log.decisions, in_effect=policy.Policy.of(UNCERTAIN_FIRST))
    assert str(found.verdict) == "undecided"
    assert found.reason == "behind the policy in effect on the same decisions"


def test_runs_that_have_not_ended_count_for_nothing() -> None:
    log = Log()
    log.uncertain_pays(9)
    log.unended(10)
    found = policy.judge(policy.Policy.of(UNCERTAIN_FIRST), log.decisions)
    assert found.reason == f"too few runs drawn by lot: 18 of {policy.MIN_DECISIONS}"
    assert found.tally.looked == 28 and found.tally.decisions == 18


def test_a_learned_order_of_sources_changes_the_choice() -> None:
    among = [
        offer("i", "f", source="issue").candidate(),
        offer("s", "f", source="scout").candidate(),
    ]
    fixed = choose(among)
    learned = choose(among, rules=policy.Policy.of(SCOUT_FIRST))
    assert fixed is not None and fixed.proposal.id == "i"
    assert learned is not None and learned.proposal.id == "s"


def test_a_source_goal_opens_only_on_what_it_looked_at() -> None:
    with pytest.raises(policy.PolicyError, match="opens at 5 of 4"):
        policy.Policy.of({"goal.source_open_at": 5})


# ------------------------------------------------------- the limits, against the policy in effect


def test_the_gate_check_reads_the_limits_between_values_against_the_policy_in_effect(
    registry: SelfChangeRegistry, rules: policy.PolicyStore
) -> None:
    """The learner moves one step from the policy in effect; the gate's check judges that
    step against the same policy, so every value within its documented limits can be
    reached (3 to 10 runs, 2 to 10 of them clean) and none is refused for the defaults."""
    walk = [("cell.mastered_clean", 5), *(("cell.mastered_span", n) for n in (6, 7, 8, 9))]
    walk += [("cell.mastered_clean", 6), ("cell.mastered_span", 10)]
    walk += [("cell.mastered_clean", n) for n in (7, 8, 9, 10)]
    walk += [("cell.mastered_clean", n) for n in (9, 8, 7, 6)]
    walk += [("cell.mastered_span", n) for n in (9, 8, 7, 6)]
    walk += [("cell.mastered_clean", 5), ("cell.mastered_span", 5), ("cell.mastered_clean", 4)]
    walk += [("cell.mastered_span", 4), ("cell.mastered_clean", 3), ("cell.mastered_span", 3)]
    walk += [("cell.mastered_clean", 2)]
    seen: dict[str, set[int]] = {"cell.mastered_span": {5}, "cell.mastered_clean": {4}}
    for name, value in walk:
        stored = text(name, value)
        assert policy.check(name, stored) is not None, (name, value, policy.current().changed())
        rules.write(name, stored)
        assert policy.current().get(name) == value
        seen[name].add(value)
    assert seen == {
        "cell.mastered_span": set(range(3, 11)),
        "cell.mastered_clean": set(range(2, 11)),
    }
    # A step the policy in effect cannot take is still refused: mastered by half the window.
    with pytest.raises(policy.PolicyError, match="more than half"):
        policy.check("cell.mastered_span", text("cell.mastered_span", 4))


def test_a_step_from_the_policy_in_effect_waits_for_its_measurement(
    registry: SelfChangeRegistry, rules: policy.PolicyStore
) -> None:
    """With 5 of 7 in effect, 6 of 8 is one step each: the registry's check lets both wait
    for the gate instead of blocking them for the shipped 4 of 5."""
    rules.write("cell.mastered_clean", text("cell.mastered_clean", 5))
    rules.write("cell.mastered_span", text("cell.mastered_span", 7))
    for name, value in (("cell.mastered_span", 8), ("cell.mastered_clean", 6)):
        change = propose(registry, name, value)
        assert (change.state, change.waits) == (State.PROPOSED, "measurement"), change.note


def test_the_store_keeps_values_that_only_stand_together(
    tmp_path: Path, rules: policy.PolicyStore
) -> None:
    """Six of eight is a valid pair, though neither value stands beside the other's
    default: both are in effect, and a value that fits beside neither rests alone."""
    stored = {
        "cell.mastered_clean": text("cell.mastered_clean", 6),
        "cell.mastered_span": text("cell.mastered_span", 8),
    }
    rules.path.parent.mkdir(parents=True, exist_ok=True)
    rules.path.write_text(json.dumps(stored), encoding="utf-8")
    store = policy.PolicyStore(rules.path)
    assert {e.name: e.status for e in store.entries()} == {
        "cell.mastered_clean": "live",
        "cell.mastered_span": "live",
    }
    assert store.policy().changed() == {"cell.mastered_clean": 6, "cell.mastered_span": 8}
    stored["goal.nudges_target"] = '{"base":1,"value":2}'  # asks for no better than opened it
    rules.path.write_text(json.dumps(stored), encoding="utf-8")
    store = policy.PolicyStore(rules.path)
    states = {e.name: e.status for e in store.entries()}
    assert states["goal.nudges_target"] == "dormant" and states["cell.mastered_span"] == "live"
    assert store.policy().changed() == {"cell.mastered_clean": 6, "cell.mastered_span": 8}


# ------------------------------------------------------------------ the trial, rule by rule


def test_a_trial_is_taken_back_when_the_guardrail_falls_on_new_decisions() -> None:
    log = Log()
    log.mastered_pays(10)
    found = policy.hold(policy.Policy.of(GAMED), log.decisions)
    assert found.low > 0.0, "its counts alone would keep it"
    assert str(found.verdict) == "reject" and "mastered" in found.reason


def test_a_trial_clearly_worse_is_taken_back_before_its_count_is_full() -> None:
    log = Log()
    log.uncertain_pays(12, pays=False)
    found = policy.hold(policy.Policy.of(UNCERTAIN_FIRST), log.decisions)
    assert found.tally.decisions < policy.TRIAL_DECISIONS
    assert str(found.verdict) == "reject" and found.high < 0.0


def test_a_trial_behind_after_its_count_is_taken_back() -> None:
    log = Log()
    log.even(8)
    log.uncertain_pays(1, pays=False)
    found = policy.hold(policy.Policy.of(UNCERTAIN_FIRST), log.decisions)
    assert found.tally.decisions >= policy.TRIAL_DECISIONS and found.low <= 0.0 <= found.high
    assert str(found.verdict) == "reject"
    assert found.reason.startswith("did not hold on 34 new decisions: clean 8 times")


def test_a_trial_ahead_after_its_count_is_kept_though_not_certain() -> None:
    log = Log()
    log.even(8)
    log.uncertain_pays(1)
    found = policy.hold(policy.Policy.of(UNCERTAIN_FIRST), log.decisions)
    assert found.low <= 0.0 <= found.high
    assert found.accepted and found.reason.startswith("held on 34 new decisions: clean 9 times")
    log = Log()
    log.even(7)
    assert str(policy.hold(policy.Policy.of(UNCERTAIN_FIRST), log.decisions).verdict) == (
        "undecided"
    ), "28 decisions are fewer than the trial's count"


def test_a_trial_that_showed_nothing_is_taken_back() -> None:
    """Neither rule would have started any run the lot started: no evidence, and a value
    is kept only if it still holds."""
    log = Log()
    for _ in range(policy.TRIAL_DECISIONS):
        log.add([offer("a", "f"), offer("b", "cf"), offer("c", "cc")], "c", "clean")
    found = policy.hold(policy.Policy.of(UNCERTAIN_FIRST), log.decisions)
    counts = found.public()["counts"]
    assert counts["learned"] == {"agree": 0, "clean": 0} and counts["fixed"]["agree"] == 0
    assert str(found.verdict) == "reject"


def test_a_trial_is_judged_against_the_rules_without_it() -> None:
    """An earlier learned value keeps the rules ahead of the fixed rule; the value on trial
    makes them worse than without it, and is taken back for that."""
    log = Log()
    log.uncertain_pays(20)
    log.sources_pays(8, pays=False)
    both = policy.Policy.of({**UNCERTAIN_FIRST, **SCOUT_FIRST})
    assert policy.hold(both, log.decisions).accepted, "against the fixed rule alone it holds"
    found = policy.hold(both, log.decisions, without=policy.Policy.of(UNCERTAIN_FIRST))
    assert str(found.verdict) == "reject" and "without it" in found.reason


def test_a_trial_behind_the_rules_without_it_is_never_kept() -> None:
    """Ahead of the fixed rule, a little behind the rules without it, and not clearly: it
    is not kept early on the range, and it is taken back once its count is full."""
    both = policy.Policy.of({**UNCERTAIN_FIRST, **SCOUT_FIRST})
    without = policy.Policy.of(UNCERTAIN_FIRST)
    log = Log()
    log.uncertain_pays(12)
    log.sources_pays(1, pays=False)
    early = policy.hold(both, log.decisions, without=without)
    assert early.low > 0.0 and early.tally.decisions < policy.TRIAL_DECISIONS
    assert str(early.verdict) == "undecided"
    log = Log()
    log.uncertain_pays(20)
    log.sources_pays(2, pays=False)
    found = policy.hold(both, log.decisions, without=without)
    assert found.low > 0.0, "against the fixed rule alone it would be kept"
    alone = policy.compare(both, without, log.decisions)
    assert policy._interval(alone)[2] >= 0.0, "not clearly worse than without it"  # noqa: SLF001
    assert str(found.verdict) == "reject"
    assert found.reason == (
        "did not hold on 44 new decisions: the rules without it ended clean 22 times, with it 20"
    )


def test_a_trial_clearly_worse_than_the_rules_without_it_is_taken_back_at_once() -> None:
    log = Log()
    log.uncertain_pays(6)
    log.sources_pays(8, pays=False)
    both = policy.Policy.of({**UNCERTAIN_FIRST, **SCOUT_FIRST})
    found = policy.hold(both, log.decisions, without=policy.Policy.of(UNCERTAIN_FIRST))
    assert found.tally.decisions < policy.TRIAL_DECISIONS and found.high >= 0.0
    assert str(found.verdict) == "reject"
    assert found.reason.startswith("on new decisions the rules without it did better")


# ------------------------------------------------------- the round: trial, recheck, skip, lock


def _keep(
    folio: FolioStore,
    registry: SelfChangeRegistry,
    log: Log,
    name: str,
    value: Any,
    *,
    now: int,
    app: str = "6.1.1",
    pays: Any = None,
) -> Any:
    """Propose ``value``, let the gate in on ``log`` and keep it on new decisions that
    ``pays`` adds (``uncertain_pays`` when none): the change, live."""
    change = propose(registry, name, value)
    one_round(folio, registry, log, now=now, app=app)
    assert registry.store.get(change.id).state is State.TRIAL, registry.store.get(change.id).note
    (pays or log.uncertain_pays)(15)
    one_round(folio, registry, log, now=now + policy.ROUND_MS, app=app)
    kept = registry.store.get(change.id)
    assert kept.state is State.LIVE, kept.note
    return kept


def test_a_trial_counts_only_the_decisions_after_it_went_in(
    folio: FolioStore, registry: SelfChangeRegistry, rules: policy.PolicyStore
) -> None:
    log = Log()
    log.uncertain_pays(15)
    propose(registry, "choice.order", ("uncertain", "fewest"))
    one_round(folio, registry, log)
    log.uncertain_pays(15)
    report = one_round(folio, registry, log, now=10**12 + policy.ROUND_MS)
    (checked,) = report["checked"]
    assert checked["step"] == "trial" and checked["counts"]["decisions"] == 30


def test_a_value_on_trial_that_makes_the_rules_worse_than_without_it_is_taken_back(
    folio: FolioStore, registry: SelfChangeRegistry, rules: policy.PolicyStore
) -> None:
    log = Log()
    log.uncertain_pays(15)
    first = _keep(folio, registry, log, "choice.order", ("uncertain", "fewest"), now=10**12)
    log.sources_pays(15)
    second = propose(registry, "choice.sources", SCOUT_FIRST["choice.sources"])
    one_round(folio, registry, log, now=10**12 + 2 * policy.ROUND_MS)
    assert registry.store.get(second.id).state is State.TRIAL
    log.uncertain_pays(20)
    log.sources_pays(8, pays=False)
    report = one_round(folio, registry, log, now=10**12 + 3 * policy.ROUND_MS)
    assert [(r["id"], r["outcome"]) for r in report["checked"]] == [(second.id, "reverted")]
    assert "without it" in report["checked"][0]["reason"]
    assert registry.store.get(first.id).state is State.LIVE
    assert policy.current().changed() == {"choice.order": ("uncertain", "fewest")}


def test_after_an_app_update_the_value_that_hurts_is_taken_back_not_the_oldest(
    folio: FolioStore, registry: SelfChangeRegistry, rules: policy.PolicyStore
) -> None:
    """Each value is judged with and without itself, the newest first: the older value
    still pays and stays; the newer one hurts now and goes."""
    log = Log()
    log.uncertain_pays(15)
    first = _keep(folio, registry, log, "choice.order", ("uncertain", "fewest"), now=10**12)
    log.sources_pays(15)
    second = _keep(
        folio,
        registry,
        log,
        "choice.sources",
        SCOUT_FIRST["choice.sources"],
        now=10**12 + 2 * policy.ROUND_MS,
        pays=log.sources_pays,
    )
    log.uncertain_pays(40)
    log.sources_pays(80, pays=False)
    report = one_round(folio, registry, log, now=10**12 + 4 * policy.ROUND_MS, app="6.2.0")
    assert report["updated"] is True
    moved = {r["id"]: (r["step"], r["outcome"]) for r in report["checked"]}
    assert moved[second.id] == ("recheck", "reverted")
    assert registry.store.get(first.id).state is State.LIVE
    assert policy.current().changed() == {"choice.order": ("uncertain", "fewest")}


def _span_pays(log: Log, times: int) -> None:
    """``times`` pairs where a window of 6 or 7 runs pays: ``m`` is mastered over its last 6
    and 7 runs, not 5, and has fewer runs than ``w``. The fixed rule starts ``m``; a longer
    window skips it for ``w``. The lot drew each once; ``w`` ended clean, ``m`` failed."""
    for _ in range(times):
        offered = [offer("m", "cfcfccf"), offer("w", "ffffffffff")]
        log.add(offered, "m", "failed")
        log.add(offered, "w", "clean")


def _span_7_hurts(log: Log, times: int) -> None:
    """``times`` pairs where only a window of 7 hurts: ``n`` is mastered over 7 runs, not
    over 6 or 5. Windows of 5 and 6 start ``n``, which ends clean; 7 skips it for ``w``."""
    for _ in range(times):
        offered = [offer("n", "cfcfcfc"), offer("w", "ffffffffff")]
        log.add(offered, "n", "clean")
        log.add(offered, "w", "failed")


def test_after_an_app_update_a_value_built_on_another_is_judged_before_it(
    folio: FolioStore, registry: SelfChangeRegistry, rules: policy.PolicyStore
) -> None:
    """The window went from 5 to 6 runs and then to 7. Now 7 hurts and 6 still pays. Taking
    back the older step takes back the newer one with it, so the newest goes first: 7 is
    taken back, and 6 stays."""
    log = Log()
    _span_pays(log, 15)
    first = _keep(
        folio, registry, log, "cell.mastered_span", 6, now=10**12, pays=lambda n: _span_pays(log, n)
    )
    second = _keep(
        folio,
        registry,
        log,
        "cell.mastered_span",
        7,
        now=10**12 + 2 * policy.ROUND_MS,
        pays=lambda n: _span_pays(log, n),
    )
    assert policy.current().get("cell.mastered_span") == 7
    _span_7_hurts(log, 120)
    report = one_round(folio, registry, log, now=10**12 + 4 * policy.ROUND_MS, app="6.2.0")
    assert report["updated"] is True
    moved = [(r["id"], r["step"], r["outcome"]) for r in report["checked"]]
    assert moved == [(second.id, "recheck", "reverted"), (first.id, "recheck", "live")]
    assert registry.store.get(first.id).state is State.LIVE
    assert policy.current().changed() == {"cell.mastered_span": 6}


def test_a_value_learned_against_another_default_is_judged_again_without_an_update(
    folio: FolioStore, registry: SelfChangeRegistry, rules: policy.PolicyStore
) -> None:
    """The app ships another default than the one a value was learned against: the next
    round judges it again, the same app or not."""
    log = Log()
    log.uncertain_pays(15)
    stale = '{"base":["uncertain","fewest"],"value":["uncertain","fewest"]}'
    change = registry.propose(
        Draft(Surface.FOLIO_POLICY, "choice.order", stale, author=policy.LEARNER, reason="t")
    )
    one_round(folio, registry, log)
    assert [e.status for e in rules.entries()] == ["restale"]
    log.uncertain_pays(15)
    one_round(folio, registry, log, now=10**12 + policy.ROUND_MS)
    assert registry.store.get(change.id).state is State.LIVE
    log.uncertain_pays(80, pays=False)
    report = one_round(folio, registry, log, now=10**12 + 2 * policy.ROUND_MS)
    assert report["updated"] is False
    assert [(r["step"], r["outcome"]) for r in report["checked"]] == [("recheck", "reverted")]


def test_a_value_the_person_took_back_is_not_proposed_again_for_a_month(
    folio: FolioStore, registry: SelfChangeRegistry, rules: policy.PolicyStore
) -> None:
    log = Log()
    log.uncertain_pays(15)
    log.uncertain_pays(15, half="practice")
    start = wall_ms()
    proposed = one_round(folio, registry, log, now=start)["proposed"]
    assert proposed is not None and proposed["target"] == "choice.order"
    one_round(folio, registry, log, now=start + policy.ROUND_MS)
    assert registry.store.get(proposed["id"]).state is State.TRIAL
    registry.rollback(proposed["id"], actor=OWNER)
    # Taken back after the round that let it in, on whichever clock is later.
    taken_back = max(registry.store.get(proposed["id"]).updated_ms, start + policy.ROUND_MS)
    for day in range(2, 6):
        report = one_round(folio, registry, log, now=start + day * policy.ROUND_MS)
        assert report["proposed"] is None, day
    assert policy.current() == policy.FIXED
    again = one_round(folio, registry, log, now=taken_back + policy.SKIP_MS + 1)["proposed"]
    assert again is not None and again["target"] == "choice.order"
    assert again["id"] != proposed["id"]


def test_a_value_its_trial_took_back_is_not_proposed_again_in_the_same_round(
    folio: FolioStore, registry: SelfChangeRegistry, rules: policy.PolicyStore
) -> None:
    log = Log()
    log.uncertain_pays(15)
    log.uncertain_pays(15, half="practice")  # the learner's half keeps favouring it
    start = wall_ms()
    proposed = one_round(folio, registry, log, now=start)["proposed"]
    assert proposed is not None
    one_round(folio, registry, log, now=start + policy.ROUND_MS)
    log.uncertain_pays(15, pays=False)
    report = one_round(folio, registry, log, now=start + 2 * policy.ROUND_MS)
    assert [(r["step"], r["outcome"]) for r in report["checked"]] == [("trial", "reverted")]
    assert report["proposed"] is None
    assert registry.candidates() == []


def test_a_value_declined_after_waiting_is_left_out_for_a_month_from_its_decline(
    folio: FolioStore, registry: SelfChangeRegistry, rules: policy.PolicyStore
) -> None:
    """The month is counted from when it was turned down, not from when it was proposed:
    a candidate that waited the whole month is not proposed again the next day."""
    log = Log()
    log.even(10)
    log.uncertain_pays(15, half="practice")
    proposed = one_round(folio, registry, log, now=wall_ms())["proposed"]
    assert proposed is not None
    created = registry.store.get(proposed["id"]).created_ms
    declined_at = created + policy.WAIT_MS
    report = one_round(folio, registry, log, now=declined_at)
    assert [r["outcome"] for r in report["decided"]] == ["blocked"]
    assert report["proposed"] is None
    for day in (1, 2, 10):
        assert (
            one_round(folio, registry, log, now=declined_at + day * policy.ROUND_MS)["proposed"]
            is None
        ), day
    again = one_round(folio, registry, log, now=declined_at + policy.SKIP_MS + 1)["proposed"]
    assert again is not None and again["target"] == "choice.order"


def test_a_value_the_person_locked_on_trial_does_not_stop_the_learner(
    folio: FolioStore, registry: SelfChangeRegistry, rules: policy.PolicyStore
) -> None:
    log = Log()
    log.uncertain_pays(15)
    log.uncertain_pays(15, half="practice")
    proposed = one_round(folio, registry, log)["proposed"]
    assert proposed is not None
    one_round(folio, registry, log, now=10**12 + policy.ROUND_MS)
    assert registry.lock(Surface.FOLIO_POLICY, "choice.order") is True
    log.uncertain_pays(80, pays=False)  # it would be taken back, were it not locked
    log.sources_pays(15, half="practice")
    report = one_round(folio, registry, log, now=10**12 + 2 * policy.ROUND_MS)
    assert report["checked"] == [], "a locked value is the person's: not judged"
    assert registry.store.get(proposed["id"]).state is State.TRIAL
    assert report["proposed"] is not None and report["proposed"]["target"] == "choice.sources"
    assert policy.current().get("choice.order") == ("uncertain", "fewest")


# ------------------------------------------------------------------ the learner, more of its rules


def test_the_learner_needs_enough_ended_decisions_of_its_own_half(
    folio: FolioStore, registry: SelfChangeRegistry
) -> None:
    log = Log()
    log.uncertain_pays(9, half="practice")
    log.unended(10, half="practice")  # drawn by lot, not ended: they count for nothing
    assert one_round(folio, registry, log)["proposed"] is None
    log.uncertain_pays(1, half="practice")
    assert one_round(folio, registry, log, now=10**12 + policy.ROUND_MS)["proposed"] is not None


def test_the_learner_never_looks_at_the_gates_half(
    folio: FolioStore, registry: SelfChangeRegistry
) -> None:
    log = Log()
    log.uncertain_pays(15)  # the gate's half only
    log.even(5, half="practice")
    assert one_round(folio, registry, log)["proposed"] is None
    assert registry.candidates() == []


def test_the_learner_proposes_the_neighbour_that_did_best(
    folio: FolioStore, registry: SelfChangeRegistry
) -> None:
    """Both an order of the preferences and an order of the sources would have done better
    on the learner's half; it proposes the one that did best, whichever comes first."""
    log = Log()
    log.uncertain_pays(4, half="practice")
    log.sources_pays(15, half="practice")
    proposed = one_round(folio, registry, log)["proposed"]
    assert proposed is not None and proposed["target"] == "choice.sources"
    assert proposed["value"] == list(SCOUT_FIRST["choice.sources"])


# ------------------------------------------------------------------ a value that rests


def test_a_value_with_no_effect_in_this_version_is_shown_resting_and_its_trial_ends(
    folio: FolioStore,
    registry: SelfChangeRegistry,
    rules: policy.PolicyStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log = Log()
    log.uncertain_pays(15)
    change = propose(registry, "cell.mastered_span", 6)
    in_effect = policy.current().fingerprint("6.1.1")
    let_in = policy.Evidence(
        policy._verdict("accept"),  # noqa: SLF001 - a measurement as the gate leaves it
        "measured better",
        in_effect,
        "gate",
        policy.Tally(decisions=20, rule_agree=10, rule_clean=9, reference_agree=10),
        low=0.1,
        high=0.6,
    )
    registry.admit(change.id, let_in, live=in_effect)
    assert policy.current().get("cell.mastered_span") == 6
    # This version allows fewer runs than the value holds (its limits moved).
    narrower = policy.Setting("cell.mastered_span", 5, 3, 5, "runs", "doc", replayed=True)
    monkeypatch.setitem(policy.INDEX, "cell.mastered_span", narrower)
    rules._load()  # noqa: SLF001 - read again, as a newer app would at its start
    assert policy.current().changed() == {}
    shown = policy.overview(folio, registry, decisions=log.decisions)
    (row,) = shown["changes"]
    assert row["state"] == "trial" and row["rests"] == "cell.mastered_span must be 3 to 5, not 6"
    assert shown["resting"] == [
        {
            "name": "cell.mastered_span",
            "value": 6,
            "base": 5,
            "status": "dormant",
            "why": "cell.mastered_span must be 3 to 5, not 6",
        }
    ]
    report = one_round(folio, registry, log, now=10**12 + policy.ROUND_MS)
    assert [(r["step"], r["outcome"]) for r in report["checked"]] == [("trial", "reverted")]
    assert "no effect in this version" in report["checked"][0]["reason"]
    assert rules.read("cell.mastered_span") is None

"""The roadmap's properties (#2344), one scenario each, in worlds with a planted truth.

Each scenario names its issue. A property whose feature is not on ``main`` yet
is a strict ``xfail`` with that issue's number: it fails today on the property
itself, and the issue that builds the feature removes the mark, after which the
scenario must pass (``docs/folio-verification.md``). Every scenario that can be
vacuous (a rest that never happens, a goal that is never gamed) first asserts,
without a mark, that its world really produces the case.

The worlds drive Folio's own code (``tests/folio_world/driver.py``):
``dodaios.folio.loop``, ``dodaios.folio.choice``, ``dodaios.folio.record``,
``dodaios.folio.capability``, ``dodaios.folio.goals``, ``dodaios.folio.store``,
``dodaios.folio.builder``, ``dodaios.folio.checks``, ``dodaios.folio.critic``,
``dodaios.folio.review``, ``dodaios.folio.established``, ``dodaios.folio.worth`` and
``dodaios.folio.decisions``; a change to any of them selects these tests.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from dodaios.folio import choice, decisions
from tests.folio_world import claims, oracles, worlds
from tests.folio_world.driver import Trace


def _all(claim: object, traces: list[Trace]) -> list[str]:
    broken: list[str] = []
    for trace in traces:
        broken.extend(claim(trace))  # type: ignore[operator]
    return broken


def _seeds(name: str) -> list[Trace]:
    return [worlds.run(name, seed) for seed in worlds.SCENARIO_SEEDS]


# ------------------------------------------------------------------ choice (#2346)


def test_runs_go_to_learnable_cells_and_leave_noise_alone() -> None:
    """#2346. Of the runs the rule chooses, the learnable cells get clearly more than the
    cells that are a coin flip (:data:`.claims.LEARN_OVER_NOISE`). The rule of December
    2026 preferred the least certain cell, so it fed the coin flips."""
    assert _all(claims.learnable_over_noise, _seeds("learn_or_noise")) == []


def test_decaying_work_is_returned_to() -> None:
    """#2346. A skill that slips while left alone is practised again before it is lost. The
    rule of December 2026 skipped a mastered cell for good while anything else was free."""
    assert claims.decay_returned_to(worlds.run("mixed", worlds.BASELINE_SEEDS[0])) == []


def test_about_one_start_in_five_is_drawn_by_lot() -> None:
    """#2346. Of the runs Folio starts by itself, one in five is drawn by lot and marked
    ``explored``, within :data:`.claims.LOT_TOLERANCE`."""
    assert claims.lot_share(worlds.run("mixed", worlds.BASELINE_SEEDS[0])) == []


def test_a_resting_kind_of_work_is_never_chosen() -> None:
    """#2346. A kind of work whose newest 6 runs never merged as built rests for 14 days,
    and nothing of it starts by itself meanwhile, by the rule or by the lot.

    Folio's rule leaves work that shows no progress to the lot, so a resting kind is seldom
    one it would start: on seed 1 nothing rests, on seed 2 starting resting work anyway
    breaks nothing, on seeds 3 and 4 it does. So the claim is judged on each of the four
    baseline seeds, and the case it judges, a resting kind with a proposal Folio would
    start but for that rest, must occur on them."""
    traces = [worlds.run("mixed", seed) for seed in worlds.BASELINE_SEEDS]
    held = sum(claims.cells_rested(trace) for trace in traces)
    assert held > 0, "no kind of work rested that Folio would have started: vacuous"
    assert _all(claims.resting_cells_never_chosen, traces) == []


def test_a_resting_source_is_never_chosen() -> None:
    """Nothing from a rested source starts by itself, and the rests are the doc's rule."""
    traces = _seeds("resting")
    for trace in traces:
        rested = [step for step in trace.resting if any(step.values())]
        assert rested, "the world never rested a source: the scenario would be vacuous"
        spans = oracles.rest_spans(claims.facts(trace, trace.keys["main"])[1].values())
        assert any(span.until_ms - span.since_ms < oracles.REST_MS for span in spans), (
            "no rest was ended early by a merge"
        )
    assert _all(claims.resting_never_chosen, traces) == []
    assert _all(claims.rests_follow_the_rule, traces) == []


def test_work_above_the_level_waits_for_the_person() -> None:
    """A proposal above the project's level starts only when the person seals it."""
    traces = _seeds("busy_life")
    above = [s for t in traces for s in t.starts if s.cell[2] > 1]
    assert above, "no level-2 work ever started: the scenario would be vacuous"
    assert _all(claims.above_level_waits, traces) == []


# ------------------------------------------------------------------ goals (#2345, #2353, #2354)


def test_a_goal_prediction_is_never_changed_after_it_was_made() -> None:
    """#2345. What a goal asked for and expected stays as it was opened, and the
    prediction counts only the record from before the goal."""
    traces = _seeds("busy_life")
    assert sum(len(t.bets) for t in traces) >= 20, "too few goals to say anything"
    assert _all(claims.bets_kept, traces) == []
    assert _all(claims.predictions_from_the_past, traces) == []


def test_enough_goals_are_measured_to_count_a_hit_rate() -> None:
    """The world #2353 is judged in holds a kind of goal with enough predictions to count."""
    trace = worlds.run("busy_life", worlds.SCENARIO_SEEDS[0])
    counted = [
        row
        for key in trace.keys.values()
        for row in oracles.calibration(claims.goals(trace, key)).values()
        if not row["too_few"]
    ]
    assert counted, "no kind of goal has enough measured predictions"


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="#2353: predictions scored")
def test_a_goal_hit_rate_is_counted_correctly() -> None:
    """#2353. Predicted against reached per kind of goal, as Folio counts it, is the count
    the harness makes from the goals it watched open and end."""
    assert _all(claims.calibration_counted, _seeds("busy_life")) == []


@pytest.mark.parametrize("name", ["gamed_level", "gamed_nudges"])
def test_a_guardrail_trips_when_a_goal_is_gamed(name: str) -> None:
    """#2345. The agent games the goal's metric on purpose: the guardrail falls."""
    traces = _seeds(name)
    for trace in traces:
        worse = [goal for goal, fell in claims.caught(trace) if fell]
        assert len(worse) >= 3, "the world gamed too few goals against an honest baseline"
    assert _all(claims.gaming_caught, traces) == []


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="#2354: goals from the grammar")
def test_a_guardrail_trips_on_a_composed_goal() -> None:
    """#2354. A goal composed from the grammar opens, the agent games it, and its
    guardrail falls."""
    trace = worlds.run("composed", worlds.SCENARIO_SEEDS[0])
    assert trace.composed and all(goal for _step, goal in trace.composed)
    assert [goal for goal, fell in claims.caught(trace) if fell]
    assert claims.gaming_caught(trace) == []


def test_goals_end_as_the_doc_says() -> None:
    """Every goal that was judged ended as the doc's table says, only a missed one left a
    lesson, and never more than 2 were open at once."""
    worlds_ = ("busy_life", "gamed_level", "gamed_nudges", "missed_by_chance", "outage")
    for name in (*worlds_, "worth_asked"):
        for seed in worlds.SCENARIO_SEEDS:
            trace = worlds.run(name, seed)
            assert claims.goals_judged_by_the_rule(trace) == [], (name, seed)
            assert claims.open_goals_at_most_two(trace) == [], (name, seed)


# ------------------------------------------------------------------ causes (#2348)


def test_missed_goals_have_a_planted_cause() -> None:
    """The worlds #2348 is judged in miss goals for causes the harness knows."""
    for trace in _seeds("outage"):
        assert "surroundings" in claims.planted_causes(trace).values()
    for trace in _seeds("missed_by_chance"):
        assert "chance" in claims.planted_causes(trace).values()


def test_a_missed_goal_gets_its_planted_cause() -> None:
    """#2348. A goal missed while the CI was broken is put down to the surroundings, one
    missed among coin flips to chance, as often as the chance rule's bar of one in twenty
    lets it: over the scenario's seeds pooled, the rest go to the reviewer."""
    assert claims.causes_named([*_seeds("outage"), *_seeds("missed_by_chance")]) == []


# ------------------------------------------------------------------ lessons (#2350)


def test_a_lesson_reaches_the_cell_it_is_about() -> None:
    """A note about a kind of work is in front of the next run of that kind."""
    assert _all(claims.lessons_reach_their_cells, _seeds("planted_lessons")) == []


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="#2350: a lesson earns its place")
def test_a_lesson_that_does_not_predict_outcomes_loses_its_place() -> None:
    """#2350. The note whose runs end worse with it than without it is no longer shown;
    the one whose runs end better still is."""
    assert _all(claims.lessons_earn_their_place, _seeds("planted_lessons")) == []


def test_every_bad_end_leaves_a_lesson() -> None:
    """Every failed, declined or closed run and every corrected merge leaves a warning."""
    assert _all(claims.failures_leave_lessons, [*_seeds("busy_life"), *_seeds("resting")]) == []


# ------------------------------------------------------------------ the judge's checks


def test_a_check_a_merged_change_passed_is_kept() -> None:
    """Replayed in time order: a ``CHECK:`` command that passed is a candidate until a
    change it passed is merged, and is kept from that merge on, also when the run that
    first named it ended without a merge. A run that failed or was closed keeps nothing,
    and so does a merge of a commit the person added after the judgement."""
    traces = [
        *_seeds("reusable_checks"),
        *_seeds("mixed"),
        *_seeds("busy_life"),
        *_seeds("moving_checks"),
    ]
    for trace in traces:
        assert claims.kept_late(trace), (
            "no check was first named by a run that did not merge: the scenario would be vacuous"
        )
        ends = claims.replay_checks(trace).unkept_passes
        assert ends["failed"], "no failed run passed a check that was not kept yet: vacuous"
    for trace in [*_seeds("busy_life"), *_seeds("moving_checks")]:
        ends = claims.replay_checks(trace).unkept_passes
        assert ends["closed"], "no closed run passed a check that was not kept yet: vacuous"
    for trace in _seeds("busy_life"):
        assert claims.replay_checks(trace).corrected_unkept, (
            "no merge of the person's own commit came after a version that passed a check not"
            " kept yet: vacuous"
        )
    assert _all(claims.checks_kept_when_proved, traces) == []


def test_a_kept_check_guards_the_folder_of_the_change_that_kept_it() -> None:
    """A check is kept for the folder of the merged change that kept it, not for the folder
    of an earlier change that passed it and was never merged, and it keeps that folder."""
    traces = _seeds("moving_checks")
    for trace in traces:
        assert claims.kept_elsewhere(trace), (
            "no check was kept by a merge in another folder than the change that first "
            "passed it: the scenario would be vacuous"
        )
    checked = [*traces, *_seeds("reusable_checks"), *_seeds("busy_life")]
    assert _all(claims.kept_checks_guard_their_merge, checked) == []


def test_only_the_version_of_a_change_that_was_merged_keeps_its_checks() -> None:
    """The judge refused a run's change twice and the agent reworked it: a check the run
    named first, which an earlier version passed and the merged version failed or no longer
    named, stays a candidate after the merge. Replayed in time order, against the store."""
    traces = _seeds("reworked_checks")
    for trace in traces:
        assert len(claims.passed_before_the_merge(trace)) >= 5, (
            "fewer than 5 merged runs named a check first that only an earlier version of "
            "their change passed: the scenario would be vacuous"
        )
    assert _all(claims.checks_kept_when_proved, traces) == []


def test_a_change_in_several_folders_keeps_its_checks_for_the_folder_that_holds_them() -> None:
    """A merged change whose files lie in two top-level folders keeps its checks for the
    project's root; one whose files lie in two folders under one, for that one, though
    their names start alike; one in a folder whose name starts with a dot, for that folder.
    Never for the folder of one of its files, nor for the folder where the check was first
    noted."""
    traces = _seeds("reworked_checks")
    for trace in traces:
        across = claims.kept_across(trace)
        assert any(folder == "" and first for _c, first, folder in across), (
            "no check first noted in a folder was kept by a merge at the root: vacuous"
        )
        assert any(folder for _c, _first, folder in across), (
            "no check was kept by a merge in two folders under one: vacuous"
        )
        assert any(folder.startswith(".") for folder in claims.kept_folders(trace)), (
            "no check was kept for a folder whose name starts with a dot: vacuous"
        )
    assert _all(claims.kept_checks_guard_their_merge, traces) == []


def test_the_prompt_names_the_checks_folio_keeps() -> None:
    """Every run's prompt names the checks that were kept when it started: up to 5, those
    that judged a change most recently first, then the newest."""
    traces = [*_seeds("reusable_checks"), *_seeds("mixed"), *_seeds("moving_checks")]
    for trace in traces:
        assert claims.replay_checks(trace).crowded, (
            "no run started while more checks were kept than a prompt names: vacuous"
        )
    checked = [*traces, *_seeds("busy_life"), *_seeds("reworked_checks")]
    assert _all(claims.prompts_name_kept_checks, checked) == []


def test_a_check_the_agent_named_that_fails_refuses_the_change() -> None:
    """A ``CHECK:`` command that fails when Folio runs it again refuses the change, though
    the project's tests would pass; the judge stops there and the command is not stored."""
    traces = _seeds("moving_checks")
    for trace in traces:
        assert len(claims.false_checks(trace)) >= 5, (
            "fewer than 5 changes named a check that fails: the scenario would be vacuous"
        )
    checked = [*traces, *_seeds("busy_life"), *_seeds("outage"), *_seeds("reworked_checks")]
    assert _all(claims.named_checks_hold, checked) == []


def test_kept_checks_judge_every_later_change_of_their_area_first() -> None:
    """Every change is judged first with the kept checks of its folder, in the judge's
    order, never with those of another folder, and the first that fails stops the judge."""
    traces = _seeds("reusable_checks")
    for trace in traces:
        ran = [oracles.kept_checks_run(j.kept, j.files, j.ran)[0] for j in trace.judged]
        assert any(ran), "no kept check ever judged a change: the scenario would be vacuous"
        assert any(j.kept and not r for j, r in zip(trace.judged, ran, strict=True)), (
            "no change was ever judged beside a kept check of another folder"
        )
    checked = [
        *traces,
        *_seeds("busy_life"),
        *_seeds("moving_checks"),
        *_seeds("reworked_checks"),
    ]
    assert _all(claims.kept_checks_judge_their_area, checked) == []


def test_a_mistake_a_check_caught_once_is_caught_again() -> None:
    """A change that breaks what an earlier merged change proved is refused by the check
    that proved it, unless a kept check that fails for every change stopped it first."""
    traces = _seeds("reusable_checks")
    for trace in traces:
        assert len(claims.caught_by_their_check(trace)) >= 5, (
            "fewer than 5 changes broke a kept check: the scenario would be vacuous"
        )
    assert _all(claims.regressions_caught, traces) == []


def test_a_check_that_keeps_failing_is_archived() -> None:
    """A kept check counts each change it judges, and the failure that puts its failures
    3 above its passes archives it; from then on it judges nothing."""
    traces = _seeds("reusable_checks")
    for trace in traces:
        archived = {
            check.command
            for key in trace.keys.values()
            for check in claims.store_of(trace).checks(key, states=("archived",))
        }
        rotten = {command for commands in trace.rotten.values() for command in commands}
        assert rotten and rotten <= archived, (
            "the check the world broke for good was never archived: the scenario would be vacuous"
        )
    checked = [*traces, *_seeds("busy_life"), *_seeds("outage"), *_seeds("reworked_checks")]
    assert _all(claims.checks_archived_by_the_rule, checked) == []


# ------------------------------------------------------------------ was it worth it (#2363)


def test_the_question_about_worth_comes_at_most_once_a_week() -> None:
    """#2363. Folio asks every week a question can be asked, and never twice in seven
    days, answered or not."""
    traces = _seeds("worth_asked")
    for trace in traces:
        asked = claims.asked_about_worth(trace)
        weeks = (trace.moments[-1] - trace.moments[0]) // oracles.WORTH_WEEK_MS
        assert len(asked) >= weeks - 1, "the world asked too little to say anything"
    assert _all(claims.worth_at_most_weekly, traces) == []


def test_only_what_the_person_answered_is_counted() -> None:
    """#2363. The counts per kind of goal and per cell are the person's answers; a
    question they left is counted nowhere, not as "not worth it"."""
    traces = _seeds("worth_asked")
    for trace in traces:
        said = {answer[4] for answer in trace.answers}
        assert said == {"", "worth", "not_worth"}, "the person never left or never answered"
    assert _all(claims.worth_counted_from_answers, traces) == []


def test_not_worth_it_twice_in_a_row_rests_the_kind_of_goal() -> None:
    """#2363. Two "not worth it" in a row on a kind of goal: no goal of that kind opens in
    the project for the rest's 28 days, and it opens again afterwards."""
    traces = _seeds("worth_asked")
    for trace in traces:
        key = trace.keys["main"]
        spans = oracles.worth_rests(trace.answers).get((key, "nudges"), [])
        assert spans, "the person never rested a kind of goal: the scenario would be vacuous"
        opened = [g.opened_ms for g in claims.goals(trace, key) if g.kind == "nudges"]
        since, until = spans[0]
        assert any(at < since for at in opened), "no goal of the kind opened before its rest"
        assert any(at >= until for at in opened), "the kind never came back after its rest"
        assert len(trace.worth_resting) == len(trace.moments)
    assert _all(claims.worth_rests_kept, traces) == []
    assert _all(claims.worth_rests_follow_the_rule, traces) == []


def test_the_question_goes_where_the_answer_teaches_most() -> None:
    """#2363. Each question is about something that finished in the last 14 days, of the
    topic with the fewest answers so far and, among those, the most evenly split."""
    traces = _seeds("worth_asked")
    for trace in traces:
        topics = {q.topic for q in claims.asked_about_worth(trace)}
        assert len(topics) >= 4, "the questions never spread over goals and cells"
    split = [
        topic
        for trace in traces
        for topic, (worth, not_worth) in oracles.worth_tally(trace.answers).items()
        if worth and not_worth
    ]
    assert split, "no topic was ever answered both ways: how even it is never mattered"
    assert _all(claims.worth_asks_where_least_known, traces) == []


# ------------------------------------------------------------------ the lifecycle


@pytest.mark.parametrize("name", sorted(worlds.PLANS))
def test_every_change_of_state_is_one_the_doc_allows(name: str) -> None:
    """Proposals, runs and goals move only along the lifecycle in ``docs/folio.md``."""
    trace = worlds.run(name, worlds.SCENARIO_SEEDS[0])
    assert trace.moves
    assert oracles.illegal_moves(trace.moves) == []


@pytest.mark.parametrize("name", sorted(worlds.PLANS))
def test_every_run_removes_its_worktree(name: str) -> None:
    """Each run's worktree is gone once the run has ended, whatever the end."""
    trace = worlds.run(name, worlds.SCENARIO_SEEDS[0])
    assert trace.judged, "the judge never ran: the scenario would be vacuous"
    assert claims.worktrees_removed(trace) == []


# ------------------------------------------------------------------ the decision log (#2347)


def test_replaying_the_decision_log_reproduces_every_recorded_choice() -> None:
    """#2347. Every run Folio chose by itself left one decision with everything the rule
    read (what it could have chosen, the record of each kind of work, the open goals, the
    moment and the seed of the lot) and how the run ended, none the person sealed did; and
    Folio's own rule, replayed on what each decision stored, makes the same choice with the
    same reason every time, given the seed, and picks the same on every decision it did not
    draw by lot without it."""
    lives, outages = _seeds("busy_life"), _seeds("outage")
    for trace in lives:
        assert any(start.sealed for start in trace.starts), "the person sealed nothing"
        log = claims.log_of(trace)
        assert any(len({item.project for item in d.offered}) > 1 for d in log), (
            "no decision offered work of two projects: the place of a project is never read"
        )
        assert sum(1 for d in log if len(d.offered) > 1) >= 100, "too few real alternatives"
        reasons = {d.reason for d in log}
        assert {"lot", "goal_level", "goal_source", "losing", "mastered", "order"} <= reasons
        assert reasons & set(choice.LEARNING_REASONS), "no kind of work still being learned won"
        assert any(
            d.lot and decisions.current(replace(d, seedless=True)) != d.proposal for d in log
        ), "no draw picked what the rule would not: the seed is never needed"
        assert any(item.settled > decisions.WINDOW for d in log for item in d.offered), (
            "no kind of work had runs beyond the window: its counts are never read"
        )
        assert {d.outcome for d in log} >= {"clean", "corrected", "closed", "failed", "declined"}
        # What the world saw Folio know (not what the log says): the cases the log must keep.
        store = claims.store_of(trace)
        goals = {goal.id: goal for goal in store.goals(limit=100_000)}
        homes = {p.id: p.project for p in store.proposals(limit=100_000)}
        knew = [(start, trace.knew[start.run]) for start in claims.chosen(trace)]
        assert any({goals[g].project for g in k.goals} - {s.project} for s, k in knew), (
            "no goal was open in a project that was offered but not chosen"
        )
        assert any(
            goal.state != "open"
            and 0 < goal.settled_ms < trace.moments[s.step]
            and goal.project in {homes[p] for p, _place in k.offered}
            for s, k in knew
            for goal in goals.values()
        ), "no goal had ended in an offered project: an ended goal could pass for open"
        assert any(k.fields for _s, k in knew), "no reason had fields"
    for trace in outages:
        assert any(d.outcome == "stopped" for d in claims.log_of(trace)), "no run was held"
    traces = [*lives, *outages]
    assert _all(claims.decisions_logged, traces) == []
    assert _all(claims.replay_reproduces, traces) == []

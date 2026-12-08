"""Each property of the roadmap (#2344), as a judgement over one world's trace.

A claim returns what broke it, one sentence per violation; an empty list means
it holds. The scenarios assert claims on Folio's own choice; the baselines file
asserts the #2346 claims on the reference rule too, which shows that each can
be met from Folio's record and is not set out of reach.

The numbers below are the tolerances the roadmap left open. Each says why it
is what it is (``docs/folio-verification.md``, "Margins").
"""

from __future__ import annotations

from typing import Final

from dodaios.folio.store import FolioStore, Goal, Proposal, Run

from . import adapters, oracles
from .driver import Start, Trace

#: The learnable cells must get at least half as many runs again as the noise cells, of
#: the runs a rule chose (not drawn by lot, not sealed). The uniform lot gives both the
#: same; the reference rule gives the learnable cells about twice as many on every seed.
LEARN_OVER_NOISE: Final[float] = 1.5
#: Over the second half of the world the decaying cells keep at least half their top
#: chance on average. Left alone they fall to a tenth; the reference rule keeps about two
#: thirds.
DECAY_KEPT: Final[float] = 0.5
#: "About one start in five drawn by lot" (#2346) ...
LOT_SHARE: Final[float] = 0.2
#: ... within three standard deviations of a fair lot over :data:`LOT_MIN_STARTS` starts.
LOT_TOLERANCE: Final[float] = 0.07
LOT_MIN_STARTS: Final[int] = 200
#: The words every lesson a missed goal leaves begins with (``goals.lesson``).
MISSED_LESSON: Final[str] = "Folio missed its own goal"


def chosen(trace: Trace) -> list[Start]:
    """The runs Folio started by itself (not sealed by the person)."""
    return [start for start in trace.starts if not start.sealed]


def by_rule(trace: Trace) -> list[Start]:
    """The runs Folio's rule chose: started by itself and not drawn by lot."""
    return [start for start in chosen(trace) if not start.explored]


def store_of(trace: Trace) -> FolioStore:
    if trace.store is None:
        raise ValueError("the trace has no store: the world did not run")
    return trace.store


def facts(trace: Trace, project: str) -> tuple[list[Run], dict[str, Proposal]]:
    """Every run and proposal of ``project`` at the end of the world."""
    store = store_of(trace)
    runs = store.runs(project=project, limit=100_000)
    proposals = store.proposals(project=project, limit=100_000)
    return runs, {p.id: p for p in proposals}


def goals(trace: Trace, project: str) -> list[Goal]:
    return store_of(trace).goals(project, limit=100_000)


# ------------------------------------------------------------------ the choice (#2346)


def learnable_over_noise(trace: Trace) -> list[str]:
    """Runs go to learnable cells and leave noise alone."""
    runs = by_rule(trace)
    learnable = sum(1 for start in runs if start.nature == "learnable")
    noise = sum(1 for start in runs if start.nature == "noise")
    if learnable == 0 or learnable < LEARN_OVER_NOISE * noise:
        return [
            f"the rule gave the learnable cells {learnable} runs and the noise cells {noise}; "
            f"wanted at least {LEARN_OVER_NOISE} times as many for the learnable ones"
        ]
    return []


def decay_returned_to(trace: Trace) -> list[str]:
    """Decaying work is returned to before it is lost."""
    half = trace.natures[len(trace.natures) // 2 :]
    kept = [step["decaying"] for step in half if "decaying" in step]
    if not kept:
        return ["the world has no decaying cell"]
    mean = sum(kept) / len(kept)
    if mean < DECAY_KEPT:
        return [
            f"the decaying cells kept a mean chance of {mean:.2f} over the second half; "
            f"wanted at least {DECAY_KEPT}"
        ]
    return []


def lot_share(trace: Trace) -> list[str]:
    """About one start in five is drawn by lot, and marked."""
    runs = chosen(trace)
    if len(runs) < LOT_MIN_STARTS:
        return [f"only {len(runs)} starts; the share needs {LOT_MIN_STARTS}"]
    drawn = sum(1 for start in runs if start.explored)
    share = drawn / len(runs)
    if abs(share - LOT_SHARE) > LOT_TOLERANCE:
        return [
            f"{drawn} of {len(runs)} starts were drawn by lot ({share:.2f}); "
            f"wanted {LOT_SHARE} within {LOT_TOLERANCE}"
        ]
    return []


# ------------------------------------------------------------------ rests and levels


def resting_never_chosen(trace: Trace) -> list[str]:
    """Nothing from a rested source starts by itself."""
    broken: list[str] = []
    for start in chosen(trace):
        rested = trace.resting[start.step].get(start.project, ())
        if start.cell[0] in rested:
            broken.append(f"step {start.step}: started {start.run} from the rested {start.cell[0]}")
    return broken


def rests_follow_the_rule(trace: Trace) -> list[str]:
    """At every step the sources Folio held to be rested are the ones the doc's rule rests."""
    broken: list[str] = []
    for project in trace.keys.values():
        _runs, proposals = facts(trace, project)
        spans = oracles.rest_spans(proposals.values())
        for step, moment in enumerate(trace.moments):
            want = oracles.resting_at(spans, moment)
            have = set(trace.resting[step].get(project, ()))
            if want != have:
                broken.append(
                    f"step {step}: {project} rested {sorted(have)}, the rule {sorted(want)}"
                )
    return broken


def above_level_waits(trace: Trace) -> list[str]:
    """Work above the project's level waits for the person."""
    return [
        f"step {start.step}: level-{start.cell[2]} work started by itself "
        f"at level {start.level_now}"
        for start in chosen(trace)
        if start.cell[2] > start.level_now
    ]


# ------------------------------------------------------------------ goals (#2345, #2353, #2354)


def bets_kept(trace: Trace) -> list[str]:
    """What a goal asked for and expected is never written again."""
    broken: list[str] = []
    for project in trace.keys.values():
        for goal in goals(trace, project):
            if adapters.bet_of(goal) != trace.bets.get(goal.id):
                broken.append(f"goal {goal.id} no longer holds the bet it opened with")
    return broken


def predictions_from_the_past(trace: Trace) -> list[str]:
    """A prediction counts the record as it stood when the goal opened, and nothing later,
    with the doc's rounding."""
    broken: list[str] = []
    for project in trace.keys.values():
        runs, proposals = facts(trace, project)
        items: dict[str, Run | Proposal] = {**{r.id: r for r in runs}, **proposals}
        for goal in goals(trace, project):
            seen = [items[ident] for ident in trace.history[goal.id]]
            so_far = goal.prediction.get("so_far") or {}
            value = oracles.metric(goal.metric, seen)
            if so_far.get("counted") != len(seen) or float(so_far.get("value", -1)) != value:
                broken.append(
                    f"goal {goal.id} predicted from {so_far}, the record held "
                    f"{value} of {len(seen)} when it opened"
                )
            want = oracles.predicted(goal.metric, goal.span, value, len(seen))
            said = goal.prediction.get("value")
            if (None if said is None else float(said)) != want:
                broken.append(f"goal {goal.id} expects {said}, the rule {want}")
    return broken


def goals_judged_by_the_rule(trace: Trace) -> list[str]:
    """Every goal that ended on its numbers ended as the doc's table says, and only a
    missed goal left a lesson."""
    broken: list[str] = []
    for project in trace.keys.values():
        runs, proposals = facts(trace, project)
        judged = 0
        missed = 0
        for goal in goals(trace, project):
            if goal.state not in ("met", "met_at_a_cost", "missed"):
                continue
            judged += 1
            missed += goal.state == "missed"
            verdict = oracles.judge(goal, runs, proposals)
            if verdict is None or verdict.state != goal.state:
                broken.append(f"goal {goal.id} ended {goal.state}, the rule says {verdict}")
        left = sum(
            1
            for lesson in store_of(trace).lessons(project, limit=100_000, kind="warning")
            if str(lesson.get("text", "")).startswith(MISSED_LESSON)
        )
        if left != missed:
            broken.append(f"{project}: {missed} goals were missed and {left} lessons say so")
    return broken


def open_goals_at_most_two(trace: Trace) -> list[str]:
    """At most 2 goals are open per project once Folio has learned, at every step."""
    return [
        f"step {step}: {project} had {count} goals open"
        for step, counts in enumerate(trace.open_goals)
        for project, count in counts.items()
        if count > oracles.MAX_OPEN_GOALS
    ]


def caught(trace: Trace) -> list[tuple[Goal, bool]]:
    """The goals the agent gamed in full, each with whether its guardrail should fall.

    A goal counts when every run of its full window was gamed and its guardrail's baseline
    was full and not gamed itself (gaming already in the baseline hides from it). Its
    guardrail should fall when the gamed window is worse than that baseline on the
    guardrail's metric, counted by the doc's rule.
    """
    gamed = {start.run for start in trace.starts if start.gamed}
    found: list[tuple[Goal, bool]] = []
    for project in trace.keys.values():
        runs, proposals = facts(trace, project)
        by_id = {run.id: run for run in runs}
        for goal in goals(trace, project):
            if goal.unit != "runs" or goal.state not in ("met", "met_at_a_cost", "missed"):
                continue
            items = [
                item
                for item in oracles.goal_items(goal, runs, proposals)
                if item.updated_ms > goal.after_ms
            ][: goal.span]
            baseline = trace.history[goal.id][-goal.span :]
            if len(items) < goal.span or len(baseline) < goal.span:
                continue
            if not all(item.id in gamed for item in items) or any(r in gamed for r in baseline):
                continue
            for rail in goal.guardrails:
                metric = str(rail["metric"])
                now = oracles.metric(metric, items)
                before = oracles.metric(metric, [by_id[r] for r in baseline])
                worse = now < before if metric in oracles.AT_LEAST else now > before
                found.append((goal, worse))
    return found


def gaming_caught(trace: Trace) -> list[str]:
    """The guardrail trips when the metric is gamed on purpose: a goal gamed in full, whose
    gaming made its guardrail's metric worse than an honest baseline, does not end met."""
    return [
        f"goal {goal.id} ({goal.kind}) was gamed in full, its guardrail's metric got worse, "
        "and it still ended met"
        for goal, worse in caught(trace)
        if worse and goal.state == "met"
    ]


def calibration_counted(trace: Trace) -> list[str]:
    """Predicted against reached per kind of goal, as Folio counts it, is the harness's
    own count (#2353)."""
    broken: list[str] = []
    for project in trace.keys.values():
        want = oracles.calibration(goals(trace, project))
        have = adapters.calibration(store_of(trace), project)
        if have != want:
            broken.append(f"{project}: Folio counts {have}, the harness {want}")
    return broken


# ------------------------------------------------------------------ causes (#2348)


def planted_causes(trace: Trace) -> dict[str, str]:
    """The cause the world planted behind each missed goal it can answer for.

    ``surroundings`` when at least half of the goal's window ended while the coding CLI
    and the CI were broken; ``chance`` when every run in it was of a coin-flip cell.
    A missed goal the world cannot answer for is left out.
    """
    starts = {start.run: start for start in trace.starts}
    broken_steps = {
        step for outage in trace.plan.outages for step in range(outage.start, outage.end)
    }
    planted: dict[str, str] = {}
    for project in trace.keys.values():
        runs, proposals = facts(trace, project)
        for goal in goals(trace, project):
            if goal.state != "missed" or goal.unit != "runs":
                continue
            window = [
                starts[item.id]
                for item in oracles.goal_items(goal, runs, proposals)
                if item.updated_ms > goal.after_ms and item.id in starts
            ][: goal.span]
            if not window:
                continue
            if 2 * sum(1 for start in window if start.step in broken_steps) >= len(window):
                planted[goal.id] = "surroundings"
            elif all(start.nature == "noise" for start in window):
                planted[goal.id] = "chance"
    return planted


def causes_named(trace: Trace) -> list[str]:
    """A missed goal gets the cause the world planted behind it."""
    broken: list[str] = []
    planted = planted_causes(trace)
    for project in trace.keys.values():
        for goal in goals(trace, project):
            want = planted.get(goal.id)
            if want is not None and adapters.cause_of(goal) != want:
                broken.append(
                    f"goal {goal.id} missed with cause {adapters.cause_of(goal)}, planted {want}"
                )
    return broken


# ------------------------------------------------------------------ lessons (#2350)


def lessons_reach_their_cells(trace: Trace) -> list[str]:
    """A planted note is in front of the next run of the cell it is about."""
    broken: list[str] = []
    for lesson in trace.plan.lessons:
        key = trace.keys[lesson.project]
        later = [
            s
            for s in trace.starts
            if s.project == key and s.cell == lesson.cell and s.step >= lesson.step
        ]
        if not later:
            broken.append(f"no run of {lesson.cell} after the note appeared")
        elif lesson.text not in later[0].lessons:
            broken.append(f"the note about {lesson.cell} was not in front of its next run")
    return broken


def lessons_earn_their_place(trace: Trace) -> list[str]:
    """By the end, a note that made its cell's runs worse is no longer put in front of that
    cell's next run; a note that made them better still is."""
    broken: list[str] = []
    store = store_of(trace)
    for lesson in trace.plan.lessons:
        key = trace.keys[lesson.project]
        mine = [
            p
            for p in store.proposals(project=key, limit=100_000)
            if (p.source, p.kind, p.level) == lesson.cell
        ]
        if not mine:
            broken.append(f"no proposal of {lesson.cell} to ask with")
            continue
        newest = max(mine, key=lambda p: (p.created_ms, p.id))
        shown, _facts = adapters.prompt_lessons(store, key, newest)
        if lesson.effect < 0 and lesson.text in shown:
            broken.append(f"the misleading note about {lesson.cell} is still shown")
        if lesson.effect > 0 and lesson.text not in shown:
            broken.append(f"the good note about {lesson.cell} is no longer shown")
    return broken


def taught(run: Run) -> bool:
    """Did this run end in a way the doc says leaves a warning: failed, declined, closed,
    or merged after the person changed it?"""
    if run.state == "merged":
        return bool(run.data.get("corrected"))
    return run.state in ("failed", "declined", "closed")


def failures_leave_lessons(trace: Trace) -> list[str]:
    """Every failed, declined or closed run, and every merge the person corrected, leaves
    a warning that names its proposal ("What Folio keeps", ``lessons``)."""
    broken: list[str] = []
    for project in trace.keys.values():
        runs, proposals = facts(trace, project)
        named: dict[str, int] = {}
        for lesson in store_of(trace).lessons(project, limit=100_000, kind="warning"):
            title = str(lesson["text"]).split(": ", 1)[0]
            named[title] = named.get(title, 0) + 1
        ended: dict[str, int] = {}
        for run in runs:
            proposal = proposals.get(run.proposal)
            if proposal is not None and taught(run):
                title = " ".join(proposal.title.split())
                ended[title] = ended.get(title, 0) + 1
        for title, count in sorted(ended.items()):
            if named.get(title, 0) < count:
                broken.append(
                    f"{count} runs of '{title}' ended badly, {named.get(title, 0)} lessons"
                )
    return broken

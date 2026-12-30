"""Each property of the roadmap (#2344), as a judgement over one world's trace.

A claim returns what broke it, one sentence per violation; an empty list means
it holds. The scenarios assert claims on Folio's own choice; the baselines file
asserts the #2346 claims on the reference rule too, which shows that each can
be met from Folio's record and is not set out of reach.

The numbers below are the tolerances the roadmap left open. Each says why it
is what it is (``docs/folio-verification.md``, "Margins").
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from math import comb
from typing import Final

from dodaios.folio import worth
from dodaios.folio.decisions import (
    STOPPED,
    WINDOW,
    Decision,
    DecisionLog,
    current,
    rechoose,
    replay,
)
from dodaios.folio.store import FolioStore, Goal, Proposal, Run

from . import adapters, oracles
from .driver import Judgement, Start, Trace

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
#: ... within 0.07: about 2.5 standard deviations of a fair lot at :data:`LOT_MIN_STARTS`
#: starts (``sqrt(0.2 * 0.8 / 200)`` is 0.028), 3 from about 294 starts on.
LOT_TOLERANCE: Final[float] = 0.07
LOT_MIN_STARTS: Final[int] = 200
#: The words every lesson a missed goal leaves begins with (``goals.lesson``).
MISSED_LESSON: Final[str] = "Folio missed its own goal"
#: The causes of a missed goal that leave no lesson ("What Folio keeps", lessons).
UNTAUGHT: Final[frozenset[str]] = frozenset({"chance", "surroundings"})
#: The chance rule's bar ("once in twenty", ``docs/folio.md``) is its false-alarm rate: a
#: miss that truly was chance falls past it, and goes to the reviewer, about this often ...
CHANCE_FALSE_ALARM: Final[float] = 1 / 20
#: ... so of the planted-chance misses no more may go there than so many draws at that rate
#: stay at or under 99 times in 100 (the one-sided upper limit, :func:`binomial_upper`).
CHANCE_UPPER: Final[float] = 0.99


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


def settled_by_cell(trace: Trace, project: str) -> dict[tuple[str, str, int], list[Run]]:
    """Per kind of work, every run of it that settled, the newest first."""
    runs, proposals = facts(trace, project)
    found: dict[tuple[str, str, int], list[Run]] = {}
    for run in runs:
        proposal = proposals.get(run.proposal)
        if proposal is not None and run.state in oracles.RUN_ENDS:
            found.setdefault((proposal.source, proposal.kind, proposal.level), []).append(run)
    for ended in found.values():
        ended.sort(key=lambda r: r.updated_ms, reverse=True)
    return found


def _outcome(run: Run) -> str:
    if run.state == "merged":
        return "clean" if oracles.clean(run) else "corrected"
    return run.state


def _rests(ended: list[Run], moment: int) -> bool:
    """Did the doc's rule rest this kind of work at ``moment``, from its runs settled before?"""
    before = [run for run in ended if run.updated_ms < moment]
    return oracles.cell_resting(
        [_outcome(run) for run in before], [run.updated_ms for run in before], moment
    )


def resting_cells_never_chosen(trace: Trace) -> list[str]:
    """A kind of work whose newest runs never merged as built rests, and nothing of it starts
    by itself while it does: neither by the rule nor by the lot (#2346)."""
    broken: list[str] = []
    by_project = {key: settled_by_cell(trace, key) for key in trace.keys.values()}
    for start in chosen(trace):
        ended = by_project[start.project].get(start.cell, [])
        if _rests(ended, trace.moments[start.step]):
            broken.append(f"step {start.step}: started {start.run} of the resting {start.cell}")
    return broken


def cells_rested(trace: Trace) -> int:
    """At how many steps a kind of work rested while Folio would have started a proposal of
    it but for that rest: the case the claim above judges (a rest nothing could start
    anyway proves nothing)."""
    by_project = {key: settled_by_cell(trace, key) for key in trace.keys.values()}
    return sum(
        1
        for moment, startable in zip(trace.moments, trace.startable, strict=True)
        if any(
            _rests(by_project[key].get(cell, []), moment)
            for key, cells in startable.items()
            for cell in cells
        )
    )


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
    missed goal left a lesson: every one, unless its cause was chance or the surroundings
    (#2348), which teach nothing about the work (#2350)."""
    broken: list[str] = []
    for project in trace.keys.values():
        runs, proposals = facts(trace, project)
        judged = 0
        missed = 0
        for goal in goals(trace, project):
            if goal.state not in ("met", "met_at_a_cost", "missed"):
                continue
            judged += 1
            missed += goal.state == "missed" and adapters.cause_of(goal) not in UNTAUGHT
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


def binomial_upper(n: int, rate: float, level: float) -> int:
    """The fewest ``k`` such that ``n`` draws at ``rate`` give ``k`` or fewer hits at least
    ``level`` of the time: the one-sided upper limit of the binomial distribution."""
    held = 0.0
    for k in range(n + 1):
        held += comb(n, k) * rate**k * (1 - rate) ** (n - k)
        if held >= level:
            return k
    return n


def causes_named(traces: Sequence[Trace]) -> list[str]:
    """A missed goal gets the cause the world planted behind it, as far as the chance rule
    allows, over every planted miss of ``traces`` pooled.

    A planted cause other than chance is named exactly, so such a miss is never put down
    to chance. Of the misses planted as chance, the rule's bar (:data:`CHANCE_FALSE_ALARM`)
    sends about one in twenty to the reviewer by design: no more may go there than
    :func:`binomial_upper` allows at :data:`CHANCE_UPPER`; each that goes ends with the
    reviewer's cause or not examined, never with a cause the counts named.
    """
    broken: list[str] = []
    chance: list[Goal] = []
    for trace in traces:
        planted = planted_causes(trace)
        for project in trace.keys.values():
            for goal in goals(trace, project):
                want, got = planted.get(goal.id), adapters.cause_of(goal)
                if want == "chance":
                    chance.append(goal)
                elif want is not None and got != want:
                    broken.append(f"goal {goal.id} missed with cause {got}, planted {want}")
    reviewed = [goal for goal in chance if adapters.cause_of(goal) != "chance"]
    for goal in reviewed:
        got = adapters.cause_of(goal)
        if goal.reason.get("by") != "review" and got != "not_examined":
            broken.append(f"goal {goal.id} planted chance, named {got} without its reviewer")
    most = binomial_upper(len(chance), CHANCE_FALSE_ALARM, CHANCE_UPPER)
    if len(reviewed) > most:
        broken.append(
            f"{len(reviewed)} of {len(chance)} misses planted as chance were not named chance,"
            f" more than the {most} its bar of 1 in 20 allows"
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
    """By the end, a note that made its cell's runs worse is no longer in the prompt of that
    cell's newest run; a note that made them better still is."""
    broken: list[str] = []
    for lesson in trace.plan.lessons:
        key = trace.keys[lesson.project]
        mine = [s for s in trace.starts if s.project == key and s.cell == lesson.cell]
        if not mine:
            broken.append(f"no run of {lesson.cell} to read a prompt from")
            continue
        shown = mine[-1].lessons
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


# ------------------------------------------------------------------ the judge and its checks


def _merged(trace: Trace, project: str) -> set[str]:
    runs, _proposals = facts(trace, project)
    return {run.id for run in runs if run.state == "merged"}


def passed_by(trace: Trace, project: str) -> dict[str, list[str]]:
    """Per command an agent named: the runs whose change it passed when Folio ran it, in
    the order the judge saw them."""
    found: dict[str, list[str]] = {}
    for judged in trace.judged:
        if judged.project != project:
            continue
        for command in judged.named:
            if (command, "passed") in judged.ran:
                found.setdefault(command, []).append(judged.run)
    return found


@dataclass
class CheckReplay:
    """A world's reusable checks replayed in time order by the doc's rule
    (:class:`.oracles.CheckBook`), against what the store held at each step."""

    books: dict[str, oracles.CheckBook] = field(default_factory=dict)
    #: A check that judged a change as a kept check before a merged change passed it, one
    #: that was not kept though one did, or a row the store ended with that the rule did not.
    kept: list[str] = field(default_factory=list)
    #: A kept check that guards another folder than the merged change that kept it.
    folder: list[str] = field(default_factory=list)
    #: A prompt whose kept checks are not the ones the rule names.
    prompt: list[str] = field(default_factory=list)
    #: A command the store holds that never passed on a change.
    stored: list[str] = field(default_factory=list)
    #: Per end of a run: how many commands its change passed that were not kept yet.
    unkept_passes: Counter[str] = field(default_factory=Counter)
    #: Merges of a commit the person added, whose judged version passed a check not kept yet.
    corrected_unkept: int = 0
    #: Prompts composed while more checks were kept than a prompt names.
    crowded: int = 0


def replay_checks(trace: Trace) -> CheckReplay:
    """Every start, judgement and merge of the world in the order the store saw them
    (``Start.at`` and ``Judgement.at`` count the changes of state written before them; a
    merge is the change of state that wrote it), each held against the doc's rule."""
    store = store_of(trace)
    ends = {
        run.id: run.state
        for project in trace.keys.values()
        for run in store.runs(project=project, limit=100_000)
    }
    project_of = {start.run: start.project for start in trace.starts}
    corrected = {start.run for start in trace.starts if start.outcome == "corrected"}
    events: list[tuple[int, int, int]] = []
    for seq, start in enumerate(trace.starts):
        events.append((start.at, 0, seq))
    for seq, judged in enumerate(trace.judged):
        events.append((judged.at, 1, seq))
    merges: list[str] = []
    for index, (table, ident, _old, new) in enumerate(trace.moves):
        if table == "runs" and new == "merged":
            events.append((index, 2, len(merges)))
            merges.append(ident)
    replay = CheckReplay()
    last: dict[str, tuple[list[str], tuple[str, ...]]] = {}
    for _at, kind, seq in sorted(events):
        if kind == 0:
            start = trace.starts[seq]
            book = replay.books.setdefault(start.project, oracles.CheckBook())
            want = book.prompt()
            replay.crowded += len(book.active()) > oracles.PROMPT_CHECKS
            if list(start.checks) != want:
                replay.prompt.append(
                    f"run {start.run}: its prompt names {list(start.checks)}, the rule {want}"
                )
        elif kind == 1:
            judged = trace.judged[seq]
            book = replay.books.setdefault(judged.project, oracles.CheckBook())
            _held(replay, book, judged)
            before = {command: noted.state for command, noted in book.checks.items()}
            passed = book.judge(judged.files, judged.named, judged.ran)
            for command in passed:
                if before.get(command, "candidate") == "candidate":
                    replay.unkept_passes[ends.get(judged.run, "")] += 1
            last[judged.run] = (passed, judged.files)
        else:
            run = merges[seq]
            passed, files = last.get(run, ([], ()))
            book = replay.books.setdefault(project_of.get(run, ""), oracles.CheckBook())
            if run in corrected:
                replay.corrected_unkept += any(
                    book.checks[command].state == "candidate" for command in passed
                )
            book.merge(run, passed, files, as_judged=run not in corrected)
    for project in trace.keys.values():
        _ended(replay, replay.books.get(project, oracles.CheckBook()), store, project)
    return replay


def _held(replay: CheckReplay, book: oracles.CheckBook, judged: Judgement) -> None:
    """The checks the store kept when ``judged`` began, against the rule's."""
    want = {noted.command: noted for noted in book.active()}
    have = dict(judged.kept)
    for command in have:
        if command in want:
            continue
        noted = book.checks.get(command)
        why = (
            "it is archived"
            if noted is not None and noted.state == "archived"
            else ("no change it passed was merged before")
        )
        replay.kept.append(f"run {judged.run}: `{command}` was kept; {why}")
    for command, noted in want.items():
        if command not in have:
            replay.kept.append(
                f"run {judged.run}: `{command}` was not kept, though the merged change of "
                f"run {noted.kept_by} passed it"
            )
        elif have[command] != noted.folder:
            replay.folder.append(
                f"run {judged.run}: `{command}` guards `{have[command]}`; the merged change "
                f"of run {noted.kept_by} that kept it lay in `{noted.folder}`"
            )


def _ended(replay: CheckReplay, book: oracles.CheckBook, store: FolioStore, project: str) -> None:
    """The store's checks at the end of the world, against the rule's."""
    rows = {check.command: check for check in store.checks(project)}
    for command, row in sorted(rows.items()):
        noted = book.checks.get(command)
        if noted is None:
            replay.stored.append(f"{project}: `{command}` is stored ({row.state}), it never passed")
        elif row.state != noted.state:
            replay.kept.append(
                f"{project}: `{command}` is {row.state}, the rule says {noted.state}"
            )
        elif row.state != "candidate" and row.trigger != noted.folder:
            replay.folder.append(
                f"{project}: `{command}` guards `{row.trigger}`; the merged change of run "
                f"{noted.kept_by} that kept it lay in `{noted.folder}`"
            )
    for command in sorted(set(book.checks) - set(rows)):
        replay.kept.append(f"{project}: `{command}` passed and was never stored")


def checks_kept_when_proved(trace: Trace) -> list[str]:
    """Replayed in time order: a ``CHECK:`` command that passed is stored as a candidate,
    and it judges later changes as a kept check from the merge of a change it passed on,
    and not before: a run that failed or was closed keeps nothing, and neither does a
    merge of a commit the person added, whichever run named the check first ("Reusable
    checks", ``checks.py``)."""
    return replay_checks(trace).kept


def kept_checks_guard_their_merge(trace: Trace) -> list[str]:
    """A check is kept for the folder of the merged change that kept it, and keeps that
    folder; never the folder of an earlier change that passed it and was not merged."""
    return replay_checks(trace).folder


def prompts_name_kept_checks(trace: Trace) -> list[str]:
    """Every run's prompt names the checks that were kept when it started: up to
    :data:`.oracles.PROMPT_CHECKS`, those that judged a change most recently first, then
    the newest."""
    return replay_checks(trace).prompt


def named_checks_hold(trace: Trace) -> list[str]:
    """The commands the agent names as ``CHECK:`` lines pass when run again: the first that
    fails refuses the change and stops the judge, and a command that never passed is never
    stored ("Judge and critic", "Reusable checks")."""
    broken: list[str] = []
    for judged in trace.judged:
        failed = next((at for at, (_c, v) in enumerate(judged.ran) if v == "failed"), None)
        if failed is None or judged.ran[failed][0] not in judged.named:
            continue
        command = judged.ran[failed][0]
        if judged.passed:
            broken.append(f"run {judged.run}: `{command}` failed and the change went through")
        elif failed != len(judged.ran) - 1:
            broken.append(f"run {judged.run}: the judge went on after `{command}` failed")
    return broken + replay_checks(trace).stored


def kept_elsewhere(trace: Trace) -> list[str]:
    """Checks kept by the merge of a change in another folder than the change that first
    passed them: the case where keeping the first folder goes wrong."""
    return [
        noted.command
        for book in replay_checks(trace).books.values()
        for noted in book.checks.values()
        if noted.kept_by and noted.folder != noted.first_folder
    ]


def passed_before_the_merge(trace: Trace) -> list[tuple[str, str]]:
    """``(run, command)``: a command a merged run named first and an earlier version of its
    change passed, which the version that was merged did not pass (it failed it, or no
    longer named it). The case where keeping what the run named goes wrong."""
    found: list[tuple[str, str]] = []
    for project in trace.keys.values():
        merged = _merged(trace, project)
        first = {check.command: check.origin for check in store_of(trace).checks(project)}
        versions: dict[str, list[Judgement]] = {}
        for judged in trace.judged:
            if judged.project == project and judged.run in merged:
                versions.setdefault(judged.run, []).append(judged)
        for run, seen in versions.items():
            last = {c for c in seen[-1].named if (c, "passed") in seen[-1].ran}
            for earlier in seen[:-1]:
                for command in earlier.named:
                    if (command, "passed") not in earlier.ran or command in last:
                        continue
                    if first.get(command) == run and (run, command) not in found:
                        found.append((run, command))
    return found


def kept_across(trace: Trace) -> list[tuple[str, str, str]]:
    """``(command, first folder, folder)`` of each check kept by the merge of a change whose
    files lie in more than one folder (the folder that holds them all is wider than any of
    theirs): the case where the folder of one file goes wrong."""
    last = {judged.run: judged.files for judged in trace.judged}
    found: list[tuple[str, str, str]] = []
    for book in replay_checks(trace).books.values():
        for noted in book.checks.values():
            files = last.get(noted.kept_by, ())
            if len({oracles.change_folder([path]) for path in files}) > 1:
                found.append((noted.command, noted.first_folder, noted.folder))
    return found


def kept_folders(trace: Trace) -> list[str]:
    """The folder of every check the rule keeps at the end of the world."""
    return [
        noted.folder
        for book in replay_checks(trace).books.values()
        for noted in book.checks.values()
        if noted.state == "active"
    ]


def false_checks(trace: Trace) -> list[Judgement]:
    """The changes for which the agent named a check that fails when run again."""
    return [judged for judged in trace.judged if judged.false_check]


def kept_late(trace: Trace) -> list[str]:
    """Commands whose first passing run did not merge and a later one did: the case where
    keeping by the first run alone goes wrong."""
    found: list[str] = []
    for project in trace.keys.values():
        merged = _merged(trace, project)
        for command, runs in passed_by(trace, project).items():
            if runs[0] not in merged and any(run in merged for run in runs[1:]):
                found.append(command)
    return found


def kept_checks_judge_their_area(trace: Trace) -> list[str]:
    """Every change is judged first with the kept checks of its folder, in the judge's
    order, and with no kept check of another folder; the first that fails stops the judge."""
    broken: list[str] = []
    for judged in trace.judged:
        if not judged.files:
            continue  # nothing changed: the agent declined and no command runs
        first, wrong = oracles.kept_checks_run(judged.kept, judged.files, judged.ran)
        if wrong:
            broken.append(f"run {judged.run}: {wrong}")
            continue
        own = {command for command, _folder in judged.kept} - {c for c, _v in first}
        stray = [c for c, _v in judged.ran[len(first) :] if c in own and c not in judged.named]
        if stray:
            broken.append(f"run {judged.run}: the kept check `{stray[0]}` of another folder ran")
    return broken


def regressions(trace: Trace) -> list[Judgement]:
    """The changes that broke what a merged change proved while Folio kept its check."""
    return [j for j in trace.judged if j.breaks and j.breaks in {c for c, _f in j.kept}]


def regressions_caught(trace: Trace) -> list[str]:
    """A mistake a check caught once is caught again: a change that breaks what an earlier
    merged change proved is refused, the judge stops at the first check that fails, and
    that check is the one that proved it, or a kept check that fails for every change of
    its area (a renamed test file) and ran first."""
    broken: list[str] = []
    for judged in regressions(trace):
        rotten = set(trace.rotten.get(judged.project, ()))
        failed = [command for command, verdict in judged.ran if verdict == "failed"]
        stopped = bool(failed) and judged.ran[-1][0] == failed[0]
        if judged.passed or not stopped or failed[0] not in {judged.breaks, *rotten}:
            broken.append(
                f"run {judged.run} broke what `{judged.breaks}` proved; the judge ran "
                f"{[c for c, _v in judged.ran]} and failed {failed}"
            )
    return broken


def caught_by_their_check(trace: Trace) -> list[Judgement]:
    """The regressions the check that proved the broken work stopped itself."""
    return [
        judged
        for judged in regressions(trace)
        if [c for c, v in judged.ran if v == "failed"][:1] == [judged.breaks]
    ]


def check_counts(trace: Trace) -> tuple[dict[tuple[str, str], oracles.CheckCount], list[str]]:
    """Every kept check's passes and failures, and whether it is archived, replayed from
    what the judge ran by the doc's rule; and each time a check judged a change after the
    rule had archived it."""
    counts: dict[tuple[str, str], oracles.CheckCount] = {}
    late: list[str] = []
    for judged in trace.judged:
        first, _wrong = oracles.kept_checks_run(judged.kept, judged.files, judged.ran)
        for command, verdict in first:
            count = counts.setdefault((judged.project, command), oracles.CheckCount())
            if count.archived:
                late.append(f"`{command}` judged run {judged.run} after it was archived")
            count.judged(verdict)
    return counts, late


def checks_archived_by_the_rule(trace: Trace) -> list[str]:
    """A kept check counts a pass or a failure each time it judges a change. The failure that
    puts its failures :data:`.oracles.ARCHIVE_AFTER_FAILS` above its passes archives it, and
    an archived check judges nothing again. The store holds what the replay says."""
    counts, broken = check_counts(trace)
    for project in trace.keys.values():
        for check in store_of(trace).checks(project):
            want = counts.get((project, check.command), oracles.CheckCount())
            have = (check.passes, check.fails)
            if have != (want.passes, want.fails):
                broken.append(
                    f"`{check.command}` counts {have} passes and failures, the judge ran it "
                    f"{(want.passes, want.fails)}"
                )
            if (check.state == "archived") != want.archived:
                rule = "archived" if want.archived else "kept"
                broken.append(f"`{check.command}` is {check.state}, the rule says {rule}")
    return broken


def worktrees_removed(trace: Trace) -> list[str]:
    """Every run removes the worktree it made once it has ended."""
    return [f"the worktree {path} was never removed" for path in trace.leftovers]


# ------------------------------------------------------------------ was it worth it (#2363)


def asked_about_worth(trace: Trace) -> list[worth.Question]:
    """Every question about worth Folio asked, the oldest first."""
    return sorted(worth.questions(store_of(trace)), key=lambda q: (q.asked_ms, q.id))


def worth_at_most_weekly(trace: Trace) -> list[str]:
    """Never more than one question in seven days."""
    asked = [q.asked_ms for q in asked_about_worth(trace)]
    return [
        f"a question was asked {(later - earlier) // 3_600_000} hours after the one before"
        for earlier, later in zip(asked, asked[1:], strict=False)
        if later - earlier < oracles.WORTH_WEEK_MS
    ]


def worth_counted_from_answers(trace: Trace) -> list[str]:
    """What Folio counts per kind of goal and per cell is what the person answered; a
    question they left unanswered is counted nowhere and ended unanswered."""
    store = store_of(trace)
    broken: list[str] = []
    wanted = oracles.worth_tally(trace.answers)
    for key in trace.keys.values():
        counted = worth.counts(store, key, 0)
        found = {
            (key, f"goal:{row['kind']}"): (row["worth"], row["not_worth"])
            for row in counted["goals"]
            if row["answered"]
        }
        found.update(
            {
                (key, f"cell:{row['source']}/{row['kind']}/{row['level']}"): (
                    row["worth"],
                    row["not_worth"],
                )
                for row in counted["cells"]
            }
        )
        mine = {topic: numbers for topic, numbers in wanted.items() if topic[0] == key}
        if found != mine:
            broken.append(f"{key}: Folio counted {found}, the person answered {mine}")
    for _moment, _project, ident, _topic, said in trace.answers:
        kept = worth.question(store, ident)
        state = kept.state if kept is not None else "missing"
        if not said and state != "unanswered":
            broken.append(f"the question {ident} the person left is {state}, not unanswered")
        if said and (state != "answered" or kept is None or kept.answer != said):
            broken.append(f"the question {ident} was answered {said}; Folio kept it {state}")
    return broken


def worth_rests_kept(trace: Trace) -> list[str]:
    """No goal of a kind the person called not worth it twice in a row opens in its
    project while that kind rests."""
    spans = oracles.worth_rests(trace.answers)
    broken: list[str] = []
    for key in trace.keys.values():
        for goal in goals(trace, key):
            for since, until in spans.get((key, goal.kind), []):
                if since <= goal.opened_ms < until:
                    broken.append(
                        f"the {goal.kind} goal {goal.id} opened while its kind rested "
                        f"({(goal.opened_ms - since) // 3_600_000} hours into the rest)"
                    )
    return broken


def worth_asks_where_least_known(trace: Trace) -> list[str]:
    """Each question is about something that finished in the last 14 days and was never
    asked about, of a topic with the fewest answers so far and, among those, the most
    evenly split."""
    broken: list[str] = []
    asked_before: set[tuple[str, str]] = set()
    for question in asked_about_worth(trace):
        at = question.asked_ms
        known = oracles.worth_tally(trace.answers, before=at)
        found = {
            (about, ident): oracles.worth_topic(about, what)
            for moment, project, about, ident, what in trace.finished
            if at - oracles.WORTH_PERIOD_MS < moment <= at and (about, ident) not in asked_before
        }
        projects = {(about, ident): project for _m, project, about, ident, _w in trace.finished}
        mine = (question.about, question.ref)
        if mine not in found:
            broken.append(f"the question {question.id} is about nothing that could be asked")
        else:
            best = min(
                oracles.worth_rank(known.get((projects[item], topic), (0, 0)))
                for item, topic in found.items()
            )
            rank = oracles.worth_rank(known.get((question.project, found[mine]), (0, 0)))
            if rank != best:
                broken.append(
                    f"the question {question.id} is about a topic answered {rank} "
                    f"while one answered {best} could have been asked"
                )
        asked_before.add(mine)
    return broken


def worth_rests_follow_the_rule(trace: Trace) -> list[str]:
    """At every step, the kinds of goal Folio held to be resting are the ones the rule
    rests: two "not worth it" in a row, for 28 days, ended by a "worth it"."""
    spans = oracles.worth_rests(trace.answers)
    broken: list[str] = []
    for step, (moment, rested) in enumerate(zip(trace.moments, trace.worth_resting, strict=True)):
        for key, kinds in rested.items():
            wanted = tuple(
                sorted(
                    kind
                    for (project, kind), found in spans.items()
                    if project == key and any(since <= moment < until for since, until in found)
                )
            )
            if kinds != wanted:
                broken.append(f"step {step}: Folio rested {kinds} in {key}, the rule {wanted}")
    return broken


# ------------------------------------------------------------------ the decision log (#2347)


def log_of(trace: Trace) -> list[Decision]:
    """Every decision Folio's log holds at the end of the world, the newest first."""
    return DecisionLog(store_of(trace)).decisions()


def decisions_logged(trace: Trace) -> list[str]:
    """Every run Folio chose by itself left exactly one decision, none the person sealed
    did; each holds the chosen proposal, its reason with the reason's fields, whether it
    was drawn by lot (as the run is marked, and only for the reason ``lot``), the moment
    of the choice, every proposal Folio admitted then in its order and place (each as the
    store has it, with the record of its kind of work as it stood), the goals open then in
    their projects (each as it was opened), the seed of the lot (the runs opened before),
    and how the run ended (a held run as stopped, the run of the world's last step may
    still be open)."""
    broken: list[str] = []
    store = store_of(trace)
    log = log_of(trace)
    by_run = {decision.run: decision for decision in log}
    if len(by_run) != len(log):
        broken.append(f"{len(log) - len(by_run)} runs have more than one decision")
    proposals = {p.id: p for p in store.proposals(limit=100_000)}
    goals = {g.id: g for g in store.goals(limit=100_000)}
    ended = {key: settled_by_cell(trace, key) for key in trace.keys.values()}
    last = trace.plan.steps - 1
    for start in trace.starts:
        decision = by_run.pop(start.run, None)
        if start.sealed:
            if decision is not None:
                broken.append(f"run {start.run} was sealed by the person and has a decision")
            continue
        if decision is None:
            broken.append(f"run {start.run}, chosen by Folio at step {start.step}, has none")
            continue
        held = (decision.proposal, decision.project, decision.reason, decision.lot)
        want = (start.proposal, start.project, start.reason, start.explored)
        if held != want:
            broken.append(f"the decision of run {start.run} holds {held}, the run was {want}")
        if decision.lot != (decision.reason == "lot"):
            broken.append(
                f"the decision of run {start.run} is {decision.reason} and lot={decision.lot}"
            )
        broken.extend(_knew_broken(trace, start, decision, proposals, goals))
        broken.extend(_records_broken(start, decision, ended))
        end = STOPPED if start.outcome == "held" else start.outcome
        if decision.outcome != end and not (decision.outcome == "" and start.step == last):
            broken.append(
                f"the decision of run {start.run} says it ended {decision.outcome!r}, "
                f"it ended {end!r}"
            )
        run = store.run(start.run)
        ended_ms = run.updated_ms if run is not None and decision.outcome else 0
        if decision.ended_ms != ended_ms:
            broken.append(
                f"the decision of run {start.run} says it ended at {decision.ended_ms}, "
                f"it ended at {ended_ms}"
            )
    broken.extend(f"run {run} has a decision but the world never started it" for run in by_run)
    return broken


def _knew_broken(
    trace: Trace,
    start: Start,
    decision: Decision,
    proposals: dict[str, Proposal],
    goals: dict[str, Goal],
) -> list[str]:
    """Where ``decision`` does not hold what Folio knew when it chose ``start``'s run."""
    knew = trace.knew.get(start.run)
    if knew is None:
        return [f"the world never read what Folio chose run {start.run} among"]
    broken: list[str] = []
    run = store_of(trace).run(start.run)
    began = run.started_ms if run is not None else 0
    if not trace.moments[start.step] < decision.at_ms < began:
        broken.append(
            f"the decision of run {start.run} was made at {decision.at_ms}, the step began "
            f"at {trace.moments[start.step]} and the run opened at {began}"
        )
    if decision.fields != knew.fields:
        broken.append(
            f"the decision of run {start.run} holds the fields {decision.fields}, "
            f"the choice gave {knew.fields}"
        )
    if decision.seeded != knew.opened:
        broken.append(
            f"the decision of run {start.run} says its lot was seeded {decision.seeded}, "
            f"{knew.opened} runs had opened"
        )
    offered = tuple((item.proposal, item.place) for item in decision.offered)
    if offered != knew.offered:
        broken.append(
            f"the decision of run {start.run} offers {offered}, Folio admitted {knew.offered}"
        )
    for item in decision.offered:
        was = proposals.get(item.proposal)
        stored = (item.project, item.source, item.kind, item.level, item.size, item.created_ms)
        if was is None or stored != (
            was.project,
            was.source,
            was.kind,
            was.level,
            was.size,
            was.created_ms,
        ):
            broken.append(f"the decision of run {start.run} holds proposal {stored}")
    held = {goal.id for goal in decision.open_goals()}
    if held != knew.goals:
        broken.append(
            f"the decision of run {start.run} holds the goals {sorted(held)}, the open ones "
            f"were {sorted(knew.goals)}"
        )
    for goal in decision.open_goals():
        was_goal = goals.get(goal.id)
        asked = (goal.project, goal.kind, goal.subject, goal.metric, goal.target, goal.span)
        if (
            goal.state != "open"
            or was_goal is None
            or (*asked, goal.unit)
            != (
                was_goal.project,
                was_goal.kind,
                was_goal.subject,
                was_goal.metric,
                was_goal.target,
                was_goal.span,
                was_goal.unit,
            )
        ):
            broken.append(f"the decision of run {start.run} holds the goal {asked} {goal.state}")
    return broken


def _records_broken(
    start: Start, decision: Decision, ended: dict[str, dict[tuple[str, str, int], list[Run]]]
) -> list[str]:
    """Where the record ``decision`` holds of a kind of work it offered is not the doc's
    record at the moment of the choice: the runs of it that had settled by then, counted
    per outcome, the newest :data:`.decisions.WINDOW` in order, and when the newest ended."""
    broken: list[str] = []
    for item in decision.offered:
        runs = [
            run
            for run in ended.get(item.project, {}).get((item.source, item.kind, item.level), [])
            if run.updated_ms < decision.at_ms
        ]
        outcomes = [_outcome(run) for run in runs]
        want = (
            {name: outcomes.count(name) for name in set(outcomes)},
            tuple(outcomes[:WINDOW]),
            runs[0].updated_ms if runs else 0,
        )
        if (item.counts, item.newest, item.last_ms) != want:
            broken.append(
                f"the decision of run {start.run} holds the record "
                f"{(item.counts, item.newest, item.last_ms)} of {item.proposal}, it was {want}"
            )
    return broken


def replay_reproduces(trace: Trace) -> list[str]:
    """Folio's own rule, given what each decision stored, makes the same choice every
    time: the proposal, the reason with its fields, and the lot, given the seed; without
    the seed, the proposal of every decision it did not draw by lot. The replay counts
    them so, Folio's part and the lot's apart."""
    log = log_of(trace)
    broken: list[str] = []
    for decision in log:
        again = rechoose(decision)
        made = (decision.proposal, decision.reason, decision.fields, decision.lot)
        if again is None or (again.proposal.id, again.reason, again.fields, again.explored) != made:
            redone = again and (again.proposal.id, again.reason, again.fields, again.explored)
            broken.append(f"replayed, decision {decision.n} is {redone}; it was {made}")
        if not decision.lot and current(replace(decision, seedless=True)) != decision.proposal:
            broken.append(f"replayed without its seed, decision {decision.n} picks another")
    counted = replay(current, log)
    lot = sum(1 for decision in log if decision.lot)
    rule = len(log) - lot
    if (counted["rule"]["decisions"], counted["rule"]["same"], counted["rule"]["agree"]) != (
        rule,
        rule,
        rule,
    ):
        broken.append(f"the replay counts {counted['rule']} for the rule, wanted all {rule}")
    if (counted["lot"]["decisions"], counted["lot"]["same"]) != (lot, lot):
        broken.append(f"the replay counts {counted['lot']} for the lot, wanted all {lot}")
    return broken

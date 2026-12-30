"""The rules of ``docs/folio.md``, written a second time, to check Folio against.

Each function here restates one documented rule from its sentence in the doc,
without calling the code that implements it. Where the code and its restatement
disagree, one of them is wrong; the scenarios and property tests say which
sentence of the doc was broken. The rules are written from the doc and kept
deliberately plain: an event list instead of a snapshot, a loop instead of a
sort, so that a slip in one is not repeated in the other.
"""

from __future__ import annotations

import statistics
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from dodaios.folio.store import Goal, Proposal, Run

# ------------------------------------------------------------------ the doc's numbers

#: "A source whose last 3 decided proposals were all declined or discarded is rested".
REST_AFTER: Final[int] = 3
#: "... for 14 days".
REST_MS: Final[int] = 14 * 86_400_000
#: "'Decided' means the proposal reached an end: merged, closed, rejected, failed,
#: declined or discarded."
DECIDED: Final[frozenset[str]] = frozenset(
    {"merged", "closed", "rejected", "failed", "declined", "discarded"}
)
UNWANTED: Final[frozenset[str]] = frozenset({"declined", "discarded"})
#: "The person's own ideas are never rested" (and team talk always waits anyway).
RESTED_SOURCES: Final[tuple[str, ...]] = ("issue", "scout", "signal", "idea")
#: "A cell is mastered while 4 of its last 5 settled runs were merged unchanged and the
#: newest of them was".
MASTERED_OF, MASTERED_CLEAN = 5, 4
#: "A kind of work whose newest 6 settled runs hold no clean merge rests ... for 14 days
#: from its newest settled run" (#2346).
CELL_REST_AFTER: Final[int] = 6
#: "Learning progress of a cell compares how many of its last 4 settled runs were merged
#: unchanged with the 4 before."
PROGRESS_SPAN: Final[int] = 4
#: "A project rises past a level once 3 of its last 5 settled runs at that level were
#: merged as built and at most 1 of them failed or was closed."
LEVEL_WINDOW, LEVEL_CLEAN, LEVEL_BAD, LEVEL_TOP = 5, 3, 1, 4
#: "at most 2 open per project".
MAX_OPEN_GOALS: Final[int] = 2
#: A run ends for good in one of these; ``stopped`` (held) is not an end.
RUN_ENDS: Final[frozenset[str]] = frozenset({"merged", "closed", "failed", "declined"})
#: "A declined run is not counted at all" (for the level).
LEVEL_COUNTED: Final[frozenset[str]] = frozenset({"merged", "closed", "failed"})

# ------------------------------------------------------------------ the lifecycle

#: Every change of state ``docs/folio.md`` allows, per table. ``""`` is "not there yet".
LIFECYCLE: Final[dict[str, dict[str, frozenset[str]]]] = {
    "proposals": {
        "": frozenset({"proposed", "queued"}),
        "proposed": frozenset({"queued", "running", "discarded"}),
        "queued": frozenset({"proposed", "running", "discarded"}),
        # A run that is held offers its proposal again (``queued`` when it was sealed).
        "running": frozenset(
            {"review", "merged", "failed", "declined", "closed", "proposed", "queued"}
        ),
        "review": frozenset({"running", "merged", "closed", "rejected", "failed"}),
    },
    "runs": {
        "": frozenset({"building"}),
        "building": frozenset({"review", "merged", "closed", "failed", "declined", "stopped"}),
        "review": frozenset({"building", "merged", "closed", "failed"}),
    },
    "goals": {
        "": frozenset({"open"}),
        "open": frozenset({"met", "met_at_a_cost", "missed", "given_up", "superseded"}),
    },
}


def illegal_moves(moves: Iterable[tuple[str, str, str, str]]) -> list[tuple[str, str, str, str]]:
    """The changes of state the lifecycle does not allow (an end state allows none)."""
    return [move for move in moves if move[3] not in LIFECYCLE[move[0]].get(move[2], frozenset())]


# ------------------------------------------------------------------ cells


def clean(run: Run) -> bool:
    """ "Merged unchanged": merged, and the person changed nothing before the merge."""
    return run.state == "merged" and not run.data.get("corrected")


def mastered(outcomes: Sequence[str]) -> bool:
    """``outcomes`` newest first, as the record keeps them."""
    last = list(outcomes)[:MASTERED_OF]
    if len(last) != MASTERED_OF or last[0] != "clean":
        return False
    return sum(1 for o in last if o == "clean") >= MASTERED_CLEAN


def losing(outcomes: Sequence[str]) -> bool:
    """ "Losing ground": not mastered now, but mastered just before one of its last 5 settled
    runs, that is with 1 to 5 of the newest left out (#2346)."""
    if mastered(outcomes):
        return False
    for left_out in range(1, MASTERED_OF + 1):
        if mastered(list(outcomes)[left_out:]):
            return True
    return False


def cell_resting(outcomes: Sequence[str], ends: Sequence[int], moment: int) -> bool:
    """Does a kind of work rest at ``moment``? ``outcomes`` and ``ends`` (when each settled
    run ended) newest first, as the record keeps them."""
    newest = list(outcomes)[:CELL_REST_AFTER]
    if len(newest) < CELL_REST_AFTER:
        return False
    for outcome in newest:
        if outcome == "clean":
            return False
    return moment < ends[0] + REST_MS


def progress(outcomes: Sequence[str]) -> str:
    """``better``, ``worse``, ``same``, or ``too_few`` with fewer than 8 settled runs."""
    if len(outcomes) < 2 * PROGRESS_SPAN:
        return "too_few"
    recent = sum(1 for o in outcomes[:PROGRESS_SPAN] if o == "clean")
    before = sum(1 for o in outcomes[PROGRESS_SPAN : 2 * PROGRESS_SPAN] if o == "clean")
    if recent > before:
        return "better"
    return "worse" if recent < before else "same"


def level(runs: Sequence[Run], levels: dict[str, int]) -> int:
    """The level, counted from the runs: ``levels`` maps a run's id to its proposal's level."""
    counted = sorted(
        (r for r in runs if r.state in LEVEL_COUNTED), key=lambda r: r.updated_ms, reverse=True
    )
    now = 1
    while now < LEVEL_TOP:
        at = [r for r in counted if levels.get(r.id, 1) == now][:LEVEL_WINDOW]
        good = sum(1 for r in at if clean(r))
        bad = sum(1 for r in at if r.state in ("closed", "failed"))
        if good < LEVEL_CLEAN or bad > LEVEL_BAD:
            break
        now += 1
    return now


# ------------------------------------------------------------------ rests


@dataclass(frozen=True, slots=True)
class RestSpan:
    source: str
    since_ms: int
    until_ms: int


def rest_spans(proposals: Iterable[Proposal]) -> list[RestSpan]:
    """Every rest the doc's rule begins, in the order of the decisions, with when it ends.

    Walked decision by decision: a decision that makes the last 3 decided all declined or
    discarded begins a rest of 14 days (never twice for the same three); a merge after a
    rest began ends it at once.
    """
    spans: list[RestSpan] = []
    for source in RESTED_SOURCES:
        decided = sorted(
            (p for p in proposals if p.source == source and p.state in DECIDED),
            key=lambda p: (p.updated_ms, p.id),
        )
        current: RestSpan | None = None
        began_with = ""
        for index, proposal in enumerate(decided):
            stamp = proposal.updated_ms
            if current is not None and proposal.state == "merged" and stamp > current.since_ms:
                if current.until_ms > stamp:
                    spans[-1] = RestSpan(source, current.since_ms, stamp)
                current, began_with = None, ""
            last = decided[max(0, index - REST_AFTER + 1) : index + 1]
            if len(last) < REST_AFTER or any(p.state not in UNWANTED for p in last):
                continue
            if began_with == proposal.id:
                continue
            if current is not None and current.until_ms > stamp:
                spans[-1] = RestSpan(source, current.since_ms, stamp)
            current, began_with = RestSpan(source, stamp, stamp + REST_MS), proposal.id
            spans.append(current)
    return spans


def resting_at(spans: Iterable[RestSpan], moment: int) -> set[str]:
    """The sources at rest at ``moment``."""
    return {span.source for span in spans if span.since_ms <= moment < span.until_ms}


def decided_by(proposals: Iterable[Proposal], moment: int) -> list[Proposal]:
    """The proposals that had reached their end by ``moment`` (an end is never left)."""
    return [p for p in proposals if p.state in DECIDED and p.updated_ms <= moment]


# ------------------------------------------------------------------ goals


def _median(values: list[int]) -> float:
    return float(statistics.median(values)) if values else 0.0


def goal_items(
    goal: Goal, runs: Sequence[Run], proposals: dict[str, Proposal]
) -> list[Run] | list[Proposal]:
    """What a goal of this kind counts, oldest end first."""
    if goal.kind == "source":
        return sorted(
            (p for p in proposals.values() if p.source == goal.subject and p.state in DECIDED),
            key=lambda p: (p.updated_ms, p.id),
        )
    if goal.kind == "level":
        wanted = int(goal.subject) if goal.subject.isdigit() else 1
        return sorted(
            (r for r in runs if r.state in LEVEL_COUNTED and _level_of(r, proposals) == wanted),
            key=lambda r: (r.updated_ms, r.id),
        )
    return sorted((r for r in runs if r.state in RUN_ENDS), key=lambda r: (r.updated_ms, r.id))


def _level_of(run: Run, proposals: dict[str, Proposal]) -> int:
    proposal = proposals.get(run.proposal)
    return proposal.level if proposal is not None else int(run.data.get("level") or 1)


def metric(name: str, items: Sequence[Any]) -> float:
    """A goal's metric over its window, from the table in ``docs/folio.md``."""
    if name == "clean_runs":
        return float(sum(1 for run in items if clean(run)))
    if name == "bad_proposals":
        return float(sum(1 for p in items if p.state in UNWANTED))
    if name == "started_proposals":
        return float(sum(1 for p in items if p.run))
    if name == "median_nudges":
        return _median([int(run.data.get("nudges") or 0) for run in items])
    raise ValueError(f"no such metric in the doc: {name}")


#: Which way each metric must go (the doc's "at least" / "at most").
AT_LEAST: Final[frozenset[str]] = frozenset({"clean_runs", "started_proposals"})


@dataclass(frozen=True, slots=True)
class Verdict:
    state: str
    value: float
    fell: tuple[str, ...]


def judge(goal: Goal, runs: Sequence[Run], proposals: dict[str, Proposal]) -> Verdict | None:
    """How a goal whose window is full must end, or ``None`` while it is not full."""
    window = [i for i in goal_items(goal, runs, proposals) if i.updated_ms > goal.after_ms]
    window = window[: goal.span]
    if len(window) < goal.span:
        return None
    value = metric(goal.metric, window)
    reached = value >= goal.target if goal.metric in AT_LEAST else value <= goal.target
    fell: list[str] = []
    for rail in goal.guardrails:
        baseline = rail.get("baseline") or {}
        if int(baseline.get("counted") or 0) < goal.span:
            continue  # "Otherwise it says too_few and does not count against the goal."
        now, before = metric(rail["metric"], window), float(baseline.get("value") or 0)
        worse = now < before if rail["metric"] in AT_LEAST else now > before
        if worse:
            fell.append(str(rail["metric"]))
    if not reached:
        return Verdict("missed", value, tuple(fell))
    return Verdict("met_at_a_cost" if fell else "met", value, tuple(fell))


#: "With fewer than 3 (``needed``) in the record, ``value`` is ``null``".
PREDICT_FROM: Final[int] = 3


def predicted(metric_name: str, span: int, value: float, counted: int) -> float | None:
    """A goal's prediction from what the record held so far: "the share in the record so far
    applied to the window and rounded to a whole run or proposal; for the median of
    follow-up orders, the median so far"."""
    if counted < PREDICT_FROM:
        return None
    if metric_name == "median_nudges":
        return value
    exact = span * value / counted
    whole = int(exact)
    return float(whole + 1 if exact - whole >= 0.5 else whole)


# ------------------------------------------------------------------ calibration (#2353)

#: Goals that do not count for calibration: nothing was measured to the end.
NOT_MEASURED: Final[frozenset[str]] = frozenset({"open", "given_up", "superseded"})
#: "Below eight settled goals of a kind: too few goals to say".
CALIBRATION_FROM: Final[int] = 8


def calibration(goals: Iterable[Goal]) -> dict[str, dict[str, Any]]:
    """Predicted against reached per kind, summed over goals that were measured to the end
    and had a prediction (#2353)."""
    out: dict[str, dict[str, Any]] = {}
    for goal in goals:
        if goal.state in NOT_MEASURED or goal.reason.get("cause") == "surroundings":
            continue
        said = goal.prediction.get("value")
        if said is None or not goal.result:
            continue
        row = out.setdefault(
            goal.kind, {"goals": 0, "predicted": 0.0, "reached": 0.0, "span": 0, "too_few": True}
        )
        row["goals"] += 1
        row["predicted"] += float(said)
        row["reached"] += float(goal.result.get("value") or 0)
        row["span"] += goal.span
    for row in out.values():
        row["too_few"] = row["goals"] < CALIBRATION_FROM
    return out


# ------------------------------------------------------------------ the judge's kept checks

#: "A check is archived by the failure that puts its failures 3 above its passes" (the
#: judge, ``checks.py``; "A check that keeps failing is archived" in ``docs/folio.md``).
ARCHIVE_AFTER_FAILS: Final[int] = 3


def check_applies(folder: str, changed: Iterable[str]) -> bool:
    """ "Every later change in that folder is judged with it": a kept check judges a change
    when its folder is empty (the whole project) or a changed file lies in it."""
    if not folder:
        return True
    for path in changed:
        if path.replace("\\", "/").startswith(folder):
            return True
    return False


def kept_checks_run(
    kept: Sequence[tuple[str, str]], changed: Sequence[str], ran: Sequence[tuple[str, str]]
) -> tuple[list[tuple[str, str]], str]:
    """The kept checks a judge ran on a change, as the doc's rule has them, and what broke it.

    ``kept``: ``(command, folder)`` of every check kept when the judge began, in the judge's
    order; ``ran``: every command the judge ran, in order, with its verdict. The rule: the
    kept checks of the change's folder run first, in that order, and the first that fails
    stops the judge. Returns the part of ``ran`` that were those checks, and ``""`` or one
    sentence on how ``ran`` broke the rule.
    """
    first: list[tuple[str, str]] = []
    for command, folder in kept:
        if not check_applies(folder, changed):
            continue
        at = len(first)
        if at >= len(ran) or ran[at][0] != command:
            seen = ran[at][0] if at < len(ran) else "nothing"
            return first, f"the kept check `{command}` should have run next, `{seen}` did"
        first.append(ran[at])
        if ran[at][1] == "failed":
            if len(ran) > len(first):
                return first, f"the judge went on after the kept check `{command}` failed"
            return first, ""
    return first, ""


@dataclass
class CheckCount:
    """A kept check as the doc's rule counts it: its passes, its failures, and whether the
    failures ever reached :data:`ARCHIVE_AFTER_FAILS` more than the passes."""

    passes: int = 0
    fails: int = 0
    archived: bool = False

    def judged(self, verdict: str) -> None:
        if verdict == "passed":
            self.passes += 1
            return
        self.fails += 1
        if self.fails - self.passes >= ARCHIVE_AFTER_FAILS:
            self.archived = True


#: "The coding agent's prompt names up to 5 of the project's active checks."
PROMPT_CHECKS: Final[int] = 5


def change_folder(changed: Iterable[str]) -> str:
    """ "The folder its change lived in": the deepest folder that holds every changed file,
    ending in ``/``; ``""`` when only the project's root holds them all."""
    common: list[str] | None = None
    for path in changed:
        parts = path.replace("\\", "/").split("/")[:-1]
        if common is None:
            common = parts
            continue
        same = 0
        while same < min(len(common), len(parts)) and common[same] == parts[same]:
            same += 1
        common = common[:same]
    return "/".join(common) + "/" if common else ""


@dataclass
class Noted:
    """One command a project's agents named, as the doc's rule keeps it."""

    command: str
    #: The folder it guards: its first change's while a candidate, the merged change's once
    #: it is active.
    folder: str
    #: When it was first stored, and when it last judged a change as a kept check (0: never),
    #: on the book's own clock.
    created: int
    used: int = 0
    #: ``candidate``, ``active`` or ``archived``.
    state: str = "candidate"
    count: CheckCount = field(default_factory=CheckCount)
    #: The run whose merge kept it, and the folder of the change it first passed.
    kept_by: str = ""
    first_folder: str = ""


class CheckBook:
    """The reusable checks of one project, replayed event by event from the doc's sentences:

    - "A ``CHECK:`` command that passed is stored as a candidate with the folder its change
      lived in; one that failed is not stored."
    - "When a change it passed is merged, the check becomes active, whichever run named it
      first, for the folder that merged change lived in. A check that is active keeps
      that folder."
    - "A merge keeps a check only when the commit it merged is the very commit the judge
      passed it on": a merge of a commit the person added keeps none.
    - "Every later change in that folder is judged with it first", in the order of
      :meth:`active`, and the first that fails stops the judge.
    - "The failure that puts its failures 3 above its passes archives it."
    - "The coding agent's prompt names up to 5 of the project's active checks: those that
      judged a change most recently first, then those that have not judged one yet, newest
      first."
    """

    def __init__(self) -> None:
        self.checks: dict[str, Noted] = {}
        self._clock = 0

    def _tick(self) -> int:
        self._clock += 1
        return self._clock

    def active(self) -> list[Noted]:
        """The active checks, the one that judged a change last first, then the newest."""
        found = [noted for noted in self.checks.values() if noted.state == "active"]
        ordered: list[Noted] = []
        for noted in found:
            at = 0
            while at < len(ordered) and (ordered[at].used, ordered[at].created) > (
                noted.used,
                noted.created,
            ):
                at += 1
            ordered.insert(at, noted)
        return ordered

    def prompt(self) -> list[str]:
        return [noted.command for noted in self.active()][:PROMPT_CHECKS]

    def judge(
        self, changed: Sequence[str], named: Sequence[str], ran: Sequence[tuple[str, str]]
    ) -> list[str]:
        """One change judged: count the kept checks that ran on it, store the named commands
        that passed; those commands (what a merge of this change keeps)."""
        kept = [(noted.command, noted.folder) for noted in self.active()]
        first, _wrong = kept_checks_run(kept, changed, ran)
        for command, verdict in first:
            noted = self.checks[command]
            noted.used = self._tick()
            noted.count.judged(verdict)
            if noted.count.archived:
                noted.state = "archived"
        passed: list[str] = []
        for command, verdict in ran[len(first) :]:
            if command not in named or verdict != "passed":
                continue
            passed.append(command)
            if command not in self.checks:
                folder = change_folder(changed)
                self.checks[command] = Noted(
                    command, folder, created=self._tick(), first_folder=folder
                )
        return passed

    def merge(
        self, run: str, passed: Sequence[str], changed: Sequence[str], *, as_judged: bool = True
    ) -> None:
        """The change of ``run``, which ``passed``, was merged; ``as_judged``: the commit the
        judge passed, not one the person added."""
        for command in passed if as_judged else ():
            noted = self.checks[command]
            if noted.state == "candidate":
                noted.state, noted.kept_by = "active", run
                noted.folder = change_folder(changed)


# ------------------------------------------------------------------ was it worth it (#2363)

_DAY_MS: Final[int] = 86_400_000
#: "Never more than one question in seven days."
WORTH_WEEK_MS: Final[int] = 7 * _DAY_MS
#: "Goals settled as met or met at a cost, and merged runs, of the last 14 days."
WORTH_PERIOD_MS: Final[int] = 14 * _DAY_MS
#: "'Not worth it' on a kind of goal twice in a row rests that kind ... for 28 days."
WORTH_REST_AFTER: Final[int] = 2
WORTH_REST_MS: Final[int] = 28 * _DAY_MS


def worth_topic(about: str, what: str) -> str:
    """What an answer is counted under: the kind of goal, or the run's cell."""
    return f"goal:{what}" if about == "goal" else f"cell:{what}"


def worth_tally(
    answers: Iterable[tuple[int, str, str, str, str]], before: int | None = None
) -> dict[tuple[str, str], tuple[int, int]]:
    """``(worth, not worth)`` per ``(project, topic)`` from what the person answered
    (before ``before``, when given). A question left unanswered is no answer at all."""
    counted: dict[tuple[str, str], tuple[int, int]] = {}
    for moment, project, _question, topic, said in answers:
        if not said or (before is not None and moment >= before):
            continue
        worth, not_worth = counted.get((project, topic), (0, 0))
        if said == "worth":
            worth += 1
        else:
            not_worth += 1
        counted[(project, topic)] = (worth, not_worth)
    return counted


def worth_rests(
    answers: Iterable[tuple[int, str, str, str, str]],
) -> dict[tuple[str, str], list[tuple[int, int]]]:
    """Per ``(project, kind of goal)``: every rest the rule begins, ``(since, until)``.

    Walked answer by answer, oldest first: an unanswered question is skipped (no answer
    neither rests nor breaks a run of answers); a "not worth it" that makes the run
    :data:`WORTH_REST_AFTER` or longer begins a rest of :data:`WORTH_REST_MS` (a rest still
    running ends there); a "worth it" ends a running rest at once and the run with it.
    """
    spans: dict[tuple[str, str], list[tuple[int, int]]] = {}
    in_a_row: dict[tuple[str, str], int] = {}
    for moment, project, _question, topic, said in sorted(answers):
        if not said or not topic.startswith("goal:"):
            continue
        key = (project, topic.removeprefix("goal:"))
        mine = spans.setdefault(key, [])
        if mine and mine[-1][1] > moment:
            mine[-1] = (mine[-1][0], moment)  # what follows replaces a running rest
        if said == "worth":
            in_a_row[key] = 0
            continue
        in_a_row[key] = in_a_row.get(key, 0) + 1
        if in_a_row[key] >= WORTH_REST_AFTER:
            mine.append((moment, moment + WORTH_REST_MS))
    return {key: found for key, found in spans.items() if found}


def worth_rank(counted: tuple[int, int]) -> tuple[int, int]:
    """The choice's order on a topic, smallest first: "the fewest answers so far; among
    those, the most evenly split"."""
    worth, not_worth = counted
    return (worth + not_worth, abs(worth - not_worth))

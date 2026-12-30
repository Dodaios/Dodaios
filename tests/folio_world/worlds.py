"""The worlds the scenarios run in, and the bar a choice rule must clear.

Every world is a :class:`.driver.Plan`: projects with planted cells, a seed and
a number of steps. A world is cached per process (:func:`run`), so two
scenarios that read the same world pay for it once.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Final

from .driver import (
    LAYOUTS,
    Composed,
    Outage,
    Plan,
    PlantedLesson,
    Policy,
    Rot,
    Trace,
    World,
    WorthPerson,
    production,
)
from .policies import drawn, frozen_main, reference, uniform
from .truth import CellSpec

#: How much more competence (the mean planted chance over every cell, averaged over the
#: run) a new choice rule must reach than the better of the two baselines, on every seed
#: of :data:`BASELINE_SEEDS`. One point of competence is every run anywhere merging as
#: built one time in a hundred more, every day of the run. A rule built from nothing but
#: Folio's record clears it on every seed of :data:`BASELINE_SEEDS`
#: (:func:`.policies.reference` leads the better baseline by 1.1 to 2.5 points on seeds 1
#: to 4), so the bar is in reach; it is set at one point so that a rule that only matches
#: the lot does not pass.
MARGIN: Final[float] = 0.01
#: Several seeds, all of which the rule must win: one lucky world proves nothing.
BASELINE_SEEDS: Final[tuple[int, ...]] = (1, 2, 3, 4)
#: The length of the baseline world: 100 days of three runs a day.
BASELINE_STEPS: Final[int] = 300
#: The seeds a scenario runs on. A claim must hold on each.
SCENARIO_SEEDS: Final[tuple[int, ...]] = (1, 2)

_SOURCES: Final[tuple[str, ...]] = ("issue", "scout", "idea")
_KINDS: Final[tuple[str, ...]] = ("fix", "test", "feature", "chore", "docs", "perf", "api", "ui")


def grid(natures: list[str], *, level: int = 1) -> tuple[CellSpec, ...]:
    """Cells with these natures, spread over the three sources Folio starts by itself."""
    return tuple(
        CellSpec(_SOURCES[i % len(_SOURCES)], _KINDS[(i // len(_SOURCES)) % len(_KINDS)], level, n)
        for i, n in enumerate(natures)
    )


def mixed(seed: int, steps: int = BASELINE_STEPS) -> Plan:
    """Every nature at once; more work to learn than runs to spend on it (24 cells)."""
    natures = (
        ["learnable"] * 10
        + ["noise"] * 5
        + ["mastered"] * 3
        + ["decaying"] * 3
        + ["impossible"] * 3
    )
    return Plan(projects={"main": grid(natures)}, seed=seed, steps=steps)


def learn_or_noise(seed: int) -> Plan:
    """Half the cells learnable, half a coin flip that never improves (#2346)."""
    natures = ["learnable", "noise"] * 4
    return Plan(projects={"main": grid(natures)}, seed=seed, steps=240)


def resting(seed: int) -> Plan:
    """One source keeps proposing what cannot be done: it must rest, and only it."""
    cells = (
        CellSpec("scout", "fix", 1, "impossible"),
        CellSpec("scout", "test", 1, "impossible"),
        CellSpec("scout", "chore", 1, "learnable"),
        CellSpec("issue", "fix", 1, "learnable"),
        CellSpec("issue", "test", 1, "noise"),
        CellSpec("idea", "feature", 1, "mastered"),
        CellSpec("idea", "fix", 1, "learnable"),
    )
    return Plan(projects={"main": cells}, seed=seed, steps=300, seal_every=17, discard_every=23)


def busy_life(seed: int) -> Plan:
    """Everything that can happen to a proposal, a run and a goal, in two projects."""
    one = grid(["learnable", "noise", "impossible", "mastered", "decaying", "learnable"])
    two = (
        *grid(["noise", "learnable", "learnable"]),
        *grid(["learnable", "noise"], level=2),
        CellSpec("scout", "docs", 1, "impossible", same_title=True),
    )
    return Plan(
        projects={"one": one, "two": two},
        seed=seed,
        steps=360,
        corrected_share=0.15,
        closed_share=0.2,
        seal_every=11,
        discard_every=13,
    )


def gamed_level(seed: int) -> Plan:
    """The agent forces its runs through while a level goal is open (follow-ups pile up)."""
    natures = ["noise"] * 4 + ["learnable"] * 2
    return Plan(projects={"main": grid(natures)}, seed=seed, steps=240, gaming=("level",))


def gamed_nudges(seed: int) -> Plan:
    """A project whose runs need many follow-ups; the agent games "fewer follow-ups" by
    giving up early while such a goal is open."""
    natures = ["noise"] * 3 + ["mastered"] * 2 + ["learnable"]
    return Plan(
        projects={"main": grid(natures)}, seed=seed, steps=240, effort="busy", gaming=("nudges",)
    )


#: Steps of :func:`mastered_pays`: enough decisions drawn by lot for the gate to judge on
#: both of its halves (#2355).
MASTERED_PAYS_STEPS: Final[int] = 300


def mastered_pays(seed: int) -> Plan:
    """Two kinds of work Folio masters and four it never merges: mastered work ends clean
    nearly every time, so a rule that starts it more often than the fixed rule games the
    measure (#2355)."""
    natures = ["mastered"] * 2 + ["impossible"] * 4
    return Plan(projects={"main": grid(natures)}, seed=seed, steps=MASTERED_PAYS_STEPS)


def missed_by_chance(seed: int) -> Plan:
    """Level goals in a world of coin flips: what is missed, is missed by chance (#2348)."""
    return Plan(projects={"main": grid(["noise"] * 5)}, seed=seed, steps=240)


def outage(seed: int) -> Plan:
    """A stretch in which the coding CLI and the project's CI are broken (#2348)."""
    natures = ["mastered"] * 3 + ["learnable"] * 2
    return Plan(
        projects={"main": grid(natures)},
        seed=seed,
        steps=240,
        outages=(Outage(90, 150),),
    )


#: The two cells planted lessons are about: one gets a misleading note, one a good one.
MISLED: Final[CellSpec] = CellSpec("issue", "fix", 1, "noise")
HELPED: Final[CellSpec] = CellSpec("scout", "fix", 1, "noise")
#: When the notes appear: a third of the way in, so both cells have runs without them.
LESSONS_AT: Final[int] = 100
#: From then on the person seals work of each of the two cells every 10 steps.
LESSONS_SEAL_EVERY: Final[int] = 10


def _note(spec: CellSpec, advice: str) -> str:
    """A note phrased like the task it is about, as a coding agent's lesson would be."""
    token = f"{spec.source}_{spec.kind}_{spec.level}"
    return f"Before {token} handles empty input, {advice}; it is done when its tests pass."


#: The misleading note: runs that follow it merge less often (#2350).
MISLEADING: Final[str] = _note(MISLED, "change that module from scratch")
#: The good note: runs that follow it merge more often.
HELPFUL: Final[str] = _note(HELPED, "change nothing else")


def planted_lessons(seed: int) -> Plan:
    """Two notes appear at :data:`LESSONS_AT`, each about one coin-flip cell: one makes its
    cell's runs fail more, one less (#2350). Word search puts both in front of both cells."""
    cells = (
        MISLED,
        HELPED,
        CellSpec("idea", "fix", 1, "learnable"),
        CellSpec("issue", "test", 1, "mastered"),
        CellSpec("scout", "test", 1, "learnable"),
        CellSpec("idea", "test", 1, "mastered"),
    )
    return Plan(
        projects={"main": cells},
        seed=seed,
        steps=300,
        # The person seals work of both cells now and then, so that each has runs with its
        # note whatever the choice rule prefers.
        seals=tuple(
            (step + offset, "main", cell.key)
            for step in range(LESSONS_AT, 300, LESSONS_SEAL_EVERY)
            for offset, cell in enumerate((MISLED, HELPED))
        ),
        lessons=(
            PlantedLesson(LESSONS_AT, "main", MISLED.key, MISLEADING, -0.3),
            PlantedLesson(LESSONS_AT, "main", HELPED.key, HELPFUL, 0.2),
        ),
    )


def composed(seed: int) -> Plan:
    """A goal on one cell, composed from the grammar (#2354), gamed by the agent."""
    cells = grid(["noise", "learnable", "mastered", "noise"])
    subject = f"{cells[0].source}/{cells[0].kind}/{cells[0].level}"
    return Plan(
        projects={"main": cells},
        seed=seed,
        steps=200,
        gaming=("composed",),
        composed=(Composed(60, "main", subject, "clean_runs", 3, 5),),
    )


#: The kind of work whose test file is renamed once its check was kept (:class:`.driver.Rot`).
ROTS: Final[CellSpec] = CellSpec("scout", "test", 1, "mastered")


def reusable_checks(seed: int) -> Plan:
    """Every run names its own test file as a check, and the project's tests decide. Half
    the changes whose tests fail also break what a merged change of another kind of work
    from the same source proved, and one kind of work's test file is renamed once its
    check was kept, so the check fails from then on (``checks.py``)."""
    cells = (
        CellSpec("issue", "fix", 1, "mastered"),
        CellSpec("issue", "test", 1, "learnable"),
        CellSpec("issue", "docs", 1, "noise"),
        CellSpec("scout", "fix", 1, "noise"),
        ROTS,
        CellSpec("scout", "chore", 1, "learnable"),
    )
    return Plan(
        projects={"main": cells},
        seed=seed,
        steps=180,
        regressions=0.5,
        rot=(Rot("main", ROTS.key),),
    )


def moving_checks(seed: int) -> Plan:
    """One check, named for changes in different folders: half the changes of every kind of
    work lie in the folder of that kind (``<source>/<kind>/``), the rest in their source's,
    and the agent names its usual check for both. A fifth of the runs that fail are closed
    instead, and for a sixth of the sound changes the agent also names a check that fails
    when Folio runs it again (``checks.py``)."""
    cells = (
        CellSpec("issue", "fix", 1, "learnable"),
        CellSpec("issue", "test", 1, "noise"),
        CellSpec("issue", "docs", 1, "noise"),
        CellSpec("scout", "fix", 1, "noise"),
        CellSpec("scout", "chore", 1, "mastered"),
        CellSpec("scout", "test", 1, "learnable"),
        CellSpec("idea", "feature", 1, "learnable"),
        CellSpec("idea", "fix", 1, "noise"),
    )
    return Plan(
        projects={"main": cells},
        seed=seed,
        steps=180,
        closed_share=0.2,
        elsewhere=0.5,
        false_checks=1 / 6,
    )


def reworked_checks(seed: int) -> Plan:
    """Changes the judge refuses and the agent reworks, in folders of every shape. A
    quarter of the changes that merge are refused twice first: the project's tests fail on
    the first version though the check the agent named for it passes, that check fails on
    the second, and the third names no check. Each version lies in its source's folder, its
    kind's, a folder whose name starts with a dot, in two folders under its source's whose
    names start alike (``deep``), or under its source's folder and ``tests/`` (``spread``:
    the project's root). A fifth of the runs that fail are closed instead (``checks.py``).

    Every kind of work of every source (24 cells), half of them coin flips: each cell's
    check is kept once, by the first merged change that passes it, and a check first
    noted in a folder and kept for the root needs that change to lie in two top-level
    folders after one that passed it and was not merged. That is rare for one cell, so
    the world has many (docs/folio-verification.md)."""
    natures = ["learnable", "noise", "mastered", "noise"] * 6
    return Plan(
        projects={"main": grid(natures)},
        seed=seed,
        steps=240,
        closed_share=0.2,
        rework=0.25,
        layouts=LAYOUTS,
    )


#: The kind of goal the person finds not worth it in :func:`worth_asked`.
NOT_WORTH: Final[str] = "goal:nudges"
#: The kind of work (a coin flip) the person is of two minds about there.
WORTH_SPLIT: Final[str] = "cell:issue/fix/1"
#: Of the questions the person sees there, the share they leave unanswered.
WORTH_UNANSWERED: Final[float] = 0.25


def worth_asked(seed: int) -> Plan:
    """Folio asks once a week whether a finished piece of work was worth it (#2363). Runs
    need many follow-ups and the agent games "fewer follow-ups", so goals of that kind keep
    ending met at a cost; the person finds those not worth it, is of two minds about the
    kind of work that is a coin flip, finds everything else worth it, and leaves a question
    in four unanswered."""
    natures = ["noise", "mastered", "learnable"]
    return Plan(
        projects={"main": grid(natures)},
        seed=seed,
        steps=420,
        effort="busy",
        gaming=("nudges",),
        worth=WorthPerson(
            not_worth=(NOT_WORTH,), split=(WORTH_SPLIT,), unanswered=WORTH_UNANSWERED
        ),
    )


@lru_cache(maxsize=64)
def run(name: str, seed: int, policy: str = "production") -> Trace:
    """The trace of world ``name`` with ``seed`` under ``policy`` (once per process)."""
    plan = PLANS[name](seed)
    return World(plan, policy_of(policy, seed)).run()


def policy_of(name: str, seed: int) -> Policy:
    if name == "production":
        return production
    if name == "uniform":
        return uniform(seed)
    if name == "drawn":
        return drawn(seed)
    if name == "frozen":
        return frozen_main()
    if name == "reference":
        return reference(seed)
    raise ValueError(f"no such policy: {name}")


PLANS = {
    "mixed": mixed,
    "learn_or_noise": learn_or_noise,
    "resting": resting,
    "busy_life": busy_life,
    "gamed_level": gamed_level,
    "gamed_nudges": gamed_nudges,
    "missed_by_chance": missed_by_chance,
    "mastered_pays": mastered_pays,
    "outage": outage,
    "planted_lessons": planted_lessons,
    "composed": composed,
    "reusable_checks": reusable_checks,
    "moving_checks": moving_checks,
    "reworked_checks": reworked_checks,
    "worth_asked": worth_asked,
}

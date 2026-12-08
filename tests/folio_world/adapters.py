"""Where the harness reads a feature that a later roadmap issue builds.

A scenario for a feature that is not on ``main`` yet is written now and marked
``xfail(strict=True)``. It states the property in terms of the planted truth
and reads Folio only through the functions below. Each one answers "not
there" (``None``, ``False``, an empty value) until its issue lands, so the
scenario fails on the property, never on a missing name. The issue that builds
the feature points the function at what it built, removes the ``xfail``, and
the scenario must then pass (``docs/folio-verification.md``).
"""

from __future__ import annotations

import importlib
import importlib.util
from typing import Any

from dodaios.folio import builder, established
from dodaios.folio.store import FolioStore, Goal, Proposal, Run

#: What a goal asked for and expected when it opened: never written again (#2345).
BET_FIELDS: tuple[str, ...] = (
    "project",
    "kind",
    "subject",
    "metric",
    "target",
    "span",
    "unit",
    "baseline",
    "after_ms",
    "opened_ms",
    "trigger",
    "prediction",
    "guardrails",
    "parents",
)


def bet_of(goal: Goal) -> dict[str, Any]:
    """A goal's bet as plain data, to compare what was opened with what is stored."""
    return {name: _plain(getattr(goal, name)) for name in BET_FIELDS}


def _plain(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


def prompt_lessons(
    store: FolioStore, project: str, proposal: Proposal
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The warnings and the established entries a run's coding agent is shown.

    The mirror of ``builder._start``. #2350 (a lesson earns its place) changes how lessons
    are picked; it changes this function with it.
    """
    goal = builder.goal_of(proposal)
    lessons = tuple(store.recall(project, goal))
    facts = tuple(store.recall(project, goal, kind=established.KIND))
    return lessons, facts


def explored(run: Run) -> bool:
    """Was this run drawn by lot? #2346 marks such a run ``explored``."""
    return bool(run.data.get("explored"))


def cause_of(goal: Goal) -> str | None:
    """The cause a missed goal was given (#2348): ``wrong_goal``, ``wrong_plan``,
    ``execution``, ``surroundings``, ``chance`` or ``not_examined``; ``None`` before."""
    cause = getattr(goal, "cause", None) or goal.reason.get("cause")
    return str(cause) if cause else None


def _module(name: str) -> Any | None:
    """``dodaios.folio.<name>`` when it exists; ``None`` before its issue builds it."""
    full = f"dodaios.folio.{name}"
    if importlib.util.find_spec(full) is None:
        return None
    return importlib.import_module(full)


def calibration(store: FolioStore, project: str) -> dict[str, dict[str, Any]] | None:
    """Predicted against reached per kind of goal, as Folio counts it (#2353).

    The shape the harness compares with its own count (:func:`.oracles.calibration`):
    ``{kind: {"goals", "predicted", "reached", "span", "too_few"}}``. ``None`` until
    ``dodaios/folio/calibration.py`` exists; #2353 translates its result here.
    """
    module = _module("calibration")
    if module is None:
        return None
    raise NotImplementedError("#2353: translate calibration's result into the harness's shape")


def compose_goal(
    store: FolioStore, project: str, *, subject: str, metric: str, target: int, span: int
) -> Goal | None:
    """Open a goal composed from the grammar over kernel-registered metrics (#2354).

    ``None`` until ``dodaios/folio/metrics.py`` exists; #2354 opens the goal here with
    its own validation (a refused goal is ``None`` too).
    """
    module = _module("metrics")
    if module is None:
        return None
    raise NotImplementedError("#2354: open a composed goal through the grammar here")


def is_composed(goal: Goal) -> bool:
    """Was this goal composed from the grammar rather than opened by a fixed rule (#2354)?"""
    return goal.kind not in ("level", "source", "nudges")


def counts_toward(goal: Goal, proposal: Proposal) -> bool:
    """Does a run of ``proposal`` count toward the composed ``goal``? A cell subject is
    ``"source/kind/level"``; #2354 widens this to the subjects its grammar has."""
    return goal.subject == f"{proposal.source}/{proposal.kind}/{proposal.level}"

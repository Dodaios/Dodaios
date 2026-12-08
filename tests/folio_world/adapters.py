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

    ``subject`` is a cell, ``"source/kind/level"``: the sentence a model would have
    written, offered the way Folio offers one (``goals.offer``), with Folio's own checks.
    A refused goal is ``None``, and so is one that waits for the person's seal (mode 1).
    """
    module = _module("metrics")
    if module is None:
        return None
    from dodaios.folio import goals, record
    from dodaios.folio import store as folio_store

    registered = module.get(metric)
    said = goals.Sentence(
        "cell", subject, metric, registered.way if registered is not None else "", target, span
    )
    runs = store.runs(project=project, limit=record.RUNS_READ)
    proposals = store.proposals(project=project, limit=record.PROPOSALS_READ)
    held = store.project(project)
    mode = held.mode if held is not None else 1
    result = goals.offer(store, project, said, runs, proposals, folio_store.now_ms(), mode=mode)
    if result["state"] != "open":
        return None
    return next(g for g in store.goals(project, states=("open",)) if g.id == result["goal"])


def is_composed(goal: Goal) -> bool:
    """Was this goal composed from the grammar rather than opened by a fixed rule (#2354)?"""
    return goal.kind not in ("level", "source", "nudges")


def composed_subject(goal: Goal) -> tuple[str, str]:
    """A composed goal's subject as ``docs/folio.md`` stores it: ``"<subject>:<which>"``."""
    head, _sep, tail = goal.subject.partition(":")
    return head, tail


def counts_toward(goal: Goal, proposal: Proposal) -> bool:
    """Does a run of ``proposal`` count toward the composed ``goal``? Read from the stored
    subject (``cell:source/kind/level``, ``source:<name>``, ``project:`` or
    ``project:<level>``). A folder subject depends on the files a run changes, which a
    proposal does not say: never here."""
    subject, which = composed_subject(goal)
    if subject == "cell":
        return which == f"{proposal.source}/{proposal.kind}/{proposal.level}"
    if subject == "source":
        return which == proposal.source
    if subject == "project":
        return not which or which == str(proposal.level)
    return False

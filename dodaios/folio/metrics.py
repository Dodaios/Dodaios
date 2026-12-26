"""The yardstick: every metric a Folio goal can be measured with.

This file is kernel code (``EVIDENCE_PATHS`` in ``dodaios/self_change/surfaces.py``):
no learner, no self-change and nothing Folio composes can edit it. A goal only
names a metric from :data:`REGISTRY`; how the metric is counted is fixed here,
and nothing here reads another Folio module, so no change elsewhere moves it.
A new metric is a code change by a person.

Each metric has

* a ``name``, the word a goal stores;
* a ``unit``: what it counts over, ``runs`` (runs that came to an end) or
  ``proposals`` (proposals that were decided);
* a ``way``: ``at_least`` (more is better) or ``at_most`` (less is better);
* a ``shape``: ``count`` (how many of the window, a whole number) or ``median``
  (the middle value of the window);
* the ``guards`` it implies: the metrics that must not get worse while a goal
  on it is open, each of the same unit;
* ``read``: the function that counts it over a list of runs or proposals from
  ``folio.db``, and nothing else. It reads no setting, no clock and no model.

They are the counts the record already keeps: clean merges, corrected merges,
follow-up orders, declined runs, failing checks on the pull request, time to
settle, and of proposals the declined or discarded, the discarded and the
started ones.
"""

from __future__ import annotations

import statistics
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
    from .store import Proposal, Run

#: What a metric counts over.
UNITS: Final[tuple[str, ...]] = ("runs", "proposals")
#: Which way a metric must go.
WAYS: Final[tuple[str, ...]] = ("at_least", "at_most")
#: ``count``: how many of the window; ``median``: the middle value of the window.
SHAPES: Final[tuple[str, ...]] = ("count", "median")
#: A proposal ends unwanted when the coding agent declined it or the person discarded it.
_UNWANTED: Final[frozenset[str]] = frozenset({"declined", "discarded"})
_HOUR_MS: Final[int] = 3_600_000


@dataclass(frozen=True, slots=True)
class Metric:
    name: str
    unit: str
    way: str
    shape: str
    guards: tuple[str, ...]
    read: Callable[[Sequence[Any]], float]


def _median(values: list[int]) -> float:
    return float(statistics.median(values)) if values else 0.0


def _clean(items: Sequence[Run]) -> float:
    """Runs merged as built: the person changed nothing before the merge."""
    return sum(1 for run in items if run.state == "merged" and not run.data.get("corrected"))


def _corrected(items: Sequence[Run]) -> float:
    """Runs merged after the person changed them first."""
    return sum(1 for run in items if run.state == "merged" and run.data.get("corrected"))


def _nudges(items: Sequence[Run]) -> float:
    """The median number of follow-up orders a run needed."""
    return _median([int(run.data.get("nudges") or 0) for run in items])


def _declined(items: Sequence[Run]) -> float:
    """Runs whose coding agent changed nothing and said why."""
    return sum(1 for run in items if run.state == "declined")


def _failing_checks(items: Sequence[Run]) -> float:
    """Runs whose pull request had a failing check that went back to the coding agent."""
    return sum(1 for run in items if int(run.data.get("ci_fixes") or 0) > 0)


def _settle_hours(items: Sequence[Run]) -> float:
    """The median number of whole hours from a run's start to its end."""
    return _median([max(0, run.updated_ms - run.started_ms) // _HOUR_MS for run in items])


def _bad(items: Sequence[Proposal]) -> float:
    """Proposals the coding agent declined or the person discarded."""
    return sum(1 for proposal in items if proposal.state in _UNWANTED)


def _discarded(items: Sequence[Proposal]) -> float:
    """Proposals the person discarded."""
    return sum(1 for proposal in items if proposal.state == "discarded")


def _started(items: Sequence[Proposal]) -> float:
    """Proposals that became a run."""
    return sum(1 for proposal in items if proposal.run)


#: Every metric a goal or a guardrail can name. The first four are the ones the three fixed
#: goals have always used; their names and counts are unchanged.
REGISTRY: Final[dict[str, Metric]] = {
    metric.name: metric
    for metric in (
        Metric("clean_runs", "runs", "at_least", "count", ("median_nudges",), _clean),
        Metric("started_proposals", "proposals", "at_least", "count", ("bad_proposals",), _started),
        Metric("bad_proposals", "proposals", "at_most", "count", ("started_proposals",), _bad),
        Metric("median_nudges", "runs", "at_most", "median", ("clean_runs",), _nudges),
        Metric("corrected_runs", "runs", "at_most", "count", ("clean_runs",), _corrected),
        Metric("declined_runs", "runs", "at_most", "count", ("clean_runs",), _declined),
        Metric("failing_check_runs", "runs", "at_most", "count", ("clean_runs",), _failing_checks),
        Metric("median_settle_hours", "runs", "at_most", "median", ("clean_runs",), _settle_hours),
        Metric(
            "discarded_proposals",
            "proposals",
            "at_most",
            "count",
            ("started_proposals",),
            _discarded,
        ),
    )
}


def get(name: str) -> Metric | None:
    """The registered metric of this name; ``None`` for a name the registry does not hold."""
    return REGISTRY.get(name)


def read(name: str, items: Sequence[Any]) -> float:
    """One metric over these runs or proposals. The only place a metric is counted."""
    metric = REGISTRY.get(name)
    if metric is None:
        raise KeyError(f"not a registered metric: {name!r}")
    return metric.read(items)


def at_least(name: str) -> bool:
    """True when more is better for this metric."""
    metric = REGISTRY.get(name)
    return metric is not None and metric.way == "at_least"


def describe() -> list[dict[str, Any]]:
    """The registry as data: what the model that composes goals is shown."""
    return [
        {
            "metric": metric.name,
            "unit": metric.unit,
            "direction": metric.way,
            "shape": metric.shape,
            "guardrails": list(metric.guards),
        }
        for metric in REGISTRY.values()
    ]

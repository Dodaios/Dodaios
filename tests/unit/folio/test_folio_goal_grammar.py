"""Goals composed from a grammar over the kernel's metric registry (#2354).

A goal is a sentence ``<subject, metric, direction, target, window, guardrails>``.
The three fixed kinds are three such sentences; a composed goal is any other one a
model may write, and Python checks each before it counts. What a goal is measured
with lives in ``dodaios/folio/metrics.py``, kernel code no learner can change.
"""

from __future__ import annotations

import importlib.util
import json
import sys
import threading
import time
import types
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.brain.background_policy import BackgroundDeferred
from dodaios.folio import capacity, goals, metrics, record
from dodaios.folio.store import FolioStore, Goal, Project, Proposal, Run, now_ms
from dodaios.self_change import surfaces
from dodaios.ui.web.folio_routes import router

from .test_folio_learning import ended, history, proposal
from .test_folio_runs import ready
from .world import World, make_world

#: Cell A, ``scout/fix/1``: ten runs, the last five (newest first) f f c f c: 2 of 5 clean.
CELL_A = "scout/fix/1"
#: Cell B, ``issue/test/1``: five clean runs.
CELL_B = "issue/test/1"
NOW = 1_000


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    return make_world(tmp_path, monkeypatch)


def _record() -> tuple[list[Run], list[Proposal]]:
    """Fifteen runs over two cells, and their two proposals, both merged."""
    runs = history("pa", "cxcffcfcff", start=1) + history("pb", "ccccc", start=20)
    proposals = [
        proposal("pa", source="scout", kind="fix", state="merged", at=10, run="pa-10"),
        proposal("pb", source="issue", kind="test", state="merged", at=24, run="pb-24"),
    ]
    return runs, proposals


def _said(subject: str = "cell", of: str = CELL_A, metric: str = "clean_runs", **kw: Any):
    found = metrics.get(metric)
    fields: dict[str, Any] = {
        "direction": found.way if found is not None else "at_least",
        "target": 3,
        "span": 5,
        "guardrails": (),
    }
    fields.update(kw)
    return goals.Sentence(subject, of, metric, **fields)


def _offer(store: FolioStore, said: goals.Sentence, *, mode: int = 2, now: int = NOW) -> dict:
    runs, proposals = _record()
    return goals.offer(store, "k", said, runs, proposals, now, mode=mode)


def _code(result: dict[str, Any]) -> str:
    assert result["state"] == "refused", result
    return str(result["reason"]["code"])


def _open(store: FolioStore) -> list[Goal]:
    return store.goals("k", states=("open",))


# ------------------------------------------------------------------ the registry


def test_the_registry_holds_the_metrics_the_record_counts() -> None:
    assert set(metrics.REGISTRY) == {
        "clean_runs",
        "corrected_runs",
        "median_nudges",
        "declined_runs",
        "failing_check_runs",
        "median_settle_hours",
        "bad_proposals",
        "discarded_proposals",
        "started_proposals",
    }
    for name, metric in metrics.REGISTRY.items():
        assert metric.name == name
        assert metric.unit in metrics.UNITS and metric.way in metrics.WAYS
        assert metric.shape in metrics.SHAPES and metric.guards
        for guard in metric.guards:
            assert guard != name and metrics.REGISTRY[guard].unit == metric.unit, (name, guard)
    # The fixed goals keep the metrics, ways and guardrails they always had.
    assert goals.METRICS == {name: m.way for name, m in metrics.REGISTRY.items()}
    assert {k: goals.METRICS[k] for k in ("clean_runs", "started_proposals")} == {
        "clean_runs": "at_least",
        "started_proposals": "at_least",
    }
    assert goals.GUARDS == {
        "level": "median_nudges",
        "source": "started_proposals",
        "nudges": "clean_runs",
    }


def test_each_metric_counts_what_its_name_says() -> None:
    hour = 3_600_000
    runs = [
        Run("a", "p", "k", state="merged", data={"nudges": 1}, started_ms=0, updated_ms=2 * hour),
        Run("b", "p", "k", state="merged", data={"corrected": True, "nudges": 3}, updated_ms=hour),
        Run("c", "p", "k", state="declined", data={"ci_fixes": 0}, updated_ms=5 * hour),
        Run("d", "p", "k", state="failed", data={"ci_fixes": 2, "nudges": 4}, updated_ms=hour // 2),
    ]
    assert metrics.read("clean_runs", runs) == 1
    assert metrics.read("corrected_runs", runs) == 1
    assert metrics.read("declined_runs", runs) == 1
    assert metrics.read("failing_check_runs", runs) == 1
    assert metrics.read("median_nudges", runs) == 2.0  # 0, 1, 3, 4
    assert metrics.read("median_settle_hours", runs) == 1.5  # 0, 1, 2, 5 whole hours
    decided = [
        proposal("1", state="declined", run="r1"),
        proposal("2", state="discarded"),
        proposal("3", state="merged", run="r3"),
    ]
    assert metrics.read("bad_proposals", decided) == 2
    assert metrics.read("discarded_proposals", decided) == 1
    assert metrics.read("started_proposals", decided) == 2
    with pytest.raises(KeyError):
        metrics.read("happiness", runs)


def test_the_registry_is_kernel_code_no_learner_can_change() -> None:
    """The registry path is refused by the self-change registry: Folio composes goals,
    never its yardstick."""
    assert surfaces.is_kernel_path("dodaios/folio/metrics.py")
    assert surfaces.is_kernel_path("./dodaios/folio/metrics.py")
    assert surfaces.is_kernel_path("dodaios\\folio\\metrics.py")
    reasons = surfaces.core_reasons(
        surfaces.Surface.CODE, "dodaios/folio/goals.py", "x", ("dodaios/folio/metrics.py",)
    )
    assert reasons == ["it edits protected code (dodaios/folio/metrics.py)"]
    # The rest of Folio stays ordinary code a person's coding agent works on.
    assert not surfaces.is_kernel_path("dodaios/folio/goals.py")


_CATALOGS = Path(goals.__file__).parents[1] / "ui/web/frontend/src/i18n/locales/folio"


def _folio_words(lang: str) -> dict[str, Any]:
    """The ``folio`` section of one locale catalog: data the page reads, not source text."""
    data: dict[str, Any] = json.loads((_CATALOGS / f"{lang}.json").read_text(encoding="utf-8"))
    return data["folio"]


def test_the_page_has_words_for_every_metric_and_every_refusal() -> None:
    """A metric added to the registry, or a reason a composed goal is refused, without its
    words in every language fails here, not in front of a person. The page says a median as
    a median by its name, so every median is named ``median_*``."""
    codes = {
        "full",
        "subject_unknown",
        "metric_unregistered",
        "unit",
        "direction",
        "guardrail_unregistered",
        "window",
        "too_few",
        "already_met",
        "out_of_reach",
        "duplicate",
        "not_waiting",
    }
    for lang in ("en", "de", "es", "pt", "zh"):
        folio = _folio_words(lang)
        assert set(folio["metric"]) == set(metrics.REGISTRY), lang
        assert set(folio["goals"]["refused"]) == codes, lang
    for name, metric in metrics.REGISTRY.items():
        assert (metric.shape == "median") == name.startswith("median_"), name


def test_the_metric_counting_reads_no_other_folio_module(monkeypatch: pytest.MonkeyPatch) -> None:
    """Nothing outside the kernel file can move how a metric is counted: loaded on its own,
    outside its package, so a relative import would fail, the registry still counts."""
    spec = importlib.util.spec_from_file_location("isolated_folio_metrics", metrics.__file__)
    assert spec is not None and spec.loader is not None
    alone = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, alone)
    spec.loader.exec_module(alone)
    borrowed = [
        name
        for name, value in vars(alone).items()
        if isinstance(value, types.ModuleType) and value.__name__.startswith("dodaios")
    ]
    assert borrowed == []
    assert set(alone.REGISTRY) == set(metrics.REGISTRY)
    assert alone.read("clean_runs", []) == metrics.read("clean_runs", [])


# ------------------------------------------------------------------ the grammar


def test_the_three_fixed_goals_are_sentences_of_the_grammar(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    runs = history("p", "cxxxx", start=1)
    runs += [ended(f"n{i}", "p", "merged", 10 + i, nudges=4) for i in range(5)]
    decided = [
        proposal("p", state="merged", at=1, run="p-1"),
        proposal("s1", source="issue", state="declined", at=2),
        proposal("s2", source="issue", state="discarded", at=3),
    ]
    goals.review(store, "k", runs, decided, NOW)
    found = {goal.kind: goals.sentence_of(goal) for goal in store.goals("k")}
    # Six clean runs at level 1 reached level 2: the level goal is the project at level 2.
    assert found["level"] == goals.Sentence(
        "project", "2", "clean_runs", "at_least", 3, 5, ("median_nudges",)
    )
    assert found["source"] == goals.Sentence(
        "source", "issue", "bad_proposals", "at_most", 1, 4, ("started_proposals",)
    )
    # Two goals at most: the level goal and the source come first, the nudges goal waits.
    assert set(found) == {"level", "source"}
    goal = Goal("", "k", "nudges", "", "median_nudges", 1, 5, "runs")
    assert goals.sentence_of(goal) == goals.Sentence(
        "project", "", "median_nudges", "at_most", 1, 5
    )


def test_the_grammar_has_no_subject_for_the_assistants_own_permissions(
    tmp_path: Path,
) -> None:
    """No goal may have as subject the assistant's own permissions, budgets, modes or
    accounts: the grammar has no such subject, and nothing names one."""
    assert goals.SUBJECTS == ("project", "cell", "source", "folder")
    store = FolioStore(tmp_path / "f.db")
    for subject in ("permissions", "budget", "budgets", "mode", "modes", "account", "config"):
        assert _code(_offer(store, _said(subject, "", target=1))) == "subject_unknown"
        assert goals.known(subject, *_record()) == set()
    # Neither can a known subject smuggle one in as "which one".
    for of in ("mode", "budget", "permissions", "account", "trust"):
        for subject in goals.SUBJECTS:
            assert _code(_offer(store, _said(subject, of))) == "subject_unknown"
    for name in metrics.REGISTRY:
        assert not any(w in name for w in ("permission", "budget", "mode", "account", "cost"))
    assert _open(store) == []


# ------------------------------------------------------------------ refusals


def test_a_composed_goal_with_an_unregistered_metric_is_refused(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    result = _offer(store, _said(metric="lines_of_code", direction="at_least"))
    assert result == {
        "state": "refused",
        "reason": {"code": "metric_unregistered", "metric": "lines_of_code"},
    }
    named = _said(guardrails=("happiness",))
    assert _offer(store, named)["reason"] == {
        "code": "guardrail_unregistered",
        "guardrail": "happiness",
    }
    # A guardrail must count what the metric counts.
    assert _code(_offer(store, _said(guardrails=("bad_proposals",)))) == "guardrail_unregistered"
    # And a goal does not guard itself: its own metric is no guardrail of it.
    assert _offer(store, _said(guardrails=("clean_runs",)))["reason"] == {
        "code": "guardrail_unregistered",
        "guardrail": "clean_runs",
    }
    assert _open(store) == []


def test_a_composed_goal_outside_the_band_is_refused(tmp_path: Path) -> None:
    """Cell A's last five runs hold 2 clean: 3 and 4 of 5 are in reach, 5 is not, and 2
    is already met."""
    store = FolioStore(tmp_path / "f.db")
    assert _offer(store, _said(target=2))["reason"] == {
        "code": "already_met",
        "baseline": {"counted": 5, "value": 2},
        "target": 2,
    }
    assert _offer(store, _said(target=5))["reason"] == {
        "code": "out_of_reach",
        "baseline": {"counted": 5, "value": 2},
        "target": 5,
        "band": 2,
    }
    assert _code(_offer(store, _said(target=6, span=5))) == "out_of_reach"
    # At most: cell A's last five hold 3 failed or closed; corrected merges are none.
    assert _code(_offer(store, _said(metric="corrected_runs", target=0))) == "already_met"
    # A median may fall by half of it at most: cell B never needed a follow-up order.
    assert _code(_offer(store, _said(of=CELL_B, metric="median_nudges", target=0))) == (
        "already_met"
    )
    assert _open(store) == []
    assert _offer(store, _said(target=4))["state"] == "open"


def test_a_duplicate_composed_goal_is_refused(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    first = _offer(store, _said(target=3))
    assert first["state"] == "open"
    assert _offer(store, _said(target=4))["reason"] == {"code": "duplicate", "of": "open"}
    # Ended, it stays a duplicate for DUPLICATE_MS.
    (goal,) = _open(store)
    store.settle_goal(goal, "missed", {"counted": 5, "value": 1}, NOW + 10, reason={})
    soon = _offer(store, _said(target=4), now=NOW + 11)
    assert soon["reason"] == {"code": "duplicate", "of": goal.id}
    later = _offer(store, _said(target=4), now=NOW + 10 + goals.DUPLICATE_MS)
    assert later["state"] == "open"
    # A fixed goal is a sentence too: with cell A alone, the level goal is the project at
    # level 1, and composing the same subject and metric is a duplicate of it.
    runs = history("pa", "cxcffcfcff", start=1)
    proposals = [proposal("pa", source="scout", kind="fix", state="merged", at=10, run="pa-10")]
    store = FolioStore(tmp_path / "g.db")
    goals.review(store, "k", runs, proposals, NOW)
    assert [(g.kind, g.subject) for g in _open(store)] == [("level", "1")]
    same = _said("project", "1", target=4, span=5)
    result = goals.offer(store, "k", same, runs, proposals, NOW, mode=2)
    assert result["reason"] == {"code": "duplicate", "of": "open"}


def test_a_composed_goal_needs_a_known_subject_and_a_window_within_limits(
    tmp_path: Path,
) -> None:
    store = FolioStore(tmp_path / "f.db")
    assert _code(_offer(store, _said(of="scout/fix/9"))) == "subject_unknown"
    assert _code(_offer(store, _said("source", "person", "bad_proposals", target=0))) == (
        "subject_unknown"
    )
    assert _code(_offer(store, _said(direction="at_most"))) == "direction"
    assert _offer(store, _said(span=2))["reason"] == {
        "code": "window",
        "span": 2,
        "min": goals.SPAN_MIN,
        "max": goals.SPAN_MAX,
    }
    assert _code(_offer(store, _said(span=11, target=6))) == "window"
    assert _offer(store, _said(of=CELL_B, span=6, target=5))["reason"] == {
        "code": "too_few",
        "counted": 5,
        "needed": 6,
    }
    # A folder counts runs, never proposals; and only a folder a change touched is known.
    assert _code(_offer(store, _said("folder", "src/", target=1))) == "subject_unknown"
    assert _open(store) == []


def test_a_folder_subject_counts_the_runs_that_changed_a_file_under_it(
    tmp_path: Path,
) -> None:
    store = FolioStore(tmp_path / "f.db")
    runs, proposals = _record()
    for run in runs[:6]:
        run.data["changed"] = ["src/app/main.py", "src\\app\\test_main.py"]
    assert {"src/", "src/app/"} <= goals.known("folder", runs, proposals)
    said = goals.parse(
        {"subject": "folder", "of": "src/app", "metric": "clean_runs", "direction": "at_least"}
        | {"target": 3, "window": 5}
    )
    assert said is not None and said.of == "src/app/"
    # Runs 2 to 6 changed it: x c f f c, so 2 of 5 merged as built.
    result = goals.offer(store, "k", said, runs, proposals, NOW, mode=2)
    assert result["state"] == "open"
    (goal,) = _open(store)
    assert goal.subject == "folder:src/app/" and goal.baseline == {"counted": 5, "value": 2}
    wrong = goals.parse(
        {"subject": "folder", "of": "src/app/", "metric": "bad_proposals"}
        | {"direction": "at_most", "target": 0, "window": 4}
    )
    assert wrong is not None
    assert _code(goals.offer(store, "k", wrong, runs, proposals, NOW, mode=2)) == "unit"


def test_what_is_not_a_sentence_is_not_offered() -> None:
    assert goals.parse("reach level 3") is None
    assert (
        goals.parse({"subject": "cell", "metric": "clean_runs", "target": "3", "window": 5}) is None
    )
    assert (
        goals.parse({"subject": "cell", "metric": "clean_runs", "target": 3.5, "window": 5}) is None
    )
    assert (
        goals.parse({"subject": "cell", "metric": "clean_runs", "target": True, "window": 5})
        is None
    )
    assert goals.parse({"subject": "cell", "target": 3, "window": 5, "guardrails": "x"}) is None


# ------------------------------------------------------------------ opening and the seal


def test_a_composed_goal_opens_in_mode_2_as_a_bet(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    result = _offer(store, _said(target=3, guardrails=("corrected_runs",)))
    (goal,) = _open(store)
    assert result == {"state": "open", "goal": goal.id}
    assert (goal.kind, goal.subject, goal.metric, goal.target, goal.span, goal.unit) == (
        "composed",
        "cell:scout/fix/1",
        "clean_runs",
        3,
        5,
        "runs",
    )
    assert goal.baseline == {"counted": 5, "value": 2}
    assert goal.trigger == {
        "kind": "composed",
        "runs": ["pa-10", "pa-9", "pa-8", "pa-7", "pa-6"],
        "proposals": [],
    }
    # 4 of cell A's 10 runs merged as built: 2 of the next 5, to the nearest run.
    assert goal.prediction["value"] == 2 and goal.prediction["so_far"] == {
        "counted": 10,
        "value": 4,
    }
    # The guardrail the registry implies always, and the one the sentence named.
    assert [rail["metric"] for rail in goal.guardrails] == ["median_nudges", "corrected_runs"]
    # Only what ends after it opened counts: nothing of the record that led to it.
    assert goal.after_ms >= 24 and goals.measure(goal, *_record()) == {"counted": 0, "value": 0}


def test_a_composed_goal_waits_for_the_seal_in_mode_1(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    runs, proposals = _record()
    result = _offer(store, _said(target=3), mode=1)
    assert result["state"] == "waiting" and _open(store) == []
    (item,) = goals.waiting(store, "k", NOW)
    assert item["id"] == result["id"] and item["sentence"]["metric"] == "clean_runs"
    assert goals.waiting_page(store, "k", NOW) == [
        {"id": item["id"], "sentence": item["sentence"], "at_ms": NOW}
    ]
    # Waiting, it is taken: the same sentence again is a duplicate.
    assert _code(_offer(store, _said(target=4), mode=1)) == "duplicate"
    sealed = goals.seal(store, "k", item["id"], runs, proposals, NOW + 5)
    (goal,) = _open(store)
    assert sealed == {"state": "open", "goal": goal.id} and goal.kind == "composed"
    assert goal.opened_ms == NOW + 5 and goals.waiting(store, "k", NOW + 5) == []
    assert _code(goals.seal(store, "k", item["id"], runs, proposals, NOW + 6)) == "not_waiting"


def test_a_seal_checks_again_and_two_open_goals_still_hold(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    runs, proposals = _record()
    waits = _offer(store, _said(target=3), mode=1)
    assert waits["state"] == "waiting"
    # The fixed rules come first: they open the level goal while the composed one waits.
    goals.review(store, "k", runs, proposals, NOW)
    assert [g.kind for g in _open(store)] == ["level"]
    # One slot is free and one goal waits: nothing more can be composed.
    assert _code(_offer(store, _said(of=CELL_B, metric="corrected_runs", target=0))) == "full"
    # A second open goal takes the last slot; the seal is refused and the goal still waits.
    extra = _offer(store, _said("project", "", "failing_check_runs", target=0), mode=2)
    assert _code(extra) == "full"
    store.open_goal(Goal("", "k", "nudges", "", "median_nudges", 1, 5, "runs", opened_ms=NOW))
    assert len(_open(store)) == 2
    refused = goals.seal(store, "k", waits["id"], runs, proposals, NOW + 1)
    assert refused["reason"] == {"code": "full", "open": goals.MAX_OPEN}
    assert [item["id"] for item in goals.waiting(store, "k", NOW + 1)] == [waits["id"]]
    assert goals.discard(store, "k", waits["id"], NOW + 2) is True
    assert goals.waiting(store, "k", NOW + 2) == []
    assert goals.discard(store, "k", waits["id"], NOW + 3) is False
    # Two composed goals open: the fixed rules open nothing more.
    store = FolioStore(tmp_path / "g.db")
    assert _offer(store, _said(target=3))["state"] == "open"
    assert _offer(store, _said(of=CELL_A, metric="declined_runs", target=0))["state"] == ("refused")
    assert _offer(store, _said("project", "", "clean_runs", target=8, span=10))["state"] == "open"
    goals.review(store, "k", runs, proposals, NOW + 1)
    assert sorted(g.kind for g in _open(store)) == ["composed", "composed"]


def test_a_waiting_goal_is_dropped_after_its_time(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    assert _offer(store, _said(target=3), mode=1)["state"] == "waiting"
    assert len(goals.waiting(store, "k", NOW + goals.WAIT_MS - 1)) == 1
    assert goals.waiting(store, "k", NOW + goals.WAIT_MS) == []
    store.set_meta("goals.waiting.k", "not json")
    assert goals.waiting(store, "k", NOW) == []


def test_a_composed_goal_is_judged_like_any_other(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    runs, proposals = _record()
    assert _offer(store, _said(target=4))["state"] == "open"
    (goal,) = _open(store)
    # Five more runs of cell A, after it opened: 1 merged as built, with many follow-ups.
    later = [
        ended(f"late-{n}", "pa", state, goal.after_ms + 1 + n, nudges=5)
        for n, state in enumerate(["merged", "failed", "failed", "closed", "failed"])
    ]
    # Runs of another cell do not count toward it.
    later += [ended(f"b-{n}", "pb", "merged", goal.after_ms + 10 + n) for n in range(3)]
    assert goals.measure(goal, runs + later, proposals) == {"counted": 5, "value": 1}
    goals.review(store, "k", runs + later, proposals, NOW + 100)
    (done,) = [g for g in store.goals("k") if g.kind == "composed"]
    assert done.state == "missed" and done.reason == {"code": "target_missed"}
    assert done.result["guardrails"][0]["fell"] is True  # median of 5 against 0
    (lesson,) = [
        item["text"]
        for item in store.lessons("k", limit=10)
        if str(item["text"]).startswith("Folio missed its own goal composed")
    ]
    assert lesson == (
        "Folio missed its own goal composed for the cell 'scout/fix/1': clean_runs was 1 "
        "over 5 runs, the goal was at least 4."
    )


# ------------------------------------------------------------------ composing


class FakeAsk:
    """The model composing goals: answers what the test gives it, or defers like a busy seat."""

    def __init__(self, answer: Any = None, error: Exception | None = None) -> None:
        self.answer = answer if answer is not None else {"goals": []}
        self.error = error
        self.calls: list[tuple[str, Any]] = []

    async def __call__(self, instruction: str, data: Any) -> dict[str, Any]:
        self.calls.append((instruction, data))
        if self.error is not None:
            raise self.error
        return self.answer


def _facts(key: str) -> tuple[list[Run], list[Proposal]]:
    assert key == "k"
    return _record()


def _sentence(of: str, metric: str, direction: str, target: int, window: int = 5) -> dict:
    return {"subject": "cell", "of": of, "metric": metric, "direction": direction} | {
        "target": target,
        "window": window,
    }


@pytest.mark.parametrize(
    "error",
    [BackgroundDeferred("no seat"), capacity.ForegroundActive("the person's own session")],
)
async def test_with_no_free_seat_nothing_is_composed_and_nothing_fails(
    tmp_path: Path, error: Exception
) -> None:
    store = FolioStore(tmp_path / "f.db")
    ask = FakeAsk(error=error)
    project = Project(key="k", folder="/x", mode=2)
    assert await goals.compose_step(store, project, ask, NOW, _facts) == 0
    assert len(ask.calls) == 1
    assert store.goals("k") == [] and goals.waiting(store, "k", NOW) == []
    # Nothing was spent: the next pass may try again at once.
    assert await goals.compose_step(store, project, ask, NOW + 1, _facts) == 0
    assert len(ask.calls) == 2


async def test_one_call_composes_at_most_two_goals_and_python_checks_each(
    tmp_path: Path,
) -> None:
    store = FolioStore(tmp_path / "f.db")
    ask = FakeAsk(
        {
            "goals": [
                _sentence(CELL_A, "clean_runs", "at_least", 3),
                _sentence(CELL_A, "lines_of_code", "at_least", 3),
                _sentence(CELL_A, "corrected_runs", "at_most", 0),
            ]
        }
    )
    project = Project(key="k", folder="/x", mode=2)
    assert await goals.compose_step(store, project, ask, NOW, _facts) == 1
    ((instruction, shown),) = ask.calls
    assert "at most 2 goals" in instruction
    # The model sees the registry and the record in counts: nothing about the assistant.
    assert set(shown) == {
        "subjects",
        "metrics",
        "project",
        "cells",
        "sources",
        "folders",
        "goals",
        "limits",
    }
    assert shown["metrics"] == metrics.describe()
    assert {cell["cell"] for cell in shown["cells"]} == {CELL_A, CELL_B}
    assert shown["limits"] == {"goals": 2, "window": [goals.SPAN_MIN, goals.SPAN_MAX]}
    # The third sentence was never read: the call may write two.
    (goal,) = _open(store)
    assert goal.kind == "composed" and goal.metric == "clean_runs"
    # Once a day per project.
    assert await goals.compose_step(store, project, ask, NOW + 1, _facts) == 0
    assert len(ask.calls) == 1
    again = NOW + goals.COMPOSE_EVERY_MS
    assert await goals.compose_step(store, project, FakeAsk(), again, _facts) == 0


async def test_in_mode_1_composed_goals_wait_and_need_room_and_a_record(
    tmp_path: Path,
) -> None:
    store = FolioStore(tmp_path / "f.db")
    ask = FakeAsk({"goals": [_sentence(CELL_A, "clean_runs", "at_least", 3)]})
    project = Project(key="k", folder="/x", mode=1)
    assert await goals.compose_step(store, project, ask, NOW, _facts) == 1
    assert _open(store) == [] and len(goals.waiting(store, "k", NOW)) == 1
    # Too few settled runs: no call at all.
    few = FakeAsk()

    def thin(key: str) -> tuple[list[Run], list[Proposal]]:
        runs, proposals = _record()
        return runs[: goals.COMPOSE_FROM - 1], proposals

    other = FolioStore(tmp_path / "g.db")
    assert await goals.compose_step(other, project, few, NOW, thin) == 0
    assert few.calls == []
    # No room: no call either.
    for n in range(goals.MAX_OPEN):
        other.open_goal(Goal("", "k", "nudges", str(n), "median_nudges", 1, 5, "runs"))
    assert await goals.compose_step(other, project, few, NOW, _facts) == 0
    assert few.calls == []
    # An answer that is not a list of sentences composes nothing and fails nothing.
    odd = FolioStore(tmp_path / "h.db")
    for answer in ({"goals": "two"}, {"goals": ["reach level 3", 7]}, {}):
        assert await goals.compose_step(odd, project, FakeAsk(answer), NOW, _facts) == 0
        odd.set_meta("goals.composed.k", "0")
    assert odd.goals("k") == []


# ------------------------------------------------------------------ the loop and the routes


def _client(world: World) -> TestClient:
    app = FastAPI()
    app.state.folio = world.folio
    app.include_router(router)
    return TestClient(app)


def _settled(world: World, key: str, outcomes: str) -> None:
    """Runs of the cell ``scout/fix/1`` that ended: ``c`` merged as built, ``f`` failed."""
    for n, mark in enumerate(outcomes):
        made = world.store.add_proposal(
            Proposal(
                id="",
                project=key,
                source="scout",
                kind="fix",
                title=f"Fix the parser case {n}",
                prompt="Fix it.",
                dedupe=f"grammar-{n}",
            )
        )
        assert made is not None
        run = world.store.open_run(made, 1)
        state = "merged" if mark == "c" else "failed"
        world.store.save_run(run, state=state, stage="done")
        world.store.update_proposal(made.id, state=state, run=run.id)


async def test_the_person_seals_or_discards_a_waiting_goal(world: World, tmp_path: Path) -> None:
    key = await ready(world, tmp_path, mode=1)
    _settled(world, key, "cfcff")
    runs, proposals = world.folio._facts(key)
    assert len(record.settled(runs)) == 5
    said = goals.Sentence("cell", CELL_A, "clean_runs", "at_least", 3, 5)
    first = goals.offer(world.store, key, said, runs, proposals, now_ms(), mode=1)
    assert first["state"] == "waiting"
    page = _client(world).get("/api/folio").json()
    (shown,) = page["waiting_goals"]
    assert shown["id"] == first["id"] and shown["project"] == key
    assert shown["sentence"]["of"] == CELL_A and page["goals"] == []

    person, agent = _client(world), _client(world)
    agent.cookies.clear()  # an agent has no browser session
    path = f"/api/folio/projects/{key}/goals/waiting/{first['id']}"
    assert agent.post(f"{path}/seal").status_code == 403, "an agent cannot set a goal"
    done = person.post(f"{path}/seal")
    assert done.status_code == 200
    (goal,) = world.store.goals(key, states=("open",))
    assert done.json() == {"ok": True, "goal": goal.id} and goal.kind == "composed"
    again = person.post(f"{path}/seal")
    assert again.status_code == 409 and again.json()["detail"] == "not_waiting"

    whole = goals.Sentence("project", "", "clean_runs", "at_least", 3, 5)
    second = goals.offer(world.store, key, whole, runs, proposals, now_ms(), mode=1)
    assert second["state"] == "waiting"
    gone = f"/api/folio/projects/{key}/goals/waiting/{second['id']}/discard"
    assert agent.post(gone).status_code == 200
    assert agent.post(gone).status_code == 409
    assert goals.waiting(world.store, key, now_ms()) == []


# ------------------------------------------------------------------ the registry is the docs' table

#: The repository's ``docs/folio.md``, found from this file so a copy of ``dodaios/folio``
#: elsewhere (the mutation check) still reads the real one.
_DOCS = Path(__file__).resolve().parents[3] / "docs" / "folio.md"


def _documented_registry() -> dict[str, tuple[str, str, tuple[str, ...]]]:
    """The metric table of docs/folio.md, ``name -> (unit, direction, guardrails)``: the
    promise the registry keeps, read as data."""
    rows: dict[str, tuple[str, str, tuple[str, ...]]] = {}
    for line in _DOCS.read_text(encoding="utf-8").splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) == 5 and cells[0].startswith("`") and cells[2] in metrics.UNITS:
            guards = tuple(guard.strip().strip("`") for guard in cells[4].split(","))
            rows[cells[0].strip("`")] = (cells[2], cells[3].replace(" ", "_"), guards)
    return rows


def test_the_registry_is_the_table_the_docs_promise() -> None:
    """Every metric's unit, direction and guardrails are the ones the table in docs/folio.md
    names: a change to the kernel file that flips a direction or swaps a guardrail fails
    here, whoever makes it. The registry is called, not read as text."""
    registered = {name: (m.unit, m.way, m.guards) for name, m in metrics.REGISTRY.items()}
    assert registered == _documented_registry()
    # The goals read the same directions: what the page and the judge use.
    assert {name: goals.METRICS[name] for name in registered} == {
        name: way for name, (_unit, way, _guards) in _documented_registry().items()
    }


def test_every_goal_carries_the_registry_direction_on_the_page(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    runs = history("p", "cxxxx", start=1)
    decided = [
        proposal("p", state="merged", at=1, run="p-1"),
        proposal("s1", source="issue", state="declined", at=2),
        proposal("s2", source="issue", state="discarded", at=3),
    ]
    goals.review(store, "k", runs, decided, NOW)
    shown = {goal["kind"]: goal for goal in goals.page(store, "k", runs, decided)}
    assert shown["level"]["direction"] == "at_least"
    assert shown["source"]["direction"] == "at_most"
    for goal in shown.values():
        assert goal["direction"] == metrics.REGISTRY[goal["metric"]].way


# ------------------------------------------------------------------ targets no metric can take


@pytest.mark.parametrize(
    ("metric", "target", "value", "band"),
    [
        # Cell B never needed a follow-up order and its runs settle within the hour: a median
        # of 0, and no median of counts or of whole hours is ever below it.
        ("median_nudges", -1, 0, 1),
        ("median_settle_hours", -1, 0, 1),
        # Cell B had no corrected merge: no count is below 0 either ...
        ("corrected_runs", -1, 0, 2),
        # ... and none above its window: 6 of 5 lies within the band of 5 of 5.
        ("clean_runs", 6, 5, 2),
    ],
)
def test_a_target_no_count_or_median_can_take_is_out_of_reach(
    tmp_path: Path, metric: str, target: int, value: int, band: int
) -> None:
    """Such a goal could never be met: it would hold one of the 2 places until its window
    filled, then teach a "missed" that nothing could have avoided."""
    store = FolioStore(tmp_path / "f.db")
    assert _offer(store, _said(of=CELL_B, metric=metric, target=target)) == {
        "state": "refused",
        "reason": {
            "code": "out_of_reach",
            "baseline": {"counted": 5, "value": value},
            "target": target,
            "band": band,
        },
    }
    assert _open(store) == []


#: Cell M, ``scout/docs/1``: seven runs, each with 4 follow-up orders and 3 hours to settle.
CELL_M = "scout/docs/1"


def _medians() -> tuple[list[Run], list[Proposal]]:
    hour = 3_600_000
    runs = [Run(f"m{n}", "pm", "k", state="merged", data={"nudges": 4}) for n in range(7)]
    for n, run in enumerate(runs):
        run.started_ms, run.updated_ms = n * 10 * hour, n * 10 * hour + 3 * hour
    made = proposal("pm", source="scout", kind="docs", state="merged", at=1, run="m6")
    return runs, [made]


def test_a_median_target_may_lie_half_its_baseline_away(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    runs, proposals = _medians()

    def offer(metric: str, target: int) -> dict[str, Any]:
        said = _said(of=CELL_M, metric=metric, target=target)
        return goals.offer(store, "k", said, runs, proposals, NOW, mode=2)

    # A median of 4 follow-up orders may come down by 2, half of it; by 3 it is out of reach.
    assert offer("median_nudges", 1)["reason"] == {
        "code": "out_of_reach",
        "baseline": {"counted": 5, "value": 4},
        "target": 1,
        "band": 2,
    }
    assert offer("median_nudges", 2)["state"] == "open"
    # A median of 3 hours may come down by 2 as well: half of it, rounded up.
    assert offer("median_settle_hours", 1)["state"] == "open"
    by_metric = {goal.metric: goal for goal in _open(store)}
    # A median is expected to stay what it was, whatever the window: never a share of it.
    assert by_metric["median_nudges"].prediction["value"] == 4
    assert by_metric["median_settle_hours"].prediction["value"] == 3


def test_a_source_subject_is_only_one_folio_answers_for(tmp_path: Path) -> None:
    """The person's own ideas are no source a goal may aim at, however many were decided."""
    runs, proposals = _record()
    theirs = [
        proposal(f"m{n}", source="person", state=state, at=40 + n)
        for n, state in enumerate(["declined", "discarded", "merged", "declined", "merged"])
    ]
    assert goals.known("source", runs, proposals + theirs) == {"scout", "issue"}
    store = FolioStore(tmp_path / "f.db")
    said = _said("source", "person", "bad_proposals", target=2, span=5)
    result = goals.offer(store, "k", said, runs, proposals + theirs, NOW, mode=2)
    assert result["reason"] == {"code": "subject_unknown", "subject": "source", "of": "person"}


# ------------------------------------------------------------------ the 2 places


def test_a_goal_that_waits_for_the_seal_holds_its_place(tmp_path: Path) -> None:
    """While it waits, a composed goal takes one of the 2 places against the fixed rules too:
    the person's "Set this goal" never meets a place the rules took in the meantime."""
    store = FolioStore(tmp_path / "f.db")
    runs, proposals = _record()
    # The record asks for a level goal and, two of idea's proposals unwanted, a source goal.
    proposals += [
        proposal("s1", source="idea", state="declined", at=30),
        proposal("s2", source="idea", state="discarded", at=31),
    ]
    first = goals.offer(store, "k", _said(target=3), runs, proposals, NOW, mode=1)
    whole = _said("project", "", target=8, span=10)
    second = goals.offer(store, "k", whole, runs, proposals, NOW, mode=1)
    assert first["state"] == second["state"] == "waiting"
    assert goals.review(store, "k", runs, proposals, NOW) is False
    assert _open(store) == []
    for item in (first, second):
        assert goals.seal(store, "k", item["id"], runs, proposals, NOW + 1)["state"] == "open"
    assert [g.kind for g in _open(store)] == ["composed", "composed"]
    # With one waiting, the fixed rules have one place: the level goal comes first. Discarded,
    # the waiting goal gives its place back.
    other = FolioStore(tmp_path / "g.db")
    waits = goals.offer(other, "k", _said(target=3), runs, proposals, NOW, mode=1)
    goals.review(other, "k", runs, proposals, NOW)
    assert [g.kind for g in _open(other)] == ["level"]
    assert goals.discard(other, "k", waits["id"], NOW + 1) is True
    goals.review(other, "k", runs, proposals, NOW + 2)
    assert sorted(g.kind for g in _open(other)) == ["level", "source"]


def test_a_composed_goal_the_work_no_longer_reaches_gives_up(tmp_path: Path) -> None:
    """Two composed goals on folders no later run touches: once the project's work would have
    filled their windows IDLE_WINDOWS times over, they give up, and the fixed rules have their
    places."""
    store = FolioStore(tmp_path / "f.db")
    runs, proposals = _record()
    for run in runs[:6]:
        run.data["changed"] = ["src/app/main.py"]
    app = goals.Sentence("folder", "src/app/", "clean_runs", "at_least", 3, 5)
    src = goals.Sentence("folder", "src/", "corrected_runs", "at_most", 0, 5)
    for said in (app, src):
        assert goals.offer(store, "k", said, runs, proposals, NOW, mode=2)["state"] == "open"
    after = max(goal.after_ms for goal in _open(store))
    later = [ended(f"z{n}", "pb", "merged", after + 1 + n) for n in range(5 * goals.IDLE_WINDOWS)]
    # One window short of the limit, both still hold their places.
    goals.review(store, "k", runs + later[:-1], proposals, NOW + 1)
    assert [g.kind for g in _open(store)] == ["composed", "composed"]
    assert goals.review(store, "k", runs + later, proposals, NOW + 2) is True
    ended_now = [g for g in store.goals("k") if g.kind == "composed"]
    assert {g.state for g in ended_now} == {"given_up"}
    for goal in ended_now:
        assert goal.reason == {"code": "subject_idle", "project": len(later), "counted": 0}
    assert not [text for text in store.lessons("k", limit=10)], "nothing was measured"
    assert [g.kind for g in _open(store)] == ["level"]


# ------------------------------------------------------------------ one step at a time


class _Watched:
    """The lock of a store's goal steps, telling the test when a second step waits for it."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.waits = threading.Event()

    def __enter__(self) -> None:
        if not self._lock.acquire(blocking=False):
            self.waits.set()
            self._lock.acquire()

    def __exit__(self, *exc: object) -> None:
        self._lock.release()


def _race(
    monkeypatch: pytest.MonkeyPatch,
    store: FolioStore,
    pause_in: str,
    first: Callable[[], Any],
    second: Callable[[], Any],
) -> list[Any]:
    """Run ``first`` in a thread up to its call of ``goals.<pause_in>``, then ``second`` in
    another; ``first`` goes on once ``second`` has finished or waits for the steps' lock.
    No sleep decides the order, so the result is the same on every run. Their results, in
    the order the steps were started."""
    watched = _Watched()
    monkeypatch.setitem(goals._STEPS, store, watched)
    real = getattr(goals, pause_in)
    reached, go = threading.Event(), threading.Event()
    paused: list[bool] = []

    def pause(*args: Any, **kwargs: Any) -> Any:
        if not paused:  # only the first step stops here
            paused.append(True)
            reached.set()
            assert go.wait(30), "the second step neither finished nor waited for the lock"
        return real(*args, **kwargs)

    monkeypatch.setattr(goals, pause_in, pause)
    results: list[Any] = [None, None]
    errors: list[BaseException] = []

    def run(at: int, step: Callable[[], Any]) -> Callable[[], None]:
        def body() -> None:
            try:
                results[at] = step()
            except BaseException as exc:  # handed to the test thread, raised there
                errors.append(exc)

        return body

    one = threading.Thread(target=run(0, first))
    one.start()
    assert reached.wait(30), "the first step never reached its pause"
    two = threading.Thread(target=run(1, second))
    two.start()
    deadline = time.monotonic() + 30
    while two.is_alive() and not watched.waits.is_set() and time.monotonic() < deadline:
        time.sleep(0.001)
    go.set()
    one.join(30)
    two.join(30)
    assert not one.is_alive() and not two.is_alive()
    if errors:
        raise errors[0]
    return results


def test_one_lock_per_folio_db(tmp_path: Path) -> None:
    a, b = FolioStore(tmp_path / "a.db"), FolioStore(tmp_path / "b.db")
    assert goals._step(a) is goals._step(a)
    assert goals._step(a) is not goals._step(b)


def test_two_seals_of_one_waiting_goal_open_one_goal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The person's seal arrives twice (a double click, two windows): the second waits for
    the first, then finds nothing waiting."""
    store = FolioStore(tmp_path / "f.db")
    runs, proposals = _record()
    waits = _offer(store, _said(target=3), mode=1)

    def seal() -> dict[str, Any]:
        return goals.seal(store, "k", waits["id"], runs, proposals, NOW + 1)

    first, second = _race(monkeypatch, store, "_open_composed", seal, seal)
    assert first["state"] == "open"
    assert second == {"state": "refused", "reason": {"code": "not_waiting"}}
    assert len(_open(store)) == 1 and goals.waiting(store, "k", NOW + 1) == []


def test_a_discarded_goal_stays_gone_while_another_is_offered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = FolioStore(tmp_path / "f.db")
    runs, proposals = _record()
    first = _offer(store, _said(target=3), mode=1)
    whole = _said("project", "", target=8, span=10)
    offered, dropped = _race(
        monkeypatch,
        store,
        "_keep_waiting",
        lambda: goals.offer(store, "k", whole, runs, proposals, NOW, mode=1),
        lambda: goals.discard(store, "k", first["id"], NOW),
    )
    assert offered["state"] == "waiting" and dropped is True
    assert [item["id"] for item in goals.waiting(store, "k", NOW)] == [offered["id"]]


def test_a_review_and_a_seal_at_once_keep_two_places(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The learning pass (a worker thread) reviews while the person seals: neither opens a
    goal into a place the other took."""
    store = FolioStore(tmp_path / "f.db")
    runs, proposals = _record()
    proposals += [
        proposal("s1", source="idea", state="declined", at=30),
        proposal("s2", source="idea", state="discarded", at=31),
    ]
    waits = goals.offer(store, "k", _said(target=3), runs, proposals, NOW, mode=1)
    nudges = Goal("", "k", "nudges", "", "median_nudges", 1, 5, "runs", after_ms=NOW)
    store.open_goal(nudges)
    reviewed, sealed = _race(
        monkeypatch,
        store,
        "_wanted",
        lambda: goals.review(store, "k", runs, proposals, NOW + 1),
        lambda: goals.seal(store, "k", waits["id"], runs, proposals, NOW + 1),
    )
    assert reviewed is False and sealed["state"] == "open"
    assert sorted(g.kind for g in _open(store)) == ["composed", "nudges"]


async def test_a_composing_call_counts_the_goals_that_wait_for_the_seal(
    tmp_path: Path,
) -> None:
    store = FolioStore(tmp_path / "f.db")
    project = Project(key="k", folder="/x", mode=1)
    assert _offer(store, _said(target=3), mode=1)["state"] == "waiting"
    whole = {"subject": "project", "of": "", "metric": "clean_runs", "direction": "at_least"}
    ask = FakeAsk({"goals": [whole | {"target": 8, "window": 10}]})
    assert await goals.compose_step(store, project, ask, NOW, _facts) == 1
    ((instruction, shown),) = ask.calls
    assert "at most 1 goals" in instruction and shown["limits"]["goals"] == 1
    # One goal open and one waiting: no place is left, so the model is not asked at all.
    other = FolioStore(tmp_path / "g.db")
    assert _offer(other, _said(target=3), mode=1)["state"] == "waiting"
    other.open_goal(Goal("", "k", "nudges", "", "median_nudges", 1, 5, "runs", after_ms=NOW))
    idle = FakeAsk()
    assert await goals.compose_step(other, project, idle, NOW, _facts) == 0
    assert idle.calls == []

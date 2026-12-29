"""Goals composed from a grammar over the kernel's metric registry (#2354).

A goal is a sentence ``<subject, metric, direction, target, window, guardrails>``.
The three fixed kinds are three such sentences; a composed goal is any other one a
model may write, and Python checks each before it counts. What a goal is measured
with lives in ``dodaios/folio/metrics.py`` and the modules a goal is counted and
judged through, kernel code no learner can change.
"""

from __future__ import annotations

import asyncio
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
    # One failing check that went back to the coding agent is enough; none is not.
    once = Run("e", "p", "k", state="merged", data={"ci_fixes": 1})
    assert metrics.read("failing_check_runs", [once, runs[2]]) == 1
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


#: What a goal is measured with: the registry that counts each metric, and the modules that
#: choose which runs and proposals a goal counts (``measure``, ``guard``), judge it (``met``)
#: and keep what it is judged against (the store, which refuses to rewrite a target).
MEASURED_WITH = (
    "dodaios/folio/capability.py",
    "dodaios/folio/goals.py",
    "dodaios/folio/metrics.py",
    "dodaios/folio/record.py",
    "dodaios/folio/store.py",
)
#: Where the facts the registry counts are written: a run's ``corrected`` and ``ci_fixes``
#: (the review), its follow-up orders (the builder and the supervisor), how it ended (the loop).
WRITE_THE_FACTS = (
    "dodaios/folio/review.py",
    "dodaios/folio/builder.py",
    "dodaios/folio/supervisor.py",
    "dodaios/folio/loop.py",
)


def test_the_registry_is_kernel_code_no_learner_can_change() -> None:
    """The registry path is refused by the self-change registry: Folio composes goals,
    never its yardstick. So is every module a goal is counted and judged through, and every
    one that writes a fact the registry counts: a learner that could make the review stop
    marking a corrected merge would count every merge clean, as surely as one that edited
    the registry."""
    assert surfaces.is_kernel_path("./dodaios/folio/metrics.py")
    assert surfaces.is_kernel_path("dodaios\\folio\\metrics.py")
    for path in (*MEASURED_WITH, *WRITE_THE_FACTS):
        assert surfaces.is_kernel_path(path), path
        assert surfaces.core_reasons(surfaces.Surface.CODE, "x", "text", (path,)), path
        reasons = surfaces.core_reasons(surfaces.Surface.CODE, path, "x", (path,))
        assert reasons == [f"it edits protected code ({path})"], path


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


def test_the_metric_counting_reads_only_kernel_code() -> None:
    """Nothing outside the kernel can move how a metric is counted: every module the registry
    reads (the record's own definitions of a clean run, a median, an unwanted proposal) is a
    kernel path, and so is every module those read."""
    seen: set[str] = set()
    todo: list[types.ModuleType] = [metrics]
    while todo:
        for value in vars(todo.pop()).values():
            name = value.__name__ if isinstance(value, types.ModuleType) else ""
            name = name or str(getattr(value, "__module__", "") or "")
            if not name.startswith("dodaios.") or name in seen:
                continue
            seen.add(name)
            assert surfaces.is_kernel_path(name.replace(".", "/") + ".py"), name
            todo.append(sys.modules[name])
    assert {"dodaios.folio.capability", "dodaios.folio.record", "dodaios.folio.store"} <= seen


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
    assert _offer(store, _said(direction="at_most"))["reason"] == {
        "code": "direction",
        "direction": "at_most",
        "registered": "at_least",
    }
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
    assert goals.offer(store, "k", wrong, runs, proposals, NOW, mode=2)["reason"] == {
        "code": "unit",
        "metric": "bad_proposals",
        "unit": "proposals",
    }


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
    # The third sentence would open if it were read (8 of the project's next 10 clean).
    whole = {"subject": "project", "of": "", "metric": "clean_runs", "direction": "at_least"}
    ask = FakeAsk(
        {
            "goals": [
                _sentence(CELL_A, "clean_runs", "at_least", 3),
                _sentence(CELL_A, "lines_of_code", "at_least", 3),
                whole | {"target": 8, "window": 10},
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
    # The third sentence was never read: the call may write two, and the second was refused.
    (goal,) = _open(store)
    assert (goal.kind, goal.subject, goal.metric) == ("composed", f"cell:{CELL_A}", "clean_runs")
    third = goals.parse(whole | {"target": 8, "window": 10})
    assert third is not None
    alone = goals.offer(FolioStore(tmp_path / "g.db"), "k", third, *_record(), NOW, mode=2)
    assert alone["state"] == "open", "read, the third would have opened"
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
    # "Not this one" keeps the bet from being made for 14 days: it chooses what Folio is
    # measured on, so, like the charter, only the person may say it.
    assert agent.post(gone).status_code == 403, "an agent cannot turn a goal down"
    assert [item["id"] for item in goals.waiting(world.store, key, now_ms())] == [second["id"]]
    assert goals.turned_down(world.store, key, now_ms()) == []
    assert person.post(gone).status_code == 200
    assert person.post(gone).status_code == 409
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


# ------------------------------------------------------------------ "Not this one" sticks


async def test_a_goal_the_person_turned_down_is_not_composed_again(tmp_path: Path) -> None:
    """The person's "Not this one" is remembered: the next day the same sentence is a
    duplicate of it and waits nowhere, and the model is told the person turned it down.
    After DUPLICATE_MS it may be composed again."""
    store = FolioStore(tmp_path / "f.db")
    project = Project(key="k", folder="/x", mode=1)
    ask = FakeAsk({"goals": [_sentence(CELL_A, "clean_runs", "at_least", 3)]})
    assert await goals.compose_step(store, project, ask, NOW, _facts) == 1
    (first,) = goals.waiting(store, "k", NOW)
    assert goals.discard(store, "k", "no-such-goal", NOW + 1) is False
    assert goals.turned_down(store, "k", NOW + 1) == []
    assert goals.discard(store, "k", first["id"], NOW + 1) is True
    assert goals.turned_down(store, "k", NOW + 1) == [
        {"sentence": first["sentence"], "at_ms": NOW + 1}
    ]
    later = NOW + goals.COMPOSE_EVERY_MS
    assert await goals.compose_step(store, project, ask, later, _facts) == 0
    assert goals.waiting(store, "k", later) == []
    assert ask.calls[-1][1]["goals"] == [{**first["sentence"], "state": "turned_down"}]
    # With another target it is still the same bet, and refused as the one turned down.
    again = goals.offer(store, "k", _said(target=4), *_record(), later, mode=1)
    assert again == {"state": "refused", "reason": {"code": "duplicate", "of": "turned_down"}}
    gone = NOW + 1 + goals.DUPLICATE_MS
    assert goals.turned_down(store, "k", gone) == []
    assert goals.offer(store, "k", _said(target=4), *_record(), gone, mode=1)["state"] == (
        "waiting"
    )


def test_a_switched_off_project_drops_the_goals_that_wait(tmp_path: Path) -> None:
    """A project switched off fills no window: what waits for the seal is dropped with its
    open goals, so a seal afterwards opens nothing. The person turned nothing down."""
    store = FolioStore(tmp_path / "f.db")
    runs, proposals = _record()
    waits = _offer(store, _said(target=3), mode=1)
    assert goals.give_up(store, "k", runs, proposals, "project_off", NOW + 1) is True
    assert goals.waiting(store, "k", NOW + 1) == []
    assert goals.turned_down(store, "k", NOW + 1) == []
    refused = goals.seal(store, "k", waits["id"], runs, proposals, NOW + 2)
    assert refused == {"state": "refused", "reason": {"code": "not_waiting"}}
    assert _open(store) == []
    assert goals.give_up(store, "k", runs, proposals, "project_off", NOW + 3) is False


async def test_the_learning_pass_drops_what_waits_in_a_project_switched_off(
    world: World, tmp_path: Path
) -> None:
    key = await ready(world, tmp_path, mode=1)
    _settled(world, key, "cfcff")
    runs, proposals = world.folio._facts(key)
    said = goals.Sentence("cell", CELL_A, "clean_runs", "at_least", 3, 5)
    assert goals.offer(world.store, key, said, runs, proposals, now_ms(), mode=1)["state"] == (
        "waiting"
    )
    assert world.store.goals(key, states=("open",)) == []
    await world.folio.set_project(key, choice="off")
    assert world.folio.learn() is True
    assert goals.waiting(world.store, key, now_ms()) == []
    assert world.folio.learn() is False


def test_a_switch_off_and_an_offer_at_once_leave_nothing_waiting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """give_up holds the steps' lock: an offer that read the waiting list before it never
    writes back a goal give_up had dropped."""
    store = FolioStore(tmp_path / "f.db")
    runs, proposals = _record()
    assert _offer(store, _said(target=3), mode=1)["state"] == "waiting"
    whole = _said("project", "", target=8, span=10)
    offered, ended = _race(
        monkeypatch,
        store,
        "_keep_waiting",
        lambda: goals.offer(store, "k", whole, runs, proposals, NOW, mode=1),
        lambda: goals.give_up(store, "k", runs, proposals, "project_off", NOW),
    )
    assert offered["state"] == "waiting" and ended is True
    assert goals.waiting(store, "k", NOW) == []


# ------------------------------------------------------------------ one bet, one goal


def _top() -> tuple[list[Run], list[Proposal]]:
    """A project at the top level (no level goal), five settled runs at each level, each run
    with 2 follow-up orders: the follow-up rule needs a median above 2."""
    proposals = [
        proposal(f"L{lv}", state="merged", at=lv, run=f"L{lv}-1", level=lv) for lv in (1, 2, 3, 4)
    ]
    runs = [
        ended(f"L{lv}-{n}", f"L{lv}", "merged", 5 * lv + n, nudges=2)
        for lv in (1, 2, 3, 4)
        for n in range(5)
    ]
    return runs, proposals


def test_a_fixed_rule_opens_no_goal_on_the_bet_a_composed_goal_holds(tmp_path: Path) -> None:
    """At the top level the follow-up rule asks for <project, median_nudges> while a composed
    goal on the same subject and metric is open: one bet, so one goal holds it."""
    store = FolioStore(tmp_path / "f.db")
    runs, proposals = _top()
    assert goals.review(store, "k", runs, proposals, NOW) is False
    said = goals.Sentence("project", "", "median_nudges", "at_most", 1, 10)
    assert goals.offer(store, "k", said, runs, proposals, NOW + 1, mode=2)["state"] == "open"
    (composed,) = _open(store)
    more = [ended(f"m{n}", "L4", "merged", composed.after_ms + 1 + n, nudges=4) for n in range(5)]
    # Without it, the fixed rule's own goal would open: a second project with no composed goal.
    alone = FolioStore(tmp_path / "g.db")
    assert goals.review(alone, "k", runs + more, proposals, NOW + 10) is True
    assert [g.kind for g in _open(alone)] == ["nudges"]
    goals.review(store, "k", runs + more, proposals, NOW + 10)
    assert [(g.kind, g.id) for g in _open(store)] == [("composed", composed.id)]


def test_a_fixed_rule_opens_no_goal_on_the_bet_a_waiting_goal_holds(tmp_path: Path) -> None:
    """A composed goal that waits for the seal holds its subject and metric against the fixed
    rules too: the follow-up goal does not open beside it, and the seal is no duplicate."""
    store = FolioStore(tmp_path / "f.db")
    runs, proposals = _top()
    said = goals.Sentence("project", "", "median_nudges", "at_most", 1, 10)
    waits = goals.offer(store, "k", said, runs, proposals, NOW, mode=1)
    assert waits["state"] == "waiting"
    more = [ended(f"m{n}", "L4", "merged", 100 + n, nudges=4) for n in range(5)]
    assert goals.review(store, "k", runs + more, proposals, NOW + 10) is False
    assert _open(store) == []
    sealed = goals.seal(store, "k", waits["id"], runs + more, proposals, NOW + 11)
    assert sealed["state"] == "open"


def test_a_fixed_source_rule_leaves_a_composed_source_goal_alone(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    runs, proposals = _top()
    ideas = [
        proposal(f"i{n}", source="idea", state=state, at=40 + n, run=f"i{n}" * (state == "merged"))
        for n, state in enumerate(["merged", "merged", "merged", "declined"])
    ]
    said = goals.Sentence("source", "idea", "bad_proposals", "at_most", 0, 4)
    opened = goals.offer(store, "k", said, runs, proposals + ideas, NOW, mode=2)
    assert opened["state"] == "open"
    (composed,) = _open(store)
    late = [
        proposal(f"j{n}", source="idea", state=state, at=composed.after_ms + 1 + n)
        for n, state in enumerate(["declined", "discarded"])
    ]
    goals.review(store, "k", runs, proposals + ideas + late, NOW + 10)
    keys = [goals.sentence_of(goal).key() for goal in _open(store)]
    assert keys == [("source", "idea", "bad_proposals")]


def _fallen() -> tuple[list[Run], list[Proposal], list[Run], list[Proposal]]:
    """A project at level 2 (its level-1 runs, the oldest first: f c c x c), then two more
    level-1 runs that fail (it falls to level 1) and two unwanted proposals from ``issue``
    (the source rule asks for a goal)."""
    proposals = [
        proposal("p1", state="merged", at=1, run="p1-10"),
        proposal("p2", state="merged", at=2, run="p2-1", level=2),
    ]
    runs = history("p1", "fccxc", start=10)
    fails = history("p1", "ff", start=2 * NOW)
    bad = [
        proposal(f"i{n}", source="issue", state=state, at=2 * NOW + 10 + n)
        for n, state in enumerate(["declined", "discarded"])
    ]
    return runs, proposals, fails, bad


#: The level-1 bet a composed goal may hold while the project is at level 2.
_LEVEL_ONE = goals.Sentence("project", "1", "clean_runs", "at_least", 4, 5)


def test_a_level_goal_the_project_fell_below_ends_by_the_goal_that_holds_its_bet(
    tmp_path: Path,
) -> None:
    """The project falls below the level goal's level while a composed goal already holds the
    bet the new level goal would make. That goal takes the old one's place: the old one ends
    superseded by it, and at most 2 goals stay open."""
    store = FolioStore(tmp_path / "f.db")
    runs, proposals, fails, bad = _fallen()
    goals.review(store, "k", runs, proposals, NOW)
    assert [(g.kind, g.subject) for g in _open(store)] == [("level", "2")]
    composed = goals.offer(store, "k", _LEVEL_ONE, runs, proposals, NOW + 1, mode=2)
    assert composed["state"] == "open"
    assert goals.review(store, "k", runs + fails, proposals + bad, NOW + 10) is True
    (level,) = store.goals("k", states=("superseded",))
    assert (level.subject, level.reason) == ("2", {"code": "level_fell", "by": composed["goal"]})
    assert sorted((g.kind, g.subject) for g in _open(store)) == [
        ("composed", "project:1"),
        ("source", "issue"),
    ]


def test_a_level_goal_the_project_fell_below_keeps_its_place_while_its_bet_waits(
    tmp_path: Path,
) -> None:
    """While the new level's bet waits for the seal, the old level goal keeps its place: no
    other goal takes it, so the seal finds room. Once set, the composed goal supersedes it."""
    store = FolioStore(tmp_path / "f.db")
    runs, proposals, fails, bad = _fallen()
    goals.review(store, "k", runs, proposals, NOW)
    waits = goals.offer(store, "k", _LEVEL_ONE, runs, proposals, NOW + 1, mode=1)
    assert waits["state"] == "waiting"
    runs, proposals = runs + fails, proposals + bad
    assert goals.review(store, "k", runs, proposals, NOW + 10) is False
    assert [(g.kind, g.subject) for g in _open(store)] == [("level", "2")]
    sealed = goals.seal(store, "k", waits["id"], runs, proposals, NOW + 11)
    assert sealed["state"] == "open"
    assert goals.review(store, "k", runs, proposals, NOW + 12) is True
    (level,) = store.goals("k", states=("superseded",))
    assert level.reason == {"code": "level_fell", "by": sealed["goal"]}
    assert sorted(g.kind for g in _open(store)) == ["composed", "source"]


# ------------------------------------------------------------------ every open goal counts


def _sixty_settled(store: FolioStore, start: int) -> None:
    """Sixty goals opened and ended after ``start``: more than any page of goals holds."""
    for n in range(60):
        goal = store.open_goal(
            Goal("", "k", "nudges", "", "median_nudges", 1, 5, "runs", opened_ms=start + n)
        )
        store.settle_goal(goal, "met", {"counted": 5, "value": 1}, start + n, reason={})


async def test_an_open_goal_opened_before_sixty_others_still_takes_its_place(
    tmp_path: Path,
) -> None:
    """A composed goal may stay open for hundreds of the project's runs while the other place
    opens and ends goals: it still counts, for the 2 places and as a duplicate."""
    store = FolioStore(tmp_path / "f.db")
    runs, proposals = _record()
    old = goals.offer(store, "k", _said(target=3), runs, proposals, NOW, mode=2)
    assert old["state"] == "open"
    _sixty_settled(store, NOW + 10)
    assert _code(goals.offer(store, "k", _said(target=4), runs, proposals, NOW + 100, mode=2)) == (
        "duplicate"
    )
    whole = _said("project", "", target=8, span=10)
    assert goals.offer(store, "k", whole, runs, proposals, NOW + 100, mode=2)["state"] == "open"
    third = _said(of=CELL_B, metric="corrected_runs", target=0, span=5)
    assert _code(goals.offer(store, "k", third, runs, proposals, NOW + 101, mode=2)) == "full"
    assert len(_open(store)) == goals.MAX_OPEN
    # No place is left: the model is not asked.
    idle = FakeAsk()
    project = Project(key="k", folder="/x", mode=2)
    assert await goals.compose_step(store, project, idle, NOW + 102, _facts) == 0
    assert idle.calls == []


def test_the_page_lists_an_open_goal_however_long_ago_it_opened(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    runs, proposals = _record()
    assert goals.offer(store, "k", _said(target=3), runs, proposals, NOW, mode=2)["state"] == (
        "open"
    )
    (goal,) = _open(store)
    _sixty_settled(store, NOW + 10)
    shown = goals.page(store, "k", runs, proposals)
    assert len(shown) == goals.PAGE_GOALS
    assert (shown[0]["id"], shown[0]["state"]) == (goal.id, "open")


def test_a_goal_that_ended_lately_is_a_duplicate_however_long_ago_it_opened(
    tmp_path: Path,
) -> None:
    store = FolioStore(tmp_path / "f.db")
    runs, proposals = _record()
    assert goals.offer(store, "k", _said(target=3), runs, proposals, NOW, mode=2)["state"] == (
        "open"
    )
    (goal,) = _open(store)
    _sixty_settled(store, NOW + 10)
    store.settle_goal(goal, "missed", {"counted": 5, "value": 1}, NOW + 200, reason={})
    soon = goals.offer(store, "k", _said(target=4), runs, proposals, NOW + 201, mode=2)
    assert soon == {"state": "refused", "reason": {"code": "duplicate", "of": goal.id}}


# ------------------------------------------------------------------ what the model is told


async def test_the_model_is_told_every_bet_it_may_not_make_again(tmp_path: Path) -> None:
    """The model sees each subject and metric a composed goal may not take, once, with why:
    an open goal, one that waits, one the person turned down, one that ended lately. A goal
    that ended DUPLICATE_MS ago or longer is no longer listed: it may be composed again."""
    start = 3 * goals.DUPLICATE_MS
    store = FolioStore(tmp_path / "f.db")
    project = Project(key="k", folder="/x", mode=1)
    runs, proposals = _record()
    for at in (start - goals.DUPLICATE_MS - 1, start - 20, start - 10):
        nudges = store.open_goal(Goal("", "k", "nudges", "", "median_nudges", 1, 5, "runs"))
        store.settle_goal(nudges, "met", {"counted": 5, "value": 1}, at, reason={})
    level = store.open_goal(Goal("", "k", "level", "1", "clean_runs", 3, 5, "runs"))
    store.settle_goal(level, "missed", {"counted": 5, "value": 1}, start - goals.DUPLICATE_MS)
    whole = _said("project", "", target=8, span=10)
    down = goals.offer(store, "k", whole, runs, proposals, start, mode=1)
    assert goals.discard(store, "k", down["id"], start) is True
    waits = goals.offer(store, "k", _said(target=3), runs, proposals, start, mode=1)
    ask = FakeAsk()
    assert await goals.compose_step(store, project, ask, start + 1, _facts) == 0
    told = [(g["subject"], g["of"], g["metric"], g["state"]) for g in ask.calls[-1][1]["goals"]]
    assert told == [
        ("cell", CELL_A, "clean_runs", "waiting"),
        ("project", "", "clean_runs", "turned_down"),
        ("project", "", "median_nudges", "met"),
    ]
    # Set, it is listed as open the next day.
    assert goals.seal(store, "k", waits["id"], runs, proposals, start + 2)["state"] == "open"
    again = start + 1 + goals.COMPOSE_EVERY_MS
    assert await goals.compose_step(store, project, ask, again, _facts) == 0
    told = [(g["subject"], g["of"], g["metric"], g["state"]) for g in ask.calls[-1][1]["goals"]]
    assert told[0] == ("cell", CELL_A, "clean_runs", "open") and len(told) == 3


# ------------------------------------------------------------------ rules of the counting


def test_a_source_subject_over_runs_counts_only_that_sources_runs(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    runs, proposals = _record()
    said = goals.Sentence("source", "scout", "clean_runs", "at_least", 4, 5)
    assert goals.offer(store, "k", said, runs, proposals, NOW, mode=2)["state"] == "open"
    (goal,) = _open(store)
    assert goal.baseline == {"counted": 5, "value": 2}  # cell A's last five: f f c f c
    later = [ended(f"s{n}", "pa", "merged", goal.after_ms + 1 + n) for n in range(2)]
    later += [ended(f"o{n}", "pb", "merged", goal.after_ms + 10 + n) for n in range(3)]
    assert goals.measure(goal, runs + later, proposals) == {"counted": 2, "value": 2}


def test_a_fixed_goal_never_gives_up_as_idle(tmp_path: Path) -> None:
    """Only a composed goal ends as subject_idle: the source goal for idea stays open however
    many of the project's proposals come from elsewhere while idea proposes nothing."""
    store = FolioStore(tmp_path / "f.db")
    runs, proposals = _record()
    proposals += [
        proposal("s1", source="idea", state="declined", at=30),
        proposal("s2", source="idea", state="discarded", at=31),
    ]
    goals.review(store, "k", runs, proposals, NOW)
    source = next(g for g in _open(store) if g.kind == "source")
    elsewhere = [
        proposal(f"e{n}", source="scout", state="merged", at=source.after_ms + 1 + n, run=f"e{n}")
        for n in range(goals.IDLE_WINDOWS * source.span)
    ]
    goals.review(store, "k", runs, proposals + elsewhere, NOW + 1)
    assert source.id in {g.id for g in _open(store)}
    assert store.goals("k", states=("given_up",)) == []


def test_a_missed_composed_goal_over_proposals_teaches_in_proposals(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    runs, proposals = _top()
    ideas = [
        proposal(f"i{n}", source="idea", state=state, at=40 + n, run=f"i{n}" * (state == "merged"))
        for n, state in enumerate(["merged", "merged", "merged", "declined"])
    ]
    said = goals.Sentence("source", "idea", "bad_proposals", "at_most", 0, 4)
    assert goals.offer(store, "k", said, runs, proposals + ideas, NOW, mode=2)["state"] == "open"
    (goal,) = _open(store)
    late = [
        proposal(f"j{n}", source="idea", state=state, at=goal.after_ms + 1 + n)
        for n, state in enumerate(["declined", "merged", "merged", "merged"])
    ]
    goals.review(store, "k", runs, proposals + ideas + late, NOW + 10)
    (lesson,) = [
        item["text"]
        for item in store.lessons("k", limit=10)
        if str(item["text"]).startswith("Folio missed its own goal composed")
    ]
    assert lesson == (
        "Folio missed its own goal composed for the source 'idea': bad_proposals was 1 over 4 "
        "proposals, the goal was at most 0."
    )


async def test_a_refused_first_sentence_leaves_the_third_unread(tmp_path: Path) -> None:
    """The call may write as many sentences as there is room for; whatever comes after them
    is never offered, even when one of them was refused."""
    store = FolioStore(tmp_path / "f.db")
    whole = {"subject": "project", "of": "", "metric": "clean_runs", "direction": "at_least"}
    ask = FakeAsk(
        {
            "goals": [
                _sentence(CELL_A, "lines_of_code", "at_least", 3),
                _sentence(CELL_A, "clean_runs", "at_least", 3),
                whole | {"target": 8, "window": 10},
            ]
        }
    )
    project = Project(key="k", folder="/x", mode=2)
    assert await goals.compose_step(store, project, ask, NOW, _facts) == 1
    assert [g.subject for g in _open(store)] == [f"cell:{CELL_A}"]


# ------------------------------------------------------------------ Folio's own work only


async def test_a_cell_of_the_persons_own_ideas_is_no_subject(tmp_path: Path) -> None:
    """The person's own ideas are theirs: no cell of them is a subject a goal may aim at,
    over proposals or over the runs that built them, and the model is shown none of them."""
    runs, proposals = _record()
    theirs = [
        proposal(f"m{n}", source="person", state=state, at=40 + n, run=f"m{n}-run")
        for n, state in enumerate(["declined", "discarded", "merged", "declined", "merged"])
    ]
    built = [ended(f"m{n}-run", f"m{n}", "merged", 40 + n) for n in range(5)]
    runs, proposals = runs + built, proposals + theirs
    assert goals.known("cell", runs, proposals) == {CELL_A, CELL_B}
    store = FolioStore(tmp_path / "f.db")
    for metric, target in (("bad_proposals", 2), ("clean_runs", 3)):
        said = _said("cell", "person/fix/1", metric, target=target, span=5)
        result = goals.offer(store, "k", said, runs, proposals, NOW, mode=2)
        assert result["reason"] == {
            "code": "subject_unknown",
            "subject": "cell",
            "of": "person/fix/1",
        }
    ask = FakeAsk()
    project = Project(key="k", folder="/x", mode=2)
    assert await goals.compose_step(store, project, ask, NOW, lambda key: (runs, proposals)) == 0
    ((_instruction, shown),) = ask.calls
    assert {cell["cell"] for cell in shown["cells"]} == {CELL_A, CELL_B}
    assert shown["project"]["decided_proposals"] == 2


def test_a_project_goal_over_proposals_counts_no_idea_of_the_persons(tmp_path: Path) -> None:
    """The fixed rules never counted the person's own ideas against Folio, and a project-wide
    goal over proposals does not either: its baseline and its window hold Folio's own."""
    runs, proposals = _record()
    own = [
        proposal(f"o{n}", source="scout", state=state, at=30 + n, run=f"o{n}-run")
        for n, state in enumerate(["merged", "declined", "merged", "merged", "merged"])
    ]
    theirs = [proposal(f"m{n}", source="person", state="discarded", at=40 + n) for n in range(5)]
    proposals += own + theirs
    store = FolioStore(tmp_path / "f.db")
    said = _said("project", "", "bad_proposals", target=0, span=5)
    assert goals.offer(store, "k", said, runs, proposals, NOW, mode=2)["state"] == "open"
    (goal,) = _open(store)
    assert goal.baseline == {"counted": 5, "value": 1}
    later = [
        proposal(f"l{n}", source="person", state="declined", at=goal.after_ms + 1 + n)
        for n in range(3)
    ]
    later += [
        proposal(f"s{n}", source="issue", state="merged", at=goal.after_ms + 10 + n, run=f"s{n}")
        for n in range(2)
    ]
    assert goals.measure(goal, runs, proposals + later) == {"counted": 2, "value": 0}


# ------------------------------------------------------------------ what waits is what is set


def test_a_waiting_goal_carries_every_guardrail_it_is_set_with(tmp_path: Path) -> None:
    """The person sees, before the seal, exactly the guardrails the seal opens the goal with:
    the registry's for its metric first, then any the sentence named."""
    store = FolioStore(tmp_path / "f.db")
    runs, proposals = _record()
    bare = _said(target=3)
    named = _said("project", "", target=8, span=10, guardrails=("corrected_runs",))
    for said in (bare, named):
        assert goals.offer(store, "k", said, runs, proposals, NOW, mode=1)["state"] == "waiting"
    shown = goals.waiting_page(store, "k", NOW)
    assert [item["sentence"]["guardrails"] for item in shown] == [
        ["median_nudges"],
        ["median_nudges", "corrected_runs"],
    ]
    for item in shown:
        sealed = goals.seal(store, "k", item["id"], runs, proposals, NOW + 1)
        (goal,) = [g for g in _open(store) if g.id == sealed["goal"]]
        assert [rail["metric"] for rail in goal.guardrails] == item["sentence"]["guardrails"]


# ------------------------------------------------------------------ the serving loop


@pytest.mark.parametrize("held", ["steps", "store"])
async def test_composing_waits_for_no_lock_on_the_serving_loop(tmp_path: Path, held: str) -> None:
    """The composing step runs on the server's own loop (ADR-0049): while another thread
    holds the goal steps' lock (a review, a seal) or the store's own, the loop keeps serving
    and the step waits in a worker thread."""
    store = FolioStore(tmp_path / "f.db")
    project = Project(key="k", folder="/x", mode=2)
    ask = FakeAsk({"goals": [_sentence(CELL_A, "clean_runs", "at_least", 3)]})
    lock = goals._step(store) if held == "steps" else store._lock
    taken, release = threading.Event(), threading.Event()

    def hold() -> None:
        with lock:
            taken.set()
            release.wait(6)

    holder = threading.Thread(target=hold)
    holder.start()
    assert taken.wait(5)
    step = asyncio.create_task(goals.compose_step(store, project, ask, NOW, _facts))
    gaps: list[float] = []
    last = time.monotonic()
    for _ in range(30):
        await asyncio.sleep(0.01)
        gaps.append(time.monotonic() - last)
        last = time.monotonic()
    waited = not step.done()
    release.set()
    assert await step == 1
    holder.join(6)
    assert max(gaps) < 2.0, f"the serving loop stood still for {max(gaps):.2f} s"
    assert waited, "the step waits for the lock, in a worker thread"


# ------------------------------------------------------------------ the limits the docs state


@pytest.mark.parametrize(
    ("span", "target", "reason"),
    [
        (2, 1, {"code": "window", "span": 2, "min": 3, "max": 10}),
        (3, 2, None),
        (10, 6, None),
        (11, 6, {"code": "window", "span": 11, "min": 3, "max": 10}),
    ],
)
def test_a_composed_window_is_3_to_10(
    tmp_path: Path, span: int, target: int, reason: dict[str, Any] | None
) -> None:
    """docs/folio.md: a window below 3 or above 10 is refused. Cell A has 10 runs: 1 of its
    last 3 merged as built, 4 of its last 10."""
    result = _offer(FolioStore(tmp_path / "f.db"), _said(target=target, span=span))
    assert result.get("reason") == reason
    assert result["state"] == ("refused" if reason else "open")


async def test_a_project_is_asked_to_compose_at_most_once_a_day(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    project = Project(key="k", folder="/x", mode=2)
    ask = FakeAsk()
    day = 86_400_000
    for at, asked in ((NOW, 1), (NOW + day - 1, 1), (NOW + day, 2)):
        assert await goals.compose_step(store, project, ask, at, _facts) == 0
        assert len(ask.calls) == asked, at


async def test_a_project_is_asked_to_compose_from_10_settled_runs(tmp_path: Path) -> None:
    project = Project(key="k", folder="/x", mode=2)
    for settled, asked in ((9, 0), (10, 1)):
        ask = FakeAsk()

        def first(key: str, n: int = settled) -> tuple[list[Run], list[Proposal]]:
            runs, proposals = _record()
            return runs[:n], proposals

        store = FolioStore(tmp_path / f"{settled}.db")
        assert await goals.compose_step(store, project, ask, NOW, first) == 0
        assert len(ask.calls) == asked, settled


def test_a_composed_goal_waits_14_days_for_the_seal(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    assert _offer(store, _said(target=3), mode=1)["state"] == "waiting"
    fourteen_days = 14 * 86_400_000
    assert len(goals.waiting_page(store, "k", NOW + fourteen_days - 1)) == 1
    assert goals.waiting_page(store, "k", NOW + fourteen_days) == []


def test_a_folder_holds_every_run_that_changed_a_file_under_it(tmp_path: Path) -> None:
    """A folder subject is every folder above a changed file, at any depth and whatever the
    separator; a file at the root is under no folder, and a file is no folder."""
    runs, proposals = _record()
    runs[0].data["changed"] = ["src/app/main.py", "README.md"]
    runs[1].data["changed"] = ["\\docs\\guide\\intro.md", "src/b.py"]
    runs[2].data["changed"] = ["/src/app/c.py"]
    assert goals.known("folder", runs, proposals) == {"src/", "src/app/", "docs/", "docs/guide/"}
    store = FolioStore(tmp_path / "f.db")
    # Its three runs, c x c: 2 of 3 merged as built.
    said = goals.Sentence("folder", "src/", "clean_runs", "at_least", 3, 3)
    assert goals.offer(store, "k", said, runs, proposals, NOW, mode=2)["state"] == "open"
    (goal,) = _open(store)
    later = [ended(f"z{n}", "pb", "merged", goal.after_ms + 1 + n) for n in range(3)]
    for run, path in zip(later, ("src/app/deep/x.py", "srcs/y.py", "app/src/z.py"), strict=True):
        run.data["changed"] = [path]
    assert goals.measure(goal, runs + later, proposals) == {"counted": 1, "value": 1}


async def test_the_model_is_told_every_bet_it_may_not_take_however_many(tmp_path: Path) -> None:
    """Twenty goals on twenty subjects ended within 14 days: the model is told all twenty, so
    it never composes one of them again for want of being told."""
    store = FolioStore(tmp_path / "f.db")
    for n in range(20):
        goal = store.open_goal(
            Goal("", "k", "composed", f"folder:src/m{n}/", "clean_runs", 3, 5, "runs")
        )
        store.settle_goal(goal, "missed", {"counted": 5, "value": 1}, NOW - n, reason={})
    ask = FakeAsk()
    assert await goals.compose_step(store, Project(key="k", folder="/x"), ask, NOW, _facts) == 0
    told = {g["of"] for g in ask.calls[-1][1]["goals"]}
    assert told == {f"src/m{n}/" for n in range(20)}

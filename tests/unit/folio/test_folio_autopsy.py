"""Why a goal was missed: the causes the counts name, a scripted reviewer, and what each
cause decides (``dodaios/folio/autopsy.py``). No model and no network: the reviewer is a
script, or its seats are listed by the test."""

from __future__ import annotations

import ast
import asyncio
import importlib
import importlib.util
import inspect
import json
import re
import sqlite3
import threading
from dataclasses import replace
from fractions import Fraction
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.folio import autopsy, capability, capacity, choice, goals, record
from dodaios.folio import store as store_mod
from dodaios.folio.autopsy import Case
from dodaios.folio.store import FolioStore, Goal, Proposal, Run
from dodaios.folio.supervisor import CLI_KEPT_FAILING, TURN_ERROR
from dodaios.self_build import brain
from dodaios.self_build.brain import Seat
from dodaios.self_build.code import seat as code_seat
from dodaios.self_change import surfaces
from dodaios.self_change.surfaces import Surface
from dodaios.ui.web.folio_routes import router

from .test_folio_learning import ended, history, keep, proposal, reviewed
from .test_folio_runs import build_mul, ready
from .world import World, make_world

#: The moment the goal opened: runs before it are its baseline, runs after it its window.
OPENED = 50
#: The repository.
ROOT = Path(__file__).resolve().parents[3]
#: When the goal's window is judged.
NOW = 1_000
#: What the window's failed runs left as their note.
FAILED = (
    "no progress after 3 follow-up orders: the tests in test_mul.py still fail",
    "asked more than 4 questions",
    "the change removed calc.add, which three callers still import",
    "no progress after 3 follow-up orders: the work is not finished",
    "the check of the result found something: mul(2, 3) returned 5",
)
#: A passage of the third run's note: the quote a sound reviewer gives.
QUOTE = "removed calc.add, which three callers"
#: The coding agent's provider the runs were built with, the background seat its coding CLI
#: bills (recorded on each run when it started), and the seat that reviews them.
BUILDER, BUILT_ON, REVIEWER = "builders-cli", "builders-plan", "second-seat"
#: What every test config reads: the person's language.
CONFIG = SimpleNamespace(ui=SimpleNamespace(language="en"))


class Reviewer:
    """A scripted reviewer: the same answer on the same seat for every case, or no seat."""

    def __init__(self, answer: dict[str, Any] | None, seat: str = REVIEWER) -> None:
        self.answer, self.seat = answer, seat
        self.cases: list[Case] = []

    async def __call__(self, case: Case) -> tuple[dict[str, Any], str] | None:
        self.cases.append(case)
        return None if self.answer is None else (self.answer, self.seat)


def _run(
    ident: str,
    state: str,
    at: int,
    *,
    note: str = "",
    summary: str = "",
    corrected: bool = False,
    nudges: int = 0,
) -> Run:
    data = {
        "corrected": corrected,
        "nudges": nudges,
        "provider": BUILDER,
        "seat": BUILT_ON,
        "summary": summary,
    }
    return Run(
        id=ident, proposal="p", project="k", state=state, data=data, note=note, updated_ms=at
    )


def _before(marks: str) -> list[Run]:
    """Level-1 runs before the goal, the oldest first: ``c`` clean, ``f`` failed."""
    states = {"c": "merged", "f": "failed"}
    return [_run(f"b{n}", states[mark], 10 + n) for n, mark in enumerate(marks)]


def _failed(start: int = 100, name: str = "w", nudges: int = 0) -> list[Run]:
    """Five failed level-1 runs after the goal, each with its note."""
    return [
        _run(f"{name}{n}", "failed", start + n, note=FAILED[n], nudges=nudges) for n in range(5)
    ]


def _goal(store: FolioStore, before: list[Run]) -> Goal:
    """A level-1 goal (three clean runs of the next five) that counted ``before``."""
    clean = sum(1 for run in before if run.state == "merged")
    return store.open_goal(
        Goal(
            id="",
            project="k",
            kind="level",
            subject="1",
            metric="clean_runs",
            target=3,
            span=5,
            unit="runs",
            baseline={"counted": len(before), "value": clean},
            after_ms=OPENED,
            opened_ms=OPENED,
            trigger={"kind": "below_top_level", "runs": [], "proposals": []},
            guardrails=[{"metric": "median_nudges", "baseline": {"counted": 5, "value": 0.0}}],
        )
    )


def _ended(store: FolioStore, goal: Goal) -> Goal:
    (found,) = [g for g in store.goals("k") if g.id == goal.id]
    return found


def _far_behind(store: FolioStore) -> tuple[Goal, list[Run], list[Proposal]]:
    """Ten clean runs before the goal, five failures after it: at the baseline's rate (10 of
    10) no window is this low, so the counts cannot explain the miss."""
    before = _before("c" * 10)
    return _goal(store, before), [*before, *_failed()], [proposal("p")]


def _waits(
    store: FolioStore, runs: list[Run], proposals: list[Proposal], now: int = NOW
) -> list[goals.Waiting]:
    """What ``Folio.learn`` leaves for the reviewer: the missed goals the counts cannot
    explain, each with the numbers it ends with and its window's runs."""
    waiting: list[goals.Waiting] = []
    reviewed(store, runs, proposals, now, waiting=waiting)
    return waiting


def _diagnose(
    store: FolioStore, goal: Goal, runs: list[Run], proposals: list[Proposal] | None = None
) -> autopsy.Finding | None:
    """The cause the counts name for ``goal`` once ``folio.db`` holds ``runs``."""
    keep(store, runs, proposals or [proposal("p")])
    return goals.diagnose(store, goal, goals.window(store, goal))


def _branch(store: FolioStore, path: Path) -> FolioStore:
    """A copy of ``folio.db`` as it stands: another history from here on."""
    conn, lock = store.database()
    copy = sqlite3.connect(path)
    with lock:
        conn.backup(copy)
    copy.close()
    return FolioStore(path)


async def _autopsy(
    store: FolioStore,
    runs: list[Run],
    proposals: list[Proposal],
    reviewer: Reviewer,
    now: int = NOW,
) -> tuple[Goal, Goal | None]:
    """What ``Folio.learn`` then ``Folio.autopsies`` do: the miss waits, its reviewer is asked,
    the goal ends with the cause. ``(the missed goal, the follow-up it opened)``."""
    ((goal, result, window),) = _waits(store, runs, proposals, now)
    found = autopsy.case(store, goal, result, window)
    finding = await autopsy.examine(found, reviewer)
    follow = goals.settle_missed(store, goal, finding, now, result=result)
    return _ended(store, goal), follow


def _answer(cause: str, run: str = "w2", quote: str = QUOTE) -> dict[str, Any]:
    return {
        "cause": cause,
        "evidence": [{"run": run, "quote": quote}],
        "why": "The proposal asked to rename a function its callers still use.",
    }


#: What the cause of a miss is read through, and the writers of the facts it judges.
JUDGED_BY = (
    "autopsy",
    "goals",
    "record",
    "capability",
    "store",
    "loop",
    "context",
    "capacity",
    "supervisor",
    "builder",
    "review",
)


@pytest.mark.parametrize("name", JUDGED_BY)
def test_a_learner_cannot_move_the_bar_a_missed_goal_is_judged_by(name: str) -> None:
    path = f"dodaios/folio/{name}.py"
    assert surfaces.is_kernel_path(path)
    assert surfaces.core_reasons(Surface.CODE, "x", "text", (path,))


#: The modules outside the kernel that the verdict's modules import, through kernel modules
#: only, each named in docs/folio.md with what it can change.
OUTSIDE_THE_KERNEL = (
    "dodaios/agent_accounts.py",
    "dodaios/agent_chat/activity_recovery.py",
    "dodaios/agent_chat/blob_offload.py",
    "dodaios/agent_chat/catalog.py",
    "dodaios/agent_chat/events.py",
    "dodaios/agent_chat/factory_orders.py",
    "dodaios/agent_chat/handoff_store.py",
    "dodaios/agent_chat/lead.py",
    "dodaios/agent_chat/ollama_coding.py",
    "dodaios/agent_chat/permissions.py",
    "dodaios/agent_chat/runner_api.py",
    "dodaios/agent_chat/runner_cli/__init__.py",
    "dodaios/agent_chat/service.py",
    "dodaios/agent_chat/session_reader.py",
    "dodaios/agent_chat/store_schema.py",
    "dodaios/agent_chat/store_search.py",
    "dodaios/agent_chat/store_selection.py",
    "dodaios/agent_chat/store_thread_prs.py",
    "dodaios/agent_chat/thread_groups.py",
    "dodaios/agent_chat/thread_marks.py",
    "dodaios/agent_chat/turn_errors.py",
    "dodaios/agent_usage.py",
    "dodaios/agentic_ide/git_local.py",
    "dodaios/agentic_ide/git_ops.py",
    "dodaios/agentic_ide/github_link.py",
    "dodaios/agentic_ide/session_branches.py",
    "dodaios/brain/action_honesty.py",
    "dodaios/brain/background_policy.py",
    "dodaios/brain/ollama_inventory.py",
    "dodaios/brain/resolver.py",
    "dodaios/brain/streaming.py",
    "dodaios/brain/task_seats.py",
    "dodaios/briefs/repo_facts.py",
    "dodaios/briefs/repo_reader.py",
    "dodaios/claude_auth_state.py",
    "dodaios/claude_quota_state.py",
    "dodaios/cli_ctl/client.py",
    "dodaios/codex_auth_state.py",
    "dodaios/codex_quota_state.py",
    "dodaios/core/app_call.py",
    "dodaios/core/branding.py",
    "dodaios/core/chat_turn.py",
    "dodaios/core/coding_plan.py",
    "dodaios/core/config.py",
    "dodaios/core/delegation.py",
    "dodaios/core/git_safe.py",
    "dodaios/core/paths.py",
    "dodaios/core/process_tree.py",
    "dodaios/core/process_utils.py",
    "dodaios/core/protocols.py",
    "dodaios/core/runtime_refs.py",
    "dodaios/core/sqlite_tuning.py",
    "dodaios/core/tool_read_only.py",
    "dodaios/core/trigger_context.py",
    "dodaios/i18n/__init__.py",
    "dodaios/mcp/dodaios_tools_server.py",
    "dodaios/mcp/env_isolation.py",
    "dodaios/memory/learning/guard.py",
    "dodaios/orchestrator/jobs.py",
    "dodaios/plugins/tool/connected_operations.py",
    "dodaios/providers/catalog.py",
    "dodaios/providers/families.py",
    "dodaios/self_build/code/brief.py",
    "dodaios/self_build/code/gitcmd.py",
    "dodaios/self_build/code/runner.py",
    "dodaios/skills/authoring/draft_writer.py",
    "dodaios/skills/creator_service.py",
    "dodaios/society/coding_threads.py",
    "dodaios/society/inherit.py",
    "dodaios/society/roster.py",
    "dodaios/workspace/agents.py",
)


def _imports(module: ModuleType) -> set[str]:
    """The ``dodaios`` modules ``module`` imports anywhere in it, also inside a function."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(inspect.getsource(module))):
        if isinstance(node, ast.Import):
            named = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = importlib.util.resolve_name(
                "." * node.level + (node.module or ""), module.__package__
            )
            named = [
                f"{base}.{alias.name}"
                if importlib.util.find_spec(base) is not None and _is_module(f"{base}.{alias.name}")
                else base
                for alias in node.names
            ]
        else:
            continue
        found.update(n for n in named if n.startswith("dodaios.") and n != module.__name__)
    return found


def _is_module(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except ModuleNotFoundError:  # a name in a module, not a module of a package
        return False


def _folio_doc() -> str:
    """``docs/folio.md``, where the modules outside the kernel are named."""
    return (ROOT / "docs" / "folio.md").read_text(encoding="utf-8")


def _path(name: str) -> str:
    module = importlib.import_module(name)
    return name.replace(".", "/") + ("/__init__.py" if hasattr(module, "__path__") else ".py")


def test_every_module_a_verdict_reads_through_is_kernel_or_named() -> None:
    """Every module ``autopsy`` and ``goals`` import, inside functions too, and every module
    those import in turn while they are kernel paths, is a kernel path; the modules outside
    the kernel this walk reaches (where it stops) are exactly :data:`OUTSIDE_THE_KERNEL`,
    and docs/folio.md names each with what it can change."""
    seen: set[str] = set()
    outside: set[str] = set()
    todo = [autopsy.__name__, goals.__name__]
    while todo:
        name = todo.pop()
        if name in seen:
            continue
        seen.add(name)
        path = _path(name)
        if surfaces.is_kernel_path(path):
            todo.extend(_imports(importlib.import_module(name)))
        else:
            outside.add(path)
    kernel = {_path(name) for name in seen} - outside
    assert {
        "dodaios/folio/store.py",
        "dodaios/folio/capacity.py",
        "dodaios/core/redact.py",
        "dodaios/self_build/brain.py",
        "dodaios/self_build/code/seat.py",
    } <= kernel, "the walk reaches the store, the mask, the seats and their import inside ask"
    assert sorted(outside) == sorted(OUTSIDE_THE_KERNEL)
    named = _folio_doc()
    for path in OUTSIDE_THE_KERNEL:
        short = path.removeprefix("dodaios/").removesuffix("__init__.py")
        assert f"`{short}`" in named, path


def test_the_seat_a_run_bills_is_read_from_kernel_code() -> None:
    """The reviewer never sits on the seat that built a run: which seat a coding CLI bills
    (``SEATS``) is recorded on each run when it starts, from a file no learner changes."""
    path = "dodaios/self_build/code/seat.py"
    assert surfaces.is_kernel_path(path)
    assert surfaces.core_reasons(Surface.CODE, "x", "text", (path,))


# ------------------------------------------------------------------ by counts


def test_below_is_the_lower_tail_of_the_binomial_distribution_at_the_baselines_rate() -> None:
    # The worst window of each kind of goal against the best baseline it can open with.
    assert autopsy.below(0, 5, Fraction(3, 5)) == pytest.approx(32 / 3125), "level: 1 in 98"
    assert autopsy.below(0, 4, Fraction(2, 4)) == pytest.approx(1 / 16), "source: 1 in 16"
    assert autopsy.below(0, 5, Fraction(2, 5)) == pytest.approx(243 / 3125), "nudges: 1 in 13"
    assert autopsy.below(1, 5, Fraction(3, 5)) == pytest.approx(272 / 3125)
    assert autopsy.below(2, 5, Fraction(3, 5)) == pytest.approx(992 / 3125)
    assert autopsy.below(3, 5, Fraction(0)) == 1.0, "nothing went well before: nor now"
    assert autopsy.below(4, 5, Fraction(1)) == 0.0, "everything went well before"
    assert autopsy.below(5, 5, Fraction(1)) == 1.0


def test_a_miss_within_what_the_runs_before_explain_is_chance_and_teaches_nothing(
    tmp_path: Path,
) -> None:
    store = FolioStore(tmp_path / "f.db")
    before = _before("cccff")
    goal = _goal(store, before)
    window = [_run("w0", "merged", 100), _run("w1", "merged", 101), *_failed(102, "v")[:3]]
    reviewer = Reviewer(_answer("execution"))

    assert _waits(store, [*before, *window], [proposal("p")]) == []
    missed = _ended(store, goal)
    assert missed.state == "missed"
    # Two of five against three of five before: at that rate a window this low turns up in
    # about one window of three.
    assert missed.reason == {
        "code": "target_missed",
        "cause": "chance",
        "by": "counts",
        "counts": {
            "window": {"value": 2, "of": 5},
            "before": {"value": 3, "of": 5},
            "too_few": False,
        },
    }
    assert store.lessons("k") == [], "chance never writes a lesson"
    assert reviewer.cases == [], "chance is a matter of counts: nobody is asked"


def test_too_few_runs_before_the_goal_is_chance(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    before = _before("cc")
    goal = _goal(store, before)
    assert _waits(store, [*before, *_failed()], [proposal("p")]) == []
    missed = _ended(store, goal)
    assert missed.reason["cause"] == "chance"
    assert missed.reason["counts"] == {
        "window": {"value": 0, "of": 5},
        "before": {"value": 2, "of": 2},
        "too_few": True,
    }
    assert store.lessons("k") == []


def test_a_miss_far_behind_the_runs_before_waits_for_its_reviewer(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    goal, runs, proposals = _far_behind(store)

    (waiting,) = _waits(store, runs, proposals)
    assert _ended(store, goal).state == "open", "the counts cannot tell: it waits"
    assert waiting[0].id == goal.id
    assert (waiting[1]["counted"], waiting[1]["value"]) == (5, 0)
    assert [run.id for run in waiting[2]] == ["w0", "w1", "w2", "w3", "w4"]
    assert [g.kind for g in store.goals("k", states=("open",))] == ["level"], "its place is held"

    # Without a reviewer the same miss ends at once, as not examined.
    reviewed(store, runs, proposals, NOW + 1)
    missed = _ended(store, goal)
    assert missed.state == "missed"
    (lesson,) = store.lessons("k")
    reason = dict(missed.reason)
    assert reason.pop("lesson") == lesson["text"], "the goal names the lesson it left"
    assert reason == {"code": "target_missed", "cause": "not_examined", "missing": "no_reviewer"}
    assert "0 of 5 level-1 runs merged unchanged" in lesson["text"]
    assert "Why:" not in lesson["text"], "no cause was proved"


@pytest.mark.parametrize("before", [10, 0])
def test_a_window_behind_a_coding_cli_that_kept_failing_is_the_surroundings(
    tmp_path: Path, before: int
) -> None:
    """Checked before chance: with nothing before the goal, chance would explain it too."""
    store = FolioStore(tmp_path / "f.db")
    earlier = _before("c" * before)
    goal = _goal(store, earlier)
    held = _run("h", "stopped", 99, note=f"{CLI_KEPT_FAILING}the process exited with code 1")
    assert _waits(store, [*earlier, held, *_failed()], [proposal("p")]) == []
    missed = _ended(store, goal)
    assert missed.reason == {
        "code": "target_missed",
        "cause": "surroundings",
        "by": "counts",
        "counts": {"hit": {"value": 5, "of": 5}},
        "runs": ["h"],
    }
    assert store.lessons("k") == [], "the surroundings never write a lesson"


def test_a_usage_limit_is_not_the_surroundings(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    goal, runs, proposals = _far_behind(store)
    held = _run("h", "stopped", 99, note="the coding CLI stopped: usage limit reached")
    assert [w[0].id for w in _waits(store, [*runs, held], proposals)] == [goal.id]
    assert _ended(store, goal).state == "open", "it waits for its reviewer"


def test_turns_that_ended_in_errors_of_the_coding_cli_are_the_surroundings(
    tmp_path: Path,
) -> None:
    store = FolioStore(tmp_path / "f.db")
    before = _before("c" * 10)
    goal = _goal(store, before)
    crashed = f"no progress after 3 follow-up orders: {TURN_ERROR}connection reset by peer"
    window = [
        _run("w0", "failed", 100, note=FAILED[0]),
        _run("w1", "failed", 101, note=crashed),
        _run("w2", "failed", 102, note=FAILED[2]),
        _run("w3", "merged", 103),
        _run("w4", "failed", 104, note=FAILED[4]),
    ]
    assert _waits(store, [*before, *window], [proposal("p")]) == []
    missed = _ended(store, goal)
    # The merge of w3 ends the broken stretch: three of five ended in it.
    assert missed.reason["cause"] == "surroundings"
    assert missed.reason["counts"] == {"hit": {"value": 3, "of": 5}}
    assert missed.reason["runs"] == ["w1"]


def test_less_than_half_the_window_in_a_broken_stretch_is_not_the_surroundings(
    tmp_path: Path,
) -> None:
    store = FolioStore(tmp_path / "f.db")
    before = _before("c" * 10)
    goal = _goal(store, before)
    crashed = f"no progress after 3 follow-up orders: {TURN_ERROR}connection reset by peer"
    window = [
        _run("w0", "failed", 100, note=FAILED[0]),
        _run("w1", "failed", 101, note=crashed),
        _run("w2", "merged", 102),
        _run("w3", "failed", 103, note=FAILED[3]),
        _run("w4", "failed", 104, note=FAILED[4]),
    ]
    runs = [*before, *window]
    assert autopsy.surroundings(window, runs, goal.after_ms) is None, "two of five: merge"
    assert [w[0].id for w in _waits(store, runs, [proposal("p")])] == [goal.id]
    assert _ended(store, goal).state == "open", "one clean of five against ten of ten"


@pytest.mark.parametrize(
    ("broken", "cause"),
    [
        ("held at 13", None),
        ("b3", None),
        ("b4", None),
        ("held at 16", "surroundings"),
    ],
    ids=[
        "held-before-the-goal",
        "turn-errors-in-the-baseline",
        "turn-errors-in-the-run-the-goal-opened-on",
        "held-after-the-goal-opened",
    ],
)
def test_a_run_that_broke_before_the_goal_opened_says_nothing_about_its_window(
    tmp_path: Path, broken: str, cause: str | None
) -> None:
    """3 clean of the last 5, the best record below a level, with a coding CLI that broke
    after the last merge: Folio opens the level goal from it itself, counted from the moment
    the fifth run settled. Five ordinary failures follow, with no merge between. A run that
    broke before the goal opened, the last one its baseline counted included, did nothing to
    that window: the miss waits for its reviewer. One that broke after it opened breaks the
    window's stretch."""
    store = FolioStore(tmp_path / "f.db")
    crashed = f"no progress after 3 follow-up orders: {TURN_ERROR}connection reset by peer"
    held = f"{CLI_KEPT_FAILING}the process exited with code 1"
    notes = {"b3": FAILED[1], "b4": FAILED[1], broken: crashed}
    before = [*_before("ccc"), _run("b3", "failed", 14, note=notes["b3"])]
    before.append(_run("b4", "failed", 15, note=notes["b4"]))
    early = [_run("h", "stopped", 13, note=held)] if broken == "held at 13" else []
    assert reviewed(store, [*before, *early], [proposal("p")], 15)
    (goal,) = store.goals("k", states=("open",))
    assert (goal.baseline, goal.after_ms) == ({"counted": 5, "value": 3}, 15)

    late = [_run("h", "stopped", 16, note=held)] if broken == "held at 16" else []
    runs = [*before, *early, *late, *_failed()]
    found = _diagnose(store, goal, runs)
    if cause is None:
        assert found is None, "0 of 5 after 3 of 5 is for the reviewer"
        (waiting,) = _waits(store, runs, [proposal("p")])
        assert waiting[0].id == goal.id
    else:
        assert found is not None
        assert (found.cause, found.runs) == (cause, ("h",))
        assert found.counts == {"hit": {"value": 5, "of": 5}}


@pytest.mark.parametrize("at", [45, OPENED], ids=["before-the-goal", "when-the-goal-opened"])
def test_a_run_that_broke_before_a_source_goal_opened_breaks_no_stretch_of_its_window(
    tmp_path: Path, at: int
) -> None:
    """A source goal's window is proposals decided after it opened; the run of one of them
    ended before (its proposal was decided later). A coding CLI that kept failing held a run
    after that run and no later than the goal opened, with nothing got through the judge in
    between: the stretch runs on into the window, but the held run broke it before the goal
    opened, so it did nothing to the window. The miss, all four declined after four merged,
    is for the reviewer."""
    store = FolioStore(tmp_path / "f.db")
    before = [_scout(f"b{n}", "merged", 10 + n) for n in range(4)]
    goal = store.open_goal(
        Goal(
            id="",
            project="k",
            kind="source",
            subject="scout",
            metric="bad_proposals",
            target=1,
            span=4,
            unit="proposals",
            baseline={"counted": 4, "value": 0},
            after_ms=OPENED,
            opened_ms=OPENED,
        )
    )
    window = [_scout(f"s{n}", "declined", 100 + n, run=f"r{n}") for n in range(4)]
    runs = [_run("r0", "declined", 40), *(_run(f"r{n}", "declined", 100 + n) for n in (1, 2, 3))]
    held = _run("h", "stopped", at, note=f"{CLI_KEPT_FAILING}the process exited with code 1")
    assert _diagnose(store, goal, [*runs, held], [*before, *window]) is None


def test_a_broken_stretch_follows_the_moment_runs_ended_not_their_ids(tmp_path: Path) -> None:
    """Run ids are random: they say nothing of when a run ended. A run held at 60 because its
    coding CLI kept failing ("z1"), then a merge at 61 ("a1"): the merge ends that stretch,
    and the five failures after it are ordinary. In the order of their ids the merge would
    come first and the held run last, in the stretch of the failures."""
    store = FolioStore(tmp_path / "f.db")
    before = _before("c" * 10)
    goal = _goal(store, before)
    held = _run("z1", "stopped", 60, note=f"{CLI_KEPT_FAILING}the process exited with code 1")
    runs = [*before, held, _run("a1", "merged", 61), *_failed()]
    assert autopsy.surroundings(_failed(), runs, goal.after_ms) is None
    assert _diagnose(store, goal, runs) is None, "for the reviewer"

    unmerged = [run for run in runs if run.id != "a1"]
    found = autopsy.surroundings(_failed(), unmerged, goal.after_ms)
    assert found is not None
    assert (found.runs, found.counts) == (("z1",), {"hit": {"value": 5, "of": 5}})


def test_a_level_goal_folio_opened_reaches_its_reviewer_when_its_window_falls_far_below(
    tmp_path: Path,
) -> None:
    """The best record a project below a level can have is 3 clean of its last 5 (2 failed
    keep it there). Folio opens the level goal from it itself; a window of 0 of 5 turns up
    once in 98 windows at that rate, so the counts do not explain it and the reviewer is
    asked. A window of 1 of 5 turns up once in 11: chance."""
    store = FolioStore(tmp_path / "f.db")
    before = _before("cfcfc")
    # The pass in which the fifth run settled opens the goal: that run ended at the moment
    # the goal counts from, and it is part of the baseline.
    assert reviewed(store, before, [proposal("p")], before[-1].updated_ms)
    (goal,) = store.goals("k", states=("open",))
    assert (goal.kind, goal.subject, goal.baseline) == ("level", "1", {"counted": 5, "value": 3})
    assert goal.after_ms == before[-1].updated_ms

    other = _branch(store, tmp_path / "g.db")
    runs = [*before, *_failed()]
    assert _diagnose(store, goal, runs) is None
    (waiting,) = _waits(store, runs, [proposal("p")])
    assert waiting[0].id == goal.id, "0 of 5 after 3 of 5 waits for its reviewer"

    one = [_run("w0", "merged", 100), *_failed(101, "v")[:4]]
    found = _diagnose(other, goal, [*before, *one])
    assert found is not None and found.cause == "chance"
    assert found.counts == {
        "window": {"value": 1, "of": 5},
        "before": {"value": 3, "of": 5},
        "too_few": False,
    }


@pytest.mark.parametrize(
    ("merge", "at", "cause"),
    [("m", 40, None), ("z", 30, None), ("a", 30, "surroundings")],
    ids=["after-it", "same-millisecond-after-it", "same-millisecond-before-it"],
)
def test_a_window_run_that_ended_before_its_goal_is_in_the_stretch_of_its_own_time(
    tmp_path: Path, merge: str, at: int, cause: str | None
) -> None:
    """A source goal opened at 50. The run of its window's first proposal failed at 30,
    before the goal opened, and a merge got through: at 40, or at 30 after it by id, or at
    30 before it by id. After the goal opened a coding CLI kept failing at 60, the window's
    second run failed at 61, a merge got through at 70, and the other two failed at 80 and
    81. The stretch read starts at the window's first run, every run of its millisecond
    read in id order. A merge after the run at 30 ends that run's stretch: only 1 of 4 is
    in a broken stretch, the counts name nothing and the reviewer is asked. A merge before
    it by id ends the stretch before it, so the run at 30 is in the one broken at 60: 2 of
    4, the surroundings."""
    store = FolioStore(tmp_path / "f.db")
    before = [_scout(f"b{n}", "merged", 10 + n) for n in range(4)]
    goal = store.open_goal(
        Goal(
            id="",
            project="k",
            kind="source",
            subject="scout",
            metric="bad_proposals",
            target=1,
            span=4,
            unit="proposals",
            baseline={"counted": 4, "value": 0},
            after_ms=OPENED,
            opened_ms=OPENED,
        )
    )
    window = [_scout(f"s{n}", "declined", 100 + n, run=f"r{n}") for n in range(4)]
    held = _run("h", "stopped", 60, note=f"{CLI_KEPT_FAILING}exit code 1")
    held.proposal = "q"
    runs = [
        _run("r0", "failed", 30, note=FAILED[0]),
        ended(merge, "q", "merged", at),
        held,
        _run("r1", "failed", 61, note=FAILED[1]),
        ended("m2", "q", "merged", 70),
        _run("r2", "failed", 80, note=FAILED[2]),
        _run("r3", "failed", 81, note=FAILED[3]),
    ]
    found = _diagnose(store, goal, runs, [*before, *window, proposal("q", source="issue")])
    if cause is None:
        assert found is None, "1 of 4 in a broken stretch: for the reviewer"
    else:
        assert found is not None
        assert (found.cause, found.counts) == (cause, {"hit": {"value": 2, "of": 4}})


def _scout(ident: str, state: str, at: int, run: str = "") -> Proposal:
    return proposal(ident, source="scout", state=state, at=at, run=run)


def test_a_source_goal_counts_the_proposals_that_were_not_declined(tmp_path: Path) -> None:
    """A source goal is missed when too many of its next proposals were declined or
    discarded; what went its way is every other end."""
    store = FolioStore(tmp_path / "f.db")
    looked = [
        _scout("a", "merged", 10),
        _scout("b", "declined", 11),
        _scout("c", "failed", 12),
        _scout("d", "discarded", 13),
    ]
    reviewed(store, [], looked, 20)
    (goal,) = [g for g in store.goals("k", states=("open",)) if g.kind == "source"]
    later = [
        _scout("e", "declined", 100),
        _scout("f", "closed", 101),
        _scout("g", "discarded", 102),
        _scout("h", "declined", 103),
    ]
    assert _waits(store, [], [*looked, *later]) == []
    missed = _ended(store, goal)
    assert missed.state == "missed", "chance: it does not wait for a reviewer"
    # One of four went the goal's way, two of four before: at that rate 5 windows in 16.
    assert missed.reason["cause"] == "chance"
    assert missed.reason["counts"] == {
        "window": {"value": 1, "of": 4},
        "before": {"value": 2, "of": 4},
        "too_few": False,
    }
    assert store.lessons("k") == []


def test_a_nudges_goal_counts_the_runs_with_at_most_its_target_of_follow_ups(
    tmp_path: Path,
) -> None:
    """A nudges goal asks for a median of at most 1 follow-up order; what went its way is a
    run with at most 1."""
    store = FolioStore(tmp_path / "f.db")
    looked = [
        ended(f"b{i}", "q", "failed", 10 + i, nudges=n) for i, n in enumerate((3, 3, 3, 0, 1))
    ]
    work = [proposal("p"), proposal("q", level=2)]
    reviewed(store, looked, work, 20)
    (goal,) = [g for g in store.goals("k", states=("open",)) if g.kind == "nudges"]
    window = [
        ended(f"w{i}", "q", "failed", 100 + i, nudges=n) for i, n in enumerate((2, 2, 2, 3, 1))
    ]
    assert _waits(store, [*looked, *window], work) == []
    missed = _ended(store, goal)
    assert missed.state == "missed"
    # One of five had at most 1 follow-up order, two of five before: chance.
    assert missed.reason["cause"] == "chance"
    assert missed.reason["counts"] == {
        "window": {"value": 1, "of": 5},
        "before": {"value": 2, "of": 5},
        "too_few": False,
    }


def test_exactly_half_a_window_in_a_broken_stretch_is_the_surroundings(tmp_path: Path) -> None:
    """At least half: a source goal's window of 4 proposals, 2 of whose runs ended in the
    stretch a coding CLI that kept failing broke."""
    store = FolioStore(tmp_path / "f.db")
    looked = [_scout(f"l{n}", "merged" if n < 2 else "declined", 10 + n) for n in range(4)]
    reviewed(store, [], looked, 20)
    (goal,) = [g for g in store.goals("k", states=("open",)) if g.kind == "source"]
    held = Run(
        id="h",
        proposal="x",
        project="k",
        state="stopped",
        updated_ms=99,
        note=f"{CLI_KEPT_FAILING}the process exited with code 1",
    )
    runs = [
        held,
        _run("r0", "declined", 100),
        _run("r1", "declined", 101),
        _run("r2", "merged", 102),
        _run("r3", "declined", 103),
    ]
    later = [
        _scout("e", "declined", 100, run="r0"),
        _scout("f", "declined", 101, run="r1"),
        _scout("g", "merged", 102, run="r2"),
        _scout("i", "declined", 103, run="r3"),
    ]
    assert autopsy.surroundings(later, runs, goal.after_ms) is not None
    assert _waits(store, runs, [*looked, *later]) == []
    missed = _ended(store, goal)
    assert missed.reason == {
        "code": "target_missed",
        "cause": "surroundings",
        "by": "counts",
        "counts": {"hit": {"value": 2, "of": 4}},
        "runs": ["h"],
    }


# ------------------------------------------------------------------ the reviewer


@pytest.mark.parametrize("cause", ["wrong_goal", "wrong_plan", "execution", "surroundings"])
async def test_each_cause_the_reviewer_proves_ends_the_goal(tmp_path: Path, cause: str) -> None:
    store = FolioStore(tmp_path / "f.db")
    goal, runs, proposals = _far_behind(store)
    reviewer = Reviewer(_answer(cause))

    missed, _ = await _autopsy(store, runs, proposals, reviewer)

    assert missed.state == "missed"
    reason = dict(missed.reason)
    reason.pop("until_ms", None)
    taught = [row["text"] for row in store.lessons("k")]
    assert [reason.pop("lesson")] == taught if taught else "lesson" not in reason
    assert reason == {
        "code": "target_missed",
        "cause": cause,
        "by": "review",
        "runs": ["w2"],
        "evidence": [{"run": "w2", "quote": QUOTE}],
        "why": "The proposal asked to rename a function its callers still use.",
        "seat": REVIEWER,
    }
    (case,) = reviewer.cases
    assert [run["run"] for run in case.runs] == ["w0", "w1", "w2", "w3", "w4"]
    assert case.runs[2]["note"] == FAILED[2] and case.builders == {BUILDER, BUILT_ON}
    assert case.goal["reached"] == {"value": 0, "of": 5}
    lessons = [row["text"] for row in store.lessons("k")]
    if cause == "surroundings":
        assert lessons == [], "the surroundings never write a lesson"
    else:
        (lesson,) = lessons
        assert f'Why: {goals.CAUSE_WORDS[cause]}, as run w2 shows: "{QUOTE}"' in lesson


async def test_a_wrong_goal_rests_that_kind_of_goal(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    _, runs, proposals = _far_behind(store)
    missed, follow = await _autopsy(store, runs, proposals, Reviewer(_answer("wrong_goal")))
    until = missed.reason["until_ms"]
    assert until == NOW + 14 * 24 * 3_600_000 and follow is None, "14 days"
    assert autopsy.resting(store, "k", NOW) == {("level", "1")}
    assert autopsy.resting(store, "k", until - 1) == {("level", "1")}
    assert autopsy.resting(store, "k", until) == set(), "the rest ends at until_ms"

    reviewed(store, runs, proposals, NOW + 1)
    assert store.goals("k", states=("open",)) == [], "the record asks for it, it rests"
    reviewed(store, runs, proposals, until + 1)
    (again,) = store.goals("k", states=("open",))
    assert (again.kind, again.subject) == ("level", "1"), "after the rest it is set again"


@pytest.mark.parametrize(
    "cause", ["wrong_plan", "execution", "surroundings", "chance", "not_examined"]
)
async def test_no_cause_but_a_wrong_goal_rests_a_kind_of_goal(tmp_path: Path, cause: str) -> None:
    """Only a wrong goal rests its kind. After any other cause, the reviewer's (a wrong plan,
    the coding agent's execution), the counts' (the surroundings, chance) or none (not
    examined), nothing rests, and a level-1 goal is asked for again: one new goal, the only
    one open. After an execution its follow-up is first given up, so the goal asked for is
    not the follow-up."""
    store = FolioStore(tmp_path / "f.db")
    if cause in ("wrong_plan", "execution", "not_examined"):
        _, runs, proposals = _far_behind(store)
        reviewer = Reviewer(None if cause == "not_examined" else _answer(cause))
        missed, follow = await _autopsy(store, runs, proposals, reviewer)
        assert (follow is not None) is (cause == "execution")
        if follow is not None:
            store.settle_goal(follow, "given_up", {}, NOW, reason={"code": "test"})
    else:
        before = _before("cc" if cause == "chance" else "c" * 10)
        _goal(store, before)
        broke = f"{CLI_KEPT_FAILING}exit code 1"
        held = [_run("h", "stopped", 99, note=broke)] if cause == "surroundings" else []
        runs, proposals = [*before, *held, *_failed()], [proposal("p")]
        reviewed(store, runs, proposals, NOW)
        (missed,) = store.goals("k", states=("missed",))
        follow = None
    assert missed.reason["cause"] == cause and "until_ms" not in missed.reason
    assert autopsy.resting(store, "k", NOW) == set()
    reviewed(store, runs, proposals, NOW + 1)
    (again,) = store.goals("k", states=("open",))
    assert (again.kind, again.subject, again.trigger["kind"]) == ("level", "1", "below_top_level")
    assert again.id not in (missed.id, follow.id if follow is not None else "")


def test_the_goal_above_a_level_that_rests_is_given_up_and_the_cap_holds(tmp_path: Path) -> None:
    """The project fell back to level 1, whose goal rests after a wrong goal. Nothing takes
    the place of its level-2 goal, so that goal ends as given up (Folio fills no window
    above the project's level by itself) instead of staying open beside two new goals."""
    store = FolioStore(tmp_path / "f.db")
    rested = _goal(store, [])
    store.settle_goal(
        rested,
        "missed",
        {"counted": 5, "value": 0},
        60,
        reason={"code": "target_missed", "cause": "wrong_goal", "until_ms": NOW + 1},
    )
    upper = store.open_goal(
        Goal(
            id="",
            project="k",
            kind="level",
            subject="2",
            metric="clean_runs",
            target=3,
            span=5,
            unit="runs",
            baseline={"counted": 5, "value": 3},
            after_ms=70,
            opened_ms=70,
            trigger={"kind": "below_top_level", "runs": [], "proposals": []},
            guardrails=[{"metric": "median_nudges", "baseline": {"counted": 5, "value": 0.0}}],
        )
    )
    # Five failed level-1 runs with many follow-up orders, two of four scout ideas declined.
    work = [proposal("p")] + [
        _scout(f"s{n}", "declined" if n < 2 else "merged", 100 + n) for n in range(4)
    ]
    runs = [ended(f"r{n}", "p", "failed", 200 + n, nudges=3) for n in range(5)]

    assert reviewed(store, runs, work, NOW)
    gone = _ended(store, upper)
    assert (gone.state, gone.reason) == ("given_up", {"code": "level_fell"})
    opened = store.goals("k", states=("open",))
    assert sorted((g.kind, g.subject) for g in opened) == [("nudges", ""), ("source", "scout")]
    assert len(opened) <= goals.MAX_OPEN

    # Without the rest the level-1 goal opens and supersedes it, as before.
    other = FolioStore(tmp_path / "g.db")
    upper = other.open_goal(replace(upper, id=""))
    reviewed(other, runs, work, NOW)
    (now_open,) = [g for g in other.goals("k", states=("open",)) if g.kind == "level"]
    gone = _ended(other, upper)
    assert (gone.state, gone.reason) == ("superseded", {"code": "level_fell", "by": now_open.id})
    assert len(other.goals("k", states=("open",))) <= goals.MAX_OPEN


async def test_a_wrong_plan_leaves_a_lesson_the_idea_step_reads(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    _, runs, proposals = _far_behind(store)
    _, follow = await _autopsy(store, runs, proposals, Reviewer(_answer("wrong_plan")))
    assert follow is None
    # What the idea step is given (``research.Research.discover``): the project's lessons.
    (lesson,) = [row["text"] for row in store.lessons("k", limit=12)]
    assert lesson.startswith("Folio missed its own goal for level 2: 0 of 5 level-1 runs")
    assert f'Why: the proposals behind it were badly cut, as run w2 shows: "{QUOTE}"' in lesson


async def test_a_failed_execution_opens_a_follow_up_that_names_its_parent(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    _, runs, proposals = _far_behind(store)
    missed, follow = await _autopsy(store, runs, proposals, Reviewer(_answer("execution")))

    assert follow is not None
    (opened,) = store.goals("k", states=("open",))
    assert opened.id == follow.id
    assert opened.parents == [{"kind": "goal", "id": missed.id}]
    assert opened.trigger == {
        "kind": "missed_in_execution",
        "runs": ["w0", "w1", "w2", "w3", "w4"],
        "proposals": [],
    }
    assert (opened.kind, opened.subject, opened.metric, opened.target, opened.span) == (
        "level",
        "1",
        "clean_runs",
        3,
        5,
    )
    # The same bet again: it is judged against what the missed goal started from.
    assert (opened.baseline, opened.guardrails) == (missed.baseline, missed.guardrails)
    assert opened.baseline == {"counted": 10, "value": 10}
    assert opened.after_ms == NOW > max(run.updated_ms for run in runs), "only new runs count"
    # Predicted as a new goal is, from every level-1 run of the record: 10 clean of 15.
    assert opened.prediction == {
        "value": 3,
        "span": 5,
        "so_far": {"counted": 15, "value": 10},
        "too_few": False,
        "needed": 3,
    }
    assert len(store.lessons("k")) == 1

    reviewed(store, runs, proposals, NOW + 1)
    still = store.goals("k", states=("open",))
    assert [g.id for g in still] == [follow.id], "it holds the place of the level goal"
    assert len(still) <= goals.MAX_OPEN


async def test_a_follow_up_missed_again_goes_to_its_reviewer(tmp_path: Path) -> None:
    """3 clean of 5, then a window of 0 of 5 the reviewer proves was execution: the
    follow-up opens. Five more ordinary failures miss it too. Against the 3 of 5 the bet
    started from, a window this low turns up once in 98: the counts cannot explain it, so
    the reviewer is asked again, and the cause it proves leaves its lesson and the next
    follow-up. Read against the window that was missed (0 of 5), it would be chance."""
    store = FolioStore(tmp_path / "f.db")
    before = _before("cfcfc")
    _goal(store, before)
    runs, proposals = [*before, *_failed()], [proposal("p")]
    _, follow = await _autopsy(store, runs, proposals, Reviewer(_answer("execution")))
    assert follow is not None
    later = [*runs, *_failed(2 * NOW, "x")]

    (waiting,) = _waits(store, later, proposals, 3 * NOW)
    assert _ended(store, follow).state == "open", "the counts cannot tell: it waits"
    assert waiting[0].id == follow.id

    reviewer = Reviewer(_answer("execution", run="x2"))
    missed, after = await _autopsy(store, later, proposals, reviewer, now=3 * NOW)
    assert missed.id == follow.id
    assert (missed.reason["cause"], missed.reason["by"]) == ("execution", "review")
    (case,) = reviewer.cases
    assert [run["run"] for run in case.runs] == ["x0", "x1", "x2", "x3", "x4"]
    assert after is not None and after.parents == [{"kind": "goal", "id": follow.id}]
    assert after.baseline == {"counted": 5, "value": 3}
    assert len(store.lessons("k")) == 2


async def test_a_follow_up_is_judged_against_the_baseline_of_the_goal_it_follows(
    tmp_path: Path,
) -> None:
    """3 clean of the last 5: Folio opens the level goal from that record. Its window of 0 of
    5, each run after 3 follow-up orders, goes to the reviewer, who proves execution. The
    follow-up keeps the 3 of 5 and the guardrail the missed goal started from, never the
    window that was missed (0 of 5, a median of 3 follow-up orders): at a rate of 0 of 5
    every window would be chance. So 1 of 5 after it is chance read against 3 of 5, 0 of 5
    goes to the reviewer, and so on down a chain of follow-ups."""
    store = FolioStore(tmp_path / "f.db")
    work = [proposal("p")]
    before = _before("cfcfc")
    assert reviewed(store, before, work, before[-1].updated_ms)
    (goal,) = store.goals("k", states=("open",))
    runs = [*before, *_failed(nudges=3)]
    missed, follow = await _autopsy(store, runs, work, Reviewer(_answer("execution")))
    assert missed.id == goal.id and follow is not None
    assert (follow.baseline, follow.guardrails) == (goal.baseline, goal.guardrails)
    assert follow.guardrails == [
        {"metric": "median_nudges", "baseline": {"counted": 5, "value": 0}}
    ]

    def one_clean(name: str, start: int) -> list[Run]:
        return [_run(f"{name}0", "merged", start), *_failed(start + 1, name)[1:]]

    read_against_three_of_five = {
        "window": {"value": 1, "of": 5},
        "before": {"value": 3, "of": 5},
        "too_few": False,
    }
    one_of_five = [*runs, *one_clean("y", 2 * NOW)]
    found = _diagnose(_branch(store, tmp_path / "y.db"), follow, one_of_five, work)
    assert found is not None and found.cause == "chance"
    assert found.counts == read_against_three_of_five

    none = [*runs, *_failed(2 * NOW, "x")]
    assert _diagnose(store, follow, none, work) is None, "0 of 5 after 3 of 5"
    reviewer = Reviewer(_answer("execution", run="x2"))
    _, again = await _autopsy(store, none, work, reviewer, now=3 * NOW)
    assert again is not None and again.baseline == goal.baseline
    found = _diagnose(store, again, [*none, *one_clean("y", 4 * NOW)], work)
    assert found is not None and found.counts == read_against_three_of_five


@pytest.mark.parametrize(
    ("answer", "missing"),
    [
        (_answer("execution", quote="the agent deleted every test file"), "quote_not_found"),
        (_answer("execution", run="w1"), "quote_not_found"),
        (_answer("execution", quote="calc.add"), "quote_not_found"),
        (_answer("execution", run="b3"), "run_not_in_window"),
        ({"cause": "execution", "why": "It failed."}, "no_quote"),
        ({"cause": "execution", "evidence": ["w2"]}, "no_quote"),
        (_answer("chance"), "no_cause"),
        ({"cause": ""}, "no_cause"),
        ("execution", "no_answer"),
    ],
    ids=[
        "quote-in-no-run",
        "quote-of-another-run",
        "quote-too-short",
        "run-outside-the-window",
        "no-evidence",
        "evidence-without-a-quote",
        "chance-is-not-the-reviewers",
        "no-cause",
        "not-an-object",
    ],
)
async def test_a_cause_without_a_quote_in_the_stored_text_is_refused(
    tmp_path: Path, answer: Any, missing: str
) -> None:
    store = FolioStore(tmp_path / "f.db")
    _, runs, proposals = _far_behind(store)
    missed, follow = await _autopsy(store, runs, proposals, Reviewer(answer))
    assert missed.state == "missed" and follow is None
    (lesson,) = [row["text"] for row in store.lessons("k")]
    assert missed.reason == {
        "code": "target_missed",
        "cause": "not_examined",
        "seat": REVIEWER,
        "missing": missing,
        "lesson": lesson,
    }
    assert "Why:" not in lesson, "a cause that is not proved is not taught"
    assert autopsy.resting(store, "k", NOW) == set()


async def test_a_quote_comes_from_what_folio_recorded_case_and_spacing_aside(
    tmp_path: Path,
) -> None:
    """A quote may come from a run's journal or its note, what Folio recorded of it. The
    coding agent's closing summary is shown, but it is the account of the party judged: a
    cause quoted from it alone is refused."""
    store = FolioStore(tmp_path / "f.db")
    summary = "The CI of the project was broken, so nothing I did could pass."
    window = [*_failed()[:4], _run("w4", "failed", 104, note=FAILED[4], summary=summary)]
    store.write("w3", "turn", "The agent renamed the helper and left two callers behind")
    keep(store, proposals=[replace(proposal("p"), title="Add a mul function")])
    found = autopsy.case(store, _goal(store, []), {"value": 0, "counted": 5}, window)
    assert found.runs[0]["title"] == "Add a mul function"
    assert found.runs[4]["summary"] == summary, "the reviewer reads it"
    answer = {
        "cause": "execution",
        "evidence": [
            {"run": "w3", "quote": "renamed the helper and LEFT two callers"},
            {"run": "w4", "quote": "  mul(2, 3)   returned 5. "},
            {"run": "w2", "quote": "“the change removed calc.add”"},
        ],
    }
    finding = autopsy.accept(answer, found, seat=REVIEWER)
    assert (finding.cause, finding.by, finding.runs) == ("execution", "review", ("w3", "w4", "w2"))
    assert finding.evidence[1] == {"run": "w4", "quote": "mul(2, 3) returned 5."}

    self_serving = {
        "cause": "surroundings",
        "evidence": [{"run": "w4", "quote": "The CI of the project was broken"}],
    }
    refused = autopsy.accept(self_serving, found, seat=REVIEWER)
    assert (refused.cause, refused.missing) == ("not_examined", "quote_not_found")


def test_every_quote_is_checked_and_the_goal_keeps_the_first_three() -> None:
    """One made-up quote refuses the cause wherever it stands, the fourth too; a cause with
    more sound quotes than the goal keeps is accepted with the first three."""
    found = Case(
        goal={},
        runs=(),
        stored={f"w{n}": note for n, note in enumerate(FAILED)},
        builders=frozenset(),
    )
    sound = [
        {"run": "w2", "quote": QUOTE},
        {"run": "w0", "quote": "the tests in test_mul.py still fail"},
        {"run": "w4", "quote": "mul(2, 3) returned 5"},
        {"run": "w3", "quote": "the work is not finished"},
    ]
    kept = autopsy.accept({"cause": "execution", "evidence": sound}, found, seat=REVIEWER)
    assert (kept.cause, kept.runs) == ("execution", ("w2", "w0", "w4"))
    assert kept.evidence == tuple(sound[:3])

    made_up = {"run": "w1", "quote": "the agent deleted the whole repository"}
    for at in range(len(sound) + 1):
        evidence = [*sound[:at], made_up, *sound[at:]]
        refused = autopsy.accept({"cause": "execution", "evidence": evidence}, found)
        assert (refused.cause, refused.missing) == ("not_examined", "quote_not_found"), at
    for last, missing in (
        ({"run": "w9", "quote": QUOTE}, "run_not_in_window"),
        ("w1", "no_quote"),
    ):
        refused = autopsy.accept({"cause": "execution", "evidence": [*sound, last]}, found)
        assert refused.missing == missing


def test_a_quote_is_checked_whole_and_kept_cut() -> None:
    """Every character of a quote must be in the stored text; the goal keeps its first 300
    characters, and the reviewer's why cut at 300 too."""
    passage = " ".join(f"line{n} of the journal" for n in range(40))
    found = Case(goal={}, runs=(), stored={"w0": passage}, builders=frozenset())
    quote = passage[:350]
    why = "The coding agent stopped before the tests ran. " * 10
    answer = {"cause": "execution", "evidence": [{"run": "w0", "quote": quote}], "why": why}
    kept = autopsy.accept(answer, found, seat=REVIEWER)
    assert kept.evidence == ({"run": "w0", "quote": quote[:300]},)
    assert kept.why == why.strip()[:300] and len(kept.why) == 300

    made_up = {"run": "w0", "quote": f"{quote} and then it deleted every test"}
    refused = autopsy.accept({"cause": "execution", "evidence": [made_up]}, found)
    assert refused.missing == "quote_not_found", "the whole quote is checked, not what is kept"


def test_the_reviewer_is_shown_the_newest_journal_lines_of_each_run_each_cut(
    tmp_path: Path,
) -> None:
    """The end of a run's journal says how it ended, which is what a cause is quoted from:
    the reviewer is shown its newest 12 lines, the oldest of them first, each cut at 300
    characters, the note and the summary each cut at 600, and the title of its work cut at
    120. Its quotes are checked against everything Folio recorded: every journal line, the
    oldest of a long journal too, and the note."""
    store = FolioStore(tmp_path / "f.db")
    lines = [f"step {n:02}: " + "x" * 400 for n in range(90)]
    for line in lines:
        store.write("w0", "turn", line)
    long = "y" * 700
    run = _run("w0", "merged", 100, note=long, summary="z" * 700, corrected=True, nudges=2)
    goal = _goal(store, _before("ccfcc"))
    keep(store, proposals=[replace(proposal("p"), title="t" * 200)])
    found = autopsy.case(store, goal, {"value": 1, "counted": 5}, [run])
    (shown,) = found.runs
    assert shown == {
        "run": "w0",
        "title": "t" * 120,
        "outcome": "corrected",
        "follow_up_orders": 2,
        "journal": [line[:300] for line in lines[78:]],
        "note": "y" * 600,
        "summary": "z" * 600,
    }
    assert len(shown["journal"]) == 12 and shown["journal"][0].startswith("step 78: ")
    assert found.goal == {
        "kind": "level",
        "subject": "1",
        "metric": "clean_runs",
        "target": 3,
        "span": 5,
        "unit": "runs",
        "before": {"counted": 5, "value": 4},
        "reached": {"value": 1, "of": 5},
    }
    assert all(line in found.stored["w0"] for line in lines) and long in found.stored["w0"]
    assert "z" not in found.stored["w0"], "the summary is not Folio's record"


def test_the_reviewer_is_asked_with_the_whole_case_in_the_persons_language(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One question: the rules, the language to write ``why`` in, and the case as JSON, its
    goal and every run shown, with an answer of at most 600 tokens. Five runs of plain text
    come to under 26,000 characters. The call may take the time the slowest seat needs for
    that prompt and answer (``capacity.seconds_for``), as research's calls may."""
    run = {
        "run": "r" * 12,
        "title": "t" * 120,
        "outcome": "failed",
        "follow_up_orders": 3,
        "journal": ["x" * 300] * 12,
        "note": "n" * 600,
        "summary": "s" * 600,
    }
    about = {"kind": "level", "subject": "1", "metric": "clean_runs", "target": 3, "span": 5}
    shown = tuple({**run, "run": f"run{n:09}"} for n in range(5))
    found = Case(about, shown, {"run000000000": FAILED[2]}, frozenset({BUILDER, BUILT_ON}))
    asked: list[tuple[str, str, str, int, float]] = []

    async def answer(
        seat: Seat, system: str, text: str, *, max_tokens: int, timeout_s: float
    ) -> str | None:
        asked.append((seat.provider, system, text, max_tokens, timeout_s))
        return '{"cause": ""}'

    monkeypatch.setattr(brain, "seats", lambda config: [_seat(REVIEWER)])
    monkeypatch.setattr(brain, "ask_seat", answer)
    config = SimpleNamespace(ui=SimpleNamespace(language="de"))
    said = asyncio.run(autopsy.ask(config, found, occupied_seats=set))
    assert said == ({"cause": ""}, REVIEWER)
    ((seat, system, text, max_tokens, timeout_s),) = asked
    assert (seat, max_tokens) == (REVIEWER, 600)
    assert timeout_s == capacity.seconds_for(system, text, 600) > brain.TIMEOUT_S
    assert system == f"{autopsy.REVIEWER}\nWrite why in de."
    for cause in ("wrong_goal", "wrong_plan", "execution", "surroundings"):
        assert f"\n- {cause}: " in system, cause
    assert "chance" not in system, "chance is a matter of counts"
    assert "journal or note" in system and "never quote it" in system
    assert json.loads(text) == {"goal": about, "runs": [dict(item) for item in shown]}
    assert len(text) < 26_000


def _seat(provider: str, billing: str = "subscription") -> Seat:
    return Seat(provider=provider, model=None, billing=billing)


def _listed(monkeypatch: pytest.MonkeyPatch, seats: list[Seat], answer: Any) -> None:
    """The background seats ``brain.seats`` lists and how each answers (``brain.ask_seat``):
    the reviewer's own loop runs over them (``capacity.answer``). Set at that seam because
    these tests are about the loop over the seats: which it asks, in what order, and one
    that the person takes while it answers, which ``RecordingRegistry`` cannot play. The
    seats themselves, the background policy and the registry under them, are played by
    ``tests/fakes`` in ``test_the_live_reviewer_sits_on_a_signed_in_seat_that_built_no_run``."""
    monkeypatch.setattr(brain, "seats", lambda config: seats)
    monkeypatch.setattr(brain, "ask_seat", answer)


def _live(config: Any = CONFIG, busy: Any = set) -> autopsy.Examine:
    """The reviewer the app wires (``loop.install``): ``autopsy.ask`` on the listed seats."""

    async def examine(case: Case) -> tuple[dict[str, Any] | None, str] | None:
        return await autopsy.ask(config, case, occupied_seats=busy)

    return examine


async def test_a_free_seat_that_fails_is_no_answer_and_no_free_seat_is_no_seat(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``brain.ask_seat`` gives nothing when a seat fails, cannot be built or runs out of
    time. The next free seat is asked; when every free seat failed, the goal is not examined
    for want of an answer (``no_answer``), on the last seat asked. ``no_seat`` is for no free
    seat at all."""
    found = Case(goal={}, runs=(), stored={"w2": FAILED[2]}, builders=frozenset({BUILT_ON}))
    asked: list[str] = []

    async def failing(
        seat: Seat, system: str, text: str, *, max_tokens: int, timeout_s: float
    ) -> str | None:
        asked.append(seat.provider)
        return None

    _listed(monkeypatch, [_seat(BUILT_ON), _seat("silent-seat"), _seat(REVIEWER)], failing)
    finding = await autopsy.examine(found, _live())
    assert (finding.cause, finding.missing, finding.seat) == ("not_examined", "no_answer", REVIEWER)
    assert asked == ["silent-seat", REVIEWER], "every free seat is asked, none that built a run"

    asked.clear()
    _listed(monkeypatch, [_seat(BUILT_ON)], failing)
    finding = await autopsy.examine(found, _live())
    assert (finding.cause, finding.missing, finding.seat) == ("not_examined", "no_seat", "")
    assert asked == [], "the only seat built the runs: nobody is asked"

    _listed(monkeypatch, [], failing)
    assert (await autopsy.examine(found, _live())).missing == "no_seat"
    assert asked == [], "no subscription or local seat is signed in"


async def test_without_a_free_seat_or_an_answer_the_goal_is_not_examined(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    _, runs, proposals = _far_behind(store)
    missed, _ = await _autopsy(store, runs, proposals, Reviewer(None))
    (lesson,) = [row["text"] for row in store.lessons("k")]
    assert missed.reason == {
        "code": "target_missed",
        "cause": "not_examined",
        "missing": "no_seat",
        "lesson": lesson,
    }

    class Broken(Reviewer):
        async def __call__(self, case: Case) -> tuple[dict[str, Any], str] | None:
            raise RuntimeError("the seat dropped the connection")

    found = Case(goal={}, runs=(), stored={"w0": FAILED[0]}, builders=frozenset())
    assert (await autopsy.examine(found, Broken(None))).missing == "no_answer"
    assert (await autopsy.examine(found, None)).missing == "no_reviewer"
    silent = Reviewer(_answer("execution"))
    empty = Case(goal={}, runs=(), stored={"w0": "\n\n"}, builders=frozenset())
    assert (await autopsy.examine(empty, silent)).missing == "nothing_to_quote"
    assert silent.cases == [], "with nothing to quote nobody is asked"


@pytest.mark.parametrize(
    ("reply", "missing"),
    [
        ("I think the agent failed the work.", "no_answer"),
        ("[1, 2]", "no_answer"),
        ("cause: execution", "no_answer"),
        ('{"cause": "execution", "evidence": [', "no_answer"),
        ("{cause: execution, evidence: w2}", "no_answer"),
        ('"execution"', "no_answer"),
        ("{}", "no_cause"),
        ('Here it is: {"cause": "bad luck"}', "no_cause"),
    ],
)
async def test_a_reply_that_holds_no_json_object_is_not_answered(
    reply: str, missing: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``no_answer``: the reviewer did not answer with a JSON object. ``no_cause``: it did,
    and named none of the causes it may name."""
    found = Case(goal={}, runs=(), stored={"w2": FAILED[2]}, builders=frozenset({BUILT_ON}))

    async def answer(
        seat: Seat, system: str, text: str, *, max_tokens: int, timeout_s: float
    ) -> str | None:
        return reply

    _listed(monkeypatch, [_seat(REVIEWER)], answer)
    finding = await autopsy.examine(found, _live())
    assert (finding.cause, finding.missing, finding.seat) == ("not_examined", missing, REVIEWER)


async def test_a_goal_settled_twice_opens_one_follow_up(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    _, runs, proposals = _far_behind(store)
    ((goal, result, window),) = _waits(store, runs, proposals)
    stale = replace(goal)
    found = autopsy.case(store, goal, result, window)
    finding = autopsy.accept(_answer("execution"), found, seat=REVIEWER)

    first = goals.settle_missed(store, goal, finding, NOW, result=result)
    assert first is not None
    again = goals.settle_missed(store, goal, finding, NOW, result=result)
    late = goals.settle_missed(store, stale, finding, NOW, result=result)
    assert again is None and late is None, "it ended already: nothing follows twice"
    assert [g.id for g in store.goals("k", states=("open",))] == [first.id]
    assert len(store.lessons("k")) == 1


async def test_the_reviewer_sits_on_a_seat_that_built_none_of_the_runs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Neither the coding agent's provider nor the seat its coding CLI bills, as each run
    recorded them, is asked; nor a seat the person is using."""
    found = Case({"kind": "level"}, (), {"w2": FAILED[2]}, frozenset({BUILDER, BUILT_ON}))
    asked: list[str] = []

    async def answer(
        seat: Seat, system: str, text: str, *, max_tokens: int, timeout_s: float
    ) -> str | None:
        asked.append(seat.provider)
        return None if seat.provider == "silent-seat" else '{"cause": "execution"}'

    listed = [_seat(BUILDER), _seat(BUILT_ON), _seat("busy-seat"), _seat("silent-seat")]
    _listed(monkeypatch, [*listed, _seat(REVIEWER, "local")], answer)
    said = await autopsy.ask(CONFIG, found, occupied_seats=lambda: {"busy-seat"})
    assert said == ({"cause": "execution"}, REVIEWER)
    assert asked == ["silent-seat", REVIEWER], "built, busy: skipped"

    asked.clear()
    busy = await autopsy.ask(CONFIG, found, occupied_seats=lambda: {"*"})
    assert busy is None and asked == [], "every seat busy in the foreground: nobody is asked"


async def test_an_answer_from_a_seat_that_built_a_run_proves_nothing(tmp_path: Path) -> None:
    """Python decides, whoever wired the reviewer: a cause from a seat that built a run of
    the window is refused, and a window with a run whose seat was not recorded (it started
    before Folio recorded seats) is examined by nobody."""
    store = FolioStore(tmp_path / "f.db")
    _, runs, proposals = _far_behind(store)
    for builder in (BUILDER, BUILT_ON):
        found = Case({}, (), {"w2": FAILED[2]}, frozenset({BUILDER, BUILT_ON}))
        finding = await autopsy.examine(found, Reviewer(_answer("execution"), seat=builder))
        assert (finding.cause, finding.missing) == ("not_examined", "no_seat"), builder

    unknown = [replace(run, data={**run.data, "seat": ""}) for run in runs]
    ((goal, result, window),) = _waits(store, unknown, proposals)
    found = autopsy.case(store, goal, result, window)
    assert found.builders == {BUILDER, "*"}
    reviewer = Reviewer(_answer("execution"))
    assert (await autopsy.examine(found, reviewer)).missing == "no_seat"
    assert reviewer.cases == [], "nobody is asked"


async def test_the_reviewer_leaves_a_seat_the_person_takes_while_it_answers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """As research does: the question is dropped within about a second once the person's own
    session takes the seat, and the next free seat is asked. With every seat taken, nobody
    answered: no_seat."""
    found = Case({}, (), {"w2": FAILED[2]}, frozenset({BUILT_ON}))
    taken: set[str] = set()
    left = asyncio.Event()

    async def answer(
        seat: Seat, system: str, text: str, *, max_tokens: int, timeout_s: float
    ) -> str | None:
        if seat.provider == REVIEWER:
            return '{"cause": ""}'
        taken.add(seat.provider)  # the person starts a turn on this seat
        try:
            # It would answer, but later than the reviewer looks again whether the person took
            # it (every second): the loop's timers fire in the order they are due.
            await asyncio.sleep(1.5)
        finally:
            left.set()
        return '{"cause": "wrong_plan"}'

    _listed(monkeypatch, [_seat("first-seat"), _seat(REVIEWER)], answer)
    said = await autopsy.ask(CONFIG, found, occupied_seats=lambda: taken)
    assert said == ({"cause": ""}, REVIEWER) and left.is_set()

    taken.clear()
    _listed(monkeypatch, [_seat("first-seat")], answer)
    finding = await autopsy.examine(found, _live(busy=lambda: taken))
    assert (finding.cause, finding.missing) == ("not_examined", "no_seat")


async def test_whatever_seats_are_listed_or_busy_the_builder_never_reviews(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Which seats exist (``brain.seats``, through the background policy) and which the
    person is using (``capacity.occupied``) are read outside the kernel. Whatever they say,
    a seat that built a run is never asked and the cause is the one the quotes prove: they
    can only leave the miss not examined."""
    store = FolioStore(tmp_path / "f.db")
    _, runs, proposals = _far_behind(store)
    ((goal, result, window),) = _waits(store, runs, proposals)
    found = autopsy.case(store, goal, result, window)
    asked: list[str] = []

    async def answer(
        seat: Seat, system: str, text: str, *, max_tokens: int, timeout_s: float
    ) -> str | None:
        asked.append(seat.provider)
        return json.dumps(_answer("wrong_plan"))

    proved = []
    for listed in ([BUILDER, BUILT_ON], [BUILT_ON, REVIEWER], [REVIEWER]):
        for busy in (set(), {REVIEWER}, {"*"}, {BUILDER, BUILT_ON}):
            asked.clear()
            _listed(monkeypatch, [_seat(name) for name in listed], answer)
            finding = await autopsy.examine(found, _live(busy=lambda busy=busy: busy))
            assert BUILDER not in asked and BUILT_ON not in asked, (listed, busy)
            assert finding.cause in ("wrong_plan", "not_examined"), (listed, busy)
            assert (finding.cause == "wrong_plan") == (asked == [REVIEWER]), (listed, busy)
            proved += [(len(listed), sorted(busy))] if finding.cause == "wrong_plan" else []
    builders = sorted({BUILDER, BUILT_ON})
    assert proved == [(2, []), (2, builders), (1, []), (1, builders)], "a free seat proves it"


async def test_a_run_records_the_seat_its_coding_cli_bills(world: World, tmp_path: Path) -> None:
    """When Folio starts a run it records, from ``SEATS``, the background seat whose plan the
    run's coding CLI bills, so the reviewer of a goal that run misses never sits on it."""
    runner, (billed, _, _) = next(iter(code_seat.SEATS.items()))
    world.seat = code_seat.Seat(provider="coding-row", runner=runner, label="The agent")
    await ready(world, tmp_path, mode=2)
    world.thread.script = [build_mul]
    await world.folio.tick()
    await world.finish_runs()
    (run,) = world.store.runs()
    assert (run.data["provider"], run.data["seat"]) == ("coding-row", billed)
    found = autopsy.case(world.store, _goal(world.store, []), {"value": 0, "counted": 1}, [run])
    assert found.builders == {"coding-row", billed}


def test_a_waiting_goal_of_a_project_switched_off_is_judged_not_given_up(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    goal, runs, proposals = _far_behind(store)
    assert [w[0].id for w in _waits(store, runs, proposals)] == [goal.id]
    assert goals.give_up(store, "k", "project_off", NOW + 1) is True
    missed = _ended(store, goal)
    assert (missed.state, missed.reason["missing"]) == ("missed", "no_reviewer")


# ------------------------------------------------------------------ the numbers the doc fixes


def _level_goal(counted: int = 5, value: int = 3) -> Goal:
    return Goal(
        id="g",
        project="k",
        kind="level",
        subject="1",
        metric="clean_runs",
        target=3,
        span=5,
        unit="runs",
        baseline={"counted": counted, "value": value},
        after_ms=OPENED,
    )


def _marks(clean: int, of: int, name: str) -> list[Run]:
    return [_run(f"{name}{n}", "merged" if n < clean else "failed", 100 + n) for n in range(of)]


@pytest.mark.parametrize(
    ("window", "before", "tail", "cause"),
    [
        ((1, 5), (23, 35), Fraction(2633472, 52521875), "chance"),
        ((0, 3), (12, 19), Fraction(343, 6859), "chance"),
        ((0, 1), (19, 20), Fraction(1, 20), None),
        ((2, 5), (30, 37), Fraction(3463957, 69343957), None),
    ],
    ids=["0.05014", "0.050007", "exactly-one-in-twenty", "0.049953"],
)
def test_chance_is_a_window_this_low_more_often_than_once_in_twenty(
    window: tuple[int, int], before: tuple[int, int], tail: Fraction, cause: str | None
) -> None:
    """At the baseline's rate, a window this low or lower turning up more often than once in
    twenty windows is chance; once in twenty exactly, or less often, is not."""
    rate = Fraction(*before)
    assert autopsy.below(window[0], window[1], rate) == pytest.approx(float(tail), abs=1e-12)
    found = autopsy.chance(_level_goal(), _marks(*window, "w"), _marks(*before, "b"))
    assert (found.cause if found else None) == cause


@pytest.mark.parametrize(("before", "cause"), [(2, "chance"), (3, None)])
def test_fewer_than_three_runs_before_the_goal_is_too_few_to_compare(
    before: int, cause: str | None
) -> None:
    found = autopsy.chance(
        _level_goal(before, before), _marks(0, 5, "w"), _marks(before, before, "b")
    )
    assert (found.cause if found else None) == cause
    if found is not None:
        assert found.counts["too_few"] is True


@pytest.mark.parametrize(
    ("quote", "missing"), [("removed calc", ""), ("emoved calc", "quote_not_found")]
)
def test_a_quote_is_at_least_twelve_characters(quote: str, missing: str) -> None:
    found = Case(goal={}, runs=(), stored={"w2": FAILED[2]}, builders=frozenset())
    answer = {"cause": "execution", "evidence": [{"run": "w2", "quote": quote}]}
    assert len(quote) == 12 - bool(missing)
    assert autopsy.accept(answer, found, seat=REVIEWER).missing == missing


def test_a_run_closed_in_review_ends_a_broken_stretch(tmp_path: Path) -> None:
    """The judge passed a run that was closed in review, as it passed a merged one: the
    stretch a coding CLI that kept failing broke ends there."""
    store = FolioStore(tmp_path / "f.db")
    before = _before("c" * 10)
    goal = _goal(store, before)
    held = _run("h", "stopped", 60, note=f"{CLI_KEPT_FAILING}the process exited with code 1")
    closed = _run("r", "closed", 61)
    found = _diagnose(store, goal, [*before, held, *_failed()])
    assert found is not None and found.cause == "surroundings"
    assert _diagnose(store, goal, [*before, held, closed, *_failed()]) is None


def test_a_rest_is_kept_for_its_kind_and_subject_however_many_goals_ended_since(
    tmp_path: Path,
) -> None:
    """A wrong goal for the source ``scout`` rests that goal, not the goal of another source;
    and it is read however many other goals were missed after it."""
    store = FolioStore(tmp_path / "f.db")

    def source_goal(subject: str, at: int) -> Goal:
        return store.open_goal(
            Goal(
                id="",
                project="k",
                kind="source",
                subject=subject,
                metric="bad_proposals",
                target=2,
                span=4,
                unit="proposals",
                after_ms=at,
                opened_ms=at,
            )
        )

    wrong = {"code": "target_missed", "cause": "wrong_goal", "until_ms": NOW + 14 * 86_400_000}
    store.settle_goal(source_goal("scout", 1), "missed", {}, NOW, reason=wrong)
    for n in range(3):
        later = source_goal("idea", 2 + n)
        store.settle_goal(later, "missed", {}, NOW + 1, reason={"code": "target_missed"})
    assert autopsy.resting(store, "k", NOW + 2) == {("source", "scout")}

    # Two of the last four ideas of each source declined: the record asks for both goals.
    work = [_scout(f"s{n}", "declined" if n < 2 else "merged", 100 + n) for n in range(4)]
    work += [
        replace(_scout(f"g{n}", "declined" if n < 2 else "merged", 110 + n), source="signal")
        for n in range(4)
    ]
    reviewed(store, [], work, NOW + 2)
    opened = sorted((g.kind, g.subject) for g in store.goals("k", states=("open",)))
    assert opened == [("level", "1"), ("source", "signal")], "scout rests, signal does not"


async def test_a_lesson_names_the_proved_cause_and_its_first_quote(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    _, runs, proposals = _far_behind(store)
    answer = {
        "cause": "wrong_plan",
        "evidence": [
            {"run": "w2", "quote": QUOTE},
            {"run": "w0", "quote": "the tests in test_mul.py still fail"},
        ],
    }
    await _autopsy(store, runs, proposals, Reviewer(answer))
    (lesson,) = [row["text"] for row in store.lessons("k")]
    assert lesson.endswith(
        f'Why: the proposals behind it were badly cut, as run w2 shows: "{QUOTE}"'
    )


async def test_the_live_reviewer_sits_on_a_signed_in_seat_that_built_no_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The real seats: ``brain.seats`` lists the subscriptions signed in now and keyless
    local models, never a per-token key (``dodaios.brain.background_policy``), and
    ``brain.ask_seat`` asks one. The seat a run's coding CLI billed is skipped, and the
    reviewer is asked the rules in the person's language with the case."""
    from dodaios.brain import resolver
    from dodaios.providers.catalog import PROVIDERS, provider_billing
    from tests.fakes.fake_background_billing import isolate_background_billing
    from tests.fakes.fake_seat_registry import RecordingRegistry

    brains = [spec for spec in PROVIDERS if spec.tier == "brain"]
    built_on, other = [s.id for s in brains if provider_billing(s) == "subscription"][:2]
    keyed = next(s.id for s in brains if provider_billing(s) == "api")
    registry = RecordingRegistry(
        [built_on, other, keyed],
        cli=(),
        replies={name: '{"cause": ""}' for name in (built_on, other, keyed)},
    )
    monkeypatch.setattr(resolver, "_get_registry", lambda: registry)
    billing = isolate_background_billing(monkeypatch, tmp_path / "billing")
    billing.sign_in(built_on)
    billing.sign_in(other)

    found = Case({"kind": "level"}, (), {"w2": FAILED[2]}, frozenset({BUILDER, built_on}))
    config = SimpleNamespace(ui=SimpleNamespace(language="de"))
    finding = await autopsy.examine(found, _live(config))
    assert (finding.missing, finding.seat) == ("no_cause", other)
    (asked,) = registry.answered
    assert asked.name == other and asked.secrets == {}, "the plan answers, no key is in scope"
    assert asked.system == f"{autopsy.REVIEWER}\nWrite why in de."
    assert json.loads(asked.prompt) == {"goal": {"kind": "level"}, "runs": []}
    assert asked.max_tokens == 600

    billing.sign_out(other)
    registry.answered.clear()
    finding = await autopsy.examine(found, _live(config))
    assert (finding.cause, finding.missing) == ("not_examined", "no_seat")
    assert registry.answered == [], "neither the builder's plan nor a per-token key is asked"


def test_a_goal_that_took_the_place_of_another_is_judged_by_its_own_baseline(
    tmp_path: Path,
) -> None:
    """Three clean level-1 runs: a goal for level 3 opens. Two failures later the project is
    back at level 1, and a goal for level 2 takes the place of the first, which it names as
    its parent, with a baseline of its own: 3 of the last 5 level-1 runs clean. Only a
    follow-up keeps the baseline of the goal it follows; this goal's five failures are
    judged against its own 3 of 5, which the counts cannot explain."""
    store = FolioStore(tmp_path / "f.db")
    props = [proposal("p"), proposal("big", level=2)]
    risen = history("p", "ccc", start=10)
    reviewed(store, risen, props, 100)
    fallen = [*risen, *history("p", "ff", start=300)]
    reviewed(store, fallen, props, 400)
    (goal,) = [g for g in store.goals("k", states=("open",)) if g.kind == "level"]
    assert (goal.subject, goal.baseline) == ("1", {"counted": 5, "value": 3})
    assert goal.parents and goal.trigger["kind"] != autopsy.FOLLOW_UP
    waiting: list[goals.Waiting] = []
    reviewed(store, [*fallen, *history("p", "fffff", start=500)], props, 600, waiting=waiting)
    assert [waits.id for waits, _, _ in waiting] == [goal.id], "it waits for its reviewer"


def test_a_review_that_ends_one_goal_says_so_while_another_waits(tmp_path: Path) -> None:
    """A nudges goal whose window met its target ends; a level goal judged in the same review
    waits for its reviewer. The review says something changed, so the page is told."""
    store = FolioStore(tmp_path / "f.db")
    waits = _goal(store, _before("c" * 10))
    met = store.open_goal(
        Goal(
            id="",
            project="k",
            kind="nudges",
            subject="",
            metric="median_nudges",
            target=1,
            span=5,
            unit="runs",
            baseline={"counted": 5, "value": 3.0},
            after_ms=60,
            opened_ms=60,
        )
    )
    keep(store, [*_before("c" * 10), *_failed()], [proposal("p")])
    waiting: list[goals.Waiting] = []
    assert goals.review(store, "k", NOW, waiting=waiting) is True
    assert _ended(store, met).state == "met"
    assert [goal.id for goal, _, _ in waiting] == [waits.id]


#: A run held on a broken coding CLI and a run that got through, ending in the same
#: millisecond as a boundary of the read of the runs around a level-1 goal's window of 5
#: failures: ``(merged, merged_at, held, held_at, window_at, spread, earlier merge)``, the
#: window at ``window_at`` (one millisecond each with ``spread``, else all in it). In each
#: pair the two id orders: the merge before the held run, or after it.
_TIES: dict[str, tuple[str, int, str, int, int, bool, tuple[str, int] | None]] = {
    # The first run that got through after the goal opened: the held run after it by id
    # breaks the window's stretch; before it by id, the merge starts a clean one.
    "since": ("a", 60, "z", 60, 100, True, None),
    "since-reversed": ("z", 60, "a", 60, 100, True, None),
    # The window's first millisecond: a merge after the window's runs by id ends nothing
    # before them; before them, it ends the stretch the run held at 70 broke.
    "first": ("x", 100, "h", 70, 100, False, ("a", 60)),
    "first-reversed": ("a1", 100, "h", 70, 100, False, ("a0", 60)),
    # The window's last millisecond: a merge before the window's runs by id leaves them in
    # the stretch the run held at 110 breaks; after them, it ends their stretch first.
    "through": ("a", 104, "z", 110, 104, False, None),
    "through-reversed": ("x", 104, "z", 110, 104, False, None),
    # The first run that got through after the window: a held run before it by id is still
    # in the window's stretch; after it, in the next one.
    "until": ("z", 110, "a", 110, 100, True, None),
    "until-reversed": ("a", 110, "z", 110, 100, True, None),
}


def _tied(at: str) -> list[Run]:
    """Runs of a level-1 goal opened at 50 (10 of 10 clean before it) and around its window,
    as :data:`_TIES` gives them."""
    merged, merged_at, held, held_at, window_at, spread, earlier = _TIES[at]
    window = [
        _run(f"w{n}", "failed", window_at + n if spread else window_at, note=FAILED[n])
        for n in range(5)
    ]
    kept = _run(held, "stopped", held_at, note=f"{CLI_KEPT_FAILING}exit code 1")
    kept.proposal = "q"
    runs = [*_before("c" * 10), ended(merged, "q", "merged", merged_at), kept, *window]
    if earlier is not None:
        runs.append(ended(earlier[0], "q", "merged", earlier[1]))
    return runs


@pytest.mark.parametrize("at", list(_TIES))
def test_the_runs_around_a_window_are_read_in_end_order_at_each_boundary(
    tmp_path: Path, at: str
) -> None:
    """A run held on a broken coding CLI and a run that got through end in the same
    millisecond as a boundary of the stretch around the window (``autopsy.around``): they
    are read in the order they ended, by id among those of one millisecond. In one id order
    the broken stretch holds all five failures of the window, the surroundings; in the
    other, the window is in a clean stretch, and the counts name nothing."""
    store = FolioStore(tmp_path / "f.db")
    goal = _goal(store, _before("c" * 10))
    found = _diagnose(store, goal, _tied(at), [proposal("p"), proposal("q", level=2)])
    if at.endswith("-reversed"):
        assert found is None
    else:
        assert found is not None
        assert (found.cause, found.counts) == ("surroundings", {"hit": {"value": 5, "of": 5}})


def _source_goal(store: FolioStore) -> Goal:
    """A goal for the proposals of the scouts (4 of 4 merged before it), opened at 50."""
    return store.open_goal(
        Goal(
            id="",
            project="k",
            kind="source",
            subject="scout",
            metric="bad_proposals",
            target=1,
            span=4,
            unit="proposals",
            baseline={"counted": 4, "value": 0},
            after_ms=OPENED,
            opened_ms=OPENED,
        )
    )


def _read_around(store: FolioStore, case: str) -> tuple[list[str], list[str]]:
    """``(what autopsy.around reads, what it must read)`` for one of the read-bound cases."""
    other = proposal("q", level=2)
    if case == "source-run-before-the-goal":
        goal = _source_goal(store)
        before = [_scout(f"b{n}", "merged", 10 + n) for n in range(4)]
        window = [_scout(f"s{n}", "declined", 100 + n, run=f"r{n}") for n in range(4)]
        runs = [
            _run("x28", "failed", 28),
            ended("g29", "q", "merged", 29),
            _run("r0", "failed", 30, note=FAILED[0]),
            ended("z", "q", "merged", 30),
            _run("r1", "failed", 61, note=FAILED[1]),
            _run("r2", "failed", 80, note=FAILED[2]),
            _run("r3", "failed", 81, note=FAILED[3]),
        ]
        keep(store, runs, [*before, *window, other])
        wanted = ["r0", "r1", "r2", "r3", "z"]
    else:
        goal = _goal(store, _before("c" * 10))
        window_runs = [_run(f"w{n}", "failed", 100 + n, note=FAILED[n]) for n in range(5)]
        if case == "level":
            # Runs that end or break a stretch at each end and a millisecond off it.
            runs = [
                ended("s0", "q", "merged", 60),
                _run("mid", "failed", 80),
                _run("e", "failed", 98),
                ended("s", "q", "merged", 99),
                ended("t0", "q", "merged", 105),
                _run("late0", "stopped", 106),
                _run("after", "failed", 107),
                ended("t", "q", "merged", 110),
                _run("late", "stopped", 111),
                _run("late2", "failed", 130),
            ]
            wanted = ["s", "t0", "w0", "w1", "w2", "w3", "w4"]
        else:  # nothing got through between the goal and the window
            runs = [ended("g50", "q", "merged", OPENED), ended("t", "q", "merged", 110)]
            wanted = ["t", "w0", "w1", "w2", "w3", "w4"]
        for run in runs:
            run.proposal = "q"
        keep(store, [*_before("c" * 10), *window_runs, *runs], [proposal("p"), other])
    read = autopsy.around(store, goal, goals._ran(store, goal, goals.window(store, goal)))
    return sorted(run.id for run in read), wanted


@pytest.mark.parametrize(
    "case", ["level", "level-nothing-since-the-goal", "source-run-before-the-goal"]
)
def test_the_runs_around_a_window_are_those_between_the_runs_that_got_through_next_to_it(
    tmp_path: Path, case: str
) -> None:
    """``autopsy.around`` reads the window's runs and, of the runs that end or break a
    stretch, exactly those from the last that got through before the window's first run up
    to the first that got through after its last (from the goal on, when nothing got
    through in between; from the window's first run, every run of its millisecond, when
    that run ended before the goal): none from before or after, also those a millisecond
    off either end. What it reads stays bounded by the window."""
    read, wanted = _read_around(FolioStore(tmp_path / "f.db"), case)
    assert read == wanted


def test_a_project_rises_past_level_3_on_its_level_3_runs(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    runs = [
        ended(f"r{lvl}{n}", f"p{lvl}", "merged", 10 * lvl + n)
        for lvl in (1, 2, 3)
        for n in range(5)
    ]
    keep(store, runs, [proposal(f"p{lvl}", level=lvl) for lvl in (1, 2, 3)])
    assert capability.level(capability.last_runs(store, "k"))["now"] == capability.TOP == 4
    assert {run.level for run in capability.last_runs(store, "k")} == {1, 2, 3}


def test_a_nudges_goal_needs_five_settled_runs_to_be_asked_for(tmp_path: Path) -> None:
    """Two settled runs that needed 3 follow-up orders each: their median is above 2, but
    the rule looks at the last 5, so no nudges goal opens yet."""
    store = FolioStore(tmp_path / "f.db")
    runs = [ended(f"m{n}", "p", "merged", 10 + n, nudges=3) for n in range(2)]
    reviewed(store, runs, [proposal("p")], 100)
    assert [g.kind for g in store.goals("k", states=("open",))] == ["level"]


# ------------------------------------------------------------------ in the loop


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    return make_world(tmp_path, monkeypatch)


async def _a_miss_the_counts_cannot_explain(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Goal, list[Run]]:
    """A project with ten clean runs, then a level goal whose window of five failed: the
    counts cannot explain the miss. ``(the goal, its window's runs)``."""
    key = await ready(world, tmp_path, mode=1)
    store = world.store
    ticks = iter(range(store_mod.now_ms() + 1, store_mod.now_ms() + 10_000))
    monkeypatch.setattr(store_mod, "now_ms", lambda: next(ticks))
    (work,) = store.proposals(project=key)
    built = {"provider": BUILDER, "seat": BUILT_ON}
    for _ in range(10):
        store.save_run(store.open_run(work, 1), state="merged", **built)
    opened = store_mod.now_ms()
    failed = [
        store.save_run(store.open_run(work, 1), state="failed", note=note, **built)
        for note in FAILED
    ]
    for gone in store.goals(key, states=("open",)):
        store.settle_goal(gone, "given_up", {}, opened, reason={"code": "test"})
    goal = store.open_goal(
        Goal(
            id="",
            project=key,
            kind="level",
            subject="1",
            metric="clean_runs",
            target=3,
            span=5,
            unit="runs",
            baseline={"counted": 10, "value": 10},
            after_ms=opened,
            opened_ms=opened,
        )
    )
    return goal, failed


async def test_folio_asks_the_reviewer_after_learning_and_the_page_carries_the_cause(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    goal, failed = await _a_miss_the_counts_cannot_explain(world, tmp_path, monkeypatch)
    store = world.store
    reviewer = Reviewer(_answer("execution", run=failed[2].id))
    world.deps.examine = reviewer

    await world.folio.pause(True)
    await world.folio.tick()
    assert _goal_of(store, goal).state == "open" and reviewer.cases == [], "paused: not asked"
    await world.folio.pause(False)

    # A blocked project is not learned from, so its goal is not reviewed: it waits.
    listed = store.projects

    def blocked(**kw: Any) -> list[Any]:
        return [replace(p, blocked="the folder is not a git repository") for p in listed(**kw)]

    monkeypatch.setattr(store, "projects", blocked)
    world.folio.learn()
    assert await world.folio.autopsies() is False
    assert reviewer.cases == [] and _goal_of(store, goal).state == "open"
    monkeypatch.setattr(store, "projects", listed)

    world.folio.learn()
    assert _goal_of(store, goal).state == "open", "with a reviewer, the miss waits for it"
    told: list[bool] = []
    monkeypatch.setattr(world.folio, "changed", lambda: told.append(True))
    assert await world.folio.autopsies() is True
    assert told == [True], "the page is told the goal ended"
    missed = _goal_of(store, goal)
    assert (missed.state, missed.reason["cause"]) == ("missed", "execution")
    assert missed.reason["evidence"] == [{"run": failed[2].id, "quote": QUOTE}]
    (case,) = reviewer.cases
    assert [run["run"] for run in case.runs] == [run.id for run in failed]
    assert case.builders == {BUILDER, BUILT_ON}
    assert await world.folio.autopsies() is False, "each waiting goal is reviewed once"
    assert len(reviewer.cases) == 1
    world.folio.learn()
    assert await world.folio.autopsies() is False, "nothing waits any more"
    assert told == [True], "nothing ended: the page is not told"

    app = FastAPI()
    app.state.folio = world.folio
    app.include_router(router)
    page = TestClient(app).get("/api/folio").json()
    shown = {g["id"]: g for g in page["goals"]}
    assert shown[goal.id]["reason"]["cause"] == "execution"
    assert shown[goal.id]["reason"]["evidence"] == [{"run": failed[2].id, "quote": QUOTE}]
    (follow,) = [g for g in page["goals"] if g["state"] == "open"]
    assert follow["parents"] == [{"kind": "goal", "id": goal.id}]
    assert follow["trigger"]["kind"] == "missed_in_execution"


async def test_a_pass_that_is_not_paused_asks_the_reviewer(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The live app has a reviewer, so a miss the counts cannot explain waits for it: each
    pass that is not paused asks it after learning (``Folio._tick``), and the goal ends and
    frees its place among the 2 open."""
    goal, failed = await _a_miss_the_counts_cannot_explain(world, tmp_path, monkeypatch)
    reviewer = Reviewer(_answer("execution", run=failed[2].id))
    world.deps.examine = reviewer

    await world.folio.tick()
    missed = _goal_of(world.store, goal)
    assert (missed.state, missed.reason["cause"]) == ("missed", "execution")
    assert [[run["run"] for run in case.runs] for case in reviewer.cases] == [
        [run.id for run in failed]
    ]
    opened = world.store.goals(goal.project, states=("open",))
    assert [g.parents for g in opened if g.trigger.get("kind") == "missed_in_execution"] == [
        [{"kind": "goal", "id": goal.id}]
    ]
    await world.folio.tick()
    assert len(reviewer.cases) == 1, "a goal is reviewed once"


def test_the_app_asks_a_reviewer_on_the_configured_seats(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``install`` wires the reviewer: the live app asks ``autopsy.ask`` with its config and
    the seats the person is busy on, so a miss the counts cannot explain waits for it."""
    from dodaios.folio import loop

    monkeypatch.setattr(loop, "_current", None)
    config = SimpleNamespace(ui=SimpleNamespace(language="en"))
    asked: list[tuple[Any, Case, set[str]]] = []

    async def ask(
        given: Any, case: Case, *, occupied_seats: Any = None
    ) -> tuple[dict[str, Any] | None, str] | None:
        asked.append((given, case, occupied_seats()))
        return {"cause": ""}, REVIEWER

    monkeypatch.setattr(autopsy, "ask", ask)
    folio = loop.install(tmp_path, lambda: config)
    examine = folio.deps.examine
    assert examine is not None, "the live app asks a reviewer"
    found = Case(goal={}, runs=(), stored={"w0": FAILED[0]}, builders=frozenset({BUILT_ON}))
    finding = asyncio.run(autopsy.examine(found, examine))
    assert (finding.missing, finding.seat) == ("no_cause", REVIEWER)
    assert asked == [(config, found, set())]


def _goal_of(store: FolioStore, goal: Goal) -> Goal:
    (found,) = [g for g in store.goals(goal.project) if g.id == goal.id]
    return found


# ------------------------------------------------------------------ past the page the record reads


class _Clock:
    """``store.now_ms`` set by the test: when each row ended."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.at = 0
        monkeypatch.setattr(store_mod, "now_ms", lambda: self.at)


def _offer(store: FolioStore, clock: _Clock, at: int, ident: str, **fields: Any) -> Proposal:
    clock.at = at
    state = fields.pop("state", "proposed")
    made = Proposal(ident, "k", "scout", "fix", f"Work {ident}", "Do it.")
    added = store.add_proposal(replace(made, dedupe=ident, **fields))
    assert added is not None
    if state != "proposed":
        store.update_proposal(ident, state=state)
    found = store.proposal(ident)
    assert found is not None
    return found


def _ran(
    store: FolioStore, clock: _Clock, at: int, of: Proposal, state: str, note: str = ""
) -> Run:
    clock.at = at
    run = store.open_run(of, 1)
    return store.save_run(run, state=state, note=note, provider=BUILDER, seat=BUILT_ON)


def _capped(store: FolioStore) -> tuple[list[Run], list[Proposal]]:
    """A page of the record as Folio read it for every list before (and still reads for the
    overview's list of sources): the 400 newest runs and the 800 newest proposals."""
    return store.runs(project="k", limit=400), store.proposals(project="k", limit=800)


def _judged(store: FolioStore, now: int) -> list[goals.Waiting]:
    """A pass of ``Folio.learn`` over the page it reads (:func:`_capped`): the goals' ends,
    and the misses that wait for their reviewer."""
    waiting: list[goals.Waiting] = []
    goals.review(store, "k", now, waiting=waiting)
    return waiting


def test_what_ended_is_read_by_level_or_source_and_end_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The store's read of what ended, in the order it ended: after a moment (not at it),
    up to a moment (at it too), the oldest or the newest first, at the level a run opened
    at or of a source. Rows that ended in the same millisecond come by their id, in every
    read of the store as in Python (``end_key``)."""
    store, clock = FolioStore(tmp_path / "f.db"), _Clock(monkeypatch)
    one, two = _offer(store, clock, 1, "p"), _offer(store, clock, 2, "q", level=2)
    runs = [_ran(store, clock, 10 + n, (one, two)[n % 2], "failed") for n in range(6)]
    kept = _ran(store, clock, 20, two, "merged")
    store.update_proposal(two.id, level=1)  # changed later: its runs keep the level they ran at
    level_one = store.runs_ended("k", states=("failed", "merged"), level=1)
    assert [r.id for r in level_one] == [runs[4].id, runs[2].id, runs[0].id]
    level_two = store.runs_ended("k", states=("failed", "merged"), level=2, oldest_first=True)
    assert [r.id for r in level_two] == [runs[1].id, runs[3].id, runs[5].id, kept.id]
    assert {r.level for r in level_two} == {2}
    between = store.runs_ended("k", states=("failed",), after_ms=11, until_ms=14)
    assert [r.id for r in between] == [runs[4].id, runs[3].id, runs[2].id]
    first = store.runs_ended("k", states=("failed",), oldest_first=True, limit=2)
    assert [r.id for r in first] == [runs[0].id, runs[1].id]
    assert store.runs_ended("k", states=("closed",)) == []

    names = iter(["t4", "t2", "t0", "t3", "t1"])  # written in another order than their ids
    monkeypatch.setattr(store_mod, "new_id", lambda: next(names))
    same = [_ran(store, clock, 30, one, "closed") for _ in range(5)]
    order = ["t0", "t1", "t2", "t3", "t4"]
    assert [r.id for r in sorted(same, key=store_mod.end_key)] == order
    oldest = store.runs_ended("k", states=("closed",), oldest_first=True)
    assert [r.id for r in oldest] == order
    assert [r.id for r in store.runs_ended("k", states=("closed",))] == order[::-1]
    assert [r.id for r in store.runs(project="k", states=("closed",))] == order[::-1]
    assert [r.id for r in store.runs(states=("closed",))] == order[::-1]

    for n in range(3):
        _offer(store, clock, 40 + n, f"s{n}", source="signal", state="declined")
    _offer(store, clock, 50, "i0", source="idea", state="declined")
    signal = store.proposals_ended("k", states=("declined",), source="signal", after_ms=40)
    assert [p.id for p in signal] == ["s2", "s1"]
    tied = [_offer(store, clock, 60, f"t{n}", state="declined") for n in (3, 1, 2)]
    newest = [p.id for p in sorted(tied, key=store_mod.end_key, reverse=True)]
    assert newest == ["t3", "t2", "t1"]
    assert [p.id for p in store.proposals_ended("k", states=("declined",), after_ms=59)] == newest
    assert [p.id for p in store.proposals(states=("declined",))][:3] == newest


#: Runs of a ``folio.db`` from before runs held their cell and level: ``(id, proposal, data)``.
_OLD_RUNS = (
    ("of-q", "q", '{"level": 2}'),
    ("kept", "gone", '{"level": 2}'),
    ("plain", "gone", "{}"),
    ("damaged", "gone", "not json"),
    ("none", "gone", '{"level": 0}'),
    ("blank", "gone", '{"level": ""}'),
    ("fixed", "q", '{"corrected": true, "nudges": 3}'),
)


def _old_file(path: Path) -> Path:
    """A ``folio.db`` as origin/main wrote it, before runs held their cell, their level and
    how they ended in columns: one proposal ``q`` at level 3, and :data:`_OLD_RUNS`."""
    added = (
        ",\n    cell       TEXT NOT NULL DEFAULT '',\n    level      INTEGER NOT NULL DEFAULT 1,"
        "\n    corrected  INTEGER NOT NULL DEFAULT 0,\n    nudges     INTEGER NOT NULL DEFAULT 0"
        "\n);\nCREATE INDEX IF NOT EXISTS runs_state"
    )
    assert added in store_mod._SCHEMA
    old = store_mod._SCHEMA.replace(added, "\n);\nCREATE INDEX IF NOT EXISTS runs_state")
    raw = sqlite3.connect(path)
    raw.executescript(old)
    raw.execute(
        "INSERT INTO proposals (id, project, source, kind, title, prompt, level, dedupe,"
        " created_ms, updated_ms) VALUES ('q', 'k', 'idea', 'feature', 'Q', 'Do it.', 3, 'q', 1, 1)"
    )
    raw.executemany(
        "INSERT INTO runs (id, proposal, project, state, data, started_ms, updated_ms)"
        " VALUES (?, ?, 'k', 'failed', ?, 1, 2)",
        _OLD_RUNS,
    )
    raw.commit()
    raw.close()
    return path


def test_a_file_from_before_reads_each_run_at_the_level_it_was_read_at_then(
    tmp_path: Path,
) -> None:
    """A ``folio.db`` from before a run held its cell and its level: when it opens, each run
    gets the cell of its proposal and that cell's level; a run whose proposal is gone keeps
    no cell and gets the level it kept, else 1 (as for a level of 0 or none), once. Whether
    the person corrected it and its follow-up orders are read from its data into the
    columns its kind of work is counted by."""
    path = _old_file(tmp_path / "folio.db")
    store = FolioStore(path)
    read = {run.id: (run.cell, run.level) for run in store.runs(project="k")}
    assert read == {
        "of-q": ("idea/feature/3", 3),
        "kept": ("", 2),
        "plain": ("", 1),
        "damaged": ("", 1),
        "none": ("", 1),
        "blank": ("", 1),
        "fixed": ("idea/feature/3", 3),
    }
    conn, _ = store.database()
    ends = {str(r[0]): (r[1], r[2]) for r in conn.execute("SELECT id, corrected, nudges FROM runs")}
    assert ends == {ident: (0, 0) for ident, _, _ in _OLD_RUNS} | {"fixed": (1, 3)}
    assert {r.id for r in store.runs_ended("k", states=("failed",), level=3)} == {"of-q", "fixed"}
    assert [r.id for r in store.runs_ended("k", states=("failed",), level=0)] == []
    store.close()
    again = FolioStore(path).runs(project="k")
    assert {run.id: (run.cell, run.level) for run in again} == read


@pytest.mark.parametrize(
    ("column", "after"),
    [("cell", 1), ("cell", 40), ("level", 1), ("level", 40), ("corrected", 1), ("corrected", 9)],
)
def test_a_file_whose_opening_stopped_midway_is_brought_up_to_date_when_it_opens_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, column: str, after: int
) -> None:
    """Opening a file from before is stopped (as a crash, a full disk or a locked file stop
    it) right after the column is added, or while it is filled. Each column is added and
    filled in one transaction, so the file keeps neither or both, and the next opening
    gives every run the cell and the level a first opening that went through gives."""
    clean = FolioStore(_old_file(tmp_path / "clean.db"))
    wanted = {run.id: (run.cell, run.level) for run in clean.runs(project="k")}
    clean.close()
    path = _old_file(tmp_path / "folio.db")
    connect = sqlite3.connect

    def stopped(*args: Any, **kwargs: Any) -> sqlite3.Connection:
        conn = connect(*args, **kwargs)
        filling = [False]
        fill = f"UPDATE runs SET {column} ="  # noqa: S608 - the start of the fill, matched

        conn.set_trace_callback(lambda sql: filling.__setitem__(0, sql.startswith(fill)))
        conn.set_progress_handler(lambda: int(filling[0]), after)
        return conn

    monkeypatch.setattr(store_mod.sqlite3, "connect", stopped)
    with pytest.raises(sqlite3.OperationalError, match="interrupted"):
        FolioStore(path)
    monkeypatch.undo()
    raw = sqlite3.connect(path)
    have = {str(row[1]) for row in raw.execute("PRAGMA table_info(runs)")}
    raw.close()
    added = ("cell", "level", "corrected")
    before = added[: added.index(column)]
    assert [name in have for name in added] == [name in before for name in added], have
    again = FolioStore(path)
    assert {run.id: (run.cell, run.level) for run in again.runs(project="k")} == wanted
    assert wanted["of-q"] == ("idea/feature/3", 3)
    conn, _ = again.database()
    assert conn.execute("SELECT corrected, nudges FROM runs WHERE id = 'fixed'").fetchone() == (
        1,
        3,
    )


@pytest.mark.parametrize("past", ["window", "before", "stretch", "proposals"])
def test_a_goal_is_judged_by_its_own_rows_however_far_back_they_lie(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, past: str
) -> None:
    """More than 400 runs and 800 proposals ended after what a goal is judged by: its window,
    the runs its baseline counted, a run that broke its window's stretch, or the proposals
    of a source goal's window. A page of the newest 400 runs and 800 proposals no longer holds
    them; the
    goal's window, its numbers and the cause of its miss are read from ``folio.db`` all the
    same."""
    store, clock = FolioStore(tmp_path / "f.db"), _Clock(monkeypatch)
    work = _offer(store, clock, 1, "p")
    other = _offer(store, clock, 2, "q", level=2)
    if past == "proposals":
        for n in range(4):
            _offer(store, clock, 10 + n, f"b{n}", source="signal", state="merged")
        window_at = 100
        for n in range(4):
            _offer(store, clock, window_at + n, f"w{n}", source="signal", state="declined")
        goal = store.open_goal(
            Goal(
                id="",
                project="k",
                kind="source",
                subject="signal",
                metric="bad_proposals",
                target=2,
                span=4,
                unit="proposals",
                baseline={"counted": 4, "value": 0},
                after_ms=OPENED,
                opened_ms=OPENED,
            )
        )
    else:
        for n in range(10):
            _ran(store, clock, 10 + n, work, "merged")
        goal = store.open_goal(replace(_level_goal(10, 10), id="", opened_ms=OPENED))
        if past == "stretch":
            _ran(store, clock, 55, work, "stopped", f"{CLI_KEPT_FAILING}exit code 1")
        # Runs that do not count for the goal and get nothing through the judge.
        start = 200 if past == "window" else 60
        for n in range(450):
            _ran(store, clock, start + n, other, "declined")
        window_at = 100 if past == "window" else 600
        for n in range(5):
            _ran(store, clock, window_at + n, work, "failed", FAILED[n])
    for n in range(850):
        _offer(store, clock, 2_000 + n, f"x{n}", source="idea", level=2)

    seen = goals.window(store, goal)
    assert len(seen) == goal.span and seen[0].updated_ms == window_at
    stopped = store.runs_ended("k", states=("stopped",))
    held = {"before": goals._before(store, goal), "stretch": stopped}.get(past, seen)
    assert len(held) == {"before": 10, "stretch": 1}.get(past, goal.span)
    page = {row.id for rows in _capped(store) for row in rows}
    assert page.isdisjoint(row.id for row in held), (
        "a page of the newest 400 runs and 800 proposals holds none"
    )
    cause = "surroundings" if past == "stretch" else None
    found = goals.diagnose(store, goal, seen)
    assert (found.cause if found else None) == cause, "read from folio.db"

    clock.at = 5_000
    waiting = _judged(store, 5_000)
    if cause is None:
        assert [w[0].id for w in waiting] == [goal.id], "it waits for its reviewer"
    else:
        assert waiting == [] and _ended(store, goal).reason["cause"] == cause


@pytest.mark.parametrize("newer", [0, 450], ids=["on-the-page", "past-the-page"])
@pytest.mark.parametrize(
    ("failed", "merged", "state"),
    [("v1", "v2", "open"), ("v2", "v1", "met")],
    ids=["failed-first-by-id", "merged-first-by-id"],
)
def test_runs_that_end_in_the_same_millisecond_follow_their_ids(
    tmp_path: Path, newer: int, failed: str, merged: str, state: str
) -> None:
    """Two runs the person merges in one pass of the review end in the same millisecond. A
    level-1 goal (10 of 10 before it) holds 2 clean of its first four runs; the fifth is the
    one of the two that ended at 104 whose id comes first, inserted first or not: 2 of 5
    waits for its reviewer, 3 of 5 is met. Whether a page of the 400 newest runs holds the
    window or 450 newer runs pushed it out, the goal reads the same rows and ends the same way."""
    store = FolioStore(tmp_path / "f.db")
    goal = _goal(store, _before("c" * 10))
    window = [
        _run("w0", "merged", 100),
        _run("w1", "merged", 101),
        _run("w2", "failed", 102, note=FAILED[2]),
        _run("w3", "failed", 103, note=FAILED[3]),
        _run(failed, "failed", 104, note=FAILED[4]),
        _run(merged, "merged", 104),
    ]
    keep(store, [*_before("c" * 10), *window], [proposal("p")])
    above = [ended(f"d{n}", "q", "declined", 200 + n) for n in range(newer)]
    keep(store, above, [proposal("q", level=2)])
    fifth = min(failed, merged)
    seen = goals.window(store, goal)
    assert [r.id for r in seen] == ["w0", "w1", "w2", "w3", fifth]
    assert seen == sorted(window, key=store_mod.end_key)[:5]

    waiting = _judged(store, NOW)
    assert _ended(store, goal).state == state
    assert [w[0].id for w in waiting] == ([goal.id] if state == "open" else [])


@pytest.mark.parametrize(
    ("held", "merged", "cause"),
    [("a1", "z1", None), ("z1", "a1", "surroundings")],
    ids=["held-first-by-id", "merged-first-by-id"],
)
def test_a_held_run_and_a_merge_in_the_same_millisecond_follow_their_ids(
    tmp_path: Path, held: str, merged: str, cause: str | None
) -> None:
    """A run held because its coding CLI kept failing and a merge end in the same
    millisecond. In the order of their ids, the merge after the held run ends its stretch and
    the five failures after it are ordinary; the merge before it leaves the held run in the
    stretch of the failures."""
    store = FolioStore(tmp_path / "f.db")
    before = _before("c" * 10)
    goal = _goal(store, before)
    stopped = _run(held, "stopped", 60, note=f"{CLI_KEPT_FAILING}the process exited with code 1")
    found = _diagnose(store, goal, [*before, stopped, _run(merged, "merged", 60), *_failed()])
    assert (found.cause if found else None) == cause


def test_a_goal_opens_with_the_baseline_of_its_level_however_far_back_it_lies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """3 clean and 2 failed level-1 runs, then 450 declined level-2 runs: a page of the 400
    newest runs holds none of the level-1 runs. The project is at level 1, and the goal opens
    with the last 5 level-1 runs of ``folio.db``: its baseline, the runs its trigger names, its
    guardrail's baseline and its prediction, where the page would have too few to say. A
    window of 0 of 5 then waits for its reviewer (once in 98 windows at 3 of 5) instead of
    ending as chance with nothing before it."""
    store, clock = FolioStore(tmp_path / "f.db"), _Clock(monkeypatch)
    work, above = _offer(store, clock, 1, "p"), _offer(store, clock, 2, "q", level=2)
    marks = ("merged", "failed", "merged", "failed", "merged")
    before = [_ran(store, clock, 10 + n, work, mark) for n, mark in enumerate(marks)]
    for n in range(450):
        _ran(store, clock, 100 + n, above, "declined")
    runs, _ = _capped(store)
    assert {r.proposal for r in runs} == {above.id}, "the page holds no level-1 run"

    clock.at = 1_000
    assert goals.review(store, "k", 1_000) is True
    (goal,) = [g for g in store.goals("k", states=("open",)) if g.kind == "level"]
    assert (goal.subject, goal.after_ms, goal.baseline) == ("1", 1_000, {"counted": 5, "value": 3})
    assert goal.trigger["runs"] == [run.id for run in reversed(before)]
    assert goal.guardrails == [
        {"metric": "median_nudges", "baseline": {"counted": 5, "value": 0.0}}
    ]
    assert goal.prediction == {
        "value": 3,
        "span": 5,
        "so_far": {"counted": 5, "value": 3},
        "too_few": False,
        "needed": 3,
    }

    for n in range(5):
        _ran(store, clock, 2_000 + n, work, "failed", FAILED[n])
    clock.at = 3_000
    assert [w[0].id for w in _judged(store, 3_000)] == [goal.id], "0 of 5 after 3 of 5"


def test_a_run_is_at_the_level_it_opened_at_however_far_back_its_proposal_lies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Five runs of a level-2 proposal failed before Folio wrote anything more about them (in
    the brief or the start), then 850 newer proposals pushed that proposal out of the page
    Folio reads. They are level-2 runs all the same, on the page as in ``folio.db``, so a
    level-1 goal's window is the five clean level-1 runs that followed: met."""
    store, clock = FolioStore(tmp_path / "f.db"), _Clock(monkeypatch)
    work, above = _offer(store, clock, 1, "p"), _offer(store, clock, 2, "q", level=2)
    for n in range(10):
        _ran(store, clock, 10 + n, work, "merged")
    goal = store.open_goal(replace(_level_goal(10, 10), id="", opened_ms=OPENED))
    for n in range(5):
        clock.at = 100 + n
        store.save_run(store.open_run(above, 1), state="failed", note=FAILED[n])
    for n in range(850):
        _offer(store, clock, 200 + n, f"x{n}", source="idea")
    clean = [_ran(store, clock, 2_000 + n, work, "merged") for n in range(5)]
    runs, proposals = _capped(store)
    assert above.id not in {p.id for p in proposals}, "its proposal is past the page"
    assert {r.level for r in runs if r.proposal == above.id} == {2}
    assert [r.id for r in goals.window(store, goal)] == [r.id for r in clean]

    clock.at = 3_000
    assert goals.review(store, "k", 3_000) is True
    assert _ended(store, goal).state == "met"


async def test_which_level_goal_opens_does_not_depend_on_the_goals_that_are_open(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Which goal the record asks for is read from the last runs of each level in
    ``folio.db``, whatever an open goal's window holds. Five clean level-1 runs fill an open
    nudges goal's window; three level-1 runs fail, 450 level-2 runs are declined, two
    level-1 runs merge. A page of the 400 newest runs holds the last two: the project is at
    level 1, and its goal opens with the last 5 level-1 runs of ``folio.db``, 2 of 5."""
    key = await ready(world, tmp_path, mode=1)
    store = world.store
    clock = _Clock(monkeypatch)
    clock.at = store_mod.time.time_ns() // 1_000_000
    (work,) = store.proposals(project=key)
    for gone in store.goals(key, states=("open",)):
        store.settle_goal(gone, "given_up", {}, clock.at, reason={"code": "test"})
    start = clock.at
    store.open_goal(
        Goal(
            id="",
            project=key,
            kind="nudges",
            subject="",
            metric="median_nudges",
            target=1,
            span=5,
            unit="runs",
            baseline={"counted": 5, "value": 3.0},
            after_ms=start,
            opened_ms=start,
        )
    )
    for n in range(5):
        _ran(store, clock, start + 1 + n, work, "merged")
    for n in range(3):
        _ran(store, clock, start + 10 + n, work, "failed", FAILED[n])
    above = store.add_proposal(replace(work, id="", dedupe="above", title="Above", level=2))
    assert above is not None
    for n in range(450):
        _ran(store, clock, start + 20 + n, above, "declined")
    for n in range(2):
        _ran(store, clock, start + 500 + n, work, "merged")

    clock.at = start + 1_000
    world.folio.learn()
    (opened,) = [g for g in store.goals(key, states=("open",)) if g.kind == "level"]
    assert (opened.subject, opened.baseline) == ("1", {"counted": 5, "value": 2})


async def test_folio_learns_from_the_rows_a_goal_is_judged_by(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The baseline of a waiting goal lies behind 450 newer runs, past the page ``Folio``
    once read for its lists: ``learn`` still reads it, so the miss waits for its reviewer
    instead of ending as chance with too few runs before it."""
    key = await ready(world, tmp_path, mode=1)
    store = world.store
    clock = _Clock(monkeypatch)
    clock.at = store_mod.time.time_ns() // 1_000_000
    (work,) = store.proposals(project=key)
    for gone in store.goals(key, states=("open",)):
        store.settle_goal(gone, "given_up", {}, clock.at, reason={"code": "test"})
    start = clock.at
    for n in range(10):
        _ran(store, clock, start + n, work, "merged")
    goal = store.open_goal(
        replace(_level_goal(10, 10), id="", project=key, after_ms=start + 20, opened_ms=start + 20)
    )
    clock.at = start + 30
    above = store.add_proposal(replace(work, id="", dedupe="above", title="Above", level=2))
    assert above is not None
    for n in range(450):
        _ran(store, clock, start + 40 + n, above, "declined")
    failed = [_ran(store, clock, start + 600 + n, work, "failed", FAILED[n]) for n in range(5)]
    world.deps.examine = Reviewer(_answer("execution", run=failed[2].id))

    clock.at = start + 1_000
    world.folio.learn()
    assert _goal_of(store, goal).state == "open", "not chance: 0 of 5 against 10 of 10"
    assert await world.folio.autopsies() is True
    assert _goal_of(store, goal).reason["cause"] == "execution"


async def test_a_pass_with_no_goal_waiting_reads_nothing_more(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cost follows change: ``learn`` read the record and left nothing for the reviewer, so
    ``autopsies`` reads nothing and asks nobody."""
    await ready(world, tmp_path, mode=1)
    reviewer = Reviewer(_answer("execution"))
    world.deps.examine = reviewer
    world.folio.learn()

    def no_read(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("read the record again")

    for name in ("runs", "proposals", "projects", "goals", "journal", "runs_ended"):
        monkeypatch.setattr(world.store, name, no_read)
    assert await world.folio.autopsies() is False
    assert reviewer.cases == []


# ------------------------------------------------------------------ every decision reads folio.db


def _app(world: World) -> TestClient:
    app = FastAPI()
    app.state.folio = world.folio
    app.include_router(router)
    return TestClient(app)


async def test_the_level_and_the_goal_it_asks_for_are_read_from_folio_db(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Five clean level-1 runs, one level-3 run the person sealed, 398 level-2 runs of which
    every third failed, then two clean level-1 runs. A page of the 400 newest runs holds
    only the last two of level 1: by it alone the project would be at level 1.
    ``folio.db`` says level 2 (5 of 5 at level 1; at level 2, 3 of the last 5 clean and 2
    failed), and so do the page and the goal that opens: reach level 3, holding the last 5
    level-2 runs, the runs its rule looked at, and predicting from all 398. The page's
    counts are those the level was decided from: the last 5 runs of levels 1 and 2."""
    key = await ready(world, tmp_path, mode=1)
    store = world.store
    clock = _Clock(monkeypatch)
    clock.at = store_mod.time.time_ns() // 1_000_000
    (work,) = store.proposals(project=key)
    for gone in store.goals(key, states=("open",)):
        store.settle_goal(gone, "given_up", {}, clock.at, reason={"code": "test"})
    start = clock.at
    for n in range(5):
        _ran(store, clock, start + n, work, "merged")
    sealed = store.add_proposal(replace(work, id="", dedupe="sealed", title="Sealed", level=3))
    above = store.add_proposal(replace(work, id="", dedupe="above", title="Above", level=2))
    assert sealed is not None and above is not None
    _ran(store, clock, start + 50, sealed, "merged")
    level_two = [
        _ran(store, clock, start + 100 + n, above, "failed" if n % 3 == 0 else "merged")
        for n in range(398)
    ]
    for n in range(2):
        _ran(store, clock, start + 600 + n, work, "merged")
    page = store.runs(project=key, limit=400)
    assert capability.level(page)["now"] == 1, "the page alone would say level 1"

    clock.at = start + 1_000
    world.folio.learn()
    (goal,) = [g for g in store.goals(key, states=("open",)) if g.kind == "level"]
    looked = [run.id for run in level_two[::-1][:5]]
    assert (goal.subject, goal.baseline) == ("2", {"counted": 5, "value": 3})
    assert goal.trigger == {"kind": "below_top_level", "runs": looked, "proposals": []}
    assert goal.guardrails == [
        {"metric": "median_nudges", "baseline": {"counted": 5, "value": 0.0}}
    ]
    assert goal.prediction == {
        "value": 3,
        "span": 5,
        "so_far": {"counted": 398, "value": 265},
        "too_few": False,
        "needed": 3,
    }
    (shown,) = [p for p in _app(world).get("/api/folio").json()["projects"] if p["key"] == key]
    assert shown["level"] == {"now": 2, "settled": 10, "merged": 8, "clean": 8}


DAY_MS = 86_400_000


async def _choosing(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[str, _Clock]:
    """A project at mode 2 whose own proposal and goals are out of the way, and the clock."""
    key = await ready(world, tmp_path, mode=2)
    store = world.store
    clock = _Clock(monkeypatch)
    clock.at = store_mod.time.time_ns() // 1_000_000
    for waiting in store.proposals(project=key):
        store.update_proposal(waiting.id, state="discarded")
    for gone in store.goals(key, states=("open",)):
        store.settle_goal(gone, "given_up", {}, clock.at, reason={"code": "test"})
    return key, clock


def _free(world: World, key: str, stamp: int) -> dict[str, Any]:
    """What ``Folio._free`` lets start by itself at ``stamp``: each proposal's kind of work."""
    project = world.store.project(key)
    assert project is not None
    return {c.proposal.id: c for c in world.folio._free(project, 0, stamp)}


async def test_the_next_run_is_chosen_from_folio_db_however_far_back_its_record_lies(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Six clean level-1 fixes, a level-2 feature proposed then, 400 level-2 feature runs whose
    newest 3 merged as built after 5 that failed, then 800 proposals the person turned down
    and a new fix. A page of the 400 newest runs and 800 proposals holds neither a fix's run
    nor the waiting feature. The choice reads folio.db: both may start (level 2), fixes are
    mastered and features still being learned, so the feature goes first, for a reason true
    of its 400 runs: 3 of the newest 4 clean against 0 of the 4 before."""
    key, clock = await _choosing(world, tmp_path, monkeypatch)
    store, start = world.store, clock.at
    fixes = _offer(store, clock, start, "hist-fix", project=key, state="merged")
    made = _offer(store, clock, start + 1, "hist-feature", project=key, state="merged")
    features = store.update_proposal(made.id, kind="feature", level=2)
    assert features is not None
    for n in range(6):
        _ran(store, clock, start + 10 + n, fixes, "merged")
    feature = _offer(store, clock, start + 20, "cand-feature", project=key, kind="feature", level=2)
    for n in range(400):
        clean = n >= 397 or (n < 392 and n % 2 == 0)
        _ran(store, clock, start + 100 + n, features, "merged" if clean else "failed")
    for n in range(800):
        _offer(
            store,
            clock,
            start + 600 + n,
            f"x{n:03d}",
            project=key,
            source="idea",
            state="discarded",
        )
    fix = _offer(store, clock, start + 1_500, "cand-fix", project=key)
    assert {r.proposal for r in store.runs(project=key, limit=400)} == {features.id}
    assert feature.id not in {p.id for p in store.proposals(project=key, limit=800)}

    stamp = start + 1_500 + DAY_MS + 1
    assert world.folio._level(key)["now"] == 2
    free = _free(world, key, stamp)
    assert sorted(free) == [feature.id, fix.id], "a proposal older than any page may start"
    mastered, learning = free[fix.id].cell, free[feature.id].cell
    assert mastered is not None and learning is not None
    assert (mastered.settled, mastered.clean, mastered.mastered) == (6, 6, True)
    assert (learning.settled, learning.clean, learning.count("failed")) == (400, 199, 201)
    assert learning.outcomes[:8] == ("clean",) * 3 + ("failed",) * 5
    picked = choice.choose(list(free.values()), now=stamp)
    assert picked is not None
    assert (picked.proposal.id, picked.reason) == (feature.id, "learning_only")
    assert picked.fields == {"recent": 3, "before": 0, "n": 4}


async def test_a_kind_of_work_rests_by_its_runs_however_far_back_and_the_page_says_so(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Six level-1 tests that never merged, then 400 clean fixes. A page of the 400 newest runs
    holds no test's run, so by it alone tests would not rest. folio.db says they rest: Folio
    starts the waiting test by itself no more, and the page marks it as waiting for the
    person and its kind of work as resting, as the choice reads it."""
    key, clock = await _choosing(world, tmp_path, monkeypatch)
    store, start = world.store, clock.at
    tests = _offer(store, clock, start, "hist-test", project=key, kind="test", state="merged")
    fixes = _offer(store, clock, start + 1, "hist-fix", project=key, state="merged")
    for n in range(6):
        _ran(store, clock, start + 10 + n, tests, "failed")
    for n in range(400):
        _ran(store, clock, start + 100 + n, fixes, "merged")
    test = _offer(store, clock, start + 600, "cand-test", project=key, kind="test")
    fix = _offer(store, clock, start + 601, "cand-fix", project=key)
    assert {r.proposal for r in store.runs(project=key, limit=400)} == {fixes.id}

    assert sorted(_free(world, key, start + 601 + DAY_MS)) == [fix.id], "tests rest"
    page = _app(world).get("/api/folio").json()
    waits = {p["id"]: p["needs_seal"] for p in page["proposals"] if p["project"] == key}
    assert (waits[test.id], waits[fix.id]) == (True, False)
    (known,) = [known for known in page["record"] if known["project"] == key]
    standing = {(c["kind"], c["level"]): (c["standing"], c["settled"]) for c in known["cells"]}
    assert standing == {("test", 1): ("resting", 6), ("fix", 1): ("", 400)}


async def test_the_level_lets_work_start_as_folio_db_says_however_old_its_runs(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Five clean level-1 runs, then 400 level-2 runs the coding agent declined. By a page of the
    400 newest runs the project is at level 1; folio.db says 2 (declined runs do not
    count). A level-2 proposal starts by itself, and the page does not say it waits."""
    key, clock = await _choosing(world, tmp_path, monkeypatch)
    store, start = world.store, clock.at
    ones = _offer(store, clock, start, "hist-one", project=key, state="merged")
    made = _offer(
        store, clock, start + 1, "hist-two", project=key, kind="feature", state="declined"
    )
    twos = store.update_proposal(made.id, level=2)
    assert twos is not None
    for n in range(5):
        _ran(store, clock, start + 10 + n, ones, "merged")
    for n in range(400):
        _ran(store, clock, start + 100 + n, twos, "declined")
    two = _offer(store, clock, start + 600, "cand-two", project=key, kind="chore", level=2)
    assert capability.level(store.runs(project=key, limit=400))["now"] == 1, "the page says 1"

    assert world.folio._level(key)["now"] == 2
    assert sorted(_free(world, key, start + 600 + DAY_MS)) == [two.id]
    page = _app(world).get("/api/folio").json()
    (shown,) = [p for p in page["proposals"] if p["id"] == two.id]
    assert shown["needs_seal"] is False


async def test_the_choice_of_the_next_run_reads_folio_db_off_the_event_loop(
    world: World, tmp_path: Path
) -> None:
    """A pass that starts work by itself reads what it chooses by in a worker thread, so
    however much of folio.db that is, it never holds up the event loop."""
    await ready(world, tmp_path, mode=2)
    conn, _ = world.store.database()
    threads: list[int] = []

    def traced(sql: str) -> None:
        if "state IN ('proposed')" in sql:  # the proposals that may start
            threads.append(threading.get_ident())

    conn.set_trace_callback(traced)
    world.thread.script = [build_mul]
    await world.folio.tick()
    conn.set_trace_callback(None)
    await world.finish_runs()
    assert len(world.store.runs()) == 1, "the pass chose and started the work"
    assert threads and threading.get_ident() not in threads


def test_a_source_rests_by_its_last_decided_proposals_however_far_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An issue declined long ago, 800 ideas since, then two issues turned down: by folio.db
    the last 3 decided issues were all unwanted, so issues rest, the rest begun by the same
    3 proposals the source goal next to it holds. A merged issue after the rest began ends
    it, also with 800 proposals after the merge."""
    store, clock = FolioStore(tmp_path / "f.db"), _Clock(monkeypatch)
    _offer(store, clock, 10, "old0", source="issue", state="declined")
    for n in range(800):
        _offer(
            store,
            clock,
            100 + n,
            f"x{n:03d}",
            source="idea",
            state="discarded" if n % 2 else "merged",
        )
    _offer(store, clock, 2_000, "new0", source="issue", state="declined")
    _offer(store, clock, 2_001, "new1", source="issue", state="discarded")
    on_the_page = [p.id for p in _capped(store)[1] if p.source == "issue"]
    assert on_the_page == ["new1", "new0"], "the page holds two of the three"

    assert record.sync_rests(store, "k", 3_000) is True
    (rest,) = store.rests("k")
    assert (rest.source, rest.last, rest.since_ms) == ("issue", "new1", 2_001)
    assert (rest.declined, rest.discarded) == (2, 1)
    goals.review(store, "k", 3_000)
    (goal,) = [g for g in store.goals("k", states=("open",)) if g.subject == "issue"]
    assert goal.trigger["proposals"] == ["new1", "new0", "old0"], "the rule's rows, the rest's"

    _offer(store, clock, 3_100, "fixed", source="issue", state="merged")
    for n in range(800):
        _offer(
            store,
            clock,
            3_200 + n,
            f"y{n:03d}",
            source="idea",
            state="merged" if n % 2 else "discarded",
        )
    assert "fixed" not in {p.id for p in _capped(store)[1]}
    assert record.sync_rests(store, "k", 5_000) is True
    assert store.rests("k") == [], "a merge after the rest began ends it"


@pytest.mark.parametrize(
    ("old", "new", "asked_on_the_page", "baseline", "prediction"),
    [
        (
            ("merged", "merged", "declined", "declined"),
            2,
            True,
            {"counted": 4, "value": 4},
            {"value": 3, "so_far": {"counted": 6, "value": 4}, "too_few": False},
        ),
        (
            ("declined",),
            1,
            False,
            {"counted": 2, "value": 2},
            {"value": None, "so_far": {"counted": 2, "value": 2}, "too_few": True},
        ),
    ],
    ids=["the-page-holds-two-of-four", "the-page-holds-too-few-to-ask"],
)
def test_a_source_goal_is_asked_for_and_opens_from_folio_db(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    old: tuple[str, ...],
    new: int,
    asked_on_the_page: bool,
    baseline: dict[str, int],
    prediction: dict[str, Any],
) -> None:
    """A source's older decided proposals, 800 newer proposals of another source, then the
    source's newest declined ones: a page of the 800 newest proposals holds only those. The
    rule reads the source's last 4 decided proposals from ``folio.db``, so it asks for the
    goal even when the page alone would not, and the goal opens holding exactly those 4:
    its baseline, the declined ones behind its trigger, its guardrail's baseline, and a
    prediction from every decided proposal of the source."""
    store, clock = FolioStore(tmp_path / "f.db"), _Clock(monkeypatch)
    older = [
        _offer(store, clock, 10 + n, f"old{n}", source="signal", state=state)
        for n, state in enumerate(old)
    ]
    for n in range(800):
        _offer(store, clock, 100 + n, f"x{n}", source="idea")
    newer = [
        _offer(store, clock, 2_000 + n, f"new{n}", source="signal", state="declined")
        for n in range(new)
    ]
    on_the_page = [
        p for p in _capped(store)[1] if p.source == "signal" and p.state in record.DECIDED
    ][: goals.SOURCE_LOOK]
    assert [p.id for p in on_the_page] == [p.id for p in newer[::-1]]
    assert (len(on_the_page) >= goals.SOURCE_OPEN_AT) is asked_on_the_page

    clock.at = 3_000
    assert goals.review(store, "k", 3_000) is True
    (goal,) = [g for g in store.goals("k", states=("open",)) if g.kind == "source"]
    looked = [*newer[::-1], *older[::-1]][:4]
    assert (goal.subject, goal.after_ms, goal.baseline) == ("signal", 3_000, baseline)
    behind = [p.id for p in looked if p.state == "declined"]
    assert goal.trigger == {"kind": "unwanted_proposals", "runs": [], "proposals": behind}
    assert goal.guardrails == [
        {"metric": "started_proposals", "baseline": {"counted": len(looked), "value": 0}}
    ]
    assert goal.prediction == {**prediction, "span": 4, "needed": 3}


def test_a_nudges_goal_is_asked_for_and_opens_from_folio_db(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Five merged runs that needed 3 follow-up orders each, then 400 runs held while the
    coding CLI kept failing: a page of the 400 newest runs holds no settled run. The
    rule reads the last 5 settled runs from ``folio.db``, a median of 3, above 2, and the
    goal opens holding them."""
    store, clock = FolioStore(tmp_path / "f.db"), _Clock(monkeypatch)
    work = _offer(store, clock, 1, "p")
    pushed: list[Run] = []
    for n in range(5):
        clock.at = 10 + n
        pushed.append(store.save_run(store.open_run(work, 1), state="merged", nudges=3))
    for n in range(400):
        _ran(store, clock, 100 + n, work, "stopped", f"{CLI_KEPT_FAILING}exit code 1")
    assert not [r for r in _capped(store)[0] if r.state in record.SETTLED], "the page holds none"

    clock.at = 1_000
    assert goals.review(store, "k", 1_000) is True
    (goal,) = [g for g in store.goals("k", states=("open",)) if g.kind == "nudges"]
    assert goal.baseline == {"counted": 5, "value": 3.0}
    looked = [run.id for run in pushed[::-1]]
    assert goal.trigger == {"kind": "many_follow_ups", "runs": looked, "proposals": []}
    assert goal.guardrails == [{"metric": "clean_runs", "baseline": {"counted": 5, "value": 5}}]
    assert goal.prediction == {
        "value": 3.0,
        "span": 5,
        "so_far": {"counted": 5, "value": 3.0},
        "too_few": False,
        "needed": 3,
    }


async def test_a_run_stays_at_the_level_it_opened_at_whatever_its_proposal_says_since(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The person approves an idea at level 1 and its run opens before the critic's answer
    sets the idea to level 3. The run is a level-1 run from then on: the project's level,
    the level-1 runs a goal counts, the record's kind of work and the page all count it at
    level 1, while the proposal says level 3."""
    key = await ready(world, tmp_path, mode=1)
    store = world.store
    idea = store.add_proposal(
        Proposal(
            id="",
            project=key,
            source="person",
            kind="feature",
            title="An idea",
            prompt="Do it.",
            dedupe="idea",
        )
    )
    assert idea is not None and idea.level == 1
    run = store.open_run(idea, 1)
    store.update_proposal(idea.id, level=3)  # the critic answered after the run opened
    store.save_run(run, state="merged")
    later = store.proposal(idea.id)
    assert later is not None and later.level == 3

    assert [r.id for r in capability.last_runs(store, key) if r.level == 1] == [run.id]
    counted = store.runs_ended(key, states=capability.COUNTED, level=1)
    assert [r.id for r in counted] == [run.id]
    cells = record.cells(store, key)
    assert [cell.runs for key_, cell in cells.items() if key_ == ("person", "feature", 1)] == [
        (run.id,)
    ]
    assert store_mod.cell_parts(run.cell) == ("person", "feature", 1)
    page = _app(world).get("/api/folio").json()
    (cell,) = [c for known in page["record"] for c in known["cells"] if c["source"] == "person"]
    assert (cell["kind"], cell["level"], cell["settled"]) == ("feature", 1, 1)


async def test_a_waiting_goal_learned_again_in_the_same_pass_is_reviewed_once(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A discard learns its project again in a worker thread (``Folio.discard``), maybe
    between a pass's ``learn`` and its ``autopsies``: the goal waiting for its reviewer is
    still asked about once."""
    goal, failed = await _a_miss_the_counts_cannot_explain(world, tmp_path, monkeypatch)
    reviewer = Reviewer(_answer("execution", run=failed[2].id))
    world.deps.examine = reviewer
    world.folio.learn()
    await world.folio.discard(failed[0].proposal)
    assert await world.folio.autopsies() is True
    assert len(reviewer.cases) == 1, "one model call"
    assert _goal_of(world.store, goal).reason["cause"] == "execution"


async def test_one_pass_ends_every_waiting_goal_the_reviewer_proves(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two projects, each with a miss the counts cannot explain, and a reviewer who proves
    each was the coding agent's: one pass of ``Folio.autopsies`` asks about each once and
    ends both, the second too after the first ended."""
    first, _ = await _a_miss_the_counts_cannot_explain(world, tmp_path / "a", monkeypatch)
    second, _ = await _a_miss_the_counts_cannot_explain(world, tmp_path / "b", monkeypatch)
    asked: list[Case] = []

    async def reviewer(case: Case) -> tuple[dict[str, Any], str]:
        asked.append(case)
        return _answer("execution", run=case.runs[2]["run"]), REVIEWER

    world.deps.examine = reviewer
    world.folio.learn()
    assert await world.folio.autopsies() is True
    assert len(asked) == 2
    for goal in (first, second):
        ended_as = _goal_of(world.store, goal)
        assert (ended_as.state, ended_as.reason["cause"]) == ("missed", "execution"), goal.id


class _Judging:
    """Folio's lock around its goals, telling ``asked`` when the thread named ``discard`` has
    to wait for it."""

    def __init__(self, asked: threading.Event) -> None:
        self._lock, self._asked = threading.Lock(), asked

    def __enter__(self) -> None:
        if self._lock.acquire(blocking=False):
            return
        if threading.current_thread().name == "discard":
            self._asked.set()
        self._lock.acquire()

    def __exit__(self, *exc: object) -> None:
        self._lock.release()


async def test_a_discard_while_a_missed_goal_ends_opens_no_second_goal_of_its_kind(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A miss the reviewer proved was the coding agent's ends in one worker thread
    (``Folio.autopsies``), which opens its follow-up once it has read the follow-up's
    prediction. A discard learns the project in another (``Folio.discard``) right then. The
    discard waits for the miss to end, so it finds the follow-up open: one level goal, never
    two. Each thread waits on the other's signal, so the order is the same every time."""
    goal, failed = await _a_miss_the_counts_cannot_explain(world, tmp_path, monkeypatch)
    folio, store = world.folio, world.store
    world.deps.examine = Reviewer(_answer("execution", run=failed[2].id))
    folio.learn()
    ((missed, result, case),) = folio._waiting.values()
    finding = await autopsy.examine(case, world.deps.examine)
    assert (missed.id, finding.cause) == (goal.id, "execution")
    inside, asked = threading.Event(), threading.Event()
    folio._judging = _Judging(asked)  # type: ignore[assignment]
    predicted = goals._predicted

    def held(store_: FolioStore, goal_: Goal) -> dict[str, Any]:
        # The follow-up's prediction is read before it opens: the discard comes right then,
        # and the miss goes on once the discard waits for the lock, or was done without it.
        if threading.current_thread().name == "autopsies":
            inside.set()
            asked.wait(60)
        return predicted(store_, goal_)

    monkeypatch.setattr(goals, "_predicted", held)
    project = store.project(goal.project)
    assert project is not None

    def discard() -> None:
        inside.wait(60)
        folio._learn(project, store_mod.now_ms())
        asked.set()

    threads = [
        threading.Thread(target=folio._settle_missed, args=(missed, result, finding), name=name)
        if name == "autopsies"
        else threading.Thread(target=discard, name=name)
        for name in ("autopsies", "discard")
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert inside.is_set() and asked.is_set()
    opened = [g for g in store.goals(goal.project, states=("open",)) if g.kind == "level"]
    assert [(g.trigger["kind"], g.parents) for g in opened] == [
        (autopsy.FOLLOW_UP, [{"kind": "goal", "id": goal.id}])
    ], "one goal of a kind: the follow-up"


async def test_learn_leaves_every_projects_waiting_goals_for_the_reviewer(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two projects: the first has a miss the counts cannot explain, the one learned after it
    none. The first project's goal still waits for its reviewer."""
    goal, failed = await _a_miss_the_counts_cannot_explain(world, tmp_path, monkeypatch)
    store = world.store
    store.sync_project(
        "zz-later",
        folder=str(tmp_path / "later"),
        name="zzz later",
        repo="",
        active=True,
        activity={},
        blocked="",
        has_tests=True,
    )
    assert [p.key for p in store.projects() if p.enabled] == [goal.project, "zz-later"]
    reviewer = Reviewer(_answer("execution", run=failed[2].id))
    world.deps.examine = reviewer
    world.folio.learn()
    assert await world.folio.autopsies() is True
    assert [[run["run"] for run in case.runs] for case in reviewer.cases] == [
        [run.id for run in failed]
    ]


async def test_a_folio_that_asks_no_model_ends_such_a_miss_at_once_even_paused(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without a reviewer the miss does not wait: ``learn`` ends it as not examined
    (``no_reviewer``), in a pass that is paused too."""
    goal, _ = await _a_miss_the_counts_cannot_explain(world, tmp_path, monkeypatch)
    assert world.deps.examine is None
    await world.folio.pause(True)
    await world.folio.tick()
    missed = _goal_of(world.store, goal)
    assert (missed.state, missed.reason["missing"]) == ("missed", "no_reviewer")
    assert world.folio._waiting == {}


def test_the_app_tells_its_reviewer_the_seats_the_person_is_busy_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``install`` hands the reviewer the seats the app's chat service is busy on
    (``capacity.occupied``), so it never takes one the person is using."""
    from dodaios.folio import capacity, loop
    from dodaios.self_build.code import loop as code_loop

    monkeypatch.setattr(loop, "_current", None)
    chat = SimpleNamespace(name="the app's chat service")
    monkeypatch.setattr(code_loop, "_chat_from", lambda state: lambda: chat)
    monkeypatch.setattr(
        capacity, "occupied", lambda given: {"busy-seat"} if given is chat else set()
    )
    asked: list[set[str]] = []

    async def ask(
        given: Any, case: Case, *, occupied_seats: Any
    ) -> tuple[dict[str, Any] | None, str] | None:
        asked.append(occupied_seats())
        return {"cause": ""}, REVIEWER

    monkeypatch.setattr(autopsy, "ask", ask)
    folio = loop.install(tmp_path, lambda: CONFIG, app_state=SimpleNamespace())
    found = Case(goal={}, runs=(), stored={"w0": FAILED[0]}, builders=frozenset({BUILT_ON}))
    asyncio.run(autopsy.examine(found, folio.deps.examine))
    assert asked == [{"busy-seat"}]
    seats = folio._research.occupied_seats
    assert seats is not None and seats() == {"busy-seat"}, "and research, as before"


def test_the_answer_the_reviewer_is_asked_for_is_the_one_python_reads() -> None:
    """The reviewer is asked for one of the four causes it may name and for an answer of one
    shape; that shape, filled in, is what ``accept`` reads, and the empty answer it may give
    is no cause."""
    assert re.findall(r"^- (\w+): ", autopsy.REVIEWER, re.MULTILINE) == list(autopsy.REVIEWED)
    shape = autopsy.REVIEWER.split("nothing else:\n", 1)[1].split("\nWhen the runs", 1)[0]
    filled = {"<one of the four>": "execution", "<run id>": "w2", "<exact passage>": QUOTE}
    for blank, value in filled.items():
        shape = shape.replace(blank, value)
    found = Case(goal={}, runs=(), stored={"w2": FAILED[2]}, builders=frozenset())
    said = autopsy.accept(json.loads(shape), found, seat=REVIEWER)
    assert (said.cause, said.evidence, said.why) == (
        "execution",
        ({"run": "w2", "quote": QUOTE},),
        "<one sentence>",
    )
    empty = re.search(r"answer (\{.*?\})\.", autopsy.REVIEWER)
    assert empty is not None
    assert autopsy.accept(json.loads(empty.group(1)), found).missing == "no_cause"


def test_a_stretch_runs_on_past_the_windows_last_run_to_the_next_that_got_through(
    tmp_path: Path,
) -> None:
    """10 of 10 before the goal, five ordinary failures at 100-104, then a level-2 run held at
    110 because its coding CLI kept failing, and nothing got through the judge since: the
    window's stretch runs on to that run, which broke it. The surroundings, 5 of 5."""
    store = FolioStore(tmp_path / "f.db")
    before = _before("c" * 10)
    goal = _goal(store, before)
    held = replace(_run("h", "stopped", 110, note=f"{CLI_KEPT_FAILING}exit code 1"), proposal="q")
    found = _diagnose(
        store, goal, [*before, *_failed(), held], [proposal("p"), proposal("q", level=2)]
    )
    assert found is not None
    assert (found.cause, found.runs) == ("surroundings", ("h",))
    assert found.counts == {"hit": {"value": 5, "of": 5}}


def test_a_run_outside_the_window_that_failed_on_the_coding_cli_breaks_its_stretch(
    tmp_path: Path,
) -> None:
    """Between the runs of a level-1 window, a level-2 run failed after turns that ended in
    errors of the coding CLI: not in the window, but in its stretch, which it broke."""
    store = FolioStore(tmp_path / "f.db")
    before = _before("c" * 10)
    goal = _goal(store, before)
    window = [
        _run(f"w{n}", "failed", at, note=FAILED[n])
        for n, at in enumerate((100, 102, 103, 104, 105))
    ]
    crashed = f"no progress after 3 follow-up orders: {TURN_ERROR}connection reset by peer"
    broken = replace(_run("x", "failed", 101, note=crashed), proposal="q")
    found = _diagnose(
        store, goal, [*before, *window, broken], [proposal("p"), proposal("q", level=2)]
    )
    assert found is not None
    assert (found.cause, found.runs) == ("surroundings", ("x",))


def test_a_source_goals_window_runs_and_titles_are_its_own_however_many_came_since(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The four proposals of a source goal's window were declined by runs that ended at
    100-103; five newer runs merged since. The reviewer is shown exactly the window's runs,
    each with the title of its own work."""
    store, clock = FolioStore(tmp_path / "f.db"), _Clock(monkeypatch)
    for n in range(4):
        _offer(store, clock, 10 + n, f"b{n}", state="merged")
    goal = store.open_goal(
        Goal(
            id="",
            project="k",
            kind="source",
            subject="scout",
            metric="bad_proposals",
            target=1,
            span=4,
            unit="proposals",
            baseline={"counted": 4, "value": 0},
            after_ms=OPENED,
            opened_ms=OPENED,
        )
    )
    window: list[tuple[Proposal, Run]] = []
    for n in range(4):
        work = _offer(store, clock, 100 + n, f"w{n}", title=f"Window work {n}")
        run = _ran(store, clock, 100 + n, work, "declined", FAILED[n])
        store.update_proposal(work.id, state="declined", run=run.id)
        window.append((work, run))
    for n in range(5):
        later = _offer(store, clock, 200 + n, f"z{n}", title=f"Later work {n}")
        _ran(store, clock, 200 + n, later, "merged")

    clock.at = NOW
    ((waiting, result, runs),) = _judged(store, NOW)
    assert waiting.id == goal.id
    found = autopsy.case(store, waiting, result, runs)
    assert [(shown["run"], shown["title"]) for shown in found.runs] == [
        (run.id, work.title) for work, run in window
    ]


@pytest.mark.parametrize(
    ("broken", "cause"), [(1, None), (2, "surroundings")], ids=["one-of-four", "two-of-four"]
)
def test_a_source_goals_surroundings_count_its_proposals_not_only_their_runs(
    tmp_path: Path, broken: int, cause: str | None
) -> None:
    """A source goal's window is 4 proposals. One discarded without a run is in no stretch.
    With 3 discarded and 1 whose run failed on the coding CLI, 1 of the 4 window items broke
    (though 1 of its 1 run did): not the surroundings, the miss is for the reviewer. With 2
    and 2, 2 of 4: the surroundings."""
    store = FolioStore(tmp_path / "f.db")
    before = [_scout(f"b{n}", "merged", 10 + n) for n in range(4)]
    goal = store.open_goal(
        Goal(
            id="",
            project="k",
            kind="source",
            subject="scout",
            metric="bad_proposals",
            target=1,
            span=4,
            unit="proposals",
            baseline={"counted": 4, "value": 0},
            after_ms=OPENED,
            opened_ms=OPENED,
        )
    )
    crashed = f"no progress after 3 follow-up orders: {TURN_ERROR}connection reset by peer"
    window = [_scout(f"s{n}", "discarded", 100 + n) for n in range(4 - broken)]
    window += [_scout(f"f{n}", "failed", 110 + n, run=f"r{n}") for n in range(broken)]
    runs = [_run(f"r{n}", "failed", 110 + n, note=crashed) for n in range(broken)]
    found = _diagnose(store, goal, runs, [*before, *window])
    assert (found.cause if found else None) == cause
    if found is not None:
        assert found.counts == {"hit": {"value": 2, "of": 4}}
        assert found.runs == ("r0", "r1")


def test_a_nudges_goal_counts_every_settled_run_the_declined_ones_too(tmp_path: Path) -> None:
    """A nudges goal counts the next 5 settled runs, declined ones included (the level counts
    none): four declined runs without a follow-up order and a merge after 3 are its window,
    a median of 0, met."""
    store = FolioStore(tmp_path / "f.db")
    goal = store.open_goal(
        Goal(
            id="",
            project="k",
            kind="nudges",
            subject="",
            metric="median_nudges",
            target=1,
            span=5,
            unit="runs",
            baseline={"counted": 5, "value": 3.0},
            after_ms=OPENED,
            opened_ms=OPENED,
        )
    )
    window = [_run(f"d{n}", "declined", 100 + n) for n in range(4)]
    window.append(_run("m", "merged", 104, nudges=3))
    keep(store, [*window, *(_run(f"n{n}", "merged", 200 + n, nudges=3) for n in range(4))])
    assert [run.id for run in goals.window(store, goal)] == ["d0", "d1", "d2", "d3", "m"]
    assert reviewed(store, [], [proposal("p")], NOW) is True
    met = _ended(store, goal)
    assert (met.state, met.result["counted"], met.result["value"]) == ("met", 5, 0.0)


def test_what_ended_is_read_over_its_index(tmp_path: Path) -> None:
    """Every read of what ended, as the goals and the level make it, goes over an index on
    the project, its level or source, the end and the id, with no sort of its own: its cost
    follows what the rule counts, never the whole table."""
    store = FolioStore(tmp_path / "f.db")
    conn, _ = store.database()
    columns = {
        name: [str(row[2]) for row in conn.execute(f"PRAGMA index_info({name})")]
        for name in ("runs_ended", "runs_level", "proposals_ended", "proposals_source")
    }
    assert columns == {
        "runs_ended": ["project", "updated_ms", "id"],
        "runs_level": ["project", "level", "updated_ms", "id"],
        "proposals_ended": ["project", "updated_ms", "id"],
        "proposals_source": ["project", "source", "updated_ms", "id"],
    }
    asked: list[str] = []
    conn.set_trace_callback(asked.append)
    capability.last_runs(store, "k", until_ms=NOW)
    store.runs_ended("k", states=autopsy.STRETCH, after_ms=OPENED, until_ms=NOW)
    store.proposals_ended("k", states=record.DECIDED, source="scout", limit=4)
    store.proposals_ended("k", states=record.DECIDED, after_ms=OPENED, oldest_first=True)
    goals._newest(store, "k", NOW)
    conn.set_trace_callback(None)
    plans = [
        " ".join(str(row[3]) for row in conn.execute(f"EXPLAIN QUERY PLAN {sql}")) for sql in asked
    ]
    used = [re.findall(r"USING INDEX (\w+)", plan) for plan in plans]
    assert used == [
        ["runs_level"],
        ["runs_level"],
        ["runs_level"],
        ["runs_ended"],
        ["proposals_source"],
        ["proposals_ended"],
        ["runs_ended"],
        ["proposals_ended"],
    ]
    assert not any("TEMP B-TREE" in plan for plan in plans), plans


def test_the_choice_reads_each_kind_of_work_over_its_indexes(tmp_path: Path) -> None:
    """What the choice reads goes over an index: the proposals waiting in a project, the
    runs it started in the last day, a kind of work's counts (over an index that holds all
    they are counted by, so no run itself is read) and its newest runs, with no sort of
    their own."""
    store = FolioStore(tmp_path / "f.db")
    conn, _ = store.database()
    columns = {
        name: [str(row[2]) for row in conn.execute(f"PRAGMA index_info({name})")]
        for name in ("runs_cell", "runs_ends", "runs_started", "proposals_waiting")
    }
    assert columns == {
        "runs_cell": ["project", "cell", "updated_ms", "id"],
        "runs_ends": ["project", "cell", "state", "corrected", "nudges"],
        "runs_started": ["project", "started_ms"],
        "proposals_waiting": ["project", "state", "updated_ms", "id"],
    }
    asked: list[str] = []
    conn.set_trace_callback(asked.append)
    store.proposals(project="k", states=("proposed",), limit=None)
    store.runs_since(NOW, project="k")
    store.cell_record("k", states=record.SETTLED, cells=["scout/fix/1"], newest=record.NEWEST)
    store.runs_ended("k", states=record.SETTLED, cell="scout/fix/1", limit=record.NEWEST)
    conn.set_trace_callback(None)
    plans = [
        " ".join(str(row[3]) for row in conn.execute(f"EXPLAIN QUERY PLAN {sql}")) for sql in asked
    ]
    assert [re.findall(r"USING (?:COVERING )?INDEX (\w+)", plan) for plan in plans] == [
        ["proposals_waiting"],
        ["runs_started"],
        ["runs_ends"],
        ["runs_cell"],
    ]
    assert "COVERING INDEX runs_ends" in plans[2]
    assert not any("FOR ORDER BY" in plan for plan in plans), plans


def test_a_run_keeps_its_level_when_folio_db_opens_again(tmp_path: Path) -> None:
    """The cell and the level a run opened in are written once, from the same proposal: a
    later change of its proposal's kind or level, and opening ``folio.db`` again, leave them
    where they were, and the cell's level is the run's."""
    path = tmp_path / "folio.db"
    store = FolioStore(path)
    work = store.add_proposal(replace(proposal("p", level=2), dedupe="p"))
    assert work is not None
    run = store.save_run(store.open_run(work, 1), state="failed")
    store.update_proposal(work.id, level=1, kind="feature")
    store.close()
    again = FolioStore(path)
    found = again.run(run.id)
    assert found is not None and (found.cell, found.level) == ("scout/fix/2", 2)
    assert store_mod.cell_parts(found.cell) == ("scout", "fix", found.level)
    assert [r.id for r in again.runs_ended("k", states=("failed",), level=2)] == [run.id]
    assert [r.id for r in again.runs_ended("k", states=("failed",), cell="scout/fix/2")] == [run.id]
    assert list(record.cells(again, "k")) == [("scout", "fix", 2)]


def test_a_prediction_counts_every_run_of_its_level_however_many(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The record a prediction is counted from is every counted run at the goal's level that
    had ended when it opened: all 450 here, 300 of them clean, more than any page holds."""
    store, clock = FolioStore(tmp_path / "f.db"), _Clock(monkeypatch)
    work = _offer(store, clock, 1, "p")
    for n in range(450):
        _ran(store, clock, 10 + n, work, "merged" if n % 3 else "failed")
    _ran(store, clock, 2_000, work, "merged")  # after the goal opened: not in its record
    goal = replace(_level_goal(), id="", after_ms=1_000)
    assert goals._predicted(store, goal) == {
        "value": 3,
        "span": 5,
        "so_far": {"counted": 450, "value": 300},
        "too_few": False,
        "needed": 3,
    }

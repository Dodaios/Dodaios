#!/usr/bin/env python3
"""Prove that the Folio harness catches faults: every planted mutant must turn it red.

A harness that passes whatever the code does proves nothing. This check plants
each fault of a fixed list (:data:`MUTANTS`) in a temporary copy of
``dodaios/folio/``, runs the harness tests that guard that part of Folio
against the copy, and fails unless every mutant made them fail. Each mutant
covers one rule of the choice, the record, the goals, the lessons or the judge
(``docs/folio-verification.md``, "Adding a mutant").

The capability map (``capabilities.py``, ``reachable.py``) is not part of the
simulated world; its mutants (area ``map``) are judged by its own tests on real
git repositories, ``test_capabilities.py`` and ``test_reachable.py``.

Before the mutants it proves two things about the harness itself:

* **determinism**: two worlds run in two fresh processes, with different hash
  seeds, leave the same fingerprint;
* **a clean baseline**: the unmutated copy passes every test the mutants are
  judged by, so a red result can only come from the mutant.

The real ``dodaios/folio/`` is never touched: a worker process puts an import
finder in front of everything else that loads ``dodaios.folio`` from the copy,
and refuses to run when the copy was not the code under test.

Usage::

    python scripts/ci/folio_mutation_check.py                  # when Folio or the harness changed
    python scripts/ci/folio_mutation_check.py --base origin/main
    python scripts/ci/folio_mutation_check.py --always --only met-strictly
    python scripts/ci/folio_mutation_check.py --list

Exit 0 when every mutant was killed (or nothing the check guards changed), 1
otherwise. Registered as the ``folio-mutants`` gate in ``run_gates.py``.
"""

from __future__ import annotations

import argparse
import importlib.abc
import importlib.machinery
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS  # noqa: E402

PACKAGE = "dodaios.folio"
SOURCE = ROOT / "dodaios" / "folio"
#: What the check guards: a change under one of these runs it.
WATCHED: tuple[str, ...] = (
    "dodaios/folio/",
    "tests/folio_world/",
    "tests/unit/folio/test_folio_world_",
    "tests/unit/folio/test_capabilities.py",
    "tests/unit/folio/test_reachable.py",
    "tests/unit/folio/test_folio_learning.py",
    "tests/unit/folio/test_lesson_worth.py",
    "scripts/ci/folio_mutation_check.py",
)
#: Two jobs keep a shared 4-core machine usable; CI may pass more.
JOBS = 2
#: A mutant whose tests run longer than this is reported as broken, not as killed.
TIMEOUT_S = 900.0
#: pytest's exit code for "tests ran and some failed": the only result that kills.
KILLED = 1

_SCENARIOS = "tests/unit/folio/test_folio_world_scenarios.py"
_PROPERTIES = "tests/unit/folio/test_folio_world_properties.py"
_HARNESS = "tests/unit/folio/test_folio_world_harness.py"
_MAP = "tests/unit/folio/test_capabilities.py"
_REACH = "tests/unit/folio/test_reachable.py"
#: The page's own record rules: which runs and sources the page carries.
_LEARNING = "tests/unit/folio/test_folio_learning.py"
#: The rules of a lesson's scope, use count and worth, one at a time (#2350).
_WORTH = "tests/unit/folio/test_lesson_worth.py"


@dataclass(frozen=True)
class Mutant:
    """One planted fault: ``find`` (exactly once in ``file``) becomes ``replace``."""

    name: str
    #: ``choice``, ``record``, ``goals``, ``lessons``, ``judge`` or ``map`` (the capability map).
    area: str
    #: Relative to ``dodaios/folio/``.
    file: str
    find: str
    replace: str
    #: The harness tests that guard this rule (pytest node ids); one must fail.
    tests: tuple[str, ...]
    #: The rule of ``docs/folio.md`` the fault breaks.
    breaks: str


MUTANTS: tuple[Mutant, ...] = (
    # ------------------------------------------------------------ choice
    Mutant(
        "rested-source-starts",
        "choice",
        "loop.py",
        "        if proposal.source in rested:\n            return True\n",
        "        if proposal.source in rested:\n            return False\n",
        (f"{_SCENARIOS}::test_a_resting_source_is_never_chosen",),
        "nothing from a rested source starts by itself",
    ),
    Mutant(
        "level-gate-loose",
        "choice",
        "loop.py",
        'if proposal.level > level_now or proposal.size == "large":',
        'if proposal.level > level_now + 1 or proposal.size == "large":',
        (f"{_SCENARIOS}::test_work_above_the_level_waits_for_the_person",),
        "work above the project's level waits for the person",
    ),
    Mutant(
        "mastered-not-skipped",
        "choice",
        "choice.py",
        "    pool = open_cells or candidates\n",
        "    pool = candidates\n",
        (f"{_HARNESS}::test_the_frozen_rule_is_the_rule_on_main",),
        "a mastered cell is skipped while any other choice exists",
    ),
    Mutant(
        "most-settled-first",
        "choice",
        "choice.py",
        "best = min(pool, key=Candidate.rank)",
        "best = max(pool, key=Candidate.rank)",
        (f"{_HARNESS}::test_the_frozen_rule_is_the_rule_on_main",),
        "the cell with the fewest settled runs first",
    ),
    # ------------------------------------------------------------ record
    Mutant(
        "mastered-at-3-of-5",
        "record",
        "record.py",
        "MASTERED_CLEAN: Final[int] = 4",
        "MASTERED_CLEAN: Final[int] = 3",
        (f"{_PROPERTIES}::test_mastered_and_progress_over_any_outcomes",),
        "a cell is mastered once 4 of its last 5 settled runs merged unchanged",
    ),
    Mutant(
        "corrected-counted-clean",
        "record",
        "record.py",
        'return "clean" if capability.clean(run) else "corrected"',
        'return "clean"',
        (f"{_PROPERTIES}::test_counts_are_never_negative_and_are_what_happened",),
        "a merge the person changed is counted as corrected, not clean",
    ),
    Mutant(
        "oldest-first",
        "record",
        "record.py",
        "key=lambda r: r.updated_ms, reverse=True)",
        "key=lambda r: r.updated_ms)",
        (f"{_PROPERTIES}::test_counts_are_never_negative_and_are_what_happened",),
        "a cell's outcomes are counted newest first",
    ),
    Mutant(
        "rest-after-2",
        "record",
        "record.py",
        "REST_AFTER: Final[int] = 3",
        "REST_AFTER: Final[int] = 2",
        (f"{_SCENARIOS}::test_a_resting_source_is_never_chosen",),
        "a source rests after its last 3 decided proposals were unwanted",
    ),
    Mutant(
        "merge-does-not-end-rest",
        "record",
        "record.py",
        'p.state == "merged" and p.updated_ms > rest.since_ms for p in row',
        'p.state == "merged" and p.updated_ms < rest.since_ms for p in row',
        (f"{_SCENARIOS}::test_a_resting_source_is_never_chosen",),
        "a merge of one of the source's proposals ends the rest at once",
    ),
    Mutant(
        "closed-not-bad-for-level",
        "record",
        "capability.py",
        'bad = sum(1 for r in at if r.state != "merged")',
        'bad = sum(1 for r in at if r.state == "failed")',
        (f"{_PROPERTIES}::test_the_level_over_any_record",),
        "a project rises only with at most 1 of the last 5 failed or closed",
    ),
    Mutant(
        "named-run-off-the-page",
        "record",
        "loop.py",
        '"named_runs": named,',
        '"named_runs": [],',
        (f"{_LEARNING}::test_the_page_holds_every_run_a_kind_of_work_names_however_old",),
        "however old, every run a cell names is on the page, named by its work",
    ),
    Mutant(
        "named-run-twice",
        "record",
        "loop.py",
        "if run.id not in held",
        "if run.id",
        (
            f"{_LEARNING}::test_the_page_holds_every_run_a_kind_of_work_names_however_old",
            f"{_LEARNING}::test_a_settled_run_comes_as_its_history_entry_and_the_page_stays_bounded",
        ),
        "a run the window holds is not sent a second time among the named runs",
    ),
    Mutant(
        "settled-run-with-journal",
        "record",
        "loop.py",
        "if run.state in RUN_SETTLED:\n            return shown",
        "if not run.state:\n            return shown",
        (f"{_LEARNING}::test_a_settled_run_comes_as_its_history_entry_and_the_page_stays_bounded",),
        "a settled run comes as its entry of the history, without journal and review facts",
    ),
    Mutant(
        "source-time-oldest",
        "record",
        "record.py",
        '"at_ms": max(p.updated_ms for p in own),',
        '"at_ms": min(p.updated_ms for p in own),',
        (f"{_LEARNING}::test_the_record_counts_how_the_runs_of_each_kind_of_work_ended",),
        "a source says when one of its proposals last changed",
    ),
    # ------------------------------------------------------------ goals
    Mutant(
        "met-strictly",
        "goals",
        "goals.py",
        "return value >= goal.target if _at_least(goal.metric) else value <= goal.target",
        "return value > goal.target if _at_least(goal.metric) else value <= goal.target",
        (f"{_SCENARIOS}::test_goals_end_as_the_doc_says",),
        "a goal is met when its metric reaches the target",
    ),
    Mutant(
        "guardrail-blind",
        "goals",
        "goals.py",
        '"fell": not too_few and len(window) >= goal.span and worse,',
        '"fell": False,',
        (f"{_SCENARIOS}::test_a_guardrail_trips_when_a_goal_is_gamed",),
        "a guardrail falls when its metric got worse than its baseline",
    ),
    Mutant(
        "window-reaches-back",
        "goals",
        "goals.py",
        "after = [item for item in found if item.updated_ms > goal.after_ms]",
        "after = list(found)",
        (f"{_SCENARIOS}::test_goals_end_as_the_doc_says",),
        "only what ends after the goal was opened counts",
    ),
    Mutant(
        "prediction-rounds-down",
        "goals",
        "goals.py",
        'said["value"] = (2 * span * int(value) + counted) // (2 * counted)',
        'said["value"] = (span * int(value)) // counted',
        (f"{_PROPERTIES}::test_a_prediction_over_any_record",),
        "a prediction is the share so far applied to the window, rounded",
    ),
    Mutant(
        "three-goals-open",
        "goals",
        "goals.py",
        "MAX_OPEN: Final[int] = 2",
        "MAX_OPEN: Final[int] = 3",
        (f"{_SCENARIOS}::test_goals_end_as_the_doc_says",),
        "at most 2 goals are open per project",
    ),
    # ------------------------------------------------------------ lessons
    Mutant(
        "miss-teaches-nothing",
        "lessons",
        "goals.py",
        'if store.settle_goal(goal, state, result, now, reason=reason).state == "missed":',
        'if store.settle_goal(goal, state, result, now, reason=reason).state == "met":',
        (f"{_SCENARIOS}::test_goals_end_as_the_doc_says",),
        "a missed goal leaves a lesson, and no other end does",
    ),
    Mutant(
        "recall-finds-nothing",
        "lessons",
        "store.py",
        "terms = [w for w in _terms(words) if len(w) > 3][:12]",
        "terms: list[str] = []",
        (f"{_SCENARIOS}::test_a_lesson_reaches_the_cell_it_is_about",),
        "a lesson is put in front of the next agent that works on something similar",
    ),
    Mutant(
        "failure-forgotten",
        "lessons",
        "builder.py",
        '    store.add_lesson(run.project, f"{proposal.title}: {lesson}", run=run.id)\n',
        "",
        (f"{_SCENARIOS}::test_every_bad_end_leaves_a_lesson",),
        "a failed run leaves a lesson",
    ),
    Mutant(
        "decline-forgotten",
        "lessons",
        "builder.py",
        "    store.add_lesson(run.project, lesson, run=run.id)\n",
        "",
        (f"{_SCENARIOS}::test_every_bad_end_leaves_a_lesson",),
        "a declined run's explanation is kept as a lesson",
    ),
    Mutant(
        "lesson-outside-its-cell",
        "lessons",
        "store.py",
        '"lessons.cell = ?" if own else "lessons.cell != ?"',
        '"(lessons.cell = ? OR 1)" if own else "lessons.cell != ?"',
        (
            f"{_WORTH}::test_a_lesson_is_preferred_inside_its_cell",
            f"{_SCENARIOS}::test_a_lesson_is_preferred_inside_its_cell",
        ),
        "a lesson is offered first inside its own cell, outside it only when none of it matches",
    ),
    Mutant(
        "archived-still-offered",
        "lessons",
        "store.py",
        'where = "lessons.kind = ? AND lessons.state = ? AND " + (',
        "where = \"lessons.kind = ? AND ? != '' AND \" + (",
        (
            f"{_WORTH}::test_an_archived_lesson_is_not_offered",
            f"{_SCENARIOS}::test_a_lesson_that_does_not_predict_outcomes_loses_its_place",
        ),
        "an archived lesson is not offered",
    ),
    Mutant(
        "uses-not-counted",
        "lessons",
        "store.py",
        '"UPDATE lessons SET uses = uses + 1 WHERE id = ?"',
        '"UPDATE lessons SET uses = uses WHERE id = ?"',
        (f"{_SCENARIOS}::test_a_use_is_counted_for_each_prompt_that_held_the_lesson",),
        "a lesson's use count is the number of prompts that held it",
    ),
    Mutant(
        "use-counted-before-the-send",
        "lessons",
        "builder.py",
        "    turn_id = str(await deps.thread.send(session_id, prompt))\n"
        "    store.offered(run, [lesson.id for lesson in (*warnings, *found)])\n",
        "    store.offered(run, [lesson.id for lesson in (*warnings, *found)])\n"
        "    turn_id = str(await deps.thread.send(session_id, prompt))\n",
        (f"{_WORTH}::test_no_use_is_counted_when_the_prompt_never_reached_the_agent",),
        "a use is counted only once the prompt was sent to the coding agent",
    ),
    Mutant(
        "prompt-not-written-down",
        "lessons",
        "store.py",
        "            self.save_run(run, lessons=held)\n",
        "            self.save_run(run)\n",
        (f"{_SCENARIOS}::test_a_lesson_that_does_not_predict_outcomes_loses_its_place",),
        "a run keeps which lessons its prompt held, so runs with a lesson can be counted",
    ),
    Mutant(
        "worse-is-never-archived",
        "lessons",
        "lesson_worth.py",
        'if found.verdict == "worse":',
        'if found.verdict == "never":',
        (f"{_SCENARIOS}::test_a_lesson_that_does_not_predict_outcomes_loses_its_place",),
        "a lesson whose runs end worse with it than without it is archived",
    ),
    Mutant(
        "worse-by-any-margin",
        "lessons",
        "lesson_worth.py",
        "if _fewer(cells) and _lower_tail(cells) < CHANCE:",
        "if _fewer(cells):",
        (f"{_WORTH}::test_a_worse_record_within_chance_keeps_the_lesson",),
        "a lesson is archived only when its record is worse by more than chance",
    ),
    Mutant(
        "too-few-decides",
        "lessons",
        "lesson_worth.py",
        "return self.runs_with < MIN_RUNS or self.runs_without < MIN_RUNS",
        "return False",
        (f"{_WORTH}::test_with_too_few_runs_nothing_is_archived",),
        "with too few runs on either side nothing is archived",
    ),
    Mutant(
        "origin-run-counted",
        "lessons",
        "lesson_worth.py",
        "if run.id == lesson.run or run.state not in record.SETTLED:",
        "if run.state not in record.SETTLED:",
        (f"{_WORTH}::test_worth_counts_runs_with_it_and_without_it",),
        "the run a lesson came from is not counted for its worth",
    ),
    Mutant(
        "runs-before-it-not-counted",
        "lessons",
        "lesson_worth.py",
        "elif ids is not None or run.started_ms < lesson.ts_ms:",
        "elif ids is not None:",
        (f"{_WORTH}::test_worth_counts_runs_with_it_and_without_it",),
        "the runs before a lesson existed count as runs without it",
    ),
    Mutant(
        "page-counts-every-cell",
        "lessons",
        "lesson_worth.py",
        'cell=str(row.get("cell") or ""),',
        'cell="",',
        (
            f"{_WORTH}::test_the_page_counts_a_lesson_in_every_cell_it_was_shown_in_not_its_origin_run",
        ),
        "the worth GET /api/folio shows counts only the runs of the cells the lesson applies in",
    ),
    Mutant(
        "page-ignores-where-it-was-shown",
        "lessons",
        "lesson_worth.py",
        'shown_in=tuple(row.get("shown_in") or ()),',
        "shown_in=(),",
        (
            f"{_WORTH}::test_the_page_counts_a_lesson_in_every_cell_it_was_shown_in_not_its_origin_run",
        ),
        "the worth GET /api/folio shows counts every cell the lesson was put in front of",
    ),
    Mutant(
        "page-counts-origin-run",
        "lessons",
        "lesson_worth.py",
        'run=next(iter(row.get("runs") or ()), ""),',
        'run="",',
        (
            f"{_WORTH}::test_the_page_counts_a_lesson_in_every_cell_it_was_shown_in_not_its_origin_run",
        ),
        "the worth GET /api/folio shows leaves out the run the lesson came from",
    ),
    Mutant(
        "page-counts-nothing",
        "lessons",
        "lesson_worth.py",
        "counted[str(lesson.id)] = worth(lesson, _applying(lesson, by_cell)).to_json()",
        "counted[str(lesson.id)] = worth(lesson, []).to_json()",
        (
            f"{_WORTH}::test_the_page_counts_a_lesson_in_every_cell_it_was_shown_in_not_its_origin_run",
        ),
        "the worth GET /api/folio shows is counted from the settled runs",
    ),
    Mutant(
        "page-reads-no-runs",
        "lessons",
        "lesson_worth.py",
        "        by_cell = _settled(store, project, of_project)\n",
        "        by_cell = {}\n",
        (f"{_WORTH}::test_get_api_folio_counts_an_active_lessons_runs_from_the_projects_record",),
        "GET /api/folio counts an active lesson's worth from its project's settled runs",
    ),
    Mutant(
        "lesson-judged-only-in-its-own-cell",
        "lessons",
        "lesson_worth.py",
        "return tuple(sorted({lesson.cell, *lesson.shown_in})) if lesson.cell else ()",
        "return (lesson.cell,) if lesson.cell else ()",
        (f"{_WORTH}::test_a_lesson_is_judged_in_every_cell_it_was_put_in_front_of",),
        "a lesson is judged in its own cell and in every cell it was put in front of",
    ),
    Mutant(
        "shown-in-not-kept",
        "lessons",
        "store.py",
        "                if row and cell:\n",
        "                if row and not cell:\n",
        (f"{_WORTH}::test_a_lesson_is_judged_in_every_cell_it_was_put_in_front_of",),
        "a lesson keeps every cell whose runs it was put in front of",
    ),
    Mutant(
        "lesson-runs-capped",
        "lessons",
        "store.py",
        'ORDER BY updated_ms DESC, id DESC",',
        'ORDER BY updated_ms DESC, id DESC LIMIT 400",',
        (
            f"{_WORTH}::test_a_lessons_counts_reach_past_the_newest_runs_and_proposals_the_page_reads",
        ),
        "a lesson's counts read every settled run of its cells, never the newest page",
    ),
    Mutant(
        "review-reads-the-newest-lessons",
        "lessons",
        "lesson_worth.py",
        'store.lesson_rows(project, limit=None, state="active", min_uses=MIN_RUNS)',
        'store.lesson_rows(project, limit=1, state="active", min_uses=MIN_RUNS)',
        (
            f"{_WORTH}::test_a_lessons_counts_reach_past_the_newest_runs_and_proposals_the_page_reads",
        ),
        "every active lesson in enough prompts is judged, however many newer ones there are",
    ),
    Mutant(
        "shown-in-from-the-proposals-cell",
        "lessons",
        "store.py",
        'row = self._conn.execute("SELECT cell FROM runs WHERE id = ?", (run,)).fetchone()',
        "row = self._conn.execute(\"SELECT p.source || '/' || p.kind || '/' || p.level FROM runs r"
        ' JOIN proposals p ON p.id = r.proposal WHERE r.id = ?", (run,)).fetchone()',
        (f"{_WORTH}::test_a_run_keeps_the_cell_it_was_started_in",),
        "a run's cell is the one it was started in, for where a lesson was shown and was learned",
    ),
    Mutant(
        "offered-by-the-proposals-cell",
        "lessons",
        "builder.py",
        "    warnings = store.offer(project.key, goal_of(proposal), cell=run.cell)\n",
        "    cell = f'{proposal.source}/{proposal.kind}/{proposal.level}'\n"
        "    warnings = store.offer(project.key, goal_of(proposal), cell=cell)\n",
        (f"{_WORTH}::test_a_run_is_offered_the_lessons_of_the_cell_it_was_started_in",),
        "a run is offered the lessons of the cell it was started in, the one it is counted in",
    ),
    Mutant(
        "runs-ordered-without-a-tie-breaker",
        "lessons",
        "store.py",
        'ORDER BY updated_ms DESC, id DESC",',
        'ORDER BY updated_ms DESC",',
        (f"{_WORTH}::test_runs_that_end_in_the_same_millisecond_are_read_whole_in_one_order",),
        "runs that ended in the same millisecond are read in the one order SQL and Python share",
    ),
    Mutant(
        "old-runs-without-a-cell",
        "lessons",
        "store.py",
        "self._conn.execute(f\"UPDATE runs SET cell = COALESCE(({_PROPOSAL_CELL}), '')\")",
        'self._conn.execute("SELECT 1")',
        (f"{_WORTH}::test_a_file_from_before_lessons_had_a_cell_takes_it_from_their_runs",),
        "a run from a file before runs kept their cell takes it from its proposal",
    ),
    Mutant(
        "runs-of-a-cell-unindexed",
        "lessons",
        "store.py",
        '"CREATE INDEX IF NOT EXISTS runs_cell ON runs(project, cell, state)"',
        '"SELECT 1"',
        (f"{_WORTH}::test_the_settled_runs_of_a_cell_are_read_by_an_index",),
        "the settled runs of a cell are read by an index",
    ),
    Mutant(
        "worth-added-up-over-cells",
        "lessons",
        "lesson_worth.py",
        "return tuple((x, n, y, m) for _, x, n, y, m in self.cells)",
        "return ((self.clean_with, self.runs_with, self.clean_without, self.runs_without),)",
        (
            f"{_WORTH}::test_a_lesson_is_compared_with_its_absence_inside_each_cell_never_across_them",
        ),
        "a lesson is compared with its absence inside each cell, never across cells",
    ),
    Mutant(
        "chance-of-one-cell",
        "lessons",
        "lesson_worth.py",
        "    for x, n, y, m in cells:\n        clean = x + y\n",
        "    for x, n, y, m in cells[:1]:\n        clean = x + y\n",
        (f"{_WORTH}::test_the_chance_over_several_cells_is_worked_out_exactly",),
        "the chance over several cells adds up every cell's, exactly",
    ),
    Mutant(
        "archived-lessons-not-listed",
        "lessons",
        "loop.py",
        "store.lessons(limit=lesson_worth.LISTED, archived=lesson_worth.ARCHIVED_LISTED)",
        "store.lessons(limit=lesson_worth.LISTED)",
        (
            f"{_WORTH}::"
            "test_get_api_folio_shows_an_archived_lesson_behind_more_newer_lessons_than_it_lists",
        ),
        "GET /api/folio carries the lessons archived last, however many lessons are newer",
    ),
    Mutant(
        "archived-listed-by-age",
        "lessons",
        "store.py",
        'order = "archived_ms DESC, id DESC" if last_archived else "id DESC"',
        'order = "id DESC"',
        (f"{_WORTH}::test_the_lessons_archived_last_are_listed_however_old",),
        "the archived lessons listed apart are the ones archived last",
    ),
    Mutant(
        "idea-step-reads-archived",
        "lessons",
        "research.py",
        'self.store.lessons(project.key, limit=12, state="active")',
        "self.store.lessons(project.key, limit=12)",
        (f"{_WORTH}::test_the_idea_step_is_never_given_an_archived_lesson",),
        "an archived lesson is never given to the idea step",
    ),
    Mutant(
        "established-outside-its-cell",
        "lessons",
        "builder.py",
        "found = store.offer(project.key, goal_of(proposal), cell=run.cell, kind=established.KIND)",
        "found = store.offer(project.key, goal_of(proposal), kind=established.KIND)",
        (f"{_WORTH}::test_what_earlier_runs_established_is_offered_inside_its_cell_too",),
        "what earlier runs established is offered first inside its own cell, like a warning",
    ),
    Mutant(
        "archive-not-reported",
        "lessons",
        "loop.py",
        "return judged or rested or archived",
        "return judged or rested",
        (f"{_WORTH}::test_folios_pass_archives_a_lesson_and_tells_the_page",),
        "Folio's pass judges its lessons, and an archived lesson changes the page",
    ),
    Mutant(
        "min-runs-lowered",
        "lessons",
        "lesson_worth.py",
        "MIN_RUNS: Final[int] = 8",
        "MIN_RUNS: Final[int] = 7",
        (f"{_WORTH}::test_a_verdict_needs_eight_settled_runs_on_each_side",),
        "with fewer than 8 runs on either side the answer is too few runs to say",
    ),
    Mutant(
        "min-runs-raised",
        "lessons",
        "lesson_worth.py",
        "MIN_RUNS: Final[int] = 8",
        "MIN_RUNS: Final[int] = 9",
        (f"{_WORTH}::test_a_verdict_needs_eight_settled_runs_on_each_side",),
        "8 settled runs on each side are enough for a verdict",
    ),
    Mutant(
        "chance-laxer",
        "lessons",
        "lesson_worth.py",
        "CHANCE: Final[float] = 1 / 20",
        "CHANCE: Final[float] = 1 / 19",
        (f"{_WORTH}::test_worse_means_rarer_than_once_in_20_by_chance",),
        "worse means a split that would come about less than once in 20 by chance",
    ),
    Mutant(
        "page-lesson-from-the-start",
        "lessons",
        "lesson_worth.py",
        'ts_ms=int(row.get("ts_ms") or 0),',
        "ts_ms=0,",
        (f"{_WORTH}::test_get_api_folio_counts_an_active_lessons_runs_from_the_projects_record",),
        "the worth GET /api/folio shows counts the runs before the lesson as runs without it",
    ),
    # ------------------------------------------------------------ map
    Mutant(
        "stale-not-revived",
        "map",
        "capabilities.py",
        "                    target.state = _state(target.evidence)\n",
        "",
        (f"{_MAP}::test_a_stale_entry_is_current_again_only_with_evidence_that_is_there",),
        "a stale entry is current again when a round attaches new evidence to it",
    ),
    Mutant(
        "gone-evidence-kept-first",
        "map",
        "capabilities.py",
        "    return [*there, *gone][:EVIDENCE_LIMIT]",
        "    return list(kept.values())[:EVIDENCE_LIMIT]",
        (f"{_MAP}::test_a_stale_entry_is_current_again_only_with_evidence_that_is_there",),
        "what is there comes before what is gone, so the cap drops what is gone first",
    ),
    Mutant(
        "evidence-unbounded",
        "map",
        "capabilities.py",
        "    return [*there, *gone][:EVIDENCE_LIMIT]",
        "    return [*there, *gone]",
        (f"{_MAP}::test_a_stale_entry_is_current_again_only_with_evidence_that_is_there",),
        "an entry keeps at most 24 evidence items",
    ),
    Mutant(
        "same-words-not-joined",
        "map",
        "capabilities.py",
        "return self._end(self.by_words[words]) if words in self.by_words else None",
        "return None",
        (f"{_MAP}::test_a_job_worded_again_joins_its_entry",),
        "a job worded again as an entry is worded adds evidence to that entry",
    ),
    Mutant(
        "replaced-wording-forgotten",
        "map",
        "capabilities.py",
        "                entry.aliases = _reworded(entry.aliases, entry.job, worded)\n",
        "",
        (f"{_MAP}::test_a_wording_the_person_replaced_still_means_their_entry",),
        "a corrected wording is never rewritten, and the wording it replaced is not brought back",
    ),
    Mutant(
        "removed-job-brought-back",
        "map",
        "capabilities.py",
        "index = _Index(self.entries(project, states=(*LISTED, *TOMBSTONES)))",
        "index = _Index(self.entries(project))",
        (
            f"{_MAP}::test_a_round_brings_nothing_back_through_a_merged_or_removed_entry",
            f"{_MAP}::test_an_edit_made_while_the_model_thinks_stands",
        ),
        "a removed entry stays as a tombstone, so the same job is not brought back",
    ),
    Mutant(
        "git-failure-reads-as-empty",
        "map",
        "reachable.py",
        'raise Unreadable(f"git grep at {self.rev[:12]}: {result.tail(300)}")',
        "return []",
        (
            f"{_REACH}::test_a_git_failure_is_never_read_as_nothing_found",
            f"{_MAP}::test_a_git_failure_changes_nothing_and_is_tried_again",
        ),
        "when git cannot read the tree, nothing is concluded from it",
    ),
    Mutant(
        "recheck-reads-the-capped-tree",
        "map",
        "capabilities.py",
        "found = reachable.declared_in(tree, unsure.values())",
        "found = frozenset(s.key for s in reachable.collect(tree))",
        (f"{_MAP}::test_an_unchanged_file_past_what_a_collector_reads_stays_current",),
        "an evidence item is gone when its file no longer declares it, however many files",
    ),
    Mutant(
        "function-words-count",
        "map",
        "capabilities.py",
        "if len(piece) >= 3 and piece not in _FUNCTION_WORDS and not piece.isdigit():",
        "if len(piece) >= 3 and not piece.isdigit():",
        (f"{_MAP}::test_nearest_tells_no_match_from_a_match",),
        "nearest returns nothing for a text that shares only function words with the map",
    ),
    Mutant(
        "nearest-without-floor",
        "map",
        "capabilities.py",
        "if score >= NEAREST_FLOOR:",
        "if score > 0:",
        (f"{_MAP}::test_nearest_returns_the_expected_entry",),
        "a word every entry holds says nothing: nearest stays below its floor",
    ),
    Mutant(
        "failed-map-takes-the-pass",
        "map",
        "capabilities.py",
        "except Exception as exc:",
        "except ArithmeticError as exc:",
        (f"{_MAP}::test_a_failing_map_never_holds_up_research_or_the_charter",),
        "a map step that fails rests; research and the charter keep their pass",
    ),
    Mutant(
        "deep-manifest-raises",
        "map",
        "reachable.py",
        "            data = json.loads(text)\n"
        "        # A hostile manifest, nested deeper than Python reads, stops nothing.\n"
        "        except (ValueError, RecursionError):",
        "            data = json.loads(text)\n        except ValueError:",
        (f"{_REACH}::test_a_manifest_nested_too_deep_declares_nothing_and_stops_nothing",),
        "a manifest that nests deeper than Python reads declares no script",
    ),
    Mutant(
        "duplicate-surfaces",
        "map",
        "reachable.py",
        "            seen.setdefault(surface.key, surface)\n    return list(seen.values())",
        "            seen.setdefault(surface.key, surface)\n"
        "    return [s for collector in COLLECTORS for s in collector(tree)]",
        (f"{_REACH}::test_the_same_declaration_twice_is_one_surface",),
        "every surface is collected once",
    ),
    Mutant(
        "prompt-without-lessons",
        "lessons",
        "builder.py",
        "        lessons=[lesson.text for lesson in warnings],\n",
        "        lessons=[],\n",
        (f"{_SCENARIOS}::test_a_lesson_reaches_the_cell_it_is_about",),
        "lessons are put in front of the next agent that works on something similar",
    ),
    # ------------------------------------------------------------ judge
    Mutant(
        "merged-check-not-kept",
        "judge",
        "review.py",
        "        store.promote_checks(run.id, project=run.project, commands=proved)\n",
        "",
        (f"{_SCENARIOS}::test_a_check_a_merged_change_passed_is_kept",),
        "when a change a candidate check passed is merged, the check becomes active",
    ),
    Mutant(
        "candidate-waits-for-its-first-run",
        "judge",
        "review.py",
        "        store.promote_checks(run.id, project=run.project, commands=proved)\n",
        "        store.promote_checks(run.id)\n",
        (f"{_SCENARIOS}::test_a_check_a_merged_change_passed_is_kept",),
        "a check is kept when a change it passed is merged, whichever run first named it",
    ),
    Mutant(
        "passed-check-forgotten",
        "judge",
        "checks.py",
        "store.note_check(project, command, trigger=trigger, origin=run_id, title=command[:80])",
        "pass",
        (f"{_SCENARIOS}::test_a_check_a_merged_change_passed_is_kept",),
        "a CHECK: command that passed is stored as a candidate",
    ),
    Mutant(
        "kept-check-everywhere",
        "judge",
        "checks.py",
        r'return any(path.replace("\\", "/").startswith(check.trigger) for path in changed)',
        "return True",
        (f"{_SCENARIOS}::test_kept_checks_judge_every_later_change_of_their_area_first",),
        "a kept check judges the later changes in its folder, and no others",
    ),
    Mutant(
        "kept-check-failure-ignored",
        "judge",
        "checks.py",
        'return "A check that proved earlier changes in this area fails now.\\n" + detail, ran',
        "continue",
        (
            f"{_SCENARIOS}::test_kept_checks_judge_every_later_change_of_their_area_first",
            f"{_SCENARIOS}::test_a_mistake_a_check_caught_once_is_caught_again",
        ),
        "a kept check that fails stops the change",
    ),
    Mutant(
        "failing-check-never-archived",
        "judge",
        "checks.py",
        'store.set_check_state(check.id, "archived")',
        "pass",
        (f"{_SCENARIOS}::test_a_check_that_keeps_failing_is_archived",),
        "a check that keeps failing is archived",
    ),
    Mutant(
        "archive-forgets-the-passes",
        "judge",
        "checks.py",
        "if check.fails + 1 - check.passes >= ARCHIVE_AFTER_FAILS:",
        "if check.fails + 1 >= ARCHIVE_AFTER_FAILS:",
        (f"{_SCENARIOS}::test_a_check_that_keeps_failing_is_archived",),
        "a check is archived once its failures are 3 above its passes, not after 3 failures",
    ),
)

#: The worlds whose fingerprints must match across processes.
FINGERPRINTED: tuple[tuple[str, int], ...] = (("busy_life", 1), ("gamed_nudges", 2))


# ------------------------------------------------------------------ planting


def plant(mutant: Mutant | None, source: Path, into: Path) -> Path:
    """Copy ``source`` (the package) into ``into`` and plant ``mutant`` there; the copy."""
    copy = into / "folio"
    shutil.copytree(source, copy, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    if mutant is None:
        return copy
    target = copy / mutant.file
    text = target.read_text(encoding="utf-8")
    found = text.count(mutant.find)
    if found != 1:
        raise ValueError(
            f"mutant {mutant.name}: its text occurs {found} times in {mutant.file}, not once; "
            "the code moved, so update the mutant (docs/folio-verification.md)"
        )
    changed = text.replace(mutant.find, mutant.replace)
    compile(changed, str(target), "exec")
    target.write_text(changed, encoding="utf-8")
    return copy


class Redirect(importlib.abc.MetaPathFinder):
    """Load ``package`` (and so every module under it) from ``folder`` instead."""

    def __init__(self, package: str, folder: Path) -> None:
        self.package, self.folder = package, folder

    def find_spec(
        self,
        fullname: str,
        path: Sequence[str] | None = None,
        target: ModuleType | None = None,
    ) -> importlib.machinery.ModuleSpec | None:
        if fullname != self.package:
            return None
        return importlib.util.spec_from_file_location(
            fullname, self.folder / "__init__.py", submodule_search_locations=[str(self.folder)]
        )


class _Proof:
    """A pytest plugin: stop before any test when the copy is not the code under test."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder

    def pytest_collection_finish(self, session: object) -> None:
        module = sys.modules.get(PACKAGE)
        loaded = Path(getattr(module, "__file__", "") or "").resolve().parent
        if loaded != self.folder.resolve():
            raise SystemExit(f"{PACKAGE} came from {loaded}, not from the copy {self.folder}")


def _worker(folder: Path, pytest_args: list[str]) -> int:
    """Run pytest with ``dodaios.folio`` loaded from ``folder``."""
    if PACKAGE in sys.modules:
        raise SystemExit(f"{PACKAGE} was imported before the redirect")
    sys.meta_path.insert(0, Redirect(PACKAGE, folder))
    import pytest

    return int(pytest.main(pytest_args, plugins=[_Proof(folder)]))


def _fingerprint() -> int:
    """Print the fingerprint of every world in :data:`FINGERPRINTED`, one per line."""
    from tests.folio_world import worlds

    for name, seed in FINGERPRINTED:
        print(f"{name}:{seed}:{worlds.run(name, seed).digest()}")
    return 0


# ------------------------------------------------------------------ running


@dataclass
class Outcome:
    name: str
    code: int
    seconds: float
    failed: str
    #: The first line pytest marked ``E`` for the failure: how the harness saw the fault.
    seen: str
    tail: str


def _env(hash_seed: str) -> dict[str, str]:
    return dict(
        os.environ,
        PYTHONHASHSEED=hash_seed,
        PYTHONDONTWRITEBYTECODE="1",
        PYTHONUTF8="1",
        PYTHONIOENCODING="utf-8",
    )


def _call(args: list[str], hash_seed: str = "0") -> tuple[int, str]:
    try:
        proc = subprocess.run(  # noqa: S603 - our own interpreter and script
            [sys.executable, str(Path(__file__).resolve()), *args],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=_env(hash_seed),
            timeout=TIMEOUT_S,
            check=False,
            creationflags=NO_WINDOW_CREATIONFLAGS,
        )
    except subprocess.TimeoutExpired as exc:
        return -1, f"timed out after {exc.timeout:.0f} s"
    return proc.returncode, proc.stdout + proc.stderr


_FAILED = re.compile(r"^FAILED (\S+)", re.MULTILINE)
_ERROR_LINE = re.compile(r"^E +(.+)$", re.MULTILINE)


def run_tests(mutant: Mutant | None, tests: Sequence[str]) -> Outcome:
    """Run ``tests`` against a copy of the package with ``mutant`` planted (None: none)."""
    name = mutant.name if mutant else "(no mutant)"
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="folio-mutant-") as tmp:
        copy = plant(mutant, SOURCE, Path(tmp))
        args = ["--worker", str(copy), "--", "-x", "-q", "-p", "no:cacheprovider", *tests]
        code, output = _call(args)
    found = _FAILED.findall(output)
    seen = _ERROR_LINE.findall(output)
    return Outcome(
        name,
        code,
        time.monotonic() - started,
        found[0] if found else "",
        seen[0].strip()[:90] if seen else "",
        output[-3000:],
    )


def fingerprints_agree() -> tuple[bool, str]:
    """The same worlds in two fresh processes with different hash seeds."""
    one = _call(["--fingerprint"], hash_seed="1")
    two = _call(["--fingerprint"], hash_seed="2")
    if one[0] != 0 or two[0] != 0:
        return False, (one[1] + two[1])[-3000:]
    lines = [line for line in one[1].splitlines() if line.count(":") == 2]
    other = [line for line in two[1].splitlines() if line.count(":") == 2]
    return bool(lines) and lines == other, "\n".join(lines + ["--"] + other)


# ------------------------------------------------------------------ what changed


def changed_paths(base: str) -> list[str] | None:
    """Files changed since the merge base with ``base`` (committed, staged, unstaged and
    new); ``None`` when git cannot say."""

    def git(*args: str) -> tuple[int, str]:
        proc = subprocess.run(  # noqa: S603 - fixed git arguments
            ["git", *args],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            creationflags=NO_WINDOW_CREATIONFLAGS,
        )
        return proc.returncode, proc.stdout

    code, merge_base = git("merge-base", base, "HEAD")
    if code != 0 or not merge_base.strip():
        return None
    code, diff = git("diff", "--name-only", merge_base.strip())
    if code != 0:
        return None
    _code, untracked = git("ls-files", "--others", "--exclude-standard")
    return [line.strip() for line in (diff + untracked).splitlines() if line.strip()]


def watched(paths: Sequence[str]) -> list[str]:
    return [p for p in paths if p.replace("\\", "/").startswith(WATCHED)]


# ------------------------------------------------------------------ main


def _report(outcomes: list[Outcome], mutants: Sequence[Mutant]) -> bool:
    by_name = {m.name: m for m in mutants}
    print("| mutant | area | result | caught by | how | seconds |")
    print("|---|---|---|---|---|---|")
    ok = True
    for outcome in outcomes:
        mutant = by_name[outcome.name]
        if outcome.code == KILLED:
            result = "killed"
        elif outcome.code == 0:
            result, ok = "SURVIVED", False
        else:
            result, ok = f"BROKEN (exit {outcome.code})", False
        test = outcome.failed.rpartition("::")[2]
        how = outcome.seen.replace("|", "/")
        cells = (outcome.name, mutant.area, result, test, how, f"{outcome.seconds:.1f}")
        print("| " + " | ".join(cells) + " |")
    for outcome in outcomes:
        if outcome.code != KILLED:
            print(f"\n--- {outcome.name} ({by_name[outcome.name].breaks}) ---\n{outcome.tail}")
    return ok


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--worker" in argv:
        at = argv.index("--worker")
        rest = argv[at + 2 :]
        return _worker(Path(argv[at + 1]), rest[1:] if rest[:1] == ["--"] else rest)
    if argv == ["--fingerprint"]:
        return _fingerprint()

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", default="", help="Diff base; default origin/main.")
    parser.add_argument("--always", action="store_true", help="Run even if nothing changed.")
    parser.add_argument("--only", default="", help="Comma-separated mutant names.")
    parser.add_argument("--jobs", type=int, default=JOBS, help="Mutants at once.")
    parser.add_argument("--list", action="store_true", help="List the mutants and exit.")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    if args.list:
        for mutant in MUTANTS:
            print(f"{mutant.name:28} {mutant.area:8} {mutant.file:14} {mutant.breaks}")
        return 0
    if not args.always:
        paths = changed_paths(args.base or "origin/main")
        if paths is not None and not watched(paths):
            print("folio-mutants: nothing under Folio or its harness changed; skipped")
            return 0
    only = {name for name in args.only.split(",") if name}
    unknown = only - {m.name for m in MUTANTS}
    if unknown:
        print(f"no such mutant: {', '.join(sorted(unknown))}")
        return 1
    chosen = [m for m in MUTANTS if not only or m.name in only]

    same, detail = fingerprints_agree()
    if not same:
        print(f"the harness is not deterministic: two processes ran different worlds\n{detail}")
        return 1
    print("determinism: the same worlds in two processes with different hash seeds")

    tests = sorted({test for mutant in chosen for test in mutant.tests})
    clean = run_tests(None, tests)
    if clean.code != 0:
        print(f"the harness is red without a mutant (exit {clean.code}):\n{clean.tail}")
        return 1
    print(
        f"baseline: {len(tests)} guarding tests pass on the unmutated copy ({clean.seconds:.0f} s)"
    )

    with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
        outcomes = list(pool.map(lambda m: run_tests(m, m.tests), chosen))
    ok = _report(outcomes, chosen)
    killed = sum(1 for o in outcomes if o.code == KILLED)
    print(f"\n{killed} of {len(chosen)} mutants killed")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

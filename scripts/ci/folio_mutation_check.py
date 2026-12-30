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
    python scripts/ci/folio_mutation_check.py --always --shard 2/4      # as one CI shard
    python scripts/ci/folio_mutation_check.py --list

Exit 0 when every mutant was killed (or nothing the check guards changed), 1
otherwise. Registered as the ``folio-mutants`` gate in ``run_gates.py``; CI runs
it in the ``folio-mutants`` job instead, one ``--shard`` per runner.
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
    "tests/unit/perf/test_folio_lessons_follow_change.py",
    "tests/unit/folio/test_folio_decisions.py",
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
#: The decision log's own rules where no world reaches them: the lot, the cap (#2347).
_DECISIONS = "tests/unit/folio/test_folio_decisions.py"
#: A rule that draws the logged lot again is judged without the seed (#2347).
_REDRAW = "test_a_rule_that_draws_the_logged_lot_again_is_judged_by_what_it_picks_without_it"
#: Folio's own rule, replayed, makes every choice again, each reason of it (#2347).
_CURRENT = "test_replay_of_the_current_rule_agrees_with_itself_on_every_decision"
#: A stored decision gives the rule all it read, over generated choices (#2347).
_HOLDS = f"{_DECISIONS}::test_a_stored_decision_gives_the_rule_all_it_read"
#: The scenario that replays the decision log (#2347).
_REPLAY = f"{_SCENARIOS}::test_replaying_the_decision_log_reproduces_every_recorded_choice"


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
        "resting-cell-starts",
        "choice",
        "loop.py",
        "        if record.cell_of(proposal) in resting_cells:\n            return True\n",
        "        if record.cell_of(proposal) in resting_cells:\n            return False\n",
        (
            f"{_SCENARIOS}::test_a_resting_kind_of_work_is_never_chosen",
            f"{_LEARNING}::test_a_kind_of_work_that_never_merges_rests_until_the_person_seals_it",
        ),
        "nothing of a resting kind of work starts by itself",
    ),
    Mutant(
        "lot-one-in-ten",
        "choice",
        "choice.py",
        "LOT_ONE_IN: Final[int] = 5",
        "LOT_ONE_IN: Final[int] = 10",
        (f"{_SCENARIOS}::test_about_one_start_in_five_is_drawn_by_lot",),
        "one start in five is drawn by lot",
    ),
    Mutant(
        "lot-one-in-four",
        "choice",
        "choice.py",
        "LOT_ONE_IN: Final[int] = 5",
        "LOT_ONE_IN: Final[int] = 4",
        (f"{_LEARNING}::test_one_start_in_five_is_drawn_by_lot_among_all_and_marked",),
        "one start in five is drawn by lot, not one in four",
    ),
    Mutant(
        "lot-one-in-six",
        "choice",
        "choice.py",
        "LOT_ONE_IN: Final[int] = 5",
        "LOT_ONE_IN: Final[int] = 6",
        (f"{_LEARNING}::test_one_start_in_five_is_drawn_by_lot_among_all_and_marked",),
        "one start in five is drawn by lot, not one in six",
    ),
    Mutant(
        "lot-not-marked",
        "choice",
        "choice.py",
        '"lot", {"n": len(candidates)}, explored=True)',
        '"lot", {"n": len(candidates)}, explored=False)',
        (f"{_SCENARIOS}::test_about_one_start_in_five_is_drawn_by_lot",),
        "a run drawn by lot is marked explored",
    ),
    Mutant(
        "lot-not-even",
        "choice",
        "choice.py",
        "return ordered[luck.randrange(len(ordered))]",
        "return ordered[0]",
        (f"{_LEARNING}::test_one_start_in_five_is_drawn_by_lot_among_all_and_marked",),
        "the lot draws every proposal that may start with the same chance",
    ),
    Mutant(
        "goal-ignored",
        "choice",
        "choice.py",
        "    pool = counting or candidates\n",
        "    pool = candidates\n",
        (f"{_LEARNING}::test_a_proposal_that_counts_toward_an_open_goal_goes_first",),
        "a proposal that counts toward an open goal goes first",
    ),
    Mutant(
        "goal-passes-over-flat-work",
        "choice",
        "choice.py",
        "counting = [c for c in candidates if any(counts_toward(g, c.proposal) for g in goals)]",
        "counting = [c for c in candidates if any(counts_toward(g, c.proposal) for g in goals)"
        ' and standing(c, now) != "flat"]',
        (f"{_LEARNING}::test_a_proposal_that_counts_toward_an_open_goal_goes_first",),
        "flat work that counts toward an open goal goes first too, not only by lot",
    ),
    Mutant(
        "progress-one-way",
        "choice",
        "choice.py",
        "return abs(gained) / span, DOUBT",
        "return gained / span, DOUBT",
        (f"{_LEARNING}::test_the_kind_of_work_whose_record_moves_the_most_comes_first",),
        "learning progress counts in either direction: a fall like a rise",
    ),
    Mutant(
        "no-doubt",
        "choice",
        "choice.py",
        "span, DOUBT / math.sqrt(cell.settled),",
        "span, 0 * DOUBT / math.sqrt(cell.settled),",
        (f"{_LEARNING}::test_the_kind_of_work_whose_record_moves_the_most_comes_first",),
        "of two with the same progress, the one with fewer runs first",
    ),
    Mutant(
        "no-wait-weight",
        "choice",
        "choice.py",
        "settled), WAIT_WEIGHT * waited",
        "settled), 0 * WAIT_WEIGHT * waited",
        (f"{_LEARNING}::test_work_still_being_learned_gains_weight_while_it_waits",),
        "a kind of work still being learned gains weight while it waits",
    ),
    Mutant(
        "losing-not-first",
        "choice",
        "choice.py",
        '("new", "losing", "due", "learning", "mastered", "flat")',
        '("new", "due", "learning", "losing", "mastered", "flat")',
        (
            f"{_LEARNING}::test_mastered_work_that_slips_comes_before_work_still_being_learned",
            f"{_SCENARIOS}::test_decaying_work_is_returned_to",
        ),
        "a kind of work losing ground comes before one still being learned",
    ),
    Mutant(
        "never-looked-at-again",
        "choice",
        "choice.py",
        'return "due" if _waited(cell, now) >= LOOK_AGAIN_MS else "mastered"',
        'return "mastered"',
        (f"{_LEARNING}::test_mastered_work_is_looked_at_again_after_twelve_days",),
        "mastered work is looked at again after twelve days without a run",
    ),
    Mutant(
        "never-flat",
        "choice",
        "choice.py",
        'and abs(gained) < FLAT_GAIN:\n        return "flat"\n',
        'and abs(gained) < FLAT_GAIN:\n        return "learning"\n',
        (
            f"{_LEARNING}::test_work_that_shows_no_learning_progress_comes_last",
            f"{_SCENARIOS}::test_runs_go_to_learnable_cells_and_leave_noise_alone",
        ),
        "a kind of work that shows no learning progress comes last",
    ),
    Mutant(
        "flat-one-way",
        "choice",
        "choice.py",
        "if cell.settled >= FLAT_AFTER and abs(gained) < FLAT_GAIN:",
        "if cell.settled >= FLAT_AFTER and gained < FLAT_GAIN:",
        (
            f"{_LEARNING}::test_from_ten_runs_a_change_of_two_clean_merges_either_way_keeps_work_learning",
        ),
        "from ten runs on, a fall in clean merges keeps a kind of work learning like a rise",
    ),
    Mutant(
        "flat-gain-one",
        "choice",
        "choice.py",
        "FLAT_GAIN: Final[int] = 2",
        "FLAT_GAIN: Final[int] = 1",
        (
            f"{_LEARNING}::test_from_ten_runs_a_change_of_two_clean_merges_either_way_keeps_work_learning",
        ),
        "from ten runs on, a change of one clean merge is flat; it takes two",
    ),
    Mutant(
        "lot-among-goal-work",
        "choice",
        "choice.py",
        "drawn = draw(seed, candidates) if seed",
        "drawn = draw(seed, [c for c in candidates"
        " if any(counts_toward(g, c.proposal) for g in goals)] or candidates) if seed",
        (f"{_LEARNING}::test_one_start_in_five_is_drawn_by_lot_among_all_and_marked",),
        "the lot draws among all proposals that may start, an open goal or not",
    ),
    Mutant(
        "counts-toward-every-goal",
        "choice",
        "choice.py",
        "if any(counts_toward(g, c.proposal) for g in goals)]",
        "if goals and all(counts_toward(g, c.proposal) for g in goals)]",
        (f"{_LEARNING}::test_a_proposal_that_counts_toward_an_open_goal_goes_first",),
        "a proposal that counts toward one of the open goals goes first",
    ),
    Mutant(
        "goals-of-the-first-project",
        "choice",
        "loop.py",
        "for key in dict.fromkeys(c.project.key for c in free)",
        "for key in list(dict.fromkeys(c.project.key for c in free))[:1]",
        (f"{_LEARNING}::test_folio_reads_the_open_goals_of_every_project_that_may_start",),
        "an open goal of any project with work that may start counts",
    ),
    Mutant(
        "goals-not-read",
        "choice",
        "loop.py",
        "choose(free, goals=open_goals,",
        "choose(free, goals=(),",
        (f"{_LEARNING}::test_folio_starts_what_an_open_goal_of_the_project_needs",),
        "a proposal that counts toward an open goal of its project goes first",
    ),
    Mutant(
        "choice-clock-stopped",
        "choice",
        "loop.py",
        "now=stamp, seed=seed)",
        "now=0, seed=seed)",
        (f"{_LEARNING}::test_folio_looks_at_mastered_work_again_by_the_clock_of_the_choice",),
        "mastered work is looked at again after twelve days without a run",
    ),
    Mutant(
        "declined-still-learned",
        "choice",
        "choice.py",
        'in cell.outcomes):\n        return "flat"\n',
        'in cell.outcomes):\n        return "learning"\n',
        (f"{_LEARNING}::test_work_that_shows_no_learning_progress_comes_last",),
        "a kind of work the coding agent declined every time is no learning field",
    ),
    Mutant(
        "progress-not-a-share",
        "choice",
        "choice.py",
        "return abs(gained) / span, DOUBT",
        "return abs(gained), DOUBT",
        (f"{_LEARNING}::test_learning_progress_is_the_change_divided_by_the_runs_compared",),
        "the progress of a kind still being learned is its change divided by the runs compared",
    ),
    Mutant(
        "progress-over-four",
        "choice",
        "choice.py",
        "return abs(gained) / span, DOUBT",
        "return abs(gained) / 4, DOUBT",
        (f"{_LEARNING}::test_learning_progress_is_the_change_divided_by_the_runs_compared",),
        "the change is divided by the runs compared: 4, or half the runs while there are fewer",
    ),
    Mutant(
        "doubt-two",
        "choice",
        "choice.py",
        "DOUBT: Final[float] = 1.0",
        "DOUBT: Final[float] = 2.0",
        (f"{_LEARNING}::test_the_doubt_is_one_over_the_square_root_of_the_runs",),
        "a doubt of 1 divided by the square root of the runs",
    ),
    Mutant(
        "doubt-half",
        "choice",
        "choice.py",
        "DOUBT: Final[float] = 1.0",
        "DOUBT: Final[float] = 0.5",
        (f"{_LEARNING}::test_the_doubt_is_one_over_the_square_root_of_the_runs",),
        "a doubt of 1 divided by the square root of the runs",
    ),
    Mutant(
        "wait-weight-two",
        "choice",
        "choice.py",
        "WAIT_WEIGHT: Final[float] = 0.5",
        "WAIT_WEIGHT: Final[float] = 2.0",
        (f"{_LEARNING}::test_a_wait_weighs_a_half_for_every_twelve_days",),
        "0.5 for every 12 days a kind still being learned waited",
    ),
    Mutant(
        "wait-weight-quarter",
        "choice",
        "choice.py",
        "WAIT_WEIGHT: Final[float] = 0.5",
        "WAIT_WEIGHT: Final[float] = 0.25",
        (f"{_LEARNING}::test_a_wait_weighs_a_half_for_every_twelve_days",),
        "0.5 for every 12 days a kind still being learned waited",
    ),
    Mutant(
        "any-declined-flat",
        "choice",
        "choice.py",
        'if all(outcome == "declined" for outcome in cell.outcomes):',
        'if any(outcome == "declined" for outcome in cell.outcomes):',
        (f"{_LEARNING}::test_one_declined_run_among_merges_leaves_a_kind_of_work_learning",),
        "only a kind of work declined every time is flat for it; one declined run is not",
    ),
    Mutant(
        "due-before-losing",
        "choice",
        "choice.py",
        '("new", "losing", "due", "learning", "mastered", "flat")',
        '("new", "due", "losing", "learning", "mastered", "flat")',
        (f"{_LEARNING}::test_the_standings_go_in_the_order_the_doc_gives",),
        "a kind of work losing ground comes before mastered work that is due",
    ),
    Mutant(
        "reason-always-progress",
        "choice",
        "choice.py",
        "    return LEARNING_REASONS[decided], fields\n",
        '    return "learning", fields\n',
        (
            f"{_LEARNING}::test_the_journal_names_the_part_of_the_score_that_chose",
            f"{_LEARNING}::test_work_still_being_learned_gains_weight_while_it_waits",
        ),
        "the journal names the part of the score that chose, not always the progress",
    ),
    Mutant(
        "reason-claims-any-lead",
        "choice",
        "choice.py",
        'for rival in learning):\n        return "learning_weighed"',
        'for rival in [runner_up]):\n        return "learning_weighed"',
        (
            f"{_LEARNING}::test_the_journal_names_the_part_of_the_score_that_chose",
            f"{_LEARNING}::test_every_reason_the_journal_gives_is_true_of_the_proposals_that_may_start",
        ),
        "the journal names a part only when it is the highest of every rival",
    ),
    Mutant(
        "reason-own-kind-a-rival",
        "choice",
        "choice.py",
        "rivals = [other for other in pool if _kind_of(other) != _kind_of(best)]",
        "rivals = [other for other in pool if other is not best]",
        (f"{_LEARNING}::test_the_journal_names_the_part_of_the_score_that_chose",),
        "another proposal of the winner's own kind of work is no rival in the journal's reason",
    ),
    Mutant(
        "reason-against-the-weakest",
        "choice",
        "choice.py",
        "runner_up = max(learning, key=lambda rival: sum(terms(rival, now)))",
        "runner_up = min(learning, key=lambda rival: sum(terms(rival, now)))",
        (f"{_LEARNING}::test_the_journal_names_the_part_of_the_score_that_chose",),
        "the journal names the part of the score that made the difference against the runner-up",
    ),
    Mutant(
        "kind-ignores-project",
        "choice",
        "choice.py",
        "return candidate.project.key, cell_of(candidate.proposal)",
        'return "", cell_of(candidate.proposal)',
        (
            f"{_LEARNING}::test_the_journal_names_the_part_of_the_score_that_chose",
            f"{_LEARNING}::test_every_reason_the_journal_gives_is_true_of_the_proposals_that_may_start",
        ),
        "the same kind of work in another project is a kind of its own there, and a rival",
    ),
    Mutant(
        "kind-ignores-level",
        "choice",
        "choice.py",
        "return candidate.project.key, cell_of(candidate.proposal)",
        "return candidate.project.key, cell_of(candidate.proposal)[:2]",
        (
            f"{_LEARNING}::test_the_journal_names_the_part_of_the_score_that_chose",
            f"{_LEARNING}::test_every_reason_the_journal_gives_is_true_of_the_proposals_that_may_start",
        ),
        "the same kind at another level is a kind of work of its own, and a rival",
    ),
    Mutant(
        "kind-ignores-source",
        "choice",
        "choice.py",
        "return candidate.project.key, cell_of(candidate.proposal)",
        "return candidate.project.key, cell_of(candidate.proposal)[1:]",
        (
            f"{_LEARNING}::test_the_journal_names_the_part_of_the_score_that_chose",
            f"{_LEARNING}::test_every_reason_the_journal_gives_is_true_of_the_proposals_that_may_start",
        ),
        "the same kind from another source is a kind of work of its own, and a rival",
    ),
    Mutant(
        "order-only-when-all-tie",
        "choice",
        "choice.py",
        "if not rivals or any(\n",
        "if not rivals or all(\n",
        (
            f"{_LEARNING}::test_the_journal_names_the_old_order_only_when_a_rival_stands_as_high",
            f"{_LEARNING}::test_every_reason_the_journal_gives_is_true_of_the_proposals_that_may_start",
        ),
        "when a rival stands as high, the old order decided and the journal says so",
    ),
    Mutant(
        "order-claims-a-tie",
        "choice",
        "choice.py",
        "standing(other, now) == kind and _worth(other, kind, now) == worth for other",
        "standing(other, now) == kind for other",
        (
            f"{_LEARNING}::test_every_reason_the_journal_gives_is_true_of_the_proposals_that_may_start",
        ),
        "the journal names the old order only when a rival is worth as much in its standing",
    ),
    Mutant(
        "project-after-source",
        "choice",
        "choice.py",
        "        candidate.place,\n        SOURCE_ORDER.get(candidate.proposal.source, 9),\n",
        "        SOURCE_ORDER.get(candidate.proposal.source, 9),\n        candidate.place,\n",
        (f"{_LEARNING}::test_when_nothing_tells_them_apart_the_old_order_decides",),
        "the old order: the project, then the source, then the oldest first",
    ),
    Mutant(
        "oldest-last",
        "choice",
        "choice.py",
        "        candidate.proposal.created_ms,\n    )",
        "        -candidate.proposal.created_ms,\n    )",
        (f"{_LEARNING}::test_when_nothing_tells_them_apart_the_old_order_decides",),
        "the old order: the oldest first",
    ),
    Mutant(
        "nudges-goal-ignored",
        "choice",
        "choice.py",
        'return goal.kind == "nudges"',
        "return False",
        (f"{_LEARNING}::test_a_proposal_that_counts_toward_an_open_goal_goes_first",),
        "a goal for fewer follow-up orders counts every run of its project",
    ),
    Mutant(
        "flat-lowest-share-first",
        "choice",
        "choice.py",
        "        return cell.clean / cell.settled\n",
        "        return -cell.clean / cell.settled\n",
        (f"{_LEARNING}::test_work_that_shows_no_learning_progress_comes_last",),
        "of the flat kinds of work, the largest share of clean merges first",
    ),
    Mutant(
        "due-not-longest-first",
        "choice",
        "choice.py",
        'if kind in ("due", "mastered"):\n        return float(_waited(cell, now))',
        'if kind == "mastered":\n        return float(_waited(cell, now))',
        (f"{_LEARNING}::test_mastered_work_is_looked_at_again_after_twelve_days",),
        "of the mastered kinds of work that are due, the one left alone the longest first",
    ),
    Mutant(
        "reason-learning-everywhere",
        "choice",
        "choice.py",
        '        return "learning_only", fields\n',
        '        return "learning", fields\n',
        (f"{_LEARNING}::test_work_that_shows_no_learning_progress_comes_last",),
        "the only kind still being learned says so, not that it moves the most",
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
        "mastered-without-the-newest",
        "record",
        "record.py",
        '            and last[0] == "clean"\n',
        "",
        (f"{_PROPERTIES}::test_mastered_and_progress_over_any_outcomes",),
        "a cell is mastered only while the newest of its last 5 merged unchanged",
    ),
    Mutant(
        "losing-one-run-only",
        "record",
        "record.py",
        "for skip in range(1, MASTERED_SPAN + 1)",
        "for skip in range(1, 2)",
        (
            f"{_PROPERTIES}::test_losing_ground_and_resting_over_any_outcomes",
            f"{_LEARNING}::test_mastered_work_that_slips_loses_ground_and_work_that_never_merges_rests",
        ),
        "a cell mastered before one of its last 5 runs and not now is losing ground",
    ),
    Mutant(
        "cell-rest-after-3",
        "record",
        "record.py",
        "CELL_REST_AFTER: Final[int] = 6",
        "CELL_REST_AFTER: Final[int] = 3",
        (f"{_PROPERTIES}::test_losing_ground_and_resting_over_any_outcomes",),
        "a cell rests after 6 settled runs without a clean merge",
    ),
    Mutant(
        "cell-rest-never-ends",
        "record",
        "record.py",
        "            and now < self.ended_ms[0] + REST_MS\n",
        "",
        (
            f"{_PROPERTIES}::test_losing_ground_and_resting_over_any_outcomes",
            f"{_LEARNING}::test_mastered_work_that_slips_loses_ground_and_work_that_never_merges_rests",
        ),
        "a cell's rest ends 14 days after its newest settled run",
    ),
    Mutant(
        "standing-not-sent",
        "record",
        "record.py",
        '"standing": self.standing(now),',
        '"standing": "",',
        (
            f"{_PROPERTIES}::test_losing_ground_and_resting_over_any_outcomes",
            f"{_LEARNING}::test_mastered_work_that_slips_loses_ground_and_work_that_never_merges_rests",
        ),
        "the page is told which cell is losing ground or resting",
    ),
    Mutant(
        "page-rest-at-time-zero",
        "record",
        "loop.py",
        "record.to_json(runs, proposals, rests, stamp)",
        "record.to_json(runs, proposals, rests, 0)",
        (f"{_LEARNING}::test_a_kind_of_work_that_never_merges_rests_until_the_person_seals_it",),
        "a cell's rest ends 14 days after its newest settled run, on the page too",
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
        (f"{_WORTH}::test_an_archived_lesson_is_not_offered",),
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
        "                self.save_run(run, lessons=sorted(held))\n",
        "                self.save_run(run)\n",
        (f"{_WORTH}::test_offered_counts_each_prompt_and_the_run_keeps_what_it_held",),
        "a run keeps which lessons its prompt held, so runs with a lesson can be counted",
    ),
    Mutant(
        "worse-is-never-archived",
        "lessons",
        "lesson_worth.py",
        'worse = judged["verdict"] == "worse"',
        'worse = judged["verdict"] == "never"',
        (f"{_WORTH}::test_a_worse_record_at_the_stated_count_archives_the_lesson",),
        "a lesson whose runs end worse with it than without it is archived",
    ),
    Mutant(
        "worse-by-any-margin",
        "lessons",
        "lesson_worth.py",
        "if _fewer(cells) and _rarer(cells, against):",
        "if _fewer(cells):",
        (f"{_WORTH}::test_a_worse_record_within_chance_keeps_the_lesson_with_its_verdict",),
        "a lesson is archived only when its record is worse by more than chance",
    ),
    Mutant(
        "too-few-decides",
        "lessons",
        "lesson_worth.py",
        "return self.runs_with < MIN_RUNS or self.runs_without < MIN_RUNS",
        "return self.runs_with < MIN_RUNS",
        (
            f"{_WORTH}::test_a_verdict_needs_eight_settled_runs_on_each_side",
            f"{_WORTH}::test_a_look_with_too_few_runs_without_it_is_spent",
        ),
        "a look with fewer than 8 runs without the lesson reads too few runs to say",
    ),
    Mutant(
        "judged-on-every-pass",
        "lessons",
        "store.py",
        'where.append("opened >= MAX(due, ?)")',
        'where.append("opened >= ?")',
        (
            f"{_WORTH}::test_a_lesson_is_shown_and_judged_without_reading_a_run_that_ended",
            f"{_WORTH}::test_a_lesson_is_judged_only_when_its_runs_with_it_reach_8_16_32",
            f"{_WORTH}::test_a_lesson_that_makes_no_difference_is_seldom_archived_through_folios_own_review",
        ),
        "a lesson is judged only at its looks, not on every pass",
    ),
    Mutant(
        "looks-not-doubling",
        "lessons",
        "lesson_worth.py",
        "due=2 * size,",
        "due=size + 1,",
        (f"{_WORTH}::test_a_lesson_is_judged_only_when_its_runs_with_it_reach_8_16_32",),
        "after a look, the next one takes twice the runs opened with the lesson",
    ),
    Mutant(
        "look-by-end-order",
        "lessons",
        "store.py",
        '" WHERE lesson = ? ORDER BY started_ms, run LIMIT ?) AS look"',
        "\" WHERE lesson = ? ORDER BY (SELECT state IN ('building', 'review') FROM runs\"\n"
        '                " WHERE runs.id = lesson_runs.run), (SELECT updated_ms FROM runs"\n'
        '                " WHERE runs.id = lesson_runs.run), run LIMIT ?) AS look"',
        (f"{_WORTH}::test_a_look_takes_the_first_runs_opened_with_it_once_every_one_has_ended",),
        "a look takes the first runs opened with the lesson, whatever order they end in",
    ),
    Mutant(
        "look-before-its-runs-ended",
        "lessons",
        "lesson_worth.py",
        "    if any(now - run.started_ms < WAIT_MS for run in before):\n        return None\n",
        "    if False:\n        return None\n",
        (f"{_WORTH}::test_a_look_takes_the_first_runs_opened_with_it_once_every_one_has_ended",),
        "a look waits until every run it takes, and every run before the last of them, ended",
    ),
    Mutant(
        "a-look-waits-for-ever",
        "lessons",
        "lesson_worth.py",
        "    if any(now - run.started_ms < WAIT_MS for run in before):\n",
        "    if before:\n",
        (
            f"{_WORTH}::"
            "test_a_run_still_open_two_weeks_after_it_opened_counts_as_the_lesson_would_like_it",
        ),
        "a run still open two weeks after it opened no longer holds a look back",
    ),
    Mutant(
        "open-runs-counted-against-it",
        "lessons",
        "lesson_worth.py",
        "            counted[run.cell][0] += 1  # merged as built with it\n",
        "            counted[run.cell][0] += 0  # merged as built with it\n",
        (
            f"{_WORTH}::"
            "test_a_look_whose_runs_that_ended_are_too_few_is_spent_whatever_the_open_ones_do",
        ),
        "a run with the lesson that has not ended counts as merged as built, as it would like",
    ),
    Mutant(
        "open-run-without-it-counted-merged",
        "lessons",
        "lesson_worth.py",
        "            counted[run.cell][3] += 1  # not merged without it\n",
        "            counted[run.cell][3] += 1  # not merged without it\n"
        "            counted[run.cell][2] += 1\n",
        (
            f"{_WORTH}::"
            "test_a_run_still_open_two_weeks_after_it_opened_counts_as_the_lesson_would_like_it",
        ),
        "a run without the lesson that has not ended counts as not merged, as it would like",
    ),
    Mutant(
        "better-from-runs-not-ended",
        "lessons",
        "lesson_worth.py",
        'if verdict == "better" and still_open:',
        'if verdict == "better" and still_open < 0:',
        (
            f"{_WORTH}::"
            "test_a_run_still_open_two_weeks_after_it_opened_counts_as_the_lesson_would_like_it",
        ),
        "a look that counted runs that had not ended never reads better",
    ),
    Mutant(
        "stopped-run-counted",
        "lessons",
        "record.py",
        'SETTLED: Final[frozenset[str]] = frozenset({"merged", "closed", "failed", "declined"})',
        'SETTLED: Final[frozenset[str]] = frozenset({"merged", "closed", "failed", "declined",'
        ' "stopped"})',
        (f"{_WORTH}::test_a_run_stopped_before_it_ended_counts_on_neither_side",),
        "a run stopped before it ended counts on neither side of a look",
    ),
    Mutant(
        "stopped-run-waited-for",
        "lessons",
        "store.py",
        'RUN_UNDER_WAY: Final[tuple[str, ...]] = ("building", "review")',
        'RUN_UNDER_WAY: Final[tuple[str, ...]] = ("building", "review", "stopped")',
        (f"{_WORTH}::test_a_run_stopped_before_it_ended_counts_on_neither_side",),
        "a look does not wait for a run that was stopped",
    ),
    Mutant(
        "later-runs-held-not-taken-back",
        "lessons",
        "store.py",
        '" UNION ALL SELECT cell, clean, -1 FROM lesson_runs"',
        '" UNION ALL SELECT cell, clean, 0 FROM lesson_runs"',
        (f"{_WORTH}::test_a_look_takes_the_first_runs_opened_with_it_once_every_one_has_ended",),
        "the runs with the lesson opened after its look's last run are not counted without it",
    ),
    Mutant(
        "later-runs-with-no-record-counted",
        "lessons",
        "store.py",
        '" SELECT cell, clean, (recorded OR started_ms < ?) AS side FROM run_ends"',
        '" SELECT cell, clean, (1 OR started_ms < ?) AS side FROM run_ends"',
        (f"{_WORTH}::test_a_file_from_before_lessons_were_counted_gets_the_counts_its_runs_say",),
        "after a look's last run, a run with no record counts without it by the rule kept",
    ),
    Mutant(
        "run-end-not-taken-back",
        "lessons",
        "store.py",
        "        if sign > 0:\n            self._conn.execute(\n"
        '                "INSERT INTO run_ends',
        '        if sign:\n            self._conn.execute(\n                "INSERT INTO run_ends',
        (f"{_WORTH}::test_the_counts_kept_as_runs_end_are_those_the_table_holds",),
        "a run whose end is no longer counted leaves the ends a look reads",
    ),
    Mutant(
        "owed-looks-one-a-pass",
        "lessons",
        "lesson_worth.py",
        "            took, size = True, 2 * size\n",
        "            took, size = True, 2 * size\n            break\n",
        (f"{_WORTH}::test_a_lesson_owed_several_looks_takes_them_in_order_in_one_pass",),
        "a lesson owed several looks takes them all in one pass, in order",
    ),
    Mutant(
        "later-runs-without-it-counted",
        "lessons",
        "lesson_worth.py",
        "            bare + held - left - runs - later,\n",
        "            bare + held - left - runs,\n",
        (
            f"{_WORTH}::test_a_lessons_counts_reach_past_the_newest_runs_and_proposals_the_page_reads",
        ),
        "a look compares its runs only with runs opened before the last of them",
    ),
    Mutant(
        "origin-opened-with-its-lesson",
        "lessons",
        "store.py",
        '" WHERE lessons.id = ? AND runs.id = ? AND lessons.run != runs.id",',
        '" WHERE lessons.id = ? AND runs.id = ?",',
        (f"{_WORTH}::test_worth_counts_runs_with_it_and_without_it",),
        "the run a lesson came from takes no place in its order of runs",
    ),
    Mutant(
        "old-file-loses-the-order",
        "lessons",
        "old_counts.py",
        "found.opens.append((lesson, started, run_id))",
        "found.opens.append((lesson, 0, run_id))",
        (f"{_WORTH}::test_a_file_from_before_lessons_were_counted_gets_the_counts_its_runs_say",),
        "in a file from before, a lesson's runs keep the order they were opened in",
    ),
    Mutant(
        "migration-not-in-one-transaction",
        "lessons",
        "store.py",
        '        self._conn.execute("BEGIN IMMEDIATE")\n',
        '        self._conn.execute("SELECT 1")\n',
        (f"{_WORTH}::test_a_migration_broken_off_anywhere_is_done_whole_on_the_next_open",),
        "the migration of a file from before is one transaction: broken off, it is redone whole",
    ),
    Mutant(
        "migration-commits-between-steps",
        "lessons",
        "store.py",
        '            self._conn.execute("ALTER TABLE runs ADD COLUMN cell'
        " TEXT NOT NULL DEFAULT ''\")\n",
        '            self._conn.execute("ALTER TABLE runs ADD COLUMN cell'
        " TEXT NOT NULL DEFAULT ''\")\n"
        "            self._conn.commit()\n",
        (f"{_WORTH}::test_a_migration_broken_off_anywhere_is_done_whole_on_the_next_open",),
        "nothing of the migration is kept before all of it is",
    ),
    Mutant(
        "unmarked-file-not-counted",
        "lessons",
        "store.py",
        "            if marked or written != through:\n",
        "            if written != through:\n",
        (f"{_WORTH}::test_worth_counts_runs_with_it_and_without_it",),
        "a file whose runs lacked the mark is counted anew",
    ),
    Mutant(
        "adoption-reads-this-versions-runs",
        "lessons",
        "store.py",
        "_EARLIER: Final[str] = \"keeps_record = 0 AND state = 'failed' AND note LIKE ?\"",
        "_EARLIER: Final[str] = \"state = 'failed' AND note LIKE ?\"",
        (
            f"{_WORTH}::test_a_failure_this_version_saved_with_a_crash_like_note_stays_a_failure",
            f"{_WORTH}::test_the_kept_counts_are_a_recount_of_the_table_after_every_step",
        ),
        "a run this version saved failed is never read anew as stopped or declined",
    ),
    Mutant(
        "adoption-on-every-open",
        "lessons",
        "store.py",
        "            marked = self._add_run_mark()\n",
        "            marked = self._add_run_mark()\n            self._adopt_crashed()\n",
        (f"{_WORTH}::test_opening_a_file_this_version_counted_writes_no_run",),
        "what an earlier version wrote down is read anew only as the file is counted",
    ),
    Mutant(
        "earlier-versions-run-recorded-late",
        "lessons",
        "store.py",
        "            fresh = first is None and bool(row and row[1])\n",
        "            fresh = first is None\n",
        (f"{_WORTH}::test_an_earlier_versions_run_keeps_no_record_of_a_prompt_this_version_sends",),
        "a prompt this version sends to an earlier version's run is a use, not its record",
    ),
    Mutant(
        "write-of-an-earlier-version-unseen",
        "lessons",
        "tables.py",
        "CREATE TRIGGER IF NOT EXISTS runs_written_by_update AFTER UPDATE ON runs BEGIN",
        "CREATE TRIGGER IF NOT EXISTS runs_written_by_update AFTER UPDATE ON lessons BEGIN",
        (
            f"{_WORTH}::"
            "test_runs_an_earlier_version_wrote_since_are_counted_when_this_one_opens_again",
            f"{_WORTH}::test_the_kept_counts_are_a_recount_of_the_table_after_every_step",
        ),
        "every write to runs is counted, whatever version writes it",
    ),
    Mutant(
        "run-of-an-earlier-version-unseen",
        "lessons",
        "tables.py",
        "CREATE TRIGGER IF NOT EXISTS runs_written_by_insert AFTER INSERT ON runs BEGIN",
        "CREATE TRIGGER IF NOT EXISTS runs_written_by_insert AFTER INSERT ON lessons BEGIN",
        (f"{_WORTH}::test_the_kept_counts_are_a_recount_of_the_table_after_every_step",),
        "every run an earlier version opens is counted as a write",
    ),
    Mutant(
        "lesson-takes-a-late-run",
        "lessons",
        "store.py",
        '" AND started_ms >= ? GROUP BY cell) USING (cell)"',
        '" AND started_ms > ? GROUP BY cell) USING (cell)"',
        (
            f"{_WORTH}::"
            "test_a_lesson_written_as_an_earlier_versions_run_started_counts_it_on_neither_side",
        ),
        "a lesson takes an earlier version's run only when it started before it was written",
    ),
    Mutant(
        "later-tie-counted-as-before",
        "lessons",
        "store.py",
        '" SELECT cell, clean, (recorded OR started_ms < ?) AS side FROM run_ends"',
        '" SELECT cell, clean, (recorded OR started_ms <= ?) AS side FROM run_ends"',
        (
            f"{_WORTH}::"
            "test_a_look_counts_an_earlier_versions_run_of_its_lessons_millisecond_on_neither_side",
        ),
        "a look counts an earlier version's run of its lesson's millisecond on neither side",
    ),
    Mutant(
        "run-end-scans-the-lessons",
        "lessons",
        "tables.py",
        "CREATE INDEX IF NOT EXISTS lessons_run ON lessons(run);\n",
        "",
        (
            "tests/unit/perf/test_folio_lessons_follow_change.py::"
            "test_the_lessons_are_judged_and_shown_at_the_cost_of_the_lessons_not_the_history",
        ),
        "a run's end reads the lessons it counts for by index",
    ),
    Mutant(
        "lesson-cell-not-its-runs",
        "lessons",
        "store.py",
        "                cell = self._cell_of_run(run)\n",
        "                cell = ''\n",
        (f"{_WORTH}::test_a_lesson_takes_the_cell_of_the_run_it_came_from",),
        "a lesson takes the cell of the run it came from",
    ),
    Mutant(
        "five-lessons-of-a-kind",
        "lessons",
        "store.py",
        "    def offer(\n        self, project: str, words: str, limit: int = 4,",
        "    def offer(\n        self, project: str, words: str, limit: int = 5,",
        (f"{_WORTH}::test_a_run_is_offered_at_most_four_lessons_of_each_kind",),
        "a run is offered at most 4 lessons of each kind",
    ),
    Mutant(
        "reading-counts-a-use",
        "lessons",
        "store.py",
        "        return [lesson.to_json() for lesson in found]\n",
        "        self._conn.execute('UPDATE lessons SET uses = uses + 1')\n"
        "        return [lesson.to_json() for lesson in found]\n",
        (f"{_WORTH}::test_the_idea_step_is_never_given_an_archived_lesson",),
        "the idea step reads lessons and counts no use",
    ),
    Mutant(
        "lesson-reads-outside-the-kernel",
        "lessons",
        "lesson_worth.py",
        "from .store import LESSON_ACTIVE, FolioStore, Lesson, LookCounts, Run, lessons_held\n",
        "from dodaios.core import process_utils  # noqa: F401\n"
        "from .store import LESSON_ACTIVE, FolioStore, Lesson, LookCounts, Run, lessons_held\n",
        (f"{_WORTH}::test_no_self_change_can_edit_anything_a_lesson_is_measured_with",),
        "everything a lesson is measured with is kernel",
    ),
    Mutant(
        "open-earlier-run-left-out",
        "lessons",
        "lesson_worth.py",
        "    return 2 if run.keeps_record or run.started_ms < lesson.ts_ms else None\n",
        "    return 2 if run.keeps_record else None\n",
        (
            f"{_WORTH}::"
            "test_an_earlier_versions_run_open_two_weeks_counts_as_a_failure_without_a_later_lesson",
        ),
        "an earlier version's run open two weeks counts as a failure without a later lesson",
    ),
    Mutant(
        "run-end-scans-lessons-by-time",
        "lessons",
        "tables.py",
        "CREATE INDEX IF NOT EXISTS lessons_written ON lessons(project, ts_ms);\n",
        "",
        (
            "tests/unit/perf/test_folio_lessons_follow_change.py::"
            "test_the_lessons_are_judged_and_shown_at_the_cost_of_the_lessons_not_the_history",
        ),
        "an earlier version's run's end reads the lessons written after it by index",
    ),
    Mutant(
        "prompt-failure-counted-without",
        "lessons",
        "store.py",
        "        if held is None and run.keeps_record:\n            return None\n",
        "        if False:\n            return None\n",
        (
            f"{_WORTH}::test_a_run_that_failed_before_its_prompt_was_sent_counts_on_neither_side",
            f"{_WORTH}::test_runs_that_failed_before_their_prompt_do_not_hide_a_worse_record",
        ),
        "a run that ended before its prompt was sent counts on neither side",
    ),
    Mutant(
        "earlier-version-runs-dropped",
        "lessons",
        "store.py",
        "        if held is None and run.keeps_record:\n",
        "        if held is None:\n",
        (f"{_WORTH}::test_worth_counts_runs_with_it_and_without_it",),
        "an earlier version's runs, which kept no record, count without a lesson they preceded",
    ),
    Mutant(
        "run-opened-unmarked",
        "lessons",
        "store.py",
        "                    run.cell,\n                    1,\n",
        "                    run.cell,\n                    0,\n",
        (
            f"{_WORTH}::test_which_runs_are_an_earlier_versions_needs_no_clock",
            f"{_WORTH}::test_a_run_that_failed_before_its_prompt_was_sent_counts_on_neither_side",
        ),
        "a run this version opens is marked so as it opens, with no clock",
    ),
    Mutant(
        "open-run-before-its-prompt-left-out",
        "lessons",
        "lesson_worth.py",
        "    return 2 if run.keeps_record or run.started_ms < lesson.ts_ms else None\n",
        "    return 2 if run.started_ms < lesson.ts_ms else None\n",
        (
            f"{_WORTH}::"
            "test_a_run_whose_prompt_was_not_sent_in_two_weeks_counts_as_a_failure_without_it",
        ),
        "a run whose prompt was not sent in two weeks counts as a failure without the lesson",
    ),
    Mutant(
        "look-reads-at-two-moments",
        "lessons",
        "lesson_worth.py",
        "            taken = _look(found, now)\n",
        "            kept = store.lesson_ends([lesson.id]).get(lesson.id, {})\n"
        "            taken = _look(__import__('dataclasses').replace(found, kept=kept), now)\n",
        (f"{_WORTH}::test_a_look_reads_its_counts_at_one_moment_while_runs_end",),
        "everything one look reads is read at one moment, while runs end",
    ),
    Mutant(
        "page-reads-at-two-moments",
        "lessons",
        "lesson_worth.py",
        "    kept, ends = store.kept_counts(lessons)\n",
        "    kept = store.lesson_ends([x.id for x in lessons])\n"
        "    ends = {x.project: store.cell_ends(x.project) for x in lessons}\n",
        (f"{_WORTH}::test_the_page_reads_a_lessons_counts_at_one_moment_while_runs_end",),
        "the page reads a lesson's counts at one moment, while runs end",
    ),
    Mutant(
        "open-runs-fill-a-side",
        "lessons",
        "lesson_worth.py",
        "    short = min(worth.runs_with - imputed_with, worth.runs_without - imputed_without)",
        "    short = min(worth.runs_with, worth.runs_without)",
        (
            f"{_WORTH}::"
            "test_a_look_whose_runs_that_ended_are_too_few_is_spent_whatever_the_open_ones_do",
        ),
        "a side needs 8 runs that ended: runs still open never fill one",
    ),
    Mutant(
        "later-prompt-joins-its-lessons",
        "lessons",
        "store.py",
        "                if fresh:\n                    self._opened_with(lesson, run.id)\n",
        "                if True:\n                    self._opened_with(lesson, run.id)\n",
        (f"{_WORTH}::test_a_run_counts_for_the_lessons_of_its_first_prompt_only",),
        "a run takes its place in the order of runs of its first prompt's lessons only",
    ),
    Mutant(
        "later-prompt-rewrites-the-record",
        "lessons",
        "store.py",
        "            held = {*map(int, lessons)} if fresh else first\n",
        "            held = {*map(int, lessons), *(first or ())}\n",
        (f"{_WORTH}::test_a_run_counts_for_the_lessons_of_its_first_prompt_only",),
        "a run counts for the lessons of its first prompt only",
    ),
    Mutant(
        "downgrade-not-counted-again",
        "lessons",
        "store.py",
        "            if marked or written != through:\n",
        "            if marked or through is None:\n",
        (
            f"{_WORTH}::"
            "test_runs_an_earlier_version_wrote_since_are_counted_when_this_one_opens_again",
        ),
        "a file an earlier version wrote runs to since is counted again",
    ),
    Mutant(
        "every-open-counts-again",
        "lessons",
        "store.py",
        "                self._count_end(run, str(was[0]), str(was[1]), str(was[2]))\n"
        "            self._counted_through()\n",
        "                self._count_end(run, str(was[0]), str(was[1]), str(was[2]))\n",
        (
            f"{_WORTH}::"
            "test_runs_an_earlier_version_wrote_since_are_counted_when_this_one_opens_again",
        ),
        "a file this version wrote every run of is not counted again when it opens",
    ),
    Mutant(
        "tie-counted-as-before",
        "lessons",
        "store.py",
        '"project = ? AND ts_ms > ? AND run != ?",',
        '"project = ? AND ts_ms >= ? AND run != ?",',
        (
            f"{_WORTH}::"
            "test_a_run_that_started_as_its_lesson_was_written_counts_the_same_kept_and_counted_again",
        ),
        "a lesson written the millisecond a run started counts as written first, as it ends",
    ),
    Mutant(
        "old-file-tie-counted-as-before",
        "lessons",
        "old_counts.py",
        "before = bisect_left(times, ts)",
        "before = bisect_left(times, ts + 1)",
        (
            f"{_WORTH}::"
            "test_a_run_that_started_as_its_lesson_was_written_counts_the_same_kept_and_counted_again",
        ),
        "a lesson written the millisecond a run started counts as written first, counted again",
    ),
    Mutant(
        "looks-counted-wrong",
        "lessons",
        "lesson_worth.py",
        "return (runs // MIN_RUNS).bit_length()",
        "return runs // MIN_RUNS",
        (f"{_WORTH}::test_the_looks_are_taken_at_8_16_32_runs_with_it_against_1_in_40_20_80_160",),
        "the looks are the first, second, third ... at 8, 16, 32 ... runs with the lesson",
    ),
    Mutant(
        "second-look-at-the-first-looks-bar",
        "lessons",
        "lesson_worth.py",
        "    if look == 2:\n        return CHANCE\n",
        "    if look == 2:\n        return CHANCE / 2\n",
        (
            f"{_WORTH}::test_the_looks_are_taken_at_8_16_32_runs_with_it_against_1_in_40_20_80_160",
            f"{_WORTH}::test_the_second_look_archives_what_chance_seldom_does",
        ),
        "the second look, at 16 runs with the lesson, holds the split to 1 in 20",
    ),
    Mutant(
        "first-look-at-the-second-looks-bar",
        "lessons",
        "lesson_worth.py",
        "    if look == 1:\n        return CHANCE / 2\n",
        "    if look == 1:\n        return CHANCE\n",
        (
            f"{_WORTH}::test_the_looks_are_taken_at_8_16_32_runs_with_it_against_1_in_40_20_80_160",
            f"{_WORTH}::test_the_verdict_at_the_first_look",
        ),
        "the first look, 8 runs a side and the noisiest, holds the split to 1 in 40",
    ),
    Mutant(
        "bars-add-past-a-tenth",
        "lessons",
        "lesson_worth.py",
        "    return CHANCE / 2 ** (look - 1)\n",
        "    return CHANCE / 2 ** (look - 2)\n",
        (f"{_WORTH}::test_the_looks_are_taken_at_8_16_32_runs_with_it_against_1_in_40_20_80_160",),
        "from the third look each bar is half the one before, so a life's bars add up to 1 in 10",
    ),
    Mutant(
        "later-looks-not-halved",
        "lessons",
        "lesson_worth.py",
        "    return CHANCE / 2 ** (look - 1)\n",
        "    return CHANCE\n",
        (
            f"{_WORTH}::test_the_looks_are_taken_at_8_16_32_runs_with_it_against_1_in_40_20_80_160",
            f"{_WORTH}::test_a_lesson_that_makes_no_difference_is_archived_less_than_once_in_20_in_its_life",
        ),
        "a lesson that makes no difference is archived less than once in 20 over its life",
    ),
    Mutant(
        "boundary-in-floating-point",
        "lessons",
        "lesson_worth.py",
        "    return _exact_lower_tail(cells) < against\n",
        "    return tail < against\n",
        (f"{_WORTH}::test_exactly_the_bar_is_not_rarer_than_it",),
        "a chance of exactly the bar is not rarer than it",
    ),
    Mutant(
        "exact-chance-miscounted",
        "lessons",
        "lesson_worth.py",
        "            out[i + j] += a * b\n",
        "            out[i + j] += a\n",
        (f"{_WORTH}::test_the_chance_over_several_cells_is_worked_out_exactly",),
        "the chance near a bar is worked out again exactly, in whole numbers",
    ),
    Mutant(
        "origin-counted-when-it-ends",
        "lessons",
        "store.py",
        '        self._add_to_lessons("run = ?", (run.id,), cell, left_out=(one, good))\n',
        "",
        (f"{_WORTH}::test_worth_counts_runs_with_it_and_without_it",),
        "the run a lesson came from is not counted for its worth, also when it ends after it",
    ),
    Mutant(
        "origin-counted-when-it-ended-before",
        "lessons",
        "store.py",
        'self._add_to_lessons("id = ?", (lesson,), taught.cell, left_out=(1, clean))',
        'self._add_to_lessons("id = ?", (lesson,), taught.cell, left_out=(0, 0))',
        (f"{_WORTH}::test_the_counts_kept_as_runs_end_are_those_the_table_holds",),
        "the run a lesson came from is not counted for its worth when it ended before it",
    ),
    Mutant(
        "origin-held-its-own-lesson",
        "lessons",
        "store.py",
        "self._add_to_lessons(among, (*held, run.id), cell, with_=(one, good))",
        'self._add_to_lessons(among, (*held, ""), cell, with_=(one, good))',
        (f"{_WORTH}::test_worth_counts_runs_with_it_and_without_it",),
        "the run a lesson came from counts on neither side, even if its prompt held the lesson",
    ),
    Mutant(
        "runs-with-it-not-counted",
        "lessons",
        "store.py",
        "self._add_to_lessons(among, (*held, run.id), cell, with_=(one, good))",
        "self._add_to_lessons(among, (*held, run.id), cell, with_=(0, 0))",
        (f"{_WORTH}::test_a_worse_record_at_the_stated_count_archives_the_lesson",),
        "a settled run whose prompt held a lesson counts with it",
    ),
    Mutant(
        "no-look-ever-due",
        "lessons",
        "store.py",
        '"UPDATE lessons SET opened = opened + 1 WHERE id = ?"',
        '"UPDATE lessons SET opened = opened + 0 WHERE id = ?"',
        (f"{_WORTH}::test_a_lesson_is_judged_only_when_its_runs_with_it_reach_8_16_32",),
        "a lesson is due a look as its settled runs with it reach 8, 16, 32",
    ),
    Mutant(
        "runs-from-before-not-counted",
        "lessons",
        "store.py",
        '" WHERE project = ? AND bare > COALESCE(late, 0)",',
        '" WHERE project = ? AND bare < 0",',
        (
            f"{_WORTH}::test_worth_counts_runs_with_it_and_without_it",
            f"{_WORTH}::test_a_lessons_counts_reach_past_the_newest_runs_and_proposals_the_page_reads",
        ),
        "the runs that ended before a lesson existed count as runs without it",
    ),
    Mutant(
        "bare-run-counted-for-later-lessons",
        "lessons",
        "store.py",
        '"project = ? AND ts_ms > ? AND run != ?",',
        '"project = ? AND ts_ms < ? AND run != ?",',
        (
            f"{_WORTH}::test_worth_counts_runs_with_it_and_without_it",
            f"{_WORTH}::test_the_counts_kept_as_runs_end_are_those_the_table_holds",
        ),
        "a run with no record of its prompt counts without the lessons written after it started"
        " and for none written before",
    ),
    Mutant(
        "clean-runs-without-it-not-counted",
        "lessons",
        "store.py",
        "(run.project, cell, 0 if kept else one, 0 if kept else good, kept * one, kept * good),",
        "(run.project, cell, 0 if kept else one, 0 if kept else good, kept * one, 0),",
        (f"{_WORTH}::test_worth_counts_runs_with_it_and_without_it",),
        "a run whose prompt did not hold a lesson counts without it, clean when merged as built",
    ),
    Mutant(
        "a-changed-end-counted-twice",
        "lessons",
        "store.py",
        "for sign, end in ((-1, before), (1, now)):",
        "for sign, end in ((1, now),):",
        (f"{_WORTH}::test_the_counts_kept_as_runs_end_are_those_the_table_holds",),
        "the counts are those of the table as it now stands, however often a run is written",
    ),
    Mutant(
        "old-file-not-counted",
        "lessons",
        "store.py",
        "                self._count_ends()\n",
        "                pass\n",
        (f"{_WORTH}::test_a_file_from_before_lessons_were_counted_gets_the_counts_its_runs_say",),
        "a file from before lessons were counted as runs end gets the counts its runs say",
    ),
    Mutant(
        "old-file-counts-later-runs",
        "lessons",
        "old_counts.py",
        "before = bisect_left(times, ts)",
        "before = len(times)",
        (f"{_WORTH}::test_a_file_from_before_lessons_were_counted_gets_the_counts_its_runs_say",),
        "in a file from before, a run with no record counts without a lesson only when it"
        " started before it",
    ),
    Mutant(
        "old-file-counts-the-origin",
        "lessons",
        "old_counts.py",
        "        found.add(lesson, cell, 4, 1, good)\n",
        "        pass\n",
        (f"{_WORTH}::test_a_file_from_before_lessons_were_counted_gets_the_counts_its_runs_say",),
        "in a file from before, the run a lesson came from is left out of its counts",
    ),
    Mutant(
        "page-forgets-the-last-look",
        "lessons",
        "lesson_worth.py",
        "last = dict(lesson.worth) or _judged(now, 0)",
        "last = _judged(now, look_at(now.runs_with))",
        (f"{_WORTH}::test_get_api_folio_names_the_last_look_and_keeps_its_verdict_until_the_next",),
        "between looks a lesson keeps the verdict of its last look and the counts it was taken on",
    ),
    Mutant(
        "page-counts-nothing",
        "lessons",
        "lesson_worth.py",
        "now = counts(lesson, ends[lesson.project], kept.get(lesson.id, {}))",
        "now = Worth()",
        (
            f"{_WORTH}::test_the_page_counts_a_lesson_in_every_cell_it_was_shown_in_not_its_origin_run",
        ),
        "the counts GET /api/folio shows are the ones kept as runs end",
    ),
    Mutant(
        "page-reads-no-cells",
        "lessons",
        "lesson_worth.py",
        "    kept, ends = store.kept_counts(lessons)\n",
        "    kept, ends = store.kept_counts(lessons)\n"
        "    ends = {project: {} for project in ends}\n",
        (f"{_WORTH}::test_get_api_folio_names_the_last_look_and_keeps_its_verdict_until_the_next",),
        "GET /api/folio counts an active lesson's runs from its project's kept counts",
    ),
    Mutant(
        "lesson-judged-only-in-its-own-cell",
        "lessons",
        "tables.py",
        "return tuple(sorted({self.cell, *self.shown_in})) if self.cell else ()",
        "return (self.cell,) if self.cell else ()",
        (f"{_WORTH}::test_a_lesson_is_judged_in_every_cell_it_was_put_in_front_of",),
        "a lesson is judged in its own cell and in every cell it was put in front of",
    ),
    Mutant(
        "lesson-of-the-project-counted-nowhere",
        "lessons",
        "lesson_worth.py",
        "for cell in lesson.applies_in or tuple(sorted(ends)):",
        "for cell in lesson.applies_in:",
        (
            f"{_WORTH}::test_the_page_counts_a_lesson_in_every_cell_it_was_shown_in_not_its_origin_run",
        ),
        "a lesson without a cell applies, and is counted, in every cell of its project",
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
        "review-reads-the-newest-lessons",
        "lessons",
        "lesson_worth.py",
        "store.lesson_rows(project, limit=None, state=LESSON_ACTIVE, due=MIN_RUNS)",
        "store.lesson_rows(project, limit=1, state=LESSON_ACTIVE, due=MIN_RUNS)",
        (
            f"{_WORTH}::test_a_lessons_counts_reach_past_the_newest_runs_and_proposals_the_page_reads",
        ),
        "every active lesson due a look is judged, however many newer ones there are",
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
        "a-critique-moves-the-run",
        "record",
        "store.py",
        "                    (*sets.values(), now_ms(), proposal_id),\n"
        "                )\n"
        "                self._conn.commit()\n",
        "                    (*sets.values(), now_ms(), proposal_id),\n"
        "                )\n"
        '                self._conn.execute(f"UPDATE runs SET cell = ({_PROPOSAL_CELL})'
        ' WHERE proposal = ?", (proposal_id,))\n'
        "                self._conn.commit()\n",
        (
            f"{_WORTH}::test_a_run_keeps_the_cell_it_was_started_in",
            f"{_WORTH}::test_get_api_folio_files_a_run_in_the_cell_it_was_started_in",
        ),
        "a run's cell is written when it opens and never moves, whatever its proposal becomes",
    ),
    Mutant(
        "level-not-from-the-runs-cell",
        "record",
        "capability.py",
        "    cell = cell_parts(run.cell)\n",
        "    cell = None\n",
        (f"{_WORTH}::test_a_run_keeps_the_cell_it_was_started_in",),
        "a run's level is the level of the cell it was started in",
    ),
    Mutant(
        "record-loses-a-run-of-an-old-proposal",
        "record",
        "loop.py",
        "proposal = proposals.get(run.proposal) or self.store.proposal(run.proposal)",
        "proposal = proposals.get(run.proposal)",
        (
            f"{_WORTH}::test_the_record_names_a_run_whose_proposal_is_older_than_the_proposals_it_reads",
        ),
        "the record names a kind of work's last runs, whose proposal may be older than it reads",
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
        "        sums = _convolved(sums, one, size)\n",
        "        sums = one[:size]\n",
        (f"{_WORTH}::test_the_chance_over_several_cells_is_worked_out_exactly",),
        "the chance over several cells adds up every cell's, exactly",
    ),
    Mutant(
        "archived-lessons-not-listed",
        "lessons",
        "loop.py",
        "store.lesson_rows(limit=lesson_worth.LISTED, archived=lesson_worth.ARCHIVED_LISTED)",
        "store.lesson_rows(limit=lesson_worth.LISTED)",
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
        'project, archived, kind, LESSON_ARCHIVED, 0, "archived_ms DESC, id DESC"',
        'project, archived, kind, LESSON_ARCHIVED, 0, "id DESC"',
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
        "return judged or rested or looked",
        "return judged or rested",
        (f"{_WORTH}::test_folios_pass_takes_the_look_and_an_archive_tells_the_page",),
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
        "CHANCE: Final[Fraction] = Fraction(1, 20)",
        "CHANCE: Final[Fraction] = Fraction(1, 19)",
        (f"{_WORTH}::test_the_looks_are_taken_at_8_16_32_runs_with_it_against_1_in_40_20_80_160",),
        "the second look's bar, the largest, is 1 in 20",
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
    # ------------------------------------------------------------ the decision log (#2347)
    Mutant(
        "sealed-run-logged",
        "choice",
        "decisions.py",
        'if choice.reason == "sealed":',
        "if False:",
        (_REPLAY,),
        "a run the person sealed is not Folio's choice and leaves no decision",
    ),
    Mutant(
        "decision-forgets-alternatives",
        "choice",
        "loop.py",
        "among=tuple(free),",
        "among=tuple(free[:1]),",
        (_REPLAY,),
        "a decision holds every proposal Folio could have started",
    ),
    Mutant(
        "decision-forgets-the-project-order",
        "choice",
        "decisions.py",
        "place=candidate.place,",
        "place=0,",
        (_REPLAY,),
        "replaying the log with Folio's rule reproduces every recorded choice",
    ),
    Mutant(
        "decision-reverses-the-record",
        "choice",
        "decisions.py",
        '"newest": "".join(_LETTERS[name] for name in self.newest),',
        '"newest": "".join(_LETTERS[name] for name in reversed(self.newest)),',
        (_REPLAY, _HOLDS),
        "a decision holds the record of each kind of work as it was, the newest run first",
    ),
    Mutant(
        "decision-outcome-is-the-state",
        "choice",
        "decisions.py",
        "        return record.outcome(run)\n",
        "        return run.state\n",
        (_REPLAY,),
        "once its run settles, a decision holds how it ended, as the record counts it",
    ),
    Mutant(
        "decision-ends-when-its-run-started",
        "choice",
        "decisions.py",
        "(end, run.updated_ms, int(n)),",
        "(end, run.started_ms, int(n)),",
        (f"{_DECISIONS}::test_how_a_run_ended_is_attached_once_it_has", _REPLAY),
        "once its run settles, a decision holds when it ended",
    ),
    Mutant(
        "held-run-logged-as-failed",
        "choice",
        "decisions.py",
        'return STOPPED if run.state == STOPPED else ""',
        'return "failed" if run.state == STOPPED else ""',
        (_REPLAY,),
        "a stopped or held run is not an end and is never counted as one",
    ),
    Mutant(
        "replay-mixes-the-lot-in",
        "choice",
        "decisions.py",
        'part = parts["lot" if decision.lot else "rule"]',
        'part = parts["rule"]',
        (
            f"{_DECISIONS}::test_replay_of_another_rule_counts_as_expected_with_the_drawn_runs_apart",
        ),
        "a replay counts the runs drawn by lot apart",
    ),
    Mutant(
        "log-drops-the-newest",
        "choice",
        "decisions.py",
        "(SELECT n FROM decisions WHERE project = ? ORDER BY n DESC LIMIT ?)",
        "(SELECT n FROM decisions WHERE project = ? ORDER BY n ASC LIMIT ?)",
        (f"{_DECISIONS}::test_the_log_keeps_a_stated_number_per_project_and_drops_the_oldest",),
        "the log keeps the newest decisions of a project and drops the oldest",
    ),
    Mutant(
        "log-caps-across-projects",
        "choice",
        "decisions.py",
        "(SELECT n FROM decisions WHERE project = ? ORDER BY n DESC LIMIT ?)",
        "(SELECT n FROM decisions WHERE ? != '' ORDER BY n DESC LIMIT ?)",
        (
            f"{_DECISIONS}::"
            "test_the_log_keeps_each_projects_newest_however_their_decisions_interleave",
        ),
        "a choice drops its own project's oldest beyond the newest 500, never another's",
    ),
    Mutant(
        "decision-forgets-the-seed",
        "choice",
        "decisions.py",
        "                    int(lot),\n                    choice.seed,\n",
        "                    int(lot),\n                    0,\n",
        (f"{_DECISIONS}::test_a_decision_holds_its_reason_and_the_seed_of_its_lot", _REPLAY),
        "a decision holds the seed its lot was drawn with: the runs Folio had opened before",
    ),
    Mutant(
        "loop-hands-the-log-no-seed",
        "choice",
        "loop.py",
        "at_ms=stamp, seed=seed)",
        "at_ms=stamp, seed=None)",
        (f"{_DECISIONS}::test_a_run_the_pass_draws_by_lot_is_logged_as_drawn", _REPLAY),
        "the pass hands the log the seed the rule's lot was given",
    ),
    Mutant(
        "loop-hands-the-log-no-goals",
        "choice",
        "loop.py",
        "goals=tuple(open_goals),",
        "goals=(),",
        (
            f"{_DECISIONS}::test_the_pass_writes_down_the_run_it_starts_before_a_coding_agent_is_asked",
            _REPLAY,
        ),
        "a decision holds the open goals the rule was given",
    ),
    Mutant(
        "decision-goal-not-open",
        "choice",
        "decisions.py",
        '"state": goal.state,',
        '"state": "met",',
        (f"{_DECISIONS}::test_a_decision_rebuilds_the_candidates_the_rule_was_given", _REPLAY),
        "a decision holds each goal as the rule read it, open",
    ),
    Mutant(
        "decision-goal-loses-its-subject",
        "choice",
        "decisions.py",
        'subject=str(row.get("subject", "")),',
        'subject="",',
        (f"{_DECISIONS}::test_a_decision_rebuilds_the_candidates_the_rule_was_given", _REPLAY),
        "a goal is rebuilt with what counts toward it: its kind and subject",
    ),
    Mutant(
        "decision-drops-the-reasons-fields",
        "choice",
        "decisions.py",
        "json.dumps(choice.fields, sort_keys=True),",
        '"{}",',
        (f"{_DECISIONS}::test_a_decision_holds_its_reason_and_the_seed_of_its_lot", _REPLAY),
        "a decision holds the reason as the run's first journal line says it, with its fields",
    ),
    Mutant(
        "decision-forgets-the-size",
        "choice",
        "decisions.py",
        "size=proposal.size,",
        'size="small",',
        (f"{_DECISIONS}::test_a_decision_rebuilds_the_candidates_the_rule_was_given",),
        "a decision holds every proposal as the rule was given it",
    ),
    Mutant(
        "decision-made-when-the-run-opened",
        "choice",
        "decisions.py",
        "                    project,\n                    choice.at_ms,\n",
        "                    project,\n                    run.started_ms,\n",
        (f"{_DECISIONS}::test_a_decision_rebuilds_the_candidates_the_rule_was_given", _REPLAY),
        "a decision holds the moment of the choice, the now the rule read",
    ),
    Mutant(
        "record-without-older-runs",
        "choice",
        "decisions.py",
        "for _ in range(self.counts.get(name, 0) - self.newest.count(name))",
        "for _ in range(0)",
        (_HOLDS, _REPLAY),
        "a kind of work's runs beyond the window are counted: the rule reads all its runs",
    ),
    Mutant(
        "record-window-too-short",
        "choice",
        "decisions.py",
        "max(2 * record.MASTERED_SPAN, 2 * record.PROGRESS_SPAN, record.CELL_REST_AFTER)",
        "max(record.MASTERED_SPAN, 2 * record.PROGRESS_SPAN, record.CELL_REST_AFTER)",
        (_HOLDS, _REPLAY),
        "a decision keeps in order as many of the newest runs as the rule reads in order",
    ),
    Mutant(
        "record-forgets-the-last-end",
        "choice",
        "decisions.py",
        "last_ms=cell.ended_ms[0] if cell is not None and cell.ended_ms else 0,",
        "last_ms=0,",
        (_HOLDS, _REPLAY),
        "a decision holds when each kind of work's newest run ended: the waits, a due skill",
    ),
    Mutant(
        "decision-forgets-the-lot",
        "choice",
        "decisions.py",
        'lot = bool(run.data.get("explored"))',
        "lot = False",
        (f"{_DECISIONS}::test_a_run_the_pass_draws_by_lot_is_logged_as_drawn", _REPLAY),
        "a decision says it was drawn by lot as its run is marked explored",
    ),
    Mutant(
        "replay-without-the-goals",
        "choice",
        "decisions.py",
        "goals=decision.open_goals(),",
        "goals=(),",
        (f"{_DECISIONS}::{_CURRENT}", _REPLAY),
        "Folio's rule is replayed with the open goals it read",
    ),
    Mutant(
        "replay-at-another-moment",
        "choice",
        "decisions.py",
        "now=decision.at_ms,",
        "now=0,",
        (f"{_DECISIONS}::{_CURRENT}", _REPLAY),
        "Folio's rule is replayed at the moment of the choice",
    ),
    Mutant(
        "replay-never-draws",
        "choice",
        "decisions.py",
        "seed=decision.seed,",
        "seed=None,",
        (f"{_DECISIONS}::{_CURRENT}", _REPLAY),
        "given the seed, Folio's rule replayed draws the logged lot again",
    ),
    Mutant(
        "damaged-counts-below-the-window",
        "choice",
        "decisions.py",
        "name: max(int(counts.get(name, 0)), newest.count(name))",
        "name: int(counts.get(name, 0))",
        (f"{_DECISIONS}::test_reading_an_empty_or_damaged_log",),
        "a damaged count never holds fewer runs than the stored window",
    ),
    Mutant(
        "keep-fewer-than-the-record-reads",
        "choice",
        "decisions.py",
        "KEEP: Final[int] = 500",
        "KEEP: Final[int] = 300",
        (f"{_DECISIONS}::test_the_bound_folio_keeps_is_more_than_the_record_reads",),
        "the log keeps more decisions per project than the record reads runs",
    ),
    Mutant(
        "log-keeps-499",
        "choice",
        "decisions.py",
        "KEEP: Final[int] = 500",
        "KEEP: Final[int] = 499",
        (f"{_DECISIONS}::test_the_log_keeps_the_newest_500_decisions_of_a_project",),
        "a choice drops its project's oldest beyond the newest 500",
    ),
    Mutant(
        "log-keeps-1000",
        "choice",
        "decisions.py",
        "KEEP: Final[int] = 500",
        "KEEP: Final[int] = 1000",
        (f"{_DECISIONS}::test_the_log_keeps_the_newest_500_decisions_of_a_project",),
        "a choice drops its project's oldest beyond the newest 500",
    ),
    Mutant(
        "settled-only-in-an-active-pass",
        "choice",
        "loop.py",
        "        self.decisions.settle()\n"
        "        for project in self.store.projects(include_gone=True):\n"
        '            if project.gone or project.choice == "off":\n'
        "                changed = self._give_up(project, stamp) or changed\n"
        "            elif project.enabled and not project.blocked:\n",
        "        for project in self.store.projects(include_gone=True):\n"
        '            if project.gone or project.choice == "off":\n'
        "                changed = self._give_up(project, stamp) or changed\n"
        "            elif project.enabled and not project.blocked:\n"
        "                self.decisions.settle()\n",
        (
            f"{_DECISIONS}::"
            "test_a_pass_settles_every_waiting_decision_whatever_became_of_its_project",
        ),
        "once the run has ended, the pass attaches how, whatever became of its project",
    ),
    Mutant(
        "record-call-removed",
        "choice",
        "loop.py",
        "        self.decisions.record(chosen, run)\n",
        "",
        (
            f"{_DECISIONS}::"
            "test_the_pass_writes_down_the_run_it_starts_before_a_coding_agent_is_asked",
        ),
        "every run Folio starts by itself is written into its decision log",
    ),
    Mutant(
        "lot-unweighted",
        "choice",
        "decisions.py",
        "return max(1, len(decision.offered)) if decision.lot else 1",
        "return 1",
        (f"{_DECISIONS}::test_the_lot_counts_each_run_for_the_proposals_it_was_drawn_among",),
        "a run drawn by lot among k counts k times, so the lot's counts are a fair sample",
    ),
    Mutant(
        "too-few-counts-agreeing",
        "choice",
        "decisions.py",
        '"too_few": self.runs < KNOWN_FROM,',
        '"too_few": self.agree < KNOWN_FROM,',
        (f"{_DECISIONS}::test_a_replay_says_too_few_until_enough_runs_it_agrees_with_have_ended",),
        "below 10 known ends a replay says it has too few to go by",
    ),
    Mutant(
        "too-few-counts-weighted",
        "choice",
        "decisions.py",
        '"too_few": self.runs < KNOWN_FROM,',
        '"too_few": sum(self.ended.values()) < KNOWN_FROM,',
        (f"{_DECISIONS}::test_the_lot_counts_each_run_for_the_proposals_it_was_drawn_among",),
        "below 10 runs of known end a replay says it has too few, however they are weighted",
    ),
    Mutant(
        "enough-from-9-runs",
        "choice",
        "decisions.py",
        "KNOWN_FROM: Final[int] = 10",
        "KNOWN_FROM: Final[int] = 9",
        (f"{_DECISIONS}::test_a_replay_has_too_few_to_go_by_below_ten_runs_of_known_end",),
        "below 10 runs of known end a replay says it has too few to go by",
    ),
    Mutant(
        "too-few-at-10-runs",
        "choice",
        "decisions.py",
        "KNOWN_FROM: Final[int] = 10",
        "KNOWN_FROM: Final[int] = 11",
        (f"{_DECISIONS}::test_a_replay_has_too_few_to_go_by_below_ten_runs_of_known_end",),
        "below 10 runs of known end a replay says it has too few to go by",
    ),
    Mutant(
        "decision-holds-a-title",
        "choice",
        "decisions.py",
        "kind=proposal.kind,",
        "kind=proposal.title,",
        (f"{_DECISIONS}::test_no_private_text_is_stored",),
        "the log holds ids, kinds of work, counts and times, never a title, prompt or note",
    ),
    Mutant(
        "decision-holds-a-goals-baseline",
        "choice",
        "decisions.py",
        '"unit": goal.unit,',
        '"unit": goal.unit, "baseline": goal.baseline,',
        (f"{_DECISIONS}::test_no_private_text_is_stored",),
        "the log holds ids, kinds of work, counts and times, never a title, prompt or note",
    ),
    Mutant(
        "lot-judged-with-its-seed",
        "choice",
        "decisions.py",
        "if rule(replace(decision, seedless=True)) != decision.proposal:",
        "if rule(decision) != decision.proposal:",
        (f"{_DECISIONS}::{_REDRAW}",),
        "a replay judges the choice a rule makes without a lot: the seed is withheld",
    ),
    Mutant(
        "seed-never-withheld",
        "choice",
        "decisions.py",
        "return None if self.seedless else self.seeded",
        "return self.seeded",
        (f"{_DECISIONS}::{_REDRAW}",),
        "a decision handed over without its seed gives a rule no seed to draw the logged lot",
    ),
    Mutant(
        "same-counted-without-the-seed",
        "choice",
        "decisions.py",
        "        if rule(decision) == decision.proposal:\n            part.same += 1\n",
        "        if rule(replace(decision, seedless=True)) == decision.proposal:\n"
        "            part.same += 1\n",
        (f"{_DECISIONS}::{_REDRAW}",),
        "whether a rule reproduces each decision is counted with the seed it drew with",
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


def shard(mutants: Sequence[Mutant], index: int, count: int) -> list[Mutant]:
    """Part ``index`` of ``count`` (from 1): every ``count``-th mutant in the order of their
    names. Each mutant is in exactly one part, parts differ by one mutant at most, and the
    split follows the names alone, not the order of :data:`MUTANTS`."""
    return sorted(mutants, key=lambda mutant: mutant.name)[index - 1 :: count]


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


def _shard_arg(text: str) -> tuple[int, int]:
    found = re.fullmatch(r"([0-9]+)/([0-9]+)", text)
    if not found or not 1 <= int(found[1]) <= int(found[2]):
        raise argparse.ArgumentTypeError(f"{text!r} is not I/N with 1 <= I <= N")
    return int(found[1]), int(found[2])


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
    parser.add_argument(
        "--shard", type=_shard_arg, metavar="I/N", help="Only part I of N, split by name."
    )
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
    if args.shard:
        part = shard(chosen, *args.shard)
        print(f"shard {args.shard[0]}/{args.shard[1]}: {len(part)} of {len(chosen)} mutants")
        if not part:
            print("an empty shard proves nothing: run fewer shards")
            return 1
        chosen = part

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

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
    "tests/unit/folio/test_folio_worth.py",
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
#: The weekly question about worth, on an injected clock (#2363).
_WORTH = "tests/unit/folio/test_folio_worth.py"
#: What a question about a run carries, over three cells none the default (#2363).
_RUN_FACTS = (
    f"{_WORTH}::test_a_question_about_a_run_carries_its_title_and_kind_and_counts_under_its_cell"
)
#: What a question about a goal carries, every kind ended either way (#2363).
_GOAL_FACTS = f"{_WORTH}::test_a_question_about_a_goal_carries_what_the_goal_was_and_when_it_ended"
#: A goal still open or ended short of its target is never asked about (#2363).
_SHORT_OF_TARGET = (
    f"{_WORTH}::test_a_goal_still_open_or_ended_short_of_its_target_is_never_asked_about"
)
#: Folio's pass, let in the moment "Stop asking" ended the question, asks nothing (#2363).
_LET_IN = f"{_WORTH}::test_a_pass_that_comes_in_once_stop_asking_ended_the_question_asks_nothing"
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
    #: ``choice``, ``record``, ``goals``, ``lessons``, ``judge``, ``map`` (the capability map)
    #: or ``worth`` (the weekly question about worth).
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
        "        lessons=store.recall(project.key, goal_of(proposal)),\n",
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
    # ------------------------------------------------------------ worth (#2363)
    Mutant(
        "worth-twice-a-week",
        "worth",
        "worth.py",
        "(now - WEEK_MS,),",
        "(now - OPEN_MS,),",
        (
            f"{_SCENARIOS}::test_the_question_about_worth_comes_at_most_once_a_week",
            f"{_WORTH}::test_never_more_than_one_question_in_seven_days",
        ),
        "never more than one question about worth in seven days",
    ),
    Mutant(
        "worth-never-disappears",
        "worth",
        "worth.py",
        "    changed = _close_open(store, now, only_due=True)\n",
        "    changed = False\n",
        (
            f"{_SCENARIOS}::test_the_question_about_worth_comes_at_most_once_a_week",
            f"{_WORTH}::test_an_unanswered_question_disappears_and_is_not_counted",
        ),
        "an unanswered question disappears after three days",
    ),
    Mutant(
        "worth-unanswered-is-no",
        "worth",
        "worth.py",
        'for asked in questions(store, project, states=("answered",)):\n        worth, not_worth =',
        'for asked in questions(store, project, states=("answered", "unanswered")):\n'
        "        worth, not_worth =",
        (
            f"{_SCENARIOS}::test_only_what_the_person_answered_is_counted",
            f"{_WORTH}::test_an_unanswered_question_disappears_and_is_not_counted",
        ),
        'a question left unanswered is no answer, not "not worth it"',
    ),
    Mutant(
        "worth-rest-after-one",
        "worth",
        "worth.py",
        'if len(last) < REST_AFTER or any(q.answer != "not_worth" for q in last):',
        'if any(q.answer != "not_worth" for q in last[:1]):',
        (
            f"{_SCENARIOS}::test_not_worth_it_twice_in_a_row_rests_the_kind_of_goal",
            f"{_WORTH}::test_two_not_worth_in_a_row_rest_the_kind_of_goal",
        ),
        '"not worth it" twice in a row rests a kind of goal, once does not',
    ),
    Mutant(
        "worth-rest-ignored",
        "worth",
        "goals.py",
        "wanted = [goal for goal in wanted if goal.kind not in rested]",
        "wanted = list(wanted)",
        (
            f"{_SCENARIOS}::test_not_worth_it_twice_in_a_row_rests_the_kind_of_goal",
            f"{_WORTH}::test_two_not_worth_in_a_row_rest_the_kind_of_goal",
        ),
        "no goal of a resting kind opens in its project",
    ),
    Mutant(
        "worth-asks-the-known",
        "worth",
        "worth.py",
        "return (worth + not_worth, abs(worth - not_worth),",
        "return (-(worth + not_worth), abs(worth - not_worth),",
        (
            f"{_SCENARIOS}::test_the_question_goes_where_the_answer_teaches_most",
            f"{_WORTH}::test_the_topic_with_the_fewest_answers_comes_first_then_the_most_even",
        ),
        "the question goes to the topic with the fewest answers",
    ),
    Mutant(
        "worth-asks-the-settled",
        "worth",
        "worth.py",
        "return (worth + not_worth, abs(worth - not_worth),",
        "return (worth + not_worth, -abs(worth - not_worth),",
        (
            f"{_SCENARIOS}::test_the_question_goes_where_the_answer_teaches_most",
            f"{_WORTH}::test_the_topic_with_the_fewest_answers_comes_first_then_the_most_even",
        ),
        "among the topics with the fewest answers, the most evenly split comes first",
    ),
    Mutant(
        "worth-asked-during-review",
        "worth",
        "worth.py",
        "if not asking(store) or _waiting_review(store, looked_after) or not due(store, now):",
        "if not asking(store) or not due(store, now):",
        (f"{_WORTH}::test_no_question_while_a_run_waits_for_the_persons_review",),
        "no question while a run waits for the person's review",
    ),
    Mutant(
        "worth-switch-ignored",
        "worth",
        "worth.py",
        'return store.meta(META_ASKING, "1") != "0"',
        "return True",
        (f"{_WORTH}::test_the_switch_turns_the_question_off_and_changes_nothing_else",),
        "with the switch off nothing is asked",
    ),
    Mutant(
        "worth-asked-after-stop",
        "worth",
        "worth.py",
        "        if not asking(store):\n            return None\n",
        "",
        (
            f"{_WORTH}::test_stop_asking_while_the_pass_reads_the_period_asks_nothing",
            f"{_WORTH}::test_stop_asking_pressed_while_folio_s_pass_asks",
            f"{_WORTH}::test_stop_asking_pressed_as_the_pass_writes_the_question_ends_it",
        ),
        "with the switch off nothing is asked, also when it is pressed while a pass asks",
    ),
    Mutant(
        "worth-switch-read-outside-the-lock",
        "worth",
        "worth.py",
        "    with lock:\n        if not asking(store):\n            return None\n",
        "    if not asking(store):\n        return None\n    with lock:\n",
        (f"{_WORTH}::test_stop_asking_pressed_as_the_pass_writes_the_question_ends_it",),
        "a question written as the switch goes off is ended by it, never left open",
    ),
    Mutant(
        "worth-run-kind-forgotten",
        "worth",
        "worth.py",
        '{"title": proposal.title, "kind": proposal.kind}',
        '{"title": proposal.title, "kind": "fix"}',
        (_RUN_FACTS,),
        "a question about a run names its kind of work",
    ),
    Mutant(
        "worth-answered-late",
        "worth",
        "worth.py",
        'if asked.state != "open" or asked.until_ms <= now:',
        'if asked.state != "open":',
        (f"{_WORTH}::test_an_unanswered_question_disappears_and_is_not_counted",),
        "a question whose time is up cannot be answered",
    ),
    Mutant(
        "worth-review-elsewhere",
        "worth",
        "worth.py",
        'return any(store.runs(project=key, states=("review",), limit=1) for key in projects)',
        'return bool(store.runs(states=("review",), limit=1))',
        (
            f"{_WORTH}::test_a_review_in_a_project_folio_no_longer_looks_after_holds_nothing_back",
            f"{_WORTH}::test_folio_asks_while_a_project_it_left_holds_a_run_in_review",
        ),
        "only a review in a project Folio looks after keeps the question back",
    ),
    Mutant(
        "worth-counts-other-project",
        "worth",
        "worth.py",
        "    counted = tally(store, project)\n",
        "    counted = tally(store)\n",
        (f"{_WORTH}::test_the_counts_of_a_project_hold_only_its_own_answers",),
        "the counts of a project hold only its own answers",
    ),
    Mutant(
        "worth-too-few-boundary",
        "worth",
        "worth.py",
        '"too_few": answered < ANSWERS_NEEDED,',
        '"too_few": answered <= ANSWERS_NEEDED,',
        (f"{_WORTH}::test_three_answers_are_enough_to_say_two_are_too_few",),
        "fewer than three answers are too few to say, three are enough",
    ),
    Mutant(
        "worth-level-rest-superseded",
        "worth",
        "goals.py",
        "still_open, replaced = still_open + replaced, []",
        "still_open, replaced = still_open, replaced",
        (f"{_WORTH}::test_a_resting_level_kind_keeps_at_most_two_goals_open",),
        "while the level kind rests, the level goal stays open and counts toward the two",
    ),
    Mutant(
        "worth-level-rest-opens-level",
        "worth",
        "goals.py",
        "wanted = [goal for goal in wanted if goal.kind not in rested]",
        'wanted = [goal for goal in wanted if goal.kind not in rested or goal.kind == "level"]',
        (f"{_WORTH}::test_while_the_level_kind_rests_no_level_goal_opens",),
        "while the level kind rests, no level goal opens",
    ),
    Mutant(
        "worth-pass-skips-blocked",
        "worth",
        "loop.py",
        "        looked_after = worth.looked_after(self.store.projects())\n",
        "        looked_after = [\n"
        "            p for p in worth.looked_after(self.store.projects()) if not p.blocked\n"
        "        ]\n",
        (f"{_WORTH}::test_a_blocked_project_holds_the_question_back_in_the_pass_and_on_the_page",),
        "Folio's pass and the page hold the question back for the same projects",
    ),
    Mutant(
        "worth-blocked-not-looked-after",
        "worth",
        "worth.py",
        "    return [project for project in projects if project.enabled]\n",
        "    return [project for project in projects if project.enabled and not project.blocked]\n",
        (
            f"{_WORTH}::test_a_blocked_project_holds_the_question_back_in_the_pass_and_on_the_page",
            f"{_WORTH}::test_get_api_folio_holds_the_question_back_for_the_projects_it_shows",
        ),
        "a blocked project keeps its tab, and its review holds the question back",
    ),
    Mutant(
        "worth-page-every-project",
        "worth",
        "loop.py",
        '"worth": self._worth_json(stamp, projects),',
        '"worth": worth.page(store, stamp, {p.key for p in projects}),',
        (
            f"{_WORTH}::test_get_api_folio_holds_the_question_back_for_the_projects_it_shows",
            f"{_WORTH}::test_folio_asks_while_a_project_it_left_holds_a_run_in_review",
        ),
        "a review in a project the page does not show hides nothing on the page",
    ),
    Mutant(
        "worth-answer-every-project",
        "worth",
        "loop.py",
        "        looked_after = {p.key for p in worth.looked_after(projects)}\n",
        "        looked_after = {p.key for p in projects}\n",
        (
            f"{_WORTH}::test_get_api_folio_holds_the_question_back_for_the_projects_it_shows",
            f"{_WORTH}::test_folio_asks_while_a_project_it_left_holds_a_run_in_review",
        ),
        "the page holds the question back for the same projects on GET and after a POST",
    ),
    Mutant(
        "worth-rank-other-project",
        "worth",
        "worth.py",
        "    worth, not_worth = counted.get((candidate.project, candidate.topic), (0, 0))\n",
        "    worth, not_worth = next(\n"
        "        (v for (_p, t), v in counted.items() if t == candidate.topic), (0, 0)\n"
        "    )\n",
        (
            f"{_WORTH}::test_answers_count_for_a_topic_in_its_own_project_only",
            f"{_WORTH}::test_the_pass_chooses_by_the_answers_of_each_candidate_s_own_project",
        ),
        "a topic's answers are counted in its own project",
    ),
    Mutant(
        "worth-note-limit-short",
        "worth",
        "worth.py",
        "if len(note) > NOTE_CHARS:",
        "if len(note) >= NOTE_CHARS:",
        (
            f"{_WORTH}::test_a_sentence_of_exactly_the_longest_length_is_kept",
            f"{_WORTH}::test_the_route_keeps_a_sentence_of_the_longest_length",
        ),
        "a sentence of up to 1,000 characters is kept",
    ),
    Mutant(
        "worth-shown-after-its-time",
        "worth",
        "worth.py",
        "if asked.until_ms > now and asked.project in projects:",
        "if asked.project in projects:",
        (f"{_WORTH}::test_an_unanswered_question_disappears_and_is_not_counted",),
        "the question disappears after three days, on the page at once",
    ),
    Mutant(
        "worth-ends-at-the-next-pass",
        "worth",
        "worth.py",
        "_close_open(store, now, only_due=True)",
        "_close_open(store, now, only_due=False)",
        (f"{_WORTH}::test_an_open_question_stays_through_every_pass_for_three_days",),
        "the question disappears 3 days after it was asked, not at Folio's next pass",
    ),
    Mutant(
        "worth-open-two-days",
        "worth",
        "worth.py",
        "OPEN_MS: Final[int] = 3 * _DAY_MS",
        "OPEN_MS: Final[int] = 2 * _DAY_MS",
        (f"{_WORTH}::test_an_open_question_stays_through_every_pass_for_three_days",),
        "the question disappears 3 days after it was asked",
    ),
    Mutant(
        "worth-open-six-days",
        "worth",
        "worth.py",
        "OPEN_MS: Final[int] = 3 * _DAY_MS",
        "OPEN_MS: Final[int] = 6 * _DAY_MS",
        (f"{_WORTH}::test_an_open_question_stays_through_every_pass_for_three_days",),
        "the question disappears 3 days after it was asked",
    ),
    Mutant(
        "worth-period-ten-days",
        "worth",
        "worth.py",
        "PERIOD_MS: Final[int] = 14 * _DAY_MS",
        "PERIOD_MS: Final[int] = 10 * _DAY_MS",
        (
            f"{_WORTH}::test_what_finished_in_the_last_fourteen_days_can_be_asked_about"
            "_and_nothing_older",
        ),
        "a goal met and a run merged in the last 14 days can be asked about",
    ),
    Mutant(
        "worth-period-three-weeks",
        "worth",
        "worth.py",
        "PERIOD_MS: Final[int] = 14 * _DAY_MS",
        "PERIOD_MS: Final[int] = 21 * _DAY_MS",
        (
            f"{_WORTH}::test_what_finished_in_the_last_fourteen_days_can_be_asked_about"
            "_and_nothing_older",
        ),
        "nothing older than 14 days is asked about",
    ),
    Mutant(
        "worth-note-limit-500",
        "worth",
        "worth.py",
        "NOTE_CHARS: Final[int] = 1_000",
        "NOTE_CHARS: Final[int] = 500",
        (
            f"{_WORTH}::test_the_longest_sentence_is_a_thousand_characters",
            f"{_WORTH}::test_the_page_and_the_route_take_the_same_thousand_characters",
        ),
        "a sentence of up to 1,000 characters is kept",
    ),
    Mutant(
        "worth-split-leans-one-way",
        "worth",
        "worth.py",
        "return (worth + not_worth, abs(worth - not_worth),",
        "return (worth + not_worth, worth - not_worth,",
        (f"{_WORTH}::test_an_even_split_comes_before_a_lopsided_one_whichever_way_it_leans",),
        "among the topics with the fewest answers, the most evenly split comes first",
    ),
    Mutant(
        "worth-any-rest-keeps-the-level-goal",
        "worth",
        "goals.py",
        'if "level" in rested:',
        "if rested:",
        (f"{_WORTH}::test_a_resting_kind_other_than_level_still_lets_the_level_goal_be_replaced",),
        "only while the level kind rests is a level goal kept when the project falls a level",
    ),
    Mutant(
        "worth-record-every-project",
        "worth",
        "loop.py",
        '"worth": worth.counts(self.store, project.key, stamp),',
        '"worth": worth.counts(self.store, "", stamp),',
        (f"{_WORTH}::test_each_project_s_record_on_the_page_holds_only_its_own_answers",),
        "each project's record holds the answers about its own work",
    ),
    Mutant(
        "worth-pass-reads-every-run",
        "worth",
        "worth.py",
        "*facts(project.key, since), now)",
        "*facts(project.key, 0), now)",
        (f"{_WORTH}::test_a_pass_reads_what_finished_in_the_period_never_the_whole_history",),
        "Folio's pass reads only what finished in the period, never the whole history",
    ),
    Mutant(
        "worth-pass-reads-every-goal",
        "worth",
        "worth.py",
        "limit=GOALS_READ, settled_after=since)",
        "limit=GOALS_READ)",
        (f"{_WORTH}::test_a_pass_reads_what_finished_in_the_period_never_the_whole_history",),
        "Folio's pass reads only what finished in the period, never the whole history",
    ),
    Mutant(
        "worth-reader-ignores-the-period",
        "worth",
        "loop.py",
        "updated_after=since_ms,",
        "updated_after=None,",
        (f"{_WORTH}::test_a_pass_reads_what_finished_in_the_period_never_the_whole_history",),
        "Folio's pass reads only what finished in the period, never the whole history",
    ),
    Mutant(
        "worth-runs-read-without-index",
        "worth",
        "store.py",
        "CREATE INDEX IF NOT EXISTS runs_project ON runs(project, state, updated_ms);\n",
        "",
        (f"{_WORTH}::test_a_pass_reads_what_finished_in_the_period_never_the_whole_history",),
        "Folio's pass reads only what finished in the period, never the whole history",
    ),
    Mutant(
        "worth-goals-read-without-index",
        "worth",
        "store.py",
        "CREATE INDEX IF NOT EXISTS goals_settled ON goals(project, state, settled_ms);\n",
        "",
        (
            f"{_WORTH}::test_a_pass_reads_what_finished_in_the_period_never_the_whole_history",
            f"{_WORTH}::test_a_folio_db_from_before_the_question_gets_the_indexes_its_pass"
            "_reads_through",
        ),
        "Folio's pass reads only what finished in the period, never the whole history",
    ),
    Mutant(
        "worth-pass-reads-a-week",
        "worth",
        "worth.py",
        "    since = now - PERIOD_MS\n    found = [",
        "    since = now - WEEK_MS\n    found = [",
        (f"{_WORTH}::test_folio_s_pass_asks_about_a_run_merged_up_to_fourteen_days_ago",),
        "Folio's own pass asks about a run merged in the last 14 days",
    ),
    Mutant(
        "worth-reader-starts-a-day-late",
        "worth",
        "loop.py",
        "updated_after=since_ms,",
        "updated_after=since_ms + 86_400_000,",
        (f"{_WORTH}::test_folio_s_pass_asks_about_a_run_merged_up_to_fourteen_days_ago",),
        "Folio's own pass asks about a run merged in the last 14 days",
    ),
    Mutant(
        "worth-week-eight-days",
        "worth",
        "worth.py",
        "WEEK_MS: Final[int] = 7 * _DAY_MS",
        "WEEK_MS: Final[int] = 8 * _DAY_MS",
        (f"{_WORTH}::test_the_next_question_waits_the_whole_week",),
        "the next question comes 7 days after the last one was asked",
    ),
    Mutant(
        "worth-week-six-days",
        "worth",
        "worth.py",
        "WEEK_MS: Final[int] = 7 * _DAY_MS",
        "WEEK_MS: Final[int] = 6 * _DAY_MS",
        (
            f"{_SCENARIOS}::test_the_question_about_worth_comes_at_most_once_a_week",
            f"{_WORTH}::test_the_next_question_waits_the_whole_week",
        ),
        "never more than one question about worth in 7 days",
    ),
    Mutant(
        "worth-record-keeps-an-ended-rest",
        "worth",
        "loop.py",
        '"worth": worth.counts(self.store, project.key, stamp),',
        '"worth": worth.counts(self.store, project.key, 0),',
        (f"{_WORTH}::test_the_record_on_the_page_says_when_a_rest_ends_and_0_once_it_has",),
        "the record says 0 for the rest of a kind of goal once it has ended",
    ),
    Mutant(
        "worth-rest-a-day-short",
        "worth",
        "worth.py",
        "REST_MS: Final[int] = 28 * _DAY_MS",
        "REST_MS: Final[int] = 27 * _DAY_MS",
        (f"{_WORTH}::test_the_record_on_the_page_says_when_a_rest_ends_and_0_once_it_has",),
        "two not worth it in a row rest that kind in its project for 28 days",
    ),
    Mutant(
        "worth-goal-asked-by-its-opening",
        "worth",
        "worth.py",
        "facts, goal.settled_ms)",
        "facts, goal.opened_ms)",
        (
            f"{_WORTH}::test_a_question_about_a_goal_carries_what_the_goal_was_and_when_it_ended",
            f"{_WORTH}::test_of_two_goals_the_one_that_ended_last_is_asked_about_not_the_one"
            "_opened_last",
        ),
        "a goal finished when it ended, and the newest piece of work is asked about first",
    ),
    Mutant(
        "worth-goal-end-forgotten",
        "worth",
        "worth.py",
        '"state": goal.state,',
        '"state": "met",',
        (f"{_WORTH}::test_a_question_about_a_goal_carries_what_the_goal_was_and_when_it_ended",),
        "a question about a goal says how the goal ended",
    ),
    Mutant(
        "worth-goal-level-forgotten",
        "worth",
        "worth.py",
        '"subject": goal.subject,',
        '"subject": "",',
        (f"{_WORTH}::test_a_question_about_a_goal_carries_what_the_goal_was_and_when_it_ended",),
        "a question about a goal names the level it was for",
    ),
    Mutant(
        "worth-page-finished-when-asked",
        "worth",
        "worth.py",
        '"finished_ms": asked.finished_ms,',
        '"finished_ms": asked.asked_ms,',
        (
            f"{_WORTH}::test_a_question_about_a_goal_carries_what_the_goal_was_and_when_it_ended",
            f"{_WORTH}::test_the_page_says_when_the_work_was_merged_and_when_it_was_asked",
        ),
        "the page says when the piece of work finished, not when it was asked about",
    ),
    Mutant(
        "worth-cell-at-level-one",
        "worth",
        "worth.py",
        'f"cell:{proposal.source}/{proposal.kind}/{proposal.level}"',
        'f"cell:{proposal.source}/{proposal.kind}/1"',
        (_RUN_FACTS,),
        "a run's answers are counted under its cell, its level included",
    ),
    Mutant(
        "worth-counted-at-level-one",
        "worth",
        "worth.py",
        '"level": int(level) if level.isdigit() else 0,',
        '"level": 1,',
        (_RUN_FACTS,),
        "a run's answers are counted under its cell, its level included",
    ),
    Mutant(
        "worth-question-rewritable",
        "worth",
        "worth.py",
        "CREATE TRIGGER IF NOT EXISTS worth_keeps_its_question\n"
        "BEFORE UPDATE OF id, project, about, ref, topic, facts, finished_ms, asked_ms,"
        " until_ms ON worth\n"
        "BEGIN SELECT RAISE(ABORT, 'a question keeps what it asked'); END;\n",
        "",
        (f"{_WORTH}::test_folio_db_refuses_to_rewrite_what_an_open_question_asked",),
        "folio.db refuses an update of what a question asked",
    ),
    Mutant(
        "worth-question-facts-rewritable",
        "worth",
        "worth.py",
        "BEFORE UPDATE OF id, project, about, ref, topic, facts, finished_ms, asked_ms,"
        " until_ms ON worth",
        "BEFORE UPDATE OF id, project, about, ref, topic ON worth",
        (f"{_WORTH}::test_folio_db_refuses_to_rewrite_what_an_open_question_asked",),
        "folio.db refuses an update of what a question asked, each thing it asked",
    ),
    Mutant(
        "worth-unanswered-reopened",
        "worth",
        "worth.py",
        "BEFORE UPDATE ON worth WHEN OLD.state <> 'open'",
        "BEFORE UPDATE ON worth WHEN OLD.state = 'answered'",
        (f"{_WORTH}::test_folio_db_refuses_to_rewrite_what_an_open_question_asked",),
        "folio.db refuses an update of a question that ended, answered or not",
    ),
    Mutant(
        "worth-page-clock-stopped",
        "worth",
        "loop.py",
        "return worth.page(self.store, stamp, looked_after)",
        "return worth.page(self.store, 0, looked_after)",
        (f"{_WORTH}::test_the_page_stops_showing_the_question_at_its_moment_before_any_pass",),
        "from the question's moment the page no longer shows it, even before Folio's pass",
    ),
    Mutant(
        "worth-answer-tells-nobody",
        "worth",
        "loop.py",
        "            worth.answer(self.store, question, said, note, stamp)\n"
        "            return self._worth_json(stamp, self.store.projects())\n\n"
        "        shown = await asyncio.to_thread(write)\n"
        "        self.changed()\n",
        "            worth.answer(self.store, question, said, note, stamp)\n"
        "            return self._worth_json(stamp, self.store.projects())\n\n"
        "        shown = await asyncio.to_thread(write)\n",
        (f"{_WORTH}::test_an_answer_and_the_switch_each_tell_the_window",),
        "an answer tells the window that Folio changed",
    ),
    Mutant(
        "worth-switch-tells-nobody",
        "worth",
        "loop.py",
        "            worth.set_asking(self.store, on, stamp)\n"
        "            return self._worth_json(stamp, self.store.projects())\n\n"
        "        shown = await asyncio.to_thread(write)\n"
        "        self.changed()\n",
        "            worth.set_asking(self.store, on, stamp)\n"
        "            return self._worth_json(stamp, self.store.projects())\n\n"
        "        shown = await asyncio.to_thread(write)\n",
        (f"{_WORTH}::test_an_answer_and_the_switch_each_tell_the_window",),
        "the switch tells the window that Folio changed",
    ),
    Mutant(
        "worth-held-back-by-a-build",
        "worth",
        "worth.py",
        'states=("review",), limit=1) for key in projects)',
        'states=("review", "building"), limit=1) for key in projects)',
        (f"{_WORTH}::test_a_run_still_being_built_holds_nothing_back",),
        "only a run that waits for the person's review holds the question back",
    ),
    Mutant(
        "worth-lost-answer-taken",
        "worth",
        "worth.py",
        "    if not done.rowcount:\n",
        "    if False:\n",
        (f"{_WORTH}::test_an_answer_the_file_did_not_take_is_refused",),
        "an answer to a question that ended meanwhile is refused, never reported as taken",
    ),
    Mutant(
        "worth-cell-rests",
        "worth",
        "worth.py",
        '        if asked.about == "goal":\n',
        "        if True:\n",
        (f"{_WORTH}::test_not_worth_it_twice_on_a_kind_of_work_rests_no_kind_of_goal",),
        "only a kind of goal rests; answers about a kind of work rest nothing",
    ),
    Mutant(
        "worth-orphan-run-asked",
        "worth",
        "worth.py",
        'if run.state != "merged" or run.updated_ms <= since or proposal is None:',
        'if run.state != "merged" or run.updated_ms <= since:',
        (f"{_WORTH}::test_what_can_be_asked_about",),
        "a merged run whose proposal is gone is not asked about",
    ),
    Mutant(
        "worth-questions-oldest-first",
        "worth",
        "worth.py",
        "ORDER BY asked_ms DESC, id DESC",
        "ORDER BY asked_ms ASC, id DESC",
        (f"{_WORTH}::test_never_more_than_one_question_in_seven_days",),
        "the questions asked are listed newest first",
    ),
    # The pass's last look at the switch and its question, the switch and its end: each
    # one locked section, so the other thread lands before or after it, never inside.
    Mutant(
        "worth-last-look-and-write-split",
        "worth",
        "worth.py",
        "            return None\n        conn.execute(\n",
        "            return None\n    with lock:\n        conn.execute(\n",
        (f"{_WORTH}::test_stop_asking_pressed_as_the_pass_writes_the_question_ends_it",),
        "the pass reads the switch again as it writes the question, in one locked section",
    ),
    Mutant(
        "worth-write-outside-the-lock",
        "worth",
        "worth.py",
        "            return None\n        conn.execute(\n",
        "            return None\n    if True:\n        conn.execute(\n",
        (f"{_WORTH}::test_stop_asking_pressed_as_the_pass_writes_the_question_ends_it",),
        "the pass reads the switch again as it writes the question, in one locked section",
    ),
    Mutant(
        "worth-switch-written-after-the-close",
        "worth",
        "worth.py",
        "    with lock:\n"
        '        store.set_meta(META_ASKING, "1" if on else "0")\n'
        "        if on:\n"
        "            return False\n"
        "        return _close_open(store, now, only_due=False)\n",
        "    closed = False\n"
        "    if not on:\n"
        "        with lock:\n"
        "            closed = _close_open(store, now, only_due=False)\n"
        "    with lock:\n"
        '        store.set_meta(META_ASKING, "1" if on else "0")\n'
        "    return closed\n",
        (_LET_IN,),
        "off, an open question ends and nothing is asked, also while Folio's pass chooses one",
    ),
    Mutant(
        "worth-switch-written-after-the-close-unlocked",
        "worth",
        "worth.py",
        "    with lock:\n"
        '        store.set_meta(META_ASKING, "1" if on else "0")\n'
        "        if on:\n"
        "            return False\n"
        "        return _close_open(store, now, only_due=False)\n",
        "    closed = False if on else _close_open(store, now, only_due=False)\n"
        '    store.set_meta(META_ASKING, "1" if on else "0")\n'
        "    return closed\n",
        (_LET_IN,),
        "off, an open question ends and nothing is asked, also while Folio's pass chooses one",
    ),
    # What a question carries: every fact, over every kind of goal and three cells.
    Mutant(
        "worth-goal-kind-forgotten",
        "worth",
        "worth.py",
        '"kind": goal.kind,',
        '"kind": "level",',
        (_GOAL_FACTS,),
        "a question about a goal names the goal's own kind",
    ),
    Mutant(
        "worth-goal-every-end-at-a-cost",
        "worth",
        "worth.py",
        '"state": goal.state,',
        '"state": "met_at_a_cost",',
        (_GOAL_FACTS,),
        "a question about a goal says how the goal ended",
    ),
    Mutant(
        "worth-goal-target-forgotten",
        "worth",
        "worth.py",
        '"target": goal.target,',
        '"target": goal.span,',
        (_GOAL_FACTS,),
        "a question about a goal carries the goal's target",
    ),
    Mutant(
        "worth-goal-span-forgotten",
        "worth",
        "worth.py",
        '"span": goal.span,',
        '"span": goal.target,',
        (_GOAL_FACTS,),
        "a question about a goal carries the goal's span",
    ),
    Mutant(
        "worth-goal-topic-level",
        "worth",
        "worth.py",
        'f"goal:{goal.kind}"',
        '"goal:level"',
        (_GOAL_FACTS, f"{_WORTH}::test_what_can_be_asked_about"),
        "a goal's topic is its own kind of goal",
    ),
    Mutant(
        "worth-run-title-forgotten",
        "worth",
        "worth.py",
        '{"title": proposal.title,',
        '{"title": proposal.prompt,',
        (_RUN_FACTS,),
        "a question about a run names it by its title",
    ),
    Mutant(
        "worth-cell-source-forgotten",
        "worth",
        "worth.py",
        'f"cell:{proposal.source}/',
        'f"cell:scout/',
        (_RUN_FACTS,),
        "a run's answers are counted under its cell, its source included",
    ),
    Mutant(
        "worth-run-finished-when-asked",
        "worth",
        "worth.py",
        "cell_topic(proposal), facts, run.updated_ms))",
        "cell_topic(proposal), facts, now))",
        (
            _RUN_FACTS,
            f"{_WORTH}::test_the_page_says_when_the_work_was_merged_and_when_it_was_asked",
        ),
        "a run finished when it was merged",
    ),
    Mutant(
        "worth-missed-goal-asked",
        "worth",
        "worth.py",
        'ASKED_GOALS: Final[tuple[str, ...]] = ("met", "met_at_a_cost")',
        'ASKED_GOALS: Final[tuple[str, ...]] = ("met", "met_at_a_cost", "missed")',
        (_SHORT_OF_TARGET, f"{_WORTH}::test_what_can_be_asked_about"),
        "a goal that ended met or met at a cost can be asked about, no other",
    ),
    Mutant(
        "worth-goal-met-at-a-cost-not-asked",
        "worth",
        "worth.py",
        'ASKED_GOALS: Final[tuple[str, ...]] = ("met", "met_at_a_cost")',
        'ASKED_GOALS: Final[tuple[str, ...]] = ("met",)',
        (_GOAL_FACTS, f"{_WORTH}::test_what_can_be_asked_about"),
        "a goal that ended met or met at a cost can be asked about",
    ),
    # The rules the traceability map found unguarded (tests/unit/folio/worth_rules.py).
    Mutant(
        "worth-rest-every-project",
        "worth",
        "goals.py",
        "rested = worth.resting(store, project, now)",
        'rested = worth.resting(store, "", now)',
        (f"{_WORTH}::test_two_not_worth_in_a_row_rest_the_kind_of_goal",),
        "a kind of goal rests in its own project",
    ),
    Mutant(
        "worth-run-asked-again",
        "worth",
        "worth.py",
        '        if ("run", run.id) in asked:\n            continue\n',
        "",
        (f"{_WORTH}::test_each_piece_of_work_is_asked_about_once",),
        "each piece of work is asked about once and never again",
    ),
    Mutant(
        "worth-goal-asked-again",
        "worth",
        "worth.py",
        '        if ("goal", goal.id) in asked:\n            continue\n',
        "",
        (f"{_WORTH}::test_each_piece_of_work_is_asked_about_once",),
        "each piece of work is asked about once and never again",
    ),
    Mutant(
        "worth-failed-run-asked",
        "worth",
        "worth.py",
        'if run.state != "merged" or run.updated_ms <= since or proposal is None:',
        'if run.state not in ("merged", "failed") or run.updated_ms <= since or proposal is None:',
        (f"{_WORTH}::test_what_can_be_asked_about",),
        "a merged run can be asked about, a run that ended otherwise not",
    ),
    Mutant(
        "worth-oldest-work-first",
        "worth",
        "worth.py",
        "-candidate.finished_ms, candidate.ref)",
        "candidate.finished_ms, candidate.ref)",
        (f"{_WORTH}::test_the_topic_with_the_fewest_answers_comes_first_then_the_most_even",),
        "then the newest piece of work",
    ),
    Mutant(
        "worth-week-from-the-answer",
        "worth",
        "worth.py",
        "FROM worth WHERE asked_ms > ? OR state = 'open'",
        "FROM worth WHERE closed_ms > ? OR state = 'open'",
        (f"{_WORTH}::test_the_next_question_waits_the_whole_week",),
        "the 7 days are counted from the moment the last question was asked, answered or not",
    ),
    Mutant(
        "worth-shown-during-review",
        "worth",
        "worth.py",
        "    if not asking(store) or _waiting_review(store, projects):\n        return None\n",
        "    if not asking(store):\n        return None\n",
        (f"{_WORTH}::test_no_question_while_a_run_waits_for_the_persons_review",),
        "a question that is already open is not shown while a run waits for review",
    ),
    Mutant(
        "worth-note-trimmed",
        "worth",
        "worth.py",
        'kept = note if note.strip() else ""',
        "kept = note.strip()",
        (f"{_WORTH}::test_an_answer_keeps_the_sentence_word_for_word",),
        "the sentence is kept word for word",
    ),
    Mutant(
        "worth-any-answer-taken",
        "worth",
        "worth.py",
        "    if said not in ANSWERS:\n",
        "    if not said:\n",
        (
            f"{_WORTH}::test_an_answer_keeps_the_sentence_word_for_word",
            f"{_WORTH}::test_a_refusal_says_why_with_a_code_the_page_words",
        ),
        'the two answers are "worth it" and "not worth it"',
    ),
    Mutant(
        "worth-answer-always-worth",
        "worth",
        "worth.py",
        "(said, kept, now, question_id),",
        '("worth", kept, now, question_id),',
        (f"{_WORTH}::test_an_answer_keeps_the_sentence_word_for_word",),
        "the answer the person gave is kept",
    ),
    Mutant(
        "worth-page-forgets-the-limit",
        "worth",
        "worth.py",
        '"note_chars": NOTE_CHARS,',
        '"note_chars": 0,',
        (f"{_WORTH}::test_the_longest_sentence_is_a_thousand_characters",),
        "the question the page gets carries the longest sentence the answer may have",
    ),
    Mutant(
        "worth-note-limit-after-trimming",
        "worth",
        "worth.py",
        "if len(note) > NOTE_CHARS:",
        "if len(note.strip()) > NOTE_CHARS:",
        (f"{_WORTH}::test_a_sentence_of_exactly_the_longest_length_is_kept",),
        "a longer sentence than 1,000 characters is refused, never cut, blanks included",
    ),
    Mutant(
        "worth-note-limit-2000",
        "worth",
        "worth.py",
        "NOTE_CHARS: Final[int] = 1_000",
        "NOTE_CHARS: Final[int] = 2_000",
        (f"{_WORTH}::test_the_longest_sentence_is_a_thousand_characters",),
        "a longer sentence than 1,000 characters is refused",
    ),
    Mutant(
        "worth-answered-at-its-moment",
        "worth",
        "worth.py",
        'if asked.state != "open" or asked.until_ms <= now:',
        'if asked.state != "open" or asked.until_ms < now:',
        (f"{_WORTH}::test_an_unanswered_question_disappears_and_is_not_counted",),
        "from the question's moment an answer is refused",
    ),
    Mutant(
        "worth-shown-at-its-moment",
        "worth",
        "worth.py",
        "if asked.until_ms > now and asked.project in projects:",
        "if asked.until_ms >= now and asked.project in projects:",
        (f"{_WORTH}::test_an_unanswered_question_disappears_and_is_not_counted",),
        "from the question's moment the page no longer shows it",
    ),
    Mutant(
        "worth-ends-a-moment-late",
        "worth",
        "worth.py",
        'clause = " AND until_ms <= ?" if only_due else ""',
        'clause = " AND until_ms < ?" if only_due else ""',
        (f"{_WORTH}::test_an_open_question_stays_through_every_pass_for_three_days",),
        "the question disappears 3 days after it was asked",
    ),
    Mutant(
        "worth-unanswered-breaks-a-rest",
        "worth",
        "worth.py",
        'for asked in questions(store, project, states=("answered",)):\n'
        '        if asked.about == "goal":',
        'for asked in questions(store, project, states=("answered", "unanswered")):\n'
        '        if asked.about == "goal":',
        (f"{_WORTH}::test_unanswered_questions_neither_rest_nor_break_a_rest",),
        "a question left unanswered rests nothing and does not break a run of answers",
    ),
    Mutant(
        "worth-counts-swapped",
        "worth",
        "worth.py",
        '        if asked.answer == "worth":\n            worth += 1\n',
        '        if asked.answer == "not_worth":\n            worth += 1\n',
        (f"{_WORTH}::test_the_counts_go_into_the_record_per_kind_of_goal_and_per_cell",),
        "the answers are counted per kind of goal and per cell",
    ),
    Mutant(
        "worth-needs-four-answers",
        "worth",
        "worth.py",
        "ANSWERS_NEEDED: Final[int] = 3",
        "ANSWERS_NEEDED: Final[int] = 4",
        (f"{_WORTH}::test_three_answers_are_enough_to_say_two_are_too_few",),
        "with fewer than 3 answers it says too few to say, with 3 it does not",
    ),
    Mutant(
        "worth-needs-two-answers",
        "worth",
        "worth.py",
        "ANSWERS_NEEDED: Final[int] = 3",
        "ANSWERS_NEEDED: Final[int] = 2",
        (f"{_WORTH}::test_three_answers_are_enough_to_say_two_are_too_few",),
        "with fewer than 3 answers it says too few to say",
    ),
    Mutant(
        "worth-rest-a-day-long",
        "worth",
        "worth.py",
        "REST_MS: Final[int] = 28 * _DAY_MS",
        "REST_MS: Final[int] = 29 * _DAY_MS",
        (f"{_WORTH}::test_the_record_on_the_page_says_when_a_rest_ends_and_0_once_it_has",),
        "two not worth it in a row rest that kind in its project for 28 days",
    ),
    Mutant(
        "worth-rest-after-three",
        "worth",
        "worth.py",
        "REST_AFTER: Final[int] = 2",
        "REST_AFTER: Final[int] = 3",
        (f"{_WORTH}::test_two_not_worth_in_a_row_rest_the_kind_of_goal",),
        '"not worth it" twice in a row rests a kind of goal',
    ),
    Mutant(
        "worth-rest-reads-the-oldest",
        "worth",
        "worth.py",
        "said.sort(key=lambda q: (q.closed_ms, q.id), reverse=True)",
        "said.sort(key=lambda q: (q.closed_ms, q.id), reverse=False)",
        (f"{_WORTH}::test_worth_it_between_two_not_worth_it_rests_nothing",),
        'a "worth it" on a resting kind ends the rest at once',
    ),
    Mutant(
        "worth-switch-inverted",
        "worth",
        "worth.py",
        'store.set_meta(META_ASKING, "1" if on else "0")',
        'store.set_meta(META_ASKING, "0" if on else "1")',
        (f"{_WORTH}::test_the_switch_turns_the_question_off_and_changes_nothing_else",),
        '"Stop asking" turns the question off, "Ask again" turns it back on',
    ),
    Mutant(
        "worth-switch-leaves-the-question-open",
        "worth",
        "worth.py",
        "        return _close_open(store, now, only_due=False)\n",
        "        return False\n",
        (f"{_WORTH}::test_the_switch_turns_the_question_off_and_changes_nothing_else",),
        "off, an open question ends unanswered",
    ),
    Mutant(
        "worth-switch-stored-elsewhere",
        "worth",
        "worth.py",
        'META_ASKING: Final[str] = "worth.asking"',
        'META_ASKING: Final[str] = "worth.on"',
        (f"{_WORTH}::test_the_switch_turns_the_question_off_and_changes_nothing_else",),
        "the switch lives in meta, worth.asking",
    ),
    Mutant(
        "worth-ended-question-rewritable",
        "worth",
        "worth.py",
        "CREATE TRIGGER IF NOT EXISTS worth_keeps_its_end\n"
        "BEFORE UPDATE ON worth WHEN OLD.state <> 'open'\n"
        "BEGIN SELECT RAISE(ABORT, 'a question that ended stays as it ended'); END;\n",
        "",
        (f"{_WORTH}::test_folio_db_refuses_to_rewrite_what_an_open_question_asked",),
        "folio.db refuses an update of a question that ended",
    ),
    Mutant(
        "worth-page-always-on",
        "worth",
        "worth.py",
        '        "asking": asking(store),\n',
        '        "asking": True,\n',
        (
            f"{_WORTH}::test_the_switch_turns_the_question_off_and_changes_nothing_else",
            f"{_WORTH}::test_the_route_takes_an_answer_or_the_switch",
        ),
        "GET /api/folio carries whether the question is on",
    ),
    Mutant(
        "worth-refusal-without-its-code",
        "worth",
        "worth.py",
        'raise Refused("no_question", "no such question")',
        'raise Refused("not_open", "no such question")',
        (f"{_WORTH}::test_a_refusal_says_why_with_a_code_the_page_words",),
        "a refusal carries the code the page words in the person's language",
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

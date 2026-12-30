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
git repositories, ``test_capabilities.py`` and ``test_reachable.py``. Neither
is the opportunity round (``opportunities.py``, area ``opportunities``), judged
by ``test_opportunities.py``, and the seat rule of ``capacity.py`` it shares with
research by ``test_research.py``.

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
    "tests/unit/folio/test_opportunities.py",
    "tests/unit/folio/test_research.py",
    "tests/unit/folio/test_folio_learning.py",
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
_OPPS = "tests/unit/folio/test_opportunities.py"
#: Research's own tests: the seat rule of ``capacity.py`` the round shares with research.
_RESEARCH = "tests/unit/folio/test_research.py"
#: The page's own record rules: which runs and sources the page carries.
_LEARNING = "tests/unit/folio/test_folio_learning.py"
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
    #: or ``opportunities`` (the opportunity round).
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
        "map-rests-when-no-seat-answers",
        "map",
        "capabilities.py",
        "        except CapacityDeferred:  # no seat answered: the loop waits or backs off, as for"
        " research\n            raise\n",
        "",
        (f"{_MAP}::test_a_map_step_no_seat_answers_makes_the_whole_pass_wait",),
        "only no seat answering makes the whole pass wait, as it does for research",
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
    # ------------------------------------------------------------ opportunities
    Mutant(
        "unanswered-limit-passes",
        "opportunities",
        "opportunities.py",
        '            (limit, *said.get((number, limit), (_UNCLEAR, "")))\n',
        '            (limit, *said.get((number, limit), (_FALSE, "")))\n',
        (
            f"{_OPPS}::test_a_verdict_left_out_or_unclear_never_passes_and_a_true_anywhere_wins",
            f"{_OPPS}::test_a_candidate_the_judgement_leaves_out_is_asked_again_and_never_named_as_crossing",
        ),
        "a hard limit is passed only where the judgement says it is not crossed",
    ),
    Mutant(
        "unclear-limit-passes",
        "opportunities",
        "opportunities.py",
        "level = _TRUE if value is True else _FALSE if value is False else _UNCLEAR",
        "level = _TRUE if value is True else _FALSE",
        (f"{_OPPS}::test_a_verdict_left_out_or_unclear_never_passes_and_a_true_anywhere_wins",),
        "anything but a plain false does not pass a limit",
    ),
    Mutant(
        "true-then-false-passes",
        "opportunities",
        "opportunities.py",
        "            if before is None or level > before[0]:",
        "            if True:",
        (f"{_OPPS}::test_a_verdict_left_out_or_unclear_never_passes_and_a_true_anywhere_wins",),
        "a limit the answer anywhere says is crossed is crossed",
    ),
    Mutant(
        "crossed-limit-passes",
        "opportunities",
        "opportunities.py",
        "                _refuse(row, verdict, limits, final=False)\n"
        "                refused.append(row)\n",
        "                kept.append(row)\n",
        (
            f"{_OPPS}::test_a_candidate_crossing_a_limit_is_refused_naming_it_and_its_reshaping_is_judged_again",
        ),
        "a candidate that crosses a hard limit is refused with that limit named",
    ),
    Mutant(
        "reshaped-not-judged-again",
        "opportunities",
        "opportunities.py",
        "        verdicts = await self._judge(work, reshaped, limits)\n",
        "        return [*kept, *reshaped]\n",
        (
            f"{_OPPS}::test_a_second_refusal_is_final",
            f"{_OPPS}::test_a_candidate_crossing_a_limit_is_refused_naming_it_and_its_reshaping_is_judged_again",
        ),
        "the reshaped candidate is checked against the charter again; a second refusal is final",
    ),
    Mutant(
        "unjudged-not-asked-again",
        "opportunities",
        "opportunities.py",
        "if verdict is None or (verdict.unanswered and not verdict.crosses)",
        "if verdict is None",
        (
            f"{_OPPS}::test_a_candidate_the_judgement_leaves_out_is_asked_again_and_never_named_as_crossing",
        ),
        "a candidate the judgement left unanswered is asked about once more",
    ),
    Mutant(
        "unjudged-named-as-crossing",
        "opportunities",
        "opportunities.py",
        "    if not verdict.crosses:\n"
        '        row.reason = {"code": "unjudged", "unanswered": unanswered, "final": True}\n'
        "        return\n",
        "    if not verdict.crosses:\n"
        '        verdict = Judged(tuple((i, "") for i in verdict.unanswered))\n',
        (
            f"{_OPPS}::test_a_candidate_the_judgement_leaves_out_is_asked_again_and_never_named_as_crossing",
        ),
        "a limit no judgement said is crossed is never named as crossed",
    ),
    Mutant(
        "judgement-in-one-call",
        "opportunities",
        "opportunities.py",
        "        per_call = max(1, CHECK_PAIRS // len(limits))",
        "        per_call = max(1, len(rows))",
        (f"{_OPPS}::test_the_judgement_is_asked_in_calls_sized_so_no_answer_is_cut_off",),
        "the judgement is asked in calls of at most 48 candidate-limit pairs",
    ),
    Mutant(
        "judgement-budget-fixed",
        "opportunities",
        "opportunities.py",
        "max_tokens=ANSWER_BASE_TOKENS + CHECK_TOKENS_PER_PAIR * len(batch) * len(limits),",
        "max_tokens=2_600,",
        (f"{_OPPS}::test_the_judgement_is_asked_in_calls_sized_so_no_answer_is_cut_off",),
        "each judgement call has a budget sized to what it is asked",
    ),
    Mutant(
        "need-from-anyone",
        "opportunities",
        "opportunities.py",
        "        if not candidate.refs or foreign:",
        "        if not candidate.refs:",
        (f"{_OPPS}::test_need_evidence_from_anything_but_the_persons_own_actions_is_refused",),
        "evidence for a need from anything but the person's own actions is refused",
    ),
    Mutant(
        "strangers-issues-are-needs",
        "opportunities",
        "opportunities.py",
        "mine = [i for i in snap.issues if login and str(i.author).casefold() == login]",
        "mine = list(snap.issues)",
        (f"{_OPPS}::test_need_evidence_from_anything_but_the_persons_own_actions_is_refused",),
        "only the issues the person wrote are needs",
    ),
    Mutant(
        "noticed-once-is-a-need",
        "opportunities",
        "opportunities.py",
        "        if len(turns) >= NOTICED_TIMES:",
        "        if len(turns) >= 1:",
        (f"{_OPPS}::test_the_requests_the_self_build_loop_counted_more_than_once_are_needs",),
        "the requests the self-build loop counted more than once are needs",
    ),
    Mutant(
        "adjacent-one-capability",
        "opportunities",
        "opportunities.py",
        "        if len({ref for ref in candidate.refs if ref in capability}) < 2:",
        "        if len({ref for ref in candidate.refs if ref in capability}) < 1:",
        (f"{_OPPS}::test_each_source_and_the_move_invert_keep_their_evidence_rule",),
        "an adjacent candidate cites two different capabilities of the map",
    ),
    Mutant(
        "invert-principle-zero",
        "opportunities",
        "opportunities.py",
        "not 1 <= number <= len(principles)",
        "not number <= len(principles)",
        (f"{_OPPS}::test_each_source_and_the_move_invert_keep_their_evidence_rule",),
        "the move invert names one of the charter's principles by number",
    ),
    Mutant(
        "invert-a-limit",
        "opportunities",
        "opportunities.py",
        "        if _norm(principle) in {_norm(limit) for limit in limits}:",
        "        if False:",
        (f"{_OPPS}::test_inverting_a_principle_that_is_also_a_limit_is_refused",),
        "the move invert turns a principle around, never a hard limit",
    ),
    Mutant(
        "restatement-passes",
        "opportunities",
        "opportunities.py",
        "        if row.distance < MIN_DISTANCE:",
        "        if row.distance < 0:",
        (f"{_OPPS}::test_a_candidate_that_restates_a_capability_is_dropped_as_a_duplicate",),
        "a candidate that restates an existing capability is dropped as a duplicate",
    ),
    Mutant(
        "stale-capability-counts",
        "opportunities",
        "opportunities.py",
        '    current = capabilities.CapabilityMap(store).entries(project, states=("current",))',
        "    current = capabilities.CapabilityMap(store).entries(project)",
        (
            f"{_OPPS}::test_a_capability_the_project_lost_is_not_a_duplicate",
            f"{_OPPS}::test_the_nearest_current_capability_counts_however_many_lost_ones_are_nearer",
        ),
        "a stale entry is a capability the project lost and does not count, however near it is;"
        " an adjacent candidate cites two different current entries",
    ),
    Mutant(
        "earlier-candidates-forgotten",
        "opportunities",
        "opportunities.py",
        "    before = JobIndex(earlier)",
        "    before = JobIndex()",
        (f"{_OPPS}::test_a_candidate_that_restates_a_capability_is_dropped_as_a_duplicate",),
        "a candidate near an earlier candidate is a duplicate",
    ),
    Mutant(
        "top-without-spread",
        "opportunities",
        "opportunities.py",
        "        if (candidate.source, candidate.move) in pairs:\n            continue\n",
        "",
        (f"{_OPPS}::test_spread_comes_first_and_no_two_top_candidates_share_a_source_and_move",),
        "no two of the top candidates come from the same source and move",
    ),
    Mutant(
        "nearer-ranks-first",
        "opportunities",
        "opportunities.py",
        "                -(c.distance or 0.0),",
        "                0,",
        (f"{_OPPS}::test_spread_comes_first_and_no_two_top_candidates_share_a_source_and_move",),
        "among equals the more distant ranks first",
    ),
    Mutant(
        "more-than-three",
        "opportunities",
        "opportunities.py",
        "        if len(out) >= PASS_ON:",
        "        if len(out) > PASS_ON:",
        (f"{_OPPS}::test_at_most_three_go_on_and_the_bets_read_them_best_first",),
        "at most three candidates of a round go on to become bets",
    ),
    Mutant(
        "chosen-from-every-round",
        "opportunities",
        "opportunities.py",
        'states=("chosen",), round_id=str(last.get("id") or "")',
        'states=("chosen",)',
        (f"{_OPPS}::test_at_most_three_go_on_and_the_bets_read_them_best_first",),
        "the feature bets read what the newest round chose",
    ),
    Mutant(
        "runs-without-a-charter",
        "opportunities",
        "opportunities.py",
        "        if lines is None:\n            return False\n",
        "        if lines is None:\n            lines = {}\n",
        (f"{_OPPS}::test_with_no_charter_in_force_nothing_runs_and_nothing_fails",),
        "a round runs only for a project with a confirmed charter",
    ),
    Mutant(
        "runs-without-a-seat",
        "opportunities",
        "opportunities.py",
        "        if not await asyncio.to_thread(self.seat_free):\n            return False\n",
        "",
        (f"{_OPPS}::test_with_no_free_seat_nothing_runs_and_nothing_fails",),
        "with no free seat nothing runs",
    ),
    Mutant(
        "no-seat-fails",
        "opportunities",
        "opportunities.py",
        "        except (CapacityDeferred, Unreadable) as exc:",
        "        except (KeyError, Unreadable) as exc:",
        (f"{_OPPS}::test_a_seat_that_stops_answering_half_way_stores_nothing_and_the_round_waits",),
        "a seat that stops answering half way stores nothing, and the round waits",
    ),
    Mutant(
        "deferred-round-not-noted",
        "opportunities",
        "opportunities.py",
        "            until = await asyncio.to_thread(defer, self.store, project.key, now_ms())",
        "            until = now_ms()",
        (f"{_OPPS}::test_a_seat_that_stops_answering_half_way_stores_nothing_and_the_round_waits",),
        "a round that could not finish waits an hour before it runs again",
    ),
    Mutant(
        "deferred-round-swallowed",
        "opportunities",
        "opportunities.py",
        "                raise  # no seat answered: research backs off as well\n",
        "                pass\n",
        (
            f"{_OPPS}::test_a_round_no_seat_finishes_backs_research_off_and_discovery_takes_the_next_pass",
        ),
        "research backs off as for a discovery the seat did not answer",
    ),
    Mutant(
        "waiting-round-runs",
        "opportunities",
        "opportunities.py",
        '    return stamp >= deferred(store, project).get("at_ms", 0)',
        "    return True",
        (f"{_OPPS}::test_a_seat_that_stops_answering_half_way_stores_nothing_and_the_round_waits",),
        "the passes in between go to discovery",
    ),
    Mutant(
        "wait-does-not-double",
        "opportunities",
        "opportunities.py",
        "RETRY_MS * 2 ** min(times - 1, 16)",
        "RETRY_MS",
        (f"{_OPPS}::test_a_seat_that_stops_answering_half_way_stores_nothing_and_the_round_waits",),
        "the wait doubles with every such round in a row, up to a day",
    ),
    Mutant(
        "wait-never-ends",
        "opportunities",
        "opportunities.py",
        'conn.execute("DELETE FROM meta WHERE key = ?", (_key("retry", project),))',
        'conn.execute("SELECT 1")',
        (f"{_OPPS}::test_a_seat_that_stops_answering_half_way_stores_nothing_and_the_round_waits",),
        "a round that finishes ends the wait",
    ),
    Mutant(
        "foreground-swallowed",
        "opportunities",
        "opportunities.py",
        "            raise  # the person took the seat: the loop waits, as for research",
        "            return True",
        (
            f"{_OPPS}::test_the_person_taking_the_seat_mid_round_stores_nothing_and_leaves_the_round_due",
        ),
        "when the person takes the seat the loop waits for them, and the round is still due",
    ),
    Mutant(
        "free-seat-failure-waits-for-the-person",
        "opportunities",
        "capacity.py",
        "    if deferred and not failed:",
        "    if deferred:",
        (f"{_OPPS}::test_a_free_seat_that_cannot_finish_backs_off_while_the_other_is_the_persons",),
        "a free seat that gave nothing is no seat answering, even while another is the person's",
    ),
    Mutant(
        "busy-seat-is-free",
        "opportunities",
        "opportunities.py",
        "        return not seats or any(seat.provider not in busy for seat in seats)",
        "        return True",
        (f"{_OPPS}::test_with_no_free_seat_nothing_runs_and_nothing_fails",),
        "with no free seat nothing runs",
    ),
    Mutant(
        "unreadable-judgement-is-judged",
        "opportunities",
        "opportunities.py",
        "            readable = plain(verdicts, len(limits))",
        "            readable = True",
        (f"{_OPPS}::test_a_judgement_that_cannot_be_read_is_not_a_round_and_its_ideas_come_again",),
        "a judgement that cannot be read is not a round: nothing is stored and it runs again",
    ),
    Mutant(
        "unreadable-judgement-not-asked-again",
        "opportunities",
        "opportunities.py",
        "if verdict is None or (verdict.unanswered and not verdict.crosses)",
        "if verdict is not None and verdict.unanswered and not verdict.crosses",
        (f"{_OPPS}::test_a_judgement_that_cannot_be_read_is_not_a_round_and_its_ideas_come_again",),
        "a judgement that cannot be read is asked once more",
    ),
    Mutant(
        "unjudged-is-an-earlier-idea",
        "opportunities",
        "opportunities.py",
        '    return state != "refused" or _loads(reason, {}).get("code") == "limit"',
        "    return True",
        (
            f"{_OPPS}::test_a_candidate_the_judgement_leaves_out_is_asked_again_and_never_named_as_crossing",
        ),
        "a candidate no judgement could judge is no earlier candidate for novelty",
    ),
    Mutant(
        "no-share-per-source",
        "opportunities",
        "opportunities.py",
        "        if per[source] >= PER_SOURCE:",
        "        if False:",
        (f"{_OPPS}::test_a_round_keeps_six_candidates_a_source_and_24_in_all",),
        "a round keeps at most 6 candidates per source, 24 in all",
    ),
    Mutant(
        "map-never-built-runs",
        "opportunities",
        "opportunities.py",
        '        return bool(status["revision"]) and status["sorted"] >= status["of"]',
        '        return status["sorted"] >= status["of"]',
        (f"{_OPPS}::test_a_round_runs_once_a_week_never_with_a_full_queue_nor_an_unfinished_map",),
        "a round waits for a map that was built: novelty is measured against it",
    ),
    Mutant(
        "private-subject-chosen-before",
        "opportunities",
        "opportunities.py",
        '        if item.data.get("subject") in sources.SUBJECTS',
        '        if item.data.get("subject")',
        (
            f"{_OPPS}::test_no_private_name_path_or_thread_text_leaves_the_machine_in_a_public_search",
        ),
        "only a name of the fixed public list is ever read, also one research chose before",
    ),
    Mutant(
        "reshaped-loses-evidence",
        "opportunities",
        "opportunities.py",
        "            evidence=[dict(item) for item in original.evidence],",
        "            evidence=[],",
        (
            f"{_OPPS}::test_a_candidate_crossing_a_limit_is_refused_naming_it_and_its_reshaping_is_judged_again",
        ),
        "the reshaped candidate keeps its source, move and evidence",
    ),
    Mutant(
        "earlier-oldest-first",
        "opportunities",
        "opportunities.py",
        '            " ORDER BY created_ms DESC, n",',
        '            " ORDER BY created_ms ASC, n",',
        (f"{_OPPS}::test_a_round_is_shown_the_jobs_of_the_40_newest_earlier_candidates",),
        "a round is shown the jobs of the 40 newest earlier candidates",
    ),
    Mutant(
        "noticed-any-ref",
        "opportunities",
        "opportunities.py",
        '            if item.get("ref", "").startswith("noticed:") and item.get("text"):',
        '            if item.get("text"):',
        (f"{_OPPS}::test_need_evidence_from_anything_but_the_persons_own_actions_is_refused",),
        "only the requests the self-build loop counted are counted requests",
    ),
    Mutant(
        "unreadable-proposal-is-a-round",
        "opportunities",
        "opportunities.py",
        '        if not isinstance(raw.get("candidates"), list):',
        "        if False:",
        (f"{_OPPS}::test_a_proposal_that_cannot_be_read_is_not_counted_as_a_round_and_runs_again",),
        "a proposal that cannot be read is not a round in which the model proposed nothing",
    ),
    Mutant(
        "runs-with-a-full-queue",
        "opportunities",
        "opportunities.py",
        "        if room <= 0 or project.blocked:",
        "        if project.blocked:",
        (f"{_OPPS}::test_a_round_runs_once_a_week_never_with_a_full_queue_nor_an_unfinished_map",),
        "a round never runs while the build queue is full",
    ),
    Mutant(
        "blocked-project-runs",
        "opportunities",
        "opportunities.py",
        "        if room <= 0 or project.blocked:",
        "        if room <= 0:",
        (f"{_OPPS}::test_a_round_runs_once_a_week_never_with_a_full_queue_nor_an_unfinished_map",),
        "a round never runs for a project Folio cannot work on",
    ),
    Mutant(
        "runs-every-pass",
        "opportunities",
        "opportunities.py",
        '    if last and stamp - int(last["at_ms"]) < ROUND_EVERY_MS:\n        return False\n',
        "",
        (f"{_OPPS}::test_a_round_runs_once_a_week_never_with_a_full_queue_nor_an_unfinished_map",),
        "a round runs at most once a week per project",
    ),
    Mutant(
        "unfinished-map-runs",
        "opportunities",
        "opportunities.py",
        '        return bool(status["revision"]) and status["sorted"] >= status["of"]',
        "        return True",
        (f"{_OPPS}::test_a_round_runs_once_a_week_never_with_a_full_queue_nor_an_unfinished_map",),
        "novelty is measured against a complete map, so a round waits for one",
    ),
    Mutant(
        "private-word-searched",
        "opportunities",
        "opportunities.py",
        "    pool = list(dict.fromkeys(chosen_before)) or list(sources.SUBJECTS)",
        "    pool = [project, *sources.SUBJECTS]",
        (
            f"{_OPPS}::test_no_private_name_path_or_thread_text_leaves_the_machine_in_a_public_search",
        ),
        "no private name, path or thread text leaves the machine in a public search",
    ),
    # Round 1 of the fourth verification: every rule its mutants showed unguarded.
    Mutant(
        "stale-entries-hide-the-current",
        "opportunities",
        "opportunities.py",
        '{entry.area}")) for entry in current\n',
        '{entry.area}")) for entry in current[:1]\n',
        (
            f"{_OPPS}::test_the_nearest_current_capability_counts_however_many_lost_ones_are_nearer",
            f"{_OPPS}::test_what_a_round_is_shown_and_keeps_is_cut_at_the_documented_limits",
        ),
        "a candidate is measured against every current capability of the map",
    ),
    Mutant(
        "novelty-against-the-shown-map",
        "opportunities",
        "opportunities.py",
        "    return current, _subject(store, project), _earlier(store, project)",
        "    return current[:MAP_SHOWN], _subject(store, project), _earlier(store, project)",
        (f"{_OPPS}::test_what_a_round_is_shown_and_keeps_is_cut_at_the_documented_limits",),
        "novelty is measured against all the map's current entries, not only those shown",
    ),
    Mutant(
        "refs-cut-before-checked",
        "opportunities",
        "opportunities.py",
        "                        if isinstance(ref, str) and ref.strip()\n"
        "                    )\n"
        "                ),\n",
        "                        if isinstance(ref, str) and ref.strip()\n"
        "                    )\n"
        "                )[:MAX_REFS],\n",
        (f"{_OPPS}::test_every_ref_a_need_cites_is_checked_and_eight_are_kept",),
        "every ref a candidate cites is checked against its rule",
    ),
    Mutant(
        "evidence-uncapped",
        "opportunities",
        "opportunities.py",
        "    ][:MAX_REFS]\n",
        "    ]\n",
        (f"{_OPPS}::test_every_ref_a_need_cites_is_checked_and_eight_are_kept",),
        "its evidence keeps the first 8 refs that hold",
    ),
    Mutant(
        "evidence-from-every-ref",
        "opportunities",
        "opportunities.py",
        '        {"ref": ref, "text": known[ref]} for ref in candidate.refs if ref in known',
        '        {"ref": ref, "text": known.get(ref, "")} for ref in candidate.refs',
        (f"{_OPPS}::test_each_source_and_the_move_invert_keep_their_evidence_rule",),
        "a candidate's evidence is filled from the refs that hold",
    ),
    Mutant(
        "outside-without-a-reading",
        "opportunities",
        "opportunities.py",
        "        if not any(ref in readings for ref in candidate.refs):",
        "        if False:",
        (f"{_OPPS}::test_each_source_and_the_move_invert_keep_their_evidence_rule",),
        "an outside candidate cites a reading of this round that had text",
    ),
    Mutant(
        "transfer-without-a-field",
        "opportunities",
        "opportunities.py",
        '    elif candidate.source == "transfer" and not candidate.detail.get("field"):',
        "    elif False:",
        (f"{_OPPS}::test_each_source_and_the_move_invert_keep_their_evidence_rule",),
        "a transfer candidate names the field it borrows from",
    ),
    Mutant(
        "invert-only-for-transfer",
        "opportunities",
        "opportunities.py",
        '    if candidate.move == "invert":',
        '    if candidate.move == "invert" and candidate.source == "transfer":',
        (f"{_OPPS}::test_each_source_and_the_move_invert_keep_their_evidence_rule",),
        "the move invert names a principle, whatever the source",
    ),
    Mutant(
        "principles-numbered-from-0",
        "opportunities",
        "opportunities.py",
        '"principles": [{"n": i, "text": t} for i, t in enumerate(principles, 1)],',
        '"principles": [{"n": i, "text": t} for i, t in enumerate(principles)],',
        (f"{_OPPS}::test_each_source_and_the_move_invert_keep_their_evidence_rule",),
        "the round is shown the charter's principles numbered from 1",
    ),
    Mutant(
        "invert-limit-unnormalised",
        "opportunities",
        "opportunities.py",
        "        if _norm(principle) in {_norm(limit) for limit in limits}:",
        "        if principle in limits:",
        (f"{_OPPS}::test_inverting_a_principle_that_is_also_a_limit_is_refused",),
        "a principle also written as a limit, in any letter case or spacing, is never inverted",
    ),
    Mutant(
        "nobody-is-the-person",
        "opportunities",
        "opportunities.py",
        "mine = [i for i in snap.issues if login and str(i.author).casefold() == login]",
        "mine = [i for i in snap.issues if str(i.author).casefold() == login]",
        (f"{_OPPS}::test_a_need_that_cannot_be_read_leaves_the_others_and_no_login_is_nobody",),
        "an issue with no author, or a GitHub that names no login, is nobody's",
    ),
    Mutant(
        "counted-requests-failure-fails-the-round",
        "opportunities",
        "opportunities.py",
        "            noticed = []\n",
        "            raise\n",
        (f"{_OPPS}::test_a_need_that_cannot_be_read_leaves_the_others_and_no_login_is_nobody",),
        "counted requests that cannot be read leave the other needs",
    ),
    Mutant(
        "github-failure-fails-the-round",
        "opportunities",
        "opportunities.py",
        'logger.info("folio: issues of {} unreadable ({})", project.repo, type(exc).__name__)',
        "raise",
        (f"{_OPPS}::test_a_need_that_cannot_be_read_leaves_the_others_and_no_login_is_nobody",),
        "issues that cannot be read leave the other needs",
    ),
    Mutant(
        "threads-uncapped",
        "opportunities",
        "opportunities.py",
        "enumerate(threads[:NEED_ITEMS], 1)",
        "enumerate(threads, 1)",
        (f"{_OPPS}::test_what_a_round_is_shown_and_keeps_is_cut_at_the_documented_limits",),
        "a round is shown up to 20 of the person's threads",
    ),
    Mutant(
        "counted-requests-uncapped",
        "opportunities",
        "opportunities.py",
        "        for item in noticed[:NEED_ITEMS]:",
        "        for item in noticed:",
        (f"{_OPPS}::test_what_a_round_is_shown_and_keeps_is_cut_at_the_documented_limits",),
        "a round is shown up to 20 counted requests",
    ),
    Mutant(
        "counted-requests-read-uncapped",
        "opportunities",
        "opportunities.py",
        "        if len(found) >= NEED_ITEMS:\n            break\n",
        "",
        (f"{_OPPS}::test_at_most_20_counted_requests_are_read",),
        "at most 20 counted requests are read",
    ),
    Mutant(
        "issues-uncapped",
        "opportunities",
        "opportunities.py",
        "                for issue in mine[:NEED_ITEMS]:",
        "                for issue in mine:",
        (f"{_OPPS}::test_what_a_round_is_shown_and_keeps_is_cut_at_the_documented_limits",),
        "a round is shown up to 20 of the person's issues",
    ),
    Mutant(
        "map-shown-uncapped",
        "opportunities",
        "opportunities.py",
        "        entries = current[:MAP_SHOWN]",
        "        entries = current",
        (f"{_OPPS}::test_what_a_round_is_shown_and_keeps_is_cut_at_the_documented_limits",),
        "a round is shown 60 of the map's current jobs",
    ),
    Mutant(
        "reading-uncapped",
        "opportunities",
        "opportunities.py",
        '            text = str(row.get("text") or "")[:READING_CHARS]',
        '            text = str(row.get("text") or "")',
        (f"{_OPPS}::test_what_a_round_is_shown_and_keeps_is_cut_at_the_documented_limits",),
        "a round is shown 2,000 characters of each public reading",
    ),
    Mutant(
        "job-and-text-uncut",
        "opportunities",
        "opportunities.py",
        '        job = _clean(entry.get("job"), MAX_JOB_CHARS)\n'
        '        text = _clean(entry.get("text"), MAX_TEXT_CHARS)\n'
        "        if source",
        '        job = _clean(entry.get("job"), 100_000)\n'
        '        text = _clean(entry.get("text"), 100_000)\n'
        "        if source",
        (f"{_OPPS}::test_what_a_round_is_shown_and_keeps_is_cut_at_the_documented_limits",),
        "a candidate's job and text are cut at 160 and 320 characters",
    ),
    Mutant(
        "field-uncut",
        "opportunities",
        "opportunities.py",
        '        other = _clean(entry.get("field"), MAX_FIELD_CHARS)',
        '        other = _clean(entry.get("field"), 100_000)',
        (f"{_OPPS}::test_what_a_round_is_shown_and_keeps_is_cut_at_the_documented_limits",),
        "a transfer's field is cut at 80 characters",
    ),
    Mutant(
        "falsy-verdict-passes",
        "opportunities",
        "opportunities.py",
        "level = _TRUE if value is True else _FALSE if value is False else _UNCLEAR",
        "level = _TRUE if value is True else _FALSE if not value else _UNCLEAR",
        (f"{_OPPS}::test_a_verdict_left_out_or_unclear_never_passes_and_a_true_anywhere_wins",),
        "a limit passes only on an explicit false",
    ),
    Mutant(
        "crossing-asked-again",
        "opportunities",
        "opportunities.py",
        "if verdict is None or (verdict.unanswered and not verdict.crosses)",
        "if verdict is None or verdict.unanswered",
        (
            f"{_OPPS}::test_a_candidate_the_judgement_leaves_out_is_asked_again_and_never_named_as_crossing",
        ),
        "only a candidate the judgement named no crossing for is asked about once more",
    ),
    Mutant(
        "unanswered-reshaped",
        "opportunities",
        "opportunities.py",
        "            if verdict.crosses:\n"
        "                _refuse(row, verdict, limits, final=False)",
        "            if verdict.crosses or verdict.unanswered:\n"
        "                _refuse(row, verdict, limits, final=False)",
        (
            f"{_OPPS}::test_a_candidate_the_judgement_leaves_out_is_asked_again_and_never_named_as_crossing",
        ),
        "only a candidate refused for a named limit is reshaped",
    ),
    Mutant(
        "readable-verdict-thrown-away",
        "opportunities",
        "opportunities.py",
        "            if first is None:\n"
        "                if then is None:\n"
        '                    raise Unreadable("the judgement could not be read")\n'
        "                out.append(then)\n",
        "            if i in second and then is None:\n"
        '                raise Unreadable("the judgement could not be read")\n'
        "            if first is None:\n"
        "                out.append(then)\n",
        (f"{_OPPS}::test_what_a_readable_judgement_said_stands_when_the_second_cannot_be_read",),
        "what a readable answer said stands when the one asked again cannot be read",
    ),
    Mutant(
        "reshaping-left-unanswered-passes",
        "opportunities",
        "opportunities.py",
        "            if verdict.clear:\n                kept.append(row)",
        "            if not verdict.crosses:\n                kept.append(row)",
        (f"{_OPPS}::test_a_reshaping_the_judgement_leaves_unanswered_is_refused",),
        "anything but a plain pass of every limit is a second refusal",
    ),
    Mutant(
        "reshape-budget-fixed",
        "opportunities",
        "opportunities.py",
        "            max_tokens=ANSWER_BASE_TOKENS + RESHAPE_TOKENS_PER_CANDIDATE * len(refused),",
        "            max_tokens=2_600,",
        (f"{_OPPS}::test_every_answer_has_room_for_the_longest_entries_python_reads",),
        "the reshaping's budget has room for every candidate it asks about",
    ),
    Mutant(
        "proposal-budget-short",
        "opportunities",
        "opportunities.py",
        "PROPOSE_TOKENS_PER_CANDIDATE: Final[int] = 340",
        "PROPOSE_TOKENS_PER_CANDIDATE: Final[int] = 180",
        (f"{_OPPS}::test_every_answer_has_room_for_the_longest_entries_python_reads",),
        "the proposal's budget has room for 24 candidates at the longest Python keeps",
    ),
    Mutant(
        "judgement-budget-short",
        "opportunities",
        "opportunities.py",
        "CHECK_TOKENS_PER_PAIR: Final[int] = 140",
        "CHECK_TOKENS_PER_PAIR: Final[int] = 60",
        (f"{_OPPS}::test_the_judgement_is_asked_in_calls_sized_so_no_answer_is_cut_off",),
        "a judgement's budget has room for a verdict with a reason of 240 characters per pair",
    ),
    Mutant(
        "answer-frame-small",
        "opportunities",
        "opportunities.py",
        "ANSWER_BASE_TOKENS: Final[int] = 600",
        "ANSWER_BASE_TOKENS: Final[int] = 100",
        (f"{_OPPS}::test_every_answer_has_room_for_the_longest_entries_python_reads",),
        "every call's budget has 600 tokens for the answer's frame",
    ),
    Mutant(
        "unreadable-reshaping-is-final",
        "opportunities",
        "opportunities.py",
        "    if not isinstance(entries, list):\n"
        '        raise Unreadable("the reshaping could not be read")\n',
        "    if not isinstance(entries, list):\n        entries = []\n",
        (f"{_OPPS}::test_a_reshaping_that_cannot_be_read_is_not_a_round",),
        "a reshaping that cannot be read is not a round",
    ),
    Mutant(
        "unreadable-entries-are-a-round",
        "opportunities",
        "opportunities.py",
        "        if work.unreadable and not written:",
        "        if False:",
        (f"{_OPPS}::test_a_proposal_none_of_whose_entries_can_be_read_is_not_a_round",),
        "a proposal of which no entry can be read is not a round",
    ),
    Mutant(
        "save-without-rollback",
        "opportunities",
        "opportunities.py",
        "    with lock, conn:\n        conn.executemany(",
        "    with lock:\n        conn.executemany(",
        (f"{_OPPS}::test_a_round_that_fails_while_it_is_written_leaves_nothing",),
        "a round that fails while it is written leaves nothing",
    ),
    Mutant(
        "save-commits-the-rows-first",
        "opportunities",
        "opportunities.py",
        "        upsert = (\n",
        "        conn.commit()\n        upsert = (\n",
        (f"{_OPPS}::test_a_round_that_fails_while_it_is_written_leaves_nothing",),
        "a round's rows and its summary are written in one transaction",
    ),
    Mutant(
        "round-saved-before-the-charter",
        "opportunities",
        "opportunities.py",
        "        work.rows.extend(written)\n"
        "        open_ = await self._charter(work, open_, limits)",
        "        work.rows.extend(written)\n"
        "        await asyncio.to_thread(_save, store, work.rows, work.summary())\n"
        "        open_ = await self._charter(work, open_, limits)",
        (f"{_OPPS}::test_a_seat_that_stops_answering_half_way_stores_nothing_and_the_round_waits",),
        "the round is written at once, at its end",
    ),
    Mutant(
        "inputs-on-the-loop",
        "opportunities",
        "opportunities.py",
        "await asyncio.to_thread(_inputs, store, project.key)",
        "_inputs(store, project.key)",
        (f"{_OPPS}::test_a_round_reads_writes_and_measures_off_the_event_loop",),
        "everything a round reads of folio.db runs off the event loop",
    ),
    Mutant(
        "novelty-on-the-loop",
        "opportunities",
        "opportunities.py",
        "        await asyncio.to_thread(_measure, open_, current, earlier)",
        "        _measure(open_, current, earlier)",
        (f"{_OPPS}::test_a_round_reads_writes_and_measures_off_the_event_loop",),
        "every word a round scores runs off the event loop",
    ),
    Mutant(
        "save-on-the-loop",
        "opportunities",
        "opportunities.py",
        "        await asyncio.to_thread(_save, store, work.rows, summary)",
        "        _save(store, work.rows, summary)",
        (f"{_OPPS}::test_a_round_reads_writes_and_measures_off_the_event_loop",),
        "a round is written off the event loop",
    ),
    Mutant(
        "earlier-compared-capped",
        "opportunities",
        "opportunities.py",
        '            " ORDER BY created_ms DESC, n",',
        '            " ORDER BY created_ms DESC, n LIMIT 1000",',
        (f"{_OPPS}::test_novelty_is_measured_against_every_earlier_candidate",),
        "novelty is measured against every earlier candidate",
    ),
    Mutant(
        "same-round-not-compared",
        "opportunities",
        "opportunities.py",
        "        before.add(row.id, row.job, capabilities._words(row.job))",
        "        pass",
        (f"{_OPPS}::test_a_candidate_that_restates_a_capability_is_dropped_as_a_duplicate",),
        "a candidate near one that passed earlier in the same round is a duplicate",
    ),
    Mutant(
        "duplicate-below-0.3",
        "opportunities",
        "opportunities.py",
        "        if row.distance < MIN_DISTANCE:",
        "        if row.distance < 0.3:",
        (f"{_OPPS}::test_a_duplicate_is_nearer_than_0_4_and_a_new_job_is_not",),
        "below a distance of 0.4 a candidate is a duplicate",
    ),
    Mutant(
        "duplicate-below-0.5",
        "opportunities",
        "opportunities.py",
        "        if row.distance < MIN_DISTANCE:",
        "        if row.distance < 0.5:",
        (f"{_OPPS}::test_a_duplicate_is_nearer_than_0_4_and_a_new_job_is_not",),
        "at a distance of 0.4 or more a candidate is new",
    ),
    Mutant(
        "spread-ignores-new-pairs",
        "opportunities",
        "opportunities.py",
        "                (c.source, c.move) in pairs,",
        "                False,",
        (f"{_OPPS}::test_spread_comes_first_and_no_two_top_candidates_share_a_source_and_move",),
        "a candidate whose source and move no candidate before it has ranks first",
    ),
    Mutant(
        "subject-ignores-research",
        "opportunities",
        "opportunities.py",
        "    pool = list(dict.fromkeys(chosen_before)) or list(sources.SUBJECTS)",
        "    pool = list(sources.SUBJECTS)",
        (
            f"{_OPPS}::test_no_private_name_path_or_thread_text_leaves_the_machine_in_a_public_search",
        ),
        "the subject read is one this project's research chose before",
    ),
    Mutant(
        "subject-from-every-project",
        "opportunities",
        "opportunities.py",
        "        for item in store.investigations(project)",
        "        for p in store.projects()\n        for item in store.investigations(p.key)",
        (
            f"{_OPPS}::test_no_private_name_path_or_thread_text_leaves_the_machine_in_a_public_search",
        ),
        "only this project's research counts for the subject it reads",
    ),
    Mutant(
        "subject-read-last-first",
        "opportunities",
        "opportunities.py",
        "    return min(pool, key=lambda subject: (last_read(subject), pool.index(subject)))",
        "    return min(pool, key=lambda subject: (-last_read(subject), pool.index(subject)))",
        (
            f"{_OPPS}::test_no_private_name_path_or_thread_text_leaves_the_machine_in_a_public_search",
        ),
        "the subject read longest ago comes first",
    ),
    Mutant(
        "summary-counts-reshapings-as-written",
        "opportunities",
        "opportunities.py",
        "        written = [row for row in self.rows if not row.reshaped_from]",
        "        written = list(self.rows)",
        (
            f"{_OPPS}::test_a_candidate_crossing_a_limit_is_refused_naming_it_and_its_reshaping_is_judged_again",
        ),
        "written counts the candidates read from the proposal",
    ),
    Mutant(
        "summary-counts-every-row-ended",
        "opportunities",
        "opportunities.py",
        '        ended = [row for row in self.rows if not row.reason.get("reshaped_into")]',
        "        ended = list(self.rows)",
        (
            f"{_OPPS}::test_a_candidate_crossing_a_limit_is_refused_naming_it_and_its_reshaping_is_judged_again",
        ),
        "how the candidates ended adds up to written; a reshaped one counts as its reshaping",
    ),
    Mutant(
        "wait-uncapped",
        "opportunities",
        "opportunities.py",
        "    at = stamp + min(RETRY_MAX_MS, RETRY_MS * 2 ** min(times - 1, 16))",
        "    at = stamp + RETRY_MS * 2 ** min(times - 1, 16)",
        (f"{_OPPS}::test_a_seat_that_stops_answering_half_way_stores_nothing_and_the_round_waits",),
        "the wait doubles up to a day",
    ),
    Mutant(
        "wait-two-hours",
        "opportunities",
        "opportunities.py",
        "RETRY_MS: Final[int] = 3_600_000",
        "RETRY_MS: Final[int] = 7_200_000",
        (f"{_OPPS}::test_a_seat_that_stops_answering_half_way_stores_nothing_and_the_round_waits",),
        "a round that could not finish waits an hour",
    ),
    Mutant(
        "wait-up-to-two-days",
        "opportunities",
        "opportunities.py",
        "RETRY_MAX_MS: Final[int] = 86_400_000",
        "RETRY_MAX_MS: Final[int] = 2 * 86_400_000",
        (f"{_OPPS}::test_a_seat_that_stops_answering_half_way_stores_nothing_and_the_round_waits",),
        "the wait doubles up to a day",
    ),
    Mutant(
        "round-every-day",
        "opportunities",
        "opportunities.py",
        "ROUND_EVERY_MS: Final[int] = 7 * 86_400_000",
        "ROUND_EVERY_MS: Final[int] = 1 * 86_400_000",
        (f"{_OPPS}::test_a_round_runs_once_a_week_never_with_a_full_queue_nor_an_unfinished_map",),
        "a round runs at most once in 7 days",
    ),
    Mutant(
        "next-ignores-the-wait",
        "opportunities",
        "opportunities.py",
        '        "next_ms": max(regular, deferred(store, project).get("at_ms", 0)),',
        '        "next_ms": regular,',
        (f"{_OPPS}::test_a_seat_that_stops_answering_half_way_stores_nothing_and_the_round_waits",),
        "next_ms says when the next round may run, also after one that could not finish",
    ),
    Mutant(
        "page-of-every-round",
        "opportunities",
        "opportunities.py",
        'candidates(store, project, round_id=str(last.get("id") or ""), limit=PAGE_ROWS)',
        "candidates(store, project, limit=PAGE_ROWS)",
        (
            f"{_OPPS}::test_the_round_is_researchs_second_kind_of_investigation_and_the_page_counts_it",
        ),
        "the page carries the newest round's candidates",
    ),
    Mutant(
        "page-in-written-order",
        "opportunities",
        "opportunities.py",
        "key=lambda r: (r.rank or 999, r.n)",
        "key=lambda r: r.n",
        (
            f"{_OPPS}::test_the_round_is_researchs_second_kind_of_investigation_and_the_page_counts_it",
        ),
        "the page carries the chosen first",
    ),
    Mutant(
        "page-of-switched-off-projects",
        "opportunities",
        "loop.py",
        '"opportunities": [opportunities.page(store, p.key) for p in enabled],',
        '"opportunities": [opportunities.page(store, p.key) for p in projects],',
        (
            f"{_OPPS}::test_the_round_is_researchs_second_kind_of_investigation_and_the_page_counts_it",
        ),
        "the page carries the newest round per project that is switched on",
    ),
    Mutant(
        "round-and-discovery-in-one-pass",
        "opportunities",
        "research.py",
        "        if await self.opportunities.step(project, threads, room=room):\n"
        "            return\n",
        "        await self.opportunities.step(project, threads, room=room)\n",
        (
            f"{_OPPS}::test_the_round_is_researchs_second_kind_of_investigation_and_the_page_counts_it",
        ),
        "a round takes the slot of a discovery",
    ),
    Mutant(
        "round-before-investigations",
        "opportunities",
        "research.py",
        "        for item in reversed(self.store.investigations(project.key, active=True)):\n",
        "        if await self.opportunities.step(project, threads, room=room):\n"
        "            return\n"
        "        for item in reversed(self.store.investigations(project.key, active=True)):\n",
        (f"{_OPPS}::test_the_round_waits_while_research_has_a_step_or_an_idea_to_take",),
        "a round runs only when no investigation has a step to take",
    ),
    Mutant(
        "round-before-ideas",
        "opportunities",
        "research.py",
        "        for proposal in self.store.proposals(",
        "        if await self.opportunities.step(project, threads, room=room):\n"
        "            return\n"
        "        for proposal in self.store.proposals(",
        (f"{_OPPS}::test_the_round_waits_while_research_has_a_step_or_an_idea_to_take",),
        "a round runs only when no waiting idea is to be adopted",
    ),
    Mutant(
        "round-ignores-the-persons-seats",
        "opportunities",
        "opportunities.py",
        "            occupied_seats=self.occupied_seats,\n            max_tokens=max_tokens,",
        "            occupied_seats=None,\n            max_tokens=max_tokens,",
        (f"{_OPPS}::test_with_no_free_seat_nothing_runs_and_nothing_fails",),
        "every call of a round yields to the person's own sessions",
    ),
    Mutant(
        "seat-taken-half-way-is-a-failure",
        "opportunities",
        "capacity.py",
        "            else:\n                deferred = True\n",
        "            else:\n                pass\n",
        (
            f"{_RESEARCH}::test_a_free_seat_that_gives_nothing_fails_even_while_another_is_the_persons",
        ),
        "when the person takes the seat half way the loop waits for them",
    ),
    Mutant(
        "seat-busy-before-is-a-failure",
        "opportunities",
        "capacity.py",
        "        if busy():\n            deferred = True\n            continue\n",
        "        if busy():\n            continue\n",
        (f"{_RESEARCH}::test_busy_seat_yields_to_the_person_and_another_seat_can_work",),
        "a seat that is the person's before the call makes the loop wait for them",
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
    # Round 2 of the opportunity round's verification: novelty, the page, the wiring.
    Mutant(
        "one-job-weighs-as-held-by-all",
        "opportunities",
        "capabilities.py",
        "    total = max(total, 2)\n",
        "",
        (
            f"{_OPPS}::test_a_restatement_is_a_duplicate_however_few_jobs_are_held_and_another_job_is_new",
            f"{_OPPS}::test_a_first_round_drops_a_restatement_of_its_own_first_candidate",
            f"{_OPPS}::test_a_restatement_of_the_only_capability_on_the_map_is_a_duplicate",
        ),
        "a restatement is a duplicate however few jobs it is measured against",
    ),
    Mutant(
        "ties-go-to-the-last-held",
        "opportunities",
        "opportunities.py",
        "                if score > best[2] or (score == best[2] and place < first):",
        "                if score >= best[2]:",
        (f"{_OPPS}::test_the_nearest_job_is_measured_by_the_words_that_name_a_job",),
        "of equally near jobs, the first held is the nearest",
    ),
    Mutant(
        "nearest-scores-every-job",
        "opportunities",
        "opportunities.py",
        "            if 2 * rest / (asked + rest) < best[2] - _EVEN:\n                break\n",
        "            if 2 * rest / (asked + rest) < best[2] - _EVEN:\n                pass\n",
        (
            f"{_OPPS}::test_the_nearest_is_the_one_scoring_every_job_finds_and_only_jobs_that_can_win_are_scored",
        ),
        "only jobs that can still be the nearest are scored",
    ),
    Mutant(
        "nearest-gives-up-too-soon",
        "opportunities",
        "opportunities.py",
        "            if 2 * rest / (asked + rest) < best[2] - _EVEN:",
        "            if rest / (asked + rest) < best[2] - _EVEN:",
        (
            f"{_OPPS}::test_the_nearest_is_the_one_scoring_every_job_finds_and_only_jobs_that_can_win_are_scored",
        ),
        "the nearest is the job that scoring every job would find",
    ),
    Mutant(
        "earlier-jobs-split-again",
        "opportunities",
        "opportunities.py",
        "        (str(key), str(job), frozenset(str(words).split()))",
        "        (str(key), str(job), capabilities._words(str(job)))",
        (f"{_OPPS}::test_earlier_candidates_are_read_with_their_words_and_never_split_again",),
        "an earlier candidate's job is split into words once, when it is stored",
    ),
    Mutant(
        "capability-without-area",
        "opportunities",
        "opportunities.py",
        '(entry.id, entry.job, capabilities._words(f"{entry.job} {entry.area}"))',
        "(entry.id, entry.job, capabilities._words(entry.job))",
        (f"{_OPPS}::test_a_capability_is_measured_by_its_job_and_its_area",),
        "a capability of the map is measured by its job and its area",
    ),
    Mutant(
        "one-index-for-map-and-candidates",
        "opportunities",
        "opportunities.py",
        "    before = JobIndex(earlier)\n",
        "    before = JobIndex([*earlier, *((e.id, e.job, capabilities._words(e.job))"
        " for e in current)])\n",
        (f"{_OPPS}::test_a_capability_is_measured_by_its_job_and_its_area",),
        "the map's entries are weighed among the map's, earlier candidates among the candidates'",
    ),
    Mutant(
        "earlier-distance-squared",
        "opportunities",
        "opportunities.py",
        "    to_earlier = 1.0 - near\n",
        "    to_earlier = 1.0 - near * near\n",
        (f"{_OPPS}::test_novelty_against_earlier_candidates_counts_their_distance_and_duplicates",),
        "the distance to an earlier candidate is 1 minus the score",
    ),
    Mutant(
        "earlier-duplicates-not-counted",
        "opportunities",
        "opportunities.py",
        '    return state != "refused" or _loads(reason, {}).get("code") == "limit"',
        '    return state not in ("refused", "duplicate")'
        ' or _loads(reason, {}).get("code") == "limit"',
        (f"{_OPPS}::test_novelty_against_earlier_candidates_counts_their_distance_and_duplicates",),
        "an earlier duplicate counts for novelty",
    ),
    Mutant(
        "evidence-refusals-count",
        "opportunities",
        "opportunities.py",
        '    return state != "refused" or _loads(reason, {}).get("code") == "limit"',
        '    return state != "refused" or _loads(reason, {}).get("code") != "unjudged"',
        (f"{_OPPS}::test_an_idea_refused_by_an_evidence_rule_or_left_unjudged_may_come_again",),
        "a candidate an evidence rule refused is no earlier candidate for novelty",
    ),
    Mutant(
        "charter-refusals-do-not-count",
        "opportunities",
        "opportunities.py",
        '    return state != "refused" or _loads(reason, {}).get("code") == "limit"',
        '    return state != "refused"',
        (f"{_OPPS}::test_an_idea_refused_by_an_evidence_rule_or_left_unjudged_may_come_again",),
        "a candidate the charter refused for crossing a limit counts for novelty",
    ),
    Mutant(
        "earlier-of-every-project",
        "opportunities",
        "opportunities.py",
        '"SELECT id, job, words, state, reason FROM opportunities WHERE project = ?"',
        '"SELECT id, job, words, state, reason FROM opportunities WHERE project = ? OR 1"',
        (f"{_OPPS}::test_each_project_has_its_own_week_its_own_wait_and_its_own_subjects",),
        "novelty is measured against the earlier candidates of the same project",
    ),
    Mutant(
        "state-by-the-unrounded-distance",
        "opportunities",
        "opportunities.py",
        "        if row.distance < MIN_DISTANCE:",
        "        if distance < MIN_DISTANCE:",
        (f"{_OPPS}::test_the_state_follows_the_distance_as_it_is_kept",),
        "a duplicate is one whose distance, as kept and shown, is below 0.4",
    ),
    Mutant(
        "unmeasured-distance-is-one",
        "opportunities",
        "opportunities.py",
        "    distance: float | None = None\n",
        "    distance: float | None = 1.0\n",
        (f"{_OPPS}::test_a_candidate_never_measured_carries_no_distance",),
        "a candidate that was never measured carries no distance",
    ),
    Mutant(
        "proposal-read-to-48-entries",
        "opportunities",
        "opportunities.py",
        "    for entry in rows if isinstance(rows, list) else []:",
        "    for entry in (rows if isinstance(rows, list) else [])[: ROUND_CANDIDATES * 2]:",
        (
            f"{_OPPS}::test_every_entry_of_a_proposal_is_read_six_kept_a_source_and_the_rest_counted",
        ),
        "every entry of the proposal is read: six kept per source, what cannot be read counted",
    ),
    Mutant(
        "unreadable-reshaping-leaves-all-out",
        "opportunities",
        "opportunities.py",
        "    if entries and not placed:\n"
        '        raise Unreadable("no entry of the reshaping names a refused candidate")\n',
        "",
        (
            f"{_OPPS}::test_a_reshaping_none_of_whose_entries_can_be_read_is_not_a_round",
            f"{_OPPS}::test_a_reshaping_whose_entries_name_no_refused_candidate_is_not_a_round",
        ),
        "a reshaping none of whose entries can be placed is not a round",
    ),
    Mutant(
        "reshaping-decline-unreadable",
        "opportunities",
        "opportunities.py",
        "    if entries and not placed:\n",
        "    if entries and not by_number:\n",
        (
            f"{_OPPS}::test_a_reshaping_declined_by_its_number_leaves_the_refusal_final_and_is_a_round",
        ),
        "a placed entry that leaves job and text empty, null or out declines: the refusal is final",
    ),
    Mutant(
        "reshaping-decline-counted",
        "opportunities",
        "opportunities.py",
        "        elif job or text or not all(",
        "        elif True or not all(",
        (
            f"{_OPPS}::test_a_reshaping_declined_by_its_number_leaves_the_refusal_final_and_is_a_round",
        ),
        "a declined reshaping is no unreadable entry",
    ),
    Mutant(
        "reshaping-one-of-two-declines",
        "opportunities",
        "opportunities.py",
        "        elif job or text or not all(",
        "        elif not all(",
        (
            f"{_OPPS}::test_a_reshaping_entry_neither_a_reshaping_nor_a_decline_is_counted_and_final",
        ),
        "a placed entry with a job without a text, or the reverse, is counted as unreadable",
    ),
    Mutant(
        "reshaping-malformed-not-counted",
        "opportunities",
        "opportunities.py",
        "            work.unreadable += 1  # neither a reshaping nor a decline\n",
        "            pass\n",
        (
            f"{_OPPS}::test_a_reshaping_entry_neither_a_reshaping_nor_a_decline_is_counted_and_final",
        ),
        "a placed entry that is neither a reshaping nor a decline is counted as unreadable",
    ),
    Mutant(
        "reshaping-unplaced-not-counted",
        "opportunities",
        "opportunities.py",
        "            work.unreadable += 1\n            continue\n",
        "            continue\n",
        (
            f"{_OPPS}::test_a_reshaping_entry_neither_a_reshaping_nor_a_decline_is_counted_and_final",
        ),
        "an entry of the reshaping placed by no number is counted as unreadable",
    ),
    Mutant(
        "reshaping-placed-by-text-number",
        "opportunities",
        "opportunities.py",
        '        number = _number(entry.get("candidate")) if isinstance(entry, dict) else None\n',
        '        number = int(str(entry.get("candidate"))) if isinstance(entry, dict) else None\n',
        (
            f"{_OPPS}::test_a_reshaping_none_of_whose_entries_can_be_read_is_not_a_round",
            f"{_OPPS}::test_a_reshaping_whose_entries_name_no_refused_candidate_is_not_a_round",
        ),
        "an entry is placed by a plain integer only, never a number written as text",
    ),
    Mutant(
        "duplicate-reason-without-distance",
        "opportunities",
        "opportunities.py",
        'row.reason = {"code": "duplicate", **near, "distance": row.distance}',
        'row.reason = {"code": "duplicate", **near}',
        (f"{_OPPS}::test_the_page_carries_every_field_of_a_candidate",),
        "a duplicate's reason names what it restates and its distance",
    ),
    Mutant(
        "page-without-reshaped-from",
        "opportunities",
        "opportunities.py",
        '            "reshaped_from": self.reshaped_from,\n',
        "",
        (f"{_OPPS}::test_the_page_carries_every_field_of_a_candidate",),
        "each candidate on the page has reshaped_from",
    ),
    Mutant(
        "page-without-evidence",
        "opportunities",
        "opportunities.py",
        '            "evidence": [dict(item) for item in self.evidence],\n',
        "",
        (f"{_OPPS}::test_the_page_carries_every_field_of_a_candidate",),
        "each candidate on the page has its evidence",
    ),
    Mutant(
        "page-rest-reversed",
        "opportunities",
        "opportunities.py",
        "sorted(rows, key=lambda r: (r.rank or 999, r.n))",
        "sorted(rows, key=lambda r: (r.rank or 999, -r.n))",
        (f"{_OPPS}::test_the_page_lists_every_ranked_candidate_by_rank_then_the_rest_as_written",),
        "the page lists every ranked candidate by rank, then the rest in the order written",
    ),
    Mutant(
        "why-uncut",
        "opportunities",
        "opportunities.py",
        '(level, inv.text_field(row, "why", WHY_CHARS))',
        '(level, inv.text_field(row, "why", 100_000))',
        (f"{_OPPS}::test_a_reason_keeps_240_characters_and_a_need_names_8_refs_not_the_persons",),
        "240 characters of a judgement's reason are kept",
    ),
    Mutant(
        "need-foreign-refs-uncapped",
        "opportunities",
        "opportunities.py",
        '"refs": foreign[:MAX_REFS]}',
        '"refs": foreign}',
        (f"{_OPPS}::test_a_reason_keeps_240_characters_and_a_need_names_8_refs_not_the_persons",),
        "a refused need names up to 8 of the refs that are not the person's",
    ),
    Mutant(
        "proposal-not-shown-the-limits",
        "opportunities",
        "opportunities.py",
        '                    "limits": limits,\n',
        '                    "limits": [],\n',
        (
            f"{_OPPS}::test_the_proposal_is_shown_the_whole_charter_and_the_maps_jobs_with_their_area",
        ),
        "the proposal is shown the charter's limits",
    ),
    Mutant(
        "proposal-not-shown-what-it-is-not",
        "opportunities",
        "opportunities.py",
        '                    "not": lines.get("not") or [],',
        '                    "not": [],',
        (
            f"{_OPPS}::test_the_proposal_is_shown_the_whole_charter_and_the_maps_jobs_with_their_area",
        ),
        "the proposal is shown what the charter says the project is not",
    ),
    Mutant(
        "proposal-not-shown-the-areas",
        "opportunities",
        "opportunities.py",
        '{"ref": f"map:{entry.id}", "job": entry.job, "area": entry.area}',
        '{"ref": f"map:{entry.id}", "job": entry.job}',
        (
            f"{_OPPS}::test_the_proposal_is_shown_the_whole_charter_and_the_maps_jobs_with_their_area",
        ),
        "the proposal is shown the map's current jobs by area",
    ),
    Mutant(
        "failing-search-ends-the-round",
        "opportunities",
        "opportunities.py",
        '            logger.info("folio: public sources unreadable ({})", type(exc).__name__)\n'
        "            return {}\n",
        "            raise\n",
        (f"{_OPPS}::test_a_public_search_that_fails_leaves_the_other_sources_to_run",),
        "a public search that fails gives no reading; the other sources still run",
    ),
    Mutant(
        "last-judgement-budget-for-a-full-call",
        "opportunities",
        "opportunities.py",
        "max_tokens=ANSWER_BASE_TOKENS + CHECK_TOKENS_PER_PAIR * len(batch) * len(limits),",
        "max_tokens=ANSWER_BASE_TOKENS + CHECK_TOKENS_PER_PAIR * per_call * len(limits),",
        (f"{_OPPS}::test_a_last_judgement_call_of_fewer_candidates_has_a_budget_for_those_only",),
        "each judgement call has a budget sized to what it is asked",
    ),
    Mutant(
        "round-of-every-project",
        "opportunities",
        "opportunities.py",
        '    return f"opportunities.{kind}.{project}"',
        '    return f"opportunities.{kind}." + (project if kind != "round" else "")',
        (f"{_OPPS}::test_each_project_has_its_own_week_its_own_wait_and_its_own_subjects",),
        "at most one round in 7 days per project",
    ),
    Mutant(
        "wait-of-every-project",
        "opportunities",
        "opportunities.py",
        '    return f"opportunities.{kind}.{project}"',
        '    return f"opportunities.{kind}." + (project if kind != "retry" else "")',
        (f"{_OPPS}::test_each_project_has_its_own_week_its_own_wait_and_its_own_subjects",),
        "a round of a project that could not finish makes that project wait",
    ),
    Mutant(
        "subjects-of-every-project",
        "opportunities",
        "opportunities.py",
        '    return f"opportunities.{kind}.{project}"',
        '    return f"opportunities.{kind}." + (project if kind != "subjects" else "")',
        (f"{_OPPS}::test_each_project_has_its_own_week_its_own_wait_and_its_own_subjects",),
        "a project reads the public subject it read longest ago",
    ),
    Mutant(
        "call-waits-two-minutes-whatever-its-budget",
        "opportunities",
        "capacity.py",
        "brain.ask_seat(seat, system, prompt, max_tokens=max_tokens, timeout_s=timeout_s)",
        "brain.ask_seat(seat, system, prompt, max_tokens=max_tokens)",
        (f"{_OPPS}::test_a_round_finishes_on_a_slow_local_model_and_waits_when_it_stops",),
        "every call may take what a slow local model needs for its prompt and its budget",
    ),
    Mutant(
        "call-time-reaches-only-the-wait",
        "opportunities",
        "capacity.py",
        "brain.ask_seat(seat, system, prompt, max_tokens=max_tokens, timeout_s=timeout_s)",
        "asyncio.wait_for(brain.ask_seat(seat, system, prompt, max_tokens=max_tokens), timeout_s)",
        (f"{_RESEARCH}::test_the_time_a_call_may_take_travels_with_it_to_the_seat",),
        "that time travels with the call to every seat, so no seat gives up earlier",
    ),
    Mutant(
        "call-time-without-the-answer",
        "opportunities",
        "capacity.py",
        "    return brain.TIMEOUT_S + read + max_tokens / SLOW_WRITE_TOKENS_PER_S",
        "    return brain.TIMEOUT_S + read",
        (f"{_OPPS}::test_a_round_finishes_on_a_slow_local_model_and_waits_when_it_stops",),
        "a call's time has room for writing its whole budget at the slowest rate",
    ),
    Mutant(
        "research-without-the-persons-seats",
        "opportunities",
        "loop.py",
        "        self._research = research.Research(deps, occupied_seats=occupied_seats)",
        "        self._research = research.Research(deps)",
        (
            f"{_OPPS}::test_the_loop_hands_the_round_the_persons_seats_the_room_in_the_queue_and_threads",
        ),
        "with no free seat nothing runs: the person's own sessions keep the round off a seat",
    ),
    Mutant(
        "round-without-the-persons-seats",
        "opportunities",
        "research.py",
        "deps, read=lambda subject: self.read(subject), occupied_seats=occupied_seats",
        "deps, read=lambda subject: self.read(subject), occupied_seats=None",
        (
            f"{_OPPS}::test_the_loop_hands_the_round_the_persons_seats_the_room_in_the_queue_and_threads",
        ),
        "with no free seat nothing runs: research gives the round the person's seats",
    ),
    Mutant(
        "round-ignores-the-queue",
        "opportunities",
        "research.py",
        "        if await self.opportunities.step(project, threads, room=room):",
        "        if await self.opportunities.step(project, threads, room=8):",
        (
            f"{_OPPS}::test_the_loop_hands_the_round_the_persons_seats_the_room_in_the_queue_and_threads",
        ),
        "a round never runs while the build queue is full",
    ),
    Mutant(
        "round-without-the-threads",
        "opportunities",
        "research.py",
        "        if await self.opportunities.step(project, threads, room=room):",
        "        if await self.opportunities.step(project, [], room=room):",
        (
            f"{_OPPS}::test_the_loop_hands_the_round_the_persons_seats_the_room_in_the_queue_and_threads",
        ),
        "the need source is shown the person's own coding threads in the project",
    ),
    Mutant(
        "charter-read-on-the-loop",
        "opportunities",
        "opportunities.py",
        "        lines = await asyncio.to_thread(charter.in_force, self.store.path, project.key)",
        "        lines = charter.in_force(self.store.path, project.key)",
        (
            f"{_OPPS}::test_the_charter_the_seats_the_wait_the_counted_requests_and_github_are_read_off_the_loop",
        ),
        "everything a round reads of folio.db runs off the event loop",
    ),
    Mutant(
        "wait-written-on-the-loop",
        "opportunities",
        "opportunities.py",
        "            until = await asyncio.to_thread(defer, self.store, project.key, now_ms())",
        "            until = defer(self.store, project.key, now_ms())",
        (
            f"{_OPPS}::test_the_charter_the_seats_the_wait_the_counted_requests_and_github_are_read_off_the_loop",
        ),
        "everything a round writes to folio.db runs off the event loop",
    ),
    Mutant(
        "seats-probed-on-the-loop",
        "opportunities",
        "opportunities.py",
        "        if not await asyncio.to_thread(self.seat_free):",
        "        if not self.seat_free():",
        (
            f"{_OPPS}::test_the_charter_the_seats_the_wait_the_counted_requests_and_github_are_read_off_the_loop",
        ),
        "whether a seat is free is asked off the event loop",
    ),
    Mutant(
        "counted-requests-read-on-the-loop",
        "opportunities",
        "opportunities.py",
        "            noticed = await asyncio.to_thread(self.noticed)",
        "            noticed = self.noticed()",
        (
            f"{_OPPS}::test_the_charter_the_seats_the_wait_the_counted_requests_and_github_are_read_off_the_loop",
        ),
        "the requests the self-build loop counted are read off the event loop",
    ),
    Mutant(
        "github-read-on-the-loop",
        "opportunities",
        "opportunities.py",
        "                snap = await asyncio.to_thread(host.snapshot, project.repo)",
        "                snap = host.snapshot(project.repo)",
        (
            f"{_OPPS}::test_the_charter_the_seats_the_wait_the_counted_requests_and_github_are_read_off_the_loop",
        ),
        "the person's issues are read off the event loop",
    ),
    Mutant(
        "earlier-table-loses-its-words",
        "opportunities",
        "opportunities.py",
        '        conn.executemany(\n            "UPDATE opportunities SET words = ? WHERE id = ?",',
        '        (\n            "UPDATE opportunities SET words = ? WHERE id = ?",',
        (f"{_OPPS}::test_a_table_an_earlier_build_wrote_keeps_its_rows_with_their_words",),
        "a table an earlier build wrote keeps its rows, each with the words of its job",
    ),
    Mutant(
        "earlier-table-keeps-a-distance-never-measured",
        "opportunities",
        "opportunities.py",
        "UPDATE opportunities SET distance = NULL WHERE state = 'refused'",
        "UPDATE opportunities SET distance = NULL WHERE 0",
        (f"{_OPPS}::test_a_table_an_earlier_build_wrote_keeps_its_rows_with_their_words",),
        "a candidate never measured carries no distance, also in a table an earlier build wrote",
    ),
    # Round 4 of the opportunity round's verification: ties, the round's own index, the
    # rebuild, a call's time, which refusals count, the map's weights, the page's wait.
    Mutant(
        "nearest-keeps-the-first-scored-of-equals",
        "opportunities",
        "opportunities.py",
        "                if score > best[2] or (score == best[2] and place < first):",
        "                if score > best[2]:",
        (
            f"{_OPPS}::test_of_equally_near_jobs_the_first_held_is_the_nearest_whichever_word_reaches_it",
        ),
        "of equally near jobs the first held is the nearest, whichever word reaches it first",
    ),
    Mutant(
        "nearest-stops-at-a-tie",
        "opportunities",
        "opportunities.py",
        "            if 2 * rest / (asked + rest) < best[2] - _EVEN:",
        "            if 2 * rest / (asked + rest) <= best[2]:",
        (
            f"{_OPPS}::test_of_equally_near_jobs_the_first_held_is_the_nearest_whichever_word_reaches_it",
        ),
        "a job that can still tie the best is scored, so the first held of equals is found",
    ),
    Mutant(
        "nearest-rounding-stops-a-tie",
        "opportunities",
        "opportunities.py",
        "_EVEN: Final[float] = 1e-12",
        "_EVEN: Final[float] = -1e-9",
        (
            f"{_OPPS}::test_of_equally_near_jobs_the_first_held_is_the_nearest_whichever_word_reaches_it",
        ),
        "a bound below the best by rounding alone still scores a job that could tie it",
    ),
    Mutant(
        "same-round-held-by-its-text",
        "opportunities",
        "opportunities.py",
        "        before.add(row.id, row.job, capabilities._words(row.job))",
        "        before.add(row.id, row.job, capabilities._words(row.text))",
        (f"{_OPPS}::test_a_candidate_of_the_round_is_held_by_its_job_not_its_text",),
        "a candidate that passed earlier in the same round is weighed by its job",
    ),
    Mutant(
        "rebuild-outside-a-transaction",
        "opportunities",
        "opportunities.py",
        '    conn.execute("BEGIN")\n    with conn:\n',
        "    with conn:\n",
        (
            f"{_OPPS}::test_a_rebuild_that_fails_half_way_leaves_the_earlier_table_whole_and_runs_again",
        ),
        "a table an earlier build wrote is rebuilt in one transaction, every row kept",
    ),
    Mutant(
        "call-time-of-one-budget",
        "opportunities",
        "capacity.py",
        "    timeout_s = seconds_for(system, prompt, max_tokens)\n",
        "    timeout_s = seconds_for(system, prompt, 1_500)\n",
        (f"{_OPPS}::test_each_call_may_take_the_time_its_own_prompt_and_budget_need",),
        "a call may take the time the slowest seat needs to write its whole budget",
    ),
    Mutant(
        "inverting-a-limit-counts-for-novelty",
        "opportunities",
        "opportunities.py",
        '    return state != "refused" or _loads(reason, {}).get("code") == "limit"',
        '    return state != "refused"'
        ' or _loads(reason, {}).get("code") in ("limit", "invert_limit")',
        (f"{_OPPS}::test_an_idea_refused_by_any_evidence_rule_may_come_again",),
        "one an evidence rule refused, inverting a limit among them, may come again",
    ),
    Mutant(
        "refusal-counted-by-its-words",
        "opportunities",
        "opportunities.py",
        '    return state != "refused" or _loads(reason, {}).get("code") == "limit"',
        '    return state != "refused" or "limit" in str(reason)',
        (f"{_OPPS}::test_an_idea_refused_by_any_evidence_rule_may_come_again",),
        "only a refusal for crossing a hard limit counts, whatever else its reason names",
    ),
    Mutant(
        "page-next-zero-once-the-wait-passed",
        "opportunities",
        "opportunities.py",
        '        "next_ms": max(regular, deferred(store, project).get("at_ms", 0)),\n',
        '        "next_ms": 0 if not last and due(store, project, now_ms())'
        ' else max(regular, deferred(store, project).get("at_ms", 0)),\n',
        (f"{_OPPS}::test_the_page_gives_the_earliest_time_the_next_round_may_run",),
        "next_ms is the earliest time the next round may run, 0 only while none ran or waited",
    ),
    Mutant(
        "refusal-keeps-only-the-first-limit",
        "opportunities",
        "opportunities.py",
        '        "limits": [limits[i - 1] for i, _why in verdict.crosses],',
        '        "limits": [limits[verdict.crosses[0][0] - 1]],',
        (
            f"{_OPPS}::test_a_candidate_crossing_two_limits_is_refused_naming_both_and_reshaped_around_both",
        ),
        "a refused candidate keeps all crossed in reason.limits",
    ),
    Mutant(
        "refusal-names-the-last-limit",
        "opportunities",
        "opportunities.py",
        '        "limit": limits[verdict.crosses[0][0] - 1],',
        '        "limit": limits[verdict.crosses[-1][0] - 1],',
        (
            f"{_OPPS}::test_a_candidate_crossing_two_limits_is_refused_naming_both_and_reshaped_around_both",
        ),
        "a refused candidate names the first limit it crosses (reason.limit)",
    ),
    Mutant(
        "refusal-reason-of-the-first-crossing-only",
        "opportunities",
        "opportunities.py",
        '        "why": next((why for _i, why in verdict.crosses if why), ""),',
        '        "why": verdict.crosses[0][1],',
        (
            f"{_OPPS}::test_a_candidate_crossing_two_limits_is_refused_naming_both_and_reshaped_around_both",
        ),
        "a refusal for a limit says why: the first reason the judgement gave",
    ),
    Mutant(
        "refusal-notes-nothing-unanswered",
        "opportunities",
        "opportunities.py",
        '    if unanswered:\n        row.reason["unanswered"] = unanswered\n',
        '    row.reason["unanswered"] = unanswered\n',
        (
            f"{_OPPS}::test_a_candidate_crossing_two_limits_is_refused_naming_both_and_reshaped_around_both",
        ),
        "a refusal for a limit notes any limit left unanswered, and none when none was",
    ),
    Mutant(
        "reshaping-shown-one-limit",
        "opportunities",
        "opportunities.py",
        '                        "limits": row.reason["limits"],',
        '                        "limits": [row.reason["limit"]],',
        (
            f"{_OPPS}::test_a_candidate_crossing_two_limits_is_refused_naming_both_and_reshaped_around_both",
        ),
        "the reshaping is asked for the same job without crossing every limit it crossed",
    ),
    Mutant(
        "invert-of-principle-true",
        "opportunities",
        "opportunities.py",
        '        inverts = _number(entry.get("inverts"))',
        '        inverts = entry.get("inverts") if isinstance(entry.get("inverts"), int) else None',
        (f"{_OPPS}::test_a_json_true_is_never_read_as_the_number_1",),
        "an invert names a principle by its number; true is no number",
    ),
    Mutant(
        "verdict-of-candidate-true",
        "opportunities",
        "opportunities.py",
        '        number, rows = _number(entry.get("candidate")), entry.get("limits")',
        '        number, rows = (entry.get("candidate") if isinstance(entry.get("candidate"), int)'
        ' else None), entry.get("limits")',
        (f"{_OPPS}::test_a_json_true_is_never_read_as_the_number_1",),
        "a verdict of a candidate named by anything but a plain integer is unanswered",
    ),
    Mutant(
        "verdict-of-limit-true",
        "opportunities",
        "opportunities.py",
        '            limit = _number(row.get("limit")) if isinstance(row, dict) else None',
        '            limit = (row.get("limit") if isinstance(row.get("limit"), int) else None)'
        " if isinstance(row, dict) else None",
        (f"{_OPPS}::test_a_json_true_is_never_read_as_the_number_1",),
        "a verdict of a limit named by anything but a plain integer is unanswered",
    ),
    Mutant(
        "subject-counts-from-its-first-reading",
        "opportunities",
        "opportunities.py",
        "        return max((i for i, s in enumerate(read) if s == subject), default=-1)",
        "        return min((i for i, s in enumerate(read) if s == subject), default=-1)",
        (
            f"{_OPPS}::test_week_by_week_the_subject_read_longest_ago_comes_next_by_its_last_reading",
        ),
        "an outside round reads the subject read longest ago first",
    ),
    Mutant(
        "call-time-without-the-reading",
        "opportunities",
        "capacity.py",
        "    return brain.TIMEOUT_S + read + max_tokens / SLOW_WRITE_TOKENS_PER_S",
        "    return brain.TIMEOUT_S + max_tokens / SLOW_WRITE_TOKENS_PER_S",
        (f"{_OPPS}::test_a_round_finishes_on_a_slow_local_model_and_waits_when_it_stops",),
        "a call's time has room for reading its prompt at the slowest rate",
    ),
    Mutant(
        "folio-worktree-threads-are-needs",
        "opportunities",
        "library.py",
        "        if moved < cutoff or not where or FOLIO_WORKTREE in where:",
        "        if moved < cutoff or not where:",
        (f"{_OPPS}::test_a_coding_thread_in_a_worktree_folio_made_is_no_need_of_the_person",),
        "the person's own coding threads in the project; Folio's own never count",
    ),
    Mutant(
        "reshape-asked-when-nothing-crossed",
        "opportunities",
        "opportunities.py",
        "        if not refused:\n            return kept\n        answer = await self.ask(",
        "        answer = await self.ask(",
        (f"{_OPPS}::test_a_round_finishes_on_a_slow_local_model_and_waits_when_it_stops",),
        "a round in which nothing crosses a limit is two calls; one reshapes only what crossed",
    ),
    Mutant(
        "first-refusal-final",
        "opportunities",
        "opportunities.py",
        "                _refuse(row, verdict, limits, final=False)",
        "                _refuse(row, verdict, limits, final=True)",
        (
            f"{_OPPS}::test_a_candidate_crossing_a_limit_is_refused_naming_it_and_its_reshaping_is_judged_again",
        ),
        "only a second refusal is final (reason.final); the first is reshaped",
    ),
    Mutant(
        "second-refusal-not-final",
        "opportunities",
        "opportunities.py",
        "            else:\n                _refuse(row, verdict, limits, final=True)\n"
        "        return kept",
        "            else:\n                _refuse(row, verdict, limits, final=False)\n"
        "        return kept",
        (f"{_OPPS}::test_a_second_refusal_is_final",),
        "a second refusal is final (reason.final)",
    ),
    Mutant(
        "missing-reshaping-not-final",
        "opportunities",
        "opportunities.py",
        '            original.reason["final"] = True'
        "  # no reshaping came back: the refusal stands\n",
        "            pass\n",
        (f"{_OPPS}::test_a_reshaping_that_does_not_come_back_leaves_the_refusal_final",),
        "a refusal whose reshaping the answer left out is final",
    ),
    Mutant(
        "judgement-without-limits",
        "opportunities",
        "opportunities.py",
        "        if not rows or not limits:\n            return rows\n",
        "        if not rows:\n            return rows\n",
        (f"{_OPPS}::test_a_charter_without_limits_needs_no_judgement",),
        "a charter without limits needs no judgement",
    ),
    Mutant(
        "spread-move-before-source",
        "opportunities",
        "opportunities.py",
        "                c.source in seen_sources,\n                c.move in seen_moves,\n",
        "                c.move in seen_moves,\n                c.source in seen_sources,\n",
        (f"{_OPPS}::test_spread_comes_first_and_no_two_top_candidates_share_a_source_and_move",),
        "after a new source and move, a new source ranks before a new move",
    ),
    Mutant(
        "proposal-call-not-counted",
        "opportunities",
        "opportunities.py",
        '        work.calls += 1\n        if not isinstance(raw.get("candidates"), list):',
        '        if not isinstance(raw.get("candidates"), list):',
        (
            f"{_OPPS}::test_a_candidate_crossing_a_limit_is_refused_naming_it_and_its_reshaping_is_judged_again",
        ),
        "the round's summary counts the model calls made",
    ),
    Mutant(
        "limits-drift-from-the-docs",
        "opportunities",
        "opportunities.py",
        "PAGE_ROWS: Final[int] = 60",
        "PAGE_ROWS: Final[int] = 61",
        (f"{_OPPS}::test_the_numbers_are_the_ones_docs_folio_md_states",),
        "the limits fixed in code are the ones docs/folio.md states",
    ),
    Mutant(
        "map-weighs-one-entry-alone",
        "map",
        "capabilities.py",
        "            return weight(held.get(word, 0), total)\n",
        "            return math.log(1 + (total - held.get(word, 0) + 0.5)"
        " / (held.get(word, 0) + 0.5))\n",
        (f"{_MAP}::test_one_entry_alone_is_weighed_as_one_of_two",),
        "N counts as at least 2: one entry alone is weighed as one of two",
    ),
    Mutant(
        "map-counts-one-entry-more",
        "map",
        "capabilities.py",
        "            return weight(held.get(word, 0), total)\n",
        "            return weight(held.get(word, 0), total + 1)\n",
        (f"{_MAP}::test_one_entry_alone_is_weighed_as_one_of_two",),
        "a word weighs by how many of the project's N entries hold it",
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

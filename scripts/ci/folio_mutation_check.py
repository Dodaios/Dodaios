#!/usr/bin/env python3
"""Prove that the Folio harness catches faults: every planted mutant must turn it red.

A harness that passes whatever the code does proves nothing. This check plants
each fault of a fixed list (:data:`MUTANTS`) in a temporary copy of
``dodaios/folio/``, runs the harness tests that guard that part of Folio
against the copy, and fails unless every mutant made them fail. Each mutant
covers one rule of the choice, the record, the goals, the lessons, the judge or
the feature bets (``docs/folio-verification.md``, "Adding a mutant").

The capability map (``capabilities.py``, ``reachable.py``) is not part of the
simulated world; its mutants (area ``map``) are judged by its own tests on real
git repositories, ``test_capabilities.py`` and ``test_reachable.py``.

Feature bets (``bets.py``) are judged by their own tests (area ``bets``),
``test_bets.py``: the stages on ``folio.db`` and one bet end to end on a project
that is not on GitHub, with real git and the scripted coding agent; and
``test_folio_github.py``, Folio's pull requests in GitHub's merge queue.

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
    "tests/unit/folio/test_bets.py",
    "tests/unit/folio/test_folio_github.py",
    "tests/unit/folio/test_folio_decisions.py",
    "scripts/ci/folio_mutation_check.py",
)
#: Two jobs keep a shared 4-core machine usable; a CI runner, which nothing else shares, runs
#: as many as it has cores (the gates job has 20 minutes for every gate).
JOBS = 2


def default_jobs() -> int:
    """Mutants at once when ``--jobs`` is not given: :data:`JOBS`, or every core on CI."""
    if os.environ.get("GITHUB_ACTIONS") == "true":
        return max(JOBS, os.cpu_count() or JOBS)
    return JOBS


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
#: Feature bets (``bets.py``): their own tests, on ``folio.db`` and once end to end.
_BETS = "tests/unit/folio/test_bets.py"
#: A run in review, and a stopped prototype, whose folder git cannot read (#2359).
_UNREAD_RUN = "test_a_local_run_in_review_whose_folder_git_cannot_read_is_closed_after_a_day"
_UNREAD_PROTOTYPE = (
    "test_a_stopped_local_prototype_whose_folder_git_cannot_read_is_watched_for_a_day"
)
#: Folio's pull requests on GitHub, the merge queue among them.
_GITHUB = "tests/unit/folio/test_folio_github.py"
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
    #: or ``bets`` (feature bets).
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
    # ------------------------------------------------------------ bets
    Mutant(
        "bet-case-without-replaces-or-ends",
        "bets",
        "bets.py",
        '            raise Refused(f"bet_case_{key}")\n',
        '            if key not in ("replaces", "ends"):\n'
        '                raise Refused(f"bet_case_{key}")\n',
        (f"{_BETS}::test_a_case_without_what_it_replaces_or_what_ends_it_is_refused",),
        "a case without what it replaces or moves into, or without what would end it, is refused",
    ),
    Mutant(
        "bet-fourth-case-waits",
        "bets",
        "bets.py",
        "        if len(waiting) >= MAX_CASES:",
        "        if len(waiting) > MAX_CASES:",
        (f"{_BETS}::test_at_most_three_cases_wait_per_project",),
        "at most three cases wait per project",
    ),
    Mutant(
        "bet-two-past-the-case",
        "bets",
        "bets.py",
        "    if len(others) >= MAX_PAST_CASE:",
        "    if len(others) > MAX_PAST_CASE:",
        (f"{_BETS}::test_a_second_bet_cannot_pass_its_case_while_one_is_in_prototype_or_trial",),
        "a second bet cannot pass its case while one is in prototype or trial",
    ),
    Mutant(
        "bet-work-starts-by-itself",
        "bets",
        "loop.py",
        'proposal.source in ("person", "signal", bets.SOURCE):',
        'proposal.source in ("person", "signal"):',
        (f"{_BETS}::test_nothing_starts_by_itself",),
        "a bet's work waits for the person in every mode: nothing starts by itself",
    ),
    Mutant(
        "bet-measure-changes-in-trial",
        "bets",
        "bets.py",
        "BEGIN SELECT RAISE(ABORT, 'a trial keeps the measure it started with'); END;",
        "BEGIN SELECT 1; END;",
        (f"{_BETS}::test_the_measure_can_change_before_the_trial_and_never_after",),
        "the measure of a trial cannot be changed after the trial started",
    ),
    Mutant(
        "bet-ended-reopens",
        "bets",
        "bets.py",
        "BEGIN SELECT RAISE(ABORT, 'a bet that ended stays as it ended'); END;",
        "BEGIN SELECT 1; END;",
        (f"{_BETS}::test_a_bet_that_ended_stays_as_it_ended",),
        "a bet that ended stays as it ended; only a removal is taken back",
    ),
    Mutant(
        "bet-unused-trial-stays",
        "bets",
        "bets.py",
        '    bet.data.pop("unreadable", None)\n    _queue_removal(store, bet, run, stamp, say)\n',
        '    bet.data.pop("unreadable", None)\n',
        (f"{_BETS}::test_an_unused_trial_is_removed_by_its_prepared_work_with_the_counts",),
        "an unused trial is removed by the work prepared with its case",
    ),
    Mutant(
        "bet-removal-retried-forever",
        "bets",
        "bets.py",
        'if removal["tries"] < REMOVAL_TRIES:',
        "if True:",
        (f"{_BETS}::test_a_failed_removal_is_queued_again_then_waits",),
        "a removal that keeps failing waits for the person",
    ),
    Mutant(
        "bet-withdrawn-removal-still-runs",
        "bets",
        "bets.py",
        '                    store.update_proposal(proposal.id, state="superseded", note=note)\n',
        "                    store.update_proposal(proposal.id, note=note)\n",
        (f"{_BETS}::test_a_removal_not_started_yet_is_withdrawn",),
        "a removal taken back before it started never runs",
    ),
    Mutant(
        "bet-restore-never-lands",
        "bets",
        "bets.py",
        '        _end(store, bet, "kept", {**removed, "code": "restored"}, stamp)\n'
        "        return True\n",
        "        return False\n",
        (f"{_BETS}::test_a_removal_merged_can_be_taken_back",),
        "a removal that merged can be taken back",
    ),
    Mutant(
        "bet-prototype-merges",
        "bets",
        "bets.py",
        '        raise Refused("bet_prototype_never_merges")',
        "        return",
        (
            f"{_BETS}::test_a_prototype_is_run_in_mode_one_and_never_merged",
            f"{_BETS}::test_a_bet_from_case_to_removal_and_back_on_a_project_without_github",
        ),
        "a prototype is reviewed and never merged",
    ),
    Mutant(
        "bet-prototype-in-the-projects-mode",
        "bets",
        "bets.py",
        "        return dataclasses.replace(project, mode=1)",
        "        return project",
        (
            f"{_BETS}::test_a_prototype_is_run_in_mode_one_and_never_merged",
            f"{_BETS}::test_a_bet_from_case_to_removal_and_back_on_a_project_without_github",
        ),
        "a prototype's run is opened in mode 1, whatever the project's mode",
    ),
    Mutant(
        "bet-shelved-forgets-its-prototype",
        "bets",
        "bets.py",
        '        "code": code,\n        "branch": str(proto.get("branch") or ""),\n',
        '        "code": code,\n',
        (f"{_BETS}::test_a_shelved_prototype_keeps_its_branch_and_what_it_established",),
        "a shelved prototype keeps its branch",
    ),
    Mutant(
        "bet-measure-needs-github",
        "bets",
        "bets.py",
        '        return [f"refs/heads/{base}"]\n',
        "        return []\n",
        (f"{_BETS}::test_references_are_counted_by_git_beyond_the_landing",),
        "a trial is measured on a project that is not on GitHub",
    ),
    Mutant(
        "bet-zero-share-starts",
        "bets",
        "bets.py",
        "if k in offered and split[k] > 0]",
        "if k in offered]",
        (f"{_BETS}::test_a_share_of_zero_starts_nothing_and_no_discovery_runs",),
        "a share of zero starts nothing",
    ),
    Mutant(
        "bet-shares-not-weighed",
        "bets",
        "bets.py",
        "        best = max(open_shares, key=lambda k: (_behind(split, counted, k), "
        "-SHARE_KINDS.index(k)))",
        "        best = open_shares[0]",
        (f"{_BETS}::test_the_share_furthest_behind_starts_next",),
        "the share furthest behind its part starts next",
    ),
    Mutant(
        "bet-trial-days-ignored",
        "bets",
        "bets.py",
        '    trial["deadline_ms"] = landed + int(bet.measure["days"]) * DAY_MS\n',
        '    trial["deadline_ms"] = landed + MIN_TRIAL_DAYS * DAY_MS\n',
        (f"{_BETS}::test_the_trial_clock_starts_when_its_change_merged_and_runs_its_stated_days",),
        "a trial not used by its measure within the time its case states is removed",
    ),
    Mutant(
        "bet-clock-at-the-go",
        "bets",
        "bets.py",
        "    landed = max(run.updated_ms, bet.trial_ms)\n",
        "    landed = bet.trial_ms\n",
        (f"{_BETS}::test_the_trial_clock_starts_when_its_change_merged_and_runs_its_stated_days",),
        "a trial's days count from the moment its change landed, not from the person's go",
    ),
    Mutant(
        "bet-clock-at-the-pass",
        "bets",
        "bets.py",
        "    landed = max(run.updated_ms, bet.trial_ms)\n",
        "    landed = stamp\n",
        (f"{_BETS}::test_the_trial_clock_starts_when_its_change_merged_and_runs_its_stated_days",),
        "a trial's days count from the moment its change landed, not from when a pass saw it",
    ),
    Mutant(
        "bet-lands-in-review",
        "bets",
        "bets.py",
        '    if run.state != "merged":\n        return False\n    trial["run"] = run.id\n',
        '    if run.state not in ("merged", "review"):\n '
        '       return False\n    trial["run"] = run.id\n',
        (f"{_BETS}::test_the_trial_clock_starts_when_its_change_merged_and_runs_its_stated_days",),
        "a trial lands when its change merged, not while it waits in review",
    ),
    Mutant(
        "bet-one-at-a-time-ignores-removal",
        "bets",
        "bets.py",
        "    others = [b for b in bets(store, bet.project, stages=PAST_CASE) if b.id != bet.id]\n",
        '    others = [b for b in bets(store, bet.project, stages=("prototype", "trial"))'
        " if b.id != bet.id]\n",
        (f"{_BETS}::test_one_bet_at_a_time_counts_a_removal_and_a_restore",),
        "a second bet cannot get its prototype while another is in prototype, trial, removal"
        " or restore",
    ),
    Mutant(
        "bet-restore-skips-one-at-a-time",
        "bets",
        "bets.py",
        '        elif bet.stage == "removed":\n            _busy(store, bet)\n',
        '        elif bet.stage == "removed":\n            pass\n',
        (f"{_BETS}::test_one_bet_at_a_time_counts_a_removal_and_a_restore",),
        "at most one bet per project is past its case, a restore included",
    ),
    Mutant(
        "bet-unreadable-concludes",
        "bets",
        "bets.py",
        "    if used is None:\n        # Its use cannot be read",
        "    if used is None and False:\n        # Its use cannot be read",
        (f"{_BETS}::test_an_unreadable_use_at_the_end_concludes_nothing",),
        "when git cannot say, nothing is concluded and the bet waits",
    ),
    Mutant(
        "bet-last-day-throttled",
        "bets",
        "bets.py",
        "    if not last or (deadline and stamp >= deadline > last):\n",
        "    if not last:\n",
        (f"{_BETS}::test_the_last_day_is_always_read",),
        "git is asked at most once an hour; its last day is always read",
    ),
    Mutant(
        "bet-trial-never-merges",
        "bets",
        "bets.py",
        "        proposal is not None and proposal.source == SOURCE and proposal.kind "
        '== KINDS["prototype"]\n',
        "        proposal is not None and proposal.source == SOURCE\n",
        (
            f"{_BETS}::test_only_a_prototype_is_refused_a_merge",
            f"{_BETS}::test_a_trial_is_approved_and_merged_in_mode_one",
        ),
        "the trial merges like any other change of the project's mode; only a prototype never",
    ),
    Mutant(
        "bet-sealed-counted",
        "bets",
        "store.py",
        '" WHERE r.project = ? AND r.started_ms >= ? AND p.sealed = 0",',
        '" WHERE r.project = ? AND r.started_ms >= ? AND p.sealed >= 0",',
        (f"{_BETS}::test_what_the_person_sealed_is_not_counted",),
        "what the person sealed is not self-started and is not counted",
    ),
    Mutant(
        "bet-runs-outside-the-window",
        "bets",
        "store.py",
        "                (project, int(since_ms)),\n",
        "                (project, 0),\n",
        (
            f"{_BETS}::test_the_shares_are_held_over_seven_days",
            f"{_BETS}::test_the_shares_read_only_their_window",
        ),
        "the shares are held over the last 7 days",
    ),
    Mutant(
        "bet-discoveries-outside-the-window",
        "bets",
        "bets.py",
        "if isinstance(t, int) and t >= stamp - SHARE_WINDOW_MS]",
        "if isinstance(t, int)]",
        (f"{_BETS}::test_the_shares_are_held_over_seven_days",),
        "a discovery round counts against the bets share over the last 7 days",
    ),
    Mutant(
        "bet-shares-not-wired",
        "bets",
        "loop.py",
        "            for candidate in bets.within_shares(store,"
        " self._free(project, place, stamp), stamp)\n",
        "            for candidate in self._free(project, place, stamp)\n",
        (f"{_BETS}::test_folio_starts_nothing_from_a_share_of_zero",),
        "the next run Folio starts by itself comes from its shares; a share of 0 starts nothing",
    ),
    Mutant(
        "bet-closed-removal-hangs",
        "bets",
        "bets.py",
        '    if proposal.state in ("rejected", "closed", "discarded"):\n',
        '    if proposal.state in ("rejected",):\n',
        (f"{_BETS}::test_a_removal_turned_down_keeps_the_bet",),
        "a removal the person turns down in review, closes or discards keeps the bet",
    ),
    Mutant(
        "bet-stopped-work-hangs",
        "bets",
        "bets.py",
        '    return run is None or run.state not in ("building", "review", "merged")\n',
        "    return run is None\n",
        (
            f"{_BETS}::test_a_trial_the_person_stopped_and_discarded_ends_as_never_built",
            f"{_BETS}::test_a_prototype_the_person_stopped_and_discarded_is_shelved",
            f"{_BETS}::test_a_trial_stopped_and_discarded_at_folios_buttons_frees_the_project",
        ),
        "a trial the person stopped and discarded ends as never built, and frees the project",
    ),
    Mutant(
        "bet-trial-cannot-end",
        "bets",
        "bets.py",
        '        if _running(proposal, run):\n            raise Refused("bet_trial_running")\n',
        '        if True:\n            raise Refused("bet_trial_running")\n',
        (f"{_BETS}::test_the_person_can_end_a_trial_that_has_not_landed",),
        "the person can end a trial at any time",
    ),
    Mutant(
        "bet-landed-trial-cannot-end",
        "bets",
        "bets.py",
        '            _decided(bet, "end", stamp)\n'
        '            ended = {**_measured(bet), "code": "ended", "day": day}\n'
        "            _queue_removal(store, bet, run, stamp, say, ended)\n",
        '            raise Refused("bet_trial_running")\n',
        (f"{_BETS}::test_the_person_can_end_a_landed_trial_whose_use_cannot_be_read",),
        "the person can end a landed trial: its prepared removal is queued now",
    ),
    Mutant(
        "bet-merged-removal-withdrawn",
        "bets",
        "bets.py",
        '        if bet.stage == "removing":\n            if _merged(proposal, run):\n',
        '        if bet.stage == "removing":\n            if False:\n',
        (f"{_BETS}::test_a_removal_merged_before_a_pass_saw_it_is_reverted_when_taken_back",),
        "a removal that merged is taken back by a restore that reverts its commits",
    ),
    Mutant(
        "bet-restore-on-an-open-bet",
        "bets",
        "bets.py",
        '        else:\n            raise Refused("bet_not_removed")\n',
        "        else:\n            pass\n",
        (f"{_BETS}::test_only_a_removal_can_be_taken_back",),
        "only removed can move on, to restoring",
    ),
    Mutant(
        "bet-restore-ends-only-on-failure",
        "bets",
        "bets.py",
        '    if proposal.state in ("failed", "declined", "rejected",'
        ' "closed", "discarded", "superseded"):\n',
        '    if proposal.state in ("failed",):\n',
        (f"{_BETS}::test_a_restore_that_did_not_land_leaves_the_bet_removed",),
        "a restore that does not land leaves the bet removed, to be asked again",
    ),
    Mutant(
        "bet-charter-skipped-at-the-trial",
        "bets",
        "bets.py",
        "        _charter_check(bet.case, in_force, passed=True)\n        allow(bet, services)\n"
        "        prototype = _prototype_ready",
        "        allow(bet, services)\n        prototype = _prototype_ready",
        (f"{_BETS}::test_the_charter_decides_at_every_step_after_the_case",),
        "the charter decides what a bet needs, again at the go before the trial",
    ),
    Mutant(
        "bet-charter-skipped-at-an-edit",
        "bets",
        "bets.py",
        '        _charter_check(case, in_force, passed=bet.stage != "case")\n',
        "",
        (f"{_BETS}::test_the_charter_decides_at_every_step_after_the_case",),
        "a case edited after its go is checked against the charter again",
    ),
    Mutant(
        "bet-write-over-a-newer-one",
        "bets",
        "bets.py",
        '        " version = version + 1 WHERE id = ? AND version = ?",\n',
        '        " version = version + 1 WHERE id = ? AND ? >= 0",\n',
        (f"{_BETS}::test_a_use_reported_while_a_pass_reads_the_bet_is_kept",),
        "a use the person reports is never lost to a pass that read the bet before it",
    ),
    Mutant(
        "bet-work-without-its-bet",
        "bets",
        "bets.py",
        "    if store.add_asked_proposal(proposal, write)"
        " is None:  # this piece was queued before\n"
        '        raise Refused("bet_work_settled")\n',
        "    if store.add_proposal(proposal) is None:\n"
        '        raise Refused("bet_work_settled")\n'
        "    conn, lock = _db(store)\n"
        "    with lock, conn:\n"
        "        write(conn)\n",
        (
            f"{_BETS}::test_a_piece_of_work_and_its_bet_are_written_together",
            f"{_BETS}::test_a_restore_the_agent_declined_can_be_asked_again",
        ),
        "the work a decision queues and the bet are written together; the person may ask again",
    ),
    Mutant(
        "bet-names-a-gone-branch",
        "bets",
        "bets.py",
        "        if _branch_there(folder, branch)\n",
        "        if branch\n",
        (
            f"{_BETS}::test_a_later_prototype_is_never_told_of_a_branch_that_is_gone",
            f"{_BETS}::test_a_prototype_the_person_rejected_is_told_without_its_branch",
        ),
        "a later prototype is told of an earlier one's branch only while it is still there",
    ),
    Mutant(
        "bet-github-not-fetched",
        "bets",
        "bets.py",
        '        ["fetch", "--quiet", "origin", base], project.folder, timeout=FETCH_TIMEOUT_S\n',
        '        ["rev-parse", "--git-dir"], project.folder, timeout=FETCH_TIMEOUT_S\n',
        (f"{_BETS}::test_a_github_trial_is_counted_on_the_fetched_default_branch",),
        "a references measure counts on the default branch as it is on GitHub now",
    ),
    Mutant(
        "bet-use-on-references",
        "bets",
        "bets.py",
        '        if bet.stage != "trial" or bet.measure.get("kind") != "uses" or not landed:\n',
        '        if bet.stage != "trial" or not landed:\n',
        (f"{_BETS}::test_a_use_is_reported_only_on_a_measure_of_uses",),
        "a use the person reports counts only for a measure of uses",
    ),
    Mutant(
        "bet-shelved-while-building",
        "bets",
        "bets.py",
        '        if run is not None and run.state == "building":\n'
        '            raise Refused("bet_prototype_running")\n',
        "        if False:\n            pass\n",
        (f"{_BETS}::test_a_prototype_being_built_cannot_be_shelved_or_tried",),
        "a prototype being built is stopped at its run first, then shelved",
    ),
    Mutant(
        "bet-trial-decision-forgotten",
        "bets",
        "bets.py",
        '            _decided(bet, "trial", stamp)\n',
        "            pass\n",
        (f"{_BETS}::test_every_decision_is_recorded_with_its_time",),
        "the bet keeps the person's decisions with their time",
    ),
    Mutant(
        "bet-trial-days-unbounded",
        "bets",
        "bets.py",
        '    days = _count_field(raw.get("days"), MIN_TRIAL_DAYS, MAX_TRIAL_DAYS)\n',
        '    days = _count_field(raw.get("days"), MIN_TRIAL_DAYS, 10_000)\n',
        (f"{_BETS}::test_a_trial_is_one_to_two_months_long_at_most",),
        "trials of 7 to 60 days",
    ),
    Mutant(
        "bet-discovers-at-its-part",
        "bets",
        "bets.py",
        '    return _behind(split, starts(store, project, stamp), "bets") > 0\n',
        '    return _behind(split, starts(store, project, stamp), "bets") >= 0\n',
        (f"{_BETS}::test_a_discovery_round_counts_against_the_bets_share",),
        "a discovery round counts against the bets share: none runs while it is not behind",
    ),
    Mutant(
        "bet-ties-break-other-way",
        "bets",
        "bets.py",
        "key=lambda k: (_behind(split, counted, k), -SHARE_KINDS.index(k)))",
        "key=lambda k: (_behind(split, counted, k), SHARE_KINDS.index(k)))",
        (f"{_BETS}::test_a_tie_between_shares_goes_to_upkeep_then_improvement",),
        "a tie between shares goes to upkeep, then improvement, then bets",
    ),
    Mutant(
        "bet-prototype-pull-left-open",
        "bets",
        "bet_steps.py",
        '        if pull.state == "OPEN":\n',
        '        if pull.state == "NEVER":\n',
        (
            f"{_BETS}::test_a_prototype_kept_on_github_has_its_pull_request_closed_once_its"
            "_run_stopped",
        ),
        "when the person moves on, a prototype's pull request is closed",
    ),
    Mutant(
        "bet-prototype-closed-while-in-review",
        "bets",
        "bet_steps.py",
        "    if not await asyncio.to_thread(stop):\n        return  # a pass settled it m"
        "eanwhile: it ended as that pass found it\n    data = dict(run.data)\n    try:\n "
        "       await _see_end(deps, run)\n",
        "    try:\n        await _see_end(deps, run)\n    finally:\n        pass\n    if no"
        "t await asyncio.to_thread(stop):\n        return\n    data = dict(run.data)\n    tr"
        "y:\n        pass\n",
        (
            f"{_BETS}::test_a_prototype_kept_on_github_has_its_pull_request_closed_once_its"
            "_run_stopped",
        ),
        "a prototype's run is stopped before its pull request is closed, so its branch stays",
    ),
    Mutant(
        "bet-prototype-settled-after-it-stopped",
        "bets",
        "review.py",
        "    if not store.save_run_in(\n"
        '        run, _SETTLES, state=state, stage="done", corrected=corrected, **landed\n'
        "    ):\n"
        "        return\n",
        '    store.save_run(run, state=state, stage="done", corrected=corrected, **landed)\n',
        (f"{_BETS}::test_a_prototype_kept_for_the_trial_is_never_settled_as_closed",),
        "a prototype kept for the trial keeps its branch: a stale pass settles nothing",
    ),
    # ------------------------------------------------------------ bets, rule by rule
    Mutant(
        "bet-case-without-problem",
        "bets",
        "bets.py",
        '        text = _text(raw.get(key), MAX_FIELD_CHARS, f"bet_case_{key}")\n'
        "        if not text:\n",
        '        text = _text(raw.get(key), MAX_FIELD_CHARS, f"bet_case_{key}")\n'
        '        if not text and key != "problem":\n',
        (f"{_BETS}::test_every_field_of_the_case_is_needed",),
        "a case without its problem is refused",
    ),
    Mutant(
        "bet-case-without-audience",
        "bets",
        "bets.py",
        '        text = _text(raw.get(key), MAX_FIELD_CHARS, f"bet_case_{key}")\n'
        "        if not text:\n",
        '        text = _text(raw.get(key), MAX_FIELD_CHARS, f"bet_case_{key}")\n'
        '        if not text and key != "audience":\n',
        (f"{_BETS}::test_every_field_of_the_case_is_needed",),
        "a case without its audience is refused",
    ),
    Mutant(
        "bet-case-without-why-now",
        "bets",
        "bets.py",
        '        text = _text(raw.get(key), MAX_FIELD_CHARS, f"bet_case_{key}")\n'
        "        if not text:\n",
        '        text = _text(raw.get(key), MAX_FIELD_CHARS, f"bet_case_{key}")\n'
        '        if not text and key != "why_now":\n',
        (f"{_BETS}::test_every_field_of_the_case_is_needed",),
        "a case without its why now is refused",
    ),
    Mutant(
        "bet-case-without-proof",
        "bets",
        "bets.py",
        '        text = _text(raw.get(key), MAX_FIELD_CHARS, f"bet_case_{key}")\n'
        "        if not text:\n",
        '        text = _text(raw.get(key), MAX_FIELD_CHARS, f"bet_case_{key}")\n'
        '        if not text and key != "proof":\n',
        (f"{_BETS}::test_every_field_of_the_case_is_needed",),
        "a case without its proof is refused",
    ),
    Mutant(
        "bet-case-without-cost",
        "bets",
        "bets.py",
        '        text = _text(raw.get(key), MAX_FIELD_CHARS, f"bet_case_{key}")\n'
        "        if not text:\n",
        '        text = _text(raw.get(key), MAX_FIELD_CHARS, f"bet_case_{key}")\n'
        '        if not text and key != "cost":\n',
        (f"{_BETS}::test_every_field_of_the_case_is_needed",),
        "a case without its cost is refused",
    ),
    Mutant(
        "bet-case-without-surface",
        "bets",
        "bets.py",
        '        text = _text(raw.get(key), MAX_FIELD_CHARS, f"bet_case_{key}")\n'
        "        if not text:\n",
        '        text = _text(raw.get(key), MAX_FIELD_CHARS, f"bet_case_{key}")\n'
        '        if not text and key != "surface":\n',
        (f"{_BETS}::test_every_field_of_the_case_is_needed",),
        "a case without its surface is refused",
    ),
    Mutant(
        "bet-case-names-its-last-lack",
        "bets",
        "bets.py",
        "    for key in CASE_FIELDS:\n",
        "    for key in reversed(CASE_FIELDS):\n",
        (f"{_BETS}::test_a_refused_case_names_the_first_thing_it_lacks",),
        "a refused case names the first thing it lacks",
    ),
    Mutant(
        "bet-case-without-title",
        "bets",
        "bets.py",
        '    if not name:\n        raise Refused("bet_case_title")\n',
        '    if False:\n        raise Refused("bet_case_title")\n',
        (f"{_BETS}::test_a_case_says_everything_or_it_is_refused",),
        "a case without a title is refused",
    ),
    Mutant(
        "bet-case-new-place-unsaid",
        "bets",
        "bets.py",
        "    if not isinstance(new_place, bool):\n",
        "    if new_place is None:\n",
        (f"{_BETS}::test_a_case_says_everything_or_it_is_refused",),
        "a case says yes or no to a new top-level place",
    ),
    Mutant(
        "bet-case-any-switch",
        "bets",
        "bets.py",
        "not _SWITCH.fullmatch(switch.strip()):",
        "not switch.strip():",
        (f"{_BETS}::test_a_case_says_everything_or_it_is_refused",),
        "the switch is one name",
    ),
    Mutant(
        "bet-case-measure-of-zero",
        "bets",
        "bets.py",
        '_count_field(raw.get("at_least"), 1, MAX_AT_LEAST)',
        '_count_field(raw.get("at_least"), 0, MAX_AT_LEAST)',
        (f"{_BETS}::test_a_case_says_everything_or_it_is_refused",),
        "a measure of 1 to 1000",
    ),
    Mutant(
        "bet-case-services-uncapped",
        "bets",
        "bets.py",
        "len(services) > MAX_SERVICES:",
        "len(services) > 10_000:",
        (f"{_BETS}::test_a_case_names_at_most_eight_services_in_a_list",),
        "8 services at most",
    ),
    Mutant(
        "bet-case-services-a-word",
        "bets",
        "bets.py",
        "if not isinstance(services, list) or",
        "if not isinstance(services, (list, str)) or",
        (f"{_BETS}::test_a_case_names_at_most_eight_services_in_a_list",),
        "the services are a list",
    ),
    Mutant(
        "bet-case-cut-not-refused",
        "bets",
        "bets.py",
        '    if len(text) > limit:\n        raise Refused(f"{code}_too_long")\n    return text\n',
        "    return text[:limit]\n",
        (f"{_BETS}::test_a_case_longer_than_one_page_is_refused_never_cut",),
        "a case longer than its page is refused, never cut",
    ),
    Mutant(
        "bet-field-of-6000",
        "bets",
        "bets.py",
        "MAX_FIELD_CHARS: Final[int] = 600\n",
        "MAX_FIELD_CHARS: Final[int] = 6000\n",
        (f"{_BETS}::test_a_case_longer_than_one_page_is_refused_never_cut",),
        "600 characters per field",
    ),
    Mutant(
        "bet-title-of-1200",
        "bets",
        "bets.py",
        "MAX_TITLE_CHARS: Final[int] = 120\n",
        "MAX_TITLE_CHARS: Final[int] = 1200\n",
        (f"{_BETS}::test_a_case_longer_than_one_page_is_refused_never_cut",),
        "120 characters per title",
    ),
    Mutant(
        "bet-service-of-800",
        "bets",
        "bets.py",
        "MAX_SERVICE_CHARS: Final[int] = 80\n",
        "MAX_SERVICE_CHARS: Final[int] = 800\n",
        (f"{_BETS}::test_a_case_longer_than_one_page_is_refused_never_cut",),
        "80 characters per service",
    ),
    Mutant(
        "bet-name-of-one",
        "bets",
        "bets.py",
        "MIN_NAME_CHARS: Final[int] = 3\n",
        "MIN_NAME_CHARS: Final[int] = 1\n",
        (f"{_BETS}::test_a_references_measure_names_three_to_eighty_characters_on_one_line",),
        "a references name of 3 to 80 characters",
    ),
    Mutant(
        "bet-name-of-800",
        "bets",
        "bets.py",
        "MAX_NAME_CHARS: Final[int] = 80\n",
        "MAX_NAME_CHARS: Final[int] = 800\n",
        (f"{_BETS}::test_a_references_measure_names_three_to_eighty_characters_on_one_line",),
        "a references name of 3 to 80 characters",
    ),
    Mutant(
        "bet-trial-of-90-days",
        "bets",
        "bets.py",
        "MAX_TRIAL_DAYS: Final[int] = 60\n",
        "MAX_TRIAL_DAYS: Final[int] = 90\n",
        (f"{_BETS}::test_a_trial_is_one_to_two_months_long_at_most",),
        "trials of 7 to 60 days",
    ),
    Mutant(
        "bet-trial-of-3-days",
        "bets",
        "bets.py",
        "MIN_TRIAL_DAYS: Final[int] = 7\n",
        "MIN_TRIAL_DAYS: Final[int] = 3\n",
        (f"{_BETS}::test_a_trial_is_one_to_two_months_long_at_most",),
        "trials of 7 to 60 days",
    ),
    Mutant(
        "bet-measure-of-2000",
        "bets",
        "bets.py",
        "MAX_AT_LEAST: Final[int] = 1000\n",
        "MAX_AT_LEAST: Final[int] = 2000\n",
        (f"{_BETS}::test_a_trial_is_one_to_two_months_long_at_most",),
        "a measure of 1 to 1000",
    ),
    Mutant(
        "bet-cases-count-the-open-bets",
        "bets",
        "bets.py",
        '        waiting = [b for b in bets(store, project, stages=("case",))]\n',
        "        waiting = [b for b in bets(store, project, stages=OPEN)]\n",
        (f"{_BETS}::test_only_cases_count_against_the_three_that_wait",),
        "at most 3 cases wait; a bet past its case is not one of them",
    ),
    Mutant(
        "bet-ended-case-edited",
        "bets",
        "bets.py",
        '        if bet.stage not in ("case", "prototype"):\n'
        '            raise Refused("bet_ended")\n',
        "",
        (f"{_BETS}::test_each_decision_belongs_to_its_stage",),
        "a case is edited before its trial only (bet_ended)",
    ),
    Mutant(
        "bet-kept-reopens",
        "bets",
        "bets.py",
        "WHEN (OLD.stage IN ('kept', 'dropped', 'shelved')",
        "WHEN (OLD.stage IN ('dropped', 'shelved')",
        (f"{_BETS}::test_folio_db_keeps_every_end_and_lets_a_removal_move_only_to_its_restore",),
        "a bet that ended stays as it ended (folio.db refuses anything else)",
    ),
    Mutant(
        "bet-shelved-reopens",
        "bets",
        "bets.py",
        "WHEN (OLD.stage IN ('kept', 'dropped', 'shelved')",
        "WHEN (OLD.stage IN ('kept', 'dropped')",
        (f"{_BETS}::test_folio_db_keeps_every_end_and_lets_a_removal_move_only_to_its_restore",),
        "a bet that ended stays as it ended (folio.db refuses anything else)",
    ),
    Mutant(
        "bet-removed-moves-anywhere",
        "bets",
        "bets.py",
        "\n    OR (OLD.stage = 'removed' AND NEW.stage <> 'restoring')",
        "",
        (f"{_BETS}::test_folio_db_keeps_every_end_and_lets_a_removal_move_only_to_its_restore",),
        "only removed can move on, to restoring",
    ),
    Mutant(
        "bet-declined-trial-hangs",
        "bets",
        "bets.py",
        '    if run.state in ("failed", "declined", "closed"):\n'
        '        _end(store, bet, "shelved", {"code": "trial_not_built", "run": '
        "run.id}, stamp)\n",
        '    if run.state in ("failed",):\n'
        '        _end(store, bet, "shelved", {"code": "trial_not_built", "run": '
        "run.id}, stamp)\n",
        (f"{_BETS}::test_a_trial_that_was_not_built_is_shelved",),
        "a trial whose run fails, is declined or closed ends as never built",
    ),
    Mutant(
        "bet-declined-removal-hangs",
        "bets",
        "bets.py",
        '    elif proposal.state == "declined" and not removal.get("waits"):\n'
        '        removal["waits"] = "declined"\n',
        '    elif False:\n        removal["waits"] = "declined"\n',
        (f"{_BETS}::test_a_declined_removal_waits_for_the_person",),
        "a removal the agent declines waits for the person",
    ),
    Mutant(
        "bet-landing-read-as-zero",
        "bets",
        "bets.py",
        "        if baseline is None:  # git cannot say now: the landing is read again "
        "in an hour\n"
        "            _save(store, bet, stamp)\n"
        "            return False\n",
        "        if baseline is None:\n            baseline = 0\n",
        (f"{_BETS}::test_a_landing_git_cannot_read_concludes_nothing",),
        "when git cannot say, nothing is concluded (at the landing)",
    ),
    Mutant(
        "bet-stale-copy-counted",
        "bets",
        "bets.py",
        '        return []\n    return [f"refs/remotes/origin/{base}"]\n',
        '        return [f"refs/remotes/origin/{base}"]\n'
        '    return [f"refs/remotes/origin/{base}"]\n',
        (f"{_BETS}::test_a_github_fetch_that_fails_counts_nothing_and_is_asked_once_an_hour",),
        "a failed fetch: nothing is counted on a stale copy",
    ),
    Mutant(
        "bet-grep-error-read-as-zero",
        "bets",
        "bets.py",
        "    if not hit.ok:\n        return None\n",
        "    if not hit.ok:\n        return 0\n",
        (f"{_BETS}::test_git_grep_that_fails_concludes_nothing",),
        "when git cannot say, nothing is concluded (git grep)",
    ),
    Mutant(
        "bet-read-every-ten-hours",
        "bets",
        "bets.py",
        "READ_EVERY_MS: Final[int] = 3_600_000\n",
        "READ_EVERY_MS: Final[int] = 36_000_000\n",
        (f"{_BETS}::test_references_are_counted_by_git_beyond_the_landing",),
        "git is asked at most once an hour",
    ),
    Mutant(
        "bet-failed-fetch-every-pass",
        "bets",
        "bets.py",
        '        bet.data["asked_ms"] = stamp\n        if baseline is None:',
        "        if baseline is None:",
        (f"{_BETS}::test_a_github_fetch_that_fails_counts_nothing_and_is_asked_once_an_hour",),
        "a fetch that fails waits its hour too",
    ),
    Mutant(
        "bet-fetch-of-3000-seconds",
        "bets",
        "bets.py",
        "FETCH_TIMEOUT_S: Final[float] = 30.0\n",
        "FETCH_TIMEOUT_S: Final[float] = 3000.0\n",
        (f"{_BETS}::test_a_github_fetch_that_fails_counts_nothing_and_is_asked_once_an_hour",),
        "a fetch of 30 seconds at most",
    ),
    Mutant(
        "bet-fetch-without-a-limit",
        "bets",
        "bets.py",
        '["fetch", "--quiet", "origin", base], project.folder, timeout=FETCH_TIMEOUT_S',
        '["fetch", "--quiet", "origin", base], project.folder',
        (f"{_BETS}::test_a_github_fetch_that_fails_counts_nothing_and_is_asked_once_an_hour",),
        "a fetch of 30 seconds at most",
    ),
    Mutant(
        "bet-ended-as-unused",
        "bets",
        "bets.py",
        '            ended = {**_measured(bet), "code": "ended", "day": day}\n',
        '            ended = {**_measured(bet), "code": "unused", "day": day}\n',
        (f"{_BETS}::test_the_person_ending_a_landed_trial_ends_it_on_its_day_with_its_count",),
        "a trial the person ended ends ended, not unused",
    ),
    Mutant(
        "bet-ended-on-its-last-day",
        "bets",
        "bets.py",
        "            day = max(1, min(days, 1 + max(0, stamp - landed) // DAY_MS))\n",
        "            day = days\n",
        (
            f"{_BETS}::test_the_person_ending_a_landed_trial_ends_it_on_its_day_with_its_count",
            f"{_BETS}::test_a_trial_ended_on_a_later_day_says_which",
        ),
        "an ended trial says the day it was ended on",
    ),
    Mutant(
        "bet-merged-trial-unseen-stops",
        "bets",
        "bets.py",
        "        if run is not None and _merged(proposal, run):\n"
        '            trial.setdefault("run", run.id)\n',
        '        if run is not None and trial.get("landed_ms"):\n'
        '            trial.setdefault("run", run.id)\n',
        (f"{_BETS}::test_a_merged_trial_no_pass_has_seen_is_ended_by_its_removal",),
        "a merged trial no pass has seen is ended by its removal",
    ),
    Mutant(
        "bet-ended-use-not-counted",
        "bets",
        "bets.py",
        '            if bet.measure.get("kind") == "uses" and trial.get("landed_ms"):\n'
        '                bet.data["reading"] = {"count": count(bet, None, run) or 0, '
        '"at_ms": stamp}\n',
        "",
        (f"{_BETS}::test_the_person_ending_a_landed_trial_ends_it_on_its_day_with_its_count",),
        "an ended trial's removal carries the use counted so far",
    ),
    Mutant(
        "bet-prototype-ended",
        "bets",
        "bets.py",
        '        if bet.stage != "trial":\n            raise Refused("bet_not_a_trial")\n',
        '        if bet.stage not in ("trial", "prototype"):\n'
        '            raise Refused("bet_not_a_trial")\n',
        (f"{_BETS}::test_each_decision_belongs_to_its_stage",),
        "only a trial is ended",
    ),
    Mutant(
        "bet-end-forgotten",
        "bets",
        "bets.py",
        '            _decided(bet, "end", stamp)\n            ended = {',
        "            ended = {",
        (f"{_BETS}::test_every_decision_of_the_person_is_recorded",),
        "every decision of the person is recorded (end)",
    ),
    Mutant(
        "bet-drop-forgotten",
        "bets",
        "bets.py",
        '        _decided(bet, "drop", stamp)\n',
        "",
        (f"{_BETS}::test_every_decision_of_the_person_is_recorded",),
        "every decision of the person is recorded (drop)",
    ),
    Mutant(
        "bet-shelve-forgotten",
        "bets",
        "bets.py",
        '        _decided(bet, "shelve", stamp)\n',
        "",
        (f"{_BETS}::test_every_decision_of_the_person_is_recorded",),
        "every decision of the person is recorded (shelve)",
    ),
    Mutant(
        "bet-withdrawal-forgotten",
        "bets",
        "bets.py",
        '                _decided(bet, "restore", stamp)\n',
        "",
        (f"{_BETS}::test_every_decision_of_the_person_is_recorded",),
        "every decision of the person is recorded (restore, withdrawn)",
    ),
    Mutant(
        "bet-restore-forgotten",
        "bets",
        "bets.py",
        '            bet.stage = "restoring"\n            _decided(bet, "restore", stamp)\n',
        '            bet.stage = "restoring"\n',
        (f"{_BETS}::test_every_decision_of_the_person_is_recorded",),
        "every decision of the person is recorded (restore)",
    ),
    Mutant(
        "bet-fetched-branch-unseen",
        "bets",
        "bets.py",
        '        for ref in (f"refs/heads/{branch}", f"refs/remotes/origin/{branch}")\n',
        '        for ref in (f"refs/heads/{branch}",)\n',
        (f"{_BETS}::test_a_branch_known_only_as_fetched_from_github_is_named_too",),
        "an earlier branch is named while git finds it, here or as fetched",
    ),
    Mutant(
        "bet-earlier-of-every-project",
        "bets",
        "bets.py",
        '    for other in bets(store, bet.project, stages=("shelved",)):\n',
        '    for other in bets(store, "", stages=("shelved",)):\n',
        (f"{_BETS}::test_a_later_prototype_hears_only_of_its_own_projects_prototypes",),
        "a later prototype hears of its own project's prototypes",
    ),
    Mutant(
        "bet-window-forgets-the-folder",
        "bets",
        "bet_steps.py",
        "            folder=project.folder,\n",
        '            folder="",\n',
        (f"{_BETS}::test_the_window_tells_a_later_prototype_of_a_branch_git_still_finds",),
        "a later prototype is told of an earlier one's branch git still finds, at the window",
    ),
    Mutant(
        "bet-git-under-the-lock",
        "bets",
        "bets.py",
        "    there = branches_there(store, _bet_or_refuse(store, bet_id).project, folder)\n"
        "    conn, lock = _db(store)\n"
        "    with lock:\n",
        "    conn, lock = _db(store)\n"
        "    with lock:\n"
        "        there = branches_there(store, _bet_or_refuse(store, bet_id).project, folder)\n",
        (f"{_BETS}::test_git_is_asked_about_earlier_branches_without_the_store_lock",),
        "git is asked before the store is locked",
    ),
    Mutant(
        "bet-shelve-keeps-the-run",
        "bets",
        "bet_steps.py",
        "        _ended, waiting = await asyncio.to_thread(shelve, store, bet_id, say=say"
        ")\n        await close_prototype(folio.deps, waiting)\n",
        "        _ended, waiting = await asyncio.to_thread(shelve, store, bet_id, say=say)\n",
        (f"{_BETS}::test_shelving_at_the_window_ends_the_prototypes_run",),
        "shelving at the window closes the prototype's pull request, thread and worktree",
    ),
    Mutant(
        "bet-trial-keeps-the-prototype-run",
        "bets",
        "bet_steps.py",
        "        await close_prototype(folio.deps, prototype)\n",
        "",
        (
            f"{_BETS}::test_a_prototype_kept_for_the_trial_is_never_settled_as_closed",
            f"{_BETS}::test_a_bet_from_case_to_removal_and_back_on_a_project_without_github",
        ),
        "the go before the trial closes the prototype's pull request, thread and worktree",
    ),
    Mutant(
        "bet-shelved-prototype-still-runs",
        "bets",
        "bets.py",
        '        if proposal is not None and proposal.state in ("proposed", "queued"):\n '
        '           store.update_proposal(proposal.id, state="superseded", note=say("bet.'
        'shelved_note"))\n',
        '        if proposal is not None and proposal.state in ("proposed", "queued"):\n '
        "           pass\n",
        (f"{_BETS}::test_a_prototype_shelved_before_it_ran_never_runs",),
        "a prototype not built yet is never built once the bet is shelved",
    ),
    Mutant(
        "bet-trial-shelved",
        "bets",
        "bets.py",
        '        if bet.stage != "prototype":\n'
        '            raise Refused("bet_not_a_prototype")\n'
        '        proto = bet.data.get("prototype") or {}\n',
        '        proto = bet.data.get("prototype") or {}\n',
        (f"{_BETS}::test_each_decision_belongs_to_its_stage",),
        "only a prototype is shelved",
    ),
    Mutant(
        "bet-prototype-dropped",
        "bets",
        "bets.py",
        '        if bet.stage != "case":\n'
        '            raise Refused("bet_not_a_case")\n'
        '        _decided(bet, "drop", stamp)\n',
        '        _decided(bet, "drop", stamp)\n',
        (f"{_BETS}::test_each_decision_belongs_to_its_stage",),
        "only a case is dropped",
    ),
    Mutant(
        "bet-any-prototype-never-merges",
        "bets",
        "bets.py",
        "        proposal is not None and proposal.source == SOURCE and proposal.kind "
        '== KINDS["prototype"]\n',
        '        proposal is not None and proposal.kind == KINDS["prototype"]\n',
        (f"{_BETS}::test_only_a_bets_prototype_runs_in_mode_one_and_is_refused_a_merge",),
        "only a bet's prototype runs in mode 1 and is refused a merge",
    ),
    Mutant(
        "bet-merged-prototype-waits",
        "bets",
        "bets.py",
        '    if run.state == "merged":\n        # Merged anyway',
        "    if False:\n        # Merged anyway",
        (f"{_BETS}::test_a_prototype_merged_anyway_is_no_prototype_to_try",),
        "a prototype merged anyway ends prototype_merged",
    ),
    Mutant(
        "bet-merged-prototype-tried",
        "bets",
        "bets.py",
        '    if run is not None and run.state == "merged":\n'
        '        raise Refused("bet_prototype_merged")\n'
        '    return run if run is not None and run.state == "review" else None\n',
        '    return run if run is not None and run.state in ("review", "merged") else None\n',
        (f"{_BETS}::test_a_prototype_merged_anyway_is_no_prototype_to_try",),
        "a merged prototype is no prototype to try (bet_prototype_merged)",
    ),
    Mutant(
        "bet-merged-prototype-shelved-plain",
        "bets",
        "bets.py",
        '"prototype_merged" if merged else "shelved"',
        '"shelved"',
        (f"{_BETS}::test_a_merged_prototype_the_person_shelves_ends_as_merged",),
        "a merged prototype the person shelves ends prototype_merged",
    ),
    Mutant(
        "bet-prototype-pull-merges",
        "bets",
        "bet_pulls.py",
        '        if number in (shown, _whole(data.get("adopt"))) or (\n',
        "        if False and (\n",
        (
            f"{_BETS}::test_a_prototypes_pull_request_is_known_wherever_its_merge_is_asked",
            f"{_BETS}::test_the_ide_refuses_to_merge_a_prototypes_pull_request",
        ),
        "a prototype's pull request is never merged, wherever the merge is asked for",
    ),
    Mutant(
        "bet-charter-names-inside-a-word",
        "bets",
        "charter.py",
        "        if not before and not after:\n",
        "        if True:\n",
        (f"{_BETS}::test_a_line_names_a_service_as_a_word",),
        "a line names a service as a word of its own",
    ),
    Mutant(
        "bet-charter-chinese-neighbour",
        "bets",
        "charter.py",
        '    return unicodedata.category(char)[0] in "LNM" and not _CJK.match(char)\n',
        '    return unicodedata.category(char)[0] in "LNM"\n',
        (
            f"{_BETS}::test_a_line_names_a_service_as_a_word",
            f"{_BETS}::test_no_line_of_the_charter_allows_a_service_and_only_a_limit_bars_it",
        ),
        "Chinese may stand right beside a service it names",
    ),
    Mutant(
        "bet-first-service-barred-only",
        "bets",
        "bets.py",
        "    for service in services:\n        for section, line in barring:\n",
        "    for service in services[:1]:\n        for section, line in barring:\n",
        (f"{_BETS}::test_every_service_needs_the_persons_go_and_any_bar_refuses",),
        "a limit that names any service of the case refuses it",
    ),
    Mutant(
        "bet-case-at-the-window-unchecked",
        "bets",
        "bet_steps.py",
        "        charter_now = _in_force(folio, project.key)\n        bet = open_case(",
        "        charter_now = None\n        bet = open_case(",
        (f"{_BETS}::test_a_case_written_or_edited_at_the_window_meets_the_projects_charter",),
        "a case written at the window meets the project's charter",
    ),
    Mutant(
        "bet-edit-at-the-window-unchecked",
        "bets",
        "bet_steps.py",
        '        edit_case, folio.store, bet_id, raw.get("title"), raw, in_force=in_force\n',
        '        edit_case, folio.store, bet_id, raw.get("title"), raw, in_force={"principles": li'
        'st(raw.get("services") or [])}\n',
        (f"{_BETS}::test_a_case_written_or_edited_at_the_window_meets_the_projects_charter",),
        "a case edited at the window meets the project's charter",
    ),
    Mutant(
        "bet-waiting-case-crosses-a-limit",
        "bets",
        "bets.py",
        '    if refusal and (passed or refusal == "bet_crosses_limit"):\n',
        "    if refusal and passed:\n",
        (f"{_BETS}::test_a_service_needs_the_charter_and_a_limit_that_names_it_refuses",),
        "a limit refuses even a case that waits",
    ),
    Mutant(
        "bet-shares-eighty-ten-ten",
        "bets",
        "bets.py",
        'DEFAULT_SHARES: Final[dict[str, int]] = {"upkeep": 70, "improvement": 20, "bets": 10}\n',
        'DEFAULT_SHARES: Final[dict[str, int]] = {"upkeep": 80, "improvement": 10, "bets": 10}\n',
        (f"{_BETS}::test_the_split_is_seventy_twenty_ten_until_the_person_sets_one",),
        "70, 20 and 10 by default",
    ),
    Mutant(
        "bet-window-of-thirty-days",
        "bets",
        "bets.py",
        "SHARE_WINDOW_MS: Final[int] = 7 * 86_400_000\n",
        "SHARE_WINDOW_MS: Final[int] = 30 * 86_400_000\n",
        (f"{_BETS}::test_a_start_counts_for_seven_days",),
        "a 7-day share window",
    ),
    Mutant(
        "bet-window-of-one-day",
        "bets",
        "bets.py",
        "SHARE_WINDOW_MS: Final[int] = 7 * 86_400_000\n",
        "SHARE_WINDOW_MS: Final[int] = 1 * 86_400_000\n",
        (f"{_BETS}::test_a_start_counts_for_seven_days",),
        "a 7-day share window",
    ),
    Mutant(
        "bet-judged-at-three",
        "bets",
        "bets.py",
        "SHARE_TOO_FEW: Final[int] = 5\n",
        "SHARE_TOO_FEW: Final[int] = 3\n",
        (f"{_BETS}::test_below_five_starts_the_shares_cannot_be_judged",),
        "below 5 starts the shares cannot be judged",
    ),
    Mutant(
        "bet-judged-from-six",
        "bets",
        "bets.py",
        '        "too_few": total < SHARE_TOO_FEW,\n',
        '        "too_few": total <= SHARE_TOO_FEW,\n',
        (f"{_BETS}::test_below_five_starts_the_shares_cannot_be_judged",),
        "below 5 starts the shares cannot be judged",
    ),
    Mutant(
        "bet-starts-of-every-project",
        "bets",
        "store.py",
        '" WHERE r.project = ? AND r.started_ms >= ?',
        "\" WHERE ? <> '' AND r.started_ms >= ?",
        (f"{_BETS}::test_only_a_projects_own_starts_count_for_its_shares",),
        "only a project's own starts count for its shares",
    ),
    Mutant(
        "bet-discovery-always-said",
        "bets",
        "bets.py",
        '        "discovery": split["bets"] > 0,\n',
        '        "discovery": True,\n',
        (f"{_BETS}::test_the_page_says_whether_a_discovery_round_may_run",),
        "the page says whether a discovery round may run",
    ),
    Mutant(
        "bet-reading-of-nothing",
        "bets",
        "bets.py",
        '            "of": int(bet.measure.get("at_least") or 0),\n',
        '            "of": 0,\n',
        (f"{_BETS}::test_a_reading_is_x_of_n",),
        "a reading is x of n",
    ),
    Mutant(
        "bet-guard-stops-the-pass",
        "bets",
        "bets.py",
        "        except sqlite3.Error:\n            # A guard",
        "        except ZeroDivisionError:\n            # A guard",
        (f"{_BETS}::test_a_bet_that_cannot_be_written_waits_and_the_others_go_on",),
        "a bet that cannot be written waits; the others go on",
    ),
    Mutant(
        "bet-refusal-stops-the-pass",
        "bets",
        "bets.py",
        "        except Refused as exc:  # its work cannot be queued now",
        "        except ZeroDivisionError as exc:  # its work cannot be queued now",
        (f"{_BETS}::test_a_bet_that_cannot_be_written_waits_and_the_others_go_on",),
        "a refusal in the pass: that bet waits, the others go on",
    ),
    Mutant(
        "bet-damaged-table-stops-the-pass",
        "bets",
        "bets.py",
        "    except sqlite3.Error:  # a damaged table",
        "    except ZeroDivisionError:  # a damaged table",
        (f"{_BETS}::test_a_damaged_bets_table_never_stops_the_pass",),
        "a bets table that cannot be read never stops the pass",
    ),
    Mutant(
        "bet-older-table-kept-as-it-was",
        "bets",
        "bets.py",
        "                if name not in have:\n",
        "                if False:\n",
        (f"{_BETS}::test_a_bets_table_from_before_its_version_column_is_brought_up_to_date",),
        "an older bets table gets the columns it lacks",
    ),
    Mutant(
        "bet-blocked-project-builds",
        "bets",
        "bet_steps.py",
        '        if project.blocked:\n            raise Refused("bet_no_revision")\n',
        "",
        (f"{_BETS}::test_no_prototype_is_built_on_a_project_folio_cannot_read",),
        "no prototype is built on a project Folio cannot read",
    ),
    Mutant(
        "bet-page-read-on-the-loop",
        "bets",
        "bet_steps.py",
        "    return await asyncio.to_thread(held)\n",
        "    return held()\n",
        (f"{_BETS}::test_the_bets_routes_never_touch_folio_db_on_the_event_loop",),
        "the bets' routes never touch folio.db on the event loop",
    ),
    Mutant(
        "bet-kept-note-in-english",
        "bets",
        "bets.py",
        '    return say("journal.prototype_kept", branch=str(run.data.get("branch") or ""))\n',
        "    return f\"prototype kept on {run.data.get('branch')}\"\n",
        (f"{_BETS}::test_a_kept_prototypes_note_is_in_the_persons_language",),
        "a kept prototype's note is in the person's language",
    ),
    Mutant(
        "bet-go-writes-over-a-settled-run",
        "bets",
        "bet_steps.py",
        "        return store.save_run_in(\n"
        '            run, ("review",), state="stopped", stage="done", note=kept, watched=True\n'
        "        ) and (",
        '        return store.save_run(run, state="stopped", stage="done", note=kept) is '
        "not None and (",
        (f"{_BETS}::test_a_prototype_a_pass_settled_first_is_left_as_it_ended",),
        "a prototype a pass settled first is left as it ended",
    ),
    Mutant(
        "bet-removal-forgets-its-place",
        "bets",
        "bets.py",
        "        f\"What it replaced or which place it moved into: {case['replaces']}\\n\"\n",
        "",
        (f"{_BETS}::test_every_bet_carries_its_removal_from_its_case_on",),
        "the removal puts back the place it moved into",
    ),
    Mutant(
        "bet-use-on-its-last-moment",
        "bets",
        "bets.py",
        "        if stamp >= deadline:\n",
        "        if stamp > deadline:\n",
        (f"{_BETS}::test_a_use_counts_only_while_the_trial_runs",),
        "a use outside the trial is refused",
    ),
    Mutant(
        "bet-baseline-forgotten",
        "bets",
        "bets.py",
        '    return max(0, now - int(trial.get("baseline") or 0))\n',
        "    return max(0, now)\n",
        (f"{_BETS}::test_references_are_counted_by_git_beyond_the_landing",),
        "references are counted beyond those there when it landed",
    ),
    Mutant(
        "bet-git-asked-every-pass",
        "bets",
        "bets.py",
        "    if by_git and _asked_lately(bet, stamp, deadline):\n        return False\n",
        "    if False:\n        return False\n",
        (f"{_BETS}::test_references_are_counted_by_git_beyond_the_landing",),
        "git is asked at most once an hour",
    ),
    Mutant(
        "bet-kept-beyond-its-measure",
        "bets",
        "bets.py",
        '        if used >= int(bet.measure["at_least"]):\n',
        '        if used > int(bet.measure["at_least"]):\n',
        (f"{_BETS}::test_a_used_trial_is_kept",),
        "reached within its days, the bet is kept",
    ),
    Mutant(
        "bet-removed-without-counts",
        "bets",
        "bets.py",
        '    measured = dict(bet.data.get("measured") or _unused(bet))\n'
        '    measured.setdefault("code", "unused")\n',
        '    measured = {"code": "unused"}\n',
        (f"{_BETS}::test_an_unused_trial_is_removed_by_its_prepared_work_with_the_counts",),
        "removed with the counts",
    ),
    Mutant(
        "bet-opportunity-drafted-twice",
        "bets",
        "bets.py",
        "        if opportunity and any(b.opportunity == opportunity for b in "
        "bets(store, project)):\n",
        "        if False and any(b.opportunity == opportunity for b in bets(store, project)):\n",
        (f"{_BETS}::test_a_case_drafted_from_an_opportunity_passes_the_same_checks",),
        "an opportunity is drafted once",
    ),
    Mutant(
        "bet-prototype-worktree-kept",
        "bets",
        "bet_steps.py",
        '    if data.get("created") and worktree and folder:\n',
        "    if False and worktree and folder:\n",
        (f"{_BETS}::test_a_bet_from_case_to_removal_and_back_on_a_project_without_github",),
        "a prototype's worktree is removed when the person moves on; its branch stays",
    ),
    Mutant(
        "bet-stale-look-writes-back",
        "bets",
        "review.py",
        "        if not store.save_run_in(run, _LOOKED_AT, pr=builder.pull_json(pull)):\n"
        "            return None\n",
        "        store.save_run(run, pr=builder.pull_json(pull))\n",
        (f"{_BETS}::test_a_look_that_read_the_prototype_before_its_trial_writes_nothing_over_it",),
        "a look writes a run only while it is in review",
    ),
    Mutant(
        "bet-stale-look-follows-up",
        "bets",
        "review.py",
        "    if not deps.store.save_run_in(run, _LOOKED_AT, ci_fixes=fixes + 1):\n"
        '        return ""  # it left review meanwhile: no follow-up for a run that ended\n',
        "    deps.store.save_run(run, ci_fixes=fixes + 1)\n",
        (f"{_BETS}::test_a_look_that_read_the_prototype_before_its_trial_writes_nothing_over_it",),
        "no follow-up for a run that left review",
    ),
    Mutant(
        "bet-follow-up-to-an-ended-run",
        "bets",
        "loop.py",
        "        if not self.store.save_run_in(\n"
        '            run, ("review",), state="building", stage="coding", critic_done=False\n'
        "        ):\n"
        "            return\n",
        '        self.store.save_run(run, state="building", stage="coding", critic_done=False)\n',
        (f"{_BETS}::test_a_follow_up_goes_only_to_a_run_still_in_review",),
        "a follow-up goes only to a run still in review",
    ),
    Mutant(
        "run-written-after-it-moved",
        "bets",
        "store.py",
        "        if row is None or str(row[0]) not in states:\n            return False\n"
        "        run.state = state",
        "        if row is None:\n            return False\n        run.state = state",
        (
            f"{_BETS}::test_a_write_from_a_stale_copy_keeps_what_was_written_since",
            f"{_BETS}::test_a_look_that_read_the_prototype_before_its_trial_writes_nothing_over_it",
        ),
        "a run is written only while it is still in the state its writer read",
    ),
    Mutant(
        "run-written-from-its-stale-copy",
        "bets",
        "store.py",
        "        run.data = {**_loads(row[3], {}), **data}\n",
        "        run.data = {**run.data, **data}\n",
        (f"{_BETS}::test_a_write_from_a_stale_copy_keeps_what_was_written_since",),
        "a write of a run goes onto the run as stored, not onto the copy it read",
    ),
    Mutant(
        "bet-approval-not-asked",
        "bets",
        "loop.py",
        "        await asyncio.to_thread(bets.refuse_merge, self.store, run)\n",
        "",
        (
            f"{_BETS}::test_folio_refuses_to_approve_a_prototype",
            f"{_BETS}::test_a_bet_from_case_to_removal_and_back_on_a_project_without_github",
        ),
        "an approval of a prototype is refused",
    ),
    Mutant(
        "bet-sealed-work-in-the-projects-mode",
        "bets",
        "loop.py",
        '                return Choice(proposal, bets.run_project(proposal, project), "sealed")\n',
        '                return Choice(proposal, project, "sealed")\n',
        (
            f"{_BETS}::test_folio_opens_a_prototype_in_mode_one_and_a_trial_in_the_projects_mode",
            f"{_BETS}::test_a_bet_from_case_to_removal_and_back_on_a_project_without_github",
        ),
        "a prototype's run is opened in mode 1 whatever the project's mode",
    ),
    Mutant(
        "bet-every-bet-work-in-mode-one",
        "bets",
        "bets.py",
        "    if _a_prototype(proposal) and project.mode != 1:\n",
        "    if proposal.source == SOURCE and project.mode != 1:\n",
        (
            f"{_BETS}::test_folio_opens_a_prototype_in_mode_one_and_a_trial_in_the_projects_mode",
            f"{_BETS}::test_a_bet_from_case_to_removal_and_back_on_a_project_without_github",
        ),
        "the trial merges in the project's mode",
    ),
    Mutant(
        "bet-pass-skips-the-bets",
        "bets",
        "loop.py",
        "                changed = bets.review(self.store, project, say=self.deps.say) "
        "or changed\n",
        "",
        (
            f"{_BETS}::test_folios_pass_follows_the_bets",
            f"{_BETS}::test_a_bet_from_case_to_removal_and_back_on_a_project_without_github",
        ),
        "the pass follows a bet's prototype, trial and removal",
    ),
    Mutant(
        "bet-charter-needed-by-nothing",
        "bets",
        "bets.py",
        '    if in_force is None:\n        return "bet_needs_charter"\n',
        '    if in_force is None:\n        return ""\n',
        (f"{_BETS}::test_a_service_needs_the_charter_and_a_limit_that_names_it_refuses",),
        "a case that names a service needs a charter in force",
    ),
    Mutant(
        "bet-removal-not-the-prepared-one",
        "bets",
        "bets.py",
        '        prompt=str(bet.removal.get("prompt") or "") + facts,\n',
        '        prompt="Remove it." + facts,\n',
        (f"{_BETS}::test_an_unused_trial_is_removed_by_its_prepared_work_with_the_counts",),
        "the removal prepared with the case is queued",
    ),
    Mutant(
        "bet-removal-waits-for-a-seal",
        "bets",
        "bets.py",
        "        sealed=True,\n",
        '        sealed=step != "removal",\n',
        (f"{_BETS}::test_an_unused_trial_is_removed_by_its_prepared_work_with_the_counts",),
        "the removal is sealed by the person's go before the trial",
    ),
    Mutant(
        "bet-step-on-a-stale-view",
        "bets",
        "bet_steps.py",
        "        await _look_now(folio, bet_id, step)\n",
        "",
        (
            f"{_BETS}::test_a_prototype_merged_on_github_unseen_is_never_taken_to_its_trial",
            f"{_BETS}::test_a_prototype_merged_on_github_unseen_and_shelved_ends_as_merged",
            f"{_BETS}::test_a_local_prototype_merged_by_git_unseen_is_never_taken_to_its_trial",
        ),
        "a step asks the live state of the run it acts on before it moves the bet",
    ),
    Mutant(
        "bet-look-asks-nothing-of-github",
        "bets",
        "review.py",
        '        if pull.state == "MERGED":\n            await settle(deps, run, "merged"'
        ", corrected=_corrected(run, pull))\n        return\n",
        '        if pull.state == "NEVER":\n            await settle(deps, run, "merged",'
        " corrected=_corrected(run, pull))\n        return\n",
        (
            f"{_BETS}::test_a_prototype_merged_on_github_unseen_is_never_taken_to_its_trial",
            f"{_BETS}::test_a_prototype_merged_on_github_unseen_and_shelved_ends_as_merged",
        ),
        "a pull request merged on GitHub before a pass saw it is settled at the step",
    ),
    Mutant(
        "bet-look-asks-nothing-of-git",
        "bets",
        "review.py",
        "    await _look_local(deps, run, land=False)\n",
        "",
        (f"{_BETS}::test_a_local_prototype_merged_by_git_unseen_is_never_taken_to_its_trial",),
        "a local branch merged by git before a pass saw it is settled at the step",
    ),
    Mutant(
        "bet-step-goes-on-without-github",
        "bets",
        "bet_steps.py",
        '        raise Refused("bet_pull_unread") from exc\n',
        "        return\n",
        (f"{_BETS}::test_a_step_waits_while_github_does_not_answer",),
        "when GitHub does not answer, the step waits and nothing moves",
    ),
    Mutant(
        "bet-go-leaves-the-prototype-running",
        "bets",
        "bets.py",
        "            stop(conn)\n",
        "",
        (f"{_BETS}::test_the_go_and_the_stop_of_the_prototype_never_part",),
        "the prototype's run stops in the transaction of the go before the trial",
    ),
    Mutant(
        "bet-shelve-leaves-the-prototype-running",
        "bets",
        "bets.py",
        "        stop = _stopping(store, waiting, _kept(say, waiting)) if waiting is not "
        "None else None\n",
        "        stop = None\n",
        (f"{_BETS}::test_shelving_stops_the_prototypes_run_with_its_bet",),
        "the prototype's run stops in the transaction that shelves its bet",
    ),
    Mutant(
        "bet-stop-that-did-not-hold-moves-the-bet",
        "bets",
        "bets.py",
        '        if not store.stop_run_in(run, ("review",), note=note, watched=True):\n'
        '            raise Moved("bet_moved")\n',
        '        store.stop_run_in(run, ("review",), note=note, watched=True)\n',
        (f"{_BETS}::test_a_stop_that_does_not_hold_moves_no_bet",),
        "a stop that does not hold leaves the bet as it was",
    ),
    Mutant(
        "bet-step-stops-a-run-that-left-review",
        "bets",
        "store.py",
        '            if not self._put_run_in(run, states, "stopped", "done", note, data):\n',
        '            if not self._put_run_in(run, ("review", "building"), "stopped", "don'
        'e", note, data):\n',
        (f"{_BETS}::test_a_stop_that_does_not_hold_moves_no_bet",),
        "a step stops a prototype's run only while it waits in review",
    ),
    Mutant(
        "bet-merge-at-the-close-ignored",
        "bets",
        "bet_steps.py",
        '            merged = pull.state == "MERGED"\n',
        '            merged = pull.state == "NEVER"\n',
        (
            f"{_BETS}::test_a_prototype_merged_as_its_pull_request_closes_ends_its_bet_merged",
            f"{_BETS}::test_a_prototype_merged_after_the_step_ends_its_bet_merged",
        ),
        "a pull request found merged before its end was seen ends the bet prototype_merged",
    ),
    Mutant(
        "bet-merged-trial-work-kept",
        "bets",
        "bets.py",
        '                store.update_proposal(proposal.id, state="superseded", note=say("bet'
        '.shelved_note"))\n                _end(store, bet, "shelved", result, stamp)\n',
        '                _end(store, bet, "shelved", result, stamp)\n',
        (
            f"{_BETS}::test_a_prototype_merged_as_its_pull_request_closes_ends_its_bet_merged",
            f"{_BETS}::test_a_prototype_merged_after_the_step_ends_its_bet_merged",
        ),
        "a trial whose prototype merged at its close has its work withdrawn",
    ),
    Mutant(
        "bet-shelved-merge-unsaid",
        "bets",
        "bets.py",
        '        if bet.stage == "shelved" and bet.result.get("code") == "shelved":\n',
        "        if False:\n",
        (
            f"{_BETS}::test_a_prototype_merged_as_its_pull_request_closes_ends_its_bet_merged",
            f"{_BETS}::test_a_prototype_merged_after_the_step_ends_its_bet_merged",
        ),
        "a shelved prototype found merged at its close says prototype_merged",
    ),
    Mutant(
        "bet-end-guard-without-its-exception",
        "bets",
        "bets.py",
        "    AND NOT (OLD.stage = 'shelved' AND NEW.stage = 'shelved' AND CASE\n",
        "    AND NOT (0 AND CASE\n",
        (f"{_BETS}::test_folio_db_lets_a_shelved_prototype_say_only_that_it_was_merged",),
        "folio.db lets a shelved prototype say that it was merged",
    ),
    Mutant(
        "bet-end-guard-exception-too-wide",
        "bets",
        "bets.py",
        "            AND json_extract(NEW.result, '$.code') = 'prototype_merged'\n",
        "            AND 1\n",
        (f"{_BETS}::test_folio_db_lets_a_shelved_prototype_say_only_that_it_was_merged",),
        "an ended bet says nothing else",
    ),
    Mutant(
        "bet-old-guard-kept",
        "bets",
        "bets.py",
        "DROP TRIGGER IF EXISTS bets_keep_their_end;\nCREATE TRIGGER bets_keep_their_end\n",
        "CREATE TRIGGER IF NOT EXISTS bets_keep_their_end\n",
        (f"{_BETS}::test_an_older_folio_db_gets_the_guard_of_an_ended_bet_anew",),
        "an older folio.db gets the guard of an ended bet anew",
    ),
    Mutant(
        "bet-charter-bar-from-any-list",
        "bets",
        "bets.py",
        "    barring = [(name, line) for name in _BARRING for line in (in_force or {}).get(name) o"
        "r []]\n",
        "    barring = [(name, line) for name, held in (in_force or {}).items() for line in held]"
        "\n",
        (f"{_BETS}::test_no_line_of_the_charter_allows_a_service_and_only_a_limit_bars_it",),
        "a bar comes only from the limits and the not list",
    ),
    Mutant(
        "bet-charter-no-bar-from-not",
        "bets",
        "bets.py",
        '_BARRING: Final[tuple[str, ...]] = ("limits", "not")\n',
        '_BARRING: Final[tuple[str, ...]] = ("limits",)\n',
        (
            f"{_BETS}::test_no_line_of_the_charter_allows_a_service_and_only_a_limit_bars_it",
            f"{_BETS}::test_a_service_needs_the_charter_and_a_limit_that_names_it_refuses",
        ),
        "a not line that names the service bars it",
    ),
    Mutant(
        "bet-charter-names-a-suffix",
        "bets",
        "charter.py",
        "        before = _letter(name[0]) and at > 0 and _letter(folded[at - 1])\n",
        "        before = False\n",
        (f"{_BETS}::test_a_line_names_a_service_as_a_whole_name",),
        "a line names a service as a whole name: PostgreSQL names no SQL",
    ),
    Mutant(
        "bet-charter-names-latin-only",
        "bets",
        "charter.py",
        '    return unicodedata.category(char)[0] in "LNM" and not _CJK.match(char)\n',
        "    return char.isascii() and char.isalnum()\n",
        (f"{_BETS}::test_a_service_is_named_as_a_word_in_every_script",),
        "a line names a service as a word of its own, in any script",
    ),
    # Round 5: how the case words a service never dodges a bar, and a bar names its line and
    # word; an undo meets the charter; a folder git cannot read is looked at for a day; only
    # a look that read the pull request starts its day again.
    Mutant(
        "bet-charter-bars-by-the-whole-name-only",
        "bets",
        "charter.py",
        "        elif not word.isnumeric() and word not in _FUNCTION_WORDS and word in words:\n",
        "        elif False:\n",
        (f"{_BETS}::test_a_limit_bars_a_service_by_any_word_of_its_name",),
        "a limit bars a service by any word of its name",
    ),
    Mutant(
        "bet-charter-bars-by-a-number",
        "bets",
        "charter.py",
        "        elif not word.isnumeric() and word not in _FUNCTION_WORDS and word in words:\n",
        "        elif word not in _FUNCTION_WORDS and word in words:\n",
        (f"{_BETS}::test_numbers_and_function_words_of_a_name_bar_nothing",),
        "a word of the name that is a number names no service",
    ),
    Mutant(
        "bet-charter-bars-by-a-function-word",
        "bets",
        "charter.py",
        "        elif not word.isnumeric() and word not in _FUNCTION_WORDS and word in words:\n",
        "        elif not word.isnumeric() and word in words:\n",
        (f"{_BETS}::test_numbers_and_function_words_of_a_name_bar_nothing",),
        "a function word of the name names no service",
    ),
    Mutant(
        "bet-charter-cjk-run-unbarred",
        "bets",
        "charter.py",
        "            if len(word) >= 2 and word in folded:\n",
        "            if False:\n",
        (f"{_BETS}::test_a_limit_bars_a_service_by_any_word_of_its_name",),
        "a run of two or more Chinese, Japanese or Korean characters of the name bars anywhere",
    ),
    Mutant(
        "bet-charter-names-unfolded",
        "bets",
        "charter.py",
        '    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())\n',
        '    return " ".join(text.casefold().split())\n',
        (f"{_BETS}::test_a_limit_bars_a_service_by_any_word_of_its_name",),
        "a line and a service are read in one form: NFKC, then case folded",
    ),
    Mutant(
        "bet-charter-no-script-boundary",
        "bets",
        "charter.py",
        '        here = kind if family == "M" and kind is not None else bool(_CJK.match(char))\n',
        "        here = False\n",
        (f"{_BETS}::test_a_limit_bars_a_service_by_any_word_of_its_name",),
        "a change between Chinese, Japanese or Korean and another script ends a word",
    ),
    Mutant(
        "bet-bar-unnamed",
        "bets",
        "bets.py",
        "        self.barred = dict(barred)\n",
        "        self.barred = {}\n",
        (
            f"{_BETS}::test_a_limit_bars_a_service_by_any_word_of_its_name",
            f"{_BETS}::test_a_bar_at_the_window_names_its_line_and_word",
        ),
        "the refusal names the line and the word that barred it",
    ),
    Mutant(
        "bet-page-bar-without-its-word",
        "bets",
        "bets.py",
        '                    lines.append({"section": section, "text": line, "word": word})\n',
        '                    lines.append({"section": section, "text": line})\n',
        (
            f"{_BETS}::test_a_limit_bars_a_service_by_any_word_of_its_name",
            f"{_BETS}::test_a_bar_at_the_window_names_its_line_and_word",
        ),
        "the page names, under the service, the line that bars it and its word",
    ),
    Mutant(
        "bet-undo-unbarred",
        "bets",
        "bets.py",
        '        if bet.stage in ("removing", "removed"):\n'
        "            _charter_check(bet.case, in_force, passed=False)\n",
        "",
        (
            f"{_BETS}::test_an_undo_is_barred_by_a_limit_the_charter_gained",
            f"{_BETS}::test_withdrawing_a_removal_is_barred_by_a_limit_the_charter_gained",
        ),
        "the charter in force bars an undo as it bars a go",
    ),
    Mutant(
        "bet-undo-at-the-window-without-the-charter",
        "bets",
        "bet_steps.py",
        "    return await asyncio.to_thread(restore, store, bet_id, say=say, in_force=in_force)\n",
        "    return await asyncio.to_thread(restore, store, bet_id, say=say)\n",
        (f"{_BETS}::test_an_undo_at_the_window_meets_the_charter_in_force",),
        "an undo at the window meets the project's charter",
    ),
    Mutant(
        "run-unread-closed-at-once",
        "bets",
        "review.py",
        "    return stamp - since >= UNREAD_MS\n",
        "    return True\n",
        (f"{_BETS}::{_UNREAD_RUN}", f"{_BETS}::{_UNREAD_PROTOTYPE}"),
        "a run whose folder git cannot read is looked at again for a day",
    ),
    Mutant(
        "run-unread-never-closed",
        "bets",
        "review.py",
        '            await settle(deps, run, "closed")\n',
        "",
        (f"{_BETS}::{_UNREAD_RUN}",),
        "after that day a run in review is closed, as one whose branch is gone",
    ),
    Mutant(
        "run-unread-never-read-again",
        "bets",
        "review.py",
        "    await asyncio.to_thread(read_again, deps.store, run, _LOOKED_AT)\n",
        "",
        (f"{_BETS}::{_UNREAD_RUN}",),
        "a look that reads the folder starts the day again",
    ),
    Mutant(
        "bet-watch-unread-forever",
        "bets",
        "bet_steps.py",
        "                await asyncio.to_thread(_unwatch, store, run, why)\n",
        "                pass\n",
        (f"{_BETS}::{_UNREAD_PROTOTYPE}",),
        "after that day a stopped prototype is no longer watched, its bet as it ended",
    ),
    Mutant(
        "bet-watch-unread-never-read-again",
        "bets",
        "bet_steps.py",
        '        await asyncio.to_thread(review.read_again, store, run, ("stopped",))\n',
        "",
        (f"{_BETS}::{_UNREAD_PROTOTYPE}",),
        "a look that reads a stopped prototype's folder starts its day again",
    ),
    Mutant(
        "bet-watch-disconnected-restarts-the-day",
        "bets",
        "bet_steps.py",
        "        if not read:\n            continue\n",
        "",
        (f"{_BETS}::test_a_pass_without_github_does_not_start_the_day_again",),
        "only a look that read the pull request starts its day again",
    ),
    # Round 4, the coordinator's decision: the charter bars, the person allows. No line of
    # the charter is a yes; each go allows exactly the services shown with it.
    Mutant(
        "bet-go-allows-unseen-services",
        "bets",
        "bets.py",
        "    if list(seen) != named:\n",
        "    if False:\n",
        (
            f"{_BETS}::test_a_service_needs_the_charter_and_a_limit_that_names_it_refuses",
            f"{_BETS}::test_no_line_of_the_charter_allows_a_service_and_only_a_limit_bars_it",
            f"{_BETS}::test_no_mode_skips_the_persons_go",
        ),
        "no line of the charter allows a service: the person's go does, in every mode",
    ),
    Mutant(
        "bet-go-allows-the-services-in-any-order",
        "bets",
        "bets.py",
        "    if list(seen) != named:\n",
        "    if sorted(seen) != sorted(named):\n",
        (f"{_BETS}::test_every_service_needs_the_persons_go_and_any_bar_refuses",),
        "a go names the services exactly as the page showed them, in the case's order",
    ),
    Mutant(
        "bet-go-keeps-no-allowed-list",
        "bets",
        "bets.py",
        '    bet.data["allowed"] = named\n',
        "",
        (
            f"{_BETS}::test_a_service_needs_the_charter_and_a_limit_that_names_it_refuses",
            f"{_BETS}::test_the_go_allows_exactly_the_services_the_page_showed_beside_it",
        ),
        "what a go allowed is kept with the bet",
    ),
    Mutant(
        "bet-case-go-allows-unseen-services",
        "bets",
        "bets.py",
        "        _charter_check(bet.case, in_force, passed=True)\n        allow(bet, services)\n\n",
        "        _charter_check(bet.case, in_force, passed=True)\n\n",
        (f"{_BETS}::test_the_go_allows_exactly_the_services_the_page_showed_beside_it",),
        "the go at the case allows only the services shown with it",
    ),
    Mutant(
        "bet-trial-go-allows-unseen-services",
        "bets",
        "bets.py",
        "        allow(bet, services)\n        prototype = _prototype_ready",
        "        prototype = _prototype_ready",
        (
            f"{_BETS}::test_the_charter_decides_at_every_step_after_the_case",
            f"{_BETS}::test_a_bet_stored_before_a_go_named_its_services_reads_and_needs_its_go",
        ),
        "a service added after the go at the case needs the go before the trial",
    ),
    Mutant(
        "bet-page-shows-no-charter-lines",
        "bets",
        "bets.py",
        "                elif charter.names(line, name):\n",
        "                elif False:\n",
        (
            f"{_BETS}::test_the_go_allows_exactly_the_services_the_page_showed_beside_it",
            f"{_BETS}::test_no_line_of_the_charter_allows_a_service_and_only_a_limit_bars_it",
        ),
        "the page shows each service with the charter's lines that name it",
    ),
    Mutant(
        "bet-page-shows-no-bar",
        "bets",
        "bets.py",
        '        bars = any(line["section"] in _BARRING for line in lines)\n',
        "        bars = False\n",
        (f"{_BETS}::test_the_page_shows_a_bar_the_charter_gained_after_the_case",),
        "the page shows that a limit or a not line bars a service",
    ),
    Mutant(
        "bet-page-shows-nothing-allowed",
        "bets",
        "bets.py",
        '"allowed": name in allowed})\n',
        '"allowed": False})\n',
        (f"{_BETS}::test_the_go_allows_exactly_the_services_the_page_showed_beside_it",),
        "the page shows what the person's last go allowed",
    ),
    Mutant(
        "bet-window-drops-the-seen-services",
        "bets",
        "bet_steps.py",
        "            services=services,\n",
        "            services=(),\n",
        (
            f"{_BETS}::test_the_go_allows_exactly_the_services_the_page_showed_beside_it",
            f"{_BETS}::test_no_mode_skips_the_persons_go",
        ),
        "the go at the window carries the services the page showed",
    ),
    Mutant(
        "bet-page-without-the-charter",
        "bets",
        "bet_steps.py",
        "        return page(folio.store, project.key, in_force=charter_now)\n",
        "        return page(folio.store, project.key, in_force=None)\n",
        (f"{_BETS}::test_the_go_allows_exactly_the_services_the_page_showed_beside_it",),
        "the page reads the project's charter for the lines beside each service",
    ),
    Mutant(
        "bet-allowed-of-any-shape",
        "bets",
        "bet_cells.py",
        '    "allowed": (str,),\n',
        "",
        (f"{_BETS}::test_one_bet_that_cannot_be_read_never_stops_the_pass",),
        "the services a go allowed are a list of names",
    ),
    # Round 4: a bet's cells, a git that cannot read, a pull request GitHub no longer knows.
    # Rules the rule map (docs/folio-rules/bets.md) found without a mutant.
    Mutant(
        "bet-work-queued-twice",
        "bets",
        "bets.py",
        '        raise Refused("bet_work_settled")\n',
        "        return proposal\n",
        (f"{_BETS}::test_a_step_whose_work_was_queued_before_is_refused",),
        "a step whose work was queued before is refused (bet_work_settled)",
    ),
    Mutant(
        "bet-undo-of-a-running-removal",
        "bets",
        "bets.py",
        '                raise Refused("bet_removal_running")\n',
        "                pass\n",
        (f"{_BETS}::test_a_removal_running_is_stopped_or_rejected_by_the_person",),
        "a removal in review is the person's to reject; an undo is refused meanwhile",
    ),
    Mutant(
        "bet-armed-prototype-left-armed",
        "bets",
        "review.py",
        "    if not released and pull.auto_merge:\n",
        "    if not released and pull.auto_merge and not _never_merged(deps, run):\n",
        (f"{_BETS}::test_folio_turns_auto_merge_off_on_a_prototypes_pull_request",),
        "Folio turns auto-merge off on a prototype's pull request armed on github.com",
    ),
    Mutant(
        "bet-measure-of-another-shape-read",
        "bets",
        "bets.py",
        '        cells["measure"] = {}\n',
        "        pass\n",
        (
            f"{_BETS}::test_one_bet_that_cannot_be_read_never_stops_the_pass",
            f"{_BETS}::test_a_measure_of_another_shape_leaves_the_page_and_the_drop_answering",
        ),
        "a measure that fails its check is left out of the bet in memory",
    ),
    Mutant(
        "bet-unknown-stage-kept-forever",
        "bets",
        "bets.py",
        "            if bet.stage in ENDS:  # an unknown stage is no end: it can be dropped\n",
        "            if bet.stage not in OPEN:\n",
        (
            f"{_BETS}::test_a_bet_of_a_stage_folio_does_not_know_can_be_dropped",
            f"{_BETS}::test_one_bet_that_cannot_be_read_never_stops_the_pass",
        ),
        "a bet of a stage Folio does not know can be dropped",
    ),
    Mutant(
        "bet-unreadable-git-read-as-gone",
        "bets",
        "review.py",
        '    if not gitcmd.git(["rev-parse", "--git-dir"], folder).ok:\n',
        "    if False:\n",
        (
            f"{_BETS}::test_a_local_prototype_is_watched_while_git_cannot_read_its_folder",
            f"{_BETS}::test_a_step_waits_while_git_cannot_read_the_project",
        ),
        "a branch git cannot see is not gone: nothing is concluded",
    ),
    Mutant(
        "bet-watch-unseen-forever",
        "bets",
        "bet_steps.py",
        "    elif stamp - since >= UNSEEN_MS:\n",
        "    elif False:\n",
        (f"{_BETS}::test_a_stopped_prototype_github_does_not_know_is_watched_for_a_day",),
        "a pull request GitHub has not known for a day is no longer watched",
    ),
    Mutant(
        "bet-watch-unseen-never-cleared",
        "bets",
        "bet_steps.py",
        '        if run.data.get("unseen_ms"):\n'
        '            await asyncio.to_thread(store.save_run_in, run, ("stopped",), unseen_ms=0)\n',
        "",
        (f"{_BETS}::test_a_stopped_prototype_github_does_not_know_is_watched_for_a_day",),
        "a look that reads the pull request starts its day again",
    ),
    Mutant(
        "bet-watch-gone-project-asked",
        "bets",
        "bet_steps.py",
        "        if not project or project.gone:\n",
        "        if not project:\n",
        (f"{_BETS}::test_a_stopped_prototype_of_a_project_that_left_folio_is_no_longer_watched",),
        "a stopped prototype of a project that left Folio is no longer watched",
    ),
    Mutant(
        "bet-prototype-pull-by-number-only",
        "bets",
        "bet_pulls.py",
        '            branch and data.get("branch") == branch\n',
        "            False\n",
        (
            f"{_BETS}::test_a_prototypes_pull_request_is_known_by_its_runs_branch_in_every_state",
            f"{_BETS}::test_the_ide_refuses_to_merge_a_building_prototypes_own_pull_request",
        ),
        "a prototype's pull request is known by its run's branch",
    ),
    Mutant(
        "bet-prototype-pull-not-adopted",
        "bets",
        "bet_pulls.py",
        '_whole(data.get("adopt"))',
        "0",
        (f"{_BETS}::test_a_prototypes_pull_request_is_known_by_its_runs_branch_in_every_state",),
        "a prototype's pull request Folio adopted is known by its number",
    ),
    Mutant(
        "bet-prototype-pull-last-run-only",
        "bets",
        "bet_pulls.py",
        '    for run in store.runs_of(source=bets.SOURCE, kind=bets.KINDS["prototype"]):\n',
        '    for run in store.runs_of(source=bets.SOURCE, kind=bets.KINDS["prototype"])[:1]:\n',
        (f"{_BETS}::test_a_prototypes_pull_request_is_known_by_its_runs_branch_in_every_state",),
        "every run of a prototype counts, a run stopped for another one included",
    ),
    Mutant(
        "bet-ide-reads-the-bets-table",
        "bets",
        "bet_pulls.py",
        "    wanted = repo.casefold()\n    for run in store.runs_of(",
        "    bets.bets(store)\n    wanted = repo.casefold()\n    for run in store.runs_of(",
        (
            f"{_BETS}::test_the_ide_asks_folio_without_making_its_tables",
            f"{_BETS}::test_folios_damaged_file_never_fails_the_ides_pull_requests",
        ),
        "the IDE's read creates nothing in folio.db and needs no bets table",
    ),
    Mutant(
        "bet-ide-failed-by-folios-file",
        "bets",
        "bet_pulls.py",
        "    except Exception as exc:  # noqa: BLE001  # broad-except: Folio's damaged fi"
        "le must never break the IDE\n",
        "    except KeyError as exc:\n",
        (f"{_BETS}::test_folios_damaged_file_never_fails_the_ides_pull_requests",),
        "Folio's damaged file never fails the IDE's pull requests",
    ),
    Mutant(
        "bet-ide-told-every-time",
        "bets",
        "bet_pulls.py",
        "        if kind not in _UNREAD:\n",
        "        if True:\n",
        (f"{_BETS}::test_folios_damaged_file_never_fails_the_ides_pull_requests",),
        "the IDE logs Folio's failure once per kind",
    ),
    Mutant(
        "bet-prototype-left-in-the-queue",
        "bets",
        "review.py",
        '    if pull.state != "OPEN" or not pull.queued or not _never_merged(deps, run):\n',
        "    if True:\n",
        (f"{_BETS}::test_folio_takes_a_prototypes_pull_request_out_of_the_merge_queue",),
        "Folio takes a prototype's pull request out of the merge queue",
    ),
    Mutant(
        "bet-every-queued-pull-dequeued",
        "bets",
        "review.py",
        '    if pull.state != "OPEN" or not pull.queued or not _never_merged(deps, run):\n',
        '    if pull.state != "OPEN" or not pull.queued:\n',
        (f"{_BETS}::test_folio_takes_a_prototypes_pull_request_out_of_the_merge_queue",),
        "another run's queued pull request is the person's decision and stays",
    ),
    Mutant(
        "bet-building-prototype-left-queued",
        "bets",
        "review.py",
        "    if pull is not None:\n        await _dequeue_prototype(deps, run, host, pull)\n",
        "",
        (f"{_BETS}::test_folio_takes_a_building_prototypes_own_pull_request_out_of_the_queue",),
        "a building prototype's own pull request is taken out of the merge queue",
    ),
    Mutant(
        "bet-damaged-cell-read-as-empty",
        "bets",
        "bets.py",
        "        if value is None:\n            damaged.append(name)\n",
        "        if False:\n            damaged.append(name)\n",
        (f"{_BETS}::test_one_bet_that_cannot_be_read_never_stops_the_pass",),
        "a bet whose cell cannot be read is left as it is",
    ),
    Mutant(
        "bet-data-shape-unread",
        "bets",
        "bets.py",
        '    broken = damaged_data(cells["data"])\n',
        "    broken: list[str] = []\n",
        (
            f"{_BETS}::test_one_bet_that_cannot_be_read_never_stops_the_pass",
            f"{_BETS}::test_no_shape_of_a_bets_data_stops_the_pass_the_page_or_a_step",
        ),
        "a key of a bet's data of another shape than its writer's makes the bet unreadable",
    ),
    Mutant(
        "bet-data-fields-unchecked",
        "bets",
        "bet_cells.py",
        "        and all(_is(value[name], kinds) for name, kinds in fields.items() if name in v"
        "alue)\n",
        "",
        (
            f"{_BETS}::test_one_bet_that_cannot_be_read_never_stops_the_pass",
            f"{_BETS}::test_no_shape_of_a_bets_data_stops_the_pass_the_page_or_a_step",
        ),
        "every field of a record in a bet's data is of the type its writer writes",
    ),
    Mutant(
        "bet-data-items-unchecked",
        "bets",
        "bet_cells.py",
        "        if not isinstance(held, list) or not all(\n",
        "        if not isinstance(held, list) or not any(\n",
        (
            f"{_BETS}::test_one_bet_that_cannot_be_read_never_stops_the_pass",
            f"{_BETS}::test_no_shape_of_a_bets_data_stops_the_pass_the_page_or_a_step",
        ),
        "every item of a list in a bet's data is of the shape its writer writes",
    ),
    Mutant(
        "bet-data-number-unchecked",
        "bets",
        "bet_cells.py",
        "    damaged += [key for key in _NUMBERS if key in data and not _is(data[key], (int,))]\n",
        "",
        (
            f"{_BETS}::test_one_bet_that_cannot_be_read_never_stops_the_pass",
            f"{_BETS}::test_no_shape_of_a_bets_data_stops_the_pass_the_page_or_a_step",
        ),
        "a whole number of a bet's data is a whole number",
    ),
    Mutant(
        "bet-data-true-a-number",
        "bets",
        "bet_cells.py",
        "    return isinstance(value, kinds) and (bool in kinds or not isinstance(value, bool))\n",
        "    return isinstance(value, kinds)\n",
        (f"{_BETS}::test_one_bet_that_cannot_be_read_never_stops_the_pass",),
        "a JSON true or false is no number in a bet's data",
    ),
    Mutant(
        "bet-data-landing-half-read",
        "bets",
        "bet_cells.py",
        '        if ("landed_ms" in trial) != ("deadline_ms" in trial):  # written together\n',
        "        if False:\n",
        (
            f"{_BETS}::test_one_bet_that_cannot_be_read_never_stops_the_pass",
            f"{_BETS}::test_no_shape_of_a_bets_data_stops_the_pass_the_page_or_a_step",
        ),
        "a trial's landing and its deadline are read together or the bet is unreadable",
    ),
    Mutant(
        "bet-data-ended-without-its-day",
        "bets",
        "bet_cells.py",
        '        if measured.get("code") == "ended" and "day" not in measured:  # ended on its day'
        "\n",
        "        if False:\n",
        (
            f"{_BETS}::test_one_bet_that_cannot_be_read_never_stops_the_pass",
            f"{_BETS}::test_no_shape_of_a_bets_data_stops_the_pass_the_page_or_a_step",
        ),
        "an ended trial's counts carry the day it was ended on, or the bet is unreadable",
    ),
    Mutant(
        "bet-data-counts-unheld",
        "bets",
        "bet_cells.py",
        '_HOLDS: Final[dict[str, tuple[str, ...]]] = {"measured": ("count", "at_least", "days")}\n',
        "_HOLDS: Final[dict[str, tuple[str, ...]]] = {}\n",
        (
            f"{_BETS}::test_one_bet_that_cannot_be_read_never_stops_the_pass",
            f"{_BETS}::test_no_shape_of_a_bets_data_stops_the_pass_the_page_or_a_step",
        ),
        "how a trial ended always holds its counts, or the bet is unreadable",
    ),
    Mutant(
        "bet-damaged-key-read-anyway",
        "bets",
        "bets.py",
        '    cells["data"] = {key: value for key, value in cells["data"].items() if key not in b'
        "roken}\n",
        "",
        (
            f"{_BETS}::test_one_bet_that_cannot_be_read_never_stops_the_pass",
            f"{_BETS}::test_no_shape_of_a_bets_data_stops_the_pass_the_page_or_a_step",
        ),
        "a damaged key of a bet's data is never read: the page shows the bet without it",
    ),
    Mutant(
        "bet-nan-read-as-json",
        "bets",
        "bet_cells.py",
        '        value = json.loads(raw or "{}", parse_constant=_not_json)\n',
        '        value = json.loads(raw or "{}")\n',
        (f"{_BETS}::test_one_bet_that_cannot_be_read_never_stops_the_pass",),
        "a cell holding NaN is no JSON: the bet is unreadable and its page is answered",
    ),
    Mutant(
        "bet-damaged-bet-dropped-wiped",
        "bets",
        "bets.py",
        "                    \"UPDATE bets SET stage = 'dropped', result = ?, ended_ms = ?,\"\n",
        "                    \"UPDATE bets SET stage = 'dropped', data = '{}', result = ?,\"\n"
        '                    " ended_ms = ?,"\n',
        (f"{_BETS}::test_one_bet_that_cannot_be_read_never_stops_the_pass",),
        "a damaged bet is dropped with its cells as they were",
    ),
    Mutant(
        "bet-damaged-number-crashes",
        "bets",
        "bets.py",
        "        except (TypeError, ValueError):  # damaged on disk: named, and the bet i"
        "s left alone\n",
        "        except KeyError:\n",
        (f"{_BETS}::test_one_bet_that_cannot_be_read_never_stops_the_pass",),
        "a bet whose number cannot be read never stops the pass",
    ),
    Mutant(
        "bet-unchecked-measure-read",
        "bets",
        "bets.py",
        '        check_case(str(row[3]), {**cells["case"], "measure": cells["measure"]})\n',
        "        pass\n",
        (f"{_BETS}::test_one_bet_that_cannot_be_read_never_stops_the_pass",),
        "a bet whose case or measure no longer passes its check is unreadable",
    ),
    Mutant(
        "bet-lost-stage-read",
        "bets",
        "bets.py",
        '    if str(row[7]) not in STAGES:\n        damaged.append("stage")\n',
        "",
        (f"{_BETS}::test_one_bet_that_cannot_be_read_never_stops_the_pass",),
        "a bet in a stage Folio does not know is unreadable",
    ),
    Mutant(
        "bet-pass-reads-a-damaged-bet",
        "bets",
        "bets.py",
        "        if bet.unreadable:  # left as it is: nothing is concluded from cells tha"
        "t cannot be read\n",
        "        if False:\n",
        (f"{_BETS}::test_one_bet_that_cannot_be_read_never_stops_the_pass",),
        "the pass leaves a bet that cannot be read as it is and goes on",
    ),
    Mutant(
        "bet-step-on-a-damaged-bet",
        "bets",
        "bets.py",
        "    if bet.unreadable and not unreadable:\n",
        "    if False:\n",
        (f"{_BETS}::test_one_bet_that_cannot_be_read_never_stops_the_pass",),
        "a step on a bet that cannot be read is refused",
    ),
    Mutant(
        "bet-damaged-bet-kept-forever",
        "bets",
        "bets.py",
        "        bet = _bet_or_refuse(store, bet_id, unreadable=True)\n        if bet.unr"
        "eadable:\n",
        "        bet = _bet_or_refuse(store, bet_id)\n        if bet.unreadable:\n",
        (f"{_BETS}::test_one_bet_that_cannot_be_read_never_stops_the_pass",),
        "the person can drop a bet that cannot be read",
    ),
    Mutant(
        "bet-ended-damaged-bet-dropped",
        "bets",
        "bets.py",
        "            if bet.stage in ENDS:  # an unknown stage is no end: it can be dropped\n"
        '                raise Refused("bet_ended")\n',
        "",
        (f"{_BETS}::test_a_bet_that_cannot_be_read_ended_is_not_dropped_again",),
        "a bet that ended is not dropped again",
    ),
    Mutant(
        "bet-shares-on-the-loop",
        "bets",
        "loop.py",
        "        chosen = await asyncio.to_thread(self._next)\n",
        "        chosen = self._next()\n",
        (f"{_BETS}::test_folio_chooses_its_next_run_off_the_event_loop",),
        "Folio counts the shares and chooses its next run off the event loop",
    ),
    Mutant(
        "bet-choice-started-after-it-moved",
        "bets",
        "loop.py",
        "        if chosen is not None and not self._still(chosen.proposal):\n",
        "        if False:\n",
        (f"{_BETS}::test_a_choice_that_moved_while_folio_chose_is_not_started",),
        "what moved on while Folio chose is not started",
    ),
    Mutant(
        "bet-choice-started-beside-a-run",
        "bets",
        "loop.py",
        "        chosen = await asyncio.to_thread(self._next)\n        if self._busy():\n",
        "        chosen = await asyncio.to_thread(self._next)\n        if False:\n",
        (f"{_BETS}::test_folio_starts_nothing_when_a_run_began_while_it_chose",),
        "one run at a time, also when a run began while Folio chose",
    ),
    Mutant(
        "run-moved-written-over",
        "bets",
        "review.py",
        '    if not deps.store.save_run_in(run, _LOOKED_AT, released="", stage="review"):'
        "\n        return False\n",
        '    deps.store.save_run(run, released="", stage="review")\n',
        (f"{_BETS}::test_a_look_that_read_the_prototype_before_its_trial_writes_nothing_over_it",),
        "a look's write for another commit writes nothing over a run that moved on",
    ),
    Mutant(
        "run-ci-mark-written-over",
        "bets",
        "review.py",
        "        if not store.save_run_in(run, _LOOKED_AT, ci=True):  # whatever the proj"
        "ect's files say\n            return None\n",
        "        store.save_run(run, ci=True)\n",
        (f"{_BETS}::test_a_look_that_read_the_prototype_before_its_trial_writes_nothing_over_it",),
        "a look's CI mark writes nothing over a run that moved on",
    ),
    Mutant(
        "bet-stopped-prototype-unwatched",
        "bets",
        "bets.py",
        '        if not store.stop_run_in(run, ("review",), note=note, watched=True):\n',
        '        if not store.stop_run_in(run, ("review",), note=note):\n',
        (
            f"{_BETS}::test_a_step_whose_close_never_ran_is_closed_by_the_next_pass",
            f"{_BETS}::test_a_prototype_merged_after_the_step_ends_its_bet_merged",
        ),
        "a prototype's run a step stopped is watched from that step on",
    ),
    Mutant(
        "bet-stopped-prototype-not-watched",
        "bets",
        "loop.py",
        "        await bet_steps.watch(deps)  # a prototype a step stopped, until its end is seen"
        "\n",
        "",
        (
            f"{_BETS}::test_a_close_that_failed_is_tried_again_until_the_end_is_seen",
            f"{_BETS}::test_a_step_whose_close_never_ran_is_closed_by_the_next_pass",
        ),
        "each pass looks at a prototype a step stopped until its end is seen",
    ),
    Mutant(
        "bet-close-seen-before-it-is",
        "bets",
        "bet_steps.py",
        "                await asyncio.to_thread(host.close, pull)\n                return True\n",
        "                await asyncio.to_thread(host.close, pull)\n",
        (f"{_BETS}::test_a_close_that_failed_is_tried_again_until_the_end_is_seen",),
        "a pull request closed again is seen closed at the next look, not taken for closed",
    ),
    Mutant(
        "bet-prototype-watched-forever",
        "bets",
        "bet_steps.py",
        '    await asyncio.to_thread(store.save_run_in, run, ("stopped",), watched=False)\n',
        "",
        (
            f"{_BETS}::test_a_close_that_failed_is_tried_again_until_the_end_is_seen",
            f"{_BETS}::test_a_local_prototype_is_watched_until_its_branch_is_gone",
        ),
        "nothing is asked about a prototype once its end was seen",
    ),
    Mutant(
        "bet-closed-again-left-queued",
        "bets",
        "bet_steps.py",
        "                    pull = await asyncio.to_thread(host.dequeue, pull)\n",
        "",
        (f"{_BETS}::test_a_close_that_failed_is_tried_again_until_the_end_is_seen",),
        "a stopped prototype's open pull request is taken out of the merge queue",
    ),
    Mutant(
        "bet-local-merge-after-the-step-unseen",
        "bets",
        "bet_steps.py",
        '        return state == "merged" or None\n',
        "        return None\n",
        (f"{_BETS}::test_a_local_prototype_merged_by_git_during_the_step_ends_its_bet_merged",),
        "a local prototype merged by git before its end was seen ends its bet merged",
    ),
    Mutant(
        "bet-local-gone-branch-merge-unseen",
        "bets",
        "bet_steps.py",
        '    return gitcmd.git(["merge-base", "--is-ancestor", head, f"refs/heads/{base}"], folder'
        ").ok\n",
        "    return False\n",
        (f"{_BETS}::test_a_local_prototype_is_watched_until_its_branch_is_gone",),
        "a local prototype's branch gone after a merge: its head on the base says merged",
    ),
    Mutant(
        "bet-local-gone-branch-watched",
        "bets",
        "bet_steps.py",
        '    if state in ("merged", "open"):\n',
        "    if True:\n",
        (f"{_BETS}::test_a_local_prototype_is_watched_until_its_branch_is_gone",),
        "a local prototype whose branch is gone unmerged is seen closed",
    ),
    Mutant(
        "bet-merge-later-ends-another-bet",
        "bets",
        "bets.py",
        '                if (one.data.get("prototype") or {}).get("proposal") == run.proposal\n',
        "                if True\n",
        (f"{_BETS}::test_a_merge_seen_later_ends_that_prototypes_bet_only",),
        "a merge seen after the step ends that prototype's bet only",
    ),
    Mutant(
        "bet-merge-withdraws-a-started-trial",
        "bets",
        "bets.py",
        '            if trial is None and proposal is not None and proposal.state == "queued":\n',
        "            if proposal is not None:\n",
        (f"{_BETS}::test_a_merge_seen_after_the_bet_moved_on_rewrites_nothing",),
        "a trial that started goes on when its prototype is seen merged, and that is logged",
    ),
    Mutant(
        "bet-merge-rewrites-another-end",
        "bets",
        "bets.py",
        '        if bet.stage == "shelved" and bet.result.get("code") == "shelved":\n',
        '        if bet.stage == "shelved":\n',
        (f"{_BETS}::test_a_merge_seen_after_the_bet_moved_on_rewrites_nothing",),
        "a bet that ended otherwise is not rewritten by a merge seen later",
    ),
    Mutant(
        "bet-merge-writes-a-damaged-bet",
        "bets",
        "bets.py",
        "        if bet is None or bet.unreadable:\n",
        "        if bet is None:\n",
        (f"{_BETS}::test_a_merge_seen_on_a_bet_that_cannot_be_read_writes_nothing",),
        "a merge seen later writes nothing over a bet that cannot be read",
    ),
    Mutant(
        "bet-end-guard-any-old-code",
        "bets",
        "bets.py",
        "        THEN json_extract(OLD.result, '$.code') = 'shelved'\n",
        "        THEN 1\n",
        (f"{_BETS}::test_folio_db_lets_only_a_shelved_prototype_say_afterwards_it_was_merged",),
        "only a shelved prototype's code shelved may become prototype_merged",
    ),
    Mutant(
        "bet-end-guard-any-end",
        "bets",
        "bets.py",
        "    AND NOT (OLD.stage = 'shelved' AND NEW.stage = 'shelved' AND CASE\n",
        "    AND NOT (OLD.stage IN ('shelved', 'kept') AND NEW.stage = OLD.stage AND CASE\n",
        (f"{_BETS}::test_folio_db_lets_only_a_shelved_prototype_say_afterwards_it_was_merged",),
        "the one change folio.db lets an ended bet make is for a shelved bet only",
    ),
    Mutant(
        "bet-merged-prototype-unnoted",
        "bets",
        "bets.py",
        '        _note_prototype(bet, run)\n        _end(store, bet, "shelved", _shelved_with(bet,'
        ' "prototype_merged"), stamp)\n',
        '        _end(store, bet, "shelved", _shelved_with(bet, "prototype_merged"), stamp)\n',
        (
            f"{_BETS}::test_a_prototype_merged_before_any_pass_saw_it_keeps_its_branch_and_what_it_found",
        ),
        "prototype_merged keeps its branch and what it established",
    ),
    Mutant(
        "bet-trial-go-at-any-stage",
        "bets",
        "bets.py",
        '        if bet.stage != "prototype":\n            raise Refused("bet_not_a_prototype")\n '
        "       _charter_check(bet.case, in_force, passed=True)\n        allow(bet, services)\n",
        "        _charter_check(bet.case, in_force, passed=True)\n        allow(bet, services)\n",
        (f"{_BETS}::test_each_decision_belongs_to_its_stage",),
        "the go before the trial belongs to the prototype (bet_not_a_prototype)",
    ),
    Mutant(
        "bet-prototype-thread-kept",
        "bets",
        "bet_steps.py",
        "            await deps.thread.stop(session_id)\n",
        "            pass\n",
        (f"{_BETS}::test_a_close_that_failed_is_tried_again_until_the_end_is_seen",),
        "a prototype's coding thread is stopped when the person moves on",
    ),
    Mutant(
        "bet-fork-branch-taken-for-the-runs",
        "bets",
        "bet_pulls.py",
        '    return str(pull.get("headRefName") or "") if head.casefold() == repo.casefold() else '
        '""\n',
        '    return str(pull.get("headRefName") or "")\n',
        (f"{_BETS}::test_the_ide_refuses_to_merge_a_building_prototypes_own_pull_request",),
        "a fork's branch of the same name is not the run's: its pull request merges",
    ),
    Mutant(
        "bet-runs-of-any-source",
        "bets",
        "store.py",
        '                f" (SELECT id FROM proposals WHERE source = ? AND kind = ?){among}"\n',
        "                f\" (SELECT id FROM proposals WHERE ? <> '' AND kind = ?){among}\"\n",
        (f"{_BETS}::test_a_prototypes_pull_request_is_known_wherever_its_merge_is_asked",),
        "only a bet's prototype is never merged, not another source's work of that kind",
    ),
    Mutant(
        "bet-runs-of-any-kind",
        "bets",
        "store.py",
        '                f" (SELECT id FROM proposals WHERE source = ? AND kind = ?){among}"\n',
        "                f\" (SELECT id FROM proposals WHERE source = ? AND ? <> ''){among}\"\n",
        (f"{_BETS}::test_a_prototypes_pull_request_is_known_wherever_its_merge_is_asked",),
        "only a bet's prototype is never merged, never its trial",
    ),
    Mutant(
        "bet-merge-queue-unread",
        "bets",
        "github.py",
        '        queued=bool(node.get("isInMergeQueue")),\n',
        "        queued=False,\n",
        (f"{_GITHUB}::test_a_pull_request_in_the_merge_queue_is_taken_out_of_it_on_github",),
        "GitHub's isInMergeQueue is read",
    ),
    Mutant(
        "bet-merge-queue-unasked",
        "bets",
        "github.py",
        "      author { login } isCrossRepository createdAt isInMergeQueue\n",
        "      author { login } isCrossRepository createdAt\n",
        (f"{_GITHUB}::test_a_pull_request_in_the_merge_queue_is_taken_out_of_it_on_github",),
        "GitHub is asked whether a pull request is in the merge queue",
    ),
    Mutant(
        "bet-dequeue-not-sent",
        "bets",
        "github.py",
        '        self._q(_DEQUEUE, {"id": pull.id})\n',
        "",
        (f"{_GITHUB}::test_a_pull_request_in_the_merge_queue_is_taken_out_of_it_on_github",),
        "the dequeue is sent to GitHub",
    ),
    Mutant(
        "bet-dequeue-misnamed",
        "bets",
        "github.py",
        "  dequeuePullRequest(input: {id: $id}) { mergeQueueEntry { id } }\n",
        "  dequeuePullRequests(input: {id: $id}) { mergeQueueEntry { id } }\n",
        (f"{_GITHUB}::test_a_pull_request_in_the_merge_queue_is_taken_out_of_it_on_github",),
        "the dequeue is GitHub's dequeuePullRequest mutation",
    ),
    Mutant(
        "bet-withdrawn-removal-uncounted",
        "bets",
        "bets.py",
        '                return _end(store, bet, "kept", {**measured, "code": "removal_withdrawn"}'
        ", stamp)\n",
        '                return _end(store, bet, "kept", {"code": "removal_withdrawn"}, stamp)\n',
        (f"{_BETS}::test_a_removal_not_started_yet_is_withdrawn",),
        "a withdrawn removal keeps the counts",
    ),
    Mutant(
        "bet-refused-removal-uncounted",
        "bets",
        "bets.py",
        '        _end(store, bet, "kept", {**measured, "code": "removal_refused"}, stamp)\n',
        '        _end(store, bet, "kept", {"code": "removal_refused"}, stamp)\n',
        (f"{_BETS}::test_a_removal_turned_down_keeps_the_bet",),
        "a removal the person turned down keeps the counts",
    ),
    Mutant(
        "bet-removed-without-its-run",
        "bets",
        "bets.py",
        '    return {**measured, "removal_run": run.id if run else ""}\n',
        '    return {**measured, "removal_run": ""}\n',
        (f"{_BETS}::test_an_unused_trial_is_removed_by_its_prepared_work_with_the_counts",),
        "unused and ended name the removal run",
    ),
    Mutant(
        "bet-retried-removal-forgets-the-trial",
        "bets",
        "bets.py",
        '            "trial_run": trial_run.id if trial_run is not None else "",\n',
        '            "trial_run": "",\n',
        (f"{_BETS}::test_a_failed_removal_is_queued_again_then_waits",),
        "a removal queued again says what the trial landed",
    ),
    Mutant(
        "bet-page-counts-cases-past-their-case",
        "bets",
        "bets.py",
        '        "past_case": {"open": sum(1 for b in every if b.stage in PAST_CASE), "of": MAX_PA'
        "ST_CASE},\n",
        '        "past_case": {"open": sum(1 for b in every if b.stage in OPEN), "of": MAX_PAST_CA'
        "SE},\n",
        (f"{_BETS}::test_one_bet_at_a_time_counts_a_removal_and_a_restore",),
        "the page counts the bets past their case, x of 1",
    ),
    Mutant(
        "bet-discovery-rounds-forgotten",
        "bets",
        "bets.py",
        "    held = [*_discoveries(store, project, stamp), stamp]\n",
        "    held = [stamp]\n",
        (f"{_BETS}::test_a_discovery_round_counts_against_the_bets_share",),
        "every discovery round in the window counts",
    ),
    Mutant(
        "bet-discovery-rounds-of-every-project",
        "bets",
        "bets.py",
        '    return f"bets.discovered.{project}"\n',
        '    return "bets.discovered"\n',
        (f"{_BETS}::test_a_discovery_round_counts_against_the_bets_share",),
        "discovery rounds count per project",
    ),
    Mutant(
        "bet-uses-kept-ten",
        "bets",
        "bets.py",
        "MAX_USES: Final[int] = MAX_AT_LEAST\n",
        "MAX_USES: Final[int] = 10\n",
        (f"{_BETS}::test_a_thousand_uses_are_kept_and_then_the_oldest_goes",),
        "1000 uses kept per bet",
    ),
    Mutant(
        "bet-uses-unbounded",
        "bets",
        "bets.py",
        '        bet.data["uses"] = [*uses, stamp][-MAX_USES:]\n',
        '        bet.data["uses"] = [*uses, stamp]\n',
        (f"{_BETS}::test_a_thousand_uses_are_kept_and_then_the_oldest_goes",),
        "1000 uses kept per bet",
    ),
    Mutant(
        "bet-established-unbounded",
        "bets",
        "bets.py",
        "ESTABLISHED_CHARS: Final[int] = 900\n",
        "ESTABLISHED_CHARS: Final[int] = 901\n",
        (f"{_BETS}::test_what_a_prototype_established_is_kept_to_nine_hundred_characters",),
        "900 characters of what a prototype established",
    ),
    Mutant(
        "bet-earlier-prototypes-four",
        "bets",
        "bets.py",
        "EARLIER_PROTOTYPES: Final[int] = 3\n",
        "EARLIER_PROTOTYPES: Final[int] = 4\n",
        (f"{_BETS}::test_a_later_prototype_is_told_of_the_three_newest_earlier_ones",),
        "the 3 newest earlier prototypes are told",
    ),
    Mutant(
        "bet-end-not-looked-at",
        "bets",
        "bet_steps.py",
        '    "end": "trial",\n',
        "",
        (f"{_BETS}::test_the_end_and_the_undo_look_at_their_run_first",),
        "the end of a trial looks at its run first",
    ),
    Mutant(
        "bet-undo-not-looked-at",
        "bets",
        "bet_steps.py",
        '    "restore": "removal",\n',
        "",
        (f"{_BETS}::test_the_end_and_the_undo_look_at_their_run_first",),
        "an undo looks at its removal first",
    ),
    Mutant(
        "bet-look-without-github-goes-on",
        "bets",
        "review.py",
        '            raise GitHubError("GitHub is not connected.", code="not_connected")\n',
        "            return\n",
        (f"{_BETS}::test_a_step_waits_while_github_is_not_connected",),
        "without GitHub a step waits (bet_pull_unread)",
    ),
    Mutant(
        "bet-look-lands-a-local-run",
        "bets",
        "review.py",
        "    await _look_local(deps, run, land=False)\n",
        "    await _look_local(deps, run)\n",
        (f"{_BETS}::test_a_steps_look_never_merges",),
        "a step's look never merges",
    ),
    Mutant(
        "bet-use-on-the-loop",
        "bets",
        "bet_steps.py",
        "    bet = await asyncio.to_thread(note_use, folio.store, bet_id)\n",
        "    bet = note_use(folio.store, bet_id)\n",
        (f"{_BETS}::test_the_bets_routes_never_touch_folio_db_on_the_event_loop",),
        "a use is written off the event loop",
    ),
    Mutant(
        "bet-undo-on-the-loop",
        "bets",
        "bet_steps.py",
        "    return await asyncio.to_thread(restore, store, bet_id, say=say, in_force=in_force)\n",
        "    return restore(store, bet_id, say=say, in_force=in_force)\n",
        (f"{_BETS}::test_the_bets_routes_never_touch_folio_db_on_the_event_loop",),
        "an undo runs off the event loop",
    ),
    Mutant(
        "bet-shelve-reread-on-the-loop",
        "bets",
        "bet_steps.py",
        "        await close_prototype(folio.deps, waiting)\n        return await asyncio.to_threa"
        "d(_bet_or_refuse, store, bet_id, unreadable=True)\n",
        "        await close_prototype(folio.deps, waiting)\n        return _bet_or_refuse(store, "
        "bet_id, unreadable=True)\n",
        (f"{_BETS}::test_the_bets_routes_never_touch_folio_db_on_the_event_loop",),
        "a shelve reads its bet again off the event loop",
    ),
    Mutant(
        "bet-cases-written-unlocked",
        "bets",
        "bets.py",
        "    conn, lock = _db(store)\n    with lock:\n        waiting = [b for b in bets(store, pr"
        'oject, stages=("case",))]\n',
        "    conn, lock = _db(store)\n    if True:\n        waiting = [b for b in bets(store, proj"
        'ect, stages=("case",))]\n',
        (f"{_BETS}::test_cases_written_at_once_never_pass_three",),
        "two cases written at once: at most 3 wait",
    ),
    Mutant(
        "bet-goes-unlocked",
        "bets",
        "bets.py",
        "    conn, lock = _db(store)\n    with lock:\n        bet = _bet_or_refuse(store, bet_id)"
        '\n        if bet.stage != "case":\n',
        "    conn, lock = _db(store)\n    if True:\n        bet = _bet_or_refuse(store, bet_id)\n "
        '       if bet.stage != "case":\n',
        (f"{_BETS}::test_two_goes_at_once_take_one_bet_past_its_case",),
        "two goes at once: one bet past its case",
    ),
    Mutant(
        "bet-gone-project-steps",
        "bets",
        "bet_steps.py",
        "    if project is None or project.gone:\n",
        "    if project is None:\n",
        (f"{_BETS}::test_a_gone_project_has_no_bets_page_and_no_step",),
        "a gone project is bet_no_project",
    ),
    Mutant(
        "bet-go-at-any-stage",
        "bets",
        "bets.py",
        '        bet = _bet_or_refuse(store, bet_id)\n        if bet.stage != "case":\n           '
        ' raise Refused("bet_not_a_case")\n        _busy(store, bet)\n',
        "        bet = _bet_or_refuse(store, bet_id)\n        _busy(store, bet)\n",
        (f"{_BETS}::test_a_bet_that_ended_stays_as_it_ended",),
        "the go belongs to the case (bet_not_a_case)",
    ),
    Mutant(
        "bet-trial-without-a-prototype-to-see",
        "bets",
        "bets.py",
        '        if prototype is None:\n            raise Refused("bet_prototype_not_ready")\n',
        "        if prototype is None:\n            return bet, prototype  # type: ignore[return-v"
        "alue]\n",
        (f"{_BETS}::test_the_trial_waits_for_a_prototype_to_see",),
        "no trial with nothing in review to see (bet_prototype_not_ready)",
    ),
    Mutant(
        "bet-prototype-before-the-first-visit",
        "bets",
        "bet_steps.py",
        '        if not confirmed:\n            raise Refused("bet_first_visit")\n',
        '        if False:\n            raise Refused("bet_first_visit")\n',
        (f"{_BETS}::test_only_the_person_moves_a_bet_and_a_refusal_names_its_reason",),
        "no prototype before the person's first visit (bet_first_visit)",
    ),
    Mutant(
        "bet-failed-prototype-only",
        "bets",
        "bets.py",
        '    if run.state in ("failed", "declined", "closed"):\n        proto.update(\n',
        '    if run.state in ("failed",):\n        proto.update(\n',
        (f"{_BETS}::test_a_later_prototype_is_never_told_of_a_branch_that_is_gone",),
        "a prototype whose run fails, is declined or closed is shelved prototype_<state>",
    ),
    Mutant(
        "bet-declined-prototype-hangs",
        "bets",
        "bets.py",
        '    if run.state in ("failed", "declined", "closed"):\n        proto.update(\n',
        '    if run.state in ("failed", "closed"):\n        proto.update(\n',
        (f"{_BETS}::test_a_later_prototype_is_never_told_of_a_branch_that_is_gone",),
        "a declined prototype is shelved prototype_declined",
    ),
    Mutant(
        "bet-closed-prototype-hangs",
        "bets",
        "bets.py",
        '    if run.state in ("failed", "declined", "closed"):\n        proto.update(\n',
        '    if run.state in ("failed", "declined"):\n        proto.update(\n',
        (f"{_BETS}::test_a_later_prototype_is_never_told_of_a_branch_that_is_gone",),
        "a closed prototype is shelved prototype_closed",
    ),
    Mutant(
        "bet-closed-trial-hangs",
        "bets",
        "bets.py",
        '    if run.state in ("failed", "declined", "closed"):\n        _end(store, bet, "shelved"'
        ', {"code": "trial_not_built", "run": run.id}, stamp)\n',
        '    if run.state in ("failed", "declined"):\n        _end(store, bet, "shelved", {"code":'
        ' "trial_not_built", "run": run.id}, stamp)\n',
        (f"{_BETS}::test_a_trial_that_was_not_built_is_shelved",),
        "a closed trial ends as never built",
    ),
    Mutant(
        "bet-declined-trial-only-failed-closed",
        "bets",
        "bets.py",
        '    if run.state in ("failed", "declined", "closed"):\n        _end(store, bet, "shelved"'
        ', {"code": "trial_not_built", "run": run.id}, stamp)\n',
        '    if run.state in ("failed", "closed"):\n        _end(store, bet, "shelved", {"code": "'
        'trial_not_built", "run": run.id}, stamp)\n',
        (f"{_BETS}::test_a_trial_that_was_not_built_is_shelved",),
        "a declined trial ends as never built",
    ),
    Mutant(
        "bet-ended-trial-not-stopped",
        "bets",
        "bets.py",
        '        return _end(store, bet, "shelved", {"code": "trial_stopped"}, stamp)\n',
        '        return _end(store, bet, "shelved", {"code": "trial_not_built"}, stamp)\n',
        (f"{_BETS}::test_the_person_can_end_a_trial_that_has_not_landed",),
        "a trial ended before it landed ends trial_stopped",
    ),
    Mutant(
        "bet-ended-trial-still-runs",
        "bets",
        "bets.py",
        '            store.update_proposal(proposal.id, state="superseded", note=say("bet.ended_no'
        'te"))\n',
        "            pass\n",
        (f"{_BETS}::test_the_person_can_end_a_trial_that_has_not_landed",),
        "a trial ended before it ran never runs",
    ),
    Mutant(
        "bet-withdrawn-removal-said-restored",
        "bets",
        "bets.py",
        '                return _end(store, bet, "kept", {**measured, "code": "removal_withdrawn"}'
        ", stamp)\n",
        '                return _end(store, bet, "kept", {**measured, "code": "restored"}, stamp)'
        "\n",
        (f"{_BETS}::test_a_removal_not_started_yet_is_withdrawn",),
        "a withdrawn removal ends removal_withdrawn",
    ),
    Mutant(
        "bet-dropped-reopens",
        "bets",
        "bets.py",
        "WHEN (OLD.stage IN ('kept', 'dropped', 'shelved')",
        "WHEN (OLD.stage IN ('kept', 'shelved')",
        (f"{_BETS}::test_a_bet_that_ended_stays_as_it_ended",),
        "folio.db keeps a dropped bet dropped",
    ),
    Mutant(
        "bet-trial-start-moves",
        "bets",
        "bets.py",
        "BEFORE UPDATE OF measure, trial_ms ON bets WHEN OLD.trial_ms > 0",
        "BEFORE UPDATE OF measure ON bets WHEN OLD.trial_ms > 0",
        (f"{_BETS}::test_the_measure_can_change_before_the_trial_and_never_after",),
        "folio.db refuses a change of when the trial started",
    ),
    Mutant(
        "bet-measure-moves-in-folio-db",
        "bets",
        "bets.py",
        "BEFORE UPDATE OF measure, trial_ms ON bets WHEN OLD.trial_ms > 0",
        "BEFORE UPDATE OF trial_ms ON bets WHEN OLD.trial_ms > 0",
        (f"{_BETS}::test_the_measure_can_change_before_the_trial_and_never_after",),
        "folio.db refuses a change of the measure once the trial started",
    ),
    Mutant(
        "bet-stopped-prototype-counted-closed",
        "bets",
        "store.py",
        '            if not self._put_run_in(run, states, "stopped", "done", note, data):\n',
        '            if not self._put_run_in(run, states, "closed", "done", note, data):\n',
        (f"{_BETS}::test_a_bet_from_case_to_removal_and_back_on_a_project_without_github",),
        "a stopped prototype's run counts neither for the level nor in the record",
    ),
    Mutant(
        "bet-stopped-prototype-work-kept",
        "bets",
        "store.py",
        "            self._conn.execute(\n                \"UPDATE proposals SET state = 'supersed"
        "ed', updated_ms = ? WHERE id = ?\",\n                (now_ms(), run.proposal),\n         "
        "   )\n",
        "",
        (f"{_BETS}::test_shelving_at_the_window_ends_the_prototypes_run",),
        "the stop supersedes the prototype's work",
    ),
    Mutant(
        "bet-dequeue-unsaid",
        "bets",
        "review.py",
        '    pull = await asyncio.to_thread(host.dequeue, pull)\n    builder._note(deps, run, "rev'
        'iew", deps.say("journal.pull_dequeued"))\n',
        "    pull = await asyncio.to_thread(host.dequeue, pull)\n",
        (f"{_BETS}::test_folio_takes_a_prototypes_pull_request_out_of_the_merge_queue",),
        "Folio's dequeue leaves a line in the history",
    ),
    Mutant(
        "bet-close-unsaid",
        "bets",
        "bet_steps.py",
        '    await asyncio.to_thread(store.write, run.id, "review", kept)\n    deps.changed()\n',
        "    deps.changed()\n",
        (f"{_BETS}::test_shelving_at_the_window_ends_the_prototypes_run",),
        "its history says, in the person's language, that the prototype stays on its branch",
    ),
    Mutant(
        "bet-landing-asked-every-pass",
        "bets",
        "bets.py",
        '    if bet.measure.get("kind") == "references":\n        if _asked_lately(bet, stamp):\n '
        "           return False\n",
        '    if bet.measure.get("kind") == "references":\n        if False:\n            return Fa'
        "lse\n",
        (f"{_BETS}::test_a_github_fetch_that_fails_counts_nothing_and_is_asked_once_an_hour",),
        "the landing asks git once an hour",
    ),
    Mutant(
        "bet-closed-again-dequeue-unsaid",
        "bets",
        "bet_steps.py",
        '                    await asyncio.to_thread(store.write, run.id, "review", dequeued)\n',
        "",
        (f"{_BETS}::test_a_close_that_failed_is_tried_again_until_the_end_is_seen",),
        "taking a stopped prototype out of the queue leaves a line in its history",
    ),
    Mutant(
        "bet-closed-again-written-on-the-loop",
        "bets",
        "bet_steps.py",
        '                    await asyncio.to_thread(store.write, run.id, "review", dequeued)\n',
        '                    store.write(run.id, "review", dequeued)\n',
        (f"{_BETS}::test_the_bets_routes_never_touch_folio_db_on_the_event_loop",),
        "the close of a prototype writes off the event loop",
    ),
    Mutant(
        "bet-switch-of-one-letter",
        "bets",
        "bets.py",
        '_SWITCH: Final[re.Pattern[str]] = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{1,62}")\n',
        '_SWITCH: Final[re.Pattern[str]] = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,62}")\n',
        (f"{_BETS}::test_a_switch_is_one_name_of_two_to_sixty_three_characters",),
        "a switch of 2 to 63 characters",
    ),
    Mutant(
        "bet-switch-of-sixty-four",
        "bets",
        "bets.py",
        '_SWITCH: Final[re.Pattern[str]] = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{1,62}")\n',
        '_SWITCH: Final[re.Pattern[str]] = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{1,63}")\n',
        (f"{_BETS}::test_a_switch_is_one_name_of_two_to_sixty_three_characters",),
        "a switch of 2 to 63 characters",
    ),
    Mutant(
        "bet-work-at-other-levels",
        "bets",
        "bets.py",
        'LEVELS: Final[dict[str, int]] = {"prototype": 3, "trial": 3, "removal": 2, "restore": 2}'
        "\n",
        'LEVELS: Final[dict[str, int]] = {"prototype": 3, "trial": 2, "removal": 2, "restore": 3}'
        "\n",
        (f"{_BETS}::test_each_piece_of_a_bets_work_has_its_kind_level_and_size",),
        "a prototype and a trial count at level 3, a removal and a restore at level 2",
    ),
    Mutant(
        "bet-draft-of-more-tokens",
        "bets",
        "bets.py",
        "DRAFT_MAX_TOKENS: Final[int] = 1_600\n",
        "DRAFT_MAX_TOKENS: Final[int] = 1_601\n",
        (f"{_BETS}::test_a_case_drafted_from_an_opportunity_passes_the_same_checks",),
        "a case is drafted in 1,600 tokens at most",
    ),
    Mutant(
        "bet-git-warning-concludes-nothing",
        "bets",
        "bets.py",
        "    if hit.code == 1 and not hit.out.strip():\n",
        "    if hit.code == 1 and not hit.err.strip():\n",
        (f"{_BETS}::test_nothing_matched_is_nothing_matched_beside_a_warning",),
        "git's nothing matched is a count of 0, also beside a warning",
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
    parser.add_argument("--jobs", type=int, default=default_jobs(), help="Mutants at once.")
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

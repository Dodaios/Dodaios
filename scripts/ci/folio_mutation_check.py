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
    "tests/unit/folio/test_folio_decisions.py",
    # Folio's policy (#2355): its rule tests, the logs they are written in, and the stand-in
    # for the kernel's sequential test they run with in CI's light install.
    "tests/unit/folio/test_folio_policy",
    "tests/unit/folio/policy_log.py",
    "tests/fakes/fake_range.py",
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
#: The rules of Folio's policy, one test each, with a stand-in for the kernel's test (#2355).
_RULES = "tests/unit/folio/test_folio_policy_rules.py"
#: The running app runs the learning round of Folio's rules, and only while allowed.
_WIRING = "tests/unit/folio/test_folio_policy_wiring.py"


@dataclass(frozen=True)
class Mutant:
    """One planted fault: ``find`` (exactly once in ``file``) becomes ``replace``."""

    name: str
    #: ``choice``, ``record``, ``goals``, ``lessons``, ``judge``, ``policy`` (Folio's own rules,
    #: their gate and their learner, #2355) or ``map`` (the capability map).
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
        "return abs(gained) / span, doubt",
        "return gained / span, doubt",
        (f"{_LEARNING}::test_the_kind_of_work_whose_record_moves_the_most_comes_first",),
        "learning progress counts in either direction: a fall like a rise",
    ),
    Mutant(
        "no-doubt",
        "choice",
        "choice.py",
        "span, doubt / math.sqrt(cell.settled),",
        "span, 0 * doubt / math.sqrt(cell.settled),",
        (f"{_LEARNING}::test_the_kind_of_work_whose_record_moves_the_most_comes_first",),
        "of two with the same progress, the one with fewer runs first",
    ),
    Mutant(
        "no-wait-weight",
        "choice",
        "choice.py",
        "settled), wait * waited",
        "settled), 0 * wait * waited",
        (f"{_LEARNING}::test_work_still_being_learned_gains_weight_while_it_waits",),
        "a kind of work still being learned gains weight while it waits",
    ),
    Mutant(
        "losing-not-first",
        "choice",
        "policy.py",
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
        'return "due" if _waited(cell, now) >= rules.look_again_ms else "mastered"',
        'return "mastered"',
        (f"{_LEARNING}::test_mastered_work_is_looked_at_again_after_twelve_days",),
        "mastered work is looked at again after twelve days without a run",
    ),
    Mutant(
        "never-flat",
        "choice",
        "choice.py",
        'and abs(gained) < rules["choice.flat_gain"]:\n        return "flat"\n',
        'and abs(gained) < rules["choice.flat_gain"]:\n        return "learning"\n',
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
        'and abs(gained) < rules["choice.flat_gain"]:',
        'and gained < rules["choice.flat_gain"]:',
        (
            f"{_LEARNING}::test_from_ten_runs_a_change_of_two_clean_merges_either_way_keeps_work_learning",
        ),
        "from ten runs on, a fall in clean merges keeps a kind of work learning like a rise",
    ),
    Mutant(
        "flat-gain-one",
        "choice",
        "policy.py",
        '"choice.flat_gain",\n        2,',
        '"choice.flat_gain",\n        1,',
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
        "return abs(gained) / span, doubt",
        "return abs(gained), doubt",
        (f"{_LEARNING}::test_learning_progress_is_the_change_divided_by_the_runs_compared",),
        "the progress of a kind still being learned is its change divided by the runs compared",
    ),
    Mutant(
        "progress-over-four",
        "choice",
        "choice.py",
        "return abs(gained) / span, doubt",
        "return abs(gained) / 4, doubt",
        (f"{_LEARNING}::test_learning_progress_is_the_change_divided_by_the_runs_compared",),
        "the change is divided by the runs compared: 4, or half the runs while there are fewer",
    ),
    Mutant(
        "doubt-two",
        "choice",
        "policy.py",
        '"choice.doubt",\n        1.0,',
        '"choice.doubt",\n        2.0,',
        (f"{_LEARNING}::test_the_doubt_is_one_over_the_square_root_of_the_runs",),
        "a doubt of 1 divided by the square root of the runs",
    ),
    Mutant(
        "doubt-half",
        "choice",
        "policy.py",
        '"choice.doubt",\n        1.0,',
        '"choice.doubt",\n        0.5,',
        (f"{_LEARNING}::test_the_doubt_is_one_over_the_square_root_of_the_runs",),
        "a doubt of 1 divided by the square root of the runs",
    ),
    Mutant(
        "wait-weight-two",
        "choice",
        "policy.py",
        '"choice.wait_weight",\n        0.5,',
        '"choice.wait_weight",\n        2.0,',
        (f"{_LEARNING}::test_a_wait_weighs_a_half_for_every_twelve_days",),
        "0.5 for every 12 days a kind still being learned waited",
    ),
    Mutant(
        "wait-weight-quarter",
        "choice",
        "policy.py",
        '"choice.wait_weight",\n        0.5,',
        '"choice.wait_weight",\n        0.25,',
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
        "policy.py",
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
        "runner_up = max(learning, key=lambda rival: sum(terms(rival, now, rules)))",
        "runner_up = min(learning, key=lambda rival: sum(terms(rival, now, rules)))",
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
        "standing(other, now, rules) == kind and _worth(other, kind, now, rules) == worth",
        "standing(other, now, rules) == kind",
        (
            f"{_LEARNING}::test_every_reason_the_journal_gives_is_true_of_the_proposals_that_may_start",
        ),
        "the journal names the old order only when a rival is worth as much in its standing",
    ),
    Mutant(
        "project-after-source",
        "choice",
        "choice.py",
        "        candidate.place,\n        rules.source_rank(candidate.proposal.source),\n",
        "        rules.source_rank(candidate.proposal.source),\n        candidate.place,\n",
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
        "policy.py",
        '"cell.mastered_clean",\n        4,',
        '"cell.mastered_clean",\n        3,',
        (f"{_PROPERTIES}::test_mastered_and_progress_over_any_outcomes",),
        "a cell is mastered once 4 of its last 5 settled runs merged unchanged",
    ),
    Mutant(
        "mastered-without-the-newest",
        "record",
        "record.py",
        'and last[0] == "clean" and',
        "and",
        (f"{_PROPERTIES}::test_mastered_and_progress_over_any_outcomes",),
        "a cell is mastered only while the newest of its last 5 merged unchanged",
    ),
    Mutant(
        "losing-one-run-only",
        "record",
        "record.py",
        "for skip in range(1, span + 1)",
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
        "policy.py",
        '"cell.rest_after",\n        6,',
        '"cell.rest_after",\n        3,',
        (f"{_PROPERTIES}::test_losing_ground_and_resting_over_any_outcomes",),
        "a cell rests after 6 settled runs without a clean merge",
    ),
    Mutant(
        "cell-rest-never-ends",
        "record",
        "record.py",
        "            and now < self.ended_ms[0] + rules.rest_ms\n",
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
        "policy.py",
        '"rest.after",\n        3,',
        '"rest.after",\n        2,',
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
    # ------------------------------------------------------------ Folio's own rules (#2355)
    Mutant(
        "guardrail-off",
        "policy",
        "policy.py",
        "return self.rule_mastered > self.reference_mastered",
        "return False",
        (f"{_RULES}::test_a_policy_that_games_the_metric_is_refused_whatever_it_scores",),
        "a policy that would start work the fixed rule counts as mastered more often is refused",
    ),
    Mutant(
        "guardrail-by-the-rules-in-effect",
        "policy",
        "policy.py",
        "c.cell is not None and c.cell.mastered_by(FIXED)",
        "c.cell is not None and c.cell.mastered",
        (f"{_RULES}::test_the_guardrail_counts_mastered_by_the_fixed_rule_whatever_is_in_effect",),
        "the guardrail's idea of mastered is the fixed rule's, never a learned one",
    ),
    Mutant(
        "gate-lets-in-the-unsure",
        "policy",
        "policy.py",
        '    if low <= 0.0:\n        return found("undecided", "not certain yet',
        '    if low < -1.0:\n        return found("undecided", "not certain yet',
        (f"{_RULES}::test_a_range_that_includes_zero_is_not_certain_yet",),
        "a candidate goes in only when the range of the difference lies above zero",
    ),
    Mutant(
        "gate-without-enough-decisions",
        "policy",
        "policy.py",
        "    if fixed.decisions < MIN_DECISIONS:\n        return found(\n",
        "    if False:\n        return found(\n",
        (f"{_RULES}::test_too_few_decisions_drawn_by_lot_say_so",),
        "below 20 decisions drawn by lot with a known end the gate says too few",
    ),
    Mutant(
        "gate-sees-the-practice-half",
        "policy",
        "policy.py",
        '    seen = _seen(_half(decisions, "gate"))\n    fixed, added,',
        "    seen = _seen(decisions)\n    fixed, added,",
        (f"{_RULES}::test_only_the_gate_half_of_the_decisions_drawn_by_lot_is_counted",),
        "the gate counts only its half of the decisions drawn by lot, the half no learner saw",
    ),
    Mutant(
        "gate-ignores-in-effect",
        "policy",
        "policy.py",
        (
            "    if against[2] < 0.0:\n        return found(\n"
            '            "reject", f"clearly behind the policy'
        ),
        '    if False:\n        return found(\n            "reject", f"clearly behind the policy',
        (f"{_RULES}::test_a_candidate_clearly_behind_the_policy_in_effect_is_turned_down",),
        "a candidate clearly behind the policy in effect on the same decisions is turned down",
    ),
    Mutant(
        "gate-picks-with-the-lot",
        "policy",
        "policy.py",
        "            seed=None,\n            rules=rules,\n",
        "            seed=one.decision.seed,\n            rules=rules,\n",
        (f"{_RULES}::test_the_gate_judges_the_choice_a_rule_makes_without_a_lot",),
        "a rule is judged by what it picks without a lot of its own",
    ),
    Mutant(
        "unknown-ends-counted",
        "policy",
        "policy.py",
        "        if decision.outcome not in record.OUTCOMES:\n            continue\n",
        "",
        (f"{_RULES}::test_runs_that_have_not_ended_count_for_nothing",),
        "a decision whose run has not ended counts for nothing",
    ),
    Mutant(
        "gate-reads-in-run-order",
        "policy",
        "policy.py",
        "key=lambda i: hashlib.sha256(tally.runs[i].encode()).digest()",
        "key=lambda i: i",
        (f"{_RULES}::test_the_test_reads_the_differences_in_an_order_fixed_by_the_runs",),
        "the test reads the differences in an order fixed by the runs, never by how they ended",
    ),
    Mutant(
        "unmeasurable-setting-allowed",
        "policy",
        "policy.py",
        "    if not setting.replayed:\n        raise PolicyError(\n",
        "    if False:\n        raise PolicyError(\n",
        (f"{_RULES}::test_the_gate_check_refuses_what_it_cannot_measure_or_carries_more",),
        "a setting the decision log cannot measure is refused by the gate's check",
    ),
    Mutant(
        "value-may-carry-more",
        "policy",
        "policy.py",
        'set(data) != {"base", "value"}',
        'not {"base", "value"} <= set(data)',
        (f"{_RULES}::test_the_gate_check_refuses_what_it_cannot_measure_or_carries_more",),
        "a learned value is a number or an order and nothing else",
    ),
    Mutant(
        "gate-check-against-defaults",
        "policy",
        "policy.py",
        "    return current().with_value(name, value_of(text))\n",
        "    return FIXED.with_value(name, value_of(text))\n",
        (
            f"{_RULES}::test_the_gate_check_reads_the_limits_between_values_against_the_policy_in_effect",
        ),
        "the gate's check reads the limits between values against the policy in effect",
    ),
    Mutant(
        "mastered-by-a-minority",
        "policy",
        "policy.py",
        "if not span < 2 * clean <= 2 * span:",
        "if not span <= 2 * clean <= 2 * span:",
        (f"{_RULES}::test_limits_between_values_keep_a_band_honest",),
        "a kind of work is mastered only when more than half of its window merged as built",
    ),
    Mutant(
        "goal-band-unlimited",
        "policy",
        "policy.py",
        "if not target * look < opened * window:",
        "if False:",
        (f"{_RULES}::test_limits_between_values_keep_a_band_honest",),
        "a goal always asks for better than what opened it",
    ),
    Mutant(
        "tried-once-is-enough",
        "policy",
        "policy.py",
        '"choice.try_first",\n        2,\n        2,',
        '"choice.try_first",\n        2,\n        1,',
        (f"{_RULES}::test_every_kind_of_work_is_tried_twice_at_least",),
        "every kind of work is tried at least twice: the progress divides by half its runs",
    ),
    Mutant(
        "window-past-the-log",
        "policy",
        "policy.py",
        '"cell.mastered_span",\n        5,\n        3,\n        5,',
        '"cell.mastered_span",\n        5,\n        3,\n        6,',
        (f"{_RULES}::test_no_value_reads_further_back_than_the_log_keeps",),
        "no value the log measures reads further back than the newest runs it keeps",
    ),
    Mutant(
        "trial-guard-off",
        "policy",
        "policy.py",
        'if fixed.guard_fell:\n        return found("reject", f"on new',
        'if False:\n        return found("reject", f"on new',
        (f"{_RULES}::test_a_trial_that_starts_mastered_work_more_often_is_taken_back",),
        "a value on trial is taken back when it would start mastered work more often",
    ),
    Mutant(
        "trial-waits-when-worse",
        "policy",
        "policy.py",
        'if high < 0.0:\n        return found("reject", f"on new',
        'if False:\n        return found("reject", f"on new',
        (f"{_RULES}::test_a_trial_clearly_worse_is_taken_back_before_its_count_is_full",),
        "a value on trial clearly worse than the fixed rule is taken back at once",
    ),
    Mutant(
        "trial-never-ends-by-count",
        "policy",
        "policy.py",
        "    if fixed.decisions < TRIAL_DECISIONS:\n",
        "    if True:\n",
        (f"{_RULES}::test_a_trial_waits_for_its_count_and_is_then_kept_when_ahead",),
        "after 30 new decisions a trial is kept or taken back",
    ),
    Mutant(
        "trial-keeps-on-nothing",
        "policy",
        "policy.py",
        "    if fixed.ahead and alone.ahead:\n",
        "    if True:\n",
        (f"{_RULES}::test_a_trial_that_showed_nothing_is_taken_back",),
        "a trial is kept only if it still holds, never on no evidence",
    ),
    Mutant(
        "trial-ignores-the-rules-without-it",
        "policy",
        "policy.py",
        "seen = _seen(since)\n    fixed, alone, ranged, against = _both(seen, candidate, without)",
        "seen = _seen(since)\n    fixed, alone, ranged, against = _both(seen, candidate, FIXED)",
        (f"{_RULES}::test_a_trial_is_judged_by_what_it_adds_to_the_rules_in_effect",),
        "a value on trial is judged by what it adds to the rules in effect without it",
    ),
    Mutant(
        "trial-worse-than-without-waits",
        "policy",
        "policy.py",
        (
            "    if against[2] < 0.0:\n        return found(\n"
            '            "reject",\n            f"on new'
        ),
        '    if False:\n        return found(\n            "reject",\n            f"on new',
        (f"{_RULES}::test_a_trial_clearly_worse_than_the_rules_without_it_is_taken_back_at_once",),
        "a value on trial clearly worse than the rules without it is taken back at once",
    ),
    Mutant(
        "trial-on-old-decisions",
        "policy",
        "policy.py",
        "since = [d for d in log_ if d.n > _since(change.id, registry)]",
        "since = list(log_)",
        (f"{_RULES}::test_a_trial_counts_only_the_decisions_after_it_went_in",),
        "a trial counts only the decisions drawn by lot after the value went in",
    ),
    Mutant(
        "dormant-trial-kept",
        "policy",
        "policy.py",
        "    if rests is not None:\n",
        "    if False:\n",
        (f"{_RULES}::test_a_value_on_trial_with_no_effect_in_this_version_is_taken_back",),
        "a value on trial that has no effect in this version is taken back",
    ),
    Mutant(
        "recheck-oldest-first",
        "policy",
        "policy.py",
        "for listed in reversed(_ours(registry, (State.TRIAL, State.LIVE))):",
        "for listed in _ours(registry, (State.TRIAL, State.LIVE)):",
        (f"{_RULES}::test_a_kept_value_that_hurts_is_taken_back_not_the_older_one",),
        "every round the learned values in effect are judged the newest first",
    ),
    Mutant(
        "recheck-against-the-fixed-rule",
        "policy",
        "policy.py",
        "    added = _tally(gate, picked, _picks(without, gate))\n",
        "    added = _tally(gate, picked, _picks(FIXED, gate))\n",
        (
            f"{_RULES}::test_a_kept_value_is_judged_by_what_it_adds_not_against_the_fixed_rule",
            f"{_RULES}::test_a_kept_value_that_hurts_is_taken_back_not_the_older_one",
        ),
        "a kept value is judged by what it adds: with it against without it",
    ),
    Mutant(
        "update-not-rechecked",
        "policy",
        "policy.py",
        "now=now, updated=updated))",
        "now=now, updated=False))",
        (
            f"{_RULES}::test_an_app_update_takes_back_a_value_on_trial_that_does_clearly_worse_on_the_whole_log",
        ),
        "after an app update a value on trial is judged again on the gate's half of the whole log",
    ),
    Mutant(
        "learner-sees-the-gate-half",
        "policy",
        "policy.py",
        '    seen = _seen(_half(log_, "practice"))\n',
        "    seen = _seen(log_)\n",
        (f"{_RULES}::test_the_learner_never_looks_at_the_gates_half",),
        "the learner proposes from its own half of the decisions drawn by lot, never the gate's",
    ),
    Mutant(
        "learner-ignores-min",
        "policy",
        "policy.py",
        "if sum(1 for one in seen if one.decision.known) < MIN_DECISIONS:",
        "if sum(1 for one in seen) < 0:",
        (f"{_RULES}::test_the_learner_needs_enough_ended_decisions_of_its_own_half",),
        "the learner waits for 20 decisions of its own half with a known end",
    ),
    Mutant(
        "learner-picks-the-worst",
        "policy",
        "policy.py",
        "if best is None or (gain, -order) > (best[0], best[1]):",
        "if best is None or (gain, -order) < (best[0], best[1]):",
        (f"{_RULES}::test_the_learner_proposes_the_neighbour_that_did_best",),
        "the learner proposes the neighbour that did best on its half",
    ),
    Mutant(
        "learner-proposes-gaming",
        "policy",
        "policy.py",
        "if against.guard_fell or not against.ahead:",
        "if not against.ahead:",
        (f"{_RULES}::test_the_learner_never_proposes_a_value_that_games_the_metric",),
        "the learner never proposes a value that would start mastered work more often",
    ),
    Mutant(
        "learner-ignores-the-lock",
        "policy",
        "policy.py",
        "if not setting.replayed or locks.covers(_surface(), setting.name):",
        "if not setting.replayed:",
        (f"{_RULES}::test_the_learner_leaves_a_locked_setting_alone",),
        "the learner leaves a setting the person locked alone",
    ),
    Mutant(
        "two-values-at-a-time",
        "policy",
        "policy.py",
        'report["proposed"] = None if waiting else propose(registry, log_, now=now)',
        'report["proposed"] = propose(registry, log_, now=now)',
        (f"{_RULES}::test_the_learner_proposes_one_value_from_the_practice_half",),
        "the learner proposes one value at a time: never while one waits or is on trial",
    ),
    Mutant(
        "lock-freezes-the-learner",
        "policy",
        "policy.py",
        "and not locks.covers(c.surface, c.target) for c in busy",
        "for c in busy",
        (f"{_RULES}::test_a_value_the_person_locked_on_trial_does_not_stop_the_learner",),
        "a value the person locked on trial does not stop the learner",
    ),
    Mutant(
        "round-every-pass",
        "policy",
        "policy.py",
        'if not force and now - int(last.get("last_ms") or 0) < ROUND_MS:',
        "if False:",
        (f"{_RULES}::test_a_round_runs_once_a_day_and_never_while_stopped",),
        "a learning round runs at most once in 20 hours",
    ),
    Mutant(
        "skip-ignores-taken-back",
        "policy",
        "policy.py",
        "states = (State.BLOCKED, State.REVERTED, State.PROPOSED)",
        "states = (State.BLOCKED, State.PROPOSED)",
        (f"{_RULES}::test_a_value_the_person_took_back_is_not_proposed_again_for_a_month",),
        "a value the person or its trial took back is not proposed again for 30 days",
    ),
    Mutant(
        "skip-from-the-proposal",
        "policy",
        "policy.py",
        "    moved = change.updated_ms\n",
        "    moved = change.created_ms\n    return moved\n",
        (
            f"{_RULES}::test_a_value_declined_after_waiting_is_left_out_for_a_month_from_its_decline",
        ),
        "the 30 days are counted from when a value was turned down, not from its proposal",
    ),
    Mutant(
        "skip-forgets-the-waiting",
        "policy",
        "policy.py",
        '            skip.add((change.target, change.after or ""))\n            continue\n',
        "            continue\n",
        (f"{_RULES}::test_a_value_that_waits_is_never_proposed_twice",),
        "a value that waits is never proposed twice",
    ),
    Mutant(
        "skip-what-the-stop-refused",
        "policy",
        "policy.py",
        "            STOPPED_REASON,\n",
        "",
        (f"{_RULES}::test_a_value_the_stop_refused_is_proposed_once_the_stop_is_lifted",),
        "a value only the person's stop refused is not left out",
    ),
    Mutant(
        "choice-ignores-the-learned-sources",
        "policy",
        "choice.py",
        "        rules.source_rank(candidate.proposal.source),\n",
        "        SOURCE_ORDER.get(candidate.proposal.source, 9),\n",
        (f"{_RULES}::test_a_learned_value_changes_what_the_choice_and_the_record_read",),
        "the choice reads the policy in effect",
    ),
    Mutant(
        "record-ignores-the-learned-span",
        "policy",
        "record.py",
        '        span, clean = rules["cell.mastered_span"], rules["cell.mastered_clean"]\n',
        "        span, clean = MASTERED_SPAN, MASTERED_CLEAN\n",
        (f"{_RULES}::test_a_learned_value_changes_what_the_choice_and_the_record_read",),
        "the record reads the policy in effect",
    ),
    Mutant(
        "lot-reads-the-learned-sources",
        "policy",
        "choice.py",
        "SOURCE_ORDER.get(c.proposal.source, 9),",
        "policy.current().source_rank(c.proposal.source),",
        (f"{_RULES}::test_the_lot_never_reads_a_learned_value",),
        "the lot never reads a learned value: it is what every replay is measured on",
    ),
    Mutant(
        "page-measures-other-rules",
        "policy",
        "policy.py",
        'measured = last.get("policy") == in_effect.fingerprint()',
        "measured = True",
        (f"{_RULES}::test_the_page_reads_what_the_round_measured_and_never_replays",),
        "the page shows a measurement only of the rules in effect",
    ),
    Mutant(
        "page-hides-what-rests",
        "policy",
        "policy.py",
        '                "rests": _rest_shown(resting[change.target])\n',
        '                "rests": None\n                and _rest_shown(resting[change.target])\n',
        (
            f"{_RULES}::test_the_page_lists_the_values_the_newest_first_and_one_that_rests_as_resting",
        ),
        "a value with no effect in this version is shown as resting",
    ),
    Mutant(
        "page-oldest-first",
        "policy",
        "policy.py",
        'return sorted(changes, key=lambda c: (c["since_ms"], order[c["id"]]), reverse=True)',
        "return changes",
        (
            f"{_RULES}::test_the_page_lists_the_values_the_newest_first_and_one_that_rests_as_resting",
        ),
        "the page lists the values the newest first",
    ),
    Mutant(
        "pass-without-the-rules-round",
        "policy",
        "loop.py",
        "        changed = self._learn_rules(stamp) or changed\n",
        "",
        (f"{_WIRING}::test_folios_pass_runs_the_learning_round_and_says_when_a_value_moved",),
        "Folio's pass runs the learning round of its rules and says when a value moved",
    ),
    Mutant(
        "rules-round-ignores-the-stop",
        "policy",
        "loop.py",
        'stopped = night is None or bool(night.paused()) or store.meta(META_PAUSED) == "1"',
        "stopped = False",
        (
            f"{_WIRING}::test_the_learning_round_never_runs_while_self_improvement_or_folio_is_stopped",
        ),
        "the learning round never runs while self-improvement or Folio is stopped",
    ),
    Mutant(
        "start-without-the-learned-values",
        "policy",
        "loop.py",
        "    _install_rules(Path(data_dir))\n",
        "",
        (f"{_WIRING}::test_folio_reads_the_learned_values_of_its_data_folder_at_its_start",),
        "Folio reads the learned values of its data folder at its start",
    ),
    # The measure, the keep rule and the rest of #2355's second round of findings.
    Mutant(
        "lot-counted-unweighted",
        "policy",
        "policy.py",
        "        stands = weight(decision)\n",
        "        stands = 1\n",
        (f"{_RULES}::test_the_gate_weighs_a_draw_by_the_proposals_it_was_drawn_among",),
        "a run drawn among k proposals stands for k decisions, as the decision log's replay counts",
    ),
    Mutant(
        "counts-shown-past-the-decisions",
        "policy",
        "policy.py",
        "        return max(self.decisions, self.rule_stands, self.reference_stands, 1)\n",
        "        return max(self.decisions, 1)\n",
        (f"{_RULES}::test_the_counts_shown_never_say_more_than_the_decisions_drawn",),
        'the counts shown are "x of n": never more than the decisions drawn by lot',
    ),
    Mutant(
        "admitted-on-stale-evidence",
        "policy",
        "policy.py",
        "live=current().fingerprint(app)",
        "live=in_effect.fingerprint(app)",
        (f"{_RULES}::test_evidence_measured_against_a_policy_no_longer_in_effect_lets_nothing_in",),
        "a candidate measured beside a value taken back since is not let in on that measurement",
    ),
    Mutant(
        "gate-lets-in-what-adds-nothing",
        "policy",
        "policy.py",
        "    if against[1] <= 0.0:\n",
        "    if False:\n",
        (f"{_RULES}::test_a_candidate_that_adds_nothing_to_the_policy_in_effect_is_never_let_in",),
        "a candidate goes in only when it is ahead of the policy in effect too",
    ),
    Mutant(
        "gate-declines-nothing-below-zero",
        "policy",
        "policy.py",
        '    if high < 0.0:\n        return found("reject", f"clearly behind the fixed rule',
        '    if False:\n        return found("reject", f"clearly behind the fixed rule',
        (f"{_RULES}::test_a_candidate_clearly_worse_than_the_fixed_rule_is_turned_down",),
        "a candidate whose range lies below zero against the fixed rule is turned down",
    ),
    Mutant(
        "waits-for-ever",
        "policy",
        "policy.py",
        '        if str(evidence.verdict) == "undecided" and now - change.created_ms >= WAIT_MS:\n',
        "        if False:\n",
        (
            f"{_RULES}::test_a_value_declined_after_waiting_is_left_out_for_a_month_from_its_decline",
        ),
        "a candidate not shown better in 30 days is turned down",
    ),
    Mutant(
        "trial-kept-while-carried",
        "policy",
        "policy.py",
        "    if low > 0.0 and against[1] > 0.0:\n",
        "    if low > 0.0:\n",
        (f"{_RULES}::test_a_trial_that_adds_nothing_to_the_rules_without_it_is_never_kept",),
        "a value on trial is kept on its range only when it lies above zero against both",
    ),
    Mutant(
        "trial-kept-at-its-count-while-carried",
        "policy",
        "policy.py",
        "    if fixed.ahead and alone.ahead:\n",
        "    if fixed.ahead:\n",
        (f"{_RULES}::test_a_trial_that_adds_nothing_to_the_rules_without_it_is_never_kept",),
        "at its count a value on trial is kept only when ahead of the rules without it too",
    ),
    Mutant(
        "kept-never-judged-again",
        "policy",
        "policy.py",
        "    if change.state is State.LIVE or updated:\n",
        "    if updated:\n",
        (
            f"{_RULES}::test_a_kept_value_that_holds_is_recorded_every_round",
            f"{_RULES}::test_a_kept_value_is_judged_on_the_gates_half_only",
        ),
        "every round judges each kept value again, on the gate's half of the whole log",
    ),
    Mutant(
        "recheck-guard-off",
        "policy",
        "policy.py",
        (
            "    if added.guard_fell:\n"
            "        return found(\n"
            '            "reject",\n'
            '            f"with it the rules would start'
        ),
        (
            "    if False:\n"
            "        return found(\n"
            '            "reject",\n'
            '            f"with it the rules would start'
        ),
        (f"{_RULES}::test_a_kept_value_that_falls_foul_of_the_guardrail_is_taken_back",),
        (
            "a kept value with which the rules start mastered work more often than"
            " without it is taken back"
        ),
    ),
    Mutant(
        "recheck-ignores-the-rules-without-it",
        "policy",
        "policy.py",
        '    if ranged[2] < 0.0:\n        return found("reject", f"clearly behind {rules}',
        '    if False:\n        return found("reject", f"clearly behind {rules}',
        (f"{_RULES}::test_a_kept_value_is_taken_back_once_the_rules_without_it_are_clearly_ahead",),
        "a kept value is taken back when the rules without it do clearly better",
    ),
    Mutant(
        "recheck-reads-the-practice-half",
        "policy",
        "policy.py",
        '    gate = _seen(_half(decisions, "gate"))\n    picked = _picks(candidate, gate)\n',
        "    gate = _seen(decisions)\n    picked = _picks(candidate, gate)\n",
        (f"{_RULES}::test_a_kept_value_is_judged_on_the_gates_half_only",),
        "a kept value is judged on the gate's half of the log, never the learner's",
    ),
    Mutant(
        "update-keeps-a-trial",
        "policy",
        "policy.py",
        "        if rejected or change.state is State.LIVE:\n",
        "        if rejected or updated:\n",
        (f"{_RULES}::test_an_app_update_never_keeps_a_value_on_trial",),
        "the check after an app update only takes back: only its trial keeps a value on trial",
    ),
    Mutant(
        "kept-check-not-recorded",
        "policy",
        "policy.py",
        '            moved = _settle(registry, change, found, "recheck")\n',
        '            moved = _settle(registry, change, found, "recheck") if rejected else None\n',
        (f"{_RULES}::test_a_kept_value_that_holds_is_recorded_every_round",),
        "a kept value's check that holds is recorded every round",
    ),
    Mutant(
        "dormant-kept-value-stays",
        "policy",
        "policy.py",
        "    if rests is not None:\n",
        "    if rests is not None and change.state is State.TRIAL:\n",
        (f"{_RULES}::test_a_kept_value_with_no_effect_in_this_version_is_taken_back",),
        "a kept value with no effect in this version is taken back, as nothing could measure it",
    ),
    Mutant(
        "decide-before-check",
        "policy",
        "policy.py",
        (
            '    report["checked"] = _check_in_effect(registry, log_, app, updated, now)\n'
            '    report["decided"] = _decide(registry, log_, app, now)\n'
        ),
        (
            '    report["decided"] = _decide(registry, log_, app, now)\n'
            '    report["checked"] = _check_in_effect(registry, log_, app, updated, now)\n'
        ),
        (f"{_RULES}::test_a_round_checks_what_is_in_effect_before_it_measures_a_candidate",),
        "a round checks what is in effect before it measures a candidate",
    ),
    Mutant(
        "learner-proposes-the-shipped-value",
        "policy",
        "policy.py",
        "            if value == setting.default:\n",
        "            if False:\n",
        (f"{_RULES}::test_the_learner_never_proposes_the_shipped_value_of_a_setting",),
        "the learner never proposes the shipped value: the way back to it is a take-back",
    ),
    Mutant(
        "learner-behind-the-fixed-rule",
        "policy",
        "policy.py",
        "if against.guard_fell or not against.ahead:",
        "if against.guard_fell:",
        (f"{_RULES}::test_the_learner_proposes_only_what_does_better_than_the_fixed_rule_too",),
        "the learner proposes only a value that did better than the fixed rule too",
    ),
    Mutant(
        "learner-moves-skip-the-last-swap",
        "policy",
        "policy.py",
        "            for i in range(len(value) - 1):\n",
        "            for i in range(len(value) - 2):\n",
        (f"{_RULES}::test_the_learners_moves_are_one_step_or_two_neighbouring_names_swapped",),
        "a move of the learner is one step, or two neighbouring names of an order swapped",
    ),
    Mutant(
        "skip-what-the-lock-refused",
        "policy",
        "policy.py",
        "            LOCKED_REASON,\n",
        "",
        (f"{_RULES}::test_a_value_only_the_persons_lock_refused_is_proposed_once_it_is_unlocked",),
        "a value only the person's lock refused is not left out once it is unlocked",
    ),
    Mutant(
        "page-never-says-locked",
        "policy",
        "policy.py",
        '                "locked": locks.set_by_person(surface, change.target),\n',
        '                "locked": False,\n',
        (f"{_RULES}::test_the_page_says_which_value_the_person_locked",),
        "the page says which value of Folio's rules the person locked",
    ),
    Mutant(
        "page-too-few-at-twenty",
        "policy",
        "policy.py",
        "    too_few = tally.decisions < MIN_DECISIONS and not certain\n",
        "    too_few = tally.decisions <= MIN_DECISIONS and not certain\n",
        (
            f"{_RULES}::test_the_page_says_too_few_only_below_twenty_decisions_while_the_range_says_nothing",
        ),
        "the page says too few only below 20 decisions, and only while the range says nothing",
    ),
    Mutant(
        "page-certain-only-when-better",
        "policy",
        "policy.py",
        "    certain = low > 0.0 or high < 0.0\n",
        "    certain = low > 0.0\n",
        (
            f"{_RULES}::test_the_page_says_the_rules_in_effect_are_worse_while_the_person_keeps_them_locked",
        ),
        "a range below zero is certain: the page says worse, not 'not certain yet'",
    ),
    Mutant(
        "store-never-reads-again",
        "policy",
        "policy.py",
        "            if self._disk() != self._stamp:\n",
        "            if False:\n",
        (f"{_RULES}::test_the_store_reads_the_file_again_when_another_process_rewrote_it",),
        "the learned values are read again when another process rewrote them",
    ),
    Mutant(
        "store-drops-all-on-a-conflict",
        "policy",
        "policy.py",
        "        held = _fitting(found, entries)\n",
        "        held = {}\n",
        (f"{_RULES}::test_a_set_that_breaks_a_limit_keeps_the_most_that_fit",),
        "of a set that breaks a limit between values, as many as fit stay in effect",
    ),
    Mutant(
        "store-dies-on-a-damaged-file",
        "policy",
        "policy.py",
        "            except (OSError, ValueError):\n                # A damaged file",
        "            except OSError:\n                # A damaged file",
        (f"{_RULES}::test_the_store_rests_what_does_not_fit_and_survives_a_damaged_file",),
        "a damaged file of learned values costs them, never the start",
    ),
    Mutant(
        "store-keeps-a-value-outside-its-limits",
        "policy",
        "policy.py",
        (
            "        except PolicyError as exc:  # outside today's limits: rests, the page"
            " says why\n            entries[name] = _resting_entry(name, value, exc, {})\n"
        ),
        "        except PolicyError:  # outside today's limits\n            pass\n",
        (f"{_RULES}::test_the_store_rests_what_does_not_fit_and_survives_a_damaged_file",),
        "a stored value outside today's limits rests, and the page says so",
    ),
    # #2355's third round: the measure in two parts, the night's keep rule, the rules
    # without a value as a take-back leaves them, and the rules no mutant guarded before.
    Mutant(
        "shipped-value-moved",
        "policy",
        "record.py",
        'REST_AFTER: Final[int] = policy.default("rest.after")\n',
        'REST_AFTER: Final[int] = policy.default("rest.after") + 1\n',
        (f"{_RULES}::test_the_shipped_values_are_the_constants_the_rules_read",),
        "with nothing learned the rules read the values they shipped with",
    ),
    Mutant(
        "values-table-limit-moved",
        "policy",
        "policy.py",
        '        "choice.flat_after",\n        10,\n        6,\n        20,\n',
        '        "choice.flat_after",\n        10,\n        6,\n        19,\n',
        (f"{_RULES}::test_the_table_of_values_is_the_policys",),
        "each value ships with, moves within and is judged as the table of folio.md says",
    ),
    Mutant(
        "replay-window-short",
        "policy",
        "decisions.py",
        "            newest=outcomes[:WINDOW],\n",
        "            newest=outcomes[: WINDOW - 1],\n",
        (f"{_RULES}::test_a_replay_within_the_limits_chooses_as_the_full_record_would",),
        "within the limits a replay chooses as the whole record would",
    ),
    Mutant(
        "flat-gain-past-the-span",
        "policy",
        "policy.py",
        '    if values["choice.flat_gain"] > values["cell.progress_span"]:\n',
        "    if False:\n",
        (f"{_RULES}::test_limits_between_values_keep_a_band_honest",),
        "flat work is asked for no more change than its progress compares",
    ),
    Mutant(
        "goal-opens-past-its-look",
        "policy",
        "policy.py",
        "    if opened > look:\n",
        "    if False:\n",
        (f"{_RULES}::test_limits_between_values_keep_a_band_honest",),
        "a goal opens only on what it looked at",
    ),
    Mutant(
        "nudges-target-at-the-bar",
        "policy",
        "policy.py",
        '    if not values["goal.nudges_target"] < values["goal.nudges_open_above"]:\n',
        '    if not values["goal.nudges_target"] <= values["goal.nudges_open_above"]:\n',
        (f"{_RULES}::test_limits_between_values_keep_a_band_honest",),
        "the target of follow-up orders is below the bar that opened the goal",
    ),
    Mutant(
        "range-one-part-for-all",
        "policy",
        "policy.py",
        "    cut = sorted(weights)[math.ceil(COMMON * len(weights)) - 1]\n",
        "    cut = max(weights)\n",
        (f"{_RULES}::test_one_decision_drawn_among_many_proposals_leaves_the_rest_deciding",),
        "a decision drawn among many proposals is read apart, so the rest still decide",
    ),
    Mutant(
        "range-level-not-shared",
        "policy",
        "policy.py",
        "LEVEL * share)",
        "LEVEL)",
        (f"{_RULES}::test_each_part_of_a_range_is_read_at_its_share_of_the_level",),
        "each part of a range is read at its share of the level",
    ),
    Mutant(
        "gate-too-few-before-clearly-behind",
        "policy",
        "policy.py",
        '    if fixed.guard_fell:\n        return found("reject", _mastered(fixed))\n',
        (
            "    if fixed.decisions < MIN_DECISIONS:\n"
            '        return found("undecided", "too few", too_few=True)\n'
            "    if fixed.guard_fell:\n"
            '        return found("reject", _mastered(fixed))\n'
        ),
        (
            f"{_RULES}::test_the_gate_turns_down_on_fewer_than_twenty_decisions_what_is_clearly_worse",
        ),
        "the gate turns down what is clearly worse or games the metric on any number of decisions",
    ),
    Mutant(
        "wait-declines-what-is-shown-better",
        "policy",
        "policy.py",
        '        if str(evidence.verdict) == "undecided" and now - change.created_ms >= WAIT_MS:\n',
        '        if str(evidence.verdict) != "reject" and now - change.created_ms >= WAIT_MS:\n',
        (f"{_RULES}::test_a_candidate_shown_better_on_the_first_round_after_thirty_days_goes_in",),
        "only a candidate not shown better in 30 days is turned down",
    ),
    Mutant(
        "misfit-candidate-waits",
        "policy",
        "policy.py",
        (
            "        if candidate is None:\n"
            '            evidence = refused("it does not fit the policy in effect"'
        ),
        '        if False:\n            evidence = refused("it does not fit the policy in effect"',
        (
            f"{_RULES}::test_a_candidate_that_no_longer_fits_the_rules_in_effect_is_declined_at_once",
        ),
        "a candidate that no longer fits the policy in effect is turned down at once",
    ),
    Mutant(
        "round-measures-other-surfaces",
        "policy",
        "policy.py",
        (
            "    for change in registry.candidates():\n"
            "        if change.surface is not _surface():\n"
            "            continue\n"
        ),
        "    for change in registry.candidates():\n",
        (f"{_RULES}::test_folios_round_measures_and_waits_for_its_own_surface_only",),
        "Folio's round measures only the candidates of its own surface",
    ),
    Mutant(
        "learner-waits-for-other-surfaces",
        "policy",
        "policy.py",
        (
            "    waiting = any(c.surface is _surface() and not"
            " locks.covers(c.surface, c.target) for c in busy)\n"
        ),
        "    waiting = any(not locks.covers(c.surface, c.target) for c in busy)\n",
        (f"{_RULES}::test_folios_round_measures_and_waits_for_its_own_surface_only",),
        "a candidate of another surface does not keep Folio's learner waiting",
    ),
    Mutant(
        "learner-proposes-beside-a-trial",
        "policy",
        "policy.py",
        "    busy = [*registry.candidates(), *_ours(registry, (State.TRIAL,))]\n",
        "    busy = [*registry.candidates()]\n",
        (f"{_RULES}::test_the_learner_proposes_nothing_while_a_value_is_on_trial",),
        "the learner proposes nothing while a value of its surface is on trial",
    ),
    Mutant(
        "learner-proposes-what-only-equals",
        "policy",
        "policy.py",
        "            if gain <= 0:\n                continue\n",
        "            if gain < 0:\n                continue\n",
        (f"{_RULES}::test_the_learner_proposes_only_what_does_better_than_the_rules_in_effect",),
        "the learner proposes only what did better than the policy in effect",
    ),
    Mutant(
        "skip-what-unreadable-locks-refused",
        "policy",
        "policy.py",
        "            UNREADABLE_REASON,\n",
        "",
        (f"{_RULES}::test_a_value_refused_only_while_the_locks_could_not_be_read_is_proposed",),
        "a value refused only because the locks could not be read is not left out",
    ),
    Mutant(
        "trial-reason-unscaled",
        "policy",
        "policy.py",
        "the rules without it in {alone.shown(most)[1]}",
        "the rules without it in {alone.reference_clean}",
        (f"{_RULES}::test_a_trial_taken_back_at_its_count_says_each_count_of_its_decisions",),
        'every count a reason gives is "x of n" on one scale',
    ),
    Mutant(
        "gain-never-gone",
        "policy",
        "policy.py",
        "        if again.decisions >= MIN_DECISIONS and again.mean <= 0.0:\n",
        "        if False:\n",
        (f"{_RULES}::test_a_kept_value_whose_gain_is_gone_is_taken_back",),
        "a kept value whose gain is gone is taken back",
    ),
    Mutant(
        "gain-gone-without-the-practice-half",
        "policy",
        "policy.py",
        "        if again.decisions >= MIN_DECISIONS and again.mean <= 0.0:\n",
        "        if True:\n",
        (f"{_RULES}::test_a_kept_value_whose_gain_is_gone_is_taken_back",),
        "the gain is gone only when the practice half, measured again, shows none either",
    ),
    Mutant(
        "kept-not-clear-recorded-as-held",
        "policy",
        "policy.py",
        '        return found("undecided", f"not clear: {_counts(added, other)}")\n',
        '        return found("accept", f"not clear: {_counts(added, other)}")\n',
        (f"{_RULES}::test_a_kept_value_whose_gain_is_gone_is_taken_back",),
        "a check that is not clear leaves the value as it is and the last record as it was",
    ),
    Mutant(
        "kept-held-on-too-few",
        "policy",
        "policy.py",
        (
            "    if added.decisions < MIN_DECISIONS:\n"
            "        return found(\n"
            '            "undecided",\n'
        ),
        '    if False:\n        return found(\n            "undecided",\n',
        (f"{_RULES}::test_a_kept_value_on_too_few_decisions_is_left_as_it_is",),
        (
            "a check on fewer than 20 decisions that does not show it clearly"
            " behind leaves a kept value as it is"
        ),
    ),
    Mutant(
        "check-says-against-the-fixed-rule",
        "policy",
        "policy.py",
        '    against = "fixed" if without == FIXED else "without"\n',
        '    against = "fixed"\n',
        (f"{_RULES}::test_a_kept_value_is_judged_by_what_it_adds_not_against_the_fixed_rule",),
        "a kept value's check says it compared with the rules without it",
    ),
    Mutant(
        "take-back-stops-after-one",
        "policy",
        "policy.py",
        "        _put(left, found.target, found.before)\n\n\n_store",
        "        _put(left, found.target, found.before)\n        return left, taken\n\n\n_store",
        (
            f"{_RULES}::test_a_take_back_takes_back_every_value_that_then_has_no_effect_as_the_assistants",
        ),
        "after a take-back every learned value that then has no effect is taken back too",
    ),
    Mutant(
        "take-back-forgets-the-one-before",
        "policy",
        "policy.py",
        "        _put(left, found.target, found.before)\n\n\n_store",
        "        _put(left, found.target, None)\n\n\n_store",
        (f"{_RULES}::test_the_rules_without_a_value_are_what_taking_it_back_leaves",),
        "a value taken back with another leaves the value before it on its setting",
    ),
    Mutant(
        "take-back-moves-a-locked-value",
        "policy",
        "policy.py",
        "if why.get(c.target) and left.get(c.target) == c.after and not locked(c.target)",
        "if why.get(c.target) and left.get(c.target) == c.after",
        (f"{_RULES}::test_a_value_the_person_locked_stays_resting_when_what_it_stood_beside_goes",),
        "a value the person locked stays, resting, when what it stood beside goes",
    ),
    Mutant(
        "without-ignores-an-earlier-value",
        "policy",
        "policy.py",
        "    _put(texts, change.target, change.before)\n",
        "    _put(texts, change.target, None)\n",
        (f"{_RULES}::test_the_rules_without_a_value_are_what_taking_it_back_leaves",),
        "the rules without a value hold the earlier learned value of its setting",
    ),
    Mutant(
        "without-leaves-what-rests",
        "policy",
        "policy.py",
        (
            "    left, _taken = _taken_back(texts, active, lambda t:"
            " bool(registry.lock_reason(surface, t)))\n"
        ),
        "    left = texts\n",
        (f"{_RULES}::test_the_rules_without_a_value_are_what_taking_it_back_leaves",),
        (
            "the rules without a value are what taking it back leaves, values"
            " taken back with it included"
        ),
    ),
    Mutant(
        "without-moves-a-locked-value",
        "policy",
        "policy.py",
        "lambda t: bool(registry.lock_reason(surface, t))",
        "lambda t: False",
        (f"{_RULES}::test_the_rules_without_a_value_keep_a_value_the_person_locked_resting",),
        "the rules without a value keep a value the person locked, resting",
    ),
    Mutant(
        "page-measures-the-whole-log",
        "policy",
        "policy.py",
        (
            '    tally = compare(in_effect, FIXED, _half(log_, "gate")) if'
            " in_effect != FIXED else Tally()\n"
        ),
        "    tally = compare(in_effect, FIXED, log_) if in_effect != FIXED else Tally()\n",
        (f"{_RULES}::test_the_pages_first_row_counts_the_gates_half_only",),
        "the page's first row counts the gate's half only",
    ),
    Mutant(
        "page-says-running-without-folio",
        "policy",
        "policy.py",
        '        "running": store is not None,\n',
        '        "running": True,\n',
        (f"{_RULES}::test_the_page_shows_the_values_while_folio_is_not_running",),
        "the page says when Folio is not running and measures nothing then",
    ),
    Mutant(
        "rest-off-step-said-outside",
        "policy",
        "policy.py",
        '                code="step",\n',
        '                code="outside",\n',
        (f"{_RULES}::test_why_a_value_rests_is_said_for_a_page_to_word",),
        "a value off its steps rests with its own reason, not as outside the limits",
    ),
    Mutant(
        "round-every-hour",
        "policy",
        "policy.py",
        "ROUND_MS: Final[int] = 20 * 3_600_000",
        "ROUND_MS: Final[int] = 3_600_000",
        (f"{_RULES}::test_the_documented_clocks_and_counts_are_what_the_docs_say",),
        "a learning round runs at most once in 20 hours",
    ),
    Mutant(
        "gate-on-nineteen",
        "policy",
        "policy.py",
        "MIN_DECISIONS: Final[int] = 20",
        "MIN_DECISIONS: Final[int] = 19",
        (f"{_RULES}::test_the_documented_clocks_and_counts_are_what_the_docs_say",),
        "the gate needs at least 20 decisions drawn by lot with a known end",
    ),
    Mutant(
        "trial-of-twenty-nine",
        "policy",
        "policy.py",
        "TRIAL_DECISIONS: Final[int] = 30",
        "TRIAL_DECISIONS: Final[int] = 29",
        (f"{_RULES}::test_the_documented_clocks_and_counts_are_what_the_docs_say",),
        "a trial is settled by its count after 30 new decisions",
    ),
    Mutant(
        "wait-a-day",
        "policy",
        "policy.py",
        "WAIT_MS: Final[int] = 30 * 86_400_000",
        "WAIT_MS: Final[int] = 86_400_000",
        (f"{_RULES}::test_the_documented_clocks_and_counts_are_what_the_docs_say",),
        "a candidate waits 30 days before it is turned down",
    ),
    Mutant(
        "skip-two-days",
        "policy",
        "policy.py",
        "SKIP_MS: Final[int] = 30 * 86_400_000",
        "SKIP_MS: Final[int] = 2 * 86_400_000",
        (f"{_RULES}::test_the_documented_clocks_and_counts_are_what_the_docs_say",),
        "a value turned down or taken back is left out for 30 days",
    ),
    Mutant(
        "app-round-without-the-version",
        "policy",
        "loop.py",
        "app=__version__",
        'app=""',
        (f"{_WIRING}::test_the_running_apps_round_is_told_the_apps_version",),
        "the running app's round is told the app's version, so it sees an update",
    ),
    Mutant(
        "app-never-learns-its-rules",
        "policy",
        "loop.py",
        "policy_round=_rules_round(store, app_state),",
        "policy_round=None,",
        (f"{_WIRING}::test_folio_reads_the_learned_values_of_its_data_folder_at_its_start",),
        "the running app runs the learning round of Folio's rules",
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

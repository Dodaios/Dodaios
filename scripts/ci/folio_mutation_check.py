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
git repositories, ``test_capabilities.py`` and ``test_reachable.py``. The same
holds for the charter (``charter.py``, area ``charter``, ``test_charter.py``). Nor is
the reviewer of a missed goal (a world has no free seat for one): the mutants of the
autopsy's evidence rule, seat and reactions (area ``autopsy``) are judged by
``test_folio_autopsy.py`` with a scripted reviewer, its counts by the worlds too.
Neither is the opportunity round (``opportunities.py``, area ``opportunities``),
judged by ``test_opportunities.py``, and the seat rule of ``capacity.py`` it shares
with research by ``test_research.py``.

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
    "tests/unit/folio/test_folio_autopsy.py",
    "tests/unit/folio/test_charter.py",
    "tests/unit/folio/test_folio_worth.py",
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
#: A failure the planted text itself causes: it names what the code does not have, so the
#: mutant never ran and its rule was never tested. Such a "kill" fails the gate.
NOT_PLANTED = re.compile(
    r"^E +(?:NameError|UnboundLocalError|ImportError|ModuleNotFoundError|SyntaxError)\b",
    re.MULTILINE,
)
#: The same, raised on a planted line itself: an attribute the code does not have, or a call
#: it does not take. pytest ends each failure's traceback with ``path:line: Error``, the
#: innermost frame.
PLANTED_CRASHES: tuple[str, ...] = ("AttributeError", "TypeError")
_RAISED_AT = re.compile(r"^(?P<path>.+\.py):(?P<line>\d+): (?P<error>\w+)$", re.MULTILINE)
#: Names the planted text uses that nothing defines (ruff's undefined-name rules): such a
#: mutant is not planted, and its tests are not run.
UNDEFINED = ("F821", "F822", "F823")

_SCENARIOS = "tests/unit/folio/test_folio_world_scenarios.py"
_PROPERTIES = "tests/unit/folio/test_folio_world_properties.py"
_HARNESS = "tests/unit/folio/test_folio_world_harness.py"
_MAP = "tests/unit/folio/test_capabilities.py"
_REACH = "tests/unit/folio/test_reachable.py"
_OPPS = "tests/unit/folio/test_opportunities.py"
#: Research's own tests: the seat rule of ``capacity.py`` the round shares with research.
_RESEARCH = "tests/unit/folio/test_research.py"
#: The table of readings that each condition of a stop rule decides.
_PART = f"{_MAP}::test_each_part_of_a_stop_rule_decides_a_reading"
#: The page's own record rules: which runs and sources the page carries.
_LEARNING = "tests/unit/folio/test_folio_learning.py"
#: Why a goal was missed, with a scripted reviewer (#2348).
_AUTOPSY = "tests/unit/folio/test_folio_autopsy.py"
#: The ids of a page of the record (its newest 400 runs and 800 proposals, as Folio read it
#: for every list before): what a mutant that reads a verdict from that page keeps of the
#: rows ``folio.db`` holds.
_PAGE = (
    "{row.id for row in [*store.runs(project=goal.project, limit=400),"
    " *store.proposals(project=goal.project, limit=record.PROPOSALS_READ)]}"
)
#: A refused merge, then each way the run ended, without a coding run: the gate's light
#: environment cannot drive one (#2347).
_REFUSED = "test_the_page_says_a_refusal_only_for_a_run_that_has_not_merged_without_a_note"
_CHARTER = "tests/unit/folio/test_charter.py"
#: Where a charter draft stores what it merged; the draft's own lines got its time just before.
_DRAFT_STORES = "            merged = merge(charter, fresh, found.files)\n"
#: The newest stamp a charter's versions had, without the clock (``Charter.next_stamp``).
_STAMPED = "max(charter.confirmed_ms, charter.draft_ms, charter.tried_ms, charter.stamped_ms)"
#: Under the write lock, a table an earlier version wrote gets the columns it lacks.
_MIGRATES = (
    '        conn.execute("BEGIN IMMEDIATE")\n'
    '        have = {str(row[1]) for row in conn.execute("PRAGMA table_info(charters)")}\n'
    "        for name, declared in _ADDED.items():\n"
    "            if name not in have:  # a table written before the column existed\n"
    '                conn.execute(f"ALTER TABLE charters ADD COLUMN {name} {declared}")\n'
)
#: Where a discard starts once the stamp it was sent matches.
_DISCARD_STARTS = (
    '    """Drop what waits. A confirmed charter stays in force as it was."""\n'
    "    with _db(path) as conn:\n"
    "        charter = _current(conn, project, seen)\n"
)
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
#: The rules of Folio's policy, one test each, with a stand-in for the kernel's test (#2355).
_RULES = "tests/unit/folio/test_folio_policy_rules.py"
#: The running app runs the learning round of Folio's rules, and only while allowed.
_WIRING = "tests/unit/folio/test_folio_policy_wiring.py"


@dataclass(frozen=True)
class Mutant:
    """One planted fault: ``find`` (exactly once in ``file``) becomes ``replace``."""

    name: str
    #: ``choice``, ``record``, ``goals``, ``lessons``, ``judge``, ``autopsy`` (why a goal was
    #: missed), ``policy`` (Folio's own rules, their gate and their learner, #2355), ``map``
    #: (the capability map), ``charter``, ``worth`` (the weekly question about worth) or
    #: ``opportunities`` (the opportunity round).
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
        'cell.count("declined") == cell.settled:\n        return "flat"\n',
        'cell.count("declined") == cell.settled:\n        return "learning"\n',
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
        'if cell.count("declined") == cell.settled:',
        'if cell.count("declined") > 0:',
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
        "record.to_json(cells, proposals, rests, stamp)",
        "record.to_json(cells, proposals, rests, 0)",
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
        "store.py",
        "                runs.extend(self.runs_ended(project, states=states, cell=cell, "
        "limit=newest))\n",
        "                runs.extend(\n"
        "                    self.runs_ended(\n"
        "                        project, states=states, cell=cell, oldest_first=True, "
        "limit=newest\n"
        "                    )\n"
        "                )\n",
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
        '            project, states=("merged",), source=source, after_ms=rest.since_ms, limit=1\n',
        '            project, states=("merged",), source=source, until_ms=rest.since_ms, limit=1\n',
        (
            f"{_SCENARIOS}::test_a_resting_source_is_never_chosen",
            f"{_AUTOPSY}::test_a_source_rests_by_its_last_decided_proposals_however_far_back",
        ),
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
        "history-entry-without-note",
        "record",
        "loop.py",
        '            "note": _run_note(run),\n',
        "",
        (f"{_LEARNING}::test_a_settled_run_comes_as_its_history_entry_and_the_page_stays_bounded",),
        "a run of the history opens its entry with Folio's note: what was tried, why it ended",
    ),
    Mutant(
        "closed-entry-without-refusal",
        "record",
        "loop.py",
        '"note": _run_note(run),',
        '"note": run.note,',
        (f"{_LEARNING}::{_REFUSED}",),
        "a run closed after a rule refused its merge says that refusal in its entry",
    ),
    Mutant(
        "merged-entry-says-old-refusal",
        "record",
        "loop.py",
        'if run.note or run.state == "merged":',
        "if run.note:",
        (f"{_LEARNING}::{_REFUSED}",),
        "a merge ends a refusal: the entry of a merged run says what it changed",
    ),
    Mutant(
        "entry-says-refusal-over-note",
        "record",
        "loop.py",
        '"merged":\n        return run.note\n',
        '"merged":\n'
        '        return run.note if run.state == "merged"'
        ' else str(run.data.get("merge_refused") or run.note)\n',
        (f"{_LEARNING}::{_REFUSED}",),
        "a run rejected after a refused merge says rejected: Folio's note comes before a refusal",
    ),
    Mutant(
        "history-entry-without-summary",
        "record",
        "loop.py",
        '            "summary": str(data.get("summary") or ""),\n',
        "",
        (f"{_LEARNING}::test_a_settled_run_comes_as_its_history_entry_and_the_page_stays_bounded",),
        "the entry of a merged run says what the change did",
    ),
    Mutant(
        "history-entry-without-links",
        "record",
        "loop.py",
        '            "pr": data.get("pr") if isinstance(data.get("pr"), dict) else None,\n'
        '            "thread": str(data.get("session_id") or ""),\n',
        "",
        (f"{_LEARNING}::test_a_settled_run_comes_as_its_history_entry_and_the_page_stays_bounded",),
        "a run of the history opens its entry with the pull request and the thread link",
    ),
    Mutant(
        "named-runs-of-one-project",
        "record",
        "loop.py",
        'for known in learned.values()\n            for run, title in known["named_runs"]',
        "for known in list(learned.values())[:1]\n"
        '            for run, title in known["named_runs"]',
        (f"{_LEARNING}::test_the_page_holds_every_run_a_kind_of_work_names_however_old",),
        "every run a cell names is on the page, in every project that is switched on",
    ),
    Mutant(
        "stopped-run-keeps-review-facts",
        "record",
        "loop.py",
        "        if run.state in RUN_SETTLED:\n            return shown\n",
        '        if run.state in RUN_SETTLED and run.state != "stopped":\n'
        "            return shown\n",
        (f"{_LEARNING}::test_every_way_a_run_settles_makes_it_an_entry_of_the_history",),
        "a settled run, however it settled, comes as its entry of the history: no journal is read",
    ),
    Mutant(
        "named-runs-once-per-project",
        "record",
        "loop.py",
        '            {**self.run_json(run), "title": title}\n'
        "            for known in learned.values()\n",
        '            {**self.run_json(run), "title": title}\n'
        "            for project in projects\n"
        "            for known in learned.values()\n",
        (f"{_LEARNING}::test_the_page_holds_every_run_a_kind_of_work_names_however_old",),
        "each run a cell names comes once, however many projects there are",
    ),
    Mutant(
        "named-runs-of-switched-off-projects",
        "record",
        "loop.py",
        "learned = {p.key: self._learned(p, stamp) for p in enabled}",
        "learned = {p.key: self._learned(p, stamp) for p in projects}",
        (f"{_LEARNING}::test_the_page_holds_every_run_a_kind_of_work_names_however_old",),
        "the record and the named runs come for every project that is switched on, no other",
    ),
    Mutant(
        "history-entry-without-work",
        "record",
        "loop.py",
        '            "proposal": run.proposal,\n',
        "",
        (
            f"{_LEARNING}::test_the_page_holds_every_run_a_kind_of_work_names_however_old",
            f"{_LEARNING}::test_a_settled_run_comes_as_its_history_entry_and_the_page_stays_bounded",
        ),
        "a run names its work: the page finds the title and the kind of work by it",
    ),
    Mutant(
        "history-entry-work-in-hand-only",
        "record",
        "loop.py",
        "if run.state in RUN_SETTLED:\n            return shown",
        "if run.state in RUN_SETTLED:\n"
        '            return {k: v for k, v in shown.items() if k != "proposal"}',
        (
            f"{_LEARNING}::test_the_page_holds_every_run_a_kind_of_work_names_however_old",
            f"{_LEARNING}::test_a_settled_run_comes_as_its_history_entry_and_the_page_stays_bounded",
        ),
        "a settled run keeps its work like work in hand: only the journal and review facts go",
    ),
    Mutant(
        "history-entry-without-agent",
        "record",
        "loop.py",
        "if run.state in RUN_SETTLED:\n            return shown",
        "if run.state in RUN_SETTLED:\n"
        '            return {k: v for k, v in shown.items() if k not in ("provider", "agent_id")}',
        (f"{_LEARNING}::test_a_settled_run_comes_as_its_history_entry_and_the_page_stays_bounded",),
        "a run of the history shows the agent that built it",
    ),
    Mutant(
        "history-entry-without-branch",
        "record",
        "loop.py",
        "if run.state in RUN_SETTLED:\n            return shown",
        "if run.state in RUN_SETTLED:\n"
        '            return {k: v for k, v in shown.items() if k != "branch"}',
        (f"{_LEARNING}::test_a_settled_run_comes_as_its_history_entry_and_the_page_stays_bounded",),
        "a run of the history without a pull request shows its branch",
    ),
    Mutant(
        "history-entry-dated-by-start",
        "record",
        "loop.py",
        '"updated_ms": run.updated_ms,',
        '"updated_ms": run.started_ms,',
        (f"{_LEARNING}::test_a_settled_run_comes_as_its_history_entry_and_the_page_stays_bounded",),
        "a run of the history is dated by when it ended",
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
        "    return _rows(store, goal, after_ms=goal.after_ms, oldest_first=True,"
        " limit=goal.span)\n",
        "    return _rows(store, goal, oldest_first=True, limit=goal.span)\n",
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
    # ------------------------------------------------------------ autopsy (#2348)
    Mutant(
        "surroundings-blind",
        "autopsy",
        "autopsy.py",
        "    if not hit or 2 * len(hit) < len(window):\n",
        "    if True:\n",
        (f"{_SCENARIOS}::test_a_missed_goal_gets_its_planted_cause",),
        "a miss while the coding CLI kept failing is put down to the surroundings",
    ),
    Mutant(
        "surroundings-from-one-run",
        "autopsy",
        "autopsy.py",
        "    if not hit or 2 * len(hit) < len(window):\n",
        "    if not hit:\n",
        (
            f"{_AUTOPSY}::test_less_than_half_the_window_in_a_broken_stretch_is_not_the_surroundings",
        ),
        "the surroundings take at least half the window",
    ),
    Mutant(
        "exactly-half-not-surroundings",
        "autopsy",
        "autopsy.py",
        "    if not hit or 2 * len(hit) < len(window):\n",
        "    if not hit or 2 * len(hit) <= len(window):\n",
        (f"{_AUTOPSY}::test_exactly_half_a_window_in_a_broken_stretch_is_the_surroundings",),
        "the surroundings take at least half the window: half is enough",
    ),
    Mutant(
        "merge-does-not-end-the-stretch",
        "autopsy",
        "autopsy.py",
        "        if run.state in GOT_THROUGH:\n            stretch += 1\n            continue\n",
        "        if run.state in GOT_THROUGH:\n            continue\n",
        (
            f"{_AUTOPSY}::test_less_than_half_the_window_in_a_broken_stretch_is_not_the_surroundings",
        ),
        "a run that got through the judge ends a broken stretch",
    ),
    Mutant(
        "closed-does-not-end-the-stretch",
        "autopsy",
        "autopsy.py",
        'GOT_THROUGH: Final[frozenset[str]] = frozenset({"merged", "closed"})\n',
        'GOT_THROUGH: Final[frozenset[str]] = frozenset({"merged"})\n',
        (f"{_AUTOPSY}::test_a_run_closed_in_review_ends_a_broken_stretch",),
        "a run closed in review got through the judge: it ends a broken stretch",
    ),
    Mutant(
        "held-run-not-broken",
        "autopsy",
        "autopsy.py",
        "        return run.note.startswith(CLI_KEPT_FAILING)\n",
        "        return False\n",
        (f"{_AUTOPSY}::test_a_window_behind_a_coding_cli_that_kept_failing_is_the_surroundings",),
        "a run held because its coding CLI kept failing breaks its stretch",
    ),
    Mutant(
        "stretch-broken-before-the-goal",
        "autopsy",
        "autopsy.py",
        "        if broke(run) and run.updated_ms > since:\n",
        "        if broke(run):\n",
        (
            f"{_AUTOPSY}::test_a_run_that_broke_before_the_goal_opened_says_nothing_about_its_window",
            f"{_AUTOPSY}::test_a_run_that_broke_before_a_source_goal_opened_breaks_no_stretch_of_its_window",
        ),
        "a run that broke before the goal opened did nothing to its window",
    ),
    Mutant(
        "stretch-broken-when-the-goal-opened",
        "autopsy",
        "autopsy.py",
        "        if broke(run) and run.updated_ms > since:\n",
        "        if broke(run) and run.updated_ms >= since:\n",
        (
            f"{_AUTOPSY}::test_a_run_that_broke_before_the_goal_opened_says_nothing_about_its_window",
            f"{_AUTOPSY}::test_a_run_that_broke_before_a_source_goal_opened_breaks_no_stretch_of_its_window",
        ),
        "the last run the goal's baseline counted ended before its window: it breaks no stretch",
    ),
    Mutant(
        "turn-errors-not-broken",
        "autopsy",
        "autopsy.py",
        '    return run.state == "failed" and TURN_ERROR in run.note\n',
        "    return False\n",
        (f"{_AUTOPSY}::test_turns_that_ended_in_errors_of_the_coding_cli_are_the_surroundings",),
        "a run that failed after errors of the coding CLI breaks its stretch",
    ),
    Mutant(
        "stretch-by-run-id",
        "autopsy",
        "autopsy.py",
        "    ended = sorted((r for r in runs if r.state in ENDED), key=end_key)\n",
        "    ended = sorted((r for r in runs if r.state in ENDED), key=lambda r: r.id)\n",
        (f"{_AUTOPSY}::test_a_broken_stretch_follows_the_moment_runs_ended_not_their_ids",),
        "a broken stretch runs between runs in the order they ended",
    ),
    Mutant(
        "chance-before-surroundings",
        "autopsy",
        "autopsy.py",
        "    return surroundings(window, runs, goal.after_ms) or chance(goal, window, before)\n",
        "    return chance(goal, window, before) or surroundings(window, runs, goal.after_ms)\n",
        (f"{_SCENARIOS}::test_a_missed_goal_gets_its_planted_cause",),
        "the surroundings are checked before chance",
    ),
    Mutant(
        "chance-bar-at-one-half",
        "autopsy",
        "autopsy.py",
        "CHANCE_LEVEL: Final[float] = 0.05\n",
        "CHANCE_LEVEL: Final[float] = 0.5\n",
        (f"{_SCENARIOS}::test_a_missed_goal_gets_its_planted_cause",),
        "a miss among coin flips goes to the reviewer no more often than the bar of 1 in 20 says",
    ),
    Mutant(
        "chance-rule-dropped",
        "autopsy",
        "autopsy.py",
        "    return surroundings(window, runs, goal.after_ms) or chance(goal, window, before)\n",
        "    return surroundings(window, runs, goal.after_ms)\n",
        (f"{_SCENARIOS}::test_a_missed_goal_gets_its_planted_cause",),
        "a miss within what the runs before explain is put down to chance by the counts",
    ),
    Mutant(
        "everything-chance",
        "autopsy",
        "autopsy.py",
        "    return surroundings(window, runs, goal.after_ms) or chance(goal, window, before)\n",
        '    return Finding("chance", by="counts")\n',
        (f"{_SCENARIOS}::test_a_missed_goal_gets_its_planted_cause",),
        "a miss the broken surroundings explain is never put down to chance",
    ),
    Mutant(
        "chance-threshold-flipped",
        "autopsy",
        "autopsy.py",
        "    if too_few or below(hits, len(window), rate) > CHANCE_LEVEL:\n",
        "    if too_few or below(hits, len(window), rate) < CHANCE_LEVEL:\n",
        (
            f"{_AUTOPSY}::test_a_miss_within_what_the_runs_before_explain_is_chance_and_teaches_nothing",
        ),
        "chance when, at the baseline's rate, a window this low turns up more often than once in "
        "twenty",
    ),
    Mutant(
        "chance-at-once-in-twenty",
        "autopsy",
        "autopsy.py",
        "    if too_few or below(hits, len(window), rate) > CHANCE_LEVEL:\n",
        "    if too_few or below(hits, len(window), rate) >= CHANCE_LEVEL:\n",
        (f"{_AUTOPSY}::test_chance_is_a_window_this_low_more_often_than_once_in_twenty",),
        "chance is a window this low more often than once in twenty: once in twenty is not",
    ),
    Mutant(
        "chance-level-higher",
        "autopsy",
        "autopsy.py",
        "CHANCE_LEVEL: Final[float] = 0.05\n",
        "CHANCE_LEVEL: Final[float] = 0.06\n",
        (f"{_AUTOPSY}::test_chance_is_a_window_this_low_more_often_than_once_in_twenty",),
        "chance is what turns up more often than once in twenty windows",
    ),
    Mutant(
        "chance-level-lower",
        "autopsy",
        "autopsy.py",
        "CHANCE_LEVEL: Final[float] = 0.05\n",
        "CHANCE_LEVEL: Final[float] = 0.04\n",
        (f"{_AUTOPSY}::test_chance_is_a_window_this_low_more_often_than_once_in_twenty",),
        "chance is what turns up more often than once in twenty windows",
    ),
    Mutant(
        "chance-rate-pooled",
        "autopsy",
        "autopsy.py",
        "    rate = Fraction(hits_before, len(before) or 1)\n",
        "    rate = Fraction(hits + hits_before, len(window) + len(before))\n",
        (
            f"{_AUTOPSY}::test_a_level_goal_folio_opened_reaches_its_reviewer_when_its_window_falls_far_below",
        ),
        "chance is what the baseline's spread explains: the window is read at the baseline's rate",
    ),
    Mutant(
        "before-boundary",
        "autopsy",
        "goals.py",
        "until_ms=base.after_ms, limit=int(",
        "until_ms=base.after_ms - 1, limit=int(",
        (
            f"{_AUTOPSY}::test_a_level_goal_folio_opened_reaches_its_reviewer_when_its_window_falls_far_below",
        ),
        "the baseline is the runs that had ended when the goal opened, the last one included",
    ),
    Mutant(
        "bad-proposals-inverted",
        "autopsy",
        "autopsy.py",
        "        return item.state not in record.UNWANTED\n",
        "        return item.state in record.UNWANTED\n",
        (f"{_AUTOPSY}::test_a_source_goal_counts_the_proposals_that_were_not_declined",),
        "for a source goal, what went its way is a proposal that was not declined or discarded",
    ),
    Mutant(
        "nudges-flipped",
        "autopsy",
        "autopsy.py",
        "        return isinstance(item, Run) and record.nudges_of(item) <= goal.target\n",
        "        return isinstance(item, Run) and record.nudges_of(item) >= goal.target\n",
        (f"{_AUTOPSY}::test_a_nudges_goal_counts_the_runs_with_at_most_its_target_of_follow_ups",),
        "for a nudges goal, what went its way is a run with at most its target of follow-ups",
    ),
    Mutant(
        "too-few-not-chance",
        "autopsy",
        "autopsy.py",
        "    too_few = len(before) < BEFORE_NEEDED\n",
        "    too_few = False\n",
        (f"{_AUTOPSY}::test_too_few_runs_before_the_goal_is_chance",),
        "with fewer than 3 runs before the goal, a miss is chance",
    ),
    Mutant(
        "before-needed-four",
        "autopsy",
        "autopsy.py",
        "BEFORE_NEEDED: Final[int] = 3\n",
        "BEFORE_NEEDED: Final[int] = 4\n",
        (f"{_AUTOPSY}::test_fewer_than_three_runs_before_the_goal_is_too_few_to_compare",),
        "fewer than 3 runs before the goal are too few to compare: 3 are enough",
    ),
    Mutant(
        "before-needed-two",
        "autopsy",
        "autopsy.py",
        "BEFORE_NEEDED: Final[int] = 3\n",
        "BEFORE_NEEDED: Final[int] = 2\n",
        (f"{_AUTOPSY}::test_fewer_than_three_runs_before_the_goal_is_too_few_to_compare",),
        "fewer than 3 runs before the goal are too few to compare",
    ),
    Mutant(
        "quote-unchecked",
        "autopsy",
        "autopsy.py",
        "        if len(said) < MIN_QUOTE_CHARS or said not in _norm(found.stored[run]):\n",
        "        if len(said) < MIN_QUOTE_CHARS:\n",
        (f"{_AUTOPSY}::test_a_cause_without_a_quote_in_the_stored_text_is_refused",),
        "a cause is accepted only when its quotes are in the stored text",
    ),
    Mutant(
        "quote-from-any-run",
        "autopsy",
        "autopsy.py",
        "        if len(said) < MIN_QUOTE_CHARS or said not in _norm(found.stored[run]):\n",
        '        if len(said) < MIN_QUOTE_CHARS or said not in _norm(" '
        '".join(found.stored.values())):\n',
        (f"{_AUTOPSY}::test_a_cause_without_a_quote_in_the_stored_text_is_refused",),
        "a quote is in the text of the run it names",
    ),
    Mutant(
        "short-quote-accepted",
        "autopsy",
        "autopsy.py",
        "        if len(said) < MIN_QUOTE_CHARS or said not in _norm(found.stored[run]):\n",
        "        if said not in _norm(found.stored[run]):\n",
        (f"{_AUTOPSY}::test_a_cause_without_a_quote_in_the_stored_text_is_refused",),
        "a quote is at least 12 characters",
    ),
    Mutant(
        "min-quote-longer",
        "autopsy",
        "autopsy.py",
        "MIN_QUOTE_CHARS: Final[int] = 12\n",
        "MIN_QUOTE_CHARS: Final[int] = 13\n",
        (f"{_AUTOPSY}::test_a_quote_is_at_least_twelve_characters",),
        "a quote of 12 characters is evidence",
    ),
    Mutant(
        "min-quote-shorter",
        "autopsy",
        "autopsy.py",
        "MIN_QUOTE_CHARS: Final[int] = 12\n",
        "MIN_QUOTE_CHARS: Final[int] = 11\n",
        (f"{_AUTOPSY}::test_a_quote_is_at_least_twelve_characters",),
        "a quote is at least 12 characters",
    ),
    Mutant(
        "only-three-quotes-checked",
        "autopsy",
        "autopsy.py",
        "    for item in items:\n",
        "    for item in items[:MAX_QUOTES]:\n",
        (f"{_AUTOPSY}::test_every_quote_is_checked_and_the_goal_keeps_the_first_three",),
        "Python keeps the cause only when every quote is in the text Folio stored for that run",
    ),
    Mutant(
        "every-quote-kept",
        "autopsy",
        "autopsy.py",
        "    evidence = evidence[:MAX_QUOTES]\n",
        "    evidence = list(evidence)\n",
        (f"{_AUTOPSY}::test_every_quote_is_checked_and_the_goal_keeps_the_first_three",),
        "the goal keeps the first 3 quotes",
    ),
    Mutant(
        "quote-uncut",
        "autopsy",
        "autopsy.py",
        '        evidence.append({"run": run, "quote": quote[:QUOTE_CHARS]})\n',
        '        evidence.append({"run": run, "quote": quote})\n',
        (f"{_AUTOPSY}::test_a_quote_is_checked_whole_and_kept_cut",),
        "the goal keeps a quote cut to 300 characters",
    ),
    Mutant(
        "quote-cut-before-check",
        "autopsy",
        "autopsy.py",
        '        quote = " ".join(str(item.get("quote") or "").split())\n',
        '        quote = " ".join(str(item.get("quote") or "").split())[:QUOTE_CHARS]\n',
        (f"{_AUTOPSY}::test_a_quote_is_checked_whole_and_kept_cut",),
        "every character of a quote is checked against the stored text, not only what is kept",
    ),
    Mutant(
        "why-uncut",
        "autopsy",
        "autopsy.py",
        '    why = " ".join(str(answer.get("why") or "").split())[:WHY_CHARS]\n',
        '    why = " ".join(str(answer.get("why") or "").split())\n',
        (f"{_AUTOPSY}::test_a_quote_is_checked_whole_and_kept_cut",),
        "the goal keeps the reviewer's why cut to 300 characters",
    ),
    Mutant(
        "summary-quotable",
        "autopsy",
        "autopsy.py",
        '        stored[run.id] = "\\n".join([*lines, run.note])\n',
        '        stored[run.id] = "\\n".join([*lines, run.note, summary])\n',
        (f"{_AUTOPSY}::test_a_quote_comes_from_what_folio_recorded_case_and_spacing_aside",),
        "a quote comes from the journal or the note, what Folio recorded, never from the coding "
        "agent's own summary",
    ),
    Mutant(
        "journal-read-from-a-page",
        "autopsy",
        "autopsy.py",
        '        lines = [str(entry["text"]) for entry in store.journal(run.id, limit=None)]\n',
        '        lines = [str(entry["text"]) for entry in store.journal(run.id)]\n',
        (f"{_AUTOPSY}::test_the_reviewer_is_shown_the_newest_journal_lines_of_each_run_each_cut",),
        "a quote is checked against every line of the run's journal",
    ),
    Mutant(
        "journal-oldest-lines",
        "autopsy",
        "autopsy.py",
        '                "journal": [line[:LINE_CHARS] for line in lines[-JOURNAL_LINES:]],\n',
        '                "journal": [line[:LINE_CHARS] for line in lines[:JOURNAL_LINES]],\n',
        (f"{_AUTOPSY}::test_the_reviewer_is_shown_the_newest_journal_lines_of_each_run_each_cut",),
        "the reviewer is shown each run's newest journal lines",
    ),
    Mutant(
        "journal-lines-uncut",
        "autopsy",
        "autopsy.py",
        '                "journal": [line[:LINE_CHARS] for line in lines[-JOURNAL_LINES:]],\n',
        '                "journal": [line for line in lines[-JOURNAL_LINES:]],\n',
        (f"{_AUTOPSY}::test_the_reviewer_is_shown_the_newest_journal_lines_of_each_run_each_cut",),
        "each journal line the reviewer is shown is cut",
    ),
    Mutant(
        "journal-lines-forty",
        "autopsy",
        "autopsy.py",
        "JOURNAL_LINES: Final[int] = 12\n",
        "JOURNAL_LINES: Final[int] = 40\n",
        (f"{_AUTOPSY}::test_the_reviewer_is_shown_the_newest_journal_lines_of_each_run_each_cut",),
        "the reviewer is shown each run's newest 12 journal lines",
    ),
    Mutant(
        "line-chars-wide",
        "autopsy",
        "autopsy.py",
        "LINE_CHARS: Final[int] = 300\n",
        "LINE_CHARS: Final[int] = 1000\n",
        (f"{_AUTOPSY}::test_the_reviewer_is_shown_the_newest_journal_lines_of_each_run_each_cut",),
        "each journal line the reviewer is shown is cut at 300 characters",
    ),
    Mutant(
        "note-chars-wide",
        "autopsy",
        "autopsy.py",
        "NOTE_CHARS: Final[int] = 600\n",
        "NOTE_CHARS: Final[int] = 4000\n",
        (f"{_AUTOPSY}::test_the_reviewer_is_shown_the_newest_journal_lines_of_each_run_each_cut",),
        "the note and the summary the reviewer is shown are cut at 600 characters",
    ),
    Mutant(
        "note-uncut",
        "autopsy",
        "autopsy.py",
        '                "note": run.note[:NOTE_CHARS],\n',
        '                "note": run.note,\n',
        (f"{_AUTOPSY}::test_the_reviewer_is_shown_the_newest_journal_lines_of_each_run_each_cut",),
        "the note the reviewer is shown is cut at 600 characters",
    ),
    Mutant(
        "summary-uncut",
        "autopsy",
        "autopsy.py",
        '                "summary": summary[:NOTE_CHARS],\n',
        '                "summary": summary,\n',
        (f"{_AUTOPSY}::test_the_reviewer_is_shown_the_newest_journal_lines_of_each_run_each_cut",),
        "the summary the reviewer is shown is cut at 600 characters",
    ),
    Mutant(
        "title-uncut",
        "autopsy",
        "autopsy.py",
        '                "title": titles.get(run.proposal, "")[:TITLE_CHARS],\n',
        '                "title": titles.get(run.proposal, ""),\n',
        (f"{_AUTOPSY}::test_the_reviewer_is_shown_the_newest_journal_lines_of_each_run_each_cut",),
        "the title the reviewer is shown is cut at 120 characters",
    ),
    Mutant(
        "outcome-hidden",
        "autopsy",
        "autopsy.py",
        '                "outcome": record.outcome(run) if run.state in record.SETTLED else '
        "run.state,\n",
        '                "outcome": "",\n',
        (f"{_AUTOPSY}::test_the_reviewer_is_shown_the_newest_journal_lines_of_each_run_each_cut",),
        "the reviewer is shown how each run ended",
    ),
    Mutant(
        "follow-ups-hidden",
        "autopsy",
        "autopsy.py",
        '                "follow_up_orders": record.nudges_of(run),\n',
        '                "follow_up_orders": 0,\n',
        (f"{_AUTOPSY}::test_the_reviewer_is_shown_the_newest_journal_lines_of_each_run_each_cut",),
        "the reviewer is shown how many follow-up orders each run needed",
    ),
    Mutant(
        "prompt-without-runs",
        "autopsy",
        "autopsy.py",
        '    return json.dumps({"goal": found.goal, "runs": list(found.runs)}, '
        "ensure_ascii=False)\n",
        '    return json.dumps({"goal": found.goal}, ensure_ascii=False)\n',
        (f"{_AUTOPSY}::test_the_reviewer_is_asked_with_the_whole_case_in_the_persons_language",),
        "the reviewer is shown the goal and every run of its window",
    ),
    Mutant(
        "why-not-in-the-persons-language",
        "autopsy",
        "autopsy.py",
        '        f"{REVIEWER}\\nWrite why in {lang_of(config)}.",\n',
        "        REVIEWER,\n",
        (f"{_AUTOPSY}::test_the_reviewer_is_asked_with_the_whole_case_in_the_persons_language",),
        "the reviewer writes why in the language the person reads the app in",
    ),
    Mutant(
        "review-tokens-wide",
        "autopsy",
        "autopsy.py",
        "REVIEW_TOKENS: Final[int] = 600\n",
        "REVIEW_TOKENS: Final[int] = 6000\n",
        (f"{_AUTOPSY}::test_the_reviewer_is_asked_with_the_whole_case_in_the_persons_language",),
        "the reviewer's answer is one small model call of 600 tokens",
    ),
    Mutant(
        "reviewer-names-chance",
        "autopsy",
        "autopsy.py",
        "    if cause not in REVIEWED:\n",
        '    if cause not in (*REVIEWED, "chance"):\n',
        (f"{_AUTOPSY}::test_a_cause_without_a_quote_in_the_stored_text_is_refused",),
        "chance is never the reviewer's to name",
    ),
    Mutant(
        "non-json-is-no-cause",
        "autopsy",
        "autopsy.py",
        "    if start < 0 or end <= start:\n        return None\n",
        "    if start < 0 or end <= start:\n        return {}\n",
        (f"{_AUTOPSY}::test_a_reply_that_holds_no_json_object_is_not_answered",),
        "a reply that is not a JSON object is no answer (no_answer), not an answer without a cause",
    ),
    Mutant(
        "nothing-to-quote-asked",
        "autopsy",
        "autopsy.py",
        "    if not any(text.strip() for text in found.stored.values()):\n        return "
        'not_examined("nothing_to_quote")\n',
        '    if False:\n        return not_examined("nothing_to_quote")\n',
        (f"{_AUTOPSY}::test_without_a_free_seat_or_an_answer_the_goal_is_not_examined",),
        "a window that holds nothing to quote is not examined, and nobody is asked",
    ),
    Mutant(
        "no-evidence-accepted",
        "autopsy",
        "autopsy.py",
        '    if not items:\n        return not_examined("no_quote", seat)\n',
        '    if False:\n        return not_examined("no_quote", seat)\n',
        (f"{_AUTOPSY}::test_a_cause_without_a_quote_in_the_stored_text_is_refused",),
        "a cause without a quote is refused (no_quote)",
    ),
    Mutant(
        "evidence-without-a-quote-skipped",
        "autopsy",
        "autopsy.py",
        '        if not isinstance(item, dict):\n            return not_examined("no_quote", '
        "seat)\n",
        "        if not isinstance(item, dict):\n            continue\n",
        (f"{_AUTOPSY}::test_a_cause_without_a_quote_in_the_stored_text_is_refused",),
        "evidence that is no quote refuses the cause (no_quote)",
    ),
    Mutant(
        "run-outside-the-window-unnamed",
        "autopsy",
        "autopsy.py",
        "        if run not in found.stored:\n            return "
        'not_examined("run_not_in_window", seat)\n',
        "        if run not in found.stored:\n            return "
        'not_examined("quote_not_found", seat)\n',
        (f"{_AUTOPSY}::test_a_cause_without_a_quote_in_the_stored_text_is_refused",),
        "a quote of a run outside the window refuses the cause (run_not_in_window)",
    ),
    Mutant(
        "builder-reviews",
        "autopsy",
        "capacity.py",
        "        if seat.provider in avoid:\n            continue\n",
        "        if False:\n            continue\n",
        (f"{_AUTOPSY}::test_the_reviewer_sits_on_a_seat_that_built_none_of_the_runs",),
        "the reviewer sits on a seat that built none of the window's runs",
    ),
    Mutant(
        "builders-answer-accepted",
        "autopsy",
        "autopsy.py",
        '    if seat in found.builders:\n        return not_examined("no_seat")\n',
        '    if False:\n        return not_examined("no_seat")\n',
        (f"{_AUTOPSY}::test_an_answer_from_a_seat_that_built_a_run_proves_nothing",),
        "a cause from a seat that built a run of the window is refused",
    ),
    Mutant(
        "unknown-seat-asked",
        "autopsy",
        "autopsy.py",
        '    if UNKNOWN_SEAT in found.builders:\n        return not_examined("no_seat")\n',
        '    if False:\n        return not_examined("no_seat")\n',
        (f"{_AUTOPSY}::test_an_answer_from_a_seat_that_built_a_run_proves_nothing",),
        "a window with a run whose seat was not recorded is examined by nobody",
    ),
    Mutant(
        "recorded-seat-not-avoided",
        "autopsy",
        "autopsy.py",
        "            builders.update({provider, seat or UNKNOWN_SEAT})\n",
        "            builders.add(provider)\n",
        (f"{_AUTOPSY}::test_a_run_records_the_seat_its_coding_cli_bills",),
        "the seat a run's coding CLI bills, as the run recorded it, is never its reviewer",
    ),
    Mutant(
        "run-seat-not-recorded",
        "autopsy",
        "builder.py",
        '        seat=SEATS.get(str(getattr(chosen, "runner", "")), ("",))[0],\n',
        "",
        (f"{_AUTOPSY}::test_a_run_records_the_seat_its_coding_cli_bills",),
        "each run records the seat its coding CLI bills when it starts",
    ),
    Mutant(
        "failed-seat-is-no-seat",
        "autopsy",
        "autopsy.py",
        "    return (None, seat) if seat else None\n",
        "    return None\n",
        (f"{_AUTOPSY}::test_a_free_seat_that_fails_is_no_answer_and_no_free_seat_is_no_seat",),
        "a free seat that failed is no_answer; no_seat is for no free seat at all",
    ),
    Mutant(
        "busy-seat-reviews",
        "autopsy",
        "capacity.py",
        '            return "*" in active or provider in active\n',
        '            return "*" in active\n',
        (f"{_AUTOPSY}::test_the_reviewer_sits_on_a_seat_that_built_none_of_the_runs",),
        "a seat busy in the foreground is not asked",
    ),
    Mutant(
        "reviewer-keeps-the-seat",
        "autopsy",
        "capacity.py",
        "            while not work.done() and not busy():\n",
        "            while not work.done():\n",
        (f"{_AUTOPSY}::test_the_reviewer_leaves_a_seat_the_person_takes_while_it_answers",),
        "the reviewer leaves a seat the person takes while it answers, as research does",
    ),
    Mutant(
        "reviewer-ignores-the-background-seats",
        "autopsy",
        "capacity.py",
        "    seats = await asyncio.to_thread(brain.seats, config)\n",
        "    seats: list[Any] = []\n",
        (f"{_AUTOPSY}::test_the_reviewer_sits_on_a_seat_that_built_none_of_the_runs",),
        "the reviewer asks the subscription and local seats brain.seats lists",
    ),
    Mutant(
        "miss-not-deferred",
        "autopsy",
        "goals.py",
        "        if waiting is not None:\n            waiting.append(",
        "        if False:\n            waiting.append(",
        (f"{_AUTOPSY}::test_a_miss_far_behind_the_runs_before_waits_for_its_reviewer",),
        "a miss the counts cannot explain waits for its reviewer",
    ),
    Mutant(
        "wrong-goal-not-rested",
        "autopsy",
        "goals.py",
        '    if finding.cause == "wrong_goal":\n        reason["until_ms"]',
        '    if False:\n        reason["until_ms"]',
        (f"{_AUTOPSY}::test_a_wrong_goal_rests_that_kind_of_goal",),
        "a wrong goal rests that kind of goal for 14 days",
    ),
    Mutant(
        "rest-too-short",
        "autopsy",
        "autopsy.py",
        "GOAL_REST_MS: Final[int] = record.REST_MS\n",
        "GOAL_REST_MS: Final[int] = 3_600_000\n",
        (f"{_AUTOPSY}::test_a_wrong_goal_rests_that_kind_of_goal",),
        "a wrong goal rests that kind of goal for 14 days",
    ),
    Mutant(
        "rest-past-its-end",
        "autopsy",
        "store.py",
        '            where.append("settled_ms > ?")\n',
        '            where.append("settled_ms >= ?")\n',
        (f"{_AUTOPSY}::test_a_wrong_goal_rests_that_kind_of_goal",),
        "the rest ends at until_ms",
    ),
    Mutant(
        "rest-read-from-nothing",
        "autopsy",
        "autopsy.py",
        "    since = now - GOAL_REST_MS\n",
        "    since = now\n",
        (f"{_AUTOPSY}::test_a_wrong_goal_rests_that_kind_of_goal",),
        "a goal missed for a wrong goal less than 14 days ago rests",
    ),
    Mutant(
        "rest-read-from-a-page",
        "autopsy",
        "autopsy.py",
        "settled_after=since, limit=None)",
        "settled_after=since, limit=1)",
        (
            f"{_AUTOPSY}::test_a_rest_is_kept_for_its_kind_and_subject_however_many_goals_ended_since",
        ),
        "a rest is read however many goals were missed after it",
    ),
    Mutant(
        "rest-keyed-by-kind",
        "autopsy",
        "goals.py",
        "    wanted = [goal for goal in asked if (goal.kind, goal.subject) not in rested]\n",
        "    wanted = [goal for goal in asked if goal.kind not in {kind for kind, _ in rested}]\n",
        (
            f"{_AUTOPSY}::test_a_rest_is_kept_for_its_kind_and_subject_however_many_goals_ended_since",
        ),
        "a wrong goal rests its kind of goal for its subject only",
    ),
    Mutant(
        "rest-ignored",
        "autopsy",
        "goals.py",
        "    wanted = [goal for goal in asked if (goal.kind, goal.subject) not in rested]\n",
        "    wanted = asked\n",
        (f"{_AUTOPSY}::test_a_wrong_goal_rests_that_kind_of_goal",),
        "no goal of a resting kind opens",
    ),
    Mutant(
        "lesson-without-cause",
        "autopsy",
        "goals.py",
        '    if finding is None or finding.by != "review" or not finding.evidence:\n        '
        "return said\n",
        "    if True:\n        return said\n",
        (f"{_AUTOPSY}::test_a_lesson_names_the_proved_cause_and_its_first_quote",),
        "the lesson names the cause the reviewer proved, with its first quote",
    ),
    Mutant(
        "lesson-quotes-the-last",
        "autopsy",
        "goals.py",
        "    first, why = finding.evidence[0], CAUSE_WORDS[finding.cause]\n",
        "    first, why = finding.evidence[-1], CAUSE_WORDS[finding.cause]\n",
        (f"{_AUTOPSY}::test_a_lesson_names_the_proved_cause_and_its_first_quote",),
        "the lesson quotes the first quote the reviewer gave",
    ),
    Mutant(
        "execution-opens-nothing",
        "autopsy",
        "goals.py",
        '    if finding.cause != "execution":\n        return None\n',
        "    if True:\n        return None\n",
        (f"{_AUTOPSY}::test_a_failed_execution_opens_a_follow_up_that_names_its_parent",),
        "a goal missed in execution opens a follow-up goal",
    ),
    Mutant(
        "follow-up-orphan",
        "autopsy",
        "goals.py",
        '        parents=[{"kind": "goal", "id": goal.id}],\n',
        "        parents=[],\n",
        (f"{_AUTOPSY}::test_a_failed_execution_opens_a_follow_up_that_names_its_parent",),
        "the follow-up goal names the missed goal as its parent",
    ),
    Mutant(
        "follow-up-trigger-unnamed",
        "autopsy",
        "goals.py",
        '            "kind": autopsy.FOLLOW_UP,\n',
        '            "kind": "below_top_level",\n',
        (f"{_AUTOPSY}::test_a_failed_execution_opens_a_follow_up_that_names_its_parent",),
        "the follow-up goal's trigger.kind is missed_in_execution",
    ),
    Mutant(
        "follow-up-counts-the-missed-window",
        "autopsy",
        "goals.py",
        "        after_ms=_newest(store, goal.project, now),\n",
        "        after_ms=goal.after_ms,\n",
        (f"{_AUTOPSY}::test_a_failed_execution_opens_a_follow_up_that_names_its_parent",),
        "a follow-up is counted from the next runs",
    ),
    Mutant(
        "follow-up-judged-by-its-miss",
        "autopsy",
        "goals.py",
        '    if goal.trigger.get("kind") == autopsy.FOLLOW_UP and goal.parents:\n',
        "    if False:\n",
        (f"{_AUTOPSY}::test_a_follow_up_is_judged_against_the_baseline_of_the_goal_it_follows",),
        "a follow-up is judged against the baseline of the goal it follows, never against the "
        "window that was missed",
    ),
    Mutant(
        "follow-up-missed-again-by-chance",
        "autopsy",
        "goals.py",
        '    if goal.trigger.get("kind") == autopsy.FOLLOW_UP and goal.parents:\n',
        "    if False:\n",
        (f"{_AUTOPSY}::test_a_follow_up_missed_again_goes_to_its_reviewer",),
        "a follow-up missed again is read against the bet it repeats: it goes to its reviewer",
    ),
    Mutant(
        "follow-up-baseline-from-its-miss",
        "autopsy",
        "goals.py",
        '        id="",\n        after_ms=_newest(store, goal.project, now),\n',
        '        id="",\n        baseline={"counted": len(ids), "value": '
        "_read(goal.metric, window(store, goal))},\n"
        "        after_ms=_newest(store, goal.project, now),\n",
        (f"{_AUTOPSY}::test_a_failed_execution_opens_a_follow_up_that_names_its_parent",),
        "a follow-up keeps the baseline of the goal it follows",
    ),
    Mutant(
        "follow-up-guardrails-from-its-miss",
        "autopsy",
        "goals.py",
        '        id="",\n        after_ms=_newest(store, goal.project, now),\n',
        '        id="",\n        guardrails=[{"metric": GUARDS[goal.kind], "baseline": '
        '{"counted": len(ids), "value": _read(GUARDS[goal.kind], window(store, goal))}}],\n'
        "        after_ms=_newest(store, goal.project, now),\n",
        (f"{_AUTOPSY}::test_a_follow_up_is_judged_against_the_baseline_of_the_goal_it_follows",),
        "a follow-up keeps the guardrails of the goal it follows",
    ),
    Mutant(
        "settled-twice",
        "autopsy",
        "goals.py",
        '    if goal.state != "open":\n        return None  # this goal ended already',
        "    if False:\n        return None  # this goal ended already",
        (f"{_AUTOPSY}::test_a_goal_settled_twice_opens_one_follow_up",),
        "a missed goal ends once: nothing its cause decides follows twice",
    ),
    Mutant(
        "switched-off-goal-given-up",
        "autopsy",
        "goals.py",
        '        if ended["counted"] >= goal.span:\n',
        "        if False:\n",
        (f"{_AUTOPSY}::test_a_waiting_goal_of_a_project_switched_off_is_judged_not_given_up",),
        "a waiting goal of a project switched off or gone is judged without a reviewer, not "
        "given up",
    ),
    Mutant(
        "examine-not-wired",
        "autopsy",
        "loop.py",
        "        examine=examine,\n    )\n",
        "    )\n",
        (f"{_AUTOPSY}::test_the_app_asks_a_reviewer_on_the_configured_seats",),
        "the app asks a reviewer why a goal was missed",
    ),
    Mutant(
        "tick-skips-autopsies",
        "autopsy",
        "loop.py",
        "        await self.autopsies()\n",
        "        pass\n",
        (f"{_AUTOPSY}::test_a_pass_that_is_not_paused_asks_the_reviewer",),
        "each pass that is not paused asks a reviewer why a goal was missed when the counts "
        "cannot tell",
    ),
    Mutant(
        "autopsy-not-published",
        "autopsy",
        "loop.py",
        "        if ended:\n            self.changed()\n        return ended\n",
        "        return ended\n",
        (
            f"{_AUTOPSY}::test_folio_asks_the_reviewer_after_learning_and_the_page_carries_the_cause",
        ),
        "a goal its reviewer ended is published to the page",
    ),
    Mutant(
        "blocked-project-reviewed",
        "autopsy",
        "loop.py",
        "            elif project.enabled and not project.blocked:\n                changed = "
        "self._learn(project, stamp) or changed\n",
        "            elif project.enabled:\n                changed = self._learn(project, "
        "stamp) or changed\n",
        (
            f"{_AUTOPSY}::test_folio_asks_the_reviewer_after_learning_and_the_page_carries_the_cause",
        ),
        "a blocked project's waiting goal is not reviewed: it stays open while the project is "
        "blocked",
    ),
    Mutant(
        "reviewed-twice",
        "autopsy",
        "loop.py",
        "        waiting, self._waiting = self._waiting, {}\n",
        "        waiting = self._waiting\n",
        (
            f"{_AUTOPSY}::test_folio_asks_the_reviewer_after_learning_and_the_page_carries_the_cause",
        ),
        "a missed goal is reviewed once",
    ),
    Mutant(
        "autopsies-read-the-record",
        "autopsy",
        "loop.py",
        "        waiting, self._waiting = self._waiting, {}\n",
        "        waiting, self._waiting = self._waiting, {}\n        self.store.runs(limit=1)\n",
        (f"{_AUTOPSY}::test_a_pass_with_no_goal_waiting_reads_nothing_more",),
        "a pass with no goal waiting for its reviewer reads nothing more",
    ),
    Mutant(
        "window-from-the-page",
        "autopsy",
        "goals.py",
        "    return _rows(store, goal, after_ms=goal.after_ms, oldest_first=True,"
        " limit=goal.span)\n",
        f"    page = {_PAGE}\n"
        "    found = _rows(store, goal, after_ms=goal.after_ms, oldest_first=True)\n"
        "    return [row for row in found if row.id in page][: goal.span]\n",
        (
            f"{_AUTOPSY}::test_a_goal_is_judged_by_its_own_rows_however_far_back_they_lie",
            f"{_AUTOPSY}::test_folio_learns_from_the_rows_a_goal_is_judged_by",
        ),
        "a goal's window and numbers are read from folio.db, never from the page Folio lists",
    ),
    Mutant(
        "baseline-from-the-page",
        "autopsy",
        "goals.py",
        "    return _rows(store, base, until_ms=base.after_ms,"
        ' limit=int(base.baseline.get("counted") or 0))\n',
        f"    page = {_PAGE}\n"
        "    found = _rows(store, base, until_ms=base.after_ms)\n"
        '    return [row for row in found if row.id in page][: int(base.baseline.get("counted") or'
        " 0)]\n",
        (
            f"{_AUTOPSY}::test_a_goal_is_judged_by_its_own_rows_however_far_back_they_lie",
            f"{_AUTOPSY}::test_folio_learns_from_the_rows_a_goal_is_judged_by",
        ),
        "what a goal's baseline counted is read from folio.db, however far back it lies",
    ),
    Mutant(
        "stretch-from-the-page",
        "autopsy",
        "autopsy.py",
        "    return list({run.id: run for run in [*found, *window]}.values())\n",
        f"    page = {_PAGE}\n"
        "    return list({run.id: run for run in [*found, *window] if run.id in page}.values())\n",
        (f"{_AUTOPSY}::test_a_goal_is_judged_by_its_own_rows_however_far_back_they_lie",),
        "the runs around a goal's window are read from folio.db, however far back they lie",
    ),
    Mutant(
        "run-level-not-recorded",
        "autopsy",
        "store.py",
        "            cell=scope(proposal.source, proposal.kind, proposal.level),\n"
        "            level=proposal.level,\n",
        "            cell=scope(proposal.source, proposal.kind, proposal.level),\n            "
        "level=1,\n",
        (
            f"{_AUTOPSY}::test_a_run_is_at_the_level_it_opened_at_however_far_back_its_proposal_lies",
            f"{_AUTOPSY}::test_what_ended_is_read_by_level_or_source_and_end_time",
        ),
        "a run is at the level of its proposal when it opened, recorded on the run",
    ),
    Mutant(
        "level-not-read",
        "autopsy",
        "store.py",
        "        where, args = _narrowed(project, states, level=level, cell=cell)\n",
        "        where, args = _narrowed(project, states, cell=cell)\n",
        (
            f"{_AUTOPSY}::test_a_run_is_at_the_level_it_opened_at_however_far_back_its_proposal_lies",
            f"{_AUTOPSY}::test_what_ended_is_read_by_level_or_source_and_end_time",
        ),
        "a level goal counts the runs at its level",
    ),
    Mutant(
        "old-runs-at-level-one",
        "autopsy",
        "store.py",
        '        self._add_run_columns({"level": "INTEGER NOT NULL DEFAULT 1"}, _RUN_LEVEL)\n',
        '        self._add_run_columns({"level": "INTEGER NOT NULL DEFAULT 1"}, "SELECT 1")\n',
        (f"{_AUTOPSY}::test_a_file_from_before_reads_each_run_at_the_level_it_was_read_at_then",),
        "a run from before runs held their level is read at the level it was read at then",
    ),
    Mutant(
        "ties-by-insertion",
        "autopsy",
        "store.py",
        '                f" ORDER BY updated_ms {order}, id {order} LIMIT ?",\n',
        '                f" ORDER BY updated_ms {order}, rowid {order} LIMIT ?",\n',
        (
            f"{_AUTOPSY}::test_runs_that_end_in_the_same_millisecond_follow_their_ids",
            f"{_AUTOPSY}::test_what_ended_is_read_by_level_or_source_and_end_time",
        ),
        "rows that end in the same millisecond are read by their id, in SQL as in Python",
    ),
    Mutant(
        "page-ties-unordered",
        "autopsy",
        "store.py",
        'ORDER BY updated_ms DESC, id DESC LIMIT ?",  # noqa: S608',
        'ORDER BY updated_ms DESC LIMIT ?",  # noqa: S608',
        (f"{_AUTOPSY}::test_what_ended_is_read_by_level_or_source_and_end_time",),
        "the page Folio lists reads runs in the order every other read does",
    ),
    Mutant(
        "page-proposal-ties-unordered",
        "autopsy",
        "store.py",
        '                " ORDER BY updated_ms DESC, id DESC LIMIT ?",\n',
        '                " ORDER BY updated_ms DESC LIMIT ?",\n',
        (f"{_AUTOPSY}::test_what_ended_is_read_by_level_or_source_and_end_time",),
        "the page Folio lists reads proposals in the order every other read does",
    ),
    Mutant(
        "ties-against-python",
        "autopsy",
        "store.py",
        "    return (row.updated_ms, row.id)\n",
        '    return (row.updated_ms, "")\n',
        (
            f"{_AUTOPSY}::test_a_held_run_and_a_merge_in_the_same_millisecond_follow_their_ids",
            f"{_AUTOPSY}::test_runs_that_end_in_the_same_millisecond_follow_their_ids",
        ),
        "Python orders rows that end in the same millisecond by their id, as SQL does",
    ),
    Mutant(
        "ended-at-the-moment-counts-after",
        "autopsy",
        "store.py",
        '            where.append("updated_ms > ?")\n            args.append(after_ms)\n',
        '            where.append("updated_ms >= ?")\n            args.append(after_ms)\n',
        (f"{_AUTOPSY}::test_what_ended_is_read_by_level_or_source_and_end_time",),
        "a goal's window is what ended after it opened, never at that moment",
    ),
    Mutant(
        "lesson-left-off-the-goal",
        "autopsy",
        "goals.py",
        '        reason["lesson"] = taught  # the goal names the lesson it left\n',
        "        pass\n",
        (f"{_AUTOPSY}::test_a_miss_far_behind_the_runs_before_waits_for_its_reviewer",),
        "a missed goal that leaves a lesson names it in its reason",
    ),
    Mutant(
        "level-from-the-page",
        "autopsy",
        "capability.py",
        "    return [\n        run\n        for step in range(1, TOP)\n"
        "        for run in store.runs_ended(\n"
        "            project, states=COUNTED, level=step, until_ms=until_ms, limit=WINDOW\n"
        "        )\n    ]\n",
        "    page = {run.id for run in store.runs(project=project, limit=400)}\n"
        "    return [\n        run\n        for step in range(1, TOP)\n        for run in [\n"
        "            run\n"
        "            for run in store.runs_ended(\n"
        "                project, states=COUNTED, level=step, until_ms=until_ms\n"
        "            )\n"
        "            if run.id in page\n        ][:WINDOW]\n    ]\n",
        (
            f"{_AUTOPSY}::test_the_level_and_the_goal_it_asks_for_are_read_from_folio_db",
            f"{_AUTOPSY}::test_a_goal_opens_with_the_baseline_of_its_level_however_far_back_it_lies",
        ),
        "the project's level is decided from folio.db, never from the page Folio lists",
    ),
    Mutant(
        "level-counts-every-run-given",
        "autopsy",
        "capability.py",
        '        "settled": len(looked),\n',
        '        "settled": len(settled),\n',
        (f"{_AUTOPSY}::test_the_level_and_the_goal_it_asks_for_are_read_from_folio_db",),
        "the page shows the level with the counts it was decided from",
    ),
    Mutant(
        "level-goal-holds-nothing",
        "autopsy",
        "goals.py",
        "        wanted.append(_looked(goal, [run for run in levels if run.level == level_now]))\n",
        "        wanted.append(goal)\n",
        (f"{_AUTOPSY}::test_a_goal_opens_with_the_baseline_of_its_level_however_far_back_it_lies",),
        "a goal holds the rows its rule looked at from when it opens: its baseline, the ids "
        "behind its trigger and its guardrail's baseline",
    ),
    Mutant(
        "source-rule-from-the-page",
        "autopsy",
        "goals.py",
        "        last = _last(store, goal, until_ms, SOURCE_LOOK)\n"
        "        unwanted = [p for p in last[:SOURCE_LOOK] if p.state in record.UNWANTED]\n",
        "        page = {\n"
        "            p.id for p in store.proposals(project=project, limit=record.PROPOSALS_READ)\n"
        "        }\n"
        "        last = [p for p in _rows(store, goal, until_ms=until_ms) if p.id in page][:4]\n"
        "        unwanted = [p for p in last[:SOURCE_LOOK] if p.state in record.UNWANTED]\n",
        (f"{_AUTOPSY}::test_a_source_goal_is_asked_for_and_opens_from_folio_db",),
        "which source goal the record asks for, and what it holds, are read from folio.db",
    ),
    Mutant(
        "source-rule-reads-the-page-its-goal-the-table",
        "autopsy",
        "goals.py",
        "        unwanted = [p for p in last[:SOURCE_LOOK] if p.state in record.UNWANTED]\n",
        "        page = store.proposals(project=project, limit=record.PROPOSALS_READ)\n"
        "        looked = [p for p in page if p.source == source and p.state in record.DECIDED][\n"
        "            :SOURCE_LOOK\n"
        "        ]\n"
        "        unwanted = [p for p in looked if p.state in record.UNWANTED]\n",
        (f"{_AUTOPSY}::test_a_source_goal_is_asked_for_and_opens_from_folio_db",),
        "a goal never holds rows its rule did not look at: the rule and the goal read the "
        "same rows of folio.db",
    ),
    Mutant(
        "nudges-rule-from-the-page",
        "autopsy",
        "goals.py",
        "    ended = last[:NUDGES_LOOK]\n",
        "    ended = [r for r in store.runs(project=project, limit=400) if r.state in "
        "record.SETTLED][\n"
        "        :5\n"
        "    ]\n",
        (f"{_AUTOPSY}::test_a_nudges_goal_is_asked_for_and_opens_from_folio_db",),
        "whether a nudges goal is asked for is read from folio.db",
    ),
    Mutant(
        "prediction-from-the-page",
        "autopsy",
        "goals.py",
        "    return predict(goal.metric, goal.span, _rows(store, goal, until_ms=goal.after_ms))\n",
        f"    page = {_PAGE}\n"
        "    found = _rows(store, goal, until_ms=goal.after_ms)\n"
        "    return predict(goal.metric, goal.span, [row for row in found if row.id in page])\n",
        (
            f"{_AUTOPSY}::test_a_goal_opens_with_the_baseline_of_its_level_however_far_back_it_lies",
            f"{_AUTOPSY}::test_a_source_goal_is_asked_for_and_opens_from_folio_db",
        ),
        "a goal's prediction is counted from folio.db, never from the page Folio lists",
    ),
    Mutant(
        "prediction-from-the-last-400",
        "autopsy",
        "goals.py",
        "    return predict(goal.metric, goal.span, _rows(store, goal, until_ms=goal.after_ms))\n",
        "    found = _rows(store, goal, until_ms=goal.after_ms, limit=400)\n"
        "    return predict(goal.metric, goal.span, found)\n",
        (f"{_AUTOPSY}::test_a_prediction_counts_every_run_of_its_level_however_many",),
        "a prediction's record is every counted run at that level that had ended",
    ),
    Mutant(
        "nudges-window-counts-the-level",
        "autopsy",
        "goals.py",
        "    return store.runs_ended(goal.project, states=record.SETTLED, **within)\n",
        "    return store.runs_ended(goal.project, states=capability.COUNTED, **within)\n",
        (f"{_AUTOPSY}::test_a_nudges_goal_counts_every_settled_run_the_declined_ones_too",),
        "a nudges goal counts every settled run, declined ones too",
    ),
    Mutant(
        "cell-moves-after-open",
        "autopsy",
        "store.py",
        "        self._add_run_cells()\n",
        "        self._add_run_cells()\n"
        '        self._conn.execute(f"UPDATE runs SET cell = COALESCE(({_PROPOSAL_CELL}), '
        "'')\")\n",
        (f"{_AUTOPSY}::test_a_run_keeps_its_level_when_folio_db_opens_again",),
        "a run is in the kind of work it opened in, whatever its proposal says since",
    ),
    Mutant(
        "cells-from-the-page",
        "choice",
        "store.py",
        "        where, args = _narrowed(project, states)\n        if cells is None:\n",
        "        where, args = _narrowed(\n"
        "            project, states, [run.id for run in self.runs(project=project, limit=400)]\n"
        "        )\n        if cells is None:\n",
        (
            f"{_AUTOPSY}::test_the_next_run_is_chosen_from_folio_db_however_far_back_its_record_lies",
            f"{_AUTOPSY}::test_a_kind_of_work_rests_by_its_runs_however_far_back_and_the_page_says_so",
        ),
        "each kind of work the choice weighs is read from folio.db, however far back its runs lie",
    ),
    Mutant(
        "pool-from-the-page",
        "choice",
        "loop.py",
        '            for p in store.proposals(project=project.key, states=("proposed",), '
        "limit=None)\n",
        "            for p in store.proposals(project=project.key, limit=record.PROPOSALS_READ)\n"
        '            if p.state == "proposed"\n',
        (
            f"{_AUTOPSY}::test_the_next_run_is_chosen_from_folio_db_however_far_back_its_record_lies",
        ),
        "every proposal waiting now may start, however many came after it",
    ),
    Mutant(
        "resting-cells-from-the-page",
        "choice",
        "loop.py",
        "        resting_cells = record.resting_cells(cells, stamp)\n",
        "        page = {run.id for run in store.runs(project=project.key, limit=400)}\n"
        "        resting_cells = record.resting_cells(\n"
        "            {key: cell for key, cell in cells.items() if set(cell.runs) & page}, stamp\n"
        "        )\n",
        (
            f"{_AUTOPSY}::test_a_kind_of_work_rests_by_its_runs_however_far_back_and_the_page_says_so",
        ),
        "a kind of work rests by its runs in folio.db, however far back they lie",
    ),
    Mutant(
        "page-cells-from-the-page",
        "record",
        "loop.py",
        "        cells = record.cells(store, project.key)\n",
        "        page = {run.id for run in store.runs(project=project.key, limit=400)}\n"
        "        cells = {\n"
        "            key: cell\n"
        "            for key, cell in record.cells(store, project.key).items()\n"
        "            if set(cell.runs) & page\n"
        "        }\n",
        (
            f"{_AUTOPSY}::test_a_kind_of_work_rests_by_its_runs_however_far_back_and_the_page_says_so",
        ),
        "the page's kinds of work are the choice's, read from folio.db",
    ),
    Mutant(
        "free-level-from-the-page",
        "choice",
        "loop.py",
        '        level_now = int(self._level(project.key)["now"])\n',
        "        level_now = int(capability.level(store.runs(project=project.key, "
        'limit=400))["now"])\n',
        (f"{_AUTOPSY}::test_the_level_lets_work_start_as_folio_db_says_however_old_its_runs",),
        "the level that lets work start by itself is read from folio.db",
    ),
    Mutant(
        "page-level-from-the-page",
        "record",
        "loop.py",
        '            "level": int(self._level(project.key)["now"]),\n',
        '            "level": int(capability.level(store.runs(project=project.key, '
        'limit=400))["now"]),\n',
        (f"{_AUTOPSY}::test_the_level_lets_work_start_as_folio_db_says_however_old_its_runs",),
        "the page says a proposal waits by the level folio.db gives",
    ),
    Mutant(
        "rest-from-the-page",
        "record",
        "record.py",
        "        streak = decided(store, project, source, limit=after)\n",
        "        streak = [\n"
        "            p\n"
        "            for p in store.proposals(project=project, limit=PROPOSALS_READ)\n"
        "            if p.source == source and p.state in DECIDED\n"
        "        ][:after]\n",
        (f"{_AUTOPSY}::test_a_source_rests_by_its_last_decided_proposals_however_far_back",),
        "a source rests by its last decided proposals in folio.db, as its goal reads them",
    ),
    Mutant(
        "rest-ends-by-the-page",
        "record",
        "record.py",
        "        if rest is not None and store.proposals_ended(\n"
        '            project, states=("merged",), source=source, after_ms=rest.since_ms, limit=1\n'
        "        ):\n",
        "        if rest is not None and any(\n"
        '            p.source == source and p.state == "merged" and p.updated_ms > rest.since_ms\n'
        "            for p in store.proposals(project=project, limit=PROPOSALS_READ)\n"
        "        ):\n",
        (f"{_AUTOPSY}::test_a_source_rests_by_its_last_decided_proposals_however_far_back",),
        "a merge after a rest began ends it, read from folio.db",
    ),
    Mutant(
        "migration-commits-before-the-fill",
        "record",
        "store.py",
        '                self._conn.execute(f"ALTER TABLE runs ADD COLUMN {name} {kind}")\n',
        '                self._conn.execute(f"ALTER TABLE runs ADD COLUMN {name} {kind}")\n'
        "                self._conn.commit()\n",
        (
            f"{_AUTOPSY}::test_a_file_whose_opening_stopped_midway_is_brought_up_to_date_when_it_opens_again",
        ),
        "a column of a file from before is added and filled in one transaction",
    ),
    Mutant(
        "cells-not-migrated",
        "record",
        "store.py",
        "            f\"UPDATE runs SET cell = COALESCE(({_PROPOSAL_CELL}), '')\",  # noqa: S608 - "
        "fixed clause\n",
        '            "SELECT 1",\n',
        (f"{_AUTOPSY}::test_a_file_from_before_reads_each_run_at_the_level_it_was_read_at_then",),
        "a run from before runs kept their cell is in the cell of its proposal",
    ),
    Mutant(
        "old-level-zero-kept",
        "record",
        "store.py",
        "    \" CASE WHEN json_valid(data) THEN NULLIF(CAST(json_extract(data, '$.level') AS "
        'INTEGER), 0)"\n',
        "    \" CASE WHEN json_valid(data) THEN CAST(json_extract(data, '$.level') AS INTEGER)\"\n",
        (f"{_AUTOPSY}::test_a_file_from_before_reads_each_run_at_the_level_it_was_read_at_then",),
        "a run from before that kept a level of 0 or none is read at level 1, as it was then",
    ),
    Mutant(
        "corrected-not-kept",
        "record",
        "store.py",
        "                    int(corrected(run.data)),\n",
        "                    0,\n",
        (f"{_LEARNING}::test_how_a_run_ended_is_counted_as_it_was_saved",),
        "a cell's counts tell a merge the person changed from one merged as built",
    ),
    Mutant(
        "nudges-not-kept",
        "record",
        "store.py",
        "                    nudges(run.data),\n                    run.id,\n",
        "                    0,\n                    run.id,\n",
        (f"{_LEARNING}::test_how_a_run_ended_is_counted_as_it_was_saved",),
        "a cell's median of follow-up orders is of the orders its runs needed",
    ),
    Mutant(
        "ends-not-migrated",
        "record",
        "store.py",
        "            if fill is None:\n                self._fill_run_ends()\n",
        "            if fill is None:\n                pass\n",
        (f"{_AUTOPSY}::test_a_file_from_before_reads_each_run_at_the_level_it_was_read_at_then",),
        "a run from before is counted by the follow-up orders and corrections its data holds",
    ),
    Mutant(
        "no-index-runs-cell",
        "choice",
        "store.py",
        '            "CREATE INDEX IF NOT EXISTS runs_cell ON runs(project, cell, updated_ms,'
        ' id)"\n',
        '            "SELECT 1"\n',
        (f"{_AUTOPSY}::test_the_choice_reads_each_kind_of_work_over_its_indexes",),
        "a kind of work's newest runs are read over an index",
    ),
    Mutant(
        "no-index-runs-ends",
        "choice",
        "store.py",
        '            "CREATE INDEX IF NOT EXISTS runs_ends ON runs(project, cell, state, corrected,'
        ' nudges)"\n',
        '            "CREATE INDEX IF NOT EXISTS runs_ends ON runs(project, cell, state)"\n',
        (f"{_AUTOPSY}::test_the_choice_reads_each_kind_of_work_over_its_indexes",),
        "a kind of work's runs are counted over an index, no run itself read",
    ),
    Mutant(
        "no-index-runs-started",
        "choice",
        "store.py",
        "CREATE INDEX IF NOT EXISTS runs_started ON runs(project, started_ms);\n",
        "",
        (f"{_AUTOPSY}::test_the_choice_reads_each_kind_of_work_over_its_indexes",),
        "the runs a project started in the last day are counted over an index",
    ),
    Mutant(
        "no-index-proposals-waiting",
        "choice",
        "store.py",
        "CREATE INDEX IF NOT EXISTS proposals_waiting ON proposals(project, state, updated_ms,"
        " id);\n",
        "",
        (f"{_AUTOPSY}::test_the_choice_reads_each_kind_of_work_over_its_indexes",),
        "the proposals waiting in a project are read over an index",
    ),
    Mutant(
        "older-runs-not-counted",
        "record",
        "record.py",
        "            older=tuple(ends[name] - shown.count(name) for name in OUTCOMES),\n",
        "            older=(),\n",
        (
            f"{_AUTOPSY}::test_the_next_run_is_chosen_from_folio_db_however_far_back_its_record_lies",
            f"{_LEARNING}::test_a_kind_of_work_counts_every_run_and_reads_its_newest_ten",
        ),
        "a cell counts every one of its settled runs, past the newest it reads one by one",
    ),
    Mutant(
        "nudges-of-the-newest-only",
        "record",
        "record.py",
        "            nudges=median(list(needed.elements())),\n",
        "            nudges=median([nudges_of(run) for run in newest]),\n",
        (f"{_LEARNING}::test_a_kind_of_work_counts_every_run_and_reads_its_newest_ten",),
        "a cell's median of follow-up orders is over every one of its settled runs",
    ),
    Mutant(
        "newest-too-few",
        "record",
        "record.py",
        '        2 * policy.INDEX["cell.mastered_span"].high,\n'
        '        2 * policy.INDEX["cell.progress_span"].high,\n'
        '        policy.INDEX["cell.rest_after"].high,\n'
        "        LAST_RUNS,\n",
        "        2 * MASTERED_SPAN - 1,\n        0,\n",
        (
            f"{_LEARNING}::test_mastered_work_that_slips_loses_ground_and_work_that_never_merges_rests",
        ),
        "a cell reads one by one as many newest runs as its longest rule looks at",
    ),
    Mutant(
        "sealed-ties-by-the-store",
        "choice",
        "loop.py",
        "            first = min(sealed, key=end_key)\n",
        "            first = min(sealed, key=lambda p: p.updated_ms)\n",
        (
            f"{_LEARNING}::test_what_the_person_sealed_starts_oldest_first_and_by_id_in_one_millisecond",
        ),
        "sealed work starts in the order every read of the store gives",
    ),
    Mutant(
        "choice-on-the-loop",
        "choice",
        "loop.py",
        "        chosen = await asyncio.to_thread(self._next)\n",
        "        chosen = self._next()\n",
        (f"{_AUTOPSY}::test_the_choice_of_the_next_run_reads_folio_db_off_the_event_loop",),
        "the choice reads folio.db in a worker thread, never on the event loop",
    ),
    Mutant(
        "review-unlocked",
        "autopsy",
        "loop.py",
        "        with self._judging:\n            changed = goals.review(",
        "        if self._judging:\n            changed = goals.review(",
        (f"{_AUTOPSY}::test_a_discard_while_a_missed_goal_ends_opens_no_second_goal_of_its_kind",),
        "a discard's review waits while a missed goal ends: one goal of a kind",
    ),
    Mutant(
        "settle-unlocked",
        "autopsy",
        "loop.py",
        "        with self._judging:\n            goals.settle_missed(",
        "        if self._judging:\n            goals.settle_missed(",
        (f"{_AUTOPSY}::test_a_discard_while_a_missed_goal_ends_opens_no_second_goal_of_its_kind",),
        "a missed goal ends, and its follow-up opens, while no review runs: one goal of a kind",
    ),
    Mutant(
        "autopsies-stop-after-the-first",
        "autopsy",
        "loop.py",
        "            ended = await asyncio.to_thread(self._settle_missed, goal, result, finding) "
        "or ended\n",
        "            ended = ended or await asyncio.to_thread(self._settle_missed, goal, result, "
        "finding)\n",
        (f"{_AUTOPSY}::test_one_pass_ends_every_waiting_goal_the_reviewer_proves",),
        "one pass ends every waiting goal its reviewer answered for",
    ),
    Mutant(
        "any-parent-keeps-its-baseline",
        "autopsy",
        "goals.py",
        '    if goal.trigger.get("kind") == autopsy.FOLLOW_UP and goal.parents:\n',
        "    if goal.parents:\n",
        (f"{_AUTOPSY}::test_a_goal_that_took_the_place_of_another_is_judged_by_its_own_baseline",),
        "only a follow-up is judged by the baseline of the goal it follows",
    ),
    Mutant(
        "wrong-plan-rests",
        "autopsy",
        "autopsy.py",
        '        if goal.reason.get("cause") == "wrong_goal"\n',
        '        if goal.reason.get("cause") in ("wrong_goal", "wrong_plan")\n',
        (f"{_AUTOPSY}::test_no_cause_but_a_wrong_goal_rests_a_kind_of_goal",),
        "only a wrong goal rests its kind of goal",
    ),
    Mutant(
        "execution-rests",
        "autopsy",
        "autopsy.py",
        '        if goal.reason.get("cause") == "wrong_goal"\n',
        '        if goal.reason.get("cause") in ("wrong_goal", "execution")\n',
        (f"{_AUTOPSY}::test_no_cause_but_a_wrong_goal_rests_a_kind_of_goal",),
        "a miss of the coding agent's execution rests no kind of goal",
    ),
    Mutant(
        "surroundings-rests",
        "autopsy",
        "autopsy.py",
        '        if goal.reason.get("cause") == "wrong_goal"\n',
        '        if goal.reason.get("cause") in ("wrong_goal", "surroundings")\n',
        (f"{_AUTOPSY}::test_no_cause_but_a_wrong_goal_rests_a_kind_of_goal",),
        "a miss of broken surroundings rests no kind of goal",
    ),
    Mutant(
        "last-runs-read-declined",
        "autopsy",
        "capability.py",
        "            project, states=COUNTED, level=step, until_ms=until_ms, limit=WINDOW\n",
        '            project, states=COUNTED | {"declined"}, level=step, until_ms=until_ms,'
        " limit=WINDOW\n",
        (f"{_LEARNING}::test_declined_runs_count_in_neither_direction_of_the_level",),
        "a declined run counts in neither direction of the level, also in folio.db's read",
    ),
    Mutant(
        "stretch-until-before-the-through",
        "autopsy",
        "autopsy.py",
        "        until_ms=through[0].updated_ms if through else None,\n",
        "        until_ms=through[0].updated_ms - 1 if through else None,\n",
        (f"{_AUTOPSY}::test_the_runs_around_a_window_are_read_in_end_order_at_each_boundary",),
        "the stretch around a window is read up to the first run that got through after it, "
        "those of its millisecond by id",
    ),
    Mutant(
        "stretch-starts-at-the-goal",
        "autopsy",
        "autopsy.py",
        "    start = min(first - 1, goal.after_ms)\n",
        "    start = goal.after_ms\n",
        (
            f"{_AUTOPSY}::test_a_window_run_that_ended_before_its_goal_is_in_the_stretch_of_its_own_time",
        ),
        "the stretch around a window starts at the last run that got through before its first",
    ),
    Mutant(
        "stretch-starts-at-the-first",
        "autopsy",
        "autopsy.py",
        "    start = min(first - 1, goal.after_ms)\n",
        "    start = min(first, goal.after_ms)\n",
        (
            f"{_AUTOPSY}::test_a_window_run_that_ended_before_its_goal_is_in_the_stretch_of_its_own_time",
        ),
        "the stretch read holds every run of the millisecond the window's first run ended in",
    ),
    Mutant(
        "stretch-read-to-the-end",
        "autopsy",
        "autopsy.py",
        "        until_ms=through[0].updated_ms if through else None,\n",
        "        until_ms=None,\n",
        (
            f"{_AUTOPSY}::test_the_runs_around_a_window_are_those_between_the_runs_that_got_through_next_to_it",
        ),
        "the stretch read stops at the first run that got through after the window",
    ),
    Mutant(
        "stretch-read-from-the-goal",
        "autopsy",
        "autopsy.py",
        "        after_ms=since[0].updated_ms - 1 if since else start,\n",
        "        after_ms=start,\n",
        (
            f"{_AUTOPSY}::test_the_runs_around_a_window_are_those_between_the_runs_that_got_through_next_to_it",
        ),
        "the stretch read starts at the last run that got through before the window",
    ),
    Mutant(
        "last-runs-read-stopped",
        "autopsy",
        "capability.py",
        "            project, states=COUNTED, level=step, until_ms=until_ms, limit=WINDOW\n",
        '            project, states=COUNTED | {"stopped"}, level=step, until_ms=until_ms,'
        " limit=WINDOW\n",
        (f"{_LEARNING}::test_declined_runs_count_in_neither_direction_of_the_level",),
        "a stopped run counts in neither direction of the level, also in folio.db's read",
    ),
    Mutant(
        "usage-limit-breaks-the-stretch",
        "autopsy",
        "autopsy.py",
        "        return run.note.startswith(CLI_KEPT_FAILING)\n",
        '        return run.note.startswith("the coding CLI")\n',
        (f"{_AUTOPSY}::test_a_usage_limit_is_not_the_surroundings",),
        "a usage limit is not a broken stretch",
    ),
    Mutant(
        "goal-target-from-the-policy",
        "goals",
        "goals.py",
        "            target=SOURCE_TARGET,\n            span=SOURCE_SPAN,\n",
        '            target=int(policy.current().get("goal.source_target")),\n'
        '            span=int(policy.current().get("goal.source_span")),\n',
        (f"{_LEARNING}::test_a_goal_is_opened_and_measured_with_the_values_folio_ships_with",),
        "a goal's target and window are the values Folio ships with, never the policy's",
    ),
    Mutant(
        "goal-look-from-the-policy",
        "goals",
        "goals.py",
        "        last = _last(store, goal, until_ms, SOURCE_LOOK)\n"
        "        unwanted = [p for p in last[:SOURCE_LOOK] if p.state in record.UNWANTED]\n"
        "        if len(unwanted) >= SOURCE_OPEN_AT:\n"
        "            wanted.append(_looked(goal, last, SOURCE_LOOK))\n",
        '        look = int(policy.current().get("goal.source_look"))\n'
        "        last = _last(store, goal, until_ms, look)\n"
        "        unwanted = [p for p in last[:look] if p.state in record.UNWANTED]\n"
        "        if len(unwanted) >= SOURCE_OPEN_AT:\n"
        "            wanted.append(_looked(goal, last, look))\n",
        (f"{_LEARNING}::test_a_goal_is_opened_and_measured_with_the_values_folio_ships_with",),
        "a goal's baseline counts the look Folio ships with, never the policy's",
    ),
    Mutant(
        "unmeasured-value-in-effect",
        "policy",
        "policy.py",
        "        if not setting.replayed:  # what nothing measures keeps the value it ships with\n",
        "        if False:  # what nothing measures keeps the value it ships with\n",
        (f"{_RULES}::test_a_stored_value_nothing_can_measure_rests_and_keeps_the_shipped_one",),
        "the rests and the goals' numbers keep the values they ship with until a measurement"
        " for them exists",
    ),
    Mutant(
        "research-seats-not-told",
        "autopsy",
        "loop.py",
        "        occupied_seats=occupied,\n",
        "        occupied_seats=set,\n",
        (f"{_AUTOPSY}::test_the_app_tells_its_reviewer_the_seats_the_person_is_busy_on",),
        "research never takes a seat the person is using either",
    ),
    Mutant(
        "review-forgets-what-ended",
        "autopsy",
        "goals.py",
        "            changed = changed or ended\n",
        "            changed = ended\n",
        (f"{_AUTOPSY}::test_a_review_that_ends_one_goal_says_so_while_another_waits",),
        "a review that ended a goal says so, whatever the goals after it did",
    ),
    Mutant(
        "stretch-since-at-its-millisecond",
        "autopsy",
        "autopsy.py",
        "        after_ms=since[0].updated_ms - 1 if since else start,\n",
        "        after_ms=since[0].updated_ms if since else start,\n",
        (f"{_AUTOPSY}::test_the_runs_around_a_window_are_read_in_end_order_at_each_boundary",),
        "the stretch around a window starts with the run that got through, by end and id",
    ),
    Mutant(
        "stretch-since-to-the-first",
        "autopsy",
        "autopsy.py",
        "        goal.project, states=GOT_THROUGH, after_ms=start, until_ms=first - 1, limit=1\n",
        "        goal.project, states=GOT_THROUGH, after_ms=start, until_ms=first, limit=1\n",
        (f"{_AUTOPSY}::test_the_runs_around_a_window_are_read_in_end_order_at_each_boundary",),
        "the run a stretch starts from got through before the window's first run ended",
    ),
    Mutant(
        "stretch-through-from-before-the-last",
        "autopsy",
        "autopsy.py",
        "        goal.project, states=GOT_THROUGH, after_ms=last, oldest_first=True, limit=1\n",
        "        goal.project, states=GOT_THROUGH, after_ms=last - 1, oldest_first=True, limit=1\n",
        (f"{_AUTOPSY}::test_the_runs_around_a_window_are_read_in_end_order_at_each_boundary",),
        "the run a stretch ends at got through after the window's last run ended",
    ),
    Mutant(
        "level-3-runs-unread",
        "autopsy",
        "capability.py",
        "        for step in range(1, TOP)\n        for run in store.runs_ended(\n",
        "        for step in range(1, TOP - 1)\n        for run in store.runs_ended(\n",
        (f"{_AUTOPSY}::test_a_project_rises_past_level_3_on_its_level_3_runs",),
        "a project rises past level 3 on its last level-3 runs",
    ),
    Mutant(
        "nudges-asked-for-on-fewer",
        "goals",
        "goals.py",
        "    if len(ended) >= NUDGES_LOOK and middle > NUDGES_OPEN_ABOVE:\n",
        "    if middle > NUDGES_OPEN_ABOVE:\n",
        (f"{_AUTOPSY}::test_a_nudges_goal_needs_five_settled_runs_to_be_asked_for",),
        "a nudges goal is asked for on the last 5 settled runs, never fewer",
    ),
    Mutant(
        "no-index-runs-ended",
        "autopsy",
        "store.py",
        "CREATE INDEX IF NOT EXISTS runs_ended ON runs(project, updated_ms, id);\n",
        "",
        (f"{_AUTOPSY}::test_what_ended_is_read_over_its_index",),
        "what ended is read over an index, bounded by what the rule counts",
    ),
    Mutant(
        "no-index-runs-level",
        "autopsy",
        "store.py",
        '        self._conn.execute(\n            "CREATE INDEX IF NOT EXISTS runs_level ON runs'
        '(project, level, updated_ms, id)"\n        )\n',
        "",
        (f"{_AUTOPSY}::test_what_ended_is_read_over_its_index",),
        "the runs of a level are read over an index, bounded by what the rule counts",
    ),
    Mutant(
        "no-index-proposals-ended",
        "autopsy",
        "store.py",
        "CREATE INDEX IF NOT EXISTS proposals_ended ON proposals(project, updated_ms, id);\n",
        "",
        (f"{_AUTOPSY}::test_what_ended_is_read_over_its_index",),
        "decided proposals are read over an index, bounded by what the rule counts",
    ),
    Mutant(
        "no-index-proposals-source",
        "autopsy",
        "store.py",
        "CREATE INDEX IF NOT EXISTS proposals_source ON proposals(project, source, updated_ms,"
        " id);\n",
        "",
        (f"{_AUTOPSY}::test_what_ended_is_read_over_its_index",),
        "the proposals of a source are read over an index, bounded by what the rule counts",
    ),
    Mutant(
        "window-runs-not-by-id",
        "autopsy",
        "store.py",
        "        where, args = _narrowed(project, states, ids)\n"
        "        if updated_after is not None:\n",
        "        where, args = _narrowed(project, states)\n        if updated_after is not None:\n",
        (
            f"{_AUTOPSY}::test_a_source_goals_window_runs_and_titles_are_its_own_however_many_came_since",
        ),
        "the runs of a source goal's window are its proposals' own runs",
    ),
    Mutant(
        "titles-not-by-id",
        "autopsy",
        "autopsy.py",
        "    found = store.proposals(project=goal.project, ids=asked, limit=len(asked))",
        "    found = store.proposals(project=goal.project, limit=len(asked))",
        (
            f"{_AUTOPSY}::test_a_source_goals_window_runs_and_titles_are_its_own_however_many_came_since",
        ),
        "the reviewer is shown each run with the title of its own work",
    ),
    Mutant(
        "stretch-stops-at-the-window",
        "autopsy",
        "autopsy.py",
        "        until_ms=through[0].updated_ms if through else None,\n",
        "        until_ms=last,\n",
        (
            f"{_AUTOPSY}::test_a_stretch_runs_on_past_the_windows_last_run_to_the_next_that_got_through",
        ),
        "a broken stretch runs from one run that got through the judge to the next",
    ),
    Mutant(
        "stretch-reads-no-failures",
        "autopsy",
        "autopsy.py",
        "        states=STRETCH,\n",
        '        states=GOT_THROUGH | {"stopped"},\n',
        (
            f"{_AUTOPSY}::test_a_run_outside_the_window_that_failed_on_the_coding_cli_breaks_its_stretch",
        ),
        "a run that failed after errors of the coding CLI breaks its stretch, in the window or not",
    ),
    Mutant(
        "surroundings-against-the-runs",
        "autopsy",
        "autopsy.py",
        "    if not hit or 2 * len(hit) < len(window):\n",
        "    if not hit or 2 * len(hit) < len(runs_of(window, runs)):\n",
        (f"{_AUTOPSY}::test_a_source_goals_surroundings_count_its_proposals_not_only_their_runs",),
        "surroundings when at least half of the window's items (its runs, or a source goal's "
        "proposals) ended in a broken stretch",
    ),
    Mutant(
        "prompt-asks-another-shape",
        "autopsy",
        "autopsy.py",
        '{"cause": "<one of the four>", "evidence": [{"run": "<run id>",'
        ' "quote": "<exact passage>"}],',
        '{"cause": "<one of the four>", "quotes": [{"id": "<run id>", "text": "<exact passage>"}],',
        (f"{_AUTOPSY}::test_the_answer_the_reviewer_is_asked_for_is_the_one_python_reads",),
        "the reviewer is asked for the answer Python reads",
    ),
    Mutant(
        "reviewed-twice-when-learned-twice",
        "autopsy",
        "loop.py",
        "                self._waiting[goal.id] = (\n",
        '                self._waiting[f"{goal.id}:{len(self._waiting)}"] = (\n',
        (f"{_AUTOPSY}::test_a_waiting_goal_learned_again_in_the_same_pass_is_reviewed_once",),
        "a waiting goal is reviewed once, however often its project was learned",
    ),
    Mutant(
        "learn-keeps-the-last-project",
        "autopsy",
        "loop.py",
        "        waiting: list[goals.Waiting] | None = [] if self.deps.examine is not None else"
        " None\n",
        "        waiting: list[goals.Waiting] | None = [] if self.deps.examine is not None else"
        " None\n        self._waiting = {}\n",
        (f"{_AUTOPSY}::test_learn_leaves_every_projects_waiting_goals_for_the_reviewer",),
        "every project's waiting goals reach the reviewer",
    ),
    Mutant(
        "no-reviewer-waits",
        "autopsy",
        "loop.py",
        "        waiting: list[goals.Waiting] | None = [] if self.deps.examine is not None else"
        " None\n",
        "        waiting: list[goals.Waiting] | None = []\n",
        (f"{_AUTOPSY}::test_a_folio_that_asks_no_model_ends_such_a_miss_at_once_even_paused",),
        "a Folio that asks no model ends such a goal at once with no_reviewer",
    ),
    Mutant(
        "busy-seats-not-told",
        "autopsy",
        "loop.py",
        "        return await autopsy.ask(config(), case, occupied_seats=occupied)\n",
        "        return await autopsy.ask(config(), case, occupied_seats=set)\n",
        (f"{_AUTOPSY}::test_the_app_tells_its_reviewer_the_seats_the_person_is_busy_on",),
        "the reviewer never takes a seat the person is using",
    ),
    Mutant(
        "replaced-level-goal-left-open",
        "goals",
        "goals.py",
        "    for gone in left:\n        store.settle_goal(",
        "    for gone in []:\n        store.settle_goal(",
        (f"{_AUTOPSY}::test_the_goal_above_a_level_that_rests_is_given_up_and_the_cap_holds",),
        "a level goal above the project's level is superseded or given up: at most 2 are open",
    ),
    # ------------------------------------------------------------ lessons
    Mutant(
        "miss-teaches-nothing",
        "lessons",
        "goals.py",
        "    if taught:\n        store.add_lesson(",
        "    if False:\n        store.add_lesson(",
        (f"{_AUTOPSY}::test_each_cause_the_reviewer_proves_ends_the_goal",),
        "a goal missed for a cause other than chance or the surroundings leaves a lesson",
    ),
    Mutant(
        "chance-teaches",
        "lessons",
        "goals.py",
        "    taught = lesson(goal, result, finding) if finding.cause not in autopsy.UNTAUGHT else",
        "    taught = lesson(goal, result, finding) if True else",
        (f"{_SCENARIOS}::test_goals_end_as_the_doc_says",),
        "chance and the surroundings never write a lesson",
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
        "    return [*there, *gone[: max(0, EVIDENCE_LIMIT - len(there))]]",
        "    return list(kept.values())[:EVIDENCE_LIMIT]",
        (f"{_MAP}::test_a_stale_entry_is_current_again_only_with_evidence_that_is_there",),
        "what is there comes before what is gone, so the cap drops what is gone first",
    ),
    Mutant(
        "gone-evidence-unbounded",
        "map",
        "capabilities.py",
        "    return [*there, *gone[: max(0, EVIDENCE_LIMIT - len(there))]]",
        "    return [*there, *gone]",
        (
            f"{_MAP}::test_a_stale_entry_is_current_again_only_with_evidence_that_is_there",
            f"{_MAP}::test_evidence_that_is_there_is_never_dropped",
        ),
        "of what is gone an entry keeps only so much that it holds at most 24 items",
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
    # ---- the follow-up of #2357: rules a verifier found no test guarding
    Mutant(
        "gone-item-takes-new-oid",
        "map",
        "capabilities.py",
        '                        item.pop("gone", None)\n'
        '                        item["oid"] = oid  # a file that holds it\n'
        "                    else:\n"
        '                        item["gone"] = True  # its oid stays that of the last file'
        " that held it\n",
        '                        item.pop("gone", None)\n'
        "                    else:\n"
        '                        item["gone"] = True\n'
        "                    if oid:\n"
        '                        item["oid"] = oid\n',
        (f"{_MAP}::test_a_route_that_left_its_file_stays_gone_at_every_later_revision",),
        "an item keeps the object id of a file that held it, also once it is gone",
    ),
    Mutant(
        "gone-item-trusts-its-oid",
        "map",
        "capabilities.py",
        'elif not _claims(item) or (not item.get("gone") and item.get("oid") == oid):',
        'elif not _claims(item) or item.get("oid") == oid:',
        (f"{_MAP}::test_a_route_that_left_its_file_stays_gone_at_every_later_revision",),
        "a vanished capability stays stale while its file stays as it is",
    ),
    Mutant(
        "command-scan-reads-twice",
        "map",
        "reachable.py",
        'return opening + rf"(?:(?!{opening}).)*?name\\s*=\\s*\\"(?P<what>[\\w-]+)\\""',
        'return opening + r".*?name\\s*=\\s*\\"(?P<what>[\\w-]+)\\""',
        (
            f"{_REACH}::test_every_pattern_reads_a_long_line_in_time_that_grows_with_its_length",
            f"{_REACH}::test_a_line_of_many_openings_holds_up_nothing",
        ),
        "every pattern Python runs on a line takes time that grows with its length",
    ),
    Mutant(
        "coarse-scan-reads-twice",
        "map",
        "reachable.py",
        '_rule("command", "rs", r"#\\[command\\(", _named_in(',
        '_rule("command", "rs", r"#\\[command\\(.*name" + _SP + "=", _named_in(',
        (f"{_REACH}::test_git_finds_every_coarse_pattern_in_time_that_grows_with_the_line",),
        "what git looks for takes it time that grows with the length of a line",
    ),
    Mutant(
        "fence-coarse-anchored",
        "map",
        "reachable.py",
        'DOC_COARSE: Final[str] = "^#{1,3} +[^ #]|```|~~~"',
        'DOC_COARSE: Final[str] = "^(#{1,3} +[^ #]|[[:space:]]*```|[[:space:]]*~~~)"',
        (
            f"{_REACH}::test_git_finds_every_coarse_pattern_in_time_that_grows_with_the_line",
            # a later git reads this shape in linear time: the rule holds whatever git runs
            f"{_REACH}::test_what_git_looks_for_repeats_nothing_before_its_first_literal",
        ),
        "what git looks for takes it time that grows with the length of a line",
    ),
    Mutant(
        "large-file-grepped",
        "map",
        "reachable.py",
        "            (path for path, size in sizes.items() if size <= FILE_BYTES),\n",
        "            (path for path in sizes),\n",
        (f"{_REACH}::test_a_file_too_large_to_read_declares_nothing_and_costs_nothing",),
        "a file larger than 512 KiB is not read",
    ),
    Mutant(
        "large-file-read-whole",
        "map",
        "reachable.py",
        "            if size > FILE_BYTES:\n                continue\n",
        "",
        (f"{_REACH}::test_a_file_too_large_to_read_declares_nothing_and_costs_nothing",),
        "a file larger than 512 KiB is not read, also where a README or a manifest is read whole",
    ),
    Mutant(
        "file-lines-unbounded",
        "map",
        "reachable.py",
        "sizes = self._sized(path for path, n in counts.items() if n <= FILE_LINES)",
        "sizes = self._sized(counts)",
        (f"{_REACH}::test_a_file_in_which_too_many_lines_match_declares_nothing",),
        "a file in which more than 4,000 lines match a pattern declares nothing for it",
    ),
    Mutant(
        "tree-lines-unbounded",
        "map",
        "reachable.py",
        "            if lines > TREE_LINES or held > TREE_BYTES:\n",
        "            if held > TREE_BYTES:\n",
        (f"{_REACH}::test_the_whole_tree_keeps_its_shallowest_lines_and_a_view_is_never_cut",),
        "a read of the whole tree keeps at most 20,000 lines, the shallowest files first",
    ),
    Mutant(
        "files-read-unbounded",
        "map",
        "reachable.py",
        '        return sorted(hits, key=lambda p: (p.count("/"), p))[:FILES_READ]',
        '        return sorted(hits, key=lambda p: (p.count("/"), p))',
        (
            f"{_REACH}::test_a_collector_reads_the_shallowest_files_of_a_name_and_no_more",
            f"{_REACH}::test_a_view_reads_its_files_only_and_every_one_of_them",
        ),
        "a collector reads at most 40 READMEs, manifests or settings files, the shallowest",
    ),
    # ---- round 4 of #2357: nearest, the bytes of a survey, rows the first map wrote
    Mutant(
        "nearest-reads-the-page",
        "map",
        "capabilities.py",
        "        query = _words(_job_sentence(text))\n",
        "        query = _words(text)\n",
        (
            f"{_MAP}::test_a_page_long_proposal_finds_the_job_it_names_among_everyday_words",
            f"{_MAP}::test_a_new_job_that_mentions_jobs_on_the_map_in_passing_is_near_none_of_them",
        ),
        "nearest reads the sentence that names the job: what a page goes on to mention is not",
    ),
    Mutant(
        "nearest-saturates",
        "map",
        "capabilities.py",
        "score = 2 * sum(weighs(w) for w in shared) / (asked + sum(weighs(w) for w in bag))",
        "score = sum(weighs(w) for w in shared) / sum(weighs(w) for w in bag)",
        (f"{_MAP}::test_a_new_job_that_mentions_jobs_on_the_map_in_passing_is_near_none_of_them",),
        "words no entry holds count against every entry: a short entry held in full is no match",
    ),
    Mutant(
        "nearest-unsorted",
        "map",
        "capabilities.py",
        "        found.sort(key=lambda near: -near.score)",
        "        pass",
        (f"{_MAP}::test_nearest_puts_the_closest_first_and_returns_at_most_the_limit",),
        "nearest returns the closest entries first",
    ),
    Mutant(
        "nearest-unlimited",
        "map",
        "capabilities.py",
        "        return found[: int(limit)]",
        "        return found",
        (f"{_MAP}::test_nearest_puts_the_closest_first_and_returns_at_most_the_limit",),
        "nearest returns at most 5 entries unless asked otherwise",
    ),
    Mutant(
        "nearest-ties-by-touch",
        "map",
        "capabilities.py",
        "found.sort(key=lambda near: -near.score)",
        "found.sort(key=lambda near: (-near.score, -near.entry.updated_ms))",
        (f"{_MAP}::test_equal_scores_keep_the_entry_found_first_whatever_was_touched_since",),
        "equal scores keep the entry added first in front",
    ),
    Mutant(
        "job-sentence-uncut",
        "map",
        "capabilities.py",
        "        if len(sentence) > JOB_LIMIT:  # cut at a space where there is one\n",
        "        if False:\n",
        (f"{_MAP}::test_the_job_sentence_is_the_first_that_names_one_and_no_longer_than_a_job",),
        "the job sentence is read up to 160 characters, as long as a job may be",
    ),
    Mutant(
        "tree-bytes-unbounded",
        "map",
        "reachable.py",
        "            if lines > TREE_LINES or held > TREE_BYTES:\n",
        "            if lines > TREE_LINES:\n",
        (f"{_REACH}::test_the_whole_tree_keeps_its_shallowest_bytes_and_holds_no_more",),
        "a read of the whole tree keeps at most 16 MiB, the shallowest files first",
    ),
    Mutant(
        "tree-bytes-without-rows",
        "map",
        "reachable.py",
        "sizes[path] + counts[path] * (len(self.rev) + len(path) + _ROW_BYTES)",
        "sizes[path]",
        (f"{_REACH}::test_the_whole_tree_keeps_its_shallowest_bytes_and_holds_no_more",),
        "what git prints before each line counts against the 16 MiB",
    ),
    Mutant(
        "first-map-claims-trusted",
        "map",
        "capabilities.py",
        'unproven = [item for item in items if _claims(item) and "oid" in item]',
        "unproven: list[dict[str, Any]] = []",
        (f"{_MAP}::test_a_vanished_claim_the_first_map_kept_as_there_is_read_again_once",),
        "a map opened on rows the first map wrote reads every claim in its file again, once",
    ),
    Mutant(
        "first-map-not-surveyed-again",
        "map",
        "capabilities.py",
        '            if status.get("revision"):\n',
        "            if False:\n",
        (f"{_MAP}::test_a_vanished_claim_the_first_map_kept_as_there_is_read_again_once",),
        "a map opened on rows the first map wrote is surveyed again at the revision it was at",
    ),
    Mutant(
        "empty-correction-kept",
        "map",
        "capabilities.py",
        "                if not worded:\n",
        "                if False:\n",
        (f"{_MAP}::test_corrected_evidence_is_checked_like_any_other",),
        "an entry needs a job, also after the person corrected it",
    ),
    Mutant(
        "env-line-without-equals",
        "map",
        "reachable.py",
        '_ENV_LINE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*+)=")',
        '_ENV_LINE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*+)")',
        (f"{_REACH}::test_settings_are_the_top_level_names_of_settings_files",),
        "an example environment file declares the names it sets with =",
    ),
    Mutant(
        "command-name-first-only",
        "map",
        "reachable.py",
        'return opening + rf"(?:(?!{opening}).)*?name\\s*=\\s*\\"(?P<what>[\\w-]+)\\""',
        'return opening + rf"\\s*name\\s*=\\s*\\"(?P<what>[\\w-]+)\\""',
        (f"{_REACH}::test_declared_commands_per_language",),
        "a Rust or Java command attribute names its command wherever name stands in it",
    ),
    Mutant(
        "live-evidence-capped",
        "map",
        "capabilities.py",
        "    return [*there, *gone[: max(0, EVIDENCE_LIMIT - len(there))]]",
        "    return [*there, *gone][:EVIDENCE_LIMIT]",
        (f"{_MAP}::test_evidence_that_is_there_is_never_dropped",),
        "an entry keeps every evidence item that is there; the cap only drops what is gone",
    ),
    Mutant(
        "cited-evidence-cut",
        "map",
        "capabilities.py",
        "        items = _items(evidence)\n",
        "        items = _items(evidence)[:EVIDENCE_LIMIT]\n",
        (f"{_MAP}::test_evidence_that_is_there_is_never_dropped",),
        "every surface a round cites is kept as evidence",
    ),
    Mutant(
        "seat-need-rests-the-map",
        "map",
        "capabilities.py",
        "        except CapacityDeferred:  # no seat answered: the loop waits or backs off, as for"
        " research\n            raise\n",
        "",
        (f"{_MAP}::test_the_persons_need_of_the_seat_makes_the_pass_wait_and_the_map_never_rests",),
        "the person's own sessions taking every seat make the whole pass wait; the map does"
        " not rest",
    ),
    Mutant(
        "merge-keeps-stale",
        "map",
        "capabilities.py",
        "            keep.state = _state(keep.evidence)\n",
        "",
        (f"{_MAP}::test_evidence_merged_into_a_stale_entry_makes_it_current",),
        "an entry is current exactly while some of its evidence is there",
    ),
    Mutant(
        "tries-not-reset",
        "map",
        "capabilities.py",
        '        self.store.set_meta(tries_key, "0")\n        return self._apply',
        "        return self._apply",
        (f"{_MAP}::test_a_readable_answer_gives_the_next_batch_all_its_tries",),
        "a batch is left out after 3 unreadable answers",
    ),
    Mutant(
        "tombstone-takes-wording",
        "map",
        "capabilities.py",
        "for entry in sorted(rows, key=lambda e: self._RANK.get(e.state, 0)):",
        "for entry in sorted(rows, key=lambda e: -self._RANK.get(e.state, 0)):",
        (f"{_MAP}::test_a_listed_entry_keeps_its_wording_from_a_tombstone_worded_the_same",),
        "a wording the map still lists wins over a tombstone worded the same",
    ),
    Mutant(
        "wordings-uncapped",
        "map",
        "capabilities.py",
        "    return unique[-WORDINGS_KEPT:]",
        "    return unique",
        (f"{_MAP}::test_the_newest_wordings_the_person_replaced_still_mean_their_entry",),
        "the newest 8 wordings the person replaced still mean the entry",
    ),
    Mutant(
        "same-round-wording-twice",
        "map",
        "capabilities.py",
        "        self.by_words[_same_words(entry.job)] = entry.id\n",
        "        pass\n",
        (f"{_MAP}::test_one_job_worded_twice_in_a_round_is_one_entry",),
        "a job worded again as an entry is worded adds evidence to that entry",
    ),
    Mutant(
        "known-unbounded",
        "map",
        "capabilities.py",
        "        return sorted(entries, key=far)[:KNOWN_SHOWN]",
        "        return sorted(entries, key=far)",
        (f"{_MAP}::test_a_round_is_shown_a_bounded_list_the_entries_next_to_its_surfaces_first",),
        "a round is shown the entries the map already has, a bounded number",
    ),
    Mutant(
        "known-not-near-first",
        "map",
        "capabilities.py",
        "        return sorted(entries, key=far)[:KNOWN_SHOWN]",
        "        return entries[:KNOWN_SHOWN]",
        (f"{_MAP}::test_a_round_is_shown_a_bounded_list_the_entries_next_to_its_surfaces_first",),
        "a round is shown the entries with evidence next to its surfaces first",
    ),
    Mutant(
        "removed-unbounded",
        "map",
        "capabilities.py",
        '"removed": [entry.job for entry in removed][-KNOWN_SHOWN:],',
        '"removed": [entry.job for entry in removed],',
        (f"{_MAP}::test_a_round_is_shown_a_bounded_list_the_entries_next_to_its_surfaces_first",),
        "a round is shown a bounded list of the jobs the person removed",
    ),
    # ---- round 5 of #2357: sizes, a blob git lacks, ties, abbreviations, the cap, Ruby
    Mutant(
        "every-file-sized",
        "map",
        "reachable.py",
        "            self._listing = listing\n        return self._listing",
        "            self._listing = listing\n            self._sized(listing)\n"
        "        return self._listing",
        (
            f"{_REACH}::test_only_the_files_a_collector_reads_are_asked_for_their_size",
            f"{_REACH}::test_a_file_git_cannot_read_is_unreadable_only_when_a_collector_needs_it",
        ),
        "only a file a collector may read is asked for its size, never every file of the tree",
    ),
    Mutant(
        "lost-blob-read-as-large",
        "map",
        "reachable.py",
        "            lost = sorted(path for path, oid in blobs.items()"
        " if oid not in self._sizes)\n",
        "            for oid in blobs.values():\n"
        "                self._sizes.setdefault(oid, FILE_BYTES + 1)\n"
        "            lost: list[str] = []\n",
        (f"{_REACH}::test_a_file_git_cannot_read_is_unreadable_only_when_a_collector_needs_it",),
        "a file git cannot read is never read as too large: nothing is concluded from it",
    ),
    Mutant(
        "grep-error-read-as-nothing",
        "map",
        "reachable.py",
        "        failed = _GIT_ERROR.search(result.err)\n",
        "        failed = None\n",
        (f"{_REACH}::test_a_file_git_cannot_read_is_unreadable_only_when_a_collector_needs_it",),
        "a file git grep could not read is never read as no line matched",
    ),
    Mutant(
        "nearest-ties-by-area",
        "map",
        "capabilities.py",
        "        entries = self.entries(project, by_area=False)\n",
        "        entries = self.entries(project)\n",
        (f"{_MAP}::test_equal_scores_keep_the_entry_added_first_whatever_its_area_or_its_time",),
        "equal scores keep the entry added first in front, whatever its area",
    ),
    Mutant(
        "nearest-ties-by-time",
        "map",
        "capabilities.py",
        "found.sort(key=lambda near: -near.score)",
        "found.sort(key=lambda near: (-near.score, near.entry.created_ms))",
        (f"{_MAP}::test_equal_scores_keep_the_entry_added_first_whatever_its_area_or_its_time",),
        "equal scores keep the entry added first in front, whatever its time says",
    ),
    Mutant(
        "job-sentence-ends-before-a-small-letter",
        "map",
        "capabilities.py",
        "    if text[mark.end() : mark.end() + 1].islower():\n        return False\n",
        "",
        (f"{_MAP}::test_the_job_sentence_runs_on_past_an_abbreviation",),
        "a stop before a word that starts with a small letter ends no sentence",
    ),
    Mutant(
        "job-sentence-ends-after-one-letter",
        "map",
        "capabilities.py",
        '    if "." in letters or len(letters) == 1:\n',
        '    if "." in letters:\n',
        (f"{_MAP}::test_the_job_sentence_runs_on_past_an_abbreviation",),
        "a stop after one letter (an initial, z. B.) ends no sentence before a name or a noun",
    ),
    Mutant(
        "job-sentence-ends-in-a-dotted-word",
        "map",
        "capabilities.py",
        '    if "." in letters or len(letters) == 1:\n',
        "    if len(letters) == 1:\n",
        (f"{_MAP}::test_the_job_sentence_runs_on_past_an_abbreviation",),
        "a stop that closes letters with stops between them ends no sentence before a name",
    ),
    Mutant(
        "job-sentence-ends-after-bzw",
        "map",
        "capabilities.py",
        "    return lower in _NEEDS_A_WORD and not letters.isupper()\n",
        "    return False\n",
        (f"{_MAP}::test_the_job_sentence_runs_on_past_an_abbreviation",),
        "a stop after a word that always needs one after it ends no sentence",
    ),
    Mutant(
        "job-sentence-runs-on-past-a-word",
        "map",
        "capabilities.py",
        "    if word is None:  # a number, a bracket or a quote before the stop\n"
        "        return not _counts(text, mark, start)\n",
        "    if word is None:\n        return False\n",
        (f"{_MAP}::test_the_job_sentence_runs_on_past_an_abbreviation",),
        "a stop after a number or a quote ends a sentence",
    ),
    Mutant(
        "gone-evidence-past-a-full-cap",
        "map",
        "capabilities.py",
        "    return [*there, *gone[: max(0, EVIDENCE_LIMIT - len(there))]]",
        "    return [*there, *gone[: EVIDENCE_LIMIT - len(there)]]",
        (f"{_MAP}::test_past_the_cap_what_is_there_stays_and_nothing_that_is_gone",),
        "with more items there than the cap holds, an entry keeps nothing that is gone",
    ),
    Mutant(
        "ruby-desc-anywhere",
        "map",
        "reachable.py",
        'r"^\\s*desc\\s+[\\"\'](?P<what>[\\w:-]+)"',
        'r"desc\\s+[\\"\'](?P<what>[\\w:-]+)"',
        (f"{_REACH}::test_a_ruby_command_is_a_desc_that_opens_its_line",),
        "a Ruby command is a desc at the start of its line",
    ),
    # ---- round 6 of #2357: ranks and months, stale entries, the window, git's errors
    Mutant(
        "job-sentence-ends-after-a-rank",
        "map",
        "capabilities.py",
        "        return not _counts(text, mark, start)\n",
        "        return True\n",
        (
            f"{_MAP}::test_the_job_sentence_runs_on_past_an_abbreviation",
            f"{_MAP}::test_a_job_with_a_date_in_it_finds_its_entry",
        ),
        "a stop after a number that counts the word after it ends no sentence",
    ),
    Mutant(
        "rank-after-any-word",
        "map",
        "capabilities.py",
        "    if rank is None or rank.group(1).lower() not in _RANK_WORDS:\n",
        "    if rank is None:\n",
        (
            f"{_MAP}::test_the_job_sentence_runs_on_past_an_abbreviation",
            f"{_MAP}::test_a_first_sentence_that_ends_in_a_number_keeps_the_next_one_out",
        ),
        "a number ranks the word after it only after a German word that comes before a rank",
    ),
    Mutant(
        "rank-after-a-word-that-names-nothing",
        "map",
        "capabilities.py",
        "    if rank is None or rank.group(1).lower() not in _RANK_WORDS:\n",
        "    if rank is None or _words(rank.group(1)):\n",
        (
            f"{_MAP}::test_the_job_sentence_runs_on_past_an_abbreviation",
            f"{_MAP}::test_a_first_sentence_that_ends_in_a_number_keeps_the_next_one_out",
        ),
        "a number after an English function word (to 50., at 3.) ends its sentence",
    ),
    Mutant(
        "rank-before-any-word",
        "map",
        "capabilities.py",
        "    return bool(_words(after))\n",
        "    return True\n",
        (f"{_MAP}::test_the_job_sentence_runs_on_past_an_abbreviation",),
        "a number ranks the word after it only when that word can name a job",
    ),
    Mutant(
        "rank-of-three-digits-at-most",
        "map",
        "capabilities.py",
        '_RANK = re.compile(r"(?<!\\w)([^\\W\\d_]+)\\s+\\d+$")',
        '_RANK = re.compile(r"(?<!\\w)([^\\W\\d_]+)\\s+\\d{1,3}$")',
        (f"{_MAP}::test_the_job_sentence_runs_on_past_an_abbreviation",),
        "a rank of four digits after a rank word ranks the word after it",
    ),
    Mutant(
        "rank-of-two-digits-at-most",
        "map",
        "capabilities.py",
        '_RANK = re.compile(r"(?<!\\w)([^\\W\\d_]+)\\s+\\d+$")',
        '_RANK = re.compile(r"(?<!\\w)([^\\W\\d_]+)\\s+\\d{1,2}$")',
        (f"{_MAP}::test_the_job_sentence_runs_on_past_an_abbreviation",),
        "a rank of three digits after a rank word ranks the word after it",
    ),
    Mutant(
        "rank-number-joined-to-its-word",
        "map",
        "capabilities.py",
        '_RANK = re.compile(r"(?<!\\w)([^\\W\\d_]+)\\s+\\d+$")',
        '_RANK = re.compile(r"(?<!\\w)([^\\W\\d_]+)\\s*\\d+$")',
        (f"{_MAP}::test_the_job_sentence_runs_on_past_an_abbreviation",),
        "the number of a rank is a word of its own (AM4 ranks nothing)",
    ),
    Mutant(
        "day-before-a-month-ends",
        "map",
        "capabilities.py",
        "    if after.lower() in _MONTHS and _DAY_END.search(text, since, stop):\n"
        "        return True\n",
        "",
        (
            f"{_MAP}::test_the_job_sentence_runs_on_past_an_abbreviation",
            f"{_MAP}::test_a_job_with_a_date_in_it_finds_its_entry",
        ),
        "a day before a month ends no sentence, whatever comes before the day",
    ),
    Mutant(
        "day-before-any-word",
        "map",
        "capabilities.py",
        "    if after.lower() in _MONTHS and _DAY_END.search(",
        "    if _DAY_END.search(",
        (
            f"{_MAP}::test_the_job_sentence_runs_on_past_an_abbreviation",
            f"{_MAP}::test_a_first_sentence_that_ends_in_a_number_keeps_the_next_one_out",
        ),
        "a number up to 31 dates only a month after it (at 3. Send ends its sentence)",
    ),
    Mutant(
        "day-of-any-number",
        "map",
        "capabilities.py",
        '_DAY = r"(?<![\\w.,])(?:0?[1-9]|[12]\\d|3[01])"',
        '_DAY = r"(?<![\\w.,])\\d{1,2}"',
        (f"{_MAP}::test_the_job_sentence_runs_on_past_an_abbreviation",),
        "a day of a month is a number from 1 to 31",
    ),
    Mutant(
        "rank-word-in-the-sentence-before",
        "map",
        "capabilities.py",
        "    since = max(start, stop - _WORD_WINDOW)\n",
        "    since = max(0, stop - _WORD_WINDOW)\n",
        (f"{_MAP}::test_the_job_sentence_runs_on_past_an_abbreviation",),
        "a number with no word before it in its sentence numbers a list",
    ),
    Mutant(
        "job-sentence-ends-after-a-month",
        "map",
        "capabilities.py",
        "    if letters.lower() in _MONTH_SHORT:\n"
        "        return not _dates(text, mark, start, stop - len(letters))\n",
        "",
        (
            f"{_MAP}::test_the_job_sentence_runs_on_past_an_abbreviation",
            f"{_MAP}::test_a_job_with_a_date_in_it_finds_its_entry",
        ),
        "a stop after the short form of a month beside a number ends no sentence",
    ),
    Mutant(
        "month-without-a-number",
        "map",
        "capabilities.py",
        "    if text[mark.end() : mark.end() + 1].isdigit():\n        return True\n"
        "    since = max(start, month - _WORD_WINDOW)\n"
        "    return _DAY_AND_STOP.search(text, since, month) is not None\n",
        "    return True\n",
        (
            f"{_MAP}::test_the_job_sentence_runs_on_past_an_abbreviation",
            f"{_MAP}::test_a_first_sentence_that_ends_in_a_number_keeps_the_next_one_out",
        ),
        "a month's short form with no number beside it (a name, Jan.) ends its sentence",
    ),
    Mutant(
        "month-before-a-number-only",
        "map",
        "capabilities.py",
        "    return _DAY_AND_STOP.search(text, since, month) is not None\n",
        "    return False\n",
        (
            f"{_MAP}::test_the_job_sentence_runs_on_past_an_abbreviation",
            f"{_MAP}::test_a_job_with_a_date_in_it_finds_its_entry",
        ),
        "a month's short form after a day and its stop ends no sentence (15. Dez. Belege)",
    ),
    Mutant(
        "month-after-a-day-only",
        "map",
        "capabilities.py",
        "    if text[mark.end() : mark.end() + 1].isdigit():\n        return True\n",
        "",
        (f"{_MAP}::test_the_job_sentence_runs_on_past_an_abbreviation",),
        "a month's short form before a number ends no sentence (Jan. 1)",
    ),
    Mutant(
        "word-window-short",
        "map",
        "capabilities.py",
        "_WORD_WINDOW: Final[int] = 12",
        "_WORD_WINDOW: Final[int] = 5",
        (f"{_MAP}::test_the_job_sentence_runs_on_past_an_abbreviation",),
        "a stop after any listed abbreviation, the longest included, ends no sentence",
    ),
    Mutant(
        "word-window-of-nine",
        "map",
        "capabilities.py",
        "_WORD_WINDOW: Final[int] = 12",
        "_WORD_WINDOW: Final[int] = 9",
        (f"{_MAP}::test_the_job_sentence_runs_on_past_an_abbreviation",),
        "a rank word of five letters with a number of four digits is read whole",
    ),
    # ---- round 7 of #2357: what kind of word a stop closes, what follows it, its cost
    Mutant(
        "title-ends-a-sentence",
        "map",
        "capabilities.py",
        "        return letters[0].isupper() and not letters.isupper()\n",
        "        return False\n",
        (
            f"{_MAP}::test_a_stop_is_read_by_the_word_before_it_and_what_follows",
            f"{_MAP}::test_a_job_with_a_title_a_unit_or_an_acronym_in_it_finds_its_entry",
        ),
        "a stop after a title before a name never ends a sentence (Let Prof. Smith export)",
    ),
    Mutant(
        "title-in-any-case",
        "map",
        "capabilities.py",
        "        return letters[0].isupper() and not letters.isupper()\n",
        "        return True\n",
        (
            f"{_MAP}::test_a_stop_is_read_by_the_word_before_it_and_what_follows",
            f"{_MAP}::test_a_job_with_a_title_a_unit_or_an_acronym_in_it_finds_its_entry",
        ),
        "a title only as titles are written: 500 ms. and MS. end a sentence",
    ),
    Mutant(
        "abbreviation-in-capitals",
        "map",
        "capabilities.py",
        "    return lower in _NEEDS_A_WORD and not letters.isupper()\n",
        "    return lower in _NEEDS_A_WORD\n",
        (
            f"{_MAP}::test_a_stop_is_read_by_the_word_before_it_and_what_follows",
            f"{_MAP}::test_a_job_with_a_title_a_unit_or_an_acronym_in_it_finds_its_entry",
        ),
        "an abbreviation in capitals is an acronym: root CA. ends a sentence",
    ),
    Mutant(
        "unit-after-a-number-runs-on",
        "map",
        "capabilities.py",
        "    return not _AFTER_A_NUMBER.search(before) and not _starts(text, mark.end())\n",
        "    return not _starts(text, mark.end())\n",
        (f"{_MAP}::test_a_stop_is_read_by_the_word_before_it_and_what_follows",),
        "letters with stops after a number are its unit or its time and end (at 3 a.m. Export)",
    ),
    Mutant(
        "initial-before-a-starter-runs-on",
        "map",
        "capabilities.py",
        "    return not _AFTER_A_NUMBER.search(before) and not _starts(text, mark.end())\n",
        "    return not _AFTER_A_NUMBER.search(before)\n",
        (f"{_MAP}::test_a_stop_is_read_by_the_word_before_it_and_what_follows",),
        "one letter before a function word with a capital ends its sentence (Plan B. Then)",
    ),
    Mutant(
        "starter-in-capitals",
        "map",
        "capabilities.py",
        "    if word is None or not word.group().istitle():\n",
        "    if word is None or not word.group()[0].isupper():\n",
        (f"{_MAP}::test_a_stop_is_read_by_the_word_before_it_and_what_follows",),
        "a sentence starts with a function word written with a capital, not in capitals (AM)",
    ),
    Mutant(
        "starter-joined-to-more",
        "map",
        "capabilities.py",
        "    if word.group().lower() not in _STARTERS or _JOINED.match(text, word.end(),"
        " word.end() + 1):\n",
        "    if word.group().lower() not in _STARTERS:\n",
        (f"{_MAP}::test_a_stop_is_read_by_the_word_before_it_and_what_follows",),
        "a word joined to more by a hyphen or a digit is not a function word (In-App)",
    ),
    Mutant(
        "address-starts-a-sentence",
        "map",
        "capabilities.py",
        '_STARTERS: Final[frozenset[str]] = (_FUNCTION_WORDS - {"sie", "ihr", "ihre"}) | ',
        "_STARTERS: Final[frozenset[str]] = _FUNCTION_WORDS | ",
        (f"{_MAP}::test_a_stop_is_read_by_the_word_before_it_and_what_follows",),
        "the German forms of address are written with a capital anywhere and start nothing",
    ),
    Mutant(
        "two-letter-starters-missing",
        "map",
        "capabilities.py",
        '    "a an as at be by do he if in is it my no of on or so to up we".split()\n',
        "    [].copy()\n",
        (
            f"{_MAP}::test_a_stop_is_read_by_the_word_before_it_and_what_follows",
            f"{_MAP}::test_every_function_word_with_a_capital_starts_a_sentence",
        ),
        "a function word of two letters starts a sentence (Use option A. It exports)",
    ),
    Mutant(
        "bang-read-as-a-stop",
        "map",
        "capabilities.py",
        '    if found[0] != ".":\n        return True\n',
        "",
        (f"{_MAP}::test_a_stop_is_read_by_the_word_before_it_and_what_follows",),
        "an exclamation or a question mark ends a sentence after one letter too",
    ),
    Mutant(
        "number-before-no-word-runs-on",
        "map",
        "capabilities.py",
        "    if following is None:\n        return False\n",
        "    if following is None:\n        return True\n",
        (f"{_MAP}::test_a_stop_is_read_by_the_word_before_it_and_what_follows",),
        "a number before a bracket or a quote ends its sentence",
    ),
    Mutant(
        "day-without-look-behind",
        "map",
        "capabilities.py",
        '_DAY = r"(?<![\\w.,])(?:0?[1-9]|[12]\\d|3[01])"',
        '_DAY = r"(?:0?[1-9]|[12]\\d|3[01])"',
        (f"{_MAP}::test_a_stop_is_read_by_the_word_before_it_and_what_follows",),
        "a day is a number of its own: not the end of 2027, 45 or v2",
    ),
    Mutant(
        "last-word-after-a-stop",
        "map",
        "capabilities.py",
        '_LAST_WORD = re.compile(r"(?:^|[^\\w.])((?:[^\\W\\d_]\\.)*[^\\W\\d_]+)$")',
        '_LAST_WORD = re.compile(r"(?:^|\\W)((?:[^\\W\\d_]\\.)*[^\\W\\d_]+)$")',
        (f"{_MAP}::test_a_stop_is_read_by_the_word_before_it_and_what_follows",),
        "the word before a stop has no stop just before it: main.c. ends a sentence",
    ),
    Mutant(
        "last-word-of-dotted-words",
        "map",
        "capabilities.py",
        '_LAST_WORD = re.compile(r"(?:^|[^\\w.])((?:[^\\W\\d_]\\.)*[^\\W\\d_]+)$")',
        '_LAST_WORD = re.compile(r"(?:^|[^\\w.])((?:[^\\W\\d_]+\\.)*[^\\W\\d_]+)$")',
        (f"{_MAP}::test_a_stop_is_read_by_the_word_before_it_and_what_follows",),
        "only single letters have stops between them: notes.md. ends a sentence",
    ),
    Mutant(
        "word-window-of-eleven",
        "map",
        "capabilities.py",
        "_WORD_WINDOW: Final[int] = 12",
        "_WORD_WINDOW: Final[int] = 11",
        (f"{_MAP}::test_a_stop_is_read_by_the_word_before_it_and_what_follows",),
        "a rank word of five letters with a number of six digits is read whole",
    ),
    Mutant(
        "word-window-unbounded",
        "map",
        "capabilities.py",
        "    window = text[max(0, stop - _WORD_WINDOW) : stop]\n",
        "    window = text[:stop]\n",
        (f"{_MAP}::test_a_stop_costs_the_same_however_long_the_sentence_before_it",),
        "a stop costs the same however long the text before it",
    ),
    Mutant(
        "rank-window-unbounded",
        "map",
        "capabilities.py",
        "    since = max(start, stop - _WORD_WINDOW)\n",
        "    since = start\n",
        (f"{_MAP}::test_a_stop_costs_the_same_however_long_the_sentence_before_it",),
        "a stop after a number costs the same however long its sentence",
    ),
    Mutant(
        "date-window-unbounded",
        "map",
        "capabilities.py",
        "    since = max(start, month - _WORD_WINDOW)\n",
        "    since = start\n",
        (f"{_MAP}::test_a_stop_costs_the_same_however_long_the_sentence_before_it",),
        "a stop after a month's short form costs the same however long its sentence",
    ),
    # ---- round 8 of #2357: every list entry and every condition of a stop decides a reading
    Mutant(
        "stop-inside-quotes-runs-on",
        "map",
        "capabilities.py",
        '_SENTENCE_END = re.compile(r"[.!?][)\\]\\"\'’”“»«]*\\s+|',
        '_SENTENCE_END = re.compile(r"[.!?]\\s+|',
        (_PART,),
        "a stop before the quotes and brackets it closes and a space ends its sentence",
    ),
    Mutant(
        "bang-ends-before-a-small-letter",
        "map",
        "capabilities.py",
        "    if text[mark.end() : mark.end() + 1].islower():\n        return False\n"
        '    if found[0] != ".":\n        return True\n',
        '    if found[0] != ".":\n        return True\n'
        "    if text[mark.end() : mark.end() + 1].islower():\n        return False\n",
        (_PART,),
        "an exclamation or a question mark before a small letter goes on (a Yahoo! account)",
    ),
    Mutant(
        "cjk-mark-reads-the-next-letter",
        "map",
        "capabilities.py",
        '    if found[0] not in ".!?" or "\\n" in found:\n',
        '    if "\\n" in found:\n',
        (_PART,),
        "the marks of Chinese and Japanese always end a sentence",
    ),
    Mutant(
        "title-list-loses-one",
        "map",
        "capabilities.py",
        '    "dr dra fr hr hrn mr mrs ms mx prof profa sr sra srta st".split()\n',
        '    "dr dra fr hr hrn mr ms mx prof profa sr sra srta st".split()\n',
        (f"{_MAP}::test_every_title_runs_on_only_as_a_title_is_written",),
        "a stop after any listed title ends no sentence (Ask Mrs. Smith)",
    ),
    Mutant(
        "abbreviation-list-loses-one",
        "map",
        "capabilities.py",
        '    "approx cf e.g esp i.e incl vs".split()\n',
        '    "approx cf e.g esp i.e incl".split()\n',
        (f"{_MAP}::test_every_abbreviation_that_needs_a_word_runs_on_but_in_capitals",),
        "a stop after any listed abbreviation ends no sentence (notes vs. Boards)",
    ),
    Mutant(
        "dotted-abbreviation-read-as-an-initial",
        "map",
        "capabilities.py",
        '    + "bspw bzw ca d.h evtl ggf inkl nr sog vgl z.b zzgl".split()',
        '    + "bspw bzw ca d.h evtl ggf inkl nr sog vgl zzgl".split()',
        (f"{_MAP}::test_every_abbreviation_that_needs_a_word_runs_on_but_in_capitals",),
        "a listed abbreviation with stops in it goes on before a function word (z.B. Die)",
    ),
    Mutant(
        "german-short-starters-missing",
        "map",
        "capabilities.py",
        '    + "am da du er es im ob um wo zu".split()  # i18n-allow: input vocabulary\n',
        "",
        (f"{_MAP}::test_every_function_word_with_a_capital_starts_a_sentence",),
        "a German function word of two letters starts a sentence (Plan B. Es exportiert)",
    ),
    Mutant(
        "one-letter-starter-missing",
        "map",
        "capabilities.py",
        '    + "a al de e el en la lo me mi o se si su tu u un y ya".split()',
        '    + "a al de e el en la lo me mi o se si su tu u un ya".split()',
        (_PART, f"{_MAP}::test_every_function_word_with_a_capital_starts_a_sentence"),
        "a function word of one letter starts a sentence (plan B. Y luego)",  # i18n-allow
    ),
    Mutant(
        "sie-starts-a-sentence",
        "map",
        "capabilities.py",
        '(_FUNCTION_WORDS - {"sie", "ihr", "ihre"})',
        '(_FUNCTION_WORDS - {"ihr", "ihre"})',
        (f"{_MAP}::test_a_word_written_with_a_capital_anywhere_starts_no_sentence",),
        "the German forms of address start nothing (z. B. Sie die Notizen)",  # i18n-allow
    ),
    Mutant(
        "initial-read-as-a-starter",
        "map",
        "capabilities.py",
        '    return len(word.group()) > 1 or not text.startswith(".", word.end())\n',
        "    return True\n",
        (_PART, f"{_MAP}::test_every_function_word_with_a_capital_starts_a_sentence"),
        "one letter with a stop after it is an initial and starts nothing (J. A. Smith)",
    ),
    Mutant(
        "short-starter-before-a-stop-starts-nothing",
        "map",
        "capabilities.py",
        '    return len(word.group()) > 1 or not text.startswith(".", word.end())\n',
        '    return not text.startswith(".", word.end())\n',
        (_PART,),
        "a function word of two letters before a stop starts a sentence (option A. No.)",
    ),
    Mutant(
        "digit-joins-nothing",
        "map",
        "capabilities.py",
        '_JOINED = re.compile(r"[\\d_-]")',
        '_JOINED = re.compile(r"[_-]")',
        (_PART,),
        "a word joined to more by a digit is not a function word (plan B. In2Go)",
    ),
    Mutant(
        "unit-number-anywhere-before",
        "map",
        "capabilities.py",
        '_AFTER_A_NUMBER = re.compile(r"\\d\\s+$")',
        '_AFTER_A_NUMBER = re.compile(r"\\d")',
        (_PART,),
        "letters are the unit of a number only just after it (Pay 50 to J. Smith)",
    ),
    Mutant(
        "unit-after-one-space-only",
        "map",
        "capabilities.py",
        '_AFTER_A_NUMBER = re.compile(r"\\d\\s+$")',
        '_AFTER_A_NUMBER = re.compile(r"\\d\\s$")',
        (_PART,),
        "letters are the unit of a number with a space or more between them (3  a.m.)",
    ),
    Mutant(
        "rank-word-in-small-letters-only",
        "map",
        "capabilities.py",
        "    if rank is None or rank.group(1).lower() not in _RANK_WORDS:\n",
        "    if rank is None or rank.group(1) not in _RANK_WORDS:\n",
        (
            _PART,
            f"{_MAP}::test_every_rank_word_ranks_the_word_after_its_number_in_any_case",
        ),
        "a rank word ranks with a capital too (Am 3. Tag)",
    ),
    Mutant(
        "rank-word-inside-a-word",
        "map",
        "capabilities.py",
        '_RANK = re.compile(r"(?<!\\w)([^\\W\\d_]+)\\s+\\d+$")',
        '_RANK = re.compile(r"([^\\W\\d_]+)\\s+\\d+$")',
        (_PART,),
        "a rank word is a word of its own, not the end of one the window cuts (Team)",
    ),
    Mutant(
        "starter-window-short",
        "map",
        "capabilities.py",
        "    word = _NEXT_WORD.match(text, at, at + _WORD_WINDOW)\n",
        "    word = _NEXT_WORD.match(text, at, at + 4)\n",
        (_PART, f"{_MAP}::test_every_function_word_with_a_capital_starts_a_sentence"),
        "the word after a stop is read whole, the longest function word too (There)",
    ),
    Mutant(
        "function-word-list-loses-one",
        "map",
        "capabilities.py",
        ' between both but can could did does doing down during each every few for from"\n'
        '        " further get',
        ' between both but can could did does doing down during each every few for from"\n'
        '        " get',
        (_PART, f"{_MAP}::test_every_function_word_with_a_capital_starts_a_sentence"),
        "every function word with a capital starts a sentence (plan B. Further)",
    ),
    Mutant(
        "month-list-loses-one",
        "map",
        "capabilities.py",
        '"januar jänner februar',  # i18n-allow: input vocabulary
        '"januar februar',  # i18n-allow: input vocabulary
        (f"{_MAP}::test_every_german_month_is_dated_by_the_day_before_it",),
        "a day dates every German month after it (seit 1. Jänner)",  # i18n-allow
    ),
    Mutant(
        "short-month-list-loses-one",
        "map",
        "capabilities.py",
        '    "jan feb mar apr jun jul aug sep sept oct nov dec".split()\n',
        '    "jan feb mar apr jun jul aug sep oct nov dec".split()\n',
        (f"{_MAP}::test_every_short_month_runs_on_only_beside_a_number",),
        "the short form of any listed month ends no sentence beside a number (Sept. 1)",
    ),
    Mutant(
        "rank-word-list-loses-one",
        "map",
        "capabilities.py",
        '"der die das den dem des am im vom zum zur beim ins"',  # i18n-allow: input vocabulary
        '"der die das den dem des am im vom zum zur ins"',  # i18n-allow: input vocabulary
        (f"{_MAP}::test_every_rank_word_ranks_the_word_after_its_number_in_any_case",),
        "a number after any listed rank word ranks the word after it (beim 1. Mal)",
    ),
    Mutant(
        "month-dated-from-further-back",
        "map",
        "capabilities.py",
        '_DAY_AND_STOP = re.compile(_DAY + r"\\.\\s+$")',
        '_DAY_AND_STOP = re.compile(_DAY + r"\\.\\s+")',
        (_PART,),
        "a month's short form is dated by a day and its stop just before it (mit Jan.)",
    ),
    Mutant(
        "readme-order-by-path",
        "map",
        "reachable.py",
        '    return path.count("/"), bool(named and named.group(1)), path\n',
        "    return 0, bool(named and named.group(1)), path\n",
        (f"{_REACH}::test_a_command_several_readmes_show_is_offered_from_the_shallowest_source",),
        "a command is offered from the shallowest README, never by a folder's name",
    ),
    Mutant(
        "readme-order-language-first",
        "map",
        "reachable.py",
        '    return path.count("/"), bool(named and named.group(1)), path\n',
        '    return bool(named and named.group(1)), path.count("/"), path\n',
        (f"{_REACH}::test_a_command_several_readmes_show_is_offered_from_the_shallowest_source",),
        "the shallowest README first, a translation at the root too",
    ),
    Mutant(
        "shortlist-merges-manifests",
        "map",
        "reachable.py",
        '        if surface.kind == "command" and _README.match('
        'surface.path.rsplit("/", 1)[-1]):\n',
        '        if surface.kind == "command":\n',
        (f"{_REACH}::test_only_readmes_share_a_command_and_only_a_command_is_shared",),
        "a manifest's script is its own file's, however many declare it",
    ),
    Mutant(
        "shortlist-merges-headings",
        "map",
        "reachable.py",
        '        if surface.kind == "command" and _README.match('
        'surface.path.rsplit("/", 1)[-1]):\n',
        '        if _README.match(surface.path.rsplit("/", 1)[-1]):\n',
        (f"{_REACH}::test_only_readmes_share_a_command_and_only_a_command_is_shared",),
        "a heading a translation repeats stays its own file's",
    ),
    Mutant(
        "binary-probe-whole-file",
        "map",
        "reachable.py",
        '            if "\\0" not in result.out[:_BINARY_PROBE]:',
        '            if "\\0" not in result.out:',
        (f"{_REACH}::test_a_readme_is_binary_as_git_grep_tells_one",),
        "a README is binary as git grep -I tells one: a NUL in its first 8,000 bytes",
    ),
    Mutant(
        "readme-command-at-the-first-readme-only",
        "map",
        "reachable.py",
        "    for path in sorted(texts, key=_readme_order):\n        shown: set[str] = set()\n",
        "    shown: set[str] = set()\n    for path in sorted(texts, key=_readme_order):\n",
        (
            f"{_MAP}::test_a_command_its_readme_still_shows_stays_while_a_translation_shows_it_too",
            f"{_REACH}::test_readme_commands_come_from_shell_blocks_and_prompts",
        ),
        "a file that changed is read again on its own: what other files declare changes nothing",
    ),
    Mutant(
        "translation-offered-again",
        "map",
        "reachable.py",
        "            if surface.text in shown:\n                continue\n",
        "",
        (f"{_REACH}::test_readme_commands_come_from_shell_blocks_and_prompts",),
        "a command several READMEs show is put to a model once",
    ),
    Mutant(
        "translation-first",
        "map",
        "reachable.py",
        '    return path.count("/"), bool(named and named.group(1)), path\n',
        '    return path.count("/"), False, path\n',
        (
            f"{_REACH}::test_readme_commands_come_from_shell_blocks_and_prompts",
            f"{_MAP}::test_a_command_its_readme_still_shows_stays_while_a_translation_shows_it_too",
        ),
        "a command is put to a model from the README a translation is made from",
    ),
    Mutant(
        "submodule-is-a-file",
        "map",
        "reachable.py",
        '        return oid if kind == "blob" else ""\n',
        "        return oid\n",
        (
            f"{_MAP}::test_a_submodule_is_no_evidence",
            f"{_MAP}::test_a_file_a_submodule_took_the_place_of_is_gone",
        ),
        "every evidence path must be a file of the revision; a submodule is not",
    ),
    Mutant(
        "nearest-current-only",
        "map",
        "capabilities.py",
        "        entries = self.entries(project, by_area=False)\n",
        '        entries = self.entries(project, states=("current",), by_area=False)\n',
        (f"{_MAP}::test_nearest_returns_a_stale_entry_and_says_it_is_stale",),
        "nearest returns current and stale entries, each with its state",
    ),
    Mutant(
        "unread-blob-read-as-no-text",
        "map",
        "reachable.py",
        '                raise Unreadable(f"git cat-file {path} at {self.rev[:12]}:'
        ' {result.tail(300)}")\n',
        "                continue\n",
        (
            f"{_REACH}::test_a_git_failure_is_never_read_as_nothing_found",
            f"{_REACH}::test_a_damaged_readme_is_unreadable_never_a_readme_without_commands",
        ),
        "a README or manifest git sized and then could not read is never read as empty",
    ),
    Mutant(
        "grep-error-first-line-only",
        "map",
        "reachable.py",
        '_GIT_ERROR = re.compile(r"^(error|fatal):", re.MULTILINE)',
        '_GIT_ERROR = re.compile(r"^(error|fatal):")',
        (f"{_REACH}::test_a_file_git_cannot_read_is_unreadable_only_when_a_collector_needs_it",),
        "an error line anywhere on git grep's standard error means a file it could not read",
    ),
    Mutant(
        "ruby-route-anywhere",
        "map",
        "reachable.py",
        'rf"^\\s*(?P<verb>{_VERBS}|resources|resource)',
        'rf"(?P<verb>{_VERBS}|resources|resource)',
        (f"{_REACH}::test_a_ruby_route_is_a_verb_that_opens_its_line",),
        "a Ruby route is a verb at the start of its line",
    ),
    # ---- #2394 round 3: closing marks, the rank pattern, the words left out, the caps
    Mutant(
        "stop-closes-one-mark-only",
        "map",
        "capabilities.py",
        '_SENTENCE_END = re.compile(r"[.!?][)\\]\\"\'’”“»«]*\\s+|',
        '_SENTENCE_END = re.compile(r"[.!?][)\\]\\"\'’”“»«]?\\s+|',
        (_PART,),
        "a stop closes every quote and bracket after it, two of them too",
    ),
    Mutant(
        "rank-number-one-space-only",
        "map",
        "capabilities.py",
        '_RANK = re.compile(r"(?<!\\w)([^\\W\\d_]+)\\s+\\d+$")',
        '_RANK = re.compile(r"(?<!\\w)([^\\W\\d_]+)\\s\\d+$")',
        (_PART,),
        "a rank word and its number may have a space or more between them",
    ),
    Mutant(
        "rank-number-anywhere",
        "map",
        "capabilities.py",
        '_RANK = re.compile(r"(?<!\\w)([^\\W\\d_]+)\\s+\\d+$")',
        '_RANK = re.compile(r"(?<!\\w)([^\\W\\d_]+)\\s+\\d+")',
        (_PART,),
        "a rank's number stands just before the stop (am 1 Tag 50%. ends)",
    ),
    Mutant(
        "month-may-listed",
        "map",
        "capabilities.py",
        '    "jan feb mar apr jun jul aug sep sept oct nov dec".split()\n',
        '    "jan feb mar apr jun jul aug sep sept oct nov dec may".split()\n',
        (f"{_MAP}::test_a_word_its_list_leaves_out_ends_its_sentence",),
        "may is a word a sentence ends with, no short month",
    ),
    Mutant(
        "month-set-listed",
        "map",
        "capabilities.py",
        '    + "mär mrz okt dez ene abr dic fev".split()  # i18n-allow: input vocabulary\n',
        '    + "mär mrz okt dez ene abr dic fev set".split()  # i18n-allow: input vocabulary\n',
        (f"{_MAP}::test_a_word_its_list_leaves_out_ends_its_sentence",),
        "set is a word a sentence ends with, no short month",
    ),
    Mutant(
        "month-out-listed",
        "map",
        "capabilities.py",
        '    + "mär mrz okt dez ene abr dic fev".split()  # i18n-allow: input vocabulary\n',
        '    + "mär mrz okt dez ene abr dic fev out".split()  # i18n-allow: input vocabulary\n',
        (f"{_MAP}::test_a_word_its_list_leaves_out_ends_its_sentence",),
        "out is a word a sentence ends with, no short month",
    ),
    Mutant(
        "month-ago-listed",
        "map",
        "capabilities.py",
        '    + "mär mrz okt dez ene abr dic fev".split()  # i18n-allow: input vocabulary\n',
        '    + "mär mrz okt dez ene abr dic fev ago".split()  # i18n-allow: input vocabulary\n',
        (f"{_MAP}::test_a_word_its_list_leaves_out_ends_its_sentence",),
        "ago is a word a sentence ends with, no short month",
    ),
    Mutant(
        "month-mai-listed",
        "map",
        "capabilities.py",
        '    + "mär mrz okt dez ene abr dic fev".split()  # i18n-allow: input vocabulary\n',
        '    + "mär mrz okt dez ene abr dic fev mai".split()  # i18n-allow: input vocabulary\n',
        (f"{_MAP}::test_a_word_its_list_leaves_out_ends_its_sentence",),
        "Mai is a month German writes after a day only",
    ),
    Mutant(
        "etc-needs-a-word",
        "map",
        "capabilities.py",
        '    "approx cf e.g esp i.e incl vs".split()\n',
        '    "approx cf e.g esp i.e incl vs etc".split()\n',
        (f"{_MAP}::test_a_word_its_list_leaves_out_ends_its_sentence",),
        "etc. ends a sentence before a word that starts one",
    ),
    Mutant(
        "usw-needs-a-word",
        "map",
        "capabilities.py",
        '    + "bspw bzw ca d.h evtl ggf inkl nr sog vgl z.b zzgl".split()',
        '    + "bspw bzw ca d.h evtl ggf inkl nr sog vgl z.b zzgl usw".split()',
        (f"{_MAP}::test_a_word_its_list_leaves_out_ends_its_sentence",),
        "usw. ends a sentence before a word that starts one",
    ),
    Mutant(
        "readable-below-the-cap",
        "map",
        "reachable.py",
        "self._sized([path])[path] <= FILE_BYTES",
        "self._sized([path])[path] < FILE_BYTES",
        (f"{_REACH}::test_a_file_of_512_kib_is_read_and_one_of_a_byte_more_is_not",),
        "a file of 512 KiB is read",
    ),
    Mutant(
        "readable-past-the-cap",
        "map",
        "reachable.py",
        "self._sized([path])[path] <= FILE_BYTES",
        "self._sized([path])[path] <= FILE_BYTES + 1",
        (f"{_REACH}::test_a_file_of_512_kib_is_read_and_one_of_a_byte_more_is_not",),
        "a file larger than 512 KiB is not read",
    ),
    Mutant(
        "grepped-below-the-cap",
        "map",
        "reachable.py",
        "(path for path, size in sizes.items() if size <= FILE_BYTES)",
        "(path for path, size in sizes.items() if size < FILE_BYTES)",
        (f"{_REACH}::test_a_file_of_512_kib_is_read_and_one_of_a_byte_more_is_not",),
        "a file of 512 KiB is read",
    ),
    Mutant(
        "grepped-past-the-cap",
        "map",
        "reachable.py",
        "(path for path, size in sizes.items() if size <= FILE_BYTES)",
        "(path for path, size in sizes.items() if size <= FILE_BYTES + 1)",
        (f"{_REACH}::test_a_file_of_512_kib_is_read_and_one_of_a_byte_more_is_not",),
        "a file larger than 512 KiB is not read",
    ),
    Mutant(
        "read-whole-below-the-cap",
        "map",
        "reachable.py",
        "            if size > FILE_BYTES:\n",
        "            if size >= FILE_BYTES:\n",
        (f"{_REACH}::test_a_file_of_512_kib_is_read_and_one_of_a_byte_more_is_not",),
        "a README of 512 KiB is read whole",
    ),
    Mutant(
        "read-whole-past-the-cap",
        "map",
        "reachable.py",
        "            if size > FILE_BYTES:\n",
        "            if size > FILE_BYTES + 1:\n",
        (f"{_REACH}::test_a_file_of_512_kib_is_read_and_one_of_a_byte_more_is_not",),
        "a README larger than 512 KiB is not read",
    ),
    Mutant(
        "tree-lines-below-the-cap",
        "map",
        "reachable.py",
        "            if lines > TREE_LINES or held > TREE_BYTES:\n",
        "            if lines >= TREE_LINES or held > TREE_BYTES:\n",
        (f"{_REACH}::test_the_whole_tree_keeps_20000_lines_and_not_one_more",),
        "a read of the whole tree keeps 20,000 lines",
    ),
    Mutant(
        "tree-lines-past-the-cap",
        "map",
        "reachable.py",
        "            if lines > TREE_LINES or held > TREE_BYTES:\n",
        "            if lines > TREE_LINES + 1 or held > TREE_BYTES:\n",
        (f"{_REACH}::test_the_whole_tree_keeps_20000_lines_and_not_one_more",),
        "a read of the whole tree keeps at most 20,000 lines",
    ),
    Mutant(
        "file-lines-below-the-cap",
        "map",
        "reachable.py",
        "for path, n in counts.items() if n <= FILE_LINES)",
        "for path, n in counts.items() if n < FILE_LINES)",
        (f"{_REACH}::test_the_whole_tree_keeps_20000_lines_and_not_one_more",),
        "a file in which 4,000 lines match is read",
    ),
    Mutant(
        "file-lines-past-the-cap",
        "map",
        "reachable.py",
        "for path, n in counts.items() if n <= FILE_LINES)",
        "for path, n in counts.items() if n <= FILE_LINES + 1)",
        (f"{_REACH}::test_the_whole_tree_keeps_20000_lines_and_not_one_more",),
        "a file in which more than 4,000 lines match is not read",
    ),
    Mutant(
        "tree-bytes-below-the-cap",
        "map",
        "reachable.py",
        "            if lines > TREE_LINES or held > TREE_BYTES:\n",
        "            if lines > TREE_LINES or held >= TREE_BYTES:\n",
        (f"{_REACH}::test_the_whole_tree_keeps_16_mib_and_not_a_byte_more",),
        "a read of the whole tree keeps 16 MiB",
    ),
    Mutant(
        "tree-bytes-past-the-cap",
        "map",
        "reachable.py",
        "            if lines > TREE_LINES or held > TREE_BYTES:\n",
        "            if lines > TREE_LINES or held > TREE_BYTES + 1:\n",
        (f"{_REACH}::test_the_whole_tree_keeps_16_mib_and_not_a_byte_more",),
        "a read of the whole tree keeps at most 16 MiB",
    ),
    Mutant(
        "row-bytes-one-short",
        "map",
        "reachable.py",
        "counts[path] * (len(self.rev) + len(path) + _ROW_BYTES)",
        "counts[path] * (len(self.rev) + len(path) + _ROW_BYTES - 1)",
        (f"{_REACH}::test_the_whole_tree_keeps_16_mib_and_not_a_byte_more",),
        "what git prints before each line counts against the 16 MiB, to the byte",
    ),
    Mutant(
        "binary-probe-short",
        "map",
        "reachable.py",
        '            if "\\0" not in result.out[:_BINARY_PROBE]:',
        '            if "\\0" not in result.out[: _BINARY_PROBE - 1]:',
        (f"{_REACH}::test_a_readme_with_a_nul_in_its_first_8000_bytes_is_binary",),
        "a NUL in the first 8,000 bytes of a README makes it binary",
    ),
    Mutant(
        "binary-probe-long",
        "map",
        "reachable.py",
        '            if "\\0" not in result.out[:_BINARY_PROBE]:',
        '            if "\\0" not in result.out[: _BINARY_PROBE + 1]:',
        (f"{_REACH}::test_a_readme_with_a_nul_in_its_first_8000_bytes_is_binary",),
        "a NUL past the first 8,000 bytes of a README does not make it binary",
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
        "judgement-why-uncut",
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
        "wanted = [goal for goal in wanted if goal.kind not in unworthy]",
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
        "wanted = [goal for goal in wanted if goal.kind not in unworthy]",
        'wanted = [goal for goal in wanted if goal.kind not in unworthy or goal.kind == "level"]',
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
        'if "level" in unworthy:',
        "if unworthy:",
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
        "after_ms=since_ms)",
        "after_ms=None)",
        (f"{_WORTH}::test_a_pass_reads_what_finished_in_the_period_never_the_whole_history",),
        "Folio's pass reads only what finished in the period, never the whole history",
    ),
    Mutant(
        "worth-runs-read-without-index",
        "worth",
        "store.py",
        '"CREATE INDEX IF NOT EXISTS runs_project ON runs(project, state, updated_ms, id)"',
        '"SELECT 1"',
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
        "after_ms=since_ms)",
        "after_ms=since_ms + 86_400_000)",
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
        "unworthy = worth.resting(store, project, now)",
        'unworthy = worth.resting(store, "", now)',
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
    # ------------------------------------------------------------ charter
    Mutant(
        "redraft-restamps-every-line",
        "charter",
        "charter.py",
        _DRAFT_STORES,
        _DRAFT_STORES
        + "            for rows in merged.values():\n"
        + "                for row in rows:\n"
        + '                    row["at_ms"] = stamp\n',
        (
            f"{_CHARTER}::test_a_new_draft_keeps_the_time_of_the_persons_lines",
            f"{_CHARTER}::test_an_amendment_keeps_the_time_of_every_confirmed_line_it_keeps",
        ),
        "a later draft gives its own time only to the lines it adds",
    ),
    Mutant(
        "redraft-restamps-persons-lines",
        "charter",
        "charter.py",
        _DRAFT_STORES,
        _DRAFT_STORES
        + "            for rows in merged.values():\n"
        + "                for row in rows:\n"
        + '                    if row["by"] == "person":\n'
        + '                        row["at_ms"] = stamp\n',
        (
            f"{_CHARTER}::test_a_new_draft_keeps_the_time_of_the_persons_lines",
            f"{_CHARTER}::test_an_amendment_keeps_the_time_of_every_confirmed_line_it_keeps",
        ),
        "a line of the person's that a later draft keeps keeps its time",
    ),
    Mutant(
        "amendment-restamps-kept-lines",
        "charter",
        "charter.py",
        _DRAFT_STORES,
        _DRAFT_STORES
        + "            for rows in merged.values():\n"
        + "                for row in rows:\n"
        + '                    if row["by"] == "folio":\n'
        + '                        row["at_ms"] = stamp\n',
        (f"{_CHARTER}::test_an_amendment_keeps_the_time_of_every_confirmed_line_it_keeps",),
        "a confirmed line an amendment keeps keeps its time",
    ),
    Mutant(
        "edit-restamps-untouched-lines",
        "charter",
        "charter.py",
        'at = when if text != old["text"] else old["at_ms"]',
        "at = when",
        (f"{_CHARTER}::test_every_line_carries_the_time_it_got_its_words",),
        "an edit gives its time only to a line the person wrote or reworded",
    ),
    Mutant(
        "waiting-compares-line-times",
        "charter",
        "charter.py",
        '[(row["id"], row["text"]) for row in lines[s]]',
        '[(row["id"], row["text"], row["at_ms"]) for row in lines[s]]',
        (f"{_CHARTER}::test_a_line_reworded_back_to_its_confirmed_words_leaves_nothing_waiting",),
        "whether a change waits is decided by the words alone",
    ),
    Mutant(
        "edit-restamps-their-lines",
        "charter",
        "charter.py",
        'at = when if text != old["text"] else old["at_ms"]',
        'at = when if theirs else old["at_ms"]',
        (
            f"{_CHARTER}::test_a_later_edit_keeps_the_time_of_the_persons_lines_it_leaves_as_they_are",
        ),
        "an edit gives its time only to the lines the person wrote or reworded in it",
    ),
    Mutant(
        "edit-restamps-persons-kept-lines",
        "charter",
        "charter.py",
        'at = when if text != old["text"] else old["at_ms"]',
        'at = when if (text != old["text"] or old["by"] == "person") else old["at_ms"]',
        (
            f"{_CHARTER}::test_a_later_edit_keeps_the_time_of_the_persons_lines_it_leaves_as_they_are",
        ),
        "every line an edit sends back word for word keeps its time, the person's own included",
    ),
    Mutant(
        "edit-time-is-the-stamp",
        "charter",
        "charter.py",
        "when = charter.next_stamp",
        f"when = 1 + {_STAMPED}",
        (f"{_CHARTER}::test_a_charter_takes_its_times_from_the_clock",),
        "a line the person wrote or reworded carries the time the edit was made",
    ),
    Mutant(
        "confirm-time-is-the-stamp",
        "charter",
        "charter.py",
        "charter.confirmed_ms = charter.next_stamp",
        f"charter.confirmed_ms = 1 + {_STAMPED}",
        (f"{_CHARTER}::test_a_charter_takes_its_times_from_the_clock",),
        "the page says when the charter was confirmed",
    ),
    Mutant(
        "draft-stamp-may-repeat",
        "charter",
        "charter.py",
        "            stamp = charter.next_stamp\n",
        "            stamp = now_ms()\n",
        (f"{_CHARTER}::test_a_page_acts_only_on_what_it_read_also_when_the_clock_stands_still",),
        "every version gets a stamp of its own, later than the one before",
    ),
    Mutant(
        "edit-stamp-may-repeat",
        "charter",
        "charter.py",
        "when = charter.next_stamp",
        "when = now_ms()",
        (f"{_CHARTER}::test_a_page_acts_only_on_what_it_read_also_when_the_clock_stands_still",),
        "every version gets a stamp of its own, later than the one before",
    ),
    Mutant(
        "confirm-stamp-may-repeat",
        "charter",
        "charter.py",
        "charter.confirmed_ms = charter.next_stamp",
        "charter.confirmed_ms = now_ms()",
        (f"{_CHARTER}::test_a_page_acts_only_on_what_it_read_also_when_the_clock_stands_still",),
        "every version gets a stamp of its own, later than the one before",
    ),
    Mutant(
        "edit-keeps-past-twelve-lines",
        "charter",
        "charter.py",
        "(lines.get(section) or [])[:MAX_LINES]",
        "(lines.get(section) or [])",
        (f"{_CHARTER}::test_an_edit_keeps_twelve_lines_a_list_of_one_sentence_each",),
        "12 lines per list in all",
    ),
    Mutant(
        "edit-keeps-long-lines",
        "charter",
        "charter.py",
        'str(entry.get("text") or "").split())[:MAX_LINE_CHARS]',
        'str(entry.get("text") or "").split())',
        (f"{_CHARTER}::test_an_edit_keeps_twelve_lines_a_list_of_one_sentence_each",),
        "240 characters per line",
    ),
    Mutant(
        "draft-fills-a-full-list",
        "charter",
        "charter.py",
        "            if len(out[section]) >= MAX_LINES:\n                break\n",
        "",
        (f"{_CHARTER}::test_a_new_draft_adds_nothing_to_a_full_list",),
        "12 lines per list in all; a later draft keeps the person's lines",
    ),
    Mutant(
        "draft-keeps-past-six-lines",
        "charter",
        "charter.py",
        "            if len(kept[section]) >= MAX_DRAFT_LINES:\n                break\n",
        "",
        (f"{_CHARTER}::test_a_draft_keeps_six_lines_a_list_and_a_sentence_once",),
        "6 drafted lines per list",
    ),
    Mutant(
        "draft-counts-a-sentence-twice",
        "charter",
        "charter.py",
        "if not text or _norm(text) in seen:",
        "if not text:",
        (f"{_CHARTER}::test_a_draft_keeps_six_lines_a_list_and_a_sentence_once",),
        "a sentence the model wrote twice is kept and counted once",
    ),
    Mutant(
        "draft-looks-at-every-entry",
        "charter",
        "charter.py",
        "(entries if isinstance(entries, list) else [])[: MAX_DRAFT_LINES * 2]",
        "(entries if isinstance(entries, list) else [])",
        (f"{_CHARTER}::test_a_draft_keeps_six_lines_a_list_and_a_sentence_once",),
        "Python looks at 12 entries a list",
    ),
    Mutant(
        "eleven-characters-are-a-quote",
        "charter",
        "charter.py",
        "len(quote) < MIN_QUOTE_CHARS",
        "len(quote) <= MIN_QUOTE_CHARS",
        (f"{_CHARTER}::test_a_draft_keeps_six_lines_a_list_and_a_sentence_once",),
        "a passage of 12 characters or more",
    ),
    Mutant(
        "unchanged-redraft-waits",
        "charter",
        "charter.py",
        "if charter.confirmed is not None and _same(merged, charter.confirmed):",
        "if False:",
        (f"{_CHARTER}::test_reading_unchanged_files_again_leaves_a_confirmed_charter_as_it_is",),
        "a confirmed charter whose files ask no change stays as it is: nothing waits",
    ),
    Mutant(
        "drafted-time-is-the-drafts",
        "charter",
        "charter.py",
        '"drafted_ms": charter.tried_ms,',
        '"drafted_ms": charter.draft_ms,',
        (f"{_CHARTER}::test_the_page_says_when_the_files_were_last_read",),
        "drafted_ms is when the files were last read, and stays after a confirmation",
    ),
    Mutant(
        "drafted-time-after-the-draft",
        "charter",
        "charter.py",
        "charter.tried_ms = drafted, dropped, stamp",
        "charter.tried_ms = drafted, dropped, stamp + 1",
        (f"{_CHARTER}::test_the_page_says_when_the_files_were_last_read",),
        "right after a draft, what waits was made when the files were read",
    ),
    Mutant(
        "redraft-brings-back-its-words",
        "charter",
        "charter.py",
        'if _norm(row["text"]) in texts or _passage(row) in passages:',
        "if _passage(row) in passages:",
        (f"{_CHARTER}::test_a_later_draft_brings_back_no_sentence_the_person_removed_or_has",),
        "a later draft does not bring back a drafted line they removed",
    ),
    Mutant(
        "removal-counts-in-every-list",
        "charter",
        "charter.py",
        'gone = [row for row in charter.removed if row.get("section") == section]',
        "gone = list(charter.removed)",
        (f"{_CHARTER}::test_a_later_draft_brings_back_no_sentence_the_person_removed_or_has",),
        "a removed line is left out of its own list, not of the others",
    ),
    Mutant(
        "persons-removed-lines-remembered",
        "charter",
        "charter.py",
        'if row["id"] not in kept and row["by"] == "folio"',
        'if row["id"] not in kept',
        (f"{_CHARTER}::test_a_line_of_the_persons_own_they_removed_may_be_drafted_later",),
        "only drafted lines the person removed are remembered",
    ),
    Mutant(
        "nothing-waits-at-a-time",
        "charter",
        "charter.py",
        '"changed_ms": charter.draft_ms if draft_ is not None else 0,',
        '"changed_ms": charter.draft_ms,',
        (f"{_CHARTER}::test_a_damaged_draft_reads_as_nothing_waiting",),
        "changed_ms says when what waits was made, 0 when nothing waits",
    ),
    Mutant(
        "draft-over-a-waiting-amendment",
        "charter",
        "charter.py",
        "    if charter.draft is not None:\n        return False\n",
        "",
        (f"{_CHARTER}::test_nothing_is_drafted_while_an_amendment_waits",),
        "while anything waits for the person, nothing is drafted",
    ),
    Mutant(
        "amendment-a-moment-early",
        "charter",
        "charter.py",
        "now_ms() - charter.tried_ms < AMEND_EVERY_MS",
        "now_ms() - charter.tried_ms <= AMEND_EVERY_MS",
        (f"{_CHARTER}::test_an_amendment_is_drafted_at_most_once_in_seven_days",),
        "an amendment at most once in 7 days per project",
    ),
    Mutant(
        "draft-without-a-commit",
        "charter",
        "charter.py",
        '    if not rev:\n        raise Refused("charter_no_revision")\n',
        "",
        (f"{_CHARTER}::test_a_draft_needs_a_commit_to_read",),
        "a draft reads the files at one commit",
    ),
    Mutant(
        "draft-in-a-blocked-project",
        "charter",
        "charter.py",
        '    if project.blocked:\n        raise Refused("charter_no_revision")\n',
        "",
        (f"{_CHARTER}::test_a_draft_needs_a_commit_to_read",),
        "a draft reads the files at one commit",
    ),
    Mutant(
        "symlink-is-read",
        "charter",
        "charter.py",
        'fields[0] not in ("100644", "100755") or ',
        "",
        (
            f"{_CHARTER}::test_a_draft_reads_one_readme_one_docs_index_and_the_newest_decision_records",
        ),
        "only regular tracked files are read, by their blob",
    ),
    Mutant(
        "plain-readme-first",
        "charter",
        "charter.py",
        'key=lambda f: (not f[0].endswith(".md"), f[0])',
        "key=lambda f: f[0]",
        (
            f"{_CHARTER}::test_a_draft_reads_one_readme_one_docs_index_and_the_newest_decision_records",
        ),
        "one README and one docs index, Markdown first",
    ),
    Mutant(
        "oldest-decisions-read",
        "charter",
        "charter.py",
        'sorted(found["decisions"])[-MAX_DECISIONS:]',
        'sorted(found["decisions"])[:MAX_DECISIONS]',
        (
            f"{_CHARTER}::test_a_draft_reads_one_readme_one_docs_index_and_the_newest_decision_records",
        ),
        "the newest 12 decision records",
    ),
    Mutant(
        "decision-read-whole",
        "charter",
        "charter.py",
        'limit = MAX_DECISION_CHARS if kind == "decisions" else MAX_FILE_CHARS',
        "limit = MAX_FILE_CHARS",
        (
            f"{_CHARTER}::test_a_draft_reads_one_readme_one_docs_index_and_the_newest_decision_records",
        ),
        "3,000 characters per decision record",
    ),
    Mutant(
        "any-root-file-is-the-readme",
        "charter",
        "charter.py",
        '        return "readme" if stem == "readme" else ""\n',
        '        return "readme"\n',
        (f"{_CHARTER}::test_a_draft_knows_its_four_kinds_of_file_by_their_place",),
        "the README at the root",
    ),
    Mutant(
        "decisions-at-any-depth",
        "charter",
        "charter.py",
        "if len(folders) <= 3 and folders[-1] in _DECISION_DIRS and suffix:",
        "if folders[-1] in _DECISION_DIRS and suffix:",
        (f"{_CHARTER}::test_a_draft_knows_its_four_kinds_of_file_by_their_place",),
        "decision records in a folder adr, adrs or decisions, at most three folders deep",
    ),
    Mutant(
        "docs-index-at-any-depth",
        "charter",
        "charter.py",
        'if len(folders) == 1 and folders[0] in _DOC_DIRS and stem in ("readme", "index"):',
        'if folders[0] in _DOC_DIRS and stem in ("readme", "index"):',
        (f"{_CHARTER}::test_a_draft_knows_its_four_kinds_of_file_by_their_place",),
        "the docs index (docs/README.md or docs/index.md)",
    ),
    Mutant(
        "any-file-is-text",
        "charter",
        "charter.py",
        '    if suffix not in _TEXT_SUFFIXES:\n        return ""\n',
        "",
        (f"{_CHARTER}::test_a_draft_knows_its_four_kinds_of_file_by_their_place",),
        "only text files are read",
    ),
    Mutant(
        "dropped-stamp-forgotten",
        "charter",
        "charter.py",
        "stamped_ms=max(int(row[13]), confirmed_ms, draft_ms, tried_ms),",
        "stamped_ms=max(int(row[13]), confirmed_ms, tried_ms),",
        (
            f"{_CHARTER}::test_no_version_gets_the_stamp_of_one_that_was_dropped",
            f"{_CHARTER}::test_no_version_gets_the_stamp_of_one_the_person_took_back",
        ),
        "no version gets the stamp of one that was dropped (discarded or edited back)",
    ),
    Mutant(
        "dropped-stamps-not-kept",
        "charter",
        "charter.py",
        "            charter.stamped_ms,\n        ),\n",
        "            0,\n        ),\n",
        (
            f"{_CHARTER}::test_no_version_gets_the_stamp_of_one_that_was_dropped",
            f"{_CHARTER}::test_no_version_gets_the_stamp_of_one_the_person_took_back",
        ),
        "no version gets the stamp of one that was dropped, also in a later call",
    ),
    Mutant(
        "next-stamp-ignores-dropped",
        "charter",
        "charter.py",
        "self.tried_ms, self.stamped_ms)",
        "self.tried_ms)",
        (f"{_CHARTER}::test_no_version_gets_the_stamp_of_one_that_was_dropped",),
        "no version gets the stamp of one that was dropped",
    ),
    Mutant(
        "old-table-not-migrated",
        "charter",
        "charter.py",
        '                conn.execute(f"ALTER TABLE charters ADD COLUMN {name} {declared}")\n',
        "                pass\n",
        (
            f"{_CHARTER}::test_a_charter_an_earlier_version_wrote_reads_as_it_was_and_keeps_its_stamps",
        ),
        "a charter an earlier version wrote reads as it was",
    ),
    Mutant(
        "old-table-migrated-outside-the-lock",
        "charter",
        "charter.py",
        _MIGRATES,
        _MIGRATES.replace('        conn.execute("BEGIN IMMEDIATE")\n', "")
        + '        conn.execute("BEGIN IMMEDIATE")\n',
        (
            f"{_CHARTER}::test_two_readings_that_open_a_table_of_an_earlier_version_at_once_both_read_it",
        ),
        "a charter an earlier version wrote reads as it was, also by two readings at once",
    ),
    Mutant(
        "discard-is-a-reading",
        "charter",
        "charter.py",
        _DISCARD_STARTS,
        _DISCARD_STARTS + "        charter.tried_ms = max(charter.tried_ms, charter.draft_ms)\n",
        (
            f"{_CHARTER}::test_the_page_says_when_the_files_were_last_read",
            f"{_CHARTER}::test_a_discard_is_no_reading_of_the_files",
        ),
        "a discard leaves drafted_ms as it is, and the seven days count from the last reading",
    ),
    Mutant(
        "a-later-stamp-passes",
        "charter",
        "charter.py",
        "if seen != charter.stamp:",
        "if seen < charter.stamp:",
        (f"{_CHARTER}::test_a_page_that_still_shows_a_discarded_amendment_changes_nothing",),
        "a charter that moved since is not touched, also when it moved back",
    ),
    Mutant(
        "removed-line-reworded-back",
        "charter",
        "charter.py",
        "passages = {_passage(_line(row)) for row in gone} - {None}",
        "passages = set()",
        (
            f"{_CHARTER}::test_a_later_draft_brings_back_no_removed_line_in_other_words_on_its_passage",
        ),
        "a later draft does not bring back a removed line in other words on its passage",
    ),
    Mutant(
        "two-lines-on-one-passage",
        "charter",
        "charter.py",
        "            passages.add(_passage(row))\n    return out\n",
        "    return out\n",
        (f"{_CHARTER}::test_a_draft_keeps_one_line_a_passage",),
        "a draft keeps one line a passage",
    ),
    Mutant(
        "decision-without-a-suffix",
        "charter",
        "charter.py",
        "if len(folders) <= 3 and folders[-1] in _DECISION_DIRS and suffix:",
        "if len(folders) <= 3 and folders[-1] in _DECISION_DIRS:",
        (f"{_CHARTER}::test_a_draft_knows_its_four_kinds_of_file_by_their_place",),
        "a decision record is a text file in a folder adr, adrs or decisions",
    ),
    Mutant(
        "suffix-letter-case-counts",
        "charter",
        "charter.py",
        "pure.suffix.casefold()",
        "pure.suffix",
        (f"{_CHARTER}::test_a_draft_knows_its_four_kinds_of_file_by_their_place",),
        "the four kinds of file are known by their names in any letter case",
    ),
    Mutant(
        "folder-letter-case-counts",
        "charter",
        "charter.py",
        "folders = [part.casefold() for part in parts[:-1]]",
        "folders = list(parts[:-1])",
        (f"{_CHARTER}::test_a_draft_knows_its_four_kinds_of_file_by_their_place",),
        "the four kinds of file are known by their names in any letter case",
    ),
    Mutant(
        "executable-file-skipped",
        "charter",
        "charter.py",
        'fields[0] not in ("100644", "100755")',
        'fields[0] not in ("100644",)',
        (
            f"{_CHARTER}::test_a_draft_reads_12000_characters_of_a_file_executable_or_not_and_no_empty_one",
        ),
        "regular tracked files are read, executable or not",
    ),
    Mutant(
        "empty-file-found",
        "charter",
        "charter.py",
        "            if not text:\n                continue\n            files.append",
        "            files.append",
        (
            f"{_CHARTER}::test_a_draft_reads_12000_characters_of_a_file_executable_or_not_and_no_empty_one",
        ),
        "an empty file counts as not found",
    ),
    Mutant(
        "every-file-cut-at-3000",
        "charter",
        "charter.py",
        'limit = MAX_DECISION_CHARS if kind == "decisions" else MAX_FILE_CHARS',
        "limit = MAX_DECISION_CHARS",
        (
            f"{_CHARTER}::test_a_draft_reads_12000_characters_of_a_file_executable_or_not_and_no_empty_one",
        ),
        "12,000 characters read per file",
    ),
    Mutant(
        "file-cut-at-6000",
        "charter",
        "charter.py",
        "MAX_FILE_CHARS: Final[int] = 12_000",
        "MAX_FILE_CHARS: Final[int] = 6_000",
        (
            f"{_CHARTER}::test_a_draft_reads_12000_characters_of_a_file_executable_or_not_and_no_empty_one",
        ),
        "12,000 characters read per file",
    ),
    Mutant(
        "decision-cut-at-2000",
        "charter",
        "charter.py",
        "MAX_DECISION_CHARS: Final[int] = 3_000",
        "MAX_DECISION_CHARS: Final[int] = 2_000",
        (
            f"{_CHARTER}::test_a_draft_reads_one_readme_one_docs_index_and_the_newest_decision_records",
        ),
        "3,000 characters per decision record",
    ),
    Mutant(
        "line-cut-at-200",
        "charter",
        "charter.py",
        "MAX_LINE_CHARS: Final[int] = 240",
        "MAX_LINE_CHARS: Final[int] = 200",
        (
            f"{_CHARTER}::test_an_edit_keeps_twelve_lines_a_list_of_one_sentence_each",
            f"{_CHARTER}::test_the_page_is_tested_with_the_answers_recorded_here",
        ),
        "240 characters per line",
    ),
    Mutant(
        "amendment-every-six-days",
        "charter",
        "charter.py",
        "AMEND_EVERY_MS: Final[int] = 7 * 86_400_000",
        "AMEND_EVERY_MS: Final[int] = 6 * 86_400_000",
        (f"{_CHARTER}::test_an_amendment_is_drafted_at_most_once_in_seven_days",),
        "an amendment at most once in 7 days per project",
    ),
    Mutant(
        "fewer-removed-remembered",
        "charter",
        "charter.py",
        "MAX_REMOVED: Final[int] = 200",
        "MAX_REMOVED: Final[int] = 100",
        (f"{_CHARTER}::test_the_newest_removed_lines_are_remembered",),
        "the newest 200 drafted lines the person removed are remembered",
    ),
    Mutant(
        "draft-tells-no-window",
        "charter",
        "charter.py",
        "    charter = await draft(folio.store.path, project, folio.deps.config())\n"
        "    folio.changed()\n",
        "    charter = await draft(folio.store.path, project, folio.deps.config())\n",
        (f"{_CHARTER}::test_every_change_of_a_charter_tells_the_window",),
        "every change of a charter tells the window",
    ),
    Mutant(
        "change-tells-no-window",
        "charter",
        "charter.py",
        "    charter = await asyncio.to_thread(action, folio.store.path, project.key, *args)\n"
        "    folio.changed()\n",
        "    charter = await asyncio.to_thread(action, folio.store.path, project.key, *args)\n",
        (f"{_CHARTER}::test_every_change_of_a_charter_tells_the_window",),
        "every change of a charter tells the window",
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
        (f"{_DECISIONS}::test_the_bound_folio_keeps_holds_four_months_of_its_own_choices",),
        "the log keeps four months of a project's own choices at the cap of four a day",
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

#: Faults planted in this check itself (``file`` relative to ``scripts/ci/``), not in
#: Folio: a guard of the check that stopped guarding would let a mutant above pass unseen.
#: ``test_folio_mutation_check.py`` runs each one's ``tests`` against the check with it
#: planted, and one must fail.
CHECK_MUTANTS: tuple[Mutant, ...] = (
    Mutant(
        "ruff-failure-reads-as-no-names",
        "check",
        "folio_mutation_check.py",
        "        return proc.stdout.strip()\n    raise RuntimeError(\n",
        '        return proc.stdout.strip()\n    return ""\n    raise RuntimeError(\n',
        (
            "tests/unit/ci/test_folio_mutation_check.py::"
            "test_the_planting_guard_never_reads_a_ruff_that_did_not_run_as_no_names",
        ),
        "ruff that cannot run stops the planting guard; it never finds no undefined names",
    ),
)

#: The worlds whose fingerprints must match across processes.
FINGERPRINTED: tuple[tuple[str, int], ...] = (("busy_life", 1), ("gamed_nudges", 2))


# ------------------------------------------------------------------ planting


def planted_lines(mutant: Mutant, text: str) -> range:
    """The lines of ``mutant``'s file, before planting ``text``, that its replacement fills."""
    first = text.count("\n", 0, text.index(mutant.find)) + 1
    return range(first, first + mutant.replace.count("\n") + 1)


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
    #: The planted text never ran as code: a name it uses that nothing defines
    #: (:data:`UNDEFINED`, its tests then not run), a failure on :data:`NOT_PLANTED`, or
    #: one of :data:`PLANTED_CRASHES` raised on a planted line (:func:`raised_on`).
    crashed: bool = False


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


#: How the planting guard runs ruff: as a module of this interpreter.
RUFF: tuple[str, ...] = (sys.executable, "-m", "ruff")


def undefined_names(path: Path, ruff: Sequence[str] = RUFF) -> str:
    """What ruff's undefined-name rules (:data:`UNDEFINED`) find in ``path``; empty: none.

    Ruff that cannot be started, or that fails without naming a finding (as ``python -m
    ruff`` does where ruff is not installed), raises: that is never "no names"."""
    needed = "ruff is needed for the planting guard (docs/folio-verification.md)"
    try:
        proc = subprocess.run(  # noqa: S603 - our own interpreter and ruff
            [*ruff, "check", "--isolated", "--no-cache"]
            + ["--select", ",".join(UNDEFINED), "--output-format", "concise", str(path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            creationflags=NO_WINDOW_CREATIONFLAGS,
        )
    except OSError as exc:
        raise RuntimeError(f"{needed}; it cannot be started: {exc}") from exc
    if proc.returncode == 0:
        return ""
    if proc.returncode == 1 and proc.stdout.strip():
        return proc.stdout.strip()
    raise RuntimeError(
        f"{needed}; it did not check {path} (exit {proc.returncode}): "
        f"{proc.stderr.strip()[:300] or 'no output'}"
    )


def raised_on(output: str, path: Path, lines: range) -> bool:
    """Did a failure in ``output`` end in one of :data:`PLANTED_CRASHES` on one of ``lines``
    of ``path``?"""
    return any(
        found["error"] in PLANTED_CRASHES
        and int(found["line"]) in lines
        and Path(found["path"].strip()).resolve() == path.resolve()
        for found in _RAISED_AT.finditer(output)
    )


def run_tests(mutant: Mutant | None, tests: Sequence[str]) -> Outcome:
    """Run ``tests`` against a copy of the package with ``mutant`` planted (None: none). A
    mutant whose planted text uses a name nothing defines is not run (``crashed``)."""
    name = mutant.name if mutant else "(no mutant)"
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="folio-mutant-") as tmp:
        copy = plant(mutant, SOURCE, Path(tmp))
        target = copy / mutant.file if mutant else copy
        lacking = undefined_names(target) if mutant else ""
        if lacking:
            named = lacking.splitlines()[0][:90]
            return Outcome(name, KILLED, time.monotonic() - started, "", named, lacking, True)
        args = ["--worker", str(copy), "--", "-x", "-q", "-p", "no:cacheprovider", *tests]
        code, output = _call(args)
        crashed = bool(NOT_PLANTED.search(output))
        if mutant is not None:
            lines = planted_lines(mutant, (SOURCE / mutant.file).read_text(encoding="utf-8"))
            crashed = crashed or raised_on(output, target, lines)
    found = _FAILED.findall(output)
    seen = _ERROR_LINE.findall(output)
    return Outcome(
        name,
        code,
        time.monotonic() - started,
        found[0] if found else "",
        seen[0].strip()[:90] if seen else "",
        output[-3000:],
        crashed,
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
        if outcome.crashed:
            result, ok = "NOT PLANTED", False
        elif outcome.code == KILLED:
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
        if outcome.code != KILLED or outcome.crashed:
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
    killed = sum(1 for o in outcomes if o.code == KILLED and not o.crashed)
    print(f"\n{killed} of {len(chosen)} mutants killed")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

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
    "tests/unit/folio/test_folio_goal_grammar.py",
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
#: Goals composed from the grammar over the kernel's metric registry (#2354).
_GRAMMAR = "tests/unit/folio/test_folio_goal_grammar.py"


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
    Mutant(
        "composed-past-two",
        "goals",
        "goals.py",
        '    if room <= 0:\n        return {"code": "full", "open": MAX_OPEN}\n',
        '    if room < 0:\n        return {"code": "full", "open": MAX_OPEN}\n',
        (f"{_GRAMMAR}::test_a_seal_checks_again_and_two_open_goals_still_hold",),
        "a composed goal needs a free slot: at most 2 goals open or waiting",
    ),
    Mutant(
        "composed-unknown-of",
        "goals",
        "goals.py",
        "if said.subject not in SUBJECTS or said.of not in known(said.subject, runs, proposals):",
        "if said.subject not in SUBJECTS:",
        (f"{_GRAMMAR}::test_the_grammar_has_no_subject_for_the_assistants_own_permissions",),
        "a composed goal's subject is one the record knows, never the assistant's own",
    ),
    Mutant(
        "composed-unregistered-metric",
        "goals",
        "goals.py",
        "    metric = metrics.get(said.metric)\n    if metric is None:\n",
        '    metric = metrics.get(said.metric) or metrics.REGISTRY["clean_runs"]\n'
        "    if metric is None:\n",
        (f"{_GRAMMAR}::test_a_composed_goal_with_an_unregistered_metric_is_refused",),
        "a composed goal's metric is one of the registry's",
    ),
    Mutant(
        "composed-already-met",
        "goals",
        "goals.py",
        'if _reached(said.metric, baseline["value"], said.target):',
        'if _reached(said.metric, baseline["value"], said.target) and False:',
        (f"{_GRAMMAR}::test_a_composed_goal_outside_the_band_is_refused",),
        "a composed goal is not already met by its baseline",
    ),
    Mutant(
        "composed-out-of-reach",
        "goals",
        "goals.py",
        'if beyond or abs(said.target - baseline["value"]) > band:',
        "if beyond:",
        (f"{_GRAMMAR}::test_a_composed_goal_outside_the_band_is_refused",),
        "a composed goal's target lies within the band its baseline allows",
    ),
    Mutant(
        "composed-duplicate",
        "goals",
        "goals.py",
        "if any(other.key() == said.key() for other in taken):",
        "if any(other.key() == said.key() for other in taken if other.subject == 'x'):",
        (f"{_GRAMMAR}::test_a_duplicate_composed_goal_is_refused",),
        "a composed goal is no duplicate of an open, waiting or lately ended goal",
    ),
    Mutant(
        "composed-skips-the-seal",
        "goals",
        "goals.py",
        "    if mode <= 1:\n",
        "    if mode < 1:\n",
        (f"{_GRAMMAR}::test_a_composed_goal_waits_for_the_seal_in_mode_1",),
        "in mode 1 a composed goal waits for the person's seal",
    ),
    Mutant(
        "seal-unchecked",
        "goals",
        "goals.py",
        "room, taken, ended, refused = _room(store, project, now, leave=item_id)\n"
        "        reason = refusal(",
        "reason = None and refusal(",
        (f"{_GRAMMAR}::test_a_seal_checks_again_and_two_open_goals_still_hold",),
        "a seal checks the composed goal again against the record as it is now",
    ),
    Mutant(
        "composed-without-guardrails",
        "goals",
        "goals.py",
        "rails = [GUARDS[kind]] if kind in GUARDS else list(guards)",
        "rails = [GUARDS[kind]] if kind in GUARDS else []",
        (
            f"{_SCENARIOS}::test_a_guardrail_trips_on_a_composed_goal",
            f"{_GRAMMAR}::test_a_composed_goal_opens_in_mode_2_as_a_bet",
        ),
        "a composed goal carries the guardrails its metric implies",
    ),
    Mutant(
        "composed-cell-blind",
        "goals",
        "goals.py",
        "        return cell_name(proposal) == said.of\n",
        "        return True\n",
        (
            f"{_SCENARIOS}::test_a_guardrail_trips_on_a_composed_goal",
            f"{_GRAMMAR}::test_a_composed_goal_is_judged_like_any_other",
        ),
        "a goal about a cell counts that cell's runs only",
    ),
    Mutant(
        "no-seat-fails",
        "goals",
        "goals.py",
        "    except CapacityDeferred as exc:\n",
        "    except KeyError as exc:\n",
        (f"{_GRAMMAR}::test_with_no_free_seat_nothing_is_composed_and_nothing_fails",),
        "with no free seat nothing is composed and nothing fails",
    ),
    Mutant(
        "registry-counts-corrected-clean",
        "goals",
        "capability.py",
        '    return run.state == "merged" and not run.data.get("corrected")\n',
        '    return run.state == "merged"\n',
        (
            f"{_GRAMMAR}::test_each_metric_counts_what_its_name_says",
            f"{_SCENARIOS}::test_goals_end_as_the_doc_says",
        ),
        "a clean run merged as built: the registry counts what its name says",
    ),
    Mutant(
        "composed-target-below-zero",
        "goals",
        "goals.py",
        "beyond = said.target < 0 or (",
        "beyond = False or (",
        (f"{_GRAMMAR}::test_a_target_no_count_or_median_can_take_is_out_of_reach",),
        "no composed target lies below 0: no count and no median ever does",
    ),
    Mutant(
        "composed-count-above-window",
        "goals",
        "goals.py",
        'beyond = said.target < 0 or (_shape(said.metric) == "count" and said.target > said.span)',
        "beyond = said.target < 0",
        (f"{_GRAMMAR}::test_a_target_no_count_or_median_can_take_is_out_of_reach",),
        "a composed count target is never above its window",
    ),
    Mutant(
        "composed-median-band-wide",
        "goals",
        "goals.py",
        "        return max(1, math.ceil(baseline * top / bottom))\n",
        "        return 99\n",
        (f"{_GRAMMAR}::test_a_median_target_may_lie_half_its_baseline_away",),
        "a composed median target lies at most half its baseline away",
    ),
    Mutant(
        "composed-median-predicted-as-count",
        "goals",
        "goals.py",
        '    if _shape(metric) == "median":\n        said["value"] = value\n',
        '    if metric == "median_nudges":\n        said["value"] = value\n',
        (f"{_GRAMMAR}::test_a_median_target_may_lie_half_its_baseline_away",),
        "a median is expected to stay what it was, never a share of the window",
    ),
    Mutant(
        "composed-guards-itself",
        "goals",
        "goals.py",
        "guard_metric.unit != metric.unit or rail == said.metric",
        "guard_metric.unit != metric.unit",
        (f"{_GRAMMAR}::test_a_composed_goal_with_an_unregistered_metric_is_refused",),
        "a composed goal's own metric is no guardrail of it",
    ),
    Mutant(
        "composed-source-not-own",
        "goals",
        "goals.py",
        "return {p.source for p in proposals} & set(record.OWN_SOURCES)",
        "return {p.source for p in proposals}",
        (f"{_GRAMMAR}::test_a_source_subject_is_only_one_folio_answers_for",),
        "a source subject is one Folio answers for, never the person's own ideas",
    ),
    Mutant(
        "page-direction-not-registry",
        "goals",
        "goals.py",
        '"direction": _way(goal.metric),',
        '"direction": "at_least",',
        (f"{_GRAMMAR}::test_every_goal_carries_the_registry_direction_on_the_page",),
        "every goal carries the registry's direction on the page",
    ),
    Mutant(
        "compose-room-ignores-waiting",
        "goals",
        "goals.py",
        "room = min(MAX_COMPOSED, MAX_OPEN - open_now - len(drafts))",
        "room = min(MAX_COMPOSED, MAX_OPEN - open_now)",
        (f"{_GRAMMAR}::test_a_composing_call_counts_the_goals_that_wait_for_the_seal",),
        "a composing call counts the goals that wait for the seal",
    ),
    Mutant(
        "waiting-holds-no-place",
        "goals",
        "goals.py",
        "        if len(still_open) + waits + len(replaced) - len(old) >= MAX_OPEN:",
        "        if len(still_open) + len(replaced) - len(old) >= MAX_OPEN:",
        (f"{_GRAMMAR}::test_a_goal_that_waits_for_the_seal_holds_its_place",),
        "a composed goal that waits for the seal takes one of the 2 places",
    ),
    Mutant(
        "composed-never-gives-up",
        "goals",
        "goals.py",
        "    if since < IDLE_WINDOWS * goal.span:\n",
        "    if since < IDLE_WINDOWS * goal.span or True:\n",
        (f"{_GRAMMAR}::test_a_composed_goal_the_work_no_longer_reaches_gives_up",),
        "a composed goal the project's work no longer reaches gives up",
    ),
    Mutant(
        "review-unlocked",
        "goals",
        "goals.py",
        "    with _step(store):\n        changed = False\n",
        "    with threading.Lock():\n        changed = False\n",
        (f"{_GRAMMAR}::test_a_review_and_a_seal_at_once_keep_two_places",),
        "a review holds the goal steps' lock from its first read to its last write",
    ),
    Mutant(
        "seal-unlocked",
        "goals",
        "goals.py",
        "    with _step(store):\n        drafts = waiting(store, project, now)\n"
        "        item = next(",
        "    with threading.Lock():\n        drafts = waiting(store, project, now)\n"
        "        item = next(",
        (f"{_GRAMMAR}::test_two_seals_of_one_waiting_goal_open_one_goal",),
        "a seal holds the goal steps' lock: one waiting goal opens once",
    ),
    Mutant(
        "offer-unlocked",
        "goals",
        "goals.py",
        "    with _step(store):\n"
        "        room, taken, ended, refused = _room(store, project, now)\n",
        "    with threading.Lock():\n"
        "        room, taken, ended, refused = _room(store, project, now)\n",
        (f"{_GRAMMAR}::test_a_discarded_goal_stays_gone_while_another_is_offered",),
        "an offer holds the goal steps' lock: it never writes back a stale waiting list",
    ),
    Mutant(
        "discard-unlocked",
        "goals",
        "goals.py",
        "    with _step(store):\n        drafts = waiting(store, project, now)\n        kept =",
        "    with threading.Lock():\n        drafts = waiting(store, project, now)\n        kept =",
        (f"{_GRAMMAR}::test_a_discarded_goal_stays_gone_while_another_is_offered",),
        "a discard holds the goal steps' lock: a discarded goal stays gone",
    ),
    Mutant(
        "registry-guard-swapped",
        "goals",
        "metrics.py",
        'Metric("corrected_runs", "runs", "at_most", "count", ("clean_runs",), _corrected),',
        'Metric("corrected_runs", "runs", "at_most", "count", ("declined_runs",), _corrected),',
        (f"{_GRAMMAR}::test_the_registry_is_the_table_the_docs_promise",),
        "the registry's guardrails are the ones docs/folio.md names",
    ),
    Mutant(
        "registry-direction-flipped",
        "goals",
        "metrics.py",
        'Metric("declined_runs", "runs", "at_most", "count", ("clean_runs",), _declined),',
        'Metric("declined_runs", "runs", "at_least", "count", ("clean_runs",), _declined),',
        (f"{_GRAMMAR}::test_the_registry_is_the_table_the_docs_promise",),
        "the registry's directions are the ones docs/folio.md names",
    ),
    Mutant(
        "turned-down-forgotten",
        "goals",
        "goals.py",
        "        if gone:\n            refused = [*turned_down(store, project, now), *gone]\n",
        "        if False:\n            refused = [*turned_down(store, project, now), *gone]\n",
        (f"{_GRAMMAR}::test_a_goal_the_person_turned_down_is_not_composed_again",),
        "a composed goal the person turned down is remembered for 14 days",
    ),
    Mutant(
        "turned-down-no-duplicate",
        "goals",
        "goals.py",
        "    if any(other.key() == said.key() for other in refused):\n",
        "    if False:\n",
        (f"{_GRAMMAR}::test_a_goal_the_person_turned_down_is_not_composed_again",),
        "a goal the person turned down is a duplicate: it is not composed again",
    ),
    Mutant(
        "turned-down-not-told",
        "goals",
        "goals.py",
        '    listed += [{**dict(item["sentence"]), "state": "turned_down"}'
        " for item in refused[::-1]]\n",
        "",
        (f"{_GRAMMAR}::test_the_model_is_told_every_bet_it_may_not_make_again",),
        "the model is told which goals the person turned down",
    ),
    Mutant(
        "shown-hides-open",
        "goals",
        "goals.py",
        '    listed = [{**sentence_of(goal).to_json(), "state": "open"} for goal in open_goals]\n',
        "    listed = []\n",
        (f"{_GRAMMAR}::test_the_model_is_told_every_bet_it_may_not_make_again",),
        "the model is told which subjects and metrics open goals hold",
    ),
    Mutant(
        "shown-hides-waiting",
        "goals",
        "goals.py",
        '    listed += [{**dict(item["sentence"]), "state": "waiting"} for item in drafts]\n',
        "",
        (f"{_GRAMMAR}::test_the_model_is_told_every_bet_it_may_not_make_again",),
        "the model is told which subjects and metrics waiting goals hold",
    ),
    Mutant(
        "shown-hides-ended",
        "goals",
        "goals.py",
        '    listed += [{**sentence_of(g).to_json(), "state": g.state}'
        " for g in _ended(store, project, now)]\n",
        "",
        (f"{_GRAMMAR}::test_the_model_is_told_every_bet_it_may_not_make_again",),
        "the model is told which subjects and metrics goals that ended lately hold",
    ),
    Mutant(
        "shown-without-goals",
        "goals",
        "goals.py",
        '        "goals": listed,\n',
        '        "goals": [],\n',
        (f"{_GRAMMAR}::test_the_model_is_told_every_bet_it_may_not_make_again",),
        "the model is shown the subjects and metrics it may not take",
    ),
    Mutant(
        "fixed-rule-same-bet",
        "goals",
        "goals.py",
        "        if _key(goal) in taken or bet in bets:\n",
        "        if _key(goal) in taken:\n",
        (
            f"{_GRAMMAR}::test_a_fixed_rule_opens_no_goal_on_the_bet_a_composed_goal_holds",
            f"{_GRAMMAR}::test_a_fixed_source_rule_leaves_a_composed_source_goal_alone",
        ),
        "a fixed rule opens no goal on a subject and metric an open goal holds",
    ),
    Mutant(
        "fixed-rule-ignores-waiting-bet",
        "goals",
        "goals.py",
        "    bets = set(holders) | {said.key() for said in drafts}\n",
        "    bets = set(holders)\n",
        (f"{_GRAMMAR}::test_a_fixed_rule_opens_no_goal_on_the_bet_a_waiting_goal_holds",),
        "a waiting goal holds its subject and metric against the fixed rules",
    ),
    Mutant(
        "level-holder-not-superseding",
        "goals",
        "goals.py",
        "            if old and bet in holders:\n",
        "            if False:\n",
        (
            f"{_GRAMMAR}::test_a_level_goal_the_project_fell_below_ends_by_the_goal_that_holds_its_bet",
        ),
        "a level goal the project fell below ends superseded by the open goal holding its bet",
    ),
    Mutant(
        "replaced-holds-no-place",
        "goals",
        "goals.py",
        "        if len(still_open) + waits + len(replaced) - len(old) >= MAX_OPEN:",
        "        if len(still_open) + waits >= MAX_OPEN:",
        (
            f"{_GRAMMAR}::test_a_level_goal_the_project_fell_below_keeps_its_place_while_its_bet_waits",
        ),
        "a level goal the project fell below keeps its place until a goal takes it",
    ),
    Mutant(
        "open-count-newest-only",
        "goals",
        "goals.py",
        '    open_goals = store.goals(project, states=("open",))\n    drafts = [item for item',
        '    open_goals = [g for g in store.goals(project, limit=60) if g.state == "open"]\n'
        "    drafts = [item for item",
        (f"{_GRAMMAR}::test_an_open_goal_opened_before_sixty_others_still_takes_its_place",),
        "every open goal takes one of the 2 places, however long ago it opened",
    ),
    Mutant(
        "compose-open-count-newest-only",
        "goals",
        "goals.py",
        '    open_goals = store.goals(key, states=("open",))\n',
        '    open_goals = [g for g in store.goals(key, limit=60) if g.state == "open"]\n',
        (f"{_GRAMMAR}::test_an_open_goal_opened_before_sixty_others_still_takes_its_place",),
        "a composing call counts every open goal, however long ago it opened",
    ),
    Mutant(
        "page-open-newest-only",
        "goals",
        "goals.py",
        '    found = store.goals(project, states=("open",))\n'
        "    found += store.goals(project, states=GOAL_ENDS, limit=60)\n",
        "    found = store.goals(project, limit=60)\n",
        (f"{_GRAMMAR}::test_the_page_lists_an_open_goal_however_long_ago_it_opened",),
        "the page lists every open goal, however long ago it opened",
    ),
    Mutant(
        "ended-by-opening-order",
        "goals",
        "goals.py",
        "    return store.goals(project, states=GOAL_ENDS, settled_after=now - DUPLICATE_MS)\n",
        "    return [\n"
        "        g for g in store.goals(project, limit=60)\n"
        '        if g.state != "open" and now - g.settled_ms < DUPLICATE_MS\n'
        "    ]\n",
        (f"{_GRAMMAR}::test_a_goal_that_ended_lately_is_a_duplicate_however_long_ago_it_opened",),
        "a goal that ended lately is a duplicate, however long ago it opened",
    ),
    Mutant(
        "ended-duplicate-forever",
        "goals",
        "goals.py",
        "settled_after=now - DUPLICATE_MS)",
        "settled_after=0)",
        (f"{_GRAMMAR}::test_a_duplicate_composed_goal_is_refused",),
        "a goal that ended is a duplicate for 14 days, not for ever",
    ),
    Mutant(
        "give-up-unlocked",
        "goals",
        "goals.py",
        '    with _step(store):\n        found = store.goals(project, states=("open",))\n',
        '    with threading.Lock():\n        found = store.goals(project, states=("open",))\n',
        (f"{_GRAMMAR}::test_a_switch_off_and_an_offer_at_once_leave_nothing_waiting",),
        "give_up holds the goal steps' lock: an offer never writes back what it dropped",
    ),
    Mutant(
        "give-up-keeps-waiting",
        "goals",
        "goals.py",
        "        if drafts:\n            _keep_waiting(store, project, [])\n",
        "        if False:\n            _keep_waiting(store, project, [])\n",
        (f"{_GRAMMAR}::test_a_switched_off_project_drops_the_goals_that_wait",),
        "a project switched off drops the goals that wait for the seal",
    ),
    Mutant(
        "loop-keeps-waiting-when-off",
        "goals",
        "loop.py",
        "        if not busy and not goals.waiting(self.store, project.key, stamp):\n",
        "        if not busy:\n",
        (f"{_GRAMMAR}::test_the_learning_pass_drops_what_waits_in_a_project_switched_off",),
        "the learning pass drops what waits in a project switched off",
    ),
    Mutant(
        "idle-fixed-goals-too",
        "goals",
        "goals.py",
        "    if goal.kind != COMPOSED:\n        return None\n    since =",
        "    since =",
        (f"{_GRAMMAR}::test_a_fixed_goal_never_gives_up_as_idle",),
        "only a composed goal gives up as subject_idle",
    ),
    Mutant(
        "lesson-composed-in-runs",
        "lessons",
        "goals.py",
        '        f"over {counted} {goal.unit}, the goal was {way} {goal.target}."\n',
        '        f"over {counted} runs, the goal was {way} {goal.target}."\n',
        (f"{_GRAMMAR}::test_a_missed_composed_goal_over_proposals_teaches_in_proposals",),
        "a missed composed goal's lesson counts in the goal's own unit",
    ),
    Mutant(
        "source-subject-any-run",
        "goals",
        "goals.py",
        '    if said.subject == "source":\n        return proposal.source == said.of\n',
        '    if said.subject == "source":\n        return True\n',
        (f"{_GRAMMAR}::test_a_source_subject_over_runs_counts_only_that_sources_runs",),
        "a source subject counts only that source's runs",
    ),
    Mutant(
        "registry-failing-check-boundary",
        "goals",
        "metrics.py",
        'return sum(1 for run in items if int(run.data.get("ci_fixes") or 0) > 0)',
        'return sum(1 for run in items if int(run.data.get("ci_fixes") or 0) > 1)',
        (f"{_GRAMMAR}::test_each_metric_counts_what_its_name_says",),
        "one failing check that went back to the coding agent counts the run",
    ),
    Mutant(
        "compose-reads-past-room",
        "goals",
        "goals.py",
        "    for item in written[:room] if isinstance(written, list) else []:\n",
        "    for item in written if isinstance(written, list) else []:\n",
        (
            f"{_GRAMMAR}::test_one_call_composes_at_most_two_goals_and_python_checks_each",
            f"{_GRAMMAR}::test_a_refused_first_sentence_leaves_the_third_unread",
        ),
        "one call composes at most as many goals as there is room for",
    ),
    Mutant(
        "composed-cell-of-the-person",
        "goals",
        "goals.py",
        "        return {cell_name(p) for p in proposals if _own(p)}\n",
        "        return {cell_name(p) for p in proposals}\n",
        (f"{_GRAMMAR}::test_a_cell_of_the_persons_own_ideas_is_no_subject",),
        "a cell of the person's own ideas is no subject a goal may aim at",
    ),
    Mutant(
        "composed-counts-the-persons-ideas",
        "goals",
        "goals.py",
        "(p for p in proposals if p.state in record.DECIDED and _own(p)),",
        "(p for p in proposals if p.state in record.DECIDED),",
        (f"{_GRAMMAR}::test_a_project_goal_over_proposals_counts_no_idea_of_the_persons",),
        "a goal over proposals counts Folio's own proposals, never the person's ideas",
    ),
    Mutant(
        "shown-the-persons-cells",
        "goals",
        "goals.py",
        "found = record.cells(runs, {p.id: p for p in proposals if _own(p)})",
        "found = record.cells(runs, {p.id: p for p in proposals})",
        (f"{_GRAMMAR}::test_a_cell_of_the_persons_own_ideas_is_no_subject",),
        "the model is shown only the cells a goal may aim at",
    ),
    Mutant(
        "shown-the-persons-proposals",
        "goals",
        "goals.py",
        '"decided_proposals": sum(1 for p in proposals if p.state in record.DECIDED and _own(p)),',
        '"decided_proposals": sum(1 for p in proposals if p.state in record.DECIDED),',
        (f"{_GRAMMAR}::test_a_cell_of_the_persons_own_ideas_is_no_subject",),
        "the model is shown Folio's own decided proposals, never the person's ideas",
    ),
    Mutant(
        "waiting-without-implied-guardrails",
        "goals",
        "goals.py",
        "    said = _guarded(said)\n    with _step(store):\n",
        "    with _step(store):\n",
        (
            f"{_GRAMMAR}::test_a_waiting_goal_carries_every_guardrail_it_is_set_with",
            f"{_GRAMMAR}::test_a_composed_goal_opens_in_mode_2_as_a_bet",
        ),
        "a waiting goal carries every guardrail it will be set with",
    ),
    Mutant(
        "sealed-guardrails-not-shown",
        "goals",
        "goals.py",
        "guards=said.guardrails",
        "guards=metrics.REGISTRY[said.metric].guards",
        (
            f"{_GRAMMAR}::test_a_waiting_goal_carries_every_guardrail_it_is_set_with",
            f"{_GRAMMAR}::test_a_composed_goal_opens_in_mode_2_as_a_bet",
        ),
        "the seal opens a goal with exactly the guardrails that waited",
    ),
    Mutant(
        "compose-asks-on-the-loop",
        "goals",
        "goals.py",
        "    asking = await asyncio.to_thread(_asking, store, project.key, now, facts)\n",
        "    asking = _asking(store, project.key, now, facts)\n",
        (f"{_GRAMMAR}::test_composing_waits_for_no_lock_on_the_serving_loop",),
        "the composing step reads the store in a worker thread, never on the serving loop",
    ),
    Mutant(
        "compose-offers-on-the-loop",
        "goals",
        "goals.py",
        "    return await asyncio.to_thread(_offer_all, store, project, answer, runs, proposals,"
        " room, now)\n",
        "    return _offer_all(store, project, answer, runs, proposals, room, now)\n",
        (f"{_GRAMMAR}::test_composing_waits_for_no_lock_on_the_serving_loop",),
        "the composing step takes the goal steps' lock in a worker thread, never on the loop",
    ),
    Mutant(
        "composed-window-from-two",
        "goals",
        "goals.py",
        "SPAN_MIN: Final[int] = 3",
        "SPAN_MIN: Final[int] = 2",
        (f"{_GRAMMAR}::test_a_composed_window_is_3_to_10",),
        "a composed goal's window is 3 at least",
    ),
    Mutant(
        "composed-window-to-eleven",
        "goals",
        "goals.py",
        "SPAN_MAX: Final[int] = 10",
        "SPAN_MAX: Final[int] = 11",
        (f"{_GRAMMAR}::test_a_composed_window_is_3_to_10",),
        "a composed goal's window is 10 at most",
    ),
    Mutant(
        "composed-unit-unchecked",
        "goals",
        "goals.py",
        '    if said.subject == "folder" and metric.unit != "runs":\n',
        "    if False:\n",
        (f"{_GRAMMAR}::test_a_folder_subject_counts_the_runs_that_changed_a_file_under_it",),
        "a folder subject counts runs, never proposals",
    ),
    Mutant(
        "composed-direction-unchecked",
        "goals",
        "goals.py",
        "    if said.direction != metric.way:\n",
        "    if False:\n",
        (f"{_GRAMMAR}::test_a_composed_goal_needs_a_known_subject_and_a_window_within_limits",),
        "a composed goal's direction is the registry's",
    ),
    Mutant(
        "composed-too-few-unchecked",
        "goals",
        "goals.py",
        "    if len(looked) < said.span:\n",
        "    if False:\n",
        (f"{_GRAMMAR}::test_a_composed_goal_needs_a_known_subject_and_a_window_within_limits",),
        "a composed goal needs a whole window of baseline before it counts",
    ),
    Mutant(
        "compose-hourly",
        "goals",
        "goals.py",
        "COMPOSE_EVERY_MS: Final[int] = 86_400_000",
        "COMPOSE_EVERY_MS: Final[int] = 3_600_000",
        (f"{_GRAMMAR}::test_a_project_is_asked_to_compose_at_most_once_a_day",),
        "a project is asked to compose goals at most once a day",
    ),
    Mutant(
        "compose-from-nine-runs",
        "goals",
        "goals.py",
        "COMPOSE_FROM: Final[int] = 10",
        "COMPOSE_FROM: Final[int] = 9",
        (f"{_GRAMMAR}::test_a_project_is_asked_to_compose_from_10_settled_runs",),
        "a project is asked to compose goals only from 10 settled runs",
    ),
    Mutant(
        "compose-from-eleven-runs",
        "goals",
        "goals.py",
        "COMPOSE_FROM: Final[int] = 10",
        "COMPOSE_FROM: Final[int] = 11",
        (f"{_GRAMMAR}::test_a_project_is_asked_to_compose_from_10_settled_runs",),
        "a project with 10 settled runs is asked to compose goals",
    ),
    Mutant(
        "waiting-past-14-days",
        "goals",
        "goals.py",
        "WAIT_MS: Final[int] = record.REST_MS",
        "WAIT_MS: Final[int] = 2 * record.REST_MS",
        (f"{_GRAMMAR}::test_a_composed_goal_waits_14_days_for_the_seal",),
        "a composed goal waits 14 days for the seal at most",
    ),
    Mutant(
        "folder-deepest-only",
        "goals",
        "goals.py",
        "        for end in range(1, len(parts) + 1):\n",
        "        for end in range(len(parts), len(parts) + 1):\n",
        (f"{_GRAMMAR}::test_a_folder_holds_every_run_that_changed_a_file_under_it",),
        "a folder holds every run that changed a file under it, at any depth",
    ),
    Mutant(
        "folder-counts-the-file",
        "goals",
        "goals.py",
        '.strip("/").split("/")[:-1]',
        '.strip("/").split("/")',
        (f"{_GRAMMAR}::test_a_folder_holds_every_run_that_changed_a_file_under_it",),
        "a changed file is under its folders, never a folder itself",
    ),
    Mutant(
        "folder-one-separator",
        "goals",
        "goals.py",
        'str(path).replace("\\\\", "/")',
        "str(path)",
        (f"{_GRAMMAR}::test_a_folder_holds_every_run_that_changed_a_file_under_it",),
        "a folder is the same folder whatever the path separator",
    ),
    Mutant(
        "listed-cut",
        "goals",
        "goals.py",
        "            shown.append(item)\n    return shown\n",
        "            shown.append(item)\n    return shown[:12]\n",
        (f"{_GRAMMAR}::test_the_model_is_told_every_bet_it_may_not_take_however_many",),
        "the model is told every subject and metric it may not take",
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

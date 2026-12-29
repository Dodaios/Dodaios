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
git repositories, ``test_capabilities.py`` and ``test_reachable.py``. Neither
is the opportunity round (``opportunities.py``, area ``opportunities``), judged
by ``test_opportunities.py``.

Feature bets (``bets.py``) are judged by their own tests (area ``bets``),
``test_bets.py``: the stages on ``folio.db`` and one bet end to end on a project
that is not on GitHub, with real git and the scripted coding agent.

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
    "tests/unit/folio/test_opportunities.py",
    "tests/unit/folio/test_folio_learning.py",
    "tests/unit/folio/test_bets.py",
    "tests/unit/folio/test_taste.py",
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
#: The page's own record rules: which runs and sources the page carries.
_LEARNING = "tests/unit/folio/test_folio_learning.py"
#: Feature bets (``bets.py``): their own tests, on ``folio.db`` and once end to end.
_BETS = "tests/unit/folio/test_bets.py"
#: Folio's taste in bets (#2361): the record per cell, its rests, the ranking, the lot and
#: the resemblance check, on ``folio.db`` and on a real round; and the planted person.
_TASTE = "tests/unit/folio/test_taste.py"


@dataclass(frozen=True)
class Mutant:
    """One planted fault: ``find`` (exactly once in ``file``) becomes ``replace``."""

    name: str
    #: ``choice``, ``record``, ``goals``, ``lessons``, ``judge``, ``map`` (the capability map)
    #: ``opportunities`` (the opportunity round), ``bets`` (feature bets) or ``taste`` (what
    #: the person's decisions on bets teach the round).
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
        "        if again:",
        "        if False:",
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
        "max_tokens=CHECK_BASE_TOKENS + CHECK_TOKENS_PER_PAIR * len(batch) * len(limits),",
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
        "            if distance < MIN_DISTANCE:",
        "            if distance < 0:",
        (f"{_OPPS}::test_a_candidate_that_restates_a_capability_is_dropped_as_a_duplicate",),
        "a candidate that restates an existing capability is dropped as a duplicate",
    ),
    Mutant(
        "stale-capability-counts",
        "opportunities",
        "opportunities.py",
        '            if found.entry.state == "current"',
        "            if True",
        (f"{_OPPS}::test_a_capability_the_project_lost_is_not_a_duplicate",),
        "a stale entry is a capability the project lost and does not count",
    ),
    Mutant(
        "earlier-candidates-forgotten",
        "opportunities",
        "opportunities.py",
        "        compared = [(row.id, row.job) for row in earlier]",
        "        compared = []",
        (f"{_OPPS}::test_a_candidate_that_restates_a_capability_is_dropped_as_a_duplicate",),
        "a candidate near an earlier candidate is a duplicate",
    ),
    Mutant(
        "top-without-spread",
        "opportunities",
        "opportunities.py",
        "        used.add(_cell(best))\n",
        "",
        (f"{_OPPS}::test_spread_comes_first_and_no_two_top_candidates_share_a_source_and_move",),
        "no two of the top candidates come from the same source and move",
    ),
    Mutant(
        "nearer-ranks-first",
        "opportunities",
        "opportunities.py",
        "                -c.distance,",
        "                0,",
        (f"{_OPPS}::test_spread_comes_first_and_no_two_top_candidates_share_a_source_and_move",),
        "among equals the more distant ranks first",
    ),
    Mutant(
        "more-than-three",
        "opportunities",
        "opportunities.py",
        "    for slot in range(PASS_ON):\n",
        "    for slot in range(PASS_ON + 1):\n",
        (f"{_OPPS}::test_at_most_three_go_on_and_the_bets_read_them_best_first",),
        "at most three candidates of a round go on to become bets",
    ),
    Mutant(
        "chosen-from-every-round",
        "opportunities",
        "opportunities.py",
        'states=("chosen",), round_id=str(last.get("id") or ""))\n    return [row.to_json()',
        'states=("chosen",))\n    return [row.to_json()',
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
        'conn.execute("DELETE FROM meta WHERE key = ?", (_META_RETRY + summary["project"],))',
        'conn.execute("SELECT 1")',
        (
            f"{_OPPS}::test_a_seat_that_stops_answering_half_way_stores_nothing_and_the_round_waits",
            # With drafting (#2361) a finished pass also ends the wait; the round's own end
            # still matters when its drafting has no seat: the count begins again.
            f"{_TASTE}::test_a_round_that_finishes_ends_the_wait_even_when_its_drafting_then_has_no_seat",
        ),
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
        "            if last and not plain(verdicts, len(limits)):",
        "            if False:",
        (f"{_OPPS}::test_a_judgement_that_cannot_be_read_is_not_a_round_and_its_ideas_come_again",),
        "a judgement that cannot be read is not a round: nothing is stored and it runs again",
    ),
    Mutant(
        "unreadable-judgement-not-asked-again",
        "opportunities",
        "opportunities.py",
        "            if last and not plain(verdicts, len(limits)):",
        "            if not plain(verdicts, len(limits)):",
        (f"{_OPPS}::test_a_judgement_that_cannot_be_read_is_not_a_round_and_its_ideas_come_again",),
        "a judgement that cannot be read is asked once more",
    ),
    Mutant(
        "unjudged-is-an-earlier-idea",
        "opportunities",
        "opportunities.py",
        'if row.reason.get("code") != "unjudged"',
        "if True",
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
        '            " ORDER BY created_ms DESC, n LIMIT ?",',
        '            " ORDER BY created_ms ASC, n LIMIT ?",',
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
        'state="superseded", note="taken back"',
        'note="taken back"',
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
        '            "code": "shelved",\n            "branch": str(proto.get("branch") or ""),\n',
        '            "code": "shelved",\n',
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
        "    if stamp < deadline:\n        last = ",
        "    if True:\n        last = ",
        (f"{_BETS}::test_the_last_day_is_always_read",),
        "git is asked at most once an hour; its last day is always read",
    ),
    Mutant(
        "bet-trial-never-merges",
        "bets",
        "bets.py",
        "    if proposal is not None and proposal.source =="
        ' SOURCE and proposal.kind == KINDS["prototype"]:\n',
        "    if proposal is not None and proposal.source == SOURCE:\n",
        (
            f"{_BETS}::test_only_a_prototype_is_refused_a_merge",
            f"{_BETS}::test_a_trial_is_approved_and_merged_in_mode_one",
        ),
        "the trial merges like any other change of the project's mode; only a prototype never",
    ),
    Mutant(
        "bet-sealed-counted",
        "bets",
        "bets.py",
        "        if proposal is not None and not proposal.sealed:\n",
        "        if proposal is not None:\n",
        (f"{_BETS}::test_what_the_person_sealed_is_not_counted",),
        "what the person sealed, a bet's work included, is not self-started and is not counted",
    ),
    Mutant(
        "bet-runs-outside-the-window",
        "bets",
        "bets.py",
        "if run.started_ms >= since]",
        "if run.started_ms >= 0]",
        (f"{_BETS}::test_the_shares_are_held_over_seven_days",),
        "the next self-started run comes from the share furthest behind over the last 7 days",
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
        '            _decided(bet, "end", stamp)\n        '
        "    _queue_removal(store, bet, run, stamp, say)\n",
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
        "        _charter_check(bet.case, in_force, passed=True)\n"
        "        prototype = _prototype_ready",
        "        prototype = _prototype_ready",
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
        "bet-charter-silence-allows",
        "bets",
        "bets.py",
        '        return "bet_service_not_allowed"\n',
        '        return ""\n',
        (f"{_BETS}::test_a_service_needs_the_charter_and_a_limit_that_names_it_refuses",),
        "the charter decides: a service it does not name is not allowed",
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
        "        there = _branch_there(folder, branch)\n",
        "        there = bool(branch)\n",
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
        "bets.py",
        '        if pull.state == "OPEN":\n',
        '        if pull.state == "NEVER":\n',
        (
            f"{_BETS}::test_a_prototype_kept_on_github_has_its_pull_request_closed_once_its_run"
            "_stopped",
        ),
        "when the person moves on, a prototype's pull request is closed",
    ),
    Mutant(
        "bet-prototype-closed-while-in-review",
        "bets",
        "bets.py",
        '    store.save_run(run, state="stopped", stage="done",'
        ' note=f"prototype kept on {branch}")\n'
        '    store.update_proposal(run.proposal, state="superseded")\n'
        "    await _close_pull(deps, data)\n",
        "    await _close_pull(deps, data)\n"
        '    store.save_run(run, state="stopped", stage="done",'
        ' note=f"prototype kept on {branch}")\n'
        '    store.update_proposal(run.proposal, state="superseded")\n',
        (
            f"{_BETS}::test_a_prototype_kept_on_github_has_its_pull_request_closed_once_its_run"
            "_stopped",
        ),
        "a prototype's run is stopped before its pull request is closed, so its branch stays",
    ),
    Mutant(
        "bet-prototype-settled-after-it-stopped",
        "bets",
        "review.py",
        '    if held is not None and held.state not in ("review", "building"):\n        return',
        "    if False:\n        return",
        (f"{_BETS}::test_a_prototype_kept_for_the_trial_is_never_settled_as_closed",),
        "a prototype kept for the trial keeps its branch: a stale pass settles nothing",
    ),
    # ------------------------------------------------------------ taste (#2361)
    Mutant(
        "taste-rests-after-two",
        "taste",
        "record.py",
        "    streak = since_kept[:BET_REST_AFTER]\n    if len(streak) < BET_REST_AFTER or",
        "    streak = since_kept[:2]\n    if len(streak) < 2 or",
        (
            f"{_TASTE}::test_three_turned_down_cases_in_a_row_rest_the_cell_and_a_kept_bet_ends_the_rest",
        ),
        "three cases turned down in a row rest the cell",
    ),
    Mutant(
        "taste-rests-after-one",
        "taste",
        "record.py",
        "BET_REST_AFTER: Final[int] = REST_AFTER\n",
        "BET_REST_AFTER: Final[int] = 1\n",
        (f"{_SCENARIOS}::test_a_resting_cell_gets_no_slot_and_the_reasons_are_kept_word_for_word",),
        "three cases turned down in a row rest the cell, by the person's own decisions",
    ),
    Mutant(
        "taste-kept-bet-leaves-the-rest",
        "taste",
        "record.py",
        "    newest_kept = cell.kept_ms[0] if cell.kept_ms else None\n",
        "    newest_kept = None\n",
        (
            f"{_TASTE}::test_three_turned_down_cases_in_a_row_rest_the_cell_and_a_kept_bet_ends_the_rest",
        ),
        "a kept bet of the cell ends its rest",
    ),
    Mutant(
        "taste-kept-bet-before-stops-the-rest",
        "taste",
        "record.py",
        "    if len(streak) < BET_REST_AFTER or any(outcome",
        "    if cell.kept_ms or len(streak) < BET_REST_AFTER or any(outcome",
        (f"{_TASTE}::test_a_bet_kept_before_the_three_no_does_not_stop_the_rest",),
        "only a bet kept after the rest began ends it",
    ),
    Mutant(
        "taste-kept-bet-does-not-start-the-count-again",
        "taste",
        "record.py",
        "    since_kept = [\n"
        "        entry for entry in cell.decided_cases"
        " if newest_kept is None or entry[2] > newest_kept\n"
        "    ]\n"
        "    streak = since_kept[:BET_REST_AFTER]\n",
        "    streak = cell.decided_cases[:BET_REST_AFTER]\n"
        "    if newest_kept is not None and streak and newest_kept > streak[0][2]:\n"
        "        return None\n",
        (
            f"{_TASTE}::test_three_turned_down_cases_in_a_row_rest_the_cell_and_a_kept_bet_ends_the_rest",
        ),
        "a kept bet starts the count of turned-down cases again",
    ),
    Mutant(
        "taste-rest-never-runs-out",
        "taste",
        "record.py",
        '    if now >= until:\n        return None\n    return {\n        "since_ms": since,',
        '    return {\n        "since_ms": since,',
        (
            f"{_TASTE}::test_three_turned_down_cases_in_a_row_rest_the_cell_and_a_kept_bet_ends_the_rest",
            f"{_TASTE}::test_a_bet_kept_before_the_three_no_does_not_stop_the_rest",
        ),
        "a cell rests for 28 days from its third no",
    ),
    Mutant(
        "taste-kept-bets-not-counted",
        "taste",
        "record.py",
        "        return self.taken + self.further + self.fruitful + self.kept - self.withdrawn\n",
        "        return self.taken + self.further + self.fruitful - self.withdrawn\n",
        (
            f"{_TASTE}::test_the_counts_per_cell_follow_each_bet_to_its_end",
            f"{_TASTE}::test_ranking_prefers_few_decided_cases_and_kept_bets_and_skips_a_resting_cell",
        ),
        "a cell's points count its kept bets",
    ),
    Mutant(
        "taste-removed-trial-earns-points",
        "taste",
        "record.py",
        "        return self.taken + self.further + self.fruitful + self.kept - self.withdrawn\n",
        "        return self.taken + self.further + self.fruitful + self.kept\n",
        (
            f"{_TASTE}::test_a_trial_removed_for_want_of_use_earns_its_cell_nothing",
            f"{_TASTE}::test_the_counts_per_cell_follow_each_bet_to_its_end",
        ),
        "a trial removed for want of use earns its cell nothing",
    ),
    Mutant(
        "taste-untried-worth-nothing",
        "taste",
        "record.py",
        "UNTRIED_POINTS: Final[int] = 1\n",
        "UNTRIED_POINTS: Final[int] = 0\n",
        (
            f"{_TASTE}::test_ranking_prefers_few_decided_cases_and_kept_bets_and_skips_a_resting_cell",
        ),
        "a cell with few decided cases stands above one whose cases were turned down",
    ),
    Mutant(
        "taste-stepping-stone-not-fruitful",
        "taste",
        "record.py",
        "        fruitful=sum(1 for bet in own if bet.id in fruitful),\n",
        "        fruitful=0,\n",
        (f"{_TASTE}::test_a_prototype_a_later_bet_built_on_is_fruitful_and_a_kept_bet_names_it",),
        "a prototype a later bet built on counts as fruitful",
    ),
    Mutant(
        "taste-fruitful-also-further",
        "taste",
        "record.py",
        '        and first[0] == "taken"\n        and not taken_further(by_id[key])\n',
        '        and first[0] == "taken"\n',
        (
            f"{_TASTE}::test_only_a_stopped_prototype_a_later_bet_the_person_took_built_on_is_fruitful",
        ),
        "a prototype taken further counts as further, never also as fruitful",
    ),
    Mutant(
        "taste-fruitful-from-a-no",
        "taste",
        "record.py",
        '        and first[0] == "taken"\n        and not',
        "        and not",
        (
            f"{_TASTE}::test_only_a_stopped_prototype_a_later_bet_the_person_took_built_on_is_fruitful",
        ),
        "a case turned down before its prototype is never a stepping stone",
    ),
    Mutant(
        "taste-stones-of-a-no",
        "taste",
        "record.py",
        '        if decided is None or decided[0] != "taken":\n            continue\n',
        "        if decided is None:\n            continue\n",
        (
            f"{_TASTE}::test_only_a_stopped_prototype_a_later_bet_the_person_took_built_on_is_fruitful",
        ),
        "only a later bet the person took makes a stepping stone fruitful",
    ),
    Mutant(
        "taste-never-too-few",
        "taste",
        "record.py",
        '                "too_few": cell.decided < BET_TOO_FEW,\n',
        '                "too_few": False,\n',
        (f"{_TASTE}::test_the_counts_per_cell_follow_each_bet_to_its_end",),
        "with too few decided cases the API says so",
    ),
    Mutant(
        "taste-built-on-not-only-kept",
        "taste",
        "record.py",
        '            if titles[key].stage == "kept"\n',
        "",
        (f"{_TASTE}::test_a_prototype_a_later_bet_built_on_is_fruitful_and_a_kept_bet_names_it",),
        "a kept bet names the earlier bets it built on",
    ),
    Mutant(
        "taste-every-no-shown",
        "taste",
        "record.py",
        "    return found[: max(0, limit)]\n",
        "    return found\n",
        (f"{_TASTE}::test_a_round_is_shown_the_six_newest_no_and_no_more",),
        "a round is shown the person's 6 latest no's",
    ),
    Mutant(
        "taste-favours-what-was-turned-down",
        "taste",
        "opportunities.py",
        "        return (-record.taste(cell), cell.decided if cell else 0, place[id(row)])",
        "        return (record.taste(cell), cell.decided if cell else 0, place[id(row)])",
        (
            f"{_TASTE}::test_ranking_prefers_few_decided_cases_and_kept_bets_and_skips_a_resting_cell",
            f"{_SCENARIOS}::test_the_persons_planted_preference_is_learned_within_its_decisions",
        ),
        "the round passes on first the cell the person's decisions favour",
    ),
    Mutant(
        "taste-ranking-ignores-the-person",
        "taste",
        "opportunities.py",
        "        return (-record.taste(cell), cell.decided if cell else 0, place[id(row)])",
        "        return (0, 0, place[id(row)])",
        (f"{_SCENARIOS}::test_the_persons_planted_preference_is_learned_within_its_decisions",),
        "the person's decisions, not the order a candidate was written in, lift a cell",
    ),
    Mutant(
        "taste-resting-cell-chosen",
        "taste",
        "opportunities.py",
        "if _cell(row) not in used and _cell(row) not in resting]",
        "if _cell(row) not in used]",
        (
            f"{_TASTE}::test_ranking_prefers_few_decided_cases_and_kept_bets_and_skips_a_resting_cell",
            f"{_SCENARIOS}::test_a_resting_cell_gets_no_slot_and_the_reasons_are_kept_word_for_word",
        ),
        "no slot goes to a cell while it rests",
    ),
    Mutant(
        "taste-resting-not-marked",
        "taste",
        "opportunities.py",
        "            rests = known.resting.get(_cell(row))\n",
        "            rests = None\n",
        (
            f"{_TASTE}::test_a_round_marks_a_resting_cells_candidate_and_shows_a_draft_the_earlier_bets",
        ),
        "a resting cell's candidate says since when and until when it rests",
    ),
    Mutant(
        "taste-lot-every-other-slot",
        "taste",
        "opportunities.py",
        "    return place % LOT_EVERY == LOT_EVERY - 1\n",
        "    return place % 2 == 1\n",
        (
            f"{_TASTE}::test_the_drawn_slot_appears_one_time_in_three_over_seeded_rounds",
            f"{_SCENARIOS}::test_one_chosen_slot_in_three_goes_to_a_cell_drawn_by_lot",
        ),
        "one chosen slot in three goes to a cell drawn by lot",
    ),
    Mutant(
        "taste-no-lot",
        "taste",
        "opportunities.py",
        "        if lot_slot(shown + slot):\n",
        "        if False:\n",
        (
            f"{_TASTE}::test_the_drawn_slot_appears_one_time_in_three_over_seeded_rounds",
            f"{_SCENARIOS}::test_one_chosen_slot_in_three_goes_to_a_cell_drawn_by_lot",
        ),
        "one chosen slot in three goes to a cell drawn by lot",
    ),
    Mutant(
        "taste-lot-ignores-the-place",
        "taste",
        "opportunities.py",
        '    luck = random.Random(f"{LOT_SEED}:{project}:{place}")',
        '    luck = random.Random(f"{LOT_SEED}:{project}")',
        (f"{_TASTE}::test_the_lot_gives_every_open_cell_the_same_chance_slot_by_slot",),
        "the lot draws each open cell as likely, seeded with the slot's place",
    ),
    Mutant(
        "taste-resemblance-unchecked",
        "taste",
        "opportunities.py",
        "        if reason is None:\n            reason = unaddressed(candidate, known.turned)\n",
        "",
        (
            f"{_TASTE}::test_a_candidate_resembling_a_turned_down_case_without_addressing_it_is_dropped",
        ),
        "a candidate that resembles a turned-down case without saying how it differs is dropped",
    ),
    Mutant(
        "taste-reshaped-unchecked",
        "taste",
        "opportunities.py",
        "            if row.reshaped_from:\n"
        "                refusal = unaddressed(row, known.turned)\n"
        "                if refusal is not None:\n"
        '                    row.state, row.reason = "refused", refusal\n'
        "                    continue\n",
        "",
        (f"{_TASTE}::test_a_reshaped_candidate_resembling_a_turned_down_case_is_refused_too",),
        "a reshaped candidate is checked against the turned-down cases again",
    ),
    Mutant(
        "taste-resemblance-too-strict",
        "taste",
        "opportunities.py",
        "RESEMBLES: Final[float] = 0.4\n",
        "RESEMBLES: Final[float] = 0.95\n",
        (
            f"{_TASTE}::test_resemblance_is_by_words_and_a_sentence_for_another_case_does_not_count",
            f"{_TASTE}::test_a_candidate_resembling_a_turned_down_case_without_addressing_it_is_dropped",
        ),
        "a candidate resembling a turned-down case by words is checked",
    ),
    Mutant(
        "taste-resemblance-by-one-word",
        "taste",
        "opportunities.py",
        "RESEMBLES_SHARED: Final[int] = 2\n",
        "RESEMBLES_SHARED: Final[int] = 1\n",
        (f"{_TASTE}::test_resemblance_is_by_words_and_a_sentence_for_another_case_does_not_count",),
        "one word in common is no resemblance",
    ),
    Mutant(
        "taste-resemblance-title-only",
        "taste",
        "opportunities.py",
        '            likeness(job, str(case.get("job") or "")),\n',
        "            0.0,\n",
        (
            f"{_TASTE}::test_resemblance_is_by_words_and_a_sentence_for_another_case_does_not_count",
            f"{_TASTE}::test_a_case_drafted_from_a_candidate_is_resembled_on_its_own_whatever_else_was_turned_down",
        ),
        "a candidate is checked against a case's title and the job it was drafted from",
    ),
    Mutant(
        "taste-turned-down-without-its-job",
        "taste",
        "opportunities.py",
        '        {**row, "job": links.get(str(row["opportunity"]), ("", "", ""))[2]}\n',
        '        {**row, "job": ""}\n',
        (
            f"{_TASTE}::test_a_case_drafted_from_a_candidate_is_resembled_on_its_own_whatever_else_was_turned_down",
        ),
        "a candidate is checked against the job a turned-down case was drafted from",
    ),
    Mutant(
        "taste-resemblance-weighed-by-the-other-cases",
        "taste",
        "opportunities.py",
        "    found: list[tuple[int, Mapping[str, Any], float]] = []\n"
        "    for number, case in enumerate(turned, 1):\n"
        "        score = max(\n",
        "    found: list[tuple[int, Mapping[str, Any], float]] = []\n"
        "    texts = [(str(n), str(c.get(k) or '')) for n, c in enumerate(turned, 1)"
        " for k in ('title', 'job') if c.get(k)]\n"
        "    best: dict[int, float] = {}\n"
        "    for key, _text, got in scores(job, texts):\n"
        "        best[int(key)] = max(best.get(int(key), 0.0), got)\n"
        "    for number, case in enumerate(turned, 1):\n"
        "        score = best.get(number, 0.0) or 0.0 * max(\n",
        (
            f"{_TASTE}::test_a_case_drafted_from_a_candidate_is_resembled_on_its_own_whatever_else_was_turned_down",
        ),
        "whether a candidate resembles a case never depends on the other cases turned down",
    ),
    Mutant(
        "taste-no-shown-to-the-round",
        "taste",
        "opportunities.py",
        "        for number, case in enumerate(known.turned, 1)\n",
        "        for number, case in enumerate(known.turned[:0], 1)\n",
        (
            f"{_TASTE}::test_a_candidate_resembling_a_turned_down_case_without_addressing_it_is_dropped",
            f"{_SCENARIOS}::test_a_resting_cell_gets_no_slot_and_the_reasons_are_kept_word_for_word",
        ),
        "the round is shown the person's latest no's with their reasons",
    ),
    Mutant(
        "taste-reason-trimmed",
        "taste",
        "bets.py",
        '    return raw if raw.strip() else ""\n',
        "    return raw.strip()\n",
        (
            f"{_TASTE}::test_the_persons_reason_is_kept_word_for_word_and_a_too_long_one_is_refused",
            f"{_SCENARIOS}::test_a_resting_cell_gets_no_slot_and_the_reasons_are_kept_word_for_word",
        ),
        "the person's reason for a no is kept word for word",
    ),
    Mutant(
        "taste-draft-without-earlier-bets",
        "taste",
        "bets.py",
        '        "earlier": await asyncio.to_thread(_earlier_bets, store, project.key),\n',
        '        "earlier": [],\n',
        (
            f"{_TASTE}::test_a_round_marks_a_resting_cells_candidate_and_shows_a_draft_the_earlier_bets",
        ),
        "a drafted case may name the earlier bets it builds on",
    ),
    Mutant(
        "taste-drafts-past-the-room",
        "taste",
        "opportunities.py",
        "        for row in chosen[: max(0, room)]:\n",
        "        for row in chosen:\n",
        (f"{_TASTE}::test_a_round_drafts_cases_from_what_it_chose_best_first_while_there_is_room",),
        "a round drafts cases while fewer than three wait",
    ),
    Mutant(
        "taste-owed-cases-forgotten",
        "taste",
        "opportunities.py",
        "        owed = await asyncio.to_thread(undrafted, self.store, project.key)\n",
        "        owed: list[Candidate] = []\n",
        (
            f"{_TASTE}::test_drafting_cut_off_half_way_keeps_the_chosen_and_drafts_them_on_a_later_pass",
            f"{_TASTE}::test_no_seat_answering_half_way_through_drafting_waits_and_then_drafts_the_rest",
        ),
        "chosen candidates a drafting left are drafted on a later pass",
    ),
    Mutant(
        "taste-no-written-past-a-go",
        "taste",
        "bets.py",
        "    with lock:\n"
        "        bet = _bet_or_refuse(store, bet_id)\n"
        '        if bet.stage != "case":\n'
        '            raise Refused("bet_not_a_case")\n'
        '        _decided(bet, "drop"',
        "    with type(lock)():\n"
        "        bet = _bet_or_refuse(store, bet_id)\n"
        '        if bet.stage != "case":\n'
        '            raise Refused("bet_not_a_case")\n'
        '        _decided(bet, "drop"',
        (f"{_TASTE}::test_a_no_at_the_case_never_overwrites_a_go_that_came_in_between",),
        "the person's no and go at a case never overwrite each other",
    ),
    Mutant(
        "taste-stop-written-past-a-trial",
        "taste",
        "bets.py",
        "    with lock:\n"
        "        bet = _bet_or_refuse(store, bet_id)\n"
        '        if bet.stage != "prototype":\n'
        '            raise Refused("bet_not_a_prototype")\n'
        '        proto = bet.data.get("prototype") or {}\n',
        "    with type(lock)():\n"
        "        bet = _bet_or_refuse(store, bet_id)\n"
        '        if bet.stage != "prototype":\n'
        '            raise Refused("bet_not_a_prototype")\n'
        '        proto = bet.data.get("prototype") or {}\n',
        (f"{_TASTE}::test_stopping_a_prototype_never_overwrites_a_trial_started_in_between",),
        "stopping a prototype never overwrites a trial the person started",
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

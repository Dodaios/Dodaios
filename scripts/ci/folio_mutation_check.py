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
    "tests/unit/folio/test_folio_decisions.py",
    "tests/unit/folio/test_folio_policy",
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
#: The scenario that replays the decision log (#2347).
_REPLAY = f"{_SCENARIOS}::test_replaying_the_decision_log_reproduces_every_recorded_choice"
#: Folio's policy: its limits, its gate and its learner (#2355), and the same in the world.
_POLICY = "tests/unit/folio/test_folio_policy.py"
_POLICY_WORLD = "tests/unit/folio/test_folio_policy_world.py"
#: The running app runs the learning round of Folio's rules, and only while allowed.
_POLICY_WIRING = "tests/unit/folio/test_folio_policy_wiring.py"


@dataclass(frozen=True)
class Mutant:
    """One planted fault: ``find`` (exactly once in ``file``) becomes ``replace``."""

    name: str
    #: ``choice``, ``record``, ``goals``, ``lessons``, ``judge``, ``policy`` (Folio's own rules
    #: and their gate) or ``map`` (the capability map).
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
        "best = min(pool, key=lambda c: c.rank(rules))",
        "best = max(pool, key=lambda c: c.rank(rules))",
        (f"{_HARNESS}::test_the_frozen_rule_is_the_rule_on_main",),
        "the cell with the fewest settled runs first",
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
        '"outcomes": "".join(_LETTERS[name] for name in self.outcomes),',
        '"outcomes": "".join(_LETTERS[name] for name in reversed(self.outcomes)),',
        (_REPLAY,),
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
    # ------------------------------------------------------------ policy (#2355)
    Mutant(
        "shipped-order-swapped",
        "policy",
        "choice.py",
        'return self.settled if name == "fewest" else self.uncertainty',
        'return self.uncertainty if name == "fewest" else self.settled',
        (f"{_POLICY}::test_with_nothing_learned_the_choice_is_the_rule_as_it_stood",),
        "with nothing learned, the choice is the rule as it stood",
    ),
    Mutant(
        "guardrail-off",
        "policy",
        "policy.py",
        "return self.rule_mastered > self.reference_mastered",
        "return False",
        (
            f"{_POLICY}::test_a_policy_that_games_the_metric_is_refused",
            f"{_POLICY_WORLD}::test_a_policy_that_games_the_metric_is_refused_in_the_world",
        ),
        "a policy that starts work the fixed rule has mastered is refused",
    ),
    Mutant(
        "guardrail-by-the-candidate",
        "policy",
        "policy.py",
        "return found is not None and FIXED.mastered(found.outcomes)",
        "return found is not None and rules.mastered(found.outcomes)",
        (
            f"{_POLICY}::test_the_guardrail_counts_mastered_by_the_fixed_rule_whatever_the_candidate_says",
        ),
        "the guardrail's idea of mastered is the fixed rule's, never the candidate's",
    ),
    Mutant(
        "gate-lets-in-the-unsure",
        "policy",
        "policy.py",
        "if low <= 0.0:",
        "if low < -1.0:",
        (f"{_POLICY}::test_a_candidate_that_does_not_beat_the_fixed_rule_is_not_let_in",),
        "a candidate is let in only when the range lies above zero",
    ),
    Mutant(
        "gate-sees-the-practice-half",
        "policy",
        "policy.py",
        'return [d for d in decisions if split_of(d.run) == "gate"]',
        "return list(decisions)",
        (f"{_POLICY}::test_only_the_gate_half_of_the_decisions_drawn_by_lot_is_counted",),
        "the gate counts only its own half of the decisions, never the learner's",
    ),
    Mutant(
        "rule-picks-counted",
        "policy",
        "policy.py",
        "        if not decision.lot:\n            continue\n",
        "",
        (f"{_POLICY}::test_only_the_gate_half_of_the_decisions_drawn_by_lot_is_counted",),
        "only decisions drawn by lot are counted",
    ),
    Mutant(
        "goal-band-unlimited",
        "policy",
        "policy.py",
        "if not target * look < opened * window:",
        "if False:",
        (f"{_POLICY}::test_limits_between_values_refuse_a_goal_met_by_moving_its_band",),
        "a goal always asks for better than what opened it",
    ),
    Mutant(
        "unmeasurable-setting-allowed",
        "policy",
        "policy.py",
        "if not setting.replayed:",
        "if False:",
        (f"{_POLICY}::test_the_gate_check_refuses_what_could_name_the_yardstick",),
        "a value the decision log cannot measure is refused",
    ),
    Mutant(
        "value-may-carry-more",
        "policy",
        "policy.py",
        'set(data) != {"base", "value"}',
        '"value" not in data',
        (f"{_POLICY}::test_the_gate_check_refuses_what_could_name_the_yardstick",),
        "a stored value holds its value and its base, and nothing else",
    ),
    Mutant(
        "trial-on-old-decisions",
        "policy",
        "policy.py",
        "since = [d for d in log_ if d.n > _since(change.id, registry)]",
        "since = list(log_)",
        (
            f"{_POLICY}::test_a_better_candidate_goes_on_trial_and_is_kept_on_new_decisions",
            f"{_POLICY}::test_a_trial_that_does_not_hold_on_new_decisions_is_taken_back",
        ),
        "a value on trial is kept or taken back on new decisions only",
    ),
    Mutant(
        "update-not-rechecked",
        "policy",
        "policy.py",
        'updated = bool(last.get("app")) and last.get("app") != app',
        "updated = False",
        (f"{_POLICY}::test_a_value_in_effect_is_judged_again_after_an_app_update",),
        "after an app update every value in effect is judged again",
    ),
    Mutant(
        "learner-ignores-the-lock",
        "policy",
        "policy.py",
        "if not setting.replayed or registry.is_locked(_surface(), setting.name):",
        "if not setting.replayed:",
        (
            f"{_POLICY}::test_the_person_can_undo_and_lock_a_value_on_trial",
            f"{_POLICY}::test_the_learner_leaves_a_locked_setting_alone",
        ),
        "the learner leaves a value the person locked alone",
    ),
    Mutant(
        "learner-proposes-gaming",
        "policy",
        "policy.py",
        "if tally.guard_fell or gain <= 0:",
        "if gain <= 0:",
        (f"{_POLICY}::test_the_learner_never_proposes_a_value_that_games_the_metric",),
        "the learner never proposes a value that starts mastered work",
    ),
    Mutant(
        "gate-ignores-in-effect",
        "policy",
        "policy.py",
        "        if ahead.rule_clean < ahead.reference_clean:\n",
        "        if False:\n",
        (f"{_POLICY}::test_the_gate_lets_in_nothing_behind_the_policy_in_effect",),
        "a candidate behind the policy in effect is never let in",
    ),
    Mutant(
        "gate-check-against-defaults",
        "policy",
        "policy.py",
        "    return current().with_value(name, value_of(text))\n",
        "    return Policy.of({name: value_of(text)})\n",
        (
            f"{_POLICY}::test_the_gate_check_reads_the_limits_between_values_against_the_policy_in_effect",
            f"{_POLICY}::test_a_step_from_the_policy_in_effect_waits_for_its_measurement",
        ),
        "the gate checks a value against the policy in effect, the same as the learner",
    ),
    Mutant(
        "unknown-ends-counted",
        "policy",
        "policy.py",
        "        if decision.outcome not in record.OUTCOMES:\n            continue\n",
        "",
        (f"{_POLICY}::test_runs_that_have_not_ended_count_for_nothing",),
        "only a run with a known end counts toward a measurement",
    ),
    Mutant(
        "trial-guard-off",
        "policy",
        "policy.py",
        '    if tally.guard_fell:\n        return found("reject", "on new decisions it would',
        '    if False:\n        return found("reject", "on new decisions it would',
        (f"{_POLICY}::test_a_trial_is_taken_back_when_the_guardrail_falls_on_new_decisions",),
        "a value on trial is taken back as soon as the guardrail falls on new decisions",
    ),
    Mutant(
        "trial-reject-on-worse-off",
        "policy",
        "policy.py",
        '    if high < 0.0:\n        return found("reject", "on new decisions its runs',
        '    if False:\n        return found("reject", "on new decisions its runs',
        (f"{_POLICY}::test_a_trial_clearly_worse_is_taken_back_before_its_count_is_full",),
        "a value on trial is taken back as soon as it is clearly worse",
    ),
    Mutant(
        "trial-never-ends-by-count",
        "policy",
        "policy.py",
        '    if tally.decisions < TRIAL_DECISIONS:\n        return found("undecided"',
        '    if True:\n        return found("undecided"',
        (
            f"{_POLICY}::test_a_trial_behind_after_its_count_is_taken_back",
            f"{_POLICY}::test_a_trial_ahead_after_its_count_is_kept_though_not_certain",
        ),
        "a trial the range has not settled ends after its stated number of new decisions",
    ),
    Mutant(
        "trial-keeps-worse",
        "policy",
        "policy.py",
        "    if tally.rule_clean > tally.reference_clean:\n",
        "    if True:\n",
        (
            f"{_POLICY}::test_a_trial_behind_after_its_count_is_taken_back",
            f"{_POLICY}::test_a_trial_that_showed_nothing_is_taken_back",
        ),
        "after its count a trial is kept only when it merged as built more often than the fixed",
    ),
    Mutant(
        "trial-keeps-on-nothing",
        "policy",
        "policy.py",
        "    if tally.rule_clean > tally.reference_clean:\n",
        "    if tally.rule_clean >= tally.reference_clean:\n",
        (f"{_POLICY}::test_a_trial_that_showed_nothing_is_taken_back",),
        "a trial that showed nothing is taken back, never kept on zero evidence",
    ),
    Mutant(
        "trial-ignores-the-rules-without-it",
        "policy",
        "policy.py",
        "    behind = without is not None and alone.rule_clean < alone.reference_clean\n",
        "    behind = False\n",
        (
            f"{_POLICY}::test_a_trial_is_judged_against_the_rules_without_it",
            f"{_POLICY}::test_a_trial_behind_the_rules_without_it_is_never_kept",
        ),
        "a value on trial is never kept while the rules do worse with it than without it",
    ),
    Mutant(
        "trial-worse-than-without-waits",
        "policy",
        "policy.py",
        "    if without is not None and alone_high < 0.0:\n",
        "    if False:\n",
        (
            f"{_POLICY}::test_a_trial_is_judged_against_the_rules_without_it",
            f"{_POLICY}::test_a_value_on_trial_that_makes_the_rules_worse_than_without_it_is_taken_back",
            f"{_POLICY}::test_a_trial_clearly_worse_than_the_rules_without_it_is_taken_back_at_once",
        ),
        "a value on trial clearly worse than the rules without it is taken back at once",
    ),
    Mutant(
        "recheck-oldest-first",
        "policy",
        "policy.py",
        "    for listed in reversed(_ours(registry, (State.TRIAL, State.LIVE))):\n",
        "    for listed in _ours(registry, (State.TRIAL, State.LIVE)):\n",
        (
            f"{_POLICY}::test_after_an_app_update_the_value_that_hurts_is_taken_back_not_the_oldest",
            f"{_POLICY}::test_after_an_app_update_a_value_built_on_another_is_judged_before_it",
        ),
        "after an app update the learned values are judged again the newest first",
    ),
    Mutant(
        "recheck-judges-the-whole-policy",
        "policy",
        "policy.py",
        "    alone = compare(candidate, without, pool) if without is not None else tally\n",
        "    alone = tally\n",
        (f"{_POLICY}::test_after_an_app_update_the_value_that_hurts_is_taken_back_not_the_oldest",),
        "a recheck judges each value with and without itself, never the whole policy alone",
    ),
    Mutant(
        "dormant-trial-kept",
        "policy",
        "policy.py",
        "    if rests and change.state is State.TRIAL:\n",
        "    if False:\n",
        (
            f"{_POLICY}::test_a_value_with_no_effect_in_this_version_is_shown_resting_and_its_trial_ends",
        ),
        "a value on trial with no effect in this version is taken back: nothing could measure it",
    ),
    Mutant(
        "skip-declined-forgotten",
        "policy",
        "policy.py",
        "        if _moved_ms(registry, change) >= now - SKIP_MS:\n",
        "        if False:\n",
        (
            f"{_POLICY}::test_a_value_declined_after_waiting_is_left_out_for_a_month_from_its_decline",
            f"{_POLICY}::test_a_value_the_person_took_back_is_not_proposed_again_for_a_month",
        ),
        "a value turned down or taken back is not proposed again for a month",
    ),
    Mutant(
        "skip-counted-from-proposal",
        "policy",
        "policy.py",
        "    moved = change.updated_ms\n",
        "    return change.created_ms\n",
        (
            f"{_POLICY}::test_a_value_declined_after_waiting_is_left_out_for_a_month_from_its_decline",
        ),
        "the month a declined value is left out counts from its decline, not its proposal",
    ),
    Mutant(
        "skip-ignores-taken-back",
        "policy",
        "policy.py",
        "        states=(State.BLOCKED, State.REVERTED), by_move=True, limit=2000\n",
        "        states=(State.BLOCKED,), by_move=True, limit=2000\n",
        (
            f"{_POLICY}::test_a_value_the_person_took_back_is_not_proposed_again_for_a_month",
            f"{_POLICY}::test_a_value_its_trial_took_back_is_not_proposed_again_in_the_same_round",
        ),
        "a value the person or its trial took back is not proposed again for a month",
    ),
    Mutant(
        "lock-freezes-the-learner",
        "policy",
        "policy.py",
        " and not locks.covers(c.surface, c.target) for c in busy)\n",
        " for c in busy)\n",
        (f"{_POLICY}::test_a_value_the_person_locked_on_trial_does_not_stop_the_learner",),
        "a value the person locked on trial does not stop the learner",
    ),
    Mutant(
        "learner-sees-gate-half",
        "policy",
        "policy.py",
        '    practice = [d for d in log_ if split_of(d.run) == "practice"]\n',
        "    practice = list(log_)\n",
        (f"{_POLICY}::test_the_learner_never_looks_at_the_gates_half",),
        "the learner picks on the practice half; the gate tests on the half no learner saw",
    ),
    Mutant(
        "learner-ignores-min",
        "policy",
        "policy.py",
        "    if sum(1 for d in practice if d.lot and d.known) < MIN_DECISIONS:\n",
        "    if False:\n",
        (f"{_POLICY}::test_the_learner_needs_enough_ended_decisions_of_its_own_half",),
        "the learner proposes nothing before its half holds enough ended decisions",
    ),
    Mutant(
        "learner-picks-worst",
        "policy",
        "policy.py",
        "            if best is None or (gain, -order) > (best[0], best[1]):\n",
        "            if best is None or (gain, -order) < (best[0], best[1]):\n",
        (f"{_POLICY}::test_the_learner_proposes_the_neighbour_that_did_best",),
        "the learner proposes the neighbour that did best on its half",
    ),
    Mutant(
        "sources-order-ignored",
        "policy",
        "choice.py",
        "        source = rules.source_rank(self.proposal.source)\n",
        "        source = SOURCE_ORDER.get(self.proposal.source, len(SOURCE_ORDER))\n",
        (f"{_POLICY}::test_a_learned_order_of_sources_changes_the_choice",),
        "a learned order of sources decides among equal kinds of work",
    ),
    Mutant(
        "calibration-band-strict",
        "policy",
        "policy.py",
        '        part["hit"] += int(abs(got - float(said)) <= CALIBRATION_CLOSE)\n',
        '        part["hit"] += int(abs(got - float(said)) < CALIBRATION_CLOSE)\n',
        (f"{_POLICY}::test_calibration_counts_goals_as_the_folio_page_does",),
        "a prediction within half a run of its result is right, as on the Folio page",
    ),
    Mutant(
        "calibration-counts-surroundings",
        "policy",
        "policy.py",
        '        if str(goal.reason.get("cause") or "") in _NOT_THE_BET:\n            continue\n',
        "",
        (f"{_POLICY}::test_calibration_counts_goals_as_the_folio_page_does",),
        "a miss the surroundings caused says nothing about the prediction",
    ),
    Mutant(
        "source-opens-above-look",
        "policy",
        "policy.py",
        "    if opened > look:\n",
        "    if False:\n",
        (f"{_POLICY}::test_a_source_goal_opens_only_on_what_it_looked_at",),
        "a source goal opens only on what it looked at",
    ),
    Mutant(
        "restale-never",
        "policy",
        "policy.py",
        'if e.status == "restale"} if store else set()\n',
        'if e.status == "restale" and False} if store else set()\n',
        (
            f"{_POLICY}::test_a_value_learned_against_another_default_is_judged_again_without_an_update",
        ),
        "a value learned against another default is judged again, the same app or not",
    ),
    Mutant(
        "rules-round-never-called",
        "policy",
        "loop.py",
        "        changed = self._learn_rules(stamp) or changed\n",
        "",
        (
            f"{_POLICY_WIRING}::test_folios_pass_runs_the_learning_round_and_says_when_a_value_moved",
        ),
        "Folio's pass runs the learning round of its rules",
    ),
    Mutant(
        "rules-round-not-stopped",
        "policy",
        "loop.py",
        ' or bool(night.paused()) or store.meta(META_PAUSED) == "1"\n',
        " or False\n",
        (
            f"{_POLICY_WIRING}::test_the_learning_round_never_runs_while_self_improvement_or_folio_is_stopped",
        ),
        "no learning round while self-improvement or Folio is stopped",
    ),
    Mutant(
        "rules-not-installed",
        "policy",
        "loop.py",
        "    _install_rules(Path(data_dir))\n",
        "",
        (f"{_POLICY_WIRING}::test_folio_reads_the_learned_values_of_its_data_folder_at_its_start",),
        "Folio reads the learned values of its data folder at its start",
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

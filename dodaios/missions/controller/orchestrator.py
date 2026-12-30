"""Controller.Orchestrator — THE HEART of Phase 6.

Wires together:
- MissionDecomposer -> MissionPlan (1..5 Steps)
- WorkerProtocol-Factory -> spawn per step in the worktree
- CriticRunner -> verdict per worker iteration
- ReflectionMemory -> episodic memory between iterations
- BudgetTracker -> cost discipline
- MissionManager -> state-machine transitions

Concurrency:
- `asyncio.TaskGroup` (Python 3.11+) + `asyncio.Semaphore(MAX_WORKERS)` —
  each step coroutine wraps try/except so that a single failing task does not
  trigger a full TaskGroup cancellation.
- State-machine transitions are serialised via `_state_lock` per mission so
  that parallel tasks do not interfere with each other.

State-machine model (simplified for MVP):
- Mission state: PENDING -> RUNNING -> CRITIQUING -> APPROVED|FAILED.
- Per-task iteration is tracked internally (not via the state machine); the
  mission-level state only reflects the coarse lifecycle.
"""
from __future__ import annotations

# The mixins in `orchestrator_parts` read this module's globals as `_o.<name>` at call
# time, and tests patch them here. An import written `X as X` is used only by a mixin.
import asyncio
import logging
import os as os
import re
import shutil as shutil
import subprocess
import tempfile as tempfile
import threading
import time
from collections.abc import Callable
from contextlib import suppress as suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Literal

from ...core.git_safe import keep_whole as keep_whole
from ...core.git_safe import person_git_prefix as person_git_prefix
from ...core.git_safe import unchecked_files as unchecked_files
from ...core.process_utils import NO_WINDOW_CREATIONFLAGS as NO_WINDOW_CREATIONFLAGS
from ...safety.bypass import as_ordered as as_ordered
from ...safety.bypass import handed_on as handed_on
from ...safety.bypass import joined as joined
from ...safety.bypass import mark_asks_first as mark_asks_first
from ...safety.stop_hold import stop_holds as stop_holds
from ..budget import BudgetExceeded, BudgetTracker
from ..capacity import CAPACITY_WAIT_REASON_VALUES as CAPACITY_WAIT_REASON_VALUES
from ..capacity import MAX_REVIEW_RETRIES as MAX_REVIEW_RETRIES
from ..capacity import PAID_MISSION_CAP_USD as PAID_MISSION_CAP_USD
from ..capacity import CapacityDecision as CapacityDecision
from ..capacity import CapacityDecisionRejected as CapacityDecisionRejected
from ..capacity import (
    CapacityPolicy,
    CriticCapacityUnavailable,
    MissionPaidLedger,
    PaidCallGate,
    PaidOffer,
    PaidOption,
    WorkerCapacityUnavailable,
    worker_family,
)
from ..capacity import CapacityWaitReason as CapacityWaitReason
from ..capacity import RouteDecision as RouteDecision
from ..capacity import decide_route as decide_route
from ..capacity import delete_checkpoint as delete_checkpoint
from ..capacity import is_subscription_family as is_subscription_family
from ..capacity import read_checkpoint as read_checkpoint
from ..capacity import resume_backoff_s as resume_backoff_s
from ..capacity import write_checkpoint as write_checkpoint
from ..corrections import Correction, CorrectionInbox, with_corrections
from ..corrections import render as render_corrections
from ..critic.escalation import FRONTIER_MODEL
from ..critic.reflections import ReflectionMemory
from ..critic.runner import MAX_CRITIC_LOOPS, CriticRunner
from ..critic.verdict import (
    CriticSchemaInvalid,
    CriticTimeout,
    CriticVerdictInconsistent,
    is_approval_valid,
)
from ..critic.verdict import CriticVerdict as CriticVerdict
from ..events import CriticVerdictReady as CriticVerdictReady
from ..events import EventEnvelope as EventEnvelope
from ..events import MissionApproved as MissionApproved
from ..events import MissionCancelled as MissionCancelled
from ..events import MissionCapacityDecision as MissionCapacityDecision
from ..events import MissionFailed as MissionFailed
from ..events import MissionPaidUsage as MissionPaidUsage
from ..events import MissionPlanReady as MissionPlanReady
from ..events import MissionWaitingCapacity as MissionWaitingCapacity
from ..events import WorkerCorrectionRequired as WorkerCorrectionRequired
from ..events import WorkerDraftReady as WorkerDraftReady
from ..events import WorkerKilled as WorkerKilled
from ..events import WorkerProgress as WorkerProgress
from ..events import WorkerSpawned as WorkerSpawned
from ..events import now_ms as now_ms
from ..isolation.worktree import (
    SourceCheckoutUnavailableError,
    WorktreeManager,
)
from ..isolation.worktree import edits_no_diff_has as edits_no_diff_has
from ..isolation.worktree import is_replaced_by_link as is_replaced_by_link
from ..isolation.worktree import own_files as own_files
from ..isolation.worktree import read_worktree_base_sha as read_worktree_base_sha
from ..isolation.worktree import worktree_diff as worktree_diff
from ..isolation.worktree import worktree_git as worktree_git
from ..manager import MissionManager
from ..safety import (
    extract_worker_authored_text,
    filter_diff_paths,
    has_high_severity,
)
from ..safety import is_blocked as is_blocked
from ..safety import (
    scan as injection_scan,
)
from ..state_machine import IllegalStateTransition as IllegalStateTransition
from ..state_machine import MissionState
from ..stream_evidence import extract_verified_commands as extract_verified_commands
from ..stream_evidence import extract_verified_desktop_actions as extract_verified_desktop_actions
from ..stream_evidence import extract_write_targets as extract_write_targets
from ..stream_evidence import (
    readonly_answer,
)
from ..stream_evidence import summarize_answers as summarize_answers
from ..worker_runtime.workspace import materialize_worker_contract as materialize_worker_contract
from ..workers.base import WorkerProtocol
from .decomposer import MissionDecomposer, MissionPlan, Step
from .deliverable import MISSION_COMPLETED_PHRASES as MISSION_COMPLETED_PHRASES
from .deliverable import build_deliverable_summary as build_deliverable_summary
from .deliverable import build_delivered_summary as build_delivered_summary
from .deliverable import deliver_to_user_folder as deliver_to_user_folder
from .deliverable import materialize_answer_document as materialize_answer_document
from .deliverable_paths import find_generator_scripts as find_generator_scripts
from .deliverable_paths import is_deliverable_path
from .orchestrator_parts.archive import _ArchiveMixin
from .orchestrator_parts.capacity import _CapacityMixin
from .orchestrator_parts.diff_capture import _DiffCaptureMixin
from .orchestrator_parts.events import _EventsMixin
from .orchestrator_parts.mission_run import _MissionRunMixin
from .orchestrator_parts.paid_ledger import _PaidLedgerMixin
from .orchestrator_parts.resume import _ResumeMixin
from .orchestrator_parts.terminal import _TerminalMixin
from .orchestrator_parts.worker_spawn import _WorkerSpawnMixin
from .worker_prompt import compose_worker_prompt

logger = logging.getLogger(__name__)


MAX_WORKERS_PER_MISSION: Final[int] = 5
"""ADR-0009 + jarvis.toml [phase6.orchestrator]: max_workers_per_mission."""

_HEARTBEAT_INTERVAL_S: float = 20.0
"""How often (seconds) the orchestrator writes a liveness heartbeat to the
mission header while a worker is draining. Recovery uses
max(last_event_ts, last_heartbeat_ms) as freshness so a busy-but-silent
worker (Opus, long tool calls, Computer-Use) is never swept as orphaned."""

_WORKER_PROGRESS_MIN_INTERVAL_S: float = 1.5
"""Throttle for live WorkerProgress events emitted from the worker drain loop.
A streaming worker can emit many assistant/tool events per second; we surface a
human-readable progress note to the UI ReasoningPanel at most this often (the
first note always goes out) so the bus / event store / WebSocket fan-out are
not flooded on a long, busy mission. Pure transparency — read-only, never on the
voice critical path (AP-9). The dominant slow-mission symptom this addresses:
a long-but-healthy worker that emits no visible progress looks identical to a
hang, so the user restarts the app mid-run and finished work is discarded as
app_shutdown (forensic 2026-06-15, missions 019ecb35 / 019ec708)."""

_PROGRESS_NOTE_MAX_CHARS: int = 160
"""Cap on a single WorkerProgress note — enough for a tool name + a command /
path / text snippet, short enough to keep the event small."""

# Mission time-budget shape (user mandate 2026-06-10: "a task should take
# 5-15 minutes on average and never run much past 20 — nobody waits longer,
# but the output must stay remarkable"). Supersedes the 2026-06-09 "more
# time" mandate that allowed 3 x 20-minute iterations (38-49-minute missions,
# live 019eb27f/019eb288 — users gave up and restarted the app mid-run).
#
# The shape: iteration 0 (the main build) gets the large budget; correction
# iterations get the short one — they refine an EXISTING workspace guided by
# the critic's correction_instruction, they do not rebuild from scratch. A
# worker that overruns its slice is killed-with-work-preserved and its
# partial diff is still GRADED (never discarded), so quality control stays
# fully active. MAX_CRITIC_LOOPS is untouched (ADR-0009); the time guard
# below is an additional bound, not a loop-count change.
_ITER0_WORKER_TIMEOUT_S: float = 720.0
_CORRECTION_WORKER_TIMEOUT_S: float = 360.0
# Soft per-task budget consulted BEFORE starting a correction iteration: when
# elapsed + (correction slice + one critic call) would overshoot, the loop
# ends with the existing exhausted semantics instead of overrunning the
# 20-minute target. 1380 s = 12-min iter0 + a fast critic + one full 6-min
# correction still fits; a second correction almost never does (by design).
_TASK_TIME_BUDGET_S: float = 1380.0
# One critic subprocess call (mirrors critic.runner.DEFAULT_TIMEOUT_SECONDS).
_CRITIC_TIME_RESERVE_S: float = 240.0

# Leads the first worker prompt of a step resumed from a capacity checkpoint.
_RESUME_NOTE: Final[str] = (
    "RESUMED TASK: this worktree holds partial work from an earlier attempt "
    "that stopped on a provider limit. Continue from it."
)


def _worker_error_is_transient(err: str) -> bool:
    """True when a worker's terminal error is a passing condition, not a fault.

    Transient errors qualify delivered work for critic grading (non-empty
    diff) or a fresh-spawn retry (empty diff) instead of an opaque
    ``task_error``. Two families:

    - Throttling/availability: rate limits, 429, overloaded, 5xx.
    - Subscription-window limits (live mission 019eb2fd, 2026-06-10 21:23):
      Claude Max says "You've hit your session limit · resets 11:10pm",
      ChatGPT/codex say "hit your usage limit" / "out of credits". The
      worker died AFTER writing the complete deliverable and the old
      matcher (rate-limit phrasings only) discarded it as task_error.
      A window that resets is transient by definition.
    """
    if not err:
        return False
    err_lower = err.lower()
    return any(
        m in err_lower
        for m in (
            "rate limit", "rate_limit", "ratelimit",
            "too many requests", "429", "overloaded",
            "503", "service unavailable", "please try again",
            "session limit", "usage limit", "out of credits",
            "out_of_credits",
        )
    )


def _worker_error_is_auth(err: str) -> bool:
    """True when a worker's terminal error means its provider AUTH is dead.

    Provider-agnostic by design (AP-21/AP-22): every worker kind surfaces its
    credential failure through this one classifier — the claude CLI's
    "Failed to authenticate. API Error: 401 Invalid authentication credentials"
    (2026-07-06, expired Claude Max OAuth token), codex's "Failed to refresh
    token. Please log in again." (2026-06-08), an API worker's
    "invalid_api_key" / 401, a CLI's "Not logged in".

    Why it matters: dead auth used to fall through to the fatal task_error
    branch, killing the mission terminally even though the worker factory is
    re-consulted on every iteration and — with the dead provider flagged by
    the worker (claude_auth_dead / codex_needs_reauth) — would pick a HEALTHY
    family on the retry. Classifying auth as retryable turns a one-provider
    brick into a cross-family recovery for EVERY worker kind.
    """
    if not err:
        return False
    err_lower = err.lower()
    return any(
        m in err_lower
        for m in (
            "failed to authenticate",
            "invalid authentication",
            "authentication failed",
            "authentication_error",
            "unauthorized",
            "401",
            "invalid api key",
            "invalid x-api-key",
            "invalid_api_key",
            "not logged in",
            "please run /login",
            "log in again",
            "login again",
            "token expired",
            "expired token",
            "oauth token has expired",
        )
    )


def _classify_worker_error(err: str, *, timed_out: bool = False) -> str | None:
    """Map a worker's terminal error onto MISSION_ERROR_CLASSES, or ``None``.

    Pure + offline; the single place the orchestrator derives the
    provider-failure class that flows to WorkerKilled/MissionFailed and from
    there to the Sub-Agents view and the voice announcer. Order matters:
    the structured timeout flag wins (it is the robust signal), then auth
    (the most specific text class), then quota/billing, then the generic
    transient bucket. Unclassifiable errors return ``None`` so consumers
    fall back to the mission-level ``reason``.
    """
    if timed_out:
        return "worker_timeout"
    if not err:
        return None
    low = err.lower()
    if _worker_error_is_auth(low):
        return "provider_auth"
    if any(
        m in low
        for m in (
            "balance", "billing", "credit",
            "session limit", "usage limit",
            "rate limit", "rate_limit", "ratelimit",
            "too many requests", "429",
            "out of credits", "out_of_credits",
        )
    ):
        return "provider_quota"
    if "timeout" in low:
        return "worker_timeout"
    if _worker_error_is_transient(low):
        return "provider_unreachable"
    return None


def _classify_worktree_setup_failure(exc: BaseException) -> str:
    """Map a ``WorktreeManager.create()`` failure to an actionable reason code.

    AP-23 wave-2 audit finding 1: a fresh, ZIP-downloaded, or PATH-broken
    install used to make ``create()`` raise a raw ``FileNotFoundError`` (git
    binary missing) that escaped the task loop entirely — every mission,
    even a pure in-process API-worker task, crashed with no user-visible
    reason because every task is wrapped in a worktree first. Distinguishes:

    - ``git_missing``: no git executable on PATH at all
      (``FileNotFoundError``/``OSError`` from the subprocess spawn itself).
    - ``source_checkout_unavailable``: the installed application tree has no
      usable Git history. This is expected for copied/frozen/container
      distributions and blocks only source-dependent tasks.
    - ``git_not_a_repository``: backwards-compatible classification for an
      older ``git worktree add`` failure carrying "not a git repository".
    - ``worktree_setup_failed``: the pre-existing generic fallback for
      everything else (200-char path-length cap ``ValueError``, an
      index-lock ``CalledProcessError``, etc.) — unchanged behaviour.

    Pure + offline; never raises. Any exception type not explicitly handled
    above falls through to the generic fallback so this is always safe to
    call from an except clause.
    """
    if isinstance(exc, SourceCheckoutUnavailableError):
        return "source_checkout_unavailable"
    if isinstance(exc, FileNotFoundError):
        return "git_missing"
    if isinstance(exc, subprocess.CalledProcessError):
        stderr = exc.stderr if isinstance(exc.stderr, str) else ""
        if exc.returncode == 128 and "not a git repository" in stderr.lower():
            return "git_not_a_repository"
    return "worktree_setup_failed"


# Mission-level wall-clock safety net. Bounds TOTAL execution time across all
# critic iterations + the critic subprocess + decomposition — the per-iteration
# worker cap does not. Measured AFTER the concurrency semaphore is acquired
# (queue wait is excluded). 25 minutes: the degressive per-iteration budgets
# above keep the normal worst case near 20 minutes; this catches a genuine
# runaway/hang, never slow-but-working code.
_MISSION_DEADLINE_S: float = 1500.0


# BUG-LIVE-05 (Recon-Agent 2, 2026-05-16): when persona files (AGENTS.md
# etc.) end up in the worktree diff, the Critic mistakes them for worker
# output and falsely APPROVES the mission even though the worker did
# zero file_write tool calls (hallucinated "Habe Datei erstellt"). Strip
# these well-known managed paths before the empty-diff check.
_MANAGED_PERSONA_FILES: Final[frozenset[str]] = frozenset({
    "AGENTS.md",
    "SOUL.md",
    "TOOLS.md",
    "IDENTITY.md",
    "USER.md",
    "HEARTBEAT.md",
    "BOOTSTRAP.md",
    ".openclaw/workspace-state.json",
})

def _is_deliverable_path(rel: str) -> bool:
    """True if a worktree-relative path is a genuine worker deliverable.

    Thin wrapper over the shared :func:`deliverable_paths.is_deliverable_path`
    — the single source of truth shared with the Outputs view + the user-folder
    mirror (anti-drift, BUG-008 class). False for managed worker-contract files
    (``AGENTS.md`` etc.), git-internal / state / dep-cache dirs, AND browser
    user-data / profile scratch (the 2026-06-21 chrome-profile leak,
    mission_019eeb34-bb67: a QA worker's 4 gitignored Chrome profiles were
    re-imported by the ``--ignored`` enumeration union below and buried the 2
    real deliverables in the Outputs view). Used to filter the untracked +
    ``--ignored`` union before copying into ``artifacts/files/``.
    """
    return is_deliverable_path(rel, managed_files=_MANAGED_PERSONA_FILES)


def _safe_read_text(path: Path) -> str:
    """Read a worktree file as UTF-8 text, never raising.

    Used by the generator-script filter (:func:`find_generator_scripts`) to
    inspect a candidate script's body. Only script-typed files reach here, so
    this never tries to slurp a large binary. Returns "" on any read error.
    """
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


# Windows antivirus and the search indexer briefly hold files that were just
# copied into a snapshot tree, and renaming the tree's directory then fails
# with WinError 5/32 although nothing is wrong. Seen under parallel load
# (2026-10-07): the archive returned None and the worker's deliverable was not
# archived. A short bounded retry rides that out; any other error class still
# fails at once, and the final PermissionError is re-raised unchanged.
_SNAPSHOT_RENAME_RETRY_DELAYS_S: tuple[float, ...] = (
    0.0, 0.05, 0.1, 0.2, 0.4, 0.8, 1.6,
)


def _rename_with_retry(src: Path, dst: Path) -> None:
    last_error: PermissionError | None = None
    for delay_s in _SNAPSHOT_RENAME_RETRY_DELAYS_S:
        if delay_s:
            time.sleep(delay_s)
        try:
            src.replace(dst)
            return
        except PermissionError as exc:  # transient share lock: retried, re-raised below
            last_error = exc
    if last_error is not None:
        raise last_error


def _real_diff_is_empty(diff_text: str) -> bool:
    """True iff the diff carries no foreign hunks after stripping
    managed persona files.

    Walks `diff --git a/<F> b/<F>` blocks and drops hunks whose b/<F> is
    in the managed allowlist. A diff that contains only managed-file
    additions plus an untracked-trailer that points at managed files is
    considered empty.
    """
    if not diff_text or not diff_text.strip():
        return True

    real_lines: list[str] = []
    in_managed_hunk = False

    for line in diff_text.splitlines():
        if line.startswith("diff --git "):
            parts = line.split(" b/", 1)
            target = parts[1].strip() if len(parts) == 2 else None
            in_managed_hunk = (
                target in _MANAGED_PERSONA_FILES if target else False
            )
            if not in_managed_hunk:
                real_lines.append(line)
            continue
        if line.startswith("# untracked-not-in-diff:"):
            real_lines.append(line)
            continue
        if line.startswith("# - "):
            entry = line[4:].strip()
            if entry not in _MANAGED_PERSONA_FILES:
                real_lines.append(line)
            continue
        if not in_managed_hunk:
            real_lines.append(line)

    meaningful = [
        ln for ln in real_lines
        if ln.strip() and not ln.startswith("# untracked-not-in-diff:")
    ]
    return not meaningful


# Cap on the content embedded for a verified external file. Large enough for a
# typical document deliverable, small enough not to blow the Critic's prompt.
_EXTERNAL_VERIFY_MAX_CHARS: Final[int] = 8000


@dataclass(frozen=True)
class _ResumeClaim:
    """A parked mission this caller moved to RUNNING, ready to continue."""

    prompt: str
    plan: MissionPlan
    done: frozenset[str]
    restore_dirs: dict[str, Path]
    checkpoint: dict[str, Any]
    #: Steps whose worker delivered and only the critic is owed.
    review_only: frozenset[str] = frozenset()
    #: Non-capacity critic failures so far, per step (bounded retries).
    review_failures: dict[str, int] | None = None


def _plan_from_checkpoint(checkpoint: dict[str, Any] | None) -> MissionPlan | None:
    """The plan a parked mission was running, or None if the checkpoint has none."""
    raw = checkpoint.get("plan") if checkpoint else None
    if not isinstance(raw, dict):
        return None
    try:
        return MissionPlan.model_validate(raw)
    except ValueError:  # pydantic.ValidationError is a ValueError
        logger.warning("Checkpoint plan does not validate", exc_info=True)
        return None


def _done_task_ids(checkpoint: dict[str, Any]) -> set[str]:
    """Task ids a checkpoint records as approved — never run again."""
    steps = checkpoint.get("steps")
    if not isinstance(steps, list):
        return set()
    return {
        str(step["task_id"])
        for step in steps
        if isinstance(step, dict) and step.get("done") is True and step.get("task_id")
    }


def _path_is_within(child: Path, parent: Path) -> bool:
    """True if ``child`` is ``parent`` or lives somewhere beneath it.

    Used to tell an out-of-worktree deliverable from an in-worktree one
    (the latter is already captured by ``git diff`` and must not be
    double-reported). Defensive: cross-drive / malformed comparisons on
    Windows return False rather than raising.
    """
    try:
        return child == parent or child.is_relative_to(parent)
    except (ValueError, AttributeError, OSError):
        return False


def _format_external_write_block(path: Path, raw_bytes: bytes) -> str:
    """Render a verified external deliverable as a diff block for the Critic.

    The block is deliberately NOT a ``diff --git`` hunk: the archive's
    new-file regex keys on ``diff --git``, so a distinct ``diff --external-target``
    header keeps the external file out of the worktree-relative archive copy
    loop while still being *meaningful* to :func:`_real_diff_is_empty` (it does
    not start with ``# untracked-not-in-diff:``). Content lines are ``+``-prefixed
    so any embedded ``diff --git`` / ``# untracked`` text inside the file cannot
    be mis-parsed as diff control lines.
    """
    n = len(raw_bytes)
    p = str(path)
    header = (
        f"diff --external-target b/{p}\n"
        f"# verified-external-write: {p}\n"
        f"# ground-truth: file on disk ({n} bytes), written by a non-errored "
        "Write/Edit call.\n"
    )
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        return header + f"# (binary file, {n} bytes — content not shown)\n"
    truncated = text[:_EXTERNAL_VERIFY_MAX_CHARS]
    note = (
        ""
        if len(text) <= _EXTERNAL_VERIFY_MAX_CHARS
        else f"# (content truncated to {_EXTERNAL_VERIFY_MAX_CHARS} of "
        f"{len(text)} chars)\n"
    )
    # A 0-byte deliverable (touch-only task) is legitimate — label it so the
    # Critic does not read the absent `+` content as a parse glitch.
    body = (
        "# (empty file)"
        if not truncated
        else "\n".join("+" + ln for ln in truncated.splitlines())
    )
    return header + f"--- /dev/null\n+++ b/{p}\n" + note + body + "\n"


# Cap on the command output embedded per verified command — enough for a
# push/PR confirmation line, small enough not to blow the Critic prompt.
_COMMAND_EVIDENCE_MAX_CHARS: Final[int] = 1200


def _format_command_evidence_block(commands: list[tuple[str, str]]) -> str:
    """Render verified mutating git/GitHub commands as a Critic diff block.

    Like :func:`_format_external_write_block`, the block is deliberately NOT a
    ``diff --git`` hunk (so the artifact archive's new-file regex ignores it)
    yet IS meaningful to :func:`_real_diff_is_empty` (it does not start with
    ``# untracked-not-in-diff:``). Each command's real subprocess output is
    ``+``-prefixed so any embedded ``diff --git`` text in the output cannot be
    mis-parsed as a diff control line.
    """
    header = (
        "diff --command-evidence b/<git-github-operations>\n"
        "# verified-command-execution\n"
        "# ground-truth: real output of non-errored git/gh commands; an empty "
        "output line means success.\n"
    )
    lines: list[str] = []
    for command, output in commands:
        lines.append(f"$ {command}")
        excerpt = (output or "").strip()
        if len(excerpt) > _COMMAND_EVIDENCE_MAX_CHARS:
            excerpt = excerpt[: _COMMAND_EVIDENCE_MAX_CHARS - 1].rstrip() + "…"
        if excerpt:
            lines.extend("+" + ln for ln in excerpt.splitlines())
        else:
            lines.append("+ (command succeeded; no output captured)")
    return header + "\n".join(lines) + "\n"


def _format_desktop_action_evidence_block(actions: list[tuple[str, str]]) -> str:
    """Render verified desktop-launch commands as a Critic diff block.

    Like :func:`_format_command_evidence_block`, the block is deliberately NOT
    a ``diff --git`` hunk (so the artifact archive's new-file regex ignores it)
    yet IS meaningful to :func:`_real_diff_is_empty`. Each command's real
    subprocess output (or the sentinel string for a silent detached spawn) is
    ``+``-prefixed so any embedded ``diff --git`` text cannot be mis-parsed.
    """
    header = (
        "diff --desktop-action-evidence b/<desktop-launch-operations>\n"
        "# verified-desktop-launch\n"
        "# ground-truth: real output of non-errored launch commands; an empty "
        "output line means success.\n"
    )
    lines: list[str] = []
    for command, output in actions:
        lines.append(f"$ {command}")
        excerpt = (output or "").strip()
        if len(excerpt) > _COMMAND_EVIDENCE_MAX_CHARS:
            excerpt = excerpt[: _COMMAND_EVIDENCE_MAX_CHARS - 1].rstrip() + "…"
        if excerpt:
            lines.extend("+" + ln for ln in excerpt.splitlines())
        else:
            lines.append("+ (command succeeded; no output captured)")
    return header + "\n".join(lines) + "\n"


def _strip_managed_persona_hunks(diff_text: str) -> str:
    """Return ``diff_text`` with managed worker-contract hunks removed.

    ``git add -A`` stages the materialized contract files (AGENTS.md etc.)
    because ``.git/info/exclude`` does NOT gate an explicit ``add`` — it only
    hides files from *untracked* listings. Those static contract files are not
    worker output and must never reach the Critic: a ~2 KB AGENTS.md hunk in
    the reviewed diff re-opens the BUG-LIVE-05 false-APPROVE vector (the Critic
    mistakes the contract prose for delivered work). Stripping here keeps every
    downstream consumer clean — the Critic prompt, the ``WorkerDraftReady``
    event, and the archived ``diff.patch`` — so they see only real changes.

    Mirrors the hunk-walk in :func:`_real_diff_is_empty`: a ``diff --git
    a/<F> b/<F>`` line opens a hunk; lines belong to it until the next header.
    """
    if not diff_text or not diff_text.strip():
        return diff_text

    kept: list[str] = []
    in_managed = False
    for line in diff_text.splitlines(keepends=True):
        if line.startswith("diff --git "):
            parts = line.split(" b/", 1)
            target = parts[1].strip() if len(parts) == 2 else None
            in_managed = (
                target in _MANAGED_PERSONA_FILES if target else False
            )
            if not in_managed:
                kept.append(line)
            continue
        if line.startswith("# - "):
            # untracked-trailer entry: keep only non-managed paths
            entry = line[4:].strip()
            if entry not in _MANAGED_PERSONA_FILES:
                kept.append(line)
            continue
        if not in_managed:
            kept.append(line)

    return "".join(kept)  # `git apply` refuses a patch without its last line end


_NEW_FILE_DIFF_HEADER_RE: re.Pattern[str] = re.compile(
    r"^diff --git (\"?)a/(?P<path>[^\"\n]+?)\1 (\"?)b/(?P=path)\3\nnew file mode",
    re.MULTILINE,
)


_GIT_C_SIMPLE_ESCAPES: Final[dict[str, int]] = {
    "a": 7, "b": 8, "t": 9, "n": 10, "v": 11, "f": 12, "r": 13,
    '"': 34, "\\": 92,
}


def _decode_git_quoted_path(raw: str) -> str:
    """Decode git's C-style quoted path back to the real on-disk name.

    With ``core.quotepath=true`` (git's default) non-ASCII bytes in a path
    are octal-escaped (``ä`` → ``\\303\\244``) and a handful of control  # i18n-allow
    characters are backslash-escaped (``\\t``, ``\\n``, ``\\\\``, ``\\"``).
    A bilingual/German assistant routinely produces umlaut deliverable
    names (``Werbungä.html``, ``Lebenslauf-Müller.pdf``); without decoding,  # i18n-allow
    the archive copy loop builds ``worktree / 'Werbung\\303\\244.html'``,
    ``is_file()`` is False, and the deliverable is silently dropped from
    ``artifacts/files/`` (HIGH finding 2026-05-27 hardening audit).

    No-op for paths that carry no backslash escape (the common ASCII case).
    Best-effort: undecodable byte sequences fall back to U+FFFD rather than
    raising, so a malformed path never aborts the archive step.
    """
    if "\\" not in raw:
        return raw
    out = bytearray()
    i = 0
    n = len(raw)
    while i < n:
        ch = raw[i]
        if ch == "\\" and i + 1 < n:
            nxt = raw[i + 1]
            # 3-digit octal byte escape (\303). First digit is 0-3, but
            # accept any octal triple defensively.
            if (
                nxt in "01234567"
                and i + 4 <= n
                and all(c in "01234567" for c in raw[i + 1 : i + 4])
            ):
                out.append(int(raw[i + 1 : i + 4], 8))
                i += 4
                continue
            if nxt in _GIT_C_SIMPLE_ESCAPES:
                out.append(_GIT_C_SIMPLE_ESCAPES[nxt])
                i += 2
                continue
            # Unknown escape — keep the backslash literally and move on.
            out.append(0x5C)
            i += 1
            continue
        out.extend(ch.encode("utf-8"))
        i += 1
    return out.decode("utf-8", errors="replace")


def _extract_new_file_paths_from_diff(diff: str) -> list[str]:
    """Recover paths of newly created files from a unified diff.

    Live regression 2026-05-27 (mission_019e6858-ab9a): worker wrote
    test.html correctly, diff.patch carried the content, mission ended
    SUCCESS — but ``artifacts/files/`` was empty so the user saw only
    diff.patch + stream.jsonl as "deliverables" (which is garbage). Root
    cause: ``_capture_diff`` runs ``git add -A`` per Critic iteration,
    moving the new file into the index; by the time
    ``_archive_task_artifacts`` later calls ``git ls-files --others``,
    the file is no longer untracked and the ``shutil.copy2`` loop sees
    an empty list. This helper parses paths from the diff text itself
    (index-state independent). Pure stdlib, deterministic.

    Paths quoted/octal-escaped by ``core.quotepath`` are decoded back to
    the real UTF-8 name via :func:`_decode_git_quoted_path` so non-ASCII
    deliverable names round-trip (HIGH finding 2026-05-27).
    """
    if not diff:
        return []
    paths: list[str] = []
    for match in _NEW_FILE_DIFF_HEADER_RE.finditer(diff):
        raw = match.group("path")
        if raw.startswith('"') and raw.endswith('"'):
            raw = raw[1:-1]
        paths.append(_decode_git_quoted_path(raw))
    return paths


def _worker_progress_note(ev: Any) -> str | None:
    """Build a short, human-readable progress note from a worker stream event.

    Returns a note for an ``assistant`` message that carried a tool_use (an
    action — preferred) or visible text; ``None`` for events not worth surfacing
    as live progress (the terminal result, token deltas, tool_result echoes).

    Both ClaudeDirectWorker and CodexDirectWorker translate their native frames
    into these Claude-shaped assistant events (codex maps file_change -> a
    synthetic ``Write`` tool_use, command_execution -> ``Bash``), so this single
    extractor lights up progress for both backends.
    """
    if getattr(ev, "type", None) != "assistant":
        return None
    message = getattr(ev, "message", None)
    if not isinstance(message, dict):
        return None
    text_bits: list[str] = []
    for blk in message.get("content") or []:
        if not isinstance(blk, dict):
            continue
        if blk.get("type") == "tool_use":
            name = str(blk.get("name") or "tool")
            tool_input = blk.get("input")
            detail = ""
            if isinstance(tool_input, dict):
                detail = str(
                    tool_input.get("command")
                    or tool_input.get("file_path")
                    or tool_input.get("path")
                    or tool_input.get("pattern")
                    or ""
                ).strip()
            note = f"{name}: {detail}" if detail else name
            return note[:_PROGRESS_NOTE_MAX_CHARS]
        if blk.get("type") == "text":
            t = str(blk.get("text") or "").strip()
            if t:
                text_bits.append(t)
    if text_bits:
        return " ".join(text_bits)[:_PROGRESS_NOTE_MAX_CHARS]
    return None


# Type aliases
WorkerFactoryFn = Callable[[Step], WorkerProtocol]
EnvBuilderFn = Callable[[Path], dict[str, str]]
JobFactoryFn = Callable[[], Any]  # () -> WindowsJobObject (async context manager)


class TaskOutcome:
    """Internal — result of a single task-loop iteration."""

    APPROVED = "approved"
    EXHAUSTED = "exhausted"
    REJECTED = "rejected"
    BUDGET_EXCEEDED = "budget_exceeded"
    TIME_BUDGET_EXHAUSTED = "time_budget_exhausted"
    ERROR = "error"
    # Live forensic 2026-05-16 (mission_019e3288): iter0 produced a real
    # 1237-byte diff, but the Critic spawn returned non-zero rc twice in
    # a row (EPERM symlink on `plugin-skills/browser-automation`, then
    # `Unknown agent id "critic"`). The runner mapped both into the
    # `revise`/`empty_diff` deterministic fast-path, and the loop ate
    # iter0's real work over iter1+iter2's no-op overwrites. Distinct
    # outcome here so the failure-reason mapper can surface
    # `critic_unavailable` instead of the misleading
    # `critic_loop_exhausted`.
    CRITIC_UNAVAILABLE = "critic_unavailable"
    # 2026-05-27 hardening finding #8: a worktree-create failure (200-char
    # path cap ValueError or `git worktree add` index-lock CalledProcessError)
    # used to return the generic ERROR, which aggregated to the `task_error`
    # readback — indistinguishable from a real worker subprocess crash. This
    # distinct outcome lets the failure-reason mapper surface
    # `worktree_setup_failed` ("Could not create a workspace.") so the
    # user hears an actionable cause instead of "The worker was aborted."
    # AP-23 wave-2 finding 1 (2026-07-07): the same outcome now also covers
    # a missing git binary and a ZIP/no-.git install — see
    # `_classify_worktree_setup_failure` and `_setup_failure_reason`, which
    # refine the surfaced reason to `git_missing` / `git_not_a_repository`.
    SETUP_FAILED = "setup_failed"
    # Live deep-dive 2026-06-07 (mission 019ea1da): a Computer-Use mission whose
    # final iteration hit the 630s wall-clock cap returned the generic ERROR,
    # which aggregated to `task_error` -- i.e. the "worker aborted" voice phrase.
    # The user heard a worker-abort phrase for what was really a TIMEOUT, on a
    # mission they never consciously spawned. This distinct outcome lets the
    # failure-reason mapper surface `attempts_timed_out` (the "time limit
    # exceeded" phrase) so a run that ran out of time is honestly labelled a
    # timeout, not an abort. A non-timeout worker error (auth/billing/crash)
    # stays the generic ERROR -> task_error. (Voice strings live in
    # readback.FAILURE_REASON_PHRASES; see the deep-dive README.)
    TIMED_OUT = "timed_out"
    # The worker has no usable capacity (spent window, dead subscription login,
    # nothing it may run on without a paid fallback). The mission is parked in
    # WAITING_CAPACITY with a checkpoint instead of failing — see
    # dodaios/missions/capacity.py.
    WAITING_CAPACITY = "waiting_capacity"


class Controller(
    _MissionRunMixin,
    _WorkerSpawnMixin,
    _DiffCaptureMixin,
    _ArchiveMixin,
    _CapacityMixin,
    _PaidLedgerMixin,
    _ResumeMixin,
    _TerminalMixin,
    _EventsMixin,
):
    """Orchestrator class that drives a mission end-to-end."""

    #: Worktree create/remove run git in a worker thread (off the shared event
    #: loop) but stay serialized, as they were while they blocked the loop:
    #: parallel ``git worktree add`` on one repo races for its admin files.
    #: Class-wide because every instance works on the same checkout; a thread
    #: lock because only worker threads ever take it.
    _worktree_lock: Final[threading.Lock] = threading.Lock()

    def __init__(
        self,
        *,
        manager: MissionManager,
        decomposer: MissionDecomposer,
        critic_runner: CriticRunner,
        worktree_mgr: WorktreeManager,
        env_builder: EnvBuilderFn,
        budget: BudgetTracker,
        worker_factory: WorkerFactoryFn,
        job_factory: JobFactoryFn,
        isolation_root: Path,
        max_workers: int = MAX_WORKERS_PER_MISSION,
        # Cross-mission concurrency cap (2026-05-24): the worker AND the critic
        # both shell out to `claude` over the same Claude Max OAuth. When the
        # user fires several missions in a burst (conversation mode), N parallel
        # claude-direct critics overload the account and return prose instead of
        # JSON -> `critic_unavailable` even though the workers wrote real files
        # (live repro 2026-05-24: 5 missions in 2 min, 3 failed on the critic).
        # A global semaphore serialises the heavy claude phase to N missions at
        # a time; the rest queue. The spawn ACK is returned before run_mission
        # (fire-and-forget), so queuing never blocks the voice response.
        # 2026-05-28: default lowered 2 -> 1. Live forensics showed even TWO
        # concurrent claude-direct missions (each running a worker AND a critic
        # over the same Claude Max OAuth) saturate the subscription: the CLI
        # hangs at 0-byte output until the 630s cap (task_error) or the critic
        # throttles (critic_unavailable). 82% of task_error rows overlapped
        # another mission within 90s. Serialising to 1 removes the contention;
        # missions queue behind the in-flight one (throughput is irrelevant for
        # a personal assistant, correctness is not). Override per deployment via
        # [phase6.orchestrator].max_concurrent_missions.
        max_concurrent_missions: int = 1,
        # Mission-level wall-clock deadline (Task 2.2). Measured AFTER the
        # concurrency semaphore is acquired so queued missions are not
        # penalised for waiting. Deliberately GENEROUS — the worst legitimate
        # mission observed was ~18 min. Injected by tests via a tiny value.
        mission_deadline_s: float = _MISSION_DEADLINE_S,
        # Phase-5 safety hooks (all optional — None = no-op):
        safety_enabled: bool = True,
        extra_blocked_globs: tuple[str, ...] = (),
        # The paid-API alternative for a mission no subscription can run
        # (None = paid use never happens). Used on the user's consent only:
        # the [missions] paid_api_fallback setting or a per-mission approval
        # — see dodaios/missions/capacity.py and `decide_capacity`.
        paid_option: PaidOption | None = None,
        # Live answers for capacity decisions (pinned install, paid-fallback
        # setting, daily paid ledger). None = the install's real ones.
        capacity_policy: CapacityPolicy | None = None,
    ) -> None:
        self._manager = manager
        self._paid_option = paid_option
        self._policy = capacity_policy or CapacityPolicy()
        self._decomposer = decomposer
        self._runner = critic_runner
        self._worktrees = worktree_mgr
        self._env_builder = env_builder
        self._budget = budget
        self._worker_factory = worker_factory
        self._job_factory = job_factory
        self._isolation_root = isolation_root
        self._max_workers = max(1, min(max_workers, MAX_WORKERS_PER_MISSION))
        # Global cap on concurrent heavy (claude worker+critic) mission phases.
        self._mission_sem = asyncio.Semaphore(max(1, max_concurrent_missions))
        self._mission_deadline_s = mission_deadline_s
        self._state_locks: dict[str, asyncio.Lock] = {}
        self._safety_enabled = safety_enabled
        self._extra_blocked_globs = tuple(extra_blocked_globs)
        # Per-task per-iteration diff capture. Keyed by `step.task_id`,
        # value is a list of (iteration_index, diff_text). Populated by
        # `_run_iterations` after every `_capture_diff` call so the
        # archive step can preserve the *best* iteration's output even
        # when later iterations overwrite the worktree with a no-op.
        # See live forensic 2026-05-16 mission_019e3288.
        self._task_iter_diffs: dict[str, list[tuple[int, str]]] = {}
        # Last classified worker-failure per mission (error_class,
        # error_detail, failed_provider) — written by the worker_error branch
        # in the critic loop, consumed once by _fail_mission so the terminal
        # MissionFailed event can name the real cause (2026-07-06 incident).
        # Popped on BOTH terminal paths (fail + approve) so a retried-then-
        # approved mission never leaks a stale context into a later run.
        self._mission_failure_context: dict[str, dict[str, str | None]] = {}
        # Per-mission classified worktree-setup-failure reason (AP-23 wave-2
        # finding 1) — written by the except clause in
        # `_run_task_with_critic_loop` when `WorktreeManager.create()` raises,
        # consumed once (popped) by the `SETUP_FAILED` aggregation branch in
        # `run_mission` so the terminal reason names the real cause
        # ("git_missing" / "source_checkout_unavailable") instead of the
        # generic "worktree_setup_failed" fallback. Last write wins, same
        # convention as `_mission_failure_context`.
        self._setup_failure_reason: dict[str, str] = {}
        # Per-mission capacity-wait cause (reason, provider, error_detail) —
        # written where a task returns WAITING_CAPACITY, consumed once by
        # `_park_mission`. Last write wins, as above.
        self._capacity_wait: dict[str, dict[str, str | None]] = {}
        # Missions resumed from a capacity checkpoint: the provider family they
        # are pinned to (no other family runs them without approval), which
        # resume attempt this is, and how many steps were done before it.
        self._resume_family: dict[str, str] = {}
        self._resume_attempt: dict[str, int] = {}
        self._resume_done_before: dict[str, int] = {}
        # Steps whose worker delivered but whose critic could not run: the
        # checkpoint marks them "pending_review" so a resume only reviews.
        # ``_review_failures`` counts non-capacity critic failures per step.
        self._pending_review: dict[str, set[str]] = {}
        self._review_failures: dict[str, dict[str, int]] = {}
        # Approved paid runs: the exact offer the user accepted. In memory on
        # purpose — an approval covers one run of one mission and dies with it
        # (or with the process).
        self._paid_approval: dict[str, PaidOffer] = {}
        # Per-mission paid-use ledger, shared by parallel steps, worker and
        # critic calls (reservation before every paid call). Opened per run
        # from the mission's recorded MissionPaidUsage, so the cap is
        # cumulative over every run of the mission.
        self._ledgers: dict[str, MissionPaidLedger] = {}
        # What this run paid, per (provider, model, automatic) — one
        # MissionPaidUsage event each when the run ends.
        self._run_paid: dict[str, dict[tuple[str, str, bool], dict[str, float]]] = {}
        # The subscription family a mission lacked capacity on (what a park
        # waits for — never the paid key it may have moved to).
        self._wait_family: dict[str, str] = {}
        # Resume backoff bookkeeping: consecutive parks without progress and
        # how many steps were pending review when the run started.
        self._resume_idle_parks: dict[str, int] = {}
        self._resume_pending_before: dict[str, int] = {}
        # Paid runs started by an approval; referenced so they are not
        # garbage-collected mid-flight.
        self._background_runs: set[asyncio.Task[Any]] = set()
        # Per-mission worker answers for read-only/informational tasks (empty
        # diff + tool evidence). Surfaced as MissionApproved.summary_de so the
        # voice readback speaks the actual answer instead of "Mission
        # abgeschlossen." See dodaios.missions.stream_evidence.readonly_answer.
        self._task_answers: dict[str, list[str]] = {}
        # In-flight run_mission tasks by mission_id — lets an external
        # cancel (UI hold-to-abort) abort a running mission mid-flight.
        self._running_missions: dict[str, asyncio.Task[Any]] = {}

    @staticmethod
    def _can_start_correction(iteration: int, task_t0: float) -> bool:
        """Whether one more attempt fits: an attempt left and time to finish it."""
        if iteration + 1 >= MAX_CRITIC_LOOPS:
            return False
        needed_s = _CORRECTION_WORKER_TIMEOUT_S + _CRITIC_TIME_RESERVE_S
        return time.monotonic() - task_t0 + needed_s <= _TASK_TIME_BUDGET_S

    # --- Per-Task-Loop -----------------------------------------------------

    @staticmethod
    async def _take_corrections(inbox: CorrectionInbox) -> list[Correction]:
        """What the next attempt is corrected by. From here on this step asks as the work
        that gave the corrections does."""
        handed = await asyncio.to_thread(inbox.read)
        mark_asks_first(joined(*(item.order for item in handed)))
        return handed

    async def _run_iterations(
        self,
        *,
        mission_id: str,
        mission_prompt: str,
        step: Step,
        mission_dir: Path,
        worktree: Path,
        reflections: ReflectionMemory,
        resumed: bool = False,
        review_only: bool = False,
    ) -> str:
        """Inner critic-loop body. Extracted so the worktree-finally in the
        caller wraps every return path. ``resumed`` means the workspace holds
        restored partial work from a parked run (see ``resume_mission``)."""
        # Anchor for the per-task time budget (queue wait excluded — the
        # caller already holds the concurrency semaphore, mirroring
        # _MISSION_DEADLINE_S semantics).
        task_t0 = time.monotonic()
        session_id: str | None = None
        # Track per-iteration critic outcomes so the failure-reason mapper
        # can distinguish "Critic was broken all the way through" from
        # "Critic worked but rejected the worker every time".
        #
        # Audit-2 finding (2026-05-18): when all 3 iterations end with
        # `CriticTimeout`/`CriticSchemaInvalid` (i.e. the Critic itself
        # was unusable), the loop used to exit with EXHAUSTED and the
        # voice announcer told the user "Three attempts were not
        # enough" — which falsely implies the worker was tried and
        # failed three times. The semantically correct outcome is
        # CRITIC_UNAVAILABLE: the Critic could not be reached, the
        # worker was never judged on its merits.
        #
        # Rule: if ALL critic calls in this task raised an exception
        # AND we reach loop-exhaustion, return CRITIC_UNAVAILABLE.
        # If at least one iteration produced a valid revise verdict,
        # return EXHAUSTED (the worker was given real feedback and
        # still didn't fix things).
        critic_ok_count = 0
        # What the user said about this mission after it started. ``handed``
        # are the corrections the attempt being judged was given.
        inbox = CorrectionInbox(mission_dir)
        handed: list[Correction] = []

        for iteration in range(MAX_CRITIC_LOOPS):
            # Per-iteration: render reflections, spawn worker, capture diff+log
            prior_block = reflections.render_for_worker_prompt(n=3)
            if resumed and iteration == 0 and not review_only:
                prior_block = "\n\n".join(b for b in (_RESUME_NOTE, prior_block) if b)
            if not (review_only and iteration == 0):
                # A restored result that only waits for its review was made
                # before these corrections; they count as not yet handed.
                handed = await self._take_corrections(inbox)
                prior_block = "\n\n".join(
                    b for b in (prior_block, render_corrections(handed)) if b
                )
            # Lead every worker prompt with the artifact-language directive so
            # generated code defaults to English regardless of the request
            # language (the German-request -> German-code leak). This is the one
            # chokepoint every worker prompt passes through — all decomposition
            # paths, all worker CLIs, every critic iteration.
            worker_prompt = compose_worker_prompt(prior_block, step.prompt)

            # State-Machine drive-thru:
            #   iter 0: PENDING/RUNNING -> CRITIQUING (single jump).
            #   iter 1+: CRITIQUING -> LOOPING -> RUNNING -> CRITIQUING so the
            #   transition back into CRITIQUING below is legal (CRITIQUING ->
            #   CRITIQUING would be illegal and silently swallowed).
            if iteration > 0:
                # Time-budget guard (2026-06-10 mandate): a correction
                # iteration only starts when it can FINISH inside the task
                # budget (its worker slice + one critic call). Otherwise the
                # loop ends with an explicit time-budget outcome — a late,
                # rushed correction would overshoot the 20-minute target
                # without improving the deliverable. Do not claim that all
                # three critic attempts ran when this guard prevented one.
                elapsed_s = time.monotonic() - task_t0
                needed_s = _CORRECTION_WORKER_TIMEOUT_S + _CRITIC_TIME_RESERVE_S
                if elapsed_s + needed_s > _TASK_TIME_BUDGET_S:
                    logger.warning(
                        "Task %s: time budget exhausted before iter-%d "
                        "(elapsed=%.0fs + needed=%.0fs > budget=%.0fs) — "
                        "ending the critic loop with the current state",
                        step.task_id, iteration, elapsed_s, needed_s,
                        _TASK_TIME_BUDGET_S,
                    )
                    return TaskOutcome.TIME_BUDGET_EXHAUSTED
                await self._safe_transition(
                    mission_id, MissionState.LOOPING, f"iter-{iteration}-revise"
                )
                await self._safe_transition(
                    mission_id, MissionState.RUNNING, f"iter-{iteration}-worker-start"
                )
                # Per-iteration budget pre-check: catch overruns recorded by
                # the bus subscription in the previous iteration before we
                # spawn another worker.
                try:
                    self._budget.assert_under_limit(mission_id)
                except BudgetExceeded as exc:
                    logger.warning(
                        "Task %s: iter-%d pre-check budget exceeded: %s",
                        step.task_id, iteration, exc,
                    )
                    return TaskOutcome.BUDGET_EXCEEDED

            await self._safe_transition(
                mission_id, MissionState.CRITIQUING, f"iter-{iteration}-start"
            )

            log_dir = mission_dir / "tasks" / step.task_id[:13] / "logs"
            log_dir.mkdir(parents=True, exist_ok=True)
            if review_only and iteration == 0:
                # The worker delivered before the mission parked on its
                # critic: that result is restored in the workspace and its log
                # is still archived. Only the review is missing — run it, never
                # the worker again (and never on a paid approval).
                worker = None
                paid_gate: PaidCallGate | None = None
                spawn_result = self._SpawnResult(
                    worker_id=f"review-{step.task_id[:13]}",
                    cost_usd=0.0,
                    tokens_used=0,
                    session_id=None,
                )
            else:
                # A factory that refuses to switch to a billing fallback parks the task.
                try:
                    worker, paid_gate = await asyncio.to_thread(
                        self._make_worker, mission_id, step
                    )
                except WorkerCapacityUnavailable as exc:
                    logger.warning(
                        "Task %s iter %d: no worker capacity (%s) — parking the "
                        "mission instead of switching provider",
                        step.task_id, iteration, exc,
                    )
                    self._capacity_wait[mission_id] = {
                        "reason": exc.reason,
                        "provider": exc.provider,
                        "error_detail": exc.detail or None,
                    }
                    return TaskOutcome.WAITING_CAPACITY
                try:
                    # BUG-LIVE-03 (2026-05-14): never reuse the `openclaw` session-id
                    # across critic iterations. Live repro mission_019e2605
                    # showed that `openclaw` 2026.5.7 prefers the failover chain
                    # persisted in the session-state file over the explicit
                    # `--model` CLI flag on resume — so iter1 silently retried
                    # `openai/gpt-5.5` instead of `xai/grok-4.3` and died with
                    # `chain_exhausted`. The Critic's correction context is
                    # already injected into the worker prompt via
                    # `prior_block` (see line 250), so a fresh session loses
                    # nothing.
                    spawn_result = await self._spawn_worker_collect(
                        worker=worker,
                        worker_prompt=worker_prompt,
                        worktree=worktree,
                        mission_dir=mission_dir,
                        log_dir=log_dir,
                        mission_id=mission_id,
                        step=step,
                        iteration=iteration,
                        resume_session_id=None,
                    )
                except Exception:  # noqa: BLE001
                    logger.exception(
                        "Task %s iter %d: worker spawn failed", step.task_id, iteration
                    )
                    if iteration == MAX_CRITIC_LOOPS - 1:
                        return TaskOutcome.ERROR
                    continue

            if paid_gate is not None:
                # Whatever the worker reported beyond its gated calls is
                # charged too (fail closed), then: consent gone or a cap hit
                # mid-run parks the mission; the work so far is archived
                # with the checkpoint and restored on resume.
                automatic = paid_gate.last_automatic
                if automatic is None:  # the worker never went through the gate
                    automatic = mission_id not in self._paid_approval
                paid_gate.settle_reported(spawn_result.cost_usd, automatic=automatic)
                refusal = paid_gate.refusal
                if refusal is None and spawn_result.worker_error and self._paid_exhausted(
                    mission_id
                ):
                    refusal = "paid_cap_reached"
                if refusal is not None:
                    logger.warning(
                        "Task %s iter %d: paid run on %s stopped (%s) — parking "
                        "the mission",
                        step.task_id, iteration, paid_gate.provider, refusal,
                    )
                    self._capacity_wait[mission_id] = {
                        "reason": refusal,
                        "provider": paid_gate.provider,
                        "error_detail": None,
                    }
                    # No iteration diff recorded: the task's final archive
                    # falls back to a fresh diff of the worktree.
                    return TaskOutcome.WAITING_CAPACITY

            # git add/diff/ls-files over the whole worktree: off the loop.
            diff_text = await asyncio.to_thread(self._capture_diff, worktree)
            log_text = self._read_stream_log(log_dir)
            # Out-of-worktree deliverables (live mission_019e7abd, 2026-05-30):
            # a task may legitimately target an absolute path outside the
            # worktree (e.g. the user's Desktop). `_capture_diff` is
            # worktree-scoped and returns empty for those, which the Critic's
            # GROUND-TRUTH-RULE fails deterministically. Credit external files
            # the worker actually wrote (real tool_use + verified on disk) so
            # the Critic reviews real content instead of failing 3× on a blind
            # spot. Must run before the iter-diff record, the WorkerDraftReady
            # publish, the safety scan, and the Critic call below — all consume
            # `diff_text`.
            diff_text = self._augment_diff_with_external_writes(
                diff_text, log_text, worktree
            )
            # Side-effecting git/GitHub work (commit, push, open a PR) leaves no
            # worktree diff — the change is a commit or a remote ref update done
            # via the shell. Credit those verified, non-errored commands so a
            # "commit and push" / "open PRs" task is reviewed on its real
            # subprocess output instead of failing 3× on a blind empty diff
            # (the dominant Git/GitHub critic_loop_exhausted false-negative).
            diff_text = self._augment_diff_with_command_evidence(
                diff_text, log_text
            )
            # Desktop/process-launch work (open Explorer, launch Chrome, etc.)
            # also produces NO worktree diff — the deliverable is a running
            # process. Credit verified launch commands so a diff-less
            # "open Explorer" / "start Calculator" task can be approved instead
            # of failing 3× with critic_loop_exhausted. Mirrors the git/gh
            # command-evidence path above.
            diff_text = self._augment_diff_with_desktop_action_evidence(
                diff_text, log_text
            )
            # Record this iteration's diff verbatim. Later iterations may
            # overwrite the worktree with a no-op Edit (live repro
            # mission_019e3288: iter0=1237B real diff, iter1+iter2=0B), so
            # capturing the worktree snapshot in `_archive_task_artifacts`
            # alone would lose iter0's real work. We persist every
            # iteration's bytes here and let the archive step pick the
            # largest non-empty one as the canonical `diff.patch`.
            self._task_iter_diffs.setdefault(step.task_id, []).append(
                (iteration, diff_text)
            )
            if spawn_result.session_id:
                session_id = spawn_result.session_id

            # Fail-fast on terminal worker errors (billing, auth, etc.). The
            # Critic cannot review work that never happened; iterating 3
            # times burns credits and minutes only to fail with the same
            # underlying cause hidden under "critic_loop_exhausted".
            #
            # WorkerKilled.reason is a closed literal — we map the upstream
            # text to the closest applicable label (billing/balance →
            # "budget", everything else → "user") and log the verbatim
            # message at ERROR level so it shows up in jarvis_desktop.log
            # immediately above the failure announcement.
            if spawn_result.supervisor_tool_failed:
                error_detail = (
                    spawn_result.supervisor_tool_error
                    or "Supervisor tool execution did not complete successfully."
                )[:300]
                self._mission_failure_context[mission_id] = {
                    "error_class": "supervisor_tool_failed",
                    "error_detail": error_detail,
                    "failed_provider": (
                        getattr(worker, "provider", None)
                        or getattr(worker, "cli", None)
                    ),
                }
                logger.error(
                    "Task %s iter %d: refusing critic review after an "
                    "integrity-compromised supervisor tool grant (a call was "
                    "still running or its outcome is unknown): %s",
                    step.task_id,
                    iteration,
                    error_detail,
                )
                await self._publish_worker_killed(
                    mission_id=mission_id,
                    worker_id=spawn_result.worker_id,
                    reason="worker_error",
                    error_class="supervisor_tool_failed",
                    error_detail=error_detail,
                )
                return TaskOutcome.ERROR

            if spawn_result.worker_error:
                err_lower = spawn_result.worker_error.lower()
                # Structured flag first (robust), result-text "timeout" as a
                # belt-and-suspenders fallback. The flag is why a codex/gemini
                # timeout that left a real diff now reaches the grade-partial
                # branch below instead of being discarded as task_error.
                is_timeout = spawn_result.worker_timed_out or "timeout" in err_lower
                # A transient provider error (rate-limit / overloaded / 429 /
                # 503) is NOT a real failure — retry on a fresh, serialised spawn
                # like a timeout instead of killing the mission as task_error.
                # Keeps every provider reliable when the shared Claude Max OAuth
                # subscription throttles under load (2026-06-09 codex verify:
                # task_error rounds were throttle, not a code fault).
                is_transient = _worker_error_is_transient(err_lower)
                # Dead provider AUTH (401 / not logged in / expired token) is
                # retryable too — not because the credential heals, but because
                # the worker factory is re-consulted on every iteration and the
                # failing worker flagged its provider dead (claude_auth_dead /
                # codex_needs_reauth), so the retry runs on a DIFFERENT family
                # (2026-07-06: expired Claude OAuth token killed every mission
                # terminally while codex + OpenRouter were healthy — AP-22).
                is_auth = _worker_error_is_auth(err_lower)
                # Classify once, reuse below for both the recorded context and
                # the WorkerKilled payload — avoids re-deriving error_detail
                # from spawn_result.worker_error twice and re-fetching
                # error_class back out of the dict we just wrote.
                error_class = _classify_worker_error(
                    spawn_result.worker_error,
                    timed_out=spawn_result.worker_timed_out,
                )
                error_detail = spawn_result.worker_error[:300]
                # Record the classified failure for the terminal MissionFailed
                # event. Last write wins: the final iteration's cause is the
                # one the mission actually died of.
                self._mission_failure_context[mission_id] = {
                    "error_class": error_class,
                    "error_detail": error_detail,
                    "failed_provider": (
                        getattr(worker, "provider", None)
                        or getattr(worker, "cli", None)
                    ),
                }
                kill_reason: Literal[
                    "timeout", "user", "budget", "parent_cancelled",
                    "injection_detected", "path_guard", "worker_error",
                ] = (
                    "budget"
                    if ("balance" in err_lower or "billing" in err_lower
                        or "credit" in err_lower)
                    else "timeout" if is_timeout
                    # Honest: a non-timeout/non-billing worker error is NOT a
                    # user cancellation. "worker_error" replaces the old "user"
                    # mislabel (five-layer: events.py / TS / voice / parity).
                    else "worker_error"
                )
                logger.error(
                    "Task %s iter %d: worker terminal error (%s) — %s",
                    step.task_id, iteration, kill_reason,
                    spawn_result.worker_error,
                )
                # A timeout-killed worker that STILL left real files on disk
                # (non-empty diff after the external-write augmentation above)
                # is GRADED by the critic, not discarded. Live false-negative
                # E1: a long Git/build task ("open PRs", "commit and push")
                # completes its writes, then the worker's 630s wall-clock cap
                # fires on the trailing network/IO and the process is killed.
                # The old loop returned TaskOutcome.ERROR → task_error and threw
                # the real on-disk work away. The diff is the ground truth; the
                # critic is the judge — fall through to the draft + critic call
                # below so the user keeps work that actually happened. An empty
                # diff means nothing was produced (a genuine zero-output hang,
                # e.g. Claude Max OAuth contention), so keep the transient-retry
                # / hard-fail behaviour for that case.
                if (
                    is_timeout or is_transient or is_auth
                ) and not _real_diff_is_empty(diff_text):
                    logger.warning(
                        "Task %s iter %d: worker hit a timeout/transient/auth "
                        "error but left a non-empty diff (%d bytes) — grading "
                        "the partial work with the critic instead of failing "
                        "as task_error",
                        step.task_id, iteration, len(diff_text),
                    )
                    # The critic is now the judge: if it rejects, the honest
                    # cause is the critic verdict, not this (survived) worker
                    # error — drop the recorded context so a later
                    # _fail_mission cannot misattribute the failure (stale
                    # cross-outcome context, AP-19 class).
                    self._mission_failure_context.pop(mission_id, None)
                    # Deliberately fall through (no continue / no return): the
                    # WorkerDraftReady publish + critic call below grade the
                    # partial deliverable. We intentionally do NOT emit
                    # WorkerKilled here: the worker's output is being judged, not
                    # discarded — emitting a kill event would contradict a
                    # subsequent MissionApproved. If the critic instead rejects
                    # the partial work, the honest failure cause is the critic
                    # verdict (critic_loop_exhausted / rejected), not "timeout";
                    # the timeout itself is recorded in the logger.error above.
                # A worker timeout with no output is transient (Claude Max OAuth
                # contention: claude produced zero output and was killed by the
                # first-output gate). Retry on a fresh spawn instead of failing
                # the whole mission — the heavy-phase semaphore (_mission_sem,
                # default 1) serialises the retry so it no longer competes with
                # the spawn that just timed out. Budget/auth errors stay fatal.
                elif (
                    is_timeout or is_transient or is_auth
                ) and iteration < MAX_CRITIC_LOOPS - 1:
                    logger.warning(
                        "Task %s iter %d: worker %s with no usable output — "
                        "retrying on a fresh spawn%s",
                        step.task_id, iteration,
                        "timed out" if is_timeout
                        else "hit a transient/rate-limit error" if is_transient
                        else "hit a dead-auth error (401/not logged in)",
                        "" if not is_auth
                        else "; the worker factory will pick a different "
                        "provider family (the failing provider is flagged "
                        "auth-dead)",
                    )
                    continue
                else:
                    await self._publish_worker_killed(
                        mission_id=mission_id,
                        worker_id=spawn_result.worker_id,
                        reason=kill_reason,
                        error_class=error_class,
                        error_detail=error_detail,
                    )
                    # A worker that ran out of time (wall-clock cap) on its
                    # final attempt is a TIMEOUT, not a crash. Surface the
                    # honest `attempts_timed_out` reason (deep-dive 2026-06-07,
                    # mission 019ea1da) so the voice layer speaks the "time limit
                    # exceeded" phrase instead of the alarming "worker aborted"
                    # phrase that a real crash produces. Any other worker error
                    # (auth/billing/non-timeout crash) stays ERROR.
                    if is_timeout:
                        return TaskOutcome.TIMED_OUT
                    # A spent quota window is not a fault of the work: park
                    # the mission with its checkpoint instead of failing it —
                    # on a subscription install. A key-only install keeps its
                    # fail-or-cross behaviour (AP-22); it never parks.
                    if error_class == "provider_quota" and self._policy.pinned():
                        self._capacity_wait[mission_id] = {
                            "reason": "provider_quota",
                            "provider": worker_family(worker),
                            "error_detail": error_detail,
                        }
                        return TaskOutcome.WAITING_CAPACITY
                    return TaskOutcome.ERROR

            # WorkerDraftReady event — BudgetTracker.bind_to_event_bus
            # auto-records cost_usd via the bus subscription (init.py:119).
            # We DO NOT call self._budget.record() explicitly here to avoid
            # double-counting. Hard-abort on overrun is detected by the
            # pre-spawn assert_under_limit() check at the top of each
            # iteration of this loop.
            # Persist the current draft BEFORE announcing it. The final archive
            # in the worktree-cleanup block is still authoritative, but it never
            # runs after a hard process crash. A WorkerDraftReady event must not
            # point at a deliverable that exists only in a disposable worktree.
            try:
                snapshot = await asyncio.to_thread(
                    self._archive_task_artifacts,
                    worktree=worktree,
                    mission_dir=mission_dir,
                    task_id=step.task_id,
                    drain_iteration_diffs=False,
                )
                if snapshot is None:
                    logger.warning(
                        "draft artifact snapshot returned no archive for %s",
                        worktree,
                    )
            except Exception:  # broad-except: snapshot is best-effort
                logger.warning(
                    "draft artifact snapshot failed for %s",
                    worktree,
                    exc_info=True,
                )
            await self._publish_worker_draft(
                mission_id=mission_id,
                worker_id=spawn_result.worker_id,
                diff=diff_text,
                cost_usd=spawn_result.cost_usd,
                tokens_used=spawn_result.tokens_used,
                session_id=session_id or "",
            )
            # Detect budget overrun caused by this iteration's draft so we
            # can publish WorkerKilled and abort fast (instead of waiting
            # for the next pre-spawn check).
            try:
                self._budget.assert_under_limit(mission_id)
            except BudgetExceeded:
                logger.warning(
                    "Task %s: budget exceeded after iter %d", step.task_id, iteration
                )
                await self._publish_worker_killed(
                    mission_id=mission_id,
                    worker_id=spawn_result.worker_id,
                    reason="budget",
                )
                return TaskOutcome.BUDGET_EXCEEDED

            # Phase-5 Safety: PostToolUse-Scanner gegen Injection + Path-Guard.
            if self._safety_enabled:
                safety_kill_reason = await self._safety_scan(
                    mission_id=mission_id,
                    worker_id=spawn_result.worker_id,
                    diff_text=diff_text,
                    log_text=log_text, worktree=worktree,
                )
                if safety_kill_reason is not None:
                    return TaskOutcome.ERROR

            # Critic-Call. Honest supervisor-tool refusals (denied/timed-out/
            # errored calls the worker OBSERVED in-stream) did not abort the
            # iteration — only integrity failures do — but the critic must
            # judge the deliverable WITH the refusal list: "the task depended
            # on the denied call" is a reject, "the worker adapted" is not
            # (BUG-096: execution, artifact, approval, and outcome are four
            # separate facts). Appended to the critic's log view only, never
            # to the diff, and after the safety scan so the scanner never
            # reads our own note.
            critic_log = log_text
            if spawn_result.supervisor_tool_refusals:
                critic_log = (
                    f"{log_text}\n\n"
                    "# supervisor-tool refusals (observed by the worker)\n"
                    f"{spawn_result.supervisor_tool_refusals}\n"
                )
            # Both off the loop: they read the config and the key store, or ask a CLI. A
            # paid critic call needs consent (setting or approval), re-checked per call.
            env = await asyncio.to_thread(self._env_builder, mission_dir)
            critic_gate = await asyncio.to_thread(self._critic_gate, mission_id)
            critic_kwargs: dict[str, Any] = (
                {"paid_gate": critic_gate} if critic_gate is not None else {}
            )
            try:
                verdict = await self._runner.run(
                    # Judged against the task as the user corrected it.
                    mission_prompt=with_corrections(mission_prompt, handed),
                    worker_diff=diff_text,
                    worker_log=critic_log,
                    prior_reflections=prior_block,
                    iteration=iteration,
                    worktree=worktree,
                    env=env,
                    security_tag=_detect_security_tag(step.prompt),
                    **critic_kwargs,
                )
            except CriticCapacityUnavailable as exc:
                # No critic can grade: no subscription has capacity and no
                # consented paid call was possible. The worker's result is kept
                # (archived with the checkpoint) and only the review resumes
                # later — no worker re-run.
                logger.warning(
                    "Task %s iter %d: critic has no capacity (%s) — parking the "
                    "mission with the review pending",
                    step.task_id, iteration, exc,
                )
                return self._park_for_review(
                    mission_id, step, exc.reason, exc.provider, exc.detail,
                    counts_as_failure=False,
                )
            except CriticTimeout as exc:
                # A critic timeout is TRANSIENT (the critic also shells out to
                # `claude` over the same Claude Max OAuth; under concurrent load
                # it throttles). Unlike a malformed verdict, retrying CAN help —
                # so we re-run the critic on a fresh iteration instead of failing
                # the mission. This is the dominant cause of the 22
                # `critic_unavailable` failures, all clustered on high-load days.
                logger.warning(
                    "Task %s iter %d: critic timed out (transient, likely OAuth "
                    "contention): %s", step.task_id, iteration, exc,
                )
                if not _real_diff_is_empty(diff_text):
                    # Delivered work is never redone for a critic that did
                    # not answer: park and review it later (bounded).
                    return self._park_for_review(
                        mission_id, step, "provider_unavailable", self._critic_family(),
                        str(exc)[:200], counts_as_failure=True,
                    )
                if iteration == MAX_CRITIC_LOOPS - 1:
                    # No iterations left to retry the critic.
                    return (
                        TaskOutcome.CRITIC_UNAVAILABLE
                        if critic_ok_count == 0
                        else TaskOutcome.EXHAUSTED
                    )
                # The iter diff is already persisted in self._task_iter_diffs, so
                # re-spawning the worker loses no work; tell it its output is
                # already applied so it only addresses gaps (idempotency guard).
                reflections.append(
                    iteration,
                    "Critic timed out (infrastructure contention, not a defect in "
                    "your work). Your previous output is preserved in the worktree "
                    "— do NOT redo work that is already applied; only address any "
                    "remaining gaps.",
                    [],
                )
                continue
            except (CriticSchemaInvalid, CriticVerdictInconsistent) as exc:
                logger.warning("Task %s iter %d: critic failed: %s", step.task_id, iteration, exc)
                if not _real_diff_is_empty(diff_text):
                    # The worker delivered; the critic could not judge it.
                    # Keep the work, never re-run the worker, review it later
                    # — and fail honestly once the critic stays broken.
                    return self._park_for_review(
                        mission_id, step, "provider_unavailable", self._critic_family(),
                        str(exc)[:200], counts_as_failure=True,
                    )
                # Live forensic 2026-05-16 (mission_019e3288): a Critic
                # subprocess crash on iter0 (EPERM symlink + Unknown
                # agent id) currently degrades to `continue` and the
                # worker's real iter0 work is silently overwritten by
                # iter1+iter2 no-ops. When the worker DID produce real
                # output (non-empty diff after stripping managed persona
                # files), don't iterate — surface `critic_unavailable`
                # immediately so the user knows their work survived in
                # the worktree and the failure was infrastructure, not
                # the worker. Conservative scope: only short-circuit on
                # iter0; later iterations may carry partial corrections
                # that the next loop should still try to refine. A malformed
                # verdict (schema/consistency) will NOT improve on retry, so —
                # unlike CriticTimeout above — we keep the fast short-circuit.
                if iteration == 0 and not _real_diff_is_empty(diff_text):
                    logger.error(
                        "Task %s: critic crashed on iter0 with non-empty diff "
                        "(%d bytes) — short-circuiting to critic_unavailable "
                        "to preserve the worker's real work",
                        step.task_id, len(diff_text),
                    )
                    return TaskOutcome.CRITIC_UNAVAILABLE
                if iteration == MAX_CRITIC_LOOPS - 1:
                    # Audit-2 (2026-05-18): differentiate between
                    # "Critic was broken throughout" (CRITIC_UNAVAILABLE)
                    # and "Critic gave real feedback but the worker
                    # never reached approve" (EXHAUSTED). If no
                    # iteration ever produced a valid Critic verdict,
                    # the loop terminated because the Critic itself
                    # was unusable — the worker was never actually
                    # judged on its merits.
                    if critic_ok_count == 0:
                        logger.error(
                            "Task %s: all %d critic iterations failed with "
                            "exceptions — surfacing critic_unavailable",
                            step.task_id, MAX_CRITIC_LOOPS,
                        )
                        return TaskOutcome.CRITIC_UNAVAILABLE
                    return TaskOutcome.EXHAUSTED
                # Behandle wie revise — neue Iteration
                reflections.append(iteration, f"Critic exception: {type(exc).__name__}", [])
                continue

            # Got a parsed verdict — count it as a successful Critic
            # round-trip regardless of approve/revise/reject. Used by
            # the loop-exhaustion branch above to distinguish
            # `critic_unavailable` from `critic_loop_exhausted`.
            critic_ok_count += 1

            # Publish verdict event
            await self._publish_critic_verdict(
                mission_id=mission_id,
                worker_id=spawn_result.worker_id,
                verdict=verdict,
                iteration=iteration,
            )

            # Verdict evaluation
            if is_approval_valid(verdict):
                # A correction that arrived while this attempt ran: the result
                # is good for the task as it was, not as the user changed it.
                # The next attempt changes the same workspace, so from here on
                # the step ends as that attempt ends, also when it fails.
                late = (await asyncio.to_thread(inbox.read))[len(handed):]
                if late and self._can_start_correction(iteration, task_t0):
                    reflections.append(
                        iteration,
                        "The result was accepted, but the user changed the task while "
                        "this attempt ran. Apply the user's corrections to it.",
                        [],
                    )
                    await self._publish_correction(
                        mission_id=mission_id,
                        worker_id=spawn_result.worker_id,
                        instruction=late[-1].text,
                        iteration=iteration,
                        next_model=(FRONTIER_MODEL if iteration + 1 >= 2 else "sonnet"),
                        # The user asked for this attempt, not the reviewer.
                        source_actor="ui",
                    )
                    continue
                if late:
                    logger.warning(
                        "Task %s: %d correction(s) arrived too late for another "
                        "attempt and were not applied",
                        step.task_id, len(late),
                    )
                    await asyncio.to_thread(inbox.note_unapplied, step.task_id, late)
                # Read-only / informational task: capture the worker's answer
                # so the mission speaks it back instead of "Mission
                # abgeschlossen." Two shapes qualify — (a) empty diff + real
                # tool evidence + answer, and (b) a pure question (no tools, no
                # diff) whose answer IS the deliverable (mission_prompt is
                # informational; live mission 019ec638, 2026-06-14). Code tasks
                # (non-empty diff) yield None here and keep the generic summary.
                answer = readonly_answer(diff_text, log_text, prompt=mission_prompt)
                if answer:
                    self._task_answers.setdefault(mission_id, []).append(answer)
                return TaskOutcome.APPROVED

            if verdict.verdict == "reject":
                return TaskOutcome.REJECTED

            # revise — persist reflection + next iteration
            reflections.append(
                iteration,
                verdict.summary or "no summary",
                [i.evidence_ref for i in verdict.issues],
            )

            # Publish WorkerCorrectionRequired
            await self._publish_correction(
                mission_id=mission_id,
                worker_id=spawn_result.worker_id,
                instruction=verdict.correction_instruction or "address critic feedback",
                iteration=iteration,
                next_model=(FRONTIER_MODEL if iteration + 1 >= 2 else "sonnet"),
            )

        # MAX_CRITIC_LOOPS exhausted without approval
        return TaskOutcome.EXHAUSTED

    # --- Worker-Spawn-Adapter ---------------------------------------------

    class _SpawnResult:
        """Internal — aggregate of worker stream events."""

        def __init__(
            self,
            *,
            worker_id: str,
            cost_usd: float,
            tokens_used: int,
            session_id: str | None,
            worker_error: str | None = None,
            worker_timed_out: bool = False,
            supervisor_tool_failed: bool = False,
            supervisor_tool_error: str | None = None,
            supervisor_tool_refusals: str | None = None,
        ) -> None:
            self.worker_id = worker_id
            self.cost_usd = cost_usd
            self.tokens_used = tokens_used
            self.session_id = session_id
            # True when the worker's terminal result carried the structured
            # `timed_out` flag (a wall-clock / first-output timeout). The
            # orchestrator keys is_timeout off THIS, not a "timeout" substring
            # in worker_error — so a codex/gemini timeout that left a real diff
            # is graded, not discarded (mission 019eacb8).
            self.worker_timed_out = worker_timed_out
            # Non-None when the worker subprocess returned a terminal
            # `result` event with is_error=True. Carries the upstream
            # error message verbatim (e.g. "Credit balance is too low"
            # from a 400 billing_error, "Not logged in" when the CLI has
            # no credentials). Used by the calling loop to fail-fast
            # instead of grinding through MAX_CRITIC_LOOPS retries.
            self.worker_error = worker_error
            self.supervisor_tool_failed = supervisor_tool_failed
            self.supervisor_tool_error = supervisor_tool_error
            # Observed refusals (denied/timed_out/error/cancelled) — the
            # worker saw these in-stream and could adapt; they do NOT fail
            # the iteration, they inform the critic (BUG-096 four facts).
            self.supervisor_tool_refusals = supervisor_tool_refusals

    # --- Phase-5 Safety -----------------------------------------------------

    async def _safety_scan(
        self,
        *,
        mission_id: str,
        worker_id: str,
        diff_text: str,
        log_text: str,
        worktree: Path | None = None,
    ) -> str | None:
        """Scans worker output against injection + path-guard.

        Returns:
            None if everything is clean. Otherwise: kill-reason (e.g.
            "injection_detected" or "path_guard:.env"). In that case the
            method also publishes a WorkerKilled event.
        """
        # 1) Injection-Scanner — high/critical blocks, med/low logged.
        # The stream log is reduced to worker-AUTHORED text first: the raw
        # stream.jsonl carries the output of the worker's read commands
        # (rg / Get-Content / tool_result blocks), and any worker reading
        # this repo's own safety blacklist, security docs or frontend
        # secret-panel code was killed AFTER delivering a clean diff
        # (live mission 019eadaf-272d, 2026-06-09 — 20 min of work
        # discarded via WorkerKilled(injection_detected) on rm -rf / from
        # dodaios.toml.example). Authored channels (assistant prose,
        # commands, tool_use inputs) stay fully scanned.
        # Off the loop: a long log takes seconds.
        detections = await asyncio.to_thread(injection_scan, diff_text, where="diff")
        authored = await asyncio.to_thread(
            extract_worker_authored_text, log_text, [str(worktree)] if worktree else []
        )
        detections += await asyncio.to_thread(injection_scan, authored, where="log")
        if has_high_severity(detections):
            top = next(
                (d for d in detections if d.severity in ("critical", "high")),
                detections[0],
            )
            logger.warning(
                "Mission %s: injection detected in %s — pattern=%s severity=%s",
                mission_id, top.where, top.pattern_id, top.severity,
            )
            await self._publish_worker_killed(
                mission_id=mission_id,
                worker_id=worker_id,
                reason="injection_detected",
            )
            return "injection_detected"

        # 2) Path-Guard auf diff-File-Pfade
        blocked_paths = filter_diff_paths(
            diff_text, extra_globs=self._extra_blocked_globs
        )
        if blocked_paths:
            reason = f"path_guard:{blocked_paths[0]}"
            logger.warning(
                "Mission %s: path-guard blocked — paths=%s", mission_id, blocked_paths
            )
            await self._publish_worker_killed(
                mission_id=mission_id, worker_id=worker_id, reason=reason,
            )
            return reason

        return None

    # --- Helpers ----------------------------------------------------------

    # --- Capacity resume ----------------------------------------------------

    # --- Paid-API approval ---------------------------------------------------

    @property
    def capacity_policy(self) -> CapacityPolicy:
        """The live capacity answers this runner decides with (read-only)."""
        return self._policy

    @property
    def paid_option(self) -> PaidOption | None:
        """The paid alternative this runner offers, if any (read-only)."""
        return self._paid_option


# --- Module-level helpers ---


def _short_slug(text: str, *, max_len: int = 30) -> str:
    """Short kebab-slug for mission naming."""
    import re

    out = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return (out[:max_len] or "mission").rstrip("-")


_SECURITY_KEYWORDS = (
    "auth", "oauth", "password", "secret", "token",
    "crypto", "encrypt", "decrypt", "hash", "salt",
    "database", "sql ", "injection", "xss", "csrf",
    "permission", "privilege", "sudo", "admin",
)


def _detect_security_tag(prompt: str) -> bool:
    """True when the step prompt contains security-relevant keywords.

    Triggers critic-tier escalation Sonnet -> Opus even in iter 0.
    """
    lower = prompt.lower()
    return any(kw in lower for kw in _SECURITY_KEYWORDS)


__all__ = [
    "MAX_WORKERS_PER_MISSION",
    "EnvBuilderFn",
    "JobFactoryFn",
    "Controller",
    "TaskOutcome",
    "WorkerFactoryFn",
]

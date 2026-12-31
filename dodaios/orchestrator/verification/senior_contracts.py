"""Shared values for a delegated order and its lead-chat WebSocket notices.

The chat persists a normal notice event. Its payload is notice(value).
The receiving conversation is chosen by the service, never by the payload.
Session and turn ids in a payload identify the worker, not the recipient.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, ClassVar, Literal


@dataclass(frozen=True, slots=True)
class ProjectDecision:
    id: str
    rule: str
    reason: str
    paths: tuple[str, ...] = ()
    source_ev: str = ""
    status: Literal["active", "superseded"] = "active"


@dataclass(frozen=True, slots=True)
class DecisionConflict:
    decision: ProjectDecision
    evidence: str


@dataclass(frozen=True, slots=True)
class PushbackWarning:
    kind: ClassVar[str] = "pushback_warning"
    brief_id: str
    reason: Literal["decision_conflict", "high_risk", "wide_scope", "ambiguous", "missing_intent"]
    question: str
    paths: tuple[str, ...] = ()
    conflicts: tuple[DecisionConflict, ...] = ()


@dataclass(frozen=True, slots=True)
class ScopeClaim:
    run_id: str
    repo_id: str
    folder: str
    paths: tuple[str, ...] = ()
    session_id: str = ""


@dataclass(frozen=True, slots=True)
class OverlapResolution:
    claim: ScopeClaim
    isolated: bool = False
    excluded: tuple[str, ...] = ()
    overlaps: tuple[str, ...] = ()
    warning: str = ""


@dataclass(frozen=True, slots=True)
class DriftAlert:
    kind: ClassVar[str] = "drift_detected"
    run_id: str
    session_id: str
    turn_id: str
    reason: Literal["repeated_failure", "outside_scope", "stalled_tool"]
    count: int
    paths: tuple[str, ...] = ()
    actions: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class DriftResolved:
    kind: ClassVar[str] = "drift_resolved"
    run_id: str
    session_id: str
    turn_id: str


@dataclass(frozen=True, slots=True)
class ScanFinding:
    rule: str
    path: str
    line: int = 0


@dataclass(frozen=True, slots=True)
class LocalCheckResult:
    command: str
    exit_code: int | None
    duration_ms: int
    status: Literal["passed", "failed", "timeout", "skipped", "error"]
    reason: str = ""


@dataclass(frozen=True, slots=True)
class IntentFinding:
    file: str
    line: int
    problem: str
    fix: str = ""


@dataclass(frozen=True, slots=True)
class Intervention:
    """One confirmed follow-up order, indexed by the output it challenged."""

    kind: ClassVar[str] = "follow_up_sent"
    run_id: str
    session_id: str
    iteration: int
    template: str
    rules: tuple[str, ...] = ()
    paths: tuple[str, ...] = ()
    checks: tuple[str, ...] = ()
    findings: tuple[IntentFinding, ...] = ()
    scan_findings: tuple[ScanFinding, ...] = ()


@dataclass(frozen=True, slots=True)
class SeniorHandoffSummary:
    kind: ClassVar[str] = "senior_handoff"
    changed: str
    caught_and_verified: tuple[str, ...]
    needs_user_call: tuple[str, ...]
    decision_refs: tuple[str, ...]
    run_id: str
    verdict: str
    session_id: str = ""
    paths: tuple[str, ...] = ()
    commit: str = ""
    added: int = 0
    deleted: int = 0
    interventions: tuple[Intervention, ...] = ()
    local_checks: tuple[LocalCheckResult, ...] = ()
    ci_status: str = ""
    review_status: str = ""
    scan_status: str = ""
    files: int | None = None
    truncated: bool = False
    findings: tuple[IntentFinding, ...] = ()
    scan_findings: tuple[ScanFinding, ...] = ()
    decisions: tuple[ProjectDecision, ...] = ()
    decision_question: str = ""
    ci_failing: tuple[str, ...] = ()
    reason_code: str = ""
    outcome: str = ""
    reviewed_lines: tuple[str, ...] = ()


def notice(
    value: PushbackWarning | DriftAlert | DriftResolved | Intervention | SeniorHandoffSummary,
) -> dict[str, Any]:
    """Payload for the chat service's post_notice and for replay over /ws."""
    return {"kind": value.kind, **asdict(value)}

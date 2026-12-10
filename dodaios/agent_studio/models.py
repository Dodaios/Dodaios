"""Canonical data models and wire DTOs for ``dodaios.agent_studio``.

Every JSON shape uses snake_case fields matching the Phase 1 API contract so
REST handlers, WebSocket frames, SQLite persistence, and frontend DTOs stay in
lockstep.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

RunnerKind = Literal["brain", "api", "cli", "acp"]
CostMetering = Literal["metered", "plan_included", "none"]
EnvironmentTier = Literal["local_workspace", "container_sandbox", "remote_ssh"]
WorkspaceMode = Literal["isolated_dir", "git_worktree", "attached_repo"]
NetworkPolicy = Literal["default", "none", "limited"]
TeamRole = Literal["standalone", "coordinator", "specialist"]
AgentStatus = Literal["idle", "running", "waiting_approval", "rescheduled", "error"]
ToolPolicy = Literal["ask", "auto_review", "always_ask", "bypass_safe"]
RoutineAutonomy = Literal["approval_required", "budget_autonomous", "manual_only"]
SessionState = Literal["idle", "running", "waiting_approval", "rescheduled", "terminated"]
RetryStatus = Literal["retrying", "exhausted", "terminal"]
EventKind = Literal[
    "user_message",
    "assistant_delta",
    "assistant_message",
    "thinking_delta",
    "tool_call",
    "tool_result",
    "approval_requested",
    "approval_resolved",
    "steer_queued",
    "session_state",
    "session_error",
    "artifact_created",
    "system_notice",
]
ErrorCode = Literal[
    "rate_limit",
    "network",
    "provider_error",
    "sandbox_unavailable",
    "budget_exceeded",
    "permission_denied",
    "timeout",
    "internal",
]
ApprovalStatus = Literal["pending", "allow_once", "always_allow", "deny"]
ApprovalDecision = Literal["allow_once", "always_allow", "deny"]
ApprovalRiskTier = Literal["ask", "confirm"]
ControlAction = Literal["pause", "resume", "steer", "stop"]
ArtifactBucket = Literal["uploads", "outputs"]

#: Anti-misclick floor enforced on approval cards (milliseconds).
APPROVAL_GUARD_MS = 500


def utc_now_iso() -> str:
    """Return an ISO-8601 UTC timestamp with second precision and ``Z`` suffix."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def utc_now_ms() -> int:
    """Return the current UTC epoch timestamp in milliseconds."""
    return int(datetime.now(UTC).timestamp() * 1000)


class AgentStudioError(Exception):
    """Base domain error for the clean-slate Agents subsystem."""


class AgentNotFoundError(AgentStudioError):
    """Raised when an agent ID does not exist."""


class SessionNotFoundError(AgentStudioError):
    """Raised when a session ID does not exist."""


class ApprovalNotFoundError(AgentStudioError):
    """Raised when an approval ID does not exist for a session."""


class VersionNotFoundError(AgentStudioError):
    """Raised when a requested agent version does not exist."""


class InvalidStateError(AgentStudioError):
    """Raised when an operation is invalid for the current session or approval state."""


class RunnerCapabilities(BaseModel):
    """Declared runtime capabilities for a single runner."""

    model_config = ConfigDict(frozen=True)

    streaming: bool = True
    mid_run_steer: bool = False
    tool_approval: bool = True
    subthreads: bool = False
    cost_metering: CostMetering = "none"


class RunnerDescriptor(BaseModel):
    """Wire descriptor for one selectable execution runner."""

    model_config = ConfigDict(frozen=True)

    id: str
    kind: RunnerKind
    label: str
    available: bool
    capabilities: RunnerCapabilities
    unavailable_reason: str | None = None


class EnvironmentConfig(BaseModel):
    """Execution environment configuration attached to an agent version."""

    model_config = ConfigDict(frozen=True)

    tier: EnvironmentTier = "local_workspace"
    workspace_mode: WorkspaceMode = "isolated_dir"
    repo_path: str | None = None
    network_policy: NetworkPolicy = "default"
    pinned_packages: list[str] = Field(default_factory=list)


class AgentVersionRecord(BaseModel):
    """Immutable snapshot of an agent's configuration at a specific version."""

    model_config = ConfigDict(frozen=True)

    version: int
    instructions: str
    runner_id: str
    model_override: str | None = None
    environment: EnvironmentConfig = Field(default_factory=EnvironmentConfig)
    tool_policy: ToolPolicy = "ask"
    tool_overrides: dict[str, str] = Field(default_factory=dict)
    skills: list[str] = Field(default_factory=list)
    change_note: str = ""
    created_at: str


class AgentSummary(BaseModel):
    """Compact agent representation returned by list endpoints."""

    model_config = ConfigDict(frozen=True)

    id: str
    name: str
    description: str = ""
    team_id: str | None = None
    team_role: TeamRole = "standalone"
    status: AgentStatus = "idle"
    current_version: int = 1
    runner_id: str = "brain:default"
    model_override: str | None = None
    environment: EnvironmentConfig = Field(default_factory=EnvironmentConfig)
    tool_policy: ToolPolicy = "ask"
    tool_overrides: dict[str, str] = Field(default_factory=dict)
    review_rules: list[str] = Field(default_factory=list)
    routine_autonomy: RoutineAutonomy = "approval_required"
    budget_usd_cap: float = 2.0
    tint_index: int | None = None
    active_session_id: str | None = None
    pending_approvals: int = 0
    unread_attention: bool = False
    last_active_at: str | None = None
    created_at: str
    updated_at: str


class AgentDetail(AgentSummary):
    """Full agent configuration including instructions, skills, and version history."""

    model_config = ConfigDict(frozen=True)

    instructions: str = ""
    skills: list[str] = Field(default_factory=list)
    versions: list[AgentVersionRecord] = Field(default_factory=list)


class TeamSummary(BaseModel):
    """Hub-and-spoke team metadata grouping a coordinator and specialists."""

    model_config = ConfigDict(frozen=True)

    id: str
    name: str
    description: str = ""
    hub_agent_id: str
    member_ids: list[str] = Field(default_factory=list)
    budget_usd_cap: float = 2.0
    created_at: str


class AgentSession(BaseModel):
    """Durable session record pinning an agent version and workspace."""

    model_config = ConfigDict(frozen=True)

    id: str
    agent_id: str
    agent_version: int = 1
    title: str = "New session"
    state: SessionState = "idle"
    step_count: int = 0
    total_tokens: int = 0
    total_cost_usd: float = 0.0
    last_seq: int = 0
    retry_status: RetryStatus | None = None
    last_error: str | None = None
    workspace_root: str = ""
    created_at: str
    updated_at: str


class AgentEvent(BaseModel):
    """Append-only event log row and WebSocket stream frame."""

    model_config = ConfigDict(frozen=True)

    session_id: str
    seq: int
    kind: EventKind
    payload: dict[str, Any] = Field(default_factory=dict)
    created_at: str


class AgentApproval(BaseModel):
    """Durable tool-execution approval record."""

    model_config = ConfigDict(frozen=True)

    id: str
    session_id: str
    agent_id: str
    call_id: str
    tool_name: str
    summary: str
    target: str = ""
    arguments: dict[str, Any] = Field(default_factory=dict)
    risk_tier: ApprovalRiskTier = "ask"
    status: ApprovalStatus = "pending"
    decision: ApprovalDecision | None = None
    rule_saved: str | None = None
    created_at_ms: int
    created_at: str
    resolved_at: str | None = None


class ArtifactEntry(BaseModel):
    """Metadata for a staged upload or session output file."""

    model_config = ConfigDict(frozen=True)

    bucket: ArtifactBucket
    name: str
    rel_path: str
    size: int
    sha256: str
    created_at: str


class DailyMetricPoint(BaseModel):
    """One UTC calendar day bucket in overview metrics."""

    model_config = ConfigDict(frozen=True)

    date: str
    sessions: int = 0
    errors: int = 0
    spend_usd: float = 0.0


class EnvironmentProbe(BaseModel):
    """Availability status of one execution environment tier."""

    model_config = ConfigDict(frozen=True)

    available: bool
    detail: str


class OverviewMetrics(BaseModel):
    """KPI summary and environment readiness snapshot for the Overview page."""

    model_config = ConfigDict(frozen=True)

    window_days: int = 30
    sessions_total: int = 0
    active_sessions: int = 0
    error_rate: float | None = None
    terminal_errors: int = 0
    total_runs: int = 0
    agents_total: int = 0
    agents_active: int = 0
    spend_usd: float = 0.0
    active_seconds: int = 0
    pending_approvals: int = 0
    daily_series: list[DailyMetricPoint] = Field(default_factory=list)
    environment_probes: dict[str, EnvironmentProbe] = Field(default_factory=dict)


class StarterTemplate(BaseModel):
    """Pre-built starter template for single-agent or hub-and-spoke team creation."""

    model_config = ConfigDict(frozen=True)

    id: str
    name: str
    description: str
    is_team: bool = False
    team_role: TeamRole = "standalone"
    default_runner_id: str = "brain:default"
    default_tool_policy: ToolPolicy = "ask"
    default_environment: EnvironmentConfig = Field(default_factory=EnvironmentConfig)
    instructions: str
    skills: list[str] = Field(default_factory=list)
    suggested_prompt: str = ""


class CreateAgentRequest(BaseModel):
    """Request body for ``POST /api/agents``."""

    prompt: str | None = None
    template_id: str | None = None
    name: str | None = None
    description: str | None = None
    instructions: str | None = None
    runner_id: str | None = None
    model_override: str | None = None
    environment: EnvironmentConfig | None = None
    tool_policy: ToolPolicy | None = None
    tool_overrides: dict[str, str] | None = None
    review_rules: list[str] | None = None
    skills: list[str] | None = None
    routine_autonomy: RoutineAutonomy | None = None
    budget_usd_cap: float | None = Field(default=None, ge=0.0)
    tint_index: int | None = None


class CreateTeamRequest(BaseModel):
    """Request body for ``POST /api/agents/teams``."""

    prompt: str | None = None
    template_id: str | None = None
    name: str | None = None
    description: str | None = None
    runner_id: str | None = None
    budget_usd_cap: float | None = Field(default=None, ge=0.0)


class UpdateAgentRequest(BaseModel):
    """Request body for ``PATCH /api/agents/{agent_id}`` (creates a new version)."""

    name: str | None = None
    description: str | None = None
    instructions: str | None = None
    runner_id: str | None = None
    model_override: str | None = None
    clear_model_override: bool = False
    environment: EnvironmentConfig | None = None
    tool_policy: ToolPolicy | None = None
    tool_overrides: dict[str, str] | None = None
    review_rules: list[str] | None = None
    skills: list[str] | None = None
    routine_autonomy: RoutineAutonomy | None = None
    budget_usd_cap: float | None = Field(default=None, ge=0.0)
    tint_index: int | None = None
    clear_tint_index: bool = False
    change_note: str = ""


class RollbackAgentRequest(BaseModel):
    """Request body for ``POST /api/agents/{agent_id}/rollback``."""

    version: int = Field(ge=1)


class CreateSessionRequest(BaseModel):
    """Request body for ``POST /api/agents/{agent_id}/sessions``."""

    title: str | None = None


class SendMessageRequest(BaseModel):
    """Request body for ``POST /api/agents/sessions/{session_id}/messages``."""

    text: str = ""
    attachments: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _require_text_or_attachments(self) -> Self:
        if not self.text.strip() and not self.attachments:
            raise ValueError("Either text or attachments must be provided.")
        return self


class SessionControlRequest(BaseModel):
    """Request body for ``POST /api/agents/sessions/{session_id}/control``."""

    action: ControlAction
    text: str | None = None


class ResolveApprovalRequest(BaseModel):
    """Request body for ``POST /api/agents/sessions/{session_id}/approvals/{approval_id}``."""

    decision: ApprovalDecision
    save_rule: str | None = None


__all__ = [
    "APPROVAL_GUARD_MS",
    "AgentApproval",
    "AgentDetail",
    "AgentEvent",
    "AgentNotFoundError",
    "AgentSession",
    "AgentStatus",
    "AgentStudioError",
    "AgentSummary",
    "AgentVersionRecord",
    "ApprovalDecision",
    "ApprovalNotFoundError",
    "ApprovalRiskTier",
    "ApprovalStatus",
    "ArtifactBucket",
    "ArtifactEntry",
    "ControlAction",
    "CostMetering",
    "CreateAgentRequest",
    "CreateSessionRequest",
    "CreateTeamRequest",
    "DailyMetricPoint",
    "EnvironmentConfig",
    "EnvironmentProbe",
    "EnvironmentTier",
    "ErrorCode",
    "EventKind",
    "InvalidStateError",
    "NetworkPolicy",
    "OverviewMetrics",
    "ResolveApprovalRequest",
    "RetryStatus",
    "RollbackAgentRequest",
    "RoutineAutonomy",
    "RunnerCapabilities",
    "RunnerDescriptor",
    "RunnerKind",
    "SendMessageRequest",
    "SessionControlRequest",
    "SessionNotFoundError",
    "SessionState",
    "StarterTemplate",
    "TeamRole",
    "TeamSummary",
    "ToolPolicy",
    "UpdateAgentRequest",
    "VersionNotFoundError",
    "WorkspaceMode",
    "utc_now_iso",
    "utc_now_ms",
]

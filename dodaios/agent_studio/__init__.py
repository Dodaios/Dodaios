"""Clean-slate public facade for ``dodaios.agent_studio``.

Imports stay lightweight until :class:`AgentsService` is instantiated so the
desktop boot path pays zero cost.
"""

from __future__ import annotations

from dodaios.agent_studio.models import (
    AgentApproval,
    AgentDetail,
    AgentEvent,
    AgentNotFoundError,
    AgentSession,
    AgentStudioError,
    AgentSummary,
    AgentVersionRecord,
    ApprovalNotFoundError,
    ArtifactEntry,
    CreateAgentRequest,
    CreateSessionRequest,
    CreateTeamRequest,
    EnvironmentConfig,
    InvalidStateError,
    OverviewMetrics,
    ResolveApprovalRequest,
    RollbackAgentRequest,
    RunnerCapabilities,
    RunnerDescriptor,
    SendMessageRequest,
    SessionControlRequest,
    SessionNotFoundError,
    StarterTemplate,
    TeamSummary,
    UpdateAgentRequest,
    VersionNotFoundError,
)
from dodaios.agent_studio.service import AgentsService, get_service

__all__ = [
    "AgentApproval",
    "AgentDetail",
    "AgentEvent",
    "AgentNotFoundError",
    "AgentSession",
    "AgentStudioError",
    "AgentSummary",
    "AgentVersionRecord",
    "AgentsService",
    "ApprovalNotFoundError",
    "ArtifactEntry",
    "CreateAgentRequest",
    "CreateSessionRequest",
    "CreateTeamRequest",
    "EnvironmentConfig",
    "InvalidStateError",
    "OverviewMetrics",
    "ResolveApprovalRequest",
    "RollbackAgentRequest",
    "RunnerCapabilities",
    "RunnerDescriptor",
    "SendMessageRequest",
    "SessionControlRequest",
    "SessionNotFoundError",
    "StarterTemplate",
    "TeamSummary",
    "UpdateAgentRequest",
    "VersionNotFoundError",
    "get_service",
]

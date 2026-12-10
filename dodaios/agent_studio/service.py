"""Lazy top-level ``AgentsService`` facade and ``get_service(app_state)`` factory.

All heavy I/O (SQLite queries, workspace staging, environment probes) runs off
the asyncio event loop so FastAPI routes remain strictly non-blocking and app
startup pays zero boot-path cost.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import Any

from dodaios.agent_studio.environments import (
    EnvironmentProvider,
    LocalWorkspaceProvider,
    SessionWorkspace,
)
from dodaios.agent_studio.events import SessionEventBroker
from dodaios.agent_studio.models import (
    AgentApproval,
    AgentDetail,
    AgentEvent,
    AgentSession,
    AgentSummary,
    ApprovalDecision,
    ArtifactEntry,
    ControlAction,
    CreateAgentRequest,
    CreateTeamRequest,
    OverviewMetrics,
    RunnerDescriptor,
    StarterTemplate,
    TeamSummary,
    UpdateAgentRequest,
)
from dodaios.agent_studio.runner_bridge import RunnerBridge
from dodaios.agent_studio.store import AgentStudioStore
from dodaios.agent_studio.supervisor import (
    STARTER_TEMPLATES,
    SessionSupervisor,
    draft_agent_spec,
)
from dodaios.core.bus import EventBus


class AgentsService:
    """Clean-slate facade backing ``/api/agents/*`` REST and WebSocket routes."""

    def __init__(
        self,
        *,
        store: AgentStudioStore | None = None,
        db_path: Path | None = None,
        bus: EventBus | None = None,
        runner_bridge: RunnerBridge | None = None,
        environment_provider: EnvironmentProvider | None = None,
        max_retries: int = 2,
        retry_delay_s: float = 0.25,
    ) -> None:
        self._store = store or AgentStudioStore(db_path=db_path)
        self._environments: EnvironmentProvider = environment_provider or LocalWorkspaceProvider()
        self._runner_bridge = runner_bridge or RunnerBridge(store=self._store)
        self._broker = SessionEventBroker()
        self._bus = bus
        self._supervisor = SessionSupervisor(
            self._store,
            self._environments,
            self._runner_bridge,
            self._broker,
            bus=bus,
            max_retries=max_retries,
            retry_delay_s=retry_delay_s,
        )

    @property
    def store(self) -> AgentStudioStore:
        return self._store

    @property
    def supervisor(self) -> SessionSupervisor:
        return self._supervisor

    @property
    def runner_bridge(self) -> RunnerBridge:
        return self._runner_bridge

    @property
    def environments(self) -> EnvironmentProvider:
        return self._environments

    # ------------------------------------------------------------------ Sync helpers

    def list_templates(self) -> list[StarterTemplate]:
        """Return the four built-in starter templates (3 single agents + 1 team)."""
        return list(STARTER_TEMPLATES)

    def active_turn_count(self) -> int:
        """Synchronous non-blocking count of in-flight turns (for ``BackgroundWork``)."""
        return self._supervisor.active_turn_count()

    def subscribe_session(
        self, session_id: str
    ) -> tuple[asyncio.Queue[AgentEvent | None], Callable[[], None]]:
        """Subscribe a WebSocket consumer to live events for *session_id*."""
        return self._broker.subscribe(session_id)

    # ------------------------------------------------------------------ Overview & catalogs

    async def get_overview(self, days: int = 30) -> OverviewMetrics:
        await self._supervisor.ensure_recovered()
        probes = await self._environments.probe_environments()
        return await self._store.run(
            self._store.get_overview_metrics, days, environment_probes=probes
        )

    async def list_runners(self) -> list[RunnerDescriptor]:
        return await self._runner_bridge.list_runners()

    # ------------------------------------------------------------------ Agents & teams

    async def list_agents_and_teams(self) -> tuple[list[AgentSummary], list[TeamSummary]]:
        await self._supervisor.ensure_recovered()
        agents, teams = await asyncio.gather(
            self._store.run(self._store.list_agents),
            self._store.run(self._store.list_teams),
        )
        return agents, teams

    async def list_agents(self) -> list[AgentSummary]:
        await self._supervisor.ensure_recovered()
        return await self._store.run(self._store.list_agents)

    async def list_teams(self) -> list[TeamSummary]:
        await self._supervisor.ensure_recovered()
        return await self._store.run(self._store.list_teams)

    async def create_agent(self, request: CreateAgentRequest) -> tuple[AgentDetail, AgentSession]:
        await self._supervisor.ensure_recovered()
        spec = draft_agent_spec(request)
        agent = await self._store.run(self._store.create_agent, **spec)
        session = await self._supervisor.create_session(agent.id)
        refreshed = await self._store.run(self._store.get_agent, agent.id)
        return refreshed, session

    async def create_team(
        self, request: CreateTeamRequest
    ) -> tuple[TeamSummary, list[AgentDetail], AgentSession]:
        await self._supervisor.ensure_recovered()
        return await self._supervisor.create_team(request)

    async def get_agent(self, agent_id: str) -> AgentDetail:
        await self._supervisor.ensure_recovered()
        return await self._store.run(self._store.get_agent, agent_id)

    async def update_agent(self, agent_id: str, request: UpdateAgentRequest) -> AgentDetail:
        await self._supervisor.ensure_recovered()
        return await self._store.run(self._store.update_agent, agent_id, request)

    async def rollback_agent(self, agent_id: str, version: int) -> AgentDetail:
        await self._supervisor.ensure_recovered()
        return await self._store.run(self._store.rollback_agent, agent_id, version)

    async def delete_agent(self, agent_id: str) -> bool:
        await self._supervisor.ensure_recovered()
        sessions = await self._store.run(self._store.list_sessions, agent_id)
        for session in sessions:
            await self._supervisor.control_session(session.id, "stop")
            self._broker.close_session(session.id)
        return await self._store.run(self._store.delete_agent, agent_id)

    # ------------------------------------------------------------------ Sessions & messaging

    async def list_sessions(self, agent_id: str) -> list[AgentSession]:
        await self._supervisor.ensure_recovered()
        return await self._store.run(self._store.list_sessions, agent_id)

    async def create_session(self, agent_id: str, title: str | None = None) -> AgentSession:
        await self._supervisor.ensure_recovered()
        return await self._supervisor.create_session(agent_id, title=title)

    async def get_session(self, session_id: str) -> AgentSession:
        await self._supervisor.ensure_recovered()
        return await self._store.run(self._store.get_session, session_id)

    async def list_events(self, session_id: str, *, after_seq: int = 0) -> list[AgentEvent]:
        await self._supervisor.ensure_recovered()
        return await self._store.run(self._store.list_events, session_id, after_seq=after_seq)

    async def get_session_bundle(self, session_id: str, *, after_seq: int = 0) -> dict[str, Any]:
        await self._supervisor.ensure_recovered()
        session = await self._store.run(self._store.get_session, session_id)
        events = await self._store.run(self._store.list_events, session_id, after_seq=after_seq)
        approvals = await self._store.run(self._store.list_pending_approvals, session_id)
        buckets = await self.list_artifacts(session_id)
        return {
            "session": session,
            "events": events,
            "pending_approvals": approvals,
            "artifacts": [*buckets["uploads"], *buckets["outputs"]],
        }

    async def send_message(
        self, session_id: str, text: str, attachments: list[str] | None = None
    ) -> tuple[AgentEvent, AgentSession]:
        return await self._supervisor.start_turn(session_id, text, attachments=attachments)

    async def stage_attachment(self, session_id: str, filename: str, data: bytes) -> ArtifactEntry:
        await self._supervisor.ensure_recovered()
        workspace = await self._workspace_for_session(session_id)
        entry = await asyncio.to_thread(self._environments.stage_upload, workspace, filename, data)
        await self._supervisor.append_and_broadcast(
            session_id,
            "artifact_created",
            {
                "bucket": entry.bucket,
                "name": entry.name,
                "rel_path": entry.rel_path,
                "size": entry.size,
                "sha256": entry.sha256,
            },
        )
        return entry

    async def list_artifacts(self, session_id: str) -> dict[str, list[ArtifactEntry]]:
        workspace = await self._workspace_for_session(session_id)
        return await asyncio.to_thread(self._environments.list_artifacts, workspace)

    async def control_session(
        self, session_id: str, action: ControlAction, text: str | None = None
    ) -> AgentSession:
        await self._supervisor.ensure_recovered()
        return await self._supervisor.control_session(session_id, action, text=text)

    async def resolve_approval(
        self,
        session_id: str,
        approval_id: str,
        decision: ApprovalDecision,
        save_rule: str | None = None,
    ) -> tuple[AgentApproval, AgentSession]:
        await self._supervisor.ensure_recovered()
        return await self._supervisor.resolve_approval(
            session_id, approval_id, decision, save_rule=save_rule
        )

    # ------------------------------------------------------------------ Lifecycle & scheduler gate

    async def drain(self, timeout_s: float = 30.0) -> None:
        await self._supervisor.drain(timeout_s=timeout_s)

    async def close(self) -> None:
        await self.drain(timeout_s=5.0)
        self._broker.close_all()
        self._supervisor.close()
        self._runner_bridge.close()
        await self._store.run(self._store.close)

    async def owner_retired_gate(self, tags: tuple[str, ...]) -> bool:
        """Composable ``TaskScheduler`` owner gate: returns True if ``agent:<id>`` is archived."""
        for tag in tags:
            if tag.startswith("agent:"):
                agent_id = tag[len("agent:") :].strip()
                if agent_id:
                    retired = await self._store.run(self._store.is_agent_retired, agent_id)
                    if retired:
                        return True
        return False

    async def _workspace_for_session(self, session_id: str) -> SessionWorkspace:
        session = await self._store.run(self._store.get_session, session_id)
        agent = await self._store.run(self._store.get_agent, session.agent_id)
        if session.workspace_root:
            from_root = getattr(self._environments, "workspace_from_root", None)
            if callable(from_root):
                return await asyncio.to_thread(from_root, session.workspace_root, agent.environment)
        return await asyncio.to_thread(
            self._environments.prepare_session_workspace, agent.id, session.id, agent.environment
        )


def get_service(
    app_state: Any | None = None,
    *,
    db_path: Path | None = None,
    bus: EventBus | None = None,
    runner_bridge: RunnerBridge | None = None,
    environment_provider: EnvironmentProvider | None = None,
) -> AgentsService:
    """Lazy factory that caches the service on ``app_state.agents_service`` when supplied."""
    if app_state is not None:
        existing = getattr(app_state, "agents_service", None)
        if isinstance(existing, AgentsService):
            return existing
        resolved_bus = bus if bus is not None else getattr(app_state, "bus", None)
        service = AgentsService(
            db_path=db_path,
            bus=resolved_bus,
            runner_bridge=runner_bridge,
            environment_provider=environment_provider,
        )
        app_state.agents_service = service
        scheduler = getattr(app_state, "task_scheduler", None)
        add_gate = getattr(scheduler, "add_owner_gate", None)
        if callable(add_gate):
            add_gate(service.owner_retired_gate)
        return service
    return AgentsService(
        db_path=db_path,
        bus=bus,
        runner_bridge=runner_bridge,
        environment_provider=environment_provider,
    )


__all__ = ["AgentsService", "get_service"]

"""Stateless session supervisor: templates, safety gate, state machine, steering, and recovery."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Literal

from dodaios.agent_studio.environments import EnvironmentProvider, SessionWorkspace
from dodaios.agent_studio.events import (
    SessionEventBroker,
    emit_approval_needed,
    emit_attention_changed,
)
from dodaios.agent_studio.models import (
    APPROVAL_GUARD_MS,
    AgentApproval,
    AgentDetail,
    AgentEvent,
    AgentSession,
    AgentStatus,
    ApprovalDecision,
    ApprovalRiskTier,
    ControlAction,
    CreateAgentRequest,
    CreateTeamRequest,
    EnvironmentConfig,
    ErrorCode,
    InvalidStateError,
    RetryStatus,
    SessionState,
    StarterTemplate,
    TeamSummary,
)
from dodaios.agent_studio.runner_bridge import RunnerBridge, RunnerStreamEvent, TurnRequest
from dodaios.agent_studio.store import AgentStudioStore
from dodaios.control.cancel import CancelToken
from dodaios.core.bus import EventBus
from dodaios.core.events import KillRequested
from dodaios.safety.action_policy import Severity, shell_risk, tool_call_risk

log = logging.getLogger(__name__)

_READ_ONLY_TOOLS = frozenset(
    {"read_file", "list_dir", "glob", "grep", "search", "web_search", "inspect", "ls", "read"}
)

STARTER_TEMPLATES: tuple[StarterTemplate, ...] = (
    StarterTemplate(
        id="research-analyst",
        name="Research Analyst",
        description="Gathers sources, synthesizes findings, and writes concise structured briefs.",
        is_team=False,
        team_role="standalone",
        default_runner_id="brain:default",
        default_tool_policy="ask",
        default_environment=EnvironmentConfig(
            tier="local_workspace", workspace_mode="isolated_dir"
        ),
        instructions=(
            "You are a disciplined research analyst. Verify facts, separate evidence from "
            "assumptions, cite sources clearly, and write concise executive summaries."
        ),
        skills=[],
        suggested_prompt="Compare our top three options and write a clear recommendation.",
    ),
    StarterTemplate(
        id="repo-maintainer",
        name="Repository Maintainer",
        description=(
            "Audits code health, diagnoses failing tests, and drafts clean patches in a worktree."
        ),
        is_team=False,
        team_role="standalone",
        default_runner_id="brain:default",
        default_tool_policy="ask",
        default_environment=EnvironmentConfig(
            tier="local_workspace", workspace_mode="isolated_dir"
        ),
        instructions=(
            "You are a careful repository maintainer. Read code before changing it, keep diffs "
            "minimal and well-tested, and explain every change clearly."
        ),
        skills=[],
        suggested_prompt="Audit open test failures and propose a minimal verified fix.",
    ),
    StarterTemplate(
        id="ops-monitor",
        name="Operations Monitor",
        description=(
            "Tracks service health, triages anomalies, and asks before any mutating action."
        ),
        is_team=False,
        team_role="standalone",
        default_runner_id="brain:default",
        default_tool_policy="always_ask",
        default_environment=EnvironmentConfig(
            tier="local_workspace", workspace_mode="isolated_dir"
        ),
        instructions=(
            "You are a calm operations monitor. Collect diagnostics first, summarize impact and "
            "root cause concisely, and always ask for approval before altering system state."
        ),
        skills=[],
        suggested_prompt="Check workspace health and highlight anything requiring attention.",
    ),
    StarterTemplate(
        id="starter-team-3",
        name="Starter Operations Team",
        description="Hub-and-spoke Coordinator with dedicated Research and Execution specialists.",
        is_team=True,
        team_role="coordinator",
        default_runner_id="brain:default",
        default_tool_policy="ask",
        default_environment=EnvironmentConfig(
            tier="local_workspace", workspace_mode="isolated_dir"
        ),
        instructions=(
            "You are the Chief-of-Staff Coordinator for this team. Break down goals clearly, "
            "assign focused tasks to specialists, keep work within budget, and deliver one "
            "unified answer."
        ),
        skills=[],
        suggested_prompt="Coordinate research and an implementation checklist for this goal.",
    ),
)

_TEMPLATES_BY_ID = {tpl.id: tpl for tpl in STARTER_TEMPLATES}


def get_template(template_id: str | None) -> StarterTemplate | None:
    return _TEMPLATES_BY_ID.get((template_id or "").strip())


def _derive_name_from_prompt(prompt: str, fallback: str) -> str:
    words = [w for w in re.findall(r"[A-Za-z0-9]+", prompt) if len(w) > 1][:4]
    if not words:
        return fallback
    return " ".join(w.capitalize() for w in words)[:48]


def _draft_instructions(
    name: str, prompt: str, tpl: StarterTemplate | None, explicit: str | None
) -> str:
    if explicit is not None and explicit.strip():
        return explicit.strip()
    if tpl is not None:
        return f"{tpl.instructions}\n\nPrimary objective:\n{prompt}" if prompt else tpl.instructions
    if prompt:
        return (
            f"You are {name}. Follow the user's goal carefully, ask before risky or irreversible "
            f"actions, and report progress transparently.\n\nGoal:\n{prompt}"
        )
    return f"You are {name}, a reliable Dodaios agent. Stay accurate, concise, and transparent."


def _template_defaults(
    tpl: StarterTemplate | None, prompt: str
) -> tuple[str, str, str, EnvironmentConfig, Any, list[str]]:
    if tpl is not None:
        return (
            tpl.name,
            prompt[:160] if prompt else tpl.description,
            tpl.default_runner_id,
            tpl.default_environment,
            tpl.default_tool_policy,
            list(tpl.skills),
        )
    return (
        _derive_name_from_prompt(prompt, "Custom Agent"),
        prompt[:160] if prompt else "General-purpose Dodaios agent.",
        "brain:default",
        EnvironmentConfig(),
        "ask",
        [],
    )


def draft_agent_spec(request: CreateAgentRequest) -> dict[str, Any]:
    """Translate a plain-language prompt and/or starter template into a concrete agent spec."""
    tpl = get_template(request.template_id)
    prompt = (request.prompt or "").strip()
    fb_name, fb_desc, fb_runner, fb_env, fb_policy, fb_skills = _template_defaults(tpl, prompt)
    name = (request.name or "").strip() or fb_name
    description = (request.description or "").strip() or fb_desc
    return {
        "name": name,
        "description": description,
        "instructions": _draft_instructions(name, prompt, tpl, request.instructions),
        "runner_id": (request.runner_id or "").strip() or fb_runner,
        "model_override": request.model_override,
        "environment": request.environment or fb_env,
        "tool_policy": request.tool_policy or fb_policy,
        "tool_overrides": dict(request.tool_overrides or {}),
        "review_rules": list(request.review_rules or []),
        "skills": list(request.skills) if request.skills is not None else fb_skills,
        "routine_autonomy": request.routine_autonomy or "approval_required",
        "budget_usd_cap": 2.0 if request.budget_usd_cap is None else float(request.budget_usd_cap),
        "tint_index": request.tint_index,
    }


def draft_team_specs(request: CreateTeamRequest) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Build a Hub-and-Spoke team spec: 1 Coordinator + 2 Specialists."""
    tpl = (
        get_template(request.template_id or "starter-team-3") or _TEMPLATES_BY_ID["starter-team-3"]
    )
    prompt = (request.prompt or "").strip()
    team_name = (request.name or "").strip() or (
        _derive_name_from_prompt(prompt, tpl.name) if prompt else tpl.name
    )
    team_desc = (request.description or "").strip() or (prompt[:180] if prompt else tpl.description)
    runner_id = (request.runner_id or "").strip() or tpl.default_runner_id
    budget = 2.0 if request.budget_usd_cap is None else float(request.budget_usd_cap)
    goal_tail = f"\n\nTeam mission:\n{prompt}" if prompt else ""
    members = [
        {
            "name": f"{team_name} Coordinator",
            "description": (
                "Hub coordinator planning milestones and synthesizing specialist outputs."
            ),
            "team_role": "coordinator",
            "instructions": tpl.instructions + goal_tail,
            "runner_id": runner_id,
            "tool_policy": "ask",
            "budget_usd_cap": budget,
        },
        {
            "name": "Research Specialist",
            "description": "Investigates sources, compares options, and surfaces verified facts.",
            "team_role": "specialist",
            "instructions": (
                "You are the Research Specialist reporting to the team Coordinator. "
                "Investigate thoroughly, verify sources, and deliver concise structured findings."
                + goal_tail
            ),
            "runner_id": runner_id,
            "tool_policy": "ask",
            "budget_usd_cap": budget,
        },
        {
            "name": "Execution Specialist",
            "description": "Drafts deliverables, edits workspace files, and validates outputs.",
            "team_role": "specialist",
            "instructions": (
                "You are the Execution Specialist reporting to the team Coordinator. "
                "Produce clean verified artifacts inside the workspace and ask before "
                "risky actions." + goal_tail
            ),
            "runner_id": runner_id,
            "tool_policy": "ask",
            "budget_usd_cap": budget,
        },
    ]
    return {"name": team_name, "description": team_desc, "budget_usd_cap": budget}, members


@dataclass(frozen=True, slots=True)
class ToolGateDecision:
    """Result of evaluating a tool call against ``action_policy`` and agent rules."""

    action: Literal["allow", "ask", "block"]
    risk_tier: ApprovalRiskTier
    reason: str


def _matches_review_rule(rules: list[str], tool_name: str, arguments: dict[str, Any]) -> str | None:
    if not rules:
        return None
    haystack = f"{tool_name} {json.dumps(arguments, default=str)}".lower()
    for rule in rules:
        tokens = [
            tok
            for tok in re.findall(r"[a-z0-9_./:-]{3,}", rule.lower())
            if tok not in {"ask", "always", "before", "when", "any", "the", "for", "with"}
        ]
        if tokens and any(tok in haystack for tok in tokens):
            return rule
    return None


def _policy_floor_decision(
    tool_name: str, args: dict[str, Any]
) -> tuple[Any, ToolGateDecision | None]:
    finding = tool_call_risk(tool_name, args)
    if finding is None:
        cmd = str(args.get("command") or args.get("cmd") or "")
        if cmd:
            finding = shell_risk(cmd)
    if finding is not None and finding.severity is Severity.BLOCK:
        return finding, ToolGateDecision("block", "confirm", finding.reason)
    if finding is not None and finding.severity is Severity.CONFIRM:
        return finding, ToolGateDecision("ask", "confirm", finding.reason)
    return finding, None


def _policy_mode_decision(agent: AgentDetail, tool_name: str, finding: Any) -> ToolGateDecision:
    if agent.tool_policy == "always_ask":
        return ToolGateDecision("ask", "ask", "Agent tool policy is set to always_ask.")
    if (
        finding is not None
        and finding.severity is Severity.ASK
        and agent.tool_policy != "bypass_safe"
    ):
        return ToolGateDecision("ask", "ask", finding.reason)
    if agent.tool_policy == "bypass_safe":
        return ToolGateDecision(
            "allow", "ask", "Permitted under bypass_safe for non-confirm action."
        )
    if tool_name.lower() in _READ_ONLY_TOOLS:
        return ToolGateDecision("allow", "ask", "Read-only tool permitted.")
    return ToolGateDecision(
        "ask", "ask", f"Tool {tool_name!r} requires approval under {agent.tool_policy}."
    )


def evaluate_tool_gate(
    agent: AgentDetail,
    tool_name: str,
    arguments: dict[str, Any] | None = None,
    *,
    has_always_allow: bool = False,
) -> ToolGateDecision:
    """Layer per-agent policies and review rules on top of ``dodaios.safety.action_policy``.

    Hard safety invariants:
    - ``Severity.BLOCK`` is ALWAYS refused.
    - ``Severity.CONFIRM`` ALWAYS asks, even in ``bypass_safe`` or with ``always_allow``.
    """
    args = dict(arguments or {})
    finding, floor = _policy_floor_decision(tool_name, args)
    if floor is not None:
        return floor

    override = (agent.tool_overrides.get(tool_name) or "").strip().lower()
    if override in ("deny", "block"):
        return ToolGateDecision(
            "block", "ask", f"Tool {tool_name!r} is disabled by agent override."
        )
    if override == "always_ask":
        return ToolGateDecision("ask", "ask", f"Tool {tool_name!r} requires approval by override.")

    matched_rule = _matches_review_rule(agent.review_rules, tool_name, args)
    if matched_rule:
        return ToolGateDecision("ask", "ask", f"Matched review rule: {matched_rule}")
    if override == "always_allow" or has_always_allow:
        return ToolGateDecision("allow", "ask", "Permitted by standing always-allow rule.")
    return _policy_mode_decision(agent, tool_name, finding)


_ERROR_RULES: tuple[tuple[ErrorCode, bool, tuple[str, ...]], ...] = (
    ("rate_limit", True, ("rate limit", "429", "too many requests")),
    ("network", True, ("connection", "network", "dns", "reset by peer")),
    ("timeout", True, ("timeout", "timed out")),
    ("sandbox_unavailable", False, ("sandbox", "docker", "container")),
    ("budget_exceeded", False, ("budget",)),
    ("permission_denied", False, ("permission", "denied", "blocked")),
    ("provider_error", False, ("provider", "api key", "credential")),
)


def classify_error(exc: BaseException) -> tuple[ErrorCode, bool]:
    """Classify a turn failure into ``(ErrorCode, retryable)``."""
    if isinstance(exc, TimeoutError):
        return "timeout", True
    if isinstance(exc, PermissionError):
        return "permission_denied", False
    msg = str(exc).lower()
    for code, retryable, markers in _ERROR_RULES:
        if any(marker in msg for marker in markers):
            return code, retryable
    return "internal", False


def _session_state_payload(session: AgentSession, state: SessionState) -> dict[str, Any]:
    return {
        "state": state,
        "step_count": session.step_count,
        "total_tokens": session.total_tokens,
        "total_cost_usd": session.total_cost_usd,
    }


@dataclass
class _ActiveTurn:
    task: asyncio.Task[None] | None
    cancel_token: CancelToken
    cancel_event: asyncio.Event
    unpaused_event: asyncio.Event
    steer_queue: deque[str] = field(default_factory=deque)
    approval_waiters: dict[str, asyncio.Future[ApprovalDecision]] = field(default_factory=dict)


class SessionSupervisor:
    """Coordinates live turns, approvals, controls, retries, and crash recovery."""

    def __init__(
        self,
        store: AgentStudioStore,
        environments: EnvironmentProvider,
        runner_bridge: RunnerBridge,
        broker: SessionEventBroker,
        *,
        bus: EventBus | None = None,
        max_retries: int = 2,
        retry_delay_s: float = 0.25,
    ) -> None:
        self._store = store
        self._environments = environments
        self._runner_bridge = runner_bridge
        self._broker = broker
        self._bus = bus
        self._max_retries = max(0, int(max_retries))
        self._retry_delay_s = max(0.0, float(retry_delay_s))
        self._active: dict[str, _ActiveTurn] = {}
        self._recovered = False
        self._kill_bound = False
        if bus is not None:
            bus.subscribe(KillRequested, self._on_kill_requested)
            self._kill_bound = True

    def active_turn_count(self) -> int:
        """Synchronous, non-blocking count of turns currently in flight."""
        return sum(
            1 for item in self._active.values() if item.task is not None and not item.task.done()
        )

    async def ensure_recovered(self) -> int:
        if self._recovered:
            return 0
        self._recovered = True
        count = await self._store.run(self._store.recover_orphaned_sessions)
        if count:
            log.info("agent_studio: recovered %d orphaned running session(s) on startup", count)
            await self._publish_attention()
        return count

    async def create_team(
        self, request: CreateTeamRequest
    ) -> tuple[TeamSummary, list[AgentDetail], AgentSession]:
        team_meta, member_specs = draft_team_specs(request)
        team = await self._store.run(
            self._store.create_team,
            name=team_meta["name"],
            description=team_meta["description"],
            hub_agent_id="",
            budget_usd_cap=team_meta["budget_usd_cap"],
        )
        agents: list[AgentDetail] = []
        hub_agent: AgentDetail | None = None
        for spec in member_specs:
            agent = await self._store.run(
                self._store.create_agent,
                name=spec["name"],
                description=spec["description"],
                instructions=spec["instructions"],
                runner_id=spec["runner_id"],
                tool_policy=spec["tool_policy"],
                budget_usd_cap=spec["budget_usd_cap"],
                team_id=team.id,
                team_role=spec["team_role"],
            )
            agents.append(agent)
            if spec["team_role"] == "coordinator":
                hub_agent = agent
        assert hub_agent is not None
        team = await self._store.run(self._store.set_team_hub, team.id, hub_agent.id)
        hub_session = await self.create_session(hub_agent.id, title=f"{team.name} Hub")
        return team, agents, hub_session

    async def create_session(self, agent_id: str, *, title: str | None = None) -> AgentSession:
        agent = await self._store.run(self._store.get_agent, agent_id)
        sid = f"ses_{uuid.uuid4().hex[:12]}"
        workspace = await asyncio.to_thread(
            self._environments.prepare_session_workspace, agent.id, sid, agent.environment
        )
        return await self._store.run(
            self._store.create_session,
            agent.id,
            title=title,
            workspace_root=str(workspace.root),
            session_id=sid,
        )

    async def append_and_broadcast(
        self, session_id: str, kind: Any, payload: dict[str, Any]
    ) -> AgentEvent:
        event = await self._store.run(self._store.append_event, session_id, kind, payload)
        self._broker.publish(event)
        return event

    async def start_turn(
        self, session_id: str, text: str, attachments: list[str] | None = None
    ) -> tuple[AgentEvent, AgentSession]:
        await self.ensure_recovered()
        session = await self._store.run(self._store.get_session, session_id)
        agent = await self._store.run(self._store.get_agent, session.agent_id)
        existing = self._active.get(session_id)
        if existing is not None and existing.task is not None and not existing.task.done():
            raise InvalidStateError(
                "Session already has an active turn; use control action 'steer' or 'stop'."
            )

        attachment_meta = await self._resolve_attachments(session, agent, attachments or [])
        user_event = await self.append_and_broadcast(
            session_id, "user_message", {"text": text, "attachments": attachment_meta}
        )
        if agent.budget_usd_cap > 0 and session.total_cost_usd >= agent.budget_usd_cap:
            return await self._fail_budget_exceeded(session, agent, user_event)

        updated = await self._store.run(
            self._store.update_session,
            session_id,
            state="running",
            clear_retry_status=True,
            clear_last_error=True,
        )
        await self._store.run(
            self._store.set_agent_status, agent.id, "running", active_session_id=session_id
        )
        await self.append_and_broadcast(
            session_id,
            "session_state",
            _session_state_payload(updated, "running"),
        )
        unpaused = asyncio.Event()
        unpaused.set()
        active = _ActiveTurn(
            task=None,
            cancel_token=CancelToken(),
            cancel_event=asyncio.Event(),
            unpaused_event=unpaused,
        )
        self._active[session_id] = active
        active.task = asyncio.create_task(
            self._run_turn_loop(session_id, agent, text, tuple(attachment_meta), active),
            name=f"agent-turn-{session_id}",
        )
        await self._publish_attention()
        return user_event, updated

    async def _fail_budget_exceeded(
        self, session: AgentSession, agent: AgentDetail, user_event: AgentEvent
    ) -> tuple[AgentEvent, AgentSession]:
        msg = f"Budget cap (${agent.budget_usd_cap:.2f}) reached for this session."
        run_id = await self._store.run(self._store.record_run_start, session.id, agent.id)
        await self._store.run(
            self._store.record_run_finish,
            run_id,
            status="error",
            retry_status="terminal",
            error_code="budget_exceeded",
        )
        updated = await self._store.run(
            self._store.update_session,
            session.id,
            state="idle",
            retry_status="terminal",
            last_error=msg,
        )
        await self._store.run(
            self._store.set_agent_status, agent.id, "error", unread_attention=True
        )
        await self.append_and_broadcast(
            session.id,
            "session_error",
            {
                "code": "budget_exceeded",
                "retry_status": "terminal",
                "message": msg,
                "recoverable": False,
            },
        )
        await self._publish_attention()
        return user_event, updated

    async def _run_turn_loop(
        self,
        session_id: str,
        agent: AgentDetail,
        user_text: str,
        attachments: tuple[dict[str, Any], ...],
        active: _ActiveTurn,
    ) -> None:
        started = time.monotonic()
        run_id = await self._store.run(self._store.record_run_start, session_id, agent.id)
        turn_id = f"trn_{uuid.uuid4().hex[:10]}"
        try:
            session = await self._store.run(self._store.get_session, session_id)
            workspace = self._resolve_session_workspace(session, agent)
            result = await self._execute_with_retries(
                session, agent, workspace, turn_id, user_text, attachments, active
            )
            if active.cancel_token.is_cancelled():
                await self._store.run(
                    self._store.record_run_finish,
                    run_id,
                    status="cancelled",
                    duration_seconds=time.monotonic() - started,
                )
                return
            duration_s = max(0.0, time.monotonic() - started)
            updated = await self._store.run(
                self._store.update_session,
                session_id,
                state="idle",
                step_delta=result.step_count,
                tokens_delta=result.tokens,
                cost_delta=result.cost_usd,
                active_seconds_delta=int(round(duration_s)),
                clear_retry_status=True,
                clear_last_error=True,
                vendor_session=result.vendor_session,
            )
            await self._store.run(
                self._store.record_run_finish,
                run_id,
                status="completed",
                tokens=result.tokens,
                cost_usd=result.cost_usd,
                duration_seconds=duration_s,
            )
            await self.append_and_broadcast(
                session_id,
                "assistant_message",
                {
                    "turn_id": turn_id,
                    "text": result.text,
                    "tokens": result.tokens,
                    "cost_usd": result.cost_usd,
                    "step_count": result.step_count,
                },
            )
            await self._store.run(self._store.set_agent_status, agent.id, "idle")
            await self.append_and_broadcast(
                session_id,
                "session_state",
                _session_state_payload(updated, "idle"),
            )
        except asyncio.CancelledError:
            await self._store.run(
                self._store.record_run_finish,
                run_id,
                status="cancelled",
                duration_seconds=time.monotonic() - started,
            )
            raise
        except Exception as exc:  # noqa: BLE001  # broad-except: turn boundary records terminal error cleanly
            code, retryable = classify_error(exc)
            retry_status: RetryStatus = "exhausted" if retryable else "terminal"
            duration_s = max(0.0, time.monotonic() - started)
            log.warning(
                "agent_studio: turn %s failed (%s/%s): %s", turn_id, code, retry_status, exc
            )
            await self._store.run(
                self._store.record_run_finish,
                run_id,
                status="error",
                retry_status=retry_status,
                error_code=code,
                duration_seconds=duration_s,
            )
            updated = await self._store.run(
                self._store.update_session,
                session_id,
                state="idle",
                active_seconds_delta=int(round(duration_s)),
                retry_status=retry_status,
                last_error=str(exc)[:400],
            )
            await self._store.run(
                self._store.set_agent_status, agent.id, "error", unread_attention=True
            )
            await self.append_and_broadcast(
                session_id,
                "session_error",
                {
                    "code": code,
                    "retry_status": retry_status,
                    "message": str(exc)[:400],
                    "recoverable": retryable,
                },
            )
            await self.append_and_broadcast(
                session_id,
                "session_state",
                _session_state_payload(updated, "idle"),
            )
        finally:
            self._active.pop(session_id, None)
            await self._publish_attention()

    async def _execute_with_retries(
        self,
        session: AgentSession,
        agent: AgentDetail,
        workspace: SessionWorkspace,
        turn_id: str,
        user_text: str,
        attachments: tuple[dict[str, Any], ...],
        active: _ActiveTurn,
    ) -> Any:
        attempt = 0
        while True:
            if not active.unpaused_event.is_set() and not active.cancel_event.is_set():
                await active.unpaused_event.wait()
            history = tuple(await self._store.run(self._store.list_events, session.id))
            vendor = await self._store.run(self._store.get_vendor_session, session.id)

            async def on_stream(ev: RunnerStreamEvent) -> None:
                await self.append_and_broadcast(session.id, ev.kind, ev.payload)

            async def on_tool_approval(
                call_id: str, tool_name: str, arguments: dict[str, Any], summary: str
            ) -> ApprovalDecision:
                return await self.evaluate_and_gate_tool(
                    session.id, call_id, tool_name, arguments, summary=summary
                )

            def drain_steers() -> list[str]:
                items = list(active.steer_queue)
                active.steer_queue.clear()
                return items

            req = TurnRequest(
                agent=agent,
                session=session,
                turn_id=turn_id,
                user_text=user_text,
                history=history,
                workspace=workspace,
                cancel_event=active.cancel_event,
                attachments=attachments,
                vendor_session=vendor,
                drain_steers=drain_steers,
                request_tool_approval=on_tool_approval,
            )
            try:
                return await self._runner_bridge.run_turn(req, on_stream)
            except Exception as exc:  # noqa: BLE001  # broad-except: retry policy classifies all runner errors
                code, retryable = classify_error(exc)
                if not retryable or attempt >= self._max_retries or active.cancel_event.is_set():
                    raise
                attempt += 1
                await self._store.run(
                    self._store.update_session,
                    session.id,
                    retry_status="retrying",
                    last_error=str(exc)[:400],
                )
                await self.append_and_broadcast(
                    session.id,
                    "session_error",
                    {
                        "code": code,
                        "retry_status": "retrying",
                        "message": str(exc)[:400],
                        "recoverable": True,
                    },
                )
                await asyncio.sleep(self._retry_delay_s * attempt)

    async def evaluate_and_gate_tool(
        self,
        session_id: str,
        call_id: str,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        *,
        summary: str = "",
        target: str = "",
    ) -> ApprovalDecision:
        """Evaluate ``action_policy`` + agent rules; persist and wait when approval is required."""
        session = await self._store.run(self._store.get_session, session_id)
        agent = await self._store.run(self._store.get_agent, session.agent_id)
        args = dict(arguments or {})
        has_rule = await self._store.run(
            self._store.has_always_allow_rule, agent.id, session_id, tool_name
        )
        decision = evaluate_tool_gate(agent, tool_name, args, has_always_allow=has_rule)
        if decision.action == "allow":
            return "allow_once"
        if decision.action == "block":
            await self.append_and_broadcast(
                session_id,
                "system_notice",
                {"code": "action_blocked", "tool_name": tool_name, "message": decision.reason},
            )
            return "deny"

        approval = await self._store.run(
            self._store.create_approval,
            session_id=session_id,
            agent_id=agent.id,
            call_id=call_id,
            tool_name=tool_name,
            summary=summary or decision.reason,
            target=target or str(args.get("path") or args.get("url") or args.get("command") or ""),
            arguments=args,
            risk_tier=decision.risk_tier,
        )
        # Register the waiter BEFORE broadcasting or publishing so a fast caller
        # resolving the approval immediately cannot race past registration.
        active = self._active.get(session_id)
        waiter: asyncio.Future[ApprovalDecision] | None = None
        if active is not None:
            waiter = asyncio.get_running_loop().create_future()
            active.approval_waiters[approval.id] = waiter
        try:
            await self._notify_approval_requested(agent.id, session_id, approval, waiter)
            if waiter is None:
                return "deny"
            if waiter.done():
                return waiter.result()
            fresh = await self._store.run(self._store.get_approval, session_id, approval.id)
            if fresh.decision is not None:
                return fresh.decision
            return await waiter
        finally:
            if active is not None:
                active.approval_waiters.pop(approval.id, None)

    async def _notify_approval_requested(
        self,
        agent_id: str,
        session_id: str,
        approval: AgentApproval,
        waiter: asyncio.Future[ApprovalDecision] | None,
    ) -> None:
        if waiter is None or not waiter.done():
            await self._store.run(self._store.update_session, session_id, state="waiting_approval")
            await self._store.run(
                self._store.set_agent_status, agent_id, "waiting_approval", unread_attention=True
            )
        await self.append_and_broadcast(
            session_id,
            "approval_requested",
            {
                "approval_id": approval.id,
                "tool_name": approval.tool_name,
                "summary": approval.summary,
                "target": approval.target,
                "arguments": approval.arguments,
                "risk_tier": approval.risk_tier,
                "created_at_ms": approval.created_at_ms,
                "guard_ms": APPROVAL_GUARD_MS,
            },
        )
        await emit_approval_needed(
            self._bus,
            agent_id=agent_id,
            session_id=session_id,
            approval_id=approval.id,
            tool_name=approval.tool_name,
            summary=approval.summary,
        )
        await self._publish_attention()

    async def resolve_approval(
        self,
        session_id: str,
        approval_id: str,
        decision: ApprovalDecision,
        *,
        save_rule: str | None = None,
    ) -> tuple[AgentApproval, AgentSession]:
        current = await self._store.run(self._store.get_approval, session_id, approval_id)
        if current.status != "pending":
            raise InvalidStateError(
                f"Approval {approval_id!r} is already resolved ({current.status})."
            )
        effective_decision: ApprovalDecision = (
            "allow_once"
            if decision == "always_allow" and current.risk_tier == "confirm"
            else decision
        )
        approval = await self._store.run(
            self._store.resolve_approval,
            session_id,
            approval_id,
            effective_decision,
            rule_saved=save_rule,
        )
        await self.append_and_broadcast(
            session_id,
            "approval_resolved",
            {"approval_id": approval.id, "decision": effective_decision, "rule_saved": save_rule},
        )
        active = self._active.get(session_id)
        waiter = active.approval_waiters.get(approval_id) if active is not None else None
        if waiter is not None and not waiter.done():
            waiter.set_result(effective_decision)
        remaining = await self._store.run(self._store.list_pending_approvals, session_id)
        is_running = active is not None and active.task is not None and not active.task.done()
        next_state: SessionState = (
            "waiting_approval" if remaining else ("running" if is_running else "idle")
        )
        next_agent_status: AgentStatus = (
            "waiting_approval" if remaining else ("running" if is_running else "idle")
        )
        session = await self._store.run(self._store.update_session, session_id, state=next_state)
        await self._store.run(
            self._store.set_agent_status,
            session.agent_id,
            next_agent_status,
            unread_attention=bool(remaining),
        )
        await self.append_and_broadcast(
            session_id,
            "session_state",
            _session_state_payload(session, next_state),
        )
        await self._publish_attention()
        return approval, session

    async def control_session(
        self, session_id: str, action: ControlAction, text: str | None = None
    ) -> AgentSession:
        session = await self._store.run(self._store.get_session, session_id)
        active = self._active.get(session_id)
        if action == "steer":
            clean = (text or "").strip()
            if not clean:
                raise InvalidStateError("Steer action requires non-empty text.")
            applied = active is not None and active.task is not None and not active.task.done()
            if applied and active is not None:
                active.steer_queue.append(clean)
            await self.append_and_broadcast(
                session_id, "steer_queued", {"text": clean, "applied": applied}
            )
            return await self._store.run(self._store.get_session, session_id)
        if action == "pause":
            if active is not None:
                active.unpaused_event.clear()
            updated = await self._store.run(
                self._store.update_session, session_id, state="rescheduled"
            )
            await self._store.run(self._store.set_agent_status, session.agent_id, "rescheduled")
            await self.append_and_broadcast(
                session_id,
                "session_state",
                _session_state_payload(updated, "rescheduled"),
            )
            await self._publish_attention()
            return updated
        if action == "resume":
            if active is not None:
                active.unpaused_event.set()
            is_running = active is not None and active.task is not None and not active.task.done()
            next_state: SessionState = "running" if is_running else "idle"
            next_agent_status: AgentStatus = "running" if is_running else "idle"
            updated = await self._store.run(
                self._store.update_session, session_id, state=next_state
            )
            await self._store.run(self._store.set_agent_status, session.agent_id, next_agent_status)
            await self.append_and_broadcast(
                session_id,
                "session_state",
                _session_state_payload(updated, next_state),
            )
            await self._publish_attention()
            return updated
        # action == "stop"
        await self._stop_active_turn(session_id, reason="user_stop")
        updated = await self._store.run(self._store.update_session, session_id, state="terminated")
        await self._store.run(self._store.set_agent_status, session.agent_id, "idle")
        await self.append_and_broadcast(
            session_id,
            "session_state",
            _session_state_payload(updated, "terminated"),
        )
        await self._publish_attention()
        return updated

    async def _stop_active_turn(self, session_id: str, *, reason: str) -> None:
        active = self._active.get(session_id)
        if active is None:
            return
        active.cancel_token.cancel(reason)
        active.cancel_event.set()
        active.unpaused_event.set()
        for waiter in list(active.approval_waiters.values()):
            if not waiter.done():
                waiter.set_result("deny")
        if active.task is not None and not active.task.done():
            active.task.cancel()
            try:
                await asyncio.wait_for(active.task, timeout=2.0)
            except (asyncio.CancelledError, TimeoutError):  # cancelled or forced stop
                pass

    async def _on_kill_requested(self, _event: KillRequested) -> None:
        for sid in list(self._active):
            await self._stop_active_turn(sid, reason="kill_switch")

    async def drain(self, timeout_s: float = 30.0) -> None:
        tasks = [a.task for a in self._active.values() if a.task is not None and not a.task.done()]
        if not tasks:
            return
        _, pending = await asyncio.wait(tasks, timeout=max(0.1, float(timeout_s)))
        for sid in list(self._active):
            if self._active[sid].task in pending:
                await self._stop_active_turn(sid, reason="drain_timeout")

    def close(self) -> None:
        if self._kill_bound and self._bus is not None:
            self._bus.unsubscribe(KillRequested, self._on_kill_requested)
            self._kill_bound = False

    def _resolve_session_workspace(
        self, session: AgentSession, agent: AgentDetail
    ) -> SessionWorkspace:
        if session.workspace_root:
            from_root = getattr(self._environments, "workspace_from_root", None)
            if callable(from_root):
                return from_root(session.workspace_root, agent.environment)
        return self._environments.prepare_session_workspace(agent.id, session.id, agent.environment)

    async def _resolve_attachments(
        self, session: AgentSession, agent: AgentDetail, names: list[str]
    ) -> list[dict[str, Any]]:
        if not names:
            return []
        workspace = self._resolve_session_workspace(session, agent)
        listed = await asyncio.to_thread(self._environments.list_artifacts, workspace)
        by_key = {e.name: e for e in listed["uploads"]}
        by_key.update({e.rel_path: e for e in listed["uploads"]})
        out: list[dict[str, Any]] = []
        for raw in names:
            entry = by_key.get(raw)
            if entry is not None:
                out.append(
                    {
                        "name": entry.name,
                        "rel_path": entry.rel_path,
                        "size": entry.size,
                        "sha256": entry.sha256,
                    }
                )
        return out

    async def _publish_attention(self) -> None:
        pending, failed, running = await self._store.run(self._store.attention_counts)
        await emit_attention_changed(
            self._bus, pending_approvals=pending, failed_sessions=failed, running_sessions=running
        )


__all__ = [
    "STARTER_TEMPLATES",
    "SessionSupervisor",
    "ToolGateDecision",
    "classify_error",
    "draft_agent_spec",
    "draft_team_specs",
    "evaluate_tool_gate",
    "get_template",
]

"""WAL-tuned SQLite persistence for ``dodaios.agent_studio`` (``data/agents.db``).

All SQLite mutations run behind an internal ``threading.RLock`` and expose an
``asyncio.to_thread`` helper (:meth:`AgentStudioStore.run`) so callers on the
event loop never block shared FastAPI/WebSocket I/O.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, ParamSpec, TypeVar

from dodaios.agent_studio.models import (
    AgentApproval,
    AgentDetail,
    AgentEvent,
    AgentNotFoundError,
    AgentSession,
    AgentStatus,
    AgentSummary,
    AgentVersionRecord,
    ApprovalDecision,
    ApprovalNotFoundError,
    ApprovalRiskTier,
    DailyMetricPoint,
    EnvironmentConfig,
    EnvironmentProbe,
    EventKind,
    OverviewMetrics,
    RetryStatus,
    RoutineAutonomy,
    SessionNotFoundError,
    SessionState,
    TeamRole,
    TeamSummary,
    ToolPolicy,
    UpdateAgentRequest,
    VersionNotFoundError,
    utc_now_iso,
    utc_now_ms,
)
from dodaios.core.paths import runtime_data_dir
from dodaios.core.sqlite_tuning import tune_connection

P = ParamSpec("P")
R = TypeVar("R")

_SCHEMA_V1 = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS teams (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
    hub_agent_id TEXT NOT NULL DEFAULT '', budget_usd_cap REAL NOT NULL DEFAULT 2.0,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS agents (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
    team_id TEXT, team_role TEXT NOT NULL DEFAULT 'standalone', status TEXT NOT NULL DEFAULT 'idle',
    current_version INTEGER NOT NULL DEFAULT 1, runner_id TEXT NOT NULL DEFAULT 'brain:default',
    model_override TEXT, environment_json TEXT NOT NULL DEFAULT '{}',
    tool_policy TEXT NOT NULL DEFAULT 'ask', tool_overrides_json TEXT NOT NULL DEFAULT '{}',
    review_rules_json TEXT NOT NULL DEFAULT '[]',
    routine_autonomy TEXT NOT NULL DEFAULT 'approval_required',
    budget_usd_cap REAL NOT NULL DEFAULT 2.0, tint_index INTEGER,
    instructions TEXT NOT NULL DEFAULT '', skills_json TEXT NOT NULL DEFAULT '[]',
    active_session_id TEXT, unread_attention INTEGER NOT NULL DEFAULT 0, last_active_at TEXT,
    archived_at TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS agent_versions (
    agent_id TEXT NOT NULL, version INTEGER NOT NULL, instructions TEXT NOT NULL DEFAULT '',
    runner_id TEXT NOT NULL DEFAULT 'brain:default', model_override TEXT,
    environment_json TEXT NOT NULL DEFAULT '{}', tool_policy TEXT NOT NULL DEFAULT 'ask',
    tool_overrides_json TEXT NOT NULL DEFAULT '{}', skills_json TEXT NOT NULL DEFAULT '[]',
    change_note TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, PRIMARY KEY (agent_id, version)
);
CREATE TABLE IF NOT EXISTS agent_sessions (
    id TEXT PRIMARY KEY, agent_id TEXT NOT NULL, agent_version INTEGER NOT NULL DEFAULT 1,
    title TEXT NOT NULL DEFAULT 'New session', state TEXT NOT NULL DEFAULT 'idle',
    step_count INTEGER NOT NULL DEFAULT 0, total_tokens INTEGER NOT NULL DEFAULT 0,
    total_cost_usd REAL NOT NULL DEFAULT 0.0, active_seconds INTEGER NOT NULL DEFAULT 0,
    last_seq INTEGER NOT NULL DEFAULT 0, retry_status TEXT, last_error TEXT,
    workspace_root TEXT NOT NULL DEFAULT '', vendor_session TEXT,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS agent_events (
    session_id TEXT NOT NULL, seq INTEGER NOT NULL, kind TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL, PRIMARY KEY (session_id, seq)
);
CREATE TABLE IF NOT EXISTS agent_approvals (
    id TEXT PRIMARY KEY, session_id TEXT NOT NULL, agent_id TEXT NOT NULL, call_id TEXT NOT NULL,
    tool_name TEXT NOT NULL, summary TEXT NOT NULL, target TEXT NOT NULL DEFAULT '',
    arguments_json TEXT NOT NULL DEFAULT '{}', risk_tier TEXT NOT NULL DEFAULT 'ask',
    status TEXT NOT NULL DEFAULT 'pending', decision TEXT, rule_saved TEXT,
    created_at_ms INTEGER NOT NULL, created_at TEXT NOT NULL, resolved_at TEXT
);
CREATE TABLE IF NOT EXISTS agent_approval_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT, agent_id TEXT NOT NULL, session_id TEXT,
    tool_name TEXT NOT NULL, rule_text TEXT NOT NULL DEFAULT '',
    policy TEXT NOT NULL DEFAULT 'always_allow', created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS agent_runs (
    id TEXT PRIMARY KEY, session_id TEXT NOT NULL, agent_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'running', retry_status TEXT, error_code TEXT,
    tokens INTEGER NOT NULL DEFAULT 0, cost_usd REAL NOT NULL DEFAULT 0.0,
    duration_seconds REAL NOT NULL DEFAULT 0.0, started_at TEXT NOT NULL, finished_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_agents_team ON agents(team_id) WHERE archived_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_sessions_agent ON agent_sessions(agent_id, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_approvals_pending ON agent_approvals(session_id, status);
CREATE INDEX IF NOT EXISTS idx_runs_started ON agent_runs(started_at);
"""


def default_db_path() -> Path:
    """Canonical ``data/agents.db`` honoring ``JARVIS_DATA_DIR`` and dev isolation."""
    return runtime_data_dir() / "agents.db"


def _loads_dict(raw: str | None) -> dict[str, Any]:
    parsed = json.loads(raw) if raw else {}
    return parsed if isinstance(parsed, dict) else {}


def _loads_list(raw: str | None) -> list[str]:
    parsed = json.loads(raw) if raw else []
    return [str(x) for x in parsed] if isinstance(parsed, list) else []


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


class AgentStudioStore:
    """Thread-safe WAL SQLite store for agents, versions, teams, sessions, and events."""

    def __init__(self, db_path: Path | None = None) -> None:
        self._path = Path(db_path) if db_path is not None else default_db_path()
        self._lock = threading.RLock()
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self._path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        tune_connection(self._conn, wal=True, foreign_keys=True)
        self._migrate()

    @property
    def path(self) -> Path:
        return self._path

    async def run(self, fn: Callable[P, R], *args: P.args, **kwargs: P.kwargs) -> R:
        """Execute a synchronous store method off the asyncio event loop."""
        return await asyncio.to_thread(fn, *args, **kwargs)

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _migrate(self) -> None:
        with self._lock, self._conn:
            self._conn.executescript(_SCHEMA_V1)
            if not self._conn.execute(
                "SELECT 1 FROM schema_migrations WHERE version = 1"
            ).fetchone():
                self._conn.execute(
                    "INSERT INTO schema_migrations (version, applied_at) VALUES (1, ?)",
                    (utc_now_iso(),),
                )

    def create_team(
        self,
        *,
        name: str,
        description: str,
        hub_agent_id: str,
        budget_usd_cap: float = 2.0,
        team_id: str | None = None,
    ) -> TeamSummary:
        tid = team_id or _new_id("team")
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO teams "
                "(id, name, description, hub_agent_id, budget_usd_cap, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (tid, name, description, hub_agent_id, float(budget_usd_cap), utc_now_iso()),
            )
        return self.get_team(tid)

    def set_team_hub(self, team_id: str, hub_agent_id: str) -> TeamSummary:
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE teams SET hub_agent_id = ? WHERE id = ?", (hub_agent_id, team_id)
            )
        return self.get_team(team_id)

    def get_team(self, team_id: str) -> TeamSummary:
        with self._lock:
            row = self._conn.execute("SELECT * FROM teams WHERE id = ?", (team_id,)).fetchone()
            if row is None:
                raise AgentNotFoundError(f"Team {team_id!r} not found")
            return self._row_to_team(row)

    def list_teams(self) -> list[TeamSummary]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM teams ORDER BY created_at DESC").fetchall()
            return [self._row_to_team(row) for row in rows]

    def _row_to_team(self, row: sqlite3.Row) -> TeamSummary:
        members = [
            str(r["id"])
            for r in self._conn.execute(
                "SELECT id FROM agents WHERE team_id = ? AND archived_at IS NULL "
                "ORDER BY CASE team_role WHEN 'coordinator' THEN 0 ELSE 1 END, created_at ASC",
                (row["id"],),
            ).fetchall()
        ]
        return TeamSummary(
            id=str(row["id"]),
            name=str(row["name"]),
            description=str(row["description"]),
            hub_agent_id=str(row["hub_agent_id"]),
            member_ids=members,
            budget_usd_cap=float(row["budget_usd_cap"]),
            created_at=str(row["created_at"]),
        )

    def create_agent(
        self,
        *,
        name: str,
        description: str,
        instructions: str,
        runner_id: str = "brain:default",
        model_override: str | None = None,
        environment: EnvironmentConfig | None = None,
        tool_policy: ToolPolicy = "ask",
        tool_overrides: dict[str, str] | None = None,
        review_rules: list[str] | None = None,
        skills: list[str] | None = None,
        routine_autonomy: RoutineAutonomy = "approval_required",
        budget_usd_cap: float = 2.0,
        tint_index: int | None = None,
        team_id: str | None = None,
        team_role: TeamRole = "standalone",
        change_note: str = "Initial version",
    ) -> AgentDetail:
        aid, now = _new_id("agt"), utc_now_iso()
        env_json = (environment or EnvironmentConfig()).model_dump_json()
        ov_json, rules_json, sk_json = (
            json.dumps(dict(tool_overrides or {})),
            json.dumps(list(review_rules or [])),
            json.dumps(list(skills or [])),
        )
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO agents "
                "(id, name, description, team_id, team_role, status, current_version, "
                "runner_id, model_override, environment_json, tool_policy, tool_overrides_json, "
                "review_rules_json, routine_autonomy, budget_usd_cap, tint_index, instructions, "
                "skills_json, active_session_id, unread_attention, last_active_at, archived_at, "
                "created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, 'idle', 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "
                "NULL, 0, NULL, NULL, ?, ?)",
                (
                    aid,
                    name,
                    description,
                    team_id,
                    team_role,
                    runner_id,
                    model_override,
                    env_json,
                    tool_policy,
                    ov_json,
                    rules_json,
                    routine_autonomy,
                    float(budget_usd_cap),
                    tint_index,
                    instructions,
                    sk_json,
                    now,
                    now,
                ),
            )
            self._conn.execute(
                "INSERT INTO agent_versions "
                "(agent_id, version, instructions, runner_id, model_override, environment_json, "
                "tool_policy, tool_overrides_json, skills_json, change_note, created_at) "
                "VALUES (?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    aid,
                    instructions,
                    runner_id,
                    model_override,
                    env_json,
                    tool_policy,
                    ov_json,
                    sk_json,
                    change_note,
                    now,
                ),
            )
        return self.get_agent(aid)

    def list_agents(self) -> list[AgentSummary]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM agents WHERE archived_at IS NULL ORDER BY updated_at DESC"
            ).fetchall()
            return [self._row_to_summary(row) for row in rows]

    def get_agent(self, agent_id: str) -> AgentDetail:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM agents WHERE id = ? AND archived_at IS NULL", (agent_id,)
            ).fetchone()
            if row is None:
                raise AgentNotFoundError(f"Agent {agent_id!r} not found")
            return self._row_to_detail(row)

    def is_agent_retired(self, agent_id: str) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT archived_at FROM agents WHERE id = ?", (agent_id,)
            ).fetchone()
            return row is None or row["archived_at"] is not None

    def update_agent(self, agent_id: str, request: UpdateAgentRequest) -> AgentDetail:
        with self._lock, self._conn:
            cur = self.get_agent(agent_id)
            ver, now = cur.current_version + 1, utc_now_iso()
            model_ov = (
                None
                if request.clear_model_override
                else (
                    request.model_override
                    if request.model_override is not None
                    else cur.model_override
                )
            )
            tint = (
                None
                if request.clear_tint_index
                else (request.tint_index if request.tint_index is not None else cur.tint_index)
            )
            env_json = (request.environment or cur.environment).model_dump_json()
            ov = (
                dict(request.tool_overrides)
                if request.tool_overrides is not None
                else dict(cur.tool_overrides)
            )
            rules = (
                list(request.review_rules)
                if request.review_rules is not None
                else list(cur.review_rules)
            )
            skills = list(request.skills) if request.skills is not None else list(cur.skills)
            instr = request.instructions if request.instructions is not None else cur.instructions
            runner = request.runner_id if request.runner_id is not None else cur.runner_id
            policy = request.tool_policy if request.tool_policy is not None else cur.tool_policy
            self._conn.execute(
                "UPDATE agents SET name=?, description=?, current_version=?, runner_id=?, "
                "model_override=?, environment_json=?, tool_policy=?, tool_overrides_json=?, "
                "review_rules_json=?, routine_autonomy=?, budget_usd_cap=?, tint_index=?, "
                "instructions=?, skills_json=?, updated_at=? WHERE id=?",
                (
                    request.name if request.name is not None else cur.name,
                    request.description if request.description is not None else cur.description,
                    ver,
                    runner,
                    model_ov,
                    env_json,
                    policy,
                    json.dumps(ov),
                    json.dumps(rules),
                    request.routine_autonomy or cur.routine_autonomy,
                    float(request.budget_usd_cap)
                    if request.budget_usd_cap is not None
                    else cur.budget_usd_cap,
                    tint,
                    instr,
                    json.dumps(skills),
                    now,
                    agent_id,
                ),
            )
            self._conn.execute(
                "INSERT INTO agent_versions "
                "(agent_id, version, instructions, runner_id, model_override, environment_json, "
                "tool_policy, tool_overrides_json, skills_json, change_note, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    agent_id,
                    ver,
                    instr,
                    runner,
                    model_ov,
                    env_json,
                    policy,
                    json.dumps(ov),
                    json.dumps(skills),
                    request.change_note or f"Updated to version {ver}",
                    now,
                ),
            )
        return self.get_agent(agent_id)

    def rollback_agent(self, agent_id: str, version: int) -> AgentDetail:
        with self._lock, self._conn:
            cur = self.get_agent(agent_id)
            target = next((v for v in cur.versions if v.version == version), None)
            if target is None:
                raise VersionNotFoundError(f"Version {version} not found for agent {agent_id!r}")
            return self.update_agent(
                agent_id,
                UpdateAgentRequest(
                    instructions=target.instructions,
                    runner_id=target.runner_id,
                    model_override=target.model_override,
                    clear_model_override=target.model_override is None,
                    environment=target.environment,
                    tool_policy=target.tool_policy,
                    tool_overrides=dict(target.tool_overrides),
                    skills=list(target.skills),
                    change_note=f"Rolled back to version {version}",
                ),
            )

    def delete_agent(self, agent_id: str) -> bool:
        now = utc_now_iso()
        with self._lock, self._conn:
            cur = self._conn.execute(
                "UPDATE agents SET archived_at = ?, status = 'idle', updated_at = ? "
                "WHERE id = ? AND archived_at IS NULL",
                (now, now, agent_id),
            )
            if cur.rowcount == 0:
                raise AgentNotFoundError(f"Agent {agent_id!r} not found")
            self._conn.execute(
                "UPDATE agent_sessions SET state = 'terminated', updated_at = ? "
                "WHERE agent_id = ? AND state != 'terminated'",
                (now, agent_id),
            )
            self._conn.execute(
                "UPDATE agent_approvals SET status = 'deny', decision = 'deny', resolved_at = ? "
                "WHERE agent_id = ? AND status = 'pending'",
                (now, agent_id),
            )
            return True

    def set_agent_status(
        self,
        agent_id: str,
        status: AgentStatus,
        *,
        active_session_id: str | None = None,
        unread_attention: bool | None = None,
        touch_active: bool = True,
    ) -> None:
        now = utc_now_iso()
        unread_val = None if unread_attention is None else (1 if unread_attention else 0)
        last_active = now if touch_active else None
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE agents SET status = ?, updated_at = ?, "
                "active_session_id = COALESCE(?, active_session_id), "
                "unread_attention = COALESCE(?, unread_attention), "
                "last_active_at = COALESCE(?, last_active_at) WHERE id = ?",
                (status, now, active_session_id, unread_val, last_active, agent_id),
            )

    def create_session(
        self,
        agent_id: str,
        *,
        title: str | None = None,
        workspace_root: str = "",
        session_id: str | None = None,
    ) -> AgentSession:
        with self._lock, self._conn:
            agent = self.get_agent(agent_id)
            sid, now = session_id or _new_id("ses"), utc_now_iso()
            clean_title = (title or "New session").strip() or "New session"
            self._conn.execute(
                "INSERT INTO agent_sessions "
                "(id, agent_id, agent_version, title, state, step_count, "
                "total_tokens, total_cost_usd, active_seconds, last_seq, retry_status, last_error, "
                "workspace_root, vendor_session, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, 'idle', 0, 0, 0.0, 0, 0, NULL, NULL, ?, NULL, ?, ?)",
                (sid, agent_id, agent.current_version, clean_title, workspace_root, now, now),
            )
            self._conn.execute(
                "UPDATE agents SET active_session_id = ?, updated_at = ? WHERE id = ?",
                (sid, now, agent_id),
            )
        return self.get_session(sid)

    def get_session(self, session_id: str) -> AgentSession:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM agent_sessions WHERE id = ?", (session_id,)
            ).fetchone()
            if row is None:
                raise SessionNotFoundError(f"Session {session_id!r} not found")
            return self._row_to_session(row)

    def get_vendor_session(self, session_id: str) -> str | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT vendor_session FROM agent_sessions WHERE id = ?", (session_id,)
            ).fetchone()
            return str(row["vendor_session"]) if row and row["vendor_session"] else None

    def list_sessions(self, agent_id: str) -> list[AgentSession]:
        with self._lock:
            self.get_agent(agent_id)
            rows = self._conn.execute(
                "SELECT * FROM agent_sessions WHERE agent_id = ? ORDER BY updated_at DESC",
                (agent_id,),
            ).fetchall()
            return [self._row_to_session(row) for row in rows]

    def update_session(
        self,
        session_id: str,
        *,
        state: SessionState | None = None,
        title: str | None = None,
        step_delta: int = 0,
        tokens_delta: int = 0,
        cost_delta: float = 0.0,
        active_seconds_delta: int = 0,
        retry_status: RetryStatus | None = None,
        clear_retry_status: bool = False,
        last_error: str | None = None,
        clear_last_error: bool = False,
        workspace_root: str | None = None,
        vendor_session: str | None = None,
    ) -> AgentSession:
        now = utc_now_iso()
        with self._lock, self._conn:
            cur = self.get_session(session_id)
            next_retry = (
                None
                if clear_retry_status
                else (retry_status if retry_status is not None else cur.retry_status)
            )
            next_error = (
                None
                if clear_last_error
                else (last_error if last_error is not None else cur.last_error)
            )
            self._conn.execute(
                "UPDATE agent_sessions SET "
                "updated_at = ?, state = COALESCE(?, state), title = COALESCE(?, title), "
                "step_count = step_count + ?, total_tokens = total_tokens + ?, "
                "total_cost_usd = total_cost_usd + ?, active_seconds = active_seconds + ?, "
                "retry_status = ?, last_error = ?, "
                "workspace_root = COALESCE(?, workspace_root), "
                "vendor_session = COALESCE(?, vendor_session) WHERE id = ?",
                (
                    now,
                    state,
                    title,
                    int(step_delta),
                    int(tokens_delta),
                    float(cost_delta),
                    int(active_seconds_delta),
                    next_retry,
                    next_error,
                    workspace_root,
                    vendor_session,
                    session_id,
                ),
            )
        return self.get_session(session_id)

    def append_event(self, session_id: str, kind: EventKind, payload: dict[str, Any]) -> AgentEvent:
        now = utc_now_iso()
        with self._lock, self._conn:
            row = self._conn.execute(
                "SELECT last_seq FROM agent_sessions WHERE id = ?", (session_id,)
            ).fetchone()
            if row is None:
                raise SessionNotFoundError(f"Session {session_id!r} not found")
            seq = int(row["last_seq"]) + 1
            self._conn.execute(
                "INSERT INTO agent_events (session_id, seq, kind, payload_json, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (session_id, seq, kind, json.dumps(payload, default=str), now),
            )
            self._conn.execute(
                "UPDATE agent_sessions SET last_seq = ?, updated_at = ? WHERE id = ?",
                (seq, now, session_id),
            )
        return AgentEvent(
            session_id=session_id, seq=seq, kind=kind, payload=dict(payload), created_at=now
        )

    def list_events(self, session_id: str, *, after_seq: int = 0) -> list[AgentEvent]:
        with self._lock:
            self.get_session(session_id)
            rows = self._conn.execute(
                "SELECT session_id, seq, kind, payload_json, created_at FROM agent_events "
                "WHERE session_id = ? AND seq > ? ORDER BY seq ASC",
                (session_id, max(0, int(after_seq))),
            ).fetchall()
            return [
                AgentEvent(
                    session_id=str(r["session_id"]),
                    seq=int(r["seq"]),
                    kind=r["kind"],
                    payload=_loads_dict(r["payload_json"]),
                    created_at=str(r["created_at"]),
                )
                for r in rows
            ]

    def create_approval(
        self,
        *,
        session_id: str,
        agent_id: str,
        call_id: str,
        tool_name: str,
        summary: str,
        target: str = "",
        arguments: dict[str, Any] | None = None,
        risk_tier: ApprovalRiskTier = "ask",
    ) -> AgentApproval:
        aid, now, now_ms = _new_id("apr"), utc_now_iso(), utc_now_ms()
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO agent_approvals "
                "(id, session_id, agent_id, call_id, tool_name, summary, target, "
                "arguments_json, risk_tier, status, decision, rule_saved, "
                "created_at_ms, created_at, resolved_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', NULL, NULL, ?, ?, NULL)",
                (
                    aid,
                    session_id,
                    agent_id,
                    call_id,
                    tool_name,
                    summary,
                    target,
                    json.dumps(dict(arguments or {}), default=str),
                    risk_tier,
                    now_ms,
                    now,
                ),
            )
        return self.get_approval(session_id, aid)

    def get_approval(self, session_id: str, approval_id: str) -> AgentApproval:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM agent_approvals WHERE id = ? AND session_id = ?",
                (approval_id, session_id),
            ).fetchone()
            if row is None:
                raise ApprovalNotFoundError(
                    f"Approval {approval_id!r} not found for session {session_id!r}"
                )
            return self._row_to_approval(row)

    def list_pending_approvals(self, session_id: str) -> list[AgentApproval]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM agent_approvals "
                "WHERE session_id = ? AND status = 'pending' ORDER BY created_at_ms ASC",
                (session_id,),
            ).fetchall()
            return [self._row_to_approval(row) for row in rows]

    def resolve_approval(
        self,
        session_id: str,
        approval_id: str,
        decision: ApprovalDecision,
        *,
        rule_saved: str | None = None,
    ) -> AgentApproval:
        now = utc_now_iso()
        with self._lock, self._conn:
            approval = self.get_approval(session_id, approval_id)
            self._conn.execute(
                "UPDATE agent_approvals SET status=?, decision=?, rule_saved=?, resolved_at=? "
                "WHERE id=?",
                (decision, decision, rule_saved, now, approval_id),
            )
            if decision == "always_allow" and approval.risk_tier != "confirm":
                self._conn.execute(
                    "INSERT INTO agent_approval_rules "
                    "(agent_id, session_id, tool_name, rule_text, policy, created_at) "
                    "VALUES (?, ?, ?, ?, 'always_allow', ?)",
                    (approval.agent_id, session_id, approval.tool_name, rule_saved or "", now),
                )
        return self.get_approval(session_id, approval_id)

    def has_always_allow_rule(self, agent_id: str, session_id: str, tool_name: str) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM agent_approval_rules WHERE agent_id = ? AND tool_name = ? "
                "AND policy = 'always_allow' AND (session_id IS NULL OR session_id = ?) LIMIT 1",
                (agent_id, tool_name, session_id),
            ).fetchone()
            return row is not None

    def record_run_start(self, session_id: str, agent_id: str) -> str:
        run_id = _new_id("run")
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO agent_runs (id, session_id, agent_id, status, started_at) "
                "VALUES (?, ?, ?, 'running', ?)",
                (run_id, session_id, agent_id, utc_now_iso()),
            )
        return run_id

    def record_run_finish(
        self,
        run_id: str,
        *,
        status: str,
        retry_status: RetryStatus | None = None,
        error_code: str | None = None,
        tokens: int = 0,
        cost_usd: float = 0.0,
        duration_seconds: float = 0.0,
    ) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE agent_runs SET status=?, retry_status=?, error_code=?, tokens=?, "
                "cost_usd=?, duration_seconds=?, finished_at=? WHERE id=?",
                (
                    status,
                    retry_status,
                    error_code,
                    int(tokens),
                    float(cost_usd),
                    float(duration_seconds),
                    utc_now_iso(),
                    run_id,
                ),
            )

    def recover_orphaned_sessions(self) -> int:
        recovered = 0
        with self._lock, self._conn:
            for row in self._conn.execute(
                "SELECT id, agent_id FROM agent_sessions WHERE state = 'running'"
            ).fetchall():
                sid, aid = str(row["id"]), str(row["agent_id"])
                pending = int(
                    self._conn.execute(
                        "SELECT COUNT(*) FROM agent_approvals "
                        "WHERE session_id = ? AND status = 'pending'",
                        (sid,),
                    ).fetchone()[0]
                )
                if pending > 0:
                    self.update_session(sid, state="waiting_approval")
                    self.set_agent_status(aid, "waiting_approval", touch_active=False)
                else:
                    self.update_session(sid, state="idle")
                    self.set_agent_status(aid, "idle", touch_active=False)
                    self.append_event(
                        sid,
                        "system_notice",
                        {
                            "code": "recovered_after_restart",
                            "message": "Session recovered to idle after restart.",
                        },
                    )
                recovered += 1
        return recovered

    def attention_counts(self) -> tuple[int, int, int]:
        with self._lock:
            pending = int(
                self._conn.execute(
                    "SELECT COUNT(*) FROM agent_approvals WHERE status = 'pending'"
                ).fetchone()[0]
            )
            failed = int(
                self._conn.execute(
                    "SELECT COUNT(*) FROM agent_sessions "
                    "WHERE retry_status IN ('exhausted', 'terminal')"
                ).fetchone()[0]
            )
            running = int(
                self._conn.execute(
                    "SELECT COUNT(*) FROM agent_sessions WHERE state = 'running'"
                ).fetchone()[0]
            )
            return pending, failed, running

    def get_overview_metrics(
        self,
        window_days: int = 30,
        *,
        environment_probes: dict[str, EnvironmentProbe] | None = None,
    ) -> OverviewMetrics:
        days = max(1, min(365, int(window_days)))
        today = datetime.now(UTC).date()
        day_keys = [(today - timedelta(days=o)).isoformat() for o in range(days - 1, -1, -1)]
        cutoff = f"{day_keys[0]}T00:00:00Z"
        with self._lock:
            sessions_total = int(
                self._conn.execute(
                    "SELECT COUNT(*) FROM agent_sessions WHERE created_at >= ?", (cutoff,)
                ).fetchone()[0]
            )
            active_sessions = int(
                self._conn.execute(
                    "SELECT COUNT(*) FROM agent_sessions s JOIN agents a ON a.id = s.agent_id "
                    "WHERE a.archived_at IS NULL "
                    "AND s.state IN ('running', 'waiting_approval', 'rescheduled')"
                ).fetchone()[0]
            )
            rrow = self._conn.execute(
                "SELECT COUNT(*) AS n, "
                "COALESCE(SUM(CASE WHEN retry_status IN ('exhausted','terminal') "
                "THEN 1 ELSE 0 END), 0) AS err, "
                "COALESCE(SUM(cost_usd), 0.0) AS usd, "
                "COALESCE(SUM(duration_seconds), 0.0) AS secs "
                "FROM agent_runs WHERE started_at >= ?",
                (cutoff,),
            ).fetchone()
            total_runs, term_err = (int(rrow["n"]), int(rrow["err"])) if rrow else (0, 0)
            spend_usd = round(float(rrow["usd"]) if rrow else 0.0, 6)
            active_secs = int(round(float(rrow["secs"]) if rrow else 0.0))
            agents_total = int(
                self._conn.execute(
                    "SELECT COUNT(*) FROM agents WHERE archived_at IS NULL"
                ).fetchone()[0]
            )
            agents_active = int(
                self._conn.execute(
                    "SELECT COUNT(*) FROM agents WHERE archived_at IS NULL "
                    "AND status IN ('running', 'waiting_approval', 'rescheduled')"
                ).fetchone()[0]
            )
            pending_approvals = int(
                self._conn.execute(
                    "SELECT COUNT(*) FROM agent_approvals WHERE status = 'pending'"
                ).fetchone()[0]
            )
            sess_day = {
                str(r["d"]): int(r["c"])
                for r in self._conn.execute(
                    "SELECT substr(created_at, 1, 10) AS d, COUNT(*) AS c "
                    "FROM agent_sessions WHERE created_at >= ? GROUP BY d",
                    (cutoff,),
                ).fetchall()
            }
            runs_day = {
                str(r["d"]): (int(r["e"]), float(r["u"]))
                for r in self._conn.execute(
                    "SELECT substr(started_at, 1, 10) AS d, "
                    "COALESCE(SUM(CASE WHEN retry_status IN ('exhausted','terminal') "
                    "THEN 1 ELSE 0 END), 0) AS e, "
                    "COALESCE(SUM(cost_usd), 0.0) AS u "
                    "FROM agent_runs WHERE started_at >= ? GROUP BY d",
                    (cutoff,),
                ).fetchall()
            }
        series = [
            DailyMetricPoint(
                date=d,
                sessions=sess_day.get(d, 0),
                errors=runs_day.get(d, (0, 0.0))[0],
                spend_usd=round(runs_day.get(d, (0, 0.0))[1], 6),
            )
            for d in day_keys
        ]
        return OverviewMetrics(
            window_days=days,
            sessions_total=sessions_total,
            active_sessions=active_sessions,
            error_rate=round(term_err / total_runs, 4) if total_runs > 0 else None,
            terminal_errors=term_err,
            total_runs=total_runs,
            agents_total=agents_total,
            agents_active=agents_active,
            spend_usd=spend_usd,
            active_seconds=active_secs,
            pending_approvals=pending_approvals,
            daily_series=series,
            environment_probes=dict(environment_probes or {}),
        )

    def _row_to_summary(self, row: sqlite3.Row) -> AgentSummary:
        pending = int(
            self._conn.execute(
                "SELECT COUNT(*) FROM agent_approvals WHERE agent_id = ? AND status = 'pending'",
                (row["id"],),
            ).fetchone()[0]
        )
        return AgentSummary(
            id=str(row["id"]),
            name=str(row["name"]),
            description=str(row["description"]),
            team_id=row["team_id"],
            team_role=row["team_role"],
            status=row["status"],
            current_version=int(row["current_version"]),
            runner_id=str(row["runner_id"]),
            model_override=row["model_override"],
            environment=EnvironmentConfig.model_validate(_loads_dict(row["environment_json"])),
            tool_policy=row["tool_policy"],
            tool_overrides={
                str(k): str(v) for k, v in _loads_dict(row["tool_overrides_json"]).items()
            },
            review_rules=_loads_list(row["review_rules_json"]),
            routine_autonomy=row["routine_autonomy"],
            budget_usd_cap=float(row["budget_usd_cap"]),
            tint_index=row["tint_index"],
            active_session_id=row["active_session_id"],
            pending_approvals=pending,
            unread_attention=bool(row["unread_attention"]) or pending > 0,
            last_active_at=row["last_active_at"],
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )

    def _row_to_detail(self, row: sqlite3.Row) -> AgentDetail:
        summary = self._row_to_summary(row)
        versions = [
            AgentVersionRecord(
                version=int(v["version"]),
                instructions=str(v["instructions"]),
                runner_id=str(v["runner_id"]),
                model_override=v["model_override"],
                environment=EnvironmentConfig.model_validate(_loads_dict(v["environment_json"])),
                tool_policy=v["tool_policy"],
                tool_overrides={
                    str(k): str(val) for k, val in _loads_dict(v["tool_overrides_json"]).items()
                },
                skills=_loads_list(v["skills_json"]),
                change_note=str(v["change_note"]),
                created_at=str(v["created_at"]),
            )
            for v in self._conn.execute(
                "SELECT * FROM agent_versions WHERE agent_id = ? ORDER BY version DESC",
                (row["id"],),
            ).fetchall()
        ]
        return AgentDetail(
            **summary.model_dump(),
            instructions=str(row["instructions"]),
            skills=_loads_list(row["skills_json"]),
            versions=versions,
        )

    @staticmethod
    def _row_to_session(row: sqlite3.Row) -> AgentSession:
        return AgentSession(
            id=str(row["id"]),
            agent_id=str(row["agent_id"]),
            agent_version=int(row["agent_version"]),
            title=str(row["title"]),
            state=row["state"],
            step_count=int(row["step_count"]),
            total_tokens=int(row["total_tokens"]),
            total_cost_usd=round(float(row["total_cost_usd"]), 6),
            last_seq=int(row["last_seq"]),
            retry_status=row["retry_status"],
            last_error=row["last_error"],
            workspace_root=str(row["workspace_root"]),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )

    @staticmethod
    def _row_to_approval(row: sqlite3.Row) -> AgentApproval:
        return AgentApproval(
            id=str(row["id"]),
            session_id=str(row["session_id"]),
            agent_id=str(row["agent_id"]),
            call_id=str(row["call_id"]),
            tool_name=str(row["tool_name"]),
            summary=str(row["summary"]),
            target=str(row["target"]),
            arguments=_loads_dict(row["arguments_json"]),
            risk_tier=row["risk_tier"],
            status=row["status"],
            decision=row["decision"],
            rule_saved=row["rule_saved"],
            created_at_ms=int(row["created_at_ms"]),
            created_at=str(row["created_at"]),
            resolved_at=row["resolved_at"],
        )


__all__ = ["AgentStudioStore", "default_db_path"]

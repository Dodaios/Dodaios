"""Unit tests for Tier A environments, supervisor policies, and platform touchpoints."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.agent_chat.runner_acp import (
    _resolve_owner,
    register_runtime_owner,
    registered_runtime_owners,
    unregister_runtime_owner,
)
from dodaios.agent_studio.environments import LocalWorkspaceProvider
from dodaios.agent_studio.events import AgentApprovalNeeded
from dodaios.agent_studio.models import (
    APPROVAL_GUARD_MS,
    AgentDetail,
    CreateAgentRequest,
    CreateTeamRequest,
    EnvironmentConfig,
    InvalidStateError,
)
from dodaios.agent_studio.runner_bridge import (
    RunnerBridge,
    RunnerStreamEvent,
    TurnRequest,
    TurnResult,
)
from dodaios.agent_studio.service import AgentsService
from dodaios.agent_studio.supervisor import STARTER_TEMPLATES, evaluate_tool_gate
from dodaios.core.background_service import BackgroundWork, hand_back, work_from_state
from dodaios.core.bus import EventBus
from dodaios.core.path_safety import UnsafePathError
from dodaios.core.process_tree import TURN_MARKER_ENV
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from dodaios.tasks.scheduler import TaskScheduler
from dodaios.tasks.schema import SpeakAction, TaskSpec, TriggerAfterDelay
from dodaios.tasks.store import TaskStore


def _make_service(
    tmp_path: Path,
    *,
    adapter: Any | None = None,
    bus: EventBus | None = None,
    max_retries: int = 1,
    retry_delay_s: float = 0.0,
) -> AgentsService:
    env = LocalWorkspaceProvider(base_root=tmp_path / "workspaces")
    bridge = RunnerBridge(default_adapter=adapter)
    return AgentsService(
        db_path=tmp_path / "agents.db",
        bus=bus,
        runner_bridge=bridge,
        environment_provider=env,
        max_retries=max_retries,
        retry_delay_s=retry_delay_s,
    )


# ---------------------------------------------------------------------------
# Tier A LocalWorkspaceProvider: isolation, path_safety, ProcessTree, probes
# ---------------------------------------------------------------------------


def test_tier_a_workspace_isolation_and_path_traversal_refusal(tmp_path: Path) -> None:
    provider = LocalWorkspaceProvider(base_root=tmp_path)
    ws = provider.prepare_session_workspace("agt_alpha", "ses_001", EnvironmentConfig())
    assert ws.workspace_dir == ws.root / "workspace" and ws.workspace_dir.is_dir()
    assert ws.uploads_dir == ws.root / "session" / "uploads" and ws.uploads_dir.is_dir()
    assert ws.outputs_dir == ws.root / "session" / "outputs" and ws.outputs_dir.is_dir()

    with pytest.raises(UnsafePathError):
        ws.resolve_workspace_path("../../outside.txt")
    with pytest.raises(UnsafePathError):
        ws.resolve_output_path("../escape.txt")
    with pytest.raises(UnsafePathError):
        ws.resolve_upload_path("../sneaky.txt")
    with pytest.raises(UnsafePathError):
        provider.prepare_session_workspace("../evil", "ses_001", EnvironmentConfig())
    with pytest.raises(UnsafePathError):
        provider.prepare_session_workspace("agt_ok", "sub/dir", EnvironmentConfig())

    for blocked_tier in ("container_sandbox", "remote_ssh"):
        with pytest.raises(InvalidStateError):
            provider.prepare_session_workspace(
                "agt_alpha", "ses_002", EnvironmentConfig(tier=blocked_tier)
            )


@pytest.mark.asyncio
async def test_local_workspace_command_uses_no_window_utf8_and_cancel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = LocalWorkspaceProvider(base_root=tmp_path)
    ws = provider.prepare_session_workspace("agt_exec", "ses_exec", EnvironmentConfig())
    seen_kwargs: list[dict[str, Any]] = []
    real_exec = asyncio.create_subprocess_exec

    async def spy_exec(*args: Any, **kwargs: Any) -> asyncio.subprocess.Process:
        seen_kwargs.append(dict(kwargs))
        return await real_exec(*args, **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spy_exec)
    res = await provider.run_command(
        ws,
        [sys.executable, "-c", "import os; print(os.getcwd()); print('utf8:ok')"],
        timeout_s=15.0,
    )
    assert res.exit_code == 0 and not res.timed_out and not res.cancelled
    assert "utf8:ok" in res.stdout
    assert str(ws.workspace_dir.resolve()).lower() in res.stdout.lower()
    assert seen_kwargs[0]["creationflags"] == NO_WINDOW_CREATIONFLAGS
    assert TURN_MARKER_ENV in seen_kwargs[0]["env"]

    cancel = asyncio.Event()

    async def trigger_cancel() -> None:
        await asyncio.sleep(0.15)
        cancel.set()

    canceller = asyncio.create_task(trigger_cancel())
    try:
        cancelled_res = await provider.run_command(
            ws,
            [sys.executable, "-c", "import time; time.sleep(30)"],
            timeout_s=15.0,
            cancel_event=cancel,
        )
    finally:
        await canceller
    assert cancelled_res.cancelled is True and cancelled_res.exit_code == -1


@pytest.mark.asyncio
async def test_local_workspace_artifacts_and_lazy_probes(tmp_path: Path) -> None:
    provider = LocalWorkspaceProvider(base_root=tmp_path)
    ws = provider.prepare_session_workspace("agt_art", "ses_art", EnvironmentConfig())
    up = provider.stage_upload(ws, "input.txt", b"hello upload")
    out = provider.write_output(ws, "reports/summary.md", b"# Summary\n")
    assert up.bucket == "uploads" and up.rel_path == "uploads/input.txt"
    assert out.bucket == "outputs" and out.rel_path == "outputs/reports/summary.md"

    listed = provider.list_artifacts(ws)
    assert [a.name for a in listed["uploads"]] == ["input.txt"]
    assert [a.name for a in listed["outputs"]] == ["summary.md"]

    probes = await provider.probe_environments(force=True)
    assert set(probes) == {"local_workspace", "container_sandbox", "remote_ssh"}
    assert probes["local_workspace"].available is True


# ---------------------------------------------------------------------------
# Platform touchpoints: BackgroundWork, TaskScheduler.add_owner_gate, RuntimeOwnerPort
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_background_work_active_agents_and_hand_back_drain() -> None:
    drained_budgets: list[float] = []

    class _FakeAgentsService:
        def __init__(self) -> None:
            self._active = 2

        def active_turn_count(self) -> int:
            return self._active

        async def drain(self, timeout_s: float = 30.0) -> None:
            drained_budgets.append(timeout_s)
            self._active = 0

    work = BackgroundWork(active_agents=2)
    assert bool(work) is True and work.payload()["active_agents"] == 2
    assert "2 active agent turn(s)" in work.describe()

    state = SimpleNamespace(agents_service=_FakeAgentsService())
    assert work_from_state(state).active_agents == 2
    await hand_back(state, drain_s=2.0, poll_s=0.01)
    assert len(drained_budgets) == 1 and drained_budgets[0] > 0.0
    assert work_from_state(state).active_agents == 0


@pytest.mark.asyncio
async def test_task_scheduler_add_owner_gate_is_composable(tmp_path: Path) -> None:
    store = TaskStore(tmp_path / "sched.db")
    await store.init()
    try:
        scheduler = TaskScheduler(store=store, bus=EventBus())
        spec = TaskSpec(
            title="Agent periodic check",
            trigger=TriggerAfterDelay(delay_seconds=300.0),
            action=SpeakAction(text="ping"),
            tags=("agent:agt_retired",),
        )
        task_id = await store.insert(spec)
        seen_calls: list[str] = []

        async def primary_gate(tags: tuple[str, ...]) -> bool:
            seen_calls.append("primary")
            return "legacy:gone" in tags

        async def broken_gate(_tags: tuple[str, ...]) -> bool:
            seen_calls.append("broken")
            raise RuntimeError("transient lookup failure")

        async def studio_gate(tags: tuple[str, ...]) -> bool:
            seen_calls.append("studio")
            return "agent:agt_retired" in tags

        scheduler.attach_owner_gate(primary_gate)
        scheduler.add_owner_gate(broken_gate)
        scheduler.add_owner_gate(studio_gate)
        scheduler.add_owner_gate(studio_gate)

        assert await scheduler._owner_retired(task_id) is True
        assert seen_calls == ["primary", "broken", "studio"]
        row = await store.get(task_id)
        assert row is not None and row["last_error"] == "owner_archived"
    finally:
        await store.close()


def test_runtime_owner_port_registration_and_resolution() -> None:
    class _StubPort:
        async def get_agent(self, agent_id: str) -> Any:
            return {"id": agent_id}

        def get_config(self) -> Any:
            return None

        async def is_remote_session(self, _session: Any) -> bool:
            return False

    port = _StubPort()
    prefix = "agent_studio_test"
    register_runtime_owner(prefix, port)
    try:
        assert prefix in registered_runtime_owners()
        assert _resolve_owner(f"{prefix}:agt_42:ses_99") == (port, "agt_42")
        assert _resolve_owner("unregistered:agt_1:ses_1") == (None, "")
    finally:
        unregister_runtime_owner(prefix)
    assert prefix not in registered_runtime_owners()


# ---------------------------------------------------------------------------
# Supervisor: templates, teams, action_policy floor, approvals, control, retries
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_starter_templates_and_hub_and_spoke_team_creation(tmp_path: Path) -> None:
    assert {tpl.id for tpl in STARTER_TEMPLATES} == {
        "research-analyst",
        "repo-maintainer",
        "ops-monitor",
        "starter-team-3",
    }
    assert sum(1 for tpl in STARTER_TEMPLATES if tpl.is_team) == 1

    svc = _make_service(tmp_path)
    try:
        team, members, hub_session = await svc.create_team(
            CreateTeamRequest(prompt="Prepare weekly release readiness brief", budget_usd_cap=5.0)
        )
        assert len(members) == 3
        coords = [m for m in members if m.team_role == "coordinator"]
        specs = [m for m in members if m.team_role == "specialist"]
        assert len(coords) == 1 and len(specs) == 2
        assert team.hub_agent_id == coords[0].id
        assert set(team.member_ids) == {m.id for m in members}
        assert all(m.team_id == team.id for m in members)
        assert hub_session.agent_id == team.hub_agent_id
        assert team.budget_usd_cap == pytest.approx(5.0)
    finally:
        await svc.close()


def test_action_policy_block_and_confirm_floor_hold_under_bypass_safe() -> None:
    now = "2026-12-10T10:00:00Z"
    agent = AgentDetail(
        id="agt_policy",
        name="Fast Agent",
        tool_policy="bypass_safe",
        tool_overrides={"read_file": "always_ask", "dangerous_custom": "deny"},
        review_rules=["Always ask before modifying production"],
        created_at=now,
        updated_at=now,
    )
    assert (
        evaluate_tool_gate(
            agent, "open_url", {"url": "http://example.onion"}, has_always_allow=True
        ).action
        == "block"
    )
    wipe = evaluate_tool_gate(
        agent, "run_shell", {"command": "rm -rf /"}, has_always_allow=True
    )
    assert wipe.action == "ask" and wipe.risk_tier == "confirm"
    pay = evaluate_tool_gate(
        agent,
        "run_shell",
        {"command": "stripe charges create --amount=500"},
        has_always_allow=True,
    )
    assert pay.action == "ask" and pay.risk_tier == "confirm"
    assert evaluate_tool_gate(agent, "dangerous_custom", {}).action == "block"
    assert evaluate_tool_gate(agent, "read_file", {}).action == "ask"
    assert evaluate_tool_gate(agent, "deploy", {"env": "production"}).action == "ask"
    assert evaluate_tool_gate(agent, "deploy", {"env": "staging"}).action == "allow"


@pytest.mark.asyncio
async def test_approval_lifecycle_and_confirm_tier_never_saves_standing_rule(
    tmp_path: Path,
) -> None:
    bus = EventBus()
    approval_events: list[AgentApprovalNeeded] = []

    async def capture(ev: Any) -> None:
        approval_events.append(ev)

    bus.subscribe(AgentApprovalNeeded, capture)

    class _ApprovalAdapter:
        async def run_turn(self, request: TurnRequest, emit: Any) -> TurnResult:
            assert request.request_tool_approval is not None
            d1 = await request.request_tool_approval(
                "c1", "write_file", {"path": "out.txt"}, "Write out.txt"
            )
            d2 = await request.request_tool_approval(
                "c2", "run_shell", {"command": "rm -rf /"}, "Wipe root"
            )
            return TurnResult(text=f"decisions={d1},{d2}", tokens=10, cost_usd=0.001)

    svc = _make_service(tmp_path, adapter=_ApprovalAdapter(), bus=bus)
    try:
        agent, session = await svc.create_agent(CreateAgentRequest(name="Gated"))
        await svc.send_message(session.id, "run gated tools")

        for _ in range(50):
            pending = svc.store.list_pending_approvals(session.id)
            if pending:
                break
            await asyncio.sleep(0.02)
        assert len(pending) == 1 and pending[0].risk_tier == "ask"
        assert pending[0].created_at_ms > 0
        await svc.resolve_approval(
            session.id, pending[0].id, "always_allow", save_rule="allow writes"
        )
        assert svc.store.has_always_allow_rule(agent.id, session.id, "write_file") is True

        for _ in range(50):
            pending2 = svc.store.list_pending_approvals(session.id)
            if pending2:
                break
            await asyncio.sleep(0.02)
        assert len(pending2) == 1 and pending2[0].risk_tier == "confirm"
        resolved2, _ = await svc.resolve_approval(session.id, pending2[0].id, "always_allow")
        assert resolved2.decision == "allow_once"
        assert svc.store.has_always_allow_rule(agent.id, session.id, "run_shell") is False

        await svc.drain(timeout_s=5.0)
        events = await svc.list_events(session.id)
        req_events = [e for e in events if e.kind == "approval_requested"]
        assert all(e.payload["guard_ms"] == APPROVAL_GUARD_MS for e in req_events)
        expected = "decisions=always_allow,allow_once"
        assert any(
            e.kind == "assistant_message" and e.payload["text"] == expected for e in events
        )
        assert len(approval_events) == 2
    finally:
        await svc.close()


@pytest.mark.asyncio
async def test_pause_steer_resume_and_stop_controls(tmp_path: Path) -> None:
    started = asyncio.Event()
    release = asyncio.Event()
    seen_steers: list[str] = []

    class _InteractiveAdapter:
        async def run_turn(self, request: TurnRequest, emit: Any) -> TurnResult:
            started.set()
            while not release.is_set() and not request.cancel_event.is_set():
                if request.drain_steers is not None:
                    seen_steers.extend(request.drain_steers())
                await asyncio.sleep(0.02)
            if request.cancel_event.is_set():
                return TurnResult(text="", tokens=0, cost_usd=0.0)
            delta = {"turn_id": request.turn_id, "delta": "ok"}
            await emit(RunnerStreamEvent("assistant_delta", delta))
            return TurnResult(text="ok", tokens=5, cost_usd=0.001)

    svc = _make_service(tmp_path, adapter=_InteractiveAdapter())
    try:
        _, session = await svc.create_agent(CreateAgentRequest(name="Steerable"))
        await svc.send_message(session.id, "long task")
        await asyncio.wait_for(started.wait(), timeout=2.0)
        assert svc.active_turn_count() == 1

        assert (await svc.control_session(session.id, "pause")).state == "rescheduled"
        await svc.control_session(session.id, "steer", text="focus on tests first")
        for _ in range(30):
            if seen_steers:
                break
            await asyncio.sleep(0.02)
        assert seen_steers == ["focus on tests first"]
        assert (await svc.control_session(session.id, "resume")).state == "running"
        assert (await svc.control_session(session.id, "stop")).state == "terminated"
        assert svc.active_turn_count() == 0

        events = await svc.list_events(session.id)
        assert any(e.kind == "steer_queued" and e.payload["applied"] is True for e in events)
    finally:
        release.set()
        await svc.close()


@pytest.mark.asyncio
async def test_retry_status_transitions_and_startup_crash_recovery(tmp_path: Path) -> None:
    class _FailingAdapter:
        def __init__(self, exc: Exception) -> None:
            self._exc = exc

        async def run_turn(self, _req: TurnRequest, _emit: Any) -> TurnResult:
            raise self._exc

    svc1 = _make_service(
        tmp_path / "retryable",
        adapter=_FailingAdapter(TimeoutError("upstream timed out")),
        max_retries=1,
        retry_delay_s=0.0,
    )
    try:
        _, s1 = await svc1.create_agent(CreateAgentRequest(name="Retryable"))
        await svc1.send_message(s1.id, "go")
        await svc1.drain(timeout_s=5.0)
        err_events = [e for e in await svc1.list_events(s1.id) if e.kind == "session_error"]
        assert [e.payload["retry_status"] for e in err_events] == ["retrying", "exhausted"]
        assert (await svc1.get_session(s1.id)).retry_status == "exhausted"
    finally:
        await svc1.close()

    svc2 = _make_service(
        tmp_path / "terminal",
        adapter=_FailingAdapter(PermissionError("permission denied")),
        max_retries=2,
        retry_delay_s=0.0,
    )
    try:
        _, s2 = await svc2.create_agent(CreateAgentRequest(name="Terminal"))
        await svc2.send_message(s2.id, "go")
        await svc2.drain(timeout_s=5.0)
        err2 = [e for e in await svc2.list_events(s2.id) if e.kind == "session_error"]
        assert [e.payload["retry_status"] for e in err2] == ["terminal"]
        assert err2[0].payload["recoverable"] is False
    finally:
        await svc2.close()

    db_path = tmp_path / "crash" / "agents.db"
    svc3 = _make_service(tmp_path / "crash")
    try:
        _, s3 = await svc3.create_agent(CreateAgentRequest(name="Crashable"))
        svc3.store.update_session(s3.id, state="running")
    finally:
        await svc3.close()

    svc_restarted = AgentsService(
        db_path=db_path,
        environment_provider=LocalWorkspaceProvider(base_root=tmp_path / "crash" / "workspaces"),
    )
    try:
        assert (await svc_restarted.get_session(s3.id)).state == "idle"
        notices = [e for e in await svc_restarted.list_events(s3.id) if e.kind == "system_notice"]
        assert any(e.payload.get("code") == "recovered_after_restart" for e in notices)
    finally:
        await svc_restarted.close()

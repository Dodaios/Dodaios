"""Unit and API tests for RunnerBridge, lazy route mounting, REST routes, and WS streaming."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from dodaios.agent_chat.runner_cli.plans import CLI_RUNNERS
from dodaios.agent_runtimes import RUNNER_RUNTIMES
from dodaios.agent_studio.atomic_io import sha256_bytes
from dodaios.agent_studio.environments import LocalWorkspaceProvider
from dodaios.agent_studio.models import EnvironmentConfig
from dodaios.agent_studio.runner_bridge import (
    RunnerBridge,
    RunnerStreamEvent,
    TurnRequest,
    TurnResult,
)
from dodaios.agent_studio.service import AgentsService
from dodaios.agent_studio.store import AgentStudioStore
from dodaios.core import control_key
from dodaios.core.bus import EventBus
from dodaios.ui.web import agents_routes
from dodaios.ui.web.missions_auth import register_token, reset_tokens
from dodaios.ui.web.server_parts.lazy_routes import (
    _LAZY_GROUP_SPECS,
    LazyRouteManager,
    LazyRouterGroup,
    _seed_app_state_defaults,
)
from dodaios.ui.web.surface_security import (
    COOKIE_NAME,
    SurfaceSecurity,
    reset_browser_login_required,
    reset_ws_tickets,
    set_browser_login_required,
)
from tests.fakes.fake_brain_manager import FakeBrainManager


class _ScriptedRouteAdapter:
    """Deterministic fake runner adapter for FastAPI route and WebSocket tests."""

    def __init__(self, *, require_approval: bool = False) -> None:
        self.require_approval = require_approval
        self.seen_prompts: list[str] = []

    async def run_turn(self, request: TurnRequest, emit: Any) -> TurnResult:
        self.seen_prompts.append(request.user_text)
        await emit(
            RunnerStreamEvent("thinking_delta", {"turn_id": request.turn_id, "delta": "Checking."})
        )
        if self.require_approval and request.request_tool_approval is not None:
            decision = await request.request_tool_approval(
                "call_route_1", "write_file", {"path": "notes.txt"}, "Write notes.txt"
            )
            if decision == "deny":
                return TurnResult(text="Action denied.", tokens=10, cost_usd=0.001)
        reply = f"Reply: {request.user_text}"
        await emit(
            RunnerStreamEvent("assistant_delta", {"turn_id": request.turn_id, "delta": reply})
        )
        return TurnResult(text=reply, tokens=24, cost_usd=0.004, step_count=1)


def _build_test_app(
    tmp_path: Path, *, adapter: Any | None = None
) -> tuple[FastAPI, AgentsService]:
    env = LocalWorkspaceProvider(base_root=tmp_path / "workspaces")
    store = AgentStudioStore(tmp_path / "agents.db")
    bridge = RunnerBridge(
        store=store,
        brain_getter=lambda: FakeBrainManager(),
        default_adapter=adapter or _ScriptedRouteAdapter(),
    )
    service = AgentsService(
        store=store,
        bus=EventBus(),
        runner_bridge=bridge,
        environment_provider=env,
        max_retries=0,
        retry_delay_s=0.0,
    )
    app = FastAPI()
    app.state.agents_service = service
    app.include_router(agents_routes.router)
    return app, service


# ---------------------------------------------------------------------------
# Multi-runner capability catalog & execution with injected fakes
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_runner_bridge_catalog_covers_brain_api_all_clis_and_acp(tmp_path: Path) -> None:
    store = AgentStudioStore(tmp_path / "agents.db")
    bridge = RunnerBridge(store=store, brain_getter=lambda: FakeBrainManager())
    try:
        runners = await bridge.list_runners()
        by_id = {r.id: r for r in runners}

        assert by_id["brain:default"].kind == "brain"
        assert by_id["brain:default"].available is True
        assert by_id["brain:default"].capabilities.cost_metering == "metered"
        assert any(r.kind == "api" for r in runners)
        for cli_name in CLI_RUNNERS:
            desc = by_id[f"cli:{cli_name}"]
            assert desc.kind == "cli"
            if not desc.available:
                assert desc.unavailable_reason
        for acp_name in RUNNER_RUNTIMES:
            desc = by_id[f"acp:{acp_name}"]
            assert desc.kind == "acp" and desc.capabilities.mid_run_steer is True
    finally:
        bridge.close()
        store.close()


@pytest.mark.asyncio
async def test_runner_bridge_runs_brain_turn_via_fake_brain_manager(tmp_path: Path) -> None:
    fake_brain = FakeBrainManager(reply="Hello from Jarvis", chunks=("Hello ", "from ", "Jarvis"))
    env = LocalWorkspaceProvider(base_root=tmp_path / "workspaces")
    store = AgentStudioStore(tmp_path / "agents.db")
    bridge = RunnerBridge(store=store, brain_getter=lambda: fake_brain)
    try:
        agent = store.create_agent(
            name="Brain Agent",
            description="Uses FakeBrainManager",
            instructions="Answer concisely.",
            runner_id="brain:default",
        )
        ws = env.prepare_session_workspace(agent.id, "ses_brain", EnvironmentConfig())
        session = store.create_session(
            agent.id, session_id="ses_brain", workspace_root=str(ws.root)
        )
        streamed: list[RunnerStreamEvent] = []

        async def collect(ev: RunnerStreamEvent) -> None:
            streamed.append(ev)

        req = TurnRequest(
            agent=agent,
            session=session,
            turn_id="trn_1",
            user_text="Summarize status",
            history=(),
            workspace=ws,
            cancel_event=asyncio.Event(),
        )
        result = await bridge.run_turn(req, collect)
        assert result.text == "Hello from Jarvis"
        assert result.tokens == 16 and result.cost_usd == pytest.approx(0.002)
        deltas = [ev.payload["delta"] for ev in streamed if ev.kind == "assistant_delta"]
        assert "".join(deltas) == "Hello from Jarvis" and len(fake_brain.calls) == 1
    finally:
        bridge.close()
        store.close()


@pytest.mark.asyncio
async def test_runner_bridge_forwards_cli_and_acp_events_and_owner_prefix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen_handles: list[tuple[str, str]] = []

    async def fake_run_cli_turn(
        handle: Any, prompt: str, runner_name: str, *, identity: bool = False
    ) -> str:
        seen_handles.append((runner_name, handle.session.session_id))
        await handle.emit({"kind": "reasoning_delta", "payload": {"delta": "Planning"}})
        await handle.emit(
            {"kind": "tool_start", "payload": {"call_id": "c1", "name": "read_file", "args": {}}}
        )
        assert await handle.request_approval("c1", "read_file", {}, "Read file") == "allow"
        await handle.emit(
            {"kind": "tool_result", "payload": {"call_id": "c1", "name": "read_file", "ok": True}}
        )
        await handle.emit({"kind": "text_delta", "payload": {"delta": f"Handled: {prompt}"}})
        usage = {"input_tokens": 10, "output_tokens": 5, "cost_usd": 0.003}
        await handle.emit({"kind": "turn_finished", "payload": {"status": "ok", "usage": usage}})
        return "vendor_ses_1"

    monkeypatch.setattr("dodaios.agent_chat.runner_cli.turn.run_cli_turn", fake_run_cli_turn)
    env = LocalWorkspaceProvider(base_root=tmp_path / "workspaces")
    store = AgentStudioStore(tmp_path / "agents.db")
    bridge = RunnerBridge(store=store)
    try:
        for runner_id, sid, prefix in (
            ("cli:custom-cli", "ses_cli", "ses_cli"),
            ("acp:openclaw-cli", "ses_acp", "agents:"),
        ):
            agent = store.create_agent(
                name=f"Agent {runner_id}", description="", instructions="Run.", runner_id=runner_id
            )
            ws = env.prepare_session_workspace(agent.id, sid, EnvironmentConfig())
            session = store.create_session(agent.id, session_id=sid, workspace_root=str(ws.root))
            events: list[RunnerStreamEvent] = []

            async def collect(
                ev: RunnerStreamEvent, sink: list[RunnerStreamEvent] = events
            ) -> None:
                sink.append(ev)

            async def approve(
                _call_id: str, _tool: str, _args: dict[str, Any], _summary: str
            ) -> Any:
                return "allow_once"

            res = await bridge.run_turn(
                TurnRequest(
                    agent=agent,
                    session=session,
                    turn_id="trn_x",
                    user_text="check",
                    history=(),
                    workspace=ws,
                    cancel_event=asyncio.Event(),
                    request_tool_approval=approve,
                ),
                collect,
            )
            assert res.text == "Handled: check" and res.tokens == 15
            assert res.cost_usd == pytest.approx(0.003) and res.vendor_session == "vendor_ses_1"
            assert {e.kind for e in events} >= {
                "thinking_delta",
                "tool_call",
                "tool_result",
                "assistant_delta",
            }
            assert seen_handles[-1][1].startswith(prefix)
    finally:
        bridge.close()
        store.close()


# ---------------------------------------------------------------------------
# Lazy route registration (zero boot-path import of dodaios.agent_studio)
# ---------------------------------------------------------------------------


def test_lazy_routes_registers_agents_group_and_seeds_state(tmp_path: Path) -> None:
    specs = [spec for spec in _LAZY_GROUP_SPECS if spec.name == "agents"]
    assert len(specs) == 1
    spec = specs[0]
    assert spec.prefixes == ("/api/agents",)
    assert spec.modules == (("dodaios.ui.web.agents_routes", "router"),)
    assert spec.priority >= 3

    app = FastAPI()
    fake_server = SimpleNamespace(
        cfg=SimpleNamespace(memory=SimpleNamespace(data_dir=str(tmp_path))),
        _build_society_runtime=lambda: None,
        _build_agent_chat_service=lambda: None,
        _mission_tool_approvals=None,
    )
    _seed_app_state_defaults(fake_server, app)
    assert app.state.agents_service is None

    mgr = LazyRouteManager(fake_server, app)
    group = LazyRouterGroup(spec, server=fake_server, app=app, manager=mgr)
    assert group.materialized is False
    assert group.matches({"type": "http", "path": "/api/agents/overview"})[0].name == "FULL"
    assert (
        group.matches({"type": "websocket", "path": "/api/agents/sessions/s1/ws"})[0].name
        == "FULL"
    )
    assert group.matches({"type": "http", "path": "/api/agent-chat/sessions"})[0].name == "NONE"


# ---------------------------------------------------------------------------
# End-to-end FastAPI TestClient: REST CRUD, versions, teams, messages, approvals
# ---------------------------------------------------------------------------


def test_rest_api_full_lifecycle_crud_versions_teams_and_approvals(tmp_path: Path) -> None:
    app, service = _build_test_app(tmp_path, adapter=_ScriptedRouteAdapter(require_approval=True))
    try:
        with TestClient(app) as client:
            ov = client.get("/api/agents/overview?days=7")
            assert ov.status_code == 200 and ov.json()["window_days"] == 7
            assert ov.json()["error_rate"] is None
            runners = client.get("/api/agents/runners").json()["runners"]
            assert any(r["id"] == "brain:default" for r in runners)
            assert len(client.get("/api/agents/templates").json()["templates"]) == 4

            created = client.post(
                "/api/agents", json={"template_id": "repo-maintainer", "name": "CI Helper"}
            )
            assert created.status_code == 200
            agent_id = created.json()["agent"]["id"]
            session_id = created.json()["session"]["id"]
            assert [a["id"] for a in client.get("/api/agents").json()["agents"]] == [agent_id]

            patched = client.patch(
                f"/api/agents/{agent_id}",
                json={"instructions": "Updated v2 instructions.", "change_note": "v2"},
            )
            assert patched.status_code == 200 and patched.json()["current_version"] == 2

            rolled = client.post(f"/api/agents/{agent_id}/rollback", json={"version": 1})
            assert rolled.status_code == 200 and rolled.json()["current_version"] == 3
            assert rolled.json()["instructions"] == created.json()["agent"]["instructions"]

            team_data = client.post("/api/agents/teams", json={"name": "Release Squad"}).json()
            assert len(team_data["agents"]) == 3
            assert team_data["hub_session"]["agent_id"] == team_data["team"]["hub_agent_id"]

            extra = client.post(f"/api/agents/{agent_id}/sessions", json={"title": "Follow-up"})
            assert extra.status_code == 200 and extra.json()["title"] == "Follow-up"
            assert len(client.get(f"/api/agents/{agent_id}/sessions").json()["sessions"]) == 2

            sent = client.post(
                f"/api/agents/sessions/{session_id}/messages", json={"text": "Write notes"}
            )
            assert sent.status_code == 200 and sent.json()["event"]["kind"] == "user_message"

            approval_id = ""
            for _ in range(40):
                bundle = client.get(f"/api/agents/sessions/{session_id}").json()
                if bundle["pending_approvals"]:
                    approval_id = bundle["pending_approvals"][0]["id"]
                    break
            assert approval_id, "expected pending approval from scripted adapter"

            resolved = client.post(
                f"/api/agents/sessions/{session_id}/approvals/{approval_id}",
                json={"decision": "allow_once"},
            )
            assert resolved.status_code == 200
            assert resolved.json()["approval"]["decision"] == "allow_once"
            assert (
                client.post(
                    f"/api/agents/sessions/{session_id}/approvals/{approval_id}",
                    json={"decision": "deny"},
                ).status_code
                == 409
            )
            assert (
                client.post(
                    f"/api/agents/sessions/{session_id}/approvals/apr_missing",
                    json={"decision": "deny"},
                ).status_code
                == 404
            )

            for action, expected_state in (
                ("pause", "rescheduled"),
                ("resume", "idle"),
                ("stop", "terminated"),
            ):
                ctrl = client.post(
                    f"/api/agents/sessions/{session_id}/control", json={"action": action}
                )
                assert ctrl.status_code == 200
                assert ctrl.json()["session"]["state"] == expected_state

            deleted = client.delete(f"/api/agents/{agent_id}")
            assert deleted.status_code == 200 and deleted.json() == {"deleted": True}
            assert client.get(f"/api/agents/{agent_id}").status_code == 404
    finally:
        asyncio.run(service.close())


# ---------------------------------------------------------------------------
# Multipart attachment staging, filename safety, and size ceiling
# ---------------------------------------------------------------------------


def test_multipart_attachment_staging_safety_and_size_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, service = _build_test_app(tmp_path)
    try:
        with TestClient(app) as client:
            sid = client.post("/api/agents", json={"name": "Upload Agent"}).json()["session"]["id"]
            payload = b"metric,value\nlatency,12\n"
            up = client.post(
                f"/api/agents/sessions/{sid}/attachments",
                files={"file": ("metrics.csv", payload, "text/csv")},
            )
            assert up.status_code == 200
            entry = up.json()
            assert entry["bucket"] == "uploads" and entry["rel_path"] == "uploads/metrics.csv"
            assert entry["size"] == len(payload) and entry["sha256"] == sha256_bytes(payload)

            arts = client.get(f"/api/agents/sessions/{sid}/artifacts").json()
            assert [a["name"] for a in arts["uploads"]] == ["metrics.csv"]
            assert arts["outputs"] == []

            bad = client.post(
                f"/api/agents/sessions/{sid}/attachments",
                files={"file": ("../escape.txt", b"nope", "text/plain")},
            )
            assert bad.status_code == 400

            monkeypatch.setattr(agents_routes, "DEFAULT_MAX_UPLOAD_BYTES", 8)
            huge = client.post(
                f"/api/agents/sessions/{sid}/attachments",
                files={"file": ("too_big.bin", b"0123456789", "application/octet-stream")},
            )
            assert huge.status_code == 413
    finally:
        asyncio.run(service.close())


# ---------------------------------------------------------------------------
# WebSocket ?after_seq= replay, live streaming & SurfaceSecurity WebKit ticket
# ---------------------------------------------------------------------------


@pytest.mark.no_auto_web_auth
def test_session_ws_after_seq_replay_live_stream_and_webkit_ticket_auth(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    base_url = "http://127.0.0.1:47821"
    headers = {"Host": "127.0.0.1:47821", "Origin": base_url}
    session_token = "agent-studio-ws-test-session-token"  # noqa: S105

    reset_tokens()
    reset_ws_tickets()
    register_token(session_token)
    set_browser_login_required(True)
    monkeypatch.setattr(control_key, "get_control_key", lambda: "jctl_test_key")

    app, service = _build_test_app(tmp_path)
    secured = SurfaceSecurity(cast(Any, app), vite_dev_url="http://localhost:5173")
    try:
        with TestClient(
            cast(Any, secured), base_url=base_url, client=("127.0.0.1", 50_000)
        ) as client:
            client.cookies.set(COOKIE_NAME, session_token)
            sid = client.post(
                "/api/agents", json={"name": "Stream Agent"}, headers=headers
            ).json()["session"]["id"]

            service.store.append_event(sid, "system_notice", {"message": "first"})
            service.store.append_event(sid, "system_notice", {"message": "second"})

            # 1. Cookie-less WS without ticket rejected 4401.
            client.cookies.clear()
            with pytest.raises(WebSocketDisconnect) as unauth_exc:
                with client.websocket_connect(
                    f"/api/agents/sessions/{sid}/ws?after_seq=0", headers=headers
                ) as ws:
                    ws.receive_json()
            assert unauth_exc.value.code == 4401

            # 2. Mint one-time WebKit ticket, clear cookies, replay seq > 1 + live stream!
            client.cookies.set(COOKIE_NAME, session_token)
            ticket = client.post("/api/ui/ws-ticket", headers=headers).json()["ticket"]
            client.cookies.clear()

            with client.websocket_connect(
                f"/api/agents/sessions/{sid}/ws?after_seq=1&ticket={ticket}", headers=headers
            ) as ws:
                replayed = ws.receive_json()
                assert replayed["seq"] == 2 and replayed["payload"]["message"] == "second"
                ws.send_json({"type": "ping"})
                assert ws.receive_json() == {"type": "pong"}

                live_ev = service.store.append_event(sid, "system_notice", {"message": "live-3"})
                service._broker.publish(live_ev)
                streamed = ws.receive_json()
                assert streamed["seq"] == 3 and streamed["payload"]["message"] == "live-3"
            assert service._broker.subscriber_count(sid) == 0

            # 3. Single-use ticket replay fails 4401; bad after_seq -> 4400; missing -> 4404.
            with pytest.raises(WebSocketDisconnect) as replay_exc:
                with client.websocket_connect(
                    f"/api/agents/sessions/{sid}/ws?after_seq=0&ticket={ticket}", headers=headers
                ) as ws:
                    ws.receive_json()
            assert replay_exc.value.code == 4401

            client.cookies.set(COOKIE_NAME, session_token)
            t_bad = client.post("/api/ui/ws-ticket", headers=headers).json()["ticket"]
            t_404 = client.post("/api/ui/ws-ticket", headers=headers).json()["ticket"]
            client.cookies.clear()
            for url, expected_code in (
                (f"/api/agents/sessions/{sid}/ws?after_seq=-5&ticket={t_bad}", 4400),
                (f"/api/agents/sessions/ses_nope/ws?after_seq=0&ticket={t_404}", 4404),
            ):
                with pytest.raises(WebSocketDisconnect) as err_exc:
                    with client.websocket_connect(url, headers=headers) as ws:
                        ws.receive_json()
                assert err_exc.value.code == expected_code
    finally:
        reset_tokens()
        reset_ws_tickets()
        reset_browser_login_required()
        asyncio.run(service.close())

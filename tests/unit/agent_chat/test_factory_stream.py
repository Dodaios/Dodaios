"""Tests for ``WS /api/agent-chat/factory/stream`` real-time telemetry."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.ui.web.agent_chat_routes import factory, router
from tests.fakes.factory_orders import normal_run, replay


def _make_app(tmp_path: Path) -> tuple[FastAPI, AgentChatStore, AgentChatService, TestClient]:
    factory._TRACKERS = factory._Trackers()  # noqa: SLF001
    store = AgentChatStore(":memory:")
    service = AgentChatService(store)
    app = FastAPI()
    app.include_router(router)
    app.state.agent_chat = service
    return app, store, service, TestClient(app)


def test_factory_stream_hydrates_snapshot_and_streams_live_events(tmp_path: Path) -> None:
    _, store, service, client = _make_app(tmp_path)
    folder = tmp_path / "repo"
    folder.mkdir()

    coding = store.create_session(
        provider="codex", model="m", effort="", cwd=str(folder), title="Core"
    )
    replay(store, coding.session_id, normal_run())
    jarvis = store.create_session(
        provider="codex", model="m", effort="", cwd=str(folder), surface="jarvis", title="Assistant"
    )

    with client.websocket_connect("/api/agent-chat/factory/stream?limit=8") as ws:
        snap = ws.receive_json()
        assert snap["type"] == "snapshot"
        assert [o["session_id"] for o in snap["orders"]] == [coding.session_id]

        # Events from non-coding surfaces are ignored by the Factory stream.
        service._deliver_event(  # noqa: SLF001
            jarvis.session_id, make_event("text_delta", {"turn_id": "t0", "text": "hidden"})
        )

        # Live token delta arrives immediately for the coding thread.
        service._deliver_event(  # noqa: SLF001
            coding.session_id,
            make_event("text_delta", {"turn_id": "t2", "text": "export const ok = true;"}),
        )
        tok = ws.receive_json()
        assert tok["type"] == "live"
        assert tok["kind"] == "token"
        assert tok["session_id"] == coding.session_id
        assert tok["text"] == "export const ok = true;"

        # Read tool call maps to category "read" with target path.
        service._deliver_event(  # noqa: SLF001
            coding.session_id,
            make_event(
                "tool_call",
                {
                    "turn_id": "t2",
                    "call_id": "c-read",
                    "name": "view_file",
                    "input": {"AbsolutePath": "src/app.ts"},
                },
            ),
        )
        rd = ws.receive_json()
        assert rd["kind"] == "tool_start"
        assert rd["category"] == "read"
        assert rd["path"] == "src/app.ts"

        # Edit tool call across any runner extracts real added/deleted lines.
        service._deliver_event(  # noqa: SLF001
            coding.session_id,
            make_event(
                "tool_call",
                {
                    "turn_id": "t2",
                    "call_id": "c-edit",
                    "name": "replace_file_content",
                    "input": {
                        "TargetFile": "src/app.ts",
                        "TargetContent": "const old = 1;",
                        "ReplacementContent": "const ok = true;\nreturn ok;",
                    },
                },
            ),
        )
        ed = ws.receive_json()
        assert ed["kind"] == "tool_start"
        assert ed["category"] == "edit"
        assert ed["path"] == "src/app.ts"
        assert ed["lines"] == [
            {"op": "del", "text": "const old = 1;"},
            {"op": "add", "text": "const ok = true;"},
            {"op": "add", "text": "return ok;"},
        ]

        # Verification command maps to category "check" with its check_type.
        service._deliver_event(  # noqa: SLF001
            coding.session_id,
            make_event(
                "tool_call",
                {
                    "turn_id": "t2",
                    "call_id": "c-chk",
                    "name": "Bash",
                    "input": {"command": "pytest -q"},
                },
            ),
        )
        chk = ws.receive_json()
        assert chk["kind"] == "tool_start"
        assert chk["category"] == "check"
        assert chk["check_type"] == "test"

        # Sub-agent spawn deploys a specialist robot in the Factory.
        service._deliver_event(  # noqa: SLF001
            coding.session_id,
            make_event(
                "subagent_started",
                {
                    "turn_id": "t2",
                    "agent_id": "sub-1",
                    "description": "Audit shaders",
                    "agent_type": "research",
                },
            ),
        )
        sub = ws.receive_json()
        assert sub["kind"] == "subagent"
        assert sub["phase"] == "started"
        assert sub["agent_id"] == "sub-1"
        assert sub["description"] == "Audit shaders"

        # Approval / question closes the human-in-the-loop gate and sends an order_update.
        service._deliver_event(  # noqa: SLF001
            coding.session_id,
            make_event(
                "approval_required",
                {"turn_id": "t2", "approval_id": "a1", "summary": "Run deployment"},
            ),
        )
        gate = ws.receive_json()
        assert gate["kind"] == "gate"
        assert gate["open"] is False
        upd = ws.receive_json()
        assert upd["type"] == "order_update"
        assert upd["order"]["session_id"] == coding.session_id

    # Listener is cleanly removed after disconnect.
    assert len(getattr(service, "_event_listeners", [])) == 0

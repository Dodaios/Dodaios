"""Context-window telemetry across ACP (Devin/Hermes) and Antigravity (agy) runners."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agent_chat import context_window
from dodaios.agent_chat.runner_cli.agy import _AgyState, translate_agy_line
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.agent_runtimes.acp import AcpTurn
from dodaios.ui.web.agent_chat_routes import router


class _FakeIO:
    def __init__(self) -> None:
        self.written: list[dict[str, Any]] = []
        self.events: list[dict[str, Any]] = []

    async def write(self, frame: dict[str, Any]) -> None:
        self.written.append(frame)

    async def emit(self, event: dict[str, Any]) -> None:
        self.events.append(event)

    async def ask(self, *_a: Any) -> str:
        return "deny"


async def test_acp_usage_update_emits_live_and_persisted_context_usage() -> None:
    io = _FakeIO()
    turn = AcpTurn(turn_id="t1", cwd="", prompt_text="hello")
    await turn.on_message(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "result": {
                "sessionId": "s1",
                "configOptions": [
                    {
                        "id": "model",
                        "category": "model",
                        "type": "select",
                        "currentValue": "swe-2-1",
                    }
                ],
            },
        },
        io,
    )
    # Standard ACP usage_update with used + size directly.
    await turn.on_message(
        {
            "jsonrpc": "2.0",
            "method": "session/update",
            "params": {
                "update": {
                    "sessionUpdate": "usage_update",
                    "used": 42_000,
                    "size": 250_000,
                }
            },
        },
        io,
    )
    deltas = [e for e in io.events if e["kind"] == "usage_delta"]
    assert len(deltas) == 1
    assert deltas[0]["payload"]["context"] == {
        "used": 42_000,
        "window": 250_000,
        "model": "swe-2-1",
    }

    # Prompt result finishes and persists one context_usage event.
    await turn.on_message(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "result": {
                "stopReason": "end_turn",
                "usage": {
                    "inputTokens": 114_439,
                    "cachedReadTokens": 114_176,
                    "outputTokens": 133,
                },
            },
        },
        io,
    )
    ctx_events = [e for e in io.events if e["kind"] == "context_usage"]
    assert len(ctx_events) == 1
    # The usage_update is a single-step reading; prompt usage is turn-cumulative.
    assert ctx_events[0]["payload"]["used"] == 42_000
    assert ctx_events[0]["payload"]["window"] == 250_000
    assert ctx_events[0]["payload"]["model"] == "swe-2-1"


def test_agy_step_usage_emits_live_and_persisted_context_without_cumulative_sum() -> None:
    st = _AgyState(turn_id="t-agy", context_model="gemini-4-neon")
    # Tool step finishes with per-step usage.
    events = translate_agy_line(
        {
            "event": "step_update",
            "step_update": {
                "step_index": 1,
                "state": "DONE",
                "step_type": "tool",
                "tool_name": "read_file",
                "tool_info": {"name": "read_file", "parameters": {}, "output": "ok"},
                "usage": {
                    "input_tokens": 20_000,
                    "cache_read_tokens": 100_000,
                    "output_tokens": 500,
                },
            },
        },
        st,
    )
    deltas = [e for e in events if e["kind"] == "usage_delta"]
    assert len(deltas) == 1
    assert deltas[0]["payload"]["context"] == {
        "used": 120_500,
        "window": 1_000_000,
        "model": "gemini-4-neon",
    }

    # Final result carries a huge cumulative session sum: must keep the single-step reading.
    end_events = translate_agy_line(
        {
            "event": "result",
            "result": {
                "status": "SUCCESS",
                "usage": {
                    "input_tokens": 2_100_000,
                    "cache_read_tokens": 35_000_000,
                    "output_tokens": 120_000,
                    "total_tokens": 2_220_000,
                },
            },
        },
        st,
    )
    ctx_events = [e for e in end_events if e["kind"] == "context_usage"]
    assert len(ctx_events) == 1
    assert ctx_events[0]["payload"]["used"] == 120_500
    assert ctx_events[0]["payload"]["window"] == 1_000_000


def test_context_route_serves_devin_and_agy_from_events_and_flags_no_breakdown(
    tmp_path: Path,
) -> None:
    app = FastAPI()
    app.include_router(router)
    store = AgentChatStore(tmp_path / "chat.db")
    app.state.agent_chat = AgentChatService(store, default_cwd=lambda: str(tmp_path))

    agy_session = store.create_session(
        provider="antigravity", model="gemini-4-neon", effort="high", cwd=str(tmp_path)
    )
    store.append_event(
        agy_session.session_id,
        {
            "kind": "context_usage",
            "payload": {
                "turn_id": "t1",
                "used": 150_000,
                "window": 1_000_000,
                "model": "gemini-4-neon",
            },
        },
    )

    # Older Devin thread with only turn_finished usage still produces a reading for known model.
    devin_session = store.create_session(
        provider="devin", model="swe-2.1", effort="", cwd=str(tmp_path)
    )
    store.append_event(
        devin_session.session_id,
        {
            "kind": "turn_finished",
            "payload": {
                "turn_id": "t2",
                "status": "done",
                "usage": {
                    "input_tokens": 80_000,
                    "cached_input_tokens": 75_000,
                    "output_tokens": 500,
                },
            },
        },
    )

    api_session = store.create_session(
        provider="openai", model="gpt-5", effort="", cwd=str(tmp_path)
    )

    with TestClient(app) as client:
        agy_res = client.get(f"/api/agent-chat/sessions/{agy_session.session_id}/context").json()
        assert agy_res == {
            "supported": True,
            "breakdown_supported": False,
            "reading": {"used": 150_000, "window": 1_000_000, "model": "gemini-4-neon"},
            "breakdown": None,
        }

        devin_res = client.get(
            f"/api/agent-chat/sessions/{devin_session.session_id}/context"
        ).json()
        assert devin_res == {
            "supported": True,
            "breakdown_supported": False,
            "reading": {"used": 80_500, "window": 200_000, "model": "swe-2.1"},
            "breakdown": None,
        }

        api_res = client.get(f"/api/agent-chat/sessions/{api_session.session_id}/context").json()
        assert api_res["supported"] is True

    assert context_window.published_window("adaptive") is None

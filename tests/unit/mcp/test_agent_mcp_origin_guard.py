"""An MCP token must pass the CSRF guard — on the MCP path, and nowhere else.

This is a regression test for a bug that every other test missed, because
every other test mounts the ASGI app directly and never sees the guard.

What happened live: the guard treats cookie- and open-access requests as
browser-shaped and demands an Origin header on POST, exempting Bearer
credentials it recognises. It recognised the control key and session tokens —
not MCP tokens. So a paired client, which sends a Bearer and never an Origin,
was rejected 403 "Untrusted Origin header" on every call. All unit tests were
green; the feature did not work at all.

The fix had to stay narrow. The desktop UI routes (`/api/settings/*`) are NOT
key-gated — they rely on this guard for authentication — so a token accepted
app-wide would have opened them. The second test below is the one that keeps
it narrow.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.ui.web.mcp_server_routes import build_mcp_asgi_app
from dodaios.ui.web.surface_security import SurfaceSecurity

_MCP_HEADERS = {"Accept": "application/json, text/event-stream"}
_INIT = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "0"},
    },
}


@pytest.fixture
def guarded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """The MCP surface behind the real guard, plus a token store of our own."""
    from dodaios.mcp.agents import tokens

    store = tokens.TokenStore(tmp_path / "mcp_tokens.json")
    monkeypatch.setattr(tokens, "_store", store)

    app = FastAPI()
    app.mount("/api/control/mcp", build_mcp_asgi_app())

    @app.post("/api/settings/danger")
    def _settings() -> dict[str, str]:
        """Stands in for a same-origin UI route: no key gate of its own."""
        return {"changed": "yes"}

    # A control key this process will not accept, so only the token is in play.
    guard = SurfaceSecurity(app, control_key_validator=lambda token: False)
    return TestClient(guard), store


def test_a_token_passes_the_guard_without_an_origin(guarded) -> None:
    """A CLI client sends a Bearer and no Origin — that must be enough."""
    client, store = guarded
    _token, secret = store.issue(name="Claude Desktop", scope="work")

    answer = client.post(
        "/api/control/mcp/agents",
        headers={**_MCP_HEADERS, "Authorization": f"Bearer {secret}"},
        json=_INIT,
    )

    assert answer.status_code == 200, answer.text
    assert answer.json()["result"]["serverInfo"]["name"] == "jarvis-agents"


def test_a_token_opens_nothing_but_the_mcp_path(guarded) -> None:
    """The narrow part of the fix: UI routes rely on this guard, not on a key."""
    client, store = guarded
    _token, secret = store.issue(name="Nosy client", scope="full")

    answer = client.post(
        "/api/settings/danger",
        headers={"Authorization": f"Bearer {secret}"},
        json={},
    )

    assert answer.status_code in (401, 403), (
        "an MCP token must not authenticate anything outside the agent surface"
    )
    assert answer.json().get("changed") != "yes"


def test_a_revoked_token_stops_passing_the_guard(guarded) -> None:
    client, store = guarded
    token, secret = store.issue(name="Retired laptop", scope="work")
    store.revoke(token.token_id)

    answer = client.post(
        "/api/control/mcp/agents",
        headers={**_MCP_HEADERS, "Authorization": f"Bearer {secret}"},
        json=_INIT,
    )

    assert answer.status_code in (401, 403)


def test_a_made_up_token_does_not_pass(guarded) -> None:
    client, _store = guarded

    answer = client.post(
        "/api/control/mcp/agents",
        headers={**_MCP_HEADERS, "Authorization": "Bearer jarvis_mcp_deadbeef_nonsense"},
        json=_INIT,
    )

    assert answer.status_code in (401, 403)


def test_a_foreign_origin_is_still_refused_with_a_valid_token(guarded) -> None:
    """The token exempts a request from NEEDING an Origin, not from having a bad one."""
    client, store = guarded
    _token, secret = store.issue(name="Attacked client", scope="work")

    answer = client.post(
        "/api/control/mcp/agents",
        headers={
            **_MCP_HEADERS,
            "Authorization": f"Bearer {secret}",
            "Origin": "http://evil.example",
        },
        json=_INIT,
    )

    assert answer.status_code == 403


def test_the_key_of_a_turn_opens_its_tools_while_it_runs_and_nothing_else(
    guarded, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It lies in the project folder, where an agent may commit it."""
    from dodaios.agent_chat import tool_context
    from dodaios.core import control_key
    from dodaios.core.protocols import ChatTurn, current_chat_turn

    client, _store = guarded
    monkeypatch.setattr(control_key, "get_control_key", lambda: "made-up-control-key")
    key = control_key.turn_key("made-up-control-key", "sess-1", "t1")

    def status(path: str = "/api/control/mcp/", session: str = "sess-1", bearer: str = key) -> int:
        headers = {
            **_MCP_HEADERS,
            "Authorization": f"Bearer {bearer}",
            "X-Jarvis-Chat-Session": session,
        }
        return client.post(path, headers=headers, json=_INIT).status_code

    def running(turn_id: str) -> Any:
        token = current_chat_turn.set(ChatTurn("sess-1", turn_id, "hi", True, "", span_id=turn_id))
        try:
            return tool_context.register_turn("sess-1")
        finally:
            current_chat_turn.reset(token)

    assert status() == 401, "no turn runs yet"
    context = running("t1")
    try:
        assert status() == 200
        assert status(session="sess-2") == 401
        assert status(bearer=key[:-1] + ("0" if key[-1] != "0" else "1")) in (401, 403)
        for path in ("/api/control/mcp/agents", "/api/settings/danger"):
            assert status(path) in (401, 403), path
    finally:
        tool_context.unregister_turn("sess-1", context)
    later = running("t2")
    try:
        assert status() == 401, "the chat runs another turn now"
    finally:
        tool_context.unregister_turn("sess-1", later)

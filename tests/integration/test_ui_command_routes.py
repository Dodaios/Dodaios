"""``/api/ui/open`` and ``/api/ui/layout`` against the real server and a connected window."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.core.bus import EventBus
from dodaios.core.config import JarvisConfig
from dodaios.ui.web.server import WebServer


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    cfg = JarvisConfig()
    cfg.ui.dev_mode = True
    app = WebServer(cfg, bus=EventBus()).app
    store = AgentChatStore(tmp_path / "chat.sqlite")
    app.state.agent_chat = AgentChatService(store, default_cwd=lambda: str(tmp_path))
    # One event loop for the socket and the requests, as in the running app.
    with TestClient(app) as http:
        yield http


def _chat(client: TestClient, surface: str) -> str:
    return client.app.state.agent_chat.store.create_session(  # type: ignore[attr-defined]
        provider="claude", model="", effort="", cwd="", surface=surface
    ).session_id


def _seen(client: TestClient, path: str, body: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """What one open window receives for the request: the event's name and payload."""
    with client.websocket_connect("/ws") as window:
        assert window.receive_json()["type"] == "welcome"
        answer = client.post(path, json=body)
        assert answer.status_code == 200, answer.text
        assert answer.json() == {"ok": True, "windows": 1}
        while True:
            frame = window.receive_json()
            if frame.get("event_name") in ("UiCommand", "NavigateSidebar"):
                return frame["event_name"], frame["payload"]


def test_a_layout_request_reaches_the_window_with_only_the_named_fields(client: TestClient) -> None:
    name, payload = _seen(client, "/api/ui/layout", {"sidebar": "hidden", "side_panel": "changes"})
    assert name == "UiCommand"
    assert payload == {
        "kind": "layout",
        "args": {"sidebar": "hidden", "side_panel": "changes"},
    }


def test_open_goes_to_a_page_and_to_a_chat_where_it_belongs(client: TestClient) -> None:
    def went(body: dict[str, Any]) -> tuple[str, str, str]:
        name, payload = _seen(client, "/api/ui/open", body)
        assert name == "NavigateSidebar"
        return payload["section"], payload["target"], payload["target_id"]

    coding, own = _chat(client, "agent"), _chat(client, "jarvis")
    assert went({"page": "designs"}) == ("designs", "", "")
    assert went({"chat": coding}) == ("agentic-ide", "thread", coding)
    assert went({"chat": own}) == ("chats", "chat", own)


@pytest.mark.parametrize(
    "body",
    [
        {"file": "/work/notes.md"},
        {"settings": "wake-word"},
        {"workspace": "w1"},
        {"new_chat_in": "p1"},
        {"page": "memory", "beside": True},
    ],
)
def test_the_window_carries_out_every_other_target(
    client: TestClient, body: dict[str, Any]
) -> None:
    name, payload = _seen(client, "/api/ui/open", body)
    assert (name, payload) == ("UiCommand", {"kind": "open", "args": {"beside": False, **body}})


def test_what_cannot_be_shown_is_refused_and_sends_nothing(client: TestClient) -> None:
    own, side = _chat(client, "jarvis"), _chat(client, "side")
    refused = {
        422: [
            {},
            {"page": "designs", "chat": own},
            {"page": "nowhere"},
            {"chat": own, "beside": True},
            {"file": "/work/notes.md", "beside": True},
        ],
        404: [{"chat": "no-such-chat"}, {"chat": side}],
    }
    for status, bodies in refused.items():
        for body in bodies:
            assert client.post("/api/ui/open", json=body).status_code == status, body
    for layout in ({}, {"sidebar": "toggle"}, {"sidebar": "hidden", "sidebra": "shown"}):
        assert client.post("/api/ui/layout", json=layout).status_code == 422, layout


def test_without_a_window_to_arrange_the_answer_says_so(client: TestClient) -> None:
    def nobody_there() -> None:
        for path, body in (("open", {"page": "designs"}), ("layout", {"sidebar": "hidden"})):
            answer = client.post(f"/api/ui/{path}", json=body)
            assert answer.status_code == 409
            assert "No app window is open" in answer.json()["detail"]

    nobody_there()
    # A detached window shows one page and ignores both.
    with client.websocket_connect("/ws?solo=1") as detached:
        assert detached.receive_json()["type"] == "welcome"
        nobody_there()

"""Active Agentic-IDE view persistence and default agent spawn routing."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agentic_ide import chat_threads, creation_claims, ui_prefs
from dodaios.ui.web.agentic_ide_view_routes import router


@pytest.fixture
def client() -> TestClient:
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_ide_view_defaults_to_chat_and_round_trips_via_route(client: TestClient) -> None:
    """Active IDE view defaults to chat and persists across GET/PUT calls."""
    assert ui_prefs.ide_view() == "chat"
    assert client.get("/api/agentic-ide/ide-view").json() == {"ok": True, "view": "chat"}

    res = client.put("/api/agentic-ide/ide-view", json={"view": "grid"})
    assert res.status_code == 200
    assert res.json() == {"ok": True, "view": "grid"}
    assert ui_prefs.ide_view() == "grid"
    assert client.get("/api/agentic-ide/ide-view").json() == {"ok": True, "view": "grid"}


def test_spawn_mode_follows_active_ide_view_unless_explicit() -> None:
    """Dodaios agents spawn in whichever view the user is currently using or used last."""
    assert chat_threads.spawn_mode(None) == "chat"
    assert chat_threads.spawn_mode("grid") == "grid"

    ui_prefs.set_ide_view("grid")
    assert chat_threads.spawn_mode(None) == "grid"
    assert chat_threads.spawn_mode("") == "grid"
    assert chat_threads.spawn_mode("chat") == "chat"
    assert creation_claims._arguments({"cli": "claude"}) == creation_claims._arguments(
        {"cli": "claude", "mode": "grid"}
    )
    assert creation_claims._arguments({"cli": "claude", "mode": "chat"}).get("mode") == "chat"

    ui_prefs.set_ide_view("chat")
    assert chat_threads.spawn_mode(None) == "chat"
    assert chat_threads.spawn_mode("grid") == "grid"

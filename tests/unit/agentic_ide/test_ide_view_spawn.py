"""Active Agentic-IDE view (Chat vs Grid) determines where Dodaios spawns new agents."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agentic_ide import creation_claims, ui_prefs
from dodaios.agentic_ide.chat_threads import default_spawn_mode, spawn_mode
from dodaios.core.workspace_view import VIEW_CHAT, VIEW_GRID
from dodaios.ui.web.agentic_ide_view_routes import router as view_router


@pytest.fixture(autouse=True)
def _isolated_prefs(tmp_path, monkeypatch):
    monkeypatch.setattr(ui_prefs, "_store_path", lambda: tmp_path / "ui_prefs.json")
    ui_prefs.reset()
    yield
    ui_prefs.reset()


def test_default_spawn_mode_follows_live_and_remembered_ide_view():
    assert default_spawn_mode() == VIEW_CHAT
    assert spawn_mode(None) == VIEW_CHAT
    assert ui_prefs.ide_view_state() == {"view": VIEW_CHAT, "on_screen": False, "source": "default"}

    ui_prefs.set_ide_view(VIEW_GRID, on_screen=True)
    assert default_spawn_mode() == VIEW_GRID
    assert spawn_mode(None) == VIEW_GRID
    assert spawn_mode("") == VIEW_GRID
    assert ui_prefs.ide_view_state() == {"view": VIEW_GRID, "on_screen": True, "source": "live"}

    # Leaving the IDE keeps the last-used view remembered for agent spawns.
    ui_prefs.set_ide_view(VIEW_GRID, on_screen=False)
    assert default_spawn_mode() == VIEW_GRID
    assert ui_prefs.ide_view_state() == {
        "view": VIEW_GRID,
        "on_screen": False,
        "source": "remembered",
    }

    # Explicit request always overrides the active view.
    assert spawn_mode(VIEW_CHAT) == VIEW_CHAT
    assert spawn_mode("thread") == VIEW_CHAT

    ui_prefs.set_ide_view("threads", on_screen=True)
    assert default_spawn_mode() == VIEW_CHAT
    assert spawn_mode(None) == VIEW_CHAT
    assert spawn_mode(VIEW_GRID) == VIEW_GRID
    assert spawn_mode("pane") == VIEW_GRID


def test_creation_claims_normalizes_against_active_default_mode():
    ui_prefs.set_ide_view(VIEW_GRID, on_screen=True)
    assert creation_claims._arguments({"cli": "claude", "mode": VIEW_GRID}) == {"cli": "claude"}
    assert creation_claims._arguments({"cli": "claude", "mode": VIEW_CHAT}) == {
        "cli": "claude",
        "mode": VIEW_CHAT,
    }


def test_ide_view_route_round_trip_and_validation():
    app = FastAPI()
    app.include_router(view_router)
    client = TestClient(app)

    assert client.get("/api/agentic-ide/ide-view").json() == {
        "view": VIEW_CHAT,
        "on_screen": False,
        "source": "default",
    }

    res = client.put("/api/agentic-ide/ide-view", json={"view": VIEW_GRID, "on_screen": True})
    assert res.status_code == 200
    assert res.json() == {"ok": True, "view": VIEW_GRID, "on_screen": True, "source": "live"}
    assert client.get("/api/agentic-ide/ide-view").json() == {
        "view": VIEW_GRID,
        "on_screen": True,
        "source": "live",
    }

    res_away = client.put("/api/agentic-ide/ide-view", json={"view": VIEW_GRID, "on_screen": False})
    assert res_away.status_code == 200
    assert res_away.json()["source"] == "remembered"

    res_alias = client.put("/api/agentic-ide/ide-view", json={"view": "threads", "on_screen": True})
    assert res_alias.status_code == 200
    assert res_alias.json()["view"] == VIEW_CHAT

    bad = client.put("/api/agentic-ide/ide-view", json={"view": "kanban"})
    assert bad.status_code == 422

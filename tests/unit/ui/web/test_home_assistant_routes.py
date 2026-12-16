from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.ui.web import home_assistant_routes


class _Tool:
    def __init__(self, *, success: bool = True) -> None:
        self.args: dict[str, Any] | None = None
        self.success = success

    async def execute(self, args: dict[str, Any], _context: Any) -> SimpleNamespace:
        self.args = args
        return SimpleNamespace(
            success=self.success,
            error="Home Assistant is not connected" if not self.success else None,
            output={
                "entities": [{"entity_id": "light.desk", "state": "on"}],
                "total": 61,
                "returned": 1,
            },
        )


def _client(monkeypatch: pytest.MonkeyPatch, tool: _Tool) -> TestClient:
    app = FastAPI()
    app.include_router(home_assistant_routes.router)
    monkeypatch.setattr(home_assistant_routes, "_home_assistant_tool", lambda: tool)
    return TestClient(app)


def test_lists_entities_only_after_explicit_read_request(monkeypatch: pytest.MonkeyPatch) -> None:
    tool = _Tool()
    response = _client(monkeypatch, tool).get(
        "/api/marketplace/plugins/home_assistant/entities",
        params={"domain_filter": "light", "offset": 60},
    )

    assert response.status_code == 200
    assert response.json() == {
        "success": True,
        "entities": [{"entity_id": "light.desk", "state": "on"}],
        "total": 61,
        "returned": 1,
    }
    assert tool.args == {
        "action": "list_entities",
        "domain_filter": "light",
        "offset": 60,
    }


def test_reports_disconnected_home_assistant_without_fallback_data(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    response = _client(monkeypatch, _Tool(success=False)).get(
        "/api/marketplace/plugins/home_assistant/entities"
    )

    assert response.status_code == 503
    assert response.json()["detail"] == "Home Assistant is not connected"


def test_rejects_invalid_domain_and_negative_offset(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client(monkeypatch, _Tool())

    assert client.get(
        "/api/marketplace/plugins/home_assistant/entities",
        params={"domain_filter": "light/door"},
    ).status_code == 422
    assert client.get(
        "/api/marketplace/plugins/home_assistant/entities",
        params={"offset": -1},
    ).status_code == 422

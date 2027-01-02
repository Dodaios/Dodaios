"""Tests for Home Activity Computer-Use runs endpoints (`/api/cu/runs`)."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.control import CancelToken
from dodaios.harness import cu_run_registry as reg
from dodaios.ui.web.computer_use_routes import cu_runs_router


@pytest.fixture(autouse=True)
def _clean_registry():
    reg.clear_runs()
    yield
    reg.clear_runs()


@pytest.fixture
def app() -> FastAPI:
    app = FastAPI()
    app.include_router(cu_runs_router)
    return app


def test_list_cu_runs_orders_active_first_and_marks_stoppable(app: FastAPI) -> None:
    reg.register_run("done-new", "finished newest", CancelToken(), source="api")
    reg.finish_run("done-new", "finished", exit_code=0)

    reg.register_run("active-old", "running task", CancelToken(), source="voice")
    reg._RUNS["active-old"].started_at -= 50
    reg.mark_running("active-old")

    with TestClient(app) as client:
        resp = client.get("/api/cu/runs")

    assert resp.status_code == 200
    body = resp.json()
    assert body["active"] == 1
    assert body["total"] == 2
    assert [r["run_id"] for r in body["runs"]] == ["active-old", "done-new"]
    assert body["runs"][0]["stoppable"] is True
    assert body["runs"][1]["stoppable"] is False


def test_stop_cu_run_is_idempotent_for_active_and_terminal_runs(app: FastAPI) -> None:
    token = CancelToken()
    reg.register_run("run-1", "open settings", token, source="api")
    reg.mark_running("run-1")

    with TestClient(app) as client:
        first = client.post("/api/cu/runs/run-1/stop")
        second = client.post("/api/cu/runs/run-1/stop")

    assert first.status_code == 200
    assert first.json()["stopped"] is True
    assert first.json()["newly_stopped"] is True
    assert token.is_cancelled()
    assert token.reason == "home_stop"

    # Calling stop a second time is idempotent (200 OK).
    assert second.status_code == 200
    assert second.json()["already_stopped"] is True

    # Already-terminal runs also answer 200 idempotently.
    reg.finish_run("run-1", "cancelled", exit_code=130)
    with TestClient(app) as client:
        after_finish = client.post("/api/cu/runs/run-1/stop")
    assert after_finish.status_code == 200
    assert after_finish.json()["status"] == "cancelled"
    assert after_finish.json()["already_stopped"] is True


def test_stop_before_token_attached_cancels_when_harness_registers(app: FastAPI) -> None:
    reg.register_run("queued-1", "open calc", token=None, source="api")
    with TestClient(app) as client:
        resp = client.post("/api/cu/runs/queued-1/stop")
    assert resp.status_code == 200
    assert resp.json()["stopped"] is True

    # When the harness starts and attaches its live CancelToken, it is cancelled immediately.
    live_token = CancelToken()
    reg.register_run("queued-1", "open calc", token=live_token, source="api")
    assert live_token.is_cancelled()
    assert live_token.reason == "home_stop"


def test_stop_unknown_run_returns_404_and_route_declares_danger_flag(app: FastAPI) -> None:
    with TestClient(app) as client:
        resp = client.post("/api/cu/runs/does-not-exist/stop")
        spec: dict[str, Any] = client.get("/openapi.json").json()
    assert resp.status_code == 404
    assert spec["paths"]["/api/cu/runs/{run_id}/stop"]["post"]["x-jarvis-dangerous"] is True

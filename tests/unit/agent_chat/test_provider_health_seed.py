"""The provider-health sweep is kept across a restart.

A sweep starts every coding CLI to read its login. It ran once per chat
surface right after each start; the first read of a start now answers with
the rows the last run saved, and this run's own sweep follows later.
"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import dodaios.ui.web.agent_chat_routes as routes
from dodaios.agent_chat.catalog import rows_for
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.ui.web.agent_chat_routes import catalog, health_seed, router


def _app(tmp_path: Path, *, seeded: bool = True) -> FastAPI:
    app = FastAPI()
    app.include_router(router)
    app.state.agent_chat = None
    app.state.agent_chat_factory = lambda: AgentChatService(
        AgentChatStore(tmp_path / "db.sqlite"), default_cwd=lambda: str(tmp_path)
    )
    if seeded:
        app.state.provider_health_seed_dir = tmp_path / "cache"
    return app


@pytest.fixture
def sweeps(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every CLI login read and provider check of this run, in order."""
    seen: list[str] = []

    def _cli(runner: str) -> tuple[str, str, str]:
        seen.append(runner)
        return "ok", "ok", f"{runner}: signed in"

    async def _api(cfg: Any, provider_id: str) -> SimpleNamespace:
        seen.append(provider_id)
        return SimpleNamespace(status="ok", reason="ok", detail=f"{provider_id}: ok")

    monkeypatch.setattr("dodaios.ui.web.provider_routes.provider_health", _api, raising=False)
    monkeypatch.setattr("dodaios.agent_chat.service._claude_cli_installed", lambda: False)
    monkeypatch.setattr(routes, "_cli_login_snapshot", _cli)
    monkeypatch.setattr(routes, "_health_cache", {})
    monkeypatch.setattr(routes, "_health_seeded", set())
    return seen


def _restart(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(routes, "_health_cache", {})
    monkeypatch.setattr(routes, "_health_seeded", set())


def test_the_first_read_after_a_restart_answers_from_the_last_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sweeps: list[str]
) -> None:
    monkeypatch.setattr(health_seed, "RESWEEP_AFTER_S", 3600.0)
    with TestClient(_app(tmp_path)) as client:
        first = client.get("/api/agent-chat/provider-health?surface=jarvis").json()
        assert first["cached"] is False and sweeps
        saved = json.loads((tmp_path / "cache" / health_seed.FILE_NAME).read_text("utf-8"))
        assert [r["provider"] for r in saved["jarvis"]["rows"]] == [
            p.id for p in rows_for("jarvis")
        ]

    _restart(monkeypatch)
    sweeps.clear()
    with TestClient(_app(tmp_path)) as client:
        again = client.get("/api/agent-chat/provider-health?surface=jarvis").json()
        assert again["cached"] is True
        assert again["providers"] == first["providers"]
        assert sweeps == []  # no CLI was started for it
        # The other surface was never saved: it sweeps as before.
        other = client.get("/api/agent-chat/provider-health?surface=agent").json()
        assert other["cached"] is False and sweeps


def test_a_refresh_and_a_run_without_a_seed_folder_sweep(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sweeps: list[str]
) -> None:
    monkeypatch.setattr(health_seed, "RESWEEP_AFTER_S", 3600.0)
    with TestClient(_app(tmp_path)) as client:
        client.get("/api/agent-chat/provider-health?surface=jarvis")
    _restart(monkeypatch)
    sweeps.clear()
    with TestClient(_app(tmp_path)) as client:
        body = client.get("/api/agent-chat/provider-health?surface=jarvis&refresh=true").json()
        assert body["cached"] is False and sweeps
    _restart(monkeypatch)
    sweeps.clear()
    with TestClient(_app(tmp_path, seeded=False)) as client:
        body = client.get("/api/agent-chat/provider-health?surface=jarvis").json()
        assert body["cached"] is False and sweeps


def test_this_runs_own_sweep_follows_the_seeded_answer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sweeps: list[str]
) -> None:
    folder = tmp_path / "cache"
    ids = [p.id for p in rows_for("jarvis")]
    health_seed.save(
        folder,
        "jarvis",
        [
            {"provider": i, "status": "needs_setup", "reason": "not_configured", "detail": "old"}
            for i in ids
        ],
    )
    monkeypatch.setattr(health_seed, "RESWEEP_AFTER_S", 0.0)

    async def run() -> None:
        await catalog._sweep_after_start(SimpleNamespace(), "jarvis", folder)

    asyncio.run(run())
    assert sweeps
    _checked, _version, rows = routes._health_cache["jarvis"]
    assert {row.status for row in rows} == {"ok"}
    assert {r["status"] for r in health_seed.load(folder, "jarvis", ids) or []} == {"ok"}


def test_saved_rows_that_are_old_damaged_or_for_other_providers_are_not_used(
    tmp_path: Path,
) -> None:
    rows = [{"provider": "a", "status": "ok", "reason": "ok", "detail": "fine"}]
    health_seed.save(tmp_path, "agent", rows)
    assert health_seed.load(tmp_path, "agent", ["a"]) == rows
    assert health_seed.load(tmp_path, "agent", ["a", "b"]) is None
    assert health_seed.load(tmp_path, "jarvis", ["a"]) is None

    path = tmp_path / health_seed.FILE_NAME
    data = json.loads(path.read_text("utf-8"))
    data["agent"]["saved_at"] = time.time() - health_seed.MAX_AGE_S - 1
    path.write_text(json.dumps(data), "utf-8")
    assert health_seed.load(tmp_path, "agent", ["a"]) is None

    path.write_text("{not json", "utf-8")
    assert health_seed.load(tmp_path, "agent", ["a"]) is None
    health_seed.save(tmp_path, "agent", rows)  # a damaged file is replaced, not kept
    assert health_seed.load(tmp_path, "agent", ["a"]) == rows
    assert health_seed.load(tmp_path / "missing", "agent", ["a"]) is None

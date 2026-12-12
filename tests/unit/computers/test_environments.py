"""Unit tests for the unified multi-environment view and REST endpoints."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.computers.environments import (
    LOCAL_ENV_ID,
    EnvironmentSummary,
    list_environments,
    local_overview,
    probe_all,
    probe_environment,
)
from dodaios.computers.models import Computer, ComputerFacts, ComputerHealth
from dodaios.computers.store import ComputerStore
from dodaios.ui.web.environments_routes import router as environments_router


def _make_computer(
    cid: str,
    name: str,
    host: str,
    *,
    port: int = 22,
    enabled: bool = True,
    status: str = "online",
    latency_ms: int | None = 18,
    os_id: str | None = "ubuntu",
) -> Computer:
    return Computer(
        id=cid,
        name=name,
        host=host,
        port=port,
        created_at=1_700_000_000.0,
        enabled=enabled,
        facts=ComputerFacts(os_id=os_id) if os_id else None,
        health=ComputerHealth(status=status, latency_ms=latency_ms),  # type: ignore[arg-type]
    )


def test_local_environment_summary_always_first(tmp_path: Path) -> None:
    store = ComputerStore(tmp_path / "computers.json")
    envs = list_environments(store=store)

    assert len(envs) == 1
    local = envs[0]
    assert isinstance(local, EnvironmentSummary)
    assert local.id == LOCAL_ENV_ID
    assert local.kind == "local"
    assert local.address == "localhost"
    assert local.online is True
    assert local.latency_ms == 0
    assert local.version is not None
    assert local.platform is not None


def test_list_environments_aggregates_remote_computers_without_probe(tmp_path: Path) -> None:
    store = ComputerStore(tmp_path / "computers.json")
    store.add(_make_computer("c_prod", "Build Box", "10.0.0.5", latency_ms=14, status="online"))
    store.add(
        _make_computer(
            "c_off",
            "Sleeping VM",
            "10.0.0.9",
            port=8443,
            enabled=False,
            status="online",
            latency_ms=12,
        )
    )

    envs = list_environments(store=store)

    assert [e.id for e in envs] == [LOCAL_ENV_ID, "c_prod", "c_off"]

    prod = envs[1]
    assert prod.kind == "remote"
    assert prod.name == "Build Box"
    assert prod.address == "10.0.0.5"
    assert prod.online is True
    assert prod.latency_ms == 14
    assert prod.platform == "ubuntu"

    disabled = envs[2]
    assert disabled.address == "10.0.0.9:8443"
    assert disabled.online is False


async def test_probes_use_ssh_even_on_web_ports_and_skip_disabled(tmp_path, monkeypatch):
    from dodaios.computers import environments

    store = ComputerStore(tmp_path / "computers.json")
    for port in (22, 443, 8080):
        store.add(_make_computer(str(port), "SSH", "host", port=port))
    store.add(_make_computer("off", "Off", "host", enabled=False))
    seen = []

    async def check(cid):
        seen.append(cid)
        if cid == "22":
            raise TimeoutError
        if cid == "443":
            await asyncio.sleep(1)
        return store.get(cid)

    monkeypatch.setattr(environments, "get_service", lambda: SimpleNamespace(check=check))
    monkeypatch.setattr(environments, "PROBE_TIMEOUT_S", 0.1)
    results = await probe_all(list_environments(store=store))
    assert seen == ["22", "443", "8080"]
    assert [item.online for item in results] == [True, False, False, True, False]
    assert all(item.transport == "ssh" for item in results[1:])
    assert results[1].latency_ms is None
    assert (await probe_environment(results[0])).id == "local"


def test_local_overview_excludes_scratch_and_counts_threads(monkeypatch):
    monkeypatch.setattr(
        "dodaios.agentic_ide.library.list_projects",
        lambda: [
            SimpleNamespace(id="a", name="Core", path="/core", scratch=False),
            SimpleNamespace(id="b", name="Other", path="/other", scratch=True),
        ],
    )
    monkeypatch.setattr("dodaios.computers.environments._local_thread_count", lambda: 7)
    result = local_overview()
    assert result.thread_count == 7 and result.project_count == 1
    assert result.projects[0].model_dump() == {"id": "a", "path": "/core", "name": "Core"}


def test_environment_routes_resolve_projects_on_the_correct_machine(tmp_path, monkeypatch):
    store = ComputerStore(tmp_path / "computers.json")
    store.add(_make_computer("c_api", "Builder", "10.1.2.3", port=8080))
    store.add(_make_computer("c_off", "Off", "offline.test", enabled=False))
    monkeypatch.setattr(
        "dodaios.agentic_ide.library.list_projects",
        lambda: [SimpleNamespace(id="p", name="Core", path="/core", scratch=False)],
    )
    app = FastAPI()
    app.include_router(environments_router)
    with (
        patch("dodaios.computers.environments.ComputerStore", return_value=store),
        TestClient(app) as client,
    ):
        base = "/api/environments"
        result = client.get(base).json()["environments"]
        assert [x["id"] for x in result] == ["local", "c_api", "c_off"]
        assert result[1]["transport"] == "ssh" and not result[2]["enabled"]
        assert client.post(base + "/missing/probe").status_code == 404
        assert client.post(base + "/local/probe").json()["online"]
        assert client.get(base + "/local/overview").json()["online"]
        assert client.get(base + "/missing/overview").status_code == 404
        assert client.get(base + "/c_api/overview").json()["projects"][0]["id"] == "p"
        assert not client.get(base + "/c_off/overview").json()["projects"]
        opened = client.post(base + "/c_api/threads", json={"project_id": "p"})
        assert opened.json() == {"env_id": "c_api", "project_id": "p", "cwd": "/core"}
        assert opened.headers["cache-control"] == "no-store"
        for target, code in [("local", 400), ("missing", 404), ("c_api", 409), ("c_off", 409)]:
            assert (
                client.post(base + f"/{target}/threads", json={"cwd": "/else"}).status_code == code
            )


def test_recent_threads_are_scoped_to_the_paired_project(tmp_path, monkeypatch):
    from dodaios.agent_chat.store import AgentChatStore
    from dodaios.computers.environments import RemoteProjectSummary, recent_threads

    monkeypatch.setattr("dodaios.core.paths.user_data_dir", lambda: tmp_path)
    store = AgentChatStore(tmp_path / "agent_chat.db")
    try:
        for folder in ("project", "unlisted"):
            store.create_session(
                provider="fixture", cwd=str(tmp_path / folder), effort="", model="",
                surface="agent", title=folder,
            )
        project = RemoteProjectSummary(id="p", name="Project", path=str(tmp_path / "project"))
        rows = recent_threads([project])
        assert [(row.title, row.project_id) for row in rows] == [("project", "p")]
    finally:
        store.close()

"""Unit tests for the unified multi-environment view and REST endpoints."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.computers.environments import (
    LOCAL_ENV_ID,
    EnvironmentSummary,
    list_environments,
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
    envs = list_environments(check_health=False, store=store)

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

    envs = list_environments(check_health=False, store=store)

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


def test_list_environments_health_probe_success(tmp_path: Path) -> None:
    store = ComputerStore(tmp_path / "computers.json")
    store.add(_make_computer("c_srv", "Studio Mac", "studio.local", port=8080, status="unknown"))

    fake_response = MagicMock()
    fake_response.status_code = 200
    fake_response.json.return_value = {
        "status": "ok",
        "version": "6.1.1",
        "platform": "macos",
        "project_count": 4,
    }

    with patch("dodaios.computers.environments.httpx.get", return_value=fake_response) as mock_get:
        envs = list_environments(check_health=True, store=store, timeout_s=0.5)

    mock_get.assert_called_once_with(
        "http://studio.local:8080/api/health",
        timeout=0.5,
        follow_redirects=False,
    )
    assert len(envs) == 2
    remote = envs[1]
    assert remote.online is True
    assert remote.latency_ms is not None and remote.latency_ms >= 1
    assert remote.version == "6.1.1"
    assert remote.platform == "macos"
    assert remote.project_count == 4


def test_health_probe_timeout_marks_offline_without_raising(tmp_path: Path) -> None:
    store = ComputerStore(tmp_path / "computers.json")
    store.add(_make_computer("c_slow", "Unreachable", "192.0.2.10", status="online", latency_ms=20))
    store.add(_make_computer("c_bad", "Erroring", "192.0.2.11", status="online", latency_ms=25))

    def _side_effect(url: str, **kwargs: object) -> MagicMock:
        if "192.0.2.10" in url:
            raise httpx.ReadTimeout("timed out")
        resp = MagicMock()
        resp.status_code = 503
        return resp

    with patch("dodaios.computers.environments.httpx.get", side_effect=_side_effect):
        envs = list_environments(check_health=True, store=store, timeout_s=0.2)

    assert len(envs) == 3
    slow, bad = envs[1], envs[2]
    assert slow.online is False
    assert slow.latency_ms is None
    assert bad.online is False
    assert bad.latency_ms is None


def test_probe_environment_single_and_unknown(tmp_path: Path) -> None:
    store = ComputerStore(tmp_path / "computers.json")
    store.add(_make_computer("c_one", "Worker", "https://worker.example.com"))

    local = probe_environment(LOCAL_ENV_ID, store=store)
    assert local is not None
    assert local.id == LOCAL_ENV_ID
    assert local.online is True

    assert probe_environment("c_missing", store=store) is None

    fake_response = MagicMock()
    fake_response.status_code = 200
    fake_response.json.return_value = {"version": "6.2.0"}
    with patch("dodaios.computers.environments.httpx.get", return_value=fake_response) as mock_get:
        probed = probe_environment("c_one", store=store, timeout_s=1.0)

    mock_get.assert_called_once_with(
        "https://worker.example.com/api/health",
        timeout=1.0,
        follow_redirects=False,
    )
    assert probed is not None
    assert probed.online is True
    assert probed.version == "6.2.0"


def test_environments_routes_get_and_probe(tmp_path: Path) -> None:
    store = ComputerStore(tmp_path / "computers.json")
    store.add(_make_computer("c_api", "Remote API", "10.1.2.3"))

    app = FastAPI()
    app.include_router(environments_router)
    client = TestClient(app)

    with patch("dodaios.computers.environments.ComputerStore", return_value=store):
        resp = client.get("/api/environments?probe=false")
        assert resp.status_code == 200
        body = resp.json()
        assert [e["id"] for e in body["environments"]] == [LOCAL_ENV_ID, "c_api"]

        missing = client.post("/api/environments/does_not_exist/probe")
        assert missing.status_code == 404

        local_probe = client.post(f"/api/environments/{LOCAL_ENV_ID}/probe")
        assert local_probe.status_code == 200
        assert local_probe.json()["id"] == LOCAL_ENV_ID
        assert local_probe.json()["online"] is True

"""Unit tests for the unified multi-environment view and REST endpoints."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.computers.environments import (
    LOCAL_ENV_ID,
    EnvironmentOverview,
    EnvironmentSummary,
    fetch_environment_overview,
    list_environments,
    probe_environment,
    start_remote_thread,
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


def test_fetch_environment_overview_local(tmp_path: Path) -> None:
    store = ComputerStore(tmp_path / "computers.json")
    fake_projects = [
        SimpleNamespace(name="App", path="/work/app", scratch=False),
        SimpleNamespace(name="Scratch", path="/work/scratch", scratch=True),
        SimpleNamespace(name="Docs", path="/work/docs", scratch=False),
    ]
    with (
        patch("dodaios.agentic_ide.library.list_projects", return_value=fake_projects),
        patch("dodaios.computers.environments._local_thread_count", return_value=7),
    ):
        overview = fetch_environment_overview(LOCAL_ENV_ID, store=store)

    assert isinstance(overview, EnvironmentOverview)
    assert overview.env_id == LOCAL_ENV_ID
    assert overview.online is True
    assert overview.latency_ms == 0
    assert overview.project_count == 2
    assert [(p.name, p.path) for p in overview.projects] == [
        ("App", "/work/app"),
        ("Docs", "/work/docs"),
    ]
    assert overview.thread_count == 7
    assert overview.error is None


def test_fetch_environment_overview_remote_online_with_auth(tmp_path: Path) -> None:
    store = ComputerStore(tmp_path / "computers.json")
    store.add(_make_computer("c_rem", "Studio Box", "https://studio.example.com"))

    fake_response = MagicMock()
    fake_response.status_code = 200
    fake_response.json.return_value = {
        "projects": [
            {"name": "Backend", "path": "/srv/backend"},
            {"name": "Temp", "path": "/srv/temp", "scratch": True},
            {"path": "/srv/frontend"},
        ]
    }

    with (
        patch("dodaios.core.config.get_secret", return_value="secret-tok-123"),
        patch("dodaios.computers.environments.httpx.get", return_value=fake_response) as mock_get,
    ):
        overview = fetch_environment_overview("c_rem", store=store, timeout_s=1.0)

    mock_get.assert_called_once_with(
        "https://studio.example.com/api/agentic-ide/projects",
        headers={"Authorization": "Bearer secret-tok-123"},
        timeout=1.0,
        follow_redirects=False,
    )
    assert overview is not None
    assert overview.env_id == "c_rem"
    assert overview.name == "Studio Box"
    assert overview.online is True
    assert overview.latency_ms is not None and overview.latency_ms >= 1
    assert overview.project_count == 2
    assert [(p.name, p.path) for p in overview.projects] == [
        ("Backend", "/srv/backend"),
        ("frontend", "/srv/frontend"),
    ]
    assert overview.error is None


def test_fetch_environment_overview_remote_timeout_returns_offline(tmp_path: Path) -> None:
    store = ComputerStore(tmp_path / "computers.json")
    store.add(_make_computer("c_slow", "Far Server", "192.0.2.50", port=8080))

    with (
        patch("dodaios.core.config.get_secret", return_value=""),
        patch(
            "dodaios.computers.environments.httpx.get",
            side_effect=httpx.ReadTimeout("timed out"),
        ),
    ):
        overview = fetch_environment_overview("c_slow", store=store, timeout_s=0.2)

    assert overview is not None
    assert overview.env_id == "c_slow"
    assert overview.name == "Far Server"
    assert overview.online is False
    assert overview.latency_ms is None
    assert overview.projects == []
    assert overview.error is not None and "timed out" in overview.error
    assert fetch_environment_overview("c_missing", store=store) is None


def test_start_remote_thread_success_and_errors(tmp_path: Path) -> None:
    store = ComputerStore(tmp_path / "computers.json")
    store.add(_make_computer("c_worker", "GPU Node", "10.0.0.42", port=8080))
    store.add(_make_computer("c_off", "Off Node", "10.0.0.43", port=8080, enabled=False))

    fake_response = MagicMock()
    fake_response.status_code = 200
    fake_response.json.return_value = {
        "session_id": "sess-remote-9",
        "cwd": "/srv/repo",
        "provider": "codex",
        "title": "Run benchmarks",
    }

    with (
        patch("dodaios.core.config.get_secret", return_value="tok-xyz"),
        patch("dodaios.computers.environments.httpx.post", return_value=fake_response) as mock_post,
    ):
        result = start_remote_thread(
            "c_worker",
            cwd="/srv/repo",
            prompt="Run benchmarks",
            runner="codex",
            store=store,
            timeout_s=2.0,
        )

    mock_post.assert_called_once_with(
        "http://10.0.0.42:8080/api/agent-chat/sessions",
        json={
            "provider": "codex",
            "cwd": "/srv/repo",
            "surface": "agent",
            "title": "Run benchmarks",
            "prompt": "Run benchmarks",
        },
        headers={"Authorization": "Bearer tok-xyz"},
        timeout=2.0,
        follow_redirects=False,
    )
    assert result["env_id"] == "c_worker"
    assert result["session_id"] == "sess-remote-9"
    assert result["cwd"] == "/srv/repo"
    assert result["provider"] == "codex"

    with (
        patch("dodaios.core.config.get_secret", return_value=""),
        patch(
            "dodaios.computers.environments.httpx.post",
            side_effect=httpx.ConnectError("connection refused"),
        ),
        pytest.raises(RuntimeError, match="unreachable"),
    ):
        start_remote_thread("c_worker", cwd="/srv/repo", store=store)

    with pytest.raises(RuntimeError, match="disabled"):
        start_remote_thread("c_off", cwd="/srv/repo", store=store)

    with pytest.raises(ValueError, match="local"):
        start_remote_thread(LOCAL_ENV_ID, cwd="/work/repo", store=store)

    with pytest.raises(LookupError, match="Unknown environment"):
        start_remote_thread("c_unknown", cwd="/work/repo", store=store)


def test_environments_routes_overview_and_remote_threads(tmp_path: Path) -> None:
    store = ComputerStore(tmp_path / "computers.json")
    store.add(_make_computer("c_api", "Remote API", "10.1.2.3", port=8080))

    app = FastAPI()
    app.include_router(environments_router)
    client = TestClient(app)

    fake_projects_resp = MagicMock()
    fake_projects_resp.status_code = 200
    fake_projects_resp.json.return_value = {"projects": [{"name": "Core", "path": "/opt/core"}]}

    fake_thread_resp = MagicMock()
    fake_thread_resp.status_code = 200
    fake_thread_resp.json.return_value = {
        "session_id": "s_remote_1",
        "cwd": "/opt/core",
        "provider": "claude",
    }

    with (
        patch("dodaios.computers.environments.ComputerStore", return_value=store),
        patch("dodaios.core.config.get_secret", return_value=""),
        patch("dodaios.computers.environments.httpx.get", return_value=fake_projects_resp),
        patch("dodaios.computers.environments.httpx.post", return_value=fake_thread_resp),
    ):
        local_ov = client.get(f"/api/environments/{LOCAL_ENV_ID}/overview")
        assert local_ov.status_code == 200
        assert local_ov.json()["env_id"] == LOCAL_ENV_ID
        assert local_ov.json()["online"] is True

        remote_ov = client.get("/api/environments/c_api/overview")
        assert remote_ov.status_code == 200
        ov_body = remote_ov.json()
        assert ov_body["env_id"] == "c_api"
        assert ov_body["online"] is True
        assert ov_body["project_count"] == 1
        assert ov_body["projects"] == [{"name": "Core", "path": "/opt/core"}]

        missing_ov = client.get("/api/environments/nope/overview")
        assert missing_ov.status_code == 404

        created = client.post(
            "/api/environments/c_api/threads",
            json={"cwd": "/opt/core", "prompt": "Check logs", "runner": "claude"},
        )
        assert created.status_code == 200
        assert created.json()["session_id"] == "s_remote_1"

        bad_local = client.post(
            f"/api/environments/{LOCAL_ENV_ID}/threads",
            json={"cwd": "/work/repo"},
        )
        assert bad_local.status_code == 400

        missing_thread = client.post(
            "/api/environments/nope/threads",
            json={"cwd": "/work/repo"},
        )
        assert missing_thread.status_code == 404

    with (
        patch("dodaios.computers.environments.ComputerStore", return_value=store),
        patch("dodaios.core.config.get_secret", return_value=""),
        patch(
            "dodaios.computers.environments.httpx.post",
            side_effect=httpx.ConnectTimeout("timeout"),
        ),
    ):
        offline_thread = client.post(
            "/api/environments/c_api/threads",
            json={"cwd": "/opt/core"},
        )
        assert offline_thread.status_code == 502

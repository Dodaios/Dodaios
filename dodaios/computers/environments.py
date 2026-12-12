"""Unified Environment view over the local machine and paired remote computers.

Provides a lightweight, read-only summary model (:class:`EnvironmentSummary`)
for the multi-environment sidebar switcher. The local machine is always listed
first under ``id="local"``, followed by every computer stored in
:mod:`dodaios.computers.store`. Optional HTTP ``/api/health`` probes run with a
short timeout in parallel so unreachable hosts never stall the sidebar.
"""

from __future__ import annotations

import logging
import platform
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field

import dodaios
from dodaios.computers.models import Computer
from dodaios.computers.store import ComputerStore

log = logging.getLogger(__name__)

LOCAL_ENV_ID = "local"
DEFAULT_PROBE_TIMEOUT_S = 1.5
DEFAULT_OVERVIEW_TIMEOUT_S = 2.0
DEFAULT_REMOTE_THREAD_TIMEOUT_S = 5.0
_DEFAULT_WEB_PORT = 8080
_MAX_PROBE_WORKERS = 8


class EnvironmentSummary(BaseModel):
    """Status snapshot for one Dodaios environment (local host or remote server)."""

    model_config = ConfigDict(frozen=True)

    id: str
    name: str
    kind: Literal["local", "remote"]
    address: str
    online: bool
    latency_ms: int | None = None
    version: str | None = None
    platform: str | None = None
    project_count: int = 0


class RemoteProjectSummary(BaseModel):
    """Lightweight project entry returned in an environment overview."""

    model_config = ConfigDict(frozen=True)

    name: str
    path: str


class EnvironmentOverview(BaseModel):
    """Live overview of one environment's reachability and projects."""

    model_config = ConfigDict(frozen=True)

    env_id: str
    name: str
    address: str = ""
    online: bool
    latency_ms: int | None = None
    projects: list[RemoteProjectSummary] = Field(default_factory=list)
    project_count: int = 0
    thread_count: int | None = None
    error: str | None = None


def _local_platform() -> str:
    system = platform.system()
    return {"Darwin": "macos", "Windows": "windows"}.get(system, system.lower() or "unknown")


def _local_projects() -> list[RemoteProjectSummary]:
    try:
        from dodaios.agentic_ide import library

        return [
            RemoteProjectSummary(name=proj.name, path=str(proj.path))
            for proj in library.list_projects()
            if not proj.scratch
        ]
    except OSError as exc:
        log.debug("environments: could not read local projects: %s", exc)
        return []


def _local_project_count() -> int:
    return len(_local_projects())


def _local_thread_count() -> int:
    import sqlite3

    from dodaios.core.paths import user_data_dir

    db_path = user_data_dir() / "agent_chat.db"
    if not db_path.exists():
        return 0
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=0.5)
        try:
            row = conn.execute(
                "SELECT COUNT(*) FROM agent_chat_sessions WHERE surface = 'agent'"
            ).fetchone()
            return int(row[0]) if row else 0
        finally:
            conn.close()
    except (sqlite3.Error, OSError) as exc:
        log.debug("environments: could not read local thread count: %s", exc)
        return 0


def local_environment() -> EnvironmentSummary:
    """Return the summary for the machine running this Dodaios instance."""
    hostname = platform.node().strip()[:120] or "This PC"
    return EnvironmentSummary(
        id=LOCAL_ENV_ID,
        name=hostname,
        kind="local",
        address="localhost",
        online=True,
        latency_ms=0,
        version=getattr(dodaios, "__version__", None),
        platform=_local_platform(),
        project_count=_local_project_count(),
    )


def _format_address(computer: Computer) -> str:
    host = computer.host.strip()
    if host.startswith(("http://", "https://")):
        return host.rstrip("/")
    if computer.port in (22, 80, 443):
        return host
    return f"{host}:{computer.port}"


def _base_url(computer: Computer) -> str:
    host = computer.host.strip().rstrip("/")
    if host.startswith(("http://", "https://")):
        return host
    if computer.port == 443:
        return f"https://{host}"
    if computer.port == 80:
        return f"http://{host}"
    port = _DEFAULT_WEB_PORT if computer.port == 22 else computer.port
    return f"http://{host}:{port}"


def _health_url(computer: Computer) -> str:
    return f"{_base_url(computer)}/api/health"


def _remote_auth_headers(env_id: str) -> dict[str, str]:
    from dodaios.core.config import get_secret

    token = get_secret(f"paired_server_{env_id}", env_fallback="")
    if token:
        return {"Authorization": f"Bearer {token}"}
    return {}


def _computer_platform(computer: Computer) -> str | None:
    if computer.facts is None:
        return None
    return computer.facts.os_id or computer.facts.os_name


def _probe_http_health(
    url: str,
    *,
    timeout_s: float = DEFAULT_PROBE_TIMEOUT_S,
) -> tuple[bool, int | None, dict[str, Any]]:
    """Probe ``url`` with a short timeout; returns ``(online, latency_ms, payload)``."""
    started = time.perf_counter()
    try:
        response = httpx.get(url, timeout=timeout_s, follow_redirects=False)
    except (httpx.HTTPError, OSError) as exc:
        log.debug("environments: health probe failed for %s: %s", url, exc)
        return False, None, {}

    elapsed_ms = max(1, int(round((time.perf_counter() - started) * 1000)))
    if response.status_code != 200:
        log.debug("environments: health probe for %s returned HTTP %s", url, response.status_code)
        return False, None, {}

    payload: dict[str, Any] = {}
    try:
        body = response.json()
        if isinstance(body, dict):
            payload = body
    except ValueError as exc:
        log.debug("environments: non-JSON health response from %s: %s", url, exc)
    return True, elapsed_ms, payload


def _remote_summary(
    computer: Computer,
    *,
    check_health: bool,
    timeout_s: float,
) -> EnvironmentSummary:
    address = _format_address(computer)
    cached_platform = _computer_platform(computer)

    if not check_health:
        return EnvironmentSummary(
            id=computer.id,
            name=computer.name,
            kind="remote",
            address=address,
            online=bool(computer.enabled and computer.health.status == "online"),
            latency_ms=computer.health.latency_ms,
            version=None,
            platform=cached_platform,
            project_count=0,
        )

    if not computer.enabled:
        return EnvironmentSummary(
            id=computer.id,
            name=computer.name,
            kind="remote",
            address=address,
            online=False,
            latency_ms=None,
            version=None,
            platform=cached_platform,
            project_count=0,
        )

    online, latency_ms, payload = _probe_http_health(_health_url(computer), timeout_s=timeout_s)
    raw_version = payload.get("version")
    raw_platform = payload.get("platform")
    raw_projects = payload.get("project_count")
    resolved_version = str(raw_version) if isinstance(raw_version, str) and raw_version else None
    resolved_platform = (
        str(raw_platform) if isinstance(raw_platform, str) and raw_platform else cached_platform
    )
    resolved_projects = (
        int(raw_projects) if isinstance(raw_projects, int) and raw_projects >= 0 else 0
    )
    return EnvironmentSummary(
        id=computer.id,
        name=computer.name,
        kind="remote",
        address=address,
        online=online,
        latency_ms=latency_ms,
        version=resolved_version,
        platform=resolved_platform,
        project_count=resolved_projects,
    )


def list_environments(
    check_health: bool = False,
    *,
    store: ComputerStore | None = None,
    timeout_s: float = DEFAULT_PROBE_TIMEOUT_S,
) -> list[EnvironmentSummary]:
    """Return the local environment followed by every paired remote computer."""
    active_store = store or ComputerStore()
    computers = active_store.all()
    results: list[EnvironmentSummary] = [local_environment()]
    if not computers:
        return results

    if not check_health or len(computers) == 1:
        results.extend(
            _remote_summary(comp, check_health=check_health, timeout_s=timeout_s)
            for comp in computers
        )
        return results

    workers = min(_MAX_PROBE_WORKERS, len(computers))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [
            pool.submit(_remote_summary, comp, check_health=True, timeout_s=timeout_s)
            for comp in computers
        ]
        results.extend(future.result() for future in futures)
    return results


def probe_environment(
    env_id: str,
    *,
    store: ComputerStore | None = None,
    timeout_s: float = DEFAULT_PROBE_TIMEOUT_S,
) -> EnvironmentSummary | None:
    """Probe one environment by id and return its updated summary, or ``None`` if unknown."""
    if env_id == LOCAL_ENV_ID:
        return local_environment()
    active_store = store or ComputerStore()
    computer = active_store.get(env_id)
    if computer is None:
        return None
    return _remote_summary(computer, check_health=True, timeout_s=timeout_s)


def _parse_remote_projects(body: Any) -> list[RemoteProjectSummary]:
    """Extract ``[{name, path}]`` entries from a remote ``/api/agentic-ide/projects`` payload."""
    raw_items: Any = body.get("projects", []) if isinstance(body, dict) else body
    if not isinstance(raw_items, list):
        return []
    projects: list[RemoteProjectSummary] = []
    for item in raw_items:
        if not isinstance(item, dict) or item.get("scratch"):
            continue
        path = str(item.get("path") or "").strip()
        name = str(item.get("name") or "").strip()
        if not name and path:
            name = path.rstrip("/\\").rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
        if name or path:
            projects.append(RemoteProjectSummary(name=name or path, path=path))
    return projects


def fetch_environment_overview(
    env_id: str,
    *,
    store: ComputerStore | None = None,
    timeout_s: float = DEFAULT_OVERVIEW_TIMEOUT_S,
) -> EnvironmentOverview | None:
    """Return a live overview of an environment's projects and reachability.

    For ``"local"``, returns local host metadata, non-scratch projects, and open
    thread count. For a paired remote computer, issues a short-timeout HTTP
    ``GET <address>/api/agentic-ide/projects`` with any configured paired auth
    header and degrades gracefully to an offline overview on network errors.
    Returns ``None`` when ``env_id`` does not match any known environment.
    """
    if env_id == LOCAL_ENV_ID:
        local = local_environment()
        projects = _local_projects()
        return EnvironmentOverview(
            env_id=LOCAL_ENV_ID,
            name=local.name,
            address=local.address,
            online=True,
            latency_ms=0,
            projects=projects,
            project_count=len(projects),
            thread_count=_local_thread_count(),
            error=None,
        )

    active_store = store or ComputerStore()
    computer = active_store.get(env_id)
    if computer is None:
        return None

    base = _base_url(computer)
    if not computer.enabled:
        return EnvironmentOverview(
            env_id=computer.id,
            name=computer.name,
            address=base,
            online=False,
            latency_ms=None,
            projects=[],
            project_count=0,
            error="Environment is disabled",
        )

    url = f"{base}/api/agentic-ide/projects"
    headers = _remote_auth_headers(computer.id)
    started = time.perf_counter()
    try:
        response = httpx.get(url, headers=headers, timeout=timeout_s, follow_redirects=False)
    except (httpx.HTTPError, OSError) as exc:
        log.debug("environments: overview fetch failed for %s (%s): %s", computer.id, url, exc)
        return EnvironmentOverview(
            env_id=computer.id,
            name=computer.name,
            address=base,
            online=False,
            latency_ms=None,
            projects=[],
            project_count=0,
            error=str(exc) or "Unreachable",
        )

    elapsed_ms = max(1, int(round((time.perf_counter() - started) * 1000)))
    if response.status_code != 200:
        log.debug(
            "environments: overview fetch for %s returned HTTP %s",
            computer.id,
            response.status_code,
        )
        return EnvironmentOverview(
            env_id=computer.id,
            name=computer.name,
            address=base,
            online=False,
            latency_ms=elapsed_ms,
            projects=[],
            project_count=0,
            error=f"HTTP {response.status_code}",
        )

    try:
        body = response.json()
    except ValueError as exc:
        log.debug("environments: non-JSON overview response from %s: %s", url, exc)
        return EnvironmentOverview(
            env_id=computer.id,
            name=computer.name,
            address=base,
            online=True,
            latency_ms=elapsed_ms,
            projects=[],
            project_count=0,
            error="Invalid JSON response",
        )

    projects = _parse_remote_projects(body)
    return EnvironmentOverview(
        env_id=computer.id,
        name=computer.name,
        address=base,
        online=True,
        latency_ms=elapsed_ms,
        projects=projects,
        project_count=len(projects),
        error=None,
    )


def start_remote_thread(
    env_id: str,
    *,
    cwd: str,
    prompt: str = "",
    runner: str = "",
    store: ComputerStore | None = None,
    timeout_s: float = DEFAULT_REMOTE_THREAD_TIMEOUT_S,
) -> dict[str, Any]:
    """Forward a new-thread creation request to a paired remote Dodaios server.

    Posts to ``<address>/api/agent-chat/sessions`` with any configured paired
    auth header and returns the created remote session summary. Raises
    ``ValueError`` for ``"local"``, ``LookupError`` for unknown environments,
    and ``RuntimeError`` when the remote host is disabled, offline, or rejects
    the request.
    """
    if env_id == LOCAL_ENV_ID:
        raise ValueError("Use the local agent-chat endpoint for local threads.")

    active_store = store or ComputerStore()
    computer = active_store.get(env_id)
    if computer is None:
        raise LookupError(f"Unknown environment: {env_id}")
    if not computer.enabled:
        raise RuntimeError(f"Remote environment '{computer.name}' is disabled.")

    base = _base_url(computer)
    url = f"{base}/api/agent-chat/sessions"
    headers = _remote_auth_headers(computer.id)
    payload: dict[str, Any] = {
        "provider": runner.strip() or "claude",
        "cwd": cwd,
        "surface": "agent",
    }
    clean_prompt = prompt.strip()
    if clean_prompt:
        payload["title"] = clean_prompt[:120]
        payload["prompt"] = clean_prompt

    try:
        response = httpx.post(
            url,
            json=payload,
            headers=headers,
            timeout=timeout_s,
            follow_redirects=False,
        )
    except (httpx.HTTPError, OSError) as exc:
        log.warning(
            "environments: remote thread start failed for %s (%s): %s",
            computer.id,
            url,
            exc,
        )
        raise RuntimeError(
            f"Remote environment '{computer.name}' is unreachable: {exc}"
        ) from exc

    if response.status_code >= 400:
        raise RuntimeError(
            f"Remote environment '{computer.name}' returned HTTP {response.status_code}"
        )

    try:
        raw_body = response.json()
    except ValueError as exc:
        raise RuntimeError(
            f"Remote environment '{computer.name}' returned a non-JSON response."
        ) from exc

    body = raw_body if isinstance(raw_body, dict) else {}
    session = body.get("session")
    session_obj = session if isinstance(session, dict) else body
    return {
        "env_id": computer.id,
        "env_name": computer.name,
        "address": base,
        "session_id": str(session_obj.get("session_id") or session_obj.get("id") or ""),
        "cwd": str(session_obj.get("cwd") or cwd),
        "provider": str(session_obj.get("provider") or payload["provider"]),
        "title": str(session_obj.get("title") or payload.get("title", "")),
        "session": session_obj,
    }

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
from pydantic import BaseModel, ConfigDict

import dodaios
from dodaios.computers.models import Computer
from dodaios.computers.store import ComputerStore

log = logging.getLogger(__name__)

LOCAL_ENV_ID = "local"
DEFAULT_PROBE_TIMEOUT_S = 1.5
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


def _local_platform() -> str:
    system = platform.system()
    return {"Darwin": "macos", "Windows": "windows"}.get(system, system.lower() or "unknown")


def _local_project_count() -> int:
    try:
        from dodaios.agentic_ide import library

        return sum(1 for proj in library.list_projects() if not proj.scratch)
    except OSError as exc:
        log.debug("environments: could not read local project count: %s", exc)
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


def _health_url(computer: Computer) -> str:
    host = computer.host.strip().rstrip("/")
    if host.startswith(("http://", "https://")):
        return f"{host}/api/health"
    if computer.port == 443:
        return f"https://{host}/api/health"
    if computer.port == 80:
        return f"http://{host}/api/health"
    port = _DEFAULT_WEB_PORT if computer.port == 22 else computer.port
    return f"http://{host}:{port}/api/health"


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

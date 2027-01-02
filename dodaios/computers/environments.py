"""One catalog for this machine, SSH execution targets and independent paired servers.

An SSH address is never a web origin. Project ids are scoped to their owner.
Only explicit probes make network requests, with independent deadlines per host.
"""

from __future__ import annotations

import asyncio
import logging
import platform
import time
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

import dodaios
from dodaios.computers.models import Computer
from dodaios.computers.pairing import PairedServer, get_pairing
from dodaios.computers.pairing_errors import PairingError
from dodaios.computers.service import ComputerError, get_service
from dodaios.computers.store import ComputerStore

log = logging.getLogger(__name__)

LOCAL_ENV_ID = "local"
PROBE_TIMEOUT_S = 10.0


class EnvironmentSummary(BaseModel):
    """Status snapshot for one Dodaios environment (local host or remote server)."""

    model_config = ConfigDict(frozen=True)

    id: str
    name: str
    kind: Literal["local", "remote"]
    transport: Literal["local", "ssh", "paired"] = "local"
    enabled: bool = True
    address: str
    online: bool
    latency_ms: int | None = None
    version: str | None = None
    platform: str | None = None
    project_count: int = 0


class RemoteProjectSummary(BaseModel):
    """Lightweight project entry returned in an environment overview."""

    model_config = ConfigDict(frozen=True)

    id: str = Field(max_length=128)
    name: str = Field(max_length=512)
    path: str = Field(max_length=4096)


class RemoteThreadSummary(BaseModel):
    """Navigation only. No transcript, draft, account or tool arguments."""

    id: str = Field(min_length=1, max_length=128)
    project_id: str = Field(min_length=1, max_length=128)
    title: str = Field(max_length=180)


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
    threads: list[RemoteThreadSummary] = Field(default_factory=list, max_length=100)
    error: str | None = None


def _local_platform() -> str:
    system = platform.system()
    return {"Darwin": "macos", "Windows": "windows"}.get(system, system.lower() or "unknown")


def local_projects() -> list[RemoteProjectSummary]:
    try:
        from dodaios.agentic_ide import library

        return [
            RemoteProjectSummary(id=proj.id, name=proj.name, path=str(proj.path))
            for proj in library.list_projects()
            if not proj.scratch
        ]
    except OSError as exc:
        log.debug("environments: could not read local projects: %s", exc)
        return []


def _local_project_count() -> int:
    return len(local_projects())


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


def recent_threads(projects: list[RemoteProjectSummary]) -> list[RemoteThreadSummary]:
    """Only coding threads belonging to an explicitly registered project on this host."""
    import os
    import sqlite3
    from contextlib import closing

    from dodaios.core.paths import user_data_dir

    db = user_data_dir() / "agent_chat.db"
    if not projects or not db.exists():
        return []
    by_path = {os.path.normcase(os.path.normpath(p.path)): p.id for p in projects}
    try:
        with closing(
            sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.5)
        ) as connection:
            rows = connection.execute(
                "SELECT session_id, cwd, substr(title, 1, 180) FROM agent_chat_sessions "
                "WHERE surface='agent' AND cwd<>'' ORDER BY updated_ms DESC LIMIT 100"
            )
            return [
                RemoteThreadSummary(id=sid, project_id=project, title=title)
                for sid, cwd, title in rows
                if (project := by_path.get(os.path.normcase(os.path.normpath(cwd))))
                and 0 < len(sid) <= 128
            ]
    except (sqlite3.Error, OSError) as exc:
        log.info("Could not read recent coding threads: %s", exc)
        return []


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


def local_overview() -> EnvironmentOverview:
    projects = local_projects()
    return EnvironmentOverview(
        env_id=LOCAL_ENV_ID,
        name=platform.node(),
        address="localhost",
        online=True,
        latency_ms=0,
        projects=projects,
        project_count=len(projects),
        thread_count=_local_thread_count(),
        threads=recent_threads(projects),
    )


def _ssh(computer: Computer) -> EnvironmentSummary:
    host = computer.host
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    return EnvironmentSummary(
        id=computer.id,
        kind="remote",
        transport="ssh",
        name=computer.name,
        address=host if computer.port == 22 else f"{host}:{computer.port}",
        enabled=computer.enabled and computer.health.status != "provisioning",
        online=computer.enabled and computer.health.status == "online",
        latency_ms=computer.health.latency_ms if computer.enabled else None,
        platform=computer.facts.os_id if computer.facts else None,
    )


def _paired(server: PairedServer) -> EnvironmentSummary:
    return EnvironmentSummary(
        id=server.id,
        kind="remote",
        transport="paired",
        name=server.name,
        address=server.url,
        online=server.online,
        platform=server.platform,
    )


def list_environments(*, store: ComputerStore | None = None) -> list[EnvironmentSummary]:
    """Build the catalog without probing any target or retrieving credentials."""
    items = [local_environment(), *map(_ssh, (store or ComputerStore()).all())]
    try:
        items.extend(map(_paired, get_pairing().servers()))
    except PairingError as exc:
        log.warning("Cannot list paired servers: %s", exc)
    return items


async def probe_environment(item: EnvironmentSummary) -> EnvironmentSummary:
    if item.transport == "local" or not item.enabled:
        return item
    started = time.monotonic()
    try:
        async with asyncio.timeout(PROBE_TIMEOUT_S):
            if item.transport == "ssh":
                return _ssh(await get_service().check(item.id))
            server = await get_pairing().check(item.id)
            elapsed = round((time.monotonic() - started) * 1000)
            return _paired(server).model_copy(
                update={"latency_ms": elapsed if server.online else None}
            )
    except (ComputerError, PairingError, OSError, TimeoutError) as exc:
        log.info("Environment check failed for %s: %s", item.id, exc)
        return item.model_copy(update={"online": False, "latency_ms": None})


async def probe_all(items: list[EnvironmentSummary]) -> list[EnvironmentSummary]:
    slots = asyncio.Semaphore(8)

    async def check(item: EnvironmentSummary) -> EnvironmentSummary:
        async with slots:
            return await probe_environment(item)

    return list(await asyncio.gather(*(check(item) for item in items)))


async def overview(item: EnvironmentSummary) -> EnvironmentOverview:
    if item.transport == "local":
        return await asyncio.to_thread(local_overview)
    started = time.monotonic()
    if item.transport == "ssh":
        # SSH threads start from a project on this client and sync it to the host.
        projects = await asyncio.to_thread(local_projects) if item.enabled else []
        return EnvironmentOverview(
            env_id=item.id,
            name=item.name,
            address=item.address,
            online=item.online,
            projects=projects,
            project_count=len(projects),
            latency_ms=item.latency_ms,
        )
    try:
        async with asyncio.timeout(PROBE_TIMEOUT_S):
            raw = await get_pairing().overview(item.id)
        remote = EnvironmentOverview.model_validate(raw)
        return EnvironmentOverview(
            env_id=item.id,
            name=item.name,
            address=item.address,
            online=True,
            latency_ms=max(1, round((time.monotonic() - started) * 1000)),
            projects=remote.projects,
            project_count=len(remote.projects),
            thread_count=remote.thread_count,
            threads=remote.threads,
        )
    except (PairingError, ValueError, TimeoutError) as exc:
        log.info("Cannot read project overview for %s: %s", item.id, type(exc).__name__)
        return EnvironmentOverview(
            env_id=item.id,
            name=item.name,
            address=item.address,
            online=False,
            error="pair_again"
            if isinstance(exc, PairingError) and exc.status == 401
            else "unavailable",
        )

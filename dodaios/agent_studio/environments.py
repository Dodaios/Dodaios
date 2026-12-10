"""Execution environment providers, Tier A local workspace isolation, and lazy probes.

Phase 1 ships **Tier A Managed Local Workspace** (isolated session folder or Git
worktree via ``dodaios.missions.isolation.worktree.WorktreeManager``) with
canonical ``/workspace``, ``/session/uploads``, and ``/session/outputs`` layout,
``path_safety`` containment, ``NO_WINDOW_CREATIONFLAGS``, UTF-8 decoding, and
``ProcessTree`` + ``DescendantTracker`` reaping.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import time
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from dodaios.agent_studio.atomic_io import atomic_write_bytes, sha256_file, stage_upload_bytes
from dodaios.agent_studio.models import (
    ArtifactBucket,
    ArtifactEntry,
    EnvironmentConfig,
    EnvironmentProbe,
    InvalidStateError,
)
from dodaios.core.path_safety import UnsafePathError, contained_path, is_safe_name, safe_child
from dodaios.core.paths import repo_root, resolve_outputs_root
from dodaios.core.process_tree import (
    TURN_MARKER_ENV,
    DescendantTracker,
    kill_with_descendants,
    make_process_tree,
)
from dodaios.core.process_utils import (
    NO_WINDOW_CREATIONFLAGS,
    no_feedback_startupinfo,
    resolve_executable,
)

log = logging.getLogger(__name__)
_PROBE_TTL_S = 15.0
_DOCKER_PROBE_TIMEOUT_S = 2.5


@dataclass(frozen=True, slots=True)
class CommandResult:
    """Outcome of one contained command executed inside a session workspace."""

    exit_code: int
    stdout: str
    stderr: str
    duration_ms: int
    timed_out: bool = False
    cancelled: bool = False


@dataclass(frozen=True, slots=True)
class SessionWorkspace:
    """Canonical directory layout bound to one agent session."""

    root: Path
    workspace_dir: Path
    uploads_dir: Path
    outputs_dir: Path
    config: EnvironmentConfig

    def resolve_workspace_path(self, rel_path: str) -> Path:
        return contained_path(self.workspace_dir, rel_path)

    def resolve_upload_path(self, filename: str) -> Path:
        return safe_child(self.uploads_dir, filename)

    def resolve_output_path(self, rel_path: str) -> Path:
        return contained_path(self.outputs_dir, rel_path)


class EnvironmentProvider(Protocol):
    """Protocol implemented by execution environment backends."""

    def prepare_session_workspace(
        self, agent_id: str, session_id: str, config: EnvironmentConfig
    ) -> SessionWorkspace: ...

    async def run_command(
        self,
        workspace: SessionWorkspace,
        argv: Sequence[str],
        *,
        timeout_s: float = 120.0,
        env: Mapping[str, str] | None = None,
        cancel_event: asyncio.Event | None = None,
    ) -> CommandResult: ...

    def stage_upload(
        self, workspace: SessionWorkspace, filename: str, data: bytes
    ) -> ArtifactEntry: ...

    def write_output(
        self, workspace: SessionWorkspace, rel_path: str, data: bytes
    ) -> ArtifactEntry: ...

    def list_artifacts(self, workspace: SessionWorkspace) -> dict[str, list[ArtifactEntry]]: ...

    async def probe_environments(self, *, force: bool = False) -> dict[str, EnvironmentProbe]: ...


def _default_studio_outputs_root() -> Path:
    return resolve_outputs_root(repo_root()) / "agent-studio"


def _file_created_iso(path: Path) -> str:
    try:
        ts = path.stat().st_mtime
    except OSError:  # file disappeared or stat unsupported; fall back to current time
        ts = time.time()
    return datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _scan_bucket(bucket_dir: Path, bucket: ArtifactBucket) -> list[ArtifactEntry]:
    if not bucket_dir.is_dir():
        return []
    entries: list[ArtifactEntry] = []
    for path in sorted(bucket_dir.rglob("*")):
        if not path.is_file() or path.name.endswith(".tmp"):
            continue
        try:
            contained_path(bucket_dir, path)
            rel_inner = path.relative_to(bucket_dir).as_posix()
            size = path.stat().st_size
            digest = sha256_file(path)
        except (OSError, UnsafePathError) as exc:
            log.debug("environments: skipping unreadable artifact %s: %s", path, exc)
            continue
        entries.append(
            ArtifactEntry(
                bucket=bucket,
                name=path.name,
                rel_path=f"{bucket}/{rel_inner}",
                size=size,
                sha256=digest,
                created_at=_file_created_iso(path),
            )
        )
    return entries


class LocalWorkspaceProvider:
    """Tier A Managed Local Workspace + Git worktree provider with lazy probes."""

    def __init__(self, *, base_root: Path | None = None) -> None:
        self._base_root = (
            base_root.resolve() if base_root is not None else _default_studio_outputs_root()
        )
        self._probe_cache: tuple[float, dict[str, EnvironmentProbe]] | None = None

    @property
    def base_root(self) -> Path:
        return self._base_root

    def prepare_session_workspace(
        self, agent_id: str, session_id: str, config: EnvironmentConfig
    ) -> SessionWorkspace:
        """Create canonical workspace/uploads/outputs directories; fail closed on unready tiers."""
        if config.tier == "container_sandbox":
            raise InvalidStateError(
                "Container sandbox tier requires a running Docker daemon (Phase 3)."
            )
        if config.tier == "remote_ssh":
            raise InvalidStateError("Remote SSH tier requires a paired remote computer (Phase 3).")
        if not is_safe_name(agent_id) or not is_safe_name(session_id):
            raise UnsafePathError("agent_id and session_id must be safe path components")

        agent_dir = safe_child(self._base_root, agent_id)
        session_root = safe_child(agent_dir, session_id)
        uploads_dir = session_root / "session" / "uploads"
        outputs_dir = session_root / "session" / "outputs"
        uploads_dir.mkdir(parents=True, exist_ok=True)
        outputs_dir.mkdir(parents=True, exist_ok=True)
        workspace_dir = self._resolve_workspace_dir(session_root, agent_id, session_id, config)
        return SessionWorkspace(
            root=session_root,
            workspace_dir=workspace_dir,
            uploads_dir=uploads_dir,
            outputs_dir=outputs_dir,
            config=config,
        )

    def workspace_from_root(
        self, workspace_root: str | Path, config: EnvironmentConfig | None = None
    ) -> SessionWorkspace:
        """Reconstruct a :class:`SessionWorkspace` from a persisted ``workspace_root``."""
        root = Path(workspace_root).resolve()
        uploads_dir = root / "session" / "uploads"
        outputs_dir = root / "session" / "outputs"
        uploads_dir.mkdir(parents=True, exist_ok=True)
        outputs_dir.mkdir(parents=True, exist_ok=True)
        resolved_cfg = config or EnvironmentConfig()
        workspace_dir = root / "workspace"
        if resolved_cfg.workspace_mode == "attached_repo" and resolved_cfg.repo_path:
            attached = Path(resolved_cfg.repo_path).expanduser().resolve()
            if attached.is_dir():
                workspace_dir = attached
        else:
            workspace_dir.mkdir(parents=True, exist_ok=True)
        return SessionWorkspace(
            root=root,
            workspace_dir=workspace_dir,
            uploads_dir=uploads_dir,
            outputs_dir=outputs_dir,
            config=resolved_cfg,
        )

    def _resolve_workspace_dir(
        self, session_root: Path, agent_id: str, session_id: str, config: EnvironmentConfig
    ) -> Path:
        if config.workspace_mode == "attached_repo" and config.repo_path:
            repo = Path(config.repo_path).expanduser().resolve()
            if not repo.is_dir():
                raise InvalidStateError(f"Attached repository folder does not exist: {repo}")
            return repo
        if config.workspace_mode == "git_worktree" and config.repo_path:
            repo = Path(config.repo_path).expanduser().resolve()
            if not repo.is_dir():
                raise InvalidStateError(f"Git worktree repository does not exist: {repo}")
            from dodaios.missions.isolation.worktree import (
                SourceCheckoutUnavailableError,
                WorktreeManager,
            )

            manager = WorktreeManager(repo_root=repo, outputs_root=session_root)
            try:
                return manager.create(mission_slug=agent_id, task_id=session_id, needs_repo=True)
            except (SourceCheckoutUnavailableError, OSError, ValueError) as exc:
                raise InvalidStateError(f"Could not create git worktree: {exc}") from exc

        workspace_dir = session_root / "workspace"
        workspace_dir.mkdir(parents=True, exist_ok=True)
        return workspace_dir

    async def run_command(
        self,
        workspace: SessionWorkspace,
        argv: Sequence[str],
        *,
        timeout_s: float = 120.0,
        env: Mapping[str, str] | None = None,
        cancel_event: asyncio.Event | None = None,
    ) -> CommandResult:
        """Execute *argv* inside ``workspace.workspace_dir`` with process-tree containment."""
        if not argv:
            raise ValueError("command argv must not be empty")
        cmd = [resolve_executable(str(argv[0])), *(str(arg) for arg in argv[1:])]
        marker = f"agent-studio-{uuid.uuid4().hex[:12]}"
        child_env = os.environ.copy()
        if env:
            child_env.update({str(k): str(v) for k, v in env.items()})
        child_env[TURN_MARKER_ENV] = marker

        tree = make_process_tree(f"agent-studio:{workspace.root.name}")
        tracker: DescendantTracker | None = None
        started = time.monotonic()
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=str(workspace.workspace_dir),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=child_env,
            creationflags=NO_WINDOW_CREATIONFLAGS,
            startupinfo=no_feedback_startupinfo(),
        )
        try:
            if proc.pid:
                try:
                    tree.assign(proc.pid)
                except OSError as exc:
                    log.debug("environments: job assignment skipped for pid %s: %s", proc.pid, exc)
                tracker = DescendantTracker(proc.pid, marker=marker)
                tracker.start()
            return await self._await_process(
                proc, started, timeout_s=timeout_s, cancel_event=cancel_event
            )
        finally:
            if proc.returncode is None:
                kill_with_descendants(proc)
            if tracker is not None:
                tracker.close()
            tree.close()

    @staticmethod
    async def _await_process(
        proc: asyncio.subprocess.Process,
        started: float,
        *,
        timeout_s: float,
        cancel_event: asyncio.Event | None,
    ) -> CommandResult:
        comm_task: asyncio.Task[tuple[bytes, bytes]] = asyncio.create_task(proc.communicate())
        cancel_task: asyncio.Task[bool] | None = (
            asyncio.create_task(cancel_event.wait()) if cancel_event is not None else None
        )
        wait_set: set[asyncio.Task[object]] = {comm_task}
        if cancel_task is not None:
            wait_set.add(cancel_task)
        done, pending = await asyncio.wait(
            wait_set, timeout=max(0.1, float(timeout_s)), return_when=asyncio.FIRST_COMPLETED
        )
        timed_out = not done
        cancelled = cancel_task is not None and cancel_task in done and comm_task not in done
        if timed_out or cancelled:
            kill_with_descendants(proc)
            for task in pending:
                task.cancel()
            raw_out, raw_err = await _collect_cancelled(comm_task)
            return CommandResult(
                exit_code=-1,
                stdout=raw_out.decode("utf-8", errors="replace"),
                stderr=raw_err.decode("utf-8", errors="replace"),
                duration_ms=int((time.monotonic() - started) * 1000),
                timed_out=timed_out,
                cancelled=cancelled,
            )
        if cancel_task is not None:
            cancel_task.cancel()
        raw_out, raw_err = comm_task.result()
        return CommandResult(
            exit_code=int(proc.returncode if proc.returncode is not None else 0),
            stdout=raw_out.decode("utf-8", errors="replace"),
            stderr=raw_err.decode("utf-8", errors="replace"),
            duration_ms=int((time.monotonic() - started) * 1000),
        )

    def stage_upload(
        self, workspace: SessionWorkspace, filename: str, data: bytes
    ) -> ArtifactEntry:
        target, digest, size = stage_upload_bytes(workspace.uploads_dir, filename, data)
        return ArtifactEntry(
            bucket="uploads",
            name=target.name,
            rel_path=f"uploads/{target.name}",
            size=size,
            sha256=digest,
            created_at=_file_created_iso(target),
        )

    def write_output(
        self, workspace: SessionWorkspace, rel_path: str, data: bytes
    ) -> ArtifactEntry:
        target = workspace.resolve_output_path(rel_path)
        atomic_write_bytes(target, data)
        rel_inner = target.relative_to(workspace.outputs_dir).as_posix()
        return ArtifactEntry(
            bucket="outputs",
            name=target.name,
            rel_path=f"outputs/{rel_inner}",
            size=len(data),
            sha256=sha256_file(target),
            created_at=_file_created_iso(target),
        )

    def list_artifacts(self, workspace: SessionWorkspace) -> dict[str, list[ArtifactEntry]]:
        return {
            "uploads": _scan_bucket(workspace.uploads_dir, "uploads"),
            "outputs": _scan_bucket(workspace.outputs_dir, "outputs"),
        }

    async def probe_environments(self, *, force: bool = False) -> dict[str, EnvironmentProbe]:
        now = time.monotonic()
        if not force and self._probe_cache and (now - self._probe_cache[0]) < _PROBE_TTL_S:
            return dict(self._probe_cache[1])
        local_p, docker_p, ssh_p = await asyncio.gather(
            asyncio.to_thread(_probe_local_workspace),
            _probe_docker_sandbox(),
            asyncio.to_thread(_probe_remote_ssh),
        )
        result = {
            "local_workspace": local_p,
            "container_sandbox": docker_p,
            "remote_ssh": ssh_p,
        }
        self._probe_cache = (time.monotonic(), result)
        return dict(result)


async def _collect_cancelled(task: asyncio.Task[tuple[bytes, bytes]]) -> tuple[bytes, bytes]:
    try:
        return await asyncio.wait_for(task, timeout=1.0)
    except (asyncio.CancelledError, TimeoutError, OSError):  # killed child pipes may close early
        return b"", b""


def _probe_local_workspace() -> EnvironmentProbe:
    detail = (
        "Isolated workspace & Git worktree ready"
        if shutil.which("git")
        else "Isolated local workspace ready (git not detected on PATH)"
    )
    return EnvironmentProbe(available=True, detail=detail)


async def _probe_docker_sandbox() -> EnvironmentProbe:
    docker_bin = shutil.which("docker")
    if not docker_bin:
        return EnvironmentProbe(
            available=False, detail="Docker CLI not installed (Phase 3 optional)"
        )
    try:
        proc = await asyncio.create_subprocess_exec(
            docker_bin,
            "info",
            "--format",
            "{{.ServerVersion}}",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            creationflags=NO_WINDOW_CREATIONFLAGS,
            startupinfo=no_feedback_startupinfo(),
        )
        try:
            raw_out, _ = await asyncio.wait_for(proc.communicate(), timeout=_DOCKER_PROBE_TIMEOUT_S)
        except TimeoutError:  # daemon did not answer inside bounded probe budget
            kill_with_descendants(proc)
            return EnvironmentProbe(
                available=False, detail="Docker daemon probe timed out (Phase 3 optional)"
            )
        if proc.returncode == 0:
            ver = raw_out.decode("utf-8", errors="replace").strip()
            suffix = f" v{ver}" if ver else ""
            return EnvironmentProbe(
                available=True,
                detail=f"Docker daemon{suffix} reachable (container tier activates in Phase 3)",
            )
        return EnvironmentProbe(
            available=False, detail="Docker daemon not running (Phase 3 optional)"
        )
    except OSError as exc:
        log.debug("environments: docker probe failed: %s", exc)
        return EnvironmentProbe(
            available=False, detail="Docker daemon unavailable (Phase 3 optional)"
        )


def _probe_remote_ssh() -> EnvironmentProbe:
    try:
        from dodaios.computers.store import ComputerStore

        computers = ComputerStore().all()
    except Exception as exc:  # noqa: BLE001  # broad-except: probe never breaks overview page
        log.debug("environments: remote computers probe failed: %s", exc)
        return EnvironmentProbe(available=False, detail="No remote computers paired yet")
    if not computers:
        return EnvironmentProbe(available=False, detail="No remote computers paired yet")
    count = len(computers)
    noun = "computer" if count == 1 else "computers"
    return EnvironmentProbe(
        available=True,
        detail=f"{count} paired remote {noun} detected (remote tier activates in Phase 3)",
    )


__all__ = ["CommandResult", "EnvironmentProvider", "LocalWorkspaceProvider", "SessionWorkspace"]

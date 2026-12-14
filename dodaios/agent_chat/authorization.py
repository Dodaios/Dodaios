"""Delegated worker authorization envelopes (fail-closed, monotonic narrowing).

When a coordinator delegates work to a worker or sub-agent, the worker may only
act within an explicit :class:`WorkerAuthorizationEnvelope`. Every check is
fail-closed and raises :class:`DelegatedAuthorizationError` (a
:class:`PermissionError` subclass) with a structured ``code`` and ``detail``.

Child envelopes derived via :meth:`WorkerAuthorizationEnvelope.narrow` are
strictly monotonic: a delegated worker can never widen its parent's allowed
roots, allowed tools, allowed MCP servers, git write permission, or shell
execution permission, nor drop any denied tool.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from uuid import uuid4

from dodaios.core.path_guards import PathGuardError, reject_reparse_or_symlink_components

#: Tool names recognized as shell/command execution surfaces (case-folded).
SHELL_TOOL_NAMES: frozenset[str] = frozenset(
    {
        "runcommand",
        "run_command",
        "run-command",
        "shell",
        "bash",
        "exec",
        "execute_command",
    }
)

#: Read-only git operations permitted even when ``allow_git_write`` is False.
#: Any other git operation (including unknown ones) is treated fail-closed as a write.
GIT_READ_OPS: frozenset[str] = frozenset(
    {
        "state",
        "status",
        "diff",
        "log",
        "show",
        "worktrees",
        "pull_requests",
        "branches",
        "branch_list",
    }
)


class DelegatedAuthorizationError(PermissionError):
    """Raised when a delegated worker attempts an action outside its envelope."""

    def __init__(self, detail: str, *, code: str = "authorization_denied") -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


def _normalize_roots(roots: Iterable[Path | str]) -> tuple[Path, ...]:
    unique: list[Path] = []
    seen: set[str] = set()
    for raw in roots:
        resolved = Path(raw).expanduser().resolve()
        key = os.path.normcase(str(resolved))
        if key not in seen:
            seen.add(key)
            unique.append(resolved)
    return tuple(unique)


def _is_within_root(candidate: Path, root: Path) -> bool:
    if candidate.is_relative_to(root):
        return True
    # Case-insensitive fallback on Windows / case-insensitive filesystems.
    cand_norm = os.path.normcase(str(candidate))
    root_norm = os.path.normcase(str(root)).rstrip("\\/")
    return cand_norm == root_norm or cand_norm.startswith(root_norm + os.sep)


def _intersect_roots(
    parent_roots: tuple[Path, ...], requested_roots: tuple[Path, ...]
) -> tuple[Path, ...]:
    """Compute the exact directory-subtree intersection of two root tuples."""
    if not parent_roots or not requested_roots:
        return ()
    out: list[Path] = []
    seen: set[str] = set()
    for req in requested_roots:
        for parent in parent_roots:
            narrowed: Path | None = None
            if _is_within_root(req, parent):
                narrowed = req
            elif _is_within_root(parent, req):
                narrowed = parent
            if narrowed is not None:
                key = os.path.normcase(str(narrowed))
                if key not in seen:
                    seen.add(key)
                    out.append(narrowed)
    return tuple(out)


def _lexical_relative_to(target: Path, root: Path) -> str | None:
    """Return a POSIX relative string if *target* sits lexically inside *root*."""
    if target.is_relative_to(root):
        return target.relative_to(root).as_posix()
    target_norm = os.path.normcase(str(target))
    root_norm = os.path.normcase(str(root)).rstrip("\\/")
    if target_norm == root_norm:
        return "."
    if target_norm.startswith(root_norm + os.sep):
        suffix = str(target)[len(root_norm) + 1 :]
        return suffix.replace("\\", "/")
    return None


@dataclass(frozen=True)
class WorkerAuthorizationEnvelope:
    """Immutable, fail-closed capability envelope for a delegated worker."""

    session_id: str
    worker_id: str
    allowed_roots: tuple[Path, ...] = ()
    allowed_tools: frozenset[str] | None = None
    denied_tools: frozenset[str] = frozenset()
    allow_git_write: bool = False
    allow_shell: bool = False
    allowed_mcp_servers: frozenset[str] | None = None
    parent_envelope_id: str | None = None
    envelope_id: str = field(default_factory=lambda: uuid4().hex)

    def __post_init__(self) -> None:
        if not isinstance(self.session_id, str) or not self.session_id.strip():
            raise ValueError("session_id must be a non-empty string")
        if not isinstance(self.worker_id, str) or not self.worker_id.strip():
            raise ValueError("worker_id must be a non-empty string")
        object.__setattr__(self, "allowed_roots", _normalize_roots(self.allowed_roots))
        if self.allowed_tools is not None:
            object.__setattr__(
                self,
                "allowed_tools",
                frozenset(str(t).strip() for t in self.allowed_tools if str(t).strip()),
            )
        object.__setattr__(
            self,
            "denied_tools",
            frozenset(str(t).strip() for t in self.denied_tools if str(t).strip()),
        )
        if self.allowed_mcp_servers is not None:
            object.__setattr__(
                self,
                "allowed_mcp_servers",
                frozenset(str(s).strip() for s in self.allowed_mcp_servers if str(s).strip()),
            )
        object.__setattr__(self, "allow_git_write", bool(self.allow_git_write))
        object.__setattr__(self, "allow_shell", bool(self.allow_shell))

    def authorize_tool(self, tool_name: str) -> None:
        """Authorize invoking *tool_name* under this envelope (fail-closed)."""
        name = tool_name.strip() if isinstance(tool_name, str) else ""
        if not name:
            raise DelegatedAuthorizationError("Tool name must not be empty.", code="invalid_tool")

        folded = name.casefold()
        denied_folded = {t.casefold() for t in self.denied_tools}
        if folded in denied_folded:
            raise DelegatedAuthorizationError(
                f"Tool {name!r} is explicitly denied for worker {self.worker_id!r}.",
                code="tool_denied",
            )
        if folded in SHELL_TOOL_NAMES and not self.allow_shell:
            raise DelegatedAuthorizationError(
                f"Shell tool {name!r} is not permitted for worker {self.worker_id!r}.",
                code="shell_denied",
            )
        if self.allowed_tools is not None:
            allowed_folded = {t.casefold() for t in self.allowed_tools}
            if folded not in allowed_folded:
                raise DelegatedAuthorizationError(
                    f"Tool {name!r} is not in the allowed tool set for worker {self.worker_id!r}.",
                    code="tool_not_allowed",
                )

    def authorize_path(
        self,
        path: str | Path,
        *,
        cwd: Path | None = None,
        is_reparse_or_symlink: Callable[[Path], bool] | None = None,
    ) -> Path:
        """Authorize filesystem access to *path* inside ``allowed_roots`` (fail-closed).

        Lexically rejects symlinks and Windows NTFS junctions before resolving.
        """
        if not self.allowed_roots:
            raise DelegatedAuthorizationError(
                f"Worker {self.worker_id!r} has no allowed filesystem roots.",
                code="no_allowed_roots",
            )
        raw = str(path) if isinstance(path, Path) else path
        if not isinstance(raw, str) or not raw.strip():
            raise DelegatedAuthorizationError("Path must not be empty.", code="invalid_path")
        if any(ord(ch) < 32 for ch in raw):
            raise DelegatedAuthorizationError(
                "Path contains control characters.", code="invalid_path"
            )

        candidate = Path(os.path.expanduser(raw.strip()))
        if not candidate.is_absolute():
            base = Path(cwd) if cwd is not None else self.allowed_roots[0]
            base_resolved = base.resolve()
            matching_root = next(
                (root for root in self.allowed_roots if _is_within_root(base_resolved, root)),
                None,
            )
            if matching_root is None:
                raise DelegatedAuthorizationError(
                    f"Working directory {str(base)!r} is outside allowed roots.",
                    code="path_outside_root",
                )
            lexical_target = base_resolved / candidate
            rel_str = _lexical_relative_to(lexical_target, matching_root)
            if rel_str is None:
                raise DelegatedAuthorizationError(
                    f"Path {raw!r} escapes allowed roots.",
                    code="path_outside_root",
                )
            # Reject raw traversal segments directly on relative input before normalization.
            raw_segments = [seg for seg in raw.strip().replace("\\", "/").split("/") if seg]
            if any(seg == ".." for seg in raw_segments):
                raise DelegatedAuthorizationError(
                    f"Path {raw!r} contains disallowed traversal ('..').",
                    code="traversal",
                )
        else:
            matching_root = None
            rel_str = None
            for root in self.allowed_roots:
                maybe_rel = _lexical_relative_to(candidate, root)
                if maybe_rel is not None:
                    matching_root = root
                    rel_str = maybe_rel
                    break
            if matching_root is None or rel_str is None:
                raise DelegatedAuthorizationError(
                    f"Path {raw!r} is outside allowed roots for worker {self.worker_id!r}.",
                    code="path_outside_root",
                )

        if rel_str == ".":
            return matching_root

        try:
            resolved = reject_reparse_or_symlink_components(
                matching_root,
                rel_str,
                is_reparse_or_symlink=is_reparse_or_symlink,
            )
        except PathGuardError as exc:
            raise DelegatedAuthorizationError(str(exc), code=exc.code) from exc

        if not any(_is_within_root(resolved, root) for root in self.allowed_roots):
            raise DelegatedAuthorizationError(
                f"Resolved path {str(resolved)!r} is outside allowed roots.",
                code="path_outside_root",
            )
        return resolved

    def authorize_git_op(self, op: str) -> None:
        """Authorize a git operation (read-only allowed; writes require ``allow_git_write``)."""
        normalized = op.strip().lower() if isinstance(op, str) else ""
        if not normalized:
            raise DelegatedAuthorizationError(
                "Git operation must not be empty.", code="invalid_git_op"
            )
        if normalized in GIT_READ_OPS:
            return
        if not self.allow_git_write:
            raise DelegatedAuthorizationError(
                f"Git write operation {normalized!r} is not permitted for worker "
                f"{self.worker_id!r}.",
                code="git_write_denied",
            )

    def authorize_mcp_server(self, server_name: str) -> None:
        """Authorize access to MCP server *server_name* (fail-closed when allowlisted)."""
        name = server_name.strip() if isinstance(server_name, str) else ""
        if not name:
            raise DelegatedAuthorizationError(
                "MCP server name must not be empty.", code="invalid_mcp_server"
            )
        if self.allowed_mcp_servers is not None:
            allowed_folded = {s.casefold() for s in self.allowed_mcp_servers}
            if name.casefold() not in allowed_folded:
                raise DelegatedAuthorizationError(
                    f"MCP server {name!r} is not permitted for worker {self.worker_id!r}.",
                    code="mcp_server_denied",
                )

    def narrow(
        self,
        *,
        worker_id: str,
        session_id: str | None = None,
        allowed_roots: Iterable[Path | str] | None = None,
        allowed_tools: Iterable[str] | None = None,
        denied_tools: Iterable[str] = (),
        allow_git_write: bool | None = None,
        allow_shell: bool | None = None,
        allowed_mcp_servers: Iterable[str] | None = None,
        envelope_id: str | None = None,
    ) -> WorkerAuthorizationEnvelope:
        """Derive a strictly narrower child envelope (monotonic attenuation).

        - ``allowed_roots``: directory-subtree intersection with parent's roots.
        - ``denied_tools``: union with parent's denied tools.
        - ``allowed_tools``: intersection with parent's allowlist, minus denied tools.
        - ``allow_git_write`` / ``allow_shell``: logical AND with parent's flags.
        - ``allowed_mcp_servers``: intersection with parent's MCP allowlist.
        """
        next_roots = (
            self.allowed_roots
            if allowed_roots is None
            else _intersect_roots(self.allowed_roots, _normalize_roots(allowed_roots))
        )
        next_denied = self.denied_tools | frozenset(
            str(t).strip() for t in denied_tools if str(t).strip()
        )
        denied_folded = {t.casefold() for t in next_denied}

        req_tools = (
            None
            if allowed_tools is None
            else frozenset(str(t).strip() for t in allowed_tools if str(t).strip())
        )
        if self.allowed_tools is None and req_tools is None:
            next_allowed_tools: frozenset[str] | None = None
        elif self.allowed_tools is None:
            assert req_tools is not None
            next_allowed_tools = frozenset(
                t for t in req_tools if t.casefold() not in denied_folded
            )
        elif req_tools is None:
            next_allowed_tools = frozenset(
                t for t in self.allowed_tools if t.casefold() not in denied_folded
            )
        else:
            req_folded = {t.casefold() for t in req_tools}
            next_allowed_tools = frozenset(
                t
                for t in self.allowed_tools
                if t.casefold() in req_folded and t.casefold() not in denied_folded
            )

        req_mcp = (
            None
            if allowed_mcp_servers is None
            else frozenset(str(s).strip() for s in allowed_mcp_servers if str(s).strip())
        )
        if self.allowed_mcp_servers is None and req_mcp is None:
            next_mcp: frozenset[str] | None = None
        elif self.allowed_mcp_servers is None:
            next_mcp = req_mcp
        elif req_mcp is None:
            next_mcp = self.allowed_mcp_servers
        else:
            req_mcp_folded = {s.casefold() for s in req_mcp}
            next_mcp = frozenset(
                s for s in self.allowed_mcp_servers if s.casefold() in req_mcp_folded
            )

        next_git_write = self.allow_git_write and (
            True if allow_git_write is None else bool(allow_git_write)
        )
        next_shell = self.allow_shell and (True if allow_shell is None else bool(allow_shell))

        return WorkerAuthorizationEnvelope(
            session_id=session_id or self.session_id,
            worker_id=worker_id,
            allowed_roots=next_roots,
            allowed_tools=next_allowed_tools,
            denied_tools=next_denied,
            allow_git_write=next_git_write,
            allow_shell=next_shell,
            allowed_mcp_servers=next_mcp,
            parent_envelope_id=self.envelope_id,
            envelope_id=envelope_id or uuid4().hex,
        )


class EnvelopeRegistry:
    """Thread-safe registry of active worker authorization envelopes."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._by_worker: dict[str, WorkerAuthorizationEnvelope] = {}
        self._by_session: dict[str, WorkerAuthorizationEnvelope] = {}

    def register(
        self,
        envelope: WorkerAuthorizationEnvelope,
        *,
        bind_session: bool = False,
    ) -> WorkerAuthorizationEnvelope:
        """Register *envelope* by ``worker_id`` (and optionally ``session_id``)."""
        with self._lock:
            self._by_worker[envelope.worker_id] = envelope
            if bind_session:
                self._by_session[envelope.session_id] = envelope
        return envelope

    def get(
        self, *, worker_id: str | None = None, session_id: str | None = None
    ) -> WorkerAuthorizationEnvelope | None:
        """Look up an active envelope; ``worker_id`` takes precedence over ``session_id``."""
        with self._lock:
            if worker_id:
                hit = self._by_worker.get(worker_id)
                if hit is not None:
                    return hit
            if session_id:
                return self._by_session.get(session_id)
        return None

    def revoke(
        self, *, worker_id: str | None = None, session_id: str | None = None
    ) -> bool:
        """Remove an envelope binding by ``worker_id`` and/or ``session_id``."""
        removed = False
        with self._lock:
            if worker_id and worker_id in self._by_worker:
                env = self._by_worker.pop(worker_id)
                removed = True
                if self._by_session.get(env.session_id) is env:
                    self._by_session.pop(env.session_id, None)
            if session_id and session_id in self._by_session:
                self._by_session.pop(session_id, None)
                removed = True
        return removed

    def clear(self) -> None:
        with self._lock:
            self._by_worker.clear()
            self._by_session.clear()


_DEFAULT_REGISTRY = EnvelopeRegistry()


def get_default_registry() -> EnvelopeRegistry:
    """Return the process-wide default :class:`EnvelopeRegistry`."""
    return _DEFAULT_REGISTRY


def resolve_active_envelope(
    *,
    worker_id: str | None = None,
    session_id: str | None = None,
    envelope: WorkerAuthorizationEnvelope | None = None,
    registry: EnvelopeRegistry | None = None,
) -> WorkerAuthorizationEnvelope | None:
    """Resolve the active envelope: explicit argument first, then registry lookup."""
    if envelope is not None:
        return envelope
    reg = registry or _DEFAULT_REGISTRY
    return reg.get(worker_id=worker_id, session_id=session_id)


__all__ = [
    "GIT_READ_OPS",
    "SHELL_TOOL_NAMES",
    "DelegatedAuthorizationError",
    "EnvelopeRegistry",
    "WorkerAuthorizationEnvelope",
    "get_default_registry",
    "resolve_active_envelope",
]

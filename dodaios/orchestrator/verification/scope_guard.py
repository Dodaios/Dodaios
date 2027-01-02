"""Ownership of local delegated orders, from thread allocation to verdict.

Reservations are visible before any thread in a batch receives its first message.
Insertion order breaks ties. Git and filesystem probes never run under the lock.
"""

from __future__ import annotations

import asyncio
import logging
import ntpath
import os
import posixpath
import re
import threading
from dataclasses import replace
from pathlib import Path

from . import workdir
from .senior_contracts import OverlapResolution, ScopeClaim

log = logging.getLogger(__name__)
_claims: dict[str, ScopeClaim] = {}
_lock = threading.Lock()
# A path in prose, including quoted paths with spaces and optional line numbers.
_TOKEN = re.compile(
    r'''[`"']([\w./\\:+@ -]{1,500})[`"']|(?<![\w./\\:])@?((?:[a-zA-Z]:)?[\w./\\+-]+)'''
)
_OWNED = re.compile(r"(?im)^[ \t]*owned paths[ \t]*:[ \t]*(.+)$")
_EXCLUDED = re.compile(r"(?im)^[ \t]*do not modify[ \t]*:[ \t]*(.+)$")


def assignment_text(text: str) -> str:
    """Files named only on an exclusion line are neither targets nor claims."""
    return _EXCLUDED.sub("", text)


def normalize_path(raw: str, folder: str) -> str:
    """A literal inside this checkout, or empty for an unresolved or foreign path."""
    path = raw.strip().replace("\\", "/")
    root = folder.replace("\\", "/").rstrip("/")
    if not path or any(char in path for char in "\0\r\n*?[]") or path.startswith("//"):
        return ""
    if path.startswith("/") or ntpath.splitdrive(path)[0]:
        path = posixpath.normpath(path)
        prefix = root + "/"
        if os.name == "nt" or ntpath.splitdrive(root)[0]:
            matches = path.lower().startswith(prefix.lower())
        else:
            matches = path.startswith(prefix)
        if not matches:
            return ""
        path = path[len(prefix):]
    path = posixpath.normpath(path)
    if path in {".", ".."} or path.startswith(("../", "/")) or ":" in path:
        return ""
    if any(part.casefold() in {".git", ".worktrees"} for part in path.split("/")):
        return ""
    return path


def _paths(prompt: str, folder: Path, root: Path) -> tuple[str, ...]:
    # Strip the literal project prefix before tokenizing unquoted absolute paths
    # (including project folders with spaces). This also handles Windows separators.
    text = assignment_text(prompt).replace("\\", "/")
    if folder.parent != folder:
        text = text.replace(folder.as_posix() + "/", "./")
    explicit = _OWNED.findall(text)
    if explicit:
        text = " ".join(explicit)
        if any(c in text for c in "*?[]"):
            return ()
    else:
        text = re.sub(r"\b\w+://\S+", " ", text)
    prefix = folder.relative_to(root).as_posix()
    found: dict[str, None] = {}
    for match in _TOKEN.finditer(text):
        raw = (match[1] or match[2]).rstrip(".")
        raw = re.sub(r":\d+(?::\d+)?$", "", raw)
        if not explicit and not re.search(r"/|\.[a-zA-Z]\w*$", raw):
            continue
        if not raw or raw.startswith("-"):
            continue
        if not raw.startswith("/") and not ntpath.splitdrive(raw)[0]:
            raw = f"{prefix}/{raw}"
        path = normalize_path(raw, str(root))
        if not path and explicit:
            return ()
        if path:
            found[path] = None
        if len(found) > 64:
            return ()  # a partial list cannot establish exclusive ownership
    return tuple(found)


def _claim(run_id: str, folder: str, prompt: str) -> ScopeClaim:
    from dodaios.agentic_ide import git_ops
    from dodaios.rsi import repo_identity

    try:
        cwd = Path(folder).expanduser().resolve()
        checkout = git_ops.repo_root(cwd)
        root = checkout.resolve() if checkout else cwd
        repo = repo_identity.repo_id(root) if checkout else "path:" + os.path.normcase(str(root))
        return ScopeClaim(run_id, repo, str(root), _paths(prompt, cwd, root))
    except (OSError, ValueError, RuntimeError) as exc:
        log.warning("scope: cannot resolve project folder (%s)", exc)
        return ScopeClaim(run_id, "path:" + os.path.normcase(folder), folder)


def _same_repo(a: ScopeClaim, b: ScopeClaim) -> bool:
    # A renamed remote or a failed Git probe cannot separate two orders in one checkout.
    return a.repo_id == b.repo_id or os.path.normcase(a.folder) == os.path.normcase(b.folder)


async def reserve(run_id: str, folder: str, prompt: str, label: str) -> workdir.WorkDir | None:
    """Register before allocation, including when a batch opens every thread before sending."""
    claim = await asyncio.to_thread(_claim, run_id, folder, prompt)
    with _lock:
        parallel = any(_same_repo(other, claim) for other in _claims.values())
        _claims[run_id] = claim
    try:
        made = await asyncio.to_thread(workdir.for_new_thread, folder, label, parallel=parallel)
    except asyncio.CancelledError:
        cancel(run_id)
        raise
    if made:
        with _lock:
            if run_id in _claims:
                _claims[run_id] = replace(claim, folder=made.folder)
    return made


def cancel(run_id: str) -> None:
    """Drop unsent reservations on early return, failed creation or cancellation."""
    with _lock:
        claim = _claims.get(run_id)
        if claim and not claim.session_id:
            del _claims[run_id]


def release(run_id: str) -> None:
    """End this run's ownership, leaving later orders in the same session alone."""
    with _lock:
        _claims.pop(run_id, None)


def _overlap(ours: str, theirs: str) -> bool:
    a, b = ours.casefold() + "/", theirs.casefold() + "/"
    return a.startswith(b) or b.startswith(a)


def _resolve(claim: ScopeClaim, others: list[ScopeClaim]) -> OverlapResolution:
    if not others:
        return OverlapResolution(claim)
    shared = [c for c in others if os.path.normcase(c.folder) == os.path.normcase(claim.folder)]
    peers = shared or others
    paths = tuple(dict.fromkeys(p for c in peers for p in c.paths))
    overlaps = tuple(p for p in claim.paths if any(_overlap(p, q) for q in paths))
    if not claim.paths or not all(c.paths for c in peers):
        overlaps = ("unresolved scope",)
    if shared and overlaps:
        warning = (
            f"Shared checkout conflict ({', '.join(overlaps)}). "
            "Wait for the earlier order to finish or assign disjoint paths."
        )
    elif shared:
        warning = "Shared checkout. Edit only the owned paths and preserve other changes."
    elif overlaps:
        warning = f"Separate checkout. Coordinate before combining changes ({', '.join(overlaps)})."
    else:
        warning = "Separate checkout. Keep changes in this checkout."
    return OverlapResolution(claim, not shared, paths if shared else (), overlaps, warning)


def _excluded_paths(prompt: str, folder: str, project: str) -> tuple[str, ...]:
    lines = _EXCLUDED.findall(prompt)
    if not lines:
        return ()
    root, cwd = Path(project), Path(folder)
    if not cwd.is_relative_to(root):
        return ()
    return _paths("Owned paths: " + " ".join(lines), cwd, root)


async def activate(
    run_id: str, session_id: str, folder: str, prompt: str, *,
    owned: tuple[str, ...] | None = None,
) -> OverlapResolution:
    """Claim an existing thread or promote its reservation, preserving first-come priority."""
    with _lock:
        claim = _claims.get(run_id)
    if claim is None:
        claim = await asyncio.to_thread(_claim, run_id, folder, prompt)
    claim = replace(claim, session_id=session_id, paths=claim.paths if owned is None else owned)
    with _lock:
        _claims[run_id] = claim
        earlier = []
        for other in _claims.values():
            if other.run_id == run_id:
                break
            if _same_repo(other, claim) and other.session_id != session_id:
                earlier.append(other)
    resolution = _resolve(claim, earlier)
    if blocked(resolution):
        release(run_id)
    elif excluded := _excluded_paths(prompt, folder, claim.folder):
        boundaries = tuple(dict.fromkeys((*resolution.excluded, *excluded)))
        return replace(resolution, excluded=boundaries)
    return resolution


def blocked(resolution: OverlapResolution) -> bool:
    """A shared checkout cannot be assigned twice, even if the scope is uncertain."""
    return bool(resolution.overlaps and not resolution.isolated)


def boundaries(text: str, resolution: OverlapResolution) -> str:
    """Instructions for a runner, separate from the writer's visible message."""
    if not resolution.warning:
        return text
    owned = ", ".join(resolution.claim.paths) or "only files required by this order"
    excluded = ", ".join(resolution.excluded) or "other checkouts"
    return (
        f"{text}\n\n{resolution.warning}\nOwned paths (repository-relative): {owned}"
        f"\nDo not modify: {excluded}. Never stage or revert another agent's edits."
    )

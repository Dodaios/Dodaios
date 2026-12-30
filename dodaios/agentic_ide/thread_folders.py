"""Which folders a thread's diff panel and terminal drawer may read.

A thread runs in its project's folder or in a worktree of it, and the IDE
creates worktrees inside the repository (``<repo>/.worktrees/<branch>``). So
the folder routes answer for a folder inside a connected project or an open
workspace, and for nothing else on the machine.
"""

from __future__ import annotations

import threading
from pathlib import Path

from loguru import logger

from dodaios.platform.approved_paths import approved_path

# A native picker result is an explicit grant for this run of the app.
# Never add a request body, recent path, terminal output or saved chat cwd here.
_picked: set[Path] = set()
_lock = threading.Lock()


def _resolved(path: str | Path) -> Path | None:
    try:
        folder = Path(path).expanduser()
        if folder.is_absolute():
            return folder.resolve(strict=True)
    except (OSError, ValueError, RuntimeError):
        return None  # Missing roots and broken links cannot authorize a request.
    return None


def remember_picked_folder(path: str) -> None:
    """Called only after a successful choice in the native directory dialog."""
    folder = _resolved(path)
    if folder is not None and folder.is_dir():
        with _lock:
            _picked.add(folder)


def _still_chosen(path: str, chosen_id: str) -> Path | None:
    """The folder behind a stored path, unless the path leads elsewhere by now.

    A path without a link leads nowhere else. For one with a link the id says it: it was
    made from the folder the path led to when the person connected it.
    """
    from dodaios.agentic_ide.library import project_id_for

    folder = _resolved(path)
    if folder is None or folder == Path(path).expanduser() or project_id_for(path) == chosen_id:
        return folder
    logger.info("Agentic IDE: {} leads to another folder than the one connected", path)
    return None


def _known_roots() -> list[Path]:
    roots: list[tuple[str, str]] = []
    try:
        from dodaios.agentic_ide.library import list_projects

        roots += [
            (p.path, str(getattr(p, "id", "")))
            for p in list_projects(include_archived=False)
            if p.path and not getattr(p, "scratch", False)
        ]
    except Exception as exc:  # noqa: BLE001 - open workspaces still have their own grants
        logger.debug("Agentic IDE: project list unreadable for a folder check: {}", exc)
    try:
        from dodaios.agentic_ide.session import get_registry

        roots += [
            (str(session.folder), str(getattr(session, "folder_id", "")))
            for session in get_registry().sessions
            if session.folder
        ]
    except Exception as exc:  # noqa: BLE001 - an unavailable registry grants nothing
        logger.debug("Agentic IDE: workspace list unreadable for a folder check: {}", exc)
    with _lock:
        picked = list(_picked)
    return picked + [path for root in roots if (path := _still_chosen(*root)) is not None]


def approved_chat_roots() -> tuple[Path, ...]:
    """Active grants plus the dedicated private chat workspace, never the home directory."""
    from dodaios.core.paths import chat_workspace_dir

    roots = _known_roots()
    workspace = chat_workspace_dir()
    path = _resolved(workspace)
    if path is not None and not workspace.is_symlink() and path == workspace.absolute():
        roots = [*roots, path]
    return tuple(dict.fromkeys(roots))


def allowed_thread_folder(folder: str | Path) -> Path | None:
    """Return only an explicitly connected, picked or currently open folder."""
    path = approved_path(folder, _known_roots())
    return path if path is not None and path.is_dir() else None


def private_chat_folder() -> str:
    """Get the dedicated application folder without falling back to the user profile."""
    from dodaios.core.paths import chat_workspace_dir

    workspace = chat_workspace_dir()
    workspace.mkdir(mode=0o700, parents=True, exist_ok=True)
    if workspace.is_symlink() or workspace.resolve(strict=True) != workspace.absolute():
        raise PermissionError("Choose an approved working folder.")
    return str(workspace)


def require_chat_folder(folder: str) -> None:
    """A saved or queued chat must still have access when its next turn starts."""
    target = approved_path(folder, approved_chat_roots())
    if target is None or not target.is_dir():
        raise PermissionError("Select a connected project or choose an approved folder.")

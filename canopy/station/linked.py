"""Recognize local Git worktree metadata under an explicitly configured root.

Only branch registration markers are read. Target files, commands and checkouts
are never opened. Markers cannot grant access to chat content or arbitrary paths.
"""

from __future__ import annotations

import logging
from pathlib import Path
import stat

log = logging.getLogger(__name__)


def _plain(path: Path, folder: bool) -> bool:
    info = path.lstat()
    test = stat.S_ISDIR if folder else stat.S_ISREG
    return test(info.st_mode) and not getattr(info, "st_file_attributes", 0) & 0x400


def linked_workspaces(root: Path) -> list[Path]:
    if not root.is_absolute() or str(root).startswith(("//", "\\\\")):
        return []
    git = root / ".git"
    directory = git / "worktrees"
    try:
        if not (_plain(root, True) and _plain(git, True) and _plain(directory, True)):
            return []
        entries = list(directory.iterdir())[:2048]
    except FileNotFoundError:
        return []  # Packaged installations do not require a repository.
    except OSError as exc:
        log.debug("Branch list unavailable (%s)", type(exc).__name__)
        return []
    roots = set()
    for entry in entries:
        try:
            if not _plain(entry, True):
                continue
            marker = entry / "gitdir"
            if not _plain(marker, False) or marker.stat().st_size > 2048:
                continue
            line = marker.read_text(encoding="utf-8-sig").strip()
            if not line.isprintable() or line.startswith(("//", "\\\\")):
                continue
            path = Path(line)
            if path.name != ".git" or not path.is_absolute() or ".." in path.parts:
                continue
            # Keep unrelated network paths, ancestors and self-matches out.
            if (
                path.drive != root.drive
                or path.parent in root.parents
                or path.parent == root
            ):
                continue
            roots.add(path.parent)
        except (OSError, UnicodeError):
            continue  # Worktree registrations may disappear while an agent lands.
    return sorted(roots)

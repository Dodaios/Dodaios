"""Constrain caller-supplied paths to an explicit set of local directories."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path


def approved_path(
    raw: str | Path, roots: Iterable[Path], *, allow_missing: bool = False
) -> Path | None:
    """Check lexical containment before touching a target, then verify the real path.

    The caller supplies canonical roots from trusted application state. Neither
    the current process directory nor a request's working directory grants access.
    """
    try:
        path = Path(raw)
        # Expand only the current user's home. Never look up named accounts.
        if path.parts[:1] == ("~",):
            path = Path.home().joinpath(*path.parts[1:])
    except (ValueError, RuntimeError, OSError):
        return None  # Unknown home or malformed path.
    if not path.is_absolute() or ".." in path.parts:
        return None
    for root in roots:
        if not path.is_relative_to(root):
            continue
        try:
            # Rebuild from the approved prefix and refuse a redirected root.
            if root.resolve(strict=True) != root or not root.is_dir():
                continue
            target = root.joinpath(path.relative_to(root)).resolve(strict=not allow_missing)
            if target.is_relative_to(root) and (
                allow_missing or target.is_file() or target.is_dir()
            ):
                return target
        except (OSError, ValueError, RuntimeError):
            continue  # Gone, unreadable or cyclic links grant no access.
    return None

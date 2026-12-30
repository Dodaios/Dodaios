"""The files of this installation that hold a secret value on disk."""

from __future__ import annotations

import os
from pathlib import Path


def own_secret_files() -> tuple[Path, ...]:
    """Where they are; ``secret_paths.SECRET_PATTERNS`` knows each by its name."""
    from dodaios.core import paths
    from dodaios.core.config import _file_cred_stores
    from dodaios.core.control_key import control_key_file

    key, data = control_key_file(), paths.user_data_dir()
    return (
        *(store._path() for store in _file_cred_stores()),
        key,
        *key.parent.glob(f"{key.name}.*"),  # the key the operator started the app with
        data / "mobile" / "vapid.json",
        # What opens the processes that hold the terminals and the turns.
        *(data / "agentic_ide" / f"pty_host{instance}.json" for instance in ("", ".dev")),
        *(data / "agent_chat" / f"turn_host{instance}.json" for instance in ("", ".dev")),
    )


def is_own_secret_file(path: Path | int) -> bool:
    """Whether ``path``, or the open file of that number, is one of them, however it is reached.

    For whatever hands a file of an open folder, or an attached one, to the UI or
    to an assistant: the folder may be the home folder or the data folder itself.
    """
    for own in own_secret_files():
        try:
            if os.path.samefile(path, own):
                return True
        except OSError:  # that one does not exist here
            continue
    return False


def names_own_secret(root: Path, rel: str) -> bool:
    """Whether a commit of ``root`` calls one of them ``rel``, or a folder with one in it.

    By name, not by a look at the disk: a commit still holds one that is deleted since, or
    that only another branch has. Upper and lower case do not count.
    """
    asked = f"{rel.casefold()}/"
    return any(
        f"{own.relative_to(folder).as_posix().casefold()}/".startswith(asked)
        for kept in own_secret_files()
        for own, folder in ((kept, root), (kept.resolve(), root.resolve()))
        if own.is_relative_to(folder)
    )


def holds_own_secret(path: Path) -> bool:
    """:func:`is_own_secret_file`, and a folder with one of them in it."""
    if not path.is_dir():
        return is_own_secret_file(path)
    kept = [own for own in own_secret_files() if own.exists()]
    folders = {folder for own in kept for folder in (*own.parents, *own.resolve().parents)}
    return any(os.path.samefile(path, folder) for folder in folders)

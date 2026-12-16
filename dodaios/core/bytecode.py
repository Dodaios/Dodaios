"""Compiled modules ready before the start that imports them.

Python compiles a module the first time it is imported after its source
changed and keeps the result beside it. For this app that is about a thousand
modules before the window is usable: measured 2026-12-15 on a fast Linux
machine, the app answered its first request after 1.1 s with the compiled
files in place and after 3.1 s without them. Nothing compiled them ahead of
time, so the first start after an installation and after every update paid
for it while the person was looking at a loading window.

Two callers compile ahead instead: the installer's prefetch step (the whole
package, on every installation and update) and the main follower (the files
a fast-forward changed, before the restart that loads them).

A packaged build carries its modules compiled inside its archive and has
nothing to do here. A folder that cannot be written leaves everything as it
was: the modules compile at import, as before.
"""

from __future__ import annotations

import compileall
import sys
from collections.abc import Sequence
from pathlib import Path

#: Arguments kept well under the shortest command-line limit (Windows, 32,767 characters).
_FILES_PER_COMMAND = 100


def package_dir() -> Path:
    """The folder of the ``dodaios`` package this process runs from."""
    return Path(__file__).resolve().parents[1]


def is_packaged() -> bool:
    return bool(getattr(sys, "frozen", False))


def compile_package(root: Path | None = None, *, workers: int = 0) -> bool:
    """Compile every module under ``root`` whose compiled file is missing or stale.

    Returns ``True`` when all of them are compiled now. Never raises: a folder
    that cannot be written or a file that does not compile is reported as
    ``False`` and left to the import that needs it.
    """
    if is_packaged():
        return True
    target = package_dir() if root is None else root
    try:
        return bool(compileall.compile_dir(str(target), quiet=2, workers=workers))
    except (OSError, ValueError, NotImplementedError):  # no process pool here: one process
        pass
    try:
        return bool(compileall.compile_dir(str(target), quiet=2, workers=1))
    except (OSError, ValueError):  # unwritable folder: the modules compile at import instead
        return False


def compile_commands(python: str, files: Sequence[str]) -> list[list[str]]:
    """Commands that compile ``files`` in another process, a bounded number per command."""
    return [
        [python, "-m", "compileall", "-q", *files[start : start + _FILES_PER_COMMAND]]
        for start in range(0, len(files), _FILES_PER_COMMAND)
    ]


__all__ = ["compile_commands", "compile_package", "is_packaged", "package_dir"]

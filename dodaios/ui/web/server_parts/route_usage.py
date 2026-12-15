"""Which lazy route groups this person's window asks for, kept across starts.

The desktop app mounts about ninety route groups lazily
(``lazy_routes.py``): a group is imported at the first request for it. That
keeps the start short, and it made the first click on every view after every
start pay that view's import, 30 to 350 ms each on a fast machine and several
times a day because the app restarts several times a day.

The groups a window asked for are noted here, one small JSON list in the
state folder. The next start imports exactly those in the background once the
first screen is up, so the views this person opens are ready before the click
and the ones they never open stay unloaded.

A name is never dropped for age: a group that was warmed is not asked for
through the lazy shim again, so "not noted lately" cannot tell "not used" from
"already warm". The list is bounded by the number of groups that exist, and
names of groups that no longer exist are dropped on every write.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterable
from pathlib import Path

from loguru import logger

FILE_NAME = "route_groups_used.json"


def load(folder: Path) -> list[str]:
    """The noted group names, oldest first; empty when none or when the file is unreadable."""
    try:
        raw = json.loads((folder / FILE_NAME).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as exc:
        logger.warning("Route usage list unreadable ({}); starting a new one.", exc)
        return []
    if not isinstance(raw, list):
        return []
    return [name for name in raw if isinstance(name, str)]


def save(folder: Path, names: Iterable[str]) -> None:
    """Write the list, replacing the file in one step. Never raises."""
    ordered = list(dict.fromkeys(names))
    tmp = folder / f"{FILE_NAME}.{os.getpid()}.tmp"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(ordered), encoding="utf-8")
        os.replace(tmp, folder / FILE_NAME)
    except OSError as exc:
        # The list is a speed-up: without it the next start is as it was before.
        logger.warning("Route usage list not written ({}).", exc)
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            # Leftover temp file of a folder we could not write to; nothing reads it.
            pass


__all__ = ["FILE_NAME", "load", "save"]

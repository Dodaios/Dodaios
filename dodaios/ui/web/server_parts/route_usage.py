"""Which lazy route groups this person's window asks for, kept across starts.

The desktop app mounts about ninety route groups lazily
(``lazy_routes.py``): a group is imported at the first request for it. That
keeps the start short, and it made the first click on every view after every
start pay that view's import, 30 to 350 ms each on a fast machine and several
times a day because the app restarts several times a day.

The groups a window asked for are noted here, one small JSON file in the
state folder, in two lists:

- ``first_screen``: asked for while the first screen loaded. A start asks for
  about fifteen of them at once. Each was imported on its own thread while the
  others did the same, all contending for one interpreter lock, and the first
  answers took 1.2 to 2.5 s on an empty profile (2026-12-15). The next start
  imports them one after the other the moment the app can answer, which is
  normally before the window has finished starting.
- ``later``: asked for by a later click. The next start imports them in the
  background once the first screen is up, so the views this person opens are
  ready before the click and the ones they never open stay unloaded.

A name is never dropped for age: a group that was warmed is not asked for
through the lazy shim again, so "not noted lately" cannot tell "not used" from
"already warm". The list is bounded by the number of groups that exist, and
names of groups that no longer exist are dropped on every write.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from loguru import logger

FILE_NAME = "route_groups_used.json"


@dataclass(frozen=True)
class Usage:
    """The noted groups: asked for while the first screen loaded, and asked for later."""

    first_screen: tuple[str, ...] = ()
    later: tuple[str, ...] = ()


def _names(raw: object) -> tuple[str, ...]:
    if not isinstance(raw, list):
        return ()
    return tuple(dict.fromkeys(name for name in raw if isinstance(name, str)))


def load(folder: Path) -> Usage:
    """The noted group names; empty when nothing was noted or the file is unreadable."""
    try:
        raw = json.loads((folder / FILE_NAME).read_text(encoding="utf-8"))
    except FileNotFoundError:  # nothing noted yet: a first start or a new data folder
        return Usage()
    except (OSError, ValueError) as exc:
        logger.warning("Route usage list unreadable ({}); starting a new one.", exc)
        return Usage()
    if not isinstance(raw, dict):
        return Usage()
    first_screen = _names(raw.get("first_screen"))
    later = tuple(name for name in _names(raw.get("later")) if name not in first_screen)
    return Usage(first_screen=first_screen, later=later)


def save(folder: Path, usage: Usage) -> None:
    """Write the lists, replacing the file in one step. Never raises."""
    payload = {"first_screen": list(usage.first_screen), "later": list(usage.later)}
    tmp = folder / f"{FILE_NAME}.{os.getpid()}.tmp"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(payload), encoding="utf-8")
        os.replace(tmp, folder / FILE_NAME)
    except OSError as exc:
        # The list is a speed-up: without it the next start is as it was before.
        logger.warning("Route usage list not written ({}).", exc)
        try:
            tmp.unlink(missing_ok=True)
        except OSError:  # a leftover temp file in a folder we cannot write; nothing reads it
            pass


__all__ = ["FILE_NAME", "Usage", "load", "save"]

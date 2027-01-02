"""The icon this install shows right now: the product icon or the pet's face.

``dodaios.ui.app_icon`` decides whether the active pet's face is the app icon
(``[ui] pet_app_icon``, docs/pets.md "The app icon") and, when it is, records
the drawn ``.ico`` in ``<DATA_DIR>/app-icon/active.json``. This module only
reads that record, so every process that touches the Windows shell (the
desktop app, the bar, the picker) names the same icon without importing the
pet engine.

The Start-Menu shortcut is where Windows takes a taskbar button's icon from:
the button of a window whose AppUserModelID matches a shortcut shows that
shortcut's icon, whatever the window says. So the shortcut, the taskbar pins
and the per-window relaunch icon all ask :func:`app_icon_path`.
"""

from __future__ import annotations

import json
from pathlib import Path

from loguru import logger

#: The record ``dodaios.ui.app_icon`` keeps while the pet's face is the icon.
ACTIVE_RECORD = "active.json"


def active_record_path() -> Path:
    """``<DATA_DIR>/app-icon/active.json`` (per instance: each has its own data)."""
    from dodaios.core import config  # noqa: PLC0415 - DATA_DIR is resolved at runtime

    return Path(config.DATA_DIR) / "app-icon" / ACTIVE_RECORD


def recorded_pet_icon(kind: str = "ico") -> Path | None:
    """The pet's ``.ico`` (or ``kind="png"``) while it is the app icon, else ``None``."""
    path = active_record_path()
    if not path.is_file():  # the face is not the icon
        return None
    try:
        icon = Path(json.loads(path.read_text(encoding="utf-8"))[kind])
    except (OSError, ValueError, KeyError, TypeError) as exc:
        logger.debug("app icon record {} unreadable: {}", path, exc)
        return None
    # Only a file the record's own folder holds; anything else is not ours.
    if icon.parent != path.parent or not icon.is_file():
        return None
    return icon


def app_icon_path() -> Path:
    """The ``.ico`` for the shortcut, the pins and the windows of this install."""
    from dodaios.desktop_shell.icon_utils import project_icon_path  # noqa: PLC0415

    return recorded_pet_icon() or project_icon_path()


def app_icon_png() -> Path | None:
    """The PNG counterpart (the Dock, a Tk window on Linux and macOS)."""
    from dodaios.assets import bundled_app_icon_png  # noqa: PLC0415

    return recorded_pet_icon("png") or bundled_app_icon_png()

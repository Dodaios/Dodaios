"""Locate the official Devin CLI installation without starting it."""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path


def _augment_path() -> None:
    """Refresh GUI-launched PATH entries when the platform helper can do so."""
    try:
        from dodaios.core.path_augment import ensure_cli_paths

        ensure_cli_paths()
    except Exception:  # noqa: BLE001, S110 - detection remains useful without augmentation
        pass


def _official_locations() -> tuple[Path, ...]:
    """Entrypoints created by the vendor installers, in their documented locations."""
    home = Path.home()
    if sys.platform == "win32":
        local_app_data = os.environ.get("LOCALAPPDATA")
        if not local_app_data:
            return ()
        return (Path(local_app_data) / "devin" / "cli" / "bin" / "devin.exe",)

    xdg_data_home = Path(os.environ.get("XDG_DATA_HOME", home / ".local" / "share"))
    return (
        home / ".local" / "bin" / "devin",
        xdg_data_home / "devin" / "cli" / "_versions" / "current" / "bin" / "devin",
    )


def native_devin_data_dir() -> Path:
    """Return the vendor-managed root that retains CLI credentials and sessions."""
    if sys.platform == "win32":
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            return Path(local_app_data) / "devin"
    home = Path.home()
    return Path(os.environ.get("XDG_DATA_HOME", home / ".local" / "share")) / "devin"


def resolve_devin_binary() -> str | None:
    """Return a known CLI entrypoint from PATH or an official install location."""
    _augment_path()
    names = ("devin.exe", "devin.cmd", "devin") if sys.platform == "win32" else ("devin",)
    for name in names:
        if found := shutil.which(name):
            return found
    for candidate in _official_locations():
        if candidate.is_file():
            return str(candidate)
    return None

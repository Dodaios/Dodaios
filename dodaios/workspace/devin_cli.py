"""Locate the official Devin CLI installation without starting it."""

from __future__ import annotations

import logging
import os
import shutil
import sys
from pathlib import Path

log = logging.getLogger(__name__)

#: Where Devin Desktop keeps the CLI inside its own bundle. Measured on Windows;
#: the macOS and Linux paths follow the same bundle layout and are unverified.
_BUNDLE_BIN = ("resources", "app", "extensions", "windsurf", "devin", "bin")
_MAC_APPLICATIONS: tuple[Path, ...] = (Path("/Applications"),)
_LINUX_DESKTOP = Path("/usr/share/devin")


def _augment_path() -> None:
    """Refresh GUI-launched PATH entries when the platform helper can do so."""
    try:
        from dodaios.core.path_augment import ensure_cli_paths

        ensure_cli_paths()
    except Exception as exc:  # broad-except: detection still works on the inherited PATH
        log.debug("Devin CLI PATH augmentation failed: %s", type(exc).__name__)


def _official_locations() -> tuple[Path, ...]:
    """Entrypoints created by the vendor installers, in their documented locations."""
    home = Path.home()
    if sys.platform == "win32":
        local_app_data = os.environ.get("LOCALAPPDATA")
        if not local_app_data:
            return ()
        return (
            Path(local_app_data) / "devin" / "cli" / "bin" / "devin.exe",
            Path(local_app_data).joinpath("Programs", "Devin", *_BUNDLE_BIN, "devin.exe"),
        )

    xdg_data_home = Path(os.environ.get("XDG_DATA_HOME", home / ".local" / "share"))
    return (
        home / ".local" / "bin" / "devin",
        xdg_data_home / "devin" / "cli" / "_versions" / "current" / "bin" / "devin",
        *_desktop_bundles(home),
    )


def _desktop_bundles(home: Path) -> tuple[Path, ...]:
    """The CLI inside an installed Devin Desktop on macOS or Linux."""
    if sys.platform == "darwin":
        return tuple(
            root.joinpath("Devin.app", "Contents", "Resources", *_BUNDLE_BIN[1:], "devin")
            for root in (*_MAC_APPLICATIONS, home / "Applications")
        )
    return (_LINUX_DESKTOP.joinpath(*_BUNDLE_BIN, "devin"),)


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

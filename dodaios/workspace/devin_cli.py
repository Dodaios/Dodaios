"""Find the Devin CLI, and ask it who is signed in and which models it offers.

The sign-in stays in the CLI's own store: Dodaios never reads that file, it
only asks ``devin auth status``. These read-only questions, ``--version`` and
``models list`` are the only calls made outside a person's message.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

log = logging.getLogger(__name__)

#: Where Devin Desktop keeps the CLI inside its own bundle. Measured on Windows;
#: the macOS and Linux paths follow the same bundle layout and are unverified.
_BUNDLE_BIN = ("resources", "app", "extensions", "windsurf", "devin", "bin")
_MAC_APPLICATIONS: tuple[Path, ...] = (Path("/Applications"),)
_LINUX_DESKTOP = Path("/usr/share/devin")

#: A question must never start the CLI's shared background daemon.
_IN_PROCESS: Final[tuple[str, ...]] = ("--process-model", "in-process")
_TIMEOUT_S: Final[float] = 20.0
_STATUS_TTL_S: Final[float] = 5.0
_MODELS_TTL_S: Final[float] = 600.0

#: ``question -> (asked at, answer)``.
_ANSWERS: dict[str, tuple[float, Any]] = {}
_ANSWERS_LOCK = threading.Lock()


@dataclass(frozen=True, slots=True)
class DevinAccount:
    """What ``devin auth status`` says. No secret is part of it."""

    signed_in: bool
    name: str = ""
    email: str = ""
    tier: str = ""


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
        # Measured: ``auth status`` names %APPDATA%\devin\credentials.toml.
        app_data = os.environ.get("APPDATA")
        if app_data:
            return Path(app_data) / "devin"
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


def has_no_screen() -> bool:
    """Whether a browser opened here would reach nobody who can use it."""
    if os.environ.get("SSH_CONNECTION"):
        return True
    if sys.platform.startswith("linux"):
        return not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
    return False


def _run(*arguments: str) -> str | None:
    """What one read-only CLI question prints; None when it could not be asked."""
    binary = resolve_devin_binary()
    if binary is None:
        return None
    try:
        result = subprocess.run(
            [binary, *arguments, *_IN_PROCESS],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=_TIMEOUT_S,
            check=False,
            creationflags=NO_WINDOW_CREATIONFLAGS,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        log.info("module=devin question %s failed: %s", arguments[0], type(exc).__name__)
        return None
    return result.stdout if result.stdout.strip() else result.stderr


def forget_cached_answers() -> None:
    """Ask again next time: the sign-in just changed."""
    with _ANSWERS_LOCK:
        _ANSWERS.clear()


def _remembered(question: str, ttl: float, ask: Callable[[], Any]) -> Any:
    """``ask()``, reused while fresh; an unknown answer is never remembered."""
    with _ANSWERS_LOCK:
        kept = _ANSWERS.get(question)
    if kept is not None and time.monotonic() - kept[0] < ttl:
        return kept[1]
    answer = ask()
    if answer is not None:
        with _ANSWERS_LOCK:
            _ANSWERS[question] = (time.monotonic(), answer)
    return answer


def auth_status() -> DevinAccount | None:
    """Who is signed in; None when the CLI could not say."""
    return _remembered("auth", _STATUS_TTL_S, lambda: _parse_status(_run("auth", "status")))


def _parse_status(printed: str | None) -> DevinAccount | None:
    lines = [line.strip() for line in (printed or "").splitlines() if line.strip()]
    if not lines:
        return None
    if not lines[0].startswith("Logged in"):
        # Only the CLI saying so counts; a network error leaves it unknown.
        return DevinAccount(False) if "not logged in" in str(printed).lower() else None
    fields: dict[str, str] = {}
    for line in lines:
        key, found, value = line.partition(":")
        if found:
            fields.setdefault(key.strip(), value.strip())
    return DevinAccount(
        signed_in=True,
        name=fields.get("Name", ""),
        email=fields.get("Email", ""),
        tier=fields.get("Tier", ""),
    )


def _families() -> list[dict[str, Any]] | None:
    return _remembered(
        "models",
        _MODELS_TTL_S,
        lambda: _parse_families(_run("models", "list", "--format", "json")),
    )


def _parse_families(printed: str | None) -> list[dict[str, Any]] | None:
    try:
        families = json.loads(printed or "")["families"]
        return [family for family in families if family.get("slug")] or None
    except (ValueError, KeyError, TypeError, AttributeError):  # not the list: offer nothing
        return None


def read_devin_models() -> list[dict[str, str]]:
    """The model families the account offers, as picker rows."""
    return [
        {"id": str(family["slug"]), "label": str(family.get("family_label") or family["slug"])}
        for family in _families() or []
    ]


def model_family_names(slug: str) -> set[str]:
    """Every id and label a session might use for the family ``slug``."""
    names = {slug}
    for family in _families() or []:
        if family.get("slug") != slug:
            continue
        names.update(str(family.get(key) or "") for key in ("family_uid", "family_label"))
        for variant in family.get("variants") or []:
            names.update(str(variant.get(key) or "") for key in ("model_uid", "label"))
    names.discard("")
    return names

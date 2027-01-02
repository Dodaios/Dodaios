"""Chromium-family (Chrome, Brave, Edge) profile resolution & picker detection.

Foundation-layer helper (layer 0): stdlib + ``dodaios.platform`` only.
Never raises into callers — missing, corrupt, or inaccessible Local State files
degrade cleanly to ``None`` / empty results.
"""

from __future__ import annotations

import json
import logging
import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dodaios.platform import detect_platform

log = logging.getLogger(__name__)

_PROFILE_DIR_RE = re.compile(r"^[A-Za-z0-9 _.-]{1,64}$")
_PROFILE_SWITCH_RE = re.compile(
    r"(?:^|\s)--profile-directory(?:\s*=\s*|\s+)(?:\"([^\"]+)\"|'([^']+)'|(\S+))",
    re.IGNORECASE,
)

_BROWSER_ALIASES: dict[str, str] = {
    "chrome": "chrome",
    "chrome.exe": "chrome",
    "google-chrome": "chrome",
    "google chrome": "chrome",
    "brave": "brave",
    "brave.exe": "brave",
    "brave-browser": "brave",
    "brave browser": "brave",
    "msedge": "edge",
    "msedge.exe": "edge",
    "edge": "edge",
    "microsoft-edge": "edge",
    "microsoft edge": "edge",
}

_WIN_USER_DATA_REL: dict[str, tuple[str, ...]] = {
    "chrome": ("Google", "Chrome", "User Data"),
    "brave": ("BraveSoftware", "Brave-Browser", "User Data"),
    "edge": ("Microsoft", "Edge", "User Data"),
}
_MAC_USER_DATA_REL: dict[str, tuple[str, ...]] = {
    "chrome": ("Google", "Chrome"),
    "brave": ("BraveSoftware", "Brave-Browser"),
    "edge": ("Microsoft Edge",),
}
_LINUX_USER_DATA_REL: dict[str, tuple[str, ...]] = {
    "chrome": ("google-chrome",),
    "brave": ("BraveSoftware", "Brave-Browser"),
    "edge": ("microsoft-edge",),
}

_EPHEMERAL_DIR_NAMES: frozenset[str] = frozenset({"guest profile", "system profile"})

_PICKER_EXACT_TITLES: frozenset[str] = frozenset({
    "who's using chrome?",
    "who's using chrome",
    "who's using brave?",
    "who's using brave",
    "who's using microsoft edge?",
    "who's using microsoft edge",
    "profile picker",
    "chrome profile picker",
    "brave profile picker",
    "edge profile picker",
    "choose a profile",
    "select a profile",
    "pick a profile",
})
_PICKER_SUBSTRINGS: tuple[str, ...] = (
    "who's using chrome",
    "who's using brave",
    "who's using microsoft edge",
    "profile picker",
)
_PICKER_BARE_TITLES: frozenset[str] = frozenset({
    "chrome",
    "google chrome",
    "brave",
    "brave browser",
    "microsoft edge",
})


@dataclass(frozen=True, slots=True)
class ChromiumProfileInfo:
    """Metadata for one non-ephemeral Chromium profile from Local State."""

    directory: str
    name: str
    gaia_name: str
    email: str
    active_time: float = 0.0


def detect_chromium_browser(exe_or_name: str | None) -> str | None:
    """Return ``'chrome'``, ``'brave'``, ``'edge'``, or ``None``."""
    raw = (exe_or_name or "").strip().strip('"')
    if not raw:
        return None
    base = re.split(r"[\\/]", raw)[-1].lower()
    return _BROWSER_ALIASES.get(base)


def is_chromium_browser(exe_or_name: str | None) -> bool:
    """True when *exe_or_name* identifies Chrome, Brave, or Edge."""
    return detect_chromium_browser(exe_or_name) is not None


def is_chrome_exe(exe_or_name: str | None) -> bool:
    """True when *exe_or_name* specifically identifies Google Chrome."""
    return detect_chromium_browser(exe_or_name) == "chrome"


def is_profile_dir(value: str | None) -> bool:
    """True when *value* is a safe profile folder name (no paths or CLI flags)."""
    if not isinstance(value, str) or not value:
        return False
    return (
        bool(_PROFILE_DIR_RE.fullmatch(value))
        and not value.startswith(("-", ".", " "))
        and not value.endswith((".", " "))
        and ".." not in value
    )


def extract_profile_directory_arg(cli_args: str | None) -> str | None:
    """Return a validated ``--profile-directory`` value already in *cli_args*, or None."""
    if not cli_args:
        return None
    match = _PROFILE_SWITCH_RE.search(cli_args)
    if not match:
        return None
    raw = next((grp for grp in match.groups() if grp is not None), "").strip()
    return raw if is_profile_dir(raw) else None


def build_profile_directory_arg(profile_dir: str) -> str:
    """Format a validated ``--profile-directory`` CLI switch."""
    if not is_profile_dir(profile_dir):
        raise ValueError(f"Unsafe Chromium profile directory: {profile_dir!r}")
    if " " in profile_dir:
        return f'--profile-directory="{profile_dir}"'
    return f"--profile-directory={profile_dir}"


def chromium_user_data_dir(
    browser: str = "chrome",
    *,
    env: Mapping[str, str] | None = None,
    platform: str | None = None,
) -> Path | None:
    """Locate the ``User Data`` directory for *browser* on *platform*."""
    key = detect_chromium_browser(browser) or browser.strip().lower()
    if key not in _WIN_USER_DATA_REL:
        return None
    plat = platform or detect_platform()
    environ = os.environ if env is None else env
    if plat == "win32":
        local = environ.get("LOCALAPPDATA")
        return Path(local).joinpath(*_WIN_USER_DATA_REL[key]) if local else None
    if plat == "darwin":
        home = environ.get("HOME") or str(Path.home())
        return Path(home).joinpath("Library", "Application Support", *_MAC_USER_DATA_REL[key])
    xdg = environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else Path(environ.get("HOME") or str(Path.home())) / ".config"
    return base.joinpath(*_LINUX_USER_DATA_REL[key])


def _read_profile_section(user_data: Path | None) -> dict[str, Any]:
    """Load the ``profile`` object from ``Local State``, returning ``{}`` on failure."""
    if user_data is None:
        return {}
    local_state = user_data / "Local State"
    try:
        raw = json.loads(local_state.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError) as exc:
        log.debug("chromium_profile: failed reading %s: %s", local_state, type(exc).__name__)
        return {}
    if not isinstance(raw, dict):
        return {}
    profile = raw.get("profile")
    return profile if isinstance(profile, dict) else {}


def _profiles_from_section(section: Mapping[str, Any]) -> list[ChromiumProfileInfo]:
    cache = section.get("info_cache")
    if not isinstance(cache, Mapping):
        return []
    profiles: list[ChromiumProfileInfo] = []
    for directory, entry in cache.items():
        if not isinstance(directory, str) or not isinstance(entry, Mapping):
            continue
        if not is_profile_dir(directory) or directory.lower() in _EPHEMERAL_DIR_NAMES:
            continue
        if entry.get("is_ephemeral"):
            continue
        try:
            active_time = float(entry.get("active_time", 0.0) or 0.0)
        except (TypeError, ValueError):  # non-numeric active_time defaults to 0.0
            active_time = 0.0
        profiles.append(
            ChromiumProfileInfo(
                directory=directory,
                name=str(entry.get("name") or "").strip(),
                gaia_name=str(entry.get("gaia_name") or "").strip(),
                email=str(entry.get("user_name") or "").strip(),
                active_time=active_time,
            )
        )
    profiles.sort(key=lambda item: item.active_time, reverse=True)
    return profiles


def read_chromium_profiles(
    browser: str = "chrome",
    *,
    user_data: Path | None = None,
) -> list[ChromiumProfileInfo]:
    """Return non-ephemeral profiles sorted by ``active_time`` descending."""
    folder = user_data if user_data is not None else chromium_user_data_dir(browser)
    return _profiles_from_section(_read_profile_section(folder))


def resolve_chromium_profile_dir(
    browser: str = "chrome",
    *,
    requested: str = "",
    user_data: Path | None = None,
) -> str | None:
    """Resolve a safe ``--profile-directory`` value for *browser*, or ``None``.

    When *requested* is empty and at least two profiles exist, picks
    ``profile.last_used`` (if valid) or the most recently active profile so
    launches bypass the interactive profile picker. Single-profile installs
    return ``None`` to leave launch arguments untouched.
    """
    folder = user_data if user_data is not None else chromium_user_data_dir(browser)
    section = _read_profile_section(folder)
    profiles = _profiles_from_section(section)
    needle = (requested or "").strip()
    if needle:
        needle_low = needle.casefold()
        for info in profiles:
            candidates = (info.directory, info.name, info.gaia_name, info.email)
            if any(c and c.casefold() == needle_low for c in candidates):
                return info.directory
        if folder is not None and is_profile_dir(needle) and (folder / needle).is_dir():
            return needle
        return None
    if len(profiles) < 2:
        return None
    last_used = section.get("last_used")
    valid_dirs = {info.directory for info in profiles}
    if isinstance(last_used, str) and last_used in valid_dirs:
        return last_used
    return profiles[0].directory


def is_profile_picker_title(title: str | None) -> bool:
    """True when *title* looks like a Chromium-family profile picker window."""
    cleaned = " ".join((title or "").strip().lower().split())
    if not cleaned:
        return False
    if cleaned in _PICKER_EXACT_TITLES or cleaned in _PICKER_BARE_TITLES:
        return True
    return any(marker in cleaned for marker in _PICKER_SUBSTRINGS)


def find_chromium_profile_picker_window(
    windows: Sequence[Any] | None = None,
) -> Any | None:
    """Return the first window whose title matches a Chromium profile picker."""
    items = windows
    if items is None:
        from dodaios.platform import window_state  # noqa: PLC0415

        items = window_state.list_windows()
    for win in items or ():
        if is_profile_picker_title(getattr(win, "title", "")):
            return win
    return None

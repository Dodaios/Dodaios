"""Windows Chrome Local State profile resolution and profile-picker detection.

Foundation-layer helper (HN-7 / layer-0): stdlib + ``dodaios.platform`` only.
Never raises into callers — missing, corrupt, or non-Windows Local State files
degrade to ``None`` / empty results.
"""
from __future__ import annotations

import ctypes
import json
import logging
import os
import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dodaios.platform import detect_platform

log = logging.getLogger(__name__)

CHROME_USER_DATA_REL = r"Google\Chrome\User Data"

_PROFILE_DIR_RE = re.compile(r"^[A-Za-z0-9 _.-]{1,64}$")
_PROFILE_SWITCH_RE = re.compile(
    r"(?:^|\s)--profile-directory(?:\s*=\s*|\s+)(?:\"([^\"]+)\"|'([^']+)'|(\S+))",
    re.IGNORECASE,
)

# Exact titles Chrome's profile picker ("Who's using Chrome?") uses across
# Chromium releases and locales. Tabbed Chrome windows carry "<Tab> - Google Chrome",
# whereas the Windows profile-picker window itself often carries bare "Chrome"
# or "Google Chrome" (or an explicit "Who's using Chrome?" title).
_PICKER_EXACT_TITLES: frozenset[str] = frozenset({
    "who's using chrome?",
    "who's using chrome",
    "wer nutzt chrome?",
    "wer nutzt chrome",
    "wer verwendet chrome?",
    "wer verwendet chrome",
    "profile picker",
    "chrome profile picker",
    "choose a profile",
    "select a profile",
    "pick a profile",
    "profil auswählen",  # i18n-allow: DE Chrome profile-picker title
    "profil auswaehlen",  # i18n-allow: DE Chrome profile-picker title
})

_PICKER_SUBSTRINGS: tuple[str, ...] = (
    "who's using chrome",
    "wer nutzt chrome",
    "wer verwendet chrome",
    "profile picker",
)

_PICKER_BARE_TITLES_WIN: frozenset[str] = frozenset({
    "chrome",
    "google chrome",
})


@dataclass(frozen=True, slots=True)
class ChromeProfileInfo:
    """Metadata for a single non-ephemeral Chrome profile in Local State."""

    directory: str
    name: str
    gaia_name: str
    email: str
    active_time: float = 0.0


def is_chrome_exe(exe_or_name: str | None) -> bool:
    """True when *exe_or_name* names Google Chrome's executable."""
    raw = (exe_or_name or "").strip().strip('"')
    if not raw:
        return False
    base = re.split(r"[\\/]", raw)[-1].lower()
    return base in ("chrome", "chrome.exe")


def is_profile_dir(value: str | None) -> bool:
    """True when *value* is a safe Chrome profile folder name (no paths/flags)."""
    if not isinstance(value, str) or not value:
        return False
    return (
        bool(_PROFILE_DIR_RE.fullmatch(value))
        and not value.startswith(("-", ".", " "))
        and not value.endswith((".", " "))
    )


def extract_profile_directory_arg(cli_args: str | None) -> str | None:
    """Return a valid ``--profile-directory`` value already in *cli_args*, or None."""
    if not cli_args:
        return None
    match = _PROFILE_SWITCH_RE.search(cli_args)
    if not match:
        return None
    raw = next((grp for grp in match.groups() if grp is not None), "")
    raw = raw.strip()
    return raw if is_profile_dir(raw) else None


def _real_local_app_data() -> str | None:
    """Shell-reported %LOCALAPPDATA% on Windows (immune to env overrides)."""
    if os.name != "nt":
        return None
    try:
        from ctypes import wintypes  # noqa: PLC0415 — Windows-only ctypes.wintypes

        folder = uuid.UUID("{F1B32785-6FBA-4FCF-9D55-7B8E7F157091}")
        guid = (ctypes.c_byte * 16).from_buffer_copy(folder.bytes_le)
        path = wintypes.LPWSTR()
        shell32 = ctypes.WinDLL("shell32")
        if shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(path)) != 0:
            return None
        try:
            return path.value
        finally:
            ctypes.WinDLL("ole32").CoTaskMemFree(path)
    except (OSError, AttributeError, ValueError) as exc:
        log.debug("chrome_profile: shell LocalAppData lookup failed: %s", type(exc).__name__)
        return None


def chrome_user_data_dir(env: Mapping[str, str] | None = None) -> Path | None:
    """Locate Chrome's ``User Data`` directory on Windows (or explicit *env*)."""
    if env is not None:
        local = env.get("LOCALAPPDATA")
    else:
        if detect_platform() != "win32":
            return None
        local = _real_local_app_data() or os.environ.get("LOCALAPPDATA")
    return Path(local) / CHROME_USER_DATA_REL if local else None


def read_chrome_local_state(user_data: Path | None = None) -> dict[str, Any]:
    """Return the ``profile`` section of Chrome's ``Local State``, or ``{}``."""
    folder = user_data if user_data is not None else chrome_user_data_dir()
    if folder is None:
        return {}
    try:
        raw = json.loads((folder / "Local State").read_text(encoding="utf-8"))
    except FileNotFoundError:
        log.debug("chrome_profile: no Local State at %s", folder)
        return {}
    except (OSError, ValueError) as exc:
        log.debug("chrome_profile: unreadable Local State: %s", type(exc).__name__)
        return {}
    section = raw.get("profile") if isinstance(raw, dict) else None
    return section if isinstance(section, dict) else {}


def list_chrome_profiles(
    user_data: Path | None = None,
) -> tuple[list[ChromeProfileInfo], dict[str, Any]]:
    """Return non-omitted, non-ephemeral Chrome profiles and the raw profile section."""
    section = read_chrome_local_state(user_data)
    cache = section.get("info_cache")
    if not isinstance(cache, dict):
        return [], section
    out: list[ChromeProfileInfo] = []
    for directory, info in cache.items():
        if not isinstance(directory, str) or not isinstance(info, dict):
            continue
        if not is_profile_dir(directory):
            continue
        if info.get("is_omitted_from_profile_list") or info.get("is_ephemeral"):
            continue
        try:
            active_time = float(info.get("active_time") or 0.0)
        except (TypeError, ValueError) as exc:
            log.debug(
                "chrome_profile: ignoring invalid active_time %r: %s",
                info.get("active_time"),
                exc,
            )
            active_time = 0.0
        out.append(
            ChromeProfileInfo(
                directory=directory,
                name=str(info.get("name") or info.get("gaia_name") or directory),
                gaia_name=str(info.get("gaia_name") or ""),
                email=str(info.get("user_name") or ""),
                active_time=active_time,
            )
        )
    return out, section


def _match_profile(
    needle: str, profiles: list[ChromeProfileInfo]
) -> ChromeProfileInfo | None:
    """Match *needle* by directory, display name, GAIA name, or email."""
    low = needle.strip().casefold()
    if not low:
        return None
    for prof in profiles:
        if prof.directory.casefold() == low:
            return prof
    for prof in profiles:
        if prof.name.casefold() == low or (prof.gaia_name and prof.gaia_name.casefold() == low):
            return prof
    for prof in profiles:
        if prof.email and prof.email.casefold() == low:
            return prof
    return None


def _pick_default_from_state(
    profiles: list[ChromeProfileInfo], section: dict[str, Any]
) -> str | None:
    """Choose the best profile directory from Local State metadata."""
    by_dir = {p.directory: p for p in profiles}
    if not by_dir:
        return None
    last_used = section.get("last_used")
    if isinstance(last_used, str) and last_used in by_dir:
        return last_used
    for key in ("last_active_profiles", "profiles_order"):
        seq = section.get(key)
        if isinstance(seq, list):
            for candidate in seq:
                if isinstance(candidate, str) and candidate in by_dir:
                    return candidate
    if "Default" in by_dir:
        return "Default"
    best = max(profiles, key=lambda p: (p.active_time, p.directory))
    return best.directory


def resolve_chrome_profile_directory(
    requested: str | None = None,
    *,
    user_data: Path | None = None,
    env: Mapping[str, str] | None = None,
    registry_profile: str | None = None,
    config_profile: str | None = None,
) -> str | None:
    """Resolve the approved Chrome ``--profile-directory`` on Windows.

    Resolution order:
    1. Explicit *requested* (directory or display name/email in Local State).
    2. ``DODAIOS_CHROME_PROFILE`` / ``JARVIS_CHROME_PROFILE`` env or *config_profile*.
    3. Non-hijacked *registry_profile* from Windows ``shell\\open\\command``.
    4. Chrome ``Local State`` (``last_used``, ``last_active_profiles``,
       ``profiles_order``, ``Default``, or most recently active profile).
    """
    active_env = os.environ if env is None else env
    folder = user_data if user_data is not None else chrome_user_data_dir(env)
    profiles, section = list_chrome_profiles(folder)

    env_override = (
        active_env.get("DODAIOS_CHROME_PROFILE")
        or active_env.get("JARVIS_CHROME_PROFILE")
        or ""
    ).strip()

    for candidate in (requested, env_override, config_profile, registry_profile):
        raw = (candidate or "").strip()
        if not raw:
            continue
        if profiles:
            hit = _match_profile(raw, profiles)
            if hit is not None:
                return hit.directory
            if is_profile_dir(raw) and folder is not None and (folder / raw).is_dir():
                return raw
            continue
        if is_profile_dir(raw):
            return raw

    return _pick_default_from_state(profiles, section)


def chrome_profile_launch_args(
    exe_or_name: str | None,
    *,
    requested_profile: str | None = None,
    cli_args: str = "",
    user_data: Path | None = None,
    env: Mapping[str, str] | None = None,
    registry_profile: str | None = None,
    config_profile: str | None = None,
) -> list[str]:
    """Return ``['--profile-directory=<dir>']`` for Chrome launches on Windows."""
    if detect_platform() != "win32":
        return []
    if not is_chrome_exe(exe_or_name):
        return []
    if extract_profile_directory_arg(cli_args) is not None:
        return []
    profile_dir = resolve_chrome_profile_directory(
        requested_profile,
        user_data=user_data,
        env=env,
        registry_profile=registry_profile,
        config_profile=config_profile,
    )
    if not profile_dir or not is_profile_dir(profile_dir):
        return []
    return [f"--profile-directory={profile_dir}"]


def is_chrome_profile_picker_title(
    title: str | None, *, platform_name: str | None = None
) -> bool:
    """True when a window title looks like Chrome's profile-picker dialog."""
    cleaned = " ".join((title or "").strip().lower().split())
    if not cleaned:
        return False
    if cleaned in _PICKER_EXACT_TITLES:
        return True
    if any(phrase in cleaned for phrase in _PICKER_SUBSTRINGS):
        return True
    plat = platform_name if platform_name is not None else detect_platform()
    return plat == "win32" and cleaned in _PICKER_BARE_TITLES_WIN


def find_chrome_profile_picker_in(windows: list[Any]) -> Any | None:
    """Return the first Chrome profile-picker window from *windows*, else None."""
    plat = detect_platform()
    for win in windows:
        if is_chrome_profile_picker_title(getattr(win, "title", ""), platform_name=plat):
            return win
    return None


__all__ = [
    "CHROME_USER_DATA_REL",
    "ChromeProfileInfo",
    "chrome_profile_launch_args",
    "chrome_user_data_dir",
    "extract_profile_directory_arg",
    "find_chrome_profile_picker_in",
    "is_chrome_exe",
    "is_chrome_profile_picker_title",
    "is_profile_dir",
    "list_chrome_profiles",
    "read_chrome_local_state",
    "resolve_chrome_profile_directory",
]

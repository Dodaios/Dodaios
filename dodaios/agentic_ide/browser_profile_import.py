"""Discover and import external browser profiles for the embedded IDE browser.

Adapted from pingdotgg/t3code (MIT, see ``third_party/t3code/LICENSE``).

This module stays pure-stdlib and read-only on source browser folders:
- Discovery inspects standard per-OS user data directories for Chrome, Edge,
  Brave, Firefox, and Safari without launching any browser or crashing on
  headless servers, missing paths, or macOS TCC restrictions.
- Import copies only readable, non-destructive metadata (bookmarks, preferences
  or session snapshots, and plaintext cookies when readable) into an isolated
  Dodaios directory under ``DATA_DIR / "ide_browser_profiles" / <profile_id>``.
- Platform notes are always honest about OS-level cookie encryption (Windows
  App-Bound Encryption, macOS Keychain, Linux keyring, Safari Full Disk Access).
"""

from __future__ import annotations

import configparser
import contextlib
import hashlib
import json
import logging
import os
import plistlib
import re
import secrets
import shutil
import sqlite3
import sys
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from dodaios.core.config import DATA_DIR

logger = logging.getLogger(__name__)

SUPPORTED_BROWSERS: frozenset[str] = frozenset({"chrome", "edge", "brave", "firefox", "safari"})
_CHROMIUM_BROWSERS: frozenset[str] = frozenset({"chrome", "edge", "brave"})

_BROWSER_LABELS: dict[str, str] = {
    "chrome": "Google Chrome",
    "edge": "Microsoft Edge",
    "brave": "Brave",
    "firefox": "Mozilla Firefox",
    "safari": "Safari",
}

_PROFILE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_SLUG_STRIP_RE = re.compile(r"[^a-z0-9]+")
_MAX_COPY_BYTES = 5 * 1024 * 1024  # 5 MiB guard for preference/bookmark files
_MAX_COOKIES = 5000
_MAX_BOOKMARKS = 5000

PROFILES_DIR_NAME = "ide_browser_profiles"


@dataclass(frozen=True)
class ExternalBrowserProfile:
    """One locally discovered browser profile that can be imported."""

    id: str
    browser: str
    browser_label: str
    profile_name: str
    display_name: str
    path: str
    platform_note: str
    email: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "browser": self.browser,
            "browser_label": self.browser_label,
            "profile_name": self.profile_name,
            "display_name": self.display_name,
            "email": self.email,
            "path": self.path,
            "platform_note": self.platform_note,
        }


@dataclass(frozen=True)
class ImportedBrowserProfile:
    """One isolated profile snapshot stored under ``DATA_DIR / ide_browser_profiles``."""

    id: str
    name: str
    browser: str
    browser_label: str
    source_profile_name: str
    source_path: str
    profile_dir: str
    imported_at: str
    imported_items: tuple[str, ...]
    cookie_count: int
    bookmark_count: int
    platform_note: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "browser": self.browser,
            "browser_label": self.browser_label,
            "source_profile_name": self.source_profile_name,
            "source_path": self.source_path,
            "profile_dir": self.profile_dir,
            "imported_at": self.imported_at,
            "imported_items": list(self.imported_items),
            "cookie_count": self.cookie_count,
            "bookmark_count": self.bookmark_count,
            "platform_note": self.platform_note,
        }


def platform_note_for(browser: str, platform: str | None = None) -> str:
    """Return an honest note about cookie/data accessibility for ``browser`` on ``platform``."""
    plat = (platform or sys.platform).lower()
    kind = browser.lower()
    if kind in _CHROMIUM_BROWSERS:
        if plat.startswith("win"):
            return (
                "Windows App-Bound Encryption restricts decrypting Chromium cookies outside "
                "the browser; bookmarks, preferences, and readable metadata are imported."
            )
        if plat == "darwin":
            return (
                "macOS Keychain protects Chromium cookies; bookmarks, preferences, and "
                "readable metadata are imported without prompting Keychain."
            )
        return (
            "Linux keyring may encrypt Chromium cookies; bookmarks, preferences, and "
            "readable metadata are imported."
        )
    if kind == "firefox":
        return (
            "Firefox stores unencrypted SQLite cookies and bookmarks; readable cookies, "
            "bookmarks, and preferences are imported."
        )
    if kind == "safari":
        return (
            "Safari data is protected by macOS Full Disk Access; readable bookmarks and "
            "session metadata are imported when permitted."
        )
    return "Readable browser profile metadata is imported into an isolated folder."


def _slugify(value: str, fallback: str = "profile") -> str:
    slug = _SLUG_STRIP_RE.sub("-", value.strip().lower()).strip("-")
    return slug[:32] or fallback


def _short_hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8", errors="replace")).hexdigest()[:8]


def _profiles_root(data_dir: Path | None = None) -> Path:
    base = data_dir if data_dir is not None else DATA_DIR
    return base / PROFILES_DIR_NAME


def _safe_is_dir(path: Path) -> bool:
    try:
        return path.is_dir()
    except OSError as exc:
        logger.debug("Skipping unreadable directory %s: %s", path, type(exc).__name__)
        return False


def _safe_is_file(path: Path) -> bool:
    try:
        return path.is_file()
    except OSError as exc:
        logger.debug("Skipping unreadable file %s: %s", path, type(exc).__name__)
        return False


def _resolve_windows_app_dirs(
    env: Mapping[str, str] | None, home: Path
) -> tuple[Path | None, Path | None]:
    if env is not None:
        local_raw = env.get("LOCALAPPDATA")
        roaming_raw = env.get("APPDATA")
    else:
        from dodaios.platform.user_dirs import real_local_app_data

        local_raw = real_local_app_data() or os.environ.get("LOCALAPPDATA")
        roaming_raw = os.environ.get("APPDATA")
    local = Path(local_raw) if local_raw else home / "AppData" / "Local"
    roaming = Path(roaming_raw) if roaming_raw else home / "AppData" / "Roaming"
    return local, roaming


def _browser_roots(
    platform: str, env: Mapping[str, str] | None, home: Path
) -> list[tuple[str, list[Path]]]:
    plat = platform.lower()
    if plat.startswith("win"):
        local, roaming = _resolve_windows_app_dirs(env, home)
        roots: list[tuple[str, list[Path]]] = []
        if local is not None:
            roots.extend(
                [
                    ("chrome", [local / "Google" / "Chrome" / "User Data"]),
                    ("edge", [local / "Microsoft" / "Edge" / "User Data"]),
                    ("brave", [local / "BraveSoftware" / "Brave-Browser" / "User Data"]),
                ]
            )
        if roaming is not None:
            roots.append(("firefox", [roaming / "Mozilla" / "Firefox"]))
        return roots

    if plat == "darwin":
        app_support = home / "Library" / "Application Support"
        return [
            ("chrome", [app_support / "Google" / "Chrome"]),
            ("edge", [app_support / "Microsoft Edge"]),
            ("brave", [app_support / "BraveSoftware" / "Brave-Browser"]),
            ("firefox", [app_support / "Firefox"]),
            ("safari", [home / "Library" / "Safari"]),
        ]

    # Linux and other POSIX systems
    source_env = os.environ if env is None else env
    xdg_raw = source_env.get("XDG_CONFIG_HOME")
    xdg_config = Path(xdg_raw) if xdg_raw else home / ".config"
    return [
        ("chrome", [xdg_config / "google-chrome", xdg_config / "chromium"]),
        ("edge", [xdg_config / "microsoft-edge"]),
        ("brave", [xdg_config / "BraveSoftware" / "Brave-Browser"]),
        (
            "firefox",
            [
                home / ".mozilla" / "firefox",
                home / "snap" / "firefox" / "common" / ".mozilla" / "firefox",
            ],
        ),
    ]


def _discover_chromium_profiles(
    browser: str, user_data: Path, platform: str
) -> list[ExternalBrowserProfile]:
    if not _safe_is_dir(user_data):
        return []

    label = _BROWSER_LABELS[browser]
    note = platform_note_for(browser, platform)
    profiles: list[ExternalBrowserProfile] = []
    seen_paths: set[str] = set()

    local_state = user_data / "Local State"
    if _safe_is_file(local_state):
        profiles.extend(
            _chromium_profiles_from_local_state(
                browser, label, note, user_data, local_state, seen_paths
            )
        )

    if not profiles:
        profiles.extend(
            _chromium_profiles_from_scan(browser, label, note, user_data, seen_paths)
        )

    return profiles


def _profile_keys(cache: dict[str, Any], order: object) -> list[str]:
    """Keep the browser's profile order and append unlisted directories by name."""
    keys: list[str] = []
    if isinstance(order, list):
        keys.extend(k for k in order if isinstance(k, str) and k in cache)
    keys.extend(sorted((k for k in cache if isinstance(k, str) and k not in keys), key=str.lower))
    return keys


def _chromium_profiles_from_local_state(
    browser: str,
    label: str,
    note: str,
    user_data: Path,
    local_state: Path,
    seen_paths: set[str],
) -> list[ExternalBrowserProfile]:
    try:
        state = json.loads(local_state.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.debug("Could not parse %s Local State: %s", browser, type(exc).__name__)
        return []

    section = state.get("profile") if isinstance(state, dict) else None
    if not isinstance(section, dict):
        return []
    cache = section.get("info_cache")
    if not isinstance(cache, dict):
        return []

    found: list[ExternalBrowserProfile] = []
    for dirname in _profile_keys(cache, section.get("profiles_order")):
        info = cache.get(dirname)
        if not isinstance(info, dict):
            continue
        if info.get("is_omitted_from_profile_list") or info.get("is_ephemeral"):
            continue
        profile_dir = user_data / dirname
        if not _safe_is_dir(profile_dir):
            continue
        resolved = str(profile_dir.resolve())
        if resolved in seen_paths:
            continue
        seen_paths.add(resolved)
        display_name = str(info.get("name") or info.get("gaia_name") or dirname)
        email = str(info.get("user_name") or "")
        found.append(
            ExternalBrowserProfile(
                id=f"{browser}-{_slugify(dirname)}-{_short_hash(resolved)}",
                browser=browser,
                browser_label=label,
                profile_name=dirname,
                display_name=display_name,
                email=email,
                path=resolved,
                platform_note=note,
            )
        )
    return found


def _chromium_profiles_from_scan(
    browser: str,
    label: str,
    note: str,
    user_data: Path,
    seen_paths: set[str],
) -> list[ExternalBrowserProfile]:
    found: list[ExternalBrowserProfile] = []
    try:
        entries = sorted(user_data.iterdir(), key=lambda p: p.name.lower())
    except OSError as exc:
        logger.debug("Could not scan %s user data dir: %s", browser, type(exc).__name__)
        return []

    for child in entries:
        if not _safe_is_dir(child):
            continue
        if child.name != "Default" and not child.name.startswith("Profile "):
            continue
        resolved = str(child.resolve())
        if resolved in seen_paths:
            continue
        seen_paths.add(resolved)
        found.append(
            ExternalBrowserProfile(
                id=f"{browser}-{_slugify(child.name)}-{_short_hash(resolved)}",
                browser=browser,
                browser_label=label,
                profile_name=child.name,
                display_name=child.name,
                path=resolved,
                platform_note=note,
            )
        )
    return found


def _discover_firefox_profiles(
    firefox_root: Path, platform: str
) -> list[ExternalBrowserProfile]:
    if not _safe_is_dir(firefox_root):
        return []

    label = _BROWSER_LABELS["firefox"]
    note = platform_note_for("firefox", platform)
    seen_paths: set[str] = set()
    found: list[ExternalBrowserProfile] = []

    profiles_ini = firefox_root / "profiles.ini"
    if _safe_is_file(profiles_ini):
        found.extend(
            _firefox_profiles_from_ini(firefox_root, profiles_ini, label, note, seen_paths)
        )

    if not found:
        scan_root = firefox_root / "Profiles"
        if not _safe_is_dir(scan_root):
            scan_root = firefox_root
        found.extend(_firefox_profiles_from_scan(scan_root, label, note, seen_paths))

    return found


def _firefox_profiles_from_ini(
    firefox_root: Path,
    profiles_ini: Path,
    label: str,
    note: str,
    seen_paths: set[str],
) -> list[ExternalBrowserProfile]:
    parser = configparser.ConfigParser()
    try:
        parser.read(profiles_ini, encoding="utf-8")
    except (OSError, configparser.Error) as exc:
        logger.debug("Could not parse Firefox profiles.ini: %s", type(exc).__name__)
        return []

    found: list[ExternalBrowserProfile] = []
    for section in parser.sections():
        if not section.startswith("Profile"):
            continue
        raw_path = parser.get(section, "Path", fallback="").strip()
        if not raw_path:
            continue
        is_relative = parser.get(section, "IsRelative", fallback="1").strip() != "0"
        profile_dir = (firefox_root / raw_path) if is_relative else Path(raw_path)
        if not _safe_is_dir(profile_dir):
            continue
        resolved = str(profile_dir.resolve())
        if resolved in seen_paths:
            continue
        seen_paths.add(resolved)
        display_name = parser.get(section, "Name", fallback=profile_dir.name).strip()
        found.append(
            ExternalBrowserProfile(
                id=f"firefox-{_slugify(profile_dir.name)}-{_short_hash(resolved)}",
                browser="firefox",
                browser_label=label,
                profile_name=profile_dir.name,
                display_name=display_name or profile_dir.name,
                path=resolved,
                platform_note=note,
            )
        )
    return found


def _firefox_profiles_from_scan(
    scan_root: Path,
    label: str,
    note: str,
    seen_paths: set[str],
) -> list[ExternalBrowserProfile]:
    markers = ("prefs.js", "cookies.sqlite", "places.sqlite")
    found: list[ExternalBrowserProfile] = []
    try:
        entries = sorted(scan_root.iterdir(), key=lambda p: p.name.lower())
    except OSError as exc:
        logger.debug("Could not scan Firefox profiles dir: %s", type(exc).__name__)
        return []

    for child in entries:
        if not _safe_is_dir(child):
            continue
        if not any(_safe_is_file(child / marker) for marker in markers):
            continue
        resolved = str(child.resolve())
        if resolved in seen_paths:
            continue
        seen_paths.add(resolved)
        found.append(
            ExternalBrowserProfile(
                id=f"firefox-{_slugify(child.name)}-{_short_hash(resolved)}",
                browser="firefox",
                browser_label=label,
                profile_name=child.name,
                display_name=child.name,
                path=resolved,
                platform_note=note,
            )
        )
    return found


def _discover_safari_profiles(
    safari_root: Path, platform: str
) -> list[ExternalBrowserProfile]:
    if not _safe_is_dir(safari_root):
        return []
    resolved = str(safari_root.resolve())
    return [
        ExternalBrowserProfile(
            id=f"safari-default-{_short_hash(resolved)}",
            browser="safari",
            browser_label=_BROWSER_LABELS["safari"],
            profile_name="Default",
            display_name="Safari",
            path=resolved,
            platform_note=platform_note_for("safari", platform),
        )
    ]


def discover_external_profiles(
    *,
    platform: str | None = None,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> list[ExternalBrowserProfile]:
    """Discover locally installed browser profiles across Windows, macOS, and Linux.

    Safe on headless hosts, missing paths, and restricted directories: never raises
    on filesystem or permission errors.
    """
    plat = platform or sys.platform
    try:
        resolved_home = home if home is not None else Path.home()
    except RuntimeError as exc:
        logger.debug("Could not resolve home directory for browser discovery: %s", exc)
        return []

    discovered: list[ExternalBrowserProfile] = []
    seen_ids: set[str] = set()

    for browser, roots in _browser_roots(plat, env, resolved_home):
        for root in roots:
            if browser in _CHROMIUM_BROWSERS:
                batch = _discover_chromium_profiles(browser, root, plat)
            elif browser == "firefox":
                batch = _discover_firefox_profiles(root, plat)
            elif browser == "safari":
                batch = _discover_safari_profiles(root, plat)
            else:
                batch = []
            for item in batch:
                if item.id not in seen_ids:
                    seen_ids.add(item.id)
                    discovered.append(item)

    return discovered


def _count_chromium_bookmarks(node: Any) -> int:
    if not isinstance(node, dict):
        return 0
    if node.get("type") == "url":
        return 1
    children = node.get("children")
    if isinstance(children, list):
        return sum(_count_chromium_bookmarks(child) for child in children)
    return 0


def _import_chromium_data(source: Path, target: Path) -> tuple[list[str], int, int]:
    items: list[str] = []
    bookmark_count = 0
    cookie_count = 0

    bookmarks_src = source / "Bookmarks"
    if _safe_is_file(bookmarks_src) and bookmarks_src.stat().st_size <= _MAX_COPY_BYTES:
        try:
            raw = bookmarks_src.read_text(encoding="utf-8")
            parsed = json.loads(raw)
            roots = parsed.get("roots") if isinstance(parsed, dict) else None
            if isinstance(roots, dict):
                bookmark_count = sum(_count_chromium_bookmarks(v) for v in roots.values())
            (target / "Bookmarks").write_text(raw, encoding="utf-8")
            items.append("bookmarks")
        except (OSError, ValueError) as exc:
            logger.debug("Skipped Chromium bookmarks import: %s", type(exc).__name__)

    prefs_src = source / "Preferences"
    if _safe_is_file(prefs_src) and prefs_src.stat().st_size <= _MAX_COPY_BYTES:
        try:
            prefs = json.loads(prefs_src.read_text(encoding="utf-8"))
            if isinstance(prefs, dict):
                snapshot = {
                    "profile_name": (prefs.get("profile") or {}).get("name", "")
                    if isinstance(prefs.get("profile"), dict)
                    else "",
                    "accept_languages": (prefs.get("intl") or {}).get("accept_languages", "")
                    if isinstance(prefs.get("intl"), dict)
                    else "",
                    "homepage": prefs.get("homepage", ""),
                    "startup_urls": (prefs.get("session") or {}).get("startup_urls", [])
                    if isinstance(prefs.get("session"), dict)
                    else [],
                }
                (target / "session_snapshot.json").write_text(
                    json.dumps(snapshot, indent=2), encoding="utf-8"
                )
                items.append("preferences")
        except (OSError, ValueError) as exc:
            logger.debug("Skipped Chromium preferences import: %s", type(exc).__name__)

    cookie_db = source / "Network" / "Cookies"
    if not _safe_is_file(cookie_db):
        cookie_db = source / "Cookies"
    if _safe_is_file(cookie_db):
        cookies = _read_chromium_plaintext_cookies(cookie_db)
        if cookies:
            cookie_count = len(cookies)
            (target / "cookies.json").write_text(
                json.dumps(cookies, indent=2), encoding="utf-8"
            )
            items.append("cookies")

    return items, cookie_count, bookmark_count


def _read_chromium_plaintext_cookies(cookie_db: Path) -> list[dict[str, Any]]:
    """Read any unencrypted cookie rows from a Chromium SQLite DB via a temp copy."""
    with tempfile.TemporaryDirectory(prefix="dodaios-cookie-copy-") as tmpdir:
        copied = Path(tmpdir) / "Cookies"
        try:
            shutil.copy2(cookie_db, copied)
        except OSError as exc:
            logger.debug("Could not copy Chromium cookie database: %s", type(exc).__name__)
            return []
        try:
            with contextlib.closing(sqlite3.connect(f"file:{copied}?mode=ro", uri=True)) as conn:
                rows = conn.execute(
                    "SELECT host_key, name, value, path, expires_utc, is_secure, is_httponly "
                    "FROM cookies WHERE value IS NOT NULL AND value != '' LIMIT ?",
                    (_MAX_COOKIES,),
                ).fetchall()
        except sqlite3.Error as exc:
            logger.debug("Could not read Chromium cookies table: %s", type(exc).__name__)
            return []

    return [
        {
            "domain": str(row[0]),
            "name": str(row[1]),
            "value": str(row[2]),
            "path": str(row[3]),
            "expires_utc": int(row[4] or 0),
            "secure": bool(row[5]),
            "http_only": bool(row[6]),
        }
        for row in rows
    ]


def _import_firefox_data(source: Path, target: Path) -> tuple[list[str], int, int]:
    items: list[str] = []
    cookie_count = 0
    bookmark_count = 0

    cookies_db = source / "cookies.sqlite"
    if _safe_is_file(cookies_db):
        cookies = _read_firefox_cookies(cookies_db)
        if cookies:
            cookie_count = len(cookies)
            (target / "cookies.json").write_text(
                json.dumps(cookies, indent=2), encoding="utf-8"
            )
            items.append("cookies")

    places_db = source / "places.sqlite"
    if _safe_is_file(places_db):
        bookmarks = _read_firefox_bookmarks(places_db)
        if bookmarks:
            bookmark_count = len(bookmarks)
            (target / "bookmarks.json").write_text(
                json.dumps(bookmarks, indent=2), encoding="utf-8"
            )
            items.append("bookmarks")

    prefs_js = source / "prefs.js"
    if _safe_is_file(prefs_js) and prefs_js.stat().st_size <= _MAX_COPY_BYTES:
        try:
            shutil.copy2(prefs_js, target / "prefs.js")
            items.append("preferences")
        except OSError as exc:
            logger.debug("Skipped Firefox prefs.js copy: %s", type(exc).__name__)

    return items, cookie_count, bookmark_count


def _read_firefox_cookies(cookies_db: Path) -> list[dict[str, Any]]:
    with tempfile.TemporaryDirectory(prefix="dodaios-ff-cookies-") as tmpdir:
        copied = Path(tmpdir) / "cookies.sqlite"
        try:
            shutil.copy2(cookies_db, copied)
        except OSError as exc:
            logger.debug("Could not copy Firefox cookies.sqlite: %s", type(exc).__name__)
            return []
        try:
            with contextlib.closing(sqlite3.connect(f"file:{copied}?mode=ro", uri=True)) as conn:
                rows = conn.execute(
                    "SELECT host, name, value, path, expiry, isSecure, isHttpOnly "
                    "FROM moz_cookies LIMIT ?",
                    (_MAX_COOKIES,),
                ).fetchall()
        except sqlite3.Error as exc:
            logger.debug("Could not query Firefox moz_cookies: %s", type(exc).__name__)
            return []

    return [
        {
            "domain": str(row[0]),
            "name": str(row[1]),
            "value": str(row[2]),
            "path": str(row[3]),
            "expiry": int(row[4] or 0),
            "secure": bool(row[5]),
            "http_only": bool(row[6]),
        }
        for row in rows
    ]


def _read_firefox_bookmarks(places_db: Path) -> list[dict[str, str]]:
    with tempfile.TemporaryDirectory(prefix="dodaios-ff-places-") as tmpdir:
        copied = Path(tmpdir) / "places.sqlite"
        try:
            shutil.copy2(places_db, copied)
        except OSError as exc:
            logger.debug("Could not copy Firefox places.sqlite: %s", type(exc).__name__)
            return []
        try:
            with contextlib.closing(sqlite3.connect(f"file:{copied}?mode=ro", uri=True)) as conn:
                rows = conn.execute(
                    "SELECT COALESCE(b.title, ''), p.url "
                    "FROM moz_bookmarks b JOIN moz_places p ON b.fk = p.id "
                    "WHERE p.url IS NOT NULL AND p.url != '' LIMIT ?",
                    (_MAX_BOOKMARKS,),
                ).fetchall()
        except sqlite3.Error as exc:
            logger.debug("Could not query Firefox moz_bookmarks: %s", type(exc).__name__)
            return []

    return [{"title": str(row[0]), "url": str(row[1])} for row in rows]


def _collect_safari_bookmarks(node: Any, out: list[dict[str, str]]) -> None:
    if not isinstance(node, dict) or len(out) >= _MAX_BOOKMARKS:
        return
    url = node.get("URLString")
    if isinstance(url, str) and url:
        uri_dict = node.get("URIDictionary")
        title = str(uri_dict.get("title", "")) if isinstance(uri_dict, dict) else ""
        out.append({"title": title, "url": url})
    children = node.get("Children")
    if isinstance(children, list):
        for child in children:
            _collect_safari_bookmarks(child, out)


def _import_safari_data(source: Path, target: Path) -> tuple[list[str], int, int]:
    items: list[str] = []
    bookmark_count = 0

    bookmarks_plist = source / "Bookmarks.plist"
    if _safe_is_file(bookmarks_plist) and bookmarks_plist.stat().st_size <= _MAX_COPY_BYTES:
        try:
            data = plistlib.loads(bookmarks_plist.read_bytes())
            bookmarks: list[dict[str, str]] = []
            _collect_safari_bookmarks(data, bookmarks)
            if bookmarks:
                bookmark_count = len(bookmarks)
                (target / "bookmarks.json").write_text(
                    json.dumps(bookmarks, indent=2), encoding="utf-8"
                )
                items.append("bookmarks")
        except (OSError, ValueError, plistlib.InvalidFileException) as exc:
            logger.debug("Skipped Safari Bookmarks.plist import: %s", type(exc).__name__)

    return items, 0, bookmark_count


def import_browser_profile(
    *,
    browser: str,
    source_path: str | Path,
    name: str | None = None,
    data_dir: Path | None = None,
    platform: str | None = None,
) -> ImportedBrowserProfile:
    """Import a browser profile snapshot into an isolated Dodaios profile folder."""
    kind = browser.strip().lower()
    if kind not in SUPPORTED_BROWSERS:
        supported = ", ".join(sorted(SUPPORTED_BROWSERS))
        raise ValueError(f"Unsupported browser '{browser}'. Expected one of: {supported}.")

    source = Path(source_path).expanduser()
    if not _safe_is_dir(source):
        raise FileNotFoundError(f"Browser profile directory not found: {source}")
    resolved_source = source.resolve()

    display_name = (name or "").strip() or f"{_BROWSER_LABELS[kind]} ({resolved_source.name})"
    profile_id = f"{kind}-{_slugify(display_name)}-{secrets.token_hex(4)}"
    if not _PROFILE_ID_RE.fullmatch(profile_id):
        profile_id = f"{kind}-{secrets.token_hex(6)}"

    root = _profiles_root(data_dir).resolve()
    target = root / profile_id
    target.mkdir(parents=True, exist_ok=False)

    if kind in _CHROMIUM_BROWSERS:
        items, cookie_count, bookmark_count = _import_chromium_data(resolved_source, target)
    elif kind == "firefox":
        items, cookie_count, bookmark_count = _import_firefox_data(resolved_source, target)
    else:
        items, cookie_count, bookmark_count = _import_safari_data(resolved_source, target)

    if "session_metadata" not in items:
        items.append("session_metadata")

    imported = ImportedBrowserProfile(
        id=profile_id,
        name=display_name,
        browser=kind,
        browser_label=_BROWSER_LABELS[kind],
        source_profile_name=resolved_source.name,
        source_path=str(resolved_source),
        profile_dir=str(target),
        imported_at=datetime.now(UTC).isoformat(),
        imported_items=tuple(items),
        cookie_count=cookie_count,
        bookmark_count=bookmark_count,
        platform_note=platform_note_for(kind, platform),
    )

    (target / "manifest.json").write_text(
        json.dumps(imported.as_dict(), indent=2), encoding="utf-8"
    )
    return imported


def _imported_items(raw: dict[str, Any]) -> tuple[str, ...]:
    return tuple(str(x) for x in (raw.get("imported_items") or []) if isinstance(x, str))


def list_imported_profiles(*, data_dir: Path | None = None) -> list[ImportedBrowserProfile]:
    """List all imported IDE browser profiles stored under ``DATA_DIR / ide_browser_profiles``."""
    root = _profiles_root(data_dir)
    if not _safe_is_dir(root):
        return []

    found: list[ImportedBrowserProfile] = []
    try:
        entries = list(root.iterdir())
    except OSError as exc:
        logger.warning("Could not list imported browser profiles: %s", type(exc).__name__)
        return []

    for child in entries:
        if not _safe_is_dir(child):
            continue
        manifest = child / "manifest.json"
        if not _safe_is_file(manifest):
            continue
        try:
            raw = json.loads(manifest.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                continue
            profile_id = str(raw.get("id") or child.name)
            browser = str(raw.get("browser") or "chrome")
            found.append(
                ImportedBrowserProfile(
                    id=profile_id,
                    name=str(raw.get("name") or profile_id),
                    browser=browser,
                    browser_label=str(
                        raw.get("browser_label") or _BROWSER_LABELS.get(browser, browser)
                    ),
                    source_profile_name=str(raw.get("source_profile_name") or ""),
                    source_path=str(raw.get("source_path") or ""),
                    profile_dir=str(raw.get("profile_dir") or child.resolve()),
                    imported_at=str(raw.get("imported_at") or ""),
                    imported_items=_imported_items(raw),
                    cookie_count=int(raw.get("cookie_count") or 0),
                    bookmark_count=int(raw.get("bookmark_count") or 0),
                    platform_note=str(raw.get("platform_note") or platform_note_for(browser)),
                )
            )
        except (OSError, ValueError, TypeError) as exc:
            logger.warning("Skipping corrupt browser profile manifest %s: %s", manifest, exc)

    found.sort(key=lambda p: p.imported_at, reverse=True)
    return found


def delete_imported_profile(profile_id: str, *, data_dir: Path | None = None) -> bool:
    """Delete an imported IDE browser profile by ID. Returns True if removed."""
    if not _PROFILE_ID_RE.fullmatch(profile_id):
        raise ValueError(f"Invalid profile id: {profile_id!r}")

    root = _profiles_root(data_dir).resolve()
    if not root.is_dir():
        return False
    target = next((child for child in root.iterdir() if child.name == profile_id), None)
    if target is None:
        return False
    if target.is_symlink() or target.resolve() != target or not target.is_dir():
        raise ValueError("Invalid profile directory.")
    manifest = target / "manifest.json"
    if not manifest.is_file() or manifest.is_symlink():
        raise ValueError("Missing or invalid profile manifest.")
    record = json.loads(manifest.read_text(encoding="utf-8"))
    if not isinstance(record, dict) or record.get("id") != target.name:
        raise ValueError("Profile manifest does not match the directory.")
    shutil.rmtree(target)
    return True

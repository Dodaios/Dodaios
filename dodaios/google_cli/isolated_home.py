"""Isolated, hook/mcp-free CLI home for driving ``agy``/``gemini`` headlessly.

Why this exists (the lag fix): the user's real ``~/.gemini/settings.json`` is
polluted with dozens of duplicated BridgeSpace PowerShell ``SessionStart`` /
``BeforeAgent`` hooks plus ``mcpServers``; ``agy`` boots ALL of them on every
``--print`` turn — a 13 s storm of ``powershell.exe`` + ``npm exec`` spawns.
Pointing the child's HOME at an isolated home that carries only the copied OAuth
login + a minimal ``settings.json`` (no ``hooks``, no ``mcpServers``) drops a
turn to ~8 s and stops the per-turn MCP boot (verified live 2026-06-21).

Shared by the brain (``dodaios.plugins.brain.antigravity``) and the mission worker
(``dodaios.missions.workers.google_cli_worker``); it is CLI infrastructure, so it
lives next to the resolver/pty_runner rather than in either consumer.

Google ToS: only the OAuth login *material* is copied (presence-only, never read
into business logic); the token is never scraped to make our own HTTP request.
"""
from __future__ import annotations

import json
import logging
import os
import sys
import threading
from contextlib import suppress
from pathlib import Path

from dodaios.core.config import DATA_DIR

log = logging.getLogger(__name__)

# Serializes isolated-home (re)builds across concurrent turns/workers.
_ISO_HOME_LOCK = threading.Lock()

# Login material mirrored from the real ~/.gemini into the isolated home, as
# paths RELATIVE to ~/.gemini so subdirs are preserved. The Gemini CLI keeps its
# login flat (oauth_creds.json); the Antigravity ``agy`` CLI keeps its token +
# install id under ``antigravity-cli/`` instead — mirroring only the flat files
# left an agy worker logged out under the redirected HOME (verified 2026-06-26,
# agy 1.0.12). We mirror whichever set exists.
_LOGIN_FILES: tuple[tuple[str, ...], ...] = (
    ("oauth_creds.json",),
    ("google_accounts.json",),
    ("installation_id",),
    ("antigravity-cli", "antigravity-oauth-token"),
    ("antigravity-cli", "installation_id"),
)

# The OAuth token files whose presence == "logged in"; a refresh of any of them
# (newer mtime) re-triggers the mirror. Subset of _LOGIN_FILES — the account/id
# files alone are not a login.
_OAUTH_LOGIN_FILES: tuple[tuple[str, ...], ...] = (
    ("oauth_creds.json",),
    ("antigravity-cli", "antigravity-oauth-token"),
)
_MTIME_MARKER = ".jarvis_src_mtime"


def _latest_login_mtime(real_dir: str) -> float | None:
    """Newest mtime across present, non-empty OAuth login files, or ``None``.

    ``None`` means "logged out" (no usable token in any known location). Using
    the newest mtime across both the Gemini and agy token locations makes a
    fresh login in either path re-trigger the mirror.
    """
    mtimes: list[float] = []
    for rel in _OAUTH_LOGIN_FILES:
        path = os.path.join(real_dir, *rel)
        with suppress(OSError):
            if os.path.isfile(path) and os.path.getsize(path) > 0:
                mtimes.append(os.path.getmtime(path))
    return max(mtimes) if mtimes else None


def real_gemini_dir() -> str:
    """The user's real ~/.gemini dir — read-only source of the OAuth login."""
    override = os.environ.get("GEMINI_HOME")
    return override if override else os.path.join(os.path.expanduser("~"), ".gemini")


def iso_home_root() -> str:
    """Stable dir hosting the isolated, hook/mcp-free CLI home (HOME points here)."""
    return os.path.join(str(DATA_DIR), "agy_cli_home")


def real_keychains_dir() -> str:
    """The user's macOS login keychains, found through the real home."""
    return os.path.join(os.path.expanduser("~"), "Library", "Keychains")


def _link_macos_keychains(dest_root: str) -> None:
    """Make the login Keychain visible under the redirected HOME (macOS only).

    agy 1.4+ keeps its login in the Keychain, and `security` looks for the
    default keychain under $HOME/Library/Keychains. With HOME pointed here it
    finds none (exit 44), so a real turn would run logged out. A symlink to the
    real folder fixes that; nothing is copied, the secret never leaves the
    Keychain.
    """
    if sys.platform != "darwin":
        return
    target = real_keychains_dir()
    link = os.path.join(dest_root, "Library", "Keychains")
    if os.path.islink(link) and os.readlink(link) == target:
        return
    if os.path.lexists(link):
        log.warning("isolated CLI home: %s exists and is not our keychain link; left alone", link)
        return
    os.makedirs(os.path.dirname(link), exist_ok=True)
    os.symlink(target, link)


def _copy_private_file(src: str, dst: str) -> None:
    """Copy a credential file atomically so it is never world-readable on POSIX."""
    os.makedirs(os.path.dirname(dst), mode=0o700, exist_ok=True)
    tmp = f"{dst}.{os.getpid()}.tmp"
    with suppress(OSError):
        os.remove(tmp)
    data = Path(src).read_bytes()
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    committed = False
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        if os.name == "posix":
            os.chmod(tmp, 0o600)
        os.replace(tmp, dst)
        committed = True
    finally:
        if not committed:
            with suppress(OSError):
                os.remove(tmp)


def _copy_private_file(src: str, dst: str) -> None:
    """Copy a credential file atomically so it is never world-readable on POSIX."""
    os.makedirs(os.path.dirname(dst), mode=0o700, exist_ok=True)
    tmp = f"{dst}.{os.getpid()}.tmp"
    with suppress(OSError):
        os.remove(tmp)
    data = Path(src).read_bytes()
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    committed = False
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        if os.name == "posix":
            os.chmod(tmp, 0o600)
        os.replace(tmp, dst)
        committed = True
    finally:
        if not committed:
            with suppress(OSError):
                os.remove(tmp)


def isolated_login_paths(dest_root: str) -> list[Path]:
    """Every login copy an isolated home may hold, and the note of their age."""
    return [Path(dest_root, ".gemini", *rel) for rel in (*_LOGIN_FILES, (_MTIME_MARKER,))]


def _keep_private(dest_root: str) -> None:
    """Owner-only folders and login copies, also those an earlier version left wider."""
    if os.name != "posix":
        return
    g = os.path.join(dest_root, ".gemini")
    for path, mode in (
        (dest_root, 0o700),
        (g, 0o700),
        (os.path.join(g, "antigravity-cli"), 0o700),
        *((os.path.join(g, *rel), 0o600) for rel in _LOGIN_FILES),
    ):
        with suppress(OSError):  # absent, or on a file system without modes
            os.chmod(path, mode)


def ensure_isolated_home(*, real_dir: str, dest_root: str, model: str = "") -> str | None:
    """Build/refresh an isolated CLI home so agy/gemini never boot the user's
    per-turn hooks or MCP servers — the actual lag fix.

    Keeps the OAuth login (so the subscription stays signed in under the
    redirected HOME) but a minimal ``settings.json`` with the model pinned (when
    one is given) and **no** ``hooks`` / ``mcpServers``. When the real creds vanish (logout removed
    ``~/.gemini/oauth_creds.json``) the stale copy is dropped so the CLI is logged
    out under the redirected HOME too.

    Returns the home dir to point ``HOME``/``USERPROFILE`` at, or ``None`` on
    failure (the caller then leaves HOME alone and the CLI uses the real home).
    """
    try:
        with _ISO_HOME_LOCK:
            g = os.path.join(dest_root, ".gemini")
            os.makedirs(g, mode=0o700, exist_ok=True)
            _keep_private(dest_root)
            marker = os.path.join(g, _MTIME_MARKER)
            login_mtime = _latest_login_mtime(real_dir)
            if login_mtime is not None:
                # Re-sync only when the real login changes (a fresh login), so the
                # CLI's own token refresh inside the home is not clobbered.
                stamp = repr(login_mtime)
                prev: str | None = None
                if os.path.isfile(marker):
                    with suppress(OSError):
                        with open(marker, encoding="utf-8") as fh:
                            prev = fh.read().strip()
                if prev != stamp:
                    for rel in _LOGIN_FILES:
                        src = os.path.join(real_dir, *rel)
                        if os.path.isfile(src):
                            dst = os.path.join(g, *rel)
                            _copy_private_file(src, dst)
                    with open(marker, "w", encoding="utf-8") as fh:
                        fh.write(stamp)
            else:
                # Logout removed the real login → drop every stale copy so the CLI
                # is logged out under the redirected HOME too.
                for rel in (*_LOGIN_FILES, (_MTIME_MARKER,)):
                    with suppress(OSError):
                        os.remove(os.path.join(g, *rel))
            # ``selectedType`` is required, not cosmetic: without it agy waits
            # for a sign-in choice nobody can make and prints nothing (1.5.21).
            settings: dict[str, object] = {
                "security": {"auth": {"selectedType": "oauth-personal"}}
            }
            if model:
                settings["model"] = {"name": model}
            tmp = os.path.join(g, "settings.json.tmp")
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(settings, fh)
            os.replace(tmp, os.path.join(g, "settings.json"))
            return dest_root
    except OSError as exc:
        log.warning("isolated CLI home setup failed: %s", exc)
        return None


def redirect_home_env(env: dict[str, str], iso: str) -> dict[str, str]:
    """Point ``env``'s HOME at the isolated home so the CLI reads our minimal,
    hook/mcp-free settings. Mutates and returns ``env`` for convenience."""
    env["USERPROFILE"] = iso
    env["HOME"] = iso
    drive, rest = os.path.splitdrive(iso)
    if drive:
        env["HOMEDRIVE"] = drive
        env["HOMEPATH"] = rest or "\\"
    return env

"""Bring an installed campus up to the release this app is pinned to.

The game ships as a separate package, so a newer checkout alone never changes
what an installed campus shows. An older station is still a verified release
and would start without a word. Opening the campus therefore compares the
installed package with the pin and replaces an older one first.

Only the pinned installer in the local package cache can run, after its bytes
were verified under a lock that denies writes. A first installation stays an
explicit choice of the person.
"""

from __future__ import annotations

import json
import logging
import re
import subprocess
import time
from contextlib import ExitStack
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from typing import Any

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from dodaios.platform import user_dirs
from dodaios.ui.web import canopy_download, canopy_start

log = logging.getLogger(__name__)
_STATION = ("127.0.0.1", 7820)
_APP = "dodaios-canopy"
_SETUP_SECONDS = 600
_GAME_SECONDS = 900
_STOP_SECONDS = 60


def _installed_setup(station: Path) -> str | None:
    """Digest of the setup that placed this station, or None without a station."""
    try:
        if (station / ".canopy-station").read_bytes()[:16] != b"dodaios-canopy":
            return None
    except FileNotFoundError:
        return None
    try:
        first = (station / ".canopy-setup").read_text(encoding="ascii")[:512].split("\n")[0]
    except (FileNotFoundError, UnicodeDecodeError):
        return ""  # Installed before releases left a receipt.
    return first.strip() if re.fullmatch(r"[a-f0-9]{64}", first.strip()) else ""


def _call(method: str, path: str, token: str | None = None) -> tuple[int, dict[str, Any]]:
    connection = HTTPConnection(*_STATION, timeout=10)
    try:
        headers = {"X-Canopy-Session": token} if token else {}
        connection.request(method, path, headers=headers)
        reply = connection.getresponse()
        body = reply.read(1024 * 1024)
        data = json.loads(body) if reply.status == 200 else {}
        return reply.status, data if isinstance(data, dict) else {}
    finally:
        connection.close()


def _session() -> dict[str, Any] | None:
    """State of the running station, or None when nothing listens there."""
    try:
        status, data = _call("GET", "/session")
    except ConnectionRefusedError:
        return None
    if status != 200 or data.get("app") != _APP or not isinstance(data.get("token"), str):
        raise ValueError("Another program answers on the campus port")
    return data


def _stop_station() -> None:
    """Ask the running station to leave. It refuses while it changes the game."""
    deadline = time.monotonic() + _STOP_SECONDS
    while time.monotonic() < deadline:
        try:
            session = _session()
            if session is None:
                return
            _call("POST", "/manage/exit", session["token"])
        except (HTTPException, OSError) as exc:
            log.debug("Campus station is closing (%s)", type(exc).__name__)
        time.sleep(0.5)
    raise ValueError("The running campus did not close")


def _install_game() -> None:
    """The station unpacks its own game. Repeat what the person chose before."""
    deadline = time.monotonic() + _GAME_SECONDS
    asked = False
    while time.monotonic() < deadline:
        try:
            session = _session()
        except (HTTPException, OSError) as exc:
            log.debug("Campus station is starting (%s)", type(exc).__name__)
            session = None
        if session is not None:
            if session.get("installed"):
                return
            if asked and session.get("error"):
                raise ValueError("The campus game could not be unpacked")
            if not asked:
                asked = _call("POST", "/manage/install", session["token"])[0] == 200
        time.sleep(0.7)
    raise ValueError("The campus game was not ready in time")


def update_installed_studio() -> str:
    """Return ``current``, ``absent``, ``missing`` (no local package) or ``updated``."""
    local = user_dirs.real_local_app_data()
    if not local:
        raise ValueError("Unavailable local app folder")
    root = Path(local) / "Dodaios"
    station = root / "Canopy" / "Station"
    pin = canopy_download.CANOPY_SETUP_SHA256
    # Two small reads decide the usual case. Nothing is hashed on this path.
    installed = _installed_setup(station)
    if installed is None:
        return "absent"
    if installed == pin:
        return "current"
    setup = root / "Packages" / "Canopy" / pin / "Canopy-Setup.exe"
    if not setup.is_file():
        log.warning("The installed campus is older than this app and no package is staged")
        return "missing"
    had_game = (root / "Canopy" / "Runtime" / ".canopy-release.json").is_file()
    with canopy_start._LOCK, ExitStack() as locks:
        if _installed_setup(station) != pin:
            canopy_download._require_directory(setup.parent)
            locks.enter_context(canopy_start._open_shared_read(setup))
            if not canopy_download._verified(setup, setup.lstat(), current=True):
                raise ValueError("Unverified campus package")
            _stop_station()
            log.info("Updating the installed campus")
            result = subprocess.run(
                [str(setup), "--prepare-only"],
                cwd=setup.parent,
                env=canopy_start._environment("win32"),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=NO_WINDOW_CREATIONFLAGS,
                timeout=_SETUP_SECONDS,
                check=False,
            )
            if result.returncode != 0 or _installed_setup(station) != pin:
                raise ValueError(f"Campus setup ended with code {result.returncode}")
    canopy_start.start_installed_studio("win32")
    if had_game:
        _install_game()
    return "updated"

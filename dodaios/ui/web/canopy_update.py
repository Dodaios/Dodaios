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

import hashlib
import json
import logging
import os
import re
import shutil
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
_GAME_MARKER = ".canopy-release.json"
_SETUP_SECONDS = 600
_GAME_SECONDS = 900
_STOP_SECONDS = 60


def _record(path: Path) -> dict[str, Any]:
    """A small JSON file of the installation, or nothing usable."""
    try:
        data = json.loads(path.read_bytes()[: 1024 * 1024])
    except (FileNotFoundError, ValueError) as exc:
        log.debug("No usable campus record %s (%s)", path.name, type(exc).__name__)
        return {}
    return data if isinstance(data, dict) else {}


def _version(value: object) -> tuple[int, ...]:
    """The leading numbers of a release. A campus without any counts as older."""
    found = re.match(r"\d+(\.\d+){0,3}", value) if isinstance(value, str) else None
    return tuple(map(int, found[0].split("."))) if found else ()


def _is_older(station: Path) -> bool:
    """Compare versions, so a newer campus than this app knows stays as it is."""
    installed = _record(station / "package.json").get("version")
    return _version(installed) < _version(canopy_download.CANOPY_VERSION)


def _game_is_behind(root: Path) -> bool:
    """A person who played before has a game. It must match the station."""
    game = _record(root / "Runtime" / _GAME_MARKER).get("sha256")
    return game is not None and game != _record(root / "Station" / "package.json").get("sha256")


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
        log.debug("No campus station is running")
        return None
    if status != 200 or data.get("app") != _APP or not isinstance(data.get("token"), str):
        raise ValueError("Another program answers on the campus port")
    return data


def _released(marker: Path) -> bool:
    """The station keeps its marker open until its renderer has closed too."""
    process = canopy_start._process
    if process is not None and process.poll() is None:
        return False
    try:
        canopy_start._open_shared_read(marker, share=0).close()
    except PermissionError:
        log.debug("The campus station still holds its marker")
        return False
    return True


def _stop_station(station: Path) -> None:
    """Ask the running station to leave. It refuses while it changes the game."""
    deadline = time.monotonic() + _STOP_SECONDS
    while time.monotonic() < deadline:
        try:
            session = _session()
        except (HTTPException, OSError) as exc:
            log.debug("Campus station is closing (%s)", type(exc).__name__)
            session = None
        if session is None:
            if _released(station / ".canopy-station"):
                return
        elif session.get("staging"):
            raise ValueError("A development campus is running")
        else:
            _call("POST", "/manage/exit", session["token"])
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
                raise ValueError(f"The campus game was not unpacked ({session['error']})")
            if not asked:
                # Accepted work answers 202. A busy station answers 409.
                asked = _call("POST", "/manage/install", session["token"])[0] in (200, 202)
        time.sleep(0.7)
    raise ValueError("The campus game was not ready in time")


def _require_alone(setup: Path) -> None:
    if [item.name for item in setup.parent.iterdir()] != [setup.name]:
        raise ValueError("Unexpected file beside the campus package")


def _discard_game(folder: Path, files: dict[str, Any]) -> None:
    """Remove the replaced game, 1.4 GB, but nothing a person added or changed."""
    root = folder.resolve()
    parents = {folder}
    for name, expected in files.items():
        path = folder / name
        # A link, or a name that leaves the folder, resolves to another place.
        place = path.resolve()
        if place != root / name or root not in place.parents or not path.is_file():
            continue
        if path.stat().st_size == expected.get("size"):
            with path.open("rb") as stream:
                same = hashlib.file_digest(stream, "sha256").hexdigest() == expected.get("sha256")
            if same:
                path.unlink()
                parents.update(p for p in path.parents if folder in p.parents)
    (folder / _GAME_MARKER).unlink(missing_ok=True)
    for parent in sorted(parents, key=lambda p: len(p.parts), reverse=True):
        if not os.listdir(parent):
            parent.rmdir()


def _replace_station(setup: Path, station: Path) -> None:
    """Run the pinned setup while nobody can exchange it or put files beside it."""
    with ExitStack() as locks:
        canopy_download._require_directory(setup.parent)
        locks.enter_context(canopy_start._open_shared_read(setup))
        canopy_download._require_directory(setup.parent)
        _require_alone(setup)
        if not canopy_download._verified(setup, setup.lstat(), current=True):
            raise ValueError("Unverified campus package")
        kept = set(station.parent.glob("PreviousStation-*"))
        _stop_station(station)
        log.info("Updating the installed campus to %s", canopy_download.CANOPY_VERSION)
        _require_alone(setup)  # Hashing and closing the station took a while.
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
    if result.returncode != 0 or _is_older(station):
        raise ValueError(f"Campus setup ended with code {result.returncode}")
    for folder in set(station.parent.glob("PreviousStation-*")) - kept:
        # Setup keeps the replaced release, 1.5 GB of files that never change.
        # Leave the folder alone as soon as it holds anything else.
        if all(item.name in canopy_start._ALLOWED for item in folder.iterdir()):
            try:
                shutil.rmtree(folder)
            except OSError as exc:
                log.warning("The replaced campus release stays on disk (%s)", exc)


def update_installed_studio() -> str:
    """Return ``current``, ``absent``, ``missing`` (no local package) or ``updated``."""
    local = user_dirs.real_local_app_data()
    if not local:
        raise ValueError("Unavailable local app folder")
    root = Path(local) / "Dodaios"
    campus = root / "Canopy"
    station = campus / "Station"
    # A few small reads decide the usual case. Nothing is hashed on this path.
    if not (station / ".canopy-station").is_file():
        return "absent"
    if not _is_older(station) and not _game_is_behind(campus):
        return "current"
    pin = canopy_download.CANOPY_SETUP_SHA256
    setup = root / "Packages" / "Canopy" / pin / "Canopy-Setup.exe"
    replaced = _record(station / "package.json").get("files")
    kept = set(campus.glob("Preserved-*"))
    with canopy_start._LOCK:
        if _is_older(station):
            if not setup.is_file():
                log.warning("The installed campus is older than this app. No package is staged")
                return "missing"
            _replace_station(setup, station)
    canopy_start.start_installed_studio("win32")
    if _game_is_behind(campus):
        _install_game()
        for folder in set(campus.glob("Preserved-*")) - kept:
            try:
                _discard_game(folder, replaced if isinstance(replaced, dict) else {})
            except OSError as exc:
                log.warning("The replaced campus game stays on disk (%s)", exc)
    return "updated"

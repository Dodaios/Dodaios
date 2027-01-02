"""Verify the offline download against this running station.

Setup stages a complete copy and a fixed-format checksum receipt beside the
launcher. The receipt is bound once per launcher lifetime. The frozen launcher
also pins the package and inventory digests at build time. This protects local
integrity, not the publisher identity of the original unsigned setup program.
"""

from __future__ import annotations

import hashlib
import io
import os
import re
import stat
import sys
import zipfile
import zlib
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from station import installer

_SETUP = "Canopy-Setup.exe"
_LAUNCHER = "Canopy-Station.exe"
_MARKER = ".canopy-station"
_RECEIPT = ".canopy-setup"
_MAX_STATION = 256 * 1024 * 1024
_MAX_STUB = 16 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class _Release:
    setup: str
    launcher: str
    manifest: str
    package: str
    station: str
    station_bytes: int
    package_bytes: int


_running: _Release | None = None


def _plain(path: Path) -> os.stat_result:
    installer._safe_path(path)
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("unmanaged_file")
    return info


@contextmanager
def _reader(path: Path) -> Iterator[BinaryIO]:
    before = _plain(path)
    with path.open("rb") as stream:
        if not os.path.samestat(before, os.fstat(stream.fileno())):
            raise ValueError("changed_file")
        yield stream
        after = _plain(path)
        if not os.path.samestat(before, after) or (
            before.st_size,
            before.st_mtime_ns,
        ) != (after.st_size, after.st_mtime_ns):
            raise ValueError("changed_file")


def _release(directory: Path) -> _Release | None:
    try:
        with _reader(directory / _RECEIPT) as stream:
            raw = stream.read(513)
        fields = raw.decode("ascii").splitlines()
        if (
            len(raw) > 512
            or len(fields) != 7
            or any(not re.fullmatch(r"[a-f0-9]{64}", part) for part in fields[:5])
            or any(not re.fullmatch(r"[1-9][0-9]{0,15}", part) for part in fields[5:])
        ):
            return None
        release = _Release(*fields[:5], int(fields[5]), int(fields[6]))
        if release.station_bytes > _MAX_STATION or installer._RELEASE_PIN != (
            release.package,
            release.manifest,
        ):
            return None
        return release
    except (OSError, ValueError, installer.InstallError):
        return None  # Older or damaged installs still have a usable launcher.


@contextmanager
def launcher_lease() -> Iterator[None]:
    """Hold the native setup's ownership marker open while this launcher runs.

    Setup can compare identical installs. Its exclusive marker check before a
    replacement fails while any launcher has a shared reader. An unpacked build
    has no marker and therefore never offers an adjacent executable as a download.
    """
    global _running
    directory = Path(sys.executable).absolute().parent
    marker = directory / _MARKER
    if not getattr(sys, "frozen", False) or not marker.exists():
        yield
        return
    with _reader(marker) as stream:
        if stream.read(64) != installer.APP.encode("ascii"):
            raise ValueError("unmanaged_station")
        _running = _release(directory)
        try:
            yield
        finally:
            _running = None


def _launcher_matches(directory: Path, compressed: bytes, release: _Release) -> bool:
    # A station-only update can reuse the same game archive. Check the actual
    # embedded launcher too, without extracting anything to disk.
    if hashlib.sha256(compressed).hexdigest() != release.station:
        return False
    launcher = directory / _LAUNCHER
    with _reader(launcher) as stream:
        size = os.fstat(stream.fileno()).st_size
        if not 0 < size <= _MAX_STATION:
            return False
        if hashlib.file_digest(stream, "sha256").hexdigest() != release.launcher:
            return False
    with zipfile.ZipFile(io.BytesIO(compressed)) as archive:
        if archive.getinfo(_LAUNCHER).file_size != size:
            return False
        if not 0 < archive.getinfo("package.json").file_size <= 32 * 1024 * 1024:
            return False
        for name, expected in (
            (_LAUNCHER, release.launcher),
            ("package.json", release.manifest),
        ):
            with archive.open(name) as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                    return False
    return True


def _matches(path: Path, release: _Release) -> bool:
    with _reader(path) as stream:
        size = os.fstat(stream.fileno()).st_size
        prefix = size - release.station_bytes - release.package_bytes
        if not 1024 <= prefix <= _MAX_STUB:
            return False
        stub = stream.read(prefix)
        if not stub.startswith(b"MZ"):
            return False
        complete = hashlib.sha256(stub)
        station = stream.read(release.station_bytes)
        if not _launcher_matches(path.parent, station, release):
            return False
        complete.update(station)
        package = hashlib.sha256()
        while chunk := stream.read(installer.CHUNK):
            complete.update(chunk)
            package.update(chunk)
        return (
            complete.hexdigest() == release.setup
            and package.hexdigest() == release.package
        )


def _offered(base: Path, check: Callable[[Path, _Release], bool]) -> Path | None:
    """Frozen builds accept only the managed copy from their own installation.

    Source-mode development and tests retain the previous local fixture path.
    """
    try:
        root = Path(base).absolute()
        if root.drive.startswith("\\\\") or ".." in root.parts:
            return None
        if not getattr(sys, "frozen", False):
            fixture = root / _SETUP
            return fixture if _plain(fixture).st_size else None
        directory = root / "Station"
        if directory / _LAUNCHER != Path(sys.executable).absolute():
            return None
        release = _running
        if release is None or _release(directory) != release:
            return None
        with _reader(directory / _MARKER) as marker:
            if marker.read(64) != installer.APP.encode("ascii"):
                return None
        path = directory / _SETUP
        return path if check(path, release) else None
    except (
        OSError,
        ValueError,
        KeyError,
        RuntimeError,
        EOFError,
        installer.InstallError,
        zipfile.BadZipFile,
        zlib.error,
    ):
        return None  # A failed check hides the installer without disabling the game.


def offered_setup(base: Path) -> Path | None:
    """Tell whether an offline copy can be offered, without reading its body."""
    return _offered(
        base,
        lambda path, release: 1024
        <= _plain(path).st_size - release.station_bytes - release.package_bytes
        <= _MAX_STUB,
    )


def verified_setup(base: Path) -> Path | None:
    """Check every byte of the offline copy before a download, in a worker thread."""
    return _offered(base, _matches)

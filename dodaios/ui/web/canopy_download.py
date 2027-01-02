"""Publish the optional offline Canopy installer without opening or running it."""

from __future__ import annotations

import hashlib
import logging
import os
import stat
import tempfile
import threading
from pathlib import Path
from typing import IO

from dodaios.platform import user_dirs

# These are release pins, independent of the launcher, its manifest and any
# files it serves. Bump both when shipping a new offline installer.
CANOPY_VERSION = "0.6.4"
CANOPY_SETUP_SIZE = 601968129
CANOPY_SETUP_SHA256 = "dbba5b29e250116fcad4bf1fd6dfdddf9f4243768a051f57fc376fbbbc3d59c8"
_JOINTS_SETUP = (796766648, "1e022dd57fdb616c012aebd11a09e63c71cc09ccd17461e44e6e80198f9e2426")
_DESKS_SETUP = (796703027, "d9a1947a3054073afd5e62d9c75677286c056b712eb9015dd00e073f2b883542")
_VISTA_SETUP = (792552726, "1d9cf503acfea421c94ea77a8edcdc529845883fa1e9b51550339ad005e8361d")
# The two stations before that share the original Horizon game archive.
_HORIZON_SETUP = (712723698, "024ba981c1334061d053c04da12fc2ffd38e5883ada2002e70d260ecad29ad0e")
_QUALITY_SETUP = (712726764, "166c4e70c388b5d4191e66e5ea4b05649aa539fdbe7e3c0040191b2c6825ddb0")
_INSTALLER = "Canopy-Setup.exe"
_SAVE_LOCK = threading.Lock()
_LOG = logging.getLogger(__name__)


def _linked(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _require_directory(directory: Path) -> None:
    """Check every component before descending, including Windows junctions."""
    if not directory.is_absolute() or directory.drive.startswith("\\\\") or ".." in directory.parts:
        raise ValueError("Expected a local absolute directory")
    for path in (*reversed(directory.parents), directory):
        info = path.lstat()
        if _linked(info) or not stat.S_ISDIR(info.st_mode):
            raise ValueError("Unsafe installer directory")


def _verified(
    path: Path, info: os.stat_result, output: IO[bytes] | None = None, *, current: bool = False
) -> bool:
    """Hash exactly the pinned bytes, optionally staging that very same stream."""
    pins = {(CANOPY_SETUP_SIZE, CANOPY_SETUP_SHA256)}
    if not current:
        pins.update((_JOINTS_SETUP, _DESKS_SETUP, _VISTA_SETUP, _HORIZON_SETUP, _QUALITY_SETUP))
    if (
        _linked(info)
        or not stat.S_ISREG(info.st_mode)
        or info.st_nlink != 1
        or not any(info.st_size == size for size, _ in pins)
    ):
        return False
    digest = hashlib.sha256()
    with path.open("rb") as source:
        if not os.path.samestat(info, os.fstat(source.fileno())):
            raise ValueError("Installer changed before verification")
        remaining = info.st_size
        while remaining:
            chunk = source.read(min(1024 * 1024, remaining))
            if not chunk:
                return False
            remaining -= len(chunk)
            digest.update(chunk)
            if output is not None:
                output.write(chunk)
        if source.read(1) or (info.st_size, digest.hexdigest()) not in pins:
            return False
        after = path.lstat()
        return (
            os.path.samestat(info, after)
            and not _linked(after)
            and after.st_nlink == 1
            and after.st_size == info.st_size
            and after.st_mtime_ns == info.st_mtime_ns
        )


def _publish(source: Path, target: Path, *, current: bool = False) -> None:
    """Only make an executable name visible after verification, without clobbering."""
    _require_directory(source.parent)
    info = source.lstat()
    pending: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=target.parent, prefix=".canopy-", suffix=".part", delete=False
        ) as out:
            pending = Path(out.name)
            if not _verified(source, info, out.file, current=current):
                raise ValueError("Unverified installer")
            out.flush()
            os.fsync(out.fileno())
            staged = os.fstat(out.fileno())
        _require_directory(target.parent)
        # Verify the actual flushed file too. A same-size edit to the partial
        # file must not acquire an executable name.
        written = pending.lstat()
        if not os.path.samestat(staged, written) or not _verified(
            pending, written, current=current
        ):
            raise ValueError("Staged installer changed")
        if os.name == "nt":
            # Windows rename fails if the destination appeared during the copy.
            pending.rename(target)
            pending = None
        else:
            # Keep the no-overwrite guarantee in cross-platform tests, too.
            os.link(pending, target)
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)


def save_verified_installer() -> Path:
    """Reuse a verified copy, including one saved before the launcher was installed."""
    with _SAVE_LOCK:
        downloads = user_dirs.downloads_dir()
        _require_directory(downloads.parent)
        downloads.mkdir(exist_ok=True)
        _require_directory(downloads)
        target = None
        previous = None
        # Bound the search and check past gaps left by deleted older downloads.
        for index in range(32):
            candidate = downloads / (_INSTALLER if not index else f"Canopy-Setup-{index}.exe")
            try:
                info = candidate.lstat()
            except FileNotFoundError:
                # An absent candidate is a free download slot. A later name
                # can still contain the exact release, so keep looking.
                if target is None:
                    target = candidate
                continue
            if _verified(candidate, info, current=True):
                return candidate
            if previous is None and not _linked(info) and info.st_size != CANOPY_SETUP_SIZE:
                if _verified(candidate, info):
                    previous = candidate

        local = user_dirs.real_local_app_data() or os.environ.get("LOCALAPPDATA")
        if not local:
            raise ValueError("Local application directory unavailable")
        # A local offline deployment may stage an optional extension before
        # anyone has installed it. The packaged copy is independent of the
        # station. No HTTP URL, file path or release choice comes from the UI.
        root = Path(local) / "Dodaios"
        cache = root / "Packages" / "Canopy" / CANOPY_SETUP_SHA256
        try:
            _require_directory(cache)
        except FileNotFoundError:
            # Older releases only provide their copy in the installed station.
            source = root / "Canopy" / "Station" / _INSTALLER
            current = False
            if previous is not None:
                try:
                    _require_directory(source.parent)
                    installed = source.lstat()
                except FileNotFoundError:
                    _LOG.debug("Canopy setup is offline. Reusing an earlier verified download.")
                    return previous
                if _linked(installed) or installed.st_size != CANOPY_SETUP_SIZE:
                    return previous
        else:
            source = cache / _INSTALLER
            current = True
        if target is None:
            raise FileExistsError("No installer filename available")
        _publish(source, target, current=current)
        return target

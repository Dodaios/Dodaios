"""Verify the system-installed Canopy station before a Unix desktop launch."""

from __future__ import annotations

import hashlib
import os
import stat
from pathlib import Path

INSTALLATIONS = {
    "linux": (Path("/opt/dodaios/canopy"), Path("Canopy/Canopy")),
    "darwin": (Path("/Library/Dodaios/Canopy"), Path("Canopy.app/Contents/MacOS/Canopy")),
}
RECEIPT = "station.sha256"


def _managed(path: Path) -> None:
    info = path.lstat()
    if info.st_uid != 0 or info.st_mode & 0o022 or stat.S_ISLNK(info.st_mode):
        raise ValueError("Unmanaged Canopy installation")


def station_digest(root: Path, launcher: Path, *, installed: bool) -> str:
    """Bind all loader inputs, including PyInstaller libraries and framework links.

    The frozen station independently verifies the large archive against embedded
    hashes. Do not copy or hash the game on every visit to the desktop window.
    """
    bundle = root / launcher.parts[0]
    manifest = root / "Station/package.json"
    if bundle.is_symlink() or not bundle.is_dir() or manifest.is_symlink():
        raise ValueError("Invalid Canopy layout")
    digest = hashlib.sha256()
    for path in (manifest, *sorted(bundle.rglob("*"))):
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode):
            target = os.readlink(path)
            if Path(target).is_absolute() or not path.resolve(strict=True).is_relative_to(bundle):
                raise ValueError("Invalid Canopy bundle link")
            value = "link " + target
        else:
            if installed:
                _managed(path)
            if stat.S_ISDIR(info.st_mode):
                continue
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError("Invalid Canopy component")
            with path.open("rb") as stream:
                value = hashlib.file_digest(stream, "sha256").hexdigest()
        digest.update(f"{path.relative_to(root).as_posix()}\0{value}\0".encode())
    return digest.hexdigest()


def verified_program(platform: str) -> Path:
    root, launcher = INSTALLATIONS[platform]
    # The OS installer owns this receipt. Never use a pin from a portable
    # download or a user-selected path to authorize automatic execution.
    for path in (*reversed(root.parents), root, root / launcher.parts[0], root / "Station"):
        _managed(path)
    receipt = root / RECEIPT
    _managed(receipt)
    program = root / launcher
    if (
        not receipt.is_file()
        or receipt.stat().st_size != 65
        or not program.is_file()
        or program.is_symlink()
        or not os.access(program, os.X_OK)
        or receipt.read_text(encoding="ascii")
        != station_digest(root, launcher, installed=True) + "\n"
    ):
        raise ValueError("Unrecognized Canopy station")
    return program

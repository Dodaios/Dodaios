"""Planting the app's key must never damage the keys already on the server."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from dodaios.computers.ssh import authorize_key_command
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

SH = shutil.which("sh")
pytestmark = pytest.mark.skipif(SH is None, reason="needs a POSIX shell")

NEW_KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAInew personal-jarvis@test"
OLD_KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIold"


def _run(home: Path) -> None:
    shell_dir = Path(str(SH)).parent
    paths = [str(shell_dir)]
    if os.name == "nt":
        # Utilities in Git for Windows can depend on DLLs in the matching runtime.
        git_root = shell_dir.parent.parent if shell_dir.parent.name == "usr" else shell_dir.parent
        paths.extend(str(git_root / part / "bin") for part in ("usr", "mingw64", "clangarm64"))
    paths.append(os.defpath)
    subprocess.run(  # noqa: S603 — fixed argv
        [str(SH), "-c", authorize_key_command(NEW_KEY)],
        env={
            # Git for Windows utilities need the OS runtime paths in a clean environment.
            **{name: os.environ[name] for name in ("SystemRoot", "WINDIR", "TEMP", "TMP")
               if os.name == "nt" and name in os.environ},
            "HOME": str(home),
            "PATH": os.pathsep.join(paths),
            "LC_ALL": "C",
        },
        check=True,
        encoding="utf-8",
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )


def _lines(home: Path) -> list[str]:
    return (home / ".ssh" / "authorized_keys").read_text(encoding="utf-8").splitlines()


def test_a_last_line_without_newline_is_not_glued_to_the_new_key(tmp_path: Path) -> None:
    ssh = tmp_path / ".ssh"
    ssh.mkdir()
    (ssh / "authorized_keys").write_bytes(OLD_KEY.encode())  # no trailing newline

    _run(tmp_path)

    assert _lines(tmp_path) == [OLD_KEY, NEW_KEY]


def test_planting_twice_adds_the_key_once(tmp_path: Path) -> None:
    _run(tmp_path)
    _run(tmp_path)

    assert _lines(tmp_path) == [NEW_KEY]


@pytest.mark.parametrize("ending", [b"\n", b"\r\n", b""])
def test_existing_key_is_preserved_with_any_line_ending(tmp_path: Path, ending: bytes) -> None:
    folder = tmp_path / ".ssh"
    folder.mkdir()
    target = folder / "authorized_keys"
    original = NEW_KEY.encode() + ending
    target.write_bytes(original)

    _run(tmp_path)

    assert target.read_bytes() == original

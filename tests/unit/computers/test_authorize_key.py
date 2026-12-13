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
    subprocess.run(  # noqa: S603 — fixed argv
        [str(SH), "-c", authorize_key_command(NEW_KEY)],
        env={
            "HOME": str(home),
            "PATH": os.pathsep.join((str(Path(str(SH)).parent), os.defpath)),
        },
        check=True,
        encoding="utf-8",
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )


def _lines(home: Path) -> list[str]:
    return (home / ".ssh" / "authorized_keys").read_text(encoding="utf-8").splitlines()


def _failure_details(home: Path) -> str:
    version = subprocess.run(  # noqa: S603 — fixed argv
        [
            str(SH),
            "-c",
            "command -v sh; sh --version; command -v grep; grep --version; "
            "command -v tail; tail --version",
        ],
        env={"HOME": str(home), "PATH": os.pathsep.join((str(Path(str(SH)).parent), os.defpath))},
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=5,
        check=False,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    contents = (home / ".ssh" / "authorized_keys").read_bytes()
    return (
        f"shell={Path(str(SH)).resolve()}; version_exit={version.returncode}; "
        f"version_stdout={version.stdout!r}; version_stderr={version.stderr!r}; "
        f"authorized_keys_bytes={contents!r}"
    )


def test_a_last_line_without_newline_is_not_glued_to_the_new_key(tmp_path: Path) -> None:
    ssh = tmp_path / ".ssh"
    ssh.mkdir()
    (ssh / "authorized_keys").write_bytes(OLD_KEY.encode())  # no trailing newline

    _run(tmp_path)

    assert _lines(tmp_path) == [OLD_KEY, NEW_KEY], _failure_details(tmp_path)


def test_planting_twice_adds_the_key_once(tmp_path: Path) -> None:
    _run(tmp_path)
    _run(tmp_path)

    assert _lines(tmp_path) == [NEW_KEY], _failure_details(tmp_path)


def test_existing_crlf_key_is_not_duplicated_or_rewritten(tmp_path: Path) -> None:
    ssh = tmp_path / ".ssh"
    ssh.mkdir()
    original = f"{OLD_KEY}\r\n{NEW_KEY}\r\n".encode()
    keys = ssh / "authorized_keys"
    keys.write_bytes(original)

    _run(tmp_path)
    _run(tmp_path)

    assert keys.read_bytes() == original, _failure_details(tmp_path)

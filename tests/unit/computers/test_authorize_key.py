"""Planting the app's key must never damage the keys already on the server."""

from __future__ import annotations

import os
import shlex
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


def _shell_env(home: Path) -> dict[str, str]:
    env = {
        "HOME": str(home),
        "PATH": os.pathsep.join((str(Path(str(SH)).parent), os.defpath)),
    }
    if os.name == "nt":
        env.update(USERPROFILE=str(home), TEMP=str(home), TMP=str(home), LC_ALL="C")
        if "SystemRoot" in os.environ:
            env["SystemRoot"] = os.environ["SystemRoot"]
    return env


def _run(home: Path) -> None:
    command = authorize_key_command(NEW_KEY)
    if os.name == "nt":
        # A Windows HOME contains a drive letter and backslashes. Let the
        # POSIX shell spell the fixture path for all of its child utilities.
        command = 'HOME=$(pwd -P) && export HOME && ' + command
    subprocess.run(  # noqa: S603 — fixed argv
        [str(SH), "-c", command],
        cwd=home,
        env=_shell_env(home),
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

    lines = _lines(tmp_path)
    if lines != [NEW_KEY]:
        # Report the fixture's line endings and the shell's exact-match status.
        path = tmp_path / ".ssh" / "authorized_keys"
        probe = subprocess.run(  # noqa: S603 — the key is a fixed test fixture
            [str(SH), "-c", f"grep -qxF {shlex.quote(NEW_KEY)} .ssh/authorized_keys"],
            cwd=tmp_path,
            env=_shell_env(tmp_path),
            check=False,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            creationflags=NO_WINDOW_CREATIONFLAGS,
        )
        print(f"grep status {probe.returncode}, stderr {probe.stderr!r}")
        print(f"Fixture bytes {path.read_bytes()!r}")
    assert lines == [NEW_KEY]

"""Devin CLI login: status, sign-in, sign-out.

Dodaios drives the official ``devin`` program and never reads its token. Only
the presence of a login decides: the CLI's own ``credentials.toml``, or
``WINDSURF_API_KEY``, which ``devin acp`` uses before the stored login
(docs.devin.ai, CLI reference). ``devin acp`` opens a session without a login
and fails on the first message, so the chat asks here first.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Final

from dodaios.core.interactive_terminal import (
    InteractiveTerminalLaunch,
    launch_interactive_terminal,
)
from dodaios.core.path_augment import ensure_cli_paths
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

log = logging.getLogger(__name__)

NOT_SIGNED_IN: Final = (
    "Devin is not signed in. Open the model menu, choose Devin and press Connect, then send again."
)
_API_KEY_ENV: Final = "WINDSURF_API_KEY"
_TIMEOUT_S: Final = 20.0


def credentials_path() -> Path:
    """Where ``devin auth login`` keeps its login."""
    if sys.platform == "win32":
        roaming = os.environ.get("APPDATA")
        base = Path(roaming) if roaming else Path.home() / "AppData" / "Roaming"
    else:
        data = os.environ.get("XDG_DATA_HOME")
        base = Path(data) if data else Path.home() / ".local" / "share"
    return base / "devin" / "credentials.toml"


def _stored_login() -> bool:
    try:
        return credentials_path().stat().st_size > 0
    except OSError:
        # Missing or unreadable means the same here: there is no login to use.
        return False


def login_present() -> bool:
    """Whether ``devin acp`` has a login it can use. Starts no process."""
    return bool(os.environ.get(_API_KEY_ENV)) or _stored_login()


@dataclass(frozen=True, slots=True)
class DevinAuthStatus:
    """What the app shows about the Devin login. Never holds a token."""

    installed: bool = False
    connected: bool = False
    mode: str = "unknown"  # "subscription" | "api_key" | "unknown"
    message: str = ""
    version: str | None = None
    user_email: str | None = None
    binary_path: str = ""
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class DevinAuthService:
    """Status, sign-in and sign-out of the installed ``devin`` program."""

    def _binary(self) -> str | None:
        ensure_cli_paths()
        return shutil.which("devin")

    def _run(self, *args: str) -> subprocess.CompletedProcess[str] | None:
        binary = self._binary()
        if binary is None:
            return None
        try:
            return subprocess.run(  # noqa: S603 - resolved program, fixed arguments, no shell
                [binary, *args],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=_TIMEOUT_S,
                check=False,
                creationflags=NO_WINDOW_CREATIONFLAGS,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            log.warning("devin %s did not run: %s", args[0], exc)
            return None

    def status(self) -> DevinAuthStatus:
        binary = self._binary()
        if binary is None:
            return DevinAuthStatus(
                message="Devin is not installed.", error="no devin binary"
            )
        if os.environ.get(_API_KEY_ENV):
            mode, message = "api_key", f"Devin uses the key in {_API_KEY_ENV}."
        elif _stored_login():
            mode, message = "subscription", "Devin is signed in."
        else:
            return DevinAuthStatus(
                installed=True, message="Devin is not signed in.", binary_path=binary
            )
        return DevinAuthStatus(
            installed=True, connected=True, mode=mode, message=message, binary_path=binary
        )

    def version(self) -> str | None:
        """The first line of ``devin --version``; ``None`` when it does not answer."""
        done = self._run("--version")
        if done is None or done.returncode != 0:
            return None
        return next((line.strip() for line in done.stdout.splitlines() if line.strip()), None)

    def start_login(self) -> InteractiveTerminalLaunch:
        """Open ``devin auth login`` in a visible terminal window."""
        binary = self._binary()
        if binary is None:
            raise FileNotFoundError("Devin is not installed.")
        log.info("Starting the Devin sign-in")
        return launch_interactive_terminal([binary, "auth", "login"], title="Devin sign-in")

    def logout_blocking(self) -> tuple[bool, str | None]:
        """Run ``devin auth logout``: ``(ok, why not)``. Deletes nothing itself."""
        done = self._run("auth", "logout")
        if done is None:
            return False, "Devin could not be started."
        if done.returncode != 0 or _stored_login():
            return False, "Devin did not sign out."
        return True, None

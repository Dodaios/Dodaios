"""Google Colab through Google's own ``colab`` command.

Settings -> Subscriptions shows how many Colab units a Google AI plan has left
and which rented machines still run, and can stop one. Google offers no usage
API for apps, so the official CLI is asked and its text is read. Its login
stays in its own keyring entry; no token is ever seen here.

The CLI is asked only while a person looks at the page, never on a timer.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import sys
from typing import Any, Final

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

log = logging.getLogger(__name__)

CLI_NAME: Final = "colab"
#: Each command starts Python and asks Google once or twice.
_TIMEOUT_S: Final = 45.0

_BALANCE = re.compile(r"^Current balance:\s*(-?\d+(?:\.\d+)?)", re.MULTILINE)
_HOURLY = re.compile(r"^Usage rate:\s*(-?\d+(?:\.\d+)?)", re.MULTILINE)
#: ``[trainer] gpu-t4-s-abc | Hardware: T4 | Shape: Standard | Variant: GPU``;
#: the name is ``?`` for a machine another computer or the website started.
_MACHINE = re.compile(
    r"^\[(?P<name>[^\]]*)\] (?P<endpoint>\S+) \| Hardware: (?P<hardware>[^|]+?) \|", re.MULTILINE
)
_ENDPOINT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,199}")
#: What the CLI prints when it wants a login; without a terminal it then stops.
_SIGN_IN_WANTED: Final = "To authorize colab-cli"
#: ``colab whoami`` after a login that worked.
_SIGNED_IN = re.compile(r"^Email:\s+\S+@\S+", re.MULTILINE)


class ColabError(RuntimeError):
    """A sentence the page can show."""


def supported() -> bool:
    """Google supports the CLI on macOS and Linux only."""
    return sys.platform != "win32"


def binary() -> str | None:
    from dodaios.core.path_augment import ensure_cli_paths

    ensure_cli_paths()
    return shutil.which(CLI_NAME)


async def _run(*argv: str) -> tuple[int, str, str]:
    """Exit code, stdout and stderr; without input, so it can never ask."""
    proc = await asyncio.create_subprocess_exec(
        *argv,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=_TIMEOUT_S)
    except TimeoutError:
        log.warning("%s %s gave no answer in %.0f s", CLI_NAME, argv[1], _TIMEOUT_S)
        proc.kill()
        await proc.wait()
        return -1, "", "timeout"
    return proc.returncode or 0, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


def _number(pattern: re.Pattern[str], text: str) -> float | None:
    match = pattern.search(text)
    return float(match.group(1)) if match else None


async def status() -> dict[str, Any]:
    """``state`` is unsupported, not_installed, signed_out, error or ready.

    ``machines`` is None when the list could not be read: that is not the same
    as "nothing runs", because a forgotten machine keeps using units.
    """
    result: dict[str, Any] = {"state": "ready", "balance": None, "hourly": None, "machines": None}
    if not supported():
        return {**result, "state": "unsupported"}
    path = await asyncio.to_thread(binary)
    if path is None:
        return {**result, "state": "not_installed"}
    usage, sessions = await asyncio.gather(_run(path, "usage"), _run(path, "sessions"))
    if _SIGN_IN_WANTED in usage[2]:
        return {**result, "state": "signed_out"}
    balance = _number(_BALANCE, usage[1])
    if usage[0] != 0 or balance is None:
        log.warning("colab usage gave no balance (exit %s)", usage[0])
        return {**result, "state": "error"}
    if sessions[0] == 0:
        result["machines"] = [m.groupdict() for m in _MACHINE.finditer(sessions[1])]
    else:
        log.warning("colab sessions failed (exit %s)", sessions[0])
    return {**result, "balance": balance, "hourly": _number(_HOURLY, usage[1])}


async def stop(endpoint: str) -> None:
    """Shut one rented machine down. Its files and variables are gone."""
    path = await asyncio.to_thread(binary)
    if path is None or not _ENDPOINT.fullmatch(endpoint):
        raise ColabError("That Colab machine is not known.")
    code, _out, err = await _run(path, "stop", "-s", endpoint)
    if code != 0:
        log.warning("colab stop failed (exit %s): %s", code, err.strip()[-200:])
        raise ColabError("Google did not stop the machine. Refresh the list and try again.")


def start_login() -> dict[str, Any]:
    """The CLI's own sign-in, shown in the app as a link and a code field."""
    from dodaios import agent_login_flow

    path = binary()
    if path is None:
        raise ColabError("The Colab command is not installed.")
    return agent_login_flow.start_tool_flow(
        "google-colab", "Google Colab", [path, "whoami"], dict(os.environ), _SIGNED_IN
    )


__all__ = ["CLI_NAME", "ColabError", "binary", "start_login", "status", "stop", "supported"]

"""Show a coding thread's Kimi session in the vendor's desktop app.

Kimi's desktop app leaves out sessions its CLI made until they are imported.
Kimi's local server has a call for that (``sessions:import`` in the protocol
guide it serves at ``/api/v1/kap.md``, CLI 2.10 and later). It adds the app to
the session's views and keeps the record of who made it. A server that already
runs is asked first, because the open app then shows the session at once.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Final

import httpx

from dodaios.agent_chat import runner_cli as _rc
from dodaios.agent_chat.runner_cli.base import CliUnavailable, log
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

_CALL_TIMEOUT_S: Final[float] = 8.0
_START_TIMEOUT_S: Final[float] = 20.0
#: Addresses a server listens on, and where to reach it on this computer. The
#: token goes nowhere else.
_LOOPBACK: Final[dict[str, str]] = {
    "127.0.0.1": "127.0.0.1",
    "localhost": "127.0.0.1",
    "0.0.0.0": "127.0.0.1",  # noqa: S104 - read from Kimi's record, never bound here
    "::1": "[::1]",
    "::": "[::1]",
}


async def list_in_desktop(env: dict[str, str], session_id: str) -> bool:
    """Import the session for the desktop app; False when Kimi cannot do it."""
    try:
        for origin, token in await asyncio.to_thread(lambda: list(_running_servers(env))):
            if await _import(origin, token, session_id):
                return True
        return await _import_once(env, session_id)
    except (OSError, ValueError, TimeoutError, CliUnavailable) as exc:
        log.info("agent chat: kimi session is not listed in its desktop app (%s)", exc)
        return False


def _running_servers(env: dict[str, str]) -> Iterator[tuple[str, str]]:
    """Kimi servers on this computer, the desktop app's first, then the newest."""
    home = Path(env.get("KIMI_CODE_HOME") or Path.home() / ".kimi-code")
    rows: list[dict[str, Any]] = []
    for record in (home / "server" / "instances").glob("*.json"):
        try:
            row = json.loads(record.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            log.debug("agent chat: kimi server record unreadable (%s)", exc)
            continue
        if isinstance(row, dict) and row.get("port") and row.get("host") in _LOOPBACK:
            rows.append(row)
    if not rows:
        return
    token = (home / "server.token").read_text(encoding="utf-8").strip()
    rows.sort(
        key=lambda r: (r.get("product") == "kimi-code-desktop", float(r.get("started_at") or 0)),
        reverse=True,
    )
    for row in rows:
        yield f"http://{_LOOPBACK[row['host']]}:{int(row['port'])}", token


async def _import(origin: str, token: str, session_id: str) -> bool:
    try:
        # No proxy settings: this request never leaves the computer.
        async with httpx.AsyncClient(timeout=_CALL_TIMEOUT_S, trust_env=False) as client:
            reply = await client.post(
                f"{origin}/api/v1/sessions:import",
                headers={"Authorization": f"Bearer {token}"},
                json={"ids": [session_id], "target": "desktop"},
            )
            reply.raise_for_status()
            data = reply.json().get("data") or {}
    except httpx.HTTPError as exc:
        # An older Kimi without the call, or a record of a server that is gone.
        log.debug("agent chat: kimi import refused by %s (%s)", origin, type(exc).__name__)
        return False
    return bool(data.get("succeeded"))


async def _import_once(env: dict[str, str], session_id: str) -> bool:
    """The same through a server started for this one call."""
    proc = await asyncio.create_subprocess_exec(
        *_rc.kimi_argv_prefix(),
        "web",
        "--port",
        "0",
        "--json",
        env=env,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    assert proc.stdout is not None
    try:
        line = await asyncio.wait_for(proc.stdout.readline(), timeout=_START_TIMEOUT_S)
        ready = json.loads(line.decode("utf-8", errors="replace") or "null")
        if not isinstance(ready, dict) or not ready.get("origin"):
            raise ValueError("Kimi's local server did not start")
        return await _import(str(ready["origin"]), str(ready.get("token") or ""), session_id)
    finally:
        if proc.returncode is None:
            proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), timeout=5.0)
            except TimeoutError:
                log.debug("agent chat: kimi server did not stop on its own; killing")
                _rc._kill(proc)
                await proc.wait()

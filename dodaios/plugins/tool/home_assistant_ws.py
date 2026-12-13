"""Short-lived Home Assistant WebSocket session for the ``home_assistant`` tool.

Registries, traces, repairs, the system log, dashboards and backups exist only on
Home Assistant's WebSocket API. The tool needs request/response, not a live feed,
so each action opens one connection, authenticates, sends its commands and closes
it again (docs/features/nelson-home-assistant-connector/adr/0001). Nothing runs at
import or boot, and no connection outlives the action that opened it.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from typing import Any

#: Seconds for the handshake plus every command of one action.
TIMEOUT_S = 15.0
#: Registries of a large home are several megabytes; the default 1 MiB is too small.
MAX_MESSAGE_BYTES = 64 * 1024 * 1024


class HomeAssistantCommandError(Exception):
    """A command Home Assistant answered with ``success: false`` (or refused auth)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message or code)
        self.code = code
        self.message = message


def websocket_url(base: str) -> str:
    """``http://host:8123`` → ``ws://host:8123/api/websocket`` (https → wss)."""
    base = base.rstrip("/")
    if base.startswith("https://"):
        return "wss://" + base[len("https://") :] + "/api/websocket"
    if base.startswith("http://"):
        return "ws://" + base[len("http://") :] + "/api/websocket"
    return base + "/api/websocket"


def _default_connect(url: str) -> Any:
    from websockets.asyncio.client import connect

    return connect(url, max_size=MAX_MESSAGE_BYTES, open_timeout=TIMEOUT_S)


class HomeAssistantWebSocket:
    """Run Home Assistant WebSocket commands over one authenticated connection.

    ``connect`` takes the URL and returns an async context manager whose value has
    ``send(str)`` and ``recv() -> str``; tests pass a fake, production uses the
    ``websockets`` client that is already a core dependency.
    """

    def __init__(self, connect: Callable[[str], Any] | None = None) -> None:
        self._connect = connect or _default_connect

    async def run(
        self,
        base: str,
        token: str,
        commands: list[dict[str, Any]],
        *,
        tolerate: bool = False,
    ) -> list[Any]:
        """Send ``commands`` in order and return their results in the same order.

        With ``tolerate`` a failed command yields its ``HomeAssistantCommandError``
        in its slot instead of aborting the rest; an overview that cannot read
        repairs still reports everything else. Authentication failures always raise.
        """
        return await asyncio.wait_for(self._run(base, token, commands, tolerate), TIMEOUT_S)

    async def _run(
        self, base: str, token: str, commands: list[dict[str, Any]], tolerate: bool
    ) -> list[Any]:
        async with self._connect(websocket_url(base)) as conn:
            await _authenticate(conn, token)
            results: list[Any] = []
            for index, command in enumerate(commands, start=1):
                await conn.send(json.dumps({"id": index, **command}))
                try:
                    results.append(await _await_result(conn, index))
                except (
                    HomeAssistantCommandError
                ) as exc:  # quiet on purpose: tolerate mode hands the error back in its slot
                    if not tolerate:
                        raise
                    results.append(exc)
            return results


async def _authenticate(conn: Any, token: str) -> None:
    first = json.loads(await conn.recv())
    if first.get("type") != "auth_required":
        raise HomeAssistantCommandError("protocol", "unexpected WebSocket greeting")
    await conn.send(json.dumps({"type": "auth", "access_token": token}))
    reply = json.loads(await conn.recv())
    if reply.get("type") != "auth_ok":
        raise HomeAssistantCommandError("auth_invalid", "access token rejected")


async def _await_result(conn: Any, msg_id: int) -> Any:
    """Read until the ``result`` for ``msg_id``; other frames are skipped."""
    while True:
        frame = json.loads(await conn.recv())
        if frame.get("id") != msg_id or frame.get("type") != "result":
            continue
        if frame.get("success"):
            return frame.get("result")
        error = frame.get("error") or {}
        raise HomeAssistantCommandError(
            str(error.get("code") or "unknown_error"), str(error.get("message") or "")
        )

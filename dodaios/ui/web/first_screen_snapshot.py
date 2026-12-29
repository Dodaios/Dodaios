"""The first-screen snapshot (ADR-0049, item 8).

A window used to send about fifty reads in its first second, most of them for
the first screen: the brain, the onboarding state, the project tree, the
agent catalogs and session lists. ``GET /api/ui/first-screen?read=<read>``
answers the ones it names in one round trip, and the window serves those reads
from it instead of sending them (``lib/bootSnapshot.ts``). The shell's own
``GET /api/ui/bootstrap`` (theme, languages) is a separate request sent at the
same time, so first paint never waits for the slowest part.

Every part IS the endpoint's own answer: it is produced by dispatching the
read to this app in-process, with the asking request's headers and client
address, so a part can never drift from what the separate request returns
and no endpoint changes. Parts are read side by side, and every handler keeps
its own way of doing its work off the serving loop.

A part not done after :data:`PART_TIMEOUT_S` is not cancelled and not sent
twice: the answer names it under ``pending``, it keeps running, and the window
collects it from ``GET /api/ui/first-screen/part?read=<read>`` instead of
starting the same read again. Only the same caller (client address and
credentials) can collect it, and only for :data:`JOIN_TTL_S` after it finished.
A part that fails or answers anything but a JSON 200 is left out; the window
then sends that read itself.

Only reads on :data:`SNAPSHOT_READS` are answered, so neither route can be
used to call arbitrary routes.
"""

from __future__ import annotations

import asyncio
import functools
import hashlib
import json
from typing import Any

from fastapi import Request
from loguru import logger

#: The reads a first screen sends, exactly as the window spells them (path and
#: query). The window asks for the subset it needs; anything else is ignored.
SNAPSHOT_READS: frozenset[str] = frozenset(
    {
        "/api/health",
        "/api/brain/status",
        "/api/voice/status",
        "/api/settings/appearance",
        "/api/settings/assistant-name",
        "/api/settings/voice-mode",
        "/api/settings/voice-mode?surface=desktop",
        "/api/onboarding/state",
        "/api/jarvis-agent/status",
        "/api/agentic-ide/projects",
        "/api/agentic-ide/workspaces",
        "/api/agent-chat/lead",
        "/api/agent-chat/attention",
        "/api/agent-chat/catalog?surface=jarvis",
        "/api/agent-chat/catalog?surface=agent",
        "/api/agent-chat/sessions?limit=500&surface=jarvis",
        "/api/agent-chat/sessions?limit=500&surface=agent",
        "/api/agent-chat/thread-groups",
        "/api/team-threads",
    }
)

#: How long one part may take before it is left out of the snapshot.
PART_TIMEOUT_S = 1.5

#: Request headers never forwarded to a part: they describe the outer request.
_DROPPED_HEADERS = frozenset(
    {
        "host",
        "content-length",
        "content-type",
        "accept-encoding",
        "connection",
        "transfer-encoding",
        "if-none-match",
        "if-modified-since",
    }
)


def wanted_reads(raw: list[str]) -> list[str]:
    """The asked-for reads this endpoint answers, in a stable order, without repeats."""
    return sorted({read for read in raw if read in SNAPSHOT_READS})


async def _read_part(request: Request, read: str) -> Any:
    """One read dispatched to this app in-process; raises on anything but a JSON 200."""
    import httpx

    path, _, query = read.partition("?")
    headers = {
        key: value for key, value in request.headers.items() if key.lower() not in _DROPPED_HEADERS
    }
    client = request.client
    transport = httpx.ASGITransport(
        app=request.app,
        client=(client.host, client.port) if client is not None else ("127.0.0.1", 0),
    )
    async with httpx.AsyncClient(transport=transport, base_url=str(request.base_url)) as http:
        url = path + (f"?{query}" if query else "")
        response = await http.get(url, headers=headers)
    if response.status_code != 200:
        raise ValueError(f"answered {response.status_code}")
    if "application/json" not in response.headers.get("content-type", "").lower():
        raise ValueError("answered something other than JSON")
    return json.loads(response.content)


#: How long a finished part that was still running at the deadline can be collected.
JOIN_TTL_S = 30.0

_Key = tuple[str, str]
#: Parts still running at the deadline (or finished less than JOIN_TTL_S ago),
#: by read and caller; value: the task and when it may be forgotten (inf = running).
_LATE: dict[_Key, tuple[asyncio.Task[Any], float]] = {}


def _caller(request: Request) -> str:
    """Who asked: the address and credentials a part was read with, hashed."""
    client = request.client
    who = "|".join(
        (
            client.host if client is not None else "",
            request.headers.get("cookie", ""),
            request.headers.get("authorization", ""),
        )
    )
    return hashlib.blake2b(who.encode("utf-8"), digest_size=16).hexdigest()


def _forget_expired(now: float) -> None:
    for key in [key for key, (_, until) in _LATE.items() if until <= now]:
        _LATE.pop(key, None)


def _expire_after_ttl(task: asyncio.Task[Any], *, key: _Key) -> None:
    """A late part finished: it can be collected for JOIN_TTL_S more."""
    entry = _LATE.get(key)
    if entry is not None and entry[0] is task:
        _LATE[key] = (task, asyncio.get_running_loop().time() + JOIN_TTL_S)


def _settle(task: asyncio.Task[Any], *, read: str) -> None:
    """Retrieve a finished part's outcome so nothing goes unobserved."""
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        logger.debug("first-screen snapshot: {} left out: {}", read, exc)


async def build_snapshot(
    request: Request, reads: list[str], *, timeout_s: float = PART_TIMEOUT_S
) -> dict[str, Any]:
    """``{"snapshot": {read: answer}, "pending": [read]}`` for the asked-for reads."""
    loop = asyncio.get_running_loop()
    _forget_expired(loop.time())
    who = _caller(request)
    tasks: dict[str, asyncio.Task[Any]] = {}
    for read in wanted_reads(reads):
        task = loop.create_task(_read_part(request, read), name=f"first-screen {read}")
        task.add_done_callback(functools.partial(_settle, read=read))
        tasks[read] = task
    if tasks:
        await asyncio.wait(tasks.values(), timeout=timeout_s)
    parts: dict[str, Any] = {}
    pending: list[str] = []
    for read, task in tasks.items():
        if not task.done():
            # Still running: kept, so the window collects it instead of reading twice.
            key = (read, who)
            _LATE[key] = (task, float("inf"))
            task.add_done_callback(functools.partial(_expire_after_ttl, key=key))
            pending.append(read)
            logger.debug("first-screen snapshot: {} took over {}s, still running", read, timeout_s)
        elif not task.cancelled() and task.exception() is None:
            parts[read] = task.result()
    return {"snapshot": parts, "pending": pending}


async def join_part(request: Request, read: str) -> tuple[bool, Any]:
    """A late part's answer for its own caller: ``(True, answer)``, else ``(False, None)``.

    False means there is nothing to collect (unknown, expired, another caller,
    or the read failed); the window then sends the read itself.
    """
    loop = asyncio.get_running_loop()
    _forget_expired(loop.time())
    entry = _LATE.get((read, _caller(request)))
    if entry is None:
        return False, None
    task = entry[0]
    try:
        # Shielded: a window that gives up must not cancel the read for others.
        return True, await asyncio.shield(task)
    except Exception as exc:  # broad-except: the window sends the read itself  # noqa: BLE001
        logger.debug("first-screen snapshot: late {} left out: {}", read, exc)
        return False, None

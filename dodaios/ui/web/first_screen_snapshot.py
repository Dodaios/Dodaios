"""The first-screen snapshot inside ``GET /api/ui/bootstrap`` (ADR-0049, item 8).

A window used to send about fifty reads in its first second, most of them for
the first screen: the brain, the onboarding state, the project tree, the
agent catalogs and session lists. ``GET /api/ui/bootstrap?snapshot=<read>``
answers the ones it names in the same round trip. The window serves those
reads from the snapshot instead of sending them (``lib/bootSnapshot.ts``).

Every part IS the endpoint's own answer: it is produced by dispatching the
read to this app in-process, with the asking request's headers and client
address, so a part can never drift from what the separate request returns
and no endpoint changes. Parts are read side by side, each under its own
timeout, and every handler keeps its own way of doing its work off the
serving loop. A part that fails, times out or answers anything but a 200
with JSON is left out; the window then sends that read itself.

Only reads on :data:`SNAPSHOT_READS` are answered, so the snapshot cannot be
used to call arbitrary routes.
"""

from __future__ import annotations

import asyncio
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


async def build_snapshot(
    request: Request, reads: list[str], *, timeout_s: float = PART_TIMEOUT_S
) -> dict[str, Any]:
    """Every asked-for read that answered in time, keyed as the window spells it."""

    async def one(read: str) -> tuple[str, Any] | None:
        try:
            return read, await asyncio.wait_for(_read_part(request, read), timeout=timeout_s)
        except TimeoutError:
            logger.debug("first-screen snapshot: {} took over {}s, left out", read, timeout_s)
        except Exception as exc:  # broad-except: the window sends a missing read itself  # noqa: BLE001
            logger.debug("first-screen snapshot: {} left out: {}", read, exc)
        return None

    answered = await asyncio.gather(*(one(read) for read in wanted_reads(reads)))
    return dict(part for part in answered if part is not None)

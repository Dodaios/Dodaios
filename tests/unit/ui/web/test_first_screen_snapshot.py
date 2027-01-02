"""The first-screen snapshot, ``GET /api/ui/first-screen`` (ADR-0049, item 8).

The window answers the reads the snapshot holds from the snapshot and sends
the rest itself, so these promises matter: a part is exactly what the
separate endpoint answers; a part that fails or is not on the list is left
out; a slow part is neither cancelled nor started twice (the window collects
it); and the shell's own bootstrap does not wait for any of it.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import PlainTextResponse
from fastapi.testclient import TestClient

from dodaios.core.bus import EventBus
from dodaios.core.config import BrainProviderConfig, JarvisConfig
from dodaios.ui.web import first_screen_snapshot
from dodaios.ui.web.first_screen_snapshot import build_snapshot, join_part, wanted_reads
from dodaios.ui.web.server import WebServer

_SLOW_CALLS: list[str] = []


def _app(slow_s: float = 0.6) -> FastAPI:
    app = FastAPI()

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        return {"ok": True}

    @app.get("/api/brain/status")
    async def broken() -> dict[str, Any]:
        raise RuntimeError("brain not built")

    @app.get("/api/voice/status")
    async def slow() -> dict[str, Any]:
        _SLOW_CALLS.append("voice")
        await asyncio.sleep(slow_s)
        return {"ready": True}

    @app.get("/api/settings/appearance")
    async def not_json() -> PlainTextResponse:
        return PlainTextResponse("dark")

    @app.get("/api/agent-chat/catalog")
    async def catalog(request: Request) -> dict[str, Any]:
        return {
            "surface": request.query_params.get("surface"),
            "cookie": request.cookies.get("jarvis_session"),
            "client": request.client.host if request.client else None,
        }

    @app.get("/snapshot")
    async def snapshot(request: Request) -> dict[str, Any]:
        return await build_snapshot(request, request.query_params.getlist("read"), timeout_s=0.2)

    @app.get("/part")
    async def part(request: Request) -> dict[str, Any]:
        found, answer = await join_part(request, request.query_params["read"])
        return {"found": found, "answer": answer}

    return app


async def _client(app: FastAPI, cookie: str = "abc") -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 5000))
    return httpx.AsyncClient(
        transport=transport, base_url="http://test", cookies={"jarvis_session": cookie}
    )


async def test_answers_good_parts_and_leaves_out_failed_and_foreign_ones() -> None:
    reads = [
        "/api/health",
        "/api/brain/status",
        "/api/settings/appearance",
        "/api/agent-chat/catalog?surface=jarvis",
        "/api/team-threads?all=1",  # not spelled as the list spells it
        "/api/config",  # not on the list at all
    ]
    async with await _client(_app()) as client:
        body = (await client.get("/snapshot", params={"read": reads})).json()
        direct = (await client.get("/api/agent-chat/catalog?surface=jarvis")).json()

    assert body["pending"] == []
    parts = body["snapshot"]
    assert set(parts) == {"/api/health", "/api/agent-chat/catalog?surface=jarvis"}
    assert parts["/api/health"] == {"ok": True}
    # The asking request's cookies and address travel with the part.
    assert parts["/api/agent-chat/catalog?surface=jarvis"] == direct
    assert direct["cookie"] == "abc"


async def test_a_slow_part_keeps_running_and_is_collected_not_read_twice() -> None:
    _SLOW_CALLS.clear()
    app = _app(slow_s=0.6)
    async with await _client(app) as client, await _client(app, cookie="someone-else") as other:
        started = time.monotonic()
        body = (await client.get("/snapshot", params={"read": ["/api/voice/status"]})).json()
        assert time.monotonic() - started < 0.5  # the snapshot did not wait for it
        assert body == {"snapshot": {}, "pending": ["/api/voice/status"]}

        # Another caller cannot collect it.
        assert (await other.get("/part", params={"read": "/api/voice/status"})).json()[
            "found"
        ] is False
        joined = (await client.get("/part", params={"read": "/api/voice/status"})).json()
        again = (await client.get("/part", params={"read": "/api/voice/status"})).json()

    assert joined == {"found": True, "answer": {"ready": True}}
    assert again == joined
    assert _SLOW_CALLS == ["voice"]  # one read, never cancelled, never repeated


def test_only_listed_reads_are_answered_once_each() -> None:
    assert wanted_reads(["/api/health", "/api/health", "/api/admin/password", "/api/config"]) == [
        "/api/health"
    ]
    assert "/api/ui/bootstrap" not in first_screen_snapshot.SNAPSHOT_READS


def test_snapshot_parts_equal_the_separate_endpoints_and_bootstrap_is_unchanged() -> None:
    cfg = JarvisConfig()
    cfg.brain.primary = "gemini"
    cfg.brain.providers["gemini"] = BrainProviderConfig(model="gemini-3.1-flash")
    srv = WebServer(cfg, bus=EventBus())
    reads = ["/api/health", "/api/brain/status", "/api/voice/status", "/api/onboarding/state"]

    with TestClient(srv.app) as client:
        bootstrap = client.get("/api/ui/bootstrap").json()
        body = client.get("/api/ui/first-screen", params={"read": reads}).json()
        separate = {read: client.get(read).json() for read in reads}
        collected = {
            read: client.get("/api/ui/first-screen/part", params={"read": read})
            for read in body["pending"]
        }
        missing = client.get("/api/ui/first-screen/part", params={"read": "/api/config"})

    assert "snapshot" not in bootstrap and "appearance" in bootstrap
    assert set(body["snapshot"]) | set(body["pending"]) == set(reads)
    for read in reads:
        answer = body["snapshot"].get(read)
        if read in collected:
            assert collected[read].status_code == 200
            answer = collected[read].json()
        assert answer == separate[read], read
    assert missing.status_code == 404

"""The first-screen snapshot in ``GET /api/ui/bootstrap`` (ADR-0049, item 8).

The window answers the reads the snapshot holds from the snapshot and sends
the rest itself, so two promises matter: a part is exactly what the separate
endpoint answers, and a part that cannot be answered (fails, is slow, is not
JSON, is not on the list) is left out instead of standing in for the answer.
"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import PlainTextResponse
from fastapi.testclient import TestClient

from dodaios.core.bus import EventBus
from dodaios.core.config import BrainProviderConfig, JarvisConfig
from dodaios.ui.web import first_screen_snapshot
from dodaios.ui.web.first_screen_snapshot import build_snapshot, wanted_reads
from dodaios.ui.web.server import WebServer


def _app() -> FastAPI:
    app = FastAPI()

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        return {"ok": True}

    @app.get("/api/brain/status")
    async def broken() -> dict[str, Any]:
        raise RuntimeError("brain not built")

    @app.get("/api/voice/status")
    async def slow() -> dict[str, Any]:
        await asyncio.sleep(2)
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

    @app.get("/api/team-threads")
    async def secret_route() -> dict[str, Any]:  # on the list, but asked for with a typo below
        return {"threads": []}

    @app.get("/snapshot")
    async def snapshot(request: Request) -> dict[str, Any]:
        reads = request.query_params.getlist("read")
        return await build_snapshot(request, reads, timeout_s=0.5)

    return app


def test_answers_good_parts_and_leaves_out_failed_slow_and_foreign_ones() -> None:
    reads = [
        "/api/health",
        "/api/brain/status",
        "/api/voice/status",
        "/api/settings/appearance",
        "/api/agent-chat/catalog?surface=jarvis",
        "/api/team-threads?all=1",  # not spelled as the list spells it
        "/api/config",  # not on the list at all
    ]
    with TestClient(_app(), raise_server_exceptions=False) as client:
        client.cookies.set("jarvis_session", "abc")
        parts = client.get("/snapshot", params={"read": reads}).json()
        direct = client.get("/api/agent-chat/catalog?surface=jarvis").json()

    assert set(parts) == {"/api/health", "/api/agent-chat/catalog?surface=jarvis"}
    assert parts["/api/health"] == {"ok": True}
    # The asking request's cookies and address travel with the part, so it is
    # answered under the same identity as the separate read would be.
    assert parts["/api/agent-chat/catalog?surface=jarvis"] == direct
    assert direct["cookie"] == "abc"


def test_only_listed_reads_are_answered_once_each() -> None:
    assert wanted_reads(["/api/health", "/api/health", "/api/admin/password", "/api/config"]) == [
        "/api/health"
    ]
    assert "/api/ui/bootstrap" not in first_screen_snapshot.SNAPSHOT_READS


def test_snapshot_parts_equal_the_separate_endpoints() -> None:
    cfg = JarvisConfig()
    cfg.brain.primary = "gemini"
    cfg.brain.providers["gemini"] = BrainProviderConfig(model="gemini-3.1-flash")
    srv = WebServer(cfg, bus=EventBus())
    reads = ["/api/health", "/api/brain/status", "/api/voice/status", "/api/onboarding/state"]

    with TestClient(srv.app) as client:
        plain = client.get("/api/ui/bootstrap").json()
        body = client.get("/api/ui/bootstrap", params={"snapshot": reads}).json()
        separate = {read: client.get(read).json() for read in reads}

    # Without the parameter the payload is what it always was.
    assert "snapshot" not in plain
    assert set(plain) <= set(body)
    for read in reads:
        assert body["snapshot"][read] == separate[read], read

from __future__ import annotations

import asyncio
import threading

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.live import antigravity_handoff
from dodaios.ui.web import antigravity_voice, voice_call_routes
from dodaios.ui.web.surface_security import SurfaceSecurity

_HOST = "127.0.0.1:49111"
_ORIGIN = "http://" + _HOST
_FIXTURE = "local-voice-test"
pytestmark = pytest.mark.no_auto_web_auth


def client():
    app = FastAPI()
    app.include_router(voice_call_routes.router)
    secured = SurfaceSecurity(app, control_key_validator=lambda value: value == _FIXTURE)
    return TestClient(secured, base_url=_ORIGIN, client=("127.0.0.1", 41011))


def socket(c):
    headers = {"Origin": _ORIGIN, "Authorization": "Bearer " + _FIXTURE}
    ticket = c.post("/api/ui/ws-ticket", headers=headers).json()["ticket"]
    return c.websocket_connect(
        f"ws://{_HOST}/api/voice/antigravity/call?ticket={ticket}",
        headers={"Origin": _ORIGIN},
    )


def test_missing_cli_leaves_the_native_voice_provider_alone(monkeypatch):
    monkeypatch.setattr(antigravity_voice, "_client_path", lambda: None)
    with client() as c, socket(c) as ws:
        ws.send_text("start")
        assert ws.receive_text() == "missing_cli"
        assert ws.receive()["type"] == "websocket.close"


def test_concurrent_handoff_is_rejected_and_stop_releases_the_client(monkeypatch):
    closed = threading.Event()

    async def hold(_manager, _exe, report):
        try:
            await report("active")
            await asyncio.Event().wait()
        finally:
            closed.set()

    monkeypatch.setattr(antigravity_voice, "_client_path", lambda: "fixture")
    monkeypatch.setattr(antigravity_handoff, "run_voice_client", hold)
    with client() as c, socket(c) as first:
        first.send_text("start")
        assert first.receive_text() == "checking"
        assert first.receive_text() == "active"
        with socket(c) as other:
            other.send_text("start")
            assert other.receive_text() == "busy"
            assert other.receive()["type"] == "websocket.close"
        first.send_text("stop")
        assert first.receive()["type"] == "websocket.close"
        assert closed.is_set()

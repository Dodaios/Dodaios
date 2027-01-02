"""Ending the packaged app takes a click in its window, never the control key."""

from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest

from dodaios.core import control_key
from dodaios.core.bus import EventBus
from dodaios.core.config import JarvisConfig
from dodaios.ui.web.server import WebServer
from tests.unit.ui.web import test_update_routes_frozen as frozen

KEY = "canary-control-key"
BASE = "http://127.0.0.1:47821"


@pytest.mark.parametrize("path", ["/api/settings/restart-app", "/api/update/apply"])
async def test_control_key_cannot_end_a_packaged_app(
    monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    monkeypatch.setattr(control_key, "verify_control_key", lambda token: token == KEY)
    frozen._patch_frozen(monkeypatch)
    frozen._patch_latest(monkeypatch, frozen._release("1.6.0"))
    frozen._capture_install(monkeypatch)
    ended: list[str] = []
    app = WebServer(JarvisConfig(), bus=EventBus()).app
    app.state.desktop_app = SimpleNamespace(
        request_restart=lambda: ended.append("restart") or True,
        request_quit=lambda: ended.append("quit") or True,
    )
    app.state.kontrollierer = SimpleNamespace(running_mission_ids=lambda: ["mission-1"])
    transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 50001))

    async with httpx.AsyncClient(transport=transport, base_url=BASE) as client:
        response = await client.post(
            f"{path}?force=true", headers={"Authorization": f"Bearer {KEY}"}
        )

    assert response.status_code == 403
    assert ended == []


@pytest.mark.parametrize("sent", [("", f"Bearer {KEY}"), ("",)], ids=["twice", "empty"])
async def test_an_authorization_header_counts_however_it_is_sent(sent: tuple[str, ...]) -> None:
    app = WebServer(JarvisConfig(), bus=EventBus()).app
    ended: list[str] = []
    app.state.desktop_app = SimpleNamespace(request_restart=lambda: ended.append("restart") or True)
    transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 50001))
    headers = [("Origin", BASE), *(("Authorization", value) for value in sent)]
    async with httpx.AsyncClient(transport=transport, base_url=BASE) as client:
        response = await client.post("/api/settings/restart-app?force=true", headers=headers)
    assert response.status_code in (401, 403)
    assert ended == []

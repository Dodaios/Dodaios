"""Unit tests for /api/ide-browser/shell, /shell/install, and /surface endpoints."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from dodaios.ui.web.ide_browser_routes import router


def _build_app(desktop_app: object | None) -> FastAPI:
    app = FastAPI()
    app.state.desktop_app = desktop_app
    app.include_router(router)
    return app


@pytest.mark.asyncio
async def test_shell_status_reports_headless_when_no_desktop_app(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dodaios.ui import electron_runtime

    monkeypatch.setattr(
        electron_runtime,
        "install_snapshot",
        lambda _d=None: {"installed": False, "installing": False, "selected_shell": "pywebview"},
    )
    app = _build_app(None)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.get("/api/ide-browser/shell")
    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is True
    assert body["active_shell"] == "headless"
    assert body["native_webcontents"] is False
    assert body["surfaces"] == []


@pytest.mark.asyncio
async def test_shell_status_and_surface_route_with_active_electron_host(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dodaios.ui import electron_runtime

    monkeypatch.setattr(
        electron_runtime,
        "install_snapshot",
        lambda _d=None: {"installed": True, "installing": False, "selected_shell": "electron"},
    )

    class FakeElectron:
        is_running = True
        cdp_url = "http://127.0.0.1:49999"

        def list_browser_surfaces(self) -> list[dict]:
            return [{"surfaceId": "ide-browser", "url": "https://example.com"}]

        def ensure_browser_surface(
            self, surface_id: str, *, partition: str = "", url: str = ""
        ) -> dict:
            return {"ok": True, "surfaceId": surface_id, "partition": partition, "url": url}

    desktop = SimpleNamespace(_electron_host=FakeElectron(), _window=None)
    app = _build_app(desktop)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        status = await client.get("/api/ide-browser/shell")
        surface = await client.post(
            "/api/ide-browser/surface",
            json={"surface_id": "ide-browser", "url": "https://example.com"},
        )
    assert status.status_code == 200
    assert status.json()["active_shell"] == "electron"
    assert status.json()["native_webcontents"] is True
    assert status.json()["cdp_url"] == "http://127.0.0.1:49999"
    assert surface.status_code == 200
    assert surface.json()["ok"] is True
    assert surface.json()["surfaceId"] == "ide-browser"


@pytest.mark.asyncio
async def test_shell_install_endpoint_starts_managed_install(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dodaios.ui import electron_runtime

    called: list[bool] = []

    def fake_start(_d=None) -> dict:
        called.append(True)
        return {"installed": False, "installing": True}

    monkeypatch.setattr(electron_runtime, "start_electron_install", fake_start)
    app = _build_app(None)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.post("/api/ide-browser/shell/install")
    assert res.status_code == 200
    assert called == [True]
    assert res.json()["runtime"]["installing"] is True

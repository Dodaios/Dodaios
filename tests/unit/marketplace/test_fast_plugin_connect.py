"""Fast plugin connect: lightweight loopback callback server + DCR pre-warm."""

from __future__ import annotations

import asyncio
import time

import httpx
import pytest
from fastapi import FastAPI

from dodaios.marketplace.auth import oauth_dcr
from dodaios.marketplace.auth.base import AuthSession
from dodaios.marketplace.auth.oauth_dcr import (
    DcrConfig,
    HostedMcpDcrHandler,
    clear_discovery_cache,
)
from dodaios.marketplace.dcr_prewarm import clear_prepared_dcr_flows
from dodaios.marketplace.oauth_callback_server import OAuthCallbackServer
from dodaios.ui.web import marketplace_routes
from dodaios.ui.web.marketplace_routes import router


@pytest.fixture(autouse=True)
async def _reset_caches():
    clear_discovery_cache()
    await clear_prepared_dcr_flows()
    yield
    clear_discovery_cache()
    await clear_prepared_dcr_flows()


@pytest.mark.asyncio
async def test_oauth_callback_server_starts_fast_and_handles_requests() -> None:
    t0 = time.perf_counter()
    srv = OAuthCallbackServer(expected_state="expected-state")
    await srv.start()
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    try:
        # Pure asyncio.start_server binds in sub-millisecond time (vs ~900 ms with uvicorn).
        assert elapsed_ms < 500.0
        async with httpx.AsyncClient() as client:
            # Browser favicon request must 404 without resolving the callback future.
            fav = await client.get(f"http://127.0.0.1:{srv.port}/favicon.ico")
            assert fav.status_code == 404

            # Wrong state is rejected with 400 and keeps the server waiting.
            bad_state = await client.get(
                srv.redirect_uri, params={"code": "c1", "state": "wrong-state"}
            )
            assert bad_state.status_code == 400

            # Valid callback resolves the future and renders the connected page.
            ok = await client.get(
                srv.redirect_uri, params={"code": "auth-code-123", "state": "expected-state"}
            )
            assert ok.status_code == 200
            assert "Connected." in ok.text

        result = await asyncio.wait_for(srv.await_callback(), timeout=1.0)
        assert result.code == "auth-code-123"
        assert result.state == "expected-state"
    finally:
        await srv.stop()


@pytest.mark.asyncio
async def test_oauth_callback_server_propagates_provider_error() -> None:
    srv = OAuthCallbackServer(expected_state="st-err")
    await srv.start()
    try:
        async with httpx.AsyncClient() as client:
            resp = await client.get(
                srv.redirect_uri,
                params={"state": "st-err", "error": "access_denied"},
            )
            assert resp.status_code == 400
        with pytest.raises(RuntimeError, match="access_denied"):
            await asyncio.wait_for(srv.await_callback(), timeout=1.0)
    finally:
        await srv.stop()


@pytest.mark.asyncio
async def test_connect_prepare_reuses_prepared_dcr_session_on_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    start_calls = 0

    class _FakeDcrHandler:
        plugin_id = "notion"

        async def start(self, spec: object) -> AuthSession:
            nonlocal start_calls
            start_calls += 1
            return AuthSession(
                flow_id=f"flow-{start_calls}",
                plugin_id="notion",
                kind="browser_redirect",
                open_url="https://mcp.notion.com/authorize?state=abc",
                redirect_uri="http://127.0.0.1:41234/callback",
            )

        async def await_completion(self, session: AuthSession):
            await asyncio.sleep(30)

        async def cancel(self, session: AuthSession) -> None:
            return None

    monkeypatch.setattr(
        marketplace_routes,
        "_build_dcr_handler",
        lambda _pid, _auth: _FakeDcrHandler(),
    )

    app = FastAPI()
    app.include_router(router)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        prep = await client.post("/api/marketplace/plugins/notion/connect/prepare")
        assert prep.status_code == 200
        assert prep.json() == {"ok": True, "prepared": True}

        # Let the background prepare task finish.
        await asyncio.sleep(0.05)
        assert start_calls == 1

        # /connect/start consumes the prepared session without calling start() again.
        started = await client.post("/api/marketplace/plugins/notion/connect/start")
        assert started.status_code == 200
        payload = started.json()
        assert payload["flow_id"] == "flow-1"
        assert payload["open_url"] == "https://mcp.notion.com/authorize?state=abc"
        assert start_calls == 1

        # Clean up the flow from the registry.
        await client.delete("/api/marketplace/plugins/notion/connect/flow-1")


@pytest.mark.asyncio
async def test_dcr_discovery_cache_avoids_repeat_lookups() -> None:
    # Seed the cache directly to verify _discover serves cached metadata for real transports.
    discovery_url = "https://mcp.example.test/.well-known/oauth-protected-resource"
    oauth_dcr._DISCOVERY_CACHE[discovery_url] = oauth_dcr._CachedDiscovery(  # noqa: SLF001
        meta={
            "authorization_endpoint": "https://auth.example.test/authorize",
            "token_endpoint": "https://auth.example.test/token",
            "registration_endpoint": "https://auth.example.test/register",
        },
        resource="https://mcp.example.test",
        resource_scopes=("read",),
        expires_at=time.monotonic() + 3600.0,
    )
    handler = HostedMcpDcrHandler(DcrConfig(plugin_id="demo", discovery_url=discovery_url))
    async with httpx.AsyncClient() as client:
        meta = await handler._discover(client)  # noqa: SLF001
    assert meta["authorization_endpoint"] == "https://auth.example.test/authorize"
    assert handler._discovered_resource == "https://mcp.example.test"  # noqa: SLF001
    assert handler._resource_scopes == ["read"]  # noqa: SLF001

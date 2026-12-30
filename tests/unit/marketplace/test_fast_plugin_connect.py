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


@pytest.mark.asyncio
async def test_a_strangers_state_is_refused_in_any_alphabet_and_at_any_time() -> None:
    srv = OAuthCallbackServer(expected_state="expected-state")
    await srv.start()
    try:
        async with httpx.AsyncClient() as client:
            stranger = {"code": "c1", "state": "\u00e4"}
            assert (await client.get(srv.redirect_uri, params=stranger)).status_code == 400
            own = {"code": "auth-code-123", "state": "expected-state"}
            assert (await client.get(srv.redirect_uri, params=own)).status_code == 200
            late = await client.get(srv.redirect_uri, params={**own, "state": "wrong"})
            assert late.status_code == 400 and "Connected." not in late.text
    finally:
        await srv.stop()


@pytest.mark.asyncio
async def test_connect_prepare_reuses_prepared_device_flow_on_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    start_calls = 0

    class _FakeDeviceHandler:
        def __init__(self, config: object) -> None:
            self.plugin_id = "github"

        async def start(self, spec: object) -> AuthSession:
            nonlocal start_calls
            start_calls += 1
            return AuthSession(
                flow_id=f"gh-{start_calls}",
                plugin_id="github",
                kind="device_flow",
                open_url="https://github.com/login/device",
                user_code="ABCD-1234",
                verification_uri="https://github.com/login/device",
                verification_uri_complete=None,
                expires_at_ms=int((time.time() + 900) * 1000),
            )

        async def await_completion(self, session: AuthSession):
            await asyncio.sleep(30)

        async def cancel(self, session: AuthSession) -> None:
            return None

    monkeypatch.setattr(marketplace_routes, "DeviceFlowHandler", _FakeDeviceHandler)

    app = FastAPI()
    app.include_router(router)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        prep = await client.post("/api/marketplace/plugins/github/connect/prepare")
        assert prep.status_code == 200
        assert prep.json() == {"ok": True, "prepared": True}

        await asyncio.sleep(0.05)
        assert start_calls == 1

        started = await client.post("/api/marketplace/plugins/github/connect/start")
        assert started.status_code == 200
        payload = started.json()
        assert payload["flow_id"] == "gh-1"
        assert payload["open_url"] == "https://github.com/login/device"
        assert payload["user_code"] == "ABCD-1234"
        assert start_calls == 1

        await client.delete("/api/marketplace/plugins/github/connect/gh-1")


@pytest.mark.asyncio
async def test_prepared_entry_auto_expires_and_cancels_callback_without_followup_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dodaios.marketplace import dcr_prewarm

    cancelled: list[str] = []

    class _FakeDcrHandler:
        plugin_id = "notion"

        async def start(self, spec: object) -> AuthSession:
            return AuthSession(
                flow_id="expiring-1",
                plugin_id="notion",
                kind="browser_redirect",
                open_url="https://mcp.notion.com/authorize",
                redirect_uri="http://127.0.0.1:41234/callback",
            )

        async def cancel(self, session: AuthSession) -> None:
            cancelled.append(session.flow_id)

    monkeypatch.setattr(dcr_prewarm, "_PREPARED_DCR_TTL_SECONDS", 0.05)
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

        # No follow-up API call: the auto-expiry timer must cancel the parked flow.
        await asyncio.sleep(0.15)
        assert cancelled == ["expiring-1"]
        assert "notion" not in dcr_prewarm._PREPARED_DCR  # noqa: SLF001


@pytest.mark.asyncio
async def test_secret_generation_change_invalidates_prepared_device_flow(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    generation = 1
    started_flows: list[str] = []
    cancelled_flows: list[str] = []

    class _FakeDeviceHandler:
        def __init__(self, config: object) -> None:
            self.plugin_id = "github"

        async def start(self, spec: object) -> AuthSession:
            fid = f"gh-{len(started_flows) + 1}"
            started_flows.append(fid)
            return AuthSession(
                flow_id=fid,
                plugin_id="github",
                kind="device_flow",
                open_url="https://github.com/login/device",
                user_code="CODE-1234",
                verification_uri="https://github.com/login/device",
                expires_at_ms=int((time.time() + 900) * 1000),
            )

        async def await_completion(self, session: AuthSession):
            await asyncio.sleep(30)

        async def cancel(self, session: AuthSession) -> None:
            cancelled_flows.append(session.flow_id)

    monkeypatch.setattr("dodaios.core.config.secret_generation", lambda: generation)
    monkeypatch.setattr(marketplace_routes, "DeviceFlowHandler", _FakeDeviceHandler)

    app = FastAPI()
    app.include_router(router)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        prep = await client.post("/api/marketplace/plugins/github/connect/prepare")
        assert prep.json() == {"ok": True, "prepared": True}
        await asyncio.sleep(0.05)
        assert started_flows == ["gh-1"]

        # Simulate saving a user's own OAuth client secret before clicking Connect.
        generation = 2
        started = await client.post("/api/marketplace/plugins/github/connect/start")
        assert started.status_code == 200
        assert started.json()["flow_id"] == "gh-2"
        assert cancelled_flows == ["gh-1"]

        await client.delete("/api/marketplace/plugins/github/connect/gh-2")


@pytest.mark.asyncio
async def test_prewarm_skips_non_seed_and_vps_hosted_dcr_and_connected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dodaios.marketplace import dcr_prewarm, hosted_callback
    from dodaios.marketplace.catalog_data import load_catalog
    from dodaios.marketplace.plugin_status import PluginStatusMeta

    notion_spec = load_catalog().by_id("notion")
    assert notion_spec is not None

    # 1. Non-seed (community/local) plugins must never be speculatively pre-warmed.
    community_spec = notion_spec.model_copy(update={"source": "community"})
    assert (
        dcr_prewarm.build_prewarm_handler("notion", community_spec, lambda _p, _a: object())
        is None
    )

    # 2. Hosted/VPS deployments must skip speculative DCR registration to protect callback domain.
    monkeypatch.setattr(hosted_callback, "_PUBLIC_CALLBACK_BASE_URL", "https://my-vps.example")
    assert (
        dcr_prewarm.build_prewarm_handler("notion", notion_spec, lambda _p, _a: object()) is None
    )
    monkeypatch.setattr(hosted_callback, "_PUBLIC_CALLBACK_BASE_URL", "")

    # 3. Already-connected plugins skip speculative pre-warming.
    monkeypatch.setattr(
        "dodaios.marketplace.plugin_status.plugin_status_meta",
        lambda _pid, _store: PluginStatusMeta("connected"),
    )
    assert (
        dcr_prewarm.build_prewarm_handler("notion", notion_spec, lambda _p, _a: object()) is None
    )


@pytest.mark.asyncio
async def test_connect_start_cancels_prior_pending_flow_for_same_plugin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cancelled: list[str] = []
    started = 0

    class _FakeDeviceHandler:
        def __init__(self, config: object) -> None:
            self.plugin_id = "github"

        async def start(self, spec: object) -> AuthSession:
            nonlocal started
            started += 1
            return AuthSession(
                flow_id=f"retry-{started}",
                plugin_id="github",
                kind="device_flow",
                open_url="https://github.com/login/device",
                user_code="RTRY-0001",
                verification_uri="https://github.com/login/device",
                expires_at_ms=int((time.time() + 900) * 1000),
            )

        async def await_completion(self, session: AuthSession):
            await asyncio.sleep(30)

        async def cancel(self, session: AuthSession) -> None:
            cancelled.append(session.flow_id)

    monkeypatch.setattr(marketplace_routes, "DeviceFlowHandler", _FakeDeviceHandler)

    app = FastAPI()
    app.include_router(router)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        first = await client.post("/api/marketplace/plugins/github/connect/start")
        assert first.status_code == 200
        assert first.json()["flow_id"] == "retry-1"

        # Retrying without explicit DELETE must cancel retry-1 cleanly before starting retry-2.
        second = await client.post("/api/marketplace/plugins/github/connect/start")
        assert second.status_code == 200
        assert second.json()["flow_id"] == "retry-2"
        assert cancelled == ["retry-1"]

        await client.delete("/api/marketplace/plugins/github/connect/retry-2")


@pytest.mark.asyncio
async def test_take_prepared_propagates_caller_cancel_and_handles_external_cancel() -> None:
    from dodaios.marketplace import dcr_prewarm
    from dodaios.marketplace.catalog_data import load_catalog

    spec = load_catalog().by_id("notion")
    assert spec is not None

    started = asyncio.Event()
    release = asyncio.Event()

    class _SlowHandler:
        plugin_id = "notion"

        async def start(self, _spec: object) -> AuthSession:
            started.set()
            await release.wait()
            return AuthSession(
                flow_id="slow-1",
                plugin_id="notion",
                kind="browser_redirect",
                open_url="https://mcp.notion.com/authorize",
            )

        async def cancel(self, session: AuthSession) -> None:
            return None

    # Case 1: cancelling the caller awaiting take_prepared_dcr_flow MUST propagate CancelledError.
    await dcr_prewarm.prepare_dcr_flow("notion", spec, lambda _p, _a: _SlowHandler())
    await asyncio.wait_for(started.wait(), timeout=2.0)

    caller = asyncio.create_task(dcr_prewarm.take_prepared_dcr_flow("notion", spec=spec))
    await asyncio.sleep(0.02)
    caller.cancel()
    with pytest.raises(asyncio.CancelledError):
        await caller

    # The shielded inflight prepare is still alive; externally cancelling it makes a new caller
    # fall back cleanly to None instead of propagating CancelledError.
    caller2 = asyncio.create_task(dcr_prewarm.take_prepared_dcr_flow("notion", spec=spec))
    await asyncio.sleep(0.02)
    await dcr_prewarm.invalidate_prepared_flow("notion")
    assert await caller2 is None

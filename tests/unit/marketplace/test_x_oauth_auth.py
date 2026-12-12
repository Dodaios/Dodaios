"""X OAuth wire contracts for existing catalogs and public/confidential apps."""

import base64

import httpx
import pytest

from dodaios.marketplace.auth.oauth_pkce_loopback import (
    PkceLoopbackConfig,
    PkceLoopbackHandler,
    _PendingPkceFlow,
)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "endpoint", ["https://api.x.com/2/oauth2/token", "https://api.twitter.com/2/oauth2/token"]
)
@pytest.mark.parametrize("secret", [None, "synthetic-secret"])
async def test_x_exchange_and_refresh_auth(monkeypatch, endpoint, secret):
    requests = []

    async def post(self, url, **kwargs):
        requests.append(kwargs)
        return httpx.Response(
            200, json={"access_token": "fixture", "refresh_token": "fixture-refresh"}
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    config = PkceLoopbackConfig(
        plugin_id="x",
        authorization_url="https://x.com/i/oauth2/authorize",
        token_url=endpoint,
        client_id="synthetic-client",
        client_secret=secret,
        callback_port=0,
        scopes=["tweet.read"],
    )
    handler = PkceLoopbackHandler(config)
    tokens = await handler._exchange(
        _PendingPkceFlow(config, None, "verifier", "http://127.0.0.1/callback"), code="fixture-code"
    )
    await handler.refresh(tokens)
    assert len(requests) == 2
    for request in requests:
        assert "client_secret" not in request["data"]
        if secret:
            expected = base64.b64encode(f"synthetic-client:{secret}".encode()).decode()
            assert request["headers"]["Authorization"] == f"Basic {expected}"
        else:
            assert "Authorization" not in request["headers"]
    assert requests[0]["data"]["code_verifier"] == "verifier"
    assert requests[1]["data"]["grant_type"] == "refresh_token"


@pytest.mark.asyncio
async def test_x_invalid_request_token_rejection_flags_reconnect_instead_of_looping(monkeypatch):
    """X reports a dead refresh token as HTTP 400 invalid_request rather than invalid_grant."""
    from datetime import UTC, datetime, timedelta

    from dodaios.marketplace.refresh_scheduler import REVOKED, refresh_plugin_token
    from dodaios.marketplace.token_store import (
        REAUTH_PROVIDER_REJECTED,
        InMemoryBackend,
        Tokens,
        TokenStore,
    )

    async def post(self, url, **kwargs):  # noqa: ANN001, ANN003
        return httpx.Response(
            400,
            json={
                "error": "invalid_request",
                "error_description": "Value passed for the token was invalid.",
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    config = PkceLoopbackConfig(
        plugin_id="x",
        authorization_url="https://x.com/i/oauth2/authorize",
        token_url="https://api.x.com/2/oauth2/token",  # noqa: S106
        client_id="synthetic-client",
        client_secret="synthetic-secret",  # noqa: S106
        callback_port=0,
        scopes=["tweet.read", "offline.access"],
    )
    store = TokenStore(InMemoryBackend())
    store.save(
        "x",
        Tokens(
            access="expired-access",
            refresh="dead-refresh",
            expires_at=datetime.now(UTC) - timedelta(hours=1),
            extra={
                "client_id": "synthetic-client",
                "client_secret": "synthetic-secret",
                "token_endpoint_auth_method": "client_secret_basic",
            },
        ),
    )

    attempt = await refresh_plugin_token("x", store, lambda _pid: PkceLoopbackHandler(config))

    assert attempt.outcome == REVOKED
    saved = store.load("x")
    assert saved is not None
    assert saved.needs_reauth is True
    assert saved.reauth_reason == REAUTH_PROVIDER_REJECTED


@pytest.mark.parametrize(
    "body",
    [
        '{"error":"invalid_refresh_token","token":"sekret_should_not_leak"}',
        '{"error":"token_revoked"}',
        '{"error":"expired_token"}',
        '{"error":"bad_refresh_token"}',
        '{"error":"invalid_token"}',
        '{"error":"invalid_request","error_description":"Value passed for the token was invalid."}',
    ],
)
def test_sanitize_maps_non_rfc_revocation_bodies_without_echoing_input(body: str):
    from dodaios.marketplace.auth.base import sanitize_provider_error
    from dodaios.marketplace.refresh_scheduler import reauth_reason_for
    from dodaios.marketplace.token_store import REAUTH_PROVIDER_REJECTED

    sanitized = sanitize_provider_error(body)
    assert sanitized == "Authorization expired or was revoked. Connect again."
    assert "sekret_should_not_leak" not in sanitized
    assert reauth_reason_for(f"refresh HTTP 400: {sanitized}") == REAUTH_PROVIDER_REJECTED

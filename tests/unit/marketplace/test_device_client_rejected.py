"""A device-flow client the provider no longer knows must not read as "try again".

GitHub answers ``POST /login/device/code`` with 404 for a deleted or suspended
OAuth App and with ``device_flow_disabled`` when the app has the flow turned
off. Before this, both surfaced as "provider request failed" and the Reconnect
button kept failing with no way out. The handler now raises
``ClientRegistrationRejected`` and the route answers 409 ``client_rejected`` so
the dialog can offer the person's own client and the token fallback.
"""

from __future__ import annotations

import httpx
import pytest
from fastapi import BackgroundTasks, HTTPException

from dodaios.marketplace.auth import ClientRegistrationRejected
from dodaios.marketplace.auth.oauth_device import DeviceFlowConfig, DeviceFlowHandler
from dodaios.ui.web import marketplace_routes as routes


def _handler() -> DeviceFlowHandler:
    return DeviceFlowHandler(
        DeviceFlowConfig(
            plugin_id="github",
            device_url="https://example.com/device",
            verify_url="https://example.com/verify",
            token_url="https://example.com/token",  # noqa: S106 — endpoint, not a credential
            client_id="gone-client",
            scopes=["repo"],
        )
    )


def _serve(monkeypatch, response: httpx.Response) -> None:
    class Client:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, url, *, data, headers):
            return response

    monkeypatch.setattr("dodaios.marketplace.auth.oauth_device.httpx.AsyncClient", Client)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(404, json={"error": "Not Found"}),
        httpx.Response(400, json={"error": "device_flow_disabled"}),
        httpx.Response(400, json={"error": "unauthorized_client"}),
    ],
    ids=["unknown-app", "flow-disabled", "unauthorized"],
)
async def test_start_reports_a_rejected_client(monkeypatch, response):
    _serve(monkeypatch, response)
    with pytest.raises(ClientRegistrationRejected):
        await _handler().start(None)


@pytest.mark.asyncio
async def test_start_keeps_a_server_error_generic(monkeypatch):
    _serve(monkeypatch, httpx.Response(503, text="upstream down"))
    with pytest.raises(RuntimeError) as exc:
        await _handler().start(None)
    assert not isinstance(exc.value, ClientRegistrationRejected)


@pytest.mark.asyncio
async def test_connect_start_answers_client_rejected(monkeypatch):
    class RejectedHandler:
        def __init__(self, config):
            self.config = config

        async def start(self, spec):
            raise ClientRegistrationRejected("device_code HTTP 404")

    monkeypatch.setattr(routes, "DeviceFlowHandler", RejectedHandler)
    with pytest.raises(HTTPException) as exc:
        await routes.connect_start("github", BackgroundTasks())
    assert exc.value.status_code == 409
    assert exc.value.detail == "client_rejected"

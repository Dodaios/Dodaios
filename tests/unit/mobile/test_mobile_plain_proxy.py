"""Plain HTTP serves the phone companion inside the own network only, proxies included."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from dodaios.mobile import devices
from dodaios.ui.web import mobile_routes
from dodaios.ui.web.surface_security import SurfaceSecurity

pytestmark = pytest.mark.no_auto_web_auth
PUBLIC = "93.184.216.35"


@pytest.fixture
def redeem(tmp_path):
    store = devices.MobileDevices(tmp_path / "devices.json")
    devices.set_devices(store)
    app = FastAPI()
    app.include_router(mobile_routes.router)
    # The wrapping uvicorn applies by default (launcher.py, lifecycle.py, fast_bootstrap.py).
    served = ProxyHeadersMiddleware(SurfaceSecurity(app), trusted_hosts="127.0.0.1")

    def call(peer: str, headers: dict[str, str]) -> int:
        client = TestClient(served, base_url="http://127.0.0.1:8000", client=(peer, 4000))
        body = {"code": store.issue_code()["code"]}
        return client.post("/api/mobile/pair/redeem", json=body, headers=headers).status_code

    yield call
    devices.set_devices(None)


@pytest.mark.parametrize(
    ("peer", "headers"),
    [
        ("127.0.0.1", {"X-Real-IP": PUBLIC}),
        ("127.0.0.1", {"Forwarded": f"for={PUBLIC};proto=http"}),
        ("127.0.0.1", {"Forwarded": 'for="[2001:4860:4860::8888]:4711"'}),
        ("172.18.0.1", {"X-Forwarded-For": f"10.0.0.7, {PUBLIC}:4711"}),
        ("172.18.0.1", {"X-Forwarded-For": PUBLIC, "X-Forwarded-Proto": "http"}),
        ("127.0.0.1", {"Forwarded": f"for={PUBLIC};proto=http, for=10.0.0.2;proto=https"}),
        ("127.0.0.1", {"Forwarded": f"for={PUBLIC};host=proto=https"}),
        ("127.0.0.1", {"Forwarded": f"for={PUBLIC};proto=https", "X-Forwarded-Proto": "http"}),
        ("2002:c633:6407::1", {}),
    ],
)
def test_a_public_client_behind_a_plain_http_proxy_is_refused(redeem, peer, headers) -> None:
    assert redeem(peer, headers) == 403


@pytest.mark.parametrize(
    ("peer", "headers"),
    [
        ("192.168.1.55", {}),
        ("127.0.0.1", {"X-Real-IP": "100.101.102.103"}),
        ("172.18.0.1", {"X-Forwarded-For": "100.101.102.103", "X-Forwarded-Proto": "http"}),
        ("127.0.0.1", {"X-Real-IP": "192.168.1.55", "Via": "1.1 router.lan"}),
        ("127.0.0.1", {"Forwarded": "for=192.168.1.55;host=pc.lan:8000"}),
        ("127.0.0.1", {"X-Forwarded-For": PUBLIC, "X-Forwarded-Proto": "https"}),
        ("172.18.0.1", {"X-Forwarded-For": PUBLIC, "X-Forwarded-Proto": "https"}),
        ("127.0.0.1", {"Forwarded": f"for={PUBLIC};proto=https"}),
        ("172.18.0.1", {"Forwarded": f'for={PUBLIC}; Proto="https", for=10.0.0.2;proto=http'}),
    ],
)
def test_the_lan_and_a_tls_proxy_still_pair(redeem, peer, headers) -> None:
    assert redeem(peer, headers) == 200


@pytest.mark.parametrize("peer", [PUBLIC, "100.101.102.103"])
def test_a_direct_public_client_cannot_claim_https(redeem, peer) -> None:
    assert redeem(peer, {"X-Forwarded-Proto": "https"}) == 403

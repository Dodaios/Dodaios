"""A forwarding header means a relay: no open access, no ticket, no extension exemption."""

from __future__ import annotations

from typing import Any

import pytest

from dodaios.ui.web import surface_security as ss

KEY = "made-up-key-0001"
HOST = b"127.0.0.1:47821"
MARKERS = (
    b"via",
    b"forwarded",
    b"x-real-ip",
    b"x-forwarded-proto",
    b"x-forwarded-port",
    b"x-forwarded-prefix",
    b"x-original-forwarded-for",
    b"x-client-ip",
    b"x-envoy-external-address",
    b"fastly-client-ip",
    b"cf-ray",
    b"cdn-loop",
)


@pytest.fixture(autouse=True)
def _fresh_tickets():
    ss.reset_ws_tickets()
    yield
    ss.reset_ws_tickets()


async def _inner(scope: Any, receive: Any, send: Any) -> None:
    await receive()
    await send({"type": "websocket.accept"})
    await send({"type": "websocket.close", "code": 1000})


async def _call(kind: str, path: str, marker: bytes, query: bytes = b"") -> list[dict[str, Any]]:
    guard = ss.SurfaceSecurity(_inner, control_key_validator=lambda candidate: candidate == KEY)
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        if kind == "websocket":
            return {"type": "websocket.connect"}
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    headers = [(b"host", HOST), (marker, b"203.0.113.9")]
    if kind == "websocket":
        headers.append((b"origin", b"http://" + HOST))
    else:
        headers.append((b"authorization", b"Bearer " + KEY.encode()))
    scope = {
        "type": kind,
        "scheme": "ws" if kind == "websocket" else "http",
        "method": "POST",
        "path": path,
        "query_string": query,
        "client": ("127.0.0.1", 5000),
        "headers": headers,
    }
    await guard(scope, receive, send)
    return sent


@pytest.mark.parametrize("marker", [b"x-real-ip", b"via", b"forwarded"])
async def test_relayed_plain_http_mints_no_ticket(marker: bytes) -> None:
    sent = await _call("http", "/api/ui/ws-ticket", marker)

    assert sent[0]["status"] == 403


@pytest.mark.parametrize("marker", [b"x-real-ip", b"via", b"forwarded"])
async def test_relayed_plain_ws_opens_no_socket_with_a_ticket(marker: bytes) -> None:
    ticket = ss._mint_ws_ticket()
    assert ticket is not None

    sent = await _call("websocket", "/ws", marker, b"ticket=" + ticket.encode())

    assert [m["code"] for m in sent if m["type"] == "websocket.close"] == [4403]


def _scope(kind: str, path: str, *extra: tuple[bytes, bytes]) -> dict[str, Any]:
    return {
        "type": kind,
        "scheme": "ws" if kind == "websocket" else "http",
        "method": "POST",
        "path": path,
        "query_string": b"",
        "client": ("127.0.0.1", 5000),
        "headers": [(b"host", HOST), *extra],
    }


@pytest.mark.parametrize("marker", MARKERS)
def test_a_relayed_loopback_request_is_never_open(marker: bytes) -> None:
    ss.set_browser_login_required(False)
    assert ss.open_access_granted(_scope("http", "/api/chat")) is True
    assert ss.open_access_granted(_scope("http", "/api/chat", (marker, b"https"))) is False


@pytest.mark.parametrize("marker", MARKERS)
@pytest.mark.parametrize(("kind", "leaf"), [("http", "pair"), ("websocket", "connect")])
def test_the_extension_exemption_is_not_for_relayed_requests(
    kind: str, leaf: str, marker: bytes
) -> None:
    origin = (b"origin", b"chrome-extension://" + b"a" * 32)
    path = f"/api/society/browser/chrome/{leaf}"
    assert ss.chrome_transport_allowed(_scope(kind, path, origin)) is True
    assert ss.chrome_transport_allowed(_scope(kind, path, origin, (marker, b"x"))) is False

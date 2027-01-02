"""Unit tests for Lote 8.2: Administration stays off the edge (ADR-0045)."""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi import Depends, FastAPI, HTTPException
from fastapi.testclient import TestClient

from dodaios.core import control_key
from dodaios.ui.web.control_auth import (
    is_edge_forwarded,
    is_loopback_peer,
    require_control_key_or_session,
    require_local_admin,
)
from dodaios.ui.web.missions_auth import register_token, reset_tokens
from dodaios.ui.web.surface_security import (
    ADMIN_OFF_EDGE_DETAIL,
    COOKIE_NAME,
    SurfaceSecurity,
    is_admin_surface_path,
)

pytestmark = pytest.mark.no_auto_web_auth

_CONTROL_KEY = "jctl_admin_edge_test_key"  # noqa: S105
_SESSION_TOKEN = "session-token-admin-edge-test"  # noqa: S105


class _FakeClient:
    def __init__(self, host: str) -> None:
        self.host = host


class _FakeRequest:
    def __init__(
        self,
        *,
        host: str | None = "127.0.0.1",
        headers: dict[str, str] | None = None,
        auth: str | None = None,
        session_token: str | None = None,
    ) -> None:
        self.headers: dict[str, str] = dict(headers or {})
        if auth is not None:
            self.headers["authorization"] = auth
        self.client = _FakeClient(host) if host is not None else None
        self.cookies: dict[str, str] = {}
        if session_token is not None:
            self.cookies[COOKIE_NAME] = session_token
        raw_headers = [
            (k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in self.headers.items()
        ]
        self.scope: dict[str, Any] = {
            "type": "http",
            "headers": raw_headers,
            "client": (host, 50_000) if host is not None else None,
        }


class _EchoApp:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        self.calls.append((str(scope.get("method", "")), str(scope.get("path", ""))))
        body = json.dumps({"ok": True}).encode("utf-8")
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode("ascii")),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})


@pytest.fixture(autouse=True)
def _auth_fixture(monkeypatch: pytest.MonkeyPatch):
    reset_tokens()
    register_token(_SESSION_TOKEN)
    monkeypatch.setattr(control_key, "get_control_key", lambda: _CONTROL_KEY)
    try:
        yield
    finally:
        reset_tokens()


@pytest.mark.parametrize("host", ["127.0.0.1", "::1", "localhost", "::ffff:127.0.0.1"])
def test_is_loopback_peer_accepts_direct_loopback(host: str) -> None:
    req = _FakeRequest(host=host)
    assert is_edge_forwarded(req) is False
    assert is_loopback_peer(req) is True


@pytest.mark.parametrize("host", [None, "", "203.0.113.10", "10.0.0.5", "testclient"])
def test_is_loopback_peer_rejects_missing_or_non_loopback(host: str | None) -> None:
    req = _FakeRequest(host=host)
    assert is_loopback_peer(req) is False


@pytest.mark.parametrize(
    "header_name,header_val",
    [
        ("X-Forwarded-For", "203.0.113.7"),
        ("Forwarded", "for=203.0.113.7;proto=https"),
        ("CF-Connecting-IP", "198.51.100.4"),
        ("X-Real-IP", "198.51.100.9"),
        ("X-Forwarded-Host", "admin.example.com"),
        ("X-Forwarded-Proto", "https"),
        ("Via", "1.1 edge-proxy"),
    ],
)
def test_edge_forwarding_headers_override_loopback_peer(
    header_name: str, header_val: str
) -> None:
    req = _FakeRequest(host="127.0.0.1", headers={header_name: header_val})
    assert is_edge_forwarded(req) is True
    assert is_loopback_peer(req) is False


@pytest.mark.asyncio
async def test_require_local_admin_refuses_off_edge_even_with_valid_bearer_or_session() -> None:
    # Direct loopback succeeds.
    await require_local_admin(_FakeRequest(host="127.0.0.1", auth=f"Bearer {_CONTROL_KEY}"))

    # Remote peer with valid Bearer key is still refused with HTTP 403.
    with pytest.raises(HTTPException) as exc_remote:
        await require_local_admin(_FakeRequest(host="203.0.113.9", auth=f"Bearer {_CONTROL_KEY}"))
    assert exc_remote.value.status_code == 403
    assert exc_remote.value.detail == ADMIN_OFF_EDGE_DETAIL

    # Loopback peer carrying X-Forwarded-For + valid session cookie is still refused with 403.
    with pytest.raises(HTTPException) as exc_proxy:
        await require_local_admin(
            _FakeRequest(
                host="127.0.0.1",
                headers={"X-Forwarded-For": "203.0.113.9"},
                session_token=_SESSION_TOKEN,
            )
        )
    assert exc_proxy.value.status_code == 403
    assert exc_proxy.value.detail == ADMIN_OFF_EDGE_DETAIL

    # Missing peer fails closed.
    with pytest.raises(HTTPException) as exc_missing:
        await require_local_admin(_FakeRequest(host=None, auth=f"Bearer {_CONTROL_KEY}"))
    assert exc_missing.value.status_code == 403


def test_fastapi_route_with_require_local_admin_blocks_edge_requests() -> None:
    app = FastAPI()

    @app.post(
        "/api/admin/rotate",
        dependencies=[Depends(require_local_admin), Depends(require_control_key_or_session)],
    )
    async def rotate() -> dict[str, bool]:
        return {"rotated": True}

    local_client = TestClient(app, client=("127.0.0.1", 50_000))
    ok = local_client.post(
        "/api/admin/rotate", headers={"Authorization": f"Bearer {_CONTROL_KEY}"}
    )
    assert ok.status_code == 200

    proxied = local_client.post(
        "/api/admin/rotate",
        headers={
            "Authorization": f"Bearer {_CONTROL_KEY}",
            "X-Forwarded-For": "198.51.100.12",
        },
    )
    assert proxied.status_code == 403
    assert proxied.json()["detail"] == ADMIN_OFF_EDGE_DETAIL

    remote_client = TestClient(app, client=("203.0.113.20", 50_000))
    remote = remote_client.post(
        "/api/admin/rotate", headers={"Authorization": f"Bearer {_CONTROL_KEY}"}
    )
    assert remote.status_code == 403
    assert remote.json()["detail"] == ADMIN_OFF_EDGE_DETAIL


@pytest.mark.parametrize(
    "method,path,expected",
    [
        ("GET", "/api/control/api-key", True),
        ("POST", "/api/control/api-key/rotate", True),
        ("POST", "/api/secrets/openai_api_key", True),
        ("DELETE", "/api/secrets/openai_api_key", True),
        ("POST", "/api/settings/restart-app", True),
        ("POST", "/api/plugins/install", True),
        ("DELETE", "/api/plugins/demo", True),
        ("POST", "/api/control/config", True),
        ("PUT", "/api/config", True),
        ("GET", "/api/config", False),
        ("GET", "/api/plugins", False),
        ("GET", "/api/health", False),
    ],
)
def test_is_admin_surface_path_classification(method: str, path: str, expected: bool) -> None:
    assert is_admin_surface_path(path, method) is expected


def test_surface_security_blocks_admin_routes_off_edge_even_with_valid_auth() -> None:
    inner = _EchoApp()
    secured = SurfaceSecurity(
        inner,
        public_urls=("https://app.example.com",),
    )

    # 1. Direct loopback with valid Bearer succeeds on admin route.
    local = TestClient(secured, base_url="http://127.0.0.1:47821", client=("127.0.0.1", 50_000))
    r_local = local.post(
        "/api/secrets/openai_api_key",
        headers={
            "Host": "127.0.0.1:47821",
            "Authorization": f"Bearer {_CONTROL_KEY}",
        },
    )
    assert r_local.status_code == 200
    assert ("POST", "/api/secrets/openai_api_key") in inner.calls

    # 2. Same loopback socket WITH X-Forwarded-For is refused with 403.
    r_fwd = local.post(
        "/api/secrets/openai_api_key",
        headers={
            "Host": "127.0.0.1:47821",
            "Authorization": f"Bearer {_CONTROL_KEY}",
            "X-Forwarded-For": "203.0.113.7",
        },
    )
    assert r_fwd.status_code == 403
    assert r_fwd.json()["detail"] == ADMIN_OFF_EDGE_DETAIL

    # 3. Remote peer over HTTPS with valid Bearer is refused with 403 on admin routes...
    remote = TestClient(
        secured, base_url="https://app.example.com", client=("203.0.113.55", 50_000)
    )
    r_remote_admin = remote.get(
        "/api/control/api-key",
        headers={
            "Host": "app.example.com",
            "Authorization": f"Bearer {_CONTROL_KEY}",
        },
    )
    assert r_remote_admin.status_code == 403
    assert r_remote_admin.json()["detail"] == ADMIN_OFF_EDGE_DETAIL

    # ...while non-admin read endpoint still succeeds for authenticated remote callers.
    r_remote_read = remote.get(
        "/api/config",
        headers={
            "Host": "app.example.com",
            "Authorization": f"Bearer {_CONTROL_KEY}",
        },
    )
    assert r_remote_read.status_code == 200

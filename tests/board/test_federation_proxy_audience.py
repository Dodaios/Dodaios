"""The board federation proxy signs every request for ONE backend endpoint.

The backend refuses a signature whose ``aud`` does not name the route it
arrives at (``board_backend.auth._check_audience``); these tests drive the
proxy routes against the real backend app over ``httpx.ASGITransport``.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

pytest.importorskip(
    "board_backend",
    reason="board-backend module not on sys.path (public snapshot / plain checkout)",
)
from board_backend.config import Settings  # noqa: E402
from board_backend.crypto import generate_keypair  # noqa: E402
from board_backend.main import create_app  # noqa: E402
from fastapi import FastAPI  # noqa: E402

from dodaios.ui.web import federation_proxy_routes as proxy  # noqa: E402

_BACKEND = "http://backend"
_ADMIN = "test-admin"  # noqa: S105 - fixture value for a throwaway in-memory backend
# The proxy builds its client from the shared ``httpx`` module, so the tests
# patch that attribute; their own client must be the real class.
_RealAsyncClient = httpx.AsyncClient


@pytest.fixture
def keypair() -> tuple[str, str]:
    return generate_keypair()


@pytest.fixture
def backend(tmp_path: Path, keypair: tuple[str, str]) -> FastAPI:
    app = create_app(
        settings=Settings(
            admin_token=_ADMIN,
            db_path=tmp_path / "backend.db",
            register_rate_limit_per_minute=100,
            replay_window_seconds=300,
        )
    )
    app.state.disable_background = True
    return app


def _proxy_app(monkeypatch: pytest.MonkeyPatch, keypair: tuple[str, str],
               transport: httpx.AsyncBaseTransport) -> FastAPI:
    def _client(*_args: Any, **kwargs: Any) -> httpx.AsyncClient:
        return _RealAsyncClient(transport=transport, timeout=kwargs.get("timeout", 10.0))

    monkeypatch.setattr(proxy.httpx, "AsyncClient", _client)
    monkeypatch.setattr(proxy, "_KeyringBackend", lambda: None)
    monkeypatch.setattr(proxy, "_load_or_create_privkey", lambda _kr: keypair)
    app = FastAPI()
    app.include_router(proxy.router)
    app.state.config = SimpleNamespace(
        board=SimpleNamespace(federation=SimpleNamespace(backend_url=_BACKEND))
    )
    return app


async def _call(app: FastAPI, method: str, url: str, **kwargs: Any) -> httpx.Response:
    async with _RealAsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://jarvis"
    ) as client:
        return await client.request(method, url, **kwargs)


@pytest.mark.asyncio
async def test_proxied_get_is_accepted_by_the_backend(
    monkeypatch: pytest.MonkeyPatch, backend: FastAPI, keypair: tuple[str, str]
) -> None:
    _, pub = keypair
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=backend), base_url=_BACKEND
    ) as admin:
        registered = await admin.post(
            "/api/v1/identity/register",
            json={"pubkey": pub, "display_name": "Owner"},
            headers={"X-Admin-Token": _ADMIN},
        )
    assert registered.status_code == 200, registered.text

    app = _proxy_app(monkeypatch, keypair, httpx.ASGITransport(app=backend))
    resp = await _call(app, "GET", "/api/board/federation/get", params={"path": "/api/v1/me"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["pubkey"] == pub


@pytest.mark.asyncio
async def test_caller_body_cannot_choose_the_signed_endpoint(
    monkeypatch: pytest.MonkeyPatch, keypair: tuple[str, str]
) -> None:
    """The UI supplies the body; a smuggled ``aud`` would let it obtain a
    signature for a different endpoint than the allow-listed path."""
    seen: list[dict[str, Any]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"ok": True})

    app = _proxy_app(monkeypatch, keypair, httpx.MockTransport(_handler))
    resp = await _call(
        app,
        "POST",
        "/api/board/federation/post",
        json={"path": "/api/v1/activities", "body": {"aud": "GET /api/v1/friends", "x": 1}},
    )
    assert resp.status_code == 200, resp.text
    assert seen[0]["aud"] == "POST /api/v1/activities"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad_path",
    [
        "/api/v1/friends/../identity",
        "/api/v1/friends/not-a-pubkey",
        "/api/v1/friends/" + "a" * 63,
        "/api/v1/friends/" + "a" * 64 + "/extra",
        "/api/v1/friends/" + "a" * 64 + "?foo=bar",
        "/api/v1/friends/" + "g" * 64,
    ],
)
async def test_proxy_patch_rejects_path_traversal_and_malformed_pubkeys(
    monkeypatch: pytest.MonkeyPatch, keypair: tuple[str, str], bad_path: str,
) -> None:
    called: list[str] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        called.append(str(request.url))
        return httpx.Response(200, json={"ok": True})

    app = _proxy_app(monkeypatch, keypair, httpx.MockTransport(_handler))
    resp = await _call(
        app,
        "PATCH",
        "/api/board/federation/patch",
        json={"path": bad_path, "body": {"pull_interval_s": 120}},
    )
    assert resp.status_code == 400
    assert called == []


@pytest.mark.asyncio
async def test_proxy_patch_allows_valid_64_hex_friend_pubkey(
    monkeypatch: pytest.MonkeyPatch, keypair: tuple[str, str],
) -> None:
    seen: list[str] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(200, json={"ok": True})

    app = _proxy_app(monkeypatch, keypair, httpx.MockTransport(_handler))
    valid_path = "/api/v1/friends/" + "a" * 64
    resp = await _call(
        app,
        "PATCH",
        "/api/board/federation/patch",
        json={"path": valid_path, "body": {"pull_interval_s": 120}},
    )
    assert resp.status_code == 200
    assert seen == [valid_path]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad_pair_url",
    [
        "http://friend.example.com/api/v1/pair/redeem?token=abc123",
        "http://169.254.169.254/api/v1/pair/redeem?token=abc123",
        "https://169.254.169.254/api/v1/pair/redeem?token=abc123",
        "http://[::ffff:169.254.169.254]/api/v1/pair/redeem?token=abc123",
        "http://0.0.0.0:8765/api/v1/pair/redeem?token=abc123",
        "file:///etc/passwd?token=abc123",
        "https://user:pass@friend.example.com/api/v1/pair/redeem?token=abc123",
    ],
)
async def test_pair_accept_from_friend_rejects_unsafe_pair_urls(
    monkeypatch: pytest.MonkeyPatch, keypair: tuple[str, str], bad_pair_url: str,
) -> None:
    app = _proxy_app(
        monkeypatch, keypair, httpx.MockTransport(lambda _r: httpx.Response(200, json={})),
    )
    app.state.config.board.federation.display_name = "Tester"
    resp = await _call(
        app,
        "POST",
        "/api/board/federation/pair/accept-from-friend",
        json={"pair_url": bad_pair_url},
    )
    assert resp.status_code == 400


@pytest.mark.asyncio
async def test_pair_accept_from_friend_disables_redirects(
    monkeypatch: pytest.MonkeyPatch, keypair: tuple[str, str],
) -> None:
    captured_kwargs: list[dict[str, Any]] = []

    def _client(*_args: Any, **kwargs: Any) -> httpx.AsyncClient:
        captured_kwargs.append(dict(kwargs))
        return _RealAsyncClient(
            transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={"accepted": True})),
            timeout=kwargs.get("timeout", 10.0),
            follow_redirects=kwargs.get("follow_redirects", False),
        )

    monkeypatch.setattr(proxy.httpx, "AsyncClient", _client)
    monkeypatch.setattr(proxy, "_KeyringBackend", lambda: None)
    monkeypatch.setattr(proxy, "_load_or_create_privkey", lambda _kr: keypair)
    monkeypatch.setattr(proxy, "_resolve_admin_token", lambda _kr: None)

    app = FastAPI()
    app.include_router(proxy.router)
    app.state.config = SimpleNamespace(
        board=SimpleNamespace(
            federation=SimpleNamespace(
                backend_url="https://own.example.com",
                display_name="Owner",
            )
        )
    )

    resp = await _call(
        app,
        "POST",
        "/api/board/federation/pair/accept-from-friend",
        json={"pair_url": "https://friend.example.com/api/v1/pair/redeem?token=abcdef1234567890"},
    )
    assert resp.status_code == 200
    assert captured_kwargs and captured_kwargs[0].get("follow_redirects") is False


@pytest.mark.asyncio
async def test_disconnect_persists_enabled_false_to_config(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    cfg_file = tmp_path / "jarvis.toml"
    cfg_file.write_text("[board.federation]\nenabled = true\n", encoding="utf-8")

    monkeypatch.setattr("dodaios.core.config.resolve_config_path", lambda: cfg_file)
    app = FastAPI()
    app.include_router(proxy.router)
    app.state.config = SimpleNamespace(
        board=SimpleNamespace(federation=SimpleNamespace(enabled=True, backend_url=""))
    )

    resp = await _call(app, "POST", "/api/board/federation/disconnect")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "disconnected"
    assert body["persisted"] is True
    assert app.state.config.board.federation.enabled is False

    import tomllib

    written = tomllib.loads(cfg_file.read_text(encoding="utf-8"))
    assert written["board"]["federation"]["enabled"] is False

"""Auth for the Jarvis Control API (step 5).

``require_control_key`` guards every /api/control/* route with a Bearer key.
``require_control_key_or_session`` additionally accepts an authenticated UI
session so the desktop Settings panel can fetch or rotate the key.
``assert_bind_safe`` is the fail-closed boot check: never expose a non-loopback
bind without a key (the key, not the bind address, is the boundary).
"""
from __future__ import annotations

import pytest
from fastapi import HTTPException

from dodaios.core import control_key as ck
from dodaios.ui.web import control_auth as ca


class _FakeClient:
    def __init__(self, host: str) -> None:
        self.host = host


class _FakeRequest:
    def __init__(
        self,
        *,
        auth: str | None = None,
        host: str = "testclient",
        session_token: str | None = None,
    ) -> None:
        self.headers: dict[str, str] = {}
        if auth is not None:
            self.headers["authorization"] = auth
        self.client = _FakeClient(host)
        self.cookies = {}
        if session_token is not None:
            self.cookies[ca.COOKIE_NAME] = session_token
        # Mirror the ASGI scope a real starlette Request carries; the
        # open-access check inspects Host header + client peer on it.
        self.scope = {
            "type": "http",
            "headers": [(b"host", host.encode("ascii"))],
            "client": (host, 50_000),
        }


@pytest.fixture
def stored_key(monkeypatch):
    monkeypatch.setattr(ck, "get_control_key", lambda: "jctl_realkey")
    return "jctl_realkey"


# --- require_control_key (Bearer only) ---


async def test_rejects_missing_header(stored_key) -> None:
    with pytest.raises(HTTPException) as exc:
        await ca.require_control_key(_FakeRequest())
    assert exc.value.status_code == 401


async def test_rejects_wrong_key(stored_key) -> None:
    with pytest.raises(HTTPException) as exc:
        await ca.require_control_key(_FakeRequest(auth="Bearer jctl_wrong"))
    assert exc.value.status_code == 401


async def test_accepts_valid_bearer(stored_key) -> None:
    # Must not raise.
    await ca.require_control_key(_FakeRequest(auth="Bearer jctl_realkey"))


async def test_loopback_does_not_bypass_main_guard(stored_key) -> None:
    # A loopback caller still needs the key on the main endpoints — otherwise
    # the key would be pointless for local agents on desktop.
    with pytest.raises(HTTPException):
        await ca.require_control_key(_FakeRequest(host="127.0.0.1"))


# --- require_control_key_or_session (key-reveal / rotate) ---


async def test_raw_loopback_does_not_bypass_session_guard(stored_key) -> None:
    with pytest.raises(HTTPException):
        await ca.require_control_key_or_session(_FakeRequest(host="127.0.0.1"))


async def test_session_guard_denies_remote_without_key(stored_key) -> None:
    with pytest.raises(HTTPException):
        await ca.require_control_key_or_session(_FakeRequest(host="203.0.113.7"))


async def test_session_guard_allows_remote_with_valid_key(stored_key) -> None:
    await ca.require_control_key_or_session(
        _FakeRequest(auth="Bearer jctl_realkey", host="203.0.113.7")
    )


async def test_session_guard_accepts_registered_ui_session(stored_key) -> None:
    from dodaios.ui.web.missions_auth import register_token, revoke_token

    token = "ui-session-token"  # noqa: S105
    register_token(token)
    try:
        await ca.require_control_key_or_session(_FakeRequest(session_token=token))
    finally:
        revoke_token(token)


async def test_session_guard_grants_loopback_when_browser_lock_off(stored_key) -> None:
    # Browser lock OFF (the product default): the loopback UI has no session
    # cookie, yet must reach the key panel — otherwise the user could never
    # see the key needed to turn the lock ON.
    from dodaios.ui.web.surface_security import set_browser_login_required

    set_browser_login_required(False)
    await ca.require_control_key_or_session(_FakeRequest(host="127.0.0.1"))


async def test_session_guard_still_denies_remote_when_browser_lock_off(stored_key) -> None:
    from dodaios.ui.web.surface_security import set_browser_login_required

    set_browser_login_required(False)
    with pytest.raises(HTTPException):
        await ca.require_control_key_or_session(_FakeRequest(host="203.0.113.7"))


# --- assert_bind_safe (fail-closed) ---


def test_bind_safe_allows_loopback_without_key() -> None:
    ca.assert_bind_safe("127.0.0.1", None)  # no raise


def test_bind_safe_allows_non_loopback_with_key() -> None:
    ca.assert_bind_safe("0.0.0.0", "jctl_realkey")  # noqa: S104 — test input, no real bind


def test_bind_safe_refuses_non_loopback_without_key() -> None:
    with pytest.raises(RuntimeError):
        ca.assert_bind_safe("0.0.0.0", None)  # noqa: S104 — test input, no real bind


@pytest.mark.parametrize(("host", "key"), [("", None), ("0.0.0.0", '""')])  # noqa: S104
def test_bind_safe_refuses_every_address_and_a_blank_key(host, key) -> None:
    with pytest.raises(RuntimeError):
        ca.assert_bind_safe(host, key)


@pytest.mark.parametrize("seed", ["   ", '""'])  # the second is what docker --env-file hands on
async def test_the_headless_start_checks_the_key_before_it_listens(
    monkeypatch, tmp_path, seed
) -> None:
    import argparse

    import uvicorn

    from dodaios.core import config as cfg
    from dodaios.ui.web import launcher

    for flag in ("_KEYRING_BACKEND_READY", "_FILE_BACKEND_ACTIVE"):  # not left to other tests
        monkeypatch.setattr(cfg, flag, False)

    def _listened(*_a: object, **_k: object) -> None:
        raise AssertionError("the headless start went on to listen")

    ck._clear_control_key_cache()
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("JARVIS_CONTROL_API_KEY", seed)
    monkeypatch.setenv("JARVIS_BIND_HOST", "0.0.0.0")  # noqa: S104 - nothing is bound
    monkeypatch.setattr(uvicorn, "Config", _listened)
    args = argparse.Namespace(port=48985, dev=False, background_service=False)
    with pytest.raises(RuntimeError, match="without a control key"):
        await launcher._run_headless(args)


# --- every key-only route, through the boundary, with the browser lock off ---


def _key_only_routes() -> list[tuple[str, str]]:
    """Read from the router, so a new route is covered too."""
    from dodaios.ui.web import control_routes

    return sorted(
        (method, route.path.replace("{", "").replace("}", ""))
        for route in control_routes.router.routes
        if not route.path.startswith("/api/control/api-key")
        for method in route.methods
    ) + [("POST", "/api/control/mcp/"), ("POST", "/api/control/mcp/agents")]


@pytest.mark.parametrize("header", [None, b"Bearer nope", "Bearer \u00e4bc".encode()])
async def test_a_local_request_without_the_valid_key_gets_401(stored_key, header) -> None:
    import httpx
    from fastapi import FastAPI

    from dodaios.ui.web import control_routes, mcp_server_routes, surface_security

    app = FastAPI()
    app.mount("/api/control/mcp", mcp_server_routes.build_mcp_asgi_app())
    app.include_router(control_routes.router)
    transport = httpx.ASGITransport(
        app=surface_security.SurfaceSecurity(app),
        client=("127.0.0.1", 5000),
        raise_app_exceptions=False,
    )
    headers = {b"origin": b"http://127.0.0.1:47821"}
    if header is not None:
        headers[b"authorization"] = header
    surface_security.set_browser_login_required(False)
    try:
        async with httpx.AsyncClient(
            transport=transport, base_url="http://127.0.0.1:47821"
        ) as client:
            answers = {
                (method, path): (await client.request(method, path, headers=headers)).status_code
                for method, path in _key_only_routes()
            }
    finally:
        surface_security.reset_browser_login_required()
    assert set(answers.values()) == {401}, answers


# --- person_at_window ---


def test_a_request_with_the_key_is_never_the_person(stored_key) -> None:
    from dodaios.ui.web import missions_auth

    session = missions_auth.issue_token()
    try:
        assert ca.person_at_window(_FakeRequest(session_token=session))
        assert not ca.person_at_window(
            _FakeRequest(auth="Bearer jctl_realkey", session_token=session)
        )
    finally:
        missions_auth.reset_tokens()

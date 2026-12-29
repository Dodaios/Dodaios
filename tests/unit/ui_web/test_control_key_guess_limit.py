"""Guesses at the Control Key are limited however they are presented."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from dodaios.core import control_key, peer_owner
from dodaios.core.route_safety import TURN_HOST_VIA
from dodaios.mcp.agents import tokens
from dodaios.mcp.agents.tokens import TokenStore
from dodaios.mobile import devices
from dodaios.ui.web import surface_security as ss

KEY = "made-up-key-0001"
REMOTE: dict[str, Any] = {"client": "203.0.113.9", "scheme": "https", "host": "d.example"}


#: A connection from this port belongs to another account of the computer.
ANOTHER_ACCOUNT = 6000


@pytest.fixture(autouse=True)
def _fresh_limit():
    ss.reset_session_rate_limit()
    peer_owner.set_resolver(
        lambda _host, port, *_server: "other" if port == ANOTHER_ACCOUNT else "same"
    )
    yield
    peer_owner.set_resolver(None)
    ss.reset_session_rate_limit()


async def _inner(scope: Any, receive: Any, send: Any) -> None:
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b"ok"})


@pytest.fixture
def guard() -> ss.SurfaceSecurity:
    return ss.SurfaceSecurity(
        _inner,
        public_urls=("https://d.example",),
        control_key_validator=lambda candidate: candidate == KEY,
        session_validator=lambda _token: False,
    )


async def _call(
    guard: ss.SurfaceSecurity,
    method: str,
    path: str,
    *,
    headers: tuple[tuple[bytes, bytes], ...] = (),
    body: bytes = b"",
    hold: asyncio.Event | None = None,
    client: str = "127.0.0.1",
    port: int = 5000,
    scheme: str = "http",
    host: str = "127.0.0.1:47821",
) -> int:
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        if hold is not None:
            await hold.wait()
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    scope = {
        "type": "http",
        "scheme": scheme,
        "method": method,
        "path": path,
        "query_string": b"",
        "client": (client, port),
        "server": ("127.0.0.1", 47821),
        peer_owner.SOCKET_SCOPE_KEY: True,
        "headers": [(b"host", host.encode()), *headers],
    }
    await guard(scope, receive, send)
    return next(m["status"] for m in sent if m["type"] == "http.response.start")


def _guess(key: str) -> bytes:
    return json.dumps({"control_key": key}).encode()


async def test_held_session_requests_share_the_failure_limit(guard: ss.SurfaceSecurity) -> None:
    release = asyncio.Event()
    calls = [
        asyncio.create_task(
            _call(guard, "POST", "/api/ui/session", body=_guess(f"w{i}"), hold=release, **REMOTE)
        )
        for i in range(60)
    ]
    await asyncio.sleep(0)  # every request is past its headers, no body has arrived
    release.set()
    statuses = await asyncio.gather(*calls)

    assert statuses.count(401) <= 20
    assert statuses.count(429) == 60 - statuses.count(401)


async def test_wrong_bearer_keys_share_the_failure_limit(guard: ss.SurfaceSecurity) -> None:
    statuses = [
        await _call(
            guard,
            "GET",
            "/api/config",
            headers=((b"authorization", f"Bearer w{i}".encode()),),
            **REMOTE,
        )
        for i in range(25)
    ]

    assert statuses[:20] == [401] * 20
    assert statuses[20:] == [429] * 5


@pytest.mark.parametrize("marker", [b"x-real-ip", b"via", b"forwarded"])
async def test_relayed_plain_http_never_exchanges_the_key(
    guard: ss.SurfaceSecurity, marker: bytes
) -> None:
    status = await _call(
        guard,
        "POST",
        "/api/ui/session",
        headers=((marker, b"203.0.113.9"),),
        body=_guess(KEY),
    )

    assert status == 403


def _bearer(key: str) -> dict[str, Any]:
    return {"headers": ((b"authorization", f"Bearer {key}".encode()),)}


async def test_a_program_with_an_old_key_locks_nobody_out(guard: ss.SurfaceSecurity) -> None:
    for _ in range(40):
        assert await _call(guard, "GET", "/api/config", **_bearer("old-key"), **REMOTE) == 401
    assert await _call(guard, "GET", "/api/config", **_bearer(KEY), **REMOTE) == 200


@pytest.mark.parametrize("lock", [True, False])
@pytest.mark.parametrize(
    "guesser",
    [
        {"extra": ((b"x-real-ip", b"203.0.113.9"),)},
        {"extra": ((b"x-real-ip", b"203.0.113.9"), (b"via", TURN_HOST_VIA.encode()))},
        {"port": ANOTHER_ACCOUNT},
        {"port": ANOTHER_ACCOUNT, "extra": ((b"via", TURN_HOST_VIA.encode()),)},
    ],
    ids=[
        "relay",
        "relay that claims to be the turn host",
        "another account",
        "another account that claims to be the turn host",
    ],
)
async def test_guesses_of_others_on_this_computer_leave_the_person_alone(
    guard: ss.SurfaceSecurity, monkeypatch: pytest.MonkeyPatch, lock: bool, guesser: dict[str, Any]
) -> None:
    monkeypatch.setattr(ss, "_BROWSER_LOGIN_REQUIRED", lock)
    extra, port = guesser.get("extra", ()), guesser.get("port", 5000)
    statuses = [
        await _call(
            guard, "POST", "/api/x", headers=(*_bearer(f"w{i}")["headers"], *extra), port=port
        )
        for i in range(25)
    ]
    assert statuses == [401] * 20 + [429] * 5
    assert await _call(guard, "POST", "/api/x", **_bearer(KEY)) == 200
    # The app's own proxy for coding threads names itself.
    through_turn_host = (*_bearer(KEY)["headers"], (b"via", TURN_HOST_VIA.encode()))
    assert await _call(guard, "POST", "/api/x", headers=through_turn_host) == 200


@pytest.mark.parametrize("name", ["10.9.0.{}", "turn host"])
async def test_a_changing_forwarded_address_is_no_way_around_the_limit(
    guard: ss.SurfaceSecurity, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    monkeypatch.setattr(ss, "_BROWSER_LOGIN_REQUIRED", True)
    # What uvicorn does by default for a caller on this computer.
    served = ProxyHeadersMiddleware(guard, trusted_hosts="127.0.0.1")
    statuses = []
    for i in range(300):
        named = (b"x-forwarded-for", name.format(i).encode())
        call = {"headers": (*_bearer("same" if i % 2 else f"w{i}")["headers"], named)}
        statuses.append(await _call(served, "GET", "/api/x", port=ANOTHER_ACCOUNT, **call))
    assert statuses.count(401) <= 200
    assert statuses[-1] == 429
    # A caller nobody relays is not one of them.
    for call in (_bearer(KEY), {**_bearer(KEY), **REMOTE}):
        assert await _call(guard, "GET", "/api/x", **call) == 200
    through_turn_host = (*_bearer(KEY)["headers"], (b"via", TURN_HOST_VIA.encode()))
    assert await _call(guard, "GET", "/api/x", headers=through_turn_host) == 200


async def test_guesses_of_strangers_leave_random_tokens_alone(
    guard: ss.SurfaceSecurity, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(ss, "_BROWSER_LOGIN_REQUIRED", True)
    phones, clients = devices.MobileDevices(tmp_path / "phones.json"), TokenStore(tmp_path / "mcp")
    monkeypatch.setattr(devices, "get_devices", lambda: phones)
    monkeypatch.setattr(tokens, "store", lambda: clients)
    monkeypatch.setattr(control_key, "get_control_key", lambda: KEY)
    valid = {
        "/api/mobile/app/me": phones.redeem(phones.issue_code()["code"], "Phone")[1],
        "/api/control/mcp/agents": clients.issue(name="Editor")[1],
        "/api/control/mcp": control_key.turn_key(KEY, "chat", "turn"),
        "/api/control/mcp/threads": control_key.turn_key(
            KEY, "thread", control_key.OPENS_AGENTS
        ),
    }
    relay = ((b"x-real-ip", b"203.0.113.9"),)
    for i in range(25):
        guess = (*_bearer(f"w{i}")["headers"], *relay)
        last = await _call(guard, "GET", "/api/mobile/app/me", headers=guess)
    assert last == 429
    for path, token in valid.items():
        known = (*_bearer(token)["headers"], *relay)
        assert await _call(guard, "GET", path, headers=known) == 200
        assert await _call(guard, "GET", "/api/config", headers=known) == 429  # only there
    assert await _call(guard, "GET", "/api/x", headers=(*_bearer(KEY)["headers"], *relay)) == 429


async def test_a_right_key_costs_no_lookup_of_the_callers_account(
    guard: ss.SurfaceSecurity, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ss, "_LAST_SESSION_FAILURE", float("-inf"))
    asked: list[int] = []
    peer_owner.set_resolver(lambda _host, port, *_server: asked.append(port) or "same")
    assert await _call(guard, "GET", "/api/x", **_bearer(KEY)) == 200
    assert asked == []
    assert await _call(guard, "GET", "/api/x", **_bearer("wrong"), **REMOTE) == 401
    assert await _call(guard, "GET", "/api/x", **_bearer(KEY)) == 200
    assert asked


async def test_a_program_that_is_limited_hears_so(
    guard: ss.SurfaceSecurity, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ss, "_BROWSER_LOGIN_REQUIRED", False)
    origin = ((b"origin", b"http://127.0.0.1:47821"),)
    for i in range(20):
        await _call(guard, "POST", "/api/ui/session", body=_guess(f"w{i}"), headers=origin)
    assert await _call(guard, "POST", "/api/x", **_bearer(KEY)) == 429
    assert await _call(guard, "GET", "/api/x", **_bearer(KEY)) == 200  # open to this account


async def test_many_clients_do_not_reset_a_limited_one(
    guard: ss.SurfaceSecurity, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ss, "_SESSION_RATE_MAX_CLIENTS", 4)

    async def guess(client: str, key: str) -> int:
        where = {**REMOTE, "client": client}
        return await _call(guard, "GET", "/api/config", **_bearer(key), **where)

    for i in range(4):
        await guess(f"203.0.113.{i + 20}", "w")
    for i in range(20):
        await guess("203.0.113.9", f"w{i}")
    for i in range(3):
        await guess(f"203.0.113.{i + 30}", "w")
    assert await guess("203.0.113.9", "another") == 429

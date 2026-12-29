"""The https-only redirect guard.

The registry is auto-merged, so a published entry's URL is attacker-chosen and
so is the ``Location`` header of the host it points at. Checking the first URL
is https — which every one of these call sites does — proves nothing about the
second one.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from typing import Any

import httpx
import pytest

from dodaios.core import http_guard
from dodaios.core.http_guard import (
    BlockedDestination,
    InsecureRedirect,
    https_only,
    https_only_async,
    names_public_host,
    no_inward_async,
    public_only_async,
)


def _redirecting(target: str) -> httpx.MockTransport:
    """https://start.example redirects once, to ``target``."""

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == "https://start.example/skill.md":
            return httpx.Response(302, headers={"location": target})
        return httpx.Response(200, text="landed")

    return httpx.MockTransport(handler)


@pytest.mark.parametrize(
    "target",
    [
        "http://127.0.0.1:8765/api/anything",  # the user's own Jarvis
        "http://169.254.169.254/latest/meta-data/",  # cloud metadata
        "http://192.168.1.1/admin",  # the router on the LAN
    ],
)
@pytest.mark.asyncio
async def test_redirect_off_https_is_refused(target: str) -> None:
    async with httpx.AsyncClient(
        transport=_redirecting(target), follow_redirects=True, **https_only_async()
    ) as client:
        with pytest.raises(InsecureRedirect):
            await client.get("https://start.example/skill.md")


@pytest.mark.asyncio
async def test_refusal_is_an_http_error() -> None:
    """Every caller already handles httpx.HTTPError as "the download failed"."""
    async with httpx.AsyncClient(
        transport=_redirecting("http://127.0.0.1:8765/"),
        follow_redirects=True,
        **https_only_async(),
    ) as client:
        with pytest.raises(httpx.HTTPError):
            await client.get("https://start.example/skill.md")


@pytest.mark.asyncio
async def test_https_redirect_still_follows() -> None:
    """A CDN moving a file is the normal case and must keep working."""
    async with httpx.AsyncClient(
        transport=_redirecting("https://cdn.example/skill.md"),
        follow_redirects=True,
        **https_only_async(),
    ) as client:
        resp = await client.get("https://start.example/skill.md")
    assert resp.status_code == 200
    assert resp.text == "landed"


def test_sync_client_guard_refuses_too() -> None:
    with httpx.Client(
        transport=_redirecting("http://127.0.0.1:8765/"),
        follow_redirects=True,
        **https_only(),
    ) as client:
        with pytest.raises(InsecureRedirect):
            client.get("https://start.example/skill.md")


# --------------------------------------------------------------------------
# public_only_async — a user-pasted URL may be http, but never non-public
# --------------------------------------------------------------------------


def _public_redirecting(target: str) -> httpx.MockTransport:
    """http://8.8.8.8 (a literal public address, no DNS) redirects to target."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "8.8.8.8":
            return httpx.Response(302, headers={"location": target})
        return httpx.Response(200, text="landed")

    return httpx.MockTransport(handler)


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:8765/api/anything",
        "http://localhost:8765/api/anything",
        "http://169.254.169.254/latest/meta-data/",
        "http://192.168.1.1/admin",
        "http://[::1]/",
        "http://[::ffff:127.0.0.1]/",
        "http://[::127.0.0.1]/",
        "http://168.63.129.16/",  # the platform endpoint inside every Azure machine
        "http://192.0.0.9/",
        "http://[64:ff9b::a00:5]/",  # NAT64 form of 10.0.0.5
        "http://[64:ff9b::a9fe:a9fe]/",  # NAT64 form of the cloud metadata address
        "http://[2002:7f00:1::]/",
        "http://[fec0::2]/",
    ],
)
@pytest.mark.asyncio
async def test_public_only_refuses_non_public_first_hop(url: str) -> None:
    async with httpx.AsyncClient(
        transport=_public_redirecting("https://1.1.1.1/x"),
        **public_only_async(schemes=("http", "https")),
    ) as client:
        with pytest.raises(BlockedDestination):
            await client.get(url)


@pytest.mark.asyncio
async def test_public_only_refuses_a_redirect_into_the_lan() -> None:
    async with httpx.AsyncClient(
        transport=_public_redirecting("http://10.0.0.5/secret"),
        follow_redirects=True,
        **public_only_async(schemes=("http", "https")),
    ) as client:
        with pytest.raises(httpx.HTTPError):
            await client.get("http://8.8.8.8/skill.md")


@pytest.mark.asyncio
async def test_public_only_follows_a_public_redirect() -> None:
    async with httpx.AsyncClient(
        transport=_public_redirecting("https://1.1.1.1/skill.md"),
        follow_redirects=True,
        **public_only_async(schemes=("http", "https")),
    ) as client:
        resp = await client.get("http://8.8.8.8/skill.md")
    assert resp.text == "landed"


@pytest.mark.asyncio
async def test_public_only_default_is_https_only() -> None:
    async with httpx.AsyncClient(
        transport=_public_redirecting("https://1.1.1.1/x"), **public_only_async()
    ) as client:
        with pytest.raises(BlockedDestination):
            await client.get("http://8.8.8.8/skill.md")


@pytest.mark.parametrize(
    "host",
    ["127.0.0.1", "127.1", "2130706433", "0x7f000001", "0", "10.1", "169.254.43518",
     "::ffff:127.0.0.1", "[::1]", "%31%32%37.0.0.1", "\uff11\uff12\uff17.0.0.1",
     "localhost", "LOCALHOST.", "app.localhost",
     "168.63.129.16", "[64:ff9b::a00:5]", "[2002:7f00:1::]", "[fec0::2]"],
)  # fmt: skip
def test_an_internal_host_is_recognized_however_it_is_written(host: str) -> None:
    assert not names_public_host(host)


@pytest.mark.parametrize("host", ["example.com", "93.184.216.34", "1.example.com", "nas"])
def test_a_name_or_public_address_is_left_to_the_lookup(host: str) -> None:
    assert names_public_host(host)


@pytest.mark.parametrize(
    ("origin", "target", "allowed"),
    [
        ("mcp.example.com", "auth.example.net", True),
        ("mcp.example.com", "inside.example.net", False),
        ("mcp.example.com", "127.1", False),
        ("mcp.example.com", "unknown.example.net", True),  # a proxy may know it
        ("mcp.corp.example", "inside.example.net", True),  # a company's own sign-in server
    ],
)
@pytest.mark.asyncio
async def test_only_a_server_inside_may_name_a_host_inside(
    monkeypatch: pytest.MonkeyPatch, origin: str, target: str, allowed: bool
) -> None:
    known = {"inside.example.net": "10.0.0.5", "mcp.corp.example": "10.0.0.4"}

    def resolve(host, port, *_a, **_k):
        if host == "unknown.example.net":
            raise socket.gaierror("no such host")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (known.get(host, "93.184.216.34"), 0))]

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    transport = httpx.MockTransport(lambda _request: httpx.Response(200))
    async with httpx.AsyncClient(
        transport=transport, **no_inward_async(f"https://{origin}/mcp")
    ) as client:
        if allowed:
            assert (await client.get(f"https://{target}/token")).status_code == 200
        else:
            with pytest.raises(BlockedDestination):
                await client.get(f"https://{target}/token")


@pytest.mark.asyncio
async def test_public_only_reaches_a_public_site_through_dns64() -> None:
    """An IPv6-only network answers this form for every IPv4 site."""
    async with httpx.AsyncClient(
        transport=_public_redirecting("https://[64:ff9b::101:101]/skill.md"),
        follow_redirects=True,
        **public_only_async(schemes=("http", "https")),
    ) as client:
        assert (await client.get("http://8.8.8.8/skill.md")).text == "landed"


@pytest.mark.parametrize(
    "guard",
    [public_only_async(schemes=("http", "https")), no_inward_async("https://mcp.example.com/mcp")],
    ids=["public-only", "no-inward"],
)
@pytest.mark.parametrize("inside", ["127.0.0.1", "192.168.7.7", "169.254.169.254"])
@pytest.mark.asyncio
async def test_a_guard_dials_the_address_it_checked(
    guard: dict[str, Any], inside: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The name server answers the first question public and every later one ``inside``."""
    answers = iter(["8.8.8.8"])
    dialled: list[str] = []

    async def resolve(_loop: Any, _host: Any, port: Any, **_kw: Any) -> list[Any]:
        address = (next(answers, inside), int(port or 0))
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", address)]

    async def connect(_loop: Any, _factory: Any, host: Any = None, *_a: Any, **_kw: Any) -> None:
        dialled.append(host)
        raise ConnectionRefusedError  # nothing leaves the test

    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.lower(), raising=False)
    monkeypatch.setattr(asyncio.base_events.BaseEventLoop, "getaddrinfo", resolve)
    monkeypatch.setattr(asyncio.base_events.BaseEventLoop, "create_connection", connect)
    async with httpx.AsyncClient(**guard) as client:
        # The second one spells the address; it is dialled as it was read, too.
        for host in ("rebind.example.com", "0x08080808"):
            with pytest.raises(httpx.ConnectError):
                await client.get(f"http://{host}/")
    assert dialled == ["8.8.8.8", "8.8.8.8"]


@pytest.mark.asyncio
async def test_the_checked_address_keeps_the_sites_name(monkeypatch: pytest.MonkeyPatch) -> None:
    """The site is still asked under its name, at the address of it that answers, and a
    proxy is dialled as configured."""
    heard: list[str] = []

    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            heard.append((await reader.readuntil(b"\r\n\r\n")).decode())
        except asyncio.IncompleteReadError:  # only asked whether somebody is there
            return writer.close()
        writer.write(b"HTTP/1.1 200 OK\r\ncontent-length: 2\r\nconnection: close\r\n\r\nhi")
        await writer.drain()
        writer.close()

    async def resolve(_loop: Any, _host: Any, port: Any, **_kw: Any) -> list[Any]:
        dead = ("127.0.0.2", "127.0.0.3")
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, int(port or 0)))
            for address in (*dead, "127.0.0.1")
        ]

    monkeypatch.setattr(http_guard, "_is_public_ip", lambda v: bool(ipaddress.ip_address(v)))
    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    monkeypatch.setattr(asyncio.base_events.BaseEventLoop, "getaddrinfo", resolve)
    guard = public_only_async(schemes=("http", "https"))
    try:
        async with httpx.AsyncClient(trust_env=False, **guard) as client:
            answer = await client.get(f"http://site.example.com:{port}/a")
        async with httpx.AsyncClient(proxy=f"http://127.0.0.1:{port}", **guard) as client:
            await client.get("http://site.example.com/b")
    finally:
        server.close()
    assert (answer.text, answer.url.host) == ("hi", "site.example.com")
    assert f"Host: site.example.com:{port}" in heard[0]
    assert heard[1].startswith("GET http://site.example.com/b ")

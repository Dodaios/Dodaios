"""Keep an https-only download https-only, redirect after redirect.

Several places fetch a URL that came from the community registry: the index
itself, a skill's ``SKILL.md``, a plugin's files. Each of them checks the URL
is ``https://`` before fetching, and each says why in a comment — the fetch
runs on the user's machine, so a plaintext or internal address would let a
published entry aim the backend at the loopback API, the router's admin page,
or a cloud metadata endpoint.

That check covers the FIRST url only. With ``follow_redirects=True`` the
server on the other end picks the next one, and a publisher who controls
``https://their-host/skill.md`` controls its ``Location`` header too. So the
guard has to travel with the request rather than stand in front of it.

Usage — one keyword argument on the client::

    async with httpx.AsyncClient(follow_redirects=True, **https_only_async()) as c:
        resp = await c.get(url)

    with httpx.Client(follow_redirects=True, **https_only()) as c:
        resp = c.get(url)

A redirect to anything but https raises :class:`InsecureRedirect`, which is an
``httpx.HTTPError`` — the exception every one of these call sites already
handles as "the download failed".
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
import unicodedata
from asyncio.staggered import staggered_race
from functools import partial
from typing import Any, Final
from urllib.parse import unquote, urlsplit

import httpx

__all__ = [
    "LOCAL_TLDS",
    "BlockedDestination",
    "InsecureRedirect",
    "host_address",
    "https_only",
    "https_only_async",
    "is_public_address",
    "names_public_host",
    "no_inward_async",
    "public_only_async",
]


class InsecureRedirect(httpx.HTTPError):
    """A redirect tried to leave https.

    Subclasses ``httpx.HTTPError`` on purpose: every download this guards is
    already wrapped in ``except httpx.HTTPError``, so a refused redirect
    surfaces as the ordinary "could not fetch" the caller knows how to report.
    """


def _check(response: httpx.Response) -> None:
    if not response.has_redirect_location:
        return
    location = response.headers.get("location")
    if not location:
        return
    # Resolved against the current URL: a relative Location keeps the scheme it
    # already had, and only an absolute one can change it.
    target = response.url.join(location)
    if target.scheme != "https":
        raise InsecureRedirect(f"refusing a non-https redirect from {response.url} to {target}")


async def _check_async(response: httpx.Response) -> None:
    _check(response)


def https_only() -> dict[str, Any]:
    """Client kwargs that refuse any redirect leaving https (sync client)."""
    return {"event_hooks": {"response": [_check]}}


def https_only_async() -> dict[str, Any]:
    """The same, for ``httpx.AsyncClient`` — its hooks must be awaitable."""
    return {"event_hooks": {"response": [_check_async]}}


# ---------------------------------------------------------------------------
# Public-destination guard: for a URL the USER pasted (not a registry entry),
# plain http is fine, but the fetch runs server-side, so it must never reach
# the loopback API, the LAN, or a cloud metadata endpoint. It runs as a
# REQUEST hook, so every redirect hop is checked before it is sent.
# ---------------------------------------------------------------------------


class BlockedDestination(httpx.HTTPError):
    """The request targeted a non-public address or a disallowed scheme.

    An ``httpx.HTTPError`` for the same reason as :class:`InsecureRedirect`:
    call sites already report that as "the download failed".
    """


def _plain_host(host: str) -> str:
    """``host`` as a browser or a resolver reads it: decoded, one dot, no last dot."""
    plain = unicodedata.normalize("NFKC", unquote(host)).replace("\u3002", ".")
    return plain.strip("[]").rstrip(".").lower()


def host_address(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """The IP address ``host`` spells, in any form a connection accepts.

    ``127.1``, ``2130706433`` and ``0x7f000001`` are all 127.0.0.1. ``None`` means
    the host is a name, which only a lookup can judge.
    """
    plain = _plain_host(host).split("%", 1)[0]  # drop an IPv6 zone id
    try:
        ip = ipaddress.ip_address(plain)
    except ValueError:  # a name, or one of the short IPv4 forms
        try:
            ip = ipaddress.ip_address(socket.inet_aton(plain))
        except (OSError, ValueError):  # not an address in any form: a name
            return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


#: IPv6 forms around an IPv4 address: mapped, the old compatible form, and what
#: DNS64 answers for every IPv4 site on an IPv6-only network. The IPv4 one decides.
_IPV4_INSIDE = tuple(
    ipaddress.IPv6Network(net) for net in ("::ffff:0:0/96", "::/96", "64:ff9b::/96")
)
#: ``is_global`` in some Python version, yet answered by the local network, the
#: machine's own gateway or, for the /32, the host of a cloud machine.
_NOT_PUBLIC = tuple(
    ipaddress.ip_network(net)
    for net in (
        "168.63.129.16/32",
        "192.0.0.0/24",
        "192.88.99.0/24",
        "::ffff:0:0:0/96",
        "64:ff9b:1::/48",
        "2002::/16",
        "fec0::/10",
    )
)


def is_public_address(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """The one rule for what is on the public internet."""
    if any(ip in net for net in _IPV4_INSIDE):
        ip = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    return ip.is_global and not ip.is_multicast and not any(ip in net for net in _NOT_PUBLIC)


async def _first_to_answer(addresses: list[str], info: dict[str, Any]) -> str:
    """The address to dial. A client that is handed a name tries every address of it,
    each a little after the one before; one that is handed an address knows only that.
    """
    if len(addresses) == 1:
        return addresses[0]

    async def _knock(address: str) -> str:
        _, writer = await asyncio.open_connection(address, info["port"])
        writer.close()
        return address

    race = staggered_race([partial(_knock, address) for address in addresses], 0.25)
    try:
        winner, _, _ = await asyncio.wait_for(race, info["timeout"])
    except TimeoutError as exc:
        raise httpx.ConnectTimeout("no address of the site answered") from exc
    return winner or addresses[0]


def _dial_checked(request: httpx.Request, addresses: list[str]) -> None:
    """Make the connection for ``request`` go to ``addresses`` instead of a second lookup.

    A name server that answers differently the second time would pick the address
    otherwise. Host header and certificate check keep the name. ``trace`` is the hook
    httpcore calls with the arguments it connects with; a connection to a proxy names
    the proxy's host and is left alone. Unlike a transport of our own this works with
    the caller's transport and the system's proxy settings.
    """
    host = request.url.raw_host.decode("ascii")

    async def _trace(event: str, info: dict[str, Any]) -> None:
        if event == "connection.connect_tcp.started" and info.get("host") == host:
            info["host"] = await _first_to_answer(addresses, info)

    request.extensions["trace"] = _trace


def names_public_host(host: str) -> bool:
    """False when the text of ``host`` alone says it is not on the public internet."""
    ip = host_address(host)
    if ip is not None:
        return is_public_address(ip)
    plain = _plain_host(host)
    return bool(plain) and plain != "localhost" and not plain.endswith(".localhost")


def _is_public_ip(value: str) -> bool:
    ip = host_address(value)
    if ip is None:
        raise ValueError(f"{value!r} is not an IP address")
    return is_public_address(ip)


async def _addresses(host: str, port: int | None = None) -> list[str]:
    """The address ``host`` spells, or every address its name resolves to."""
    if (ip := host_address(host)) is not None:
        return [str(ip)]
    infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(str(info[4][0]) for info in infos))


#: TLDs of a local network or of no DNS at all. Asking for such a name already
#: tells the name server what is looked for, and a page that names one learns from
#: the time it takes whether it exists.
LOCAL_TLDS: Final[frozenset[str]] = frozenset(
    "alt corp home internal intranet lan local localdomain localhost onion private".split()
)


async def _check_public_request(request: httpx.Request, schemes: frozenset[str]) -> None:
    url = request.url
    if url.scheme not in schemes:
        raise BlockedDestination(f"refusing a {url.scheme!r} URL")
    host = url.host
    if not host:
        raise BlockedDestination("refusing a URL without a host")
    name = _plain_host(host)
    if host_address(host) is None and (
        "." not in name or name.rpartition(".")[2] in LOCAL_TLDS
    ):
        # For the caller the same as a name that public DNS does not know.
        raise BlockedDestination(f"refusing the local name {host}") from OSError("not asked")
    port = url.port or (443 if url.scheme == "https" else 80)
    try:
        addresses = await _addresses(host, port)
    except OSError as exc:
        raise BlockedDestination(f"cannot resolve {host}") from exc
    # Every address must be public: a name that resolves to both a public and a
    # private address is not a public site.
    if not addresses or not all(_is_public_ip(a) for a in addresses):
        raise BlockedDestination(f"refusing {host}: it leads to a non-public address")
    _dial_checked(request, addresses)


def public_only_async(*, schemes: tuple[str, ...] = ("https",)) -> dict[str, Any]:
    """``httpx.AsyncClient`` kwargs that refuse non-public destinations.

    Every request — the first and each redirect hop — must use one of
    ``schemes`` and resolve only to globally routable addresses, and only the
    addresses that were checked are dialled. Behind a proxy the proxy looks the
    name up itself.
    """
    allowed = frozenset(s.lower() for s in schemes)

    async def _hook(request: httpx.Request) -> None:
        await _check_public_request(request, allowed)

    return {"event_hooks": {"request": [_hook]}}


async def _public_addresses(host: str) -> list[str] | None:
    """The addresses of ``host``: none unless all are public, ``None`` if nobody can tell."""
    if not names_public_host(host):
        return []
    try:
        addresses = await _addresses(host)
    except (OSError, UnicodeError):  # behind a proxy the name need not resolve here
        return None
    return addresses if all(_is_public_ip(a) for a in addresses) else []


def no_inward_async(origin: str) -> dict[str, Any]:
    """``httpx.AsyncClient`` kwargs for addresses that the server at ``origin`` named.

    A server on the public internet must not send the app to this computer or the
    local network. A server that is there itself may name its neighbours, as a
    company's sign-in server does. A public address is dialled as it was checked.
    """
    home = urlsplit(origin).hostname or ""

    async def _hook(request: httpx.Request) -> None:
        host = request.url.host
        if _plain_host(host) == _plain_host(home):
            return
        if addresses := await _public_addresses(host):
            _dial_checked(request, addresses)
        elif addresses == [] and await _public_addresses(home) != []:
            raise BlockedDestination(f"refusing {host}: {home} may not name a non-public address")

    return {"event_hooks": {"request": [_hook]}}

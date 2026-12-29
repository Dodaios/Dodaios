"""The managed browser's request check: public websites only.

Every request the browser sends is checked before it leaves: only http and
https, a page only on a site the agent may open, and no address inside this
computer or its network unless the agent was given that host by name.

The check listens on one CDP session of the whole browser (``Fetch``), not on
Playwright's ``route``. Routing switches the browser's HTTP cache off, so
every visit loaded every file of a page again, and it never shows a redirect
to its handler: a site that redirected into the local network was let
through. Here each hop of a redirect is a request of its own, and the cache
stays on (what the cache answers was checked when it was fetched).

``Fetch`` never reports a WebSocket, and Chrome looks a name up again after the
check, so a name that changes its answer could still lead into the local
network. The browser therefore connects through :meth:`RequestGuard.serve`, a
small proxy on this computer that looks the name up once, checks the answer and
connects to exactly that address. A computer that already uses a proxy keeps
its own: there the names are looked up by that proxy.

Standalone like the worker that loads it: no Dodaios imports.
"""

from __future__ import annotations

import asyncio
import ctypes
import ipaddress
import logging
import re
import socket
import subprocess
import sys
import urllib.request
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPException
from typing import Any
from urllib.parse import urlsplit

log = logging.getLogger(__name__)
#: Name lookups that may run at once. A name that never answers (a blocked
#: tracker) holds its thread for the resolver's whole timeout; the lookups for
#: the page's own files must not wait behind it.
LOOKUP_THREADS = 32
#: What a refused request looks like to the page: the same failure Playwright's
#: ``route.abort()`` produced (``net::ERR_FAILED``).
REFUSAL = "Failed"
#: Dark-web names and the gateways that open them from a normal browser: the two
#: lists of ``safety/action_policy.host_risk``, letter for letter (this file imports
#: no app code). Here they also hold for a link and for each hop of a redirect.
_DARK_TLDS = (".onion", ".i2p", ".loki", ".bit")
_DARK_GATEWAYS = re.compile(
    r"(^|\.)(onion\.(ws|ly|to|pet|re|cab|city|direct|sh|dog|link|moe|si|ink|foundation|"
    r"casa|top|in\.net|lu|pw|rip|guide|plus|nu|glass|sx)|tor2web\.[\w.]+|"
    r"torproject-gateway\.\w+|i2p\.(to|us|me|in|mooo\.com|tin0\.de)|"
    r"([a-z2-7]{16}|[a-z2-7]{56})\.onion\.[\w.-]+|[a-z2-7]{52}\.b32\.i2p\.[\w.-]+|"
    r"darknetlive\.com|dark\.fail)$",
    re.I,
)


def named_hosts(allowed_domains: Iterable[Any]) -> set[tuple[str, int | None]]:
    """Hosts the agent was given by name; they may lie inside the local network.

    Each is ``(host, port)``: the host in lower case, the port when the grant
    names one (``localhost:3000``), else ``None`` for any port. Read the way
    ``window_actions.navigation_allowed`` reads the same grants, so a page the
    agent may open is never refused here for its port or its capitals.
    """
    named: set[tuple[str, int | None]] = set()
    for pattern in allowed_domains:
        address = str(pattern).split("://")[-1]
        if "*" in address:
            continue
        try:
            target = urlsplit("https://" + address)
            host, port = (target.hostname or "").lower(), target.port
        except ValueError:
            # A grant that cannot be read names no host; the request check stays closed.
            log.warning("Browser grant %r names no readable host; it is ignored", pattern)
            continue
        if host:
            named.add((host, port))
    return named


_DEFAULT_PORTS = {"http": 80, "https": 443}
#: How long one address of a name may take to answer, and how long it has before
#: the next one is tried beside it (a name often lists an address that is dead here).
CONNECT_TIMEOUT_S = 5.0
NEXT_ADDRESS_S = 0.25


#: Where Chrome looks for the proxy script of a network that names none over DHCP.
_NETWORK_SCRIPT = "http://wpad/wpad.dat"


class _WindowsProxy(ctypes.Structure):
    """``WINHTTP_CURRENT_USER_IE_PROXY_CONFIG``, the proxy settings Chrome reads."""

    _fields_ = (
        ("searches", ctypes.c_int), ("script", ctypes.c_wchar_p),
        ("proxy", ctypes.c_wchar_p), ("bypass", ctypes.c_wchar_p),
    )


def _has_script(address: str) -> bool:
    """Whether a proxy script is there. Chrome does without one that is not."""
    direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with direct.open(address, timeout=CONNECT_TIMEOUT_S) as answer:
            return b"FindProxyForURL" in answer.read(1 << 20)
    except (OSError, ValueError, HTTPException):
        log.debug("No proxy script at %s", address)
        return False


def computer_uses_a_proxy() -> bool:
    """Whether Chrome reaches the web through a proxy of this computer, decided as it does.

    That something answers to the name ``wpad`` is no proxy, nor is a setting
    whose script is gone: Chrome connects directly then, and has to be checked.
    """
    if urllib.request.getproxies():
        return True
    if sys.platform == "win32":
        winhttp = ctypes.WinDLL("winhttp")
        found, offered = _WindowsProxy(), ctypes.c_wchar_p()
        if not winhttp.WinHttpGetIEProxyConfigForCurrentUser(ctypes.byref(found)):
            return False
        scripts = [found.script]
        if found.searches:
            winhttp.WinHttpDetectAutoProxyConfigUrl(1, ctypes.byref(offered))  # 1: over DHCP
            scripts += [offered.value, _NETWORK_SCRIPT]
        return bool(found.proxy) or any(_has_script(script) for script in scripts if script)
    if sys.platform == "darwin":
        try:
            shown = subprocess.run(  # noqa: S603
                ["/usr/sbin/scutil", "--proxy"], capture_output=True, encoding="utf-8",
                errors="replace", timeout=5, check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ).stdout
        except (OSError, subprocess.SubprocessError):
            log.warning("The proxy settings could not be read", exc_info=True)
            return True
        if re.search(r"ProxyAutoConfigEnable\s*:\s*1", shown):
            return True
        searches = re.search(r"ProxyAutoDiscoveryEnable\s*:\s*1", shown)
        return bool(searches) and _has_script(_NETWORK_SCRIPT)
    return False


class RequestGuard:
    """Decides for each request of the browser whether it may leave."""

    def __init__(
        self,
        *,
        allowed_domains: Iterable[Any] = (),
        navigation_allowed: Callable[[str], bool] = lambda _url: True,
    ) -> None:
        self.named_hosts = named_hosts(allowed_domains)
        self.navigation_allowed = navigation_allowed
        self.session: Any = None
        self.server: asyncio.Server | None = None
        self.tunnels: set[asyncio.Task] = set()
        self.lookups: dict[str, asyncio.Future[bool]] = {}
        self.answers: set[asyncio.Future] = set()
        self.pool = ThreadPoolExecutor(
            max_workers=LOOKUP_THREADS, thread_name_prefix="browser-lookup"
        )

    async def attach(self, session: Any) -> None:
        """Check every request of the browser this CDP session belongs to."""
        session.on("Fetch.requestPaused", self.paused)
        await session.send(
            "Fetch.enable", {"patterns": [{"urlPattern": "*", "requestStage": "Request"}]}
        )
        self.session = session

    async def serve(self) -> int:
        """Start the proxy the browser connects through; its port on this computer."""
        self.server = await asyncio.start_server(self.tunnel, "127.0.0.1", 0, limit=262144)
        return int(self.server.sockets[0].getsockname()[1])

    async def tunnel(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """Carry one connection of the browser to the address that was checked."""
        task = asyncio.current_task()
        if task is not None:
            self.tunnels.add(task)
            task.add_done_callback(self.tunnels.discard)
        far: asyncio.StreamWriter | None = None
        try:
            head = await reader.readuntil(b"\r\n\r\n")
            line, _, rest = head.partition(b"\r\n")
            method, target, version = line.decode("latin-1").split(" ")
            tunnels = method == "CONNECT"
            parts = urlsplit(f"//{target}" if tunnels else target)
            answer, far = await self.reach(parts.hostname or "", parts.port or 80)
            if tunnels:
                writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
                await asyncio.gather(_pump(reader, far), _pump(answer, writer))
                return
            # One request per connection: the next may be for another site.
            path = parts._replace(scheme="", netloc="").geturl() or "/"
            kept = [
                row for row in rest.split(b"\r\n")
                if not re.match(rb"(proxy-)?connection:", row, re.I)
            ]
            far.write(f"{method} {path} {version}\r\nConnection: close\r\n".encode("latin-1"))
            far.write(b"\r\n".join(kept))
            body = asyncio.ensure_future(_pump(reader, far))
            try:
                await _pump(answer, writer)
            finally:
                body.cancel()
        except (OSError, ValueError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            # Refused, unreachable or closed: the browser shows its own error page.
            log.debug("Browser connection ended", exc_info=True)
        finally:
            for side in (writer, far):
                if side is not None:
                    side.close()

    async def reach(
        self, host: str, port: int
    ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        """Connect to one of the checked addresses of ``host``, or raise ``OSError``."""
        found = await self.addresses(host)
        if not self.granted(host, port) and not _all_public(found):
            raise PermissionError(f"{host} is an address inside this computer or its network")
        failure: BaseException = OSError(f"{host} has no address")
        rest = list(dict.fromkeys(found))
        tries: set[asyncio.Future] = set()
        try:
            while rest or tries:
                if rest:
                    tries.add(asyncio.ensure_future(self.connect(rest.pop(0), port)))
                done, tries = await asyncio.wait(
                    tries, timeout=NEXT_ADDRESS_S if rest else None,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                made = [one.result() for one in done if one.exception() is None]
                for _, extra in made[1:]:
                    extra.close()
                if made:
                    return made[0]
                failure = next((one.exception() for one in done), None) or failure
        finally:
            for one in tries:
                one.cancel()
        raise failure

    @staticmethod
    async def connect(address: str, port: int) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        async with asyncio.timeout(CONNECT_TIMEOUT_S):
            return await asyncio.open_connection(address, port)

    def close(self) -> None:
        if self.server is not None:
            self.server.close()
        for answer in [*self.answers, *self.tunnels]:
            answer.cancel()
        self.pool.shutdown(wait=False, cancel_futures=True)

    def paused(self, event: dict) -> None:
        answer = asyncio.ensure_future(self.answer(event))
        self.answers.add(answer)
        answer.add_done_callback(self.answers.discard)

    async def answer(self, event: dict) -> None:
        request_id = event.get("requestId")
        try:
            request = event.get("request") or {}
            allowed = await self.permits(
                str(request.get("url") or ""), navigation=event.get("resourceType") == "Document"
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            # A fault of the check must never let a request through.
            log.warning("Browser request check failed; the request is refused", exc_info=True)
            allowed = False
        try:
            if allowed:
                await self.session.send("Fetch.continueRequest", {"requestId": request_id})
            else:
                await self.session.send(
                    "Fetch.failRequest", {"requestId": request_id, "errorReason": REFUSAL}
                )
        except asyncio.CancelledError:
            raise
        except Exception:
            # The page went away while its request waited; nothing is left to answer.
            log.debug("Browser request was gone before its answer", exc_info=True)

    async def permits(self, url: str, *, navigation: bool) -> bool:
        """Whether this request may leave the browser."""
        try:
            parsed = urlsplit(url)
            host = parsed.hostname or ""
            parsed.port  # noqa: B018 — reading it is the check: a port out of range raises
        except ValueError:
            # An address that cannot be read is denied at the network boundary.
            return False
        if parsed.scheme not in {"http", "https"}:
            return False
        name = host.rstrip(".")
        if name.endswith(_DARK_TLDS) or _DARK_GATEWAYS.search(name):
            return False
        if navigation and not self.navigation_allowed(url):
            return False
        if self.granted(host, parsed.port or _DEFAULT_PORTS[parsed.scheme]):
            return True
        return await self.public(host)

    def granted(self, host: str, port: int) -> bool:
        """Whether the agent was given this host by name."""
        return any(
            host.lower() == named and named_port in (None, port)
            for named, named_port in self.named_hosts
        )

    async def public(self, host: str) -> bool:
        """Whether every address of ``host`` is on the public internet.

        Requests waiting for the same name share one lookup. Nothing is kept
        after it: the next request asks the resolver again, which keeps its
        own cache for as long as the name's owner allows.
        """
        lookup = self.lookups.get(host)
        if lookup is None:
            lookup = asyncio.ensure_future(self.resolve(host))
            self.lookups[host] = lookup
            lookup.add_done_callback(lambda _done: self.lookups.pop(host, None))
        return await asyncio.shield(lookup)

    async def resolve(self, host: str) -> bool:
        try:
            return _all_public(await self.addresses(host))
        except (OSError, ValueError):
            # An unresolved or invalid destination is denied at the network boundary.
            return False

    async def addresses(self, host: str) -> list[str]:
        found = await asyncio.get_running_loop().run_in_executor(
            self.pool, lambda: socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
        )
        return [str(address[4][0]) for address in found]


def _all_public(addresses: list[str]) -> bool:
    return bool(addresses) and all(ipaddress.ip_address(one).is_global for one in addresses)


async def _pump(source: asyncio.StreamReader, sink: asyncio.StreamWriter) -> None:
    """Carry one direction of a connection until it ends, and pass the end on."""
    while data := await source.read(65536):
        sink.write(data)
        await sink.drain()
    if sink.can_write_eof():
        sink.write_eof()

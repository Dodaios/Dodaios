"""Shared plumbing of the pollers: one authenticated GET with refresh, rate limits and errors.

Producers are plain provider API reads over the owner's existing connection
(the plugin token store). They never call a model and never use an API key.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from email.utils import getaddresses
from typing import Any, Final, Protocol

from dodaios.core.branding import HTTP_USER_AGENT

from ..event import TriggerEvent

log = logging.getLogger(__name__)

REQUEST_TIMEOUT_S = 20.0


class NotConnected(Exception):
    """No usable connection: never connected, or the grant needs a reconnect."""


class AuthError(Exception):
    """The provider refused the token even after one refresh."""


class RateLimited(Exception):
    def __init__(self, retry_after_s: float) -> None:
        super().__init__(f"rate limited for {retry_after_s:.0f}s")
        self.retry_after_s = retry_after_s


class ProviderError(Exception):
    """An unexpected provider answer (5xx, a status the poller does not expect)."""


@dataclass(slots=True)
class Poll:
    """What one poll found and where the next one starts."""

    events: list[TriggerEvent] = field(default_factory=list)
    cursor: dict[str, Any] = field(default_factory=dict)
    #: The provider asked for a longer pause (GitHub's poll interval header).
    min_interval_s: float = 0.0


class Producer(Protocol):
    id: str
    source: str

    async def connected(self) -> bool: ...
    async def poll(self, cursor: dict[str, Any], now: float) -> Poll: ...


TokenSource = Callable[[], Awaitable[Any | None]]
Refresher = Callable[[str | None], Awaitable[bool]]


async def default_tokens(plugin_id: str) -> Any | None:
    from dodaios.marketplace.token_store import TokenStore

    return await asyncio.to_thread(TokenStore().load, plugin_id)


async def default_refresh(plugin_id: str, observed: str | None) -> bool:
    from dodaios.marketplace.connect_helpers import build_handler_from_catalog
    from dodaios.marketplace.refresh_scheduler import refresh_plugin_token
    from dodaios.marketplace.token_store import TokenStore

    attempt = await refresh_plugin_token(
        plugin_id, TokenStore(), build_handler_from_catalog, force=True,
        observed_access_token=observed,
    )
    return bool(attempt.usable)


class Api:
    """GET requests as the owner, through the connection the plugin already holds."""

    def __init__(
        self,
        plugin_id: str,
        *,
        transport: Any | None = None,
        tokens: TokenSource | None = None,
        refresh: Refresher | None = None,
    ) -> None:
        from dodaios.core.http_pool import HttpClientPool

        self.plugin_id = plugin_id
        self._tokens = tokens or (lambda: default_tokens(plugin_id))
        self._refresh = refresh or (lambda observed: default_refresh(plugin_id, observed))
        self._pool = HttpClientPool(timeout_s=REQUEST_TIMEOUT_S, transport=transport)

    async def connected(self) -> bool:
        try:
            tokens = await self._tokens()
        except Exception:  # noqa: BLE001 - an unreadable store counts as not connected
            log.debug("lead triggers: token store unreadable", exc_info=True)
            return False
        usable = tokens is not None and not getattr(tokens, "needs_reauth", False)
        return usable and bool(tokens.access)  # type: ignore[union-attr]

    async def _headers(self, extra: dict[str, str] | None) -> tuple[dict[str, str], str]:
        tokens = await self._tokens()
        if tokens is None or getattr(tokens, "needs_reauth", False) or not tokens.access:
            raise NotConnected(self.plugin_id)
        headers = {"Authorization": f"Bearer {tokens.access}", "User-Agent": HTTP_USER_AGENT}
        headers.update(extra or {})
        return headers, str(tokens.access)

    async def get(
        self, url: str, params: dict[str, Any] | None = None, headers: dict[str, str] | None = None
    ) -> Any:
        """The response, for any status the poller can read (2xx, 304, 404, 410).

        A 401 refreshes the token once and retries; a refused refresh is an
        :class:`AuthError`. A 429 (or a spent 403 quota) is :class:`RateLimited`,
        other failures :class:`ProviderError`.
        """
        for attempt in (0, 1):
            auth, observed = await self._headers(headers)
            response = await self._pool.client().get(url, params=params, headers=auth)
            if response.status_code == 401:
                if attempt == 1 or not await self._try_refresh(observed):
                    raise AuthError(self.plugin_id)
                continue
            break
        status = response.status_code
        if status == 429 or (status == 403 and _quota_spent(response)):
            raise RateLimited(_retry_after(response))
        if status >= 500 or status in (400, 403):
            raise ProviderError(f"{self.plugin_id}: HTTP {status}")
        return response

    async def _try_refresh(self, observed: str) -> bool:
        try:
            return bool(await self._refresh(observed))
        except Exception:  # noqa: BLE001 - a failed refresh is an auth error, not a crash
            log.debug("lead triggers: token refresh failed", exc_info=True)
            return False


def _quota_spent(response: Any) -> bool:
    return response.headers.get("x-ratelimit-remaining") == "0" or "Retry-After" in response.headers


def _retry_after(response: Any) -> float:
    raw = response.headers.get("retry-after")
    try:
        return max(1.0, float(raw))
    except (TypeError, ValueError):
        log.debug("lead triggers: no usable Retry-After header")
    reset = response.headers.get("x-ratelimit-reset")
    try:
        return max(1.0, float(reset) - time.time())
    except (TypeError, ValueError):
        log.debug("lead triggers: no usable rate-limit reset header")
        return 60.0


_ADDRESS = re.compile(r"[^\s@<>,;()\"]+@[^\s@<>,;()\"]+")


def address_of(value: str) -> str:
    """``Name <a@b.c>`` to ``a@b.c`` (lowercase); empty when it does not name exactly one."""
    found = [address for _name, address in getaddresses([value or ""])]
    return found[0].lower() if len(found) == 1 and _ADDRESS.fullmatch(found[0]) else ""


def addresses_in(value: str) -> set[str]:
    """Every address a header such as ``To`` names, lowercase."""
    return set(_ADDRESS.findall((value or "").lower()))


#: Where each check of ``Authentication-Results`` names the domain it vouches for.
_VOUCHES: Final[dict[str, tuple[str, ...]]] = {
    "dmarc": ("header.from",), "dkim": ("header.i", "header.d"), "spf": ("smtp.mailfrom",),
}


def _plain(header: str) -> str:
    """The header without its comments, each quoted text as one opaque word (``??``).

    Empty when it does not read plainly: a quote or a backslash inside a comment, or an end
    that is missing, could hide where a made-up result stands.
    """
    out: list[str] = []
    depth, quoted = 0, False
    for char in header:
        if char == "\\" or (char == '"' and depth) or (char == ")" and not depth and not quoted):
            return ""
        if char == '"':
            quoted = not quoted
            out.append("?")
        elif char in "()" and not quoted:
            depth += 1 if char == "(" else -1
            out.append(" ")
        elif not depth and not quoted:
            out.append(char)
    return "" if depth or quoted else "".join(out)


def sender_verified(authentication_results: str, sender: str) -> bool:
    """Whether Gmail's own check says that ``sender``'s domain sent the message.

    DMARC decides when it has a result; without one, a passing DKIM or SPF check of the same
    domain does. Anything that does not read plainly counts as not verified.
    """
    domain, plain = sender.rpartition("@")[2], _plain(authentication_results.lower())
    server, *results = plain.split(";")
    if not domain or server.split()[:1] != ["mx.google.com"]:
        return False
    passed: dict[str, list[bool]] = {}
    for result in results:
        method, *properties = result.split() or [""]
        name, _, verdict = method.partition("=")
        vouched = [
            given.rpartition("@")[2]
            for key, _, given in (entry.partition("=") for entry in properties)
            if key in _VOUCHES.get(name, ())
        ]
        passed.setdefault(name, []).append(verdict == "pass" and any(
            "." in v and (domain == v or domain.endswith(f".{v}")) for v in vouched
        ))
    if "dmarc" in passed:
        return all(passed["dmarc"])
    return any(passed.get("dkim", []) + passed.get("spf", []))

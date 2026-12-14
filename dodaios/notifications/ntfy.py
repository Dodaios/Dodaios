"""Opt-in ntfy push notifications for long-running turns.

Features:
* Strict SSRF-safe URL validation (``http://`` or ``https://`` only, non-empty
  topic path, rejects credentials in URL and link-local/metadata/private IPs
  unless explicitly allowed).
* Optional bearer token retrieved exclusively through ``get_secret`` (never
  hardcoded or stored in config files).
* Minimum turn duration threshold so quick turns never spam notifications.
* Graceful, non-blocking failure with ``log.warning`` (never breaks a turn).
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import socket
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Any

from dodaios.core.config import get_secret

if TYPE_CHECKING:
    from dodaios.core.config import JarvisConfig

log = logging.getLogger(__name__)

DEFAULT_MIN_DURATION_S = 30.0
DEFAULT_TIMEOUT_S = 5.0
NTFY_SECRET_KEY = "ntfy_token"  # noqa: S105 — keyring slot name, not a secret value
NTFY_ENV_FALLBACK = "NTFY_TOKEN"


class NtfyValidationError(ValueError):
    """Raised when an ntfy topic URL fails SSRF / scheme validation."""


def _is_blocked_ip(raw_ip: str, *, allow_private: bool) -> bool:
    try:
        addr = ipaddress.ip_address(raw_ip)
    except ValueError:
        log.debug("ntfy: %r is a hostname, not a literal IP", raw_ip)
        return False
    # Always block cloud metadata / link-local / unspecified / multicast ranges.
    if addr.is_link_local or addr.is_unspecified or addr.is_multicast:
        return True
    if not allow_private and (addr.is_private or addr.is_loopback or addr.is_reserved):
        return True
    return False


def validate_ntfy_url(
    url: str,
    *,
    allow_private: bool = False,
    resolve_host: Callable[[str], list[str]] | None = None,
) -> str:
    """Validate an ntfy topic URL against SSRF and scheme smuggling.

    Returns the normalized URL string on success, or raises
    :class:`NtfyValidationError`.
    """
    cleaned = (url or "").strip()
    if not cleaned:
        raise NtfyValidationError("ntfy topic_url is empty")
    parsed = urllib.parse.urlsplit(cleaned)
    if parsed.scheme.lower() not in ("http", "https"):
        raise NtfyValidationError(f"ntfy URL scheme must be http or https, got {parsed.scheme!r}")
    if parsed.username or parsed.password:
        raise NtfyValidationError("ntfy URL must not embed credentials; store token via get_secret")
    host = (parsed.hostname or "").strip().lower()
    if not host:
        raise NtfyValidationError("ntfy URL is missing a hostname")
    if not parsed.path or parsed.path.strip("/") == "":
        raise NtfyValidationError("ntfy URL must include a non-empty topic path")

    if not allow_private and host in ("localhost", "localhost.localdomain"):
        raise NtfyValidationError("ntfy URL host points to loopback (blocked by SSRF guard)")

    if _is_blocked_ip(host, allow_private=allow_private):
        raise NtfyValidationError(f"ntfy URL IP {host!r} is blocked by SSRF guard")

    if resolve_host is not None:
        for ip_str in resolve_host(host):
            if _is_blocked_ip(ip_str, allow_private=allow_private):
                raise NtfyValidationError(
                    f"ntfy URL host {host!r} resolved to blocked IP {ip_str!r}"
                )
    return cleaned


def _resolve_host_ips(host: str) -> list[str]:
    """Resolve ``host`` to IP addresses for SSRF checks; returns ``[]`` on DNS miss."""
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError as exc:
        log.debug("ntfy: DNS lookup skipped/failed for %s: %s", host, exc)
        return []
    return list({info[4][0] for info in infos if info[4]})


class NtfyNotifier:
    """Lightweight opt-in ntfy push client."""

    def __init__(
        self,
        *,
        enabled: bool = False,
        topic_url: str = "",
        min_duration_s: float = DEFAULT_MIN_DURATION_S,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        allow_private: bool = False,
        secret_getter: Callable[[str, str | None], str | None] = get_secret,
        opener: Callable[..., Any] | None = None,
        resolve_host: Callable[[str], list[str]] | None = _resolve_host_ips,
    ) -> None:
        self.enabled = bool(enabled)
        self.topic_url = (topic_url or "").strip()
        self.min_duration_s = max(0.0, float(min_duration_s))
        self.timeout_s = max(0.5, float(timeout_s))
        self.allow_private = bool(allow_private)
        self._secret_getter = secret_getter
        self._opener = opener or urllib.request.urlopen
        self._resolve_host = resolve_host

    @classmethod
    def from_config(
        cls,
        cfg: JarvisConfig,
        *,
        allow_private: bool = False,
    ) -> NtfyNotifier:
        """Build an :class:`NtfyNotifier` directly from ``JarvisConfig.ntfy``."""
        section = cfg.ntfy
        return cls(
            enabled=section.enabled,
            topic_url=section.topic_url,
            min_duration_s=section.min_duration_s,
            allow_private=allow_private,
        )

    def should_notify(self, duration_s: float) -> bool:
        """Return ``True`` when notifications are enabled and ``duration_s`` meets the threshold."""
        return self.enabled and bool(self.topic_url) and duration_s >= self.min_duration_s

    def send(
        self,
        *,
        title: str,
        message: str,
        priority: str = "default",
        tags: Sequence[str] = (),
    ) -> bool:
        """Send an ntfy notification synchronously; returns ``True`` on 2xx delivery."""
        if not self.enabled or not self.topic_url:
            return False
        try:
            url = validate_ntfy_url(
                self.topic_url,
                allow_private=self.allow_private,
                resolve_host=self._resolve_host,
            )
        except NtfyValidationError as exc:
            log.warning("ntfy: refused to notify invalid URL: %s", exc)
            return False

        headers: dict[str, str] = {
            "Content-Type": "text/plain; charset=utf-8",
            "Title": (title or "Dodaios").replace("\r", " ").replace("\n", " ")[:180],
            "Priority": priority or "default",
        }
        if tags:
            headers["Tags"] = ",".join(t.strip() for t in tags if t.strip())
        token = self._secret_getter(NTFY_SECRET_KEY, NTFY_ENV_FALLBACK)
        if token:
            headers["Authorization"] = f"Bearer {token.strip()}"

        req = urllib.request.Request(  # noqa: S310 — scheme validated by validate_ntfy_url
            url=url,
            data=(message or "").encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with self._opener(req, timeout=self.timeout_s) as resp:
                status = int(getattr(resp, "status", 200))
                if 200 <= status < 300:
                    return True
                log.warning("ntfy: unexpected HTTP status %d from %s", status, url)
                return False
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            log.warning("ntfy: delivery failed for %s: %s", url, exc)
            return False

    def notify_turn_complete(
        self,
        *,
        title: str,
        message: str,
        duration_s: float,
        priority: str = "default",
        tags: Sequence[str] = (),
    ) -> bool:
        """Notify only if enabled and the turn lasted at least ``min_duration_s``."""
        if not self.should_notify(duration_s):
            return False
        return self.send(title=title, message=message, priority=priority, tags=tags)

    async def notify_turn_complete_async(
        self,
        *,
        title: str,
        message: str,
        duration_s: float,
        priority: str = "default",
        tags: Sequence[str] = (),
    ) -> bool:
        """Non-blocking wrapper executing :meth:`notify_turn_complete` off the event loop."""
        if not self.should_notify(duration_s):
            return False
        return await asyncio.to_thread(
            self.send,
            title=title,
            message=message,
            priority=priority,
            tags=tags,
        )


def notify_long_turn(
    cfg: JarvisConfig,
    *,
    title: str,
    message: str,
    duration_s: float,
    tags: Sequence[str] = (),
) -> bool:
    """Convenience entrypoint reading ``cfg.ntfy`` and notifying long-running turns."""
    notifier = NtfyNotifier.from_config(cfg)
    return notifier.notify_turn_complete(
        title=title,
        message=message,
        duration_s=duration_s,
        tags=tags,
    )


__all__ = [
    "DEFAULT_MIN_DURATION_S",
    "DEFAULT_TIMEOUT_S",
    "NTFY_ENV_FALLBACK",
    "NTFY_SECRET_KEY",
    "NtfyNotifier",
    "NtfyValidationError",
    "notify_long_turn",
    "validate_ntfy_url",
]

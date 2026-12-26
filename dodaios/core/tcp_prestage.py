"""Bare TCP socket pre-connect registry shared between call pre-staging and plugins.

Opens ONLY a bare TCP handshake (zero application bytes, zero TLS/HTTP/WS
traffic, zero billing) to shave one RTT off direct-WebSocket providers while
the browser sets up microphone capture. Skipped automatically when proxy
environment variables are configured.
"""

from __future__ import annotations

import os
import socket
import threading
import time

_PROXY_ENV_VARS = (
    "SOCKS_PROXY",
    "socks_proxy",
    "WSS_PROXY",
    "wss_proxy",
    "HTTPS_PROXY",
    "https_proxy",
    "HTTP_PROXY",
    "http_proxy",
    "ALL_PROXY",
    "all_proxy",
)
_staged_tcp_lock = threading.Lock()
_staged_tcp: dict[tuple[str, int], tuple[float, socket.socket]] = {}
_STAGED_TCP_MAX_AGE_S = 10.0


def has_proxy_env() -> bool:
    """True when an outbound SOCKS/WSS/HTTP/HTTPS/ALL proxy is configured in the environment."""
    return any(os.environ.get(name) for name in _PROXY_ENV_VARS)


def close_socket_quietly(sock: socket.socket | None) -> None:
    """Close a socket without propagating teardown OS errors."""
    if sock is None:
        return
    try:
        sock.close()
    except OSError:  # socket already closed or broken during cleanup
        pass


def open_tcp_socket_sync(host: str, port: int, timeout: float = 5.0) -> socket.socket:
    """Establish a non-blocking bare TCP connection with TCP_NODELAY enabled."""
    # Windows and macOS can supply a proxy without environment variables.
    # Resolve system settings on this worker. A supplied socket would prevent
    # the WebSocket client from applying proxy selection and bypass rules.
    from urllib.request import getproxies

    proxies = getproxies()
    if any(proxies.get(scheme) for scheme in ("wss", "socks", "https")):
        raise OSError("Leave proxy selection to the WebSocket connector")
    sock = socket.create_connection((host, port), timeout=timeout)
    try:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    except OSError:  # platform or socket family lacks TCP_NODELAY; Nagle stays default
        pass
    sock.setblocking(False)
    return sock


def attach_staged_tcp_socket(host: str, port: int, sock: socket.socket) -> None:
    """Register a pre-connected bare TCP socket for an imminent ``open_session``."""
    previous: socket.socket | None = None
    with _staged_tcp_lock:
        entry = _staged_tcp.get((host, port))
        if entry is not None:
            previous = entry[1]
        _staged_tcp[(host, port)] = (time.monotonic(), sock)
    close_socket_quietly(previous)


def claim_staged_tcp_socket(host: str, port: int) -> socket.socket | None:
    """Claim and transfer ownership of a fresh pre-connected TCP socket, if any."""
    with _staged_tcp_lock:
        entry = _staged_tcp.pop((host, port), None)
    if entry is None:
        return None
    created_at, sock = entry
    if time.monotonic() - created_at > _STAGED_TCP_MAX_AGE_S:
        close_socket_quietly(sock)
        return None
    return sock


def clear_staged_tcp_socket(host: str, port: int, sock: socket.socket | None = None) -> None:
    """Close and remove an unclaimed staged TCP socket."""
    removed: socket.socket | None = None
    with _staged_tcp_lock:
        entry = _staged_tcp.get((host, port))
        if entry is not None and (sock is None or entry[1] is sock):
            _staged_tcp.pop((host, port), None)
            removed = entry[1]
    close_socket_quietly(removed)


__all__ = [
    "attach_staged_tcp_socket",
    "claim_staged_tcp_socket",
    "clear_staged_tcp_socket",
    "close_socket_quietly",
    "has_proxy_env",
    "open_tcp_socket_sync",
]

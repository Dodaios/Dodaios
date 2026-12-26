"""Local-only Live transport preparation, independent of the host application.

HTTP keeps its existing trust policy. WebSockets use Python's default trust
store (including Windows roots), just as asyncio does for ``ssl=True``. Only
that immutable context is reused; no credentials, sockets or calls are cached.
"""

from __future__ import annotations

import asyncio
import importlib
import logging
import os
import socket
import threading
import time
import weakref
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

log = logging.getLogger(__name__)
_tls_lock = threading.Lock()
_tls_entry: tuple[tuple, float, Any] | None = None
_http_tls_lock = threading.Lock()
_http_tls_entry: tuple[tuple, float, Any] | None = None
_TLS_MAX_AGE_S = 300.0
_cleanup_tasks: set[asyncio.Task] = set()
_http_pool: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop, dict[tuple[Any, ...], tuple[tuple, float, Any]]
] = weakref.WeakKeyDictionary()


def _tcp_prestage() -> Any:
    return importlib.import_module("dodaios.core.tcp_prestage")


def _is_real_httpx_async_client(cls: Any) -> bool:
    return (
        isinstance(cls, type)
        and cls.__name__ == "AsyncClient"
        and getattr(cls, "__module__", "").startswith("httpx")
    )


def _is_real_ws_connect(fn: Any) -> bool:
    return (
        isinstance(fn, type)
        and fn.__name__ == "connect"
        and getattr(fn, "__module__", "") == "websockets.asyncio.client"
    )


def websocket_connect_kwargs(connector: Any, *, sock: Any = None) -> dict[str, Any]:
    """Safe transport-tuning kwargs applied only to the real websockets connector.

    Disables permessage-deflate negotiation/compression on real sockets (low
    overhead on JSON/PCM frames) and attaches an optional pre-connected bare
    TCP socket without affecting test doubles that mock ``connect``.
    """
    if not _is_real_ws_connect(connector):
        if sock is not None:
            _tcp_prestage().close_socket_quietly(sock)
        return {}
    kwargs: dict[str, Any] = {"compression": None}
    if sock is not None:
        # A supplied socket already selects direct transport. Before websockets
        # 15, a proxy keyword leaks through to asyncio and aborts the handshake.
        kwargs["sock"] = sock
    return kwargs


def startup_http_trace(mark: Callable[[str], Any]) -> Callable[..., Any]:
    """Record transport milestones without retaining HTTP trace payloads.

    The trace metadata contains headers and request bodies. Read only the
    fixed event name so authentication, SDP and user context never reach logs.
    """
    phases = {
        "connection.connect_tcp.complete": "http_tcp_connected",
        "connection.start_tls.complete": "http_tls_connected",
        "http11.send_request_body.complete": "http_request_sent",
        "http2.send_request_body.complete": "http_request_sent",
        "http11.receive_response_headers.complete": "http_response_headers",
        "http2.receive_response_headers.complete": "http_response_headers",
    }

    async def trace(event: str, _info: dict) -> None:
        phase = phases.get(event)
        if phase is not None:
            mark(phase)

    return trace


def startup_websocket_options(mark: Callable[[str], Any]) -> dict[str, Any]:
    """Time the supported connection lifecycle without reading wire content.

    For WSS, connection_made runs after TCP/proxy and TLS setup. Separating it
    from the opening handshake exposes whether the wait is local transport or
    the provider's HTTP upgrade. Optional WebSocket imports remain call-owned.
    """
    from websockets.asyncio.client import ClientConnection

    class StartupConnection(ClientConnection):
        def connection_made(self, transport: Any) -> None:
            super().connection_made(transport)
            mark("control_transport_connected")

        async def handshake(self, *args: Any, **kwargs: Any) -> None:
            mark("control_handshake_started")
            await super().handshake(*args, **kwargs)
            mark("control_handshake_complete")

    return {"create_connection": StartupConnection}


def _trust_key() -> tuple:
    # Replacing an explicitly configured bundle must invalidate the context.
    # OS trust-store edits are picked up within the bounded refresh interval.
    result: list[Any] = []
    for name in ("SSL_CERT_FILE", "SSL_CERT_DIR"):
        path = os.environ.get(name)
        result.append(path)
        try:
            metadata = os.stat(path) if path else None
            result.append((metadata.st_mtime_ns, metadata.st_size) if metadata else None)
        except OSError:  # ssl retains its normal missing-path behavior
            result.append(None)
    return tuple(result)


def _websocket_context() -> Any:
    """Called on a worker; never parse system certificates on an audio loop."""
    import ssl

    global _tls_entry
    with _tls_lock:
        key = _trust_key()
        entry = _tls_entry
        if entry is not None and entry[0] == key and time.monotonic() - entry[1] < _TLS_MAX_AGE_S:
            return entry[2]
        context = ssl.create_default_context()
        # Publish only after successful verification-store loading. A failed
        # refresh must never silently reuse the preceding trust configuration.
        _tls_entry = (key, time.monotonic(), context)
        return context


def _http_tls_context() -> Any:
    """Cached TLS context matching httpx's certifi/env trust policy."""
    import ssl

    global _http_tls_entry
    with _http_tls_lock:
        key = _trust_key()
        entry = _http_tls_entry
        if entry is not None and entry[0] == key and time.monotonic() - entry[1] < _TLS_MAX_AGE_S:
            return entry[2]
        cafile = os.environ.get("SSL_CERT_FILE")
        if not cafile:
            try:
                import certifi

                cafile = certifi.where()
            except ImportError:  # certifi optional; fall back to system default CA bundle
                cafile = None
        context = ssl.create_default_context(
            cafile=cafile,
            capath=os.environ.get("SSL_CERT_DIR"),
        )
        _http_tls_entry = (key, time.monotonic(), context)
        return context


async def websocket_options() -> dict[str, Any]:
    return {"ssl": await asyncio.to_thread(_websocket_context)}


@asynccontextmanager
async def preparing_websocket_options() -> AsyncIterator[asyncio.Task]:
    """Overlap local trust-store loading with allocation, with no remote I/O.

    A cold or expired trust store must not sit between the SDP answer and
    control attachment. The worker owns only immutable local TLS state, so
    cancellation can abandon its result without leaving a connection open.
    """
    task = asyncio.create_task(websocket_options(), name="live-tls-prepare")
    try:
        yield task
    finally:
        if not task.done():
            task.cancel()
        # A failure reached the caller through its await, or the caller failed
        # authentication/cancelled first. In the latter case preserve that
        # primary failure; preparation has no remote resources to clean up.
        await asyncio.gather(task, return_exceptions=True)


async def warm_transport() -> None:
    """Prime imports and certificate parsing without DNS, auth or remote I/O."""
    def prepare() -> None:
        httpx = importlib.import_module("httpx")
        importlib.import_module("websockets.asyncio.client")
        http_ctx = _http_tls_context()
        with httpx.Client(timeout=25, verify=http_ctx):
            pass
        _websocket_context()

    await asyncio.to_thread(prepare)


async def warm_openai_realtime_transport(import_client: Callable[[], Any]) -> None:
    """Pre-import the OpenAI SDK, warm TLS trust stores, and resolve DNS."""
    await warm_transport()

    def _prepare() -> None:
        import_client()
        try:
            socket.getaddrinfo("api.openai.com", 443)
        except OSError:  # offline or DNS-blocked: handshake reports it honestly
            pass

    await asyncio.to_thread(_prepare)


async def build_openai_realtime_client(import_client: Callable[[], Any], api_key: str) -> Any:
    """Import and construct AsyncOpenAI off-loop with cached TLS when using the real SDK."""
    client_cls = await asyncio.to_thread(import_client)
    if isinstance(client_cls, type) and getattr(client_cls, "__module__", "").startswith("openai"):
        def _build() -> Any:
            httpx = importlib.import_module("httpx")
            http_client = httpx.AsyncClient(verify=_http_tls_context())
            return client_cls(api_key=api_key, http_client=http_client)

        return await asyncio.to_thread(_build)
    return client_cls(api_key=api_key)


async def _close_client_when_ready(task: asyncio.Task) -> None:
    try:
        client = await task
    except Exception as exc:
        log.debug("Live client preparation failed (%s).", type(exc).__name__)
        return
    try:
        await client.__aexit__(None, None, None)
    except Exception as exc:
        log.warning("Live HTTP client cleanup failed (%s).", type(exc).__name__)


async def _close_client_instance(client: Any) -> None:
    try:
        await client.__aexit__(None, None, None)
    except Exception as exc:  # broad-except: teardown of retired pooled client must not propagate
        log.warning("Live pooled HTTP client cleanup failed (%s).", type(exc).__name__)


def _cleanup_done(task: asyncio.Task) -> None:
    _cleanup_tasks.discard(task)
    if not task.cancelled():
        task.exception()  # Cleanup reports sanitized errors itself.


def _schedule_cleanup(coro: Any, *, name: str) -> asyncio.Task:
    cleanup = asyncio.create_task(coro, name=name)
    _cleanup_tasks.add(cleanup)
    cleanup.add_done_callback(_cleanup_done)
    return cleanup


@asynccontextmanager
async def preparing_http_client(
    factory: Callable[..., Any] | None = None, **kwargs: Any,
) -> AsyncIterator[asyncio.Task]:
    """Own a client even if hangup wins the race against its worker thread.

    The yielded task may run beside credential loading. Await it through
    shield: cancelling a thread's awaiter cannot stop construction. Teardown
    retains and closes late results without delaying the user's hangup.

    When using the real unpatched ``httpx.AsyncClient`` with default trust
    settings, a per-loop pooled client with cached TLS is reused across calls
    so neither certifi parsing nor connection teardown sits on the startup path.
    """
    pool_eligible = (
        factory is None
        and "verify" not in kwargs
        and "transport" not in kwargs
        and _is_real_httpx_async_client(importlib.import_module("httpx").AsyncClient)
    )
    if pool_eligible:
        loop = asyncio.get_running_loop()
        pool = _http_pool.setdefault(loop, {})
        pool_key = (
            bool(kwargs.get("follow_redirects", False)),
            repr(kwargs.get("timeout", None)),
        )
        trust = _trust_key()
        cached = pool.get(pool_key)
        now = time.monotonic()
        if (
            cached is not None
            and cached[0] == trust
            and now - cached[1] < _TLS_MAX_AGE_S
            and not getattr(cached[2], "is_closed", False)
        ):
            client = cached[2]

            async def _ready() -> Any:
                return client

            task = asyncio.create_task(_ready(), name="live-http-pooled")
            yield task
            return

        if cached is not None:
            pool.pop(pool_key, None)
            _schedule_cleanup(_close_client_instance(cached[2]), name="live-http-pool-retire")

        def construct_pooled() -> tuple[tuple, Any]:
            httpx = importlib.import_module("httpx")
            ctx = _http_tls_context()
            current_trust = _trust_key()
            limits = httpx.Limits(
                max_keepalive_connections=6,
                max_connections=12,
                keepalive_expiry=45.0,
            )
            return current_trust, httpx.AsyncClient(verify=ctx, limits=limits, **kwargs)

        async def enter_pooled() -> Any:
            current_trust, client = await asyncio.to_thread(construct_pooled)
            try:
                await client.__aenter__()
            except BaseException:  # broad-except: close partially entered client before re-raising
                await client.__aexit__(None, None, None)
                raise
            # Keep the pool bounded per loop.
            if len(pool) >= 4:
                oldest_key = next(iter(pool))
                _, _, oldest = pool.pop(oldest_key)
                _schedule_cleanup(_close_client_instance(oldest), name="live-http-pool-evict")
            pool[pool_key] = (current_trust, time.monotonic(), client)
            return client

        task = asyncio.create_task(enter_pooled(), name="live-http-prepare")
        try:
            yield task
        finally:
            if not task.done():
                # Never leave an abandoned in-flight creation unowned.
                def _ignore_or_close(done_task: asyncio.Task) -> None:
                    if not done_task.cancelled():
                        done_task.exception()

                task.add_done_callback(_ignore_or_close)
        return

    def construct() -> Any:
        create = factory or importlib.import_module("httpx").AsyncClient
        return create(**kwargs)

    async def enter() -> Any:
        client = await asyncio.to_thread(construct)
        try:
            await client.__aenter__()
        except BaseException:
            await client.__aexit__(None, None, None)
            raise
        return client

    task = asyncio.create_task(enter(), name="live-http-prepare")
    try:
        yield task
    finally:
        cleanup = _schedule_cleanup(_close_client_when_ready(task), name="live-http-cleanup")
        if task.done():
            await asyncio.shield(cleanup)


def claim_staged_tcp_socket(host: str, port: int) -> socket.socket | None:
    """Claim and transfer ownership of a fresh pre-connected TCP socket, if any."""
    return _tcp_prestage().claim_staged_tcp_socket(host, port)


class PreparedTcpSocket:
    """Handle to a background bare TCP connect with single-owner transfer."""

    def __init__(self, task: asyncio.Task[socket.socket] | None) -> None:
        self._task = task
        self._taken = False

    async def take(self, *, wait_s: float = 0.0) -> socket.socket | None:
        if self._taken or self._task is None:
            return None
        if not self._task.done():
            if wait_s <= 0:
                return None
            # A slow or cancelled preparation can fall back to a normal connect.
            # Cancellation of the call itself must reach the allocation owner.
            done, _ = await asyncio.wait({self._task}, timeout=wait_s)
            if not done:
                return None
        if self._task.cancelled():
            return None
        try:
            sock = self._task.result()
        except OSError:  # background TCP connect failed; caller opens normally
            return None
        self._taken = True
        return sock

    def close_if_unused(self) -> None:
        task = self._task
        self._task = None
        if self._taken or task is None:
            return
        close_sock = _tcp_prestage().close_socket_quietly
        if task.done():
            if not task.cancelled():
                try:
                    exc = task.exception()
                except asyncio.CancelledError:  # task cancelled concurrently; no socket to close
                    return
                if exc is None:
                    close_sock(task.result())
            return

        def _reap(done_task: asyncio.Task[socket.socket]) -> None:
            if done_task.cancelled():
                return
            try:
                exc = done_task.exception()
            except asyncio.CancelledError:  # task cancelled concurrently; no socket to close
                return
            if exc is None:
                close_sock(done_task.result())

        task.add_done_callback(_reap)
        task.cancel()


@asynccontextmanager
async def preparing_tcp_socket(
    host: str, port: int = 443, *, enabled: bool = True, connect_timeout_s: float = 5.0,
) -> AsyncIterator[PreparedTcpSocket]:
    """Overlap a bare TCP handshake (zero bytes sent) with an HTTP allocation.

    Skipped automatically when disabled or when proxy environment variables are
    configured, so proxy tunneling keeps its normal path. Any unclaimed socket
    is unconditionally closed on exit.
    """
    tcp = _tcp_prestage()
    if not enabled or not host or tcp.has_proxy_env():
        yield PreparedTcpSocket(None)
        return
    task = asyncio.create_task(
        asyncio.to_thread(tcp.open_tcp_socket_sync, host, port, connect_timeout_s),
        name=f"live-tcp-prepare-{host}",
    )
    holder = PreparedTcpSocket(task)
    try:
        yield holder
    finally:
        holder.close_if_unused()


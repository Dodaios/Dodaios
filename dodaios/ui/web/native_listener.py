"""The native companion's HTTPS listener on the local network (BL-010 T15).

Off until the owner turns it on, and never started at boot. It binds one
private LAN address, serves TLS with the certificate the pairing QR pins, and
serves only the phone routes (``native_routes.phone_router``): no desktop
route, socket or static file is reachable through it. A restart turns it off
again until the owner turns it on.
"""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import logging
import socket
import ssl
from collections.abc import Callable
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from dodaios.ui.web import native_routes

log = logging.getLogger("dodaios.ui.web.native_listener")

NATIVE_PORT = 47822


def phone_app() -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.include_router(native_routes.phone_router)

    @app.exception_handler(RequestValidationError)
    async def _invalid(_request: Request, _exc: RequestValidationError) -> JSONResponse:
        # The contract's 400: never echo the rejected input back.
        return native_routes.invalid_input()

    return app


class NativeListener:
    def __init__(self, host: str, port: int, sha256: str) -> None:
        self.origin = f"https://{host}:{port}"
        self.sha256 = sha256
        self._server: Any = None
        self._task: asyncio.Task[None] | None = None
        self._socket: socket.socket | None = None

    @classmethod
    async def start(
        cls, host: str, context: ssl.SSLContext, sha256: str, *, port: int = NATIVE_PORT
    ) -> NativeListener:
        import uvicorn

        class _Server(uvicorn.Server):
            @contextlib.contextmanager
            def capture_signals(self) -> Any:
                # The desktop server owns process signals, not this listener.
                yield

        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind((host, port))
        sock.setblocking(False)
        listener = cls(host, sock.getsockname()[1], sha256)
        listener._socket = sock
        listener._server = _Server(
            uvicorn.Config(
                phone_app(),
                lifespan="off",
                access_log=False,
                log_config=None,
                log_level="warning",
                timeout_graceful_shutdown=2,
                ws="none",
                ssl_context_factory=lambda _config, _default: context,
            )
        )
        listener._task = asyncio.create_task(
            listener._server.serve(sockets=[sock]), name="native-companion-https"
        )
        try:
            async with asyncio.timeout(10):
                while not listener._server.started:
                    if listener._task.done():
                        await listener._task
                        raise RuntimeError("The companion listener stopped while starting.")
                    await asyncio.sleep(0.01)
        except BaseException:  # broad-except: the listener is closed, then re-raised
            await listener.aclose()
            raise
        log.info("Native companion listener on %s.", listener.origin)
        return listener

    async def aclose(self) -> None:
        if self._server is not None:
            self._server.should_exit = True
        if self._task is not None:
            try:
                await asyncio.wait_for(self._task, timeout=5)
            except (TimeoutError, asyncio.CancelledError):
                log.debug("Native companion listener: cancelling its shutdown.")
                self._task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await self._task
        if self._socket is not None:
            self._socket.close()


def _lan_address(host: str) -> bool:
    try:
        address = ipaddress.ip_address(host)
    except ValueError:  # a host name, not an address: never bound
        return False
    return (
        address.version == 4
        and address.is_private
        and not (address.is_loopback or address.is_unspecified or address.is_link_local)
    )


_LISTENER: NativeListener | None = None
_LOCK = asyncio.Lock()


def current() -> NativeListener | None:
    return _LISTENER


async def enable(
    hosts: Callable[[], list[str]],
    context: Callable[[], tuple[ssl.SSLContext, str]],
    *,
    port: int = NATIVE_PORT,
) -> NativeListener:
    """Start the listener on the first private LAN address, never any other; idempotent."""
    global _LISTENER
    async with _LOCK:
        if _LISTENER is not None:
            return _LISTENER
        candidates = [h for h in await asyncio.to_thread(hosts) if _lan_address(h)]
        if not candidates:
            raise LookupError("no_local_network")
        tls, sha256 = await asyncio.to_thread(context)
        _LISTENER = await NativeListener.start(candidates[0], tls, sha256, port=port)
        return _LISTENER


async def disable() -> None:
    global _LISTENER
    async with _LOCK:
        listener, _LISTENER = _LISTENER, None
        if listener is not None:
            await listener.aclose()
            log.info("Native companion listener stopped.")


__all__ = ["NATIVE_PORT", "NativeListener", "current", "disable", "enable", "phone_app"]

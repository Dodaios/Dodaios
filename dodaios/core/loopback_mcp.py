"""Loopback-only HTTP listener for a revocable MCP ASGI application."""
from __future__ import annotations

import asyncio
import contextlib
import logging
import socket
from typing import Any, Protocol

log = logging.getLogger(__name__)


class RevocableMcpApp(Protocol):
    token: str

    def revoke(self) -> None: ...

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None: ...


class LoopbackMcpListener:
    """Serve a revocable MCP capability only on this computer's loopback."""

    def __init__(self, app: RevocableMcpApp) -> None:
        self.app = app
        self.url = ""
        self._socket: socket.socket | None = None
        self._server: Any = None
        self._task: asyncio.Task[None] | None = None

    @classmethod
    async def listen(cls, app: RevocableMcpApp) -> LoopbackMcpListener:
        import uvicorn

        listener = cls(app)

        class _Server(uvicorn.Server):
            @contextlib.contextmanager
            def capture_signals(self) -> Any:
                # The desktop server owns process signals, not this child listener.
                yield

        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            listener._socket = sock
            sock.bind(("127.0.0.1", 0))
            sock.setblocking(False)
            listener._server = _Server(
                uvicorn.Config(
                    listener.app,
                    lifespan="off",
                    access_log=False,
                    log_config=None,
                    log_level="warning",
                    timeout_graceful_shutdown=2,
                    ws="none",
                )
            )
            listener._task = asyncio.create_task(
                listener._server.serve(sockets=[sock]), name="local-voice-tools"
            )
            async with asyncio.timeout(10):
                while not listener._server.started:
                    if listener._task.done():
                        await listener._task
                        raise RuntimeError("The local Dodaios tool connection could not start.")
                    await asyncio.sleep(0.01)
            listener.url = f"http://127.0.0.1:{sock.getsockname()[1]}/mcp"
            return listener
        except BaseException as exc:  # broad-except: close listener before re-raising
            await listener.aclose()
            if isinstance(exc, asyncio.CancelledError):
                raise
            raise RuntimeError("The local Dodaios tool connection could not start.") from exc

    async def aclose(self) -> None:
        self.app.revoke()
        if self._server is not None:
            self._server.should_exit = True
        if self._task is not None:
            try:
                await asyncio.wait_for(self._task, timeout=5)
            except (TimeoutError, asyncio.CancelledError):
                log.debug("local voice tools: cancelling listener shutdown")
                self._task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await self._task
        if self._socket is not None:
            self._socket.close()

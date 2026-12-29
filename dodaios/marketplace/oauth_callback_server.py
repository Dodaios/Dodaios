"""One-shot OAuth callback listener on `127.0.0.1:<random>`.

Used by every browser-redirect handler (`HostedMcpDcrHandler`,
`PkceLoopbackHandler`). Self-contained: binds an ephemeral free port on
the loopback interface, serves a single `/callback` route, validates the
OAuth `state` parameter for CSRF, hands the captured code to the handler
via an asyncio Future, then shuts itself down.
"""

from __future__ import annotations

import asyncio
import hmac
import logging
import socket
from contextlib import suppress
from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit

log = logging.getLogger(__name__)

_MAX_HEADER_BYTES = 16 * 1024
_READ_TIMEOUT_SECONDS = 5.0
_STATUS_PHRASES = {
    200: "OK",
    400: "Bad Request",
    404: "Not Found",
    405: "Method Not Allowed",
}


_SUCCESS_HTML = """<!doctype html>
<html><head><meta charset="utf-8"><title>Dodaios</title>
<style>body{font-family:system-ui,sans-serif;background:#0a0a0a;color:#eee;
display:grid;place-items:center;height:100vh;margin:0}
main{text-align:center;max-width:32rem;padding:2rem}
h1{font-weight:500;margin:0 0 1rem;color:#FFD60A}
p{opacity:.7}</style></head>
<body><main><h1>Connected.</h1>
<p>You can close this tab. Dodaios received the authorization.</p>
</main></body></html>"""


_ERROR_HTML = """<!doctype html>
<html><head><meta charset="utf-8"><title>Dodaios</title>
<style>body{{font-family:system-ui,sans-serif;background:#0a0a0a;color:#eee;
display:grid;place-items:center;height:100vh;margin:0}}
main{{text-align:center;max-width:32rem;padding:2rem}}
h1{{font-weight:500;margin:0 0 1rem;color:#f87171}}
p{{opacity:.7}}</style></head>
<body><main><h1>Authorization failed.</h1>
<p>{reason}</p></main></body></html>"""


@dataclass(frozen=True, slots=True)
class CallbackResult:
    code: str
    state: str


class CallbackTimeoutError(TimeoutError):
    pass


def provider_callback_error(error: str) -> str:
    """Only expose known protocol codes, never provider-controlled descriptions."""
    if error == "access_denied":
        return "Authorization was denied (access_denied)."
    return "The provider could not authorize this connection. Please try again."


class OAuthCallbackServer:
    """One-shot loopback listener.

    Lifecycle:
        srv = OAuthCallbackServer(expected_state="...")
        await srv.start()
        # ... user is redirected to srv.redirect_uri with ?code=&state=
        result = await srv.await_callback()
        await srv.stop()
    """

    def __init__(
        self,
        expected_state: str,
        timeout_seconds: float = 300.0,
        callback_path: str = "/callback",
        port: int | None = None,
    ) -> None:
        """`port=None` picks a random free ephemeral port at start() time.
        `port=N` binds a specific port — required for plugins like Slack
        whose registered redirect_uri is fixed (e.g. localhost:3118).
        """
        if not expected_state:
            raise ValueError("expected_state must be non-empty")
        if callback_path and not callback_path.startswith("/"):
            raise ValueError("callback_path must be empty or start with '/'")
        self._expected_state = expected_state
        self._timeout = timeout_seconds
        self._path = callback_path
        self._port: int | None = port
        self._future: asyncio.Future[CallbackResult] | None = None
        self._server: asyncio.Server | None = None
        self._socket: socket.socket | None = None

    @property
    def port(self) -> int:
        if self._port is None:
            raise RuntimeError("server not started")
        return self._port

    @property
    def redirect_uri(self) -> str:
        return f"http://127.0.0.1:{self.port}{self._path}"

    async def start(self) -> None:
        if self._server is not None:
            raise RuntimeError("already started")

        # Bind upfront so another process cannot steal an ephemeral port before
        # asyncio starts accepting connections. Using asyncio.start_server
        # directly avoids spinning up a full FastAPI/uvicorn instance per flow
        # (~900 ms -> <1 ms).
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            listener.bind(("127.0.0.1", self._port or 0))
            listener.listen(16)
            listener.setblocking(False)
        except BaseException:
            listener.close()
            raise
        self._socket = listener
        self._port = listener.getsockname()[1]
        self._future = asyncio.get_running_loop().create_future()

        try:
            self._server = await asyncio.start_server(
                self._handle_client,
                sock=listener,
            )
        except BaseException:
            await self.stop()
            raise

    async def await_callback(self) -> CallbackResult:
        if self._future is None:
            raise RuntimeError("server not started")
        try:
            return await asyncio.wait_for(self._future, timeout=self._timeout)
        except TimeoutError as exc:
            raise CallbackTimeoutError(f"no callback received within {self._timeout}s") from exc

    async def stop(self) -> None:
        server = self._server
        self._server = None
        try:
            if server is not None:
                server.close()
                with suppress(asyncio.CancelledError, OSError, TimeoutError):
                    await asyncio.wait_for(server.wait_closed(), timeout=2.0)
        finally:
            if self._socket is not None:
                with suppress(OSError):
                    self._socket.close()
                self._socket = None
            if self._future is not None:
                if not self._future.done():
                    self._future.cancel()
                elif not self._future.cancelled():
                    # Retrieve abandoned failures to avoid unhandled-future logs.
                    self._future.exception()

    async def _handle_client(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        try:
            raw_line = await asyncio.wait_for(
                reader.readline(), timeout=_READ_TIMEOUT_SECONDS
            )
            if not raw_line:
                return
            # Drain remaining request headers (bounded) before writing the reply.
            total = len(raw_line)
            while total < _MAX_HEADER_BYTES:
                hdr = await asyncio.wait_for(
                    reader.readline(), timeout=_READ_TIMEOUT_SECONDS
                )
                if not hdr or hdr in (b"\r\n", b"\n"):
                    break
                total += len(hdr)

            parts = raw_line.decode("latin-1").strip().split()
            if len(parts) < 2:
                await self._write_response(writer, 400, "Bad Request", head=False)
                return
            method, target = parts[0].upper(), parts[1]
            if method not in ("GET", "HEAD"):
                await self._write_response(writer, 405, "Method Not Allowed", head=False)
                return

            parsed = urlsplit(target)
            expected_path = self._path or "/"
            if parsed.path != expected_path:
                await self._write_response(
                    writer, 404, "Not Found", head=(method == "HEAD")
                )
                return

            params = parse_qs(parsed.query, keep_blank_values=True)
            status, body = self._process_callback(
                error=(params.get("error") or [""])[0],
                state=(params.get("state") or [""])[0],
                code=(params.get("code") or [""])[0],
            )
            await self._write_response(writer, status, body, head=(method == "HEAD"))
        except (TimeoutError, ConnectionError, OSError):
            # Browser closed the tab or aborted a speculative socket.
            log.debug("oauth callback client disconnected early")
        finally:
            writer.close()
            with suppress(ConnectionError, OSError):
                await writer.wait_closed()

    def _process_callback(
        self, *, error: str, state: str, code: str
    ) -> tuple[int, str]:
        future = self._future
        # Compared as bytes: a state from a stranger need not be ASCII.
        if not hmac.compare_digest(state.encode("utf-8"), self._expected_state.encode("utf-8")):
            # Not the redirect this flow is waiting for. Anything on the
            # machine, and any page in the browser, can send a request
            # here; only the provider's own redirect knows the state, so
            # a wrong one is refused and the flow keeps waiting.
            return 400, _ERROR_HTML.format(reason="State parameter mismatch.")

        if future is None or future.done():
            return 200, _SUCCESS_HTML

        if error:
            reason = provider_callback_error(error)
            future.set_exception(RuntimeError(reason))
            return 400, _ERROR_HTML.format(reason=reason)

        if not code:
            future.set_exception(RuntimeError("missing 'code' parameter"))
            return 400, _ERROR_HTML.format(reason="Missing authorization code.")

        future.set_result(CallbackResult(code=code, state=state))
        return 200, _SUCCESS_HTML

    @staticmethod
    async def _write_response(
        writer: asyncio.StreamWriter, status: int, body: str, *, head: bool
    ) -> None:
        phrase = _STATUS_PHRASES.get(status, "OK")
        body_bytes = body.encode("utf-8")
        headers = (
            f"HTTP/1.1 {status} {phrase}\r\n"
            f"Content-Type: text/html; charset=utf-8\r\n"
            f"Content-Length: {len(body_bytes)}\r\n"
            f"Connection: close\r\n"
            f"\r\n"
        ).encode("ascii")
        writer.write(headers if head else headers + body_bytes)
        await writer.drain()

    def _build_app(self) -> object:
        """Lazy ASGI app adapter delegating to ``_process_callback`` (used by ASGI tests)."""
        from fastapi import FastAPI
        from fastapi.responses import HTMLResponse

        app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
        route_path = self._path or "/"

        @app.get(route_path, response_model=None)
        async def callback(code: str = "", state: str = "", error: str = "") -> HTMLResponse:
            status, body = self._process_callback(error=error, state=state, code=code)
            return HTMLResponse(body, status_code=status)

        return app

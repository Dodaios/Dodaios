"""Reusable serve-first fast-boot bootstrap (the "serve first, init behind" core).

A tiny ASGI holding server that binds the admin port in a few hundred ms and
answers ``GET /api/health`` with 200 the instant it is up — so a shell that
gates on health (the desktop ``DesktopApp._wait_for_backend`` poll, or the
headless harness) sees the process as serving immediately. Every other request
is HELD until the real FastAPI app is registered via :meth:`set_app`, then
delegated to it. The first such request cleanly waits (never fails); everything
after is full speed.

Dependency-light on purpose: nothing heavy is imported at module load and
``uvicorn`` is imported lazily inside :meth:`serve`, so a caller can construct
and bind a :class:`FastBootstrap` *before* paying for ``import fastapi`` /
``load_config`` / the import graph of ``dodaios/brain/`` — which is exactly what
keeps those costs off the time-to-serving path.

Contract: the real app delegated to runs ON THE SAME EVENT LOOP that serves the
bootstrap. :meth:`set_app` must therefore be called from a coroutine on that
loop (the headless and desktop backends both build the app on the bootstrap's
own loop), so the readiness :class:`asyncio.Event` is set loop-locally.
"""

from __future__ import annotations

import asyncio
import json
import mimetypes
import os
import secrets
import sys
import threading
import time
from collections import OrderedDict
from contextlib import suppress
from pathlib import Path
from typing import Any

from .spa_build import build_is_complete, holding_page_html, recover_conflicted_index
from .surface_security import SurfaceSecurity, foreign_site_initiated, open_access_granted

_STATIC_CACHE_MAX_ENTRIES = 64
_STATIC_CACHE_MAX_BYTES = 16 * 1024 * 1024
_BUILD_COMPLETE_TTL_S = 1.0

# The built React frontend lives next to this module (dodaios/ui/web/dist),
# the same directory the real FastAPI app serves it from. Resolving it here —
# with NO config / FastAPI import — lets the bootstrap serve the UI shell from
# disk while the heavy app warms up, so the desktop window shows the real UI
# instead of a black screen.
_DEFAULT_DIST_DIR = Path(__file__).resolve().parent / "dist"

# File extensions the frontend build actually ships. A request for one of
# these that misses on disk must NEVER fall back to the SPA index.html: an
# <img>/<script>/<link> that receives HTML with a 200 renders as permanently
# broken (the browser caches the "success"), which is exactly what happened
# to the sidebar logo during a mid-rebuild dist window. Shared with the real
# app's SPA fallback in server.py.
ASSET_SUFFIXES = frozenset(
    {
        ".avif",
        ".bin",
        ".css",
        ".glb",
        ".gif",
        ".hdr",
        ".ico",
        ".jpeg",
        ".jpg",
        ".js",
        ".json",
        ".map",
        ".mjs",
        ".png",
        ".svg",
        ".ttf",
        ".txt",
        ".wasm",
        ".webmanifest",
        ".webp",
        ".woff",
        ".woff2",
    }
)


def odd_static_name(name: str) -> bool:
    """Whether ``name`` could be read as more than names under the served folder."""
    return any(ch in name for ch in "\\:\x00")


def dist_file(dist_root: Path, rel: str) -> Path | None:
    """The real file ``rel`` names under ``dist_root``, or ``None``.

    ``rel`` comes straight from a request path that needs no credential. A
    backslash, a colon or a leading slash can turn it into an absolute path,
    and on Windows into a network path, which the system would contact with
    the user's login merely to answer "is this a file?". Such a name is
    refused before any filesystem call; the resolved target must then still
    lie under ``dist_root``. Shared with the real app's SPA fallback.
    """
    if not rel or rel.startswith("/") or odd_static_name(rel):
        return None
    try:
        root = dist_root.resolve()
        target = (root / rel).resolve()
        if target.is_file() and root in target.parents:
            return target
    except (OSError, ValueError):  # unreadable or malformed name: not a file to serve
        pass
    return None


class FastBootstrap:
    """Hold-and-delegate ASGI bootstrap server. See module docstring."""

    def __init__(
        self,
        *,
        hold_timeout: float = 120.0,
        dist_dir: Path | None = None,
        session_token: str | None = None,
        vite_dev_url: str | None = None,
        desktop_chrome: bool = False,
    ) -> None:
        self._full: dict[str, Any] = {"app": None}
        self._ready = asyncio.Event()
        self._config_ready = asyncio.Event()
        self._config: Any = None
        self._hold_timeout = hold_timeout
        self._server: Any = None
        self._task: asyncio.Task | None = None
        self._dist_dir = (dist_dir or _DEFAULT_DIST_DIR).resolve()
        self._desktop_chrome = desktop_chrome
        # Bounded LRU static asset cache: (resolved_path, encoding) ->
        # (mtime_ns, size, etag, content_type, data).
        self._static_cache: OrderedDict[tuple[str, str], tuple[int, int, str, str, bytes]] = (
            OrderedDict()
        )
        self._static_cache_bytes = 0
        self._static_cache_lock = threading.Lock()
        # Short-TTL cache for build_is_complete: (ts, index_mtime_ns, assets_dir_mtime_ns).
        self._build_complete_cache: tuple[float, int, int] | None = None
        self._session_token = session_token or secrets.token_urlsafe(32)
        self._secured_app = SurfaceSecurity(
            self._asgi,
            vite_dev_url=vite_dev_url,
            bootstrap_tokens=(self._session_token,),
        )
        # Listener self-healing (see the "lifecycle" section). The bootstrap
        # OWNS the listening socket for the whole process lifetime (it delegates
        # to the real app via set_app but never hands off the socket), so when a
        # transient OS error kills the accept loop and closes the socket, only
        # the bootstrap can bring the port back. These carry the bind target +
        # the supervisor task so it can re-bind on the same host:port.
        self._host: str | None = None
        self._port: int | None = None
        self._stopping = False
        self._supervisor_task: asyncio.Task | None = None
        self._supervise_interval = 5.0
        # Set once the window's critical shell assets (index.html + the entry
        # JS bundle) have been served. This only proves that bytes left the
        # server; it does not prove that the browser had a chance to paint.
        self._shell_served = asyncio.Event()
        # Set by the boot page after two requestAnimationFrame callbacks. The
        # desktop backend waits on this stronger signal before starting heavy,
        # GIL-holding imports, so slow WebView initialization cannot regress to
        # a blank native window while the browser main thread is still cold.
        self._shell_painted = asyncio.Event()
        self._shell_active = asyncio.Event()
        # HTTP requests the real app is answering right now. Background start-up
        # work asks through ``wait_quiet`` and lets them go first.
        self._http_in_flight = 0
        self._quiet = asyncio.Event()
        self._quiet.set()

    # ---- the ASGI callable -------------------------------------------------

    @property
    def app(self) -> Any:
        """The shared secured entry for production, tests and embedders."""
        return self._entry_app

    def _onboarding_fastpath_allowed(self, scope: dict) -> bool:
        """Whether the warming onboarding handler may answer ``scope`` itself.

        Reads need a trusted Host and no foreign Origin. Writes (Terms consent,
        completion) additionally need the app's own Origin plus local open
        access or a session this bootstrap issued — the bar the real boundary
        sets for a browser-made change — and no control key: a browser never
        sends one. A request that misses it is held for the real app instead,
        which judges it with its full credential set.
        """
        guard = self._secured_app
        if not guard.host_is_trusted(scope):
            return False
        method = str(scope.get("method", "GET") or "GET").upper()
        if method in ("GET", "HEAD"):
            return guard.origin_is_trusted(scope) and not foreign_site_initiated(scope)
        if any(name == b"authorization" for name, _value in scope.get("headers") or ()):
            return False  # a program with a key: ``lifecycle_guard`` answers it
        local_user = open_access_granted(scope) or guard.issued_session_presented(scope)
        return local_user and guard.origin_is_trusted(scope, required=True)

    async def _entry_app(self, scope: dict, receive: Any, send: Any) -> None:
        """Guard warm-up, then delegate directly to the secured full app."""
        if self._ready.is_set() and self._full["app"] is not None:
            await self._delegate(self._full["app"], scope, receive, send)
            return
        if scope["type"] == "websocket":
            # Answer a warming websocket BEFORE the security boundary: WebKit
            # engines drop the HttpOnly session cookie from WS handshakes
            # (BUG-065), so an auth check here would reject exactly the
            # clients this "try again later" is meant for. Accept-then-close
            # leaks nothing ("warming" is already public via /api/health) and
            # gives every engine a readable 1013 instead of an opaque 1006
            # that renders as OFFLINE.
            await receive()  # consume the websocket.connect event
            await send({"type": "websocket.accept"})
            await send({"type": "websocket.close", "code": 1013})
            return
        await self._secured_app(scope, receive, send)

    async def _asgi(self, scope: dict, receive: Any, send: Any) -> None:
        kind = scope["type"]
        if kind == "lifespan":
            await self._handle_lifespan(receive, send)
            return

        # Real app already registered → delegate everything to it (incl. health).
        if self._ready.is_set():
            app = self._full["app"]
            if app is None:
                await self._warming(scope, send, unavailable=True)
                return
            await self._delegate(app, scope, receive, send)
            return

        if kind == "http" and await self._try_warming_fastpath(scope, receive, send):
            return

        # A websocket during warming must NOT hold the handshake open: a
        # browser times out a pending WS handshake (tens of seconds) and its
        # client then escalates its reconnect backoff, so the desktop window
        # shows a long spurious "OFFLINE" after every restart. Accept-then-close
        # with 1013 ("try again later") instead — the client receives a readable
        # close code and reconnects fast once the real app is registered.
        if kind == "websocket":
            await receive()  # consume the websocket.connect event
            await send({"type": "websocket.accept"})
            await send({"type": "websocket.close", "code": 1013})
            return

        # Serve the STATIC frontend (index.html + assets + SPA fallback) straight
        # from disk while warming, so the window shows the real UI shell — not a
        # black screen — the instant it opens. Only the dynamic surface (/api/*,
        # /ws) is held below; the SPA's data calls then resolve once the real app
        # is registered. This serves the genuine build (no fake splash).
        path = scope.get("path", "/")
        if (
            kind == "http"
            and scope.get("method") in ("GET", "HEAD")
            and not path.startswith("/api")
            and not path.startswith("/ws")
        ):
            served = await self._serve_static(scope, send)
            if served:
                return
            # No build on disk → fall through to hold (the real app may still
            # render a server-side placeholder once it is up).

        await self._serve_dynamic(scope, receive, send)

    async def _serve_dynamic(self, scope: dict, receive: Any, send: Any) -> None:
        # AuthGate waits for this read before it mounts the desktop. The
        # configuration exists before voice and optional routes are ready.
        # This is inside SurfaceSecurity. Recheck local access after waiting:
        # configuration loading may itself have enabled the browser lock.
        if scope.get("method") == "GET" and scope.get("path") == "/api/config":
            # React is running even when a covered window cannot paint.
            # Shorten only the fallback. Never count this as an actual frame.
            self._shell_active.set()
            try:
                await asyncio.wait_for(self._config_ready.wait(), timeout=self._hold_timeout)
            except TimeoutError:  # The warming response tells the client to retry.
                await self._warming(scope, send)
                return
            if self._config is not None and not self._ready.is_set():
                if open_access_granted(scope) or self._secured_app.issued_session_presented(scope):
                    data = self._config.model_dump_json().encode("utf-8")
                    await send({
                        "type": "http.response.start",
                        "status": 200,
                        "headers": [
                            (b"content-type", b"application/json"),
                            (b"cache-control", b"no-store"),
                        ],
                    })
                    await send({"type": "http.response.body", "body": data})
                    return

        try:
            await asyncio.wait_for(self._ready.wait(), timeout=self._hold_timeout)
        except TimeoutError:
            await self._warming(scope, send)
            return

        app = self._full["app"]
        if app is None:
            await self._warming(scope, send, unavailable=True)
            return
        await self._delegate(app, scope, receive, send)

    async def _delegate(self, app: Any, scope: dict, receive: Any, send: Any) -> None:
        """Hand a request to the real app, counted while it is being answered."""
        if scope["type"] != "http":
            await app(scope, receive, send)
            return
        self._http_in_flight += 1
        self._quiet.clear()
        try:
            await app(scope, receive, send)
        finally:
            self._http_in_flight -= 1
            if self._http_in_flight == 0:
                self._quiet.set()

    async def _try_warming_fastpath(self, scope: dict, receive: Any, send: Any) -> bool:
        """Answer safe dependency-free endpoints while the real app is still warming."""
        method = scope.get("method")
        path = scope.get("path", "")
        if method == "GET" and path == "/api/health":
            await self._ok_health(send)
            return True
        if method == "POST" and path == "/api/ui/shell-painted":
            self._shell_painted.set()
            self._shell_active.set()
            await self._no_content(send)
            return True
        if path == "/api/window/chrome" and method in ("GET", "HEAD"):
            if self._onboarding_fastpath_allowed(scope):
                await self._ok_window_chrome(scope, send)
                return True
            return False
        if path.startswith("/api/onboarding") and self._onboarding_fastpath_allowed(scope):
            from dodaios.setup.onboarding_fastpath import handle as _onboarding_handle

            return bool(await _onboarding_handle(scope, receive, send))
        return False

    async def _ok_window_chrome(self, scope: dict, send: Any) -> None:
        """Stdlib-only read-only ``/api/window/chrome`` while warming."""
        if not self._desktop_chrome:
            payload = {"ok": True, "frameless": False, "platform": "headless", "controls": "none"}
        elif sys.platform == "darwin":
            payload = {"ok": True, "frameless": True, "platform": "darwin", "controls": "none"}
        else:
            plat = "windows" if sys.platform == "win32" else "linux"
            payload = {"ok": True, "frameless": True, "platform": plat, "controls": "trailing"}
        body = json.dumps(payload).encode("ascii")
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode("latin-1")),
                    (b"cache-control", b"no-store"),
                ],
            }
        )
        await send(
            {
                "type": "http.response.body",
                "body": b"" if scope.get("method") == "HEAD" else body,
            }
        )

    @staticmethod
    async def _handle_lifespan(receive: Any, send: Any) -> None:
        while True:
            message = await receive()
            if message["type"] == "lifespan.startup":
                await send({"type": "lifespan.startup.complete"})
            elif message["type"] == "lifespan.shutdown":
                await send({"type": "lifespan.shutdown.complete"})
                return

    @staticmethod
    async def _ok_health(send: Any) -> None:
        # Same ``instance`` field the full app's /api/health carries, so the
        # frontend can badge a dev window from the very first poll.
        from dodaios.core.instance import current_instance

        body = (
            '{"ok": true, "warming": true, "instance": "' + current_instance().name + '"}'
        ).encode("ascii")
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", b"application/json")],
            }
        )
        await send({"type": "http.response.body", "body": body})

    @staticmethod
    async def _no_content(send: Any) -> None:
        await send(
            {
                "type": "http.response.start",
                "status": 204,
                "headers": [(b"cache-control", b"no-store")],
            }
        )
        await send({"type": "http.response.body", "body": b""})

    @staticmethod
    async def _warming(scope: dict, send: Any, *, unavailable: bool = False) -> None:
        kind = scope["type"]
        if kind == "http":
            body = (
                b"The assistant backend failed to start."
                if unavailable
                else b"The assistant is starting up. Please retry."
            )
            await send(
                {
                    "type": "http.response.start",
                    "status": 503,
                    "headers": [
                        (b"content-type", b"text/plain; charset=utf-8"),
                        (b"retry-after", b"1"),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": body})
        elif kind == "websocket":
            # 1013 = "try again later" → clients reconnect once the app is up.
            # Accept first: a close before the accept surfaces as an opaque
            # 1006 in every browser, which the UI reads as OFFLINE (BUG-065).
            await send({"type": "websocket.accept"})
            await send({"type": "websocket.close", "code": 1013})

    @staticmethod
    async def _rebuilding(scope: dict, send: Any) -> None:
        """Answer with the holding splash while dist/ is half-written."""
        body = holding_page_html().encode("utf-8")
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [
                    (b"content-type", b"text/html; charset=utf-8"),
                    (b"content-length", str(len(body)).encode("latin-1")),
                    (b"cache-control", b"no-store, max-age=0"),
                ],
            }
        )
        await send(
            {
                "type": "http.response.body",
                "body": b"" if scope.get("method") == "HEAD" else body,
            }
        )

    # ---- static frontend (served while warming, no black screen) -----------

    def _is_build_complete_cached(self, index_file: Path) -> bool:
        """Short-TTL mtime-guarded wrapper around :func:`build_is_complete`."""
        now = time.monotonic()
        try:
            idx_mtime = os.stat(index_file).st_mtime_ns
        except OSError:  # Missing index file means build is incomplete.
            self._build_complete_cache = None
            return False
        assets_dir = self._dist_dir / "assets"
        try:
            assets_mtime = os.stat(assets_dir).st_mtime_ns
        except OSError:  # Missing assets dir uses sentinel mtime to invalidate cache.
            assets_mtime = -1
        cached = self._build_complete_cache
        if (
            cached is not None
            and (now - cached[0]) < _BUILD_COMPLETE_TTL_S
            and cached[1] == idx_mtime
            and cached[2] == assets_mtime
        ):
            return True
        ok = build_is_complete(index_file, self._dist_dir)
        self._build_complete_cache = (now, idx_mtime, assets_mtime) if ok else None
        return ok

    @staticmethod
    def _header_value(scope: dict, name: bytes) -> str:
        for key, value in scope.get("headers") or ():
            if key.lower() == name:
                return value.decode("latin-1", "ignore")
        return ""

    @staticmethod
    def _pick_sidecar(target: Path, accept_encoding: str) -> tuple[Path, str]:
        """Choose pre-compressed ``.br`` or ``.gz`` sidecar when accepted and present."""
        if not accept_encoding:
            return target, ""
        tokens = {part.split(";", 1)[0].strip().lower() for part in accept_encoding.split(",")}
        for enc, ext in (("br", ".br"), ("gzip", ".gz")):
            if enc in tokens:
                sidecar = target.with_name(target.name + ext)
                if sidecar.is_file():
                    return sidecar, enc
        return target, ""

    def _read_static_cached(
        self, file_path: Path, logical_name: str, encoding: str
    ) -> tuple[str, str, bytes] | None:
        """Read *file_path* through a bounded mtime-validated LRU cache."""
        try:
            st = os.stat(file_path)
        except OSError:  # File vanished mid-rebuild; caller falls back to hold.
            return None
        key = (str(file_path), encoding)
        with self._static_cache_lock:
            entry = self._static_cache.get(key)
            if entry is not None and entry[0] == st.st_mtime_ns and entry[1] == st.st_size:
                self._static_cache.move_to_end(key)
                return entry[2], entry[3], entry[4]
        try:
            data = file_path.read_bytes()
        except OSError:  # Unreadable asset mid-rebuild; caller falls back to hold.
            return None
        enc_tag = f"-{encoding}" if encoding else ""
        etag = f'W/"{st.st_mtime_ns:x}-{st.st_size:x}{enc_tag}"'
        ctype = mimetypes.guess_type(logical_name)[0] or "application/octet-stream"
        if len(data) <= _STATIC_CACHE_MAX_BYTES // 4:
            with self._static_cache_lock:
                if key in self._static_cache:
                    self._static_cache_bytes -= len(self._static_cache.pop(key)[4])
                self._static_cache[key] = (st.st_mtime_ns, st.st_size, etag, ctype, data)
                self._static_cache_bytes += len(data)
                while (
                    len(self._static_cache) > _STATIC_CACHE_MAX_ENTRIES
                    or self._static_cache_bytes > _STATIC_CACHE_MAX_BYTES
                ):
                    _k, evicted = self._static_cache.popitem(last=False)
                    self._static_cache_bytes -= len(evicted[4])
        return etag, ctype, data

    def _load_static(
        self, path: str, accept: str
    ) -> tuple[Path, str, str, str, bytes] | None:
        """Resolve, validate and load on one worker, including compressed sidecars."""
        target = self._resolve_static_file(path)
        if target is None:
            return None
        is_index = target.name == "index.html"
        if is_index and not self._is_build_complete_cached(target):
            recovered = recover_conflicted_index(target, self._dist_dir)
            if recovered is None:
                return target, "", "", "", b""  # Incomplete build: serve the holding page.
            return target, "", "", "text/html", recovered.encode("utf-8")
        disk_path, encoding = self._pick_sidecar(target, "" if is_index else accept)
        loaded = self._read_static_cached(disk_path, target.name, encoding)
        if loaded is None:
            return None
        etag, ctype, data = loaded
        return target, encoding, etag, ctype, data

    async def _serve_static(self, scope: dict, send: Any) -> bool:
        """Serve the built frontend file, or let the real app answer a missing path."""
        req_path = scope.get("path", "/")
        loaded = await asyncio.to_thread(
            self._load_static, req_path, self._header_value(scope, b"accept-encoding")
        )
        if loaded is None:
            return False
        target, encoding, etag, ctype, data = loaded
        is_index = target.name == "index.html"
        if is_index and not ctype:
            await self._rebuilding(scope, send)
            return True

        is_immutable_asset = req_path.startswith("/assets/") and not is_index
        headers: list[tuple[bytes, bytes]] = [(b"content-type", ctype.encode("latin-1"))]
        if is_index:
            headers.append((b"cache-control", b"no-store, max-age=0"))
        elif is_immutable_asset:
            headers.append((b"cache-control", b"public, max-age=31536000, immutable"))
        if encoding:
            headers.append((b"content-encoding", encoding.encode("latin-1")))
            headers.append((b"vary", b"Accept-Encoding"))
        if etag:
            headers.append((b"etag", etag.encode("latin-1")))
            if not is_index and self._header_value(scope, b"if-none-match").strip() == etag:
                await send({"type": "http.response.start", "status": 304, "headers": headers})
                await send({"type": "http.response.body", "body": b""})
                if target.name.endswith(".js"):
                    self._shell_served.set()
                return True

        headers.append((b"content-length", str(len(data)).encode("latin-1")))
        await send({"type": "http.response.start", "status": 200, "headers": headers})
        body = b"" if scope.get("method") == "HEAD" else data
        await send({"type": "http.response.body", "body": body})
        if target.name.endswith(".js"):
            self._shell_served.set()
        return True

    async def wait_shell_served(self, timeout: float) -> bool:  # noqa: ASYNC109 — bounded readiness wait, conventional param
        """Wait until the window has fetched the shell's entry JavaScript.

        This is a transport diagnostic only: callers that need visual
        readiness must use :meth:`wait_shell_painted`. The wait remains bounded
        so a client that never requests JavaScript cannot stall its caller.
        """
        if self._shell_served.is_set():
            return True
        try:
            await asyncio.wait_for(self._shell_served.wait(), timeout=timeout)
            return True
        except TimeoutError:
            return False

    async def wait_shell_painted(self, timeout: float) -> bool:  # noqa: ASYNC109 — bounded readiness wait, conventional param
        """Wait until the browser confirms that the boot shell was painted.

        Unlike :meth:`wait_shell_served`, this signal comes from the rendered
        page after two animation frames. It therefore remains honest when a
        cold WebView or a busy machine receives the JS bytes before its browser
        main thread has displayed anything. The wait is bounded so a missing or
        broken GUI never prevents the backend from eventually continuing.
        """
        if self._shell_painted.is_set():
            return True
        try:
            async with asyncio.timeout(timeout):
                await self._shell_active.wait()
                # Give the two paint frames another second once AuthGate
                # is executing. A hidden renderer may not send them at all.
                await asyncio.wait_for(self._shell_painted.wait(), timeout=1.0)
                return True
        except TimeoutError:  # Desktop boot reports the fallback to its log.
            return False

    async def wait_quiet(self, max_wait_s: float = 0.5) -> None:
        """Return once no HTTP request is being answered, or after ``max_wait_s``.

        For start-up work that can wait a moment: importing ahead what the
        window will ask for is only a gain while the window is not asking.
        Run back to back under a page load, those imports held the lock the
        answers need, and the first paint and the input box came half a second
        later than without them (measured 2026-12-15). The wait is bounded, so
        a request that stays open (a stream, a long poll) slows the work down
        and never stops it.
        """
        try:
            await asyncio.wait_for(self._quiet.wait(), timeout=max_wait_s)
        except TimeoutError:  # a request stays open: go on, more slowly
            return

    def _resolve_static_file(self, path: str) -> Path | None:
        """Map a request path to a real file under dist, or the SPA index.html
        fallback. Returns None when no build exists (caller holds instead).

        Mirrors ``WebServer._register_static_or_spa``: a real file under dist is
        served as-is; any other (client-side route) path falls back to
        index.html so the SPA router can take over.
        """
        index = self._dist_dir / "index.html"
        rel = path.lstrip("/")
        if rel:
            target = dist_file(self._dist_dir, rel)
            if target is not None:
                return target
            # A missing asset file (image/script/font) must not degrade to the
            # SPA index: returning None makes the caller HOLD the request until
            # the real app answers it honestly (file or 404) instead of feeding
            # HTML to an <img> tag. See ASSET_SUFFIXES.
            if Path(rel).suffix.lower() in ASSET_SUFFIXES:
                return None
        return index if index.is_file() else None

    # ---- lifecycle ---------------------------------------------------------

    def set_desktop_config(self, config: Any) -> None:
        """Release only the secured desktop config read, after the login policy is set."""
        self._config = config
        self._config_ready.set()

    def set_app(self, app: Any) -> None:
        """Register the real ASGI app; held + future requests delegate to it.

        Must be called on the loop that serves the bootstrap (see module
        docstring) so the readiness event is set loop-locally.
        """
        self._full["app"] = app
        self._config = None
        self._config_ready.set()
        self._secured_app.sync_local_tokens()
        self._ready.set()

    async def serve(
        self,
        host: str,
        port: int,
        *,
        supervise: bool = True,
        supervise_interval: float = 5.0,
    ) -> None:
        """Bind *port* and start serving the bootstrap on the current loop.

        Returns once the server is accepting connections. ``uvicorn`` is
        imported here (lazily) so the module stays dependency-light.

        When *supervise* is true (the default), a background watchdog keeps the
        listening socket alive: if a transient OS error kills the accept loop
        and closes the socket (the WinError-64 lock-zombie forensic), the
        watchdog re-binds the same host:port so the port never stays dead while
        the process lives on. *supervise_interval* is the probe period.
        """
        self._host = host
        self._port = port
        self._supervise_interval = supervise_interval
        await self._start_server(host, port)
        if supervise and self._supervisor_task is None:
            self._supervisor_task = asyncio.create_task(self._supervise())

    async def _start_server(self, host: str, port: int) -> None:
        """Build + start a fresh uvicorn server on *host:port* and wait until it
        is accepting connections. Shared by :meth:`serve` and :meth:`_rebind`."""
        import uvicorn

        # Pass a plain async function (NOT the bound method ``self._asgi``):
        # uvicorn's ASGI-version probe mis-detects a bound method as ASGI2
        # (``iscoroutinefunction(method.__call__)`` is False), which would call
        # it as ``app(scope)`` and crash. A module-level-style closure is
        # correctly detected as ASGI3.
        #
        # Use the same boundary as embedders and tests. Public shell/health
        # reads and warming websocket 1013 responses remain credential-free;
        # setup mutations must pass Host, Origin and write authorization.
        _self = self

        async def _asgi3(scope: dict, receive: Any, send: Any) -> None:
            await _self.app(scope, receive, send)

        # Requests from here arrive on a real socket: local open access is
        # for this user's own processes, not for every account on loopback.
        from dodaios.core.calling_program import on_a_socket

        self._server = uvicorn.Server(
            uvicorn.Config(
                **on_a_socket(_asgi3),
                host=host,
                port=port,
                log_level="warning",
                lifespan="on",
                loop="asyncio",
                # Compressing a large chat snapshot synchronously stalls the
                # same loop that handles hotkeys. Desktop traffic stays local.
                ws_per_message_deflate=not (
                    self._desktop_chrome and host in ("127.0.0.1", "::1", "localhost")
                ),
            )
        )
        self._task = asyncio.create_task(self._server.serve())
        deadline = asyncio.get_running_loop().time() + 8.0
        while not self._server.started:
            if asyncio.get_running_loop().time() > deadline:
                raise TimeoutError(f"bootstrap server not ready on {host}:{port}")
            if self._task.done():
                exc = self._task.exception()
                if exc is not None:
                    raise exc
                raise RuntimeError("bootstrap serve() ended before 'started'")
            await asyncio.sleep(0.01)

    async def _listener_alive(self) -> bool:
        """True if the bound port still accepts a TCP connection.

        An active loopback connect — not an inspection of uvicorn/asyncio
        internals — so it is version-proof and tests the one thing that matters:
        can a request still reach us. The proactor's ``sock.close()`` on
        WinError 64 makes this connect fail with ECONNREFUSED, which is exactly
        the dead-listener signal the watchdog acts on.
        """
        if self._host is None or self._port is None:
            return True  # never bound → nothing to supervise
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(self._host, self._port), timeout=2.0
            )
            writer.close()
            with suppress(Exception):
                await writer.wait_closed()
            return True
        except (OSError, TimeoutError):
            return False

    async def _supervise(self) -> None:
        """Watchdog: keep the listening socket alive for the process lifetime.

        Probes the bound port every ``_supervise_interval`` seconds; on a
        confirmed dead listener (two probes, to ride out a one-off transient) it
        re-binds. Self-contained + error-swallowing so it can never crash the
        backend loop; it simply retries on the next tick.
        """
        from loguru import logger

        while not self._stopping:
            try:
                await asyncio.sleep(self._supervise_interval)
                if self._stopping:
                    return
                if await self._listener_alive():
                    continue
                # Confirm with a second probe so a single transient blip does
                # not trigger an unnecessary re-bind.
                await asyncio.sleep(0.2)
                if self._stopping or await self._listener_alive():
                    continue
                logger.warning(
                    "fast-boot: listening socket on {}:{} is dead — re-binding "
                    "(transient OS socket error / WinError 64 recovery)",
                    self._host,
                    self._port,
                )
                await self._rebind()
                logger.info(
                    "fast-boot: listener re-bound on {}:{} — port recovered",
                    self._host,
                    self._port,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — never let the watchdog die
                logger.opt(exception=exc).error(
                    "fast-boot: listener watchdog tick failed (will retry next tick)"
                )

    async def _rebind(self) -> None:
        """Tear down the dead uvicorn server and start a fresh one on the same
        host:port. The registered real app + readiness state are untouched, so
        delegation survives the listener swap.
        """
        if self._host is None or self._port is None:
            return
        await self._teardown_server()
        await self._start_server(self._host, self._port)

    async def _teardown_server(self) -> None:
        """Stop the current uvicorn server + serve task (no effect on the
        socket already closed by the OS; just reaps the dead task)."""
        if self._server is not None:
            self._server.should_exit = True
        if self._task is not None:
            try:
                await asyncio.wait_for(asyncio.shield(self._task), timeout=3.0)
            except (TimeoutError, asyncio.CancelledError):
                self._task.cancel()
                with suppress(asyncio.CancelledError, Exception):
                    await self._task
        self._server = None
        self._task = None

    async def _kill_listener_for_test(self) -> None:
        """Test-only: close the uvicorn listening socket exactly as the asyncio
        proactor does on WinError 64, so a test can drive the self-heal path
        without a real network fault."""
        server = self._server
        for sub in getattr(server, "servers", []) or []:
            sub.close()
            with suppress(Exception):
                await sub.wait_closed()

    async def stop(self) -> None:
        """Stop the bootstrap server (it owns the listening socket)."""
        self._stopping = True
        if self._supervisor_task is not None:
            self._supervisor_task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await self._supervisor_task
            self._supervisor_task = None
        await self._teardown_server()

"""Static assets and the SPA fallback (the built frontend under ``dist/``)."""

from __future__ import annotations

import asyncio
import errno
import gzip
import mimetypes
import os
import stat
import threading
from collections import OrderedDict
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.routing import APIRoute
from fastapi.staticfiles import StaticFiles
from starlette.routing import Match
from starlette.types import Scope

try:
    import brotli as _brotli
except ImportError:
    _brotli = None  # type: ignore[assignment]

from ..fast_bootstrap import ASSET_SUFFIXES, odd_static_name
from ..spa_build import (
    build_is_complete,
    holding_page_html,
    recover_conflicted_index,
)

if TYPE_CHECKING:
    pass

from ._srv import server_module

_EXTRA_MIME_LOCK = threading.Lock()
_EXTRA_MIME_REGISTERED = False
_EXTRA_MIME_TYPES: dict[str, str] = {
    ".avif": "image/avif",
    ".glb": "model/gltf-binary",
    ".hdr": "image/vnd.radiance",
    ".mjs": "text/javascript",
    ".wasm": "application/wasm",
    ".woff2": "font/woff2",
}
_COMPRESSIBLE_ASSET_EXTS = frozenset({".js", ".mjs", ".css", ".svg", ".json", ".map"})
_IMMUTABLE_CACHE_CONTROL = "public, max-age=31536000, immutable"
_ASSET_CACHE_MAX_ITEMS = 64
_ASSET_CACHE_MAX_BYTES = 16 * 1024 * 1024


def _ensure_extra_mime_types() -> None:
    """Register custom WebView MIME types lazily so module import stays fast."""
    global _EXTRA_MIME_REGISTERED
    if _EXTRA_MIME_REGISTERED:
        return
    with _EXTRA_MIME_LOCK:
        if _EXTRA_MIME_REGISTERED:
            return
        for suffix, media_type in _EXTRA_MIME_TYPES.items():
            mimetypes.add_type(media_type, suffix)
        _EXTRA_MIME_REGISTERED = True


def _guess_asset_media_type(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in _EXTRA_MIME_TYPES:
        return _EXTRA_MIME_TYPES[ext]
    _ensure_extra_mime_types()
    guessed, _ = mimetypes.guess_type(str(path))
    return guessed or "application/octet-stream"


def _negotiate_asset_encoding(scope: Scope) -> str | None:
    for raw_name, raw_val in scope.get("headers", ()):
        if bytes(raw_name).lower() == b"accept-encoding":
            lower = bytes(raw_val).decode("latin-1", errors="ignore").lower()
            if _brotli is not None and "br" in lower and "br;q=0" not in lower:
                return "br"
            if "gzip" in lower and "gzip;q=0" not in lower:
                return "gzip"
            return None
    return None


def _request_header(scope: Scope, target: bytes) -> str:
    for raw_name, raw_val in scope.get("headers", ()):
        if bytes(raw_name).lower() == target:
            return bytes(raw_val).decode("latin-1", errors="ignore")
    return ""


class _ImmutableAssets(StaticFiles):
    """Content-hashed ``/assets/*`` static handler with immutable caching, ETag/304,
    pre-compressed ``.br``/``.gz`` sidecar lookup, and a bounded in-memory LRU cache.
    """

    def __init__(self, directory: str) -> None:
        super().__init__(directory=directory)
        self._root = Path(directory).resolve()
        self._cache_lock = threading.Lock()
        self._cache: OrderedDict[tuple[str, int, int, str], tuple[bytes, str]] = OrderedDict()
        self._cache_bytes = 0

    def _cache_get(self, key: tuple[str, int, int, str]) -> tuple[bytes, str] | None:
        with self._cache_lock:
            hit = self._cache.get(key)
            if hit is not None:
                self._cache.move_to_end(key)
            return hit

    def _cache_put(self, key: tuple[str, int, int, str], payload: bytes, media_type: str) -> None:
        size = len(payload)
        if size > _ASSET_CACHE_MAX_BYTES // 4:
            return
        with self._cache_lock:
            old = self._cache.pop(key, None)
            if old is not None:
                self._cache_bytes -= len(old[0])
            while (
                len(self._cache) >= _ASSET_CACHE_MAX_ITEMS
                or self._cache_bytes + size > _ASSET_CACHE_MAX_BYTES
            ) and self._cache:
                _, evicted = self._cache.popitem(last=False)
                self._cache_bytes -= len(evicted[0])
            self._cache[key] = (payload, media_type)
            self._cache_bytes += size

    def _read_compressed_asset(
        self, full_path: Path, mtime_ns: int, size: int, encoding: str
    ) -> tuple[bytes, str]:
        # Vite publishes .gz files for Content-Encoding: gzip. Looking for
        # .gzip recompressed every cold asset on installs without Brotli.
        suffix = ".gz" if encoding == "gzip" else ".br"
        sidecar = full_path.with_name(full_path.name + suffix)
        try:
            sc_stat = sidecar.stat()
            if sc_stat.st_mtime_ns >= mtime_ns and sc_stat.st_size > 0:
                return sidecar.read_bytes(), _guess_asset_media_type(full_path)
        except OSError:
            pass  # No matching pre-compressed sidecar — compress on demand below.
        raw = full_path.read_bytes()
        if encoding == "br" and _brotli is not None:
            compressed = _brotli.compress(raw, quality=4)
        else:
            compressed = gzip.compress(raw, compresslevel=1)
        return compressed, _guess_asset_media_type(full_path)

    def get_path(self, scope: Scope) -> str:
        # Judged as requested: the answer below has this system's separators.
        if odd_static_name(str(scope["path"])):
            raise HTTPException(status_code=404)
        return super().get_path(scope)

    def lookup_path(self, path: str) -> tuple[str, os.stat_result | None]:
        try:
            return super().lookup_path(path)
        except OSError as exc:
            # No file has a name the system refuses. Windows calls one that is too long invalid.
            if exc.errno not in (errno.ENAMETOOLONG, errno.EINVAL):
                raise
            return "", None

    async def get_response(self, path: str, scope: Scope) -> Response:
        method = str(scope.get("method", "GET")).upper()
        if method not in ("GET", "HEAD") or _request_header(scope, b"range"):
            resp = await super().get_response(path, scope)
            if resp.status_code == 200:
                resp.headers.setdefault("Cache-Control", _IMMUTABLE_CACHE_CONTROL)
            return resp

        try:
            full_path_str, stat_result = await asyncio.to_thread(self.lookup_path, path)
        except OSError:  # a file that cannot be read: the base class answers it
            return await super().get_response(path, scope)
        if stat_result is None or not stat.S_ISREG(stat_result.st_mode):
            return await super().get_response(path, scope)

        full_path = Path(full_path_str)
        etag = f'W/"{stat_result.st_size:x}-{stat_result.st_mtime_ns:x}"'
        if_none_match = _request_header(scope, b"if-none-match")
        if if_none_match and etag in if_none_match:
            return Response(
                status_code=304,
                headers={
                    "ETag": etag,
                    "Cache-Control": _IMMUTABLE_CACHE_CONTROL,
                    "Vary": "Accept-Encoding",
                },
            )

        ext = full_path.suffix.lower()
        encoding = _negotiate_asset_encoding(scope) if ext in _COMPRESSIBLE_ASSET_EXTS else None
        if encoding is not None and stat_result.st_size >= 1024:
            cache_key = (full_path_str, stat_result.st_mtime_ns, stat_result.st_size, encoding)
            cached = self._cache_get(cache_key)
            if cached is None:
                payload, media_type = await asyncio.to_thread(
                    self._read_compressed_asset,
                    full_path,
                    stat_result.st_mtime_ns,
                    stat_result.st_size,
                    encoding,
                )
                self._cache_put(cache_key, payload, media_type)
            else:
                payload, media_type = cached
            headers = {
                "Cache-Control": _IMMUTABLE_CACHE_CONTROL,
                "ETag": etag,
                "Content-Encoding": encoding,
                "Vary": "Accept-Encoding",
                "Content-Length": str(len(payload)),
            }
            return Response(
                content=b"" if method == "HEAD" else payload,
                media_type=media_type,
                headers=headers,
            )

        _ensure_extra_mime_types()
        # The validated path and stat above also serve ordinary fonts, icons
        # and raster images. Avoid a second filesystem round trip per asset.
        resp = self.file_response(full_path_str, stat_result, scope)
        if resp.status_code == 200:
            resp.headers["Cache-Control"] = _IMMUTABLE_CACHE_CONTROL
            resp.headers.setdefault("ETag", etag)
            if ext in _COMPRESSIBLE_ASSET_EXTS:
                resp.headers.setdefault("Vary", "Accept-Encoding")
        return resp


def _is_backend_path(path: str) -> bool:
    """Paths the SPA catch-all must never claim: the API and the sockets."""
    return path == "/api" or path.startswith(("/api/", "/ws"))


class _SpaFallbackRoute(APIRoute):
    """The SPA catch-all, invisible to API and socket paths.

    A plain ``GET /{full_path:path}`` partially matches EVERY path, so the
    router answered an unknown ``POST /api/...`` with 405 and ``Allow: GET`` —
    pointing a client at a GET that does not exist — and a bare ``GET /api``
    with the SPA's HTML. Declining backend paths lets the router answer
    honestly: 404 for a route that does not exist, 405 only for a real route
    asked with the wrong method.
    """

    def matches(self, scope: Scope) -> tuple[Match, Scope]:
        if scope.get("type") == "http" and _is_backend_path(scope.get("path", "")):
            return Match.NONE, {}
        return super().matches(scope)


if TYPE_CHECKING:
    from dodaios.ui.web.server_parts._host_state import WebServerHostState as _HostBase
else:
    _HostBase = object


class StaticAssetsMixin(_HostBase):
    """Static assets and the SPA fallback (the built frontend under ``dist/``)."""

    def _register_static_or_spa(self, app: FastAPI) -> None:
        if self.cfg.ui.dev_mode:
            return

        # An install without dist/ would otherwise sit on "Updating…" forever
        # with nothing in the log (issue #1057).
        server_module().missing_build_watch.note_startup(server_module().INDEX_FILE)

        if server_module().ASSETS_DIR.is_dir():
            app.mount(
                "/assets",
                _ImmutableAssets(directory=str(server_module().ASSETS_DIR)),
                name="assets",
            )

        @app.get("/", include_in_schema=False, response_model=None)
        async def _spa_root() -> FileResponse | HTMLResponse:
            # Off the loop: deciding between the index and the holding page
            # reads index.html and stats every asset it references. On a disk
            # that is busy paging in a cold boot that took long enough to show
            # up in a loop-stall stack (2026-08-26, BUG-189).
            return await asyncio.to_thread(self._spa_index_response)

        async def _spa_fallback(
            full_path: str,
        ) -> FileResponse | HTMLResponse | JSONResponse:
            # API and socket paths never reach this handler: _SpaFallbackRoute
            # declines them, so the router answers 404 / 405 itself.
            target = await asyncio.to_thread(
                server_module().dist_file, server_module().DIST_DIR, full_path
            )
            if target is not None:
                _ensure_extra_mime_types()
                return FileResponse(str(target))
            # A missing asset (image/script/font) gets an honest 404, never the
            # SPA index: an <img> that receives HTML with a 200 renders as a
            # permanently broken image — the browser treats the load as a
            # success and never retries (sidebar-logo regression, 2026-07-18).
            if PurePosixPath(full_path).suffix.lower() in ASSET_SUFFIXES:
                return JSONResponse({"detail": "Not Found"}, status_code=404)
            return await asyncio.to_thread(self._spa_index_response)

        app.router.add_api_route(
            "/{full_path:path}",
            _spa_fallback,
            methods=["GET"],
            include_in_schema=False,
            response_model=None,
            route_class_override=_SpaFallbackRoute,
        )

    def _spa_index_response(self) -> FileResponse | HTMLResponse:
        # An index.html whose own entry bundle is not on disk is worse than no
        # index.html at all: the window paints the boot splash, the module
        # script 404s, and nothing further runs — no React, no bundle watch, no
        # preload recovery — so the only thing left is the 20-second blank-window
        # watchdog. A rebuild deletes dist/assets while leaving the previous
        # index.html in place for about two seconds (measured 2026-08-22), and
        # every window that loads during those two seconds is stuck there. The
        # holding page below says what is happening and comes back on its own.
        # See dodaios/ui/web/spa_build.py.
        if server_module().INDEX_FILE.is_file() and build_is_complete(
            server_module().INDEX_FILE, server_module().DIST_DIR
        ):
            server_module().missing_build_watch.clear()
            return FileResponse(
                str(server_module().INDEX_FILE),
                headers={
                    "Cache-Control": "no-store, max-age=0",
                    "Pragma": "no-cache",
                },
            )
        recovered = recover_conflicted_index(server_module().INDEX_FILE, server_module().DIST_DIR)
        if recovered is not None:
            server_module().missing_build_watch.clear()
            return HTMLResponse(
                content=recovered,
                headers={
                    "Cache-Control": "no-store, max-age=0",
                    "Pragma": "no-cache",
                },
            )
        return self._spa_placeholder_response(
            build_missing=server_module().missing_build_watch.observe(server_module().INDEX_FILE)
        )

    @staticmethod
    def _spa_placeholder_response(*, build_missing: bool = False) -> HTMLResponse:
        """The boot splash, while dist/ is between two builds.

        It is deliberately the SAME splash the window opens with — same ground,
        same ring, same assistant name — because a rebuild is not a different
        program taking over the window. Resolving the theme is left to a two-line
        inline script reading the very key `frontend/index.html` reads, which
        also takes a synchronous `load_config()` off the one event loop that is
        simultaneously serving every asset of the build that is landing.

        It waits for a COMPLETE build instead of reloading on a timer: the page
        polls the entry document and reloads only once the answer is no longer
        itself. A blind `<meta http-equiv="refresh">` reloads into the same
        half-written dist over and over, which is the flicker rather than the
        cure.
        """
        return HTMLResponse(
            content=holding_page_html(build_missing=build_missing),
            status_code=200,
            headers={
                "Cache-Control": "no-store, max-age=0",
                "Pragma": "no-cache",
            },
        )

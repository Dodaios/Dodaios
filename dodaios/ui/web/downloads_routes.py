"""REST routes that save a file to the user's local Downloads folder.

Why this exists: the desktop shell renders the UI inside pywebview (WebView2 /
Edge Chromium on Windows). pywebview ships with ``settings['ALLOW_DOWNLOADS']``
defaulting to ``False`` — its EdgeChromium handler then *silently cancels* every
browser download (blob ``<a download>``, ``Content-Disposition: attachment``).
So the client-side download that works in a plain browser produces a "success"
toast but no file on the desktop. To put a file where the user expects it, the
backend writes it directly to the user's Downloads folder
(:func:`dodaios.platform.user_dirs.downloads_dir`: the Windows known folder, the
XDG download folder on Linux) and reports the absolute path back for the toast.

This mirrors the Outputs view, which already takes the native path on the
desktop (``open_path.reveal_in_folder`` / ``open_file``) instead of a browser
download.

Endpoints:
    GET  /api/downloads/capabilities   {native_file_actions, platform}
    POST /api/downloads/save           Write base64 bytes to ~/Downloads
    POST /api/downloads/canopy         Save the pinned offline Windows installer
    POST /api/downloads/canopy/start   Start the installed studio on a desktop click
    POST /api/downloads/canopy/update  Replace an installed studio older than the pin
    POST /api/downloads/reveal         Open the OS file manager with a saved file selected
    POST /api/downloads/open           Open a saved file with its default app

``POST /save``, ``/reveal`` and ``/open`` are **desktop-only**: they are gated on
``app.state.native_file_actions`` (True on a local desktop run, False on a
headless VPS) and 404 when False — on a server the file would land on / open on
the *server's* disk, not the user's machine, so the frontend keeps the browser
download there. Loopback-only (server binds 127.0.0.1) — no auth token needed.

Why ``/reveal`` + ``/open`` exist: dragging a file OUT of the embedded WebView is
not reliably possible on ANY OS (WebView2's HTML5 drag-and-drop is broken;
WKWebView/WebKitGTK lack the Chromium ``DownloadURL`` drag format). So instead of
a broken drag, the UI offers a one-click "reveal in the file manager" — from
which the user drags the REAL file natively, anywhere, on every OS — plus a
plain "open".
"""
from __future__ import annotations

import asyncio
import base64
import binascii
import logging
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from dodaios.core.path_safety import UnsafePathError, contained_path
from dodaios.platform import detect_platform, user_dirs

# Reuse the proven collision-avoidance helper from the sessions save path
# instead of duplicating it (the two save flows share the same ~/Downloads
# semantics). Importing the module only defines a router; no side effects.
from dodaios.ui.web.sessions_routes import _avoid_collision

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/downloads", tags=["downloads"])

# A generous ceiling for a UI-initiated save (transcripts, a share-card PNG).
# Guards against a runaway/abusive body even though the server is loopback-only.
_MAX_BYTES = 25 * 1024 * 1024  # 25 MiB

# Characters illegal in a Windows filename (the strictest of the three OSes);
# replaced with '_' so one sanitizer keeps the name portable everywhere.
_ILLEGAL_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


class SaveFileRequest(BaseModel):
    """Save-to-Downloads request — filename + base64 content (text or binary)."""

    filename: str = Field(min_length=1, max_length=255)
    content_b64: str


class SaveFileResponse(BaseModel):
    """Absolute saved path for the toast, plus filename and byte count."""

    saved_path: str
    filename: str
    bytes_written: int


@router.get("/capabilities")
def downloads_capabilities(request: Request) -> dict[str, Any]:
    """Report whether the backend can save straight to the local Downloads folder.

    True only on a local desktop run (set by the launcher); False on a headless
    VPS, where writing to ``~/Downloads`` would target the *server's* disk, not
    the user's machine. The frontend uses this to decide between a backend save
    (desktop) and a normal browser download (VPS/browser).
    """
    native = bool(getattr(request.app.state, "native_file_actions", False))
    return {"native_file_actions": native, "platform": detect_platform()}


def _safe_basename(filename: str) -> str:
    """Reduce *filename* to a single portable basename (defense-in-depth).

    Strips any directory part and traversal, replaces characters illegal on
    Windows, and falls back to ``download`` when nothing usable remains. The
    frontend already builds safe names; this guarantees it regardless.
    """
    # Drop any path component — handle both separators explicitly so a Windows
    # path posted from a non-Windows client (or vice versa) is still flattened.
    base = filename.replace("\\", "/").rsplit("/", 1)[-1].strip()
    base = _ILLEGAL_FILENAME_CHARS.sub("_", base)
    base = base.strip(" .")  # no leading/trailing dots or spaces (Windows)
    if not base or base in (".", ".."):
        return "download"
    return base[:255]


@router.post("/save", response_model=SaveFileResponse)
async def save_to_downloads(
    request: Request, body: SaveFileRequest
) -> SaveFileResponse:
    """Write base64-decoded *content* to ``~/Downloads`` and return the path.

    Desktop-only (gated on ``native_file_actions``). On a name collision a
    ``-1``, ``-2`` … suffix is appended — never overwrites. Returns the absolute
    path so the UI can show exactly where the file landed.
    """
    native = bool(getattr(request.app.state, "native_file_actions", False))
    if not native:
        # On a server this would write to the server's disk. The frontend takes
        # the browser-download path there, so this route should not be reached.
        raise HTTPException(status_code=404, detail="native-file-actions-disabled")

    try:
        data = base64.b64decode(body.content_b64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(status_code=400, detail="invalid-base64") from exc
    if len(data) > _MAX_BYTES:
        raise HTTPException(status_code=413, detail="file-too-large")

    filename = _safe_basename(body.filename)
    downloads = user_dirs.downloads_dir()
    downloads.mkdir(parents=True, exist_ok=True)
    target = _avoid_collision(contained_path(downloads, filename))

    target.write_bytes(data)
    log.info("DownloadSave: %s (%d bytes)", target, len(data))
    return SaveFileResponse(
        saved_path=str(target),
        filename=target.name,
        bytes_written=len(data),
    )


_OUTPUTS_URL_RE = re.compile(
    r"^/api/outputs/(?P<slug>[^/]+)/files/(?P<rel>.+)/(?:download|raw|page|view)$"
)
_APPSHOT_LIBRARY_URL_RE = re.compile(r"^/api/appshot/library/(?P<shot_id>[^/]+)/image$")


class SaveFromUrlRequest(BaseModel):
    """Copy an app-served file directly into ~/Downloads (desktop only)."""

    url: str = Field(min_length=1, max_length=4096)
    filename: str | None = Field(default=None, max_length=255)


async def _resolve_app_download_source(request: Request, raw_url: str) -> tuple[Path, str]:
    """Resolve an app-served relative URL to its existing local source file.

    Only accepts the three sanctioned file-serving routes (outputs artifacts,
    chat local-media, and appshot library items) and delegates authorization
    and path-containment to the exact same resolvers those GET routes use.
    """
    parsed = urlsplit(raw_url.strip())
    if parsed.scheme or parsed.netloc or not parsed.path.startswith("/api/"):
        raise HTTPException(status_code=400, detail="unsupported-download-url")

    decoded_path = unquote(parsed.path)

    m_out = _OUTPUTS_URL_RE.match(decoded_path)
    if m_out:
        from dodaios.ui.web.outputs_routes import _resolve_artifact_target

        source = await asyncio.to_thread(
            _resolve_artifact_target,
            request,
            m_out.group("slug"),
            m_out.group("rel"),
        )
        return source, source.name

    if decoded_path == "/api/agent-chat/local-media":
        from dodaios.agent_chat.media import MEDIA_TYPES
        from dodaios.platform.open_path import ChatOpenRejected, prepare_chat_open
        from dodaios.ui.web.surface_security import foreign_site_initiated, is_loopback_request

        if not is_loopback_request(request.scope) or foreign_site_initiated(request.scope):
            raise HTTPException(status_code=404, detail="local media unavailable")
        qs = parse_qs(parsed.query)
        file_path = (qs.get("path") or [""])[0]
        cwd = (qs.get("cwd") or [""])[0]
        if not file_path:
            raise HTTPException(status_code=400, detail="missing-media-path")
        try:
            source = await asyncio.to_thread(prepare_chat_open, file_path, cwd or None)
        except ChatOpenRejected as exc:
            raise HTTPException(status_code=404, detail="local media unavailable") from exc
        mime = MEDIA_TYPES.get(source.suffix.lower(), "") if source.is_file() else ""
        if not mime or mime == "image/svg+xml":
            raise HTTPException(status_code=404, detail="local media unavailable")
        return source, source.name

    m_shot = _APPSHOT_LIBRARY_URL_RE.match(decoded_path)
    if m_shot:
        from dodaios.appshot import media_library as library
        from dodaios.ui.web.appshot_routes import _library_id

        qs = parse_qs(parsed.query)
        variant = (qs.get("variant") or ["original"])[0]
        if variant not in ("original", "edited"):
            raise HTTPException(status_code=400, detail="invalid-variant")
        shot_id = _library_id(m_shot.group("shot_id"))
        item = await asyncio.to_thread(library.get_item, shot_id, variant)
        if item is None or not item.path.is_file():
            raise HTTPException(status_code=404, detail="file-not-found")
        return item.path, item.path.name

    raise HTTPException(status_code=400, detail="unsupported-download-url")


@router.post("/save-from-url", response_model=SaveFileResponse)
async def save_from_url_to_downloads(
    request: Request, body: SaveFromUrlRequest
) -> SaveFileResponse:
    """Copy an app-served file directly on disk into ``~/Downloads``.

    Desktop-only (gated on ``native_file_actions``). Avoids base64-encoding
    large videos in browser memory and works around pywebview silently
    cancelling ``<a download>`` links.
    """
    _require_native(request)
    source, default_name = await _resolve_app_download_source(request, body.url)
    if not source.is_file():
        raise HTTPException(status_code=404, detail="file-not-found")

    filename = _safe_basename(body.filename or default_name)
    # Keep the source's file extension if the caller passed a display label without one.
    if source.suffix and not Path(filename).suffix:
        filename = _safe_basename(f"{filename}{source.suffix}")

    downloads = user_dirs.downloads_dir()
    downloads.mkdir(parents=True, exist_ok=True)
    target = _avoid_collision(contained_path(downloads, filename))

    await asyncio.to_thread(shutil.copy2, source, target)
    size = target.stat().st_size
    log.info("DownloadSaveFromUrl: %s -> %s (%d bytes)", source, target, size)
    return SaveFileResponse(
        saved_path=str(target),
        filename=target.name,
        bytes_written=size,
    )


class PathRequest(BaseModel):
    """A single absolute path to a previously-saved download."""

    path: str = Field(min_length=1, max_length=4096)


def _require_native(request: Request) -> None:
    """404 unless this is a local desktop run (native file actions enabled).

    On a headless VPS the file lives on the server's disk, so revealing/opening
    it would act on the server, not the user's machine — the frontend must not
    reach these routes there.
    """
    if not bool(getattr(request.app.state, "native_file_actions", False)):
        raise HTTPException(status_code=404, detail="native-file-actions-disabled")


async def _require_local_canopy_action(request: Request, *, installer: bool = False) -> str:
    """Keep both studio actions native, authenticated, local and input-free."""
    _require_native(request)
    platform = detect_platform()
    if platform not in (("win32",) if installer else ("win32", "linux", "darwin")):
        raise HTTPException(status_code=404, detail="canopy-unsupported-platform")

    from dodaios.ui.web import peer_owner, surface_security

    # Keep the global browser lock policy. Even an authenticated relay, control
    # client or separately trusted development origin cannot request a copy.
    scope = request.scope
    if (
        "authorization" in request.headers
        or request.headers.getlist("sec-fetch-site") != ["same-origin"]
        or not surface_security.is_loopback_request(scope)
        or surface_security._relay_indicator_present(scope)
        or any(name.startswith("x-forwarded-") for name in request.headers)
        or not surface_security.scope_origin_is_trusted(scope, required=True)
        or not peer_owner.peer_is_local_user(scope)
        or not surface_security.credentials_valid(scope)
    ):
        raise HTTPException(status_code=403, detail="local-desktop-required")

    # No path, URL, process arguments, digest or other input, even in a
    # chunked request. Reject the first non-empty chunk without buffering it.
    if scope.get("query_string"):
        raise HTTPException(status_code=400, detail="canopy-input-not-allowed")
    async for chunk in request.stream():
        if chunk:
            raise HTTPException(status_code=400, detail="canopy-input-not-allowed")
    return platform


@router.post("/canopy/start")
async def start_canopy_station(request: Request, response: Response) -> dict[str, bool]:
    """An explicit click starts the installed player without opening a browser."""
    platform = await _require_local_canopy_action(request)
    from dodaios.ui.web.canopy_start import start_installed_studio

    try:
        await asyncio.to_thread(start_installed_studio, platform)
    except (OSError, ValueError) as exc:
        log.warning("Canopy startup unavailable (%s)", type(exc).__name__)
        raise HTTPException(status_code=409, detail="canopy-start-unavailable") from exc
    response.headers["Cache-Control"] = "no-store"
    return {"started": True}


@router.post("/canopy/update")
async def update_canopy_station(request: Request, response: Response) -> dict[str, str]:
    """Opening the campus first replaces an installation older than this app."""
    await _require_local_canopy_action(request, installer=True)
    from dodaios.ui.web.canopy_update import update_installed_studio

    try:
        state = await asyncio.to_thread(update_installed_studio)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        log.warning("Campus update failed: %s", exc)
        raise HTTPException(status_code=409, detail="canopy-update-failed") from exc
    response.headers["Cache-Control"] = "no-store"
    return {"state": state}


@router.post("/canopy")
async def save_canopy_installer(request: Request, response: Response) -> dict[str, str]:
    """Save only the bundled release on an explicit local Windows desktop request."""
    await _require_local_canopy_action(request, installer=True)
    from dodaios.ui.web.canopy_download import save_verified_installer

    try:
        target = await asyncio.to_thread(save_verified_installer)
    except (OSError, ValueError) as exc:
        log.warning("Canopy installer unavailable (%s)", type(exc).__name__)
        raise HTTPException(status_code=409, detail="canopy-installer-unavailable") from exc
    response.headers["Cache-Control"] = "no-store"
    return {"saved_path": str(target)}


def _resolve_saved_file(path_str: str) -> Path:
    """Resolve *path_str* to an existing file inside the user's ~/Downloads.

    Fail-closed path safety: the path is fully resolved (so ``..`` traversal and
    symlinks cannot escape) and must sit inside ``~/Downloads`` — the only place
    ``/save`` ever writes. This keeps a compromised/renderer-supplied path from
    revealing or opening arbitrary files on disk. Raises an HTTPException on any
    miss; never returns an out-of-tree or missing path.
    """
    try:
        p = contained_path(user_dirs.downloads_dir(), path_str)
    except UnsafePathError as exc:
        raise HTTPException(status_code=403, detail="path-outside-downloads") from exc
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="invalid-path") from exc
    if not p.is_file():
        raise HTTPException(status_code=404, detail="file-not-found")
    return p


@router.post("/reveal")
def reveal_download(request: Request, body: PathRequest) -> dict[str, Any]:
    """Open the OS file manager with the saved file selected/highlighted.

    Desktop-only. The user then drags the REAL file from the file manager to any
    target (folder, browser upload zone, chat) — a native OS drag the embedded
    WebView cannot do itself. Cross-platform via ``open_path.reveal_in_folder``
    (Explorer ``/select`` on Windows, ``open -R`` on macOS, folder on Linux).
    """
    _require_native(request)
    target = _resolve_saved_file(body.path)
    from dodaios.platform.open_path import reveal_in_folder

    revealed = reveal_in_folder(target)
    log.info("DownloadReveal: %s (revealed=%s)", target, revealed)
    return {"revealed": revealed}


@router.post("/open")
def open_download(request: Request, body: PathRequest) -> dict[str, Any]:
    """Open the saved file with the OS default application. Desktop-only.

    Cross-platform via ``open_path.open_file`` (``os.startfile`` / ``open`` /
    ``xdg-open``). Returns ``{opened: false}`` if no launcher could be invoked.
    """
    _require_native(request)
    target = _resolve_saved_file(body.path)
    from dodaios.platform.open_path import is_program_like, open_file, reveal_in_folder

    # A program-like download is revealed in its folder, never launched.
    launcher = reveal_in_folder if is_program_like(target) else open_file
    opened = launcher(target)
    log.info("DownloadOpen: %s (opened=%s)", target, opened)
    return {"opened": opened}

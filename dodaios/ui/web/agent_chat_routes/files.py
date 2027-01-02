"""Attachments, folder picking and the live event stream."""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import sys
from pathlib import Path
from typing import Any, BinaryIO

from fastapi import (
    APIRouter,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)

from dodaios.agent_chat import attachments as chat_attachments
from dodaios.agent_chat.archived_speech import mark_archived_speech
from dodaios.agent_chat.media import has_preview_image, restore_preview_images
from dodaios.agent_chat.service import (
    SUBSCRIBER_DROPPED,
)
from dodaios.ui.web import agent_chat_routes as _r
from dodaios.ui.web.agent_chat_routes.models import (
    PickFolderBody,
)

router = APIRouter()


# ------------------------------------------------------------------ attachments


@router.post("/attachments", summary="Drop, paste or pick files into a chat composer")
async def attach_files(
    request: Request,
    files: list[UploadFile] | None = File(default=None),  # noqa: B008
    paths: str | None = Form(default=None),  # noqa: B008
    session_id: str | None = Form(default=None),  # noqa: B008
    cwd: str | None = Form(default=None),  # noqa: B008
    voice_session_id: str | None = Form(default=None),  # noqa: B008
    provider: str = Form(default=""),  # noqa: B008
    surface: str = Form(default="agent"),  # noqa: B008
) -> dict[str, Any]:
    """Hold files for the message the person is still typing.

    Two inputs, either or both:

    * ``paths`` — newline-separated real locations. An Explorer or Finder drag
      usually carries them, and inside the desktop shell the host resolves one
      for every dropped file (``dodaios/ui/native_drop.py``). A path already
      inside the chat's folder is referenced where it lies; anything else is
      copied in.
    * ``files`` — raw bytes, for everything with no path at all: a screenshot
      pasted from the clipboard, an image dragged off a web page.

    Nothing is sent. Each file is stored, then READ — an image described by a
    vision-capable model, a document extracted — and the result comes back for
    the composer to hold and post with the message. That reading is the whole
    point: a chat can be answered by a coding CLI or a text-only model, so
    without it the person drops a picture, types "what is wrong here", and the
    model receives a filename.

    Which folder the copies land in, in order: the open session's, the
    composer's own ``cwd``, then the surface's default working directory. So an
    attach works before the first message, when no session exists yet.
    """
    svc = await _r._async_service(request)
    if voice_session_id:
        from dodaios.live.runtime import active
        from dodaios.ui.web.live_routes import _composer_cwd

        voice_session = next(
            (
                s
                for s in active()
                if s.session_id == voice_session_id and s.is_active and s.composer_available
            ),
            None,
        )
        if voice_session is None:
            raise HTTPException(409, "The selected voice call is no longer available.")
        session_id, cwd, surface = None, await _composer_cwd(request, voice_session), "jarvis"
    folder = ""
    if session_id:
        session = svc.store.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="session not found")
        folder = session.cwd or ""
    if not folder:
        try:
            folder = _r._validate_cwd(cwd) or ""
        except HTTPException:
            # A composer whose remembered folder has gone (a moved checkout, a
            # detached drive) must still be able to take a file — the surface's
            # own directory below always exists.
            folder = ""
    if not folder:
        folder = svc.default_cwd(surface if surface in _r.SURFACE_NAMES else "agent")

    # The spooled upload file itself, not its bytes: a screen recording streams
    # to disk instead of being read into memory whole.
    uploads = [(upload.filename or "file", upload.file) for upload in files or []]

    try:
        found = await chat_attachments.ingest(
            folder,
            paths=(paths or "").splitlines(),
            uploads=uploads,
            provider=provider,
            always_copy=bool(voice_session_id),
            # These CLIs get the picture itself with the message, so a vision
            # description (and its 4-picture cap) would only be a worse copy.
            describe_images=not (
                provider in {"claude", "codex", "glm"}
                and not voice_session_id
                and surface != "jarvis"
            ),
        )
    except chat_attachments.AttachmentError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    return {"attachments": _attachment_rows(folder, found), "cwd": folder}


def _attachment_rows(folder: str, found: list[Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in found:
        # Each file says where it lies: a new thread can end up in a worktree without it.
        row = {**item.to_dict(), "folder": folder}
        # An image still being read in the background tells the composer to
        # poll /attachments/analysis for the finished description.
        status, _reading = chat_attachments.pending_analysis(folder, item.reference)
        if status != "none":
            row["pending"] = True
        rows.append(row)
    return rows


@router.get(
    "/attachments/analysis",
    summary="Poll one attachment's background reading",
    openapi_extra={"x-jarvis-readonly": True},
)
def attachment_analysis(cwd: str, reference: str) -> dict[str, Any]:
    """The vision reading of one attached image, once it finishes.

    ``POST /attachments`` answers as soon as the bytes are stored; the image
    describe keeps running and this route reports ``running`` until the row
    is ``ready`` — or ``none`` when there is no reading to wait for.
    """
    folder = _r._validate_cwd(cwd)
    status, row = chat_attachments.pending_analysis(folder, reference)
    if status == "ready" and row is not None:
        return {"status": "ready", "analysis": row.to_dict()}
    return {"status": status}


@router.get(
    "/attachments/file",
    summary="Show one attached picture or video in the composer",
    openapi_extra={"x-jarvis-readonly": True},
)
async def attachment_file(cwd: str, reference: str) -> Any:
    """Stream an attached image or video back for the composer's thumbnail.

    A file dragged in by path (the Appshots gallery, Explorer inside the
    desktop shell) never passes its bytes through the window, so the composer
    has nothing to draw. ``reference`` is the attachment's own reference from
    :func:`attach_files`, ``cwd`` the folder that call answered with. Only a
    picture or video that resolves INSIDE that folder is served — symlinks
    included — and never SVG, which can carry script.
    """
    from fastapi.responses import FileResponse
    from starlette.background import BackgroundTask

    from dodaios.agent_chat.media import MEDIA_TYPES
    from dodaios.agentic_ide import drops

    folder = _r._validate_cwd(cwd)
    relative = drops.dereference(reference)
    if not folder or not relative:
        raise HTTPException(status_code=404, detail="attachment not found")

    def _open() -> tuple[Path, BinaryIO] | None:
        inside = drops.within_workspace(str(Path(folder) / relative), folder)
        if inside is None:
            return None
        target = Path(folder).resolve() / inside
        mime = MEDIA_TYPES.get(target.suffix.lower(), "")
        if not mime.startswith(("image/", "video/")) or mime == "image/svg+xml":
            return None
        try:
            return (target, drops._open_resolved(target)) if target.is_file() else None
        except OSError as exc:
            _r.log.info("attachment: %s was replaced while it was opened (%s)", inside, exc)
            return None

    opened = await asyncio.to_thread(_open)
    if opened is None:
        raise HTTPException(status_code=404, detail="attachment not found")
    target, handle = opened
    return FileResponse(
        # What is open is sent, whatever lies at the path by now. Windows keeps an open
        # file from being replaced, and has no name for it.
        target if sys.platform == "win32" else f"/dev/fd/{handle.fileno()}",
        stat_result=os.fstat(handle.fileno()),
        background=BackgroundTask(handle.close),
        media_type=MEDIA_TYPES[target.suffix.lower()],
        content_disposition_type="inline",
        headers={"Cache-Control": "private, max-age=300", "X-Content-Type-Options": "nosniff"},
    )


@router.get(
    "/local-media",
    summary="Stream a picture, video or sound a chat link names on this computer",
    openapi_extra={"x-jarvis-readonly": True},
)
async def local_media_file(request: Request, path: str, cwd: str = "") -> Any:
    """Serve the bytes of a media file a chat message links to.

    ``path`` is the link target as the chat wrote it — an absolute path, a
    ``~/`` one, a ``file:`` URI or a relative name resolved inside ``cwd``
    (the chat's folder) — resolved by the same rules as ``/open-path``. Only
    a picture, video or sound is served, never SVG (it can carry script), and
    only to the app's own window: a request another site started, or one that
    did not come from this machine, gets a 404.
    """
    from fastapi.responses import FileResponse

    from dodaios.agent_chat.media import MEDIA_TYPES
    from dodaios.platform.open_path import ChatOpenRejected, prepare_chat_open
    from dodaios.ui.web.surface_security import foreign_site_initiated, is_loopback_request

    if not is_loopback_request(request.scope) or foreign_site_initiated(request.scope):
        raise HTTPException(status_code=404, detail="local media unavailable")
    try:
        target = await asyncio.to_thread(prepare_chat_open, path, cwd or None)
    except ChatOpenRejected as exc:
        raise HTTPException(status_code=404, detail="local media unavailable") from exc
    mime = MEDIA_TYPES.get(target.suffix.lower(), "") if target.is_file() else ""
    if not mime or mime == "image/svg+xml":
        raise HTTPException(status_code=404, detail="local media unavailable")
    return FileResponse(
        target,
        media_type=mime,
        content_disposition_type="inline",
        headers={
            "Cache-Control": "private, no-store",
            "Content-Security-Policy": "default-src 'none'; sandbox",
            "X-Content-Type-Options": "nosniff",
        },
    )


# ------------------------------------------------------------------ folders


@router.post("/pick-folder")
async def pick_folder(body: PickFolderBody, request: Request) -> dict[str, Any]:
    """Open the system folder dialog (desktop only) and return the choice."""
    (await _r._async_service(request))
    try:
        from dodaios.agentic_ide import native_picker
    except Exception as exc:  # noqa: BLE001 — no picker module on this install
        raise HTTPException(status_code=501, detail="no folder dialog here") from exc
    result = await asyncio.to_thread(native_picker.choose_folder, start=body.start)
    if result.error:
        raise HTTPException(status_code=501, detail=result.error)
    return {"path": result.path, "cancelled": result.cancelled}


def _folder_check(path: str) -> dict[str, Any]:
    p = Path(os.path.expanduser(path.strip())) if path.strip() else None
    ok = bool(p and p.is_dir())
    return {"ok": ok, "path": str(p.resolve()) if ok and p else path}


@router.get("/check-folder")
async def check_folder(path: str = Query(...)) -> dict[str, Any]:
    return await asyncio.to_thread(_r._folder_check, path)


# ------------------------------------------------------------------ stream


async def _name_model(svc: Any, session_id: str) -> None:
    """An opened thread without a model asks its CLI's record for it."""
    from dodaios.agent_chat import thread_model

    try:
        await thread_model.fill_in(svc, session_id)
    except (sqlite3.Error, OSError, ValueError, RuntimeError):
        # The thread works without the name.
        _r.log.warning("agent chat %s: model not read", session_id, exc_info=True)


def _recent_frame(store: Any, session_id: str) -> str:
    """Only show complete, top-level message pairs from the current conversation."""
    recent: list[dict[str, Any]] = []
    for event in store.recent_chat_events(session_id):
        payload = event["payload"]
        if not isinstance(payload, dict) or payload.get("voice_transcript"):
            recent = []
            continue
        if event["kind"] != "assistant_text":
            if event["kind"] != "user_message" or any(
                payload.get(key) for key in ("origin", "author", "steered")
            ):
                recent = []
                continue
        elif not recent or any(
            payload.get(key) for key in ("agent_id", "media_only", "fast_ack")
        ):
            continue
        recent.append(event)
    # Let the full snapshot restore legacy review images before painting them.
    if not recent or any(has_preview_image(event) for event in recent):
        return ""
    return json.dumps({"type": "recent", "events": recent}, ensure_ascii=False)


async def _send_recent(ws: WebSocket, store: Any, session_id: str) -> None:
    if ws.query_params.get("recent") == "1" and hasattr(store, "recent_chat_events"):
        frame = await asyncio.to_thread(_recent_frame, store, session_id)
        if frame:
            await ws.send_text(frame)


def _restore_preview_frame(session: Any, frame: str) -> str:
    data = json.loads(frame)
    restore_preview_images(session, data["events"])
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


async def _snapshot_events(
    ws: WebSocket, svc: Any, session: Any, after: int
) -> tuple[list[dict[str, Any]], int] | None:
    session_id = session.session_id
    if session.surface == "agent" and after == 0 and ws.query_params.get("pages") == "1":
        through = await asyncio.to_thread(svc.store.last_seq, session_id)
        cursor = 0
        while cursor < through:
            frame, cursor = await asyncio.to_thread(
                svc.store.snapshot_page, session_id, cursor, through
            )
            if not frame:
                await ws.close(code=1013, reason="history changed; reconnect")
                return None
            if ".cache" in frame and "screens" in frame:
                frame = await asyncio.to_thread(_restore_preview_frame, session, frame)
            await ws.send_text(frame)
        return [], cursor
    events = await asyncio.to_thread(svc.store.list_events, session_id, after_seq=after)
    if session.surface == "agent":
        await asyncio.to_thread(restore_preview_images, session, events)
    if session.surface == "jarvis":
        events = await asyncio.to_thread(
            mark_archived_speech, events, getattr(ws.app.state, "session_store", None)
        )
    last = events[-1]["seq"] if events else after
    if after == 0 and ws.query_params.get("pages") == "1" and len(events) > 96:
        # Voice archives need a whole-conversation pass to match legacy calls.
        # Send the annotated result in small frames so parsing yields to input.
        for start in range(0, len(events), 96):
            frame = await asyncio.to_thread(
                json.dumps, {"type": "history", "events": events[start : start + 96]},
                separators=(",", ":"), ensure_ascii=False,
            )
            await ws.send_text(frame)
        return [], last
    return events, last


async def _send_snapshot(ws: WebSocket, svc: Any, session: Any, after: int) -> int | None:
    """Send the snapshot frame; return its last seq, or None when the stream ends here."""
    session_id = session.session_id
    snapshot_data = await _snapshot_events(ws, svc, session, after)
    if snapshot_data is None:
        return None
    events, last_seq = snapshot_data
    current = await asyncio.to_thread(svc.store.get_session, session_id)
    if current is None:
        await ws.close(code=4404, reason="session not found")
        return None
    if current.cleared_seq > last_seq:
        await ws.close(code=1013, reason="history changed; reconnect")
        return None
    d = current.to_dict()
    d["running"] = _r._reported_running(svc, session_id)
    d["pending_approvals"] = svc.pending_approvals(session_id)
    d["pending_questions"] = svc.pending_questions(session_id)
    parked = getattr(svc, "parked_work", None)
    d["parked_waiting"] = parked.active_agents(session_id) if parked is not None else {}
    # A long history can be many megabytes. Keep the same text frame as
    # send_json, without serializing every tool result on the serving loop.
    snapshot = await asyncio.to_thread(
        json.dumps,
        {"type": "snapshot", "session": d, "events": events},
        separators=(",", ":"),
        ensure_ascii=False,
    )
    await ws.send_text(snapshot)
    # A resumed cursor can already include the launch. Deliver tails as live
    # frames, after all pages, without advancing the durable event sequence.
    previews = getattr(svc.store, "tool_previews", None)
    if d["running"] and previews is not None:
        for event in await asyncio.to_thread(previews, session_id):
            await ws.send_json({"type": "event", "event": event})
    return last_seq


@router.websocket("/sessions/{session_id}/ws")
async def session_stream(ws: WebSocket, session_id: str) -> None:
    """Snapshot + live events for one session.

    First frame: ``{"type": "snapshot", "session": {...}, "events": [...]}``
    with every persisted event after ``?after=<seq>`` (default 0 = all).
    Then ``{"type": "event", "event": {...}}`` per live event, and a
    ``{"type": "ping"}`` every 20 s of silence so a proxy keeps the socket.
    """
    await ws.accept()
    svc = await asyncio.to_thread(_r._ws_service, ws)
    if svc is None:
        await ws.close(code=1011, reason="agent chat not ready")
        return
    session = await asyncio.to_thread(svc.store.get_session, session_id)
    if session is None:
        await ws.close(code=4404, reason="session not found")
        return
    try:
        after = int(ws.query_params.get("after") or 0)
    except ValueError:
        after = 0

    # Subscribe BEFORE reading the snapshot so nothing falls between the two.
    q = svc.subscribe(session_id)
    try:
        if after == 0:
            await _send_recent(ws, svc.store, session_id)
        if session.surface in ("jarvis", "society"):
            from dodaios.agent_chat.send_queue import close_orphans

            await close_orphans(svc, session_id)
        ensure = getattr(svc, "ensure_remote_reattach", None)
        if callable(ensure):
            await ensure(session_id)
        last_seq = await _send_snapshot(ws, svc, session, after)
        if last_seq is None:
            return

        async def _reader() -> None:
            # The client sends nothing meaningful; reading detects the close.
            # Any receive error ends the stream (AP-20) — swallowed here so
            # the task never carries an unretrieved exception; the loop below
            # sees ``reader.done()`` and stops.
            try:
                while True:
                    await ws.receive_text()
            except Exception as exc:  # noqa: BLE001 — a closed socket is the normal end
                _r.log.debug("agent chat ws %s reader ended: %s", session_id, exc)

        reader = asyncio.create_task(_reader())
        naming = asyncio.create_task(_name_model(svc, session_id))
        try:
            while not reader.done():
                getter = asyncio.ensure_future(q.get())
                done, _ = await asyncio.wait(
                    {getter, reader}, timeout=_r._WS_PING_S, return_when=asyncio.FIRST_COMPLETED
                )
                if getter not in done:
                    getter.cancel()
                    if reader in done:
                        break
                    await ws.send_json({"type": "ping"})
                    continue
                ev = getter.result()
                if ev is SUBSCRIBER_DROPPED:
                    # This reader fell too far behind and the service let it
                    # go: close, so the client reconnects from its last seq
                    # and the snapshot brings back what it missed.
                    await ws.close(code=1013, reason="stream fell behind; reconnect")
                    break
                # Persisted events carry seq; transient deltas carry 0. Skip
                # persisted ones the snapshot already had.
                seq = int(ev.get("seq") or 0)
                if seq and seq <= last_seq:
                    continue
                if seq:
                    last_seq = seq
                await ws.send_json({"type": "event", "event": ev})
        finally:
            reader.cancel()
            naming.cancel()
    except WebSocketDisconnect:
        pass
    except Exception as exc:  # noqa: BLE001 — any socket error ends the stream (AP-20)
        _r.log.debug("agent chat ws %s ended: %s", session_id, exc)
    finally:
        svc.unsubscribe(session_id, q)

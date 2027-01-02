"""Turning a multipart upload into the ``(path, bytes)`` pairs staging wants.

The browser sends one part per file. A folder drop needs the relative path of
each file too, and ``webkitRelativePath`` is not part of what a multipart body
carries — so the UI sends a parallel ``paths`` field holding a JSON array in
the same order as the files.

Reading happens with a ceiling rather than whole. FastAPI writes the whole
form to disk before a route runs, so the ceiling of the request itself lies in
:class:`UploadRoute`, which counts while the body arrives; the one per file is
checked on what was read. The count is checked before the first read, because
refusing a dropped home directory should not cost two thousand file reads first.

This module is deliberately the only bridge between FastAPI and
``dodaios.core.uploads`` — the staging rules themselves stay framework-free and
testable without a request.
"""
from __future__ import annotations

import json
from collections.abc import Callable, Coroutine
from typing import Any, Final

from fastapi import HTTPException, Request, Response, UploadFile
from fastapi.routing import APIRoute
from starlette.types import Message, Receive

from dodaios.core.uploads import (
    MAX_UPLOAD_FILE_BYTES,
    MAX_UPLOAD_FILE_COUNT,
    MAX_UPLOAD_TOTAL_BYTES,
    UploadRejected,
)

#: The files, and beside each its part header and its path.
_MAX_REQUEST_BYTES: Final[int] = MAX_UPLOAD_TOTAL_BYTES + MAX_UPLOAD_FILE_COUNT * 1024


def _too_large() -> str:
    return f"The upload is larger than {MAX_UPLOAD_TOTAL_BYTES // (1024 * 1024)} MB in total."


def limited_receive(receive: Receive, limit: int, detail: str) -> Receive:
    """Wrap ``receive`` so a body stops at ``limit`` bytes, whatever it declared."""
    seen = 0

    async def counting() -> Message:
        nonlocal seen
        message = await receive()
        if message.get("type") == "http.request":
            seen += len(message.get("body", b""))
            if seen > limit:
                raise HTTPException(status_code=413, detail=detail)
        return message

    return counting


class _UploadRequest(Request):
    def form(self, **_defaults: Any) -> Any:
        # Starlette's own limit is half of what an upload may hold.
        return super().form(max_files=MAX_UPLOAD_FILE_COUNT)


class UploadRoute(APIRoute):
    """An ``APIRoute`` that refuses an oversized multipart body while it arrives."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def limited(request: Request) -> Response:
            if request.headers.get("content-type", "").lower().startswith("multipart/"):
                declared = request.headers.get("content-length", "")
                if declared.isdecimal() and int(declared) > _MAX_REQUEST_BYTES:
                    raise HTTPException(status_code=413, detail=_too_large())
                receive = limited_receive(request.receive, _MAX_REQUEST_BYTES, _too_large())
                request = _UploadRequest(request.scope, receive)
            return await handler(request)

        return limited


def parse_upload_paths(raw: str | None, count: int) -> list[str] | None:
    """The client-supplied relative paths, or ``None`` to fall back to filenames.

    A malformed value is refused rather than ignored: silently falling back
    would flatten a folder upload into a pile of loose files, and the owner
    would only notice once the install produced the wrong thing.
    """
    if raw is None or not raw.strip():
        return None
    try:
        parsed = json.loads(raw)
    except ValueError as exc:
        raise HTTPException(
            status_code=400, detail=f"'paths' is not valid JSON: {exc}"
        ) from exc
    if not isinstance(parsed, list) or not all(isinstance(p, str) for p in parsed):
        raise HTTPException(
            status_code=400, detail="'paths' must be a JSON array of strings."
        )
    if len(parsed) != count:
        raise HTTPException(
            status_code=400,
            detail=(
                f"'paths' has {len(parsed)} entries but {count} files were "
                "uploaded — they must line up."
            ),
        )
    return parsed


async def read_upload_entries(
    files: list[UploadFile],
    paths: str | None = None,
) -> list[tuple[str, bytes]]:
    """Reads the multipart parts into memory, refusing anything oversized.

    Raises ``HTTPException`` — this is the request-facing edge, so the caller
    can let the error travel untouched.
    """
    if not files:
        raise HTTPException(status_code=400, detail="No files were uploaded.")
    if len(files) > MAX_UPLOAD_FILE_COUNT:
        raise HTTPException(
            status_code=400,
            detail=(
                f"{len(files)} files were uploaded — the limit is "
                f"{MAX_UPLOAD_FILE_COUNT}."
            ),
        )

    supplied = parse_upload_paths(paths, len(files))
    entries: list[tuple[str, bytes]] = []
    total = 0
    for index, upload in enumerate(files):
        path = (supplied[index] if supplied else "") or upload.filename or ""
        # One byte past the ceiling is enough to know it is too large.
        data = await upload.read(MAX_UPLOAD_FILE_BYTES + 1)
        if len(data) > MAX_UPLOAD_FILE_BYTES:
            limit_mb = MAX_UPLOAD_FILE_BYTES // (1024 * 1024)
            raise HTTPException(
                status_code=413,
                detail=f"'{path or upload.filename}' is larger than {limit_mb} MB.",
            )
        total += len(data)
        if total > MAX_UPLOAD_TOTAL_BYTES:
            raise HTTPException(status_code=413, detail=_too_large())
        entries.append((path, data))
    return entries


def upload_http_error(exc: UploadRejected) -> HTTPException:
    """The staging rejection, as the HTTP answer the owner will read."""
    return HTTPException(status_code=exc.status_code, detail=exc.message)


def upload_limits() -> dict[str, Any]:
    """The ceilings, so the UI can state them instead of guessing."""
    return {
        "max_file_bytes": MAX_UPLOAD_FILE_BYTES,
        "max_total_bytes": MAX_UPLOAD_TOTAL_BYTES,
        "max_file_count": MAX_UPLOAD_FILE_COUNT,
    }

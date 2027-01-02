"""Terminal targets, workspace files, the text editor and file entries, recents."""

from __future__ import annotations

import asyncio
import mimetypes
import re
from dataclasses import asdict
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request
from fastapi.responses import FileResponse

from dodaios.agentic_ide import file_editing
from dodaios.ui.web import agentic_ide_routes as _r
from dodaios.ui.web.agentic_ide_routes.models import (
    CopyWorkspaceEntryRequest,
    DeleteWorkspaceEntryRequest,
    EditorBackupRequest,
    EditorTabsRequest,
    GrantOutsideFileRequest,
    MoveWorkspaceEntryRequest,
    OpenTerminalTargetRequest,
    PythonIntelRequest,
    RecentsResponse,
    ReplaceInFilesRequest,
    RestoreWorkspaceEntryRequest,
    SaveWorkspaceFileRequest,
    WorkspaceEntryRequest,
    WorkspaceFilePreviewResponse,
    WorkspaceTextFileResponse,
)

router = APIRouter()


_TERMINAL_LOCATION_SUFFIX = re.compile(
    r"(?:#L[1-9]\d*(?::[1-9]\d*)?|:[1-9]\d*(?::[1-9]\d*)?|"
    r"\([1-9]\d*(?:,[1-9]\d*)?\))$",
    re.IGNORECASE,
)


def _printed_path(printed: str) -> Path:
    """The path a terminal printed, unquoted and without a line locator.

    Neither resolved nor confined: see :func:`_resolve_terminal_target`.
    """
    value = printed.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'", "`"}:
        value = value[1:-1].strip()
    value = _r._TERMINAL_LOCATION_SUFFIX.sub("", value)
    if not value or any(ord(char) < 32 for char in value):
        raise ValueError("invalid terminal target")

    if value.lower().startswith("file:"):
        from urllib.parse import unquote, urlparse

        parsed = urlparse(value)
        if parsed.scheme.lower() != "file" or parsed.query or parsed.fragment:
            raise ValueError("invalid file URI")
        if parsed.netloc and parsed.netloc.casefold() != "localhost":
            raise ValueError("remote file URI")
        value = unquote(parsed.path)
        # Local Windows file URIs are written as file:///C:/path.
        if len(value) > 2 and value[0] == "/" and value[2] == ":":
            value = value[1:]
        if not value or any(ord(char) < 32 for char in value):
            raise ValueError("invalid file URI")
    elif "://" in value:
        raise ValueError("unsupported URI scheme")
    return Path(value).expanduser()


def _resolve_terminal_target(workspace_folder: str, printed: str) -> Path:
    """Resolve a printed path without letting terminal output escape its workspace.

    Coding-CLI output is untrusted. A modifier-click is deliberate, but it must
    still not turn an OSC-8 payload into an arbitrary local file launcher.
    Relative and absolute paths must therefore resolve inside the pane's own
    workspace, including after symlinks are followed. Common line/column
    locators are accepted because compilers and agents routinely print them.
    """
    root = Path(workspace_folder).expanduser().resolve(strict=True)
    candidate = _r._printed_path(printed)
    if not candidate.is_absolute():
        candidate = root / candidate
    target = candidate.resolve(strict=True)
    try:
        target.relative_to(root)
    except ValueError as exc:
        raise ValueError("terminal target escapes workspace") from exc
    if not (target.is_file() or target.is_dir()):
        raise ValueError("terminal target is not openable")
    return target


_WORKSPACE_PREVIEW_MAX_CHARS = 2 * 1024 * 1024
_WORKSPACE_HEX_PREVIEW_BYTES = 256
_WORKSPACE_FILE_CSP = (
    "default-src 'none'; style-src 'unsafe-inline'; img-src data:; media-src 'self'; sandbox"
)


# Explicit web media types so X-Content-Type-Options: nosniff never fails on OSes
# whose MIME registry omits modern formats (for example `.webp` on Windows).
_WORKSPACE_MEDIA_TYPES: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
    ".ico": "image/x-icon",
    ".avif": "image/avif",
    ".svg": "image/svg+xml",
    ".pdf": "application/pdf",
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".webm": "video/webm",
    ".ogv": "video/ogg",
    ".mov": "video/quicktime",
    ".mkv": "video/x-matroska",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".ogg": "audio/ogg",
    ".oga": "audio/ogg",
    ".opus": "audio/ogg",
    ".m4a": "audio/mp4",
    ".aac": "audio/aac",
    ".flac": "audio/flac",
    ".weba": "audio/webm",
}


def _workspace_media_type(name: str) -> str:
    suffix = Path(name).suffix.lower()
    if suffix in _r._WORKSPACE_MEDIA_TYPES:
        return _r._WORKSPACE_MEDIA_TYPES[suffix]
    return mimetypes.guess_type(name)[0] or "application/octet-stream"


def _resolve_workspace_file(workspace_id: str, path: str) -> Path:
    """Resolve one file inside an open workspace (or folder view) without leaking host paths."""
    session = _r.get_registry().get(workspace_id)
    folder = str(session.folder) if session is not None else _r.folder_of_view(workspace_id)
    if folder is None:
        raise _r.HTTPException(status_code=404, detail="That workspace is not open.")
    try:
        if _r.file_editing.is_outside_key(path):
            target = _r.outside_files.granted_target(str(folder), path)
        else:
            target = _r._resolve_terminal_target(str(folder), path)
    except (OSError, RuntimeError, ValueError) as exc:
        raise _r.HTTPException(
            status_code=404, detail="That workspace file is unavailable."
        ) from exc
    if not target.is_file():
        raise _r.HTTPException(status_code=404, detail="That workspace file is unavailable.")
    return target


def _read_workspace_file_preview(target: Path) -> dict[str, object]:
    """Extract readable text, with a small hexadecimal fallback for any binary."""
    size = target.stat().st_size
    media_type = _r._workspace_media_type(target.name)
    text: str | None = None
    truncated = False

    # Lazy import keeps document parsers off the application boot path (AP-26).
    from dodaios.documents.extract import MAX_DOCUMENT_BYTES, extract_text

    if size <= MAX_DOCUMENT_BYTES:
        extracted = extract_text(target, filename=target.name, mime=media_type)
        if extracted.ok:
            text = extracted.text[: _r._WORKSPACE_PREVIEW_MAX_CHARS]
            truncated = len(extracted.text) > _r._WORKSPACE_PREVIEW_MAX_CHARS

    hex_preview: str | None = None
    if text is None and size > 0:
        with target.open("rb") as handle:
            head = handle.read(_r._WORKSPACE_HEX_PREVIEW_BYTES)
        hex_preview = " ".join(f"{byte:02X}" for byte in head)

    return {
        "name": target.name,
        "size": size,
        "media_type": media_type,
        "text": text,
        "truncated": truncated,
        "hex_preview": hex_preview,
    }


@router.get(
    "/workspaces/{workspace_id}/file",
    summary="View one file from an open workspace",
)
async def get_workspace_file(workspace_id: str, path: str) -> FileResponse:
    """Stream any workspace file for an in-app native viewer.

    Active document formats receive a script-blocking CSP. Resolution follows
    symlinks and rejects every target outside the selected workspace.
    """
    target = await asyncio.to_thread(_r._resolve_workspace_file, workspace_id, path)
    media_type = _r._workspace_media_type(target.name)
    return FileResponse(
        target,
        media_type=media_type,
        filename=target.name,
        content_disposition_type="inline",
        headers={
            "Cache-Control": "no-store",
            "Content-Security-Policy": _r._WORKSPACE_FILE_CSP,
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get(
    "/workspaces/{workspace_id}/file-preview",
    response_model=WorkspaceFilePreviewResponse,
    summary="Preview one file from an open workspace",
)
async def get_workspace_file_preview(workspace_id: str, path: str) -> WorkspaceFilePreviewResponse:
    """Return bounded readable text or a safe hexadecimal fallback."""
    target = await asyncio.to_thread(_r._resolve_workspace_file, workspace_id, path)
    try:
        preview = await asyncio.to_thread(_r._read_workspace_file_preview, target)
    except OSError as exc:
        raise _r.HTTPException(
            status_code=404, detail="That workspace file is unavailable."
        ) from exc
    return _r.WorkspaceFilePreviewResponse(
        workspace_id=workspace_id,
        path=path.replace("\\", "/"),
        **preview,
    )


async def _workspace_folder(workspace_id: str) -> str:
    session = _r.get_registry().get(workspace_id)
    # No open workspace: a thread's folder view (see folder_view.py), checked off the loop.
    folder = session.folder if session else await asyncio.to_thread(_r.folder_of_view, workspace_id)
    if folder is None:
        raise _r.HTTPException(status_code=404, detail="That workspace is not open.")
    return str(folder)


def _text_file_response(
    workspace_id: str, loaded: file_editing.TextFile, path: str | None = None
) -> dict[str, object]:
    """``path`` replaces the loaded path for a file opened from outside the workspace."""
    answer: dict[str, object] = {"workspace_id": workspace_id, **asdict(loaded)}
    if path is not None:
        answer["path"] = path.replace("\\", "/")
    return answer


async def _editor_location(workspace_id: str, path: str) -> tuple[str, str, bool]:
    """Where an editor path lives: (folder, path inside it, outside the workspace).

    A workspace file is addressed relative to the workspace. A file opened
    from outside it (an absolute path) must have been granted by a
    modifier-click; it is then addressed by name inside its own folder, so the
    usual containment and ``.git`` checks still apply.
    """
    folder = await _r._workspace_folder(workspace_id)
    if not _r.file_editing.is_outside_key(path):
        return folder, path, False
    try:
        target = _r.outside_files.granted_target(folder, path)
    except _r.file_editing.EditError as exc:
        raise _r.HTTPException(status_code=404, detail=str(exc)) from exc
    return str(target.parent), target.name, True


@router.get(
    "/workspaces/{workspace_id}/text-file",
    response_model=WorkspaceTextFileResponse,
    summary="Load one workspace file for the code editor",
)
async def get_workspace_text_file(
    workspace_id: str,
    path: str,
    encoding: Annotated[str | None, Query(max_length=40)] = None,
) -> dict[str, object]:
    """The file's exact text plus the version a later save must name.

    Unlike ``/file-preview`` nothing is normalised: indentation, line endings
    and a byte-order mark come back as they are on disk. ``encoding`` forces
    how the bytes are read ("Reopen with encoding"); otherwise it is detected.
    """
    folder, relative, outside = await _r._editor_location(workspace_id, path)
    try:
        loaded = await asyncio.to_thread(
            _r.file_editing.read_text_file, folder, relative, encoding=encoding
        )
    except _r.file_editing.EditError as exc:
        raise _r.HTTPException(status_code=404, detail=str(exc)) from exc
    except OSError as exc:
        raise _r.HTTPException(
            status_code=404, detail="That workspace file is unavailable."
        ) from exc
    return _r._text_file_response(workspace_id, loaded, path if outside else None)


@router.get(
    "/workspaces/{workspace_id}/text-file/version",
    summary="The current version of one file open in the code editor",
)
async def get_workspace_text_file_version(workspace_id: str, path: str) -> dict[str, object]:
    """What the editor polls to notice that an agent changed an open file.

    ``version`` is null when the file no longer exists.
    """
    folder, relative, _ = await _r._editor_location(workspace_id, path)
    try:
        version = await asyncio.to_thread(_r.file_editing.file_version, folder, relative)
    except _r.file_editing.EditError as exc:
        raise _r.HTTPException(status_code=404, detail=str(exc)) from exc
    except OSError as exc:
        # A locked or unreadable file is not a deleted one: answer "try again"
        # so the editor keeps the file as it is instead of marking it deleted.
        _r.log.debug("Agentic IDE editor: version check failed for %s: %s", path, exc)
        raise _r.HTTPException(
            status_code=503, detail="The file could not be read right now."
        ) from exc
    return {"workspace_id": workspace_id, "path": path.replace("\\", "/"), "version": version}


@router.put(
    "/workspaces/{workspace_id}/text-file",
    response_model=WorkspaceTextFileResponse,
    summary="Save editor text over one workspace file",
)
async def save_workspace_text_file(
    workspace_id: str, req: SaveWorkspaceFileRequest
) -> dict[str, object]:
    """Write the editor's text atomically.

    Answers 409 with ``current_version`` when the file changed on disk since
    the editor loaded it, so an agent's edit is never silently overwritten.
    """
    folder, relative, outside = await _r._editor_location(workspace_id, req.path)
    try:
        saved = await asyncio.to_thread(
            _r.file_editing.write_text_file,
            folder,
            relative,
            req.text,
            expected_version=req.expected_version,
            encoding=req.encoding,
            create=req.create,
        )
    except _r.file_editing.EditConflict as exc:
        raise _r.HTTPException(
            status_code=409,
            detail={"message": str(exc), "current_version": exc.current_version},
        ) from exc
    except _r.file_editing.EditError as exc:
        raise _r.HTTPException(status_code=400, detail=str(exc)) from exc
    except OSError as exc:
        _r.log.warning("Agentic IDE editor: save failed for %s: %s", req.path, exc)
        raise _r.HTTPException(status_code=500, detail="The file could not be saved.") from exc
    return _r._text_file_response(workspace_id, saved, req.path if outside else None)


@router.get(
    "/workspaces/{workspace_id}/head-text",
    summary="A workspace file's text at the last commit",
)
async def get_workspace_head_text(workspace_id: str, path: str, ref: str = "") -> dict[str, object]:
    """The committed text the editor's diff view compares against.

    ``ref`` names another commit than HEAD — the base of a pane's review.
    ``text`` is null for a file git does not know (new, or not a repository).
    """
    folder = await _r._workspace_folder(workspace_id)
    if _r.file_editing.is_outside_key(path):
        # A file outside the workspace has no committed version here.
        return {"workspace_id": workspace_id, "path": path.replace("\\", "/"), "text": None}
    try:
        text = await asyncio.to_thread(_r.git_changes.head_text, folder, path, ref)
    except ValueError as exc:
        raise _r.HTTPException(status_code=400, detail=str(exc)) from exc
    return {"workspace_id": workspace_id, "path": path.replace("\\", "/"), "text": text}


@router.get(
    "/workspaces/{workspace_id}/file-list",
    summary="Every file path in a workspace, for Quick Open",
)
async def get_workspace_file_list(workspace_id: str) -> dict[str, object]:
    """Tracked and untracked (not ignored) files; a bounded walk outside git."""
    folder = await _r._workspace_folder(workspace_id)
    try:
        paths, truncated = await asyncio.to_thread(_r.file_editing.list_files, folder)
    except OSError as exc:
        raise _r.HTTPException(status_code=404, detail="Workspace folder not found.") from exc
    return {"workspace_id": workspace_id, "paths": paths, "truncated": truncated}


@router.post(
    "/workspaces/{workspace_id}/entries",
    summary="Create a file or folder in a workspace",
)
async def create_workspace_entry(
    workspace_id: str, req: WorkspaceEntryRequest
) -> dict[str, object]:
    folder = await _r._workspace_folder(workspace_id)
    try:
        created = await asyncio.to_thread(
            _r.file_editing.create_entry, folder, req.path, directory=req.kind == "directory"
        )
    except _r.file_editing.EditError as exc:
        raise _r.HTTPException(status_code=409, detail=str(exc)) from exc
    except OSError as exc:
        _r.log.warning("Agentic IDE editor: create failed for %s: %s", req.path, exc)
        raise _r.HTTPException(status_code=500, detail="It could not be created.") from exc
    return {"workspace_id": workspace_id, "path": created, "kind": req.kind}


@router.post(
    "/workspaces/{workspace_id}/entries/move",
    summary="Rename or move a file or folder in a workspace",
)
async def move_workspace_entry(
    workspace_id: str, req: MoveWorkspaceEntryRequest
) -> dict[str, object]:
    folder = await _r._workspace_folder(workspace_id)
    try:
        moved = await asyncio.to_thread(
            _r.file_editing.rename_entry, folder, req.source, req.destination
        )
    except _r.file_editing.EditError as exc:
        raise _r.HTTPException(status_code=409, detail=str(exc)) from exc
    except OSError as exc:
        _r.log.warning("Agentic IDE editor: rename failed for %s: %s", req.source, exc)
        raise _r.HTTPException(status_code=500, detail="It could not be renamed.") from exc
    return {"workspace_id": workspace_id, "path": moved}


@router.get(
    "/workspaces/{workspace_id}/search",
    summary="Search the text of every file in a workspace",
)
async def search_workspace_files(
    workspace_id: str,
    q: Annotated[str, Query(min_length=1, max_length=1000)],
    regex: bool = False,
    case: bool = False,
    word: bool = False,
    include: Annotated[str, Query(max_length=1000)] = "",
    exclude: Annotated[str, Query(max_length=1000)] = "",
) -> dict[str, object]:
    """Matching lines grouped by file; bounded in matches and time (``truncated``)."""
    folder = await _r._workspace_folder(workspace_id)
    options = _r.file_search.SearchOptions(
        query=q,
        regex=regex,
        case_sensitive=case,
        whole_word=word,
        include=include,
        exclude=exclude,
    )
    try:
        answer = await asyncio.to_thread(_r.file_search.search_workspace, folder, options)
    except _r.file_editing.EditError as exc:
        raise _r.HTTPException(status_code=400, detail=str(exc)) from exc
    return {"workspace_id": workspace_id, **answer}


@router.post(
    "/workspaces/{workspace_id}/search/replace",
    summary="Replace a search's matches in chosen files",
)
async def replace_in_workspace_files(
    workspace_id: str, req: ReplaceInFilesRequest
) -> dict[str, object]:
    """Each file is rewritten atomically; files that changed meanwhile are skipped."""
    folder = await _r._workspace_folder(workspace_id)
    options = _r.file_search.SearchOptions(
        query=req.query,
        regex=req.regex,
        case_sensitive=req.case_sensitive,
        whole_word=req.whole_word,
    )
    try:
        answer = await asyncio.to_thread(
            _r.file_search.replace_in_files, folder, options, req.replacement, req.paths
        )
    except _r.file_editing.EditError as exc:
        raise _r.HTTPException(status_code=400, detail=str(exc)) from exc
    return {"workspace_id": workspace_id, **answer}


@router.post(
    "/workspaces/{workspace_id}/python/{action}",
    summary="Python completions, hover text or definitions for the code editor",
)
async def python_intel(
    workspace_id: str,
    action: Literal["complete", "hover", "definition"],
    req: PythonIntelRequest,
) -> dict[str, object]:
    """Static analysis of the live buffer with the workspace as import root."""
    folder = await _r._workspace_folder(workspace_id)
    handler = {
        "complete": _r.python_intel_module.complete,
        "hover": _r.python_intel_module.hover,
        "definition": _r.python_intel_module.definitions,
    }[action]
    empty: object = None if action == "hover" else []
    if _r.file_editing.is_outside_key(req.path):
        # The workspace is the import root; a file outside it gets no analysis.
        return {"workspace_id": workspace_id, "result": empty}
    try:
        result = await asyncio.wrap_future(
            _r.python_intel_module.submit(
                handler, folder, req.path, req.text, req.line, req.column, empty=empty
            )
        )
    except _r.file_editing.EditError as exc:
        raise _r.HTTPException(status_code=400, detail=str(exc)) from exc
    return {"workspace_id": workspace_id, "result": result}


@router.get(
    "/workspaces/{workspace_id}/editor-state",
    summary="The code editor's open tabs and unsaved text to restore",
)
async def get_editor_state(workspace_id: str) -> dict[str, object]:
    """What the editor had open, and every buffer that was not saved, last run."""
    folder = await _r._workspace_folder(workspace_id)
    state = await asyncio.to_thread(_r.editor_backups.load_state, folder)
    return {"workspace_id": workspace_id, **state}


@router.put(
    "/workspaces/{workspace_id}/editor-state/tabs",
    summary="Remember the code editor's open tabs",
)
async def put_editor_tabs(workspace_id: str, req: EditorTabsRequest) -> dict[str, object]:
    folder = await _r._workspace_folder(workspace_id)
    try:
        await asyncio.to_thread(
            _r.editor_backups.save_tabs,
            folder,
            [tab.model_dump() for tab in req.tabs],
            req.active,
        )
    except _r.file_editing.EditError as exc:
        raise _r.HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True}


@router.put(
    "/workspaces/{workspace_id}/editor-state/backup",
    summary="Keep unsaved editor text across a restart",
)
async def put_editor_backup(workspace_id: str, req: EditorBackupRequest) -> dict[str, object]:
    folder = await _r._workspace_folder(workspace_id)
    try:
        await asyncio.to_thread(
            _r.editor_backups.save_backup,
            folder,
            req.path,
            req.text,
            base_version=req.base_version,
            encoding=req.encoding,
        )
    except _r.file_editing.EditError as exc:
        raise _r.HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True}


@router.delete(
    "/workspaces/{workspace_id}/editor-state/backup",
    summary="Forget the unsaved-text backup of one file",
)
async def delete_editor_backup(workspace_id: str, path: str) -> dict[str, object]:
    folder = await _r._workspace_folder(workspace_id)
    try:
        await asyncio.to_thread(_r.editor_backups.drop_backup, folder, path)
    except _r.file_editing.EditError as exc:
        raise _r.HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True}


@router.post(
    "/workspaces/{workspace_id}/entries/copy",
    summary="Copy a file or folder in a workspace",
)
async def copy_workspace_entry(
    workspace_id: str, req: CopyWorkspaceEntryRequest
) -> dict[str, object]:
    folder = await _r._workspace_folder(workspace_id)
    try:
        copied = await asyncio.to_thread(
            _r.file_editing.copy_entry, folder, req.source, req.destination, unique=req.unique
        )
    except _r.file_editing.EditError as exc:
        raise _r.HTTPException(status_code=409, detail=str(exc)) from exc
    except OSError as exc:
        _r.log.warning("Agentic IDE editor: copy failed for %s: %s", req.source, exc)
        raise _r.HTTPException(status_code=500, detail="It could not be copied.") from exc
    return {"workspace_id": workspace_id, "path": copied}


@router.post(
    "/workspaces/{workspace_id}/entries/delete",
    summary="Delete a file or folder in a workspace",
    openapi_extra={"x-jarvis-dangerous": True},
)
async def delete_workspace_entry(
    workspace_id: str, req: DeleteWorkspaceEntryRequest
) -> dict[str, object]:
    """Move to the system trash; 409 ``trash_unavailable`` asks for a permanent delete.

    A copy of a small entry is kept first; ``undo_token`` (null when it was
    too large) lets the explorer's Undo put it back.
    """
    folder = await _r._workspace_folder(workspace_id)
    token: str | None = None
    try:
        token = await asyncio.to_thread(_r.delete_undo.keep, folder, req.path)
        trashed = await asyncio.to_thread(
            _r.file_editing.delete_entry, folder, req.path, permanent=req.permanent
        )
    except _r.file_editing.TrashUnavailable as exc:
        await asyncio.to_thread(_r.delete_undo.discard, token)
        raise _r.HTTPException(
            status_code=409, detail={"message": str(exc), "trash_unavailable": True}
        ) from exc
    except _r.file_editing.EditError as exc:
        await asyncio.to_thread(_r.delete_undo.discard, token)
        raise _r.HTTPException(status_code=404, detail=str(exc)) from exc
    except OSError as exc:
        await asyncio.to_thread(_r.delete_undo.discard, token)
        _r.log.warning("Agentic IDE editor: delete failed for %s: %s", req.path, exc)
        raise _r.HTTPException(status_code=500, detail="It could not be deleted.") from exc
    return {
        "workspace_id": workspace_id,
        "path": req.path,
        "trashed": trashed,
        "undo_token": token,
    }


@router.post(
    "/workspaces/{workspace_id}/entries/restore",
    summary="Undo a delete in a workspace",
)
async def restore_workspace_entry(
    workspace_id: str, req: RestoreWorkspaceEntryRequest
) -> dict[str, object]:
    folder = await _r._workspace_folder(workspace_id)
    try:
        restored = await asyncio.to_thread(_r.delete_undo.restore, folder, req.token)
    except _r.file_editing.EditError as exc:
        raise _r.HTTPException(status_code=409, detail=str(exc)) from exc
    except OSError as exc:
        _r.log.warning("Agentic IDE editor: restore failed: %s", exc)
        raise _r.HTTPException(status_code=500, detail="It could not be restored.") from exc
    return {"workspace_id": workspace_id, "path": restored}


def _launch_target(folder: str, printed: str) -> Path:
    """A workspace path, or a file the editor opened from outside the workspace."""
    if _r.file_editing.is_outside_key(printed):
        try:
            target = _r.outside_files.granted_target(folder, printed)
        except _r.file_editing.EditError as exc:
            _r.log.debug("Agentic IDE terminal target: not an outside file (%s)", exc)
            return _r._resolve_terminal_target(folder, printed)
        if not target.is_file():
            raise ValueError("outside file is gone")
        return target
    return _r._resolve_terminal_target(folder, printed)


async def _launch_terminal_target(
    request: Request, req: OpenTerminalTargetRequest, *, reveal: bool
) -> dict[str, object]:
    """Open a workspace path, or show it selected in the system file manager.

    This is local-desktop-only: a remote browser would otherwise act on the
    server's screen. Resolution is confined to the addressed open workspace
    before the shared cross-platform opener sees the path.
    """
    if not _r.is_loopback_request(request.scope):
        raise _r.HTTPException(
            status_code=403,
            detail="Terminal paths can only be opened on the computer running Dodaios.",
        )
    if not getattr(request.app.state, "native_file_actions", False):
        raise _r.HTTPException(status_code=404, detail="native file actions unavailable")

    folder = await _r._workspace_folder(req.workspace_id)
    try:
        target = await asyncio.to_thread(_r._launch_target, folder, req.target)
    except (OSError, RuntimeError, ValueError) as exc:
        # One answer for missing, malformed and outside-workspace paths: never
        # disclose through a crafted terminal payload which local file exists.
        raise _r.HTTPException(
            status_code=404, detail="That workspace path is unavailable."
        ) from exc

    from dodaios.platform import open_path

    # A program-like file (a cloned repo's setup.bat behind a "README.md" link)
    # is shown in its folder, never launched.
    program = not reveal and open_path.is_program_like(target)
    opener = open_path.reveal_in_folder if (reveal or program) else open_path.open_file
    opened = await asyncio.to_thread(opener, target)
    kind = "directory" if target.is_dir() else "file"
    _r.log.info(
        "Agentic IDE terminal target: workspace=%s kind=%s reveal=%s opened=%s path=%s",
        req.workspace_id,
        kind,
        reveal,
        opened,
        target,
    )
    return {"opened": bool(opened), "kind": kind, "path": str(target)}


@router.post(
    "/terminal-target/open",
    summary="Open a file or folder linked in an Agentic-IDE terminal",
)
async def open_terminal_target(
    request: Request, req: OpenTerminalTargetRequest
) -> dict[str, object]:
    """Open a modifier-clicked workspace path with the operating-system default."""
    return await _r._launch_terminal_target(request, req, reveal=False)


@router.post(
    "/terminal-target/reveal",
    summary="Show a workspace file or folder in the system file manager",
)
async def reveal_terminal_target(
    request: Request, req: OpenTerminalTargetRequest
) -> dict[str, object]:
    """Show a workspace path selected in the file manager, without launching it.

    A route of its own rather than a flag on ``/terminal-target/open``: a
    backend that does not know it answers 404, where an ignored flag would
    have launched the file.
    """
    return await _r._launch_terminal_target(request, req, reveal=True)


@router.post(
    "/workspaces/{workspace_id}/outside-files",
    summary="Let the code editor open a file the person clicked outside the workspace",
)
async def grant_outside_file(
    request: Request, workspace_id: str, req: GrantOutsideFileRequest
) -> dict[str, object]:
    """A Ctrl/Cmd-click on a file outside the workspace opens it in the editor.

    Terminal output stays untrusted: only this deliberate click, on the
    computer running Dodaios, adds one file to the workspace's list of outside
    files. The answer is the path the editor uses for it: absolute for a file
    outside the workspace, relative for one inside it.
    """
    if not _r.is_loopback_request(request.scope):
        raise _r.HTTPException(
            status_code=403,
            detail="Outside files can only be opened on the computer running Dodaios.",
        )
    folder = await _r._workspace_folder(workspace_id)
    try:
        opened = await asyncio.to_thread(
            _r.outside_files.open_clicked_path,
            folder,
            _r._printed_path(req.path),
            browse_directory=req.browse_directory,
        )
    except (OSError, RuntimeError, ValueError) as exc:
        # EditError is a ValueError too. One answer for every refusal.
        raise _r.HTTPException(status_code=404, detail="That file is unavailable.") from exc
    _r.log.info(
        "Agentic IDE editor: opened path workspace=%s path=%s",
        workspace_id,
        opened["path"],
    )
    return {"workspace_id": workspace_id, **opened}


@router.get(
    "/diagnostics/typescript",
    summary="Project-aware TypeScript diagnostics for a workspace path",
)
async def get_typescript_diagnostics(
    workspace_id: str = Query(..., min_length=1),
    path: str = Query("", max_length=1000),
) -> dict[str, object]:
    """Run read-only ``tsc --noEmit`` against the nearest ``tsconfig.json`` in the workspace."""
    folder = await _r._workspace_folder(workspace_id)
    try:
        report = await asyncio.to_thread(
            _r.ts_diagnostics.run_typescript_diagnostics, folder, path
        )
    except ValueError as exc:
        raise _r.HTTPException(status_code=400, detail=str(exc)) from None
    return {"workspace_id": workspace_id, **report.to_dict()}


@router.get("/recents", response_model=RecentsResponse, summary="Recently opened workspaces")
async def get_recents() -> RecentsResponse:
    """Workspaces opened before, newest first, with their previous layout."""
    entries = await asyncio.to_thread(_r.recents.load)
    return _r.RecentsResponse(
        device_name=_r.device_name(),
        recents=[
            _r.RecentItem(
                path=r.path,
                name=r.name,
                terminals=r.terminals,
                agents=r.agents,
                last_used=r.last_used,
                exists=True,
            )
            for r in entries
        ],
    )


@router.delete("/recents", summary="Forget a recent workspace")
async def delete_recent(path: str) -> dict:
    """Remove one entry from the recents list (the folder itself is untouched)."""
    removed = await asyncio.to_thread(_r.recents.forget, path)
    return {"ok": True, "removed": removed}

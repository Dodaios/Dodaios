"""HTTP API of the personal memory vault (ADR-0044, chunk 5).

* ``GET    /api/memory/vault``                 stats, kinds and the prompt block.
* ``GET    /api/memory/vault/items``           memories (``kind``, ``origin``, ``since``,
  ``until``, ``q``, ``history``, ``sort``, ``subject``, ``offset``/``limit`` paging, ``total``).
* ``GET    /api/memory/vault/subjects``        how many current memories the owner and each
  household member have (the owner's view by speaker).
* ``POST   /api/memory/vault/forget``          forget a selection; answers an undo token.
* ``POST   /api/memory/vault/undo/{undo_id}``  bring a just-forgotten selection back.
* ``POST   /api/memory/vault/items``           add one in the user's words.
* ``PUT    /api/memory/vault/items/{id}``      edit: a new version supersedes it.
* ``POST   /api/memory/vault/items/{id}/pin``  pin or unpin.
* ``POST   /api/memory/vault/items/{id}/end``  mark as no longer true.
* ``DELETE /api/memory/vault/items/{id}``      forget it and every version.
* ``GET    /api/memory/vault/items/{id}/history``
* ``GET    /api/memory/vault/activity``        recent changes.
* ``PUT    /api/memory/vault/items/{id}/scope`` mark it work, private or neither.
* ``GET    /api/memory/vault/expiring``        temporary/ephemeral memories expiring soon.
* ``POST   /api/memory/vault/{id}/extend``     extend a current memory's ``valid_to``.
* ``POST   /api/memory/vault/{id}/promote``    promote a temporary memory to a durable kind.
* ``PUT    /api/memory/vault/items/{id}/sensitive`` never keep it in mind, or allow it again.
* ``GET    /api/memory/vault/export``          zip: ``format=all``, ``bundle`` or ``markdown``.
* ``POST   /api/memory/vault/import``          a bundle zip as the request body.
* ``POST   /api/memory/vault/import/read``     another assistant's export -> review list.
* ``POST   /api/memory/vault/import/save``     save the rows the person kept.

Handlers are plain ``def`` so FastAPI runs them off the event loop. Nothing
here calls a model.
"""

from __future__ import annotations

import io
import secrets
import threading
import time
import zipfile
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from dodaios.memory.vault.models import (
    EVERYONE,
    KINDS,
    ORIGINS,
    OWNER,
    SCOPES,
    Erased,
    Memory,
    Subject,
)

router = APIRouter(prefix="/api/memory/vault", tags=["memory"])

_MAX_IMPORT_BYTES = 100 * 1024 * 1024
#: Largest export of another assistant read in one upload (characters).
_MAX_FOREIGN_CHARS = 20 * 1024 * 1024


class NewMemory(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    kind: str = Field(default="", max_length=20)
    entities: list[str] = Field(default_factory=list, max_length=12)
    pinned: bool = False
    sensitive: bool = False
    valid_to: str | None = Field(default=None, max_length=64)


class EditMemory(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    kind: str = Field(default="", max_length=20)


class ExtendValidityBody(BaseModel):
    new_valid_to: str | None = Field(default=None, min_length=1, max_length=64)
    valid_to: str | None = Field(default=None, min_length=1, max_length=64)


class PromoteBody(BaseModel):
    kind: str = Field(default="reference", min_length=1, max_length=20)


class ForgetMany(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=500)


class PinBody(BaseModel):
    pinned: bool = True


class ScopeBody(BaseModel):
    scope: str = Field(max_length=20)


class SensitiveBody(BaseModel):
    sensitive: bool


class ForeignUpload(BaseModel):
    #: The file name, only to tell JSON from text.
    name: str = Field(default="", max_length=300)
    #: The file's text, read in the browser.
    text: str = Field(default="", max_length=_MAX_FOREIGN_CHARS)
    #: Base64 bytes for binary exports (a zipped chat history); wins over text.
    data_b64: str = Field(default="", max_length=_MAX_FOREIGN_CHARS * 2)


class ForeignItem(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    kind: str = Field(default="", max_length=20)
    extracted: bool = False


class ForeignSave(BaseModel):
    name: str = Field(default="", max_length=300)
    items: list[ForeignItem] = Field(default_factory=list, max_length=500)
    scope: str = Field(default="global", max_length=20)


class PauseBody(BaseModel):
    #: Minutes to pause; None with ``forever`` false resumes learning.
    minutes: int | None = Field(default=None, ge=1, le=60 * 24 * 365)
    forever: bool = False


#: How long a forgotten selection can be brought back (seconds).
UNDO_WINDOW_SECONDS = 60
_undo_lock = threading.Lock()
_undo: dict[str, tuple[float, Erased]] = {}


def _stash_for_undo(erased: Erased) -> str:
    """Hold what was erased in this process only, for the undo window."""
    token = secrets.token_urlsafe(12)
    with _undo_lock:
        _undo[token] = (time.monotonic() + UNDO_WINDOW_SECONDS, erased)
    timer = threading.Timer(UNDO_WINDOW_SECONDS, _drop_undo, (token,))
    timer.daemon = True
    timer.start()
    return token


def _drop_undo(token: str) -> None:
    with _undo_lock:
        _undo.pop(token, None)


def _forget_chains(vault: Any, ids: list[str], reason: str) -> tuple[int, str | None]:
    """Forget each id with its versions. Returns (rows erased, undo token)."""
    erased = vault.forget_many(ids, reason=reason)
    count = len(erased.memories)
    return count, (_stash_for_undo(erased) if count else None)


def _vault() -> Any:
    from dodaios.memory.vault.runtime import active

    vault = active()
    if vault is None:
        raise HTTPException(status_code=503, detail="memory vault is not running")
    return vault


def _changed() -> None:
    from dodaios.memory.vault.runtime import changed

    changed()


def _row(memory: Memory, now: str) -> dict[str, Any]:
    data = memory.to_dict()
    data["current"] = memory.is_current(now)
    data.pop("content_hash", None)
    return data


def _subject(raw: str) -> Subject | None:
    """``None`` keeps today's view (the running turn's subject, the owner's on the desktop);
    ``owner`` is the owner's rows, ``everyone`` every row, anything else one member's."""
    raw = raw.strip()
    if not raw:
        return None
    if raw == "owner":
        return OWNER
    if raw == "everyone":
        return EVERYONE
    try:
        return Subject.member(raw)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _kind(kind: str, text: str) -> str:
    from dodaios.memory.vault.runtime import guess_kind

    kind = kind.strip().lower()
    if not kind:
        return guess_kind(text)
    if kind not in KINDS:
        raise HTTPException(status_code=422, detail=f"unknown kind {kind!r}")
    return kind


@router.get("")
def overview() -> dict[str, Any]:
    from dodaios.memory.vault import lessons
    from dodaios.memory.vault.runtime import budget_chars, prompt_block

    vault = _vault()
    budget = budget_chars()
    block = prompt_block()
    selection = vault.profile_selection(max_chars=budget)
    return {
        "path": str(vault.path),
        "stats": vault.stats(),
        "kinds": list(KINDS),
        "prompt_block": block,
        "in_mind_ids": [m.id for _, memories in selection for m in memories],
        "budget_chars": budget,
        "used_chars": len(vault.profile_block(max_chars=budget)),
        "imported": vault.get_meta("legacy_import") is not None,
        "learning": lessons.metrics(vault),
    }


@router.get("/files")
def files() -> dict[str, Any]:
    """The memory as readable Markdown files, exactly as the export writes them."""
    from dodaios.memory.vault.portable import markdown_files

    vault = _vault()
    rendered = markdown_files(vault)
    order = ["MEMORY.md", *(f"{k}.md" for k in KINDS)]
    return {
        "files": [
            {
                "name": name,
                "kind": name[:-3] if name != "MEMORY.md" else "index",
                "bytes": len(rendered[name].encode()),
                "lines": rendered[name].count("\n"),
                "content": rendered[name],
            }
            for name in order
            if name in rendered
        ]
    }


@router.get("/items")
def items(
    kind: str = Query(default=""),
    origin: str = Query(default=""),
    since: str = Query(default="", max_length=40),
    until: str = Query(default="", max_length=40),
    q: str = Query(default="", max_length=300),
    history: bool = Query(default=False),
    sort: str = Query(default="", pattern="^(|newest)$"),
    subject: str = Query(default="", max_length=80),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=500, ge=1, le=5000),
) -> dict[str, Any]:
    if origin and origin not in ORIGINS:
        raise HTTPException(status_code=422, detail=f"unknown origin {origin!r}")
    whose = _subject(subject)
    vault = _vault()
    now = vault.now()
    if q.strip():
        hits = vault.search(
            q, limit=100, kinds=[kind] if kind else None, include_closed=history, subject=whose
        )
        found = [(h.memory, round(h.score, 3)) for h in hits]
    else:
        found = [
            (m, None)
            for m in vault.list(kind=kind or None, include_closed=history, subject=whose)
        ]
    if origin:
        found = [(m, s) for m, s in found if m.origin == origin]
    if since:
        found = [(m, s) for m, s in found if m.recorded_at[: len(since)] >= since]
    if until:
        found = [(m, s) for m, s in found if m.recorded_at[: len(until)] <= until]
    if sort == "newest":
        found.sort(key=lambda pair: (pair[0].recorded_at, pair[0].id), reverse=True)
    total = len(found)
    page = found[offset : offset + limit]
    rows = [
        {**_row(m, now), **({"score": score} if score is not None else {})} for m, score in page
    ]
    return {
        "items": rows,
        "count": len(rows),
        "total": total,
        "has_more": offset + len(rows) < total,
    }


@router.get("/subjects")
def subjects() -> dict[str, Any]:
    """Who has current memories: the owner's count and one row per household member."""
    owner, members = _vault().subject_counts()
    return {
        "owner": owner,
        "members": [{"ref": ref, "count": count} for ref, count in sorted(members.items())],
    }


@router.post("/items")

@router.post("/items", summary="Remember a fact: add a memory")
def add(body: NewMemory) -> dict[str, Any]:
    vault = _vault()
    try:
        result = vault.remember(
            body.text,
            _kind(body.kind, body.text),
            entities=body.entities,
            origin="user",
            source={"via": "memory section"},
            pinned=body.pinned,
            sensitivity="sensitive" if body.sensitive else "normal",
            valid_to=body.valid_to,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if result.action == "refused":
        raise HTTPException(status_code=422, detail="that looks like a secret; not saved")
    memory = result.memory
    if body.sensitive and memory is not None and memory.sensitivity == "normal":
        vault.set_sensitive(memory.id, True)  # their word now outranks an earlier "Not private"
        memory = vault.get(memory.id)
    _changed()
    return {"action": result.action, "item": _row(memory, vault.now()) if memory else None}


@router.put("/items/{memory_id}", summary="Correct a memory")
def edit(memory_id: str, body: EditMemory) -> dict[str, Any]:
    vault = _vault()
    try:
        result = vault.supersede(
            memory_id,
            body.text,
            kind=_kind(body.kind, body.text) if body.kind else None,
            origin="user",
            source={"via": "memory section"},
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="no such memory") from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if result.action == "refused":
        raise HTTPException(status_code=422, detail="that looks like a secret; not saved")
    _changed()
    memory = result.memory
    return {"action": result.action, "item": _row(memory, vault.now()) if memory else None}


@router.post("/items/{memory_id}/pin", summary="Pin or unpin a memory")
def pin(memory_id: str, body: PinBody) -> dict[str, Any]:
    from dodaios.memory.vault.lessons import note_owner_pin

    vault = _vault()
    memory = vault.get(memory_id)
    if memory is None or not vault.pin(memory_id, body.pinned):
        raise HTTPException(status_code=404, detail="no such memory")
    note_owner_pin(vault, memory)
    _changed()
    return {"ok": True}


@router.post("/items/{memory_id}/end", summary="Mark a memory as no longer true")
def end(memory_id: str) -> dict[str, Any]:
    if not _vault().invalidate(memory_id, reason="ended in the memory section"):
        raise HTTPException(status_code=404, detail="no current memory with that id")
    _changed()
    return {"ok": True}


@router.delete("/items/{memory_id}", summary="Forget a memory and all its versions")
def forget(memory_id: str) -> dict[str, Any]:
    count, token = _forget_chains(_vault(), [memory_id], "forgotten in the memory section")
    if not count:
        raise HTTPException(status_code=404, detail="no such memory")
    _changed()
    return {"forgotten": count, "undo_token": token, "undo_seconds": UNDO_WINDOW_SECONDS}


@router.post("/forget")
def forget_many(body: ForgetMany) -> dict[str, Any]:
    """Forget a selection (each with its versions); undoable for a short time."""
    count, token = _forget_chains(
        _vault(), body.ids, "forgotten in the memory section (selection)"
    )
    if not count:
        raise HTTPException(status_code=404, detail="no such memories")
    _changed()
    return {"forgotten": count, "undo_token": token, "undo_seconds": UNDO_WINDOW_SECONDS}


@router.post("/undo/{undo_id}", summary="Undo forgetting a memory")
def undo_forget(undo_id: str) -> dict[str, Any]:
    """Bring back what a forget just erased, while the undo window is open.

    ``undo_id`` is the ``undo_token`` the forget returned.
    """
    with _undo_lock:
        entry = _undo.pop(undo_id, None)
    if entry is None or entry[0] <= time.monotonic():
        raise HTTPException(status_code=410, detail="the undo window has closed")
    restored = _vault().restore(entry[1])
    _changed()
    return {"restored": restored}


@router.get("/items/{memory_id}/history")
def history(memory_id: str) -> dict[str, Any]:
    vault = _vault()
    versions = vault.history(memory_id)
    if not versions:
        raise HTTPException(status_code=404, detail="no such memory")
    now = vault.now()
    return {"versions": [_row(m, now) for m in versions]}


@router.get("/upcoming")
def upcoming(days: int = Query(default=14, ge=1, le=365)) -> dict[str, Any]:
    """Memories that fall due soon: plans, deadlines, appointments (overdue first)."""
    vault = _vault()
    now = vault.now()
    return {"items": [_row(m, now) for m in vault.upcoming(days=days)]}


@router.get("/expiring")
def expiring(
    within_hours: float = Query(default=48.0, ge=0.0, le=24.0 * 365),
) -> dict[str, Any]:
    """Temporary/ephemeral memories approaching expiry (soonest first)."""
    vault = _vault()
    now = vault.now()
    rows = [_row(m, now) for m in vault.list_expiring(within_hours=within_hours)]
    return {"items": rows, "count": len(rows), "within_hours": within_hours}


@router.post("/{memory_id}/extend")
def extend_validity(memory_id: str, body: ExtendValidityBody) -> dict[str, Any]:
    """Extend a current temporary/ephemeral memory's ``valid_to`` timestamp."""
    target = (body.new_valid_to or body.valid_to or "").strip()
    if not target:
        raise HTTPException(status_code=422, detail="new_valid_to is required")
    vault = _vault()
    try:
        updated = vault.extend_validity(memory_id, target)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="no such memory") from exc
    except ValueError as exc:
        detail = str(exc)
        status = 409 if "no longer current" in detail else 422
        raise HTTPException(status_code=status, detail=detail) from exc
    _changed()
    return {"ok": True, "item": _row(updated, vault.now())}


@router.post("/{memory_id}/promote")
def promote_to_durable(
    memory_id: str,
    body: PromoteBody | None = None,
) -> dict[str, Any]:
    """Promote a current temporary/ephemeral memory into a durable kind."""
    target_kind = body.kind if body is not None else "reference"
    vault = _vault()
    try:
        result = vault.promote_to_durable(memory_id, kind=target_kind)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="no such memory") from exc
    except ValueError as exc:
        detail = str(exc)
        status = 409 if "no longer current" in detail else 422
        raise HTTPException(status_code=status, detail=detail) from exc
    _changed()
    memory = result.memory
    return {"action": result.action, "item": _row(memory, vault.now()) if memory else None}


@router.get("/pause")
def pause_state() -> dict[str, Any]:
    until = _vault().learning_paused_until()
    return {"paused": until is not None, "until": until}


@router.put("/pause")
def pause(body: PauseBody) -> dict[str, Any]:
    """Pause background learning for a while, for good, or resume it."""
    from datetime import datetime, timedelta

    vault = _vault()
    if body.forever:
        vault.pause_learning("forever")
    elif body.minutes:
        end = datetime.fromisoformat(vault.now()) + timedelta(minutes=body.minutes)
        vault.pause_learning(end.isoformat(timespec="seconds"))
    else:
        vault.pause_learning(None)
    until = vault.learning_paused_until()
    return {"paused": until is not None, "until": until}


@router.get("/activity")
def activity(limit: int = Query(default=50, ge=1, le=500)) -> dict[str, Any]:
    vault = _vault()
    entries = vault.audit_log(limit=limit)
    texts = {}
    for entry in entries:
        mid = entry.get("memory_id")
        if mid and mid not in texts:
            memory = vault.get(mid)
            texts[mid] = memory.text if memory else ""
    return {"entries": [{**e, "text": texts.get(e.get("memory_id") or "", "")} for e in entries]}


@router.put("/items/{memory_id}/scope")
def set_scope(memory_id: str, body: ScopeBody) -> dict[str, Any]:
    """Mark a memory work or private, or unmark it (``global``)."""
    if body.scope not in SCOPES:
        raise HTTPException(status_code=422, detail=f"unknown scope {body.scope!r}")
    if not _vault().set_scope(memory_id, body.scope):
        raise HTTPException(status_code=404, detail="no such memory")
    _changed()
    return {"ok": True, "scope": body.scope}


@router.put("/items/{memory_id}/sensitive")
def set_sensitive(memory_id: str, body: SensitiveBody) -> dict[str, Any]:
    """Mark a memory as private (looked up only, never always in mind), or take the mark back."""
    if not _vault().set_sensitive(memory_id, body.sensitive):
        raise HTTPException(status_code=404, detail="no such memory")
    _changed()
    return {"ok": True}


@router.post("/import/read")
async def import_read(body: ForeignUpload) -> dict[str, Any]:
    """Read another assistant's export into a review list; nothing is saved.

    A memory list is read without a model; the person's messages of a chat
    export go through one extraction call per chunk, on the assistant's seat.
    """
    import asyncio

    from dodaios.memory.vault import foreign_import

    vault = _vault()
    if body.data_b64:
        import base64
        import binascii

        try:
            data = base64.b64decode(body.data_b64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise HTTPException(status_code=422, detail="data_b64 is not valid base64") from exc
        parsed = await asyncio.to_thread(foreign_import.parse_upload_bytes, body.name, data)
    else:
        parsed = await asyncio.to_thread(foreign_import.parse_upload, body.name, body.text)
    facts: list[str] = list(parsed.facts)
    extracted: list[str] = []
    model_missing = False
    if parsed.said:
        ask = _extractor()
        if ask is None:
            model_missing = True
        else:
            rows, answered = await foreign_import.extract(parsed.said, ask)
            model_missing = not answered and bool(foreign_import.worth_reading(parsed.said))
            extracted = [r["text"] for r in rows]
    listed = await asyncio.to_thread(foreign_import.candidates, vault, facts)
    found = await asyncio.to_thread(foreign_import.candidates, vault, extracted, extracted=True)
    seen = {row["text"].casefold() for row in listed}
    rows = listed + [row for row in found if row["text"].casefold() not in seen]
    return {
        "candidates": rows[: foreign_import.MAX_CANDIDATES],
        "shape": parsed.shape,
        "messages": len(parsed.said),
        "model_missing": model_missing,
    }


@router.post("/import/save")
def import_save(body: ForeignSave) -> dict[str, Any]:
    """Save the rows the person kept, with origin ``imported``."""
    from dodaios.memory.vault import foreign_import

    vault = _vault()
    try:
        counts = foreign_import.save(
            vault,
            [item.model_dump() for item in body.items],
            file=body.name,
            scope=body.scope,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if counts["added"]:
        _changed()
    return counts


def _extractor() -> Any | None:
    """The model call that reads a chat export, on the assistant's own seat."""
    from dodaios.core.runtime_refs import get_brain_manager
    from dodaios.memory.learning.review import ModelReviewer
    from dodaios.memory.vault import foreign_import

    config = getattr(get_brain_manager(), "_config", None)
    if config is None:
        return None
    return ModelReviewer(
        config,
        system=foreign_import.extract_system_prompt,
        parser=foreign_import.parse_extracted,
        max_tokens=foreign_import.EXTRACT_MAX_TOKENS,
        caller="memory-import",
    )


@router.get("/export")
def export(
    kind: str = Query(default="bundle", alias="format", pattern="^(bundle|markdown|all)$"),
) -> Response:
    from dodaios.memory.vault.portable import (
        everything_zip_bytes,
        export_zip_bytes,
        markdown_files,
    )

    vault = _vault()
    stamp = vault.now()[:10]
    if kind == "all":
        data = everything_zip_bytes(vault)
        name = f"my-memory-{stamp}-all.zip"
    elif kind == "bundle":
        data = export_zip_bytes(vault)
        name = f"my-memory-{stamp}.zip"
    else:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
            for path, text in markdown_files(vault).items():
                zf.writestr(f"my-memory/{path}", text)
        data = buffer.getvalue()
        name = f"my-memory-{stamp}-markdown.zip"
    return Response(
        content=data,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


@router.post("/import", summary="Import memories from an exported bundle")
async def import_bundle(request: Request) -> dict[str, Any]:
    import asyncio

    from dodaios.memory.vault.portable import BundleError
    from dodaios.memory.vault.portable import import_bundle as run_import

    data = await request.body()
    if not data:
        raise HTTPException(status_code=422, detail="send the bundle zip as the request body")
    if len(data) > _MAX_IMPORT_BYTES:
        raise HTTPException(status_code=413, detail="bundle too large")
    vault = _vault()
    try:
        report = await asyncio.to_thread(run_import, vault, data)
    except BundleError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    _changed()
    return report.to_dict()

"""Files dropped, pasted or picked into a chat composer.

The typed chats — the front page and the Agentic IDE's chat mode — take a
sentence and nothing else. Someone with a screenshot of a broken layout has to
describe it in words, which is the one thing a screenshot exists to avoid. The
IDE's TERMINAL panes have taken dropped files since 2026-08 (``drops`` +
``drop_analysis``); the chats were never wired to any of it, so a drop landed
on a bare ``<textarea>`` and the browser navigated away to the file.

This module is that wiring, and it is deliberately thin: everything hard was
already solved one layer down and is reused rather than rewritten.

* :mod:`dodaios.agentic_ide.drops` writes the bytes into the chat's own working
  directory (``.jarvis/drops``, self-ignoring) and hands back a reference the
  agent can open.
* :mod:`dodaios.agentic_ide.drop_analysis` has a vision-capable model describe
  an image and extracts a document's text.
* :func:`dodaios.agentic_ide.prompt_blueprint.attachment_block` lays the result
  out for whatever answers the turn.

Why the description travels with the message rather than the file alone: a
chat can be answered by a coding CLI, by a provider's own API loop, or by
Jarvis' brain, and several of those cannot open an image at all. Sending only
a path means the person drops a picture, types "what is wrong here", and the
model receives a filename and a pronoun. The description is what makes the
gesture work on every seat instead of the maintainer's.

Import-light on purpose (AP-26): the heavy halves are imported inside the
functions, so a boot that never sees an attachment pays nothing for this.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from dodaios.agentic_ide.drops import DropSource

log = logging.getLogger(__name__)

__all__ = [
    "AttachmentError",
    "compose",
    "fill_from_pending",
    "ingest",
    "pending_analysis",
    "settle_pending",
    "to_analysis",
]

class AttachmentError(RuntimeError):
    """The attach carried nothing usable, or the copies could not be written."""


#: Analyses that finish after the attach answered. The composer gets its chips
#: back the moment the bytes are stored; a vision describe is a model call
#: that can take a minute on a local brain, so it runs in the background and
#: the message send picks the result up by (folder, reference)
#: (:func:`fill_from_pending`, :func:`to_analysis`). A ``None`` row means the
#: reading is still in flight; bounded and short-lived — an analysis nobody
#: sends within the window is simply never used.
_PENDING_TTL_S = 900.0
_PENDING_MAX = 200
_pending: dict[tuple[str, str], tuple[float, Any | None]] = {}
_pending_lock = threading.Lock()
_pending_tasks: set[asyncio.Task[None]] = set()


def _pending_key(folder: Path, reference: str) -> tuple[str, str]:
    return (str(folder.expanduser().resolve()), reference)


def _is_image_name(name: str) -> bool:
    """Whether ``name`` reads as an image — the same mime guess ``_analyze`` makes."""
    import mimetypes

    return (mimetypes.guess_type(name)[0] or "").startswith("image/")


def _launch_analysis(folder: Path, readable: list[tuple[str, bytes, str]]) -> None:
    """Describe the images in the background; mark each reference in flight."""
    now = time.monotonic()
    with _pending_lock:
        for _name, _data, reference in readable:
            _pending[_pending_key(folder, reference)] = (now + _PENDING_TTL_S, None)

    async def run() -> None:
        try:
            analysed = await _analyze(readable)
        except Exception:  # broad-except: background vision task must never raise unhandled
            log.info("chat attach: background analysis failed", exc_info=True)
            analysed = []
        _remember(folder, readable, analysed)

    task = asyncio.create_task(run())
    _pending_tasks.add(task)
    task.add_done_callback(_pending_tasks.discard)


def _remember(
    folder: Path,
    readable: list[tuple[str, bytes, str]],
    analysed: list[Any],
) -> None:
    """Store finished readings by (folder, reference); drop the in-flight marks."""
    now = time.monotonic()
    by_reference = {item.reference: item for item in analysed}
    with _pending_lock:
        for _name, _data, reference in readable:
            key = _pending_key(folder, reference)
            row = by_reference.get(reference)
            if row is None:
                _pending.pop(key, None)
            else:
                _pending[key] = (now + _PENDING_TTL_S, row)
        for key in [k for k, (until, _row) in _pending.items() if until <= now]:
            _pending.pop(key, None)
        while len(_pending) > _PENDING_MAX:
            _pending.pop(next(iter(_pending)))


async def settle_pending() -> None:
    """Await every in-flight background analysis (tests, shutdown paths)."""
    while _pending_tasks:
        await asyncio.gather(*tuple(_pending_tasks), return_exceptions=True)


def pending_analysis(cwd: str | Path | None, reference: str) -> tuple[str, Any | None]:
    """``("running" | "ready" | "none", row)`` for one attachment's background reading."""
    if not cwd:
        return "none", None
    key = _pending_key(Path(cwd), reference)
    with _pending_lock:
        found = _pending.get(key)
        if found is None:
            return "none", None
        until, row = found
        if until <= time.monotonic():
            _pending.pop(key, None)
            return "none", None
        return ("ready", row) if row is not None else ("running", None)


def fill_from_pending(items: list[Any], *, cwd: str | Path | None) -> list[Any]:
    """Swap in readings that finished after the attach answered.

    ``items`` are the rows :func:`to_analysis` rebuilt from what the composer
    hands back; only a file whose ``detail`` is still empty is touched, and
    only when the background pass stored a reading for the same folder and
    reference. Anything else — a document already extracted, a file never
    analysed — comes back untouched.
    """
    if not cwd or not items:
        return items
    root = str(Path(cwd).expanduser().resolve())
    now = time.monotonic()
    out: list[Any] = []
    with _pending_lock:
        for item in items:
            found = _pending.get((root, item.reference))
            if found is None or item.detail or found[0] <= now or found[1] is None:
                out.append(item)
                continue
            out.append(found[1])
    return out


#: How far back a Dodaios chat's earlier pictures stay forwardable.
_EARLIER_PICTURES_MS = 24 * 3600 * 1000
#: At most this many earlier pictures are re-registered per message.
_EARLIER_PICTURES_MAX = 20
#: How many of a conversation's newest events are searched for earlier pictures.
EARLIER_PICTURES_EVENTS = 400


def _upload_path(root: Path, reference: str) -> Path:
    """The file a chat attachment reference names, refused unless inside ``root``."""
    from dodaios.agentic_ide.drops import dereference
    from dodaios.core.image_references import ImageReferenceError

    raw = dereference(reference)
    path = (root / raw).resolve()
    if not raw or not path.is_relative_to(root) or not path.is_file():
        raise ImageReferenceError("Image is outside the chat folder or missing.")
    return path


def handoff_context(cwd: str, attachments: list[Any], *, session_id: str) -> str:
    """Register only the images selected on THIS message, inside its own folder.

    Client-provided paths are untrusted. No URL fetching, parent traversal or
    symlink escape may turn an attachment into access to another private file.
    The IDs stay valid for later messages of the conversation
    (:func:`refresh_handoffs`), so "yes, send an agent" a message after the
    screenshot still hands the screenshot over.
    """
    from dodaios.core.image_references import get_store, instruction

    refs = []
    missing = []
    root = Path(cwd).expanduser().resolve()
    for index, item in enumerate(attachments, 1):
        if item.kind != "image":
            continue
        try:
            refs.append(get_store().add_file(
                "chat:" + session_id, _upload_path(root, item.reference),
                source=f"upload #{index}",
            ))
        except (OSError, ValueError):
            # No raw client paths in logs or error text; the ordinal identifies the chip.
            missing.append(str(index))
    note = instruction(refs, lasting=True)
    if missing:
        note += (
            "\nVisual handoff unavailable for attachment(s) " + ", ".join(missing)
            + ". Do not send a task requiring those images or claim they were attached; "
            "ask the user to attach them again."
        )
    return note


def handoff_references(attachments: list[Any]) -> list[str]:
    """What a ``user_message`` keeps so :func:`refresh_handoffs` finds its pictures again."""
    return [str(item.reference) for item in attachments if item.kind == "image"]


def refresh_handoffs(
    cwd: str, events: list[dict[str, Any]], *, session_id: str, now_ms: int | None = None
) -> list[str]:
    """Register the pictures of this conversation's earlier messages again.

    Their IDs are the ones those messages carried (``add_file`` derives them
    from the file), so a picture shown a few messages ago, or before an app
    restart emptied the reference store, can still go with a work order. Only
    pictures of the last 24 hours, at most the newest
    :data:`_EARLIER_PICTURES_MAX`, and only files still inside the chat folder
    under the same checks as a new upload. Returns the registered IDs.
    """
    import time

    from dodaios.core.image_references import get_store

    root = Path(cwd).expanduser().resolve()
    since = (now_ms if now_ms is not None else int(time.time() * 1000)) - _EARLIER_PICTURES_MS
    references: list[str] = []
    for event in reversed(events):
        if event.get("kind") != "user_message" or int(event.get("ts_ms") or 0) < since:
            continue
        listed = (event.get("payload") or {}).get("visual_references")
        for reference in reversed(listed if isinstance(listed, list) else []):
            if isinstance(reference, str) and reference not in references:
                references.append(reference)
        if len(references) >= _EARLIER_PICTURES_MAX:
            break
    refs = []
    for reference in references[:_EARLIER_PICTURES_MAX]:
        try:
            refs.append(get_store().add_file(
                "chat:" + session_id, _upload_path(root, reference),
                source="upload, earlier message", fresh=False,
            ))
        except (OSError, ValueError):  # deleted or moved since: that picture is just not offered
            continue
    return refs


def _source_of(dropped: Path, checked: bool) -> Path:
    return dropped if checked else dropped.resolve()


async def ingest(
    cwd: str | Path,
    *,
    paths: list[str] | None = None,
    uploads: Sequence[tuple[str, DropSource]] | None = None,
    provider: str = "",
    always_copy: bool = False,
    describe_images: bool = True,
    checked: bool = False,
) -> list[Any]:
    """Store what was dropped in ``cwd`` and read what is in it.

    Images are described by a vision model in the BACKGROUND — the call can
    take a minute on a local brain and the composer must not wait; the
    reading lands in :func:`fill_from_pending` for the message send to pick
    up. Documents are still extracted before this returns.

    ``paths`` are real locations the browser managed to hand over (an Explorer
    or Finder drag usually carries them, and inside the desktop shell the host
    resolves them for every drop). ``uploads`` are ``(name, bytes)`` for
    everything with no path at all — a pasted screenshot, an image dragged off
    a web page. An upload may also be an open binary file (the web server's
    spooled copy), so a large one streams to disk instead of into memory.

    A path already inside ``cwd`` is referenced where it lies; anything else is
    copied in, because an agent's reach outside its working directory is
    neither guaranteed nor silent.

    ``checked`` paths are resolved ones that passed an approval check: one that a
    link has replaced since is refused instead of followed.

    Returns ``drop_analysis.DropAnalysis`` entries — one per file, in the order
    they arrived. Raises :class:`AttachmentError` when nothing usable was
    carried; an analysis that fails costs the description and nothing else, so
    the file still travels.
    """
    from dodaios.agentic_ide import drops

    folder = Path(cwd).expanduser()  # noqa: ASYNC240 — string work; the stat below is threaded
    if not await asyncio.to_thread(folder.is_dir):
        raise AttachmentError(f"Not a folder: {folder}")

    # (name, reference) for EVERY attached file, in arrival order. A file that is
    # never analysed (a 60 MB screen recording) still travels, so it must still
    # come back: an empty answer reads as "nothing usable" in the composer.
    attached: list[tuple[str, str]] = []
    # (name, bytes, reference) for everything attached — the reference travels
    # with the bytes so a description can never drift onto another file.
    readable: list[tuple[str, bytes, str]] = []
    to_copy: list[tuple[str, DropSource]] = []

    for raw in paths or []:
        candidate = (raw or "").strip()
        if not candidate:
            continue
        inside = drops.within_workspace(candidate, folder)
        if inside is not None and not always_copy:
            reference = drops.reference(inside, agent=provider)
            attached.append((Path(inside).name, reference))
            try:
                here = await asyncio.to_thread(folder.resolve)
                body = await asyncio.to_thread(drops.read_for_analysis, here / inside)
            except OSError as exc:
                # The reference still ships; the file simply goes undescribed.
                log.info("chat attach: %r not readable for analysis (%s)", inside, exc)
            else:
                if body is not None:
                    readable.append((Path(inside).name, body, reference))
            continue
        # expanduser() is string work; the stat itself goes to a worker thread
        # (a dropped file may live on a slow network share). The copy streams
        # from the path, so a large recording is never held in memory.
        dropped = Path(candidate).expanduser()  # noqa: ASYNC240
        if not await asyncio.to_thread(dropped.is_file):
            log.info("chat attach: unreadable dropped path %r", candidate)
            continue
        to_copy.append((dropped.name, await asyncio.to_thread(_source_of, dropped, checked)))

    for name, source in uploads or []:
        to_copy.append((name or "file", source))

    # ``store`` skips empty entries silently, so they are dropped HERE instead —
    # that keeps ``stored[i]`` paired with ``to_copy[i]`` positionally.
    sizes = await asyncio.to_thread(lambda: [drops.size_of(src) for _n, src in to_copy])
    to_copy = [pair for pair, size in zip(to_copy, sizes, strict=True) if size != 0]

    if to_copy:
        try:
            stored = await asyncio.to_thread(drops.store, folder, to_copy)
        except drops.DropError as exc:
            raise AttachmentError(str(exc)) from exc
        for item, (_original, source) in zip(stored, to_copy, strict=True):
            reference = drops.reference(item.relative_path, agent=provider)
            attached.append((item.name, reference))
            # A file too large to analyse still ships; it goes undescribed.
            body = await asyncio.to_thread(drops.read_for_analysis, source)
            if body is not None:
                readable.append((item.name, body, reference))

    if not attached:
        raise AttachmentError("That attachment carried nothing this chat could use.")

    return await _analyze_and_build(folder, attached, readable, describe_images=describe_images)


async def _analyze_and_build(
    folder: Path,
    attached: list[tuple[str, str]],
    readable: list[tuple[str, bytes, str]],
    *,
    describe_images: bool,
) -> list[Any]:
    """Run synchronous document extraction and launch background vision analysis for images."""
    images: list[tuple[str, bytes, str]] = []
    others: list[tuple[str, bytes, str]] = []
    for row in readable:
        (images if describe_images and _is_image_name(row[0]) else others).append(row)
    analysed = await _analyze(others, describe_images=describe_images) if others else []
    if images:
        _launch_analysis(folder, images)

    found = _one_per_file(attached, analysed)
    if not images:
        return found
    pending_refs = {row[2] for row in images}
    return [
        replace(item, note="Still being read; it is attached as a file.")
        if item.reference in pending_refs and not item.detail
        else item
        for item in found
    ]


def _one_per_file(attached: list[tuple[str, str]], analysed: list[Any]) -> list[Any]:
    """One entry per attached file, in arrival order.

    The analysis only covers files small enough to read, and returns nothing
    at all when it fails. Every other file gets a plain entry, so it shows in
    the composer and its reference reaches the turn.
    """
    import mimetypes

    from dodaios.agentic_ide import drop_analysis

    by_reference = {item.reference: item for item in analysed}
    out: list[Any] = []
    for name, reference in attached:
        found = by_reference.get(reference)
        if found is not None:
            out.append(found)
            continue
        mime = mimetypes.guess_type(name)[0] or ""
        kind = (
            drop_analysis.KIND_IMAGE if mime.startswith("image/") else drop_analysis.KIND_OTHER
        )
        out.append(drop_analysis.DropAnalysis(
            name=name,
            reference=reference,
            kind=kind,
            note="Not read here (too large or not readable); it is attached as a file.",
        ))
    return out


async def _analyze(
    readable: list[tuple[str, bytes, str]], *, describe_images: bool = True
) -> list[Any]:
    """Describe images and extract documents. Never raises — this is a bonus.

    The files are already stored and referenced by the time this runs, so a
    provider outage here must cost the description and nothing more.
    """
    import mimetypes

    from dodaios.agentic_ide import drop_analysis
    from dodaios.brain.drop_context import DroppedItem

    if not readable:
        return []
    items = [
        (
            DroppedItem(
                name=name,
                mime=mimetypes.guess_type(name)[0] or "application/octet-stream",
                data=data,
            ),
            reference,
        )
        for name, data, reference in readable
    ]
    try:
        if describe_images:
            return await drop_analysis.analyze(items)
        return await drop_analysis.analyze(items, describe_images=False)
    except Exception as exc:  # noqa: BLE001 — the attach itself already succeeded
        log.info("chat attach: analysis failed (%s)", exc)
        return []


def to_analysis(
    raw: list[dict[str, Any]] | None, *, cwd: str | Path | None = None
) -> list[Any]:
    """Rebuild the analyses a composer hands back on the wire.

    The client holds what :func:`ingest` returned while the person finishes
    typing, then posts it with the message. It is request data, so nothing here
    may assume a shape: a malformed entry becomes an empty-detail attachment
    rather than a 500 on a message somebody is waiting to send.

    ``cwd`` is the chat folder the files were attached into: readings that
    finished in the background after the attach answered are swapped in here
    (:func:`fill_from_pending`).
    """
    from dodaios.agentic_ide import drop_analysis

    out: list[Any] = []
    for entry in raw or []:
        if not isinstance(entry, dict):
            continue
        item = drop_analysis.DropAnalysis.from_dict(entry)
        if item.name:
            out.append(item)
    return fill_from_pending(out, cwd=cwd)


def compose(text: str, attachments: list[Any] | None) -> str:
    """The message as the turn will actually receive it.

    The person's sentence first, then what was attached — the sentence is the
    task, the files are context for it, and a model reads the instruction
    better when it is not buried under a page of extracted PDF.

    When any attachment has an empty ``detail`` (unread, binary, pending
    background analysis, or too large to extract), emits an explicit
    system-grade read-verification guard telling the model that those files
    have NOT been read so it inspects them via tools or reports the limitation
    rather than fabricating knowledge of their contents.

    Returns ``text`` unchanged when nothing is attached, so an ordinary message
    is never reshaped by a feature it did not use.
    """
    from dodaios.agentic_ide.prompt_blueprint import attachment_block

    said = (text or "").strip()
    items = [item for item in (attachments or []) if getattr(item, "name", "")]
    block = attachment_block(items)
    if not block:
        return said
    unread = [item for item in items if not str(getattr(item, "detail", "") or "").strip()]
    if unread:
        names = ", ".join(str(item.name) for item in unread)
        if len(unread) == len(items):
            lead = (
                "Files the user attached to this message are listed below, but their "
                "contents have NOT been read or extracted yet."
            )
        else:
            lead = (
                "Files the user attached to this message are below. Some files have "
                "their extracted contents included, while others have NOT been read yet."
            )
        guard = (
            "[SYSTEM ATTACHMENT READ-VERIFICATION GUARD: "
            f"The contents of the following attached file(s) have NOT been read: {names}. "
            "Do NOT claim to have read, inspected, or analyzed these files, and do NOT "
            "fabricate or guess their contents. Inspect the referenced file(s) with your "
            "tools first if available, or explicitly tell the user that you could not read them.]"
        )
        return "\n\n".join(part for part in (said, lead, guard, block) if part)
    lead = (
        "Files the user attached to this message are below. Their contents are "
        "given in full because the file itself may not be openable from here — "
        "read them as part of the message."
    )
    return "\n\n".join(part for part in (said, lead, block) if part)

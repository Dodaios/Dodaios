"""Factory: the current order of every coding thread, as one digest per thread.

    GET /factory/orders?limit=                       the newest threads' orders
    GET /factory/orders/{id}/artifacts/{artifact}    one file an order produced
    GET /factory/orders/{id}/file?path=              one file an order changed

An order is a thread's latest turn. The digest is folded from the thread's
stored events by :class:`~dodaios.agent_chat.factory_orders.OrderTracker`;
this module adds what only the running app knows: whether the thread runs,
whether a card still waits for the person, which of the files the order
named really exist, and which files the order changed with a command and no
editing tool (``factory_disk``).

One tracker per thread is kept between requests (:class:`_Trackers`), so a
request reads only the events that are new. A new tracker starts at the
thread's latest turn, not at its first event.

A file is shown only when it lies in the thread's folder or in the computer's
temp folders (the same places a thread's pictures come from, ``media.py``),
was written since the order began and is not too large. The check runs again
when the file is fetched.
"""

from __future__ import annotations

import hashlib
import os
import re
import stat
import threading
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, Response

from dodaios.agent_chat.events import now_ms
from dodaios.agent_chat.factory_orders import ARTIFACT_KINDS, MAX_CHANGED, OrderTracker
from dodaios.agent_chat.media import MAX_PAGE_BYTES, MEDIA_TYPES, temp_roots
from dodaios.agent_chat.store import AgentChatSession, AgentChatStore
from dodaios.agentic_ide import thread_finder
from dodaios.ui.web import agent_chat_routes as _r
from dodaios.ui.web.agent_chat_routes.factory_disk import DiskChanges, GitLines
from dodaios.ui.web.artifact_view import (
    ARTIFACT_PAGE_CSP,
    PAGE_LINKS_SCRIPT,
    STAYS_HERE,
    VIEW_HEADER_CSP,
)

router = APIRouter()

#: Threads whose tracker is kept between requests.
MAX_TRACKERS: Final[int] = 64
MAX_ARTIFACTS: Final[int] = 12
#: A changed file is shown as text up to this many characters.
MAX_FILE_CHARS: Final[int] = 400_000
#: A file written this long before its order began still counts as the
#: order's: file systems round a time stamp down.
_MTIME_SLACK_MS: Final[int] = 2_000
_MAX_BYTES: Final[dict[str, int]] = {
    "model": 64 * 1024 * 1024,
    "image": 25 * 1024 * 1024,
    # The size up to which a thread draws a page at all (``media.py``).
    "page": MAX_PAGE_BYTES,
}
_MODEL_TYPES: Final[dict[str, str]] = {
    ".glb": "model/gltf-binary",
    ".gltf": "model/gltf+json",
    ".stl": "model/stl",
    ".obj": "model/obj",
    ".ply": "application/octet-stream",
}
_THREAD_SURFACE: Final[str] = "agent"
_READ_ONLY: Final[dict[str, Any]] = {"x-jarvis-readonly": True}
_FINISHED_STATE: Final[dict[str, str]] = {
    "done": "delivered",
    "error": "failed",
    "cancelled": "stopped",
}


# ----------------------------------------------------------------- trackers


@dataclass(slots=True)
class _Entry:
    tracker: OrderTracker
    created_ms: int
    cleared_seq: int


@dataclass(frozen=True, slots=True)
class _Reading:
    """One thread's order as its log tells it, read at one moment."""

    snapshot: dict[str, Any]
    #: Every card the log leaves open, oldest first.
    cards: list[dict[str, Any]]
    changed_paths: list[str]
    started_ms: int
    #: File names the order's commands spelled out, newest last.
    named: list[dict[str, Any]]
    #: When the newest change made with an editing tool came back, 0 without one.
    last_change_ms: int


class _Trackers:
    """The threads' trackers, least recently read dropped first.

    A tracker stands for one conversation of one session. It is dropped and
    built again when that conversation is no longer the one stored: the
    person cleared it, the stored log is shorter than what the tracker read,
    or the id now names another session.
    """

    def __init__(self, limit: int = MAX_TRACKERS) -> None:
        self._limit = max(1, limit)
        self._lock = threading.Lock()
        self._entries: OrderedDict[str, _Entry] = OrderedDict()

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)

    def read(self, store: AgentChatStore, session: AgentChatSession) -> _Reading:
        """The session's order, after reading the events stored since the last call."""
        session_id = session.session_id
        with self._lock:
            last = store.last_seq(session_id)
            entry = self._entries.get(session_id)
            if entry is not None and (
                entry.created_ms != session.created_ms
                or entry.cleared_seq != session.cleared_seq
                or last < entry.tracker.seq
            ):
                entry = None
            if entry is None:
                floor, turns_before = store.latest_turn_window(session_id)
                tracker = OrderTracker(session_id, turns_before=turns_before, after_seq=floor)
                entry = _Entry(tracker, session.created_ms, session.cleared_seq)
                self._entries[session_id] = entry
            self._entries.move_to_end(session_id)
            while len(self._entries) > self._limit:
                self._entries.popitem(last=False)
            tracker = entry.tracker
            if last > tracker.seq:
                tracker.feed(store.list_events(session_id, after_seq=tracker.seq))
            return _Reading(
                tracker.snapshot(),
                tracker.open_cards(),
                tracker.changed_paths(),
                tracker.started_ms(),
                tracker.named(),
                tracker.last_change_ms(),
            )


_TRACKERS = _Trackers()
_DISK = DiskChanges()
_GIT_LINES = GitLines()


# ---------------------------------------------------------------- artifacts


@dataclass(frozen=True, slots=True)
class _Artifact:
    """A file an order named that exists and may be shown."""

    artifact_id: str
    kind: str
    file: Path
    shown_path: str
    size: int
    modified_ms: int

    def to_dict(self, session_id: str) -> dict[str, Any]:
        return {
            "id": self.artifact_id,
            "kind": self.kind,
            "name": self.file.name,
            "path": self.shown_path,
            "size": self.size,
            "modified_ms": self.modified_ms,
            "url": f"/api/agent-chat/factory/orders/{session_id}/artifacts/{self.artifact_id}",
        }


def _folder_of(session: AgentChatSession) -> Path | None:
    """The thread's folder on this computer, resolved; ``None`` when it has none here.

    A thread placed on another computer names a folder of that computer. Its
    files are not on this disk, so none is looked for.
    """
    if not session.cwd or session.computer_id:
        return None
    try:
        return Path(session.cwd).expanduser().resolve()
    except (OSError, RuntimeError, ValueError) as exc:
        _r.log.debug("factory: folder of thread %s is unreadable: %s", session.session_id, exc)
        return None


def _is_network_path(text: str) -> bool:
    return text.startswith(("\\\\", "//"))


def _inside_as_written(text: str, folder: Path) -> bool:
    """Whether a path, as written, lies below ``folder``: decided without touching it."""
    norm = os.path.normcase(os.path.normpath(text))
    base = os.path.normcase(os.path.normpath(str(folder)))
    return norm.startswith(base.rstrip("\\/") + os.sep)


def _target(written: str, folder: Path) -> Path | None:
    """Where a path an agent wrote points, resolved; ``None`` when it is never looked at.

    A relative path counts from the thread's folder. A network path
    (``//server/share``) is only followed below the thread's own folder:
    resolving any other one would contact a machine the agent's text chose.
    """
    text = written.strip()
    if text.startswith(("~/", "~\\")):
        text = os.path.expanduser(text)
    if _is_network_path(text) and not _inside_as_written(text, folder):
        return None
    path = Path(text)
    return (path if path.is_absolute() else folder / path).resolve()


def _artifact_of(
    written: str, folder: Path, roots: tuple[Path, ...], since_ms: int
) -> _Artifact | None:
    """The file a mention names, when it may be shown as the order's output."""
    kind = ARTIFACT_KINDS.get(Path(written.strip()).suffix.lower())
    if kind is None:
        return None
    try:
        file = _target(written, folder)
        if file is None or not any(file.is_relative_to(root) for root in roots):
            return None
        info = file.stat()
    except (OSError, RuntimeError, ValueError) as exc:
        # Most often the name was only a word in a text and no such file exists.
        _r.log.debug("factory: %r is not shown: %s", written, exc)
        return None
    modified_ms = int(info.st_mtime * 1000)
    if (
        not stat.S_ISREG(info.st_mode)
        or modified_ms < since_ms - _MTIME_SLACK_MS
        or info.st_size > _MAX_BYTES[kind]
    ):
        return None
    shown = file.relative_to(folder).as_posix() if file.is_relative_to(folder) else file.name
    digest = hashlib.sha256(str(file).encode("utf-8")).hexdigest()
    return _Artifact(digest[:12], kind, file, shown, int(info.st_size), modified_ms)


def _artifacts(session: AgentChatSession, reading: _Reading) -> list[_Artifact]:
    """The order's files that exist and may be shown, newest first."""
    mentions = reading.snapshot.get("mentions") or []
    folder = _folder_of(session) if mentions else None
    if folder is None:
        return []
    roots = (folder, *temp_roots())
    found: dict[str, _Artifact] = {}
    for mention in reversed(mentions):
        artifact = _artifact_of(str(mention.get("path") or ""), folder, roots, reading.started_ms)
        if artifact is not None:
            found.setdefault(artifact.artifact_id, artifact)
    newest = sorted(found.values(), key=lambda artifact: artifact.modified_ms, reverse=True)
    return newest[:MAX_ARTIFACTS]


# ------------------------------------------------------- changes on the disk


def _disk_revisions(session: AgentChatSession, reading: _Reading) -> list[dict[str, Any]]:
    """The files the order changed with a command, oldest first (see ``factory_disk``)."""
    folder = _folder_of(session) if reading.named else None
    if folder is None:
        return []
    known: set[str] = set()
    for written in reading.changed_paths:
        try:
            file = _target(written, folder)
        except (OSError, RuntimeError, ValueError) as exc:
            _r.log.debug("factory: changed path %r is unreadable: %s", written, exc)
            continue
        if file is not None:
            known.add(str(file).lower())
    return _DISK.revisions(
        session.session_id,
        folder,
        reading.named,
        started_ms=reading.started_ms,
        seq=int(reading.snapshot.get("seq") or 0),
        known_paths=known,
        settled=reading.snapshot.get("finished") is not None,
    )


def _with_git_lines(session: AgentChatSession, snapshot: dict[str, Any]) -> None:
    """Give a change whose call named only the file Git's lines of that file.

    The snapshot's revisions are copies made for this reply; the tracker's own
    are left as they are.
    """
    changed = snapshot.get("changed") or []
    named_only = [r for r in changed if r.get("named_only") and r.get("path")]
    folder = _folder_of(session) if named_only else None
    if folder is None:
        return
    by_id: dict[str, dict[str, Any]] = {}
    for revision in named_only:
        read = _GIT_LINES.of(folder, str(revision["path"]))
        if read is None:
            continue
        lines, added, removed = read
        by_id[str(revision["id"])] = {
            **revision, "lines": lines, "added": added, "removed": removed, "lines_from": "git",
        }
    if not by_id:
        return
    snapshot["changed"] = [by_id.get(str(r.get("id")), r) for r in snapshot["changed"]]
    latest = snapshot.get("revision")
    if isinstance(latest, dict) and str(latest.get("id")) in by_id:
        snapshot["revision"] = by_id[str(latest["id"])]


def _with_disk(snapshot: dict[str, Any], disk: list[dict[str, Any]], last_tool_ms: int) -> None:
    """Add the command-written files to an order, and say whether its check is current.

    A check is ``current`` when no change, by tool or by command, is newer
    than it: only then does it speak for the work as it stands.
    """
    newest = last_tool_ms
    if disk:
        base = int(snapshot["revisions"])
        for index, revision in enumerate(disk, start=1):
            revision["number"] = base + index
        changed = sorted([*snapshot["changed"], *disk], key=lambda r: r["at_ms"], reverse=True)
        lineage = [
            *snapshot["lineage"],
            *({key: r[key] for key in ("number", "id", "path", "at_ms")} for r in disk),
        ]
        snapshot["changed"] = changed[:MAX_CHANGED]
        snapshot["revision"] = changed[0]
        snapshot["revisions"] = base + len(disk)
        snapshot["files"] = int(snapshot["files"]) + len(disk)
        snapshot["lineage"] = sorted(lineage, key=lambda entry: entry["at_ms"])[-6:]
        newest = max(newest, max(int(r["at_ms"]) for r in disk))
    check = snapshot["check"]
    if check is not None:
        check["current"] = int(check["at_ms"]) >= newest


# ------------------------------------------------------------------- digest


def _waiting_card(svc: Any, session_id: str, cards: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The newest open card that still waits for the person, or ``None``.

    A question the agent waits on and an approval are held by the running
    service, so the service is asked: after a restart the log can leave a
    card open that nothing waits on. An end-of-turn question and a plan card
    (``deferred``) wait on nothing; they are open as long as the log says so.
    """
    if not cards:
        return None
    waiting = {
        "question": set(svc.pending_questions(session_id)),
        "approval": set(svc.pending_approvals(session_id)),
    }
    for card in reversed(cards):
        if card["deferred"] or card["id"] in waiting.get(card["kind"], ()):
            return card
    return None


def _state(snapshot: dict[str, Any], question: dict[str, Any] | None, running: bool) -> str:
    """``question``, ``working``, ``delivered``, ``failed``, ``stopped`` or ``idle``."""
    if question is not None:
        return "question"
    if running:
        return "working"
    if snapshot["order"] is None:
        return "idle"
    finished = snapshot["finished"]
    # A turn with no end on a thread that does not run was cut off.
    return _FINISHED_STATE.get(finished["status"], "stopped") if finished else "stopped"


def _digest(svc: Any, session: AgentChatSession) -> dict[str, Any]:
    from dodaios.agent_chat.catalog import provider_row
    from dodaios.society.coding_threads import _label_of

    session_id = session.session_id
    reading = _TRACKERS.read(svc.store, session)
    snapshot = dict(reading.snapshot)
    snapshot.pop("mentions", None)
    _with_git_lines(session, snapshot)
    _with_disk(snapshot, _disk_revisions(session, reading), reading.last_change_ms)
    running = _r._reported_running(svc, session_id)
    question = _waiting_card(svc, session_id, reading.cards)
    row = provider_row(session.provider)
    return {
        "session_id": session_id,
        "code": thread_finder.thread_code(session_id),
        "title": _r._cli_title(svc, session) or session.title,
        "provider": session.provider,
        "agent": row.agent if row is not None and row.agent else "",
        "agent_label": _label_of(session.provider),
        "model": session.model,
        "folder": re.split(r"[\\/]", session.cwd.rstrip("\\/"))[-1],
        "started_by": session.started_by,
        "running": running,
        "updated_ms": session.updated_ms,
        **snapshot,
        "state": _state(snapshot, question, running),
        "question": question,
        "artifacts": [item.to_dict(session_id) for item in _artifacts(session, reading)],
    }


def _thread(svc: Any, session_id: str) -> AgentChatSession:
    session = svc.store.get_session(session_id)
    if session is None or session.surface != _THREAD_SURFACE:
        raise HTTPException(status_code=404, detail="thread not found")
    return session


# ------------------------------------------------------------------- routes


@router.get(
    "/factory/orders",
    summary="The current order of each coding thread, for Factory",
    openapi_extra=_READ_ONLY,
)
def list_factory_orders(
    request: Request, limit: int = Query(12, ge=1, le=24)
) -> dict[str, Any]:
    """The newest coding threads, each with its latest turn as one order.

    An order says what was asked, which files the agent changed and how often,
    the last check it ran, whether a card waits for the person, the files it
    produced, and how the turn ended. A member of a team thread is left out,
    as in the thread list.
    """
    svc = _r._service(request)
    teams = _r._team_sessions(request)
    sessions = svc.store.list_sessions(limit=limit + len(teams), surface=_THREAD_SURFACE)
    threads = [s for s in sessions if s.session_id not in teams][:limit]
    return {"generated_ms": now_ms(), "orders": [_digest(svc, s) for s in threads]}


@router.get(
    "/factory/orders/{session_id}/artifacts/{artifact_id}",
    summary="Show one picture, 3D model or page an order produced",
    openapi_extra=_READ_ONLY,
)
def get_factory_artifact(session_id: str, artifact_id: str, request: Request) -> Response:
    """One file of the thread's current order, by the id the order list gave it.

    Only a file that passes the order list's check right now is served. A page
    runs in the app's locked frame policy for pages an agent wrote; a picture
    or model is data and runs nothing.
    """
    svc = _r._service(request)
    session = _thread(svc, session_id)
    found = _artifacts(session, _TRACKERS.read(svc.store, session))
    artifact = next((item for item in found if item.artifact_id == artifact_id), None)
    if artifact is None:
        raise HTTPException(status_code=404, detail="artifact not found")
    suffix = artifact.file.suffix.lower()
    headers = {"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"}
    if artifact.kind == "page":
        try:
            page = artifact.file.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            _r.log.info("factory: page %s could not be read: %s", artifact.file.name, exc)
            raise HTTPException(status_code=404, detail="artifact not found") from exc
        headers |= {"Content-Security-Policy": ARTIFACT_PAGE_CSP, **STAYS_HERE}
        return HTMLResponse(page + PAGE_LINKS_SCRIPT, headers=headers)
    if suffix == ".svg":
        # An SVG can carry script: it is shown, never run.
        headers["Content-Security-Policy"] = VIEW_HEADER_CSP
    return FileResponse(
        artifact.file,
        media_type=_MODEL_TYPES.get(suffix) or MEDIA_TYPES.get(suffix, "application/octet-stream"),
        content_disposition_type="inline",
        headers=headers,
    )


@router.get(
    "/factory/orders/{session_id}/file",
    summary="Read one file an order changed",
    openapi_extra=_READ_ONLY,
)
def get_factory_file(
    session_id: str, request: Request, path: str = Query(..., min_length=1, max_length=4096)
) -> dict[str, Any]:
    """The text of a file the thread's current order changed, as it is now.

    ``path`` must be one of the order's changed paths, exactly as the order
    list names it. ``exists`` is false for a file that is gone, and for a
    thread whose folder is on another computer.
    """
    svc = _r._service(request)
    session = _thread(svc, session_id)
    reading = _TRACKERS.read(svc.store, session)
    on_disk = [revision["path"] for revision in _disk_revisions(session, reading)]
    # The file is opened under the order's own name for it, never under the
    # caller's words: the request only picks one of the names the order holds.
    named = next((known for known in (*reading.changed_paths, *on_disk) if known == path), None)
    if named is None:
        raise HTTPException(status_code=404, detail="not a file this order changed")
    missing = {"path": named, "exists": False, "text": "", "truncated": False, "modified_ms": 0}
    folder = _folder_of(session)
    if folder is None:
        return missing
    try:
        file = (Path(named) if Path(named).is_absolute() else folder / named).resolve()
        # The same places a produced file may be shown from: the thread's
        # folder and the temp folders. A file the agent changed elsewhere on
        # the disk is named in the order, but its text is not handed out here.
        if not any(file.is_relative_to(root) for root in (folder, *temp_roots())):
            return missing
        info = file.stat()
        if not stat.S_ISREG(info.st_mode):
            return missing
        # UTF-8 needs at most four bytes per character.
        with file.open("rb") as handle:
            raw = handle.read(MAX_FILE_CHARS * 4 + 1)
    except (OSError, RuntimeError, ValueError) as exc:
        # Most often the agent removed the file again later in the turn.
        _r.log.debug("factory: changed file %r could not be read: %s", named, exc)
        return missing
    text = raw.decode("utf-8", errors="replace")
    return {
        "path": named,
        "exists": True,
        "text": text[:MAX_FILE_CHARS],
        "truncated": len(text) > MAX_FILE_CHARS or info.st_size > len(raw),
        "modified_ms": int(info.st_mtime * 1000),
    }

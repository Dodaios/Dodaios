"""Project ownership and open/saved workspace navigation, without launching agents.

The sidebar and the coding view ask for this tree after every workspace switch,
on every workspace event and on a poll in each open window, so it is built from
memory. The two files it reads are parsed once per change (``file_memo``), and
whether a remembered workspace's folder still exists is checked on a thread of
its own and served from the last answer: that one question can take seconds on
a network share or a waking disk, and every refresh used to wait for it.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from loguru import logger

from . import library, resume_store
from .file_memo import FileMemo

if TYPE_CHECKING:
    from .session import Registry


#: How long a folder's last known presence is served before it is checked
#: again, in the background, while the old answer keeps being served.
RECHECK_AFTER_S = 5.0

#: How long a read may wait for the first answer about a folder it is the first
#: to ask about. A local disk answers in microseconds, so the first listing is
#: exact; a folder that has not answered by then is shown as unavailable until
#: it does, and no later read waits for it again.
FIRST_ANSWER_WAIT_S = 0.1

#: Folders remembered beyond this are forgotten unless the current read asks.
_MAX_KNOWN_FOLDERS = 256


def project_graph(registry: Registry) -> dict[str, Any]:
    """Combine the project library and workspace registry by durable IDs.

    Older installations have folder-based snapshots but no project library.
    Their project rows are derived without writing during a read. Selecting a
    saved workspace remains an explicit action; this function never starts it.
    """
    projects = {
        project.id: {**project.to_dict(), "workspaces": []}
        for project in library.list_projects()
        if not project.scratch
    }

    def owner(project_id: str, folder: str) -> dict[str, Any]:
        if project_id not in projects:
            projects[project_id] = {
                **library.Project(
                    id=project_id,
                    path=folder,
                    name=Path(folder).name or folder,
                ).to_dict(),
                "workspaces": [],
            }
        return projects[project_id]

    open_ids: set[str] = set()
    for session in registry.sessions:
        project_id = session.project_id or library.project_id_for(session.folder)
        owner(project_id, session.folder)["workspaces"].append(
            {
                **session.to_card(active=session.id == registry.active_id),
                "status": "open",
                "restorable": False,
            }
        )
        open_ids.add(session.id)
        # The registry checked this folder when it opened the workspace; that
        # is the answer for a closed sibling in it until the disk says otherwise.
        _FOLDERS.assume_present(session.folder)

    closed = [space for space in _remembered() if space.session_id not in open_ids]
    present = _FOLDERS.lookup({space.folder for space in closed}, wait_s=_first_answer_wait())
    for space in closed:
        if space.session_id in open_ids:
            continue
        project_id = space.project_id or library.project_id_for(space.folder)
        owner(project_id, space.folder)["workspaces"].append(
            {
                "id": space.session_id,
                "project_id": project_id,
                "folder": space.folder,
                "name": space.name or Path(space.folder).name or "Workspace",
                "branch": None,
                "terminals": space.terminals,
                "live_terminals": 0,
                "focus_mode": False,
                "created_at": space.saved_at,
                "last_active_at": space.saved_at,
                "active": False,
                "status": "closed",
                "restorable": present[space.folder],
            }
        )
        open_ids.add(space.session_id)

    active = registry.session
    return {
        "projects": list(projects.values()),
        "active_project_id": (
            active.project_id or library.project_id_for(active.folder) if active else None
        ),
        "active_workspace_id": registry.active_id,
    }


# --------------------------------------------------------------------------- #
# remembered workspaces
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class _Remembered:
    """What a closed row shows of one remembered workspace."""

    session_id: str
    project_id: str
    folder: str
    name: str
    terminals: int
    saved_at: float


def _row(space: resume_store.SnapshotWorkspace | None) -> _Remembered | None:
    if space is None:
        return None
    return _Remembered(
        session_id=space.session_id,
        project_id=space.project_id,
        folder=space.folder,
        name=space.name,
        terminals=len(space.terminals),
        saved_at=space.saved_at,
    )


def _remembered_from(spaces: list[resume_store.SnapshotWorkspace]) -> tuple[_Remembered, ...]:
    return tuple(row for row in map(_row, spaces) if row is not None)


#: The last parse's records by workspace id: the stored record and its row. A
#: switch rewrites only the records of the open workspaces (their stamps move),
#: so the closed ones, and every pane in them, are not parsed again.
_previous_rows: dict[str, tuple[dict[str, Any], _Remembered | None]] = {}


def _parse_remembered(raw: bytes) -> tuple[_Remembered, ...] | None:
    """The workspaces in the resume store's bytes, as ``resume_store.load`` reads them.

    None when the bytes are not JSON: ``resume_store.load`` owns that case,
    because it moves a damaged file aside before the next save can overwrite it.
    """
    global _previous_rows
    try:
        data = json.loads(raw.decode("utf-8"))
    except ValueError:  # reported by resume_store.load(), which the caller hands it to
        return None
    if (
        not isinstance(data, dict)
        or data.get("version") != resume_store.SCHEMA_VERSION
        or not isinstance(data.get("workspaces"), list)
    ):
        # Older layouts and anything unexpected: exactly what load() makes of it.
        snapshot = resume_store.Snapshot.from_dict(data)
        return _remembered_from(snapshot.workspaces) if snapshot else ()
    previous, current = _previous_rows, {}
    rows: list[_Remembered] = []
    for item in data["workspaces"]:
        stored_id = item.get("session_id") if isinstance(item, dict) else None
        # Reused only when the record carries both ids: then the record alone
        # decides what it reads as, while a legacy one derives them from its
        # folder on disk. Compared by value, which for a record this build
        # wrote is the same as comparing its text.
        if isinstance(stored_id, str) and stored_id and item.get("project_id"):
            seen = previous.get(stored_id)
            if seen is not None and seen[0] == item:
                row = seen[1]
            else:
                row = _row(resume_store.SnapshotWorkspace.from_dict(item))
            current[stored_id] = (item, row)
        else:
            row = _row(resume_store.SnapshotWorkspace.from_dict(item))
        if row is not None:
            rows.append(row)
    _previous_rows = current
    if len({row.session_id for row in rows}) != len(rows):
        # An old or imported file can give two folders one id. ``Snapshot``
        # repairs that deterministically, and a reopen looks the row's id up in
        # that repaired list, so the row has to carry the repaired id too. Only
        # here: the repair resolves every folder on disk to compare them.
        spaces = [
            space
            for space in map(resume_store.SnapshotWorkspace.from_dict, data["workspaces"])
            if space is not None
        ]
        return _remembered_from(resume_store.Snapshot(saved_at=0.0, workspaces=spaces).workspaces)
    return tuple(rows)


_STORE = FileMemo(_parse_remembered)


def _remembered() -> tuple[_Remembered, ...]:
    """Every remembered workspace, open ones included, in the store's order."""
    try:
        # Saves staged a moment ago are written first, as `load` would.
        parsed = _STORE.read(resume_store.settled_path())
    except FileNotFoundError:  # nothing remembered yet: the normal first-run state
        return ()
    except OSError as exc:
        logger.debug("Agentic IDE: resume snapshot not readable for the sidebar: {}", exc)
        parsed = None
    if parsed is None:
        snapshot = resume_store.load()
        return _remembered_from(snapshot.workspaces) if snapshot else ()
    return parsed


# --------------------------------------------------------------------------- #
# folder presence
# --------------------------------------------------------------------------- #


def _first_answer_wait() -> float:
    """How long this read may wait for the first answer about a folder.

    The route runs on a worker thread and may wait briefly. A caller on the
    event loop never waits for a disk: every pane's output goes through it.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:  # no loop on this thread: the answer to the question asked
        return FIRST_ANSWER_WAIT_S
    return 0.0


class _FolderPresence:
    """Whether workspace folders exist, answered from memory.

    Each folder is checked on a daemon thread of its own, one check per folder
    at a time, so a share that stopped answering holds one thread and never
    delays another folder, a read, or the thread pool every route shares.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        # folder -> (exists, time.monotonic() when that was learned)
        self._known: dict[str, tuple[bool, float]] = {}
        self._checking: dict[str, threading.Event] = {}

    def assume_present(self, folder: str) -> None:
        """Take ``folder`` as present until a check says otherwise.

        Stamped as already due, so the next lookup still checks it, in the
        background.
        """
        with self._lock:
            self._known.setdefault(folder, (True, float("-inf")))

    def lookup(self, folders: Collection[str], *, wait_s: float) -> dict[str, bool]:
        """The last known presence of each folder; due ones are checked again.

        A folder asked about for the first time is waited for, up to ``wait_s``
        for all of them together. One still silent by then counts as absent.
        """
        now = time.monotonic()
        started: list[str] = []
        first_answers: list[threading.Event] = []
        with self._lock:
            for folder in folders:
                known = self._known.get(folder)
                if known is not None and now - known[1] < RECHECK_AFTER_S:
                    continue
                if folder in self._checking:
                    # Already being checked, maybe on a share that hangs: a
                    # read never waits for a check it did not start.
                    continue
                done = threading.Event()
                self._checking[folder] = done
                started.append(folder)
                if known is None:
                    first_answers.append(done)
        for folder in started:
            threading.Thread(
                target=self._check, args=(folder,), name="ide-folder-check", daemon=True
            ).start()
        deadline = now + wait_s
        for done in first_answers:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not done.wait(remaining):
                break
        with self._lock:
            answer = {folder: self._known.get(folder, (False, 0.0))[0] for folder in folders}
            if len(self._known) > _MAX_KNOWN_FOLDERS:
                self._known = {f: v for f, v in self._known.items() if f in answer}
        return answer

    def _check(self, folder: str) -> None:
        try:
            exists = Path(folder).is_dir()
        except OSError:
            # A disconnected volume is unavailable, not a reason to lose history.
            exists = False
        with self._lock:
            self._known[folder] = (exists, time.monotonic())
            done = self._checking.pop(folder, None)
        if done is not None:
            done.set()


_FOLDERS = _FolderPresence()

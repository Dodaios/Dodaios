"""Workspace state, agents, folders, changes and diffs, and the native folder picker."""

from __future__ import annotations

import asyncio
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request

from dodaios.agentic_ide import change_authors, git_changes, pane_changes
from dodaios.ui.web import agentic_ide_routes as _r
from dodaios.ui.web.agentic_ide_routes.models import (
    AgentsResponse,
    CreateFolderRequest,
    CreateFolderResponse,
    FoldersResponse,
    NativePickerSupport,
    NativePickRequest,
    NativePickResponse,
    PaneChangesResponse,
    PaneFileDiffItem,
    SearchResponse,
    WorkspaceChangesResponse,
    WorkspaceFileDiffResponse,
    WorkspaceFilesResponse,
)

router = APIRouter()


# --------------------------------------------------------------------------- #
# REST                                                                        #
# --------------------------------------------------------------------------- #
@router.get("/state", summary="Agentic-IDE workspace state")
def get_state() -> dict:
    """The open workspace, its terminals, and whether focus mode is on."""
    return _r.get_registry().state()


@router.get("/runtime", summary="Where the Agentic-IDE agents run")
def get_runtime() -> dict:
    """``host`` when the agents live in the PTY host and survive closing the app.

    ``in_process`` when they run inside the app and end with it (the host is
    unavailable on this install), ``idle`` before any agent was started.
    """
    return _r.get_registry().runtime_status()


@router.post("/runtime/stop", summary="Stop every Agentic-IDE agent and its runtime")
async def stop_runtime() -> dict:
    """End every agent in every open workspace.

    Closing the app never does this — it only detaches. The workspaces stay on
    offer for a deliberate reopen, and none of them is reopened automatically
    at the next start.
    """
    closed = await _r.get_registry().stop_runtime()
    return {"ok": True, "closed_workspaces": closed}


@router.get("/panes", summary="Every coding session running in any open workspace")
def get_panes() -> dict:
    """One row per pane, across ALL open workspaces — not just the front one.

    ``/state`` describes the workspace being drawn. This answers the other
    question, the one a session list asks: what do I have running anywhere? A
    workspace sitting in a background tab is still running its agents, and a
    list that showed only the front tab would tell someone with three tabs open
    that two of them are empty.

    Each row is a line, not a workspace state: who the pane is, what it was
    last asked, and whether it is still working (see
    :mod:`dodaios.agentic_ide.activity` — the same reading the grid's badge
    shows, so the two can never disagree). ``readable`` says whether this
    pane's conversation can be opened as a page; the transcript itself is
    ``GET /terminals/{name}/conversation``.
    """
    registry = _r.get_registry()
    rows = registry.panes()
    for row in rows:
        row["readable"] = bool(row.get("has_resume")) and _r.agent_transcript.can_read(
            str(row.get("agent", ""))
        )
    return {"panes": rows, "active_id": registry.active_id}


@router.get("/state/brief", summary="Agentic-IDE workspace state, briefly")
def get_state_brief() -> dict:
    """The workspace as a language model needs it to steer the panes.

    Pane names, agents, status, idleness, and one recap line each — never
    transcripts, prompts, or project profiles. This is what the
    ``agentic-ide-status`` voice command reads; the full ``/state`` payload
    is the UI's and runs ~25 000 characters, which a model-facing
    tool-result cap would slice mid-JSON.
    """
    return _r.get_registry().brief_state()


@router.get("/agents", response_model=AgentsResponse, summary="Coding agents available")
async def get_agents(quick: bool = False) -> AgentsResponse:
    """What this machine can open in a terminal, and how to install it.

    Every registered entry (``dodaios.workspace.agents``): the coding-agent CLIs
    and the plain terminal, which is "installed" whenever this host has a shell.
    Detection reuses the shared CLI prober, then re-checks that the binary is
    resolvable the way the PTY will resolve it — a GUI process starts with a
    minimal PATH, so "installed" and "launchable from here" are not the same
    question.

    ``quick`` is the workspace launch picker: check executable resolution and
    static capabilities without running CLI versions or live model catalogs.
    The full catalog remains available to settings and model-selection views.
    """
    from dodaios.workspace import launch_picks
    from dodaios.workspace.agents import detect_agents, pty_available

    if quick:
        return await asyncio.to_thread(_r._quick_agent_catalog)

    infos = await detect_agents()
    # Asked once for the whole list rather than per entry: two of these lists
    # come from the CLI itself (a subprocess and a file read), and an entry
    # asking for its own would run them once per row.
    live = await launch_picks.live_models()
    agents = [
        _r.AgentStatus(
            name=info.name,
            display_name=info.display_name,
            installed=bool(info.installed and _r.agent_argv(info.name) is not None),
            version=info.version,
            install_command=info.install_command,
            kind=info.kind,
            description=info.description,
            custom=info.custom,
            logo_url=info.logo_url,
            accepts_prompts=_r.accepts_prompts(info.name),
            **launch_picks.offered(info.name, live),
        )
        for info in infos
    ]
    return _r.AgentsResponse(
        terminal_available=pty_available(),
        max_panes_per_request=_r.MAX_PANES_PER_REQUEST,
        suggested_names=_r.default_names(_r.MAX_PANES_PER_REQUEST),
        agents=agents,
    )


def _quick_agent_catalog() -> AgentsResponse:
    """Resolve launchable terminals, including plain shells, without CLI probes."""
    from dodaios.workspace import agents as workspace_agents
    from dodaios.workspace import launch_picks

    agents = [
        _r.AgentStatus(
            name=spec.name,
            display_name=spec.display_name,
            installed=_r.agent_argv(spec.name) is not None,
            version=None,
            install_command=workspace_agents.install_command(spec.name),
            kind=spec.kind,
            description=spec.description,
            custom=spec.custom,
            logo_url=spec.logo_url,
            accepts_prompts=_r.accepts_prompts(spec.name),
            **launch_picks.offered(spec.name),
        )
        for spec in workspace_agents.list_agents()
    ]
    return _r.AgentsResponse(
        terminal_available=workspace_agents.pty_available(),
        max_panes_per_request=_r.MAX_PANES_PER_REQUEST,
        suggested_names=_r.default_names(_r.MAX_PANES_PER_REQUEST),
        agents=agents,
    )


def _list_typed_folder(
    path: str, base: str | None, include_hidden: bool
) -> tuple[Path, list[Any], str | None]:
    """Resolve a typed path and list it: ``(folder, entries, error)``.

    The folder handed back, and chosen as the workspace, is the folder itself
    and not the route someone took to it: ``~`` is the home folder, a typed
    ``..`` folds away, a relative path is read against ``base`` (see
    ``folders.resolve_folder_path``).

    A path to a FILE answers with the folder that holds it. "Copy as path" on a
    file inside the project is how many people get a path at all, and refusing
    it with "there is no folder called README.md" helps nobody.
    """
    resolved = _r.resolve_folder_path(path, base)
    try:
        if resolved.is_file():
            resolved = resolved.parent
    except OSError:
        pass  # unreadable: the listing below reports it in plain words
    found, error = _r.list_dir(resolved, include_hidden=include_hidden)
    return resolved, found, error


@router.get("/folders", response_model=FoldersResponse, summary="Browse folders")
async def get_folders(
    path: str | None = None,
    include_hidden: bool = False,
    base: str | None = None,
) -> FoldersResponse:
    """Sub-folders of ``path``; without ``path``, this machine's start points.

    ``base`` is the folder a relative ``path`` is read against, the folder on
    screen when someone types ``cd Desktop``. Without it that is the home
    folder.
    """
    home = str(Path.home())
    if not path:
        entries = await asyncio.to_thread(_r.start_points)
        return _r.FoldersResponse(
            path=None,
            parent=None,
            entries=[_r.FolderItem(**asdict(e)) for e in entries],
            device_name=_r.device_name(),
            home=home,
        )

    resolved, found, error = await asyncio.to_thread(
        _r._list_typed_folder, path, base, include_hidden
    )
    parent = str(resolved.parent) if resolved.parent != resolved else None
    return _r.FoldersResponse(
        path=str(resolved),
        parent=parent,
        entries=[_r.FolderItem(**asdict(e)) for e in found],
        error=error,
        device_name=_r.device_name(),
        home=home,
        truncated=_r.is_listing_cut(found),
    )


@router.get(
    "/workspaces/{workspace_id}/files",
    response_model=WorkspaceFilesResponse,
    summary="Browse files in an open workspace",
)
async def get_workspace_files(workspace_id: str, path: str = "") -> WorkspaceFilesResponse:
    """One lazy-loaded level of the workspace's file tree.

    Paths on the wire are relative to the selected workspace. The filesystem
    helper resolves them again and rejects traversal and symlink escapes before
    touching a directory, so this endpoint cannot become a general host browser.
    """
    folder = await _r._workspace_folder(workspace_id)
    try:
        listing = await asyncio.to_thread(_r.list_workspace_dir, folder, path)
    except (OSError, ValueError):
        raise _r.HTTPException(status_code=404, detail="Workspace folder not found.") from None

    return _r.WorkspaceFilesResponse(
        workspace_id=workspace_id,
        root_name=Path(folder).name or folder,
        path=listing.path,
        entries=[_r.WorkspaceFileItem(**asdict(entry)) for entry in listing.entries],
        truncated=listing.truncated,
        error=listing.error,
    )


@router.get(
    "/workspaces/{workspace_id}/changes",
    response_model=WorkspaceChangesResponse,
    summary="Files the agents changed in an open workspace",
)
async def get_workspace_changes(workspace_id: str) -> WorkspaceChangesResponse:
    """Git's view of what changed under the workspace folder.

    Paths are relative to the workspace, like the file tree's. A folder that is
    not a repository, or a machine without git, answers ``available=false`` with
    the reason rather than an error: the explorer still works without it.
    """
    folder = await _r._workspace_folder(workspace_id)
    session = _r.get_registry().get(workspace_id)  # None for a folder view: no panes, no authors
    changes = await asyncio.to_thread(_r.git_changes.workspace_changes, folder)
    authors: dict[str, list[change_authors.ChangeAuthor]] = {}
    if changes.files and session is not None:
        records = [
            _r.change_authors.PaneRecord(
                pane=term.name,
                history_id=term.history_id,
                agent=term.agent,
                display_name=term.display_name,
                session_id=term.resume.id,
                home=_r.account_home(term.agent, term.account),
                folder=term.folder or session.folder,
            )
            for term in session.terminals
            if term.resume is not None and _r.agent_transcript.can_read(term.agent)
        ]
        authors = await asyncio.to_thread(_r.change_authors.change_authors, session.folder, records)
    return _r.WorkspaceChangesResponse(
        workspace_id=workspace_id,
        available=changes.available,
        branch=changes.branch,
        files=[
            _r.ChangedFileItem(
                **asdict(item),
                authors=[
                    _r.ChangeAuthorItem(**asdict(a))
                    for a in _r.change_authors.authors_for(item.path, item.is_directory, authors)
                ],
            )
            for item in changes.files
        ],
        truncated=changes.truncated,
        reason=changes.reason,
    )


def _pane_record(session: Any, term: Any) -> change_authors.PaneRecord | None:
    """What reading this pane's agent record needs; None when there is no readable record."""
    if term.resume is None or not _r.agent_transcript.can_read(term.agent):
        return None
    return _r.change_authors.PaneRecord(
        pane=term.name,
        history_id=term.history_id,
        agent=term.agent,
        display_name=term.display_name,
        session_id=term.resume.id,
        home=_r.account_home(term.agent, term.account),
        folder=term.folder or session.folder,
    )


def _pane_of(workspace_id: str, name: str) -> tuple[Any, Any]:
    session = _r.get_registry().get(workspace_id)
    if session is None:
        raise _r.HTTPException(status_code=404, detail="Workspace not found.")
    term = next((t for t in session.terminals if t.name == name), None)
    if term is None:
        raise _r.HTTPException(status_code=404, detail="Terminal not found.")
    return session, term


def _pane_events(record: change_authors.PaneRecord | None) -> list[dict[str, Any]]:
    if record is None:
        return []
    try:
        return (
            _r.agent_transcript.read_events(record.agent, record.session_id, home=record.home) or []
        )
    except Exception as exc:  # a record the CLI rewrote mid-read: an empty review this time
        _r.log.info("Pane changes: %s record unreadable: %s", record.pane, exc)
        return []


#: The worktrees each pane's agent made and worked in:
#: ``{(workspace, pane): (monotonic s, [(name, folder), ...])}``.
_agent_checkouts: dict[tuple[str, str], tuple[float, list[tuple[str, str]]]] = {}
_AGENT_CHECKOUTS_TTL_S = 600.0


def _agent_checkouts_of(
    workspace_id: str,
    session: Any,
    term: Any,
    events: list[dict[str, Any]] | None = None,
) -> list[tuple[str, str]]:
    """``(name, folder)`` of the worktrees a pane's agent made and worked in.

    An agent may start in the shared folder and then work in worktrees it made
    itself; the shared folder shows none of that work. A pane on a worktree of
    its own is read there alone.
    """
    if term.folder:
        return []
    key = (workspace_id, term.name)
    record = _r._pane_record(session, term)
    if events is None:
        cached = _r._agent_checkouts.get(key)
        if cached is not None and time.monotonic() - cached[0] < _r._AGENT_CHECKOUTS_TTL_S:
            return cached[1]
        events = _r._pane_events(record)
    found = _r.pane_changes.agent_worktrees(
        session.folder, events, record.folder if record else None
    )
    checkouts = [(name, str(folder)) for name, folder in found]
    _r._agent_checkouts[key] = (time.monotonic(), checkouts)
    return checkouts


def _checkout_folder(workspace_id: str, session: Any, term: Any, checkout: str) -> str:
    """The folder one review file lives in: the pane's own, or a worktree its agent made."""
    if not checkout:
        return str(term.folder or session.folder)
    for name, folder in _r._agent_checkouts_of(workspace_id, session, term):
        if name == checkout:
            return folder
    raise _r.HTTPException(
        status_code=404, detail="This pane's agent did not work in that worktree."
    )


@dataclass(slots=True)
class _CheckoutReading:
    """One checkout's share of a pane's review."""

    checkout: str
    work: pane_changes.PaneWork
    base: str | None
    generated: set[str]
    listing: pane_changes.PaneListing


def _read_checkout(
    checkout: str, folder: str, events: list[dict[str, Any]], record_folder: str | None
) -> _CheckoutReading:
    work = _r.pane_changes.pane_work(folder, events, record_folder)
    with ThreadPoolExecutor(max_workers=2) as pool:
        generated_job = pool.submit(_r.pane_changes.generated_paths, folder, set(work.files))
        base_job = pool.submit(_r.pane_changes.session_base, folder, work.since_ms)
        generated, base = generated_job.result(), base_job.result()
    wanted = set(work.files) - generated
    if not wanted or not base:
        empty = _r.pane_changes.PaneListing()
        return _r._CheckoutReading(checkout, work, base if wanted else None, generated, empty)
    listing = _r.pane_changes.pane_changes(folder, wanted, base)
    return _r._CheckoutReading(checkout, work, base, generated, listing)


def _read_pane_changes(workspace_id: str, session: Any, term: Any) -> list[_CheckoutReading]:
    """The pane's folder first, then every worktree its agent made and worked in."""
    record = _r._pane_record(session, term)
    events = _r._pane_events(record)
    record_folder = record.folder if record else None
    checkouts = [("", str(term.folder or session.folder))]
    checkouts += _r._agent_checkouts_of(workspace_id, session, term, events)
    with ThreadPoolExecutor(max_workers=max(1, min(4, len(checkouts)))) as pool:
        jobs = [
            pool.submit(_r._read_checkout, name, folder, events, record_folder)
            for name, folder in checkouts
        ]
        return [job.result() for job in jobs]


def _diff_item(diff: git_changes.FileDiff | None) -> PaneFileDiffItem | None:
    if diff is None:
        return None
    data = asdict(diff)
    data.pop("path", None)
    return _r.PaneFileDiffItem(**data)


@router.get(
    "/workspaces/{workspace_id}/terminals/{name}/changes",
    response_model=PaneChangesResponse,
    summary="Every file one pane's agent changed, committed or not",
)
async def get_pane_changes(workspace_id: str, name: str) -> PaneChangesResponse:
    """The pane's "Review changes" list.

    The files are the ones its agent's own record names as written; each is
    compared with the code before the agent's first write (``base``), so work
    it already committed shows as well as work still pending. A pane on its
    own worktree is read in that worktree, and so is a worktree its agent made
    and worked in. A pane whose record cannot be read answers an empty list.
    """
    session, term = _r._pane_of(workspace_id, name)
    folder = term.folder or session.folder
    # The repository check and the record's reading run side by side.
    changes, readings = await asyncio.gather(
        asyncio.to_thread(_r.git_changes.workspace_changes, folder, set()),
        asyncio.to_thread(_r._read_pane_changes, workspace_id, session, term),
    )
    if not changes.available:
        return _r.PaneChangesResponse(
            workspace_id=workspace_id, available=False, reason=changes.reason
        )
    files = [
        _r.PaneChangedFileItem(
            **asdict(item),
            authors=[
                _r.ChangeAuthorItem(
                    pane=term.name,
                    history_id=term.history_id,
                    agent=term.agent,
                    display_name=term.display_name,
                    last_edit_ms=reading.work.files.get(item.path, 0),
                )
            ],
            committed=item.path not in reading.listing.pending,
            diff=_r._diff_item(reading.listing.diffs.get(item.path)),
            checkout=reading.checkout,
            base=reading.base or "",
        )
        for reading in readings
        for item in reading.listing.files
    ]
    starts = [reading.work.since_ms for reading in readings if reading.work.since_ms > 0]
    generated = {path for reading in readings for path in reading.generated}
    return _r.PaneChangesResponse(
        workspace_id=workspace_id,
        available=True,
        branch=changes.branch,
        files=files,
        truncated=any(reading.listing.truncated for reading in readings),
        base=readings[0].base or "",
        since_ms=min(starts, default=0),
        generated=len(generated),
    )


@router.get(
    "/workspaces/{workspace_id}/terminals/{name}/diff",
    response_model=WorkspaceFileDiffResponse,
    summary="How one file a pane's agent changed differs from the code before it",
)
async def get_pane_file_diff(
    workspace_id: str, name: str, path: str, base: str, checkout: str = ""
) -> WorkspaceFileDiffResponse:
    """One file of the pane's review, against the ``base`` its list answered.

    ``checkout`` names the worktree the file lives in, as the list said.
    """
    session, term = _r._pane_of(workspace_id, name)
    folder = await asyncio.to_thread(_r._checkout_folder, workspace_id, session, term, checkout)
    try:
        diff = await asyncio.to_thread(_r.pane_changes.pane_file_diff, folder, path, base)
    except ValueError as exc:
        raise _r.HTTPException(status_code=400, detail=str(exc)) from None
    return _r.WorkspaceFileDiffResponse(workspace_id=workspace_id, **asdict(diff))


@router.get(
    "/workspaces/{workspace_id}/diff",
    response_model=WorkspaceFileDiffResponse,
    summary="How one workspace file differs from the last commit",
)
async def get_workspace_file_diff(workspace_id: str, path: str) -> WorkspaceFileDiffResponse:
    """Removed and added lines of one file, for the explorer's diff view.

    ``path`` may be workspace-relative or an absolute path inside the workspace
    (what a terminal printed). Anything outside the workspace is refused.
    """
    folder = await _r._workspace_folder(workspace_id)
    try:
        diff = await asyncio.to_thread(_r.git_changes.file_diff, folder, path)
    except ValueError as exc:
        raise _r.HTTPException(status_code=400, detail=str(exc)) from None
    return _r.WorkspaceFileDiffResponse(workspace_id=workspace_id, **asdict(diff))


@router.get("/folders/search", response_model=SearchResponse, summary="Search folders by name")
async def search(q: str, limit: int = 40) -> SearchResponse:
    """Find folders by name across the home and conventional code directories.

    Bounded by depth and a visit budget, so this stays a fast interactive search
    rather than a full-disk crawl (see ``folders.search_folders``).
    """
    capped = max(1, min(limit, 100))
    hits = await asyncio.to_thread(_r.search_folders, q, limit=capped)
    return _r.SearchResponse(
        query=q,
        entries=[_r.FolderItem(**asdict(e)) for e in hits],
        truncated=len(hits) >= capped,
    )


@router.post("/folders/create", response_model=CreateFolderResponse, summary="Create a new folder")
async def create_new_folder(req: CreateFolderRequest) -> CreateFolderResponse:
    """Make one folder so a workspace can start in a place that did not exist yet.

    A new project has no folder to pick; before this route the wizard could only
    open what was already on disk, and "make it in Explorer first, then come
    back" is the kind of detour nobody should need. One segment inside an
    existing parent, never a whole tree — see ``folders.create_folder``. A
    refusal comes back as ``error`` with the reason, not as a status code: the
    picker shows it next to the name field the same way it shows a path that
    does not exist.
    """
    entry, error = await asyncio.to_thread(_r.create_folder, req.parent, req.name)
    return _r.CreateFolderResponse(
        folder=_r.FolderItem(**asdict(entry)) if entry else None,
        error=error,
    )


@router.get(
    "/folders/native",
    response_model=NativePickerSupport,
    summary="Can this machine show the system folder window?",
)
async def native_picker_support(request: Request) -> NativePickerSupport:
    """Whether ``POST /folders/native`` would actually put a window on a screen.

    Asked before the button is offered, because a button that cannot work is
    worse than no button. Two independent conditions, and the caller is told
    which one failed:

    * the machine has a desktop session and a program that can draw a dialog,
    * the request came from this machine — the window opens where the SERVER
      runs, so from another device it would appear on a screen nobody is
      looking at and quietly wait there.
    """
    if not _r.is_loopback_request(request.scope):
        return _r.NativePickerSupport(
            available=False,
            reason=(
                "The folder window would open on the computer running Dodaios, not on "
                "this one. Browse or paste a path instead."
            ),
        )
    probe = await asyncio.to_thread(_r.native_picker.support)
    return _r.NativePickerSupport(
        available=probe.available, backend=probe.backend, reason=probe.reason
    )


@router.post(
    "/folders/native",
    response_model=NativePickResponse,
    summary="Open the system folder window",
)
async def open_native_picker(request: Request, req: NativePickRequest) -> NativePickResponse:
    """Show the operating system's own folder dialog and return what was picked.

    Cancelling is a normal outcome, not an error — the response says
    ``cancelled`` and the wizard simply keeps whatever was selected before.

    Only one window at a time: the dialog is modal to the person, not to the
    process, so a second request while one is open would stack invisible windows
    on the desktop and leave the user clicking through dialogs they never asked
    for. The second caller is told to finish the first one (409).
    """
    if not _r.is_loopback_request(request.scope):
        raise _r.HTTPException(
            status_code=403,
            detail=(
                "The folder window can only be opened from the computer running Dodaios. "
                "Browse to the folder or paste its path instead."
            ),
        )
    if _r._native_picker_lock.locked():
        raise _r.HTTPException(
            status_code=409,
            detail="A folder window is already open — finish that one first.",
        )
    async with _r._native_picker_lock:
        result = await asyncio.to_thread(_r.native_picker.choose_folder, start=req.start)
    return _r.NativePickResponse(path=result.path, cancelled=result.cancelled, error=result.error)

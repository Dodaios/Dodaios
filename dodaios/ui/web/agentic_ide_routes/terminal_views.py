"""Recaps, activity, prompt history, reports, conversation and timeline of a terminal."""

from __future__ import annotations

import asyncio
from typing import Annotated, Any

from fastapi import APIRouter, Query

from dodaios.agentic_ide import recap_engine
from dodaios.agentic_ide.session import Session, Terminal
from dodaios.ui.web import agentic_ide_routes as _r
from dodaios.ui.web.agentic_ide_routes.models import (
    ActivityResponse,
    LastPrompt,
    PicksRequest,
    PromptHistoryResponse,
    RecapEdit,
    RecapsResponse,
    TerminalRecap,
)

router = APIRouter()


@router.get("/recaps", response_model=RecapsResponse, summary="What every terminal is doing")
def get_recaps(workspace_id: str | None = None) -> RecapsResponse:
    """A short recap per pane — the header line and its hover tooltip.

    Separate from ``/state`` because the two change at completely different
    rates. The workspace state changes when a pane is opened, closed or moved,
    which is rare; a recap changes whenever an agent prints something, which is
    constantly. Polling ``/state`` fast enough for a live recap would re-send
    every project profile, resume flag and account label several times a minute
    to update one sentence — so the cheap half is its own read.

    Without ``workspace_id`` the workspace on screen answers. An unknown or
    closed one comes back empty rather than as an error: a poll that outlives
    the workspace it was started for is normal, not a failure worth a red pane.
    """
    session = _r.get_registry().get(workspace_id)
    if session is None:
        return _r.RecapsResponse(workspace_id=None, terminals=[])
    rows: list[TerminalRecap] = []
    for term in session.terminals:
        # The replayed screen, read ONCE per pane: the summarizer wants it and
        # so does the deterministic floor underneath it.
        lines = term.transcript.lines()
        # This poll is the app's only evidence that somebody is actually looking
        # at this workspace, which is why the refresh is scheduled here rather
        # than wherever a pane happens to be serialized. It returns immediately;
        # a summary that is due runs in the background and lands in the next
        # poll's answer.
        _r.recap_engine.refresh_soon(term, lines=lines, folder=session.folder)
        rows.append(_r._recap_row(term, _r.recap_engine.recap_for(term, lines=lines)))
    return _r.RecapsResponse(workspace_id=session.id, terminals=rows)


@router.get(
    "/activity",
    response_model=ActivityResponse,
    summary="Whether each pane's agent is still working",
)
def get_activity(workspace_id: str | None = None) -> ActivityResponse:
    """The status badge's own read — every pane's activity, and nothing else.

    Split from ``/recaps`` for the same reason ``/recaps`` is split from
    ``/state``: the two change on different clocks and cost different amounts.
    A recap is a sentence and scheduling one walks the transcript through the
    summarizer, so that poll is deliberately relaxed — which left the badge
    beside it reporting "working" seconds after a pane had visibly started.
    This read is one stamped word per pane, cheap enough to poll every second
    or two, so the badge can keep up with the pane it describes.

    Same conventions as ``/recaps``: without ``workspace_id`` the workspace on
    screen answers, and an unknown or closed one comes back empty rather than
    as an error — a poll that outlives its workspace is normal.
    """
    session = _r.get_registry().get(workspace_id)
    if session is None:
        return _r.ActivityResponse(workspace_id=None, terminals=[])
    return _r.ActivityResponse(
        workspace_id=session.id,
        terminals=[_r.TerminalActivity(**_r._activity_fields(term)) for term in session.terminals],
    )


def _activity_fields(term: Terminal) -> dict[str, object]:
    """The activity half of a pane row, from the pane's own stamped reading.

    One builder for the fast poll and the recap poll both, so "the two polls
    report the same reading" is a property of the code rather than a promise
    kept by two call sites staying in step.
    """
    reading = term.reading()
    return {
        "key": term.key,
        "name": term.name,
        "status": term.status,
        "activity": reading.activity,
        "activity_since": reading.since,
        "worked": _r.has_work_behind_it(term),
    }


def _recap_row(term: Terminal, summary: recap_engine.SmartRecap) -> TerminalRecap:
    """One pane's recap as every recap route reports it.

    One builder for all four, so the poll and the three actions can never drift
    into describing the same pane differently — the drift class §5 calls out,
    on a payload that is read four times a minute. The activity half rides in
    from `_activity_fields`, the same builder the fast poll answers with.
    """
    return _r.TerminalRecap(
        **_r._activity_fields(term),
        recap=summary.headline,
        recap_detail=summary.detail,
        source=summary.source,
        reason=summary.reason,
        writer=summary.writer,
        note=summary.note,
        generated_at=summary.generated_at,
    )


def _pane_for_recap(name: str, workspace_id: str | None) -> tuple[Terminal, Session]:
    """The pane called ``name`` and the workspace holding it.

    Without a ``workspace_id`` the search widens to every OPEN workspace rather
    than stopping at the one on screen: a recap is edited from a pane that is
    visible, and "visible" and "active" come apart the moment a second window is
    open on a second workspace.
    """
    registry = _r.get_registry()
    if workspace_id is not None:
        session = registry.get(workspace_id)
        if session is None:
            raise _r.HTTPException(status_code=404, detail="That workspace is not open.")
        term = session.find(name)
        if term is None:
            raise _r.HTTPException(status_code=404, detail=f"No terminal called {name!r}.")
        return term, session
    for session in registry.sessions:
        term = session.find(name)
        if term is not None:
            return term, session
    raise _r.HTTPException(status_code=404, detail=f"No terminal called {name!r}.")


@router.put(
    "/terminals/{name}/recap",
    response_model=TerminalRecap,
    summary="Write a terminal's recap yourself",
)
def set_terminal_recap(
    name: str, payload: RecapEdit, workspace_id: str | None = None
) -> TerminalRecap:
    """Replace what the header of terminal ``name`` says with your own words.

    The one thing neither the model nor the string rules can know is what YOU
    are using a pane for — "the branch I'm about to demo", "leave this one
    alone", "the rewrite, second attempt". A recap written here wins over both,
    and the background summarizer stops re-describing that pane until it is
    cleared with ``DELETE``.

    An empty ``recap`` clears it, which is what selecting the text and deleting
    it plainly means.
    """
    term, _session = _r._pane_for_recap(name, workspace_id)
    summary = _r.recap_engine.pin(
        _r.recap_engine.pane_id(term), payload.recap, payload.recap_detail
    )
    if not summary.headline:
        # Cleared rather than written: answer with whatever the pane says now.
        summary = _r.recap_engine.recap_for(term, lines=term.transcript.lines())
    return _r._recap_row(term, summary)


@router.delete(
    "/terminals/{name}/recap",
    response_model=TerminalRecap,
    summary="Drop a hand-written recap",
)
def clear_terminal_recap(name: str, workspace_id: str | None = None) -> TerminalRecap:
    """Hand terminal ``name`` back to the automatic recap.

    Also clears the back-off, so a pane whose summaries were failing an hour ago
    tries again on the next poll instead of sitting out the rest of its quiet
    window.
    """
    term, _session = _r._pane_for_recap(name, workspace_id)
    _r.recap_engine.unpin(_r.recap_engine.pane_id(term))
    return _r._recap_row(term, _r.recap_engine.recap_for(term, lines=term.transcript.lines()))


@router.post(
    "/terminals/{name}/recap/refresh",
    response_model=TerminalRecap,
    summary="Summarize a terminal again now",
)
async def refresh_terminal_recap(name: str, workspace_id: str | None = None) -> TerminalRecap:
    """Read terminal ``name`` again and write a fresh recap, waiting for it.

    The background summarizer is deliberately lazy — one summary per pane per
    75 seconds, and only when something material has changed — which is right
    for a header nobody is looking at and wrong the moment somebody is. This
    skips every one of those gates and returns the new sentence.

    Never fails because of the model: an install with no key, a depleted
    provider or a timeout comes back with the transcript-derived recap and a
    ``reason`` of ``unavailable`` plus a ``note`` saying what happened. Missing
    a summary is not an error worth a red pane (§3).
    """
    term, session = _r._pane_for_recap(name, workspace_id)
    summary = await _r.recap_engine.summarize_now(
        term, lines=term.transcript.lines(), folder=session.folder
    )
    return _r._recap_row(term, summary)


@router.get(
    "/terminals/{name}/prompt",
    response_model=LastPrompt,
    summary="The exact prompt a terminal was last sent",
)
def get_last_prompt(name: str, workspace_id: str | None = None) -> LastPrompt:
    """What terminal ``name`` was last told to do, word for word.

    This is the proof half of a delivery. Dodaios composes a brief, types it
    into a pane and says it did — and until this existed, the only evidence was
    the pane's own screen, which is exactly what is missing in every case worth
    checking: a pane that had parked its output, an emulator that never
    painted, a socket that reconnected a moment later, a CLI that redrew its
    input box without the text ever scrolling into view. "I sent it" and "you
    can read what I sent" are different claims, and only the second one can be
    verified by the person who has to trust it.

    Answers for a pane that has never been sent anything too, with an empty
    ``text`` and a null ``at`` — "nothing was sent here" is itself an answer,
    and a 404 would read as "no such pane".
    """
    term, _session = _r._pane_for_recap(name, workspace_id)
    return _r.LastPrompt(
        name=term.name,
        text=term.last_prompt,
        chars=len(term.last_prompt),
        at=term.last_prompt_at,
        submitted=term.submitted,
        prompts_sent=term.prompts_sent,
    )


@router.get(
    "/terminals/{name}/prompts",
    response_model=PromptHistoryResponse,
    summary="Every prompt sent to one terminal",
)
async def get_prompt_history(name: str, workspace_id: str | None = None) -> PromptHistoryResponse:
    """Read every exact prompt handed to this pane, newest first.

    Prompt bodies live outside the workspace snapshot and are loaded only for
    this request. That keeps the IDE's state poll and first-screen restore small
    even when a workspace has many panes with long coding briefs.
    """
    term, _session = _r._pane_for_recap(name, workspace_id)
    stored = await asyncio.to_thread(_r.prompt_history.load, term.history_id)
    entries = _r.prompt_history.merged(stored, term.prompt_records)
    total = max(term.prompts_sent, len(entries))
    return _r.PromptHistoryResponse(
        name=term.name,
        total=total,
        available=len(entries),
        complete=len(entries) >= term.prompts_sent,
        items=[
            _r.PromptHistoryItem(
                id=entry.id,
                sequence=entry.sequence,
                text=entry.text,
                chars=len(entry.text),
                at=entry.at,
                submitted=entry.submitted,
            )
            for entry in reversed(entries)
        ],
    )


def _terminal_or_http_error(name: str) -> tuple[Session, Terminal]:
    """Resolve a globally unique pane name with consistent HTTP errors."""
    registry = _r.get_registry()
    found = registry.find_terminal(name)
    if found is not None:
        return found
    if not registry.sessions:
        raise _r.HTTPException(status_code=409, detail="No Agentic-IDE session is running.")
    known = ", ".join(t.name for s in registry.sessions for t in s.terminals) or "none"
    raise _r.HTTPException(
        status_code=404, detail=f"No terminal called {name!r}. Running: {known}."
    )


@router.get("/terminals/{name}/report", summary="What one terminal is doing")
def terminal_report(name: str, lines: int = 40) -> dict:
    """Status plus the recent readable output of the terminal called ``name``."""
    try:
        return _r.get_registry().report(name, lines)
    except _r.SessionError as exc:
        raise _r.HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/screens", summary="Read-only screen snapshots of several panes")
def pane_screens(
    pane: Annotated[
        list[str] | None,
        Query(description="`<workspace_id>:<key>`, repeatable; at most 8 are read."),
    ] = None,
) -> dict:
    """The visible rows of each requested pane — what the office's monitors draw.

    Unknown panes are omitted rather than failing the whole poll. The screen
    buffers are written on the event loop, so the read itself hops back onto
    the loop and needs no lock (see :mod:`dodaios.agentic_ide.screen_feed`);
    parsing and the response stay in the threadpool.
    """
    import anyio.from_thread  # noqa: PLC0415 - only this route needs the loop portal

    refs = _r.screen_feed.parse_pane_refs(pane or [])
    screens = anyio.from_thread.run_sync(_r.screen_feed.collect_screens, _r.get_registry(), refs)
    return {"screens": screens}


@router.get(
    "/terminals/{name}/conversation",
    summary="One terminal's conversation, as the CLI itself recorded it",
)
async def terminal_conversation(name: str, workspace: str | None = None) -> dict:
    """The turns of a pane's conversation — roles, prose and the steps between.

    Read from the coding CLI's OWN record rather than from the pane's screen. A
    TUI is a picture: it repaints in place, wraps to whatever width it had, and
    prints banners and spinners that mean nothing afterwards, so anything that
    reconstructs a conversation from it is guessing. The file the CLI writes to
    resume itself has none of those problems — roles are declared and tool calls
    carry their arguments (see :mod:`dodaios.agentic_ide.agent_transcript`).

    Two different "no", deliberately kept apart:

    * ``readable: false`` — this CLI keeps no record anyone can read. A settled
      fact about the product, so the surface can switch to the live pane and
      stay there.
    * ``readable: true, available: false`` — it does, but not yet: the file
      appears when the conversation starts, and one CLI only reveals its session
      id after the fact. Transient, so the surface WAITS rather than giving up.

    Collapsing the two is a real bug: a pane whose id has not been discovered
    yet would be treated as a CLI that can never be read, and a conversation
    that was seconds away would never be shown.

    ``workspace`` names the tab the pane belongs to. Without it the front
    workspace answers first, which is right for a spoken "show me T2" and wrong
    for a list: every workspace numbers its panes from T1, so a row clicked in a
    background tab would open the front tab's conversation instead.
    """
    found = _r.get_registry().find_terminal(name, workspace)
    if found is None:
        raise _r.HTTPException(status_code=404, detail=f"No terminal called {name}")
    _session, term = found
    readable = _r.agent_transcript.can_read(term.agent)
    handle = term.resume
    if handle is None or not readable:
        return {
            "terminal": term.name,
            "agent": term.agent,
            "readable": readable,
            "available": False,
            "turns": [],
        }
    # Off the event loop: this opens a file that can be megabytes, and the loop
    # it would otherwise block is the one carrying every pane's output.
    turns = await asyncio.to_thread(
        _r.agent_transcript.read,
        term.agent,
        handle.id,
        # The history to ask is the PANE's account: each subscription of the
        # same CLI keeps its conversations in its own directory, and the machine
        # default would hand back a different account's chat.
        home=_r.account_home(term.agent, term.account),
    )
    if turns is None:
        # The reader exists and the pane has an id; the file simply is not there
        # yet. Still transient — `readable` stays true and the surface waits.
        return {
            "terminal": term.name,
            "agent": term.agent,
            "readable": True,
            "available": False,
            "turns": [],
        }
    return {
        "terminal": term.name,
        "agent": term.agent,
        "readable": True,
        "available": True,
        "turns": [t.to_dict() for t in turns],
    }


async def _with_prompt_receipts(term: Terminal, session: Session, events: list[dict]) -> list[dict]:
    """The transcript's events with the person's own words and pictures folded in.

    The CLI's record holds the brief Jarvis typed; the pane's prompt history
    holds what the person said and dropped alongside it. Joined here, off the
    event loop (the history is a file), so the chat stage draws the sentence
    and the image where the transcript alone would draw a "## Task" brief.
    """
    from dodaios.agentic_ide import prompt_receipts

    stored = await asyncio.to_thread(_r.prompt_history.load, term.history_id)
    entries = _r.prompt_history.merged(stored, term.prompt_records)
    return prompt_receipts.annotate(events, entries, workspace_id=session.id)


@router.get(
    "/terminals/{name}/timeline",
    summary="One terminal's conversation as agent-chat events",
)
async def terminal_timeline(name: str, workspace: str | None = None) -> dict:
    """The pane's conversation in the agent chat's own event vocabulary.

    The chat stage of the Agentic IDE shows a running coding CLI the way the
    front page shows a chat — the thinking where it happened, every tool call
    with its result, the tokens a turn cost — and it does so with the SAME
    timeline component. That component folds the event log of
    :mod:`dodaios.agent_chat.events`; this answers in that log's shape, read
    from the CLI's own transcript (:func:`agent_transcript.read_events`), so
    one renderer serves both and neither can drift from the other.

    Same two "no" as the conversation endpoint (``readable`` / ``available``),
    for the same reasons. ``live`` is what the file cannot know and the stage
    needs: whether the pane is still working — it decides whether the last
    turn is drawn as running or as done, and how eagerly a client polls.
    """
    found = _r.get_registry().find_terminal(name, workspace)
    if found is None:
        raise _r.HTTPException(status_code=404, detail=f"No terminal called {name}")
    _session, term = found
    readable = _r.agent_transcript.can_read(term.agent)
    reading = term.reading()
    live = reading.activity in ("working", "starting")
    base = {
        "terminal": term.name,
        "agent": term.agent,
        "readable": readable,
        "live": live,
        "activity": reading.activity,
    }
    handle = term.resume
    from dodaios.workspace import launch_picks

    # Which of the three the CLI takes as a typed command while it runs
    # (`POST /terminals/{name}/picks`). The composer locks the pills it does
    # not, and says a new chat is where those change.
    base["runtime_picks"] = launch_picks.runtime_picks_for(term.agent).offers()
    # What the pane was OPENED on. The transcript is the better witness — it
    # reports what the CLI actually used — but it only speaks once a turn has
    # finished, and a CLI that records none of the three never speaks at all.
    # Until then these are the honest answer, and they are why a pane opened
    # on Opus stops reporting itself as "Default" while it is still thinking.
    empty = {
        **base,
        "available": False,
        "events": [],
        "model": term.model,
        "effort": term.effort,
        "permission_mode": term.permission_mode,
    }
    if handle is None or not readable:
        return empty
    read_result = await asyncio.to_thread(
        _r.agent_transcript.read_timeline,
        term.agent,
        handle.id,
        home=_r.account_home(term.agent, term.account),
        live=live,
    )
    if read_result is None:
        return empty
    return {
        **base,
        "available": True,
        "events": await _r._with_prompt_receipts(term, _session, read_result.events),
        # What the pane runs on, by its own account — the composer's pills —
        # falling back to what it was opened on for whatever the CLI's record
        # leaves out (see ``empty`` above).
        # ...except for a pick the pane took THROUGH the chat: `apply_picks`
        # wrote it once the CLI's command left the input line, and the record
        # only catches up with the next reply. Until the record has written
        # anything newer than that pick, the pane's own field is the newer
        # witness — which is what keeps a pill from flipping back for a poll
        # or two after a pick. A change typed in the terminal by hand is the
        # record's to report, as before.
        **_r._picks_now(term, read_result),
    }


def _picks_now(term: Any, read_result: Any) -> dict[str, str]:
    """The pane's model / effort / permission stance, by the newest witness."""
    events = read_result.events or []
    newest_ms = max((int(e.get("ts_ms") or 0) for e in events), default=0)
    out: dict[str, str] = {}
    for pick in ("model", "effort", "permission_mode"):
        recorded = getattr(read_result, pick, "") or ""
        own = getattr(term, pick, "") or ""
        picked_ms = term.picked_at.get(pick, 0.0) * 1000
        out[pick] = own if own and picked_ms > newest_ms else (recorded or own)
    return out


@router.post("/terminals/{name}/start", summary="Start a terminal nobody has opened yet")
async def terminal_start(name: str, workspace: str | None = None) -> dict:
    """Start the pane's agent now instead of when a viewer first attaches.

    For callers that open panes without showing them — the office's spawn
    point hands each new pane a task and would otherwise wait on a pane that
    never starts. A pane that is already running is not touched.
    """
    try:
        term = _r.get_registry().start_pending(name, workspace)
    except _r.SessionError as exc:
        raise _r.HTTPException(status_code=404, detail=str(exc)) from exc
    return {"terminal": term.name, "status": term.status}


@router.post(
    "/terminals/{name}/interrupt",
    summary="Interrupt what one terminal's agent is doing (Escape)",
    openapi_extra={"x-jarvis-dangerous": True},
)
def terminal_interrupt(name: str, workspace: str | None = None) -> dict:
    """Press Escape in the pane — the chat stage's Stop button.

    The coding CLIs stop their current turn on Escape (Claude Code says so in
    its own status line: "esc to interrupt"), and the pane's keyboard path is
    the one that sends it (`Registry.write`): the pane treats it exactly like
    the person pressing the key, activity bookkeeping included. Nothing is
    closed — the prompt comes back and the conversation goes on.
    """
    registry = _r.get_registry()
    found = registry.find_terminal(name, workspace)
    if found is None:
        raise _r.HTTPException(status_code=404, detail=f"No terminal called {name}")
    session, term = found
    if not registry.write(term.name, "\x1b", session.id):
        raise _r.HTTPException(status_code=409, detail=f"{term.name} is not running.")
    return {"terminal": term.name, "sent": "escape"}


@router.post(
    "/terminals/{name}/picks",
    summary="Change what one running terminal's agent runs on (model, effort, permissions)",
)
async def terminal_picks(name: str, req: PicksRequest, workspace: str | None = None) -> dict:
    """Type the CLI's own command for each pick into the pane — the chat stage's pills.

    A running process keeps the model, effort and permission stance it was
    launched with; what changes them is the CLI's own command line, and only
    for the picks the CLI has a command for (``dodaios.workspace.launch_picks
    .RuntimePicks``). The answer says which picks were taken and, for each
    that was not, why — the composer shows that sentence beside the pill
    instead of a pick that quietly did nothing.

    409 when the pane is not running or NO pick could be taken; 200 with the
    per-pick verdicts otherwise.
    """
    registry = _r.get_registry()
    if req.model is None and req.effort is None and req.permission_mode is None:
        raise _r.HTTPException(status_code=422, detail="Nothing to change: no pick was given.")
    try:
        result = await registry.apply_picks(
            name,
            workspace_id=workspace,
            model=req.model,
            effort=req.effort,
            permission_mode=req.permission_mode,
        )
    except _r.SessionError as exc:
        status = 404 if "no terminal" in str(exc).lower() else 409
        raise _r.HTTPException(status_code=status, detail=str(exc)) from exc
    if not result["applied"]:
        raise _r.HTTPException(
            status_code=409,
            detail=" ".join(result["declined"].values()) or "The pane took none of the picks.",
        )
    return result

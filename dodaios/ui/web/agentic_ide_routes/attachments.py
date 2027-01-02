"""Voice attachments, file drops onto a pane and the fan-out."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

from fastapi import APIRouter, File, Form, Request, UploadFile

from dodaios.agentic_ide import drop_analysis, drops
from dodaios.agentic_ide.session import PendingPromptAttachmentBatch
from dodaios.ui.web import agentic_ide_routes as _r
from dodaios.ui.web.agentic_ide_routes.models import FanOutRequest

router = APIRouter()


@router.get(
    "/voice-attachments",
    summary="List every file batch waiting for a spoken terminal prompt",
)
async def all_terminal_voice_attachments() -> dict:
    """Hydrate the persistent orb panel after navigation or a remount."""
    batches: list[dict] = []
    for session in _r.get_registry().sessions:
        for term in session.terminals:
            async with term.pending_prompt_attachment_lock:
                batches.extend(
                    {
                        "terminal": term.name,
                        "batch_id": batch.batch_id,
                        "files": list(batch.files),
                        "reserved": (batch.batch_id in term.pending_prompt_attachment_reservations),
                    }
                    for batch in term.pending_prompt_attachment_batches
                )
    return {"batches": batches}


@router.get(
    "/terminals/{name}/voice-attachments",
    summary="List files waiting for a terminal's next spoken prompt",
)
async def terminal_voice_attachments(name: str) -> dict:
    """Return authoritative pending batches for the orb receipt."""
    found = _r.get_registry().find_terminal(name)
    if found is None:
        # A closed pane owns no pending context. Returning an empty authoritative
        # list lets a preserved voice panel retire its old receipt cleanly.
        return {"terminal": name, "batches": []}
    _session, term = found
    async with term.pending_prompt_attachment_lock:
        batches = [
            {
                "batch_id": batch.batch_id,
                "files": list(batch.files),
                "reserved": (batch.batch_id in term.pending_prompt_attachment_reservations),
            }
            for batch in term.pending_prompt_attachment_batches
        ]
    return {"terminal": term.name, "batches": batches}


@router.delete(
    "/terminals/{name}/voice-attachments/{batch_id}",
    summary="Remove files waiting for a terminal's spoken prompt",
)
async def remove_terminal_voice_attachments(name: str, batch_id: str) -> dict:
    """Cancel one unconsumed orb drop; stored files remain in the workspace."""
    found = _r.get_registry().find_terminal(name)
    if found is None:
        return {"terminal": name, "batch_id": batch_id, "removed": False}
    _session, term = found
    async with term.pending_prompt_attachment_lock:
        if batch_id in term.pending_prompt_attachment_reservations:
            raise _r.HTTPException(
                status_code=409,
                detail="That attachment batch is already being added to a prompt.",
            )
        before = len(term.pending_prompt_attachment_batches)
        term.pending_prompt_attachment_batches[:] = [
            batch for batch in term.pending_prompt_attachment_batches if batch.batch_id != batch_id
        ]
        removed = len(term.pending_prompt_attachment_batches) != before
    return {"terminal": term.name, "batch_id": batch_id, "removed": removed}


@router.post("/terminals/{name}/attach", summary="Drop or paste files onto a terminal")
async def terminal_attach(
    name: str,
    files: list[UploadFile] | None = File(default=None),  # noqa: B008
    paths: str | None = Form(default=None),  # noqa: B008
    submit: bool = Form(default=False),  # noqa: B008
    note: str | None = Form(default=None),  # noqa: B008
    analyze: bool = Form(default=False),  # noqa: B008
    deliver: bool = Form(default=True),  # noqa: B008
    stage_for_voice: bool = Form(default=False),  # noqa: B008
) -> dict:
    """Put dropped or pasted files in front of the agent in terminal ``name``.

    Two inputs, either or both:

    * ``paths`` — newline-separated real paths the browser DID manage to hand
      over (an Explorer/Finder drag usually carries them). Nothing is copied;
      one inside the workspace is referenced where it lies, one outside is
      copied in, because an agent's access to unrelated parts of the disk is
      neither guaranteed nor silent.
    * ``files`` — raw bytes, for everything with no path at all: a screenshot
      pasted from the clipboard, an image dragged off a web page.

    The resulting references are TYPED into the pane, not submitted, so the user
    can add a sentence before pressing Enter — which is what someone dropping a
    screenshot almost always wants to do. ``submit=true`` sends it as-is.

    Two flags change what a drop is FOR, and the prompt bar uses both:

    * ``analyze=true`` reads the files' contents — a vision-capable model
      describes an image, a document has its text extracted — and returns that
      under ``analysis``. Hand it back to ``/terminals/{name}/prompt`` as
      ``attachments`` and the composed brief carries the picture's contents,
      which is what makes dropping a screenshot work against an agent that
      cannot open one.
    * ``deliver=false`` stores and analyses without typing anything into the
      pane, for a caller that is assembling a prompt rather than handing the
      agent a path right now. The files are on disk and referenced either way,
      so nothing is lost if the user then walks away.
    * ``stage_for_voice=true`` keeps the returned analyses on this pane until
      its next spoken prompt is composed. It requires ``deliver=false`` so one
      gesture cannot both type a loose path and attach the same file to a later
      brief.
    """
    if stage_for_voice and deliver:
        raise _r.HTTPException(
            status_code=422,
            detail="Staging a voice-prompt attachment requires deliver=false.",
        )
    # Staging without analysis would preserve only a filename, which is exactly
    # what makes screenshots useless to text-only coding CLIs. Treat the staging
    # flag as the stronger request instead of relying on every client to send
    # both booleans forever.
    analyze = analyze or stage_for_voice
    registry = _r.get_registry()
    # Resolved across every open workspace, not just the front one: call-signs
    # are unique across them, and a file dropped on a pane belongs to THAT
    # pane's folder — which is also where a copied file has to land.
    session, term = _r._terminal_or_http_error(name)

    references: list[str] = []
    stored_names: list[str] = []
    copied = 0
    # (name, bytes, reference) for everything that ends up attached — collected
    # only when the caller asked for an analysis, because reading a file the
    # agent could simply open itself is work nobody is waiting for. The
    # reference travels with the bytes so the description and the path the agent
    # opens can never drift apart.
    readable: list[tuple[str, bytes, str]] = []

    # 1. Paths that came with the drag. A path already inside the workspace is
    #    used as it lies; anything else is copied in. Sources stay paths or
    #    open files rather than bytes, so a screen recording streams to disk
    #    instead of being held in memory whole.
    to_copy: list[tuple[str, drops.DropSource]] = []
    for raw in (paths or "").splitlines():
        candidate = raw.strip()
        if not candidate:
            continue
        inside = _r.drops.within_workspace(candidate, session.folder)
        if inside is not None:
            reference = _r.drops.reference(inside, agent=term.agent)
            references.append(reference)
            stored_names.append(Path(inside).name)
            if analyze:
                # Nothing is copied on this route, so the bytes have to be read
                # here to be described. A failure is not fatal: the reference
                # still ships, the file simply goes undescribed.
                try:
                    body = await asyncio.to_thread(
                        _r.drops.read_for_analysis, Path(session.folder) / inside
                    )
                except OSError as exc:
                    _r.log.info(
                        "Agentic IDE attach: %r not readable for analysis (%s)", inside, exc
                    )
                else:
                    if body is not None:
                        readable.append((Path(inside).name, body, reference))
            continue
        # expanduser() is string/env work, not a filesystem call; the stat
        # itself goes to a worker thread (a dropped file may live on a slow
        # network share).
        resolved = Path(candidate).expanduser()  # noqa: ASYNC240
        if not await asyncio.to_thread(resolved.is_file):
            _r.log.info("Agentic IDE attach: unreadable dropped path %r", candidate)
            continue
        to_copy.append((resolved.name, resolved))

    # 2. Bytes the browser handed over directly. The web server has already
    #    spooled each upload to a temporary file; it is copied from there.
    for upload in files or []:
        to_copy.append((upload.filename or "file", upload.file))

    # ``store`` silently skips empty entries, so they are dropped HERE instead —
    # that keeps ``stored[i]`` paired with ``to_copy[i]`` positionally. Pairing
    # by name would be wrong: two files that sanitize to the same name are
    # stored as two distinct files but would collapse into one key, and one drop
    # would be referenced twice while the other went missing.
    sizes = await asyncio.to_thread(lambda: [_r.drops.size_of(src) for _n, src in to_copy])
    to_copy = [pair for pair, size in zip(to_copy, sizes, strict=True) if size != 0]

    if to_copy:
        try:
            stored = await asyncio.to_thread(_r.drops.store, session.folder, to_copy)
        except _r.drops.DropError as exc:
            raise _r.HTTPException(status_code=422, detail=str(exc)) from exc
        copied = len(stored)
        for item, (_original, source) in zip(stored, to_copy, strict=True):
            reference = _r.drops.reference(item.relative_path, agent=term.agent)
            references.append(reference)
            stored_names.append(item.name)
            if analyze:
                # A file too large to analyse still ships; it goes undescribed.
                body = await asyncio.to_thread(_r.drops.read_for_analysis, source)
                if body is not None:
                    readable.append((item.name, body, reference))

    if not references:
        raise _r.HTTPException(
            status_code=422,
            detail="That drop carried nothing this pane could use.",
        )

    analysis_items: list[drop_analysis.DropAnalysis] = []
    if analyze and readable:
        analysis_items = await _r._analyze_drops(readable)

    voice_batch: PendingPromptAttachmentBatch | None = None
    if stage_for_voice and analysis_items:
        try:
            voice_batch = await _r.prompt_attachments.enqueue(term, analysis_items, stored_names)
        except _r.prompt_attachments.PromptAttachmentQueueFull as exc:
            raise _r.HTTPException(status_code=409, detail=str(exc)) from exc

    analysis = [item.to_dict() for item in analysis_items]

    payload = " ".join(references)
    if note and note.strip():
        payload = f"{payload} {note.strip()}"

    delivered = False
    try:
        if not deliver:
            # Held deliberately: the caller is building a prompt around these
            # files and will send the whole thing itself.
            pass
        elif submit:
            await registry.send_prompt(term.name, payload)
            delivered = True
        else:
            # Typed, not submitted: the user still wants to say what to DO with
            # the file. A leading space keeps it off whatever they already typed.
            if not registry.write(term.key, f"{payload} "):
                raise _r.HTTPException(
                    status_code=409,
                    detail=f"{term.name} is not accepting input right now.",
                )
            delivered = True
    except _r.SessionError as exc:
        raise _r.HTTPException(status_code=409, detail=str(exc)) from exc

    return {
        "ok": True,
        "terminal": term.name,
        "references": references,
        "files": stored_names,
        "copied": copied,
        "submitted": bool(submit and delivered),
        "delivered": delivered,
        "analysis": analysis,
        "staged_for_voice": len(analysis_items) if stage_for_voice else 0,
        "voice_batch_id": voice_batch.batch_id if voice_batch else None,
    }


async def _analyze_drops(
    readable: list[tuple[str, bytes, str]],
) -> list[drop_analysis.DropAnalysis]:
    """Describe/extract the dropped files. Never raises — an analysis is a bonus.

    A drop that reached this point is already stored and referenced; the pane
    works with or without a description, so a provider outage here must cost the
    description and nothing else.
    """
    import mimetypes

    from dodaios.brain.drop_context import DroppedItem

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
        return await _r.drop_analysis.analyze(items)
    except Exception as exc:  # noqa: BLE001 - the drop itself already succeeded
        _r.log.info("Agentic IDE attach: analysis failed (%s)", exc)
        return []


# Not an app action (``x-jarvis-exclude``): a model reaches coding panes through
# workspace-orchestrate, which addresses them by ID and keeps a delivery receipt.
# These routes pick a pane by call-sign in whichever workspace is in front.
@router.post(
    "/fanout",
    summary="Run one task across several coding agents",
    openapi_extra={"x-jarvis-exclude": True},
)
async def fanout(request: Request, req: FanOutRequest) -> dict:
    """Brief a fleet: open the panes if asked, divide the work, deliver it.

    The one place a multi-agent run is started from, so voice, CLI and UI cannot
    grow three different ideas of what "split the work between you" means.

    Three independent decisions, each optional:

    * ``spawn`` opens panes first and briefs ONLY those. Panes that were already
      working on something else are not interrupted by a fleet request.
    * ``split`` divides the instruction into one assignment per agent instead of
      handing all of them the same sentence. Without it every agent gets the
      same brief, which is right for "all of you run the tests" and wrong for
      "audit the codebase between you".
    * ``dry_run`` plans and returns the division of labour without typing
      anything, so eight agents can be reviewed before they start.

    ``ok`` is true only when EVERY addressed agent was briefed. A partial
    fan-out is not a success: it is the failure this endpoint's honesty rules
    exist for, so ``undelivered`` names every agent that was not reached and
    why.
    """
    from dodaios.agentic_ide import fanout as fanout_mod
    from dodaios.agentic_ide import work_split

    registry = _r.get_registry()
    if registry.session is None:
        raise _r.HTTPException(status_code=409, detail="No Agentic-IDE session is running.")

    # A spawn for an instruction that JUST went to panes still open is a
    # duplicate, not a new order — the router brain re-issued a live 2026-08-11
    # order 37 s later because the first fleet's success was not yet visible in
    # its context, and four agents ended up racing on the same task in one
    # shared working tree. Checked before any pane opens so a refusal leaves
    # nothing behind. Re-briefing EXISTING panes stays allowed: those repeats
    # are visible to the user and cheap to make deliberately.
    if req.spawn and not req.dry_run and not req.force:
        from dodaios.agentic_ide import fanout as fanout_guard

        duplicate = fanout_guard.find_duplicate_fanout(registry.session, req.instruction)
        if duplicate is not None:
            age_s = int(max(0.0, time.monotonic() - duplicate.at))
            names = ", ".join(duplicate.terminals)
            raise _r.HTTPException(
                status_code=409,
                detail=(
                    f"This instruction already went to {names} {age_s}s ago and "
                    "those panes are still open. Report that fleet instead of "
                    "spawning a second one; pass force=true only when the user "
                    "explicitly asked to run the same task again."
                ),
            )

    # Bound once, up here: the announcements at the end of this route apply to
    # every fan-out, and the fleet path that briefs EXISTING panes never enters
    # the spawn branch below.
    bus = getattr(request.app.state, "bus", None)

    created: list = []
    if req.spawn:
        for group in req.spawn:
            try:
                opened, capped = await registry.add_terminals(
                    group.count, agent=group.agent, account=group.account
                )
            except _r.SessionError as exc:
                raise _r.HTTPException(status_code=409, detail=str(exc)) from exc
            created.extend(opened)
            if capped:
                break
        session = registry.session
        if session is not None and bus is not None and created:
            try:
                await bus.publish(
                    _r.terminals_added_event(session, created, source_layer="agentic_ide_routes")
                )
                # Bringing the workspace forward is not cosmetic here: a pane's
                # agent process starts when the VIEW mounts it, so a workspace
                # sitting behind another section never starts the panes this
                # call just opened — and briefing them would then be impossible
                # by construction.
                from dodaios.core.events import NavigateSidebar

                await bus.publish(
                    NavigateSidebar(section="agentic-ide", source_layer="agentic_ide_routes")
                )
            except Exception as exc:  # noqa: BLE001 - notification is not the work
                _r.log.debug("AgenticIdeTerminalsAdded publish failed: %s", exc)

        if created and session is not None and bus is not None:
            # Wait for the panes to come up before typing into them. Without
            # this, "open one and brief it" opened the pane and briefed NOBODY:
            # a registry entry exists microseconds after the call, its agent
            # does not, and every delivery came back "not_running" (the known
            # limit this replaces). Bounded well under the command tool's HTTP
            # budget, and panes that never make it stay in `undelivered`.
            ready = await _r.wait_for_prompt_ready(
                session,
                [t.name for t in created],
                timeout_s=_r.SPAWN_READY_TIMEOUT_S,
            )
            late = [t.name for t in created if t.name not in ready]
            if late:
                _r.log.info(
                    "Agentic IDE fan-out: panes not ready within %.0fs: %s",
                    _r.SPAWN_READY_TIMEOUT_S,
                    ", ".join(late),
                )

    names = list(req.terminals or []) + [t.name for t in created]
    if not names:
        raise _r.HTTPException(
            status_code=400,
            detail=("Name the terminals to brief, or ask for panes to be opened with 'spawn'."),
        )

    session = registry.session
    plan = None
    assignments: dict[str, str] | None = None
    if req.split and len(names) > 1:
        plan = await work_split.split(req.instruction, session=session, count=len(names))
        assignments = {name: item.task for name, item in zip(names, plan.assignments, strict=False)}

    if req.dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "terminals": names,
            "opened": [t.to_dict() for t in created],
            "split": _r._split_payload(plan),
            "delivered": [],
            "undelivered": [],
            "state": registry.state(),
        }

    result = await fanout_mod.deliver(
        session=session,
        terminals=names,
        utterance=req.instruction,
        instruction=req.instruction,
        assignments=assignments,
    )
    # One announcement per pane that was actually briefed — the fleet path is
    # where a spoken "prompt terminal two and three" lands, and it is exactly
    # the path where the user has no other way of knowing it happened: they are
    # talking, not looking at a prompt bar. See the same publish in
    # ``terminal_prompt`` for why the pane's own echo is not enough.
    if bus is not None and session is not None:
        for delivery in result.delivered:
            term = session.find(delivery.terminal)
            if term is None:
                continue
            try:
                await bus.publish(
                    _r.prompt_sent_event(session, term, source_layer="agentic_ide_routes")
                )
            except Exception as exc:  # noqa: BLE001 - notification is not the work
                _r.log.debug("AgenticIdePromptSent publish failed: %s", exc)
    return {
        "ok": result.all_delivered,
        "dry_run": False,
        "terminals": names,
        "opened": [t.to_dict() for t in created],
        "split": _r._split_payload(plan),
        "delivered": [_r._delivery_payload(d) for d in result.delivered],
        "undelivered": [_r._delivery_payload(d) for d in result.undelivered],
        "state": registry.state(),
    }


def _split_payload(plan: object | None) -> dict | None:
    """The division of labour, or None when the fleet shares one brief."""
    if plan is None:
        return None
    return {
        "split_by": plan.split_by,  # type: ignore[attr-defined]
        "note": plan.note,  # type: ignore[attr-defined]
        "assignments": [
            {
                "area": a.area,
                "task": a.task,
                "files": list(a.files),
                "done_when": a.done_when,
            }
            for a in plan.assignments  # type: ignore[attr-defined]
        ],
    }


def _delivery_payload(delivery: object) -> dict:
    """One agent's verdict, with the machine-readable failure kind kept."""
    return {
        "terminal": delivery.terminal,  # type: ignore[attr-defined]
        "delivered": delivery.delivered,  # type: ignore[attr-defined]
        "submitted": delivery.submitted,  # type: ignore[attr-defined]
        **(
            {"job_id": delivery.job_id}  # type: ignore[attr-defined]
            if getattr(delivery, "job_id", "")
            else {}
        ),
        "files": list(delivery.files),  # type: ignore[attr-defined]
        "composed_by": delivery.composed_by,  # type: ignore[attr-defined]
        "reason_code": delivery.reason_code,  # type: ignore[attr-defined]
        "reason": delivery.reason,  # type: ignore[attr-defined]
    }


def _unknown_terminal_detail(registry: object, wanted: str) -> str:
    """The "no such pane" 404 for a prompt, with the move that RECOVERS it.

    Listing the running panes is not enough on its own. A caller that wanted to
    brief a pane called "Lee" reads a bare "not found" as "then open one" — and
    call-signs are POSITIONS handed out by the workspace, so the pane it opens
    is called something else entirely and the very same prompt 404s again. A
    live voice session on 2026-07-27 went round that loop four times and left
    four blank panes behind, without ever briefing anyone.

    So the error names the one move that works: brief a pane that exists, or
    open AND brief a new one in a single fan-out call, which returns the
    call-sign it was actually given.
    """
    running = ", ".join(
        t.name
        for s in registry.sessions
        for t in s.terminals  # type: ignore[attr-defined]
    )
    return (
        f"No terminal called {wanted!r}. Running: {running or 'none'}. "
        "Call-signs are the panes' positions (T1, T2, …), assigned by the "
        "workspace and cannot be requested, so opening another pane will NOT "
        "produce this name and retrying this "
        "prompt after a spawn fails the same way. Either prompt one of the "
        "panes listed above, or open and brief a new one in ONE call: "
        'POST /api/agentic-ide/fanout with spawn=[{"count": 1}] and the '
        "instruction."
    )

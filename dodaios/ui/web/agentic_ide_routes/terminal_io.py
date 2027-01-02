"""Prompts typed into a pane and its live terminal stream."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Request, WebSocket, WebSocketDisconnect

from dodaios.ui.web import agentic_ide_routes as _r
from dodaios.ui.web.agentic_ide_routes.models import PromptRequest

router = APIRouter()


@router.post(
    "/terminals/{name}/prompt",
    summary="Send a prompt to one terminal",
    openapi_extra={"x-jarvis-exclude": True},  # see /fanout
)
async def terminal_prompt(
    request: Request, name: str, req: PromptRequest, workspace: str | None = None
) -> dict:
    """Type ``prompt`` into the terminal called ``name`` and press Enter.

    With ``compose=true`` the text is first rewritten into a prompt worth
    running — speech artefacts removed, the task stated as an imperative, and
    the relevant files of this workspace attached as ``@path`` references. Both
    the spoken path and the UI's typed prompt bar send with it on (maintainer
    decision 2026-08-12): typed or said, Dodaios writes the brief either way.

    ``dry_run=true`` returns the composed prompt without sending it, so a caller
    can show it for approval first.

    ``attachments`` carries files the user dropped with the instruction, already
    analysed by the attach endpoint. Their descriptions and extracted text go
    into the composition, which is the difference between an agent being told
    "fix the layout in the screenshot" and being told what the screenshot
    actually shows.
    """
    registry = _r.get_registry()
    if not registry.sessions:
        raise _r.HTTPException(status_code=409, detail="No Agentic-IDE session is running.")

    # Resolve the pane FIRST, so an unknown call-sign fails identically whether
    # or not composition was asked for. It used to 404 with composition on and
    # 409 with it off, which gave a caller two different-looking dead ends for
    # one cause — and neither of them said what to do about it.
    found = registry.find_terminal(name, workspace)
    if found is None:
        raise _r.HTTPException(status_code=404, detail=_r._unknown_terminal_detail(registry, name))

    async def _compose_and_send() -> dict:
        text = req.prompt
        composed_by = "raw"
        files: list[str] = []
        attachments = [
            _r.drop_analysis.DropAnalysis.from_dict(a.model_dump()) for a in req.attachments
        ]
        if req.compose:
            from dodaios.agentic_ide.prompt_composer import ComposeNotice, print_notice
            from dodaios.agentic_ide.prompt_composer import compose as compose_prompt

            # The pane decides which workspace composes the prompt. Composition
            # reads the codebase to attach `@file` references, and taking those
            # from the front workspace while sending to a pane in another one would
            # point the agent at files that are not in its tree.
            session, term_for_compose = found

            # Composition is a no-thinking rewrite (target 1-5 s) and the
            # typed prompt bar used to show a silent spinner for all of it.
            # The composer's own beats ride the app socket so every client
            # can narrate the wait; the stdout line stays, because a
            # headless install watches THAT. A dry run keeps the default
            # sink — it is a preview, and progress lines about a prompt
            # nobody asked to send are noise.
            beat_bus = getattr(request.app.state, "bus", None)
            on_progress = None
            from dodaios.brain.assistant_name import resolve_assistant_name

            # The stdout line leads with the name the user gave the assistant.
            _speaker_name = resolve_assistant_name(getattr(request.app.state, "config", None))
            if beat_bus is not None and not req.dry_run:
                from dodaios.core.events import AgenticIdeComposeProgress

                def _publish_beat(notice: ComposeNotice) -> None:
                    print_notice(notice, speaker=_speaker_name)
                    task = asyncio.get_running_loop().create_task(
                        beat_bus.publish(
                            AgenticIdeComposeProgress(
                                session_id=session.id,
                                terminal=notice.terminal or term_for_compose.name,
                                stage=notice.stage,
                                message=notice.message,
                                kind=notice.kind,
                                source_layer="agentic_ide_routes",
                            )
                        )
                    )
                    # Fire-and-forget: a beat that cannot be delivered must
                    # cost the line, never the brief (and never a warning
                    # about an unobserved task at teardown).
                    task.add_done_callback(lambda done: done.cancelled() or done.exception())

                on_progress = _publish_beat

            result = await compose_prompt(
                req.prompt,
                session=session,
                terminal_name=term_for_compose.name,
                agent_display=_r.AGENT_DISPLAY.get(term_for_compose.agent, term_for_compose.agent),
                attachments=attachments,
                on_progress=on_progress,
            )
            text, composed_by, files = result.text, result.composed_by, result.files
            if not text:
                raise _r.HTTPException(
                    status_code=422, detail="The prompt was empty after composition."
                )
        elif attachments:
            # Attachments without composition still have to reach the agent. Silently
            # dropping them would be the worst reading of this request: the caller
            # said "here is what the user dropped" and the agent would receive a
            # sentence about a screenshot nobody described. The deterministic
            # renderer is the same one the no-provider path uses.
            from dodaios.agentic_ide import prompt_blueprint

            text = prompt_blueprint.render_fallback(text, [], attachments)
            composed_by = "fallback"

        if req.compose or attachments:
            text = _r.sanitize_prompt(text, keep_newlines=True, strict=True)

        if req.dry_run:
            return {
                "ok": True,
                "terminal": name,
                "sent": "",
                "composed": text,
                "composed_by": composed_by,
                "files": files,
                "attachments": [a.to_dict() for a in attachments],
                "dry_run": True,
            }

        # Typed at the window (prompt bar, pane chat, launcher), not a brief the
        # brain or an agent sent through this route: the person's own words,
        # which the self-building loop may count (docs/self-build.md).
        by_person = _r.person_at_window(request)
        try:
            # The receipt beside the brief: the sentence as typed and the files
            # that went with it, for the pane's chat stage (prompt_receipts).
            term = await registry.send_prompt(
                "pane:" + found[1].history_id,
                text,
                workspace_id=found[0].id,
                typed=req.prompt,
                attachments=attachments,
                origin="person" if by_person else "",
            )
        except _r.SessionError as exc:
            raise _r.HTTPException(status_code=409, detail=str(exc)) from exc
        if by_person:
            from dodaios.self_build.app import pane_prompt_recorded

            pane_prompt_recorded(term.history_id)

        # Say out loud that a prompt went in.
        #
        # Until now the ONLY sign was the agent echoing it back down that pane's own
        # terminal socket — one path, with no second opinion anywhere in the app. So
        # whenever that path was interrupted (a viewer that had lost its pane, a
        # window that was not looking, a socket in the middle of a slow reconnect)
        # the user was told the prompt had been sent and watched a screen where
        # nothing whatsoever happened, which reads as "it did nothing" (reported
        # 2026-07-28). This event is independent of the pane: it arrives on the app
        # socket every client already holds.
        bus = getattr(request.app.state, "bus", None)
        if bus is not None:
            try:
                await bus.publish(
                    _r.prompt_sent_event(found[0], term, source_layer="agentic_ide_routes")
                )
            except Exception as exc:  # noqa: BLE001 - notification is not the work
                _r.log.debug("AgenticIdePromptSent publish failed: %s", exc)

        # `submitted` is the honest part of this answer, and it has THREE states:
        # True the agent accepted the prompt and started, False the text is provably
        # still in its input box, null the pane never visibly took it and no claim
        # can be made either way. Collapsing null into False used to report "the
        # text is sitting in its input box" about a pane where it demonstrably was
        # not — a confident answer nobody had. A caller that reports "sent to Mika"
        # on anything but True is lying to the user.
        return {
            "ok": True,
            "terminal": term.name,
            "agent": _r.AGENT_DISPLAY.get(term.agent, term.agent),
            "sent": term.last_prompt,
            "composed_by": composed_by,
            "files": files,
            "prompts_sent": term.prompts_sent,
            "submitted": term.submitted,
            **({"job_id": term.last_job_id} if term.last_job_id else {}),
            "detail": (
                ""
                if term.submitted is True
                else (
                    f"{term.name} did not accept the prompt — the text is sitting in "
                    "its input box. Tell the user, and let them press Enter there."
                )
                if term.submitted is False
                else (
                    f"{term.name} never showed the prompt arriving, so it may have "
                    "started or may have missed it entirely. Tell the user to check "
                    "that pane."
                )
            ),
        }

    # The delivery must survive its caller. This is the route a spoken "prompt
    # T1 …" executes through, and composition holds it for up to
    # COMPOSE_TIMEOUT_S — a voice hangup (or a dropped client) used to cancel
    # the handler mid-compose, so nothing was ever typed while the user
    # believed the pane was working (live 2026-08-06 18:52). A dry run has no
    # side effect worth protecting, and skipping the extra task keeps it cheap.
    work: asyncio.Future[dict] | None = None
    try:
        if req.dry_run:
            return await _compose_and_send()
        work = asyncio.ensure_future(_compose_and_send())
        return await asyncio.shield(work)
    except _r.SessionError as exc:
        raise _r.HTTPException(status_code=422, detail=str(exc)) from exc
    except asyncio.CancelledError:
        if work is not None and not work.cancelled():
            from dodaios.agentic_ide.fanout import note_detached_delivery

            note_detached_delivery(work, describe=f"the prompt for {name}")
        raise


# --------------------------------------------------------------------------- #
# PTY WebSocket                                                               #
# --------------------------------------------------------------------------- #
@router.websocket("/pty/{name}")
async def agentic_pty(ws: WebSocket, name: str) -> None:
    """Bidirectional bridge between one xterm pane and its agent's PTY.

    Wire protocol (JSON both ways) — client: ``{t:"i",d}`` input,
    ``{t:"r",cols,rows}`` resize, ``{t:"claim",cols,rows}`` foreground
    ownership; server: ``{t:"o",d}`` output, ``{t:"ready"}``,
    ``{t:"exit",code}``, ``{t:"error",message}``, ``{t:"size",cols,rows}``
    the geometry a REFUSED or clamped resize actually left the agent in (see
    ``report_geometry`` — a resize is a request, not an instruction).

    The optional ``workspace`` query parameter names the workspace this pane
    belongs to. It matters because several can be open and the front one changes
    while sockets are alive: without it a keystroke arriving mid-switch would be
    resolved against whichever workspace happens to be showing, and could land
    in a pane in a different folder. Omitted, the front workspace answers (the
    single-workspace case, and what older clients send).

    The optional ``appearance`` parameter (``light`` / ``dark``) is the ground
    this pane is drawn on. It is what the agent's CLI is told when it asks the
    terminal for its colours — a question answered in the backend rather than
    by xterm, so the reply cannot arrive after the CLI stopped waiting for it
    (see ``dodaios.agentic_ide.terminal_input``).
    """
    await ws.accept()
    if not _r.credentials_valid(ws.scope):
        # Logged because from the pane's side a refused handshake and a terminal
        # that will not start look identical — both are a red pane — and until
        # this line the whole failure path wrote nothing anywhere, so a grid of
        # dead panes could not be explained after the fact. Expected once per
        # socket on WebKit engines, which withhold the session cookie from a WS
        # handshake (BUG-065); the client answers by proving the session over
        # plain HTTP and retrying with a one-time ticket.
        _r.log.warning("Agentic IDE: refused an unauthorized terminal socket for %r", name)
        await ws.close(code=4401, reason="unauthorized")
        return

    qp = ws.query_params
    cols = _r._safe_int(qp.get("cols"), 80)
    rows = _r._safe_int(qp.get("rows"), 24)
    workspace_id = (qp.get("workspace") or "").strip() or None
    appearance = (qp.get("appearance") or "").strip().lower() or None
    claim_owner = (qp.get("claim") or "1").strip().lower() not in {
        "0",
        "false",
        "no",
    }

    registry = _r.get_registry()
    send_lock = asyncio.Lock()

    async def on_output(text: str) -> None:
        async with send_lock:
            try:
                await ws.send_json({"t": "o", "d": text})
            except Exception:  # noqa: BLE001, S110 - viewer gone; transcript keeps filling
                pass

    async def on_replay(text: str, repaint: bool = False) -> None:
        """The screen this pane is re-joining, as the bytes that drew it.

        Its own frame type rather than a large ``o``, because the viewer has to
        do something different with it: clear the terminal first. The same bytes
        appended to a screen that already holds a copy of that interface do not
        stack tidily — a TUI skips unchanged cells with cursor moves instead of
        overwriting them, so the two copies interleave character by character.
        See ``SessionRegistry._attach_locked``.

        A viewer that does not know this frame simply ignores it and comes back
        blank rather than scrambled, which is the better of the two failures and
        only reachable by a client older than this server.

        ``repaint`` says a whole-screen repaint has been requested and will
        follow on the ordinary output channel; the viewer keeps the pane hidden
        until it lands (older viewers ignore the extra field).
        """
        frame: dict[str, object] = {"t": "replay", "d": text}
        if repaint:
            frame["repaint"] = True
        async with send_lock:
            try:
                await ws.send_json(frame)
            except Exception:  # noqa: BLE001, S110 - viewer gone; transcript keeps filling
                pass

    async def on_exit(code: int) -> None:
        async with send_lock:
            try:
                await ws.send_json({"t": "exit", "code": code})
            except Exception:  # noqa: BLE001, S110 - viewer gone
                pass

    async def report_geometry(requested: tuple[int, int]) -> None:
        """Tell the viewer the size its agent really got — but only if it lost.

        A resize is a REQUEST, and ``SessionRegistry.resize`` is allowed to turn
        it down: a tile under the viewer floor keeps the working geometry, a
        viewer that no longer holds the pane is ignored outright, and a pane
        stuck below the floor is lifted to it. The pane meanwhile reflowed its
        own xterm the moment it measured its tile, so a refusal used to leave the
        two grids permanently disagreeing — and a TUI addresses rows relatively,
        so its next repaint finishes into rows holding something else. That is
        the doubled, character-by-character text a narrow pane was showing
        (reported 2026-08-11); it looks like a rendering fault and is really two
        different screens in one grid.

        Sent ONLY when the granted size differs from the requested one. The
        normal path — the overwhelming majority of resizes — stays silent, so
        this adds no chatter to a dragged seam, and a viewer that never hears
        back can go on believing it was granted what it asked for, because it
        was. A client that does not know this frame ignores it and is no worse
        off than before.
        """
        granted = registry.pty_geometry(term.key, pane_workspace)
        if granted is None or granted == requested:
            return
        await send_size(*granted)

    async def send_size(cols: int, rows: int) -> None:
        async with send_lock:
            try:
                await ws.send_json({"t": "size", "cols": cols, "rows": rows})
            except Exception:  # noqa: BLE001, S110 - viewer gone
                pass

    # The size reports this socket still owes — kept so the loop cannot drop a
    # pending one, and forgotten as each goes out.
    geometry_reports: set[asyncio.Task[None]] = set()

    def on_geometry(cols: int, rows: int) -> None:
        """The PTY moved under this viewer — say so, out of the caller's way.

        The other half of ``report_geometry``. That one answers this socket's
        OWN request; this is called by the registry when ANOTHER viewer moved
        the pane's size, or when this viewer was promoted back to a size it
        had asked for earlier (``Registry._announce_geometry``). Synchronous
        because ``Registry.resize`` is, and scheduled rather than awaited so a
        slow or dead socket cannot hold up the resize that already happened.
        """
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            # Outside the event loop nothing can be sent — and nothing calls
            # this from there but a test driving the registry by hand.
            return
        task = loop.create_task(send_size(cols, rows))
        geometry_reports.add(task)
        task.add_done_callback(geometry_reports.discard)

    async def on_prompt(notice: dict) -> None:
        """This pane was just handed a prompt — tell the viewer outright.

        The alternative is what every earlier version relied on: let the user
        recognise the delivery in the agent's own output. That reliably fails
        in the states nobody can see from here — a parked pane, an emulator
        that has not painted, a socket that reconnected a moment ago, or a CLI
        that redraws its input box without the text ever scrolling into view.
        The user is then told the brief was sent and looks at a pane where
        nothing happened, which is indistinguishable from Jarvis making it up.

        Lossy on purpose: a viewer that is not connected in this instant misses
        it and picks the same receipt up from ``last_prompt_at`` on its next
        state read. This channel buys immediacy, not delivery.
        """
        async with send_lock:
            try:
                await ws.send_json({"t": "prompt", **notice})
            except Exception:  # noqa: BLE001, S110 - viewer gone; the state still carries it
                pass

    # Pin the workspace ONCE, before anything is attached. A client that sent no
    # id means "the one showing right now", and that has to be resolved here
    # rather than on every later message: the front workspace can change while
    # this socket is open, and a keystroke must keep going to the pane it was
    # typed into.
    pinned = registry.get(workspace_id)
    if workspace_id and pinned is None and registry.get(None) is not None:
        # **A pane whose workspace is gone must not land in a different one.**
        #
        # Call-signs are positional: every workspace numbers its panes from T1.
        # So a socket still holding a closed workspace's id used to resolve
        # against whatever is at the FRONT now and attach to a stranger's T2 —
        # in another folder, run by another agent. And because attaching makes
        # you the owner, it took that pane's output away from the window the
        # user was actually looking at, which then sat frozen until it was
        # reloaded (measured 2026-07-28: a leftover tab from before an app
        # restart quietly took over four live panes, and a prompt typed into
        # them appeared nowhere).
        #
        # Answering "that workspace is gone" instead lets the client do the one
        # correct thing: re-read the state and come back with the grid that
        # exists. Distinguished from the 4503 above on purpose — nothing is
        # coming back here, so waiting would be waiting for nothing.
        _r.log.info(
            "Agentic IDE: %r asked for workspace %s, which is closed — telling it to re-read",
            name,
            workspace_id,
        )
        await ws.send_json(
            {
                "t": "error",
                "message": "That workspace was closed — reloading the terminals.",
            }
        )
        await ws.close(code=4409, reason="stale workspace")
        return
    pane_workspace = pinned.id if pinned is not None else None

    try:
        term = await registry.attach(
            name,
            cols,
            rows,
            on_output,
            on_exit,
            workspace_id=pane_workspace,
            appearance=appearance,
            on_replay=on_replay,
            claim_owner=claim_owner,
            on_geometry=on_geometry,
        )
    except _r.SessionNotReady as exc:
        # "Not yet", not "not here": this pane connected while its workspace was
        # still being restored — the ordinary state of affairs for a second or
        # two after the app restarts, when every pane in a full grid reconnects
        # at once. Told "no such pane" (4404) they all gave up permanently and
        # the whole workspace came back frozen, so this says "try again" with a
        # code of its own and the pane keeps waiting.
        _r.log.info(
            "Agentic IDE: %r connected before its workspace was open — asked it to wait",
            name,
        )
        await ws.send_json({"t": "error", "message": str(exc)})
        await ws.close(code=4503, reason="not ready")
        return
    except _r.SessionError as exc:
        # The reason used to travel to the browser and nowhere else, where it
        # ended up as a tooltip on a red badge. A spawn that fails for every
        # pane at once is exactly when nobody is hovering — so it is recorded
        # here as well, with the pane and the workspace it was resolved against.
        _r.log.warning(
            "Agentic IDE: %r could not attach (workspace=%s): %s",
            name,
            pane_workspace or "front",
            exc,
        )
        await ws.send_json({"t": "error", "message": str(exc)})
        # 4500, not 4404. The pane EXISTS — its agent refused to start. 4404 is
        # the client's code for "this pane is not in the open workspace", and it
        # acts on that: it replaces whatever reason was just sent with its own
        # "no longer part of the open workspace" line and asks the view to
        # re-read the grid. So the honest diagnosis one frame earlier ("… is not
        # configured yet — add its API key …") was painted over by a sentence
        # that was not true, and the user was told to go looking for a missing
        # pane instead of a missing key. A refusal has its own code now, and the
        # client keeps the reason that came with it.
        await ws.close(code=4500, reason="attach failed")
        return

    await ws.send_json(
        {
            "t": "ready",
            "name": term.name,
            "agent": term.agent,
            # Did this pane pick up its previous conversation, or start empty?
            # The pane looks identical either way, so it has to be told.
            "resumed": term.resumed,
            # Or did nothing restart at all? A pane that re-joined an agent that
            # never stopped is a third state, and the most common one once
            # workspaces are switched between — saying "started a new
            # conversation" there would be plainly false.
            "reattached": term.reattached,
            # What this pane was last told to do, and when — handed over with
            # the handshake so a viewer that arrives AFTER the prompt (a
            # reload, a reconnect, a second window opened later) still shows
            # the receipt. Without it the proof would exist only for whoever
            # happened to be connected in that one instant, which is precisely
            # the user who did not need proving to.
            "last_prompt_at": term.last_prompt_at,
            "last_prompt_chars": len(term.last_prompt),
            "last_prompt_preview": term.last_prompt[:200],
            "submitted": term.submitted,
        }
    )

    # The handshake carries a size too, and ``attach`` is allowed to turn that
    # one down for the same reasons a later resize can be. Reported through the
    # same channel rather than as extra fields on ``ready``: a pane re-joining a
    # running agent is the MOST likely place to inherit a geometry it did not
    # ask for, and one reconciliation path is the only way the handshake and
    # every later resize cannot drift apart.
    await report_geometry((cols, rows))

    # Register only once the handshake is out. A notice arriving before the
    # pane knows its own name would be dropped by the client as belonging to
    # nothing, and the state read that follows would then be its first hint.
    term.prompt_viewers.append(on_prompt)

    try:
        while True:
            try:
                msg = await ws.receive_json()
            except WebSocketDisconnect:
                break
            except RuntimeError:
                # AP-20: an unclean teardown raises RuntimeError, not
                # WebSocketDisconnect — any read error is terminal.
                break
            except Exception:  # noqa: BLE001, S112 - malformed frame; keep the PTY alive
                continue
            kind = msg.get("t")
            if kind == "i":
                data = str(msg.get("d", ""))
                # A browser that answers the terminal's protocol queries itself
                # is answering a question this process already answered, at PTY
                # speed and correctly — so its copy is a duplicate whenever it
                # arrives, and lands in whatever the agent has open by then.
                # Current clients suppress those replies at the source; this
                # holds the line for a stale cached bundle and for the replayed
                # screen, which re-triggers a query from minutes ago. Nobody
                # types these sequences, so no keystroke is at risk.
                if _r.is_terminal_report_only(data):
                    _r.log.debug(
                        "Agentic IDE: dropped a terminal protocol reply echoed by the pane for %s",
                        term.name,
                    )
                else:
                    pasting = term.bracketed_paste_active
                    written = registry.write(term.key, data, pane_workspace)
                    # The pane's own viewer: the person at the keyboard.
                    _r.presence.note(_r.presence.PANE)
                    if written and _r.classify_terminal_input(data, pasting)[0]:
                        # The person pressed Enter here: the prompt the pane's
                        # CLI reports next is theirs (self-building loop).
                        from dodaios.self_build.app import pane_keyboard_submit

                        pane_keyboard_submit(term.history_id)
            elif kind == "r":
                # ``on_output`` identifies THIS socket. A pane open in two
                # places has two viewers and one pseudo-terminal, so a size
                # from the viewer that no longer holds the pane would set the
                # agent's screen to a window nobody is reading — and the viewer
                # that IS being read has no way to notice or correct it.
                want = (
                    _r._safe_int(msg.get("cols"), cols),
                    _r._safe_int(msg.get("rows"), rows),
                )
                registry.resize(term.key, *want, pane_workspace, viewer=on_output)
                await report_geometry(want)
            elif kind == "claim":
                want = (
                    _r._safe_int(msg.get("cols"), cols),
                    _r._safe_int(msg.get("rows"), rows),
                )
                registry.claim_viewer(term.key, *want, pane_workspace, viewer=on_output)
                await report_geometry(want)
    finally:
        # The viewer went away — switched tab, reloaded, closed the browser.
        # None of those mean "stop working", so the agent keeps running and
        # only the viewer is released; the next viewer re-joins it. What stops
        # an agent is closing its workspace (DELETE /workspaces/{id}).
        #
        # ``on_output`` identifies WHICH viewer is leaving, and that is what
        # keeps a reload from blinding itself: the replacement socket for this
        # pane may already have taken the slot while this one was still closing,
        # and releasing it then would leave a live agent painting into nothing
        # (BUG-113).
        registry.detach(term.key, pane_workspace, viewer=on_output)
        # Unregistered by identity for the same reason: a pane open in two
        # windows has two notice channels, and removing "the last one" would
        # silence the window that is still watching. Guarded because the pane
        # may already have been torn down (closing a workspace clears these).
        try:
            term.prompt_viewers.remove(on_prompt)
        except ValueError:
            pass

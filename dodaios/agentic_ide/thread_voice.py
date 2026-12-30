"""A chat thread's conversation, carried on in the coding CLI's own voice mode.

A thread drives its CLI headless, one process per message, and no CLI offers
its voice mode there. So the thread's conversation is opened in a pane: the
CLI's real terminal UI, resumed on the thread's own session id, with voice
turned on (:mod:`.pane_voice`).

Two processes must never write one conversation. While that pane runs, the
thread is taken (:func:`holds`): a message sent there waits in the thread's
queue. The person stays in the thread: the call's state and the turns spoken in
it, read from the CLI's own transcript, show there while they happen
(:func:`_follow`), and the pane's end brings whatever is left
(:func:`pane_ended`).
"""

from __future__ import annotations

import asyncio
import time
from collections import Counter
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any, Final, Literal

from loguru import logger

from dodaios.agent_chat.events import is_transient
from dodaios.core.app_call import BY_AGENT
from dodaios.workspace import cli_voice

if TYPE_CHECKING:
    from .pane_state import Terminal

Event = dict[str, Any]

#: A CLI writes its last record while it shuts down; read the transcript after.
SETTLE_S: Final[float] = 1.0
#: How many of a thread's newest events are compared with the transcript.
_RECENT_EVENTS: Final[int] = 4000
#: How often a running call's screen is looked at, and its transcript at most.
TICK_S: Final[float] = 0.1
READ_EVERY_S: Final[float] = 1.0
#: A window that reconnects missed what the call did meanwhile, so it is said again.
SAY_AGAIN_S: Final[float] = 2.0

#: Threads whose voice pane is being opened, before it has a process.
_opening: set[str] = set()
#: Threads whose call is being shown, and in which pane it runs (:func:`_follow`).
_following: dict[str, Terminal] = {}
#: The threads whose agent answers aloud in its call, instead of taking dictation.
_aloud: set[str] = set()
_tasks: set[asyncio.Task[Any]] = set()
_import_locks: dict[str, asyncio.Lock] = {}


class VoiceUnavailable(ValueError):
    """Why this thread cannot use its CLI's voice mode now.

    ``code`` is what a client translates; the message is the English fallback.
    """

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def pane_of(session_id: str) -> tuple[Any, Terminal] | None:
    """The pane opened for this thread's conversation, and its workspace."""
    from .session import get_registry

    for session in get_registry().sessions:
        for term in session.terminals:
            if term.thread_id == session_id:
                return session, term
    return None


def holds(session_id: str) -> bool:
    """True while a voice pane's process owns the thread's conversation."""
    found = pane_of(session_id)
    return session_id in _opening or (found is not None and bool(found[1].pty_id))


async def open_pane(svc: Any, session_id: str) -> dict[str, Any]:
    """Open the thread's conversation in its CLI's terminal and start voice there.

    Answers as soon as the pane exists, with where to show it. The CLI starts
    and takes the voice command in the background; a failure there is a notice
    in the thread.
    """
    from . import pane_voice
    from .session import SessionError, get_registry

    registry = get_registry()
    held = pane_of(session_id)
    if held is not None:
        _spawn(_follow(svc, held[1]), f"thread-voice-follow-{session_id[:8]}")
    if held is not None and session_id in _opening:
        return _place(*held)
    if held is not None and held[1].pty_id:
        try:
            await pane_voice.start(registry, _identity(held[1]), workspace_id=held[0].id)
        except SessionError as exc:
            raise VoiceUnavailable("failed", str(exc)) from exc
        return _place(*held)
    if session_id in _opening:
        raise VoiceUnavailable("busy", "Voice is already starting in this thread.")
    if held is not None:
        # Its CLI has ended; the thread may have gone on since.
        await close_pane(session_id)
    _opening.add(session_id)
    opened = False
    try:
        session = await asyncio.to_thread(svc.store.get_session, session_id)
        if session is None:
            raise VoiceUnavailable("gone", "This thread no longer exists.")
        request = await asyncio.to_thread(_pane_request, session)
        if svc.is_running(session_id):
            raise VoiceUnavailable("busy", "The agent is working. Start voice when it is done.")
        front = registry.active_id
        # A workspace of its own: the person's grid keeps its layout, and the
        # tab goes away with its only pane.
        workspace = await registry.start(
            session.cwd, [request], name=session.title or None, by_agent=BY_AGENT.get()
        )
        if front is not None:
            await registry.activate(front)
        term = workspace.terminals[0]
        registry.start_pending(_identity(term), workspace.id)
        opened = True
    except SessionError as exc:
        raise VoiceUnavailable("failed", str(exc)) from exc
    finally:
        if not opened:
            _opening.discard(session_id)
    _spawn(_start_voice(svc, registry, workspace, term), f"thread-voice-{session_id[:8]}")
    _spawn(_follow(svc, term), f"thread-voice-follow-{session_id[:8]}")
    return _place(workspace, term)


async def close_pane(session_id: str) -> bool:
    """End the thread's voice pane; its turns then come back to the thread."""
    from .session import SessionError, get_registry

    found = pane_of(session_id)
    if found is None:
        return False
    workspace, term = found
    try:
        await get_registry().close_terminals([term.name], workspace_id=workspace.id)
    except SessionError as exc:
        logger.info("Agentic IDE: the voice pane was closed meanwhile: {}", exc)
        return False
    _opening.discard(session_id)
    return True


async def press(session_id: str, button: Literal["mute", "send", "stop"]) -> None:
    """One of the call's other buttons: mute the microphone, send what was dictated,
    or stop what the agent is doing. The call goes on."""
    from . import pane_voice
    from .session import SessionError, get_registry

    found = pane_of(session_id)
    if found is None:
        raise VoiceUnavailable("gone", "This call has ended.")
    if button == "stop":
        # Escape, like the pane's own Stop.
        if not get_registry().write(found[1].name, "\x1b", found[0].id):
            raise VoiceUnavailable("gone", "This call has ended.")
        return
    act = pane_voice.mute if button == "mute" else pane_voice.send
    try:
        await act(get_registry(), _identity(found[1]), workspace_id=found[0].id)
    except SessionError as exc:
        raise VoiceUnavailable("failed", str(exc)) from exc


async def say(session_id: str, text: str) -> None:
    """Type a message into the running call, as the person would in its terminal."""
    from .session import SessionError, get_registry

    found = pane_of(session_id)
    if found is None:
        raise VoiceUnavailable("gone", "This call has ended.")
    call = call_of(found[1])
    if call is not None and call["can_send"]:
        raise VoiceUnavailable("dictating", "Send what you said first; the agent takes it down.")
    try:
        await get_registry().send_prompt(
            _identity(found[1]),
            text,
            workspace_id=found[0].id,
            require_idle=True,
            when_busy="steer",
        )
    except SessionError as exc:
        raise VoiceUnavailable("failed", str(exc)) from exc


def call_of(term: Terminal) -> dict[str, Any] | None:
    """The state of the call in ``term`` for a client that just opened its thread."""
    from . import voice_call

    return voice_call.read(term, starting=term.thread_id in _opening) if term.thread_id else None


def _pane_request(session: Any) -> dict[str, Any]:
    """The pane that carries on ``session``'s conversation, or why there is none."""
    from dodaios.agent_chat.catalog import ACCESS_ACCOUNTS, provider_row
    from dodaios.agent_chat.thread_sessions import split_fork

    from .agent_sessions import has_conversation, resume_handle
    from .session import account_home, resolve_account, seat_homes

    row = provider_row(session.provider)
    agent = row.agent if row is not None and session.surface == "agent" else ""
    if not agent or cli_voice.for_agent(agent) is None:
        raise VoiceUnavailable("unsupported", "This coding agent has no voice mode of its own.")
    if session.computer_id or session.pending_move:
        raise VoiceUnavailable(
            "remote", "This thread runs on another computer, where your microphone is not."
        )
    if session.account_id in ACCESS_ACCOUNTS:
        raise VoiceUnavailable(
            "signed_out", "The agent's voice mode needs its subscription, not an API key."
        )
    account = resolve_account(agent, session.account_id or None)
    conversation, _ = split_fork(session.vendor_session or None)
    handle = resume_handle(agent, conversation or "", session.created_ms / 1000)
    if handle is not None:
        homes = [account_home(agent, account), *seat_homes(agent)]
        if not any(has_conversation(agent, handle, home) for home in homes):
            raise VoiceUnavailable(
                "not_found",
                "The agent's conversation was not found on this computer. "
                "Its voice mode still works in a terminal.",
            )
    elif session.message_count:
        # Opening an empty conversation would look like the thread forgot everything.
        raise VoiceUnavailable(
            "no_conversation",
            "The agent has no conversation to continue yet. Send a message first.",
        )
    return {
        "agent": agent,
        "account": session.account_id,
        "model": session.model,
        "effort": session.effort,
        "permission_mode": _pane_access(agent, session.permission_mode),
        "resume": handle,
        "thread_id": session.session_id,
        "thread_since_ms": int(time.time() * 1000),
    }


def _pane_access(agent: str, mode: str) -> str:
    """The thread's access mode in the words of the CLI's terminal, never a wider one.

    A CLI without a plan mode in its terminal plans read-only there, as its
    thread does. A mode the terminal does not have at all is refused: voice
    must not start with other permissions than the thread shows.
    """
    from dodaios.agent_chat.permissions import PLAN_MODES
    from dodaios.workspace.launch_picks import picks_for

    picks = picks_for(agent)
    if picks is None or not mode:
        return ""
    same = [mode, *sorted(PLAN_MODES)] if mode in PLAN_MODES else [mode]
    for wanted in same:
        if picks.permission_argv(wanted) is not None:
            return wanted
    raise VoiceUnavailable(
        "failed", f"The agent's terminal has no access mode {mode!r}. Pick another one first."
    )


async def _start_voice(svc: Any, registry: Any, workspace: Any, term: Terminal) -> None:
    from . import pane_voice
    from .session import SessionError

    try:
        await _until_running(term)
        await pane_voice.start(registry, _identity(term), workspace_id=workspace.id)
    except (SessionError, OSError, RuntimeError) as exc:  # Said in the thread; the pane stays.
        if term.stopping:
            return  # The person closed it before it was up.
        logger.warning("Agentic IDE: voice did not start for a thread: {}", exc)
        await svc.post_notice(term.thread_id, {"kind": "voice_failed", "text": str(exc)})
    finally:
        _opening.discard(term.thread_id)


async def _until_running(term: Terminal) -> None:
    from .pane_voice import READY_TIMEOUT_S
    from .session import SessionError

    async with asyncio.timeout(READY_TIMEOUT_S):
        while not term.pty_id:
            if term.status in ("error", "exited"):
                raise SessionError(term.error or f"{term.display_name} ended while it started.")
            await asyncio.sleep(0.1)


def pane_ended(term: Terminal) -> None:
    """A pane's process ended or the pane was closed; called for every pane."""
    if not term.thread_id:
        return
    try:
        _spawn(_bring_back(term), f"thread-voice-import-{term.thread_id[:8]}")
    except RuntimeError:
        # No loop: the app is shutting down. The pane's snapshot keeps the
        # link, and its next end brings back whatever is still missing.
        logger.debug("Agentic IDE: voice turns of {} are read later", term.name)


async def _bring_back(term: Terminal) -> None:
    """Add what the thread does not have yet, now that the pane has ended."""
    await asyncio.sleep(SETTLE_S)
    await _add_turns(term, live=False)
    if pane_of(term.thread_id) is None:
        _aloud.discard(term.thread_id)


async def _follow(svc: Any, term: Terminal) -> None:
    """Show the call in its thread while it runs: its state, and each turn as it happens."""
    from dodaios.audio import mic_level

    from . import voice_call
    from .session import get_registry

    session_id, clock = term.thread_id, asyncio.get_running_loop().time
    if _following.get(session_id) is term:
        return
    _following[session_id] = term
    mic_level.watch(session_id)
    shown: dict[str, Any] | None = None
    mark: Any = None
    next_read = say_again = 0.0
    try:
        while (found := pane_of(session_id)) is not None and found[1] is term:
            call = voice_call.read(term, starting=session_id in _opening)
            if call is None:
                break
            if call != shown or clock() >= say_again:
                shown, say_again = call, clock() + SAY_AGAIN_S
                await svc.show_voice_call(session_id, call)
            if call["can_mute"]:
                _aloud.add(session_id)
            elif call["can_send"]:
                _aloud.discard(session_id)
            if clock() >= next_read:
                # A spoken message is no typed line, so nothing else looks for the
                # id of a conversation that began with it.
                get_registry()._lookup_after_conversation(found[0], term)
                working = voice_call.working(term)
                grown = (await asyncio.to_thread(_stamp, term), working)
                began = clock()
                if grown != mark:
                    mark = grown
                    await _add_turns(term, live=working)
                # A day's record takes a while to read: it gets a tenth of the time at most.
                next_read = clock() + max(READ_EVERY_S, 10 * (clock() - began))
            await asyncio.sleep(TICK_S)
    finally:
        # A call started right after this one was hung up has the thread now.
        if _following.get(session_id) is term:
            del _following[session_id]
            mic_level.unwatch(session_id)
            await svc.show_voice_call(session_id, None)


def _stamp(term: Terminal) -> tuple[int, int] | None:
    from . import agent_transcript
    from .session import account_home

    if term.resume is None:
        return None
    home = account_home(term.agent, term.account)
    return agent_transcript.stamp(term.agent, term.resume.id, home=home)


async def _add_turns(term: Terminal, *, live: bool) -> None:
    """Add what was said in the pane to its thread; ``live``: the agent is still at it."""
    from . import agent_transcript
    from .chat_threads import _default_chat
    from .session import account_home

    session_id = term.thread_id
    async with _import_locks.setdefault(session_id, asyncio.Lock()):
        handle = term.resume
        if handle is None:
            return
        try:
            svc = _default_chat()
            session = await asyncio.to_thread(svc.store.get_session, session_id)
            if session is None:
                return
            theirs = await asyncio.to_thread(
                agent_transcript.read_events,
                term.agent,
                handle.id,
                home=account_home(term.agent, term.account),
                live=live,
            )
            ours = await asyncio.to_thread(svc.store.list_events, session_id, tail=_RECENT_EVENTS)
            fresh = missing_turns(
                theirs or [], ours, term.thread_since_ms, aloud=session_id in _aloud
            )
            if fresh:
                await svc.record_outside_turns(session_id, fresh)
            # A new thread's first conversation, or one the person started in the pane.
            if fresh and handle.id != session.vendor_session:
                await asyncio.to_thread(svc.store.keep_vendor_session, session, handle.id)
        except Exception as exc:  # broad-except: a background task; the CLI still has the turns
            logger.warning("Agentic IDE: voice turns did not reach their thread: {}", exc)


def missing_turns(
    theirs: Sequence[Event], ours: Sequence[Event], since_ms: int, *, aloud: bool = False
) -> list[Event]:
    """What the transcript has from ``since_ms`` on and the thread does not.

    The CLI's record also holds the turns the thread itself ran on the same
    conversation; those lie inside the thread's own turns by time. A turn added
    earlier starts at the transcript's own time, so it is found again and gets
    what the CLI wrote since. ``aloud``: the agent speaks its answers, which the
    chat marks by the turn's id (``call-`` instead of ``voice-``).
    """
    own = [(turn[0]["ts_ms"], turn[-1]["ts_ms"]) for turn in _turns(ours) if not _spoken(turn[0])]
    had, ended, origins = _added(ours)
    fresh: list[Event] = []
    for turn in _turns([event for event in theirs if not is_transient(event)]):
        at = turn[0]["ts_ms"]
        if not had[at] and (at < since_ms or any(start <= at <= end for start, end in own)):
            continue
        body = [event for event in turn if event["kind"] != "turn_finished"]
        new = body[had[at] :]
        if new or at not in ended:
            # An idle terminal reads as a finished turn; one that then goes on ends again.
            turn_id = f"{origins.get(at, 'call' if aloud else 'voice')}-{at}"
            fresh += [_as_voice(event, at, turn_id) for event in [*new, *turn[len(body) :]]]
    return fresh


def _added(ours: Sequence[Event]) -> tuple[Counter[int], set[int], dict[int, str]]:
    """How much of each turn was added before, by its start, which have ended, and their kind."""
    had = Counter(event["ts_ms"] for event in ours if _spoken(event))
    ended = set()
    origins: dict[int, str] = {}
    for event in ours:
        origin, _, at = str(event["payload"].get("turn_id") or "").partition("-")
        if origin not in ("call", "voice"):
            continue
        origins[int(at)] = origin
        if event["kind"] == "turn_finished":
            ended.add(int(at))
        else:
            had[int(at)] += 1
    return had, ended, origins


def _spoken(event: Event) -> bool:
    """A person's message that was added from a terminal."""
    return bool(event["payload"].get("spoken"))


def _as_voice(event: Event, at: int, turn_id: str) -> Event:
    payload = event["payload"]
    if event["kind"] == "user_message":
        return {**event, "payload": {**payload, "spoken": True}}
    if event["kind"] == "turn_finished":
        # From the question on: a one-sentence answer is a single record.
        payload = {**payload, "duration_ms": max(0, event["ts_ms"] - at)}
    if "turn_id" in payload:
        return {**event, "payload": {**payload, "turn_id": turn_id}}
    return event


def _turns(events: Sequence[Event]) -> list[list[Event]]:
    """Events grouped by exchange: a person's message up to the end of its turn."""
    turns: list[list[Event]] = []
    open_turn = False
    for event in events:
        kind = event.get("kind")
        if kind == "user_message" and not (event.get("payload") or {}).get("steered"):
            turns.append([event])
            open_turn = True
        elif open_turn:
            turns[-1].append(event)
            open_turn = kind != "turn_finished"
    return turns


def _identity(term: Terminal) -> str:
    return "pane:" + term.history_id


def _place(workspace: Any, term: Terminal) -> dict[str, Any]:
    return {"workspace_id": workspace.id, "name": term.name, "history_id": term.history_id}


def _spawn(work: Any, name: str) -> None:
    try:
        task = asyncio.get_running_loop().create_task(work, name=name)
    except RuntimeError:
        work.close()
        raise
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)

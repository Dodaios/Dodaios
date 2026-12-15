"""A CLI after its turn: exit, pipes, and the process that still shuts down.

A CLI that gave its answer may go on working for a while (a SessionEnd hook,
a session-file flush, its suggested next message). The turn does not wait for
that: the process lingers behind it, is read on, and is reaped here.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
from collections.abc import Awaitable, Callable
from contextlib import suppress
from typing import Any, Final

from dodaios.agent_chat import runner_cli as _rc
from dodaios.agent_chat.events import prompt_suggestion_event
from dodaios.agent_chat.runner_api import TurnHandle
from dodaios.agent_chat.runner_cli.base import CliPlan

log = logging.getLogger(__name__)

#: A CLI that answered may go on shutting down (SessionEnd/Stop hooks, a
#: memory pass, flushing its session file) after its turn ended. Behind the
#: finished turn it is read on, and killed only once it printed nothing for
#: this long: it is not killed while it still works.
_REAP_GRACE_S: Final[float] = 120.0

#: The same silence limit once the session's next turn waits for it.
_REAP_HURRY_S: Final[float] = 15.0

#: How long a killed CLI gets to be gone before the turn moves on regardless.
_KILL_WAIT_S: Final[float] = 2.0

#: How often a process is asked whether it exited.
_EXIT_POLL_S: Final[float] = 0.05


async def _until_exit(proc: Any) -> None:
    """Until the process itself exited — not until its pipes closed.

    A pipe's EOF can wait on a grandchild that inherited it, for hours.
    """
    while proc.returncode is None:  # noqa: ASYNC110 — no awaitable for exit alone
        await asyncio.sleep(_EXIT_POLL_S)


async def _exited_within(proc: Any, limit_s: float) -> bool:
    try:
        await asyncio.wait_for(_until_exit(proc), limit_s)
    except TimeoutError:
        # Still running after the limit: the caller decides what happens next.
        return False
    return True


def _late_suggestion(
    handle: TurnHandle, plan: CliPlan
) -> Callable[[bytes], Awaitable[None]] | None:
    """Reader for the suggested next message a CLI prints after its answer.

    Claude Code writes its ``prompt_suggestion`` line about a second after the
    result line, when the turn has usually ended already (``_RESULT_EXIT_GRACE_S``).
    The turn is not held open for it: the line is read while the process is
    reaped and reaches the thread as an event outside the turn.
    """
    emit = getattr(handle.control_service, "_emit", None)
    if plan.shape != "claude" or not callable(emit):
        return None
    session_id, turn_id = handle.session.session_id, handle.turn_id

    async def _on_line(raw: bytes) -> None:
        text = raw.decode("utf-8", errors="replace").strip()
        if not text.startswith("{") or '"prompt_suggestion"' not in text:
            return
        try:
            obj = json.loads(text)
        except ValueError:
            return  # a cut or non-JSON line carries no suggestion
        if not isinstance(obj, dict) or obj.get("type") != "prompt_suggestion":
            return
        event = prompt_suggestion_event(obj.get("suggestion"), turn_id)
        if event is None:
            return
        try:
            await emit(session_id, event)
        except (OSError, sqlite3.Error, RuntimeError, ValueError) as exc:
            # The thread may be gone by now; the pipe is read on either way.
            log.debug("agent chat %s: late suggestion not delivered: %s", turn_id, exc)

    return _on_line


def _close_pipes(proc: Any) -> None:
    """Let go of an exited process's pipes a surviving grandchild still holds."""
    transport = getattr(proc, "_transport", None)
    if transport is None or proc.returncode is None:
        return
    with suppress(Exception):
        transport.close()


def _unread(proc: Any) -> int:
    """What already arrived on the process's pipes and no reader took yet."""
    total = 0
    for stream in (getattr(proc, "stdout", None), getattr(proc, "stderr", None)):
        buffer = getattr(stream, "_buffer", None)
        if buffer is not None:
            total += len(buffer)
            continue
        queue = getattr(stream, "_queue", None)  # turn_host_client._LineStream
        if queue is not None:
            total += queue.qsize()
    return total


#: CLIs that answered and are still shutting down, by chat session. The
#: session's next turn waits for them, so two processes never write one
#: vendor session at once.
_LINGERING: dict[str, set[asyncio.Task[None]]] = {}

#: Set once the session's next turn waits: a lingering CLI then gets the
#: shorter silence limit (``_REAP_HURRY_S``).
_HURRY: dict[str, asyncio.Event] = {}


def _linger(session_id: str, work: Callable[[asyncio.Event], Awaitable[None]]) -> None:
    hurry = _HURRY.setdefault(session_id, asyncio.Event())
    task = asyncio.ensure_future(work(hurry))
    tasks = _LINGERING.setdefault(session_id, set())
    tasks.add(task)

    def _done(t: asyncio.Task[None]) -> None:
        tasks.discard(t)
        if not tasks and _LINGERING.get(session_id) is tasks:
            _LINGERING.pop(session_id, None)
            _HURRY.pop(session_id, None)

    task.add_done_callback(_done)


async def _await_lingering(session_id: str, cancel: asyncio.Event | None = None) -> bool:
    """The previous turn's CLI, if it is still shutting down, ends first.

    False when Stop was pressed meanwhile: the new turn then never starts.
    """
    tasks = list(_LINGERING.get(session_id, ()))
    if not tasks:
        return not (cancel is not None and cancel.is_set())
    hurry = _HURRY.get(session_id)
    if hurry is not None:
        hurry.set()
    waiting = asyncio.ensure_future(
        asyncio.gather(*(asyncio.shield(t) for t in tasks), return_exceptions=True)
    )
    stop = asyncio.ensure_future(cancel.wait()) if cancel is not None else None
    try:
        await asyncio.wait(
            {waiting, *([stop] if stop else [])}, return_when=asyncio.FIRST_COMPLETED
        )
    finally:
        waiting.cancel()
        if stop is not None:
            stop.cancel()
    return not (cancel is not None and cancel.is_set())


def _handed(proc: Any) -> bool:
    """Another app process owns the CLI now: it is neither reaped nor released here."""
    return bool(getattr(proc, "handed_over", False) or getattr(proc, "detached", False))


async def _read_on(
    stream: Any,
    lines: list[int],
    on_line: Callable[[bytes], Awaitable[None]] | None,
    hurry: asyncio.Event,
) -> None:
    """Read a lingering CLI's pipe to its end, counting the lines (``lines[0]``)."""
    if stream is None:
        return
    while True:
        try:
            raw = await stream.readline()
        except ValueError:
            # An over-long line is dropped; it still counts as output read.
            lines[0] += 1
            continue
        except Exception:  # noqa: BLE001  # broad-except: a closed pipe ends the reader
            return
        if not raw:
            return
        lines[0] += 1
        if on_line is not None and not hurry.is_set():
            await on_line(raw)


async def _reap_after_answer(
    hurry: asyncio.Event,
    proc: Any,
    turn_id: str,
    runner: str,
    hosted: bool,
    cleanup: Callable[[], None],
    late_line: Callable[[bytes], Awaitable[None]] | None = None,
) -> None:
    """A CLI whose turn already ended on its answer: let it finish, or kill it.

    ``late_line`` gets each stdout line it still prints, until the session's
    next turn waits: what the CLI says about the finished turn after its
    answer (its suggested next message) is then no longer wanted.

    Its pipes are read on (a full pipe would block it), and it is killed only
    after it printed nothing for ``_REAP_GRACE_S`` (``_REAP_HURRY_S`` once
    the next turn waits): post-answer work such as a SessionEnd hook or a
    session-file flush runs to its end.
    """
    lines = [0]
    readers = [
        asyncio.ensure_future(_read_on(proc.stdout, lines, late_line, hurry)),
        asyncio.ensure_future(_read_on(proc.stderr, lines, None, hurry)),
    ]
    exit_task = asyncio.ensure_future(_until_exit(proc))
    try:
        while not exit_task.done():
            if _handed(proc):
                return  # another app process owns it now
            limit = _REAP_HURRY_S if hurry.is_set() else _rc._REAP_GRACE_S
            seen = lines[0]
            waits: set[asyncio.Future[Any]] = {exit_task}
            hurried = None if hurry.is_set() else asyncio.ensure_future(hurry.wait())
            if hurried is not None:
                waits.add(hurried)
            try:
                await asyncio.wait(waits, timeout=limit, return_when=asyncio.FIRST_COMPLETED)
            finally:
                if hurried is not None:
                    hurried.cancel()
            if exit_task.done() or (hurried is not None and hurried.done()):
                continue
            if lines[0] != seen or _unread(proc):
                continue  # it still works
            if _handed(proc):
                return
            log.info(
                "agent chat %s: %s printed nothing for %.0f s after its answer; stopping it",
                turn_id,
                runner,
                limit,
            )
            _kill(proc)
            if not await _exited_within(proc, _KILL_WAIT_S):
                log.warning("agent chat %s: %s did not exit after kill", turn_id, runner)
            break
    finally:
        exit_task.cancel()
        for reader in readers:
            reader.cancel()
        await asyncio.gather(exit_task, *readers, return_exceptions=True)
        handed = _handed(proc)
        try:
            if not handed:
                cleanup()
        finally:
            _close_pipes(proc)
            if hosted and not handed:
                with suppress(Exception):
                    proc.release()


def _kill(proc: asyncio.subprocess.Process) -> None:
    if proc.returncode is not None:
        return
    if isinstance(proc, asyncio.subprocess.Process):
        # A local CLI: its wrapper (node codex.js, claude.cmd) keeps the real
        # agent in a child that a plain kill would leave working after Stop.
        from dodaios.core.process_tree import kill_with_descendants

        kill_with_descendants(proc)
        return
    # A hosted or remote CLI: its own host ends the tree.
    try:
        proc.kill()
    except (ProcessLookupError, OSError) as exc:
        log.debug("agent chat: killing the CLI failed: %s", exc)

"""The debug sessions of this app: start one, find one, end them all.

Sessions live in memory only. Nothing here runs until somebody starts a
session, and the manager itself is created on first use, so the debugger costs
nothing at start-up.
"""

from __future__ import annotations

import asyncio
import atexit
import os
import re
import shlex
import threading
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from dodaios.agentic_ide.debugging.model import Breakpoint, DebugError, Launch, Pause
from dodaios.agentic_ide.debugging.node_session import NodeSession
from dodaios.agentic_ide.debugging.python_session import PythonSession
from dodaios.agentic_ide.debugging.session import DebugSession
from dodaios.core.path_safety import UnsafePathError, contained_path

#: Programs under the debugger at the same time.
MAX_LIVE_SESSIONS = 4
#: Ended sessions kept so their output can still be read.
MAX_ENDED_SESSIONS = 6

LANGUAGES: dict[str, type[DebugSession]] = {
    ".py": PythonSession,
    ".pyw": PythonSession,
    ".js": NodeSession,
    ".mjs": NodeSession,
    ".cjs": NodeSession,
    ".ts": NodeSession,
    ".mts": NodeSession,
    ".cts": NodeSession,
}
_MODULE_NAME = re.compile(r"[A-Za-z_]\w*(\.[A-Za-z_]\w*)*")


def display_path(root: Path, file: str) -> str:
    """How the editor names a file: relative to the workspace when it is inside it."""
    if file.startswith("<"):
        return file
    path = Path(file)
    for base in (root, root.resolve()):
        try:
            return path.relative_to(base).as_posix()
        except ValueError:
            # Not under this spelling of the workspace folder; try the next one.
            continue
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except (OSError, ValueError):
        # Outside the workspace (a library the program stepped into): keep the full path.
        return path.as_posix()


def resolve_launch(
    root: Path, program: str, args: Sequence[str], module: bool, runtime: str
) -> tuple[type[DebugSession], Launch]:
    """Which runtime debugs ``program``, and with what."""
    program = program.strip()
    if not program:
        raise DebugError("bad_target", "Name a program to debug.")
    if module:
        if not _MODULE_NAME.fullmatch(program):
            raise DebugError("bad_target", f"{program} is not a Python module name.")
        launch = Launch(
            program=program,
            cwd=root,
            args=tuple(args),
            module=True,
            runtime=runtime,
            label=f"-m {program}",
        )
        return PythonSession, launch
    try:
        # Resolved and checked by the shared helper: "..", an absolute path, another
        # drive or a link that leaves the workspace is refused.
        target = contained_path(root, program)
    except UnsafePathError:
        raise DebugError("bad_target", "The program has to be a file in this workspace.") from None
    home = contained_path(root, ".")
    relative = target.relative_to(home)
    if not target.is_file():
        raise DebugError("bad_target", f"{program} is not a file in this workspace.")
    kind = LANGUAGES.get(target.suffix.lower())
    if kind is None:
        raise DebugError(
            "unsupported",
            "The debugger runs Python (.py) and Node.js (.js, .mjs, .cjs, .ts) programs.",
        )
    launch = Launch(
        program=str(target),
        cwd=home,
        args=tuple(args),
        runtime=runtime,
        label=relative.as_posix(),
    )
    return kind, launch


def shell_line(sent: Mapping[str, Any]) -> tuple[str, str]:
    """What a request with the fields ``sent`` has the debugger run, as the shell line that
    would do the same, and the workspace it starts in: an agent's is judged as that line is.

    Code that calls something in a program which does not say it works for an agent
    (``DebugSession.told``) counts as the person's there. That is a line without the mark."""
    from dodaios.cli_ctl.client import ASSISTANT, ASSISTANT_CALLER_ENV

    try:
        session = get_manager().get(str(sent.get("session_id") or ""))
    except DebugError:
        session = None  # none yet: this request starts one
    lines: list[list[str]] = []
    if session is None:
        given = str(sent.get("args") or "")
        try:
            words = shlex.split(given, posix=os.name != "nt")
        except ValueError:  # the start refuses it as well
            words = given.split()
        module = ["-m"] if sent.get("module") else []
        lines = [["python", *module, str(sent.get("program") or ""), *words]]
    stops = sent.get("breakpoints")
    code = [sent.get("expression")]
    if isinstance(stops, list):
        code += [stop.get("condition") for stop in stops if isinstance(stop, dict)]
    for text in map(str, filter(None, code)):
        unmarked = session is not None and session.told != ASSISTANT and re.search(r"[(`]", text)
        front = ["env", "-u", ASSISTANT_CALLER_ENV] if unmarked else []
        lines.append([*front, "python", "-c", text])
    workspace_id = session.workspace_id if session else str(sent.get("workspace_id") or "")
    return "\n".join(map(shlex.join, lines)), workspace_id


def _pause_dict(root: Path, pause: Pause, seq: int) -> dict[str, Any]:
    error = None
    if pause.exception_type or pause.exception_message:
        error = {"type": pause.exception_type, "message": pause.exception_message}
    return {
        "seq": seq,
        "reason": pause.reason,
        "thread": pause.thread,
        "exception": error,
        "more_frames": pause.more_frames,
        "frames": [
            {
                "id": frame.id,
                "name": frame.name,
                "path": display_path(root, frame.file),
                "line": frame.line,
                "scopes": [
                    {
                        "name": scope.name,
                        "more": scope.more,
                        "variables": [
                            {
                                "name": item.name,
                                "type": item.type,
                                "value": item.value,
                                "kind": item.kind,
                                "ref": item.ref,
                            }
                            for item in scope.variables
                        ],
                    }
                    for scope in frame.scopes
                ],
            }
            for frame in pause.frames
        ],
    }


def describe(session: DebugSession) -> dict[str, Any]:
    """One session as the routes send it."""
    state = session.state()
    return {
        "id": session.id,
        "workspace_id": session.workspace_id,
        "language": session.language,
        "label": session.launch.label,
        "args": list(session.launch.args),
        "module": session.launch.module,
        "status": state.status,
        "runtime": state.runtime,
        "exit_code": state.exit_code,
        "stopped": state.stopped,
        "error": state.error,
        "started_at": session.started_at,
        "pause": (_pause_dict(session.root, state.pause, state.pause_seq) if state.pause else None),
        "breakpoints": [
            {
                "path": display_path(session.root, item.file),
                "line": item.line,
                "condition": item.condition,
                "verified": item.verified,
                "message": item.message,
            }
            for item in state.breakpoints
        ],
        "output": [{"stream": line.stream, "text": line.text} for line in state.output],
        "output_dropped": state.output_dropped,
    }


class DebugManager:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._sessions: dict[str, DebugSession] = {}
        self._revision = 0
        self._waiting: set[tuple[asyncio.AbstractEventLoop, asyncio.Event]] = set()

    @property
    def revision(self) -> int:
        """Goes up with every change to any session; a window waits on it."""
        with self._lock:
            return self._revision

    def _changed(self) -> None:
        with self._lock:
            self._revision += 1
            waiting = list(self._waiting)
        for loop, event in waiting:
            try:
                loop.call_soon_threadsafe(event.set)
            except RuntimeError:
                continue  # that window's event loop has closed; nobody is waiting on it

    async def wait_for_change(self, since: int, seconds: float) -> None:
        """Return when the revision is no longer ``since``, or after ``seconds``.

        Changes come from the sessions' threads; they wake the waiting request
        through its own event loop, so no thread is held while it waits.
        """
        if seconds <= 0 or self.revision != since:
            return
        waiter = (asyncio.get_running_loop(), asyncio.Event())
        with self._lock:
            self._waiting.add(waiter)
        try:
            if self.revision == since:
                await asyncio.wait_for(waiter[1].wait(), seconds)
        except TimeoutError:
            return  # nothing changed in time: the caller answers with what it has
        finally:
            with self._lock:
                self._waiting.discard(waiter)

    def start(
        self,
        *,
        workspace_id: str,
        root: Path,
        program: str,
        args: Sequence[str] = (),
        module: bool = False,
        runtime: str = "",
        breakpoints: Sequence[Breakpoint] = (),
    ) -> DebugSession:
        kind, launch = resolve_launch(root, program, args, module, runtime)
        with self._lock:
            live = [item for item in self._sessions.values() if item.live]
            if len(live) >= MAX_LIVE_SESSIONS:
                raise DebugError(
                    "too_many",
                    f"{MAX_LIVE_SESSIONS} programs are already being debugged. Stop one first.",
                )
            session = kind(
                session_id=uuid.uuid4().hex[:12],
                workspace_id=workspace_id,
                root=launch.cwd,
                launch=launch,
                breakpoints=breakpoints,
                on_change=self._changed,
            )
            # A new run of a program replaces its ended runs in the list.
            for key, item in list(self._sessions.items()):
                same = item.workspace_id == workspace_id and item.launch.label == launch.label
                if same and not item.live:
                    del self._sessions[key]
            self._sessions[session.id] = session
            ended = [key for key, item in self._sessions.items() if not item.live]
            for key in ended[: max(0, len(ended) - MAX_ENDED_SESSIONS)]:
                del self._sessions[key]
        try:
            session.start()
        except Exception as exc:  # broad-except: no half-started session stays, whatever failed
            with self._lock:
                self._sessions.pop(session.id, None)
            session.stop()
            if isinstance(exc, DebugError):
                raise
            raise DebugError("start_failed", f"The program could not be started: {exc}") from exc
        self._changed()
        return session

    def get(self, session_id: str) -> DebugSession:
        with self._lock:
            session = self._sessions.get(session_id)
        if session is None:
            raise DebugError("unknown_session", "That debug session is gone.")
        return session

    def sessions(self, workspace_id: str | None = None) -> list[DebugSession]:
        with self._lock:
            found = list(self._sessions.values())
        if workspace_id is None:
            return found
        return [item for item in found if item.workspace_id == workspace_id]

    def remove(self, session_id: str) -> None:
        """End the program if it still runs, and forget the session."""
        with self._lock:
            session = self._sessions.pop(session_id, None)
        if session is not None:
            session.stop()
            self._changed()

    def stop_all(self) -> None:
        for session in self.sessions():
            session.stop()


_manager: DebugManager | None = None
_manager_lock = threading.Lock()


def get_manager() -> DebugManager:
    """The process-wide manager, created on first use."""
    global _manager
    with _manager_lock:
        if _manager is None:
            _manager = DebugManager()
            # A program under the debugger must not outlive the app that shows it.
            atexit.register(_manager.stop_all)
        return _manager


def reset_for_tests(manager: DebugManager | None = None) -> None:
    global _manager
    with _manager_lock:
        if _manager is not None:
            _manager.stop_all()
        _manager = manager

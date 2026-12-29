"""Debug a Python program with the tracer in ``debuggee/pytracer.py``.

The program runs in its own interpreter (the workspace's virtual environment
when it has one), so its packages and its Python version are the ones it
always uses. The tracer needs nothing installed there.
"""

from __future__ import annotations

import dataclasses
import hmac
import itertools
import json
import os
import queue
import secrets
import shutil
import socket
import subprocess
import sys
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from loguru import logger

from dodaios.agentic_ide.debugging.model import (
    Breakpoint,
    DebugError,
    Frame,
    Pause,
    Scope,
    Variable,
)
from dodaios.agentic_ide.debugging.session import (
    CONNECT_TIMEOUT_S,
    REQUEST_TIMEOUT_S,
    DebugSession,
)
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

TRACER = Path(__file__).with_name("debuggee") / "pytracer.py"
PORT_ENV = "DODAIOS_DEBUG_PORT"
TOKEN_ENV = "DODAIOS_DEBUG_TOKEN"  # noqa: S105 - the name of a variable, not a secret

_VENV_FOLDERS = (".venv", "venv", "env")
_VENV_BINARIES = (("Scripts", "python.exe"), ("bin", "python"))


def _runs(candidate: str) -> bool:
    """Does this command start a Python 3? The Windows Store placeholder does not."""
    from dodaios.safety.bypass import callers_env

    try:
        done = subprocess.run(
            [candidate, "-c", "import sys; print(sys.version_info[0])"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=False,
            env=callers_env(os.environ),
            creationflags=NO_WINDOW_CREATIONFLAGS,
        )
    except (OSError, subprocess.TimeoutExpired):
        # Cannot be started, or hangs: not an interpreter to debug with.
        return False
    return done.returncode == 0 and done.stdout.strip() == "3"


def find_python(root: Path, chosen: str = "") -> str:
    """The interpreter to debug with: the chosen one, the workspace's, then the computer's."""
    chosen = chosen.strip()
    if chosen:
        resolved = shutil.which(chosen) or (chosen if Path(chosen).is_file() else "")
        if not resolved or not _runs(resolved):
            raise DebugError("no_runtime", f"{chosen} does not start Python on this computer.")
        return resolved
    for folder in _VENV_FOLDERS:
        for parts in _VENV_BINARIES:
            candidate = root.joinpath(folder, *parts)
            if candidate.is_file():
                return str(candidate)
    names = ["python3", "python"]
    if sys.platform == "win32":
        names.append("py")
    for name in names:
        found = shutil.which(name)
        if found and _runs(found):
            return found
    if not getattr(sys, "frozen", False):
        own = Path(sys.executable)
        console = own.with_name("python.exe")
        return str(console if own.name.lower() == "pythonw.exe" and console.exists() else own)
    raise DebugError(
        "no_runtime",
        "No Python was found for this workspace. Name one under Interpreter.",
    )


def _variable(record: dict[str, Any]) -> Variable:
    return Variable(
        name=str(record.get("name") or ""),
        type=str(record.get("type") or ""),
        value=str(record.get("value") or ""),
        kind=str(record.get("kind") or "data"),
        ref=int(record.get("ref") or 0),
    )


def _frame(record: dict[str, Any]) -> Frame:
    scope = Scope(
        name=str(record.get("scope") or "local"),
        variables=tuple(_variable(item) for item in record.get("variables") or ()),
        more=int(record.get("more_variables") or 0),
    )
    return Frame(
        id=int(record.get("id") or 0),
        name=str(record.get("name") or ""),
        file=str(record.get("file") or ""),
        line=int(record.get("line") or 0),
        scopes=(scope,),
    )


class PythonSession(DebugSession):
    language = "python"

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._server: socket.socket | None = None
        self._conn: socket.socket | None = None
        self._send_lock = threading.Lock()
        self._token = secrets.token_urlsafe(24)
        self._seq = itertools.count(1)
        self._waiters: dict[int, queue.Queue[dict[str, Any]]] = {}

    def start(self) -> None:
        interpreter = find_python(self.root, self.launch.runtime)
        server = socket.create_server(("127.0.0.1", 0))
        server.settimeout(CONNECT_TIMEOUT_S)
        self._server = server
        argv = [interpreter, str(TRACER)]
        if self.launch.module:
            argv.append("-m")
        argv.extend([self.launch.program, *self.launch.args])
        try:
            process = self._spawn(
                argv,
                {
                    PORT_ENV: str(server.getsockname()[1]),
                    TOKEN_ENV: self._token,
                    "PYTHONUNBUFFERED": "1",
                    "PYTHONIOENCODING": "utf-8",
                },
            )
        except DebugError:
            server.close()
            raise
        assert process.stdout is not None and process.stderr is not None
        self._thread(self._pump, "stdout", process.stdout, "stdout")
        self._thread(self._pump, "stderr", process.stderr, "stderr")
        self._thread(self._serve, "channel")

    # -- the connection to the tracer -----------------------------------------

    def _serve(self) -> None:
        server = self._server
        if server is None:
            return
        try:
            conn, _ = server.accept()
        except OSError:
            # A timeout, or the socket was closed because the program already ended.
            if self.live:
                self._fail("The program did not reach the debugger.")
            return
        finally:
            server.close()
        conn.settimeout(None)
        self._conn = conn
        greeted = False
        try:
            with conn.makefile("r", encoding="utf-8", newline="\n") as reader:
                for line in reader:
                    try:
                        message = json.loads(line)
                    except ValueError:
                        continue  # a damaged line carries no event; the next line is read
                    if not isinstance(message, dict):
                        continue
                    if not greeted:
                        if not self._greet(message):
                            return
                        greeted = True
                        continue
                    self._on_message(message)
        except (OSError, DebugError) as exc:
            # The program was stopped, or ended, while this thread was reading.
            logger.debug("debug session {}: tracer connection closed: {}", self.id, exc)

    def _greet(self, message: dict[str, Any]) -> bool:
        token = str(message.get("token") or "")
        if message.get("event") != "hello" or not hmac.compare_digest(token, self._token):
            self._fail("Another program answered on the debugger's connection.")
            return False
        self._set_runtime(f"Python {message.get('runtime') or ''}".strip())
        self._send_breakpoints(self.state().breakpoints)
        self._send({"cmd": "start"})
        self._set_running()
        return True

    def _on_message(self, message: dict[str, Any]) -> None:
        event = message.get("event")
        if event == "stopped":
            error = message.get("exception") or {}
            self._set_paused(
                Pause(
                    reason=str(message.get("reason") or "pause"),
                    frames=tuple(_frame(item) for item in message.get("frames") or ()),
                    thread=str(message.get("thread") or ""),
                    more_frames=int(message.get("more_frames") or 0),
                    exception_type=str(error.get("type") or ""),
                    exception_message=str(error.get("message") or ""),
                )
            )
        elif event == "continued":
            self._set_running()
        elif event == "breakpoints":
            self._on_breakpoints(message.get("items") or ())
        elif event == "reply":
            with self._lock:
                waiter = self._waiters.get(int(message.get("seq") or 0))
            if waiter is not None:
                waiter.put(message)

    def _on_breakpoints(self, items: Sequence[dict[str, Any]]) -> None:
        answers = {(str(item.get("file")), int(item.get("line") or 0)): item for item in items}
        verified = []
        for breakpoint_ in self.state().breakpoints:
            answer = answers.get((breakpoint_.file, breakpoint_.line))
            if answer is None:
                verified.append(breakpoint_)
                continue
            verified.append(
                dataclasses.replace(
                    breakpoint_,
                    verified=bool(answer.get("verified")),
                    message=str(answer.get("message") or ""),
                )
            )
        self._set_verified(verified)

    def _send(self, message: dict[str, Any]) -> None:
        conn = self._conn
        if conn is None:
            raise DebugError("gone", "The program is not connected to the debugger.")
        data = (json.dumps(message) + "\n").encode("utf-8")
        with self._send_lock:
            try:
                conn.sendall(data)
            except OSError as exc:
                raise DebugError("gone", "The program has ended.") from exc

    def _ask(self, message: dict[str, Any]) -> dict[str, Any]:
        self._require_paused()
        seq = next(self._seq)
        waiter: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=1)
        with self._lock:
            self._waiters[seq] = waiter
        try:
            self._send({**message, "seq": seq})
            return waiter.get(timeout=REQUEST_TIMEOUT_S)
        except queue.Empty:
            raise DebugError("timeout", "The program did not answer in time.") from None
        finally:
            with self._lock:
                self._waiters.pop(seq, None)

    # -- DebugSession ---------------------------------------------------------

    def _send_resume(self, action: str) -> None:
        self._send({"cmd": action})

    def _send_pause(self) -> None:
        self._send({"cmd": "pause"})

    def _send_breakpoints(self, breakpoints: Sequence[Breakpoint]) -> None:
        if self._conn is None:
            return  # not connected yet: the greeting sends the session's breakpoints
        items = [
            {"file": item.file, "line": item.line, "condition": item.condition}
            for item in breakpoints
        ]
        self._send({"cmd": "breakpoints", "items": items})

    def _close_channel(self) -> None:
        for sock in (self._conn, self._server):
            if sock is not None:
                sock.close()

    def expand(self, ref: int) -> list[Variable]:
        reply = self._ask({"cmd": "expand", "ref": ref})
        return [_variable(item) for item in reply.get("variables") or ()]

    def evaluate(self, frame_id: int, expression: str) -> Variable:
        reply = self._ask({"cmd": "evaluate", "frame": frame_id, "expression": expression})
        if reply.get("error"):
            raise DebugError("eval_failed", str(reply["error"]))
        return _variable(reply.get("result") or {})

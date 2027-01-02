"""What every debug session shares: the child process, its output and its state.

A session owns one child process and a few daemon threads that read from it.
Everything that changes sits in ``SessionState`` behind one lock; each change
calls ``on_change`` so the routes can tell a waiting window about it.
"""

from __future__ import annotations

import dataclasses
import os
import subprocess
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import IO

from loguru import logger

from dodaios.agentic_ide.debugging.model import (
    Breakpoint,
    DebugError,
    Launch,
    OutputLine,
    Pause,
    SessionState,
    Variable,
)
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

MAX_OUTPUT_LINES = 400
MAX_OUTPUT_LINE_CHARS = 2000
#: How long a question to a paused program may take before the UI gets an error.
REQUEST_TIMEOUT_S = 8.0
#: How long a program may take to reach its debugger connection.
CONNECT_TIMEOUT_S = 20.0

RESUME_ACTIONS = ("continue", "next", "step", "out")


class DebugSession:
    """One program under the debugger. Subclasses speak to one kind of runtime."""

    language = ""

    def __init__(
        self,
        *,
        session_id: str,
        workspace_id: str,
        root: Path,
        launch: Launch,
        breakpoints: Sequence[Breakpoint],
        on_change: Callable[[], None],
    ) -> None:
        self.id = session_id
        self.workspace_id = workspace_id
        self.root = root
        self.launch = launch
        self.started_at = time.time()
        self._lock = threading.RLock()
        self._state = SessionState(breakpoints=tuple(breakpoints))
        self._on_change = on_change
        self._process: subprocess.Popen[str] | None = None
        #: Whom the program works for (``cli_ctl.client.as_assistant``), ``""`` for the person.
        self.told = ""
        self._stopping = False
        self._breakpoint_lock = threading.Lock()

    # -- what a runtime implements --------------------------------------------

    def start(self) -> None:
        raise NotImplementedError

    def _send_resume(self, action: str) -> None:
        raise NotImplementedError

    def _send_pause(self) -> None:
        raise NotImplementedError

    def _send_breakpoints(self, breakpoints: Sequence[Breakpoint]) -> None:
        raise NotImplementedError

    def _close_channel(self) -> None:
        raise NotImplementedError

    def expand(self, ref: int) -> list[Variable]:
        raise NotImplementedError

    def evaluate(self, frame_id: int, expression: str) -> Variable:
        raise NotImplementedError

    # -- what the routes call -------------------------------------------------

    def state(self) -> SessionState:
        """A copy the caller may read without the lock."""
        with self._lock:
            return dataclasses.replace(self._state, output=list(self._state.output))

    @property
    def live(self) -> bool:
        with self._lock:
            return self._state.status != "exited"

    def resume(self, action: str) -> None:
        if action not in RESUME_ACTIONS:
            raise DebugError("bad_request", f"Unknown resume action: {action}")
        self._require_paused()
        self._send_resume(action)

    def pause(self) -> None:
        with self._lock:
            if self._state.status != "running":
                raise DebugError("not_running", "The program is not running.")
        self._send_pause()

    def set_breakpoints(self, breakpoints: Sequence[Breakpoint]) -> None:
        # One change at a time: two overlapping ones could leave the program
        # with another set than the session shows.
        with self._breakpoint_lock:
            with self._lock:
                if self._state.status == "exited":
                    return
                self._state.breakpoints = tuple(breakpoints)
            self._send_breakpoints(breakpoints)
        self._on_change()

    def stop(self) -> None:
        """End the program and everything it started. Safe to call twice."""
        with self._lock:
            if self._stopping:
                return
            self._stopping = True
            if self._state.status != "exited":
                self._state.stopped = True
            if self._process is None:
                # It never started: there is nothing to end and nobody to report an exit.
                self._state.status = "exited"
                self._state.pause = None
        # The program first, its connection second: a paused Node program runs
        # on the moment its debugger disconnects.
        self._kill_tree()
        try:
            self._close_channel()
        except OSError as exc:
            logger.debug("debug session {}: closing its channel failed: {}", self.id, exc)
        self._on_change()

    # -- helpers for the runtimes ---------------------------------------------

    def _require_paused(self) -> Pause:
        with self._lock:
            pause = self._state.pause
            if self._state.status != "paused" or pause is None:
                raise DebugError("not_paused", "The program is not paused.")
            return pause

    def _spawn(self, argv: Sequence[str], extra_env: Mapping[str, str]) -> subprocess.Popen[str]:
        from dodaios.cli_ctl.client import ASSISTANT_CALLER_ENV
        from dodaios.safety.bypass import callers_env

        env = {**callers_env(os.environ), **extra_env}
        self.told = env.get(ASSISTANT_CALLER_ENV, "")
        try:
            process = subprocess.Popen(
                list(argv),
                cwd=str(self.launch.cwd),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=NO_WINDOW_CREATIONFLAGS,
            )
        except (OSError, ValueError) as exc:
            # ValueError: an argument the system cannot pass on (a NUL character).
            raise DebugError("no_runtime", f"Could not start {argv[0]}: {exc}") from exc
        self._process = process
        self._thread(self._watch_exit, "exit")
        return process

    def _thread(self, target: Callable[..., None], name: str, *args: object) -> None:
        threading.Thread(
            target=target, args=args, name=f"debug-{self.id}-{name}", daemon=True
        ).start()

    def _pump(self, stream: IO[str], name: str, keep: Callable[[str], bool] | None = None) -> None:
        """Copy one of the program's output streams into the session, line by line."""
        try:
            for line in stream:
                text = line.rstrip("\r\n")
                if keep is None or keep(text):
                    self._add_output(name, text)
        except (OSError, ValueError) as exc:
            # The stream closes under the reader when the program is stopped.
            logger.debug("debug session {}: {} closed: {}", self.id, name, exc)

    def _add_output(self, stream: str, text: str) -> None:
        with self._lock:
            output = self._state.output
            output.append(OutputLine(stream, text[:MAX_OUTPUT_LINE_CHARS]))
            overflow = len(output) - MAX_OUTPUT_LINES
            if overflow > 0:
                del output[:overflow]
                self._state.output_dropped += overflow
        self._on_change()

    def _set_runtime(self, runtime: str) -> None:
        with self._lock:
            self._state.runtime = runtime
        self._on_change()

    def _set_running(self) -> None:
        with self._lock:
            if self._state.status == "exited":
                return
            self._state.status = "running"
            self._state.pause = None
        self._on_change()

    def _set_paused(self, pause: Pause) -> None:
        with self._lock:
            if self._state.status == "exited":
                return
            self._state.status = "paused"
            self._state.pause = pause
            self._state.pause_seq += 1
        self._on_change()

    def _set_verified(self, breakpoints: Sequence[Breakpoint]) -> None:
        with self._lock:
            self._state.breakpoints = tuple(breakpoints)
        self._on_change()

    def _fail(self, message: str) -> None:
        """The session cannot go on: say why, then end the program."""
        with self._lock:
            if not self._state.error:
                self._state.error = message
        self._on_change()
        self.stop()

    def _watch_exit(self) -> None:
        process = self._process
        if process is None:
            return
        code = process.wait()
        with self._lock:
            self._state.status = "exited"
            self._state.pause = None
            self._state.exit_code = code
        try:
            self._close_channel()
        except OSError as exc:
            logger.debug("debug session {}: closing its channel failed: {}", self.id, exc)
        self._on_change()

    def _kill_tree(self) -> None:
        process = self._process
        if process is None or process.poll() is not None:
            return
        import psutil

        try:
            parent = psutil.Process(process.pid)
            family = [*parent.children(recursive=True), parent]
        except psutil.Error:
            # The process is already gone or cannot be inspected; kill it directly below.
            family = []
        for member in family:
            try:
                member.kill()
            except psutil.Error:
                continue  # it ended by itself between the listing and the kill
        if not family:
            process.kill()

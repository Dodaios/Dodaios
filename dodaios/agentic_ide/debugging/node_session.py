"""Debug a Node.js program through Node's own inspector.

Node is started with ``--inspect-brk`` on a free loopback port and prints the
address of its inspector; this session connects to it and speaks the
inspector's protocol. Nothing is installed into the person's project.
"""

from __future__ import annotations

import dataclasses
import itertools
import json
import queue
import re
import shutil
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import IO, Any
from urllib.parse import urlparse
from urllib.request import url2pathname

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

MAX_FRAMES = 40
MAX_VARIABLES = 120
MAX_VALUE_CHARS = 240
MAX_SCRIPTS = 20_000

_LISTENING = re.compile(r"Debugger listening on (ws://\S+)")
#: What the inspector itself prints on the program's error stream.
_INSPECTOR_CHATTER = (
    "Debugger listening on ws://",
    "For help, see: https://nodejs.org/",
    "Debugger attached.",
    "Debugger ending on ws://",
    "Waiting for the debugger to disconnect",
)
#: Run in the program before its first line: children it forks start without the inspector.
_DROP_INSPECT_FLAGS = (
    "process.execArgv = process.execArgv.filter((flag) => !flag.startsWith('--inspect'))"
)
_SCOPES = {"local": "local", "closure": "closure", "block": "block", "catch": "block"}
_SCOPES["module"] = "module"
_RESUME_METHODS = {
    "continue": "Debugger.resume",
    "next": "Debugger.stepOver",
    "step": "Debugger.stepInto",
    "out": "Debugger.stepOut",
}


def find_node(chosen: str = "") -> str:
    chosen = chosen.strip()
    found = shutil.which(chosen or "node")
    if found:
        return found
    if chosen and Path(chosen).is_file():
        return chosen
    raise DebugError(
        "no_runtime",
        "Node.js was not found on this computer. Install it, or name it under Interpreter.",
    )


def _clip(text: str) -> str:
    return text if len(text) <= MAX_VALUE_CHARS else text[: MAX_VALUE_CHARS - 3] + "..."


def _first_line(text: str) -> str:
    return text.split("\n", 1)[0].strip()


def _preview(remote: dict[str, Any]) -> str:
    """One line for an object, from the properties the inspector previewed."""
    preview = remote.get("preview")
    name = str(remote.get("className") or remote.get("description") or "Object")
    if not isinstance(preview, dict):
        return name
    is_list = preview.get("subtype") == "array"
    parts = []
    for item in preview.get("properties") or ():
        value = str(item.get("value") or "")
        if item.get("type") == "string":
            value = json.dumps(value, ensure_ascii=False)
        parts.append(value if is_list else f"{item.get('name')}: {value}")
    if preview.get("overflow"):
        parts.append("...")
    body = ", ".join(parts)
    if is_list:
        return f"[{body}]"
    return f"{{{body}}}" if name == "Object" else f"{name} {{{body}}}"


def _scalar(name: str, remote: dict[str, Any]) -> Variable | None:
    """A value that has no children, or None when ``remote`` is an object."""
    kind = remote.get("type")
    if kind == "undefined":
        return Variable(name, "undefined", "undefined")
    if remote.get("subtype") == "null":
        return Variable(name, "null", "null")
    if kind == "string":
        text = json.dumps(str(remote.get("value") or ""), ensure_ascii=False)
        return Variable(name, "string", _clip(text))
    if kind in ("number", "boolean", "bigint"):
        raw = remote.get("unserializableValue")
        text = str(raw) if raw is not None else json.dumps(remote.get("value"))
        return Variable(name, str(kind), text)
    if kind == "symbol":
        return Variable(name, "symbol", _clip(str(remote.get("description") or "")))
    if kind == "function":
        text = _first_line(str(remote.get("description") or "function"))
        shape = "class" if text.startswith("class ") else "function"
        return Variable(name, "function", _clip(text), kind=shape)
    return None


def _connect(url: str) -> Any:
    """Connect to the inspector on this computer, never through a proxy."""
    from websockets.sync.client import connect

    options: dict[str, Any] = {"max_size": 32 * 1024 * 1024, "open_timeout": CONNECT_TIMEOUT_S}
    try:
        return connect(url, proxy=None, **options)
    except TypeError:
        # websockets before 15 has no proxy support, and so no "proxy" argument.
        return connect(url, **options)


def url_pattern(posix: str) -> str:
    """A pattern for the address Node gives a script file.

    ``posix`` is the file's path with forward slashes (``C:/app/a.js``,
    ``/home/me/a.js``). Node and Python do not escape the same characters in a
    file address (``[id].js``, ``(group)``, ``@scope``, a space), and Node
    versions differ among themselves, so each such character matches written
    out or escaped. On Windows the drive letter matches in both cases.
    """
    drive = len(posix) > 1 and posix[1] == ":"
    parts = ["^file://" if posix.startswith("/") else "^file:///"]
    for index, char in enumerate(posix):
        if char == "/" or (char.isascii() and (char.isalnum() or char in "-_.~")):
            if drive and index == 0:
                parts.append(f"[{char.lower()}{char.upper()}]")
            else:
                parts.append(re.escape(char))
        elif drive and index == 1:
            parts.append(":")
        else:
            escaped = "".join(f"%{byte:02X}" for byte in char.encode("utf-8"))
            parts.append(f"(?:{re.escape(char)}|{escaped})")
    parts.append("$")
    return "".join(parts)


def _path_of(url: str) -> str | None:
    """The file a script URL names; None for Node's own modules and evaluated code."""
    if not url.startswith("file://"):
        return None
    return url2pathname(urlparse(url).path)


class NodeSession(DebugSession):
    language = "node"

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._ws: Any = None
        self._send_lock = threading.Lock()
        self._seq = itertools.count(1)
        self._waiters: dict[int, queue.Queue[dict[str, Any]]] = {}
        self._scripts: dict[str, str] = {}
        self._refs: dict[int, str] = {}
        self._ref_ids = itertools.count(1)
        self._call_frames: dict[int, str] = {}
        self._breakpoint_ids: dict[str, tuple[str, int]] = {}
        self._main_context: int | None = None
        self._started = False
        self._pause_requested = False

    def start(self) -> None:
        node = find_node(self.launch.runtime)
        argv = [node, "--inspect-brk=127.0.0.1:0", self.launch.program, *self.launch.args]
        process = self._spawn(argv, {})
        assert process.stdout is not None and process.stderr is not None
        self._thread(self._pump, "stdout", process.stdout, "stdout")
        self._thread(self._read_errors, "stderr", process.stderr)

    # -- the connection to the inspector --------------------------------------

    def _read_errors(self, stream: IO[str]) -> None:
        def keep(text: str) -> bool:
            if self._ws is None and not self._started:
                found = _LISTENING.search(text)
                if found:
                    self._started = True
                    self._thread(self._run_channel, "channel", found.group(1))
            return not text.startswith(_INSPECTOR_CHATTER)

        self._pump(stream, "stderr", keep)

    def _run_channel(self, url: str) -> None:
        from websockets.exceptions import WebSocketException

        try:
            ws = _connect(url)
        except (OSError, WebSocketException) as exc:
            # The session ends with this message; the panel shows it.
            self._fail(f"Could not reach Node's inspector: {exc}")
            return
        self._ws = ws
        self._thread(self._set_up, "setup")
        try:
            for raw in ws:
                message = json.loads(raw)
                if isinstance(message, dict):
                    self._on_message(message)
        except (OSError, ValueError, WebSocketException) as exc:
            # The program ended, or was stopped, while this thread was reading.
            logger.debug("debug session {}: inspector connection closed: {}", self.id, exc)

    def _set_up(self) -> None:
        try:
            self._call("Runtime.enable")
            self._call("Debugger.enable")
            self._call("Debugger.setPauseOnExceptions", state="uncaught")
            self._apply_breakpoints(self.state().breakpoints)
            self._call("Runtime.runIfWaitingForDebugger")
        except DebugError as exc:
            # A program that already ended needs no message; a live one ends with this one.
            if self.live:
                self._fail(f"Node's inspector refused the debugger: {exc}")

    def _call(self, method: str, **params: Any) -> dict[str, Any]:
        from websockets.exceptions import WebSocketException

        ws = self._ws
        if ws is None:
            raise DebugError("gone", "The program is not connected to the debugger.")
        seq = next(self._seq)
        waiter: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=1)
        with self._lock:
            self._waiters[seq] = waiter
        try:
            with self._send_lock:
                ws.send(json.dumps({"id": seq, "method": method, "params": params}))
            reply = waiter.get(timeout=REQUEST_TIMEOUT_S)
        except (OSError, WebSocketException) as exc:
            raise DebugError("gone", "The program has ended.") from exc
        except queue.Empty:
            raise DebugError("timeout", "The program did not answer in time.") from None
        finally:
            with self._lock:
                self._waiters.pop(seq, None)
        if "error" in reply:
            raise DebugError("runtime_error", str(reply["error"].get("message") or method))
        result = reply.get("result")
        return result if isinstance(result, dict) else {}

    def _on_message(self, message: dict[str, Any]) -> None:
        if "id" in message:
            with self._lock:
                waiter = self._waiters.get(int(message["id"]))
            if waiter is not None:
                waiter.put(message)
            return
        method = message.get("method")
        params = message.get("params") or {}
        if method == "Debugger.scriptParsed":
            if len(self._scripts) < MAX_SCRIPTS:
                self._scripts[str(params.get("scriptId"))] = str(params.get("url") or "")
        elif method == "Debugger.paused":
            # Reading the stack asks the inspector questions; this thread has to stay free
            # to receive the answers.
            self._thread(self._on_paused, "paused", params)
        elif method == "Debugger.resumed":
            self._set_running()
        elif method == "Debugger.breakpointResolved":
            self._on_resolved(str(params.get("breakpointId") or ""))
        elif method == "Runtime.executionContextCreated":
            context = params.get("context") or {}
            if (context.get("auxData") or {}).get("isDefault") and self._main_context is None:
                self._main_context = context.get("id")
        elif method == "Runtime.executionContextDestroyed":
            if params.get("executionContextId") == self._main_context:
                # The program is done; Node waits for the debugger to leave before it exits.
                # Closing waits for the connection, so it must not run on the reading thread.
                self._thread(self._close_channel, "close")

    def _on_resolved(self, breakpoint_id: str) -> None:
        place = self._breakpoint_ids.get(breakpoint_id)
        if place is None:
            return
        self._set_verified(
            [
                dataclasses.replace(item, verified=True, message="")
                if (item.file, item.line) == place
                else item
                for item in self.state().breakpoints
            ]
        )

    # -- reading a paused program ---------------------------------------------

    def _on_paused(self, params: dict[str, Any]) -> None:
        try:
            if params.get("reason") == "Break on start":
                self._begin()
                return
            self._set_paused(self._read_pause(params))
        except DebugError as exc:
            if self.live:
                logger.warning("debug session {}: could not read the pause: {}", self.id, exc)

    def _begin(self) -> None:
        """The stop ``--inspect-brk`` makes before the first line: note the version, go on."""
        try:
            version = self._call("Runtime.evaluate", expression="process.version")
            text = str((version.get("result") or {}).get("value") or "")
        except DebugError:
            text = ""  # the version is only a label; the session works without it
        self._set_runtime(f"Node.js {text}".strip())
        try:
            # A program that forks itself hands its own flags to the child; with
            # --inspect-brk among them the child would wait for a debugger forever.
            self._call("Runtime.evaluate", expression=_DROP_INSPECT_FLAGS)
        except DebugError as exc:
            logger.debug("debug session {}: inspector flags not dropped: {}", self.id, exc)
        self._call("Debugger.resume")

    def _read_pause(self, params: dict[str, Any]) -> Pause:
        with self._lock:
            self._refs = {}
            self._call_frames = {}
        located = []
        for call_frame in params.get("callFrames") or ():
            location = call_frame.get("location") or {}
            url = str(call_frame.get("url") or self._scripts.get(str(location.get("scriptId")), ""))
            path = _path_of(url)
            if path is not None:
                located.append((call_frame, path, int(location.get("lineNumber") or 0) + 1))
        frames = []
        for index, (call_frame, path, line) in enumerate(located[:MAX_FRAMES]):
            scopes = []
            for scope in call_frame.get("scopeChain") or ():
                name = _SCOPES.get(str(scope.get("type")))
                object_id = (scope.get("object") or {}).get("objectId")
                if name is None or not object_id:
                    continue
                variables, more = self._properties(str(object_id))
                scopes.append(Scope(name=name, variables=tuple(variables), more=more))
            with self._lock:
                self._call_frames[index] = str(call_frame.get("callFrameId") or "")
            name = str(call_frame.get("functionName") or "") or "(anonymous)"
            frames.append(Frame(id=index, name=name, file=path, line=line, scopes=tuple(scopes)))
        reason, error_type, error_message = self._reason(params)
        return Pause(
            reason=reason,
            frames=tuple(frames),
            more_frames=max(0, len(located) - MAX_FRAMES),
            exception_type=error_type,
            exception_message=error_message,
        )

    def _reason(self, params: dict[str, Any]) -> tuple[str, str, str]:
        raw = str(params.get("reason") or "")
        requested, self._pause_requested = self._pause_requested, False
        if raw in ("exception", "promiseRejection"):
            data = params.get("data") or {}
            summary = _first_line(str(data.get("description") or data.get("value") or ""))
            kind = str(data.get("className") or "Error")
            message = summary[len(kind) + 2 :] if summary.startswith(f"{kind}: ") else summary
            return "exception", kind, message
        if params.get("hitBreakpoints") or raw == "debugCommand":
            return "breakpoint", "", ""
        if requested:
            return "pause", "", ""
        return ("step" if raw == "step" else "breakpoint"), "", ""

    def _properties(self, object_id: str) -> tuple[list[Variable], int]:
        result = self._call(
            "Runtime.getProperties", objectId=object_id, ownProperties=True, generatePreview=True
        )
        items = result.get("result") or []
        variables = []
        for item in items[:MAX_VARIABLES]:
            name = str(item.get("name") or "")
            remote = item.get("value")
            if isinstance(remote, dict):
                variables.append(self._variable(name, remote))
            elif item.get("get") or item.get("set"):
                variables.append(Variable(name, "accessor", "(getter or setter)"))
            else:
                variables.append(Variable(name, "", "<not initialized yet>"))
        return variables, max(0, len(items) - MAX_VARIABLES)

    def _variable(self, name: str, remote: dict[str, Any]) -> Variable:
        scalar = _scalar(name, remote)
        if scalar is not None:
            return scalar
        if remote.get("subtype") == "error":
            text = _first_line(str(remote.get("description") or "Error"))
        else:
            text = _preview(remote)
        ref = 0
        object_id = remote.get("objectId")
        if object_id:
            ref = next(self._ref_ids)
            with self._lock:
                self._refs[ref] = str(object_id)
        kind = str(remote.get("className") or remote.get("subtype") or "object")
        return Variable(name, kind, _clip(text), ref=ref)

    # -- DebugSession ---------------------------------------------------------

    def _apply_breakpoints(self, breakpoints: Sequence[Breakpoint]) -> None:
        old, self._breakpoint_ids = self._breakpoint_ids, {}
        for breakpoint_id in old:
            try:
                self._call("Debugger.removeBreakpoint", breakpointId=breakpoint_id)
            except DebugError as exc:
                logger.debug("debug session {}: breakpoint not removed: {}", self.id, exc)
        placed = []
        for item in breakpoints:
            params: dict[str, Any] = {
                "lineNumber": item.line - 1,
                "urlRegex": url_pattern(Path(item.file).as_posix()),
            }
            if item.condition:
                params["condition"] = item.condition
            try:
                result = self._call("Debugger.setBreakpointByUrl", **params)
            except (DebugError, ValueError) as exc:
                # The breakpoint stays in the list, marked as not placed, with the reason.
                placed.append(dataclasses.replace(item, verified=False, message=str(exc)))
                continue
            self._breakpoint_ids[str(result.get("breakpointId") or "")] = (item.file, item.line)
            # No location yet means the file is not loaded yet; the inspector says when it is.
            verified = True if result.get("locations") else None
            placed.append(dataclasses.replace(item, verified=verified, message=""))
        self._set_verified(placed)

    def _send_resume(self, action: str) -> None:
        self._call(_RESUME_METHODS[action])

    def _send_pause(self) -> None:
        self._pause_requested = True
        self._call("Debugger.pause")

    def _send_breakpoints(self, breakpoints: Sequence[Breakpoint]) -> None:
        if self._ws is None:
            return  # not connected yet: the set-up applies the session's breakpoints
        self._apply_breakpoints(breakpoints)

    def _close_channel(self) -> None:
        ws = self._ws
        if ws is not None:
            ws.close()

    def expand(self, ref: int) -> list[Variable]:
        self._require_paused()
        with self._lock:
            object_id = self._refs.get(ref)
        if object_id is None:
            return []
        return self._properties(object_id)[0]

    def evaluate(self, frame_id: int, expression: str) -> Variable:
        self._require_paused()
        with self._lock:
            call_frame = self._call_frames.get(frame_id)
        if call_frame is None:
            raise DebugError("eval_failed", "That frame is not on the stack any more.")
        result = self._call(
            "Debugger.evaluateOnCallFrame",
            callFrameId=call_frame,
            expression=expression,
            generatePreview=True,
            silent=True,
        )
        failure = result.get("exceptionDetails")
        if failure:
            thrown = failure.get("exception") or {}
            text = _first_line(str(thrown.get("description") or failure.get("text") or "Error"))
            raise DebugError("eval_failed", text)
        return self._variable(expression, result.get("result") or {})

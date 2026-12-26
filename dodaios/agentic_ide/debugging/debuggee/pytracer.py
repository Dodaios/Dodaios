"""Tracer that runs inside the person's Python program during a debug session.

The app starts the program as ``python pytracer.py [-m] <target> [args...]``
with the program's own interpreter, so this file uses the standard library
only and keeps to syntax that Python 3.8 accepts. It lives alone in its folder
because the folder of the started script is first on ``sys.path`` until
``main`` replaces it: a sibling module named like a standard-library module
would shadow that module here.

It talks to the app over one loopback connection, one JSON object per line.
The app sends ``breakpoints``, ``start``, ``continue``, ``next``, ``step``,
``out``, ``pause``, ``stop``, ``expand`` and ``evaluate``; this side answers
with ``hello``, ``breakpoints``, ``stopped``, ``continued`` and ``reply``.
The program's own output stays on its standard streams.

Limits, all stated in ``docs/debug-sessions.md``: a breakpoint pauses the
thread that reaches it and the other threads keep running; an exception that
nothing catches pauses the main thread only; child processes are not traced.
"""

from __future__ import annotations

import bdb
import itertools
import json
import os
import queue
import reprlib
import runpy
import socket
import sys
import threading
import traceback
import types

PORT_ENV = "DODAIOS_DEBUG_PORT"
TOKEN_ENV = "DODAIOS_DEBUG_TOKEN"  # noqa: S105 - the name of a variable, not a secret

MAX_FRAMES = 40
MAX_VARIABLES = 120
MAX_CHILDREN = 100
MAX_VALUE_CHARS = 240

_OWN_FILES = frozenset(os.path.normcase(os.path.abspath(path)) for path in (__file__, bdb.__file__))
_SCALARS = (str, bytes, bytearray, int, float, complex, bool, type(None))

_REPR = reprlib.Repr()
_REPR.maxlevel = 3
_REPR.maxdict = 8
_REPR.maxstring = _REPR.maxother = _REPR.maxlong = MAX_VALUE_CHARS
for _name in ("maxlist", "maxtuple", "maxset", "maxfrozenset", "maxdeque", "maxarray"):
    setattr(_REPR, _name, 12)


def _safe_repr(value: object) -> str:
    try:
        text = _REPR.repr(value)
    except Exception as exc:  # broad-except: a broken __repr__ must not end the session
        text = f"<repr failed: {type(exc).__name__}>"
    if len(text) > MAX_VALUE_CHARS:
        text = text[: MAX_VALUE_CHARS - 3] + "..."
    return text


def _kind(value: object) -> str:
    if isinstance(value, types.ModuleType):
        return "module"
    if isinstance(value, type):
        return "class"
    if isinstance(value, (types.FunctionType, types.BuiltinFunctionType, types.MethodType)):
        return "function"
    return "data"


def _slot_names(cls: type) -> list[str]:
    names: list[str] = []
    for base in cls.__mro__:
        slots = base.__dict__.get("__slots__", ())
        if isinstance(slots, str):
            slots = (slots,)
        names.extend(str(slot) for slot in slots if slot not in ("__dict__", "__weakref__"))
    return names


def _children(value: object) -> tuple[list[tuple[str, object]], int]:
    """Name and value one level below ``value``, and how many there are in all.

    Reads containers, ``__dict__`` and slots only, so it never runs a property
    of the program.
    """
    try:
        if isinstance(value, _SCALARS) or _kind(value) != "data":
            return [], 0
        if isinstance(value, dict):
            pairs = [(_safe_repr(k), v) for k, v in itertools.islice(value.items(), MAX_CHILDREN)]
            return pairs, len(value)
        if isinstance(value, (list, tuple, set, frozenset)):
            head = itertools.islice(value, MAX_CHILDREN)
            return [(f"[{index}]", item) for index, item in enumerate(head)], len(value)
        found: list[tuple[str, object]] = []
        attributes = getattr(value, "__dict__", None)
        if isinstance(attributes, dict):
            found.extend((str(key), item) for key, item in attributes.items())
        for slot in _slot_names(type(value)):
            try:
                found.append((slot, getattr(value, slot)))
            except AttributeError:
                continue  # a slot that was never assigned has no value to show
        return found[:MAX_CHILDREN], len(found)
    except Exception:  # broad-except: a container that fails while read shows no children
        return [], 0


def _is_own(frame: types.FrameType) -> bool:
    filename = frame.f_code.co_filename
    if filename.startswith("<frozen "):
        return True
    return os.path.normcase(os.path.abspath(filename)) in _OWN_FILES


def _display_path(filename: str) -> str:
    return filename if filename.startswith("<") else os.path.abspath(filename)


class Channel:
    """The line-based connection to the app."""

    def __init__(self, port: int) -> None:
        self._sock = socket.create_connection(("127.0.0.1", port), timeout=10)
        self._sock.settimeout(None)
        self._reader = self._sock.makefile("r", encoding="utf-8", newline="\n")
        self._lock = threading.Lock()

    def send(self, message: dict) -> None:
        data = (json.dumps(message) + "\n").encode("utf-8")
        with self._lock:
            try:
                self._sock.sendall(data)
            except OSError:
                # The app closed the session: nothing may keep the program running unobserved.
                os._exit(1)

    def messages(self):
        for line in self._reader:
            try:
                message = json.loads(line)
            except ValueError:
                continue  # a damaged line carries no command; the next line is read
            if isinstance(message, dict):
                yield message


class Tracer(bdb.Bdb):
    def __init__(self, channel: Channel) -> None:
        bdb.Bdb.__init__(self)
        self._channel = channel
        self._commands: queue.Queue = queue.Queue()
        self._interaction = threading.Lock()
        self._break_lock = threading.Lock()
        self._refs: dict[int, object] = {}
        self._frames: dict[int, types.FrameType] = {}
        self._ref_ids = itertools.count(1)
        self._booting = True
        self._paused = False
        self._pause_requested = False
        self._reader_ident = 0

    # -- the reader thread ----------------------------------------------------

    def start_reader(self) -> None:
        thread = threading.Thread(target=self._read_loop, name="dodaios-debug-reader", daemon=True)
        thread.start()

    def _read_loop(self) -> None:
        self._reader_ident = threading.get_ident()
        try:
            for message in self._channel.messages():
                command = message.get("cmd")
                if command == "breakpoints":
                    self._apply_breakpoints(message.get("items") or [])
                elif command == "pause" and not self._paused:
                    self._request_pause()
                elif command == "stop":
                    break
                else:
                    self._commands.put(message)
        except OSError:
            pass  # a closed connection ends the session exactly like a clean end of input
        _flush_streams()
        os._exit(0)

    def _apply_breakpoints(self, items: list) -> None:
        report = []
        with self._break_lock:
            self.clear_all_breaks()
            for item in items:
                path = str(item.get("file") or "")
                try:
                    line = int(item.get("line") or 0)
                except (TypeError, ValueError):
                    # Not a number: reported below as a breakpoint without a line.
                    line = 0
                condition = str(item.get("condition") or "") or None
                if path and line > 0:
                    error = self.set_break(path, line, cond=condition)
                else:
                    error = "A breakpoint needs a file and a line"
                report.append(
                    {"file": path, "line": line, "verified": not error, "message": error or ""}
                )
        self._trace_live_frames()
        self._channel.send({"event": "breakpoints", "items": report})

    def _request_pause(self) -> None:
        self._pause_requested = True
        self._set_stopinfo(None, None)  # type: ignore[attr-defined]
        self._trace_live_frames()

    def _trace_live_frames(self) -> None:
        """Turn line events on in frames that are already running.

        A frame entered while no breakpoint was in its file runs untraced, so a
        breakpoint added later, or a pause, would only take effect in the next
        call. Setting the frame's trace function makes it take effect at once.
        """
        for ident, frame in sys._current_frames().items():
            if ident == self._reader_ident:
                continue
            current: types.FrameType | None = frame
            while current is not None:
                if not _is_own(current):
                    current.f_trace = self.trace_dispatch
                current = current.f_back

    # -- bdb hooks ------------------------------------------------------------

    def set_continue(self) -> None:
        # bdb removes the trace function when no breakpoint is set. This tracer
        # keeps it, so a breakpoint added later, or a pause, still stops the program.
        self._set_stopinfo(self.botframe, None, -1)  # type: ignore[attr-defined]

    def _has_breakpoint(self, frame: types.FrameType) -> bool:
        return bool(self.get_break(self.canonic(frame.f_code.co_filename), frame.f_lineno))

    def user_line(self, frame: types.FrameType) -> None:
        if self._booting:
            # bdb always stops on the first line of the program; only a breakpoint keeps it there.
            self._booting = False
            # A pause asked for before the first line stops on it, like a breakpoint there.
            if not self._has_breakpoint(frame) and not self._pause_requested:
                self.set_continue()
                return
        if _is_own(frame):
            self.set_step()
            return
        with self._interaction:
            # A caller entered while its file had no breakpoint runs untraced:
            # without this, "step out" and a step off the end of a function would
            # not stop in it (Python 3.11 and older).
            caller: types.FrameType | None = frame.f_back
            while caller is not None:
                if not _is_own(caller):
                    caller.f_trace = self.trace_dispatch
                caller = caller.f_back
            if self._has_breakpoint(frame):
                reason = "breakpoint"
            elif self._pause_requested:
                reason = "pause"
            else:
                reason = "step"
            self._pause_requested = False
            command = self._interact(self._stack(frame), reason, None)
            if command == "next":
                self.set_next(frame)
            elif command == "step":
                self.set_step()
            elif command == "out":
                self.set_return(frame)
            else:
                self.set_continue()

    def post_mortem(self, error: BaseException) -> None:
        """Pause on an exception nothing caught, with the frames as they were."""
        stack = []
        step = error.__traceback__
        while step is not None:
            if not _is_own(step.tb_frame):
                stack.append((step.tb_frame, step.tb_lineno))
            step = step.tb_next
        stack.reverse()
        if not stack:
            return
        try:
            message = str(error)
        except Exception as exc:  # broad-except: a broken __str__ still leaves the type to report
            message = f"<message failed: {type(exc).__name__}>"
        details = {"type": type(error).__name__, "message": message[:2000]}
        with self._interaction:
            self._interact(stack, "exception", details)

    # -- while paused ---------------------------------------------------------

    def _stack(self, frame: types.FrameType) -> list[tuple[types.FrameType, int]]:
        stack = []
        current: types.FrameType | None = frame
        while current is not None:
            if not _is_own(current):
                stack.append((current, current.f_lineno))
            current = current.f_back
        return stack

    def _describe(self, name: str, value: object) -> dict:
        try:
            _, total = _children(value)
            ref = 0
            if total:
                ref = next(self._ref_ids)
                self._refs[ref] = value
            return {
                "name": name,
                "type": type(value).__name__,
                "value": _safe_repr(value),
                "kind": _kind(value),
                "ref": ref,
            }
        except Exception as exc:  # broad-except: unreadable values must not end the program
            return {
                "name": name,
                "type": "",
                "value": f"<cannot be read: {type(exc).__name__}>",
                "kind": "data",
                "ref": 0,
            }

    def _frame_record(self, index: int, frame: types.FrameType, line: int) -> dict:
        code = frame.f_code
        names = [
            name
            for name in list(frame.f_locals)
            if not (name.startswith("__") and name.endswith("__"))
        ]
        variables = []
        for name in names[:MAX_VARIABLES]:
            try:
                variables.append(self._describe(name, frame.f_locals[name]))
            except KeyError:
                continue  # the name went away between the listing and the read
        return {
            "id": index,
            "name": getattr(code, "co_qualname", code.co_name),
            "file": _display_path(code.co_filename),
            "line": line,
            "scope": "module" if code.co_name == "<module>" else "local",
            "variables": variables,
            "more_variables": max(0, len(names) - MAX_VARIABLES),
        }

    def _interact(self, stack: list, reason: str, error: dict | None) -> str:
        self._refs = {}
        self._frames = {}
        records = []
        for index, (frame, line) in enumerate(stack[:MAX_FRAMES]):
            self._frames[index] = frame
            records.append(self._frame_record(index, frame, line))
        self._paused = True
        self._channel.send(
            {
                "event": "stopped",
                "reason": reason,
                "exception": error,
                "thread": threading.current_thread().name,
                "frames": records,
                "more_frames": max(0, len(stack) - MAX_FRAMES),
            }
        )
        try:
            while True:
                message = self._commands.get()
                command = str(message.get("cmd") or "")
                if command in ("continue", "next", "step", "out"):
                    return command
                if command == "expand":
                    self._reply(message, {"variables": self._expand(message)})
                elif command == "evaluate":
                    self._reply(message, self._evaluate(message))
        finally:
            self._paused = False
            self._refs = {}
            self._frames = {}
            self._channel.send({"event": "continued"})

    def _reply(self, message: dict, body: dict) -> None:
        answer = {"event": "reply", "seq": message.get("seq")}
        answer.update(body)
        self._channel.send(answer)

    def _expand(self, message: dict) -> list[dict]:
        try:
            value = self._refs[int(message.get("ref") or 0)]
        except (KeyError, TypeError, ValueError):
            # A reference from an earlier pause names nothing now: it has no children.
            return []
        pairs, _ = _children(value)
        return [self._describe(name, item) for name, item in pairs]

    def _evaluate(self, message: dict) -> dict:
        try:
            frame = self._frames[int(message.get("frame") or 0)]
        except (KeyError, TypeError, ValueError):
            # The stack changed since the app listed it; the answer says so.
            return {"error": "That frame is not on the stack any more"}
        expression = str(message.get("expression") or "")
        try:
            # The person typed this expression to inspect their own paused program.
            value = eval(expression, frame.f_globals, frame.f_locals)  # noqa: S307
        except (Exception, SystemExit) as exc:  # broad-except: the error is the answer asked for
            return {"error": f"{type(exc).__name__}: {exc}"}
        return {"result": self._describe(expression, value)}


def _flush_streams() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except (OSError, ValueError):
            continue  # a stream the program closed has nothing left to write


def _exit_code(code: object) -> int:
    if code is None:
        return 0
    if isinstance(code, int):
        return code
    print(code, file=sys.stderr)
    return 1


def _load_target(as_module: bool, target: str, arguments: list[str]) -> tuple[types.CodeType, dict]:
    if as_module:
        sys.path[0] = os.getcwd()
        # runpy's helper is what the standard debugger uses to find a module's code.
        _, spec, code = runpy._get_module_details(target)  # type: ignore[attr-defined]
        sys.argv = [code.co_filename] + arguments
        return code, {
            "__name__": "__main__",
            "__file__": code.co_filename,
            "__package__": spec.parent,
            "__loader__": spec.loader,
            "__spec__": spec,
            "__builtins__": __builtins__,
        }
    path = os.path.abspath(target)
    with open(path, "rb") as handle:
        source = handle.read()
    sys.path[0] = os.path.dirname(path)
    sys.argv = [target] + arguments
    # dont_inherit: the program is compiled as it wrote itself, without this file's
    # own "from __future__ import annotations".
    return compile(source, path, "exec", dont_inherit=True), {
        "__name__": "__main__",
        "__file__": path,
        "__package__": None,
        "__spec__": None,
        "__builtins__": __builtins__,
    }


def main(argv: list[str]) -> int:
    port = int(os.environ.pop(PORT_ENV, "0") or 0)
    token = os.environ.pop(TOKEN_ENV, "")
    as_module = bool(argv) and argv[0] == "-m"
    rest = argv[1:] if as_module else argv
    if not port or not rest:
        print("pytracer is started by the app's debugger, not by hand.", file=sys.stderr)
        return 2
    channel = Channel(port)
    version = ".".join(str(part) for part in sys.version_info[:3])
    channel.send({"event": "hello", "token": token, "pid": os.getpid(), "runtime": version})
    tracer = Tracer(channel)
    tracer.start_reader()
    while tracer._commands.get().get("cmd") != "start":
        continue

    try:
        code, namespace = _load_target(as_module, rest[0], rest[1:])
    except (Exception, SystemExit) as exc:  # broad-except: Python's own message says why
        # The target could not be read or compiled.
        traceback.print_exception(type(exc), exc, None)
        return 1
    module = types.ModuleType("__main__")
    module.__dict__.update(namespace)
    sys.modules["__main__"] = module

    threading.settrace(tracer.trace_dispatch)
    exit_code = 0
    try:
        tracer.run(code, module.__dict__)
    except SystemExit as exc:
        # The program ended itself: its code becomes this process's code.
        exit_code = _exit_code(exc.code)
    except BaseException as exc:  # broad-except: every uncaught error pauses, then ends the run
        shown = exc.__traceback__
        while shown is not None and _is_own(shown.tb_frame):
            shown = shown.tb_next
        traceback.print_exception(type(exc), exc, shown)
        _flush_streams()
        tracer.post_mortem(exc)
        exit_code = 1
    finally:
        threading.settrace(None)
    _flush_streams()
    return exit_code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

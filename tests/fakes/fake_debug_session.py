"""A debug session with no program behind it: it pauses at once on a canned stack."""

from __future__ import annotations

from collections.abc import Sequence

from dodaios.agentic_ide.debugging.model import (
    Breakpoint,
    DebugError,
    Frame,
    Pause,
    Scope,
    Variable,
)
from dodaios.agentic_ide.debugging.session import DebugSession

POST = Variable("post", "Post", "<Post object>", ref=1)
CHILDREN = {
    1: [Variable("title", "str", "'Packing light'"), Variable("location", "NoneType", "None")],
    2: [Variable("'api_key'", "str", "'sk-live-SECRET'"), Variable("'retries'", "int", "3")],
}


def canned_pause(file: str) -> Pause:
    """Two frames; the innermost holds an object, a plain value and credentials."""
    inner = Scope(
        "local",
        (
            POST,
            Variable("query", "str", "'Japan'"),
            Variable("api_key", "str", "'sk-do-not-send'"),
            # Its own text repeats the credential that sits inside it.
            Variable("config", "dict", "{'api_key': 'sk-live-SECRET', 'retries': 3}", ref=2),
            Variable("helper", "function", "<function helper>", kind="function"),
        ),
    )
    outer = Scope("module", (Variable("posts", "list", "[<Post object>]"),))
    return Pause(
        reason="exception",
        frames=(
            Frame(0, "matches", file, 3, (inner,)),
            Frame(1, "<module>", file, 5, (outer,)),
        ),
        thread="MainThread",
        exception_type="AttributeError",
        exception_message="'NoneType' object has no attribute 'lower'",
    )


class FakeDebugSession(DebugSession):
    """Records what it is asked to do; ``start`` pauses on :func:`canned_pause`."""

    language = "python"

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self.sent: list[tuple[str, object]] = []
        self.stopped = False

    def start(self) -> None:
        self._set_runtime("Python 3.12.0")
        self._add_output("stdout", "started")
        self._set_paused(canned_pause(self.launch.program))

    def stop(self) -> None:
        self.stopped = True
        with self._lock:
            self._state.status = "exited"
            self._state.pause = None
            self._state.exit_code = 0
        self._on_change()

    def _send_resume(self, action: str) -> None:
        self.sent.append(("resume", action))
        self._set_running()

    def _send_pause(self) -> None:
        self.sent.append(("pause", None))
        self._set_paused(canned_pause(self.launch.program))

    def _send_breakpoints(self, breakpoints: Sequence[Breakpoint]) -> None:
        self.sent.append(("breakpoints", [(item.file, item.line) for item in breakpoints]))

    def _close_channel(self) -> None:
        self.sent.append(("close", None))

    def expand(self, ref: int) -> list[Variable]:
        self._require_paused()
        return list(CHILDREN.get(ref, ()))

    def evaluate(self, frame_id: int, expression: str) -> Variable:
        self._require_paused()
        if expression == "boom":
            raise DebugError("eval_failed", "NameError: name 'boom' is not defined")
        return Variable(expression, "int", "42")

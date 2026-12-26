"""What a debug session looks like to the rest of the app.

One shape for every runtime: a paused program is a list of frames, each frame
has named scopes, each scope has variables. A variable whose ``ref`` is not 0
has children that ``DebugSession.expand`` reads while the program is paused.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

#: Scope names are data, not prose: the UI translates them.
SCOPE_NAMES = ("local", "module", "closure", "block")

#: Why a program is paused.
PAUSE_REASONS = ("breakpoint", "exception", "step", "pause")


class DebugError(RuntimeError):
    """A debug request that cannot be done; ``code`` tells the UI which follow-up to offer."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class Breakpoint:
    file: str
    line: int
    condition: str = ""
    #: None until the runtime answered; False when it could not place the breakpoint.
    verified: bool | None = None
    message: str = ""


@dataclass(frozen=True, slots=True)
class Variable:
    name: str
    type: str
    value: str
    #: "data", "function", "class" or "module".
    kind: str = "data"
    ref: int = 0


@dataclass(frozen=True, slots=True)
class Scope:
    name: str
    variables: tuple[Variable, ...] = ()
    #: Variables left out because the scope holds more than the limit.
    more: int = 0


@dataclass(frozen=True, slots=True)
class Frame:
    id: int
    name: str
    file: str
    line: int
    scopes: tuple[Scope, ...] = ()


@dataclass(frozen=True, slots=True)
class Pause:
    reason: str
    frames: tuple[Frame, ...]
    thread: str = ""
    more_frames: int = 0
    exception_type: str = ""
    exception_message: str = ""


@dataclass(frozen=True, slots=True)
class Launch:
    """One program to debug."""

    #: Absolute path of the file, or the module name when ``module`` is set.
    program: str
    cwd: Path
    args: tuple[str, ...] = ()
    module: bool = False
    #: The interpreter the person chose; empty means the app looks for one.
    runtime: str = ""
    #: Short name shown in lists and sent to agents.
    label: str = ""


@dataclass(frozen=True, slots=True)
class OutputLine:
    stream: str
    text: str


@dataclass(slots=True)
class SessionState:
    """The changing part of a session, read and written under the session's lock."""

    status: str = "starting"
    pause: Pause | None = None
    #: Counts the pauses, so two stops on the same line can be told apart.
    pause_seq: int = 0
    exit_code: int | None = None
    #: The person ended it: the exit code is then the system's, not the program's.
    stopped: bool = False
    error: str = ""
    runtime: str = ""
    breakpoints: tuple[Breakpoint, ...] = ()
    output: list[OutputLine] = field(default_factory=list)
    output_dropped: int = 0

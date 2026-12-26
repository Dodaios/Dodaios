"""Turn a paused debug session into the text a coding agent receives.

The text is plain Markdown-like prose, so it reaches every coding-agent runner
the same way: inside the message. It is a snapshot: the values are read when
the person attaches the session, not when the agent reads them.

A value whose name looks like a credential is left out. The debugger panel
shows the person their own values; an agent's provider must not receive them.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from loguru import logger

from dodaios.agentic_ide.debugging.manager import display_path
from dodaios.agentic_ide.debugging.model import DebugError, Frame, Pause, Scope, Variable
from dodaios.agentic_ide.debugging.session import DebugSession

HEADER = "[Debug Session]"
MAX_TEXT_CHARS = 14_000
#: Frames whose variables are written out; the rest appear in the call stack only.
MAX_DETAILED_FRAMES = 4
MAX_VARIABLES_PER_SCOPE = 40
#: Variables of the innermost frame whose children are read and written out.
MAX_EXPANDED = 12
MAX_CHILDREN = 16
MAX_OUTPUT_LINES = 30
SOURCE_CONTEXT_LINES = 3
MAX_SOURCE_BYTES = 2_000_000

HIDDEN = "<hidden: the name looks like a credential>"
HIDDEN_INSIDE = "<hidden: a name inside looks like a credential>"
#: Types whose text is the value itself, not a listing of named parts.
_PLAIN_TYPES = frozenset(
    {"str", "bytes", "int", "float", "bool", "NoneType", "complex"}
    | {"string", "number", "boolean", "bigint", "null", "undefined", "symbol"}
)
_CREDENTIAL = re.compile(
    r"api[_-]?key|secret|token|passw|passphrase|credential|private[_-]?key|authorization|cookie",
    re.IGNORECASE,
)
_REASONS = {
    "breakpoint": "paused at a breakpoint",
    "exception": "paused on an exception that nothing caught",
    "step": "paused after a step",
    "pause": "paused by the person",
}
#: What Node passes to every CommonJS file; never the cause of a bug in the person's code.
_WRAPPER_NAMES = frozenset({"exports", "require", "module", "__filename", "__dirname"})
_SCOPE_TITLES = {
    "local": "Local variables",
    "module": "Module variables",
    "closure": "Closure variables",
    "block": "Block variables",
}


def looks_like_credential(name: str) -> bool:
    return bool(_CREDENTIAL.search(name))


def _value(item: Variable) -> str:
    if looks_like_credential(item.name):
        return HIDDEN
    # The text of a dictionary or an object repeats what is inside it: one
    # credential name in there and the whole value stays here.
    if item.type not in _PLAIN_TYPES and _CREDENTIAL.search(item.value):
        return HIDDEN_INSIDE
    return item.value


def _line(item: Variable, indent: str = "") -> str:
    kind = f": {item.type}" if item.type else ""
    return f"{indent}- {item.name}{kind} = {_value(item)}"


def _children(session: DebugSession, item: Variable, indent: str) -> list[str]:
    """One level below ``item``, read from the paused program."""
    if not item.ref or looks_like_credential(item.name):
        return []
    try:
        children = session.expand(item.ref)
    except DebugError as exc:
        logger.debug("debug context: {} could not be expanded: {}", item.name, exc)
        return []
    lines = [_line(child, indent) for child in children[:MAX_CHILDREN]]
    if len(children) > MAX_CHILDREN:
        lines.append(f"{indent}- ... {len(children) - MAX_CHILDREN} more")
    return lines


def _scope_lines(session: DebugSession, scope: Scope, expand: int) -> list[str]:
    """A scope's data variables; the first ``expand`` of them with their children."""
    noise = _WRAPPER_NAMES if session.language == "node" else frozenset()
    shown = [item for item in scope.variables if item.kind == "data" and item.name not in noise]
    if not shown:
        return []
    lines = []
    for item in shown[:MAX_VARIABLES_PER_SCOPE]:
        lines.append(_line(item))
        if expand > 0 and item.ref:
            lines.extend(_children(session, item, "  "))
            expand -= 1
    hidden = sum(1 for item in scope.variables if item.kind != "data")
    left_out = scope.more + max(0, len(shown) - MAX_VARIABLES_PER_SCOPE)
    if left_out:
        lines.append(f"- ... {left_out} more")
    if hidden:
        lines.append(f"- (not listed: {hidden} functions, classes and modules)")
    return lines


def _source(file: str, line: int) -> list[str]:
    """The lines around ``line``, with the paused line marked."""
    path = Path(file)
    try:
        if not path.is_file() or path.stat().st_size > MAX_SOURCE_BYTES:
            return []
        rows = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as exc:
        logger.debug("debug context: {} could not be read: {}", file, exc)
        return []
    first = max(1, line - SOURCE_CONTEXT_LINES)
    last = min(len(rows), line + SOURCE_CONTEXT_LINES)
    return [
        f"{'>' if number == line else ' '} {number:>5} | {rows[number - 1]}"
        for number in range(first, last + 1)
    ]


def _place(session: DebugSession, frame: Frame) -> str:
    return f"{display_path(session.root, frame.file)}:{frame.line}"


def _heading(session: DebugSession, pause: Pause) -> list[str]:
    state = session.state()
    runtime = f" ({state.runtime})" if state.runtime else ""
    lines = [
        HEADER,
        "The person attached the state of their paused debugger. The values are a snapshot.",
        f"Program: {session.launch.label}{runtime}, {_REASONS.get(pause.reason, 'paused')}.",
    ]
    if pause.exception_type or pause.exception_message:
        lines.append(f"Exception: {pause.exception_type}: {pause.exception_message}".rstrip(": "))
    return lines


def _frame_block(session: DebugSession, frame: Frame, number: int, expand: int) -> list[str]:
    lines = ["", f"Frame {number}: {frame.name} ({_place(session, frame)})"]
    lines.extend(_source(frame.file, frame.line))
    for scope in frame.scopes:
        rows = _scope_lines(session, scope, expand)
        if rows:
            lines.append(f"{_SCOPE_TITLES.get(scope.name, scope.name)}:")
            lines.extend(rows)
            expand = 0
    return lines


def _session_text(session: DebugSession, pause: Pause) -> list[str]:
    lines = _heading(session, pause)
    lines.extend(["", "Call stack (innermost first):"])
    for number, frame in enumerate(pause.frames, start=1):
        lines.append(f"{number}. {frame.name} - {_place(session, frame)}")
    if pause.more_frames:
        lines.append(f"... {pause.more_frames} more frames")
    for number, frame in enumerate(pause.frames[:MAX_DETAILED_FRAMES], start=1):
        lines.extend(_frame_block(session, frame, number, MAX_EXPANDED if number == 1 else 0))
    state = session.state()
    if state.breakpoints:
        lines.extend(["", "Breakpoints:"])
        for item in state.breakpoints:
            condition = f" when {item.condition}" if item.condition else ""
            lines.append(f"- {display_path(session.root, item.file)}:{item.line}{condition}")
    if state.output:
        lines.extend(["", "Program output (last lines):"])
        lines.extend(f"  {row.text}" for row in state.output[-MAX_OUTPUT_LINES:])
    return lines


def _frame_of(pause: Pause, selection: dict[str, Any]) -> Frame:
    index = int(selection.get("frame") or 0)
    for frame in pause.frames:
        if frame.id == index:
            return frame
    raise DebugError("bad_request", "That frame is not on the stack any more.")


def _scope_of(frame: Frame, selection: dict[str, Any]) -> Scope:
    index = int(selection.get("scope") or 0)
    if not 0 <= index < len(frame.scopes):
        raise DebugError("bad_request", "That scope is not in the frame any more.")
    return frame.scopes[index]


def _variable_text(session: DebugSession, item: Variable) -> list[str]:
    lines = [_line(item)]
    lines.extend(_children(session, item, "  "))
    return lines


def _clip(lines: Sequence[str]) -> str:
    text = "\n".join(lines)
    if len(text) <= MAX_TEXT_CHARS:
        return text
    return text[:MAX_TEXT_CHARS].rstrip() + "\n... (the rest was cut to keep the message short)"


def build_context(session: DebugSession, selection: dict[str, Any]) -> dict[str, Any]:
    """The text for one attachment, and what the composer names it.

    ``selection["kind"]`` is ``session`` (everything), ``scope`` (one frame's
    variables), ``variable`` (one variable with its children) or ``expression``
    (a value the person asks for).
    """
    state = session.state()
    pause = state.pause
    if state.status != "paused" or pause is None:
        raise DebugError("not_paused", "The program is not paused.")
    kind = str(selection.get("kind") or "session")
    label: dict[str, Any] = {"program": session.launch.label, "kind": kind, "reason": pause.reason}
    if kind == "session":
        return {"text": _clip(_session_text(session, pause)), "label": label}

    frame = _frame_of(pause, selection)
    lines = _heading(session, pause)
    lines.extend(["", f"Frame: {frame.name} ({_place(session, frame)})"])
    lines.extend(_source(frame.file, frame.line))
    if kind == "scope":
        scope = _scope_of(frame, selection)
        label.update(name=frame.name, scope=scope.name)
        lines.append(f"{_SCOPE_TITLES.get(scope.name, scope.name)}:")
        lines.extend(_scope_lines(session, scope, MAX_EXPANDED))
    elif kind == "variable":
        scope = _scope_of(frame, selection)
        wanted = str(selection.get("name") or "")
        found = next((item for item in scope.variables if item.name == wanted), None)
        if found is None:
            raise DebugError("bad_request", f"{wanted} is not in that scope any more.")
        label.update(name=found.name)
        lines.append("Variable:")
        lines.extend(_variable_text(session, found))
    elif kind == "expression":
        expression = str(selection.get("expression") or "").strip()
        if not expression:
            raise DebugError("bad_request", "Type an expression to attach.")
        label.update(name=expression)
        lines.append("Expression:")
        lines.extend(_variable_text(session, session.evaluate(frame.id, expression)))
    else:
        raise DebugError("bad_request", f"Unknown kind of debug data: {kind}")
    return {"text": _clip(lines), "label": label}

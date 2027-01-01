"""Incremental parser for Pilot model output (BL-010 T09).

Pilot streams one JSON object per line, each shaped like one step of the
``computer`` tool, and this parser turns every complete line into the same
:class:`~dodaios.cu.direct.Step` the direct computer already executes. Parsing
is not permission: dispatch, approval and verification stay with the existing
computer-use path. The model output is untrusted, so any malformed line ends
the stream, and errors never echo its text.

After the first step that can change the screen, the rest of that response is
dropped: it was planned against a screen that no longer exists, and the next
step must be asked for against a fresh observation.
"""

from __future__ import annotations

import json
from typing import Any

from dodaios.cu.direct import ACTIONS, MAX_STEPS_PER_CALL, Step, StepError, parse_steps

MAX_LINE = 4096
#: Non-mutating lines (screenshot, wait) one response may hold before its mutation.
MAX_OBSERVATIONS = MAX_STEPS_PER_CALL
FINISH = "finish"
_OBSERVE = frozenset({"screenshot", "wait"})
_FIELDS = frozenset(
    {"action", "x", "y", "to_x", "to_y", "text", "keys", "direction", "amount", "seconds"}
)


class PilotProtocolError(ValueError):
    """The model stream is invalid; nothing from it may run."""


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise PilotProtocolError("duplicate_field")
        result[key] = value
    return result


def _no_constant(_name: str) -> None:
    raise PilotProtocolError("invalid_number")


class PilotStream:
    """One parser per model response. An invalid line makes it terminal."""

    def __init__(self, allowed: frozenset[str] = frozenset(ACTIONS)) -> None:
        if not allowed <= frozenset(ACTIONS):
            raise ValueError("the Pilot allowlist can only narrow the computer-use actions")
        self._allowed = allowed
        self._buffer = bytearray()
        self._observations = 0
        self._failed = False
        self.finished = False
        self.mutated = False

    def feed(self, chunk: bytes) -> list[Step]:
        if self._failed or self.finished:
            raise PilotProtocolError("stream_closed")
        steps: list[Step] = []
        try:
            for byte in chunk:
                if self.mutated:
                    break
                if self.finished:
                    raise PilotProtocolError("stream_closed")
                if byte != 0x0A:
                    if len(self._buffer) >= MAX_LINE:
                        raise PilotProtocolError("line_size")
                    self._buffer.append(byte)
                    continue
                step = self._parse(bytes(self._buffer))
                self._buffer.clear()
                if step is None:
                    self.finished = True
                    continue
                if step.action in _OBSERVE:
                    if self._observations >= MAX_OBSERVATIONS:
                        raise PilotProtocolError("observation_limit")
                    self._observations += 1
                else:
                    self.mutated = True
                steps.append(step)
        except PilotProtocolError:
            self._failed = True
            self._buffer.clear()
            raise
        if self.mutated:
            self._buffer.clear()
        return steps

    def finish(self) -> None:
        """End of the response: a partial last line is an error unless a mutation ended it."""
        if self._failed or (self._buffer and not self.mutated):
            self._failed = True
            self._buffer.clear()
            raise PilotProtocolError("incomplete_stream")
        self.finished = True

    def _parse(self, raw: bytes) -> Step | None:
        if not raw:
            raise PilotProtocolError("empty_line")
        try:
            item = json.loads(
                raw.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_no_constant
            )
        except (UnicodeError, ValueError, RecursionError):
            raise PilotProtocolError("invalid_json") from None
        if not isinstance(item, dict) or not set(item) <= _FIELDS:
            raise PilotProtocolError("invalid_envelope")
        if item.get("action") == FINISH and set(item) == {"action"}:
            return None
        if item.get("action") not in self._allowed:
            raise PilotProtocolError("action_not_allowed")
        try:
            (step,) = parse_steps({"steps": [item]})
        except StepError:
            raise PilotProtocolError("invalid_step") from None
        return step

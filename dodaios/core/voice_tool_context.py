"""Which voice call owns the current tool execution."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

# Inherited by the tasks handling this call, never by a concurrent typed turn.
voice_tool_session: ContextVar[str] = ContextVar("voice_tool_session", default="")


@contextmanager
def voice_tool_scope(call_id: str) -> Iterator[None]:
    token = voice_tool_session.set(call_id)
    try:
        yield
    finally:
        voice_tool_session.reset(token)

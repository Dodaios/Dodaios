"""Which voice call owns the current tool execution."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

# Inherited by the tasks handling this call, never by a concurrent typed turn.
voice_tool_session: ContextVar[str] = ContextVar("voice_tool_session", default="")
# The person's spoken words behind the current voice tool execution, when known.
voice_tool_request: ContextVar[str] = ContextVar("voice_tool_request", default="")


@contextmanager
def voice_tool_scope(call_id: str, *, request: str = "") -> Iterator[None]:
    session_token = voice_tool_session.set(call_id)
    request_token = voice_tool_request.set(request) if request else None
    try:
        yield
    finally:
        if request_token is not None:
            voice_tool_request.reset(request_token)
        voice_tool_session.reset(session_token)

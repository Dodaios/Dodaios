"""The mark on a request that one of the app's own tools makes in-process.

The server builds an ASGI scope from the wire, so a request from outside cannot carry the
mark. ``dodaios.ui.web.society_caller`` reads it when it decides who calls.
"""

from __future__ import annotations

from contextvars import ContextVar
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from starlette.types import ASGIApp, Receive, Scope, Send

__all__ = ["ASSISTANT", "BY_AGENT", "FIXED", "MARK", "UNNAMED_CLIENT", "from_a_tool"]

MARK: Final = "dodaios.app_call"
#: The model chose the route (``run-app-action``, an app command).
ASSISTANT: Final = "assistant"
#: The tool only calls its own routes; the tool rules decided that it may run.
FIXED: Final = "fixed"

#: Set while a client of the tool server that names no chat has a tool run: its calls
#: count as made from outside.
UNNAMED_CLIENT: ContextVar[bool] = ContextVar("dodaios.app_call.unnamed_client", default=False)

#: Set while the app answers a request that an agent makes, through a tool or the assistant's
#: command line: what only the person decides (a thread's access) is not decided there.
BY_AGENT: ContextVar[bool] = ContextVar("dodaios.app_call.by_agent", default=False)


def from_a_tool(app: ASGIApp, *, fixed: bool = False) -> ASGIApp:
    """``app`` as a tool of its own calls it in-process."""
    if UNNAMED_CLIENT.get():
        return app
    mark = FIXED if fixed else ASSISTANT

    async def call(scope: Scope, receive: Receive, send: Send) -> None:
        token = BY_AGENT.set(True)
        try:
            await app({**scope, MARK: mark}, receive, send)
        finally:
            BY_AGENT.reset(token)

    return call

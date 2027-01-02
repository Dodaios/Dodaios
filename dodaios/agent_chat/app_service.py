"""The one agent-chat service of an app, built on first use from ``app.state``.

Building the service carries on the thread turns the turn host kept running
across a restart (``AgentChatService._seal_orphaned_turns``). Two services
built side by side both attach to those turns: the host hands each turn to
the later one, and the earlier one forgets it was running. When the earlier
one is the service the window talks to, a message typed while the agent works
no longer waits in the queue; it starts a second turn at once beside the one
that still runs (2026-11-14). So every builder goes through
:func:`service_from_state`, which builds under one lock.
"""

from __future__ import annotations

import logging
import threading
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from dodaios.agent_chat.service import AgentChatService

log = logging.getLogger(__name__)

# Sync HTTP routes run in worker threads, while boot, WebSockets and the
# agents' MCP tools use the event loop or threads of their own.
BUILD_LOCK = threading.Lock()


def service_from_state(state: Any) -> AgentChatService | None:
    """The service on ``state.agent_chat``, built once from ``state.agent_chat_factory``.

    ``None`` when the app has no factory or the build failed (the reason is in
    the log).
    """
    svc = getattr(state, "agent_chat", None)
    if svc is not None:
        return svc
    if getattr(state, "agent_chat_factory", None) is not None:
        # Resolve the app's loop while NOT holding the lock: from a worker
        # thread this waits for the loop, and the loop may itself be waiting
        # for the lock in an async route — a deadlock that froze every route.
        from dodaios.agent_chat.service import remember_app_loop

        remember_app_loop()
    with BUILD_LOCK:
        svc = getattr(state, "agent_chat", None)
        if svc is not None:
            return svc
        factory = getattr(state, "agent_chat_factory", None)
        if factory is None:
            return None
        try:
            svc = factory()
        except Exception as exc:  # noqa: BLE001 — callers answer "unavailable"; the reason is logged
            log.warning("agent chat: service could not be built: %s", exc)
            return None
        state.agent_chat = svc
        return svc


def current_voice_history() -> list[Any]:
    """What a call starts from when no page bound a chat first.

    A wake word, a hotkey or the bar can start the first call after an app
    start, before any page called ``bind_voice_chat``. That call still belongs
    to the lead's one conversation. Empty without a running app. Blocking
    (SQLite): call it off the event loop.
    """
    from dodaios.core.runtime_refs import get_web_app

    app = get_web_app()
    svc = service_from_state(app.state) if app is not None else None
    return svc.voice_chat_history() if svc is not None else []


def current_voice_language(reply_language: object = None) -> str:
    """The language of the conversation a call continues, from the person's own words.

    ``""`` when nothing says so, and without a running app. For a call that
    speaks before the person did. Blocking (SQLite): call it off the event loop.
    """
    from dodaios.core.runtime_refs import get_web_app

    app = get_web_app()
    svc = service_from_state(app.state) if app is not None else None
    return svc.voice_chat_language(reply_language) if svc is not None else ""

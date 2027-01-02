"""Bind app actions to a coding thread turn card."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from dodaios.agent_chat import app_tools
from dodaios.agent_chat.approval_bridge import approval_ref
from dodaios.agent_chat.tool_context import register_turn, unregister_turn


@contextmanager
def app_actions_bound(
    handle: Any, runner: str, bridge: Any | None, always_allowed: set[str]
) -> Iterator[None]:
    """Give a coding thread's turn the app actions, answered by this thread's card.

    One step on purpose: a CLI that named its chat while no card was armed would
    wait ten minutes for an answer nobody can give, and one that did not name it
    would fall under the app-wide default, which asks nobody. No effect on a turn
    that may not have them (:func:`app_tools.thread_of`).
    """
    from dodaios.agent_chat.runner_cli.turn import _arm_approval_bridge

    thread = app_tools.thread_of(handle)
    if not thread or bridge is None:
        yield
        return
    context = register_turn(thread)
    _arm_approval_bridge(bridge, approval_ref(thread), runner, handle, always_allowed)
    token = app_tools.bind(thread)
    try:
        yield
    finally:
        app_tools.unbind(token)
        bridge.disarm(approval_ref(thread))
        unregister_turn(thread, context)


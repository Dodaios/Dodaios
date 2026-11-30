"""Agents whose CLI is found by their own resolver, never by a binary alias."""

from __future__ import annotations

from collections.abc import Callable


def official_resolver(agent: str) -> Callable[[], str | None] | None:
    """The agent's own binary lookup, or None for a plain PATH search."""
    if agent == "cursor":
        from dodaios.workspace.cursor_cli import resolve_cursor_binary

        return resolve_cursor_binary
    if agent == "devin":
        from dodaios.workspace.devin_cli import resolve_devin_binary

        return resolve_devin_binary
    return None

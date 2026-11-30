"""The earlier conversation a live call starts from."""

from __future__ import annotations

import logging
from typing import Any

log = logging.getLogger(__name__)


def call_history(brain: Any) -> list[dict[str, Any]]:
    """``brain``'s voice history as fragments for ``recovery.seed_messages``.

    The conversation summary is marked, so a longer tail never drops it.
    Blocking (SQLite): call it off the event loop.
    """
    take = getattr(brain, "take_voice_history_seed", None)
    if not callable(take):
        return []
    from dodaios.agent_chat.lead import VOICE_SUMMARY_HEADER

    history: list[dict[str, Any]] = []
    for message in take():
        if message.role not in {"user", "assistant"} or not message.content:
            continue
        text = str(message.content)
        entry: dict[str, Any] = {"role": message.role, "delta": text}
        if text.startswith(VOICE_SUMMARY_HEADER):
            entry["summary"] = True
        history.append(entry)
    # The size only, never the words: whether a call knew the chat could not
    # be read from the log (2026-11-30).
    log.info(
        "Live call starts with %d earlier messages (%d characters).",
        len(history),
        sum(len(entry["delta"]) for entry in history),
    )
    return history

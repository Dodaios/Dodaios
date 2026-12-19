"""The memory lines a prompt actually carried for one message.

Per-message recall adds a block headed ``## Possibly relevant memories``
(``runtime.turn_block``). The chat shows those lines under the message they
belonged to. They are read out of the prompt text that was handed to the
model, never looked up again, so a later change of ``recall.min_score`` cannot
rewrite what an earlier message shows, and a line that was not in the prompt
is never shown.

A watcher is optional. Voice turns and every other caller that does not open
one are unchanged: :func:`record_sent_prompt` returns without doing anything.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from contextvars import ContextVar, Token
from dataclasses import dataclass

log = logging.getLogger(__name__)

#: The heading of the per-message block. The always-on profile uses another.
HEADER = "## Possibly relevant memories (looked up for this message)"

_WATCH: ContextVar[_Watch | None] = ContextVar("sent_memory_watch", default=None)


@dataclass
class _Watch:
    """One listener for the prompt a turn is about to send."""

    source: str
    on_lines: Callable[[tuple[str, ...]], None]
    lines: tuple[str, ...] = ()
    seen: bool = False


def lines_attached(*parts: str) -> tuple[str, ...]:
    """Bullet lines of every per-message recall block in ``parts``, in order.

    A block runs from :data:`HEADER` to the next blank line, which is how the
    prompt joins sections. The heading and the instruction sentence under it
    are not memory lines. The same line twice in one prompt is kept once:
    the person is shown which memories went in, not how many copies.
    """
    found: list[str] = []
    seen: set[str] = set()
    for part in parts:
        if not part:
            continue
        start = 0
        while True:
            at = part.find(HEADER, start)
            if at < 0:
                break
            body = part[at + len(HEADER) :]
            chunk, _sep, _rest = body.partition("\n\n")
            for line in chunk.splitlines():
                if line.startswith("- ") and line not in seen:
                    seen.add(line)
                    found.append(line)
            start = at + len(HEADER)
    return tuple(found)


def watch_sent_memories(
    source: str, on_lines: Callable[[tuple[str, ...]], None]
) -> Token[_Watch | None]:
    """Listen for prompts recorded with ``source``.

    Close the returned token with :func:`close_sent_memories`.
    """
    return _WATCH.set(_Watch(source, on_lines))


def close_sent_memories(token: Token[_Watch | None]) -> None:
    """Stop listening. Safe to call once, with the token :func:`watch_sent_memories` returned."""
    _WATCH.reset(token)


def record_sent_prompt(*parts: str, source: str) -> None:
    """Note the memory lines in ``parts`` when a watcher for ``source`` is open.

    The first note, and any later note whose lines differ, is reported. A
    prompt with no recall block reports an empty tuple: recall ran and nothing
    was attached. No watcher, or a watcher for another source, is a no-op.
    Never raises: noting what was sent must not change the turn.
    """
    watch = _WATCH.get()
    if watch is None or watch.source != source:
        return
    try:
        lines = lines_attached(*parts)
    except Exception:  # noqa: BLE001  # broad-except: a receipt must never break the turn
        log.debug("attached memories: could not read the prompt", exc_info=True)
        return
    if watch.seen and watch.lines == lines:
        return
    watch.lines = lines
    watch.seen = True
    try:
        watch.on_lines(lines)
    except Exception:  # noqa: BLE001  # broad-except: the listener is a receipt, not the turn
        log.debug("attached memories: listener failed", exc_info=True)


__all__ = [
    "HEADER",
    "close_sent_memories",
    "lines_attached",
    "record_sent_prompt",
    "watch_sent_memories",
]

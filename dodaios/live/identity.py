"""The standing text a live call starts from: identity, instructions, memory.

Built once per call by every live session (GPT-Live, the ChatGPT-subscription
transport and the native Gemini/local/Grok sessions). Each part degrades to
``""`` on a fault so a broken file never blocks a call.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

log = logging.getLogger(__name__)
_RECALL_BUDGET_S = 0.15


def _identity(config: Any, *, include_memory: bool = True, compact: bool = False) -> str:
    """Who the assistant is (wake-word name + SOUL.md) and what it remembers.

    On an identity fault, falls back to ``""`` for the identity block alone so
    standing instructions, memory and initiative still load.
    """
    try:
        from dodaios.brain.identity import identity_block

        # maintain: the live tool set holds update_soul, so the call itself
        # keeps SOUL.md current (no separate review call for the character).
        identity = identity_block(config, maintain=True, compact=compact)
    except Exception:  # noqa: BLE001  # broad-except: never block a call on the identity block
        log.warning("live voice: identity block unavailable", exc_info=True)
        identity = ""
    memory = _memory(compact=compact) if include_memory else ""
    assembled = (
        identity
        + _instructions(config, compact=compact)
        + memory
        + _initiative(config, compact=compact)
    )
    return assembled if identity else assembled.lstrip("\n")


live_identity = _identity


def _initiative(config: Any, *, compact: bool = False) -> str:
    """The initiative rule and the dated plans it may draw on; ``""`` on a fault.

    A call is short-lived, so the dated plans are read once at its start like
    the notebooks above (``dodaios.brain.proactivity``).
    """
    try:
        from dodaios.brain import proactivity

        level = proactivity.current_level(config)
        blocks = [
            proactivity.directive(level, compact=compact),
            proactivity.upcoming_block(level, compact=compact),
        ]
    except Exception:  # noqa: BLE001  # broad-except: never block a call on the initiative rule
        log.warning("live voice: initiative rule unavailable", exc_info=True)
        return ""
    return "".join("\n\n" + block for block in blocks if block)


#: Same cap as the realtime engines' preferences block: a pathological file
#: must never bloat the session instructions.
_INSTRUCTIONS_MAX_CHARS = 64_000
#: Compact standing-instructions cap for providers declaring ``prefers_compact_instructions``.
_INSTRUCTIONS_MAX_CHARS_COMPACT = 4_000


def _instructions(config: Any, *, compact: bool = False) -> str:
    """The user's standing instructions (``<Name>.md``); ``""`` on a fault.

    The typed brain and the realtime engines already honour this file; a
    GPT-Live call did not, so the model could neither follow it nor say what
    was in it when asked (2026-10-02).
    """
    try:
        from dodaios.brain.agent_instructions import render_for_prompt

        cap = _INSTRUCTIONS_MAX_CHARS_COMPACT if compact else _INSTRUCTIONS_MAX_CHARS
        block = render_for_prompt(config, max_chars=cap)
    except Exception:  # noqa: BLE001  # broad-except: never block a call on the instructions file
        log.warning("live voice: standing instructions unavailable", exc_info=True)
        return ""
    return "\n\n" + block if block else ""


def _memory(*, compact: bool = False) -> str:
    """The remember directive and Jarvis' notebooks; ``""`` on a fault.

    A GPT-Live call sees what earlier calls and chats saved to MEMORY.md and
    USER.md, and saves a new "remember this" while the call runs (through
    the remember tool) instead of only after it ends.
    """
    try:
        from dodaios.memory.learning.notebook import memory_block

        block = memory_block(compact=compact)
    except Exception:  # noqa: BLE001  # broad-except: never block a call on the notebooks
        log.warning("live voice: memory notebooks unavailable", exc_info=True)
        return ""
    return "\n\n" + block if block else ""


async def recall_memory(text: str, *, compact: bool = False) -> str:
    """Bound a local lookup before a live model deliberately starts a reply."""
    if not text.strip():
        return ""
    from dodaios.memory.vault.runtime import turn_block

    try:
        return await asyncio.wait_for(
            asyncio.to_thread(turn_block, text, compact=compact), timeout=_RECALL_BUDGET_S,
        )
    except TimeoutError:
        log.info("live voice: memory recall skipped (over 150 ms)")
        return ""


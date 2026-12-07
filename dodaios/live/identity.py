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


def identity_parts(config: Any) -> tuple[str, str, str]:
    """Load identity with memory, identity without memory, and memory in one disk pass."""
    try:
        from dodaios.brain.identity import identity_block

        # maintain: the live tool set holds update_soul, so the call itself
        # keeps SOUL.md current (no separate review call for the character).
        identity = identity_block(config, maintain=True)
    except Exception:  # noqa: BLE001  # broad-except: never block a call on the identity block
        log.warning("live voice: identity block unavailable", exc_info=True)
        return "", "", _memory()
    instructions = _instructions(config)
    memory = _memory()
    initiative = _initiative(config)
    return (
        identity + instructions + memory + initiative,
        identity + instructions + initiative,
        memory,
    )


def _identity(config: Any, *, include_memory: bool = True) -> str:
    """Who the assistant is (wake-word name + SOUL.md) and what it remembers.

    ``""`` on an identity fault makes the session config fall back to the
    nameless directive, so an identity fault never blocks a call.
    """
    try:
        from dodaios.brain.identity import identity_block

        # maintain: the live tool set holds update_soul, so the call itself
        # keeps SOUL.md current (no separate review call for the character).
        identity = identity_block(config, maintain=True)
    except Exception:  # noqa: BLE001  # broad-except: never block a call on the identity block
        log.warning("live voice: identity block unavailable", exc_info=True)
        return ""
    memory = _memory() if include_memory else ""
    return identity + _instructions(config) + memory + _initiative(config)


live_identity = _identity


def _initiative(config: Any) -> str:
    """The initiative rule and the dated plans it may draw on; ``""`` on a fault.

    A call is short-lived, so the dated plans are read once at its start like
    the notebooks above (``dodaios.brain.proactivity``).
    """
    try:
        from dodaios.brain import proactivity

        level = proactivity.current_level(config)
        blocks = [proactivity.directive(level), proactivity.upcoming_block(level)]
    except Exception:  # noqa: BLE001  # broad-except: never block a call on the initiative rule
        log.warning("live voice: initiative rule unavailable", exc_info=True)
        return ""
    return "".join("\n\n" + block for block in blocks if block)


#: Same cap as the realtime engines' preferences block: a pathological file
#: must never bloat the session instructions.
_INSTRUCTIONS_MAX_CHARS = 64_000


def _instructions(config: Any) -> str:
    """The user's standing instructions (``<Name>.md``); ``""`` on a fault.

    The typed brain and the realtime engines already honour this file; a
    GPT-Live call did not, so the model could neither follow it nor say what
    was in it when asked (2026-10-02).
    """
    try:
        from dodaios.brain.agent_instructions import render_for_prompt

        block = render_for_prompt(config, max_chars=_INSTRUCTIONS_MAX_CHARS)
    except Exception:  # noqa: BLE001  # broad-except: never block a call on the instructions file
        log.warning("live voice: standing instructions unavailable", exc_info=True)
        return ""
    return "\n\n" + block if block else ""


def _memory() -> str:
    """The remember directive and Jarvis' notebooks; ``""`` on a fault.

    A GPT-Live call sees what earlier calls and chats saved to MEMORY.md and
    USER.md, and saves a new "remember this" while the call runs (through
    the remember tool) instead of only after it ends.
    """
    try:
        from dodaios.memory.learning.notebook import memory_block

        block = memory_block()
    except Exception:  # noqa: BLE001  # broad-except: never block a call on the notebooks
        log.warning("live voice: memory notebooks unavailable", exc_info=True)
        return ""
    return "\n\n" + block if block else ""


def skills_directive(*, compact: bool = False) -> str:
    """The installed-skill roster for live calls; ``""`` when unavailable."""
    try:
        from dodaios.skills.prompt_injection import render_realtime_skills_directive
        from dodaios.skills.skill_context import try_get_skill_context

        ctx = try_get_skill_context()
        if ctx is None:
            return ""
        return render_realtime_skills_directive(ctx.registry, compact=compact)
    except Exception:  # noqa: BLE001  # broad-except: skills roster is optional and must not block a live call
        log.warning("live voice: skills roster unavailable", exc_info=True)
        return ""


def matched_skill_hint(text: str, *, language: str = "auto") -> str:
    """Concise skill-routing hint when an utterance matches an active skill."""
    query = (text or "").strip()
    if not query:
        return ""
    try:
        from dodaios.skills.explicit_request import resolve_explicit_skill_request
        from dodaios.skills.match_eval import BAND_FIRE, BAND_NARROW, evaluate_match
        from dodaios.skills.skill_context import try_get_skill_context

        ctx = try_get_skill_context()
        if ctx is None:
            return ""
        explicit = resolve_explicit_skill_request(query, ctx.registry)
        if explicit is not None:
            skill, _ = explicit
            skill_name = str(getattr(skill, "name", "") or "").strip()
            if skill_name:
                return (
                    f"[Matched skill: {skill_name}] Load and follow this skill first "
                    f"by calling jarvis_run_skill (or run-skill) with skill_name={skill_name!r}."
                )
        decision = evaluate_match(ctx.registry, query, lang=language, limit=3)
        if decision.band in {BAND_FIRE, BAND_NARROW} and decision.top is not None:
            skill_name = str(decision.top.skill_name or "").strip()
            if skill_name:
                return (
                    f"[Matched skill: {skill_name}] If the request asks for this workflow, "
                    f"call jarvis_run_skill (or run-skill) with skill_name={skill_name!r}."
                )
    except Exception:  # noqa: BLE001  # broad-except: matched skill hint is advisory and must not break a turn
        log.debug("live voice: matched skill hint unavailable", exc_info=True)
    return ""


async def recall_memory(text: str) -> str:
    """Bound a local lookup before a live model deliberately starts a reply."""
    if not text.strip():
        return ""
    from dodaios.memory.vault.runtime import turn_block

    try:
        return await asyncio.wait_for(
            asyncio.to_thread(turn_block, text), timeout=_RECALL_BUDGET_S,
        )
    except TimeoutError:
        log.info("live voice: memory recall skipped (over 150 ms)")
        return ""


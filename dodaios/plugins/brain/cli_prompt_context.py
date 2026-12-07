"""Shared context extraction for subscription-CLI brain prompts.

Codex and Antigravity flatten an assistant turn into one plain prompt for an
official CLI. They intentionally do not forward the full router system prompt:
that prompt is large, tool-heavy, and misleading for read-only conversational
CLI calls. User standing instructions are different: they are the agent-instructions
file and must still reach the answering model. So is what the assistant remembers
from earlier conversations (the memory vault and its notebooks): without it, a
switch to a subscription brain left the model guessing about its own past work.
"""
from __future__ import annotations

_PREF_START = "USER PREFERENCES & STANDING INSTRUCTIONS"
_PREF_END = "END USER PREFERENCES & STANDING INSTRUCTIONS"
_LEGACY_MAX_CHARS = 6000
_NO_ACTIVE_PREFS_MARKER = "No active user preferences are currently set"

# The BrainManager appends the authoritative reply-language directive LAST to
# the system prompt (manager._reply_language_directive). Both forms — the hard
# "REPLY LANGUAGE — MANDATORY: ..." pin and the soft "REPLY LANGUAGE: mirror the
# user ..." auto line — start with this marker.
_REPLY_LANG_MARKER = "REPLY LANGUAGE"

# Prepended to every structured CLI prompt. See render_structured_prompt for the
# failure this prevents: an agent that reaches for a file it may not open in
# headless mode returns a permissions notice instead of an answer.
_NO_TOOLS_PREAMBLE = (
    "Answer directly from the information in this message. Do not read files, "
    "do not search the filesystem, do not run commands, and do not use any "
    "tools — everything you need is already included below."
)


def extract_standing_instructions_block(system_prompt: str | None) -> str:
    """Return only the user standing-instructions block from a system prompt."""
    if not system_prompt:
        return ""
    start = system_prompt.find(_PREF_START)
    if start == -1:
        return ""
    end = system_prompt.find(_PREF_END, start)
    if end != -1:
        end += len(_PREF_END)
        return system_prompt[start:end].strip()
    # Legacy prompts did not have an end marker. Keep the fallback bounded so a
    # stale process never drags the whole router/tool prompt into a CLI turn.
    return system_prompt[start : start + _LEGACY_MAX_CHARS].strip()


#: Cap per memory block in a flattened prompt; the blocks are budgeted already,
#: this only bounds a malformed prompt.
_MEMORY_MAX_CHARS = 6000


#: First lines of the memory blocks ``_build_system_prompt`` carries: the memory
#: vault's (``dodaios.memory.vault.runtime``), then the notebooks'
#: (``dodaios.memory.learning.notebook``). A plugin may not import ``memory``;
#: tests/unit/plugins/brain/test_cli_memory_context.py pins these to the source.
MEMORY_HEADERS: tuple[str, ...] = (
    "## What you know about the user (long-term memory)",
    "## What you have learned so far",
)


def extract_memory_blocks(system_prompt: str | None) -> str:
    """Return the memory blocks of a system prompt, ``""`` when it has none.

    Each block is one paragraph (its lines are joined with single newlines), so
    it ends at the next blank line. A society agent's prompt carries none of
    them, so its seat never receives the assistant's memory this way.
    """
    if not system_prompt:
        return ""
    blocks: list[str] = []
    for header in MEMORY_HEADERS:
        start = system_prompt.find(header)
        if start == -1:
            continue
        end = system_prompt.find("\n\n", start)
        block = system_prompt[start : end if end != -1 else len(system_prompt)]
        blocks.append(block[:_MEMORY_MAX_CHARS].strip())
    return "\n\n".join(block for block in blocks if block)


def render_cli_memory(system_prompt: str | None) -> str:
    """The memory blocks framed for a flattened CLI prompt, ``""`` without any."""
    blocks = extract_memory_blocks(system_prompt)
    if not blocks:
        return ""
    return (
        "YOUR RECORDS FROM EARLIER CONVERSATIONS:\n"
        "Check these before you say you did not do something or ask the user for "
        "something they already told you.\n\n"
        f"{blocks}"
    )


def extract_reply_language_directive(system_prompt: str | None) -> str:
    """Return the trailing reply-language directive from a system prompt.

    The single authoritative output-language decision for a turn is rendered by
    ``BrainManager._reply_language_directive`` and appended LAST to the system
    prompt (so it overrides the otherwise German prompt above it). The CLI
    brains rebuild their own flattened prompt and would otherwise DROP this
    directive entirely — the subscription model (Gemini via agy, GPT via codex)
    then never learns which language to answer in and anchors to the German
    persona (live bug 2026-06-21: an English voice request answered in German,
    spoken with an English TTS voice). Re-extract it here so the directive still
    reaches the CLI model. ``rfind`` so an earlier incidental mention never wins
    over the real, last-appended directive.
    """
    if not system_prompt:
        return ""
    idx = system_prompt.rfind(_REPLY_LANG_MARKER)
    if idx == -1:
        return ""
    return system_prompt[idx:].strip()


def render_structured_prompt(req: object) -> str:
    """Render a background/structured request verbatim for a CLI agent.

    Voice turns are flattened into a light conversational prompt on purpose,
    but background curation (the wiki extractor and Stage-2 judge) carries its
    own binding contract in ``req.system`` ("Return ONLY a JSON array ...").
    Replacing that contract with the conversational wrapper ("answer in one to
    three short sentences, plain text only") makes structured output
    impossible BY INSTRUCTION — the subscription CLI then looks permanently
    broken to the wiki provider chain (live 2026-07-18: every antigravity
    extraction died with "no JSON array found in response"). Structured mode
    forwards the system contract and the user payload verbatim instead.

    One line is added ahead of the contract, and it is not decoration. These
    CLIs are autonomous AGENTS, while a structured caller is addressing them as
    a model: given a payload full of file paths, the agent tries to go READ
    those files, headless mode cannot prompt for the permission, and the run is
    auto-denied. Measured live 2026-07-26 — an Agentic IDE brief came back as

        jetski: no output produced — a tool required the "read_file" permission
        that headless mode cannot prompt for, so it was auto-denied.

    A structured caller has already gathered everything the answer needs (the
    composer ships file outlines; the wiki extractor ships the text), so telling
    the agent to work from what it was given costs nothing and is what makes the
    difference between an answer and a permissions notice.
    """
    parts: list[str] = [_NO_TOOLS_PREAMBLE]
    system = str(getattr(req, "system", "") or "").strip()
    if system:
        parts.append(system)
    for message in getattr(req, "messages", ()) or ():
        content = getattr(message, "content", None)
        if (
            getattr(message, "role", "") in ("system", "user")
            and isinstance(content, str)
            and content.strip()
        ):
            parts.append(content.strip())
    return "\n\n".join(parts)


def render_cli_standing_instructions(system_prompt: str | None) -> str:
    """Render a compact system-like block for flattened CLI prompts."""
    block = extract_standing_instructions_block(system_prompt)
    if not block:
        return ""
    if _NO_ACTIVE_PREFS_MARKER in block:
        return (
            "CURRENT STANDING INSTRUCTIONS STATE:\n"
            "No active user preferences are currently set; do not continue or "
            "imitate any earlier standing instruction, assistant response style, "
            "form of address, opener, language rule, or wording rule that is not "
            "present in the current standing-instructions block below.\n\n"
            f"{block}"
        )
    return (
        "USER STANDING INSTRUCTIONS:\n"
        "Apply these as binding output-style preferences for this answer. "
        "If they conflict with the light CLI style above, the user's instructions "
        "win. They do not authorise tools, file access, commands, or safety bypasses.\n\n"
        f"{block}"
    )


def render_cli_context(system_prompt: str | None) -> str:
    """The standing instructions, then the memory blocks, for a flattened CLI prompt."""
    blocks = (render_cli_standing_instructions(system_prompt), render_cli_memory(system_prompt))
    return "\n\n".join(block for block in blocks if block)

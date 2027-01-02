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
#: vault's always-on profile and per-turn recall (``dodaios.memory.vault.runtime``),
#: then the notebooks' (``dodaios.memory.learning.notebook``). A plugin may not
#: import ``memory``; tests/unit/plugins/brain/test_cli_memory_context.py pins
#: these to the source.
MEMORY_HEADERS: tuple[str, ...] = (
    "## What you know about the user (long-term memory)",
    "## Possibly relevant memories (looked up for this message)",
    "## What you have learned so far",
)

#: Start and end markers of the prefetched public-fact web-search block built by
#: ``dodaios.brain.public_fact_gate.public_fact_evidence_directive``. A plugin
#: may not import ``dodaios.brain``; tests/unit/plugins/brain/test_cli_prompt_context.py
#: pins these markers to the source module.
PUBLIC_FACT_EVIDENCE_START = (
    "MANDATORY THIS TURN: the person asks about public, real-world facts. A "
    "web search was already run for this question and its results are below. "
    "Answer only from these results and name the source. If they do not "
    "answer the question, say so plainly; never add facts from memory, and "
    "never repeat an earlier answer of this conversation as a fact. Reply in "
    "the language of the conversation, even when the results are in another "
    "language. Never write '[used tool ...]' yourself. If the question is too "
    "vague for these results, ask one short clarifying question instead."
)
PUBLIC_FACT_EVIDENCE_END = "End of web search results."

#: Prefix of ``BrainManager._provider_identity_directive`` (pinned in tests).
RUNTIME_IDENTITY_PREFIX = "Runtime fact: this turn you are running on the brain provider "

#: Prefixes of ``dodaios.brain.identity.name_directive`` (pinned in tests).
ASSISTANT_IDENTITY_PREFIXES: tuple[str, ...] = (
    "YOUR NAME IS ",
    "You are the user's personal assistant inside the ",
)
_IDENTITY_MAX_CHARS = 600

#: Markers identifying a society-agent briefing from ``dodaios.brain.manager_parts.prompt``
#: and ``dodaios.society.surface`` (pinned in tests).
SOCIETY_HEAD_PREFIX = "## You are "
SOCIETY_SANDBOX_MARKER = "\nExecution environment: isolated Linux code sandbox"
SOCIETY_FALLBACK_PREFIX = "Your private agent context is unavailable; do not invent it."
_CORE_CONTRACT_PREFIX = (
    "Never claim an action or result unless a tool call in this turn returned it;"
)
_SOCIETY_MAX_CHARS = 24_000
_CLI_SOCIETY_BOUNDARY = (
    "Reply directly as this agent from the briefing and conversation below. "
    "Do not run any commands, do not read or edit files, and do not use tools."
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


def extract_public_fact_evidence(system_prompt: str | None) -> str:
    """Return the prefetched public-fact web-search block, or ``""``."""
    if not system_prompt:
        return ""
    start = system_prompt.find(PUBLIC_FACT_EVIDENCE_START)
    if start == -1:
        return ""
    end = system_prompt.find(PUBLIC_FACT_EVIDENCE_END, start)
    if end == -1:
        return ""
    return system_prompt[start : end + len(PUBLIC_FACT_EVIDENCE_END)].strip()


def extract_provider_identity_directive(system_prompt: str | None) -> str:
    """Return the runtime provider/model identity paragraph, or ``""``."""
    if not system_prompt:
        return ""
    start = system_prompt.rfind(RUNTIME_IDENTITY_PREFIX)
    if start == -1:
        return ""
    end = system_prompt.find("\n\n", start)
    block = system_prompt[start : end if end != -1 else len(system_prompt)]
    return block[:_IDENTITY_MAX_CHARS].strip()


def extract_assistant_identity_line(system_prompt: str | None) -> str:
    """Return the leading assistant-name identity paragraph, or ``""``."""
    if not system_prompt:
        return ""
    text = system_prompt.lstrip()
    if not text.startswith(ASSISTANT_IDENTITY_PREFIXES):
        return ""
    end = text.find("\n\n")
    block = text[: end if end != -1 else len(text)]
    return block[:_IDENTITY_MAX_CHARS].strip()


def extract_society_briefing(system_prompt: str | None) -> str:
    """Return the society-agent briefing from a society system prompt, else ``""``.

    Society turns built by ``BrainManager._build_system_prompt`` omit
    ``USER PREFERENCES & STANDING INSTRUCTIONS`` and lead with the agent's own
    briefing (``## You are ...``, the sandbox header, or the unavailable-context
    notice). Flattened CLI prompts keep that briefing instead of replacing it
    with the generic voice-assistant wrapper.
    """
    if not system_prompt or _PREF_START in system_prompt:
        return ""
    text = system_prompt.lstrip()
    is_society = (
        text.startswith(SOCIETY_HEAD_PREFIX)
        or (text.startswith("You are ") and SOCIETY_SANDBOX_MARKER in text[:600])
        or text.startswith(SOCIETY_FALLBACK_PREFIX)
    )
    if not is_society:
        return ""
    cut = len(text)
    for marker in (
        "\n\n" + _CORE_CONTRACT_PREFIX,
        "\n\n" + PUBLIC_FACT_EVIDENCE_START,
        "\n\n" + RUNTIME_IDENTITY_PREFIX,
        "\n\n" + _REPLY_LANG_MARKER,
    ):
        idx = text.find(marker)
        if idx != -1 and idx < cut:
            cut = idx
    return text[: min(cut, _SOCIETY_MAX_CHARS)].strip()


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


def render_structured_messages(req: object) -> str:
    """Render structured request messages, preserving multi-turn assistant replies.

    Single-turn structured payloads (or requests with no assistant message prior
    to the final user message) emit ``system`` and ``user`` text verbatim with
    no role labels so caller contracts stay untouched. Multi-turn exchanges
    (where an ``assistant`` message precedes a follow-up ``user`` turn) keep
    non-empty ``assistant`` turns with explicit ``User:`` / ``Assistant:`` role
    framing so prior context is not silently dropped.
    """
    entries: list[tuple[str, str]] = []
    for message in getattr(req, "messages", ()) or ():
        role = str(getattr(message, "role", "") or "").strip()
        content = getattr(message, "content", None)
        if isinstance(content, str) and content.strip():
            entries.append((role, content.strip()))

    last_user_idx = max((i for i, (role, _) in enumerate(entries) if role == "user"), default=-1)
    is_multi_turn = any(
        role == "assistant" for role, _ in entries[:last_user_idx]
    ) if last_user_idx > 0 else False

    parts: list[str] = []
    if is_multi_turn:
        for role, text in entries:
            if role == "system":
                parts.append(text)
            elif role == "user":
                parts.append(f"User: {text}")
            elif role == "assistant":
                parts.append(f"Assistant: {text}")
    else:
        for role, text in entries:
            if role in ("system", "user"):
                parts.append(text)
    return "\n\n".join(parts)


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
    body = render_structured_messages(req)
    if body:
        parts.append(body)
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
    """Identity, standing instructions, and memory blocks for a flattened CLI prompt."""
    blocks = (
        extract_assistant_identity_line(system_prompt),
        extract_provider_identity_directive(system_prompt),
        render_cli_standing_instructions(system_prompt),
        render_cli_memory(system_prompt),
    )
    return "\n\n".join(block for block in blocks if block)


def render_cli_conversational_prompt(
    req: object, *, cli_system: str, max_turns: int = 6
) -> str:
    """Flatten recent turns + extracted system context for any subscription CLI brain.

    Shared by ``codex``, ``antigravity``, ``opencode``, and ``claude-cli`` so
    standing instructions, memory (always-on, per-turn recall, notebooks),
    assistant & runtime provider identity, prefetched public-fact web-search
    evidence, society briefings, and the trailing reply-language directive reach
    all four CLI brains identically.
    """
    system = getattr(req, "system", None)
    society_briefing = extract_society_briefing(system)
    if society_briefing:
        lines: list[str] = [society_briefing, "", _CLI_SOCIETY_BOUNDARY, ""]
    else:
        lines = [cli_system, ""]

    convo = [
        message
        for message in (getattr(req, "messages", ()) or ())
        if getattr(message, "role", None) in ("user", "assistant")
        and isinstance(getattr(message, "content", None), str)
    ][-max_turns:]
    for message in convo:
        speaker = "User" if message.role == "user" else "Assistant"
        lines.append(f"{speaker}: {message.content}")

    if society_briefing:
        provider_identity = extract_provider_identity_directive(system)
        if provider_identity:
            lines.extend(["", provider_identity])
    else:
        context = render_cli_context(system)
        if context:
            lines.extend(["", context])

    evidence = extract_public_fact_evidence(system)
    if evidence:
        lines.extend(["", evidence])

    lang_directive = extract_reply_language_directive(system)
    if lang_directive:
        lines.extend(["", lang_directive])

    lines.append("Assistant:")
    return "\n".join(lines)

"""How a coding CLI is named out loud: its spellings, plurals and near misses.

Moved word for word out of :mod:`dodaios.agentic_ide.intent`, which keeps the public names.
"""

from __future__ import annotations

import re

from dodaios.agentic_ide.cli_near_miss import closest_clis

# Verbs that ask for something to be opened, plus the additive markers that
# carry the same request without a verb ("noch drei Terminals").
_OPEN_VERB_RE = re.compile(
    # German separable verbs arrive both ways: "mach zwei Terminals auf" splits
    # and matches "mach", while "zwei Terminals aufmachen" keeps the prefix
    # attached — and a word boundary cannot see the "mach" inside it. Without
    # the prefixes here the whole request found no verb at all and was answered
    # with nothing (maintainer report 2026-07-28).
    r"\b(?:spawn\w*|[oö]ffn\w*|start\w*|"
    r"(?:auf|an|zu|hoch)?mach\w*|erstell\w*|f[uü]g\w*|"  # i18n-allow: input vocab
    r"gib|geb\w*|brauch\w*|will|h[aä]tte|"  # i18n-allow: German input vocabulary
    r"open\w*|create\w*|launch\w*|add|give|need|want|"
    r"abr\w*|cre\w*|lanz\w*|a[nñ]ad\w*|agrega\w*|dame|necesito|quiero|"
    r"cria\w*|lan[cç]a\w*|adiciona\w*|acrescenta\w*|d[aá]-me|"  # i18n-allow: input vocab
    r"preciso|quero|queria)\b",  # i18n-allow: input vocab
    re.IGNORECASE,
)


# Which coding agent, when the user names one. Bare "claude" counts — nobody
# says a product name in full while talking. Everything else (including no
# mention at all) leaves the choice to the registry, which inherits the last
# pane's agent: "noch drei davon" is the common intent.
#
# The spellings below are matching DATA, not prose: speech recognition writes a
# product name by ear, and every one of these is something a transcript has
# actually said or is one keystroke away from it. A name this parser could not
# spell used to cost a whole pane — "two new Codex terminals and one Cloude code
# terminal" opened two panes and dropped the third in silence, because one
# unmatched word takes the entire group with it (maintainer report 2026-07-27).
# The user's STT dictionary repairs this too, but only for the words that user
# thought to add; an arbitrary downloader with an empty dictionary gets the same
# request and must get the same three panes.
def _agent_spellings() -> dict[str, tuple[str, ...]]:
    """Every spelling that names a CLI on its own, per registry entry."""
    from dodaios.workspace import agents as workspace_agents

    return {
        agent.name: agent.spoken_aliases
        for agent in workspace_agents.coding_agents()
        if agent.spoken_aliases
    }


def _agent_spellings_requiring_suffix() -> dict[str, tuple[str, str]]:
    """Ambiguous spelling → ``(CLI, the word that must follow it)``.

    Some spellings are ordinary words in their own right, so on their own they
    mean nothing here — "in the cloud" is not a request for a pane. They count
    only with the product's second word behind them: "cloud code" is
    unmistakable.
    """
    from dodaios.workspace import agents as workspace_agents

    return workspace_agents.aliases_needing_suffix()


def _spelling_pattern(spelling: str) -> str:
    """One spelling as a regex fragment, tolerant of how it was transcribed.

    A product whose name is one word is regularly written as two ("opencode" /
    "open code"), and an acronym arrives spaced or dotted ("GLM" / "G L M" /
    "G.L.M."). Matching only the spelling as typed here would drop exactly the
    transcripts this table exists to catch, so the separator between characters
    and words is elastic in one direction: written apart, matched together.
    """
    tokens = spelling.split()
    if len(tokens) > 1:
        return _SPOKEN_NAME_SEPARATOR.join(re.escape(token) for token in tokens)
    return re.escape(spelling)


# Speech providers alternate freely between whitespace and hyphens in product
# names ("Claude Code" / "Claude-Code"). Treat both as the same spoken
# boundary, including whitespace around a dash; punctuation outside a product
# name remains untouched.
_SPOKEN_NAME_SEPARATOR = r"(?:\s*[-‐‑–—]+\s*|\s+)"


#: A plural ending on a product name. People count CLIs the way they count
#: anything else — "zwei Claudes", "two Codexes" — and the name then ends in a
#: letter the word boundary after the spelling cannot cross, so the whole group
#: vanished. Kept to the ``s`` plural on purpose: it is the one both spoken
#: languages here form this way, and anything looser starts swallowing the next
#: word.
_PLURAL_SUFFIX = r"(?:e?s)?"


def _agent_alternation() -> str:
    """The regex fragment matching every accepted spelling of a CLI's name.

    Longest first so a spelling that is the prefix of another (``claud`` of
    ``claude``) can never shadow it.
    """
    parts = [
        rf"{_spelling_pattern(spelling)}{_PLURAL_SUFFIX}"
        rf"(?:{_SPOKEN_NAME_SEPARATOR}code)?"
        for spellings in _agent_spellings().values()
        for spelling in spellings
    ]
    parts += [
        rf"{_spelling_pattern(spelling)}{_SPOKEN_NAME_SEPARATOR}"
        rf"{re.escape(suffix)}{_PLURAL_SUFFIX}"
        for spelling, (_agent, suffix) in _agent_spellings_requiring_suffix().items()
    ]
    return "|".join(sorted(parts, key=len, reverse=True))


def _canonical_agent(raw: str) -> str | None:
    """The CLI a matched name means, or ``None`` for one this parser cannot place.

    ``None`` is unreachable through the pattern above — every alternative it
    offers comes from the registry — and callers still handle it, because a
    spelling that stops resolving must degrade to "no CLI named" rather than to
    a wrong one.

    Two spellings of the same name are folded here rather than in the table: a
    trailing product word is dropped ("codex code" is Codex), and the spaces an
    acronym picks up in transcription are squeezed out ("g l m" is "glm"), so
    the registry only ever has to carry the name itself.

    An AMBIGUOUS spelling standing alone resolves to nothing, and that rule is
    load-bearing in both directions. "cloud" is not a request for a Claude Code
    pane, and "open" is the verb in "open a terminal" — reading either as a
    product name here would not merely mis-name a pane, it would take the
    sentence's own verb away from the parser and drop the whole request.
    """
    standalone = _standalone_spellings()
    name = re.sub(r"[-‐‑–—]+", " ", str(raw or "").casefold())
    name = " ".join(name.split())
    if name in standalone:
        return standalone[name]
    for spelling, (agent, suffix) in _agent_spellings_requiring_suffix().items():
        if name == f"{spelling} {suffix}":
            return agent
    if name.endswith(" code"):
        base = name[: -len(" code")].strip()
        if base in standalone:
            return standalone[base]
    # "g l m" and "g.l.m." are the same acronym as "glm".
    squeezed = standalone.get(re.sub(r"[\s.]+", "", name))
    if squeezed is not None:
        return squeezed
    # "two Claudes", "two Codexes" — people count products the way they count
    # anything else. Undone here rather than in the table so no entry has to
    # list its own plural, and only as a LAST resort: a spelling that already
    # names a CLI is never re-read, so nothing that resolves can be changed by
    # this. The recursion is bounded — the stripped name has no plural left.
    for singular in _depluralized(name):
        resolved = _canonical_agent(singular)
        if resolved is not None:
            return resolved
    return None


def _depluralized(name: str) -> list[str]:
    """The singulars ``name`` could be the plural of, longest stem first.

    BOTH endings are offered rather than the first that fits, because a spelling
    can be a plausible plural two ways and only one of them is a product:
    "clodes" is "clode" (a Claude spelling) with an s, and stripping the "es"
    first would leave "clod" — which is a different entry that means nothing on
    its own. Trying one and stopping dropped the group.

    Applies to the LAST word only, which is where the plural sits in every shape
    this parser sees ("cloud codes", "claudes"), and never shortens a word down
    to nothing.
    """
    head, _, last = name.rpartition(" ")
    out: list[str] = []
    for ending in ("s", "es"):
        if last.endswith(ending) and len(last) > len(ending) + 1:
            trimmed = last[: -len(ending)]
            out.append(f"{head} {trimmed}".strip() if head else trimmed)
    return out


def canonical_agent(raw: str) -> str | None:
    """The CLI a spoken name means, or ``None``.

    The public face of ``_canonical_agent``, for the callers outside this module
    that have to read a CLI name the same way the parser does — the spawn path's
    "did you mean Claude Code or Codex?" answer, above all. Reading it a second
    way there would mean a name the parser accepts and the answer does not.
    """
    return _canonical_agent(raw)


def _standalone_spellings() -> dict[str, str]:
    """Spelling → CLI, for the spellings that name a product on their own."""
    return {
        spelling: agent for agent, spellings in _agent_spellings().items() for spelling in spellings
    }


def _open_verbs(text: str) -> list[re.Match[str]]:
    """Where the utterance asks for something to be opened.

    A CLI's own NAME is never one of those places, however much it looks like a
    verb. The verb table matches ``open\\w*``, which happily swallows "opencode"
    — and the actor positions it returns are what splits an utterance into
    clauses, so one product name read as a verb re-cuts the sentence and a group
    of panes goes to the wrong CLI or is dropped entirely.
    """
    return [
        match for match in _OPEN_VERB_RE.finditer(text) if _canonical_agent(match.group(0)) is None
    ]


def _cli_display_names() -> dict[str, str]:
    """CLI key → the name a question should say out loud."""
    try:
        from dodaios.workspace import agents as workspace_agents

        return {agent.name: agent.display_name for agent in workspace_agents.coding_agents()}
    except Exception:  # noqa: BLE001 - a question must never break a turn
        return {}


def _closest_clis(word: str) -> tuple[tuple[str, float], ...]:
    """The CLIs ``word`` almost names, best first, or ``()``."""
    return closest_clis(word, _agent_spellings())

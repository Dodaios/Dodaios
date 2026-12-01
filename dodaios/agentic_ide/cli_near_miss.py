"""When a word is close enough to a coding CLI's name to ask "did you mean ...?".

Split out of :mod:`dodaios.agentic_ide.intent`, which decides where in a
sentence such a word may stand.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from .names import similarity

#: How close a word must come to a CLI's name to be worth asking about.
#:
#: The same floor the pane-name question uses (``names._NEAR_MISS_FLOOR``), and
#: deliberately the same NUMBER rather than a second opinion about closeness:
#: two thresholds for one notion is how a word ends up uncertain to one path and
#: certain to another, which is the gap that produced turns with neither an
#: action nor a question.
NEAR_MISS_FLOOR = 0.55

#: Words that stand between a count and a CLI name without being either.
#:
#: They occupy the same position a garbled product name would, so without this
#: every one of them would be held up as "did you mean Claude Code?".
POSITION_NOISE = frozenset(
    {
        "neue",  # i18n-allow: input vocab
        "neuen",  # i18n-allow: input vocab
        "weitere",  # i18n-allow: input vocab
        "weiteren",  # i18n-allow: input vocab
        "zusätzliche",  # i18n-allow: input vocab
        "zusaetzliche",  # i18n-allow: input vocab
        "new",
        "more",
        "extra",
        "additional",
        "other",
        "another",
        "otros",
        "otras",
        "más",
        "mas",
        "nuevos",
        "nuevas",  # i18n-allow: input vocab
        "de",
        "del",
        "von",
        "vom",
        "of",
        "the",
        "a",
        "an",  # i18n-allow: input vocab
        "und",
        "and",
        "y",  # i18n-allow: input vocab
        "bitte",
        "please",
        "por",
        "favor",
        "mir",
        "me",
        "uns",
        "us",  # i18n-allow: input vocab
        "novo",
        "nova",
        "novos",
        "novas",
        "outro",
        "outra",
        "outros",
        "outras",
        "mais",
        "do",
        "dos",
        "o",
        "os",
        "um",
        "uma",
        "e",  # i18n-allow: input vocab
    }
)


def closest_clis(
    word: str, spellings_of: Mapping[str, Iterable[str]]
) -> tuple[tuple[str, float], ...]:
    """The CLIs ``word`` almost names, best first, or ``()``.

    Scored against every accepted SPELLING of every CLI and reduced to the best
    per CLI, because the spellings are what speech actually produces — "Klaudi"
    is nowhere near the string "claude code" but sits right next to "klaude".
    A CLI whose registry entry says so (``asks_on_near_miss``) is only ever
    named by one of its exact spellings.
    """
    from dodaios.workspace import agents as workspace_agents

    best: dict[str, float] = {}
    for agent, spellings in spellings_of.items():
        entry = workspace_agents.get_agent(agent)
        if entry is not None and not entry.asks_on_near_miss:
            continue
        for spelling in spellings:
            score = similarity(word, spelling)
            if score > best.get(agent, 0.0):
                best[agent] = score
    scored = [(agent, score) for agent, score in best.items() if score >= NEAR_MISS_FLOOR]
    return tuple(sorted(scored, key=lambda item: (-item[1], item[0])))

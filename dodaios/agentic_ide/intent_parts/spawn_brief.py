"""The task a spawn request carries, for the whole fleet or per group.

Moved word for word out of :mod:`dodaios.agentic_ide.intent`, which keeps the public names.
"""

from __future__ import annotations

import re

from dodaios.agentic_ide import intent as _i
from dodaios.agentic_ide.intent_parts.agent_names import _canonical_agent, _open_verbs
from dodaios.agentic_ide.intent_parts.shared import (
    _COUNT_AGENT_MAX_GAP,
    _INSTRUCTION_VERB_RE,
    _MIN_INSTRUCTION_CHARS,
)
from dodaios.agentic_ide.intent_parts.spawn_parse import (
    _AGENT_NOUN_RE,
    _leading_task,
    _span_gap,
    _spawn_regions,
    _spoken_correction_suffix,
)

_TASK_AFTER_BRIEF_RE = re.compile(
    r"\b(?:prompt\w*|brief\w*|instruct\w*|assign\w*|tell\w*|"
    r"sag\w*|diles?|d[ií]gale|"  # i18n-allow: input vocab
    r"diz|diga|instrui\w*|"  # i18n-allow: input vocab
    r"anweis\w*|beauftrag\w*)\b\s*"
    r"(?:,?\s*(?:dass|damit|that|to|que)\s*)?"  # i18n-allow: input vocab
    # The pronoun standing for the fleet. "them" was missing, so "prompt
    # them, one fixes …" handed fresh agents a task that OPENED with the
    # word "them," — a fragment of the address baked into their work.
    r"(?:(?:sie|er|es|ihnen|ihm|they|it|them(?:\s+all)?|those|"  # i18n-allow: input vocab
    r"each(?:\s+one|\s+of\s+them)?|all(?:\s+of\s+them)?|everyone|"
    r"beiden?|allen?|cada\s+uno|todos|todas|ellos|ellas|"  # i18n-allow: input vocab
    r"cada\s+um|eles|elas)"  # i18n-allow: input vocab
    r"[\s,:]+)?"
    # Spoken filler introducing the task itself: "prompt them LIKE one fixes
    # …", "prompte sie SO, DASS einer …". Part of the address, and the word
    # in front of the enumerator is exactly what kept the distributive
    # detector from seeing a clause-initial "one".
    r"(?:(?:like|so)\b[\s,:]*(?:(?:dass|damit|that|to|que)\b\s*)?)?",  # i18n-allow: input vocab
    re.IGNORECASE,
)


def spawn_instruction(user_text: str) -> str:
    """Return the work for new panes without the instruction to open them."""
    text = _spoken_correction_suffix((user_text or "").strip())
    regions = _spawn_regions(text)
    span = regions[0] if regions else None
    if span is None:
        nouns = list(_AGENT_NOUN_RE.finditer(text))
        actors = _open_verbs(text)
        if nouns and actors:
            noun, actor = min(
                ((noun, actor) for noun in nouns for actor in actors),
                key=lambda pair: _span_gap(*pair),
            )
            remainder = text[max(noun.end(), actor.end()) :].strip(" ,:-")
            remainder = re.sub(
                r"^(?:which|that|who|die|der|das|welche\w*|que)\s+",  # i18n-allow: input vocab
                "",
                remainder,
                flags=re.IGNORECASE,
            )
            if remainder:
                return remainder
        return text
    # The work starts after the LAST fleet clause — everything up to there is
    # the fleet description itself (see ``spawn_includes_task``).
    last = regions[-1]
    remainder = text[last.start + len(last.parse_text) :].strip(" ,:-")
    briefing = _TASK_AFTER_BRIEF_RE.search(remainder)
    if briefing is not None:
        task = remainder[briefing.end() :].strip(" ,:-")
        task = re.sub(
            r"^(?:to|that|dass|damit|que)\s+",  # i18n-allow: input vocab
            "",
            task,
            flags=re.IGNORECASE,
        )
        # "…open a new one and prompt it THERE" — the briefing verb is about
        # WHERE the work goes, and what follows it is a fragment, not the work.
        # Handing that fragment to a fresh agent as its task is how a pane got
        # briefed with the single word "there".
        if len(task) >= _MIN_INSTRUCTION_CHARS:
            return task
    if _INSTRUCTION_VERB_RE.search(remainder) is None:
        # Nothing to do AFTER the spawn clause: the work may be in front of it,
        # with the spawn as its fallback ("… let it do X; if no pane is called
        # that, open one"). Handing the new pane the fallback wording instead
        # is how a pane came up blank and was reported ready.
        lead = _leading_task(text, span)
        if lead:
            return lead
    return remainder or text


# --------------------------------------------------------------------------- #
# "prompt the five Claudes to X, the two Codexes to Y, the OpenCode to Z"      #
# --------------------------------------------------------------------------- #
# A mixed fleet is regularly briefed BY KIND in the same breath that asks for
# it — the counts and the product names are how the user tells the groups
# apart, so they are also how the work is handed out. ``spawn_instruction``
# cannot represent that: it returns ONE string, so every pane of an 8-pane
# fleet received the entire enumeration ("the five claudes to fix the login
# bug, prompt the two codexes to write tests …") as its own task, and each
# agent then picked whatever slice it liked (maintainer report 2026-08-12).
#
# Deterministic on purpose, like the fleet parse above: the user has already
# SAID which group gets which work, so there is nothing for a model to decide —
# routing it is string work, and string work must not cost a provider call.

#: The verbs that hand a GROUP its work. Broader than ``_BRIEFING_VERB_RE`` —
#: "tell"/"sag" and "ask"/"frag" are unambiguous here because this vocabulary
#: is only ever consulted in the remainder BEHIND a fleet request, where a
#: status-question reading does not exist.
_GROUP_BRIEF_VERB_RE = re.compile(
    r"\b(?:prompt\w*|anprompt\w*|instruct\w*|instruy\w*|anweis\w*|"  # i18n-allow: input vocab
    r"beauftrag\w*|brief\w*|assign\w*|encarga\w*|tell\w*|sag\w*|"  # i18n-allow: input vocab
    r"dile|d[ií]gale|frag\w*|ask\w*|pregunt\w*|"  # i18n-allow: input vocab
    r"instrui\w*|encarrega\w*|diz|diga|pergunta|pede)\b",  # i18n-allow: input vocab
    re.IGNORECASE,
)

#: The modal directly behind a kind's name — the verbless way German (and
#: English) hands a group its work: "die Claudes SOLLEN die Tests fixen".
#: Commas are excluded from the gap so a name that merely opens a list cannot
#: borrow a modal from the next clause.
_GROUP_BRIEF_MODAL_RE = re.compile(
    r"[^.!?;,]{0,12}?\b(?:soll(?:en|te|ten)?|should|shall|must|"  # i18n-allow: input vocab
    r"m[uü]ss(?:en|t)?|deben?|deber[ií]an?|"  # i18n-allow: input vocab
    r"devem|deve|deveriam|t[eê]m\s+de)\b",  # i18n-allow: input vocab
    re.IGNORECASE,
)

#: What may stand between a briefing verb's addressee and its work: an optional
#: subordinator ("to" / "dass") and the pronoun re-stating the group. Part of
#: the ADDRESS, never of the task.
_GROUP_BRIEF_CONNECTIVE_RE = re.compile(
    r"\s*[,:]?\s*(?:(?:to|that|dass|damit|que)\b\s*)?"  # i18n-allow: input vocab
    r"(?:(?:sie|er|es|they|it|them|eles|elas)\b\s*)?",  # i18n-allow: input vocab
    re.IGNORECASE,
)

#: Trailing debris once the next group's clause is cut away: the conjunction
#: and the article that belonged to the NEXT addressee ("… fixen und der ").
#:
#: Linear by construction (CodeQL py/polynomial-redos): the match may only
#: start where no separator precedes it — the leftmost match never does, since
#: a separator in front would simply join the first run — and every run and
#: word is possessive, so a long blank tail is scanned once instead of being
#: split three ways at every start position. The trimmed result is unchanged.
_GROUP_TASK_TRIM_RE = re.compile(
    r"(?<![\s,;.])[\s,;.]*+(?:\b(?:und|and|y|sowie|plus)\b)?+"  # i18n-allow: input vocab
    r"[\s,;.]*+(?:\b(?:the|die|der|das|den|dem|el|la|los|las)\b)?+"  # i18n-allow: input vocab
    r"[\s,;.]*+$",
    re.IGNORECASE,
)

#: The same trim with the Portuguese conjunction and articles ("… e o "). Used
#: ONLY when the utterance reads as Portuguese: "e", "o", "a", "os" and "as"
#: are ordinary English words, and "fix the tests for option A" or "treat it
#: as" must keep their last word.
_GROUP_TASK_TRIM_PT_RE = re.compile(
    r"(?<![\s,;.])[\s,;.]*+(?:\b(?:und|and|y|e|sowie|plus)\b)?+"  # i18n-allow: input vocab
    r"[\s,;.]*+(?:\b(?:the|die|der|das|den|dem|el|la|los|las|o|a|os|as)\b)?+"  # i18n-allow
    r"[\s,;.]*+$",
    re.IGNORECASE,
)

#: Words allowed in front of the FIRST group brief without disqualifying the
#: per-group reading. Anything more substantial before it is a brief of its own
#: ("prompt each of them to do X and tell the codex …"), and the per-group map
#: would then silently withhold X from every pane the group clauses do not
#: name — so the whole map stands down instead.
_GROUP_BRIEF_LEAD_RE = re.compile(
    r"[\s.,:;!?—–-]*(?:\b(?:und|and|y|dann|then|also|bitte|"  # i18n-allow: input vocab
    r"please|jetzt|now|"
    r"the|die|der|das|den|los|las|el|la)\b[\s,]*)*",  # i18n-allow: input vocab
    re.IGNORECASE,
)

#: The same lead filler plus the Portuguese words ("e depois os claudes …"),
#: applied only to a Portuguese utterance for the reason given at
#: ``_GROUP_TASK_TRIM_PT_RE``.
_GROUP_BRIEF_LEAD_PT_RE = re.compile(
    r"[\s.,:;!?—–-]*(?:\b(?:und|and|y|dann|then|also|bitte|"  # i18n-allow: input vocab
    r"please|jetzt|now|e|depois|ent[aã]o|agora|"  # i18n-allow: input vocab
    r"the|die|der|das|den|los|las|el|la|o|os|as)\b[\s,]*)*",  # i18n-allow: input vocab
    re.IGNORECASE,
)

#: A group's task shorter than this is a fragment, not work ("do it" survives,
#: a stray article does not). Deliberately below ``_MIN_INSTRUCTION_CHARS``:
#: here there is no better fallback to prefer, and "write tests" is an order.
_MIN_GROUP_TASK_CHARS = 6


def _group_brief_anchors(text: str) -> list[tuple[int, int, str]]:
    """Every per-kind brief in ``text`` as ``(cut_start, task_start, cli)``.

    ``cut_start`` is where the PREVIOUS group's task ends (the verb for
    verb-anchored briefs, the name for modal-anchored ones); ``task_start`` is
    where this group's own task begins.

    A verb may govern only the FIRST name after it: in "prompt the claudes to
    fix codex bugs" the word "codex" stands inside the claudes' task, and the
    guard that keeps it there is the previous mention's position — a verb in
    front of an earlier addressee is spent.
    """
    out: list[tuple[int, int, str]] = []
    previous_end = -1
    for match in _i._AGENT_RE.finditer(text):
        agent = _canonical_agent(match.group("agent"))
        if agent is None:
            continue
        verb: re.Match[str] | None = None
        for candidate in _GROUP_BRIEF_VERB_RE.finditer(text, 0, match.start()):
            if candidate.start() <= previous_end:
                continue
            between = text[candidate.end() : match.start()]
            if len(between) <= _COUNT_AGENT_MAX_GAP and not re.search(r"[.!?;:]", between):
                verb = candidate
        previous_end = match.end()
        if verb is not None:
            lead = _GROUP_BRIEF_CONNECTIVE_RE.match(text, match.end())
            out.append((verb.start(), lead.end() if lead else match.end(), agent))
            continue
        modal = _GROUP_BRIEF_MODAL_RE.match(text, match.end())
        if modal is not None:
            out.append((match.start(), modal.end(), agent))
    return out


def spawn_group_tasks(user_text: str) -> dict[str, str]:
    """Each spawned kind's OWN task, or ``{}`` when the brief is shared.

    Reads the same remainder ``spawn_instruction`` reads — everything behind
    the last fleet clause — and splits it at the briefs that name a CLI. The
    caller maps each kind to the panes it just opened of that kind; a kind the
    brief does not name gets NO task, because "open two claudes and a codex,
    prompt the claudes to fix the tests" deliberately leaves the codex blank.

    ``{}`` — the shared-brief reading — whenever the remainder briefs nobody by
    kind, or carries work in front of the first kind-brief (that work belongs
    to everyone, and a partial map would silently withhold it).
    """
    text = _spoken_correction_suffix((user_text or "").strip())
    if len(text) < 6:
        return {}
    regions = _spawn_regions(text)
    if not regions:
        return {}
    last = regions[-1]
    remainder = text[last.start + len(last.parse_text) :]
    if not remainder.strip():
        return {}
    anchors = _group_brief_anchors(remainder)
    if not anchors:
        return {}
    from dodaios.core.turn_language import detect_text_language

    portuguese = detect_text_language(text) == "pt"
    lead_re = _GROUP_BRIEF_LEAD_PT_RE if portuguese else _GROUP_BRIEF_LEAD_RE
    trim_re = _GROUP_TASK_TRIM_PT_RE if portuguese else _GROUP_TASK_TRIM_RE
    lead = lead_re.match(remainder)
    if lead is None or lead.end() < anchors[0][0]:
        return {}
    out: dict[str, str] = {}
    for index, (_cut, task_start, agent) in enumerate(anchors):
        stop = anchors[index + 1][0] if index + 1 < len(anchors) else len(remainder)
        task = remainder[task_start:stop].strip(" \t,:;-")
        task = " ".join(trim_re.sub("", task).split())
        if len(task) < _MIN_GROUP_TASK_CHARS:
            continue
        out[agent] = f"{out[agent]}; {task}" if agent in out else task
    return out

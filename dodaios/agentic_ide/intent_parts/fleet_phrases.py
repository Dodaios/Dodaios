"""Phrases about the fleet that is already open: close it, or it got nothing.

Moved word for word out of :mod:`dodaios.agentic_ide.intent`, which keeps the public names.
"""

from __future__ import annotations

import re

from dodaios.agentic_ide import intent as _i
from dodaios.agentic_ide.intent_parts.agent_names import _canonical_agent
from dodaios.agentic_ide.intent_parts.shared import (
    _CLAUSE_RE,
    _QUESTION_OPENER_RE,
    CloseTerminalsRequest,
    _pane_nouns,
)

_RECENT_FLEET_RE = re.compile(
    r"\b(?:jede[nr]?\s+(?:davon|dieser)|alle\s+davon|diese\w*|"
    r"each\s+(?:one|of\s+them)|all\s+of\s+them|those\s+(?:agents|terminals)|"
    r"cada\s+uno\s+de\s+ellos|todos\s+ellos|"  # i18n-allow: input vocab
    r"cada\s+um\s+(?:deles|delas)|todos\s+eles|esses\s+(?:agentes|terminais))\b",  # i18n-allow
    re.IGNORECASE,
)


def references_recent_fleet(user_text: str) -> bool:
    """Whether a follow-up points back to the panes opened in the prior turn."""
    return bool(_RECENT_FLEET_RE.search(user_text or ""))


# The user telling us a delivery did not happen, or asking for it again. These
# sentences name no pane and carry no instruction — they are only meaningful
# against the turn before them, which is exactly why every detector in this
# module used to return nothing for them.
#
# Live failure 2026-07-29 17:04 (BUG-121): after a briefing was stolen by
# another gate, "Du hast es gar nicht gepromptet" produced no routing signal at
# all, the realtime model answered alone, and it apologised and promised to do
# it "now" without anything happening. The next turn was identical and only
# worked because the model happened to call the action tool by itself. Two
# wasted turns and an apology are not a recovery path.
#
# Deliberately narrow: a complaint must be NEGATED or an explicit retry. "Hast
# du T7 gepromptet?" is a question and must keep reaching the report path.
# Matching *input vocabulary* across the supported locales, not prose.
_UNDELIVERED_COMPLAINT_RE = re.compile(
    r"(?:"
    # "du hast es (gar) nicht gepromptet" / "das war noch nicht gepromptet"
    r"\b(?:hast|hat|habt|war|wars|ist|wurde|wurden)\b[^.!?]{0,40}?"  # i18n-allow: input vocab
    r"\bnicht\b[^.!?]{0,30}?"  # i18n-allow: input vocab
    r"\b(?:geprompt\w*|gemacht|gesendet|geschickt|angekommen|"  # i18n-allow: input vocab
    r"beauftragt|informiert|gebrieft)\b"  # i18n-allow: input vocab
    r"|"
    # "da ist nichts passiert" / "es kam nichts an"
    r"\bnichts\b[^.!?]{0,30}?\b(?:passiert|angekommen|gekommen|"  # i18n-allow: input vocab
    r"gesendet|da)\b"  # i18n-allow: input vocab
    r"|"
    # "das hat nicht geklappt" / "hat nicht funktioniert"
    r"\bhat\b[^.!?]{0,20}?\bnicht\b[^.!?]{0,20}?"  # i18n-allow: input vocab
    r"\b(?:geklappt|funktioniert|geklappt)\b"  # i18n-allow: input vocab
    r"|"
    # Explicit retry: "mach das nochmal", "versuch es nochmal", "nochmal"
    r"\b(?:nochmal|noch\s+mal|erneut|wiederhol\w*)\b"  # i18n-allow: input vocab
    r"|"
    r"\byou\b[^.!?]{0,30}?\b(?:did\s*n[o']?t|have\s*n[o']?t|never)\b"
    r"[^.!?]{0,30}?\b(?:prompt\w*|send|sent|tell|told|brief\w*)\b"
    r"|"
    r"\b(?:that|it|this)\b[^.!?]{0,20}?\b(?:was|were|is)?\s*n[o']?t\b"
    r"[^.!?]{0,20}?\b(?:prompt\w*|sent|delivered|done)\b"
    r"|"
    r"\bnothing\b[^.!?]{0,25}?\b(?:happened|arrived|came\s+through|sent)\b"
    r"|"
    r"\b(?:try\s+again|do\s+it\s+again|once\s+more|again\s+please)\b"
    r"|"
    r"\bno\s+(?:lo\s+)?(?:has|ha)\b[^.!?]{0,30}?"  # i18n-allow: input vocab
    r"\b(?:enviado|hecho|mandado|prompteado)\b"  # i18n-allow: input vocab
    r"|"
    r"\bno\s+(?:pas[oó]|lleg[oó])\s+nada\b"  # i18n-allow: input vocab
    r"|"
    r"\b(?:int[eé]ntalo\s+de\s+nuevo|otra\s+vez|de\s+nuevo)\b"  # i18n-allow: input vocab
    r"|"
    # European Portuguese: "não lhe enviaste nada" / "não chegou nada"
    r"\bn[aã]o\s+(?:o\s+|a\s+|lhe\s+)?(?:enviaste|mandaste|fizeste|"  # i18n-allow
    r"instru[ií]ste|passaste)\b"  # i18n-allow: input vocab
    r"|"
    r"\bn[aã]o\s+(?:foi|chegou)\b[^.!?]{0,30}?"  # i18n-allow: input vocab
    r"\b(?:enviad\w*|feit\w*|mandad\w*|nada)\b"  # i18n-allow: input vocab
    r"|"
    r"\bn[aã]o\s+(?:aconteceu|chegou)\s+nada\b|\bnada\s+(?:aconteceu|chegou)\b"  # i18n-allow
    r"|"
    r"\b(?:tenta\s+(?:outra\s+vez|de\s+novo)|de\s+novo|novamente)\b"  # i18n-allow: input vocab
    r")",
    re.IGNORECASE,
)


def reports_undelivered(user_text: str) -> bool:
    """Whether the user is saying a pane briefing did not happen, or to retry.

    Answers only the shape of the sentence. Whether there IS a briefing to
    repeat, and whether it actually failed, is the caller's question — the
    workspace holds that evidence (``Terminal.last_prompt_at``), and answering
    it here would mean this module reaching into the registry.
    """
    return bool(_UNDELIVERED_COMPLAINT_RE.search(user_text or ""))


_CLOSE_VERB_RE = re.compile(
    # ``c(?:e|ie)rr`` carries the Spanish stem change: the imperative people
    # actually say is "CIERRA todos los terminales", and a ``cerr``-only stem
    # matched the infinitive while missing every spoken command.
    r"\b(?:schlie(?:ß|ss)\w*|beend\w*|stopp?\w*|zumach\w*|close\w*|"  # i18n-allow: input vocab
    r"quit\w*|"
    r"kill\w*|c(?:e|ie)rr\w*|det[eé]n\w*|"  # i18n-allow: input vocab
    # Portuguese "fecha"/"encerra". Not ``termin\w*``: it would swallow the
    # pane noun "terminais" itself.
    r"fech\w*|encerr\w*)\b",  # i18n-allow: input vocab
    re.IGNORECASE,
)

#: German closes things with a separable verb, so the particle lands at the end
#: of the clause: "mach alle Terminals ZU". Both halves are needed — the bare
#: "mach" is the OPEN verb, which is why this exact sentence used to open panes
#: instead of closing them, the worst kind of miss because the user watches the
#: opposite of what they asked for happen.
_CLOSE_PARTICLE_RE = re.compile(
    r"\b(?:mach|macht|mache|machen)\b[^.!?]{0,60}?\b(?:zu|dicht)\b",  # i18n-allow: input vocab
    re.IGNORECASE,
)
_ALL_PANES_RE = re.compile(
    r"\b(?:alle[nr]?|s[aä]mtliche[nr]?|jede[nr]?|all|every|"  # i18n-allow: input vocab
    r"each|todos?|todas?)\b",
    re.IGNORECASE,
)
_CLOSE_STATE_QUESTION_RE = re.compile(
    r"^(?:are|is|sind|ist|est[aá]n?|est[aã]o)\b[^?]*\b"  # i18n-allow: input vocab
    r"(?:closed|geschlossen|cerrad\w*|fechad\w*)\b",  # i18n-allow: input vocab
    re.IGNORECASE,
)

# How far the quantifier and the pane noun may sit apart and still be ONE noun
# phrase ("all the open terminals"), rather than two things the sentence merely
# mentions on its way past ("all the failing tests in the terminals"). Roomy
# enough for an adjective and a CLI name, far below the reach of an unrelated
# object.
_CLOSE_QUANTIFIER_MAX_GAP = 20
# How far the closing verb may sit from the panes it closes. Both word orders
# are a character or two in practice — "close all terminals" and "alle
# Terminals schließen" — so the allowance covers an interposed adverb, never a
# second clause.
_CLOSE_VERB_MAX_GAP = 30

# The utterance is HANDING WORK to the panes rather than closing them.
#
# This is the entire difference between "close all terminals" and "tell all the
# terminals to stop the dev server", and without the distinction the second one
# killed every agent in the workspace: the detector asked only whether a pane
# noun, an "all" word and a stop-verb appeared ANYWHERE in the sentence, which
# every fleet instruction carrying the word "stop" satisfies. Measured on real
# phrasings, eight of nine ordinary fleet instructions were read as a request to
# destroy the workspace.
#
# A briefing verb only counts in FRONT of the pane noun, because that is where
# it governs: "tell all terminals to stop" briefs them, while "close all
# terminals and tell me when you are done" really does close them.
_CLOSE_BRIEFING_RE = re.compile(
    r"\b(?:tell\w*|ask\w*|have|let|instruct\w*|assign\w*|prompt\w*|brief\w*|"
    r"sag\w*|frag\w*|lass\w*|l[aä]sst|anweis\w*|beauftrag\w*|schick\w*|"  # i18n-allow: input vocab
    r"dile|d[ií]gale|pregunt\w*|pide|pida|manda|env[ií]a|encarga\w*|"  # i18n-allow
    r"diz\w*|diga|pergunta|pede|pe[cç]a|instrui\w*|encarrega\w*|deixa)\b",  # i18n-allow
    re.IGNORECASE,
)


def _closes_the_fleet(clause: str) -> bool:
    """Does this clause ask for the PANES THEMSELVES to be closed?

    Three things have to line up, and each one removes a way of being wrong:

    1. the quantifier belongs to the panes ("all the terminals") rather than to
       something running inside them ("all the node processes in the
       terminals"),
    2. the closing verb sits close enough to govern that phrase instead of
       merely sharing a sentence with it,
    3. nothing in front of the pane noun turns the sentence into an instruction
       FOR the panes.

    The asymmetry is deliberate. A missed close costs one click on a button
    that is right there; a false one kills every coding agent in the workspace
    with no confirmation and no undo — so every ambiguous shape stands down.
    """
    for pane in _pane_nouns(clause):
        if _CLOSE_BRIEFING_RE.search(clause, 0, pane.start()) is not None:
            continue
        # The German separable verb wraps AROUND the panes it closes ("mach
        # alle Terminals zu"), so containment is the test, not distance.
        for bracket in _CLOSE_PARTICLE_RE.finditer(clause):
            if bracket.start() <= pane.start() and pane.end() <= bracket.end():
                if _ALL_PANES_RE.search(clause, bracket.start(), pane.start()):
                    return True
        for quantifier in _ALL_PANES_RE.finditer(clause, 0, pane.start()):
            if pane.start() - quantifier.end() > _CLOSE_QUANTIFIER_MAX_GAP:
                continue
            for verb in _CLOSE_VERB_RE.finditer(clause):
                # Either word order: the verb ahead of the phrase ("close all
                # terminals") or behind it ("alle Terminals schließen").
                ahead = quantifier.start() - verb.end()
                behind = verb.start() - pane.end()
                if 0 <= ahead <= _CLOSE_VERB_MAX_GAP or 0 <= behind <= _CLOSE_VERB_MAX_GAP:
                    return True
    return False


def detect_close_fleet(user_text: str) -> CloseTerminalsRequest | None:
    """A request to close all matching panes in the open workspace.

    Deliberately hard to trigger, and read one CLAUSE at a time for the same
    reason ``_spawn_span`` is: a sentence that mentions terminals early and
    stopping something late is two thoughts, not a close request. What the
    clause has to actually contain lives in ``_closes_the_fleet``.
    """
    text = (user_text or "").strip()
    if len(text) < 6 or _QUESTION_OPENER_RE.search(text) or _CLOSE_STATE_QUESTION_RE.search(text):
        return None
    for clause_match in _CLAUSE_RE.finditer(text):
        clause = clause_match.group(0)
        if not _closes_the_fleet(clause):
            continue
        # Read from the clause that actually closes, so a CLI named elsewhere in
        # the sentence cannot narrow (or widen) which panes are stopped.
        agent_match = _i._AGENT_RE.search(clause)
        agent = None
        if agent_match is not None:
            agent = _canonical_agent(agent_match.group("agent"))
        return CloseTerminalsRequest(agent=agent, utterance=text)
    return None

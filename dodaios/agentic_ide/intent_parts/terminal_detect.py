"""Which terminal of the open workspace an utterance addresses, and with what task.

Moved word for word out of :mod:`dodaios.agentic_ide.intent`, which keeps the public names.
"""

from __future__ import annotations

import re

from dodaios.agentic_ide.intent_parts.shared import (
    _BRIEFING_VERB_RE,
    _FILLER_PREFIX_RE,
    _MIN_INSTRUCTION_CHARS,
    _QUESTION_OPENER_RE,
    _WORD_RE,
    KIND_PROMPT,
    KIND_REPORT,
    TerminalIntent,
    _canonical_text,
    _looks_like_instruction,
    _mentions,
    _running_names,
)
from dodaios.agentic_ide.names import resolve

# Addressing shapes, per supported locale. These match *input vocabulary* — the
# words a person actually says to hand work to a named agent — not prose.
# ``{name}`` is substituted with the live call-signs at match time.
_DIRECTIVE_TEMPLATES: tuple[str, ...] = (
    # "sag Mika, sie soll …" / "sage Kai …" / "tell Nova to …" / "dile a Aria …"
    r"\b(?:sag|sage|sagst)\b[^.!?]{{0,40}}?\b{name}\b",
    r"\btell\b[^.!?]{{0,40}}?\b{name}\b",
    r"\b(?:dile|d[ií]gale|dile\s+a)\b[^.!?]{{0,40}}?\b{name}\b",
    r"\b(?:diz|diga|dizer)\b[^.!?]{{0,40}}?\b{name}\b",  # i18n-allow: input vocab
    # "Mika soll …" / "lass Kai …" / "Nova should …" / "let Aria …"
    # Plural forms carry their weight: the moment two panes are addressed the
    # user says "Iris und Bruno sollen …", and a singular-only verb list made
    # the second addressee depend on the weaker last-resort path.
    r"\b{name}\b[^.!?]{{0,20}}?\b(?:soll|sollen|sollte|sollten|kann|"  # i18n-allow: input vocab
    r"k[oö]e?nnen|k[oö]e?nnte|k[oö]e?nnten|m[uü]e?ssen|muss|"  # i18n-allow: input vocab
    r"m[uü]e?sste|m[uü]e?ssten|darf|"  # i18n-allow: input vocab
    r"d[uü]e?rfen|d[uü]e?rfte|d[uü]e?rften)\b",  # i18n-allow: input vocab
    r"\b{name}\b[^.!?]{{0,20}}?\b(?:should|can|could|please|must)\b",
    r"\b{name}\b[^.!?]{{0,20}}?\b(?:deber[ií]an?|pueden?|podr[ií]an?)\b",
    r"\b{name}\b[^.!?]{{0,20}}?\b(?:deve|devem|deveria|deveriam|pode|podem|"  # i18n-allow
    r"poderia|poderiam|t[eê]m\s+de|tem\s+que)\b",  # i18n-allow: input vocab
    r"\bdeixa\b[^.!?]{{0,20}}?\b{name}\b",  # i18n-allow: input vocab
    r"\b(?:lass|l[aä]sst)\b[^.!?]{{0,20}}?\b{name}\b",
    r"\blet\b[^.!?]{{0,20}}?\b{name}\b",
    # "prompt this terminal Kai …" / "prompte Mika …" / "instruct Nova to …".
    # The verb that literally MEANS handing a pane its work, and the one the
    # live 2026-07-27 failure was phrased with: "could you please prompt this
    # terminal Alex, do a deep dive …". It matched no shape here, so the
    # question mark at the end carried the turn into the read-only branch below,
    # nothing was typed into Alex, and the live model filled the silence by
    # claiming the agent had been briefed. Every neighbouring module already
    # knew this vocabulary (``clarify._WORKSPACE_NOUN_RE``,
    # ``_fleet_brief_search``, ``_CLOSE_BRIEFING_RE``); only the list that decides
    # who gets the work did not.
    #
    # Stems, so "prompting" / "prompte" / "anprompten" / "promptea" all land.
    # Deliberately narrow: these verbs have no status-question reading, which is
    # what makes them safe to let outrank the question branch.
    r"\b(?:prompt\w*|anprompt\w*|instruct\w*|instruy\w*|instrui\w*|anweis\w*)\b"
    r"[^.!?]{{0,40}}?\b{name}\b",
    # "schick(e) das an Kai" / "gib Mika …" / "frag Nova …" / "beauftrage Kai …"
    r"\b(?:schick|schicke|gib|gibt|frag|frage|beauftrag|beauftrage|"
    r"[uü]bergib|[uü]bergebe|weiterleit\w*)\b[^.!?]{{0,40}}?\b{name}\b",
    r"\b(?:send|give|ask|hand|forward|assign)\b[^.!?]{{0,40}}?\b{name}\b",
    r"\b(?:env[ií]a|manda|preg[uú]nta|pasa|asigna)\b[^.!?]{{0,40}}?\b{name}\b",
    r"\b(?:pede|pergunta|passa|atribui|encaminha|reencaminha)\b"  # i18n-allow: input vocab
    r"[^.!?]{{0,40}}?\b{name}\b",
    # "an Kai:" / "in Mika:" / "bei Nova" / "über Kai" — a routing preposition
    # immediately in front of the call-sign.
    r"\b(?:an|in|bei|[uü]ber|via|to|into|en|a|ao|para|em)\s+{name}\b",  # i18n-allow
    # "setz Kai auf den Wake-Bug an" / "put Nova on the audit" / "point Aria at
    # the failing test". The PREPOSITION is what makes these unambiguous — bare
    # "setz"/"put" is ordinary work talk ("put the file back"), but putting a
    # NAME on something is only ever an assignment.
    r"\b(?:setz|setze|ansetz\w*)\b[^.!?]{{0,20}}?\b{name}\b"  # i18n-allow: input vocab
    r"[^.!?]{{0,25}}?\bauf\b",  # i18n-allow: input vocab
    r"\b(?:put|point|set)\b\s+{name}\s+(?:on|at|onto|to)\b",
    r"\b(?:pon|p[oó]n|asigna|encarga\w*)\b[^.!?]{{0,25}}?\b{name}\b",
    r"\b(?:p[oõ]e|encarrega\w*)\b[^.!?]{{0,25}}?\b{name}\b",  # i18n-allow: input vocab
    # Vocative: the name opens the utterance ("Kai, mach mal …").
    r"^{name}\b\s*[,:]",
)

# Shapes that address a pane but are one step less certain than the ones above,
# so they only count when the utterance ALSO describes work (see
# ``_looks_like_instruction``). That second, independent piece of evidence is
# the whole safety argument: each template here has a reading that is not an
# assignment, and the work verb is what tells the two apart.
#
# They exist because the anchored shapes above share two blind spots that
# ordinary speech walks into constantly:
#
# 1. **The modal in front of the name.** "Kann Alex mal die Tests fixen?" is how
#    people actually hand over work out loud, and every template above expects
#    the modal AFTER the call-sign. Without this the sentence carried no
#    addressing shape at all, and its question mark then sent it to the
#    read-only branch — the same failure shape as the 2026-07-27 live miss.
# 2. **The German sentence bracket.** German puts the handing-over verb at the
#    END: "kannst du Alex bitte SAGEN, dass …", "würdest du Alex BITTEN, …".
#    Every handover template above looks for the verb in front of the name, so
#    the most natural polite German assignment matched nothing.
#
# "fragen"/"ask" is deliberately absent from the bracket list: "kannst du Alex
# fragen, was er macht" is a genuine status question, and the read branch has
# to keep it.
_WEAK_DIRECTIVE_TEMPLATES: tuple[str, ...] = (
    # Modal directly in front of the call-sign, all three locales.
    r"\b(?:kann|k[oö]e?nnte|soll|sollte|m[uü]e?sste|darf|d[uü]e?rfte|"  # i18n-allow: input vocab
    r"w[uü]e?rde|m[oö]e?ge|mag)\s+{name}\b",  # i18n-allow: input vocab
    r"\b(?:can|could|should|would|will|shall|must|may)\s+{name}\b",
    r"\b(?:puede|podr[ií]a|deber[ií]a|debe)\s+{name}\b",
    r"\b(?:pode|poderia|deveria|deve)\s+(?:o\s+|a\s+)?{name}\b",  # i18n-allow: input vocab
    # "que Alex revise el área" — the Spanish way to order a third party about.
    # Anchored to the START of the utterance on purpose: mid-sentence "que" is
    # the ordinary relative pronoun ("quiero saber que Alex revisó"), and
    # matching it there would turn asking ABOUT a pane into typing at it.
    r"^(?:[¿¡]\s*)?que\s+{name}\b",
    # European Portuguese puts an article in front of a person's name: "que o
    # Alex reveja a área". Same start-of-utterance anchor, same reason.
    r"^que\s+(?:o|a)\s+{name}\b",  # i18n-allow: input vocab
    # The German sentence bracket: name first, handing-over verb last.
    r"\b{name}\b[^.!?]{{0,30}}?\b(?:sagen|bitten|beauftragen|anweisen|"  # i18n-allow: input vocab
    r"[uü]bergeben|weiterleiten|zuweisen|prompten|briefen)\b",  # i18n-allow: input vocab
    # "have Alex review …" / "get Alex to fix …" / "I want Alex to …". The call
    # sign follows IMMEDIATELY: at any distance these verbs are ordinary speech
    # about a pane rather than an order to it ("I have a question about Alex").
    r"\b(?:have|get|need|want)\s+{name}\b",
    r"\b(?:quero|queria|preciso)\s+que\s+(?:o\s+|a\s+)?{name}\b",  # i18n-allow: input vocab
)

# "what is Mika doing?" — a read, never a spawn either. Both word orders are
# covered per language: German and Spanish put the verb before the name ("was
# macht Mika"), English after it ("what is Mika doing").
#
# The optional ``ge`` prefix carries the German PERFECT, which is how spoken
# German asks about finished work at least as often as the present tense asks
# about running work: "was hat Dana gemacht" is the live 2026-07-27 miss, and
# `\bmacht` cannot match inside "gemacht" — there is no word boundary after
# "ge". One prefix covers "gemacht", "getan" and "gearbeitet" at once.
_REPORT_TEMPLATES: tuple[str, ...] = (
    r"\bwas\b[^.!?]{{0,30}}?\b{name}\b[^.!?]{{0,30}}?"
    r"\b(?:ge)?(?:macht|machen|tut|tun|tan|treibt|treiben|arbeitet|arbeiten)\b",
    r"\bwas\b[^.!?]{{0,20}}?"
    r"\b(?:ge)?(?:macht|machen|tut|tun|tan|treibt|treiben|arbeitet|arbeiten)\b"
    r"[^.!?]{{0,20}}?\b{name}\b",
    r"\b(?:what|how)\b[^.!?]{{0,30}}?\b{name}\b[^.!?]{{0,30}}?"
    r"\b(?:doing|done|do|did|up\s+to|going|at|been|built|found|changed)\b",
    r"\b(?:qu[eé]|c[oó]mo)\b[^.!?]{{0,30}}?\b{name}\b[^.!?]{{0,30}}?"
    r"\b(?:hacen?|haciendo|hecho|hizo|hicieron|van?)\b",
    r"\b(?:qu[eé]|c[oó]mo)\b[^.!?]{{0,20}}?"
    r"\b(?:hacen?|haciendo|hecho|hizo|hicieron|van?)\b"
    r"[^.!?]{{0,20}}?\b{name}\b",
    r"\b(?:que|como)\b[^.!?]{{0,30}}?\b{name}\b[^.!?]{{0,30}}?"  # i18n-allow: input vocab
    r"\b(?:faz|fazem|fazer|fez|fizeram|feito|vai|v[aã]o|anda|andam)\b",  # i18n-allow
    r"\b(?:que|como)\b[^.!?]{{0,20}}?"  # i18n-allow: input vocab
    r"\b(?:faz|fazem|fez|fizeram|feito|vai|v[aã]o|anda|andam)\b"  # i18n-allow
    r"[^.!?]{{0,20}}?\b{name}\b",
    r"\b{name}\b[^.!?]{{0,20}}?\b(?:status|fortschritt|progress|estado|progresso)\b",
    r"\b(?:status|fortschritt|progress|estado|progresso)\b[^.!?]{{0,20}}?\b{name}\b",
    r"\bem\s+que\s+ponto\b[^.!?]{{0,20}}?\b{name}\b",  # i18n-allow: input vocab
    # Is it done / is it stuck. Plural included, because two addressed panes
    # get asked about together:
    # "ist Kai fertig?" / "sind Iris und Bruno fertig?"  # i18n-allow: input vocab
    r"\b(?:ist|sind|is|are|est[aá]|est[aá]n)\b\s+{name}\b",  # i18n-allow: input vocab
    r"\b(?:h[aä]ngt|h[aä]ngen|steckt|stecken"  # i18n-allow: input vocab
    r"|stuck|fertig|done|listos?)\b"  # i18n-allow: input vocab
    r"[^.!?]{{0,20}}?\b{name}\b",
    # European Portuguese: "está o Kai pronto?" / "o Kai já está pronto?"
    r"\b(?:est[aá]|est[aã]o)\s+(?:o\s+|a\s+)?{name}\b",  # i18n-allow: input vocab
    r"\b{name}\b\s+(?:j[aá]\s+)?(?:est[aá]|est[aã]o)\s+"  # i18n-allow: input vocab
    r"(?:pront|despachad|terminad|encravad|bloquead)\w*",  # i18n-allow: input vocab
)


def _name_alternatives(name: str) -> str:
    """Regex alternation matching ``name`` and its common transcript garble.

    A call-sign arrives through speech recognition, so "Kai" also shows up as
    "Kay" and "Mika" as "Micah". The phonetic folding in ``names.resolve`` covers
    that for *word* matching; here we only need a pattern loose enough to locate
    the name inside a sentence, and ``resolve`` re-checks the hit afterwards.

    The templates themselves stay anchored on the exact spelling — the garbled
    spellings are handled once, up front, by ``_canonical_text``, so every
    template inherits the tolerance instead of each one re-implementing it.
    """
    escaped = re.escape(name)
    return escaped


def _is_person_of_the_world(text: str, start: int, end: int) -> bool:
    """Whether the word at ``[start:end)`` carries a surname, i.e. is a person.

    Delegated to ``clarify`` so ONE rule decides it, and failure-tolerant on
    purpose: this guard may only ever WITHHOLD a pane reading, so a fault has
    to degrade to "not a person" rather than break detection.
    """
    try:
        from dodaios.agentic_ide.clarify import is_part_of_full_name

        return is_part_of_full_name(text, start, end)
    except Exception:  # noqa: BLE001 - a guard fault must never break a turn
        return False


def _is_outside_world_talk(text: str) -> bool:
    """Whether the turn is about the world rather than the workspace.

    Imported lazily and failure-tolerant on purpose: the guard may only ever
    WITHHOLD a collective address, so a fault here has to degrade to the
    historical behaviour rather than break detection.
    """
    try:
        from dodaios.agentic_ide.clarify import is_outside_world_talk

        return is_outside_world_talk(text)
    except Exception:  # noqa: BLE001 - a guard fault must never break a turn
        return False


def _compile(templates: tuple[str, ...], names: list[str]) -> list[tuple[str, re.Pattern[str]]]:
    out: list[tuple[str, re.Pattern[str]]] = []
    for name in names:
        token = _name_alternatives(name)
        for template in templates:
            try:
                out.append((name, re.compile(template.format(name=token), re.IGNORECASE)))
            except re.error:  # pragma: no cover - a call-sign that breaks regex
                continue
    return out


#: Routing prepositions that may sit directly in front of a call-sign and are
#: part of the addressing, not of the work ("schick das AN Kai").
_ADDRESS_PREPOSITION = r"(?:an|to|a|ao|para|bei|in|[uü]ber|via)"  # i18n-allow: input vocab

#: How people point AT a pane before naming it: "prompt THIS TERMINAL Alex …".
#: Part of the address, never part of the work — leaving it in briefed an agent
#: with "this terminal do a deep dive", which reads like an instruction to open
#: one.
#: Wrapped as ONE optional group on purpose: a trailing ``?`` at the use site
#: would bind to this pattern's last token instead of the whole phrase, making
#: the pane noun mandatory and stripping nothing at all.
_ADDRESS_PANE_NOUN = (
    r"(?:"
    r"(?:(?:this|that|the|dieses?|diesem|das|dem|el|la|ese|este|"  # i18n-allow: input vocab
    r"o|esse|ao|no)\s+)?"  # i18n-allow: input vocab
    r"(?:terminals?|terminales|terminais|panes?|painel|tabs?)\s+"  # i18n-allow: input vocab
    r")?"
)


def _strip_addressing(text: str, *names: str) -> str:
    """The utterance with the addressing preamble and the call-signs removed.

    Takes every addressee at once: with a fan-out the remaining names are part
    of the address list, not part of the work, and leaving them in would have
    the composer brief Iris about Bruno.
    """
    cleaned = re.sub(
        r"\b(?:sag|sage|sagst|tell|dile|d[ií]gale|schick|schicke|send|gib|give|"
        r"frag|frage|ask|lass|let|beauftrage?|assign|env[ií]a|manda|"
        r"prompt\w*|anprompt\w*|instruct\w*|instruy\w*|anweis\w*|"
        r"diz|diga|pede|pergunta|deixa|instrui\w*)\b\s*",  # i18n-allow: input vocab
        " ",
        text,
        flags=re.IGNORECASE,
    )
    for name in names:
        cleaned = re.sub(
            rf"\b{_ADDRESS_PANE_NOUN}{_ADDRESS_PREPOSITION}?\s*"
            rf"{re.escape(name)}\b\s*[,:]?\s*",
            " ",
            cleaned,
            flags=re.IGNORECASE,
        )
    # "…, dass er/sie …" / "…, that it should …" — the subordinating conjunction
    # left over once the addressee is gone.
    cleaned = re.sub(
        r"^\s*(?:und\s+zwar\s+)?(?:dass|damit|that|que)\s+"
        r"(?:er|sie|es|it|he|she|they|ele|ela|eles|elas)?\s*",  # i18n-allow: input vocab
        "",
        cleaned.strip(),
        flags=re.IGNORECASE,
    )
    cleaned = _FILLER_PREFIX_RE.sub("", cleaned.strip())
    return " ".join(cleaned.split())


# Everything that may stand between two call-signs for them to count as ONE
# address list. Deliberately tiny: an enumeration ("Iris und Bruno") is a
# fan-out, whereas two names each carrying their own directive are two separate
# assignments and are found on their own. Anything else is not an enumeration.
# The alternative conjunction ("oder" / "or") is left out on purpose — offering
# a choice between two panes is not an address list. The runs are possessive
# and the second one only follows a conjunction: two adjacent optional runs
# let the engine try every split of a long blank gap (CodeQL
# py/polynomial-redos). The accepted language is unchanged.
_COORDINATION_RE = re.compile(
    r"^[\s,]*+(?:(?:und|and|sowie|plus|y|e|&|\+)[\s,]*+)?$",
    re.IGNORECASE,
)

# Addressing the WHOLE workspace at once ("sag allen …", "tell everyone …").
# Each shape needs the collective word in an ADDRESSING position — after a
# handing-over verb, or opening the sentence in front of a modal. A bare "alle"
# is far too common in ordinary work talk ("mach alle Tests") to be an address.
_EVERYONE_TEMPLATES: tuple[re.Pattern[str], ...] = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\b(?:sag|sage|sagt|sagst|gib|frag|frage|schick|schicke|beauftrage?)\b"
        r"[\s,]*\b(?:allen|alle)\b",
        r"\b(?:tell|ask|give|assign|send)\b[\s,]*"
        r"\b(?:everyone|everybody|them\s+all|all\s+of\s+them)\b",
        r"\b(?:jede[nr]?\s+(?:davon|dieser)|alle\s+davon)\b[^.!?]{0,50}?"
        r"\b(?:prompt\w*|anweis\w*|beauftrag\w*)\b",  # i18n-allow: input vocab
        r"\b(?:prompt\w*|anweis\w*|beauftrag\w*)\b[^.!?]{0,30}?"
        r"\b(?:jede[nr]?\s+(?:davon|dieser)|alle\s+davon)\b",  # i18n-allow: input vocab
        r"\b(?:each\s+(?:one|of\s+them)|all\s+of\s+them)\b[^.!?]{0,50}?"
        r"\b(?:prompt|brief|instruct|assign)\w*\b",
        r"\b(?:prompt|brief|instruct|assign)\w*\b[^.!?]{0,30}?"
        r"\b(?:each\s+(?:one|of\s+them)|all\s+of\s+them)\b",
        # The collective pronoun is the direct object: "prompt all except T2".
        # Requiring the briefing verb immediately beside it avoids reading
        # ordinary work nouns ("fix all tests") as a workspace fan-out.
        r"\b(?:alle|allen)\b(?:[\s,]+(?:terminals?|panes?))?[\s,]*"
        r"\b(?:prompt|brief|anweis|beauftrag)\w*\b",  # i18n-allow: input vocab
        r"\b(?:prompt|brief|instruct|assign)\w*\b[\s,]*"
        r"\b(?:all|everyone|everybody)\b(?:\s+(?:terminals?|panes?))?",
        r"\b(?:prompt|instruy|asigna|encarga)\w*\b[\s,]*(?:a\s+)?"
        r"\b(?:todos|todas)\b(?:\s+(?:terminales|paneles))?",
        r"^(?:und\s+)?\b(?:alle|allen)\b[^.!?]{0,20}?"  # i18n-allow: input vocab
        r"\b(?:soll|sollen|m[uü]ssen|k[oö]nnen)\b",  # i18n-allow: input vocab
        r"^(?:and\s+)?\b(?:everyone|everybody|all\s+of\s+them)\b[^.!?]{0,20}?"
        r"\b(?:should|must|please|can)\b",
        r"\b(?:diles?|preg[uú]nta)\b[\s,]*\b(?:a\s+)?todos\b",
        r"^\b(?:todos|todas)\b[^.!?]{0,20}?\b(?:deben|deber[ií]an)\b",
        # European Portuguese
        r"\b(?:diz|diga|pergunta|pede)\b[\s,]*\b(?:a\s+|aos\s+)?"  # i18n-allow: input vocab
        r"(?:todos|todas)\b",  # i18n-allow: input vocab
        r"\b(?:prompt|instrui|atribui|encarrega)\w*\b[\s,]*(?:a\s+|aos\s+|as\s+)?"  # i18n-allow
        r"\b(?:todos|todas)\b(?:\s+(?:os\s+)?(?:terminais|pain[eé]is))?",  # i18n-allow
        r"^\b(?:todos|todas)\b[^.!?]{0,20}?"  # i18n-allow: input vocab
        r"\b(?:devem|deviam|deveriam|t[eê]m\s+de)\b",  # i18n-allow: input vocab
    )
)

# A named pane can be mentioned precisely because it must NOT receive the
# fleet instruction. These are selection operators, not task negations. The
# difference matters: "prompt T12 not to delete files" still addresses T12,
# while "prompt everyone except T12" addresses everyone else.
_EXCLUSION_CUE_RE = re.compile(
    r"\b(?:außer|ausser|ausgenommen|except(?:\s+for)?|excluding|apart\s+from|"
    r"but\s+not|not|nicht|excepto|salvo|menos|sino|"
    r"exceto|tirando|sem\s+ser)\b",  # i18n-allow: input vocab
    re.IGNORECASE,
)

_EXCLUSION_GAP_RE = re.compile(
    r"^[\s,:;\-]*(?:(?:the|den|dem|die|das|los|las|o|a|os|as)\s+)?"  # i18n-allow
    r"(?:(?:terminals?|terminales|terminais|panes?|tabs?)\s+)?$",
    re.IGNORECASE,
)

_OTHER_PANES_RE = re.compile(
    r"\b(?:alle\s+anderen|all\s+(?:the\s+)?others|everyone\s+else|"
    r"todos\s+los\s+dem[aá]s|todas\s+las\s+dem[aá]s|"
    r"todos\s+os\s+outros|todas\s+as\s+outras)\b",  # i18n-allow: input vocab
    re.IGNORECASE,
)

_COLLECTIVE_EXCEPTION_RE = re.compile(
    r"\b(?:alle|allen)(?:\s+(?:terminals?|panes?))?[\s,]+"
    r"(?:außer|ausser|ausgenommen)|"
    r"\b(?:all|everyone|everybody)(?:\s+(?:terminals?|panes?))?[\s,]+"
    r"(?:except(?:\s+for)?|excluding|apart\s+from|but\s+not)|"
    r"\b(?:todos|todas)(?:\s+(?:los|las))?(?:\s+(?:terminales|paneles))?"
    r"[\s,]+(?:excepto|salvo|menos)|"
    r"\b(?:todos|todas)(?:\s+(?:os|as))?(?:\s+(?:terminais|pain[eé]is))?"  # i18n-allow
    r"[\s,]+(?:exceto|excepto|salvo|menos|tirando)",  # i18n-allow: input vocab
    re.IGNORECASE,
)

_NO_WORK_AFTER_NAME_RE = re.compile(
    r"^[^.!?;]{0,35}\b(?:"
    r"nichts\s+(?:mehr\s+)?(?:machen|tun)|"
    r"nicht\s+(?:mehr\s+)?(?:prompt\w*|weitermach\w*|weiterarbeit\w*)|"
    r"do\s+nothing|nothing\s+to\s+do|"
    r"do\s+not\s+(?:prompt|continue|keep\s+working)|"
    r"not\s+(?:prompt|continue|keep\s+working)|"
    r"nada\s+que\s+hacer|no\s+(?:los?\s+|las?\s+)?"
    r"(?:instruy\w*|asign\w*|contin[uú]\w*)|"
    r"nada\s+(?:para|a)\s+fazer|n[aã]o\s+(?:o\s+|a\s+|os\s+|as\s+)?"  # i18n-allow
    r"(?:instrui\w*|atribu\w*|continu\w*)"  # i18n-allow: input vocab
    r")\b",
    re.IGNORECASE,
)

# Possessive runs: ``\s*[.!?]?\s*`` let the engine try every split of a long
# blank run (CodeQL py/polynomial-redos). The accepted language is unchanged.
_TRAILING_NEGATION_RE = re.compile(
    r"^[\s,:\-]*+(?:(?:aber|mas)\s++)?(?:nicht|not|no|n[aã]o)\s*+[.!?]?+\s*+$",
    re.IGNORECASE,
)

_TASK_AFTER_EXCLUSION_RE = re.compile(
    r"^[\s,:\-]*(?:"
    r"(?:dass|damit)\s+(?:sie|ihr|diese)?\s*|"
    r"that\s+(?:they|those)?\s*|to\s+|"
    r"que\s+(?:ellos|ellas|estos|estas|eles|elas|estes)?\s*"  # i18n-allow
    r")(?P<task>.+)$",
    re.IGNORECASE | re.DOTALL,
)

_OTHER_PANES_TASK_RE = re.compile(
    r"\b(?:alle\s+anderen|all\s+(?:the\s+)?others|everyone\s+else|"
    r"todos\s+los\s+dem[aá]s|todas\s+las\s+dem[aá]s|"
    r"todos\s+os\s+outros|todas\s+as\s+outras)\b[^.!?;,]{0,12}?"  # i18n-allow
    r"\b(?:soll(?:en)?|m[uü]ss(?:en)?|should|must|deben|deber[ií]an|"
    r"devem|deveriam|t[eê]m\s+de)\b\s+"  # i18n-allow: input vocab
    r"(?P<task>[^.!?;,]+)",
    re.IGNORECASE,
)

# A singular pane reference whose meaning comes from the UI rather than from a
# spoken call-sign. This is intentionally narrower than a bare "terminal": it
# requires a demonstrative/definite article or an on-screen word, and is only
# consulted when chat view reports one visible pane. Matching vocabulary, not
# prose, across every supported input locale.
_VISIBLE_TERMINAL_RE = re.compile(
    r"(?:"
    r"\b(?:this|that|the|current|visible|"
    r"dies(?:es|em|en)?|das|der|dem|den|aktuelle[nmrs]?|sichtbare[nmrs]?|"
    r"el|este|ese|actual|visible|"
    r"o|esse|atual|vis[ií]vel)\s+(?:terminal|pane|tab)\b"  # i18n-allow
    r"|"
    r"\b(?:terminal|pane|tab)\b[^.!?]{0,20}?"
    r"\b(?:here|on\s+screen|hier|im\s+bild|aqu[ií]|en\s+pantalla|no\s+ecr[aã])\b"
    r")",
    re.IGNORECASE,
)

_VISIBLE_REPORT_RE = re.compile(
    r"\b(?:"
    r"what|how|status|progress|doing|done|stuck|"
    r"was|wie|status|fortschritt|macht|tut|l[aä]uft|los|fertig|h[aä]ngt|"
    r"qu[eé]|c[oó]mo|estado|progreso|haciendo|hecho|atascado|"
    r"progresso|faz|fazer|feito|encravado"  # i18n-allow: input vocab
    r")\b",
    re.IGNORECASE,
)


def _people_of_the_world(text: str, candidates: list[str]) -> set[str]:
    """Call-signs this utterance uses as a PERSON's first name, not as a pane.

    A call-sign is a single given name, so "Dana Schmidt" is a human being and
    "Dana" is the terminal. Only names whose EVERY occurrence carries a surname
    count: a sentence that says both ("ask Dana whether Dana Schmidt replied")
    still addresses the pane.

    Applied to the REPORT side alone. The acting shapes keep their existing
    evidence untouched, because German capitalizes nouns and "sag Dana
    Bescheid" would read as a surname — withholding a report costs a sentence,
    withholding a prompt costs the user's work.
    """
    as_person: set[str] = set()
    as_pane: set[str] = set()
    for match in _WORD_RE.finditer(text):
        hit = resolve(match.group(0), candidates, fuzzy=False)
        if hit is None:
            continue
        if _is_person_of_the_world(text, match.start(), match.end()):
            as_person.add(hit)
        else:
            as_pane.add(hit)
    return as_person - as_pane


def _questioned_panes(text: str, candidates: list[str]) -> set[str]:
    """Panes a QUESTION asks about purely by naming them, or ``set()``.

    The general form of the report templates, and the reason they no longer
    have to enumerate tenses: what makes "was hat Dana gemacht" a question
    about a terminal is not the verb, it is that a running pane is called Dana
    and the sentence is a question.

    Three conditions, each removing a way of being wrong:

    1. **it is a question** — a trailing "?" or an interrogative opening it.
       A statement that merely mentions a pane is not a request for a status
       report, and the acting branches already own the ones that are;
    2. **the name is CERTAIN** — the exact call-sign or a spelling that folds
       to the same sound. Here the name is the whole case, so the fuzzy band
       is not admissible: measured against the shipping pool, ordinary speech
       reaches it ("unten" scores into "Hunter"), and an uncertain name is the
       clarify path's question to ask, not this path's answer to give;
    3. **it is not a person's full name** — "was hat Dana Schmidt gemacht" is
       about a human being, and a surname is the signal that says so.

    A question that HANDS WORK OVER is none of this branch's business, however
    it is worded. Politeness is the ordinary way to give an order out loud —
    "could you please prompt this terminal Alex, do a deep dive …?" is an
    instruction with a question mark on it — and reading it as a status request
    is how the live 2026-07-27 turn ended with an idle terminal and a spoken
    claim that the agent had been briefed. The anchored templates catch these
    when the verb sits near the name; ``_BRIEFING_VERB_RE`` catches the rest.
    """
    if not candidates:
        return set()
    if not (text.rstrip().endswith("?") or _QUESTION_OPENER_RE.search(text.lstrip())):
        return set()
    if _BRIEFING_VERB_RE.search(text):
        return set()
    return {name for _, _, name in _mentions(text, candidates, fuzzy=False)} - _people_of_the_world(
        text, candidates
    )


def _coordinated_group(
    mentions: list[tuple[int, int, str]], text: str, anchors: set[str]
) -> set[str]:
    """``anchors`` plus every call-sign enumerated next to one of them.

    "Sag Iris und Bruno, sie sollen …" carries the addressing shape on Iris
    alone; Bruno is addressed by standing in the same list. Walking neighbours
    transitively covers "Iris, Bruno und Casey" without a list-length special
    case.
    """
    group = set(anchors)
    changed = True
    while changed:
        changed = False
        for (_, prev_end, prev_name), (next_start, _, next_name) in zip(
            mentions, mentions[1:], strict=False
        ):
            if not _COORDINATION_RE.match(text[prev_end:next_start]):
                continue
            if prev_name in group and next_name not in group:
                group.add(next_name)
                changed = True
            elif next_name in group and prev_name not in group:
                group.add(prev_name)
                changed = True
    return group


def _excluded_by_cue(text: str, mentions: list[tuple[int, int, str]]) -> set[str]:
    """Names immediately following an explicit set-subtraction cue."""
    anchors: set[str] = set()
    for cue in _EXCLUSION_CUE_RE.finditer(text):
        for start, _, name in mentions:
            if start < cue.end():
                continue
            if _EXCLUSION_GAP_RE.fullmatch(text[cue.end() : start]):
                anchors.add(name)
            break
    return _coordinated_group(mentions, text, anchors)


def _coordination_groups(
    mentions: list[tuple[int, int, str]], text: str
) -> list[list[tuple[int, int, str]]]:
    """Partition mentioned names into adjacent spoken enumerations."""
    if not mentions:
        return []
    groups = [[mentions[0]]]
    for previous, current in zip(mentions, mentions[1:], strict=False):
        if _COORDINATION_RE.match(text[previous[1] : current[0]]):
            groups[-1].append(current)
        else:
            groups.append([current])
    return groups


def _excluded_by_no_work_clause(text: str, mentions: list[tuple[int, int, str]]) -> set[str]:
    """Names in a collective sentence whose clause says Jarvis should skip them."""
    excluded: set[str] = set()
    for group in _coordination_groups(mentions, text):
        suffix = text[group[-1][1] :]
        sentence = re.split(r"[.!?;]", suffix, maxsplit=1)[0]
        if _NO_WORK_AFTER_NAME_RE.search(sentence) or _TRAILING_NEGATION_RE.fullmatch(
            suffix.strip()
        ):
            excluded.update(name for _, _, name in group)
    return excluded


def _selection_instruction(
    text: str,
    mentions: list[tuple[int, int, str]],
    excluded: set[str],
) -> str:
    """Best-effort task text after a target selector and its exception list."""
    excluded_mentions = [item for item in mentions if item[2] in excluded]
    if excluded_mentions:
        suffix = text[max(end for _, end, _ in excluded_mentions) :].strip()
        match = _TASK_AFTER_EXCLUSION_RE.match(suffix)
        if match:
            task = " ".join(match.group("task").split())
            if len(task) >= _MIN_INSTRUCTION_CHARS:
                return task
    if match := _OTHER_PANES_TASK_RE.search(text):
        task = " ".join(match.group("task").split())
        if len(task) >= _MIN_INSTRUCTION_CHARS:
            return task
    mentioned_names = [name for _, _, name in mentions]
    return _useful_instruction(text, *mentioned_names)


def detect_all(user_text: str, *, names: list[str] | None = None) -> list[TerminalIntent]:
    """Every terminal this turn addresses, in the order the utterance names them.

    Live failure this exists for (voice session 2026-07-26 09:18): "kannst du
    bitte Iris und Bruno beide in Deep Dive geben …" reached Iris only. The
    detector returned on its first match, so a second addressee was not merely
    missed — it could not be represented. Reporting was worse than the miss:
    the readback named one pane, the provider re-used both names from the
    question, and the user was told two agents were working when one was.

    A call-sign joins the result in one of three ways, in falling confidence:

    1. it carries an addressing shape itself ("tell Bruno to …") — its own
       assignment;
    2. it is enumerated beside such a name ("Iris und Bruno") — it shares the
       instruction;
    3. nobody carries a shape, but the utterance names panes and reads as an
       instruction — the singular path's last resort, widened to every name
       mentioned, because "Iris und Bruno … analysieren" addresses both by
       exactly the same evidence.

    Collective address ("sag allen …") returns every running pane.
    """
    text = (user_text or "").strip()
    if len(text) < 3:
        return []
    candidates = _running_names() if names is None else list(names)
    if not candidates:
        return []

    # Everything below reads the CANONICAL utterance — same words, but every
    # same-sounding spelling of a call-sign replaced by the call-sign itself, so
    # a transcript that wrote "Elis" is matched by the templates built for
    # "Ellis". Only ``utterance`` keeps the user's original wording, because
    # that is what the prompt composer must read back.
    working = _canonical_text(text, candidates)

    # A report question is checked first: "what is Kai doing?" also matches the
    # looser "ist Kai …" directive shape, and answering it as a prompt would type
    # the question into the agent.
    # A first name carrying a surname is a human being, so it is struck from
    # the READ side before anything else looks at it. Without this, widening
    # the report shapes to the German perfect turned "was hat Dana Schmidt
    # gemacht" — a question about a person — into a status request for the
    # pane called Dana.
    people = _people_of_the_world(working, candidates)
    report_anchors = {
        name for name, pattern in _compile(_REPORT_TEMPLATES, candidates) if pattern.search(working)
    } - people
    prompt_anchors = {
        name
        for name, pattern in _compile(_DIRECTIVE_TEMPLATES, candidates)
        if pattern.search(working)
    }
    # The weaker shapes need the utterance to describe work as well; see
    # ``_WEAK_DIRECTIVE_TEMPLATES`` for why each of them cannot stand alone.
    weak_prompt_anchors: set[str] = set()
    if _looks_like_instruction(working) or _BRIEFING_VERB_RE.search(working):
        weak_prompt_anchors = {
            name
            for name, pattern in _compile(_WEAK_DIRECTIVE_TEMPLATES, candidates)
            if pattern.search(working)
        }
    mentions = _mentions(working, candidates)
    explicit_exclusions = _excluded_by_cue(working, mentions)
    no_work_exclusions = _excluded_by_no_work_clause(working, mentions)
    collective = (
        any(pattern.search(working) for pattern in _EVERYONE_TEMPLATES)
        or bool(_COLLECTIVE_EXCEPTION_RE.search(working) and explicit_exclusions)
        or bool(_OTHER_PANES_RE.search(working) and no_work_exclusions)
    )
    exclusions = explicit_exclusions | (no_work_exclusions if collective else set())

    # The collective address reaches EVERY open pane, so it is the costliest
    # thing a misheard word can trigger — a question about a public figure that
    # speech recognition turned into "sag allen …" would brief the whole
    # workspace with it. Checked here rather than inside the templates because
    # it is a property of the sentence, not of any one addressing shape.
    if collective and not _is_outside_world_talk(working):
        kind = (
            KIND_REPORT
            if report_anchors and not (prompt_anchors or weak_prompt_anchors)
            else KIND_PROMPT
        )
        selected = [name for name in candidates if name not in exclusions]
        if not selected:
            return []
        shared = (
            "" if kind == KIND_REPORT else _selection_instruction(working, mentions, exclusions)
        )
        return [
            TerminalIntent(
                terminal=name,
                kind=kind,
                instruction=shared,
                utterance=text,
            )
            for name in selected
        ]

    if report_anchors:
        kind = KIND_REPORT
        anchors = report_anchors
    elif prompt_anchors:
        kind = KIND_PROMPT
        anchors = prompt_anchors
    elif weak_prompt_anchors:
        # Above the question branch on purpose: politeness and the German
        # sentence bracket both produce sentences that END in a question mark
        # while HANDING WORK OVER, and reading those as status requests is the
        # exact failure this whole area keeps coming back to. Below the report
        # shapes, so "ist Alex fertig?" is untouched.
        kind = KIND_PROMPT
        anchors = weak_prompt_anchors
    elif asked_about := _questioned_panes(working, candidates):
        # A QUESTION that names a running pane is about that pane. This is the
        # maintainer's own rule (2026-07-27): while a coding workspace is open,
        # a call-sign belongs to the terminal carrying it, even though somebody
        # out in the world shares the name.
        #
        # It exists because the template lists above can only ever cover the
        # verbs somebody thought of, and the live miss proved how thin that
        # cover is: "was hat Dana gemacht" — ordinary spoken German, perfect
        # tense — matched no report shape, so the turn was not the workspace's
        # at all and the live model answered that it did not know any Dana.
        # Every tense, every phrasing and every locale would each have needed
        # its own template; the NAME is the evidence that generalises.
        #
        # Safe to be this generous only because a report is READ-ONLY: the
        # caller answers from what the pane printed and never types into it.
        # The acting branches keep their stricter evidence, which is why this
        # sits BELOW them — an utterance carrying a real addressing shape is
        # still that shape, question mark or not.
        kind = KIND_REPORT
        anchors = asked_about
        mentions = [item for item in mentions if item[2] in asked_about]
    elif mentions and (_looks_like_instruction(working) or _BRIEFING_VERB_RE.search(working)):
        # Last resort: the utterance names terminals and reads as an
        # instruction. Requiring a verb keeps a passing mention ("Alex is a
        # nice name") from being addressed. A briefing verb counts as that verb
        # in its own right — "prompt Alex" is a complete order even though the
        # work itself is described with nouns.
        #
        # This is the ONLY branch where the call-sign is the whole case: no
        # "tell X to …", no "X should …" — just a name and a verb. That makes
        # it the branch a merely SIMILAR word can win, and the names are short
        # enough for ordinary speech to score close: measured against the
        # shipping pool "unten" reaches "Hunter" and "dann" reaches "Dana"; the
        # "keine" once reached "Kai" and briefed an unnamed agent.  # i18n-allow: transcript tokens
        # So here — and only here — the name has
        # to be exact (or fold to the same sound, which is what carries a
        # garbled transcript). An addressing shape, being independent evidence,
        # still admits a fuzzy call-sign in the branches above.
        certain = _mentions(working, candidates, fuzzy=False)
        if not certain:
            return []
        mentions = certain
        kind = KIND_PROMPT
        anchors = {name for _, _, name in certain}
    else:
        return []

    anchors -= explicit_exclusions
    addressed = _coordinated_group(mentions, working, anchors) - explicit_exclusions
    ordered = [name for _, _, name in mentions if name in addressed]
    # An anchor matched by a template but never located as a word (a garbled
    # transcript the templates still caught) keeps its place at the end.
    ordered += [name for name in anchors if name not in ordered]

    shared = (
        ""
        if kind == KIND_REPORT
        else (
            _selection_instruction(working, mentions, explicit_exclusions)
            if explicit_exclusions
            else _useful_instruction(working, *ordered)
        )
    )
    return [
        TerminalIntent(terminal=name, kind=kind, instruction=shared, utterance=text)
        for name in ordered
    ]


def detect(user_text: str, *, names: list[str] | None = None) -> TerminalIntent | None:
    """The terminal this turn is about, or ``None``.

    The singular view of ``detect_all`` — the first addressee. Kept because the
    precedence gates (``owns_turn``, ``detect_spawn``, ``spawn_gate``) only ever
    ask *whether* the workspace owns this turn, and one answer is cheaper to
    reason about than a list. Both derive from one detector so they cannot drift
    into disagreeing about an utterance.

    ``names`` is injectable so tests (and callers that already hold the session)
    do not need the process-wide registry.
    """
    found = detect_all(user_text, names=names)
    return found[0] if found else None


def detect_visible(
    user_text: str,
    *,
    terminal: str | None = None,
    names: list[str] | None = None,
) -> TerminalIntent | None:
    """Resolve "this terminal" to the one pane visibly filling chat view.

    Explicit call-signs always win. With no supplied ``terminal`` the active
    session is consulted, but only its ephemeral chat-stage context; grid view
    deliberately has no implicit target.
    """
    text = (user_text or "").strip()
    if len(text) < 3 or _VISIBLE_TERMINAL_RE.search(text) is None:
        return None
    candidates = _running_names() if names is None else list(names)
    if not candidates:
        return None
    # "Prompt T1, not this terminal" and every ordinary explicit address keep
    # the established resolver's answer, even while another pane is on stage.
    if detect_all(text, names=candidates):
        return None
    selected = terminal
    if selected is None:
        try:
            from dodaios.agentic_ide.session import get_registry

            current = get_registry().session
            pane = current.contextual_terminal() if current is not None else None
            selected = pane.name if pane is not None else None
        except Exception:  # noqa: BLE001 - optional UI context, never fatal
            return None
    if not selected or selected not in candidates:
        return None
    if _BRIEFING_VERB_RE.search(text):
        kind = KIND_PROMPT
    elif _VISIBLE_REPORT_RE.search(text):
        kind = KIND_REPORT
    elif _looks_like_instruction(text):
        kind = KIND_PROMPT
    else:
        return None
    return TerminalIntent(
        terminal=selected,
        kind=kind,
        instruction=text if kind == KIND_PROMPT else "",
        utterance=text,
    )


def _useful_instruction(text: str, *names: str) -> str:
    """The stripped instruction, or the whole utterance when stripping over-ate."""
    stripped = _strip_addressing(text, *names)
    return stripped if len(stripped) >= _MIN_INSTRUCTION_CHARS else text

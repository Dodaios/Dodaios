"""``detect_spawn`` and the questions asked about a spawn request: split, distribute, own.

Moved word for word out of :mod:`dodaios.agentic_ide.intent`, which keeps the public names.
"""

from __future__ import annotations

import re

from dodaios.agentic_ide import intent as _i
from dodaios.agentic_ide.intent_parts.agent_names import _canonical_agent
from dodaios.agentic_ide.intent_parts.shared import (
    _ADDITIVE_NEAR_GAP,
    _ADDITIVE_RE,
    _COUNT_AGENT_MAX_GAP,
    _DISTRIBUTIVE_PREDICATE_RE,
    _INSTRUCTION_VERB_RE,
    _PANE_NOUN_RE,
    _QUESTION_DISCOURSE_PREFIX_RE,
    _QUESTION_OPENER_RE,
    SpawnGroup,
    SpawnTerminalsRequest,
    UncertainCli,
    _canonical_text,
    _mentions,
    _running_names,
)
from dodaios.agentic_ide.intent_parts.spawn_parse import (
    _AGENT_NOUN_RE,
    _BACKGROUND_RE,
    _count_tokens,
    _fleet_brief_search,
    _leading_task,
    _merge_groups,
    _spawn_regions,
    _spoken_correction_suffix,
    _spoken_count,
    _spoken_groups,
    _uncertain_clis,
    _unsupported_clis,
)
from dodaios.agentic_ide.intent_parts.terminal_detect import detect
from dodaios.agentic_ide.names import spoken_positions


def spawn_includes_task(user_text: str) -> bool:
    """Whether a pane-spawn request also tells the new fleet to do work."""
    text = _spoken_correction_suffix((user_text or "").strip())
    regions = _spawn_regions(text)
    if not regions:
        # The terminal-noun-free agent-fleet form can still carry a task.
        request = detect_spawn(text)
        return request is not None and bool(_INSTRUCTION_VERB_RE.search(text))
    # Work can only ever FOLLOW the whole fleet description. Measuring from
    # the first clause's anchor read a later "… und mach noch drei Codex
    # Terminals auf" clause as the new panes' coding task — fresh agents
    # briefed to open terminals (live 2026-08-12, see ``_spawn_regions``).
    last = regions[-1]
    remainder = text[last.start + len(last.parse_text) :]
    if _fleet_brief_search(remainder) or _INSTRUCTION_VERB_RE.search(remainder):
        return True
    return bool(_leading_task(text, regions[0]))


def _is_agent_fleet(text: str, names: list[str] | None) -> bool:
    """True for a fleet request that says "agents" instead of "terminals".

    The mandatory pane noun is what makes claiming a turn safe, and it stays
    mandatory for everything but this one narrow shape. The maintainer's own
    phrasing for a fleet does not contain it (2026-07-26): "can you spawn five
    deep-dive agents that analyse X, and divide it across different areas" —
    which opened nothing at all, because the sentence names no terminal and the
    background path does not divide work across panes either.

    All four conditions must hold, and each one removes a way of being wrong:

    1. a workspace is OPEN — with nowhere to put them, a fleet request really is
       the background path's;
    2. the wording is not explicitly about a background worker;
    3. SEVERAL agents are asked for — one agent on one job is exactly what a
       mission worker is;
    4. the sentence carries fleet semantics: divide the work between them, or
       name the coding CLI to run. A background mission is never described as
       "split across five agents by area".
    """
    running = _running_names() if names is None else list(names)
    if not running:
        return False
    if _BACKGROUND_RE.search(text):
        return False
    if _AGENT_NOUN_RE.search(text) is None:
        return False
    if _spoken_count(text) < 2:
        return False
    return wants_split(text) or _i._AGENT_RE.search(text) is not None


def _briefed_position_only(parse_text: str) -> bool:
    """Whether the clause briefs a pane named BY POSITION, not sizes a fleet.

    The live 2026-08-12 failure this pins: "prompt … terminal tft zwei, dass
    es ein deep dive machen soll" — speech recognition mangled the call-sign
    "T2" into "tft zwei", the addressing detector found no pane, and the
    number that was the pane's NAME was then re-read here as a fleet size:
    two fresh panes opened and were briefed while the addressed one sat idle.

    Word order is what separates the two readings. A fleet size stands in
    FRONT of the pane noun ("öffne zwei Terminals"); a position stands BEHIND
    it ("Terminal zwei"), and ``spoken_positions`` is the one authority on
    that shape. So when the clause carries a briefing verb and the number the
    spawn path would read as its count — the FIRST one, which is
    ``_spoken_count``'s contract — is part of a spoken position, it is a
    brief for an existing pane, never a spawn, even when no pane answers to
    that position: falling through to the ordinary brain, which can say
    "there is no terminal two", beats opening a fleet the user never asked
    for.

    One exception keeps mixed sentences honest: a number OUTSIDE every
    position that still reads as a fleet size of its own — fronting a pane
    noun or a CLI name ("… und öffne noch drei Terminals"), or hugging an
    additive when the noun is elided ("… öffne noch drei", "open three
    more") — keeps the spawn half of such a clause alive. The additive is
    deliberately the ONLY elision evidence: open-verb stems double as task
    vocabulary ("mach einen Deep-Dive-Report" briefs, it does not open), so
    a verb near the number proves nothing. A stray task word that merely
    doubles as a number ("dass es EIN deep dive machen soll") shows none of
    those shapes and vetoes nothing.
    """  # i18n-allow: quoted spoken input
    if _fleet_brief_search(parse_text) is None:
        return False
    positions = spoken_positions(parse_text)
    if not positions:
        return False
    counts = _count_tokens(parse_text)
    if not counts:
        return False

    def _covered(c_start: int, c_end: int) -> bool:
        return any(start <= c_start and c_end <= end for start, end, _n in positions)

    if not _covered(counts[0][0], counts[0][1]):
        return False
    for c_start, c_end, _value in counts:
        if _covered(c_start, c_end):
            continue
        ahead = parse_text[c_end : c_end + _COUNT_AGENT_MAX_GAP]
        if _PANE_NOUN_RE.search(ahead) or _i._AGENT_RE.search(ahead):
            return False
        near_before = parse_text[max(0, c_start - _ADDITIVE_NEAR_GAP) : c_start]
        near_after = parse_text[c_end : c_end + _ADDITIVE_NEAR_GAP]
        if _ADDITIVE_RE.search(near_before) or _ADDITIVE_RE.search(near_after):
            return False
    return True


def _mask_spoken_positions(text: str) -> str:
    """``text`` with every spoken pane position blanked to spaces.

    The count fallback in ``detect_spawn`` reads the FIRST number of the
    clause, and a position carries a number that is a pane's NAME, not a
    size: "öffne Terminal 2" asks for one pane, spoken while looking at the
    grid — the open-verb sibling of the briefed shape above, and the same
    live 2026-08-12 misreading one verb over. Blanking rather than removing
    keeps every offset stable for the shapes parsed around it.
    """  # i18n-allow: quoted spoken input
    out = text
    for start, end, _number in spoken_positions(text):
        out = f"{out[:start]}{' ' * (end - start)}{out[end:]}"
    return out


def detect_spawn(user_text: str, *, names: list[str] | None = None) -> SpawnTerminalsRequest | None:
    """A request to open more terminals, or ``None``.

    ``names`` is the live call-signs (injectable for tests). They are needed for
    one decision only: an utterance that ADDRESSES a pane is that pane's prompt,
    even when it mentions terminals: telling a named pane to open a terminal is
    work for THAT pane, not a request for another one. Addressing therefore wins,
    and it is checked here so both callers inherit the same order.
    """
    original = (user_text or "").strip()
    if len(original) < 6:
        return None
    # A spoken self-correction RETRACTS everything in front of it, so the
    # corrected request is parsed and the withdrawn half never opens a pane.
    # ``utterance`` keeps the user's full words either way — the readback and
    # any follow-up question must be able to quote what was actually said.
    text = _spoken_correction_suffix(original)
    regions = _spawn_regions(text)
    span = regions[0] if regions else None
    agent_fleet = span is None and _is_agent_fleet(text, names)
    if span is None and not agent_fleet:
        return None
    # A fast follow-up can be recombined with the previous completed turn by
    # the voice continuation window. Judge the clause that actually requests
    # panes, not an unrelated earlier question (live 2026-08-09: "Was geht
    # ab? ... bitte 5 Cloth-Code-Terminal spawnen" was sent to a background
    # worker). A real information question still starts inside ``parse_text``
    # and remains vetoed.
    question_scope = span.parse_text if span is not None else text
    question_scope = _QUESTION_DISCOURSE_PREFIX_RE.sub("", question_scope)
    if _QUESTION_OPENER_RE.search(question_scope) is not None:
        return None
    addressed_text = span.parse_text if span is not None else text
    addressed_before_spawn = (
        span is not None and span.start > 0 and detect(text[: span.start], names=names) is not None
    )
    if addressed_before_spawn or detect(addressed_text, names=names) is not None:
        return None

    # One scope per fleet clause: "Öffne zwei Terminals. Mach noch drei Codex
    # Terminals auf" is ONE request said in two sentences, and reading only
    # the first opened it partially — with the second sentence handed to the
    # fresh panes as their coding task (live 2026-08-12, ``_spawn_regions``).
    scopes = [region.parse_text for region in regions] or [text]

    if _briefed_position_only(scopes[0]):
        return None

    unsupported: list[str] = []
    uncertain_cli: list[UncertainCli] = []
    collected: list[SpawnGroup] = []
    for scope in scopes:
        for label in _unsupported_clis(scope):
            if label not in unsupported:
                unsupported.append(label)
        for item in _uncertain_clis(scope):
            if all(item.spoken != seen.spoken for seen in uncertain_cli):
                uncertain_cli.append(item)
        collected.extend(_spoken_groups(scope))

    groups = _merge_groups(collected)
    if groups:
        return SpawnTerminalsRequest(
            count=sum(g.count for g in groups),
            agent=groups[0].agent,
            utterance=original,
            groups=groups,
            unsupported=tuple(unsupported),
            uncertain_cli=tuple(uncertain_cli),
        )

    if unsupported and not groups:
        # Everything that was counted was counted for a CLI this workspace does
        # not have. Falling through would read the number again and open that
        # many panes of whatever CLI happened to be inherited — refusing the
        # request by name and then granting it anyway, which is two answers to
        # one question. No groups means no panes; the caller says why.
        return SpawnTerminalsRequest(
            count=0,
            agent=None,
            utterance=original,
            groups=(),
            unsupported=tuple(unsupported),
            uncertain_cli=tuple(uncertain_cli),
        )

    agent_match = _i._AGENT_RE.search(scopes[0])
    agent: str | None = None
    if agent_match is not None:
        agent = _canonical_agent(agent_match.group("agent"))
    # A number inside a spoken position is the pane's NAME and never feeds
    # the fallback: "öffne Terminal 2" opens ONE pane.  # i18n-allow: quoted spoken input
    count = _spoken_count(_mask_spoken_positions(scopes[0]))
    return SpawnTerminalsRequest(
        count=count,
        agent=agent,
        utterance=original,
        groups=(SpawnGroup(count=count, agent=agent),),
        unsupported=tuple(unsupported),
        uncertain_cli=tuple(uncertain_cli),
    )


# --------------------------------------------------------------------------- #
# "…and split the work between you"                                            #
# --------------------------------------------------------------------------- #
# Addressing several panes does not by itself mean dividing the task. "Both of
# you run the tests" is ONE order for two agents; planning a split there would
# spend a provider call to invent two different jobs the user never asked for.
# So a split is only ever an EXPLICIT request.
#
# The trap this detector is shaped around: "aufteilen" / "split" is also
# ordinary coding work ("split the module into two files"). A verb alone is
# therefore not enough — the sentence must also say WHO the work is divided
# between, or into WHAT KIND of parts. Both of those distinguish dividing a
# task across agents from dividing a file into modules.

_DIVIDE_VERB_RE = re.compile(
    r"\b(?:teil\w*|aufteil\w*|verteil\w*|split|splits|divide|divides|"
    r"distribute|reparte|repartan|repartir|dividan|divid[ií]d|"
    r"divide[mi]?|dividam|reparti\w*|distribu[ií]\w*)\b",  # i18n-allow: input vocab
    re.IGNORECASE,
)

#: Who the work is divided between — the agents themselves.
_DIVIDE_RECIPIENT_RE = re.compile(
    r"\b(?:unter\s+euch|untereinander|euch|between\s+you|among\s+"
    r"you(?:rselves)?|entre\s+(?:vosotros|ustedes)|"
    r"entre\s+(?:v[oó]s|voc[eê]s|eles|elas|si))\b",  # i18n-allow: input vocab
    re.IGNORECASE,
)

#: What kind of parts the work is divided INTO. Deliberately about subject
#: areas, never about code units ("modules", "files", "functions") — dividing
#: those is the work itself, not a plan for the fleet.
_DIVIDE_AREA_RE = re.compile(
    r"\b(?:aufgabenbereich\w*|bereich\w*|themen\w*|themengebiet\w*|"
    r"schwerpunkt\w*|areas?|topics?|domains?|workstreams?|"
    r"[aá]reas?|temas?|dom[ií]nios?)\b",  # i18n-allow: input vocab
    re.IGNORECASE,
)

#: "each of you takes a different part" — the same request without a verb.
_DIVIDE_EACH_RE = re.compile(
    r"\b(?:jede[rn]?\s+von\s+euch|jede[rn]?\s+einzelne|each\s+of\s+you|"
    r"each\s+one|cada\s+uno|cada\s+um)\b[^.!?]{0,40}?"
    r"\b(?:ander\w*|different|separate|own|distinto\w*|diferente\w*|propio|"
    r"pr[oó]pri[oa])\b",  # i18n-allow: input vocab
    re.IGNORECASE,
)


def wants_split(user_text: str) -> bool:
    """True when the user asked for the work to be DIVIDED across the agents.

    Not a question about how many panes are addressed — that is ``detect_all``.
    This answers the separate question of whether they should all do the same
    thing or different things, which is the difference between one composed
    prompt reused N times and a planned division of labour (``work_split``).
    """
    text = (user_text or "").strip()
    if len(text) < 6:
        return False
    if _DIVIDE_EACH_RE.search(text):
        return True
    if not _DIVIDE_VERB_RE.search(text):
        return False
    return bool(_DIVIDE_RECIPIENT_RE.search(text) or _DIVIDE_AREA_RE.search(text))


# --------------------------------------------------------------------------- #
# "one fixes the macOS bug, one fixes the Linux bug"                           #
# --------------------------------------------------------------------------- #
# The user enumerating the division THEMSELVES. ``wants_split`` catches the
# request to divide ("teilt es unter euch auf"); this catches a division
# already made. Both must end in the same place — the split planner — because
# the panes need DIFFERENT briefs either way: delivering the whole enumeration
# to every pane is how two fresh agents both fixed the macOS bug while the
# Linux bug sat unclaimed (maintainer report 2026-08-12).
#
# The trap: "one"/"einer" is among the most ordinary words there are, and the
# fleet description itself counts panes with it ("one Codex"). Two conditions
# keep it honest — and the callers only ever pass the TASK text (the remainder
# behind every fleet clause), never the raw utterance:
#
# 1. the enumerator must OPEN its clause: start of text, or directly behind
#    a comma/semicolon/colon or a coordination ("and"/"und"/"y"). "bug one"
#    and "Terminal eins" never stand there;
# 2. it must carry its own predicate inside its clause — an instruction verb,
#    a modal, or the elided-verb complement ("und einer auf Linux", where the
#    preposition does the pointing). "The other"/"der andere" is exempt from
#    the predicate: that word pair has no counting reading at all, so it is
#    distributive on its own ("one takes the backend, the other the
#    frontend").
#
# Two qualifying enumerators are the evidence; one is an ordinary sentence.

_DISTRIBUTIVE_PREFIX = r"(?:^|[,;:]|\b(?:und|and|y|e)\b)\s*"  # i18n-allow: input vocab

_DISTRIBUTIVE_ONE_RE = re.compile(
    _DISTRIBUTIVE_PREFIX
    + r"(?:ein(?:e[rs]?|s)?|one(?:\s+of\s+(?:them|you))?|un[oa]|"  # i18n-allow: input vocab
    r"(?:(?:der|die|das|the|el|la)\s+)?"  # i18n-allow: input vocab
    r"(?:erste[rs]?|zweite[rs]?|dritte[rs]?|vierte[rs]?|"  # i18n-allow: input vocab
    r"first|second|third|fourth|"
    r"primer[oa]?|segund[oa]?|tercer[oa]?)|"
    r"um(?:\s+deles)?|uma(?:\s+delas)?|"  # i18n-allow: input vocab
    r"(?:(?:o|a)\s+)?(?:primeir[oa]|terceir[oa]|quart[oa]))\b",  # i18n-allow: input vocab
    re.IGNORECASE,
)

_DISTRIBUTIVE_OTHER_RE = re.compile(
    _DISTRIBUTIVE_PREFIX
    + r"(?:(?:der|die|das)\s+andere[nrs]?|the\s+other(?:\s+one)?|"  # i18n-allow: input vocab
    r"(?:el\s+|la\s+)?otr[oa]|(?:o\s+|a\s+)?outr[oa])\b",  # i18n-allow: input vocab
    re.IGNORECASE,
)

#: How far an enumerator's predicate may sit behind it, within its clause.
_DISTRIBUTIVE_PREDICATE_REACH = 60


def _distributive_clause(text: str, start: int) -> str:
    window = text[start : start + _DISTRIBUTIVE_PREDICATE_REACH]
    return re.split(r"[.!?;]", window, maxsplit=1)[0]


def distributes_tasks(task_text: str) -> bool:
    """True when the task hands each pane a DIFFERENT job by enumeration.

    Consulted on the extracted TASK text of a fleet brief (never the raw
    utterance — the fleet description counts panes with the same words). A
    True here routes the brief through the split planner, exactly like
    ``wants_split``, so every pane receives its own slice instead of the whole
    enumeration.
    """
    text = (task_text or "").strip()
    if len(text) < 12:
        return False
    heads = 0
    for match in _DISTRIBUTIVE_ONE_RE.finditer(text):
        clause = _distributive_clause(text, match.end())
        if _INSTRUCTION_VERB_RE.search(clause) or _DISTRIBUTIVE_PREDICATE_RE.search(clause):
            heads += 1
            if heads >= 2:
                return True
    heads += sum(1 for _ in _DISTRIBUTIVE_OTHER_RE.finditer(text))
    return heads >= 2


#: "both of you", "you two", "all three of them", "die zwei Terminals". What
#: these have in common is a COUNT the utterance states out loud, which is the
#: only evidence that survives a call-sign speech recognition mangled beyond
#: recognition. Matching *input vocabulary*, not prose.
_PLURAL_ADDRESS_RE = re.compile(
    r"\b(?:"
    # explicit "both" / "all of you", in every supported language
    r"beide[nsr]?|alle\s+beide|ihr\s+(?:beide[nr]?|zwei|drei|vier)|euch\s+beide[nr]?|"
    r"both(?:\s+of\s+(?:you|them))?|all\s+(?:of\s+)?(?:you|them)|you\s+(?:two|three|four)|"
    r"ambos|ambas|los\s+dos|las\s+dos|ustedes\s+dos|"
    r"os\s+dois|as\s+duas|voc[eê]s\s+dois|todos\s+os\s+tr[eê]s|"  # i18n-allow: input vocab
    # a spoken count next to what is being counted
    r"(?:zwei|drei|vier|f[üu]nf|two|three|four|five|dos|tres|cuatro|cinco|"
    r"dois|duas|tr[eê]s|quatro|[2-9])\s+"  # i18n-allow: input vocab
    r"(?:der\s+|die\s+|von\s+den\s+|of\s+the\s+|de\s+los\s+|dos\s+|das\s+)?"
    r"(?:terminals?|terminales|terminais|panes?|agent(?:s|en|es)?|"  # i18n-allow
    r"instanz\w*|instances?|inst[aâ]ncias)"  # i18n-allow: input vocab
    r")\b",
    re.IGNORECASE,
)


def expects_several(user_text: str) -> bool:
    """True when the utterance says out loud that MORE THAN ONE pane is meant.

    The one signal that outlives a garbled call-sign. Live 2026-07-27 19:07:
    "Alexa and Dave should both do a deep dive" — "Alexa" was recoverable as
    Alex, "Dave" matched no pane at any threshold, and the turn quietly briefed
    one agent while the user watched for two. Nothing in the name resolver can
    fix that; the word "both" can, because it says the count independently of
    whether either name survived transcription.

    Deliberately narrow: an explicit "both/all of you/you two", or a spoken
    number standing next to the thing being counted. A bare plural noun does
    NOT qualify — "look at the terminals" states no count.
    """
    text = (user_text or "").strip()
    if len(text) < 6:
        return False
    return bool(_PLURAL_ADDRESS_RE.search(text))


def _spawn_words_describe_pane_work(text: str, candidates: list[str]) -> bool:
    """True when the spawn vocabulary describes what a PANE should do.

    The tie-breaker for the one utterance shape the vehicle stand-down below
    cannot read: telling a coding agent to fan out. "Sub-agent" is not Jarvis
    vocabulary in this workspace — it is what every agentic coding CLI calls its
    own parallel helpers, and asking for them is among the most ordinary things
    a user says to a pane. Live failure 2026-07-27 (voice session 20:00): "let
    Alex and Ellis do a deep dive … and they should spawn swarms of sub-agents"
    named two running panes, was detected as an instruction to both — and was
    then handed to a background mission worker anyway, because the sentence
    contained "sub-agents" and "spawn". Both terminals sat idle.

    The signal is WORD ORDER, and it is the same one a listener uses:

    * "spawn an agent that helps Kai" — the vehicle word OPENS the request, the
      call-sign is what the new agent is for. An order to Jarvis;
    * "Alex should spawn sub-agents" — the call-sign comes first and the vehicle
      word sits inside the work being described. An order to Alex.

    So every vehicle word must stand BEHIND the first named pane. One in front
    is enough to hand the turn back to the spawn path, which keeps the mirror
    bug — a workspace swallowing a genuine delegation request — shut.

    The name has to be CERTAIN (exact, or a spelling folding to the same sound):
    this branch decides against a background mission the user may well have
    wanted, and a merely similar word is not evidence enough to do that.
    """
    if not candidates:
        return False
    from dodaios.brain.spawn_gate import spawn_vehicle_spans

    # Both positions must be measured in the SAME string: canonicalisation
    # rewrites a garbled call-sign ("Elis" → "Ellis") and shifts every offset
    # behind it.
    working = _canonical_text(text, candidates)
    mentions = _mentions(working, candidates, fuzzy=False)
    if not mentions:
        return False
    spans = spawn_vehicle_spans(working)
    if not spans:
        return False
    first_name_at = mentions[0][0]
    return all(start > first_name_at for start, _ in spans)


def spawn_vehicle_outranks_workspace(user_text: str, *, names: list[str] | None = None) -> bool:
    """True when explicit spawn vocabulary should beat an addressed pane.

    The vehicle stand-down, as ONE function, because it now has two exceptions
    and three callers (``owns_turn`` for both routing gates, and the router's
    Agentic-IDE fast path, which carries its own candidate roster). A caller
    that re-implemented it would strand precisely the exception turns: the spawn
    gate refuses the mission, the fast path refuses to type, and the user is
    left with silence — the failure this whole area exists to end.
    """
    from dodaios.brain.spawn_gate import names_spawn_vehicle

    text = (user_text or "").strip()
    if not names_spawn_vehicle(text):
        return False
    candidates = _running_names() if names is None else list(names)
    return not _spawn_words_describe_pane_work(text, candidates)

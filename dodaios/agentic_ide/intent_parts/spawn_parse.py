"""Reading a request for new panes: counts, groups, unsupported names and fleet regions.

Moved word for word out of :mod:`dodaios.agentic_ide.intent`, which keeps the public names.
"""

from __future__ import annotations

import re

from dodaios.agentic_ide import intent as _i
from dodaios.agentic_ide.cli_near_miss import POSITION_NOISE
from dodaios.agentic_ide.intent_parts.agent_names import (
    _canonical_agent,
    _cli_display_names,
    _closest_clis,
    _open_verbs,
)
from dodaios.agentic_ide.intent_parts.shared import (
    _ADDITIVE_NEAR_GAP,
    _ADDITIVE_RE,
    _CLAUSE_RE,
    _COUNT_AGENT_MAX_GAP,
    _COUNT_TOKEN_RE,
    _DISTRIBUTIVE_PREDICATE_RE,
    _FILLER_PREFIX_RE,
    _INSTRUCTION_VERB_RE,
    _MIN_INSTRUCTION_CHARS,
    _PANE_NOUN_RE,
    SpawnGroup,
    UncertainCli,
    _looks_like_instruction,
    _pane_nouns,
    _SpawnSpan,
)

# Number words per locale. Capped at the workspace maximum: past it the count is
# clamped anyway, so spelling out "twenty" buys nothing.
_NUMBER_WORDS: dict[str, int] = {
    # German number words double as articles here.  # i18n-allow: context for matching data
    # here ("mach noch ein Terminal auf" = one).  # i18n-allow: quoted spoken input
    "ein": 1,  # i18n-allow: German number word input vocabulary
    "eine": 1,  # i18n-allow: German number word input vocabulary
    "einen": 1,  # i18n-allow: German number word input vocabulary
    "eins": 1,  # i18n-allow: German number word input vocabulary
    # Both ASCII spellings of every umlaut word: a transcript may drop the
    # umlaut ("funf") or transliterate it ("fuenf"), and only the first was
    # covered — so "starte fünf Agenten" fell back to a count of one whenever
    # the provider wrote it the common way.
    "zwei": 2,
    "drei": 3,
    "vier": 4,
    "fünf": 5,
    "funf": 5,
    "fuenf": 5,  # i18n-allow: number words
    "sechs": 6,
    "sieben": 7,
    "acht": 8,
    "neun": 9,
    "zehn": 10,
    "elf": 11,  # i18n-allow: numbers
    "zwölf": 12,
    "zwolf": 12,
    "zwoelf": 12,  # i18n-allow: number words
    # English
    "a": 1,
    "an": 1,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    # Spanish
    "un": 1,
    "uno": 1,
    "una": 1,
    "dos": 2,
    "tres": 3,
    "cuatro": 4,
    "cinco": 5,
    "seis": 6,
    "siete": 7,
    "ocho": 8,
    "nueve": 9,
    "diez": 10,
    "once": 11,
    "doce": 12,
    # European Portuguese ("tres"/"seis"/"cinco" are shared with Spanish).
    # "um"/"uma" double as the article, see ``_ARTICLE_ONES``.
    "um": 1,  # i18n-allow: number words
    "uma": 1,  # i18n-allow: number words
    "dois": 2,
    "duas": 2,
    "três": 3,  # i18n-allow: number words
    "quatro": 4,
    "sete": 7,
    "oito": 8,
    "nove": 9,
    "dez": 10,
    "onze": 11,
    "doze": 12,
    # Past a dozen, spoken counts are the round ones — nobody asks for
    # thirty-seven terminals out loud, and the workspace maximum is a hundred.
    # Digits already cover every number in between; these exist because a
    # transcript writes what it hears, and "open twenty terminals" arrived as a
    # request for ONE (no digit, no listed word, silent fall back to the
    # default). A count the user said and did not get is the failure this whole
    # detector is shaped around.
    "fünfzehn": 15,
    "funfzehn": 15,
    "fuenfzehn": 15,  # i18n-allow: number words
    "zwanzig": 20,
    "dreißig": 30,
    "dreissig": 30,
    "vierzig": 40,  # i18n-allow: number words
    "fünfzig": 50,
    "funfzig": 50,
    "fuenfzig": 50,
    "sechzig": 60,  # i18n-allow: number words
    "siebzig": 70,
    "achtzig": 80,
    "neunzig": 90,
    "hundert": 100,  # i18n-allow: number words
    "fifteen": 15,
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fourty": 40,
    "fifty": 50,
    "sixty": 60,
    "seventy": 70,
    "eighty": 80,
    "ninety": 90,
    "hundred": 100,
    "quince": 15,
    "veinte": 20,
    "treinta": 30,
    "cuarenta": 40,  # i18n-allow: number words
    "cincuenta": 50,
    "sesenta": 60,
    "setenta": 70,
    "ochenta": 80,  # i18n-allow: number words
    "noventa": 90,
    "cien": 100,
    "ciento": 100,  # i18n-allow: number words
    "quinze": 15,
    "vinte": 20,
    "trinta": 30,
    "quarenta": 40,  # i18n-allow: number words
    "cinquenta": 50,
    "sessenta": 60,
    "oitenta": 80,
    "cem": 100,
}


def _spoken_count(text: str) -> int:
    """The requested number of panes: digits, a number word, or 1.

    First hit wins. A count is optional — "open another terminal" is a perfectly
    clear request for one — so this never fails, it defaults.
    """
    from dodaios.agentic_ide.session import MAX_PANES_PER_REQUEST

    # Read the FIRST number in speech order. Searching all digits before number
    # words contradicted this function's contract and turned "five terminals;
    # each may start 50 workers" into a request for 50 terminals.
    #
    # An article that sizes nothing is skipped rather than read (``_count_at``),
    # so a task word behind the fleet ("… und mach einen Deep Dive") cannot
    # become the fleet's size. The default of one still stands behind it: a
    # request with no number at all ("mach das Terminal auf") is one pane.
    for match in re.finditer(r"\b(?:\d{1,3}|[^\W\d_]+)\b", text, re.UNICODE):
        value = _count_at(text, match)
        if value is not None:
            return max(1, min(value, MAX_PANES_PER_REQUEST))
    return 1


#: Number words that are ALSO the indefinite article, in all three locales.
#:
#: They have to be counted — "mach noch ein Terminal auf" is a real request for
#: one pane, and dropping them cost the user that pane. They also occur in
#: ordinary speech constantly, attached to nothing this parser cares about:
#: "also ein Deep Dive machen soll" is the live 2026-08-13 failure, where the
#: article sitting behind a mis-transcribed call-sign became the size of a
#: fleet nobody asked for.
#:
#: ``names._NUMBER_WORDS`` refuses the article outright and says why. It cannot
#: be refused here, because sizing a fleet with it is a real request — so it
#: has to EARN the reading instead, from what it stands in front of. "eins" and
#: "uno" are absent on purpose: those are the bare numbers, never articles.
_ARTICLE_ONES: frozenset[str] = frozenset(
    # i18n-allow: speech-recognition input vocabulary, not prose
    {"ein", "eine", "einen", "a", "an", "un", "una", "um", "uma"}
)


def _article_sizes_something(text: str, end: int) -> bool:
    """Whether the article ending at ``end`` is sizing panes rather than prose."""
    return _i._ARTICLE_SIZES_RE.match(text, end) is not None


def _count_of(raw: str) -> int | None:
    """The number a token means, or None when it is not a number at all."""
    token = raw.casefold()
    if token.isdigit():
        return int(token)
    cleaned = "".join(ch for ch in token if ch.isalpha())
    return _NUMBER_WORDS.get(cleaned)


def _count_at(text: str, match: re.Match[str]) -> int | None:
    """``_count_of`` with the sentence around the token taken into account.

    The one place that knows an article is only a number when it sizes
    something. Every reader of a count goes through it, so the group parser and
    the fallback cannot drift into two different opinions about whether "ein"
    was a one.
    """
    value = _count_of(match.group(0))
    if value is None:
        return None
    cleaned = "".join(ch for ch in match.group(0).casefold() if ch.isalpha())
    if cleaned in _ARTICLE_ONES and not _article_sizes_something(text, match.end()):
        return None
    return value


def _count_tokens(text: str) -> list[tuple[int, int, int]]:
    """Every number in ``text`` as ``(start, end, value)``, spoken forms joined.

    "A hundred" is one number, not a one followed by a hundred — and read as two
    it cost a group: the hundred went to the CLI that followed it and the stray
    "a" was left to claim the pane noun as a second group of its own. Adjacent
    number words are therefore combined the two ways speech actually combines
    them, a multiplier behind a smaller number ("two hundred") and a unit behind
    a ten ("twenty five"), and left alone otherwise.
    """
    raw = [
        (match.start(), match.end(), value)
        for match in _COUNT_TOKEN_RE.finditer(text)
        if (value := _count_at(text, match)) is not None
    ]
    joined: list[tuple[int, int, int]] = []
    for start, end, value in raw:
        if joined:
            prev_start, prev_end, prev_value = joined[-1]
            adjacent = text[prev_end:start].strip() == ""
            if adjacent and value >= 100 and prev_value < value:
                joined[-1] = (prev_start, end, prev_value * value)
                continue
            if adjacent and 20 <= prev_value < 100 and value < 10:
                joined[-1] = (prev_start, end, prev_value + value)
                continue
        joined.append((start, end, value))
    return joined


def _spoken_groups(text: str) -> tuple[SpawnGroup, ...]:
    """The fleet the utterance describes, group by group.

    Read as a SEQUENCE of counts and CLI names rather than by matching a fixed
    "number, filler, name" shape. The shape was the bug: the filler was a
    whitelist of the words people were expected to say, so one word nobody had
    listed took its whole group down with it and the request was executed
    partially, in silence. Live on 2026-07-28, speech recognition turned "two
    new Claude Code terminals and one Codex terminal" into "two NASA Cloud Code
    terminals and one Codex terminal" — "NASA" broke the first pair, the second
    pair alone was then read as the plain single-agent case, and the Codex pane
    was never opened or mentioned.

    Reading positions instead has no such failure mode: whatever sits between a
    count and the name after it, the pair still stands. Three shapes are
    recognised, and between them they cover everything a fleet request can say:

    * ``"two Claude"`` — a count in front of a name.
    * ``"and a Codex"`` — a name with no count of its own, which is one pane.
    * ``"three more terminals"`` — a count in front of the pane noun with no
      name at all, which is one group inheriting the workspace's CLI.

    A count is spent at most once, so "two Codex terminals" is two panes and not
    two plus two. Groups naming the SAME CLI are merged: "two Codex and two more
    Codex" is four Codex panes, and opening them in two batches would only slow
    the workspace down.
    """
    counts = _count_tokens(text)
    spent = set()

    def _count_before(start: int) -> int:
        """The nearest unspent count in front of ``start``, or 1."""
        for index in range(len(counts) - 1, -1, -1):
            begin, end, value = counts[index]
            if end > start or index in spent:
                continue
            if start - end > _COUNT_AGENT_MAX_GAP:
                break
            spent.add(index)
            return max(1, value)
        return 1

    found: list[tuple[int, SpawnGroup]] = []
    # Both kinds of product name in ONE pass, in speech order: the CLIs this
    # workspace has, and the ones it does not. The second kind opens nothing,
    # but it still SPENDS its count — otherwise "one Gemini Code terminal"
    # would be refused by name and opened anyway as an unnamed pane, which is
    # two answers to one request.
    mentions = sorted(
        [(m.start(), True, m) for m in _i._AGENT_RE.finditer(text)]
        + [(m.start(), False, m) for m in _UNSUPPORTED_CLI_RE.finditer(text)],
        key=lambda item: item[0],
    )
    for start, supported, match in mentions:
        if not supported:
            _count_before(start)
            continue
        agent = _canonical_agent(match.group("agent"))
        if agent is None:
            continue
        found.append((start, SpawnGroup(count=_count_before(start), agent=agent)))

    # A count that no CLI name claimed, sitting in front of the pane noun, is a
    # group of its own: "two terminals and one Codex" is three panes, and the
    # two that were not given a name inherit one.
    #
    # Unless the sentence is TALKING ABOUT the panes rather than ordering more
    # of them. Live 2026-08-12 17:40: "open two new cloud code terminals and
    # the two terminals should hunt bugs, one terminal takes macOS and one
    # terminal takes Linux" — the restated count and the enumeration items
    # were each read as more fleet, and a request for two opened FOUR panes,
    # every one of them billed. Two shapes are task-side and are dropped, but
    # only for a group that is NOT the first of its clause (the first is the
    # request itself, however it is phrased — "zwei Terminals sollen
    # aufgehen" stays a request) and never for one carrying an additive
    # ("noch ein Terminal" extends the fleet, full stop):
    #
    # * the noun is directly followed by its own predicate — a modal or work
    #   verb ("the two terminals SHOULD …", "ein Terminal SOLL …") or the
    #   elided-verb complement ("ein Terminal FÜR Linux"). A fleet request
    #   puts the panes at the END of its clause; a restatement gives them a
    #   job to do in the same breath;
    # * two or more value-one groups in one clause ("one terminal … and one
    #   terminal …") — spoken enumeration counts items off one at a time,
    #   while a fleet request states its size once ("two terminals").
    candidates: list[tuple[int, int, re.Match[str]]] = []
    for match in _pane_nouns(text):
        index = next(
            (
                i
                for i in range(len(counts) - 1, -1, -1)
                if counts[i][1] <= match.start()
                and i not in spent
                and match.start() - counts[i][1] <= _COUNT_AGENT_MAX_GAP
            ),
            None,
        )
        if index is None:
            continue
        spent.add(index)
        candidates.append((counts[index][0], index, match))

    first_at = min(
        [at for at, _g in found] + [at for at, _i, _m in candidates],
        default=0,
    )
    ones = sum(1 for _at, i, _m in candidates if counts[i][2] == 1)
    for at, index, noun in candidates:
        value = max(1, counts[index][2])
        additive_near = (
            _ADDITIVE_RE.search(text[max(0, counts[index][0] - _ADDITIVE_NEAR_GAP) : noun.start()])
            is not None
        )
        if at > first_at and not additive_near:
            after_noun = text[noun.end() : noun.end() + 18]
            predicated = bool(
                _DISTRIBUTIVE_PREDICATE_RE.search(after_noun)
                or _INSTRUCTION_VERB_RE.search(after_noun)
            )
            if predicated or (value == 1 and ones >= 2):
                continue
        found.append((at, SpawnGroup(count=value, agent=None)))

    if not found:
        return ()

    # Back into the order the user said them: the panes are opened group by
    # group, and a fleet that comes up in a different order than it was asked
    # for is a fleet the user has to re-read before they can address it.
    found.sort(key=lambda item: item[0])
    return _merge_groups([group for _at, group in found])


def _merge_groups(found: list[SpawnGroup]) -> tuple[SpawnGroup, ...]:
    """``found`` folded by CLI and clamped to the workspace total.

    Groups naming the SAME CLI are merged: "two Codex and two more Codex" is
    four Codex panes, and opening them in two batches would only slow the
    workspace down. One function rather than a merge per caller, because a
    fleet can now be described across SEVERAL clauses (see ``_spawn_regions``)
    and two merge rules would be free to disagree about the same sentence.

    The clamp takes the TOTAL, not each group: the guard is on how many panes
    ONE request may start. Trimming from the back keeps the groups the user
    named first intact rather than shrinking all of them into uselessness.
    """
    from dodaios.agentic_ide.session import MAX_PANES_PER_REQUEST

    merged: dict[str, int] = {}
    for group in found:
        key = group.agent or ""
        merged[key] = merged.get(key, 0) + group.count

    out: list[SpawnGroup] = []
    remaining = MAX_PANES_PER_REQUEST
    for agent, count in merged.items():
        if remaining <= 0:
            break
        take = min(count, remaining)
        remaining -= take
        out.append(SpawnGroup(count=take, agent=agent or None))
    return tuple(out)


#: The plural coding-agent noun, when the user does not say "terminal".
_AGENT_NOUN_RE = re.compile(
    r"\b(?:agents|agenten|agentes)\b",  # i18n-allow: input vocab
    re.IGNORECASE,
)

#: Wording that unambiguously asks for a BACKGROUND worker. Checked first and
#: absolute: the whole reason the terminal noun is mandatory is that stealing a
#: genuine mission request is invisible to the user.
_BACKGROUND_RE = re.compile(
    r"\b(?:hintergrund|background|worker\w*|mission\w*|"  # i18n-allow: input vocab
    r"sub-?agent\w*|subagent\w*|delegier\w*|delegate\w*|"  # i18n-allow: input vocab
    r"segundo\s+plano|trabajador\w*|"  # i18n-allow: input vocab
    r"miss[aã]o|miss[oõ]es|trabalhador\w*|delega\w*)\b",  # i18n-allow: input vocab
    re.IGNORECASE,
)
_SPAWN_PAIR_MAX_GAP = 80


def _span_gap(left: re.Match[str], right: re.Match[str]) -> int:
    if left.end() < right.start():
        return right.start() - left.end()
    if right.end() < left.start():
        return left.start() - right.end()
    return 0


# The briefing vocabulary that hands a fleet its work. Always searched through
# ``_fleet_brief_search``, which adds the one multi-word form ("gib ihnen die
# Aufgabe"): as a regex alternative, ``gib\w*\s+.*\baufgabe`` rescanned the
# rest of the line from every "gib" and went quadratic on long input (CodeQL
# py/polynomial-redos).
_FLEET_BRIEF_VERB_RE = re.compile(
    r"\b(?:jede\w*\s+(?:davon|dieser)|each\s+(?:one|of\s+them)|"
    r"prompt\w*|brief\w*|instruct\w*|assign\w*|tell\w*|"
    # "sag ihnen, …" / "diles que …" — the plain-speech handover verbs. They
    # were missing while "tell" was not, so a German fleet order's task half
    # was parsed as MORE FLEET: the counts inside it opened extra panes
    # (live 2026-08-12 17:40, four billed panes for a spoken "two").
    r"sag\w*|diles?|d[ií]gale|"  # i18n-allow: input vocab
    r"diz|diga|instrui\w*|cada\s+um\s+(?:deles|delas)|"  # i18n-allow: input vocab
    r"anweis\w*|beauftrag\w*)\b",  # i18n-allow: input vocab
    re.IGNORECASE,
)
# "gib <…> Aufgabe" on one line. Only ever ``match``-ed at a start that
# ``_fleet_brief_search`` has already proven to succeed, so it never fails
# and never backtracks across the line more than once.
_FLEET_BRIEF_GIVE_TASK_RE = re.compile(
    r"\bgib\w*\s++.*\baufgabe\w*\b",  # i18n-allow: input vocab
    re.IGNORECASE,
)
_GIVE_LEAD_RE = re.compile(r"\bgib\w*\s++", re.IGNORECASE)  # i18n-allow: input vocab
_TASK_NOUN_RE = re.compile(r"\baufgabe", re.IGNORECASE)  # i18n-allow: input vocab


def _fleet_brief_search(text: str, pos: int = 0, endpos: int | None = None) -> re.Match[str] | None:
    """Leftmost briefing phrase in ``text[pos:endpos]``, or ``None``.

    Same result as searching the single pattern
    ``\\b(?:<verbs>|gib\\w*\\s+.*\\baufgabe\\w*)\\b``, in linear time. A "gib"
    counts when an "aufgabe" word follows on the line its blank run ends on
    (``.`` stops at a line break); both are located with one forward pass
    each, then the winning "gib" is re-matched once for a real ``Match``.
    """
    if endpos is None:
        endpos = len(text)
    verb = _FLEET_BRIEF_VERB_RE.search(text, pos, endpos)
    limit = verb.start() if verb is not None else endpos
    nouns = _TASK_NOUN_RE.finditer(text, pos, endpos)
    noun = next(nouns, None)
    line_break = -1
    for lead in _GIVE_LEAD_RE.finditer(text, pos, endpos):
        if lead.start() >= limit:
            break
        landing = lead.end()
        while noun is not None and noun.start() < landing:
            noun = next(nouns, None)
        if noun is None:
            break
        if line_break < landing:
            line_break = text.find("\n", landing, endpos)
            if line_break == -1:
                line_break = endpos
        if noun.start() < line_break:
            return _FLEET_BRIEF_GIVE_TASK_RE.match(text, lead.start(), endpos)
    return verb


#: Coding CLIs that exist in the world but not as a terminal kind here.
#:
#: Matching DATA, not a wish list: every one of these is a product a user may
#: reasonably name in a fleet request, and the point is to ANSWER for it rather
#: than let it disappear. Spellings by ear are included for the same reason the
#: supported CLIs carry them — a transcript writes what it hears ("Giming Code"
#: for Gemini, maintainer report 2026-07-28).
#:
#: Deliberately short and unambiguous. A word that is also ordinary English
#: ("cursor", "continue") is left out: refusing a request over a word the user
#: did not mean as a product would be worse than the silence this replaces.
_UNSUPPORTED_CLI_SPELLINGS: dict[str, str] = {
    "gemini": "Gemini",
    "gemeni": "Gemini",
    "gimini": "Gemini",
    "giming": "Gemini",
    "jemini": "Gemini",
    "aider": "Aider",
    "windsurf": "Windsurf",
    "copilot": "Copilot",
}

_UNSUPPORTED_CLI_RE = re.compile(
    r"\b(?P<name>" + "|".join(sorted(_UNSUPPORTED_CLI_SPELLINGS, key=len, reverse=True)) + r")\b",
    re.IGNORECASE,
)


def _unsupported_clis(text: str) -> tuple[str, ...]:
    """Products named in ``text`` that this workspace has no terminal kind for.

    Only COUNTED mentions, on the same reasoning as
    ``_counted_agent_mentions``: "does Gemini support this?" names a product
    without asking for a pane of it, and answering that with a refusal would be
    a new way of getting the request wrong.
    """
    counts = _count_tokens(text)
    out: list[str] = []
    for match in _UNSUPPORTED_CLI_RE.finditer(text):
        counted = any(
            end <= match.start() and match.start() - end <= _COUNT_AGENT_MAX_GAP
            for _start, end, _value in counts
        )
        if not counted:
            continue
        label = _UNSUPPORTED_CLI_SPELLINGS[match.group("name").casefold()]
        if label not in out:
            out.append(label)
    return tuple(out)


#: Punctuation or coordination that ends one fleet group and starts the next.
_GROUP_BOUNDARY_RE = re.compile(
    r"[,;]|\b(?:und|and|y|e)\b",  # i18n-allow: input vocab
    re.IGNORECASE,
)


def _group_boundary_between(gap: str) -> bool:
    """Whether ``gap`` separates two fleet groups rather than two of one name.

    A comma, a coordination, or a fresh count each start a group of their own,
    so a CLI name on the far side of one cannot vouch for the word on the near
    side.
    """
    if _GROUP_BOUNDARY_RE.search(gap):
        return True
    return any(_count_of(token) is not None for token in _COUNT_TOKEN_RE.findall(gap))


def _uncertain_clis(text: str) -> tuple[UncertainCli, ...]:
    """Words standing where a CLI name belongs that name none of them clearly.

    Two questions have to be answered before a word qualifies, and both are
    narrow on purpose — a question the user did not need is still a cost:

    1. **Is it in a CLI's position?** Directly behind a count ("two Klaudi") or
       directly in front of the pane noun ("Klaudi terminals"). A word anywhere
       else in the sentence is not a garbled product name, it is a word.
    2. **Does it come close to one?** Scored on the resolver's own scale. A word
       that resembles nothing — "two NASA Cloud Code terminals", where NASA is
       simply debris between the count and the real name — scores below the
       floor against every CLI and is left alone.

    A word that resolves EXACTLY is never here: that is certainty, and the
    acting path owns it.
    """
    counts = _count_tokens(text)
    pane_nouns = [(m.start(), m.end()) for m in _pane_nouns(text)]
    known = [
        (m.start(), m.end())
        for m in _i._AGENT_RE.finditer(text)
        if _canonical_agent(m.group("agent")) is not None
    ]
    display = _cli_display_names()

    out: list[UncertainCli] = []
    seen: set[str] = set()
    for match in re.finditer(r"\b[^\W\d_]{3,}\b", text, re.UNICODE):
        word = match.group(0)
        folded = word.casefold()
        if folded in POSITION_NOISE or folded in seen:
            continue
        if _count_of(word) is not None or _canonical_agent(word) is not None:
            continue
        if _PANE_NOUN_RE.fullmatch(word) or _UNSUPPORTED_CLI_RE.fullmatch(word):
            continue
        # Inside, or overlapping, a name that WAS recognised: not a candidate.
        if any(start <= match.start() < end for start, end in known):
            continue
        behind_count = any(
            end <= match.start() and match.start() - end <= 3 for _s, end, _v in counts
        )
        before_pane = any(
            match.end() <= start and start - match.end() <= 3 for start, _e in pane_nouns
        )
        if not behind_count and not before_pane:
            continue
        # The real name may follow it ("two NASA Cloud Code terminals"): the
        # group is not in doubt, so neither is this word. But only WITHIN the
        # group — a comma, a coordination or a fresh count between them means
        # the name belongs to the NEXT group, and vouches for nothing here:
        # "two closed, one codex" garbles "Claudes" into "closed", and the
        # codex behind the comma was read as this group's real name, so two
        # panes of whatever kind happened to be inherited opened in silence
        # instead of the question the garble deserves (maintainer report
        # 2026-08-12).
        if any(
            0 <= start - match.end() <= 12
            and not _group_boundary_between(text[match.end() : start])
            for start, _end in known
        ):
            continue
        candidates = _closest_clis(word)
        if not candidates:
            continue
        seen.add(folded)
        out.append(
            UncertainCli(
                spoken=word,
                candidates=tuple(display.get(agent, agent) for agent, _score in candidates[:3]),
            )
        )
    return tuple(out)


#: The verb that means a BACKGROUND worker, not a pane.
#:
#: "Spawn" is the word this app uses for dispatching a Jarvis-Agent, and a
#: request built on it stays one even when it names a coding CLI: "spawne 5
#: Claude Codes" is five workers. That distinction is the safety margin of the
#: whole workspace feature — stealing a genuine mission request is invisible to
#: the user — so the product-name-as-pane-noun rule below stands down for it and
#: only ever applies to a plain OPEN.
_SPAWN_VERB_RE = re.compile(r"\bspawn\w*\b", re.IGNORECASE)


def _counted_agent_mentions(clause: str) -> list[re.Match[str]]:
    """CLI names that are being COUNTED, and therefore name panes.

    "Kannst du zwei Claudes aufmachen, einen Codex und ein GLM Code" is a
    perfectly ordinary way to ask for four terminals, and it never once says
    "terminal" — so a parser that insists on the pane noun answers nothing at
    all, which is what it did (maintainer report 2026-07-28). A counted product
    name is the same request wearing the product's name instead of the noun.

    Two conditions keep this narrow, and both are needed:

    * **Counted.** "Open the file in Codex" names a CLI without asking for one,
      and has no number or article in front of it; "two Claudes", "einen
      Codex", "a GLM" all have one.
    * **Opened, not spawned.** See ``_SPAWN_VERB_RE``.
    """
    if _open_verbs(clause) == [] or _SPAWN_VERB_RE.search(clause) is not None:
        return []
    out: list[re.Match[str]] = []
    for match in _i._AGENT_RE.finditer(clause):
        if _canonical_agent(match.group("agent")) is None:
            continue
        before = clause[max(0, match.start() - 24) : match.start()]
        tokens = [t for t in _COUNT_TOKEN_RE.findall(before) if t]
        if tokens and _count_of(tokens[-1]) is not None:
            out.append(match)
    return out


def _spawn_span(text: str) -> _SpawnSpan | None:
    """The bounded clause that genuinely asks for panes to be opened."""
    for clause_match in _CLAUSE_RE.finditer(text):
        clause = clause_match.group(0)
        panes = _pane_nouns(clause) + _counted_agent_mentions(clause)
        actors = _open_verbs(clause) + list(_ADDITIVE_RE.finditer(clause))
        if not panes or not actors:
            continue
        pairs = [
            (pane, actor)
            for pane in panes
            for actor in actors
            if _span_gap(pane, actor) <= _SPAWN_PAIR_MAX_GAP
            and _fleet_brief_search(
                clause,
                min(pane.end(), actor.end()),
                max(pane.start(), actor.start()),
            )
            is None
        ]
        if not pairs:
            continue
        pane, actor = min(pairs, key=lambda pair: _span_gap(*pair))
        anchor_end = max(pane.end(), actor.end())

        # Mixed fleets may continue after the first pane noun ("three terminals
        # of Codex and two of Claude"). Parse the rest of this one clause, but
        # stop when it begins telling the fleet what to do; repeated counts in
        # that task are not additional pane groups. The handover shows up two
        # ways: a briefing verb ("and prompt them …"), or the panes returning
        # as the SUBJECT of their own work ("and the two terminals should …",
        # "one terminal takes macOS …") — see ``_task_subject_cut``.
        parse_end = len(clause)
        briefing = _fleet_brief_search(clause, anchor_end)
        if briefing is not None:
            parse_end = briefing.start()
        subject = _task_subject_cut(clause, anchor_end)
        if subject is not None:
            parse_end = min(parse_end, subject)
        return _SpawnSpan(
            start=clause_match.start(),
            end=clause_match.start() + anchor_end,
            parse_text=clause[:parse_end],
            truncated=parse_end < len(clause),
        )
    return None


def _task_subject_cut(clause: str, from_pos: int) -> int | None:
    """Where the clause stops describing the fleet and starts its WORK, or None.

    The verbless handover: after the fleet is asked for, the panes come back
    as the SUBJECT of a job — "… and the two terminals should do a deep
    dive", "… one terminal takes macOS and one terminal takes Linux". No
    briefing verb marks the turn, so ``_fleet_brief_search`` sails past it and
    every count in that job was read as MORE fleet: a spoken "two" opened
    four billed panes (live 2026-08-12 17:40).

    A pane noun past the anchor whose next words are its own predicate — a
    modal, a work verb, or the elided-verb complement ("ein Terminal FÜR
    Linux") — is that turn. The cut lands in front of the count/article that
    introduces it, so the whole subject phrase becomes the remainder that
    ``spawn_instruction`` hands to the new panes.

    Two exemptions keep real fleet extensions whole, the same ones the group
    parser applies: an additive in front of the noun ("noch ein Terminal")
    extends the fleet, and a CLI name directly in front of the noun ("… und 3
    Claude Code Terminals auf") is a named group whose trailing word — the
    German separable particle, usually — must not be read as a predicate.
    """
    counts = _count_tokens(clause)
    named = [m.end() for m in _i._AGENT_RE.finditer(clause)]
    for noun in _pane_nouns(clause):
        if noun.start() <= from_pos:
            continue
        if _ADDITIVE_RE.search(clause[max(0, noun.start() - _COUNT_AGENT_MAX_GAP) : noun.start()]):
            continue
        if any(0 <= noun.start() - end <= 2 for end in named):
            continue
        window = clause[noun.end() : noun.end() + 18]
        if not (_DISTRIBUTIVE_PREDICATE_RE.search(window) or _INSTRUCTION_VERB_RE.search(window)):
            continue
        cut = noun.start()
        for c_start, c_end, _value in counts:
            if c_end <= cut and cut - c_end <= 12:
                cut = min(cut, c_start)
        return cut
    return None


def _spawn_regions(text: str) -> list[_SpawnSpan]:
    """Every clause of ``text`` that asks for panes, in speech order.

    ``_spawn_span`` deliberately reads ONE clause — that bound is what keeps
    unrelated fragments of a long sentence from being joined into a fleet
    request (the 2026-07-27 "ten new terminals … start 50 sub-agents"
    failure). But a fleet is regularly described across SEVERAL clauses, each
    carrying its own full evidence: "Öffne zwei Terminals. Mach bitte noch
    drei Codex Terminals auf" is five panes, and reading only the first clause
    executed the request PARTIALLY while the second clause was handed to the
    two fresh panes as their coding task — agents briefed to open terminals,
    which is nobody's intention ever (live 2026-08-12 11:56, see
    ``_spoken_correction_suffix`` for the transcript).

    Collection stops at the first BRIEFING boundary, in either place it can
    appear: a briefing verb inside a span's own clause (``truncated``), or one
    between two spans ("… und prompte sie: erstelle drei Config-Tabs" — the
    tabs there are the fleet's work, not more fleet). Past that point every
    count belongs to the task, and the 50-subagent guard above keeps holding.
    """  # i18n-allow: quoted spoken input
    regions: list[_SpawnSpan] = []
    offset = 0
    while offset < len(text):
        span = _spawn_span(text[offset:])
        if span is None:
            break
        absolute = _SpawnSpan(
            start=offset + span.start,
            end=offset + span.end,
            parse_text=span.parse_text,
            truncated=span.truncated,
        )
        if regions:
            previous_end = regions[-1].start + len(regions[-1].parse_text)
            if _fleet_brief_search(text, previous_end, absolute.end) is not None:
                break
        regions.append(absolute)
        if absolute.truncated:
            break
        offset = absolute.start + len(absolute.parse_text)
    return regions


#: A spawn clause that is a CONDITION attached to work described earlier in the
#: sentence, rather than the request itself: "let Lee do a deep dive on this and
#: fix it — if there is no terminal by that name, spawn a new one and prompt it
#: right in there". The work is then in FRONT of the spawn clause, and reading
#: only what FOLLOWS it (which is just the fallback wording) opened a blank pane
#: and announced it as ready while the task was silently dropped — the live
#: failure of 2026-07-27, where the user's answer was "you did nothing".
#:
#: The conditional marker is what separates that shape from ordinary talk in
#: front of a plain request ("the tests are green. Open two more terminals"),
#: where the leading sentence is emphatically NOT a brief for the new panes.
_SPAWN_CONDITION_RE = re.compile(
    r"\b(?:wenn|falls|sofern|ansonsten|sonst|"  # i18n-allow: input vocab
    r"if|in\s+case|unless|otherwise|"
    r"si|en\s+caso|sino|"  # i18n-allow: input vocab
    r"se|caso\s+(?:n[aã]o|haja)|sen[aã]o)\b",  # i18n-allow: input vocab
    re.IGNORECASE,
)


def _leading_task(text: str, span: _SpawnSpan) -> str:
    """Work described BEFORE a conditional spawn clause, or ``""``.

    Two conditions, and each one removes a way of being wrong:

    1. the spawn clause has to be CONDITIONAL — "spawn one *if* none is called
       that" is a fallback for work stated elsewhere, while a bare "open two
       terminals" is the whole request and anything before it is conversation;
    2. the leading text has to read as an instruction, or there is no task to
       hand over in the first place.

    A pane the user ADDRESSED never reaches here: ``detect_spawn`` stands down
    for an addressed call-sign before this is consulted, so the leading text
    belongs to nobody but the panes about to be opened.
    """
    if _SPAWN_CONDITION_RE.search(text[span.start : span.end]) is None:
        return ""
    lead = text[: span.start].strip(" ,:-")
    if not lead or not _looks_like_instruction(lead):
        return ""
    cleaned = _FILLER_PREFIX_RE.sub("", lead).strip()
    return cleaned if len(cleaned) >= _MIN_INSTRUCTION_CHARS else lead


# Spoken self-corrections. Speech does not edit, it RETRACTS: the words below
# are how a person takes back what they just said and replaces it, mid-turn.
# Matching *input vocabulary* across the supported locales, not prose.
#
# Live failure this pins (voice session 2026-08-12 11:56, gemini-live):
# "Kannst du bitte zwei neue Terminals öffnen? fünf neue  # i18n-allow: transcript
# Nee, nee, wir machen noch zwei neue Codex Terminals und  # i18n-allow: transcript
# fünf neue Code Terminals." — the retracted opening half  # i18n-allow: transcript
# was executed (two plain panes, T4/T5), and the CORRECTION was read as those
# panes' coding task. Both fresh agents were then briefed to "open seven new
# terminal sessions", which no user has ever meant.
#
# Deliberately narrow. Bare "nicht"/"not"/"no" are ordinary negation, bare
# "ne" is the German tag question ("…, ne?"), and reading either as a
# retraction would throw away fleet groups the user still wants. And a cue
# alone never cuts anything — see ``_spoken_correction_suffix`` for the second
# condition that makes acting on one safe.
_RETRACTION_RE = re.compile(
    r"\b(?:"
    r"nee+|nö+|nein|quatsch|doch\s+nicht|stattdessen|"  # i18n-allow: input vocab
    r"vergiss\s+(?:das|es)|ich\s+mein(?:e|te)|"  # i18n-allow: input vocab
    r"no+[,\s]+wait|wait[,\s]+no+|no[,\s]+no|scratch\s+that|"
    r"forget\s+(?:that|it)|i\s+meant?|actually[,\s]+no|instead|"
    r"mejor\s+dicho|digo|olvida\s+eso|espera[,\s]+no|"  # i18n-allow: input vocab
    r"n[aã]o[,\s]+espera|espera[,\s]+n[aã]o|esquece\s+(?:isso|isto)|"  # i18n-allow
    r"quer\s+dizer|ali[aá]s|melhor\s+dizendo|em\s+vez\s+disso"  # i18n-allow: input vocab
    r")\b",
    re.IGNORECASE,
)


def _spoken_correction_suffix(text: str) -> str:
    """The utterance after its last self-correction, or ``text`` unchanged.

    Two conditions must hold before anything is cut, and each removes a way of
    being wrong:

    1. a RETRACTION cue stands in the utterance (``_RETRACTION_RE``) — the
       spoken marker that what came before it no longer counts;
    2. what follows the cue is a COMPLETE pane request of its own
       (``_spawn_span``) — a correction that replaces a fleet has to describe
       the replacement fleet. "öffne zwei Claude, äh nee" retracts without
       replacing, and cutting there would leave nothing to parse; it stays
       untouched and is read as it always was.

    The LAST qualifying cue wins, because a stutter repairs itself repeatedly
    ("Nee, nee, wir machen …") and each repair supersedes the one before it.

    What this deliberately does NOT do: subtract a single named group ("doch
    nicht Claude, Codex") — a retraction without a verb names no complete
    request, fails condition 2, and keeps today's reading. The question path
    (``uncertain_cli``) remains the honest answer for those.
    """  # i18n-allow: quoted spoken input
    best = text
    for match in _RETRACTION_RE.finditer(text):
        suffix = text[match.end() :].lstrip(" \t,.:;!?-–—")
        if len(suffix) < 6:
            continue
        if _spawn_span(suffix) is not None:
            best = suffix
    return best

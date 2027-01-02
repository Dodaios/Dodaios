"""Types and vocabulary the other parts of the spoken-request recogniser share.

Moved word for word out of :mod:`dodaios.agentic_ide.intent`, which keeps the public names.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from dodaios.agentic_ide.names import (
    CALL_SIGN_WORD_RE,
    canonical_positions,
    resolve,
)

# Kinds of turn this module recognises.
KIND_PROMPT = "prompt"  # the user wants the agent to do something
KIND_REPORT = "report"  # the user asks what the agent is up to

# Leading conversational filler that carries no instruction for the agent
# ("kannst du mal bitte kurz …"). Stripped from the extracted instruction so the
# composer sees the work, not the politeness.
_FILLER_PREFIX_RE = re.compile(
    r"^(?:"
    r"(?:hey|hallo|hi|ok|okay|also|so|und|na)\b[\s,]*"
    r"|(?:kannst|k[oö]nntest|w[uü]rdest|willst|magst)\s+du\b\s*"
    r"|(?:could|can|would|will)\s+you\b\s*"
    r"|(?:puedes|podr[ií]as)\b\s*"
    r"|(?:ol[aá]|ei|ent[aã]o|pronto)\b[\s,]*"  # i18n-allow: input vocab
    r"|(?:podes|poderias|consegues)\b\s*"  # i18n-allow: input vocab
    r"|(?:mal|bitte|kurz|schnell|eben|just|please|quickly|por\s+favor"
    r"|s[oó]|rapidamente)\b[\s,]*"  # i18n-allow: input vocab
    r")+",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class TerminalIntent:
    """A turn that belongs to one named terminal of the open workspace."""

    terminal: str
    """The resolved call-sign as the session spells it ("Kai")."""

    kind: str
    """``prompt`` (make it do something) or ``report`` (say what it is doing)."""

    instruction: str
    """The user's words minus the addressing preamble — what the agent should do.

    Best-effort and only a *fallback*: the prompt composer receives the whole
    utterance as well, because a deterministic split cannot reliably tell an
    addressing clause from the work in a long spoken sentence.
    """

    utterance: str
    """The original utterance, unmodified."""


def _running_names() -> list[str]:
    """Call-signs of the open workspace, or ``[]`` when none is open."""
    try:
        from dodaios.agentic_ide.session import running_call_signs

        return running_call_signs()
    except Exception:  # noqa: BLE001 - the detector must never break a turn
        return []


def _canonical_text(text: str, candidates: list[str]) -> str:
    """The utterance with every same-sounding spelling replaced by the call-sign.

    Closes a gap that made the phonetic tolerance half-real: ``resolve`` maps
    "Elis" and "Ellys" onto "Ellis" without hesitating, but the addressing
    templates are built from ``re.escape(name)`` and therefore only ever matched
    the EXACT spelling. So "sag Elis, sie soll die Tests fixen" carried a
    textbook addressing shape, named a pane the resolver recognised — and was
    detected as nothing at all, because the one template that could have caught
    it was looking for a second "l".

    Only spellings that fold to the SAME SOUND are substituted (``fuzzy=False``).
    A merely similar word must not be rewritten into a call-sign: that is the
    branch where ordinary speech collides with the pool ("allen" scores 0.750
    against "Alex"), and rewriting it here would hand every template a name the
    user never said.

    ONE position is exempt, because there the sentence itself vouches for the
    word: whatever directly follows a briefing verb ("prompt …", "brief …",
    "beauftrage …") is being named as the addressee. Nothing else can stand
    there. So a garbled call-sign is admitted on the FUZZY band at that spot and
    at no other — which is what rescues the maintainer's own example, "hey,
    prompte adex" (2026-07-28): "adex" reaches "Alex" only fuzzily, so every
    template missed it, the last-resort branch rejected it for not being
    certain, and the turn addressed nothing at all.

    The collision risk that makes fuzzy matching dangerous elsewhere does not
    reach here: "unten"/"keine" score into the pool as ordinary sentence words,
    and an ordinary sentence word does not sit immediately behind "prompte".

    The SPOKEN POSITIONS are folded in first, by the same argument one level
    up: "prompte Terminal eins" and "prompte T1" are the same instruction, and
    rewriting the long form into the call-sign once here is what saves every
    template below from having to know that "terminal one", "tee one" and "the
    first terminal" all mean T1.
    """
    if not candidates:
        return text

    text = canonical_positions(text, candidates)

    briefed: set[int] = {match.start("word") for match in _BRIEFED_NAME_RE.finditer(text)}

    def _replace(match: re.Match[str]) -> str:
        word = match.group(0)
        hit = resolve(word, candidates, fuzzy=match.start() in briefed)
        return hit if hit is not None else word

    return _WORD_RE.sub(_replace, text)

# One candidate call-sign word. Shared with ``clarify`` and the resolver
# (``names.CALL_SIGN_WORD_RE``) so the three cannot disagree about where a name
# starts and ends — a positional call-sign is letters PLUS digits, and a
# letters-only tokenizer silently cut "T1" down to "T".
_WORD_RE = CALL_SIGN_WORD_RE

#: Verbs that can ONLY mean "hand this pane its work". The templates above are
#: anchored on the call-sign and therefore bounded by distance, so a longer way
#: of saying the same thing ("could you prompt the terminal that is called Alex
#: to …") slips past every one of them. This is the un-anchored backstop for
#: that, and its whole safety argument is the word list: unlike "frag" or "ask",
#: none of these has a status-question reading, so "kannst du Alex fragen, was
#: er macht" — a genuine read — is untouched by it.
_BRIEFING_VERB_RE = re.compile(
    r"\b(?:prompt\w*|anprompt\w*|instruct\w*|instruy\w*|anweis\w*|"  # i18n-allow: input vocab
    r"instrui\w*|encarrega\w*|"  # i18n-allow: input vocab
    r"beauftrag\w*|briefing|briefe\w*|assign\w*|encarga\w*)\b",  # i18n-allow: input vocab
    re.IGNORECASE,
)

#: The ADDRESSEE SLOT: the word a briefing verb hands its work to. Whatever
#: stands here is being named as the pane — that is the only thing the position
#: admits — so ``_canonical_text`` may repair a garbled call-sign here on the
#: fuzzy band without opening the door to the collisions that band causes
#: elsewhere. The optional filler is exactly what people put between the verb
#: and the name and nothing more: an article and/or a pane noun
#: ("prompt THE TERMINAL Alex"), each at most once.
_BRIEFED_NAME_RE = re.compile(
    r"\b(?:prompt\w*|anprompt\w*|instruct\w*|instruy\w*|anweis\w*|"  # i18n-allow: input vocab
    r"instrui\w*|encarrega\w*|"  # i18n-allow: input vocab
    r"beauftrag\w*|briefe\w*|assign\w*|encarga\w*)\b\s+"  # i18n-allow: input vocab
    r"(?:(?:this|that|the|dieses?|diesem|den|dem|"  # i18n-allow: input vocab
    r"das|der|el|la|ese|este|o|esse)\s+)?"  # i18n-allow: input vocab
    r"(?:(?:terminals?|terminales|terminais|panes?|painel|tabs?)\s+)?"  # i18n-allow
    r"(?P<word>[^\W\d_]+\d*)",
    re.IGNORECASE,
)


def _mentions(
    text: str, candidates: list[str], *, fuzzy: bool = True
) -> list[tuple[int, int, str]]:
    """Every call-sign the utterance names, as ``(start, end, name)`` in order.

    Resolution is delegated to ``names.resolve`` word by word, so the phonetic
    tolerance is exactly the one the singular path already ships — a second
    matching rule here would be free to drift away from it.

    ``fuzzy=False`` keeps only names the utterance states exactly (or in a
    spelling that folds to the same sound). See the last-resort branch of
    ``detect_all`` for why that distinction has to exist.
    """
    seen: set[str] = set()
    out: list[tuple[int, int, str]] = []
    for match in _WORD_RE.finditer(text):
        hit = resolve(match.group(0), candidates, fuzzy=fuzzy)
        if hit is None or hit in seen:
            continue
        seen.add(hit)
        out.append((match.start(), match.end(), hit))
    return out


# Below this, stripping has eaten the task rather than the addressing — "schick
# das an Kai" reduces to "das". The full utterance is then the honest input; the
# composer reads both and can tell them apart.
_MIN_INSTRUCTION_CHARS = 12


# Umlauts are written ``[uü]e?`` throughout this module rather than ``[uü]``:
# voice transcripts carry the real character, but the same detectors serve
# TYPED turns, and a keyboard without a German layout produces "pruefen" /
# "uebernimmt". The bare class covered the dropped-umlaut spelling ("prufen")
# and missed the transliterated one, which is the spelling people actually
# type.
_INSTRUCTION_VERB_RE = re.compile(
    # Stems, not fixed forms. German hands work over in the INFINITIVE at least
    # as often as in the imperative — "sag Ellis, sie soll die Tests fixen" —
    # and a `fix|fixe` alternative matches neither "fixen" nor "Tests". The
    # effect was invisible and total: such a turn produced no addressed pane at
    # all, which is the same silent nothing this module was written to end.
    # ``analy[sz]`` rather than ``analysier``: the German stem alone missed the
    # plain English "analyze the codebase", which is how the live 2026-07-27
    # utterance described its work.
    r"\b(?:mach\w*|bau\w*|schreib\w*|fix\w*|beheb\w*|pr[uü]e?f\w*|"
    r"check\w*|analy[sz]\w*|review\w*|refactor\w*|test\w*|start\w*|implementier\w*|"
    r"[aä]e?nder\w*|erstell\w*|f[uü]e?g\w*|entfern\w*|l[oö]e?sch\w*|untersuch\w*|"
    r"repariere?\w*|debugg?\w*|commit\w*|"
    # Taking a job on is describing work just as much as doing it is: "Alex
    # übernimmt den Wake-Bug" is an assignment, and without the verb the
    # sentence carried a call-sign and nothing else.
    r"[uü]e?bernimm\w*|[uü]e?bernehm\w*|aktualisier\w*|schau\w*|guck\w*|"  # i18n-allow: input vocab
    r"k[uü]e?mmer\w*|"  # i18n-allow: input vocab
    r"audit\w*|inspect\w*|verify|update|handle|cover|take\s+over|"
    r"build|write|make|run|implement\w*|change|create|add|remove|delete|"
    r"investigate|look|read|find|search|explain|document|hunt\w*|"
    # "do a deep dive on X" describes the work with a noun phrase, and it is
    # the single most common way this workspace is asked for anything — yet
    # every verb in this list missed it, so "would you have Alex do a deep
    # dive?" carried no work at all and stayed a status question.
    r"deep[\s-]?dive|root[\s-]?cause|"
    # Spanish carries an order to a third party in the subjunctive — "que Lee
    # REVISE el área" is the ordinary way to say "have Lee review the area" —
    # so the stems have to reach past the 2nd-person imperative. Fixed forms
    # only made the Spanish half of every detector that consults this quietly
    # weaker than the German and English halves.
    r"haz|hag[ao]\w*|escrib\w*|crea|revis\w*|arregl\w*|ejecut\w*|analic\w*|analiz\w*|"
    # European Portuguese, subjunctive included for the same reason: "que o
    # Kai FAÇA uma revisão", "que a Mika CORRIJA os testes".
    r"faz|fa[cç]a\w*|escrev\w*|cria|crie\w*|rev[eê]|rever|revej\w*|"  # i18n-allow
    r"corrig\w*|corrij\w*|conserta\w*|execut\w*|analis\w*|verific\w*|"  # i18n-allow
    r"investig\w*|adicion\w*|acrescent\w*|remov\w*|apag\w*|atualiz\w*|"  # i18n-allow
    r"procur\w*|explic\w*|document\w*)\b",  # i18n-allow: input vocab
    re.IGNORECASE,
)


def _looks_like_instruction(text: str) -> bool:
    return bool(_INSTRUCTION_VERB_RE.search(text))


# --------------------------------------------------------------------------- #
# "Open N more terminals"                                                     #
# --------------------------------------------------------------------------- #
# A second, narrower request shape: the user asking for MORE PANES rather than
# addressing an existing one ("spawne fünf neue Claude Code  # i18n-allow: quoted spoken input
# Terminals").
#
# Why it needs its own detector instead of a router tool: the sentence opens
# with the very word the force-spawn heuristic reads as "dispatch a background
# agent". Left to the router, the turn becomes an invisible mission worker — the
# same class of failure ``detect`` above exists to fix, one layer up. So this is
# deterministic too, and it deliberately claims the turn BEFORE the
# vehicle-naming stand-down (see ``owns_turn``).
#
# The safety margin is one mandatory word: a TERMINAL NOUN.
# "Spawne fünf Terminals" is a workspace request;  # i18n-allow: quoted spoken input
# "spawne fünf Agenten" stays a background mission.  # i18n-allow: quoted spoken input
# A false positive here silently withholds a mission the user wanted,
# which is invisible; a false negative just costs one clearer sentence.

# Nouns that mean "a pane of the coding workspace". "Fenster"/"ventana"
# (window) is deliberately NOT here: a spoken "open two windows" is at least as
# likely to mean an application window, which is a Computer-Use request.
_PANE_NOUN_RE = re.compile(
    r"\b(?:terminals?|terminales|terminais|panes?|tabs?)\b",
    re.IGNORECASE,
)

# ``tab`` is shared vocabulary: inside the coding workspace it can mean a pane,
# but beside an explicit browser surface it means a browser tab. The workspace
# must never win that collision merely because it happens to be open. This is a
# context veto rather than deleting ``tab`` from the pane vocabulary, so the
# established shorthand "open three more tabs" keeps working.
_BROWSER_TAB_CONTEXT_RE = re.compile(
    r"\b(?:browser|chrome|firefox|safari|microsoft\s+edge|web\s*site|webpage|"
    r"incognito|private|guest|"
    r"webseite|internetseite|inkognito|privat|gast|"  # i18n-allow: input vocab
    r"navegador|sitio\s+web|p[aá]gina\s+web|"  # i18n-allow: input vocab
    r"inc[oó]gnit\w*|privad\w*|"  # i18n-allow: input vocab
    r"s[ií]tio\s+web|p[aá]gina\s+da\s+internet|an[oó]nim\w*)\b",  # i18n-allow: input vocab
    re.IGNORECASE,
)


def _pane_nouns(text: str) -> list[re.Match[str]]:
    """Return coding-pane nouns, excluding tabs owned by a named browser."""
    browser_owns_tabs = _BROWSER_TAB_CONTEXT_RE.search(text) is not None
    return [
        match
        for match in _PANE_NOUN_RE.finditer(text)
        if not (browser_owns_tabs and match.group(0).casefold() in {"tab", "tabs"})
    ]
_ADDITIVE_RE = re.compile(
    r"\b(?:noch|weitere\w*|zus[aä]tzlich\w*|mehr|another|"  # i18n-allow: input vocab
    r"more|"
    r"extra|"
    r"otr[oa]s?|m[aá]s|"
    r"outr[oa]s?|mais)\b",  # i18n-allow: input vocab
    re.IGNORECASE,
)

# An utterance that OPENS with an information-question shape is asking about
# terminals, not asking for them.
# This includes prepositional questions ("with which shortcut …") and
# first-person modals ("can I …"); neither is an order to the assistant. A
# polite request that merely ends in a question mark is not excluded: it is a
# real request, and the filler prefix above strips its politeness for the
# composer anyway.
_QUESTION_OPENER_RE = re.compile(
    r"^\s*[¿]?(?:"
    # A preposition can legitimately precede the interrogative. Without this,
    # "with which shortcut can I open a browser tab" opened an IDE pane.
    r"(?:mit|in|auf|an|von|zu|unter|[uü]ber|f[üu]r|durch)"  # i18n-allow: input vocab
    r"\s+welche\w*|"  # i18n-allow: input vocab
    r"(?:with|in|on|at|from|to|under|for|by|through)\s+which|"
    r"(?:con|en|de|a|para|por)\s+(?:qu[eé]|cu[aá]les?)|"  # i18n-allow: input vocab
    r"(?:com|em|no|na|de|a|para|por)\s+(?:qual|quais)|(?:com|em)\s+que|"  # i18n-allow
    # First-person and impersonal modals ask about possibility or advice. Keep
    # second-person forms out: "can you open …" remains a polite command.
    r"(?:kann|k[oö]nnte|soll(?:te)?|muss|darf|d[üu]rfte)"  # i18n-allow: input vocab
    r"\s+(?:ich|man)|"  # i18n-allow: input vocab
    r"(?:can|could|should|must|may|would|do)\s+i|"
    r"(?:puedo|podr[ií]a|debo|se\s+puede)|"  # i18n-allow: input vocab
    r"(?:posso|devo|consigo|d[aá]\s+para)|"  # i18n-allow: input vocab
    r"wie|was|wieso|warum|wo|wann|welche\w*|wieviel\w*|"
    r"how|what|why|where|when|which|"
    r"c[oó]mo|qu[eé]|cu[aá]nt\w*|por\s+qu[eé]|d[oó]nde|cu[aá]ndo|"
    r"o\s+que|porqu[eê]|onde|quando|qual|quais|quant\w*"  # i18n-allow: input vocab
    r")\b",
    re.IGNORECASE,
)

# A recombined turn can preserve the connector that introduced its latest
# clause ("Und was passiert, wenn ...?"). Ignore only these bounded discourse
# words when deciding whether that clause is an information question; second-
# person requests such as "Und kannst du ...?" remain commands.
#
# The blank runs are possessive and the second one only follows the "¿": two
# adjacent ``\s*`` let the engine try every split of a long blank run
# (CodeQL py/polynomial-redos). The matched prefix is unchanged.
_QUESTION_DISCOURSE_PREFIX_RE = re.compile(
    r"^\s*+(?:¿\s*+)?(?:(?:und|and|y|e)\b[\s,;:–—-]*+)+",  # i18n-allow: input vocab
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class UncertainCli:
    """A word standing where a CLI name belongs, and the CLIs it could be."""

    spoken: str
    """The word as the transcript spelled it ("Klaudi", "Codecks")."""

    candidates: tuple[str, ...]
    """CLI names it could mean, best first. Never empty, never certain."""


@dataclass(frozen=True, slots=True)
class SpawnGroup:
    """One "N of agent X" part of a spawn request."""

    count: int
    agent: str | None
    """``"claude"`` / ``"codex"``, or ``None`` to inherit the last pane's."""


@dataclass(frozen=True, slots=True)
class SpawnTerminalsRequest:
    """A spoken request to open more panes in the coding workspace."""

    count: int
    """TOTAL panes to open across all groups, clamped to the workspace maximum."""

    agent: str | None
    """The first group's agent. Kept flat for the single-agent callers that
    predate mixed fleets; a mixed request is only fully described by
    ``groups``."""

    utterance: str
    """The original utterance, unmodified."""

    uncertain_cli: tuple[UncertainCli, ...] = ()
    """Words that stand where a CLI name belongs but name none of them clearly.

    The caller ASKS rather than acts on these — the maintainer's directive of
    2026-07-28: "wenn unklar ist, ob Claude Code oder Codex gemeint ist, soll
    er einfach nachfragen".  # i18n-allow: quoted maintainer directive

    Same asymmetry the pane-name question is built on (see ``clarify``): a
    needless question costs one word, while a wrong guess opens the wrong
    coding agent, on the wrong subscription, and the user finds out when it
    starts answering in the wrong style.
    """

    unsupported: tuple[str, ...] = ()
    """Coding CLIs the user counted that this workspace does not offer.

    Named rather than dropped. A product this app has no terminal kind for used
    to fall out of the parse without a word — "two Claudes and one Gemini Code"
    opened two panes, and the third was missing with nothing anywhere saying
    why. The caller speaks these back next to the panes that did open.
    """

    groups: tuple[SpawnGroup, ...] = ()
    """The requested fleet, in the order the user said it.

    "5 Codex and 3 Claude Code terminals" is TWO groups. Reading only the first
    number and the first agent — which is what this detector used to do —
    opened five Codex panes and dropped the three Claude ones without telling
    anyone (maintainer report 2026-07-26)."""


@dataclass(frozen=True, slots=True)
class CloseTerminalsRequest:
    """A spoken request to close a whole kind of workspace terminal."""

    agent: str | None
    """``"claude"`` / ``"codex"``, or ``None`` for every coding CLI."""

    utterance: str

#: Any number, spoken or written, as its own token.
_COUNT_TOKEN_RE = re.compile(r"\b(?:\d{1,3}|[^\W\d_]+)\b", re.UNICODE)

#: How far a count may sit in front of the CLI name it belongs to.
#:
#: Wide enough for the words people put between them — "two of the new Claude
#: Code terminals" — and narrow enough that a number from an earlier part of the
#: clause cannot reach across into a group it was never about. Measured in
#: characters rather than words because that is what the rest of this module
#: already reasons in.
_COUNT_AGENT_MAX_GAP = 40

# Keep terminal opening grammar inside the clause that actually contains the
# pane noun. The live 2026-07-27 failure contained "ten new terminals" as a
# reference to work already done and "start 50 sub-agents" much later. Global
# noun/verb/number searches joined those unrelated fragments into a fresh
# 50-terminal request.
_CLAUSE_RE = re.compile(r"[^.!?;\n]+")


@dataclass(frozen=True, slots=True)
class _SpawnSpan:
    start: int
    end: int
    parse_text: str
    truncated: bool = False
    """A briefing verb cut the fleet parse short: everything after this span
    is the new panes' WORK, and no later clause may be read as more panes."""


#: How close an additive must hug a number to vouch for it as a fleet size
#: when the pane noun is elided ("noch drei", "three more"). Much tighter
#: than ``_COUNT_AGENT_MAX_GAP`` on purpose: an additive a whole clause away
#: is ordinary conversation, and reading it as spawn evidence would hand the
#: veto below back the very over-reach it exists to stop.
_ADDITIVE_NEAR_GAP = 16

#: What counts as an enumerator's own predicate when it is not a full
#: instruction verb: a modal handing the slice over, or the preposition of an
#: elided-verb complement.
_DISTRIBUTIVE_PREDICATE_RE = re.compile(
    r"\b(?:soll\w*|m[uü]ss\w*|kann|k[oö]nn\w*|darf\w*|"  # i18n-allow: input vocab
    r"should|shall|must|can|could|will|would|takes?|gets?|does|"
    r"deber?[ií]?an?|pueden?|podr[ií]an?|"
    r"deve\w*|pode\w*|fica|trata|com|em|no|na|"  # i18n-allow: input vocab
    r"auf|f[uü]r|on|for|en|an|mit|with|con)\b",  # i18n-allow: input vocab
    re.IGNORECASE,
)

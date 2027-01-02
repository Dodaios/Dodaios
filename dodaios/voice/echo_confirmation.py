"""End-focus templater + deterministic yes/no classifier (Phase 7.4).

Plan-§7.4 echo-question templates (DE+EN), end-focus principle: the NEW
VALUE sits in the last tokens of the sentence, so STT mis-hears jump out to
the user immediately.

Defense-in-depth against a TTS secret leak (Plan-§AP-2):
sensitive paths (FORBIDDEN_PATTERNS or `MutableSpec.sensitive=True`)
withhold the value entirely — the echo sentence ends with "a
new value. Confirm?" instead of speaking the plain-text value.

Pattern-match classifier (Plan-§AP-12): no LLM call. Veto takes
priority over confirm (safety bias). Ambiguous input (hedging words
like "maybe", "wait") stays `ambiguous` — the state machine waits until timeout.
"""
from __future__ import annotations

import re
import unicodedata
from typing import TYPE_CHECKING, Any, Literal

from dodaios.i18n import catalog as i18n_catalog

if TYPE_CHECKING:
    from dodaios.core.self_mod import PendingMutation
from dodaios.core.self_mod.errors import (
    PreValidateError,
    ReloadError,
    RollbackError,
)

# ----------------------------------------------------------------------
# Pattern lists
# ----------------------------------------------------------------------

# Plan-§7.4 + prompt extension. Veto is checked via a word-boundary
# regex, so that "nichtig" (an affirmative in southern German dialect — rare) doesn't  # i18n-allow
# falsely trigger as a veto. The `nicht` pattern is deliberately strict.  # i18n-allow
_CONFIRM_PATTERNS_DE: tuple[str, ...] = (
    r"\bja\b",
    r"\bbest(ä|ae)tig(e|en|t)?\b",  # i18n-allow
    r"\bmach\b",
    r"\bmach('s| es)\b",
    r"\blos\b",
    r"\bokay\b",
    r"\bok\b",
    r"\bpasst\b",
    r"\bstimmt\b",
    r"\bkorrekt\b",
    r"\bgenau\b",
    r"\brichtig\b",
)

_CONFIRM_PATTERNS_EN: tuple[str, ...] = (
    r"\byes\b",
    r"\bconfirm(ed|s)?\b",
    r"\bdo it\b",
    r"\bcorrect\b",
    r"\bsure\b",
    r"\bgo ahead\b",
    r"\bgo for it\b",
    r"\baffirmative\b",
)

_VETO_PATTERNS_DE: tuple[str, ...] = (
    r"\bnein\b",
    r"\babbreche?n?\b",
    r"\bstop+\b",
    r"\babbruch\b",
    r"\bnicht\b",
    r"\bdoch nicht\b",  # i18n-allow
    r"\blass\b",
    r"\blass das\b",
    r"\bfalsch\b",
)

_VETO_PATTERNS_EN: tuple[str, ...] = (
    r"\bno\b",
    r"\bcancel\b",
    r"\babort\b",
    r"\bwrong\b",
    r"\bnever ?mind\b",
    r"\bstop\b",
)

_AMBIGUOUS_PATTERNS_DE: tuple[str, ...] = (
    r"\bvielleicht\b",
    r"\bwarte\b",
    r"\bmoment\b",
    r"\b(öh|öhm|äh|ähm|ehm|hmm|hm)\b",  # i18n-allow
    r"\bwei(ß|ss) (ich )?nicht\b",  # i18n-allow
    r"\bunklar\b",
)

_AMBIGUOUS_PATTERNS_EN: tuple[str, ...] = (
    r"\bmaybe\b",
    r"\bwait\b",
    r"\bnot sure\b",
    r"\bidk\b",
    r"\b(uh|uhm|hmm|hm)\b",
)

# Spanish (Runtime Output Language doctrine: the classifier must cover es too —
# an es-pinned user could not confirm/veto by voice before this; "es" silently
# used the German patterns). Veto keeps priority over confirm (safety bias,
# Plan-§AP-12). NB: "para" is deliberately NOT a veto keyword — it is also the
# common preposition ("para enviar" = "to send"), so it would cause false vetoes;
# unambiguous stop words are used instead.
_CONFIRM_PATTERNS_ES: tuple[str, ...] = (
    r"\bs[íi]\b",
    r"\bvale\b",
    r"\bclaro\b",
    r"\bhazlo\b",
    r"\bhaz\b",
    r"\bcorrecto\b",
    r"\bde acuerdo\b",
    r"\bacuerdo\b",
    r"\badelante\b",
    r"\bdale\b",
    r"\bconfirm(o|ar|ado)?\b",
    r"\bperfecto\b",
    r"\bexacto\b",
)

_VETO_PATTERNS_ES: tuple[str, ...] = (
    r"\bno\b",
    r"\bcancela(r)?\b",
    r"\babortar?\b",
    r"\bdet(é|e)n(te)?\b",
    r"\bd(é|e)jalo\b",
    r"\bolv[ií]da(lo)?\b",
    r"\balto\b",
    r"\bbasta\b",
    r"\bmal\b",
    r"\bincorrecto\b",
    r"\bnegativo\b",
)

_AMBIGUOUS_PATTERNS_ES: tuple[str, ...] = (
    r"\bquiz[aá]s?\b",
    r"\btal vez\b",
    r"\bespera\b",
    r"\bmomento\b",
    r"\bni idea\b",
)

# European Portuguese (Runtime Output Language doctrine: every supported
# language gets its own patterns). As in Spanish, "para" is NOT a veto keyword:
# it is the common preposition ("para enviar" = "to send"). "não sei" needs no
# ambiguous entry — the veto pass sees "não" first (safety bias, Plan-§AP-12).
# A bare "podes" ("can you") is NOT a confirmation: it opens questions such as
# "podes repetir?" ("can you repeat that?"), which must never approve a pending
# action. It counts only with a go-ahead verb, and "faz" ("do") only as the
# whole reply or as "faz isso" / "faz lá" ("do that").
_CONFIRM_PATTERNS_PT: tuple[str, ...] = (
    r"\bsim\b",
    r"\bclaro\b",
    r"\bpode ser\b",
    r"\bpodes (avan(ç|c)ar|continuar|enviar|fazer|mandar|seguir)\b",
    r"\bfor(ç|c)a\b",
    r"^\W*faz\W*$",
    r"\bfaz (isso|l(á|a))\b",
    r"\bavan(ç|c)a\b",
    r"\bok\b",
    r"\bokay\b",
    r"\bcerto\b",
    r"\bcorreto\b",
    r"\bexato\b",
    r"\bperfeito\b",
    r"\bde acordo\b",
    r"\bconfirm(o|ar|ado)?\b",
    r"\bv(á|a) l(á|a)\b",
)

_VETO_PATTERNS_PT: tuple[str, ...] = (
    r"\bn(ã|a)o\b",
    r"\bcancela(r)?\b",
    r"\baborta(r)?\b",
    r"\bp(á|a)ra com isso\b",
    r"\bdeixa estar\b",
    r"\bdeixa l(á|a)\b",
    r"\besquece\b",
    r"\bnem pensar\b",
    r"\balto\b",
    r"\bbasta\b",
    r"\berrado\b",
    r"\bincorreto\b",
    r"\bnegativo\b",
)

_AMBIGUOUS_PATTERNS_PT: tuple[str, ...] = (
    r"\btalvez\b",
    r"\bse calhar\b",
    r"\bespera\b",
    r"\bmomento\b",
    r"\bsei l(á|a)\b",
    r"\b(hum|hmm|hm|eh)\b",
)

ResponseVerdict = Literal["confirm", "veto", "ambiguous", "unknown"]


def classify_response(
    transcript: str, *, language: str = "de"  # input language, not output
) -> ResponseVerdict:
    """Deterministically classifies the user's answer (no LLM call).

    Order: Veto > Confirm > Ambiguous > Unknown.
    Veto priority is a **safety property** (Plan-§AP-12): for input like
    "no, actually yes" the negation is taken seriously, not ignored.
    """
    if not transcript:
        return "unknown"
    # A decomposed "não" is the same no.
    norm = unicodedata.normalize("NFC", transcript).lower().strip()
    if not norm:
        return "unknown"

    norm_lang = str(language or "").strip().lower().replace("_", "-").split("-", 1)[0]
    if norm_lang == "de":
        veto_pats = _VETO_PATTERNS_DE
        confirm_pats = _CONFIRM_PATTERNS_DE
        ambig_pats = _AMBIGUOUS_PATTERNS_DE
    elif norm_lang == "es":
        veto_pats = _VETO_PATTERNS_ES
        confirm_pats = _CONFIRM_PATTERNS_ES
        ambig_pats = _AMBIGUOUS_PATTERNS_ES
    elif norm_lang == "pt":
        veto_pats = _VETO_PATTERNS_PT
        confirm_pats = _CONFIRM_PATTERNS_PT
        ambig_pats = _AMBIGUOUS_PATTERNS_PT
    else:
        veto_pats = _VETO_PATTERNS_EN
        confirm_pats = _CONFIRM_PATTERNS_EN
        ambig_pats = _AMBIGUOUS_PATTERNS_EN

    for pat in veto_pats:
        if re.search(pat, norm):
            return "veto"
    for pat in confirm_pats:
        if re.search(pat, norm):
            return "confirm"
    for pat in ambig_pats:
        if re.search(pat, norm):
            return "ambiguous"
    return "unknown"


# An approval is a short answer made only of go-ahead words: "Ja, send ihn"
# approves (refused live 2026-10-01 by an exact-phrase list), while "yes,
# change the target" or "ja, aber warte" carry something else and do not.
_GO_AHEAD_WORDS = frozenset(
    {
        # English
        "yes", "yeah", "yep", "sure", "ok", "okay", "please", "confirm", "confirmed",
        "do", "it", "go", "ahead", "send", "run", "start", "that", "now",
        # German  # i18n-allow: spoken confirmation vocabulary
        "ja", "jo", "jep", "klar", "gerne", "genau", "bitte", "bestätigen",  # i18n-allow
        "bestätigt", "mach", "machs", "das", "es", "ihn", "sie",  # i18n-allow
        "schick", "schicke", "schicks",  # i18n-allow
        "sende", "senden", "los", "ab", "raus", "jetzt", "starte", "starten",  # i18n-allow
        # Spanish
        "sí", "si", "claro", "vale", "dale", "confirmo", "hazlo", "envía", "envialo",
        "envíalo", "adelante",
        # European Portuguese  # i18n-allow: spoken confirmation vocabulary
        "sim", "avança", "avanca", "força", "forca", "pode", "podes", "faz",
        "isso", "manda", "envia", "certo", "confirmado",
    }
)  # fmt: skip
_LOCALES = ("de", "en", "es", "pt")
_NO_WORDS = frozenset(
    {"no", "nope", "nah", "nein", "nee", "nö", "não", "nao"}  # i18n-allow: spoken refusals
)
_POLITE = frozenset(
    {"thanks", "thank", "you", "please", "danke", "bitte", "gracias", "obrigado", "obrigada"}
)


def spoken(text: str) -> str:
    """An utterance in the one form every rule here reads (NFC, lower case, plain ')."""
    text = unicodedata.normalize("NFC", text or "").replace("\u2019", "'")
    return " ".join(text.casefold().split())


def only_go_ahead(text: str) -> bool:
    """Whether an answer is made of go-ahead words alone and no locale hears a veto.

    The session language cannot pick the locale (it is a guess before anyone
    speaks), so all of them vet the answer.
    """
    words = re.sub(r"[^\w\s]", " ", spoken(text)).split()
    if not words or any(word not in _GO_AHEAD_WORDS for word in words):
        return False
    return all(classify_response(text, language=locale) != "veto" for locale in _LOCALES)


def is_plain_yes(text: str) -> bool:
    """A short yes with nothing else in it, in any locale."""
    return only_go_ahead(text) and any(
        classify_response(text, language=locale) == "confirm" for locale in _LOCALES
    )


def is_bare_no(text: str) -> bool:
    """A no with nothing but courtesies: "no", "nein danke".

    A sentence that merely holds a "not" or a "stop" may be about anything
    ("stop the music", "why not?"), and "no, send it like that" answers the
    other half of a question.
    """
    words = re.sub(r"[^\w\s]", " ", spoken(text)).split()
    return "?" not in text and bool(_NO_WORDS & set(words)) and all(
        word in _NO_WORDS or word in _POLITE for word in words
    )


# ----------------------------------------------------------------------
# Sensitive path check
# ----------------------------------------------------------------------


def is_sensitive_path(path: str) -> bool:
    """True if the path holds a value that must NOT be read aloud.

    Three sources:
    1. `SelfModRegistry.is_forbidden(path)` (FORBIDDEN_PATTERNS)
    2. `MutableSpec.sensitive == True` (explicitly set)
    3. Heuristic: path contains key/secret/token/password as a substring
    """
    from dodaios.core.self_mod.registry import SelfModRegistry

    if SelfModRegistry.is_forbidden(path):
        return True
    spec = SelfModRegistry.get_spec(path)
    if spec is not None and spec.sensitive:
        return True
    # Defense-in-depth: heuristic against accidental allowlist expansions.
    # Sub-agent-review-MINOR (2026-04-26): marker list expanded with `bearer`,
    # `oauth`, `pat` (Personal Access Token), `cookie`, `session_id`.
    lowered = path.lower()
    return any(
        marker in lowered
        for marker in (
            "api_key",
            "api-key",
            "password",
            "passwd",
            "token",
            "secret",
            "credential",
            "bearer",
            "oauth",
            "session_id",
            "session-id",
            "cookie",
        )
    ) or any(
        # `pat` as a whole word (GitHub PAT), not as a substring of e.g. "patch".
        re.search(rf"(?:^|[._-]){marker}(?:$|[._-])", lowered)
        for marker in ("pat",)
    )


# ----------------------------------------------------------------------
# Voice label extraction
# ----------------------------------------------------------------------


def _voice_label(description: str) -> str:
    """Voice-friendly label derived from the description.

    Cuts everything from the first parenthesis: "TTS provider (hot-reload
    covered)" → "TTS provider". Trailing punctuation is also stripped, so
    the templater can slot in a clean phrase.
    """
    head = description.split("(")[0].strip()
    return head.rstrip(",;:.!?")


# Spoken words for primitive values, per supported reply language. An
# unknown language code speaks English (AP-21), never German.
_VALUE_WORDS: dict[str, dict[str, str]] = i18n_catalog.locale_maps(
    "voice.echo_confirmation.value_words"
)


def _lang_key(language: str, table: dict[str, Any]) -> str:
    """*language* when the table carries it, else English."""
    key = str(language or "").strip().lower().replace("_", "-").split("-", 1)[0]
    return key if key in table else "en"


def _format_value_for_speech(value: Any, language: str = "en") -> str:
    """Voice-friendly string from a primitive value.

    Phase 7.4 keeps this simple — number verbalization ("one point three")
    is Phase 7.6 (ideally TTS handles that itself). Here: stringify.
    """
    words = _VALUE_WORDS[_lang_key(language, _VALUE_WORDS)]
    if isinstance(value, bool):
        # bool must be checked BEFORE int (bool is an int subtype).
        return words["on"] if value else words["off"]
    if value is None:
        return words["empty"]
    return str(value)


# ----------------------------------------------------------------------
# Echo question templates (Plan-§7.4 end-focus)
# ----------------------------------------------------------------------


_ECHO_TEMPLATES: dict[str, str] = i18n_catalog.table("voice.echo_confirmation.echo_templates")
_ECHO_TEMPLATES_SENSITIVE: dict[str, str] = i18n_catalog.table(
    "voice.echo_confirmation.echo_templates_sensitive"
)


def format_confirmation(
    pending: PendingMutation, *, language: str = "en"
) -> str:
    """Renders the echo question per Plan-§7.4 + sensitive protection.

    End-focus: the `new_value` sits in the last 3 tokens of the sentence
    (right before the localized "Confirm?" word). For sensitive paths, the
    value is omitted entirely — defense-in-depth against a TTS secret leak.
    """
    label = _voice_label(pending.description)
    lang = _lang_key(language, _ECHO_TEMPLATES)
    if is_sensitive_path(pending.path):
        return _ECHO_TEMPLATES_SENSITIVE[lang].format(label=label)
    return _ECHO_TEMPLATES[lang].format(
        label=label,
        old=_format_value_for_speech(pending.old_value, lang),
        new=_format_value_for_speech(pending.new_value, lang),
    )


# ----------------------------------------------------------------------
# Outcome templates (Plan-§7.4 table)
# ----------------------------------------------------------------------


OutcomeKind = Literal[
    "safe_applied",  # SAFE tier bypass
    "applied",       # SUCCESS, no restart
    "applied_restart",  # SUCCESS, with restart
    "validate_failed",  # PRE-VALIDATION FAIL
    "rollback",      # ROLLBACK
    "vetoed",        # REJECT
    "timeout",       # TIMEOUT
]

# Generic stand-ins for sensitive values / errors (no plaintext leak).
_OUTCOME_WORDS: dict[str, dict[str, str]] = i18n_catalog.locale_maps(
    "voice.echo_confirmation.outcome_words"
)

# Outcome sentences; placeholders {label}, {new}, {old}, {err}.
_OUTCOME_TEMPLATES: dict[str, dict[str, str]] = i18n_catalog.locale_maps(
    "voice.echo_confirmation.outcome_templates"
)


def format_outcome(
    kind: OutcomeKind,
    pending: PendingMutation,
    *,
    language: str = "en",
    short_error: str | None = None,
) -> str:
    """Plan-§7.4 voice-output templates.

    Sub-agent-review-BLOCKER (2026-04-26): when `is_sensitive_path == True`,
    NOT ONLY `new_value`/`old_value` but ALSO `short_error` is
    replaced with a generic phrase — a Pydantic pre-validate
    message can contain the plaintext value via `repr()` and would
    otherwise leak it (Plan-§AP-2).
    """
    lang = _lang_key(language, _OUTCOME_TEMPLATES)
    words = _OUTCOME_WORDS[lang]
    label = _voice_label(pending.description)
    is_sens = is_sensitive_path(pending.path)
    if is_sens:
        new_str = words["new_value"]
        old_str = words["old_value"]
        # Generic phrase — no plaintext leak via the exception message.
        err = words["validation_failed"]
    else:
        new_str = _format_value_for_speech(pending.new_value, lang)
        old_str = _format_value_for_speech(pending.old_value, lang)
        err = short_error or words["unknown_error"]
    template = _OUTCOME_TEMPLATES[lang].get(kind, "")
    return template.format(label=label, new=new_str, old=old_str, err=err)


def short_error_from_exception(exc: BaseException, language: str | None = None) -> str:
    """Shortens a pipeline exception to a voice-friendly phrase.

    Sub-agent-review-MAJOR (2026-04-26): the fallback branch used to pass
    arbitrary exception strings through — if a future caller
    widens the catch block (e.g. `except Exception`), the fallback
    would leak plaintext values into TTS. Now: only a hard allowlist of
    phrases, plus the Pydantic field path (no value) for PreValidateError.
    The phrase is in ``language`` (the flow's language), English otherwise.
    """
    from dodaios.i18n import t

    if isinstance(exc, PreValidateError):
        # `str(exc)` contains `repr(new_value)` in writer.py:_mutate_locked.
        # We discard the message entirely and return a generic
        # phrase. The detailed trace lands in the audit log, not in the TTS.
        return t("self_mod.short_error.pre_validate", language)
    if isinstance(exc, ReloadError):
        return t("self_mod.short_error.reload", language)
    if isinstance(exc, RollbackError):
        return t("self_mod.short_error.rollback", language)
    return t("self_mod.short_error.unexpected", language)

"""Shared wake vocabulary and transcript normalization helpers."""

from __future__ import annotations

import re
import unicodedata

WAKE_ENGINES: tuple[str, ...] = ("dodaios",)
DEFAULT_WAKE_PHRASE = "Dodaios"
# Both overlapping windows must clear this score. The synthetic development
# set includes noisy near words that clear 0.98 in two successive windows.
PRODUCTION_WAKE_THRESHOLD = 0.99

# Known Whisper silence/noise hallucination boilerplate (YouTube end cards,
# broadcaster subtitle credits, ad outros). Single definition here (leaf
# module) so BOTH the pipeline's brain-call filter and the rolling wake's
# bias-echo confirm consume one list (BUG-008 drift rule). Moved from
# ``pipeline._STT_HALLUCINATION_RE`` 2026-07-02 — pipeline aliases this.
STT_HALLUCINATION_RE = re.compile(
    r"\b("
    r"im\s+auftrag\s+des|"
    r"untertitel\s+(von|der|im\s+auftrag)|"  # i18n-allow: German Whisper-noise STT vocabulary
    r"untertitelung\s+des\s+(zdf|wdr|ndr|swr|br|ard|arte)"
    r"(\s+(fuer|für|fur)\s+funk)?(\s*,?\s*\d{4})?|"  # i18n-allow: Whisper-noise STT vocabulary
    r"(eine\s+)?(sendung|produktion|redaktion|programm)\s+"
    r"(des|der|von)\s+(zdf|wdr|ndr|swr|br|ard|arte)"  # i18n-allow: Whisper-noise STT vocabulary
    r"(\s*,?\s*\d{4})?|"
    r"(zdf|wdr|ndr|swr|br|ard|arte)\s+"
    r"(fernsehen|mediagroup|rundfunk)(\s*,?\s*\d{4})?|"
    r"(norddeutscher|westdeutscher|bayerischer)\s+rundfunk|"
    r"mediagroup|"
    r"abonnier(e|t|en)?\s+(den|meinen)\s+kanal|"
    r"thanks\s+for\s+watching|"
    r"thank\s+you|"
    r"vielen\s+dank|"
    r"mm-?hmm|"
    r"please\s+subscribe|"
    r"copyright\s+\d{4}|"
    r"all\s+rights\s+reserved|"
    r"www\.|https?://"
    r")\b",
    re.IGNORECASE,
)

# Longest recording the silence-hallucination filter is allowed to judge. Above
# it the filter stands down entirely: a person who spoke for three seconds said
# something, and "thank you very much for the update" is a real sentence that
# happens to open with the same words as the boilerplate. Below it there is
# barely room for a real utterance, which is exactly the window in which a
# near-silent microphone makes a Whisper-family model produce its subtitle
# credits.
SILENCE_HALLUCINATION_MAX_S = 2.5

# Words that occur in the hallucination markers themselves, DERIVED from the one
# shared pattern rather than written out a second time — a second list would
# stop agreeing with the first the day either is touched (BUG-008). Regex
# metacharacters contribute the odd single letter, so anything shorter than two
# characters is dropped; digits never enter, which is what lets a boilerplate
# year ("copyright 2020") count as covered.
_HALLUCINATION_WORD_RE = re.compile(r"[^\W\d_]{2,}", re.UNICODE)
_HALLUCINATION_VOCABULARY: frozenset[str] = frozenset(
    _HALLUCINATION_WORD_RE.findall(STT_HALLUCINATION_RE.pattern.lower())
)


def is_silence_hallucination(text: str, duration_s: float) -> bool:
    """Is *text* boilerplate a silent microphone produced, not speech?

    Two independent conditions, and BOTH are needed — either one alone gets a
    real utterance deleted:

    * **The recording is short.** Whisper hallucinates on near-silence, so the
      filter only judges recordings too short to hold much else. The audio
      length is the honest measure here (see the callers), not the wall clock.
    * **The boilerplate is the WHOLE utterance.** ``STT_HALLUCINATION_RE``
      matches a substring, which is the right shape for the voice lane — there
      the question is "may this reach the brain". On a transcript the question
      is different: "thank you very much for the update" contains a marker and
      is a sentence the user dictated. So a match is necessary but not
      sufficient; every word of the transcript must also come from the markers'
      own vocabulary. "Thank you for watching!" passes that test (the shared
      pattern spells the outro "thanks for watching", and the vocabulary covers
      the other spelling for free). The same holds in every language the
      pattern carries markers for: a real sentence that merely opens with a
      polite formula survives, because the words after it — "update", a file
      name, a question — are nobody's boilerplate.

    Digits are ignored on purpose: the markers carry years, and a year is not
    what distinguishes a hallucination from a sentence.

    Lives here, in the leaf module beside the pattern itself, because BOTH the
    dictation delivery gate and the realtime input recognizer need the same
    verdict — a second copy would stop agreeing with the first (BUG-008).
    """
    if duration_s >= SILENCE_HALLUCINATION_MAX_S:
        return False
    body = (text or "").strip()
    if not body or STT_HALLUCINATION_RE.search(body) is None:
        return False
    words = _HALLUCINATION_WORD_RE.findall(body.lower())
    return bool(words) and all(word in _HALLUCINATION_VOCABULARY for word in words)


# Common wake prefixes stripped when deriving the phrase *core* for model
# lookup and canonical keyword names. The matcher may still keep an explicit
# prefix when the configured phrase includes one.
WAKE_PREFIXES: frozenset[str] = frozenset(
    {
        "hey",
        "hi",
        "ok",
        "okay",
        "hello",
        "hallo",
        "yo",
        "hej",
        # Russian wake prefixes (speech-recognition vocabulary).
        "привет",
        "эй",
        "окей",
        "ок",
        "алло",
        "слушай",
    }
)

INSTANT_WAKE_PHRASES: tuple[str, ...] = (DEFAULT_WAKE_PHRASE,)

# Keep all Unicode letters and digits (Latin, Cyrillic, CJK, etc.) while
# splitting on punctuation, whitespace and underscores.
_NORMALISE_RE = re.compile(r"[\W_]+")
_MATCH_NORMALISE_RE = re.compile(r"[\W_]+")


def _strip_diacritics(text: str) -> str:
    """Return a diacritic-folded form for STT matching, not display.

    Folds Latin accents, German sharp-s (to ``ss``), and Russian ``ё -> е``
    (which ASR lexicons treat interchangeably), while preserving distinct
    Cyrillic letters such as ``й`` whose NFKD decomposition would otherwise
    collapse onto ``и``.
    """
    out: list[str] = []
    for ch in text or "":
        if ch == "ß":  # i18n-allow
            out.append("ss")
        elif ch in ("ё", "Ё"):
            out.append("е")
        elif ch in ("й", "Й"):
            out.append("й")
        else:
            decomposed = unicodedata.normalize("NFKD", ch)
            out.extend(c for c in decomposed if not unicodedata.combining(c))
    return "".join(out)


def normalize_phrase(phrase: str) -> list[str]:
    """Lower-case, strip punctuation, split into word tokens.

    Preserves Unicode letters (accented Latin, sharp-s, Cyrillic, etc.).
    Empty/whitespace input returns ``[]``.
    """
    cleaned = _NORMALISE_RE.sub(" ", (phrase or "").lower()).strip()
    return cleaned.split() if cleaned else []


def normalize_phrase_for_match(phrase: str) -> list[str]:
    """Tokenise for fuzzy wake matching with accents folded away."""
    folded = _strip_diacritics(phrase).lower()
    cleaned = _MATCH_NORMALISE_RE.sub(" ", folded).strip()
    return cleaned.split() if cleaned else []


def phrase_core(phrase: str) -> list[str]:
    """Return the phrase tokens with leading wake-prefixes removed.

    ``"Hey Athena"`` -> ``["athena"]``; ``"Computer"`` -> ``["computer"]``.
    If every token is a prefix (e.g. ``"hey"``) the tokens are kept as-is so we
    never return an empty core for a non-empty phrase.
    """
    tokens = normalize_phrase(phrase)
    core = list(tokens)
    while core and core[0] in WAKE_PREFIXES:
        core.pop(0)
    return core or tokens


def phrase_core_for_match(phrase: str) -> list[str]:
    """Return wake-prefix-stripped tokens for accent-insensitive matching."""
    tokens = normalize_phrase_for_match(phrase)
    core = list(tokens)
    while core and core[0] in WAKE_PREFIXES:
        core.pop(0)
    return core or tokens


def sound_fold(token: str) -> str:
    """Collapse sound-equivalent spelling variants onto one canonical form.

    A small local Whisper mis-spells a proper-noun wake word in sound-equivalent
    ways ("Nico" -> "Niko"/"Nicko"/"Nikko", "Sophie" -> "Sofie"). Folding the
    common variances a wake word actually sees — ``c``/``k``, ``ck``, ``ph``/``f``,
    ``y``/``i``, and doubled letters — makes those forms compare EQUAL so the
    match no longer needs a perfect spelling. It only canonicalises spelling; it
    does NOT loosen the fuzzy ratio, so clearly different words still do not
    match (no extra false wakes). Expects an already lower-cased, accent-folded
    token (see :func:`normalize_phrase_for_match`). Applied AFTER wake-prefix
    stripping so a folded "hey" can never break prefix detection. Pure stdlib, so
    it behaves identically on every OS.
    """
    if not token:
        return token
    t = token.replace("ph", "f").replace("ck", "k")
    t = t.replace("c", "k").replace("y", "i")
    out: list[str] = []
    for ch in t:
        if out and out[-1] == ch:  # collapse doubles: Nikko -> niko, Emma -> ema
            continue
        out.append(ch)
    return "".join(out)

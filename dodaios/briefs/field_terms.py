"""The terms of the person's field of work for what they described in everyday words.

People describe a problem the way it looks to them ("the animation jumps
between the two points", "the sound pumps when someone talks"); the field has
one word for it (keyframe interpolation, sidechain ducking). Measured on coding
agents, swapping a word for a synonym changes nothing; naming the *thing* does:
the term is how the code, its tests and its documentation call it, so it is
what an agent can search for and what tells it which of several things was
meant. This module finds the field a request belongs to and the terms of that
field for the phrases the person used.

It reads a lexicon of fields (``field_data/*.json``): for each field the words
that show a request belongs to it (``cues``; ``strong`` cues belong to that
field alone) and its terms, each with the everyday phrases people use for it
in every supported language (``said``) and the names it has in code
(``code``). Nothing here asks a model: the same words always give the same
reading, it costs nothing, and it works without any provider signed in. The
writers that are models get the reading as a start and name the terms of
fields the lexicon does not know themselves (``WRITER_RULE``).

People rarely say a phrase the way the lexicon wrote it, so each term also
has a *fingerprint*: the content words of all its phrases in every language
and of its names, each weighted by how few terms share it. A request that
holds three of a term's words, close together and rare enough between them,
describes the term too ("the voice gets super quiet whenever the music kicks
in" is sidechain ducking, though no phrase says it so).

A reading is a reading of the person's words, never a fact about the
repository: everywhere it is shown it says so, and the code's own name wins
where it differs.

Phrase syntax (cues and ``said``): words separated by spaces, matched in order
with up to two other words between them, ignoring case and accents (a German
umlaut also matches its typed-out form, "ae"). ``word*`` matches every word
that starts with ``word``; ``a|b`` matches either, and stands for the one
written word it is part of ("nao bate|incorreta" is "nao", then "bate" or
"incorreta"). The same phrase in several language lists counts once.
"""

from __future__ import annotations

import json
import logging
import math
import re
import unicodedata
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from functools import cache
from pathlib import Path
from typing import Any, Final

from dodaios.briefs.terms import STOP_WORDS
from dodaios.core.agent_brief import FIELD_TERMS

__all__ = [
    "LANGUAGES",
    "WRITER_RULE",
    "Field",
    "FieldHit",
    "Reading",
    "Term",
    "TermHit",
    "lexicon",
    "lint",
    "read",
    "reading_for",
    "focus",
    "unsupported_topic",
]

log = logging.getLogger(__name__)

#: Every supported locale gives its everyday phrases (``dodaios/i18n/locales``).
LANGUAGES: Final[tuple[str, ...]] = ("en", "de", "es", "pt")
_DATA_DIR: Final[Path] = Path(__file__).with_name("field_data")

#: Extra words allowed between two words of a phrase.
_GAP: Final[int] = 2
#: Weights: an ordinary cue, a cue that belongs to one field only, a described term.
_CUE: Final[int] = 1
_STRONG: Final[int] = 3
_DESCRIBED: Final[int] = 2
#: A field counts from this score on.
_THRESHOLD: Final[int] = 3
#: A second field is kept when it scores at least this share of the first.
_SECOND_SHARE: Final[float] = 0.5
_MAX_FIELDS: Final[int] = 2
_MAX_TERMS: Final[int] = 6
#: A fingerprint match: this many of a term's words, within this many words of
#: a text, weighing at least this much together (each word by its rarity).
_LOOSE_WORDS: Final[int] = 3
_LOOSE_SPAN: Final[int] = 14
_LOOSE_WEIGHT: Final[float] = 6.0
#: A fingerprint match this heavy shows its field on its own, like a strong cue.
_LOOSE_SURE: Final[float] = 12.0
#: Words shorter than this say too little to be part of a fingerprint.
_MIN_PRINT: Final[int] = 4
#: Only the start of a long text is read: a request is said in its first lines.
_MAX_CHARS: Final[int] = 6_000
#: A brief is read whole when it is checked for the terms it names already.
_MAX_BRIEF_CHARS: Final[int] = 40_000

#: How a writer that is a model is told to use the reading, and to go beyond it.
WRITER_RULE: Final[str] = (
    "Name the field of work the request belongs to. " + FIELD_TERMS
)

_TOKEN = re.compile(r"[^\W_]+", re.UNICODE)


# --- the lexicon ---------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Phrase:
    """One phrase of the lexicon, compiled: its words, each exact or a prefix."""

    source: str
    words: tuple[tuple[tuple[str, bool], ...], ...]


@dataclass(frozen=True, slots=True)
class Term:
    """One term of a field: what it means, how people describe it, its names in code."""

    term: str
    means: str
    said: tuple[_Phrase, ...]
    code: tuple[str, ...] = ()
    #: The term's own name as a phrase: the person who uses it shows the field.
    named: _Phrase | None = None
    #: The content words of its phrases and names: (word, prefix, weight).
    print: tuple[tuple[str, bool, float], ...] = ()


@dataclass(frozen=True, slots=True)
class Field:
    """One field of work: the words that show it, and its terms."""

    key: str
    title: str
    cues: tuple[_Phrase, ...]
    strong: tuple[_Phrase, ...]
    terms: tuple[Term, ...]


def _norm(word: str) -> str:
    folded = unicodedata.normalize("NFKD", word.casefold().replace("ß", "ss"))  # i18n-allow
    return "".join(ch for ch in folded if not unicodedata.combining(ch))


#: A German umlaut is often typed out ("ae" for the a with two dots); a phrase with one
#: matches both spellings.
_TYPED_OUT: Final[dict[str, str]] = {"ä": "ae", "ö": "oe", "ü": "ue"}  # i18n-allow


def _split(option: str) -> tuple[list[str], bool]:
    return _TOKEN.findall(_norm(option.rstrip("*"))), option.endswith("*")


def _spellings(option: str) -> list[tuple[list[str], bool]]:
    """The words of one written option, once as folded and once with umlauts typed out."""
    found = [_split(option)]
    lowered = option.casefold()
    if any(ch in lowered for ch in _TYPED_OUT):
        typed = "".join(_TYPED_OUT.get(ch, ch) for ch in lowered)
        if _split(typed) != found[0]:
            found.append(_split(typed))
    return found


_Step = tuple[tuple[str, bool], ...]


def _steps_of(raw: str) -> list[_Step]:
    """The steps one written word of a phrase stands for."""
    alternatives = [option for option in raw.split("|") if option.strip("*")]
    if len(alternatives) == 1:
        # "b-roll" is one written word and two words of a text: each its own step.
        spellings = [s for s in _spellings(alternatives[0]) if s[0]]
        if not spellings:
            return []
        tokens, prefix = spellings[0]
        steps: list[_Step] = []
        for index, token in enumerate(tokens):
            last = prefix and index == len(tokens) - 1
            options = [(token, last)]
            for other, _ in spellings[1:]:
                if len(other) == len(tokens) and other[index] != token:
                    options.append((other[index], last))
            steps.append(tuple(options))
        return steps
    choice: list[tuple[str, bool]] = []
    for option in alternatives:
        for tokens, prefix in _spellings(option):
            if len(tokens) == 1:  # an alternative is one word (``lint`` says so)
                choice.append((tokens[0], prefix))
    return [tuple(choice)] if choice else []


def _compile(source: str) -> _Phrase | None:
    words = [step for raw in source.split() for step in _steps_of(raw)]
    return _Phrase(source=source, words=tuple(words)) if words else None


#: Common words of Spanish and Portuguese, and a few more of English, joining the
#: stop words of ``dodaios.briefs.terms``: speech vocabulary, matching data.
_STOP_MORE: Final[str] = (
    "para como pero cuando porque esta este esto estos todo todos mucho "  # i18n-allow
    "muito cada donde algo nada otra otro hace hacer tiene tener puede "  # i18n-allow
    "quiero favor quando isso esse essa onde outra outro fazer pode quero "  # i18n-allow
    "voce sempre nunca tambem siempre solo mais menos muy bien tudo cosa coisa "  # i18n-allow
    "aqui alli agora ahora entonces entao depois despues antes "  # i18n-allow
    "with when that this have from they them their what which would could should into "
    "your just like then than also only even dont doesn about after before again"
)
#: Words of ordinary software requests in every field ("convert this script to
#: typescript", "the background colour of the container"): rare in the lexicon,
#: so a fingerprint would weigh them heavily, yet they show no field. Phrases may
#: still use them; fingerprints leave them out. Matching data in four languages.
_EVERYDAY_CODE: Final[str] = (
    "script scripts javascript typescript python code codes coding file files folder "
    "function functions class classes method module component components container "
    "element convert type typed types background color colors colour colours "
    "datei dateien ordner funktion klasse hintergrund farbe farben "  # i18n-allow
    "archivo carpeta funcion fondo arquivo pasta funcao fundo "  # i18n-allow
    # Words of every bug report: they say something is off, not what.
    "wrong broken weird strange problem problems issue issues work works working "
    "fail fails failing failed correct right "
    "falsch kaputt komisch seltsam problem funktioniert "  # i18n-allow
    "roto rota extrano problema funciona errado errada quebrado estranho "  # i18n-allow
)
_STOP: Final[frozenset[str]] = frozenset(
    _norm(word) for word in (*STOP_WORDS, *_STOP_MORE.split())
)
_NOT_PRINTED: Final[frozenset[str]] = _STOP | frozenset(
    _norm(word) for word in _EVERYDAY_CODE.split()
)


def _printable(word: str) -> bool:
    """Whether a word says enough to be part of a fingerprint."""
    return len(word) >= _MIN_PRINT and word not in _NOT_PRINTED


def _print_of(said: Sequence[_Phrase], names: Sequence[str]) -> tuple[tuple[str, bool, float], ...]:
    """A term's content words, unweighted: its phrases' words, then its names' words."""
    found: dict[str, bool] = {}
    for phrase in said:
        for step in phrase.words:
            for word, prefix in step:
                if _printable(word):
                    found[word] = found.get(word, False) or prefix
    for name in names:
        spaced = re.sub(r"([a-z])([A-Z])", r"\1 \2", name).replace("_", " ")
        for word in _TOKEN.findall(_norm(spaced)):
            if _printable(word):
                found.setdefault(word, False)
    return tuple((word, prefix, 0.0) for word, prefix in found.items())


def _weighted(fields: Iterable[Field]) -> tuple[Field, ...]:
    """The fields with each fingerprint word weighted by how few terms share it."""
    fields = tuple(fields)
    terms = [term for field in fields for term in field.terms]
    shared = Counter(word for term in terms for word, _, _ in term.print)
    total = len(terms)

    def weigh(term: Term) -> Term:
        return replace(
            term,
            print=tuple(
                (word, prefix, math.log((total + 1) / (shared[word] + 0.5)))
                for word, prefix, _ in term.print
            ),
        )

    return tuple(replace(field, terms=tuple(weigh(t) for t in field.terms)) for field in fields)


def _name_phrase(name: str) -> _Phrase | None:
    """A term or code name as a phrase: its words in order, each with any ending
    ("flaky tests" names "flaky test"); words under four letters exactly."""
    words = _TOKEN.findall(_norm(name))
    if not words:
        return None
    return _Phrase(source=name, words=tuple(((word, len(word) >= 4),) for word in words))


def _phrases(raw: Any) -> tuple[_Phrase, ...]:
    """Phrases from a list, or from a mapping of language to list."""
    if isinstance(raw, dict):
        raw = [item for values in raw.values() if isinstance(values, list) for item in values]
    if not isinstance(raw, list):
        return ()
    found: dict[tuple[_Step, ...], _Phrase] = {}
    for item in raw:
        phrase = _compile(str(item or "")) if str(item or "").strip() else None
        # A word written alike in two languages ("video") is one cue, counted once.
        if phrase is not None and phrase.words not in found:
            found[phrase.words] = phrase
    return tuple(found.values())


def _field(row: dict[str, Any]) -> Field | None:
    key, title = str(row.get("key") or "").strip(), str(row.get("title") or "").strip()
    if not key or not title:
        return None
    terms: list[Term] = []
    for item in row.get("terms") or []:
        if not isinstance(item, dict) or not str(item.get("term") or "").strip():
            continue
        name = str(item["term"]).strip()
        said = _phrases(item.get("said"))
        code = tuple(str(c).strip() for c in item.get("code") or [] if str(c).strip())
        terms.append(
            Term(
                term=name,
                means=" ".join(str(item.get("means") or "").split()),
                said=said,
                code=code,
                named=_name_phrase(name),
                print=_print_of(said, (name, *code)),
            )
        )
    return Field(
        key=key,
        title=title,
        cues=_phrases(row.get("cues")),
        strong=_phrases(row.get("strong")),
        terms=tuple(terms),
    )


def _load_file(path: Path) -> list[Field]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        log.warning("field terms: %s is not readable and is left out", path.name, exc_info=True)
        return []
    rows = raw.get("fields") if isinstance(raw, dict) else None
    if not isinstance(rows, list):
        log.warning("field terms: %s holds no list of fields and is left out", path.name)
        return []
    fields = [_field(row) for row in rows if isinstance(row, dict)]
    return [field for field in fields if field is not None]


@cache
def lexicon() -> tuple[Field, ...]:
    """Every field of the lexicon, loaded once on first use (never at boot)."""
    found: dict[str, Field] = {}
    for path in sorted(_DATA_DIR.glob("*.json")):
        for field in _load_file(path):
            if field.key in found:
                log.warning("field terms: field %r is defined twice; %s wins", field.key, path.name)
            found[field.key] = field
    return _weighted(found.values())


# --- matching ------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Text:
    """A text as its normalized words, each with where it stands in the original."""

    original: str
    words: tuple[str, ...]
    spans: tuple[tuple[int, int], ...]

    @classmethod
    def of(cls, text: str, *, limit: int = _MAX_CHARS) -> _Text:
        original = (text or "")[:limit]
        words: list[str] = []
        spans: list[tuple[int, int]] = []
        for match in _TOKEN.finditer(original):
            for token in _TOKEN.findall(_norm(match.group(0))):
                words.append(token)
                spans.append(match.span())
        return cls(original=original, words=tuple(words), spans=tuple(spans))

    def quote(self, first: int, last: int) -> str:
        return " ".join(self.original[self.spans[first][0] : self.spans[last][1]].split())


def _same_stem(word: str, other: str, prefix: bool) -> bool:
    """Whether ``word`` of a text is ``other`` of a fingerprint in another form."""
    if word == other or (prefix and word.startswith(other)):
        return True
    # Unmarked stems only tolerate short inflections. Treating every longer
    # word as a prefix confused "build" with "building" and "person" with a
    # character in another language, even in a first-person description.
    if abs(len(word) - len(other)) > 2:
        return False
    common = 0
    for left, right in zip(word, other, strict=False):
        if left != right:
            break
        common += 1
    return common >= max(_MIN_PRINT, min(len(word), len(other)) - 1)


class _Index:
    """Where each word of a text stands, for fast lookups of exact words and prefixes."""

    def __init__(self, text: _Text) -> None:
        self.text = text
        self._at: dict[str, list[int]] = {}
        for position, word in enumerate(text.words):
            self._at.setdefault(word, []).append(position)
        self._by_head: dict[str, list[str]] = {}
        for word in self._at:
            self._by_head.setdefault(word[:2], []).append(word)
        self._cache: dict[tuple[str, bool], frozenset[int]] = {}
        self._by_stem: dict[str, list[str]] = {}
        for word in self._at:
            if _printable(word):
                self._by_stem.setdefault(word[:_MIN_PRINT], []).append(word)
        self._stems: dict[tuple[str, bool], list[int]] = {}

    def positions(self, word: str, prefix: bool) -> frozenset[int]:
        key = (word, prefix)
        hit = self._cache.get(key)
        if hit is None:
            if not prefix:
                hit = frozenset(self._at.get(word, ()))
            else:
                hit = frozenset(
                    position
                    for candidate in self._by_head.get(word[:2], ())
                    if candidate.startswith(word)
                    for position in self._at[candidate]
                )
            self._cache[key] = hit
        return hit

    def stems(self, word: str, prefix: bool) -> list[int]:
        """Where the text holds ``word`` in another form: the same start, any ending."""
        key = (word, prefix)
        hit = self._stems.get(key)
        if hit is None:
            hit = sorted(
                position
                for candidate in self._by_stem.get(word[:_MIN_PRINT], ())
                if _same_stem(candidate, word, prefix)
                for position in self._at[candidate]
            )
            self._stems[key] = hit
        return hit

    def loose(
        self, print_: Sequence[tuple[str, bool, float]]
    ) -> tuple[tuple[int, int], float] | None:
        """Where the text holds enough of a fingerprint close together, and its weight."""
        heads = self._by_stem
        # Most of a fingerprint is not in a given text: a word whose start the
        # text lacks is passed over before any closer look.
        present = [entry for entry in print_ if entry[0][:_MIN_PRINT] in heads]
        if len(present) < _LOOSE_WORDS:
            return None
        taken: set[int] = set()
        weight = 0.0
        for word, prefix, rarity in present:
            for position in self.stems(word, prefix):
                if position not in taken:  # one word of the text stands for one word
                    taken.add(position)
                    weight += rarity
                    break
        if len(taken) < _LOOSE_WORDS or weight < _LOOSE_WEIGHT:
            return None
        first, last = min(taken), max(taken)
        # A match spread over a long sentence needs independent evidence,
        # not multiple inflections of the same word from different locales.
        if last - first > 10:
            stems = {word[:_MIN_PRINT] for word, prefix, _ in present if self.stems(word, prefix)}
            if len(stems) < _LOOSE_WORDS:
                return None
        return ((first, last), weight) if last - first <= _LOOSE_SPAN else None

    def find(self, phrase: _Phrase) -> tuple[int, int] | None:
        """The first and last word of the earliest place the phrase occurs, else ``None``."""
        steps: list[list[int]] = []
        for options in phrase.words:
            found: frozenset[int] = frozenset()
            for word, prefix in options:
                found |= self.positions(word, prefix)
            if not found:
                return None
            steps.append(sorted(found))

        def end_from(step: int, last: int) -> int | None:
            # Every place the next word may stand is tried, not only the nearest:
            # in "sound out loud, out of sync" the first "out" leads nowhere.
            if step == len(steps):
                return last
            for position in steps[step]:
                if position <= last:
                    continue
                if position > last + 1 + _GAP:
                    break
                end = end_from(step + 1, position)
                if end is not None:
                    return end
            return None

        for start in steps[0]:
            end = end_from(1, start)
            if end is not None:
                return start, end
        return None


# --- the reading ---------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class FieldHit:
    """A field the request belongs to, with its score."""

    key: str
    title: str
    score: int


@dataclass(frozen=True, slots=True)
class TermHit:
    """One phrase of the person's and the term of their field for it."""

    field: str
    term: str
    means: str
    said: str
    code: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, str]:
        out = {"said": self.said, "term": self.term}
        if self.means:
            out["means"] = self.means
        return out


@dataclass(frozen=True, slots=True)
class Reading:
    """The fields a request belongs to and the terms for what the person described."""

    fields: tuple[FieldHit, ...] = ()
    terms: tuple[TermHit, ...] = ()

    @property
    def empty(self) -> bool:
        return not self.fields

    def titles(self) -> list[str]:
        return [hit.title for hit in self.fields]

    def as_dict(self) -> dict[str, Any]:
        """The reading as a brief writer gets it in its kit; ``{}`` when nothing was found."""
        if self.empty:
            return {}
        out: dict[str, Any] = {"field": self.titles()}
        if self.terms:
            out["their_words_in_the_field"] = [hit.as_dict() for hit in self.terms]
        return out

    def for_writer(self) -> str:
        """The reading as a brief writer that is a model reads it; ``""`` without a field."""
        if self.empty:
            return ""
        lines = ["FIELD OF WORK: " + " and ".join(self.titles())]
        if self.terms:
            lines.append(
                "THEIR WORDS IN THE FIELD (a reading of their words, not a fact about the "
                "code; check each against the files and use the code's own name where it "
                "differs):"
            )
            for hit in self.terms:
                in_code = f" [in code often: {', '.join(hit.code)}]" if hit.code else ""
                meaning = f": {hit.means}" if hit.means else ""
                lines.append(f'- "{hit.said}" -> {hit.term}{meaning}{in_code}')
        return "\n".join(lines)

    def search_words(self, *, limit: int = 8) -> list[str]:
        """Names the terms have in code, worth looking up in the repository, best first."""
        found: list[str] = []
        for hit in self.terms:
            for word in hit.code:
                if word.casefold() not in {f.casefold() for f in found}:
                    found.append(word)
        return found[:limit]

    def unused(self, text: str) -> tuple[TermHit, ...]:
        """The terms ``text`` does not name yet, by the term or an identifier of it.

        A term is named by its name or a part of it ("LUFS" for "loudness
        normalization (LUFS)"), with any ending; an identifier counts when it
        looks like one (``reserve_stock``, ``useMemo``). A plain word in code
        ("inventory", "offset") is an ordinary word of a brief and names nothing.
        """
        index = _Index(_Text.of(text, limit=_MAX_BRIEF_CHARS))
        left: list[TermHit] = []
        for hit in self.terms:
            named = any(_named_in(index, part) for part in _name_parts(hit.term)) or any(
                _telling(code) and _named_in(index, code) for code in hit.code
            )
            if not named:
                left.append(hit)
        return tuple(left)

    def block(self, brief: str = "") -> str:
        """The lines a coding agent reads after its brief; ``""`` when they add nothing.

        Only the terms the brief does not use already are listed: a writer that
        named the thing needs no help, and a repeated term is noise.
        """
        terms = self.unused(brief)
        if not terms:
            return ""
        fields = " and ".join(self.titles())
        lines = [
            f"Terms of the field ({fields}) for what the person described. This is Dodaios's "
            "reading of their words, not a finding in the code: where the code calls the "
            "thing by another name, the code's name wins."
        ]
        for hit in terms:
            meaning = f": {hit.means}" if hit.means else ""
            lines.append(f'- "{hit.said}" -> {hit.term}{meaning}')
        return "\n".join(lines)


def _named_in(index: _Index, name: str) -> bool:
    """Whether a text names ``name``: its words in order, with any ending."""
    phrase = _name_phrase(name)
    return phrase is not None and index.find(phrase) is not None


def _telling(code: str) -> bool:
    """A name in code that cannot be an ordinary word ("idempotency_key", "useMemo")."""
    return "_" in code or "." in code or code != code.lower() and code != code.capitalize()


def _name_parts(term: str) -> list[str]:
    """A term's name and the parts it is made of: "J-cut / L-cut (split edit)" is
    named by the whole, by "J-cut", by "L-cut" and by "split edit"."""
    parts = [term]
    for piece in re.split(r"[()/]", term):
        piece = piece.strip(" ,;")
        if piece and piece != term:
            parts.append(piece)
    return parts


def _cue_score(index: _Index, field: Field) -> int:
    """What the cues of a field score, each word of the text counted once.

    "audio" and "audio*" are two cues of one field and one word of a text:
    it shows the field once.
    """
    score = 0
    counted: set[int] = set()
    for phrases, weight in ((field.strong, _STRONG), (field.cues, _CUE)):
        for phrase in phrases:
            where = index.find(phrase)
            if where is None:
                continue
            span = set(range(where[0], where[1] + 1))
            if span & counted:
                continue
            counted |= span
            score += weight
    return score


_Described = list[tuple[Term, tuple[int, int]]]


def _score(index: _Index, field: Field) -> tuple[int, int, _Described]:
    """A field's score, the part of it that only fingerprints gave, and its described terms."""
    score, loose = _cue_score(index, field), 0
    described: _Described = []
    for term in field.terms:
        if term.named is not None and index.find(term.named) is not None:
            score += _STRONG
            continue
        where = next(
            (hit for hit in (index.find(phrase) for phrase in term.said) if hit is not None),
            None,
        )
        points = _DESCRIBED
        if where is None and term.print:
            found = index.loose(term.print)
            if found is not None:
                where, weight = found
                points = _STRONG if weight >= _LOOSE_SURE else _DESCRIBED
                loose += points
        if where is not None:
            described.append((term, where))
            score += points
    return score, loose, described


def _keep(scored: list[tuple[int, int, Field]]) -> list[tuple[int, Field]]:
    """The fields that count, best first: what the lexicon's own phrases show ranks a
    field before what only fingerprints show, which may still lift it over the bar."""
    eligible = sorted(
        (entry for entry in scored if entry[0] >= _THRESHOLD),
        key=lambda entry: (-(entry[0] - entry[1]), -entry[0]),
    )
    if not eligible:
        return []
    top = eligible[0][0]
    return [
        (score, field)
        for score, _loose, field in eligible[:_MAX_FIELDS]
        if score >= top * _SECOND_SHARE
    ]


def read(
    words: str,
    *,
    context: str = "",
    fields: Sequence[Field] | None = None,
    limit: int = _MAX_TERMS,
) -> Reading:
    """The fields ``words`` belong to and the terms for the phrases in them.

    ``words`` is what the person said; only phrases in it are mapped to terms.
    ``context`` (a draft brief, file names in play) may show the field too but
    is never quoted as what the person said. ``fields`` replaces the lexicon
    (tests).
    """
    said = _Text.of(words)
    if not said.words and not (context or "").strip():
        return Reading()
    index = _Index(said)
    context_index = _Index(_Text.of(context)) if (context or "").strip() else None
    scored: list[tuple[int, int, Field]] = []
    described_by: dict[str, _Described] = {}
    for field in lexicon() if fields is None else _weighted(fields):
        score, loose, described = _score(index, field)
        if context_index is not None:
            # The context may show the field by the lexicon's own words; what only
            # a fingerprint finds there is too little to go on.
            extra, extra_loose, _ = _score(context_index, field)
            score += (extra - extra_loose) // 2
        if score:
            scored.append((score, loose, field))
            described_by[field.key] = described
    kept = _keep(scored)
    hits: list[TermHit] = []
    for _score_value, field in kept:
        for term, (first, last) in sorted(described_by[field.key], key=lambda pair: pair[1]):
            hits.append(
                TermHit(
                    field=field.title,
                    term=term.term,
                    means=term.means,
                    said=said.quote(first, last),
                    code=term.code,
                )
            )
    return Reading(
        fields=tuple(FieldHit(field.key, field.title, score) for score, field in kept),
        terms=tuple(hits[:limit]),
    )


_EXCLUDED = re.compile(
    r"(?i)\b(?:do not|don.t|never) (?:add|include|use|support|introduce|recommend)\b"
    r"[^.!?;\n]*|(?:^|[,.!;?]\s*)no (?!longer|more|one|answer)[^.!?;\n]*"
)


def focus(text: str) -> str:
    """Explicit exclusions are constraints, never positive evidence for retrieval."""
    return _EXCLUDED.sub(" ", text)


def unsupported_topic(request: str, candidate: str) -> bool:
    """Reject an isolated specialist cue unrelated to a well-anchored request.

    Cross-disciplinary advice may introduce unfamiliar terms. Keep it when it
    connects back to any part of the task or the request is itself uncertain.
    """
    from dodaios.briefs import settings

    if not settings.current().field_terms:
        return False
    source = _Text.of(focus(request))
    addition = _Text.of(candidate)
    if any(_printable(word) and word in addition.words for word in source.words):
        return False
    original = _Index(source)
    proposal = _Index(addition)
    support = 0
    unrelated = False
    for field in lexicon():
        cues = _cue_score(original, field)
        if cues:
            support += cues
        elif any(proposal.find(phrase) is not None for phrase in field.strong):
            unrelated = True
    return support >= 2 and unrelated


def reading_for(words: str, *, context: str = "") -> Reading:
    """:func:`read` as the brief pipeline uses it: empty when ``[briefs] field_terms``
    is off, and empty on any fault, which never holds a brief back."""
    from dodaios.briefs import settings as settings_module

    if not settings_module.current().field_terms:
        return Reading()
    try:
        return read(focus(words), context=focus(context))
    except Exception:  # noqa: BLE001  # broad-except: a lexicon fault never holds a brief back
        log.warning("field terms: the request could not be read", exc_info=True)
        return Reading()


# --- checking the lexicon --------------------------------------------------------


def _languages(where: str, raw: Any) -> tuple[list[str], list[Any]]:
    """Problems of a mapping of language to phrases, and its phrases."""
    if not isinstance(raw, dict):
        return [f"{where}: expected one list per language {list(LANGUAGES)}"], []
    problems = [
        f"{where}: no phrases for language {language!r}"
        for language in LANGUAGES
        if not isinstance(raw.get(language), list) or not raw.get(language)
    ]
    extra = sorted(set(raw) - set(LANGUAGES))
    if extra:
        problems.append(f"{where}: unknown languages {extra}")
    return problems, [item for values in raw.values() if isinstance(values, list)
                      for item in values]


def _lint_phrase(where: str, item: Any) -> list[str]:
    phrase = _compile(str(item or ""))
    if phrase is None:
        return [f"{where}: empty phrase {item!r}"]
    problems: list[str] = []
    for written in str(item).split():
        alternatives = [option for option in written.split("|") if option.strip("*")]
        if len(alternatives) > 1 and any(len(_split(o)[0]) != 1 for o in alternatives):
            problems.append(f"{where}: each alternative in {written!r} must be one word")
    for step in phrase.words:
        for word, prefix in step:
            if prefix and len(word) < 3:
                problems.append(f"{where}: prefix {word + '*'!r} is too short (3 letters min)")
    return problems


def _lint_phrases(where: str, raw: Any, *, per_language: bool) -> list[str]:
    if per_language:
        problems, items = _languages(where, raw)
    elif isinstance(raw, list):
        problems, items = [], raw
    else:
        return [f"{where}: expected a list"]
    for item in items:
        problems += _lint_phrase(where, item)
    return problems


def _lint_terms(where: str, terms: Any) -> list[str]:
    if not isinstance(terms, list) or not terms:
        return [f"{where}: no terms"]
    problems: list[str] = []
    for term in terms:
        name = str(term.get("term") or "") if isinstance(term, dict) else ""
        if not name or not str(term.get("means") or "").strip():
            problems.append(f"{where}: every term needs a term and a meaning")
            continue
        problems += _lint_phrases(f"{where} term {name!r}", term.get("said"), per_language=True)
    return problems


def _lint_field(name: str, row: Any, keys: dict[str, str]) -> list[str]:
    key = str(row.get("key") or "") if isinstance(row, dict) else ""
    where = f"{name}:{key or '?'}"
    if not key or not str(row.get("title") or "").strip():
        return [f"{where}: every field needs a key and a title"]
    problems: list[str] = []
    if key in keys:
        problems.append(f"{where}: key also defined in {keys[key]}")
    keys[key] = name
    problems += _lint_phrases(f"{where} cues", row.get("cues"), per_language=True)
    problems += _lint_phrases(f"{where} strong", row.get("strong", []), per_language=False)
    return problems + _lint_terms(where, row.get("terms"))


def lint(paths: Iterable[Path] | None = None) -> list[str]:
    """Problems in the lexicon files, as sentences; ``[]`` when they are sound."""
    problems: list[str] = []
    keys: dict[str, str] = {}
    for path in sorted(paths if paths is not None else _DATA_DIR.glob("*.json")):
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:  # reported below as a problem of the lexicon
            problems.append(f"{path.name}: not readable JSON ({exc})")
            continue
        rows = raw.get("fields") if isinstance(raw, dict) else None
        if not isinstance(rows, list) or not rows:
            problems.append(f"{path.name}: expected {{\"fields\": [...]}}")
            continue
        for row in rows:
            problems += _lint_field(path.name, row, keys)
    return problems


def _main(argv: Sequence[str] | None = None) -> int:
    """``python -m dodaios.briefs.field_terms "words"`` prints a reading; ``--lint`` checks."""
    import argparse

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("words", nargs="*", help="what the person said")
    parser.add_argument("--lint", action="store_true", help="check the lexicon files")
    args = parser.parse_args(argv)
    if args.lint:
        problems = lint()
        for problem in problems:
            print(problem)
        fields = lexicon()
        print(f"{len(fields)} fields, {sum(len(f.terms) for f in fields)} terms, "
              f"{len(problems)} problems")
        return 1 if problems else 0
    reading = read(" ".join(args.words))
    scores = [{"key": f.key, "title": f.title, "score": f.score} for f in reading.fields]
    print(json.dumps({"scores": scores, **reading.as_dict()}, indent=2, ensure_ascii=False))
    block = reading.block()
    if block:
        print("\n" + block)
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())

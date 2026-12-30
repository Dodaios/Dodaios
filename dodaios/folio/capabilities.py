"""The capability map: what a project can do today, as jobs a user can get done.

Not :mod:`dodaios.folio.capability` (the level a project's record carries). An
entry here is one job in one sentence ("schedule a task to run every morning"),
the area of the product it belongs to, and the evidence that it exists: files,
routes, commands, settings or doc headings of the committed tree at a
revision. A later step measures novelty against this list: a proposal is new
only if it opens a job that is not on it (:func:`nearest`).

Built in steps, so that no call reads a whole repository:

1. Plain Python collects the surfaces a user can reach (:mod:`.reachable`).
2. One model call per round groups at most :data:`ROUND_SURFACES` of them into
   at most :data:`ROUND_JOBS` jobs. The call goes the way Folio's research
   asks (``investigate.answer``): a subscription or a local model, never a
   per-token key, and it yields to the person's own sessions.
3. Python keeps only what cites surfaces of that round, and refuses an entry
   whose evidence is not in the revision: a path that is not a file of it, or a
   route, command, setting or heading its file does not declare.

Each surface is put to a model once. At a new revision the evidence of every
entry is checked again in Python: an entry none of whose evidence is left is
marked ``stale`` (and becomes ``current`` again when its evidence returns or a
later round attaches new evidence to it); only surfaces that are new cost a
model call. When git cannot read the tree, nothing is concluded from it.

What the person changes wins over a rebuild: a corrected wording is never
rewritten, and the wording it replaced still points at the entry; a removed or
merged entry stays as a tombstone, so that the surfaces behind it are not
grouped into the same job again. A round reads the map again after the model
answered, so an edit made while it waited is not undone.

The tables live in ``folio.db`` and belong to this module (the store only
lends its connection): ``capabilities`` with one row per entry, and
``capability_surfaces`` with the surfaces already put to a model. Both are
created here when missing; no schema step of the store is involved.
"""

from __future__ import annotations

import asyncio
import json
import math
import re
from collections.abc import Awaitable, Callable, Iterable, Iterator
from dataclasses import dataclass, field
from typing import Any, Final

from loguru import logger

from dodaios.core.trigger_context import CapacityDeferred

from . import investigate as inv
from . import reachable
from .reachable import Surface, Tree
from .store import FolioStore, Project, _loads, _terms, new_id, now_ms

#: Surfaces one model call is given: enough to see what belongs together, and a
#: prompt of a few kilobytes whatever the size of the repository.
ROUND_SURFACES: Final[int] = 40
#: Jobs one model call may return. Forty surfaces rarely show more than a dozen
#: distinct jobs; more is a sign of one job per surface, which is not a map.
ROUND_JOBS: Final[int] = 12
#: Entries already on the map that a round is shown, so it can add evidence to
#: one of them instead of wording the same job again.
KNOWN_SHOWN: Final[int] = 60
#: Unreadable answers after which a batch of surfaces is left out, so that one
#: batch a model cannot answer does not hold up the rest of the map for ever.
ROUND_TRIES: Final[int] = 3
#: Evidence items one entry keeps while some of them are gone. Everything that is
#: there is kept, first: it is what proves the entry current, and each surface is put
#: to a model only once. What is gone fills the rest, up to this many items in all.
EVIDENCE_LIMIT: Final[int] = 24
#: Earlier wordings of an entry the person corrected that still point at it.
WORDINGS_KEPT: Final[int] = 8
#: Entries :func:`nearest` returns unless asked otherwise.
NEAREST: Final[int] = 5
#: The least score :func:`nearest` reports. In a map of ten entries or more, a job
#: sentence and an entry (job and area) of five words each that share one word only
#: that entry holds are above it; sharing a word half of the entries hold instead, they
#: are far below it.
NEAREST_FLOOR: Final[float] = 0.15
#: How long the map of a project rests after its step failed (git could not read
#: the tree, a hostile file, a model call that broke): research keeps every pass
#: meanwhile, and a git call that times out costs at most one try an hour.
FAILED_WAIT_MS: Final[int] = 3_600_000
JOB_LIMIT: Final[int] = 160
AREA_LIMIT: Final[int] = 40
#: What the object id a stored route, command, setting or heading keeps means: the id
#: of a file seen to declare it. Before this version (the map as #2367 shipped it) an
#: item found gone took the id of the file that dropped it and was read back as there
#: at the next revision that left that file alone, so such a row can be current with
#: evidence that does not exist. A map opened on older rows repairs them once
#: (:meth:`CapabilityMap._repair`).
EVIDENCE_VERSION: Final[int] = 2
_VERSION_KEY: Final[str] = "capabilities.evidence_version"

#: The states the map shows. ``removed`` and ``merged`` are the person's tombstones.
LISTED: Final[tuple[str, ...]] = ("current", "stale")
TOMBSTONES: Final[tuple[str, ...]] = ("removed", "merged")
_EVIDENCE_KINDS: Final[frozenset[str]] = frozenset({*reachable.KINDS, "file"})

_SCHEMA: Final[str] = """
CREATE TABLE IF NOT EXISTS capabilities (
    n           INTEGER PRIMARY KEY AUTOINCREMENT,
    id          TEXT NOT NULL UNIQUE,
    project     TEXT NOT NULL,
    job         TEXT NOT NULL,
    area        TEXT NOT NULL DEFAULT '',
    evidence    TEXT NOT NULL DEFAULT '[]',
    revision    TEXT NOT NULL DEFAULT '',
    state       TEXT NOT NULL DEFAULT 'current',
    edited      INTEGER NOT NULL DEFAULT 0,
    merged_into TEXT NOT NULL DEFAULT '',
    created_ms  INTEGER NOT NULL,
    updated_ms  INTEGER NOT NULL,
    aliases     TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX IF NOT EXISTS capabilities_project ON capabilities(project, state);
CREATE TABLE IF NOT EXISTS capability_surfaces (
    project TEXT NOT NULL,
    surface TEXT NOT NULL,
    PRIMARY KEY (project, surface)
);
"""
_COLS: Final[str] = (
    "id, project, job, area, evidence, revision, state, edited, merged_into, created_ms,"
    " updated_ms, aliases"
)

GROUP: Final[str] = """Group the reachable surfaces of a product into jobs a user can get done
with it today. surfaces are commands, routes, settings, pages and documentation headings found
in its repository. A job is one sentence in the user's words that starts with a verb, such as
"schedule a task to run every morning"; never name a file, a function or a technology in it.
area is the part of the product the job belongs to, in one to three words. Every job lists in
surfaces the numbers (n) of the given surfaces that show it exists; use only numbers that were
given. When a surface shows a job that is already in known, return that job with into set to
its id instead of wording it again. Never return a job that is listed in removed. Leave out
surfaces that show nothing a user can do, such as internals, licences or rules for contributors.
Return {"jobs": [{"job", "area", "surfaces": [n], "into"}]} with at most the given limit of
jobs, the widest first."""

Ask = Callable[[str, Any], Awaitable[dict[str, Any]]]


class Refused(ValueError):
    """The entry was not stored; the message says why."""


@dataclass
class Entry:
    id: str
    project: str
    job: str
    area: str = ""
    #: ``{"kind", "path", "text", "oid"}`` each, with ``"gone": True`` once it left the
    #: tree; ``oid`` is the file's object id when it was last seen to hold the item, and
    #: is left as it was when the item is found gone.
    evidence: list[dict[str, Any]] = field(default_factory=list)
    #: The last revision at which evidence of this entry was seen to exist.
    revision: str = ""
    state: str = "current"
    #: The person worded or confirmed it: a rebuild never rewrites it.
    edited: bool = False
    merged_into: str = ""
    created_ms: int = 0
    updated_ms: int = 0
    #: Wordings the person replaced: a round that words the job so again means this entry.
    aliases: list[str] = field(default_factory=list)

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "project": self.project,
            "job": self.job,
            "area": self.area,
            "state": self.state,
            "edited": self.edited,
            "revision": self.revision,
            "evidence": [
                {
                    "kind": str(item.get("kind", "file")),
                    "path": str(item.get("path", "")),
                    "text": str(item.get("text", "")),
                    "gone": bool(item.get("gone")),
                }
                for item in self.evidence
            ],
        }


@dataclass(frozen=True)
class Near:
    """An entry :func:`nearest` found, with how close it is."""

    entry: Entry
    #: 0 to 1: twice the weight of the words the text's job sentence and the entry both
    #: hold, over the weight of the words of each (a word weighing more the fewer entries
    #: of the map hold it). 1 only when they hold the same words.
    score: float


def _item_key(item: dict[str, Any]) -> str:
    return f"{item.get('kind', 'file')}|{item.get('path', '')}|{item.get('text', '')}"


def _claims(item: dict[str, Any]) -> bool:
    """Whether an evidence item says more than "this file exists": a route, a command,
    a setting or a heading that its file must declare."""
    return item.get("kind", "file") != "file" and bool(item.get("text"))


def _items(evidence: Iterable[Any]) -> list[dict[str, Any]]:
    """Evidence as given (paths, or ``{"kind", "path", "text"}``) in the stored shape."""
    kept: dict[str, dict[str, Any]] = {}
    for raw in evidence:
        if isinstance(raw, str):
            raw = {"path": raw}
        if not isinstance(raw, dict) or not isinstance(raw.get("path"), str):
            continue
        kind = raw.get("kind")
        item = {
            "kind": kind if kind in _EVIDENCE_KINDS else "file",
            "path": raw["path"].strip(),
            "text": " ".join(str(raw.get("text") or "").split()),
        }
        if item["path"]:
            kept.setdefault(_item_key(item), item)
    return list(kept.values())


def _ordered(items: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Evidence as an entry keeps it: each item once (the first of equal ones), all that
    is there, then what is gone while the entry holds fewer than :data:`EVIDENCE_LIMIT`
    items. The cap only ever drops what is gone."""
    kept: dict[str, dict[str, Any]] = {}
    for item in items:
        kept.setdefault(_item_key(item), item)
    there = [item for item in kept.values() if not item.get("gone")]
    gone = [item for item in kept.values() if item.get("gone")]
    return [*there, *gone[: max(0, EVIDENCE_LIMIT - len(there))]]


def _state(evidence: list[dict[str, Any]]) -> str:
    """``current`` while any evidence is there, else ``stale``."""
    return "current" if any(not item.get("gone") for item in evidence) else "stale"


def _same_words(text: str) -> str:
    return " ".join(_terms(text))


def _reworded(earlier: list[str], old: str, new: str) -> list[str]:
    """The wordings that still point at an entry after the person replaced ``old`` by
    ``new``: ``old`` joins them, ``new`` leaves them, the newest :data:`WORDINGS_KEPT`."""
    gone = {_same_words(new), ""}
    kept = [w for w in [*earlier, old] if _same_words(w) not in gone]
    unique = list({_same_words(w): w for w in kept}.values())
    return unique[-WORDINGS_KEPT:]


def _clean(text: str, limit: int) -> str:
    return " ".join(text.split())[:limit]


# ------------------------------------------------------------------ words for nearest

#: Words that carry no job: articles, pronouns, prepositions, auxiliaries,
#: quantifiers, in the languages the app speaks with spaces between words
#: (input vocabulary). Only words of three letters or more matter: shorter ones
#: are never counted.
_FUNCTION_WORDS: Final[frozenset[str]] = frozenset(
    (
        "about above after again all also and any are because been before being below"
        " between both but can could did does doing down during each every few for from"
        " further get gets got had has have having her here hers him his how into its"
        " itself just let lets more most not now off once one ones only other our ours out"
        " over own same she should some such than that the their theirs them then there"
        " these they this those through too under until upon very via was were what when"
        " where which while who whom why will with would you your yours"
    ).split()
    + (  # i18n-allow: input vocabulary
        "alle allem allen aller alles als auch auf aus bei bin bis"  # i18n-allow
        " bist dann das dass dem den der des die dir doch durch ein eine"  # i18n-allow
        " einem einen einer eines für hat hatte habe haben ihm ihn"  # i18n-allow
        " ihr ihre im ist jede jedem jeden jeder jedes kann können"  # i18n-allow
        " man mit nach nicht noch nur oder sein seine sich sie sind"  # i18n-allow
        " über um und uns unter vom von vor war was wenn wer wie wir"  # i18n-allow
        " wird werden zum zur"  # i18n-allow
    ).split()
    + (  # i18n-allow: input vocabulary
        "algo con cada como cual cuando del donde el ella ellos esa ese eso esta este esto"
        " está están las les los más mis muy nos para pero por que qué sin sobre son sus"
        " toda todas todo todos una unas uno unos"
    ).split()
    + (  # i18n-allow: input vocabulary
        "aos com como das dos ela ele eles essa esse isso esta este está estão lhe mais"
        " mas meu minha nas não onde para pela pelo por que quando seu seus sua suas são"
        " sem sobre toda todas todo todos uma umas uns"
    ).split()
)
#: Scripts written without spaces between words: read as pairs of characters.
_UNSPACED = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uac00-\ud7af]+")
_RUN = re.compile(r"[^\W_]+")


def _stem(word: str) -> str:
    """A word without the endings English adds most, the plural first: ``shares``,
    ``sharing`` and ``shared`` all read ``shar``, ``mornings`` and ``morning`` read
    ``morn``. Light on purpose: no dictionary, and a stem is always the start of the
    word. ``status``, ``class`` and ``analysis`` keep their ``s``."""
    if not word.endswith(("ss", "us", "is")):
        for suffix in ("es", "s"):
            if word.endswith(suffix) and len(word) - len(suffix) >= 3:
                word = word[: -len(suffix)]
                break
    for suffix in ("ing", "ed"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            word = word[: -len(suffix)]
            break
    return word[:-1] if len(word) > 3 and word.endswith("e") else word


def _words(text: str) -> frozenset[str]:
    """The words of ``text`` that can name a job, stemmed: no function word, nothing
    shorter than three letters, no bare number; unspaced scripts as character pairs."""
    found: set[str] = set()
    for run in _RUN.findall(text.lower()):
        for piece in _UNSPACED.split(run):
            if len(piece) >= 3 and piece not in _FUNCTION_WORDS and not piece.isdigit():
                found.add(_stem(piece))
        for chars in _UNSPACED.findall(run):
            found.update(chars[i : i + 2] for i in range(max(1, len(chars) - 1)))
    return frozenset(found)


def weight(held: int, total: int) -> float:
    """How much a word tells jobs apart when ``held`` of ``total`` jobs hold it:
    ``log(1 + (N - n + 0.5) / (n + 0.5))``, with ``N`` counted as at least 2. One job
    alone holds every word it has, so it cannot tell a word that names its job from
    one every job would have; weighed as one job of two, its words still say what it
    is, and a word it lacks does not outweigh them all."""
    total = max(total, 2)
    return math.log(1 + (total - held + 0.5) / (held + 0.5))


#: Where a sentence or a line may end: a full stop, question or exclamation mark before
#: a space, with the quotes and brackets it closes between them ('"Archive." Then'):
#: :func:`_ends` tells whether it does; the same marks as Chinese and Japanese write them,
#: or a line break.
_SENTENCE_END = re.compile(r"[.!?][)\]\"'’”“»«]*\s+|[\u3002\uff01\uff1f]|\n")
#: The word just before a stop, letters only, with stops between single letters ("e.g",
#: "z.B", "a.m", "U.S"), and no stop just before it ("main.c" and "notes.md" end in no
#: such word): read in the last :data:`_WORD_WINDOW` characters, so a stop costs the
#: same however long the text before it.
_LAST_WORD = re.compile(r"(?:^|[^\w.])((?:[^\W\d_]\.)*[^\W\d_]+)$")
#: A number and a space or more just before a word, read in the same window: the word is
#: its unit ("3 a.m"). The word before a stop starts after a character that is no letter,
#: digit or stop (:data:`_LAST_WORD`), so a number is never joined to it.
_AFTER_A_NUMBER = re.compile(r"\d\s+$")
#: A number just before a stop and the word before it, a space between them, read in the
#: same window: not the end of "1,000", "1.000" or "A4".
_RANK = re.compile(r"(?<!\w)([^\W\d_]+)\s+\d+$")
#: A day of a month (1 to 31) just before a stop, and the same with its stop just before
#: a word: not the end of "1,15", "1.000", "2027", "45" or "v2".
_DAY = r"(?<![\w.,])(?:0?[1-9]|[12]\d|3[01])"
_DAY_END = re.compile(_DAY + r"$")
_DAY_AND_STOP = re.compile(_DAY + r"\.\s+$")
#: The word just after a stop, read in the same window, and what joins a word to more
#: ("A4", "In-App"): then it is not that word alone.
_NEXT_WORD = re.compile(r"[^\W\d_]+")
_JOINED = re.compile(r"[\d_-]")
#: Holds the longest word of :data:`_NEEDS_A_WORD` with the character before it (seven),
#: a unit with the number and the space before it ("3 a.m", five), and a word of
#: :data:`_RANK_WORDS` with a space and a number of up to six digits ("jeden 100000",
#: twelve).
_WORD_WINDOW: Final[int] = 12
#: Titles before a name, as the languages of :data:`_FUNCTION_WORDS` write them: a stop
#: after one never ends a sentence ("Let Prof. Smith export", "Recordar al Sr. García").
#: Only as a title is written, a capital and then small letters: "500 ms." and "1 hr."
#: end one, as "MS." does.
_TITLES: Final[frozenset[str]] = frozenset(
    "dr dra fr hr hrn mr mrs ms mx prof profa sr sra srta st".split()
)
#: Abbreviations that always have a word after them, in those languages: a stop after
#: one never ends a sentence ("Aufgaben bzw. Termine", "ca. 5 Minuten", "p. ej. a PDF"),
#: in any form but capitals ("CA." ends one). Words that often end one ("etc.", "usw.")
#: are not among them.
_NEEDS_A_WORD: Final[frozenset[str]] = frozenset(
    "approx cf e.g esp i.e incl vs".split()
    + "bspw bzw ca d.h evtl ggf inkl nr sog vgl z.b zzgl".split()  # i18n-allow: input vocabulary
    + "aprox ej p.ej ex p.ex".split()  # i18n-allow: input vocabulary
)
#: Function words as a sentence starts with one, written with a capital: those of
#: :data:`_FUNCTION_WORDS` but the forms written so anywhere, the German forms of address
#: ("Sie", "Ihr", "Ihre") and English "I" (never listed), and those of one and two
#: letters, too short for :func:`_words`, per language.
_STARTERS: Final[frozenset[str]] = (_FUNCTION_WORDS - {"sie", "ihr", "ihre"}) | frozenset(
    "a an as at be by do he if in is it my no of on or so to up we".split()
    + "am da du er es im ob um wo zu".split()  # i18n-allow: input vocabulary
    + "a al de e el en la lo me mi o se si su tu u un y ya".split()  # i18n-allow: input vocabulary
    + "a ao à da do e é em eu na o os um".split()  # i18n-allow: input vocabulary
)
#: The short forms of months in those languages, but those that are words a sentence
#: ends with ("may", "set", "out", "ago", "mai"). A stop after one ends no sentence
#: beside a number ("Jan. 1", "Okt. 2027", "15. Dez. Geschenke") and ends it elsewhere,
#: as after a name ("with Jan. Export").
_MONTH_SHORT: Final[frozenset[str]] = frozenset(
    "jan feb mar apr jun jul aug sep sept oct nov dec".split()
    + "mär mrz okt dez ene abr dic fev".split()  # i18n-allow: input vocabulary
)
#: The months as German writes them after a day and its stop ("1. Mai", "15. Dez."),
#: in full and short.
_MONTHS: Final[frozenset[str]] = frozenset(
    (  # i18n-allow: input vocabulary
        "januar jänner februar märz april mai juni juli august september"  # i18n-allow
        " oktober november dezember jan feb mär mrz apr jun jul aug sep sept okt"  # i18n-allow
        " nov dez"
    ).split()
)
#: The German words before a number that ranks the word after it ("jeden 1. Montag",
#: "am 3. Tag", "zum 2. Mal", "jeden 100. Kunden"): the articles, the prepositions joined
#: with one, and "jede". English never writes a rank so, and a number after any other
#: word ends its sentence ("to 50.", "um 8.", "bis 10.").
_RANK_WORDS: Final[frozenset[str]] = frozenset(
    "der die das den dem des am im vom zum zur beim ins"  # i18n-allow: input vocabulary
    " jede jeden jedem jeder jedes".split()  # i18n-allow: input vocabulary
)


def _ends(text: str, mark: re.Match[str], start: int) -> bool:
    """Whether ``mark`` ends the sentence that begins at ``start``.

    A line break and the marks of Chinese and Japanese always do. A stop, question or
    exclamation mark before a space, after the quotes and brackets it closes too, does
    unless the next word starts with a small letter ("e.g. the team lead", "etc. from the
    trash", "a Yahoo! account"). For a full stop the word before it
    decides, read in :data:`_WORD_WINDOW` characters, and for some the word after it:

    - a word that never ends a sentence (:func:`_needs_a_word`): a title before a name
      ("Mr.", "Prof.", "Fr."), or an abbreviation that always has a word after it
      ("e.g.", "bzw.", "ca."): the sentence goes on;
    - a word that may end one, and what follows tells: the short form of a month
      (:func:`_dates`), one letter or letters with stops between them (:func:`_initial`),
      a number (:func:`_counts`);
    - any other word, a unit ("500 ms."), an acronym ("CA.") or "etc." among them, ends
      it."""
    found = mark.group()
    if found[0] not in ".!?" or "\n" in found:
        return True
    if text[mark.end() : mark.end() + 1].islower():
        return False
    if found[0] != ".":
        return True
    stop = mark.start()
    window = text[max(0, stop - _WORD_WINDOW) : stop]
    word = _LAST_WORD.search(window)
    if word is None:  # a number, a bracket or a quote before the stop
        return not _counts(text, mark, start)
    letters = word.group(1)
    if _needs_a_word(letters):
        return False
    if letters.lower() in _MONTH_SHORT:
        return not _dates(text, mark, start, stop - len(letters))
    if "." in letters or len(letters) == 1:
        return not _initial(text, mark, window[: word.start(1)])
    return True


def _needs_a_word(letters: str) -> bool:
    """Whether a stop after ``letters`` never ends a sentence: a title as titles are
    written, a capital and then small letters (:data:`_TITLES`), or an abbreviation of
    :data:`_NEEDS_A_WORD` not written in capitals."""
    lower = letters.lower()
    if lower in _TITLES:
        return letters[0].isupper() and not letters.isupper()
    return lower in _NEEDS_A_WORD and not letters.isupper()


def _initial(text: str, mark: re.Match[str], before: str) -> bool:
    """Whether a stop after one letter or letters with stops between them, the stop of
    ``mark``, closes an initial or the short form of the words after it ("J. Smith",
    "U.S. Office", "z. B. Notizen"): the sentence goes on. It ends after a number, where
    the letters are its unit ("at 3 a.m. Export"; ``before`` is what the window holds
    before them), and before a word that starts a sentence (:func:`_starts`: "Plan B.
    Then")."""
    return not _AFTER_A_NUMBER.search(before) and not _starts(text, mark.end())


def _starts(text: str, at: int) -> bool:
    """Whether the word at ``at`` starts a sentence: one of :data:`_STARTERS` written with
    a capital, as those languages write a function word only at the start of a sentence
    ("Then", "The", "Dann", "Die", "A teammate"). Not when a digit, a hyphen or ``_``
    joins it to more ("In-App", "A4"), nor one letter with a stop after it: an initial
    ("J. A. Smith")."""
    word = _NEXT_WORD.match(text, at, at + _WORD_WINDOW)
    if word is None or not word.group().istitle():
        return False
    if word.group().lower() not in _STARTERS or _JOINED.match(text, word.end(), word.end() + 1):
        return False
    return len(word.group()) > 1 or not text.startswith(".", word.end())


def _dates(text: str, mark: re.Match[str], start: int, month: int) -> bool:
    """Whether the short form of a month that starts at ``month`` and ends at the stop of
    ``mark`` is one beside a number: a day or a year after it ("Jan. 1", "Okt. 2027"), or a
    day and its stop before it in its sentence ("15. Dez. Geschenke kaufen")."""
    if text[mark.end() : mark.end() + 1].isdigit():
        return True
    since = max(start, month - _WORD_WINDOW)
    return _DAY_AND_STOP.search(text, since, month) is not None


def _counts(text: str, mark: re.Match[str], start: int) -> bool:
    """Whether the stop of ``mark`` closes a number that dates or ranks the word after
    it, as German writes them: a day before a month, whatever comes before the day ("Am
    Freitag, 1. Mai", "seit 1. Januar"), or a number after one of :data:`_RANK_WORDS`
    of its sentence before a word that can name a job ("jeden 1. Montag", "am 3. Tag").
    A list's "1. Export" has no word before its number, and "to 50. Users", "um 8.
    Teams", "in version 2. Share", "am 1. Und" and "of 10. (Users" end there."""
    stop = mark.start()
    following = _NEXT_WORD.match(text, mark.end(), mark.end() + _WORD_WINDOW)
    if following is None:
        return False
    after = following.group()
    since = max(start, stop - _WORD_WINDOW)
    if after.lower() in _MONTHS and _DAY_END.search(text, since, stop):
        return True
    rank = _RANK.search(text, since, stop)
    if rank is None or rank.group(1).lower() not in _RANK_WORDS:
        return False
    return bool(_words(after))


def _sentences(text: str) -> Iterator[str]:
    """The sentences and lines of ``text`` in order, each with its closing mark, read
    once from the start: a sentence costs only the text up to its end."""
    start = 0
    for mark in _SENTENCE_END.finditer(text):
        if _ends(text, mark, start):
            yield text[start : mark.start() + len(mark.group().rstrip())]
            start = mark.end()
    yield text[start:]


def _job_sentence(text: str) -> str:
    """Where ``text`` names its job: its first sentence or line that holds a word that
    can name one, cut to :data:`JOB_LIMIT` characters, as long as an entry's job may be.

    A title, a candidate's opening sentence, one line: what is proposed comes first.
    What a page goes on to mention in passing ("share it with the team, export it to
    a file") is not what it proposes, and a page holds such words for many entries."""
    for sentence in _sentences(text):
        sentence = " ".join(sentence.split())
        if len(sentence) > JOB_LIMIT:  # cut at a space where there is one
            head = sentence[: JOB_LIMIT + 1]
            sentence = head.rsplit(" ", 1)[0] if " " in head else head[:JOB_LIMIT]
        if _words(sentence):
            return sentence
    return ""


# ------------------------------------------------------------------ the map


class CapabilityMap:
    """The ``capabilities`` table of one ``folio.db`` and everything that writes it."""

    def __init__(self, store: FolioStore) -> None:
        self.store = store
        self._conn, self._lock = store.database()
        #: project key -> (revision, tree, the surfaces put to a model)
        self._surveyed: dict[str, tuple[str, Tree, list[Surface]]] = {}
        with self._lock:
            self._conn.executescript(_SCHEMA)
            columns = {row[1] for row in self._conn.execute("PRAGMA table_info(capabilities)")}
            if "aliases" not in columns:  # a map written before replaced wordings were kept
                self._conn.execute(
                    "ALTER TABLE capabilities ADD COLUMN aliases TEXT NOT NULL DEFAULT '[]'"
                )
            self._conn.commit()
            self._repair()

    def _repair(self) -> None:
        """Rows written before :data:`EVIDENCE_VERSION`: forget the object ids of their
        routes, commands, settings and headings, once, and survey their projects again
        at the revision they were at. Each such item is then read in its file before it
        counts as there, and keeps the id of a file seen to declare it. The caller holds
        the lock."""
        if self.store.meta(_VERSION_KEY) == str(EVIDENCE_VERSION):
            return
        projects: set[str] = set()
        rows = self._conn.execute("SELECT id, project, evidence FROM capabilities").fetchall()
        for entry_id, project, evidence in rows:
            items = [item for item in _loads(evidence, []) if isinstance(item, dict)]
            unproven = [item for item in items if _claims(item) and "oid" in item]
            if not unproven:
                continue
            for item in unproven:
                del item["oid"]
            self._conn.execute(
                "UPDATE capabilities SET evidence = ? WHERE id = ?",
                (json.dumps(items, ensure_ascii=False), entry_id),
            )
            projects.add(str(project))
        for project in sorted(projects):  # its revision is no longer noted as surveyed
            key = f"capabilities.status.{project}"
            status = _loads(self.store.meta(key), {})
            if status.get("revision"):
                self.store.set_meta(key, json.dumps({**status, "revision": ""}))
        self.store.set_meta(_VERSION_KEY, str(EVIDENCE_VERSION))  # commits the rows too
        if projects:
            logger.info(
                "folio: the capability map of {} project(s) reads its evidence again",
                len(projects),
            )

    # ------------------------------------------------------------ reading

    @staticmethod
    def _entry(row: Any) -> Entry:
        return Entry(
            id=str(row[0]),
            project=str(row[1]),
            job=str(row[2]),
            area=str(row[3]),
            evidence=[x for x in _loads(row[4], []) if isinstance(x, dict)],
            revision=str(row[5]),
            state=str(row[6]),
            edited=bool(row[7]),
            merged_into=str(row[8]),
            created_ms=int(row[9]),
            updated_ms=int(row[10]),
            aliases=[str(x) for x in _loads(row[11], []) if isinstance(x, str)],
        )

    def entries(
        self, project: str, *, states: tuple[str, ...] = LISTED, by_area: bool = True
    ) -> list[Entry]:
        """A project's entries in ``states`` in the order they were added, by area first
        unless ``by_area`` is false."""
        marks = ", ".join("?" for _ in states)
        order = "area, n" if by_area else "n"
        with self._lock:
            rows = self._conn.execute(
                f"SELECT {_COLS} FROM capabilities WHERE project = ? AND state IN ({marks})"  # noqa: S608 - fixed columns, bound values
                f" ORDER BY {order}",
                (project, *states),
            ).fetchall()
        return [self._entry(row) for row in rows]

    def get(self, entry_id: str) -> Entry | None:
        with self._lock:
            row = self._conn.execute(
                f"SELECT {_COLS} FROM capabilities WHERE id = ?",  # noqa: S608 - fixed columns
                (entry_id,),
            ).fetchone()
        return self._entry(row) if row else None

    def nearest(self, project: str, text: str, limit: int = NEAREST) -> list[Near]:
        """The entries of ``project`` closest to the job ``text`` names, the closest
        first, at most ``limit``, each with its score; none below :data:`NEAREST_FLOOR`,
        so an empty list means that no entry is that close.

        Only the sentence that names the job is read (:func:`_job_sentence`): a page is
        read up to the end of its first sentence or line, so callers pass a proposal's
        title, or a candidate's job sentence, first. The score is the Dice measure of
        that sentence and the entry (its job and its area, :func:`_words`): twice the
        weight of the words both hold over the weight of the words of each, a word
        weighing :func:`weight` when ``n`` of the project's ``N`` entries hold it. A
        word every entry holds says little, one only this entry holds a lot, and one
        no entry holds (what a new job brings) the most: so a sentence about a new job
        that mentions an existing one in passing is far from it, and a short entry the
        sentence holds in full is not a match for that alone.
        Equal scores keep the entry added first in front, whatever its area or its time
        says (two added in one millisecond have equal times, and a clock can step back),
        so a check of a later revision never reorders them. Scored in Python, so
        every SQLite build answers the same. Current and stale entries are both
        returned (``state`` tells them apart): whether a vanished capability still
        counts is the caller's decision."""
        query = _words(_job_sentence(text))
        if not query or limit <= 0:
            return []
        entries = self.entries(project, by_area=False)
        bags = [(entry, _words(f"{entry.job} {entry.area}")) for entry in entries]
        held: dict[str, int] = {}
        for _, bag in bags:
            for word in bag:
                held[word] = held.get(word, 0) + 1
        total = len(bags)

        def weighs(word: str) -> float:
            return weight(held.get(word, 0), total)

        asked = sum(weighs(word) for word in query)
        found: list[Near] = []
        for entry, bag in bags:
            shared = query & bag
            if not shared:
                continue
            score = 2 * sum(weighs(w) for w in shared) / (asked + sum(weighs(w) for w in bag))
            if score >= NEAREST_FLOOR:
                found.append(Near(entry, round(score, 3)))
        found.sort(key=lambda near: -near.score)  # stable: equal scores as they were added
        return found[: int(limit)]

    # ------------------------------------------------------------ writing

    def _save(self, entry: Entry, *, commit: bool = True) -> Entry:
        """Write the whole row: only for a new entry and for what the person changes."""
        entry.updated_ms = now_ms()
        entry.created_ms = entry.created_ms or entry.updated_ms
        with self._lock:
            self._conn.execute(
                f"INSERT INTO capabilities ({_COLS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"  # noqa: S608 - fixed columns, bound values
                " ON CONFLICT(id) DO UPDATE SET job = excluded.job, area = excluded.area,"
                " evidence = excluded.evidence, revision = excluded.revision,"
                " state = excluded.state, edited = excluded.edited,"
                " merged_into = excluded.merged_into, updated_ms = excluded.updated_ms,"
                " aliases = excluded.aliases",
                (
                    entry.id,
                    entry.project,
                    entry.job,
                    entry.area,
                    json.dumps(entry.evidence, ensure_ascii=False),
                    entry.revision,
                    entry.state,
                    int(entry.edited),
                    entry.merged_into,
                    entry.created_ms,
                    entry.updated_ms,
                    json.dumps(entry.aliases, ensure_ascii=False),
                ),
            )
            if commit:
                self._conn.commit()
        return entry

    def _evidence(self, entry: Entry, *, touch: bool = True) -> None:
        """Write what a rebuild may change of a listed entry, and nothing else: its
        evidence, its state and the revision. Never the wording, never a tombstone.
        ``touch``: the entry changed, so it counts as updated now. The caller holds
        the lock and commits."""
        if touch:
            entry.updated_ms = now_ms()
        self._conn.execute(
            "UPDATE capabilities SET evidence = ?, state = ?, revision = ?, updated_ms = ?"
            " WHERE id = ? AND state IN ('current', 'stale')",
            (
                json.dumps(entry.evidence, ensure_ascii=False),
                entry.state,
                entry.revision,
                entry.updated_ms,
                entry.id,
            ),
        )

    @staticmethod
    def checked(
        evidence: Iterable[Any], tree: Tree, *, declared: frozenset[str] | None = None
    ) -> list[dict[str, Any]]:
        """The evidence in its stored shape, or :class:`Refused`: an entry needs evidence,
        every path of it must be a file of the tree's revision, and every route, command,
        setting or heading must be declared in its file there. ``declared`` are surface
        keys already collected from this tree; without them the files are read. Every
        item is kept: a round cites at most :data:`ROUND_SURFACES`, and each of them is
        put to a model only once."""
        items = _items(evidence)
        if not items:
            raise Refused("an entry needs evidence: a file, route, command or doc page")
        rev = tree.rev[:12] or "unknown"
        missing = [item["path"] for item in items if not tree.has(item["path"])]
        if missing:
            raise Refused(f"no such file at revision {rev}: " + ", ".join(missing[:5]))
        claims = [item for item in items if _claims(item)]
        if claims:
            if declared is None:
                declared = reachable.declared_in(tree, {item["path"] for item in claims})
            absent = [item for item in claims if _item_key(item) not in declared]
            if absent:
                raise Refused(
                    f"not declared at revision {rev}: "
                    + ", ".join(f"{i['kind']} {i['text']!r} in {i['path']}" for i in absent[:5])
                )
        for item in items:
            item["oid"] = tree.oid(item["path"])
        return items

    def add(
        self,
        project: str,
        job: str,
        area: str,
        evidence: Iterable[Any],
        tree: Tree,
        *,
        by_person: bool = True,
    ) -> Entry:
        """A new entry, refused when its evidence does not exist at the tree's revision."""
        job = _clean(job, JOB_LIMIT)
        if not job:
            raise Refused("an entry needs a job: one sentence about what a user can get done")
        entry = Entry(
            id=new_id(),
            project=project,
            job=job,
            area=_clean(area, AREA_LIMIT),
            evidence=self.checked(evidence, tree),
            revision=tree.rev,
            edited=by_person,
        )
        return self._save(entry)

    def _listed(self, entry_id: str) -> Entry:
        entry = self.get(entry_id)
        if entry is None or entry.state not in LISTED:
            raise Refused(f"no such entry on the map: {entry_id}")
        return entry

    def correct(
        self,
        entry_id: str,
        *,
        job: str | None = None,
        area: str | None = None,
        evidence: Iterable[Any] | None = None,
        tree: Tree | None = None,
    ) -> Entry:
        """The person's correction. From now on a rebuild leaves the wording alone, and a
        round that words the job as it was worded before means this entry."""
        fresh: list[dict[str, Any]] | None = None
        if evidence is not None:
            if tree is None:
                raise Refused("evidence can only be checked against a revision")
            fresh = self.checked(evidence, tree)  # reads git: before the lock is taken
        with self._lock:
            entry = self._listed(entry_id)
            if job is not None:
                worded = _clean(job, JOB_LIMIT)
                if not worded:
                    raise Refused(
                        "an entry needs a job: one sentence about what a user can get done"
                    )
                entry.aliases = _reworded(entry.aliases, entry.job, worded)
                entry.job = worded
            if area is not None:
                entry.area = _clean(area, AREA_LIMIT)
            if fresh is not None and tree is not None:
                entry.evidence = fresh
                entry.revision = tree.rev
                entry.state = _state(fresh)
            entry.edited = True
            return self._save(entry)

    def merge(self, keep_id: str, other_ids: Iterable[str]) -> Entry:
        """Fold ``other_ids`` into ``keep_id``: its wording stays, the evidence is joined."""
        with self._lock:
            keep = self._listed(keep_id)
            others = [self._listed(o) for o in dict.fromkeys(other_ids) if o != keep_id]
            if any(other.project != keep.project for other in others):
                raise Refused("entries of different projects cannot be merged")
            for other in others:
                other.state = "merged"
                other.merged_into = keep.id
                other.edited = True
                self._save(other, commit=False)
            keep.evidence = _ordered([*keep.evidence, *(i for o in others for i in o.evidence)])
            keep.state = _state(keep.evidence)
            keep.edited = True
            return self._save(keep)

    def remove(self, entry_id: str) -> None:
        """Take an entry off the map. It stays as a tombstone a rebuild does not bring back."""
        with self._lock:
            entry = self._listed(entry_id)
            entry.state = "removed"
            entry.edited = True
            self._save(entry)

    # ------------------------------------------------------------ a new revision

    @staticmethod
    def _verdicts(entries: list[Entry], tree: Tree) -> dict[str, tuple[bool, str]]:
        """Item key -> (still there, the file's object id) at the tree's revision.

        A path that is not a file of the revision is gone. A file is there while it is.
        A route, command, setting or heading is there when its file is byte for byte the
        one it was last seen in, or else when the collectors still find it in that file,
        read on its own (:func:`reachable.declared_in`): whether the whole tree has more
        such files than a collector reads does not matter. An item that is gone is read
        again whenever its file exists: the object id it keeps is that of a file that
        held it, never proof that the file holds it now. Reads git; raises
        :class:`reachable.Unreadable` rather than guess."""
        verdicts: dict[str, tuple[bool, str]] = {}
        unsure: dict[str, str] = {}
        for entry in entries:
            for item in entry.evidence:
                key, path = _item_key(item), str(item.get("path", ""))
                if key in verdicts or key in unsure:
                    continue
                oid = tree.oid(path)
                if not oid:
                    verdicts[key] = (False, "")
                elif not _claims(item) or (not item.get("gone") and item.get("oid") == oid):
                    verdicts[key] = (True, oid)
                else:
                    unsure[key] = path
        if unsure:
            found = reachable.declared_in(tree, unsure.values())
            for key, path in unsure.items():
                verdicts[key] = (key in found, tree.oid(path))
        return verdicts

    def recheck(self, project: str, tree: Tree) -> int:
        """Check every entry's evidence at the tree's revision; the number that went stale.

        An entry with nothing left is ``stale``; one whose evidence is back is
        ``current`` again. The files are read first, without the lock; the entries are
        then read again and written in one go, so what the person changed meanwhile
        stays (an item they added since was checked when they added it)."""
        verdicts = self._verdicts(self.entries(project), tree)
        went = 0
        with self._lock:
            for entry in self.entries(project):
                before = (entry.state, [_item_key(i) for i in entry.evidence if i.get("gone")])
                for item in entry.evidence:
                    verdict = verdicts.get(_item_key(item))
                    if verdict is None:
                        continue
                    there, oid = verdict
                    if there:
                        item.pop("gone", None)
                        item["oid"] = oid  # a file that holds it
                    else:
                        item["gone"] = True  # its oid stays that of the last file that held it
                entry.evidence = _ordered(entry.evidence)
                state = _state(entry.evidence)
                went += int(state == "stale" and entry.state == "current")
                entry.state = state
                if state == "current":
                    entry.revision = tree.rev
                after = (entry.state, [_item_key(i) for i in entry.evidence if i.get("gone")])
                self._evidence(entry, touch=after != before)
            self._conn.commit()
        return went

    def survey(self, project: Project, rev: str) -> tuple[Tree, list[Surface]]:
        """Collect the project's surfaces at ``rev`` (blocking; once per revision) and
        check the map against them. Returns the tree and the surfaces put to a model.

        Raises :class:`reachable.Unreadable` when git could not read the tree: then
        nothing is checked and nothing is noted, and the revision is surveyed again."""
        known = self._surveyed.get(project.key)
        if known and known[0] == rev:
            return known[1], known[2]
        tree = Tree(project.folder, rev)
        offered = reachable.shortlist(reachable.collect(tree))
        stale = self.recheck(project.key, tree)
        if stale:
            logger.info("folio: {} capabilities of {} went stale", stale, project.name)
        self._surveyed[project.key] = (rev, tree, offered)
        self._note(project.key, rev, offered)
        return tree, offered

    def pending(self, project: str, offered: list[Surface]) -> list[Surface]:
        """The surfaces no model was asked about yet."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT surface FROM capability_surfaces WHERE project = ?", (project,)
            ).fetchall()
        seen = {str(row[0]) for row in rows}
        return [surface for surface in offered if surface.key not in seen]

    def _seen(self, project: str, batch: list[Surface]) -> None:
        """Mark the batch as put to a model. The caller holds the lock and commits."""
        self._conn.executemany(
            "INSERT OR IGNORE INTO capability_surfaces (project, surface) VALUES (?, ?)",
            [(project, surface.key) for surface in batch],
        )

    def _note(self, project: str, rev: str, offered: list[Surface]) -> None:
        done = len(offered) - len(self.pending(project, offered))
        self.store.set_meta(
            f"capabilities.status.{project}",
            json.dumps({"revision": rev, "sorted": done, "of": len(offered)}),
        )

    def status(self, project: str) -> dict[str, Any]:
        """``{"revision", "sorted", "of"}``: how far the map of ``project`` is built."""
        raw = _loads(self.store.meta(f"capabilities.status.{project}"), {})
        return {
            "revision": str(raw.get("revision") or ""),
            "sorted": int(raw.get("sorted") or 0),
            "of": int(raw.get("of") or 0),
        }

    # ------------------------------------------------------------ building

    async def step(self, project: Project, ask: Ask) -> bool:
        """At most one model call for the map of ``project``. True when one was made.

        Every other pass is left to research, so a map that is still being built
        never keeps a project's investigations waiting. A step that fails for any
        reason but the seat is logged, and the map of the project rests for
        :data:`FAILED_WAIT_MS`: it never takes research's pass. When no seat answers
        (:class:`CapacityDeferred`), the whole pass waits, as for research: for the
        person when only their own sessions kept every seat from answering, else the
        loop backs off."""
        turn = f"capabilities.turn.{project.key}"
        if self.store.meta(turn) == "1":
            self.store.set_meta(turn, "")
            return False
        resting = f"capabilities.rest.{project.key}"
        if now_ms() < int(self.store.meta(resting, "0") or 0):
            return False
        try:
            made = await self._step(project, ask)
        except CapacityDeferred:  # no seat answered: the loop waits or backs off, as for research
            raise
        except Exception as exc:  # noqa: BLE001  # broad-except: one map must never hold up research
            self.store.set_meta(resting, str(now_ms() + FAILED_WAIT_MS))
            logger.warning(
                "folio: the capability map of {} rests for {} min ({}: {})",
                project.name,
                FAILED_WAIT_MS // 60_000,
                type(exc).__name__,
                str(exc)[:300],
            )
            return False
        if made:
            self.store.set_meta(turn, "1")
        return made

    async def _step(self, project: Project, ask: Ask) -> bool:
        rev = await asyncio.to_thread(inv.revision, project)
        if not rev:
            return False
        status = self.status(project.key)
        if status["revision"] == rev and status["sorted"] >= status["of"]:
            return False
        tree, offered = await asyncio.to_thread(self.survey, project, rev)
        waiting = self.pending(project.key, offered)
        if not waiting:
            return False
        await self.round(project.key, tree, waiting, ask)
        self._note(project.key, rev, offered)
        return True

    def _related(self, entries: list[Entry], batch: list[Surface]) -> list[Entry]:
        """The entries a round is shown: those with evidence next to the batch first."""
        folders = {surface.path.rpartition("/")[0] for surface in batch}

        def far(entry: Entry) -> tuple[bool, int]:
            near = any(
                str(item.get("path", "")).rpartition("/")[0] in folders for item in entry.evidence
            )
            return (not near, -entry.updated_ms)

        return sorted(entries, key=far)[:KNOWN_SHOWN]

    async def round(self, project: str, tree: Tree, waiting: list[Surface], ask: Ask) -> int:
        """Group one batch of surfaces into jobs; the number of entries added or extended.

        The model may take seconds or minutes. Whatever it answers is applied to the map
        as it is when it answers, read again then, so an edit the person made meanwhile
        stands."""
        tree.load()
        batch = sorted(waiting, key=lambda s: (s.path, s.kind, s.text))[:ROUND_SURFACES]
        removed = self.entries(project, states=("removed",))
        reply = await ask(
            GROUP,
            {
                "surfaces": [{"n": n, **s.to_json()} for n, s in enumerate(batch, start=1)],
                "known": [
                    {"id": e.id, "job": e.job, "area": e.area, "stale": e.state == "stale"}
                    for e in self._related(self.entries(project), batch)
                ],
                "removed": [entry.job for entry in removed][-KNOWN_SHOWN:],
                "limit": ROUND_JOBS,
            },
        )
        jobs = reply.get("jobs")
        tries_key = f"capabilities.tries.{project}"
        if not isinstance(jobs, list):
            tries = int(self.store.meta(tries_key, "0") or 0) + 1
            if tries < ROUND_TRIES:
                self.store.set_meta(tries_key, str(tries))
                return 0
            logger.info(
                "folio: {} surfaces left out of the capability map after {} unreadable answers",
                len(batch),
                tries,
            )
            jobs = []
        self.store.set_meta(tries_key, "0")
        return self._apply(project, tree, batch, jobs)

    def _apply(self, project: str, tree: Tree, batch: list[Surface], jobs: list[Any]) -> int:
        """Apply a round's answer in one transaction, on the map as it is now."""
        declared = frozenset(surface.key for surface in batch)
        changed = 0
        with self._lock:
            index = _Index(self.entries(project, states=(*LISTED, *TOMBSTONES)))
            for raw in jobs[:ROUND_JOBS]:
                if not isinstance(raw, dict):
                    continue
                cited = _cited(raw.get("surfaces"), batch)
                job = _clean(inv.text_field(raw, "job", JOB_LIMIT), JOB_LIMIT)
                target = index.target(inv.text_field(raw, "into"), job)
                if not cited or (target is not None and target.state not in LISTED):
                    continue  # nothing shown for it, or the person took this job back
                if target is None and not job:
                    continue
                try:
                    fresh = self.checked(cited, tree, declared=declared)
                except Refused as exc:
                    logger.info("folio: evidence for a capability was refused ({})", exc)
                    continue
                if target is None:
                    entry = Entry(
                        id=new_id(),
                        project=project,
                        job=job,
                        area=_clean(inv.text_field(raw, "area", AREA_LIMIT), AREA_LIMIT),
                        evidence=fresh,
                        revision=tree.rev,
                    )
                    self._save(entry, commit=False)
                    index.add(entry)
                else:
                    target.evidence = _ordered([*fresh, *target.evidence])
                    target.state = _state(target.evidence)
                    target.revision = tree.rev
                    self._evidence(target)
                changed += 1
            self._seen(project, batch)
            self._conn.commit()
        return changed

    # ------------------------------------------------------------ the page

    def page(self, project: str) -> dict[str, Any]:
        """The map of one project for ``GET /api/folio``: counts, never a share.

        ``complete`` is false while surfaces still wait to be sorted into jobs (or
        none were collected yet); the list is then a part of the map, and says so."""
        status = self.status(project)
        entries = self.entries(project)
        return {
            "project": project,
            "revision": status["revision"],
            "complete": bool(status["revision"]) and status["sorted"] >= status["of"],
            "surfaces": {"sorted": status["sorted"], "of": status["of"]},
            "stale": {"count": sum(1 for e in entries if e.state == "stale"), "of": len(entries)},
            "entries": [entry.to_json() for entry in entries],
        }


class _Index:
    """Where a job of a round goes: to the entry the model names by id, else to the
    entry worded the same, now or before the person corrected it; a merged entry
    stands for the one it was merged into. ``None`` means a new entry; an entry in a
    state that is not listed means the person removed that job."""

    _RANK: Final[dict[str, int]] = {"removed": 0, "merged": 1, "stale": 2, "current": 3}

    def __init__(self, rows: list[Entry]) -> None:
        self.by_id = {entry.id: entry for entry in rows}
        self.by_words: dict[str, str] = {}
        # A wording the map still lists wins over a tombstone worded the same.
        for entry in sorted(rows, key=lambda e: self._RANK.get(e.state, 0)):
            for wording in (*entry.aliases, entry.job):
                words = _same_words(wording)
                if words:
                    self.by_words[words] = entry.id

    def _end(self, entry_id: str) -> Entry | None:
        entry, seen = self.by_id.get(entry_id), set()
        while entry is not None and entry.state == "merged" and entry.id not in seen:
            seen.add(entry.id)
            entry = self.by_id.get(entry.merged_into)
        return entry

    def target(self, into: str, job: str) -> Entry | None:
        named = self._end(into) if into else None
        if named is not None:
            return named
        words = _same_words(job)
        return self._end(self.by_words[words]) if words in self.by_words else None

    def add(self, entry: Entry) -> None:
        self.by_id[entry.id] = entry
        self.by_words[_same_words(entry.job)] = entry.id


def _cited(value: Any, batch: list[Surface]) -> list[dict[str, str]]:
    """The surfaces of the batch a job names by number; anything else is not evidence."""
    if not isinstance(value, list):
        return []
    numbers = [n for n in value if isinstance(n, int) and not isinstance(n, bool)]
    picked = dict.fromkeys(n for n in numbers if 1 <= n <= len(batch))
    return [batch[n - 1].to_json() for n in picked]


def nearest(store: FolioStore, project: str, text: str, limit: int = NEAREST) -> list[Near]:
    """The entries of ``project``'s capability map closest to ``text`` by words."""
    return CapabilityMap(store).nearest(project, text, limit)

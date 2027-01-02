"""User dictionary for speech-to-text — the words a recognizer must get right.

The user registers a word the recognizer keeps getting wrong: a product name,
a person, a brand. From then on the word is written correctly wherever it was
SAID, however the recognizer spelled it. An entry is one canonical ``word``
plus optional ``misheard`` variants; a transcript is corrected in three steps:

1. **Listed mishearings** are replaced ("Gitter" → "GitHub"): word-boundary,
   case-insensitive; a gap in a listed phrase also matches a hyphen ("Git
   Hub" catches "Git-Hub").
2. **Casing** of the word itself is restored ("github" → "GitHub").
3. **Sound.** Everything that sounds like the word becomes the word, across
   word gaps and hyphens: "Dodios", "du Dios", "Doda iOS", "Dodios-Website"
   and a bare "Dios" are all "Dodaios". See ``sound_match.py`` for the rules
   and for the one guard that keeps this from rewriting ordinary speech: a
   match that is not exact needs a token that is no German or English word
   (``common_words.py``). "grob" stays "grob" next to a registered "Grok".

Step 3 is why a person no longer has to collect spellings. Until 2026-11-17
it repaired a single token only when it folded to exactly the word's phonetic
key, so the recognizer's everyday output for a new name — a dropped vowel, a
name split in two, a name inside a hyphenated compound — passed through
uncorrected.

The canonical words are also handed to prompt-capable Whisper providers as a
decoder bias, and Whisper answers silence by reciting that list back
("…, Claude, Agentic IDE, Claude, Agentic"). The provider wrapper drops such a
run from a transcript before correcting it (BUG-185) — from its end, and from
its middle too, because Whisper recites over a pause and then carries on with
the speech that followed it. The wrapper strips ``raw_text`` on its own, not
only when ``text`` lost something: the provider's cleanup has already folded a
fivefold "Agentic IDE" on ``text`` into one, which passes for a sentence, while
the dictation lane transcribes from ``raw_text``, where all five still stand
(BUG-185, second landing 2026-08-27).

Design constraints (see AGENTS.md):

- Pure string ops — regex, a phonetic key, a bounded edit distance and one
  word-list lookup. NO LLM call, NO network: this runs on the voice hot path
  for every utterance (AP-11 doctrine).
- Provider-agnostic: :class:`DictionaryCorrectingSTT` wraps ANY STTProvider,
  so every provider (local faster-whisper, Groq, OpenRouter, future ones)
  benefits identically (AP-21/22 — never pin a feature to one provider).
- Storage is a JSON sidecar under ``user_data_dir()/data/`` (pattern:
  ``skill_prefs.json``), written atomically. Deliberately NOT ``jarvis.toml``:
  a growing user list does not belong in the three-way config sync and stays
  clear of parallel-session config drift (BUG-010).
- Live reload: the compiled corrector is rebuilt when the sidecar changes on
  disk, so REST edits apply on the next utterance without a restart.
"""
from __future__ import annotations

import dataclasses
import json
import logging
import os
import re
import tempfile
import threading
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from typing import Any

from dodaios.core.paths import user_data_dir
from dodaios.speech.common_words import common_words
from dodaios.speech.sound_match import SoundMatcher, SoundTarget, phonetic_key

log = logging.getLogger(__name__)

# Abuse guards, not product limits — generous enough for heavy real use.
MAX_ENTRIES = 2_000
MAX_WORD_LEN = 100
MAX_MISHEARD_PER_ENTRY = 20

#: Languages the shipped word lists cover. A transcript in one of them gets the
#: generous sound matching; any other gets exact sound matches only, because
#: every ordinary word of an uncovered language would look invented.
_COVERED_LANGUAGES = frozenset({"de", "en"})

# Prompt-echo guard. A run of dictionary items is Whisper reciting its bias
# prompt, never speech, when it is long enough or repeats itself. Where the run
# stands decides how much it takes: a whole transcript made of nothing else
# needs the fewest items, because a stretch of silence is exactly where the
# recitation happens; the END of a transcript is the next most likely place
# (the silence after the last word); a run in the MIDDLE — Whisper reciting
# over a pause and then transcribing the speech that followed — needs a repeat
# or a run longer than any sentence lists dictionary terms in a row.
_ECHO_MIN_TAIL_ITEMS = 3
_ECHO_MIN_WHOLE_ITEMS = 2
_ECHO_MIN_MID_ITEMS = 4

#: Characters that may follow a run without it being "followed by speech":
#: the recognizer's own punctuation, including the ellipsis it likes to end a
#: hallucination with (one code point, not three dots) and a dangling dash.
_ECHO_TRAIL_CHARS = " \t\r\n,.;:!?\u2026-\u2013\u2014"
_ECHO_LEAD_SEP_RE = re.compile(r"^[\s,;:]+")
_ECHO_TERMINATOR_RE = re.compile(r"^[.!?\u2026]+")
_SENTENCE_END_CHARS = ".!?\u2026:"

# Re-stat the sidecar at most this often — the corrector is consulted per
# STT call (including the live-preview probe at a few calls/second).
_RELOAD_CHECK_INTERVAL_S = 1.0

# Cap for the decoder-bias word list handed to prompt-capable cloud STT
# providers (Groq trims its whisper prompt to 1024 chars; leave headroom for
# the user's own [stt].bias_prompt).
_BIAS_WORDS_CHAR_CAP = 700


def stt_dictionary_path() -> Path:
    """JSON sidecar holding the user's STT dictionary entries."""
    return user_data_dir() / "data" / "stt_dictionary.json"


# ----------------------------------------------------------------------
# Data model + store
# ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class DictionaryEntry:
    """One canonical word plus the misheard variants that map onto it."""

    id: str
    word: str
    misheard: tuple[str, ...] = ()
    created_at: str = ""
    updated_at: str = ""
    #: ``True`` for a shipped default (:data:`DEFAULT_TERMS`) the user has not
    #: edited. Reported to the UI; never written to the sidecar.
    default: bool = False
    #: ``False`` makes the entry replacement-only: its misheard variants are
    #: rewritten, but the word gets no casing rule and no fuzzy repair. Only
    #: shipped defaults that are COMMON words use it — a casing rule for
    #: "Bugs" would capitalise every English "bugs" mid-sentence.
    casing: bool = True
    #: ``False`` keeps the word out of the sound-alike repair while its casing
    #: rule stays. Shipped defaults whose phonetic key real words share use it:
    #: "PyPI" folds like "Pipi" and "Pippi".
    fuzzy: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "word": self.word,
            "misheard": list(self.misheard),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "default": self.default,
        }

    def to_storage(self) -> dict[str, Any]:
        """The sidecar row — the user's data only, no derived flags."""
        return {
            "id": self.id,
            "word": self.word,
            "misheard": list(self.misheard),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


# ----------------------------------------------------------------------
# Shipped default vocabulary
# ----------------------------------------------------------------------

#: Id prefix of a shipped default entry. User ids are 12 hex characters, so the
#: two can never collide.
DEFAULT_ID_PREFIX = "default-"


@dataclass(frozen=True, slots=True)
class DefaultTerm:
    """One shipped vocabulary entry: ``word`` plus the spellings it arrives as."""

    slug: str
    word: str
    misheard: tuple[str, ...] = ()
    casing: bool = True
    fuzzy: bool = True
    #: Mishearings that are a real word in some other language, so they are
    #: only rewritten in a text the word lists cover (German, English). Not a
    #: listed variant: the Dictionary view does not show them, and an edit to
    #: the entry does not remove them. "Dios" is what is left of "Dodaios"
    #: when the recognizer swallows the first syllable — and it is Spanish.
    covered_misheard: tuple[str, ...] = ()

    # Real words can only be aliases next to an explicit cue.
    ambiguous: tuple[str, ...] = ()
    before: tuple[str, ...] = ()
    after: tuple[str, ...] = ()
    exclude_before: tuple[str, ...] = ()

    @property
    def entry_id(self) -> str:
        return f"{DEFAULT_ID_PREFIX}{self.slug}"


#: Vocabulary every install starts with, because mixed German/English dictation
#: about this product and about software work keeps coming back with the same
#: misspellings (reported 2026-10-20: "the Dios" for the product name, "Pipey"
#: for PyPI, "Baggen" for Bugs).
#:
#: These are ordinary dictionary entries the user can edit or delete in the
#: Dictionary view, and they never override the user's own: a user entry for
#: the same word (or one that lists the word as a mishearing) hides the default,
#: a user spelling hides the default variant that collides with it, and a
#: deleted default stays deleted (``removed_defaults`` in the sidecar).
#:
#: Rules for adding one, since every variant rewrites EVERYONE's transcripts:
#: a variant must not be a word a person would say on purpose ("Pipi", "PyPy",
#: "Dios" on its own, "merken" are all out), and a common word is only ever a
#: replacement target with ``casing=False``; a word whose sound-alike key real
#: words share gets ``fuzzy=False``. No personal names, no contact data.
#: The defaults are post-recognition corrections only — they are NOT added to
#: any decoder prompt (BUG-185/BUG-211: a primed Whisper recites its prompt
#: over silence), and the prompt-echo guard ignores them for the same reason.
DEFAULT_TERMS: tuple[DefaultTerm, ...] = (
    DefaultTerm(
        "dodaios",
        "Dodaios",
        ("the Dios", "Doda iOS", "Dodai OS", "Dodaius", "Dodayos", "Dotaios", "DotaEOS"),
        covered_misheard=("Dios",),
    ),
    DefaultTerm("pypi", "PyPI", ("Pipey", "Pipe-I", "Pai-Pi"), fuzzy=False),
    DefaultTerm("github", "GitHub", ("Git Hub", "Git-Hub", "Githab")),
    DefaultTerm("gpt", "GPT", ("G P T",), fuzzy=False),
    DefaultTerm("prs", "PRs", ("PR's", "P.R.s")),
    DefaultTerm("bugs", "Bugs", ("Baggen",), casing=False),
)


@cache
def _defaults_by_id() -> dict[str, DefaultTerm]:
    """Load the bundled technical vocabulary once, on first dictionary use."""
    terms = {t.entry_id: t for t in DEFAULT_TERMS}
    path = Path(__file__).resolve().parents[1] / "assets" / "lexicon" / "technical_terms.json"
    try:
        for row in json.loads(path.read_text(encoding="utf-8")):
            word = row["word"]
            term = DefaultTerm(
                word.casefold(),
                word=word,
                ambiguous=tuple(row.get("ambiguous", ())),
                before=tuple(row.get("before", ())),
                after=tuple(row.get("after", ())),
                exclude_before=tuple(row.get("exclude_before", ())),
            )
            terms[term.entry_id] = term
    except (OSError, ValueError, KeyError, TypeError):
        log.warning("Technical speech vocabulary unavailable", exc_info=True)
    return terms



_LIVE_ALIASES = {
    variant.casefold(): term.word for term in DEFAULT_TERMS for variant in term.misheard
    if variant.isalpha() and len(variant) >= 6
}


def active_default_entries(
    user_entries: list[DictionaryEntry],
    removed: frozenset[str] | set[str] = frozenset(),
    defaults: tuple[DefaultTerm, ...] | None = None,
) -> list[DictionaryEntry]:
    """The shipped defaults still in force next to ``user_entries``.

    A default steps aside for the user in every way they can express it: they
    deleted it (``removed``), edited it (their copy carries its id), added the
    same word themselves, or listed the word as a mishearing of something else.
    A default VARIANT that is one of the user's own words or spellings is
    dropped, so the user's rule is the only one for that spelling.
    """
    user_ids = {e.id for e in user_entries}
    taken = {e.word.casefold() for e in user_entries} | {
        v.casefold() for e in user_entries for v in e.misheard
    }
    out: list[DictionaryEntry] = []
    candidates = _defaults_by_id().values() if defaults is None else defaults
    for term in candidates:
        entry_id = term.entry_id
        if entry_id in removed or entry_id in user_ids:
            continue
        if term.word.casefold() in taken:
            continue
        out.append(
            DictionaryEntry(
                id=entry_id,
                word=term.word,
                misheard=tuple(v for v in term.misheard if v.casefold() not in taken),
                default=True,
                casing=term.casing,
                fuzzy=term.fuzzy,
            )
        )
    return out


def _now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _clean_word(raw: str) -> str:
    word = " ".join((raw or "").split())
    if not word:
        raise ValueError("Word must not be empty.")
    if len(word) > MAX_WORD_LEN:
        raise ValueError(f"Word is too long (max {MAX_WORD_LEN} characters).")
    return word


def _clean_misheard(raw: Any, word: str) -> tuple[str, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, (list, tuple)):
        raise ValueError("misheard must be a list of strings.")
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        variant = " ".join(str(item or "").split())
        if not variant:
            continue
        if len(variant) > MAX_WORD_LEN:
            raise ValueError(
                f"Misheard variant is too long (max {MAX_WORD_LEN} characters)."
            )
        key = variant.casefold()
        # A variant equal to the word itself is a no-op rule; drop silently.
        if key == word.casefold() or key in seen:
            continue
        seen.add(key)
        out.append(variant)
    if len(out) > MAX_MISHEARD_PER_ENTRY:
        raise ValueError(
            f"Too many misheard variants (max {MAX_MISHEARD_PER_ENTRY})."
        )
    return tuple(out)


class DictionaryStore:
    """CRUD over the JSON sidecar, atomic writes, corrupt-file tolerant.

    Instances are cheap (path resolution at call time so test sandboxes that
    move ``LOCALAPPDATA`` work); cross-instance write races are serialized by
    the REST layer's lock. Readers (:func:`get_corrector`) tolerate torn
    states by simply reloading on the next mtime tick.
    """

    def __init__(self, path: Path | None = None) -> None:
        self._path = path or stt_dictionary_path()

    @property
    def path(self) -> Path:
        return self._path

    # -- read ----------------------------------------------------------

    def _load(self) -> tuple[list[DictionaryEntry], frozenset[str]]:
        """``(user entries, ids of the shipped defaults the user deleted)``."""
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return [], frozenset()
        except Exception as exc:  # noqa: BLE001 — a corrupt sidecar must never crash voice
            log.warning("STT dictionary unreadable (%s); treating as empty.", exc)
            return [], frozenset()
        if not isinstance(raw, dict):
            return [], frozenset()
        removed_raw = raw.get("removed_defaults", [])
        removed = frozenset(
            item
            for item in (removed_raw if isinstance(removed_raw, list) else [])
            if isinstance(item, str) and item.startswith(DEFAULT_ID_PREFIX)
        )
        return self._parse_entries(raw), removed

    def list_all(self) -> list[DictionaryEntry]:
        """The USER's entries, as stored. Shipped defaults are not included."""
        return self._load()[0]

    def removed_defaults(self) -> frozenset[str]:
        """Ids of the shipped defaults the user deleted."""
        return self._load()[1]

    def effective_entries(self) -> list[DictionaryEntry]:
        """User entries followed by the shipped defaults still in force.

        This is what corrects transcripts and what the Dictionary view lists.
        """
        user, removed = self._load()
        return user + active_default_entries(user, removed)

    @staticmethod
    def _parse_entries(raw: dict[str, Any]) -> list[DictionaryEntry]:
        entries: list[DictionaryEntry] = []
        items = raw.get("entries", [])
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, dict):
                continue
            try:
                word = _clean_word(str(item.get("word", "")))
                entries.append(
                    DictionaryEntry(
                        id=str(item.get("id") or uuid.uuid4().hex[:12]),
                        word=word,
                        misheard=_clean_misheard(item.get("misheard"), word),
                        created_at=str(item.get("created_at", "")),
                        updated_at=str(item.get("updated_at", "")),
                    )
                )
            except ValueError:
                continue  # skip malformed rows, keep the rest usable
        return entries

    def get(self, entry_id: str) -> DictionaryEntry | None:
        for entry in self.effective_entries():
            if entry.id == entry_id:
                return entry
        return None

    # -- write ---------------------------------------------------------

    def add(self, word: str, misheard: Any = None) -> DictionaryEntry:
        word = _clean_word(word)
        entries = self.list_all()
        if len(entries) >= MAX_ENTRIES:
            raise ValueError(f"Dictionary is full (max {MAX_ENTRIES} entries).")
        if any(e.word.casefold() == word.casefold() for e in entries):
            raise ValueError(f"'{word}' is already in the dictionary.")
        now = _now_iso()
        entry = DictionaryEntry(
            id=uuid.uuid4().hex[:12],
            word=word,
            misheard=_clean_misheard(misheard, word),
            created_at=now,
            updated_at=now,
        )
        self._write(entries + [entry])
        return entry

    def update(
        self,
        entry_id: str,
        *,
        word: str | None = None,
        misheard: Any = None,
        misheard_set: bool = False,
    ) -> DictionaryEntry | None:
        entries, removed = self._load()
        if not any(e.id == entry_id for e in entries):
            # Editing a shipped default turns it into the user's own entry,
            # under the same id, so a second edit in flight still finds it and
            # the default stays hidden behind it from then on.
            default = next(
                (
                    d
                    for d in active_default_entries(entries, removed)
                    if d.id == entry_id
                ),
                None,
            )
            if default is None:
                return None
            now = _now_iso()
            entries = entries + [
                DictionaryEntry(
                    id=default.id,
                    word=default.word,
                    misheard=default.misheard,
                    created_at=now,
                    updated_at=now,
                )
            ]
        for i, entry in enumerate(entries):
            if entry.id != entry_id:
                continue
            new_word = _clean_word(word) if word is not None else entry.word
            if word is not None and any(
                e.word.casefold() == new_word.casefold()
                for j, e in enumerate(entries)
                if j != i
            ):
                raise ValueError(f"'{new_word}' is already in the dictionary.")
            new_misheard = (
                _clean_misheard(misheard, new_word)
                if misheard_set
                else _clean_misheard(entry.misheard, new_word)
            )
            updated = dataclasses.replace(
                entry,
                word=new_word,
                misheard=new_misheard,
                updated_at=_now_iso(),
            )
            entries[i] = updated
            self._write(entries)
            return updated
        return None

    def delete(self, entry_id: str) -> bool:
        entries, removed = self._load()
        kept = [e for e in entries if e.id != entry_id]
        newly_removed = entry_id in _defaults_by_id() and entry_id not in removed
        if len(kept) == len(entries) and not newly_removed:
            return False
        # A deleted default must stay deleted — also when the user had edited
        # it first, which made it their entry under the default's id.
        self._write(kept, removed | {entry_id} if newly_removed else removed)
        return True

    def _write(
        self,
        entries: list[DictionaryEntry],
        removed_defaults: frozenset[str] | set[str] | None = None,
    ) -> None:
        if removed_defaults is None:
            removed_defaults = self.removed_defaults()
        payload: dict[str, Any] = {
            "version": 1,
            "entries": [e.to_storage() for e in entries],
        }
        if removed_defaults:
            payload["removed_defaults"] = sorted(removed_defaults)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        # Atomic tempfile + os.replace so a crash mid-write never leaves a
        # torn sidecar (same discipline as the config writer, AP-7).
        fd, tmp_name = tempfile.mkstemp(
            dir=str(self._path.parent), prefix=".stt_dictionary_", suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False, indent=2)
            os.replace(tmp_name, self._path)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise


# ----------------------------------------------------------------------
# Corrector
# ----------------------------------------------------------------------


def _boundary_pattern(phrase: str, *, loose_joins: bool = False) -> re.Pattern[str]:
    """Case-insensitive, word-boundary, whitespace-flexible phrase pattern.

    Lookarounds instead of ``\\b`` so phrases with non-word edge characters
    (e-mail addresses, "Claude.md") still anchor at real token boundaries.
    ``loose_joins`` lets a gap in the phrase also match a hyphen: a listed
    "Git Hub" catches "Git-Hub". Not the other way round — "Pipe-I" is one
    garbled word, "the pipe I built" is a sentence.
    """
    parts = [re.escape(tok) for tok in phrase.split()]
    body = (r"[\s\-]+" if loose_joins else r"\s+").join(parts)
    return re.compile(rf"(?<!\w){body}(?!\w)", re.IGNORECASE | re.UNICODE)


_WORD_TOKEN_RE = re.compile(r"\w+", re.UNICODE)
# Version numbers are evidence, not sound matches. Preserve both groups of
# digits exactly, including future versions, and never infer a missing digit.
_MODEL_VERSION = re.compile(r"(?<![\w./])GPT[ -](\d{1,2})[.,](\d{1,2})(?![\w/]|[.,]\d)")


@dataclass(frozen=True, slots=True)
class _Rule:
    """One replacement: ``pattern`` → ``target``.

    ``first`` is the phrase's first word, casefolded — a rule whose first word
    is nowhere in a text cannot match it, which spares a full dictionary a
    regex pass per entry over every transcript. ``None`` for a phrase that
    does not start with a word ("@handle"): such a rule always runs.
    """

    first: str | None
    pattern: re.Pattern[str]
    target: str


def _first_token(phrase: str) -> str | None:
    match = _WORD_TOKEN_RE.match(phrase.casefold())
    return match.group(0) if match else None


def _apply_rules(rules: list[_Rule], text: str) -> str:
    if not rules:
        return text
    present = set(_WORD_TOKEN_RE.findall(text.casefold()))
    for rule in rules:
        if rule.first is not None and rule.first not in present:
            continue
        replaced = rule.pattern.sub(lambda _m, target=rule.target: target, text)
        if replaced != text:
            text = replaced
            present = set(_WORD_TOKEN_RE.findall(text.casefold()))
    return text


def _covers(language: str | None) -> bool | None:
    """Do the word lists cover ``language``? ``None`` when it is not known."""
    code = (language or "").strip().casefold().replace("_", "-").split("-")[0]
    if not code.isalpha() or len(code) > 3 or code == "auto":
        return None  # "", "auto-detected", a provider's free text
    return code in _COVERED_LANGUAGES


def _compile_echo_patterns(
    entries: list[DictionaryEntry],
) -> tuple[re.Pattern[str] | None, re.Pattern[str] | None]:
    """Patterns behind :meth:`TranscriptCorrector.strip_prompt_echo`.

    ``run`` matches a run of two or more dictionary items anywhere in the
    text — whole entries, plus the single tokens of multi-word entries,
    because a recitation may start mid-phrase ("IDE, Agentic IDE, …").
    ``item`` finds the WHOLE entries inside such a run; fragments never count
    as items. Where the run stands (whole, tail, middle) is the caller's
    reading of what surrounds the match.
    """
    phrases = sorted({e.word for e in entries}, key=len, reverse=True)
    if not phrases:
        return None, None
    whole = [r"\s+".join(re.escape(tok) for tok in p.split()) for p in phrases]
    known = {p.casefold() for p in phrases}
    fragments = sorted(
        {
            tok
            for p in phrases
            if " " in p
            for tok in p.split()
            if len(tok) >= 2 and tok.casefold() not in known
        },
        key=len,
        reverse=True,
    )
    item_alt = "|".join(whole)
    run_alt = "|".join(whole + [re.escape(f) for f in fragments])
    separator = r"(?:\s*[,;:]\s*|\s*\.\s+|\s+)"
    run = re.compile(
        rf"(?<!\w)(?P<run>(?:{run_alt})(?:{separator}(?:{run_alt}))+)(?!\w)",
        re.IGNORECASE | re.UNICODE,
    )
    item = re.compile(rf"(?<!\w)(?:{item_alt})(?!\w)", re.IGNORECASE | re.UNICODE)
    return run, item


def _splice_out_run(before: str, after: str) -> str:
    """``before`` and ``after`` rejoined as if the run between them was never
    said. A separator the run dragged along goes with it; a sentence mark
    right after the run belonged to the words before it, so it moves there
    unless those already end a sentence — "and then Agentic IDE, Agentic
    IDE. That was" reads "and then. That was", never "and then . That was".
    """
    left = before.rstrip()
    right = _ECHO_LEAD_SEP_RE.sub("", after)
    mark = _ECHO_TERMINATOR_RE.match(right)
    if mark is not None:
        right = right[mark.end() :].lstrip()
        if left and left[-1] not in _SENTENCE_END_CHARS:
            left = left.rstrip(",;:") + mark.group(0)
    if not left:
        return right
    if not right:
        return left
    return f"{left} {right}"


def _format_model_versions(entries: list[DictionaryEntry]) -> bool:
    """Keep the original punctuation when the user has customized model names."""
    for entry in entries:
        if not entry.default and any(
            word.casefold().startswith("gpt") for word in (entry.word, *entry.misheard)
        ):
            return False
    return any(e.default and e.id == f"{DEFAULT_ID_PREFIX}gpt" for e in entries)


def _context_rules(
    term: DefaultTerm, entry: DictionaryEntry, taken: set[str], protected: set[str]
) -> list[_Rule]:
    """Match only the alias. Leave the cue, separators and punctuation intact."""
    if not entry.default or not term.ambiguous:
        return []
    protected.update(term.ambiguous)
    rules = []
    for alias in term.ambiguous:
        if alias.casefold() in taken:
            continue
        body = rf"(?<![\w./]){re.escape(alias)}(?!\w)"
        for cue in term.before:
            pattern = re.compile(rf"(?<=\b{re.escape(cue)}[ -]){body}", re.I)
            rules.append(_Rule(alias, pattern, term.word))
        if term.after:
            guard = "".join(rf"(?<!\b{re.escape(cue)}[ -])" for cue in term.exclude_before)
            cues = "|".join(re.escape(cue) for cue in term.after)
            pattern = re.compile(rf"{guard}{body}(?=[ -](?:{cues})\b)", re.I)
            rules.append(_Rule(alias, pattern, term.word))
    return rules


class TranscriptCorrector:
    """Compiled correction rules over a fixed snapshot of entries."""

    def __init__(
        self,
        entries: list[DictionaryEntry],
        *,
        echo_entries: list[DictionaryEntry] | None = None,
    ) -> None:
        """``echo_entries`` are the words a decoder was actually primed with —
        the only ones whose run can be a recited prompt. ``None`` means all of
        ``entries`` (the historical behaviour)."""
        # 1) Listed mishearings → word, longest source first so an overlapping
        #    shorter rule never shadows a longer phrase.
        pairs: list[tuple[str, str]] = []
        for entry in entries:
            for variant in entry.misheard:
                pairs.append((variant, entry.word))
        pairs.sort(key=lambda p: len(p[0]), reverse=True)
        self._replacements: list[_Rule] = [
            _Rule(_first_token(source), _boundary_pattern(source, loose_joins=True), target)
            for source, target in pairs
        ]

        # 2) Canonical casing rules for every word (single- and multi-word).
        self._casing: list[_Rule] = [
            _Rule(_first_token(e.word), _boundary_pattern(e.word), e.word)
            for e in sorted(entries, key=lambda e: len(e.word), reverse=True)
            if e.casing
        ]
        self._format_versions = _format_model_versions(entries)

        # 3) Sound. The word itself may be matched generously; a listed
        #    mishearing adds its exact sound ("Genetic" also catches
        #    "Genetik"). An entry that opted out of sound repair keeps the
        #    sounds of its listed mishearings.
        targets: list[SoundTarget] = []
        defaults = _defaults_by_id()
        protected = {t.word.casefold() for t in defaults.values()}
        for entry in entries:
            protected.add(entry.word.casefold())
            protected.update(tok.casefold() for tok in entry.word.split())
            if entry.casing and entry.fuzzy and entry.word[:1].isalpha():
                targets.append(
                    SoundTarget(entry.word, phonetic_key(entry.word), canonical=True)
                )
            for variant in entry.misheard:
                targets.append(
                    SoundTarget(entry.word, phonetic_key(variant), canonical=False)
                )
        # A shipped word's covered-only mishearings stay with it for as long
        # as the entry still stands for that word, edited or not — and step
        # aside for anything the user registered under the same spelling.
        taken = protected | {v.casefold() for e in entries for v in e.misheard}
        self._registered = frozenset(taken)
        self._context: list[_Rule] = []
        for entry in entries:
            term = defaults.get(entry.id)
            if term is None or term.word.casefold() != entry.word.casefold():
                continue
            self._context.extend(_context_rules(term, entry, taken, protected))
            for variant in term.covered_misheard:
                if variant.casefold() in taken:
                    continue
                targets.append(
                    SoundTarget(
                        entry.word, phonetic_key(variant), canonical=False, covered_only=True
                    )
                )
        words = common_words()
        self._sound = SoundMatcher(
            targets,
            is_word=(lambda token: token in words) if words is not None else None,
            protected=protected,
        )

        self._echo_run_re, self._echo_item_re = _compile_echo_patterns(
            entries if echo_entries is None else echo_entries
        )
        self.rule_count = len(self._replacements) + len(self._casing)

    def revision_target(self, alias: str, revised: str) -> str | None:
        """Only stabilize an active alias against an unregistered, unknown token."""
        target = _LIVE_ALIASES.get(alias.casefold())
        if target is None or revised.casefold() in self._registered:
            return None
        words = common_words()
        if words is None or revised.casefold() in words:
            return None
        if self.correct(alias) == target and self.correct(revised) == revised:
            return target
        return None

    def strip_prompt_echo(self, text: str) -> str:
        """Drop a recited bias prompt from ``text``, wherever it stands.

        Prompt-capable Whisper providers receive the canonical words as a
        comma-separated decoder bias, and Whisper answers a stretch of silence
        by continuing that list — "…, Claude, Agentic IDE, Claude, Agentic".
        A run of dictionary items is that recitation when it repeats an item,
        or when it is longer than a sentence has reason to be: at least
        ``_ECHO_MIN_TAIL_ITEMS`` items when the run closes the transcript, and
        ``_ECHO_MIN_WHOLE_ITEMS`` when the transcript holds nothing else.

        The silence Whisper recites over is not only the one after the last
        word. A pause mid-dictation lands the run in the MIDDLE of a window,
        with the speech that followed the pause transcribed right after it
        ("… up there. IDE, Agentic IDE, Agentic IDE, Agentic IDE, Agentic So
        I cannot …"). A run there is dropped when it repeats an item or holds
        ``_ECHO_MIN_MID_ITEMS`` — a person may list three of their terms in
        one breath; the fourth, or the same one twice, is the prompt.

        One word, or two different ones, is a sentence and stays wherever it
        is: "…I use Claude, Agentic IDE." and "the Agentic IDE amounts" are
        things a person says.
        """
        if not text or self._echo_run_re is None or self._echo_item_re is None:
            return text
        matches = list(self._echo_run_re.finditer(text))
        if not matches:
            return text
        out = text
        # Back to front: a removal only ever shortens what FOLLOWS the earlier
        # matches, so their offsets into ``out`` stay valid — and a run that
        # becomes the tail once the run after it is gone is judged as one.
        for match in reversed(matches):
            run = match.group("run")
            items = [
                " ".join(m.group(0).casefold().split())
                for m in self._echo_item_re.finditer(run)
            ]
            before = out[: match.start("run")]
            after = out[match.end("run") :]
            closes = not after.strip(_ECHO_TRAIL_CHARS)
            whole = closes and not before.strip()
            if whole:
                needed = _ECHO_MIN_WHOLE_ITEMS
            elif closes:
                needed = _ECHO_MIN_TAIL_ITEMS
            else:
                needed = _ECHO_MIN_MID_ITEMS
            if len(items) < needed and len(items) == len(set(items)):
                continue
            out = before.rstrip() if closes else _splice_out_run(before, after)
        return out

    def correct(self, text: str, language: str | None = None) -> str:
        """``text`` with every registered word written the way it was registered.

        ``language`` is the transcript's language when the recognizer reported
        one. It decides how far the sound matching may go: generous for a
        language the word lists cover, exact sounds only for any other. With
        no language given the text itself is judged — it counts as covered
        when most of its words are German or English ones.
        """
        if not text or self.rule_count == 0:
            return text
        # 1) Listed mishearings ("Gitter" → "GitHub").
        text = _apply_rules(self._replacements, text)
        # 2) Canonical casing ("github" → "GitHub"). sub() is a no-op when the
        #    casing already matches, so this is idempotent.
        text = _apply_rules(self._casing, text)
        if self._format_versions and "GPT" in text:
            text = _MODEL_VERSION.sub(r"GPT-\1.\2", text)
        # 3) Everything that sounds like a registered word ("Dodios",
        #    "du Dios", "Doda iOS" → "Dodaios").
        covered = _covers(language)
        if covered is None:
            covered = self._sound.knows(text)
        text = self._sound.rewrite(text, generous=covered)
        return _apply_rules(self._context, text)


# ----------------------------------------------------------------------
# Shared, live-reloading corrector
# ----------------------------------------------------------------------

_cache_lock = threading.Lock()
_cached_corrector: TranscriptCorrector | None = None
_cached_signature: tuple[int, int] | None = None
_cached_path: Path | None = None
_last_check_monotonic: float = 0.0


def _file_signature(path: Path) -> tuple[int, int]:
    try:
        st = path.stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return (0, 0)


def get_corrector(store: DictionaryStore | None = None) -> TranscriptCorrector:
    """Process-wide corrector, rebuilt when the sidecar changes on disk.

    One ``stat()`` at most every ``_RELOAD_CHECK_INTERVAL_S`` keeps the hot
    path cheap while REST edits still apply on the next utterance.
    """
    global _cached_corrector, _cached_signature, _cached_path, _last_check_monotonic
    path = (store or DictionaryStore()).path
    now = time.monotonic()
    with _cache_lock:
        fresh_path = path != _cached_path
        if (
            _cached_corrector is not None
            and not fresh_path
            and now - _last_check_monotonic < _RELOAD_CHECK_INTERVAL_S
        ):
            return _cached_corrector
        _last_check_monotonic = now
        signature = _file_signature(path)
        if (
            _cached_corrector is None
            or fresh_path
            or signature != _cached_signature
        ):
            user, removed = (store or DictionaryStore(path))._load()
            entries = user + active_default_entries(user, removed)
            # Only the user's words are ever primed into a decoder
            # (``dictionary_bias_words``), so only they can be "recited".
            _cached_corrector = TranscriptCorrector(entries, echo_entries=user)
            _cached_signature = signature
            _cached_path = path
            if user:
                log.info(
                    "STT dictionary loaded: %d entries (+%d defaults), %d rules.",
                    len(user),
                    len(entries) - len(user),
                    _cached_corrector.rule_count,
                )
        return _cached_corrector


def dictionary_bias_words(store: DictionaryStore | None = None) -> list[str]:
    """Canonical words for decoder bias, capped for prompt-capable providers.

    Handed to cloud STT providers that accept a whisper ``prompt``; providers
    without that capability rely on post-correction alone (AP-21).
    """
    words: list[str] = []
    total = 0
    for entry in (store or DictionaryStore()).list_all():
        cost = len(entry.word) + 2
        if total + cost > _BIAS_WORDS_CHAR_CAP:
            break
        words.append(entry.word)
        total += cost
    return words


def dictionary_protected_words(store: DictionaryStore | None = None) -> list[str]:
    """Every word the dictionary stands for, shipped defaults included.

    For the dictation polish pass, which must not "correct" these spellings
    into something familiar. Unlike :func:`dictionary_bias_words` this is not
    a decoder prompt, so the defaults belong here.
    """
    return [entry.word for entry in (store or DictionaryStore()).effective_entries()]


# ----------------------------------------------------------------------
# Provider wrapper
# ----------------------------------------------------------------------


class DictionaryCorrectingSTT:
    """Transparent STTProvider decorator applying dictionary corrections.

    Wraps any provider and rewrites the ``text`` of every Transcript that the
    transcribe methods return; every other attribute (``recover()``,
    ``is_warm``, model fields, …) delegates to the wrapped instance so
    duck-typed callers keep working.
    """

    def __init__(self, inner: Any, store: DictionaryStore | None = None) -> None:
        self._inner = inner
        self._store = store

    @property
    def provider_label(self) -> str:
        """Human-readable inner provider name for log lines.

        Delegates when the inner object carries a label of its own. Since the
        runtime fallback chain started wrapping the real provider, the class
        name here resolved to ``FallbackSTT`` and the transcription log stopped
        naming which provider actually ran — the one fact you need when a
        provider is the thing failing, which is exactly when someone reads it.
        """
        inner = getattr(self._inner, "provider_label", "") or getattr(
            self._inner, "name", ""
        )
        # ``name`` before the class name: every provider carries the id the
        # rest of the app knows it by ("groq-api"), and a log line naming
        # ``GroqWhisperAPI`` answers a question nobody asked. The class name
        # stays as the last resort for an object that has neither.
        return str(inner) if inner else type(self._inner).__name__

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def __repr__(self) -> str:  # pragma: no cover — logging nicety
        return f"DictionaryCorrectingSTT({self.provider_label})"

    def _apply(self, transcript: Any) -> Any:
        try:
            text = getattr(transcript, "text", None)
            if not text:
                return transcript
            corrector = get_corrector(self._store)
            # A provider may also carry the pre-cleanup string on ``raw_text``,
            # and the dictation lane transcribes from THAT. The user's spelling
            # corrections are not part of the cleanup they opted out of — they
            # are words a person registered by name — so they have to reach both
            # fields or dictation silently stops honouring the dictionary.
            raw = getattr(transcript, "raw_text", "") or ""
            # A finished transcript that carries a recited bias prompt loses
            # it BEFORE correction. Partials are still growing — an
            # enumeration cut off mid-list is not evidence of anything.
            # ``raw_text`` is judged on its own, never on what ``text`` lost:
            # the provider's cleanup folds a repeated phrase on ``text`` into
            # one ("Agentic IDE" ×5 → "Agentic IDE"), which passes for a
            # sentence, while ``raw_text`` — the field dictation transcribes
            # from — still holds every copy. Stripping raw only after text had
            # lost something is how five "Agentic IDE" reached a document
            # the day after the tail guard shipped.
            if not getattr(transcript, "is_partial", False):
                text = self._strip_echo(corrector, text, "text")
                raw = self._strip_echo(corrector, raw, "raw_text") if raw else raw
            language = getattr(transcript, "language", None)
            language = language if isinstance(language, str) else None
            corrected = corrector.correct(text, language)
            corrected_raw = corrector.correct(raw, language) if raw else raw
            original_text = getattr(transcript, "text", "")
            original_raw = getattr(transcript, "raw_text", "") or ""
            if corrected == original_text and corrected_raw == original_raw:
                return transcript
            log.debug("STT dictionary corrected: %r -> %r", original_text, corrected)
            updates: dict[str, Any] = {"text": corrected}
            # Only when the provider actually has the field: passing it to a
            # provider that does not would raise instead of correcting.
            if original_raw:
                updates["raw_text"] = corrected_raw
            if dataclasses.is_dataclass(transcript):
                return dataclasses.replace(transcript, **updates)
            for name, value in updates.items():  # duck-typed fakes in tests
                setattr(transcript, name, value)
            return transcript
        except Exception as exc:  # noqa: BLE001 — corrections must never break STT
            log.warning("STT dictionary correction failed (%s); using raw text.", exc)
            return transcript

    @staticmethod
    def _strip_echo(corrector: TranscriptCorrector, value: str, field: str) -> str:
        """``value`` without a recited bias prompt, logged when one was there."""
        kept = corrector.strip_prompt_echo(value)
        if kept != value:
            log.info(
                "STT dictionary dropped a recited bias prompt from %s: %r -> %r",
                field,
                value[-120:],
                kept[-120:],
            )
        return kept

    async def transcribe_pcm(self, *args: Any, **kwargs: Any) -> Any:
        return self._apply(await self._inner.transcribe_pcm(*args, **kwargs))

    async def transcribe(self, *args: Any, **kwargs: Any) -> Any:
        return self._apply(await self._inner.transcribe(*args, **kwargs))

    async def stream_transcribe(
        self, *args: Any, **kwargs: Any
    ) -> AsyncIterator[Any]:
        async for transcript in self._inner.stream_transcribe(*args, **kwargs):
            yield self._apply(transcript)


def wrap_stt_with_dictionary(provider: Any) -> Any:
    """Wrap ``provider`` unless it is None or already wrapped."""
    if provider is None or isinstance(provider, DictionaryCorrectingSTT):
        return provider
    return DictionaryCorrectingSTT(provider)


__all__ = [
    "DEFAULT_ID_PREFIX",
    "DEFAULT_TERMS",
    "DefaultTerm",
    "DictionaryEntry",
    "DictionaryStore",
    "active_default_entries",
    "dictionary_protected_words",
    "TranscriptCorrector",
    "DictionaryCorrectingSTT",
    "dictionary_bias_words",
    "get_corrector",
    "stt_dictionary_path",
    "wrap_stt_with_dictionary",
    "MAX_ENTRIES",
    "MAX_WORD_LEN",
    "MAX_MISHEARD_PER_ENTRY",
]

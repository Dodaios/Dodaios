"""Data types of the personal memory vault (ADR-0044)."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field
from typing import Any

#: What a memory is about. The profile block and the UI group by it.
KINDS: tuple[str, ...] = (
    "profile",  # who the user is: name, role, home, languages
    "preference",  # likes, dislikes, how they want things done
    "relationship",  # people and how they relate to the user
    "project",  # ongoing goals, plans, deadlines, decisions
    "procedural",  # standing rules and corrections for the assistant
    "episode",  # a notable event or conversation
    "reference",  # where things are: accounts, places, files
    "ephemeral",  # true for a short while; carries an end date
)

#: Who put the memory there.
ORIGINS: tuple[str, ...] = ("user", "inferred", "imported")

#: Which part of life a memory belongs to. ``global`` is unmarked; the user can
#: mark one ``work`` or ``private``. The lead reads every scope; a private
#: memory never reaches the user's other agents (``runtime.agent_block``).
SCOPES: tuple[str, ...] = ("global", "work", "private")

#: ``sensitive`` memories never enter the always-on profile block.
SENSITIVITIES: tuple[str, ...] = ("normal", "sensitive")

#: Longest opaque reference a household member's memory can carry (ADR 0006).
SUBJECT_REF_MAX = 64
#: The reference the owner's own voice profile carries. It selects the owner's
#: memory (no subject reference), so no household member may be named this.
OWNER_REF = "owner"

_SPACE = re.compile(r"\s+")


@dataclass(frozen=True)
class Subject:
    """Whose personal memory a read or write uses (ADR 0006).

    ``OWNER`` (no reference) is every existing row and is what every caller
    gets unless it names someone else. A household member is an opaque
    ``ref``. ``NO_PERSONAL`` selects nothing and refuses every write: an
    unknown or ambiguous voice never touches anybody's personal memory.
    ``EVERYONE`` reads every row, for backup and the owner's own review; it
    never writes.
    """

    ref: str | None = None
    personal: bool = True
    everyone: bool = False

    @classmethod
    def member(cls, ref: str) -> Subject:
        if not ref or len(ref) > SUBJECT_REF_MAX:
            raise ValueError(f"a subject reference is 1 to {SUBJECT_REF_MAX} characters")
        if ref == OWNER_REF:
            raise ValueError("'owner' is reserved for the owner's own memory")
        return cls(ref=ref)

    @classmethod
    def of(cls, ref: str | None) -> Subject:
        """The subject a stored reference names: none or the owner's reserved one is the owner."""
        return OWNER if not ref or ref == OWNER_REF else cls.member(ref)

    @property
    def history_tag(self) -> str | None:
        """Whose prompt-history turns these are: ``None`` for the owner, the
        member's reference, or one shared tag for every unknown speaker."""
        if not self.personal:
            return UNKNOWN_SPEAKER_TAG
        return self.ref

    def sql(self, column: str = "m.subject_ref") -> tuple[str, list[str]]:
        """The one selection rule: ``(where clause, args)`` for this subject."""
        if not self.personal:
            return "0", []
        if self.everyone:
            return "1", []
        if self.ref is None:
            return f"{column} IS NULL", []
        return f"{column} = ?", [self.ref]


#: Not a valid member reference (those are opaque ``subj_`` ids), so it never collides.
UNKNOWN_SPEAKER_TAG = "~unknown"

OWNER = Subject()
NO_PERSONAL = Subject(personal=False)
EVERYONE = Subject(everyone=True)

_TURN_SUBJECT: ContextVar[Subject] = ContextVar("vault_turn_subject", default=OWNER)


def turn_subject() -> Subject:
    """Whose personal memory the running turn uses; the owner when nothing says otherwise."""
    return _TURN_SUBJECT.get()


def resolve_subject(subject: Subject | None) -> Subject:
    """An explicit subject wins; otherwise the running turn's."""
    return _TURN_SUBJECT.get() if subject is None else subject


@contextmanager
def for_turn(subject: Subject) -> Iterator[None]:
    """Run a turn as ``subject``: every vault read and write in it (and in tasks
    and ``asyncio.to_thread`` calls it starts) follows it. A bare thread does
    not inherit it and stays the owner, so pass ``subject=`` there explicitly.
    """
    if subject.everyone:
        raise ValueError("a turn cannot read everyone's memory")
    token = _TURN_SUBJECT.set(subject)
    try:
        yield
    finally:
        _TURN_SUBJECT.reset(token)


def normalize_text(text: str) -> str:
    """One canonical spelling of a memory sentence, for duplicate detection."""
    folded = unicodedata.normalize("NFKC", text).casefold()
    folded = _SPACE.sub(" ", folded).strip()
    return folded.rstrip(" .!")


def content_hash(kind: str, text: str) -> str:
    """Stable id of what a memory says, independent of when it was said."""
    digest = hashlib.sha256(f"{kind}\n{normalize_text(text)}".encode()).hexdigest()
    return f"sha256:{digest}"


@dataclass(frozen=True)
class Memory:
    """One atomic memory: a single sentence about the user or their world."""

    id: str
    content_hash: str
    kind: str
    text: str
    recorded_at: str
    origin: str
    entities: tuple[str, ...] = ()
    scope: str = "global"
    valid_from: str | None = None
    valid_to: str | None = None
    expired_at: str | None = None
    supersedes_id: str | None = None
    source: dict[str, Any] = field(default_factory=dict)
    confidence: float = 1.0
    sensitivity: str = "normal"
    pinned: bool = False
    use_count: int = 0
    last_used_at: str | None = None
    #: When a plan, deadline or appointment falls due (ISO date or time).
    due_at: str | None = None
    #: Whose memory this is: ``None`` for the owner, else a member's opaque reference.
    subject_ref: str | None = None

    def is_current(self, now: str) -> bool:
        """True while the memory is neither replaced nor past its end date."""
        if self.expired_at is not None:
            return False
        return self.valid_to is None or self.valid_to > now

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["entities"] = list(self.entities)
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Memory:
        known = {f for f in cls.__dataclass_fields__}
        values = {k: v for k, v in data.items() if k in known}
        values["entities"] = tuple(values.get("entities") or ())
        values["pinned"] = bool(values.get("pinned", False))
        values["source"] = dict(values.get("source") or {})
        return cls(**values)

    def source_json(self) -> str:
        return json.dumps(self.source, ensure_ascii=False, sort_keys=True)


def places(source: dict[str, Any]) -> set[str]:
    """Where the message a memory was learned from was said, as keys. Not what it said."""
    session = str(source.get("session_id") or "")
    found = (source.get(key) for key in ("message_seq", "turn_id"))
    return {f"{session}#{place}" for place in found if session and place}


@dataclass(frozen=True)
class WriteResult:
    """What a write did.

    ``action`` is one of ``added``, ``existing`` (the same memory was already
    current), ``superseded``, ``refused`` (it looked like a secret, or it is on
    a private topic nobody asked to keep) or ``blocked`` (the user had told the
    assistant to forget it).
    """

    action: str
    memory: Memory | None = None
    reason: str = ""
    #: True when an ``existing`` memory was newly pinned by this write.
    pinned_changed: bool = False
    #: True when an ``existing`` memory was newly marked sensitive by this write.
    now_sensitive: bool = False


@dataclass(frozen=True)
class Erased:
    """What a forget took away, for the short undo (``MemoryVault.restore``)."""

    memories: list[Memory] = field(default_factory=list)
    #: The ``source`` of the memories that stayed but quoted a forgotten one.
    quotes: dict[str, str] = field(default_factory=dict)
    #: Waiting conversation summaries (``vault.episodes.forget``).
    summaries: list[tuple[dict[str, Any], bool]] = field(default_factory=list)


@dataclass(frozen=True)
class SearchHit:
    memory: Memory
    score: float

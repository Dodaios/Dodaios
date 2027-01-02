"""The one shape every entry of the learning book has, whatever loop it comes from.

``what``      one sentence in the loop's own words ("" when the loop keeps none;
              the page then words it from ``facts``);
``source``    the loop, the section of the app that shows it in full, the id the
              loop knows it by, and the evidence it rests on;
``expected``  what it was expected to do, as facts the page words;
``observed``  what was seen so far, in counts; ``measured`` is False when nothing
              counted it yet ("not measured");
``at_ms``     when it was learned or went into effect;
``state``     one of :data:`STATES`;
``ended_ms``  when an entry that is no longer in effect ended (taken back,
              archived, replaced), as the loop recorded it; ``None`` while it
              is in effect, and where the loop keeps no time;
``ended_by``  who ended it, where the loop records that: :data:`BY_ASSISTANT`,
              :data:`BY_PERSON`, or "" when the loop does not say;
``actions``   the loop's own routes for "Take back" and "Lock", where it has them.

Sentences for the person are not built here: the page words numbers and names in
the person's language, as the loops' own pages do.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Final

#: Learned on the fast clock (notes, lessons, checks, memories) and changed on the
#: slow one (parameters, rules, skills, routines, policies). Never mixed.
LEARNED: Final = "learned"
CHANGED: Final = "changed"
TRACKS: Final[tuple[str, ...]] = (LEARNED, CHANGED)

ON_TRIAL: Final = "on_trial"
IN_EFFECT: Final = "in_effect"
TAKEN_BACK: Final = "taken_back"
ARCHIVED: Final = "archived"
LOCKED: Final = "locked"
STATES: Final[tuple[str, ...]] = (ON_TRIAL, IN_EFFECT, TAKEN_BACK, ARCHIVED, LOCKED)
#: States of an entry that is no longer in effect: only these carry ``ended_ms``.
ENDED: Final[frozenset[str]] = frozenset({TAKEN_BACK, ARCHIVED})

#: Who ended an entry, where the loop records it.
BY_ASSISTANT: Final = "assistant"
BY_PERSON: Final = "person"

#: What a loop is doing, as the head of the page says it.
RUNNING: Final = "running"
PAUSED: Final = "paused"
STOPPED: Final = "stopped"


@dataclass(slots=True)
class LoopRead:
    """What one loop gave: its state, its one button, and its entries."""

    state: str = RUNNING
    #: Why it is in that state, as a word the page has a sentence for ("" for none).
    reason: str = ""
    #: The loop's own one button as a request, or ``None`` where the loop has none.
    control: dict[str, Any] | None = None
    entries: list[dict[str, Any]] = field(default_factory=list)


def as_int(value: Any) -> int:
    """A count or a time from a loop's row; 0 for anything that is not a number."""
    if isinstance(value, bool):
        return 0
    if isinstance(value, int | float):
        return int(value)
    return 0


def text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def call(method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    """A loop's own route, as the page calls it."""
    return {"method": method, "path": path, "body": body}


def post(path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    return call("POST", path, body)


def entry(
    *,
    loop: str,
    section: str,
    ref: str,
    track: str,
    kind: str,
    what: str,
    at_ms: int,
    state: str,
    evidence: str = "",
    evidence_count: int | None = None,
    expected: dict[str, Any] | None = None,
    observed: dict[str, Any] | None = None,
    take_back: dict[str, Any] | None = None,
    lock: dict[str, Any] | None = None,
    facts: dict[str, Any] | None = None,
    ended_ms: int | None = None,
    ended_by: str = "",
) -> dict[str, Any]:
    ended = state in ENDED
    return {
        "id": f"{loop}:{ref}",
        "loop": loop,
        "track": track,
        "kind": kind,
        "what": what,
        "source": {
            "loop": loop,
            "section": section,
            "ref": ref,
            "evidence": evidence,
            "count": evidence_count,
        },
        "expected": expected,
        "observed": observed if observed is not None else {"measured": False},
        "at_ms": at_ms,
        "state": state,
        # An entry in effect has not ended, whatever time a loop's row carries.
        "ended_ms": ended_ms if ended and ended_ms else None,
        "ended_by": ended_by if ended else "",
        "actions": {"take_back": take_back, "lock": lock},
        "facts": facts or {},
    }

"""Each loop's own read, mapped to the book's one entry shape.

Every function takes what the loop's existing read path returns (the rows of
``GET /api/soul``'s "Recently learned", the answer of ``GET /api/self-build``
and of ``GET /api/self-improvement``, the lessons and checks of ``folio.db``)
and returns a :class:`LoopRead`. A row is read defensively: a field another
version adds is ignored, a missing one reads as empty, and a row that is not a
mapping is skipped, so a loop that grows never takes the page down.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any, Final

from dodaios.self_change.registry import MIRROR_PREFIX, OWNER

from .entries import (
    ARCHIVED,
    CHANGED,
    IN_EFFECT,
    LEARNED,
    LOCKED,
    ON_TRIAL,
    PAUSED,
    RUNNING,
    STOPPED,
    TAKEN_BACK,
    LoopRead,
    as_int,
    entry,
    post,
    text,
)

MEMORY: Final = "memory"
SELF_BUILD: Final = "self_build"
SELF_IMPROVEMENT: Final = "self_improvement"
FOLIO: Final = "folio"

#: The section of the app that shows a loop in full (ids of ``store/events.ts``).
SECTIONS: Final[dict[str, str]] = {
    MEMORY: "agent-instructions",
    SELF_BUILD: "self-build",
    SELF_IMPROVEMENT: "self-improvement",
    FOLIO: "folio",
}

#: Who writes a self-built artefact into the self-change registry. Those rows
#: repeat a build of the self-build ledger, which is where the book reads them.
_MIRROR_AUTHOR: Final = "self-build"
_MIRROR_PREFIX: Final = MIRROR_PREFIX
#: The person's own changes are not something the assistant learned.
_OWNER: Final = OWNER


def _rows(value: Any) -> Iterable[Mapping[str, Any]]:
    if not isinstance(value, list | tuple):
        return ()
    return (row for row in value if isinstance(row, Mapping))


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _stamp_ms(stamp: Any) -> int:
    """An ISO time of the learning ledger or the vault as milliseconds; 0 when unreadable."""
    try:
        return int(datetime.fromisoformat(str(stamp)).timestamp() * 1000)
    except (TypeError, ValueError):  # a line without a readable time sorts last
        return 0


# ------------------------------------------------------------------ memory


def memory(found: Mapping[str, Any]) -> LoopRead:
    """The learning notebook and the memory vault: what a reviewed conversation left.

    ``found`` holds ``running`` and ``activity``, the lines of "Recently learned"
    (``dodaios.ui.web.soul_routes``, ``dodaios.memory.vault.pages.activity``). The
    loop has no stop of its own, so the head shows its state without a button.
    """
    out = LoopRead(state=RUNNING if found.get("running") else STOPPED)
    for row in _rows(found.get("activity")):
        words = text(row.get("text"))
        if not words:
            continue
        stamp, operation = str(row.get("ts") or ""), text(row.get("operation"))
        target = text(row.get("target")) or "memory"
        digest = hashlib.sha256(f"{stamp}|{operation}|{words}".encode()).hexdigest()[:16]
        out.entries.append(
            entry(
                loop=MEMORY,
                section=SECTIONS[MEMORY],
                ref=digest,
                track=LEARNED,
                # SOUL.md holds notes about itself; the other two pages hold memories.
                kind="note" if target == "soul" else "memory",
                what=words,
                at_ms=_stamp_ms(stamp),
                # A line that ended a memory closed it; the vault keeps the closed version.
                state=ARCHIVED if operation == "remove" else IN_EFFECT,
                evidence=text(row.get("evidence")),
                expected={"kind": "remembered", "target": target},
                facts={"operation": operation, "target": target, "via": text(row.get("source"))},
            )
        )
    return out


# ------------------------------------------------------------------ built for you

#: A build's state as the book says it. A build that is still being made or
#: checked, or that never went live, changed nothing and is not listed.
_BUILD_STATES: Final[dict[str, str]] = {
    "trial": ON_TRIAL,
    "kept": IN_EFFECT,
    "archived": ARCHIVED,
    "undone": TAKEN_BACK,
}
_BUILD_LIVE: Final[frozenset[str]] = frozenset({"trial", "kept"})


def _build_take_back(native: str, row: Mapping[str, Any]) -> bool:
    """Whether "Built for you" offers Undo for a listed build.

    The same rule as ``canUndo`` in ``views/selfBuild/BuildActions.tsx``: a build
    on trial or kept, and an archived one that made something (its artefact has
    a type), which ``self_build.undo`` still removes.
    """
    if native in _BUILD_LIVE:
        return bool(row.get("undoable", True))
    return native == "archived" and bool(_mapping(row.get("artefact")).get("type"))


def self_build(found: Mapping[str, Any]) -> LoopRead:
    """The self-build ledger: ``{"builds", "status"}`` as ``GET /api/self-build`` answers."""
    status = _mapping(found.get("status"))
    paused = bool(status.get("paused"))
    out = LoopRead(
        state=PAUSED if paused else RUNNING,
        reason="" if paused or not status.get("silent") else "quiet_start",
        control=post("/api/self-build/pause", {"paused": not paused}),
    )
    for row in _rows(found.get("builds")):
        build_id, native = text(row.get("id")), text(row.get("state"))
        state = _BUILD_STATES.get(native)
        if not build_id or state is None:
            continue
        outcomes = {
            str(name): as_int(count) for name, count in _mapping(row.get("outcomes")).items()
        }
        uses = as_int(row.get("uses"))
        evidence = row.get("evidence")
        out.entries.append(
            entry(
                loop=SELF_BUILD,
                section=SECTIONS[SELF_BUILD],
                ref=build_id,
                track=CHANGED,
                kind=text(row.get("kind")) or "skill",
                what=text(row.get("title")),
                at_ms=as_int(row.get("trial_started_ms")) or as_int(row.get("created_ms")),
                state=state,
                evidence_count=len(evidence) if isinstance(evidence, list | tuple) else None,
                # The build case is the loop's own text: need, expected value, how it is checked.
                expected={"kind": "case", "text": text(row.get("case"))},
                observed={"measured": uses > 0, "kind": "uses", "uses": uses, "outcomes": outcomes},
                take_back=(
                    post(f"/api/self-build/{build_id}/undo")
                    if _build_take_back(native, row)
                    else None
                ),
                facts={"state": native},
            )
        )
    return out


# ------------------------------------------------------------------ self-improvement

_CHANGE_STATES: Final[dict[str, str]] = {"trial": ON_TRIAL, "live": IN_EFFECT}


def _mirrored(row: Mapping[str, Any]) -> bool:
    return row.get("author") == _MIRROR_AUTHOR or str(row.get("target") or "").startswith(
        _MIRROR_PREFIX
    )


def _lock_action(row: Mapping[str, Any], readable: bool) -> dict[str, Any] | None:
    """The lock route of a change, or the unlock route while it is locked."""
    if not row.get("lockable") or not readable:
        return None  # nothing can be locked while the record of locks cannot be read
    locked = bool(row.get("locked"))
    path = "/api/self-improvement/locks/remove" if locked else "/api/self-improvement/locks"
    body = {"surface": text(row.get("surface")), "target": str(row.get("target") or "")}
    return {**post(path, body), "locked": locked}


def _change_kind(row: Mapping[str, Any]) -> str:
    surface = text(row.get("surface")) or "parameter"
    return "note" if surface == "lesson" else surface


def _measurement(found: Any) -> dict[str, Any] | None:
    """One stored measurement as counts, or ``None`` when there is none."""
    if not isinstance(found, Mapping):
        return None
    return {
        "verdict": text(found.get("verdict")),
        "n": as_int(found.get("n")),
        "diff": found.get("diff"),
        "low": found.get("low"),
        "high": found.get("high"),
    }


def _observed(row: Mapping[str, Any]) -> dict[str, Any]:
    """What was seen after a change went in: the second measurement, or a note's track."""
    check = _measurement(row.get("last_check"))
    if check is not None:
        return {"measured": True, "kind": "check", **check}
    track = row.get("track")
    if isinstance(track, Mapping) and as_int(track.get("shown")) > 0:
        return {
            "measured": True,
            "kind": "track",
            "shown": as_int(track.get("shown")),
            "shown_through": track.get("shown_through"),
            "min_requests": as_int(track.get("min_requests")),
        }
    return {"measured": False}


def _in_effect(row: Mapping[str, Any], *, undo: bool, locks_readable: bool) -> dict[str, Any]:
    change_id, native = text(row.get("id")), text(row.get("state"))
    admitted = _measurement(row.get("admitted"))
    state = _CHANGE_STATES.get(native, IN_EFFECT)
    return entry(
        loop=SELF_IMPROVEMENT,
        section=SECTIONS[SELF_IMPROVEMENT],
        ref=change_id,
        track=CHANGED,
        kind=_change_kind(row),
        what=text(row.get("text")) or text(row.get("doc")),
        at_ms=as_int(row.get("since_ms")),
        state=LOCKED if row.get("locked") else state,
        evidence=text(row.get("reason")),
        evidence_count=admitted["n"] if admitted else None,
        # The measurement that let it in is what it was expected to keep doing.
        expected={"kind": "admitted", **admitted} if admitted else None,
        observed=_observed(row),
        take_back=post(f"/api/self-improvement/changes/{change_id}/undo") if undo else None,
        lock=_lock_action(row, locks_readable),
        # The page words a change with the Self-improvement page's own helpers.
        facts={"state": native, "change": dict(row)},
    )


def _reverted(row: Mapping[str, Any]) -> dict[str, Any]:
    return entry(
        loop=SELF_IMPROVEMENT,
        section=SECTIONS[SELF_IMPROVEMENT],
        ref=text(row.get("id")),
        track=CHANGED,
        kind=_change_kind(row),
        what="",
        # When it went into effect, as a change in effect is dated (the overview's
        # ``since_ms``): taking a change back never moves its row in time.
        at_ms=as_int(row.get("applied_ms")) or as_int(row.get("created_ms")),
        state=TAKEN_BACK,
        evidence=text(row.get("reason")),
        facts={
            "state": "reverted",
            "taken_back_ms": as_int(row.get("updated_ms")),
            "change": {
                "id": text(row.get("id")),
                "surface": text(row.get("surface")),
                "target": str(row.get("target") or ""),
                "state": "reverted",
            },
        },
    )


def self_improvement(found: Mapping[str, Any]) -> LoopRead:
    """The self-change registry, read as the Self-improvement page reads it.

    ``found["overview"]`` is the answer of ``GET /api/self-improvement``
    (``dodaios.rsi.overview.build``): what is in effect and what is on trial.
    ``found["changes"]`` are the registry's own rows (``SelfChangeRegistry.list``),
    read only for what was taken back, which the overview no longer lists.
    """
    overview = _mapping(found.get("overview"))
    status = _mapping(overview.get("status"))
    paused, readonly = bool(status.get("paused")), bool(status.get("readonly"))
    locks_readable = status.get("locks_readable") is not False
    out = LoopRead(
        # The loop's own page calls its stop "stopped", not "paused".
        state=STOPPED if paused else RUNNING,
        reason="readonly" if readonly else "",
        control=(None if readonly else post("/api/self-improvement/pause", {"paused": not paused})),
    )
    seen: set[str] = set()
    for key, undo in (("stack", True), ("candidates", False)):
        for row in _rows(overview.get(key)):
            change_id = text(row.get("id"))
            # A candidate that waits for its measurement is not in effect: it changed nothing.
            if not change_id or change_id in seen or _mirrored(row):
                continue
            if text(row.get("state")) not in _CHANGE_STATES:
                continue
            seen.add(change_id)
            out.entries.append(_in_effect(row, undo=undo, locks_readable=locks_readable))
    for row in _rows(found.get("changes")):
        change_id = text(row.get("id"))
        if not change_id or change_id in seen or _mirrored(row):
            continue
        if text(row.get("state")) != "reverted" or row.get("author") == _OWNER:
            continue
        seen.add(change_id)
        out.entries.append(_reverted(row))
    return out


# ------------------------------------------------------------------ ideas & implementation


def folio(found: Mapping[str, Any]) -> LoopRead:
    """Folio's lessons and checks from ``folio.db`` (``FolioStore.lessons``, ``.checks``).

    Read from the store, never through the page's own overview: that one starts
    reading the person's projects on the first visit, and opening the book is not
    a visit to Folio (docs/folio.md, "Nothing runs before the first visit").
    """
    paused = bool(found.get("paused"))
    if found.get("first_visit"):
        out = LoopRead(state=STOPPED, reason="first_visit")
    else:
        out = LoopRead(
            state=PAUSED if paused else RUNNING,
            control=post("/api/folio/pause", {"paused": not paused}),
        )
    names = _mapping(found.get("projects"))
    section = SECTIONS[FOLIO]
    for row in _rows(found.get("lessons")):
        words, project = text(row.get("text")), text(row.get("project"))
        if not words:
            continue
        out.entries.append(
            entry(
                loop=FOLIO,
                section=section,
                ref=f"lesson:{row.get('id')}",
                track=LEARNED,
                kind="lesson",
                what=words,
                at_ms=as_int(row.get("ts_ms")),
                # An archived lesson is never handed to a coding agent again (#2350).
                state=ARCHIVED if row.get("state") == "archived" else IN_EFFECT,
                # A lesson is handed to the coding agent when a later task shares its words.
                expected={"kind": "recalled"},
                facts={"project": project, "project_name": text(names.get(project)) or project},
            )
        )
    for row in _rows(found.get("checks")):
        project = text(row.get("project"))
        passes, fails = as_int(row.get("passes")), as_int(row.get("fails"))
        out.entries.append(
            entry(
                loop=FOLIO,
                section=section,
                ref=f"check:{row.get('id')}",
                track=LEARNED,
                kind="check",
                what=text(row.get("title")) or text(row.get("command")),
                at_ms=as_int(row.get("created_ms")),
                state=ARCHIVED if row.get("state") == "archived" else IN_EFFECT,
                expected={"kind": "check", "trigger": text(row.get("trigger"))},
                observed={
                    "measured": passes + fails > 0,
                    "kind": "runs",
                    "passes": passes,
                    "runs": passes + fails,
                },
                facts={
                    "project": project,
                    "project_name": text(names.get(project)) or project,
                    "command": text(row.get("command")),
                },
            )
        )
    return out

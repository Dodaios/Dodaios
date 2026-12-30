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
from dodaios.society.notebook import identity

from .entries import (
    ARCHIVED,
    BY_ASSISTANT,
    BY_PERSON,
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
    call,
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

#: A note the assistant wrote for itself after a tool failed: a how-to in the
#: memory vault (``memory.vault.lessons.HOW_TO``). The self-change registry keeps
#: an entry for each, its ref the memory's id after this prefix
#: (``rsi.adopt.PREFIX``), and closes that entry, as this actor
#: (``rsi.adopt.AUTHOR``), when its sync finds the note gone from the memory.
#: Named here, not imported, so the book adds nothing to the app's start;
#: ``test_learning_book.py`` pins them to the loops' own.
_HOW_TO: Final = "how_to"
_NOTE_PREFIX: Final = "lesson:"
_NOTE_SYNC: Final = "memory-learner"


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

#: The memory's own switch, "Pause learning" on the Memory page
#: (``PUT /api/memory/vault/pause``): ``{}`` resumes, and ``{"forever": true}``
#: pauses until the person resumes, as Pause does for the other loops.
_MEMORY_PAUSE: Final = "/api/memory/vault/pause"

#: The learning ledger's lines that change an entry (a ``review`` line is a model call).
_NOTEBOOK_OPERATIONS: Final[frozenset[str]] = frozenset({"add", "replace", "remove"})


def _memory_head(found: Mapping[str, Any]) -> LoopRead:
    """The memory's state and its one button: the vault's pause, while learning runs."""
    if not found.get("running"):
        # Learning is switched off in the settings; that switch is its stop.
        return LoopRead(state=STOPPED)
    paused = found.get("paused")
    if paused is None:
        # Without the memory vault there is no pause: learning runs until it is switched off.
        return LoopRead(state=RUNNING)
    if paused:
        return LoopRead(state=PAUSED, control=call("PUT", _MEMORY_PAUSE, {}))
    return LoopRead(state=RUNNING, control=call("PUT", _MEMORY_PAUSE, {"forever": True}))


def _notebook_versions(lines: Any) -> list[dict[str, Any]]:
    """The learning ledger's lines as versions of notebook entries, each version once.

    A line is one change of one entry (``add``, ``replace``, ``remove``), and an
    entry keeps its id across a replace; an added entry's id is its text's
    :func:`~dodaios.society.notebook.identity`, the id the notebook gives it. That
    id is the same in every notebook, so an entry is known by its notebook and
    its id: the same words in USER.md and MEMORY.md are two entries. Read oldest
    first, an add opens a version, and a later replace or remove of the same
    entry ends it; a replace opens the next one. A version added before the
    lines read is known from its end alone and dated there.
    """
    versions: list[dict[str, Any]] = []
    current: dict[tuple[str, str], dict[str, Any]] = {}
    for line in reversed(list(_rows(lines))):  # the ledger is read newest first
        operation = text(line.get("operation"))
        if operation not in _NOTEBOOK_OPERATIONS:
            continue
        stamp = _stamp_ms(line.get("ts"))
        before, after = text(line.get("before")), text(line.get("after"))
        target = text(line.get("target")) or "memory"
        if operation == "add":
            key = (target, identity(after))
        else:
            key = (target, text(line.get("entry_id")) or identity(before))
        common = {"key": key, "target": target}
        if operation != "add":
            ended = current.pop(key, None)
            if ended is None and before:
                ended = {**common, "text": before, "at_ms": stamp, "evidence": ""}
                versions.append(ended)
            if ended is not None:
                ended["ended_ms"] = stamp
        if operation == "remove" or not after or key in current:
            continue  # nothing new was written, or an add repeats an entry already there
        version = {
            **common,
            "text": after,
            "at_ms": stamp,
            "evidence": text(line.get("evidence")),
            "via": text(line.get("source")),
            "ended_ms": None,
        }
        versions.append(version)
        current[key] = version
    return versions


def vault_memories(rows: Any) -> list[dict[str, Any]]:
    """The vault's memories as entries: one per row of ``learning_book_routes._vault_row``.

    Each version of a memory is one row with its state, so it is listed once, in
    effect while the vault holds it current, archived from when it ended.
    """
    section = SECTIONS[MEMORY]
    out: list[dict[str, Any]] = []
    for row in _rows(rows):
        ref, words = text(row.get("id")), text(row.get("text"))
        if not ref or not words:
            continue
        target = text(row.get("target")) or "memory"
        current = bool(row.get("current"))
        note = text(row.get("note"))
        out.append(
            entry(
                loop=MEMORY,
                section=section,
                ref=ref,
                track=LEARNED,
                # A how-to is a note the assistant wrote for itself after a tool failed.
                kind="note" if note == _HOW_TO else "memory",
                what=words,
                at_ms=_stamp_ms(row.get("recorded_at")),
                state=IN_EFFECT if current else ARCHIVED,
                # Why it was written, also once it ended: not why it ended.
                evidence=text(row.get("evidence")),
                expected={"kind": "remembered", "target": target},
                ended_ms=None if current else _stamp_ms(row.get("ended_at")),
                facts={
                    "target": target,
                    "via": text(row.get("via")),
                    "store": "vault",
                    "note": note,
                },
            )
        )
    return out


def memory(found: Mapping[str, Any]) -> LoopRead:
    """What reviewed conversations left: the memory vault's memories and the notebooks' entries.

    ``found`` holds ``running`` (the learning loop runs), ``paused`` (the vault's
    "Pause learning"; ``None`` without a vault), ``memories`` (one row per version
    of a vault memory with its state, ``learning_book_routes._vault_memories``,
    and every how-to in effect, ``_how_tos``) and ``ledger`` (the learning
    ledger's raw lines, newest first). Each memory or entry is listed once, in
    effect while it is current, archived from when it was ended or replaced.
    """
    out = _memory_head(found)
    section = SECTIONS[MEMORY]
    out.entries.extend(vault_memories(found.get("memories")))
    for version in _notebook_versions(found.get("ledger")):
        target, ended_ms = version["target"], version["ended_ms"]
        notebook, entry_id = version["key"]
        digest = f"{notebook}|{entry_id}|{version['at_ms']}|{version['text']}"
        out.entries.append(
            entry(
                loop=MEMORY,
                section=section,
                ref=hashlib.sha256(digest.encode()).hexdigest()[:16],
                track=LEARNED,
                # SOUL.md holds notes about itself; the other two notebooks hold memories.
                kind="note" if target == "soul" else "memory",
                what=version["text"],
                at_ms=version["at_ms"],
                state=IN_EFFECT if ended_ms is None else ARCHIVED,
                evidence=version["evidence"],
                expected={"kind": "remembered", "target": target},
                ended_ms=ended_ms,
                facts={"target": target, "via": version.get("via", ""), "store": "notebook"},
            )
        )
    return out


# ------------------------------------------------------------------ built for you

#: A build's state as the book says it. A build that is still being made or
#: checked, or that never went live, changed nothing and is not listed: an
#: archived or undone build is listed only when its trial had started
#: (``trial_started_ms``), the rule of ``BuildLedger.count_since(built_only=True)``.
_BUILD_STATES: Final[dict[str, str]] = {
    "trial": ON_TRIAL,
    "kept": IN_EFFECT,
    "archived": ARCHIVED,
    "undone": TAKEN_BACK,
}
_BUILD_LIVE: Final[frozenset[str]] = frozenset({"trial", "kept"})


def _went_live(native: str, row: Mapping[str, Any]) -> bool:
    """Whether a build was ever in effect: live now, or ended after its trial began.

    A proposal an older version left is archived when the app starts
    (``SelfBuild.retire_proposals``) and a build can be undone while it is still
    being made; neither ever went live.
    """
    return native in _BUILD_LIVE or as_int(row.get("trial_started_ms")) > 0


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
        if not build_id or state is None or not _went_live(native, row):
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
                # Its last move is the one that ended it; the ledger keeps no actor.
                ended_ms=as_int(row.get("updated_ms")) or None,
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


def _noted(row: Mapping[str, Any]) -> str:
    """The id of the memory's entry for a note the registry keeps; "" for any other change.

    The registry's entry for a note the assistant wrote for itself holds no
    words, only the memory's id (its target, ``rsi.adopt``). The note is the
    memory's: it was written there, rides in prompts from there and ends there.
    """
    target = str(row.get("target") or "")
    if text(row.get("surface")) != "lesson" or not target.startswith(_NOTE_PREFIX):
        return ""
    found = target[len(_NOTE_PREFIX) :]
    return f"{MEMORY}:{found}" if found else ""


def _note_lend(row: Mapping[str, Any], *, undo: bool) -> dict[str, Any]:
    """What only the registry keeps about a note of the memory (``entries.lend``).

    While the note is in effect: Self-improvement's Undo, and the track of the
    requests it was shown in. Once the registry took it back: who did, when the
    person or the gate took it back there. The registry's sync that closes the
    entry of a note gone from the memory (``rsi.adopt.how_tos``) took nothing
    back: it only noted, at its next round, that the note had ended, by
    whoever ended it in the memory. The memory's own record says when.
    """
    if text(row.get("state")) != "reverted":
        change_id = text(row.get("id"))
        return {
            "take_back": post(f"/api/self-improvement/changes/{change_id}/undo") if undo else None,
            "observed": _observed(row),
        }
    actor = text(row.get("taken_back_by"))
    if not actor or actor == _NOTE_SYNC:
        return {}
    return {
        "ended_by": BY_PERSON if actor == _OWNER else BY_ASSISTANT,
        "ended_ms": as_int(row.get("taken_back_ms")) or None,
    }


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


def _change(
    row: Mapping[str, Any],
    *,
    state: str,
    take_back: dict[str, Any] | None = None,
    lock: dict[str, Any] | None = None,
    ended_ms: int | None = None,
    ended_by: str = "",
) -> dict[str, Any]:
    """One change as the Self-improvement page's own row describes it (``rsi.overview``).

    A change taken back is read in the same shape, so it keeps why it was made,
    what let it in and what its second measurement saw.
    """
    change_id, native = text(row.get("id")), text(row.get("state"))
    admitted = _measurement(row.get("admitted"))
    return entry(
        loop=SELF_IMPROVEMENT,
        section=SECTIONS[SELF_IMPROVEMENT],
        ref=change_id,
        track=CHANGED,
        kind=_change_kind(row),
        what=text(row.get("text")) or text(row.get("doc")),
        # When it went into effect (the overview's ``since_ms``): taking a change
        # back never moves its row in time.
        at_ms=as_int(row.get("since_ms")) or as_int(row.get("created_ms")),
        state=state,
        evidence=text(row.get("reason")),
        evidence_count=admitted["n"] if admitted else None,
        # The measurement that let it in is what it was expected to keep doing.
        expected={"kind": "admitted", **admitted} if admitted else None,
        observed=_observed(row),
        take_back=take_back,
        lock=lock,
        ended_ms=ended_ms,
        ended_by=ended_by,
        # The page words a change with the Self-improvement page's own helpers.
        facts={"state": native, "change": dict(row)},
    )


def _in_effect(row: Mapping[str, Any], *, undo: bool, locks_readable: bool) -> dict[str, Any]:
    change_id = text(row.get("id"))
    state = _CHANGE_STATES.get(text(row.get("state")), IN_EFFECT)
    return _change(
        row,
        state=LOCKED if row.get("locked") else state,
        take_back=post(f"/api/self-improvement/changes/{change_id}/undo") if undo else None,
        lock=_lock_action(row, locks_readable),
    )


def _reverted(row: Mapping[str, Any]) -> dict[str, Any]:
    """A change taken back, by the person or by the assistant (its gate, its trainer)."""
    actor = text(row.get("taken_back_by"))
    return _change(
        row,
        state=TAKEN_BACK,
        ended_ms=as_int(row.get("taken_back_ms")) or as_int(row.get("updated_ms")) or None,
        ended_by=(BY_PERSON if actor == _OWNER else BY_ASSISTANT) if actor else "",
    )


def self_improvement(found: Mapping[str, Any]) -> LoopRead:
    """The self-change registry, read as the Self-improvement page reads it.

    ``found["overview"]`` is the answer of ``GET /api/self-improvement``
    (``dodaios.rsi.overview.build``): what is in effect and what is on trial.
    ``found["taken_back"]`` are the changes taken back, which the overview no
    longer lists, in the overview's own row shape with ``taken_back_ms`` and
    ``taken_back_by`` (the registry's last move and its actor). The registry's
    entry for a note of the memory is not an entry here: what it keeps about the
    note is lent to the memory's row (:func:`_note_lend`).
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
            if noted := _noted(row):
                out.lends[noted] = _note_lend(row, undo=undo)
                continue  # listed once, as the memory's note
            out.entries.append(_in_effect(row, undo=undo, locks_readable=locks_readable))
    for row in _rows(found.get("taken_back")):
        change_id = text(row.get("id"))
        if not change_id or change_id in seen or _mirrored(row):
            continue
        if text(row.get("state")) != "reverted" or row.get("author") == _OWNER:
            continue
        seen.add(change_id)
        if noted := _noted(row):
            out.lends[noted] = _note_lend(row, undo=False)
            continue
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
                state=IN_EFFECT,
                # A lesson is handed to the coding agent when a later task shares its words.
                expected={"kind": "recalled"},
                facts={"project": project, "project_name": text(names.get(project)) or project},
            )
        )
    for row in _rows(found.get("checks")):
        if row.get("state") == "candidate":
            continue  # it judges nothing until a merged change passed it: nothing learned yet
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
                # In effect from the merge that kept it, not from when a run first named it;
                # one kept before Folio wrote that down is dated when it was noted.
                at_ms=as_int(row.get("kept_ms")) or as_int(row.get("created_ms")),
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

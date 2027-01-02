"""Prepare an isolated rehearsal for portal_wire.mjs --team or --follow.

Use --init with a new folder below the system temporary directory. The wire
check requests --advance once. Use --init --follow for a separate, four-seat
rehearsal in which --advance ends work and --resume starts a single new task.
This tool never starts a server, opens an application, or runs a coding agent.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import sqlite3
import stat
import sys
import tempfile
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).absolute().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from Tools import rehearsal  # noqa: E402
from station.control import Seats  # noqa: E402
from station.observation import StudioFeed  # noqa: E402

_DB = "agent_chat.db"
_MARK = "team-qa"
_FOLLOW = "follow-qa"
_IDLE = "follow-idle-qa"
_SHAPE = (
    (-1, "running", "testing"),
    (-1, "running", "delegating"),
    (1, "running", "building"),
    (2, "waiting", "waiting"),
    (-1, "running", "testing"),
    (1, "done", "done"),
)
_FOLLOW_SHAPE = (
    (-1, "running", "delegating"),
    (0, "running", "building"),
    (1, "waiting", "waiting"),
    (0, "done", "done"),
)


def _profile(folder: Path, *, new: bool) -> Path:
    path = folder.absolute()
    temp = Path(tempfile.gettempdir()).absolute()
    if not path.is_relative_to(temp):
        temp = temp.resolve(strict=True)
    if path == temp or ".." in path.parts or not path.is_relative_to(temp):
        raise ValueError("A fresh temporary profile is required")
    current = temp
    for part in (path.parent if new else path).relative_to(temp).parts:
        current /= part
        info = current.lstat()
        if (
            not stat.S_ISDIR(info.st_mode)
            or getattr(info, "st_file_attributes", 0) & 0x400
        ):
            raise ValueError("Linked profiles are not supported")
    # Windows commonly supplies an 8.3 spelling for TEMP. Use the actual root
    # in the generated rehearsal's lexical project names, without following a
    # user-supplied link at the requested destination.
    return temp.resolve(strict=True) / path.relative_to(temp)


def _bytes(path: Path, cap: int) -> bytes:
    info = path.lstat()
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_nlink != 1
        or getattr(info, "st_file_attributes", 0) & 0x400
        or not 0 < info.st_size <= cap
    ):
        raise ValueError("Invalid fixture file")
    with path.open("rb") as source:
        if not os.path.samestat(info, os.fstat(source.fileno())):
            raise ValueError("Replaced fixture file")
        data = source.read(cap + 1)
    if len(data) != info.st_size:
        raise ValueError("Modified fixture file")
    return data


def _signature(folder: Path, ident: str) -> str:
    if not re.fullmatch("[a-f0-9]{32}", ident) or _bytes(
        folder / "studio-qa", 32
    ) != ident.encode("ascii"):
        raise ValueError("Unrecognised rehearsal marker")
    for suffix in ("-journal", "-wal", "-shm"):
        try:
            (folder / (_DB + suffix)).lstat()
        except FileNotFoundError:
            continue  # The closed rehearsal database has no sidecars.
        raise ValueError("Unexpected rehearsal sidecar")
    return (
        ident + "\n" + hashlib.sha256(_bytes(folder / _DB, 8 * 1024 * 1024)).hexdigest()
    )


def _turn(db: sqlite3.Connection, first: str, *, next_turn: bool, follow=False) -> None:
    # Keep session zero's four events untouched for the shared rehearsal guard.
    prefix = first[:-1]
    sessions = dict(db.execute("SELECT session_id,updated_ms FROM agent_chat_sessions"))
    if set(sessions) != {prefix + str(i) for i in range(24)}:
        raise ValueError("Unexpected rehearsal sessions")
    if follow:
        # A separate, newly generated profile. Exclude all other sessions
        # from the visible roster so launch timing cannot affect the first shot.
        db.execute(
            "UPDATE agent_chat_sessions SET surface='chat' WHERE session_id<>?",
            (prefix + "1",),
        )
    elif not next_turn:
        # Leave two unrelated active desks around the group. Their project is
        # identical, so an accidental project-based grouping will fail the test.
        for i in range(3, 9):
            sid = prefix + str(i)
            rehearsal.event(
                db,
                sid,
                5,
                "tool_result",
                sessions[sid] + 1,
                call_id="check",
                is_error=False,
            )
            rehearsal.event(
                db, sid, 6, "turn_finished", sessions[sid] + 2, status="done"
            )
    sid = prefix + "1"
    seq = db.execute(
        "SELECT max(seq) FROM agent_chat_events WHERE session_id=?", (sid,)
    ).fetchone()[0]
    # A controlled timeline keeps desk order repeatable, even for a fresh
    # projection. Session zero stays first. Session two follows the nested desk.
    at = sessions[first] - (20 if next_turn else 40)
    runners = [
        db.execute(
            "SELECT json_extract(payload,'$.runner') FROM agent_chat_events WHERE session_id=? AND seq=1",
            (prefix + str(i),),
        ).fetchone()[0]
        for i in range(4)
    ]

    def emit(kind, **fields):
        nonlocal seq, at
        seq += 1
        at += 1
        rehearsal.event(db, sid, seq, kind, at, **fields)

    emit("turn_finished", status="done")
    # Reuse the runner's turn and delegate IDs. The new receipt alone must
    # release a camera anchored to the previous occupant's work.
    emit("turn_started", runner=runners[1])
    emit("subagent_started", agent_id="build", runner=runners[0])
    emit("subagent_started", agent_id="check", runner=runners[2])
    emit(
        "subagent_started", agent_id="curve", parent_agent_id="build", runner=runners[3]
    )
    emit("tool_call", agent_id="check", name="run_tests", call_id="verify")
    emit("tool_result", agent_id="check", call_id="verify", is_error=False)
    emit("subagent_finished", agent_id="check", status="done")
    emit(
        "tool_call",
        agent_id="curve",
        name="write_file",
        call_id="curve",
        input={
            "path": "coordinates.py",
            "content": "def offset(x, y):\n    return x + y\n",
        },
    )
    emit("tool_result", agent_id="curve", call_id="curve", is_error=False)
    emit("approval_required", agent_id="curve")
    if follow:
        emit(
            "tool_call",
            agent_id="build",
            name="write_file",
            call_id="assembly",
            input={
                "path": "assembly.py",
                "content": "def assemble(parts):\n    return tuple(parts)\n",
            },
        )
        emit("tool_result", agent_id="build", call_id="assembly", is_error=False)
    emit("tool_call", agent_id="build", call_id="build", name="run_build")


def _follow_transition(db: sqlite3.Connection, sid: str, resume: bool) -> None:
    visible = db.execute(
        "SELECT session_id FROM agent_chat_sessions WHERE surface='agent'"
    ).fetchall()
    seq, kind = db.execute(
        "SELECT seq,kind FROM agent_chat_events WHERE session_id=? ORDER BY seq DESC LIMIT 1",
        (sid,),
    ).fetchone()
    if visible != [(sid,)] or kind != ("turn_finished" if resume else "tool_call"):
        raise ValueError("Unexpected follow stage")

    def emit(event, **fields):
        nonlocal seq
        seq += 1
        rehearsal.event(db, sid, seq, event, **fields)

    if resume:
        emit("turn_started", runner="api")
        emit("tool_call", call_id="solo", name="run_tests")
    else:
        emit("approval_resolved", agent_id="curve")
        emit("subagent_finished", agent_id="curve", status="done")
        emit("tool_result", agent_id="build", call_id="build", is_error=False)
        emit("subagent_finished", agent_id="build", status="done")
        emit("turn_finished", status="done")


def verify(snapshot: dict, *, follow=False) -> list:
    rows = Seats().assign(snapshot)
    count, active, expected = (4, 3, _FOLLOW_SHAPE) if follow else (27, 5, _SHAPE)
    if (
        sum(bool(a) for a in rows) != count
        or sum(bool(a and a["active"]) for a in rows) != active
    ):
        raise ValueError("Create a fresh delegation rehearsal")
    for seat, (parent, state, activity) in enumerate(expected):
        actor = rows[seat]
        if (
            not actor
            or actor["parent_id"] != (rows[parent]["id"] if parent >= 0 else "")
            or actor["state"] != state
            or actor["activity"] != activity
            or actor["active"] != (state != "done")
        ):
            raise ValueError("Unexpected rehearsal seat or activity")
    return rows


def _seal(folder, name, ident):
    with (folder / name).open("x", encoding="ascii", newline="\n") as marker:
        marker.write(_signature(folder, ident))


def create(folder: Path, *, follow=False) -> None:
    folder = _profile(folder, new=True)
    rehearsal.create(folder, sealed=True)  # Single-file identity for all stages.
    db, first = rehearsal.open_test_profile(folder, sealed=True)
    with closing(db), db:
        _turn(db, first, next_turn=False, follow=follow)
    verify(StudioFeed(folder).roster(), follow=follow)
    _seal(folder, _FOLLOW if follow else _MARK, first[:-1])


def advance(folder: Path, ident: str, *, follow=False, resume=False) -> None:
    if resume and not follow:
        raise ValueError("Only a paused follow rehearsal can resume")
    folder = _profile(folder, new=False)
    name = _IDLE if resume else _FOLLOW if follow else _MARK
    seal = _bytes(folder / name, 97).decode("ascii")
    if seal != _signature(folder, ident):
        raise ValueError("A pristine delegation rehearsal is required")
    db, first = rehearsal.open_test_profile(folder, sealed=True)
    with closing(db), db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN IMMEDIATE")
        if first != ident + "0" or seal != _signature(folder, ident):
            raise ValueError("Modified rehearsal")
        if follow:
            _follow_transition(db, ident + "1", resume)
        else:
            _turn(db, first, next_turn=True)
    # The original seal is deliberately invalid after this one transaction.
    if follow and not resume:
        _seal(folder, _IDLE, ident)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--init", action="store_true")
    action.add_argument("--advance", action="store_true")
    action.add_argument("--resume", action="store_true")
    parser.add_argument("--follow", action="store_true")
    parser.add_argument("--profile", required=True, type=Path)
    parser.add_argument("--marker")
    args = parser.parse_args(argv)
    try:
        if args.init:
            create(args.profile, follow=args.follow)
            print(
                "Follow rehearsal ready."
                if args.follow
                else "Delegation rehearsal ready. Select desk 04."
            )
        elif args.marker:
            advance(args.profile, args.marker, follow=args.follow, resume=args.resume)
            print("Rehearsal stage advanced.")
        else:
            parser.error("Advancing a rehearsal requires the bound --marker")
    except (OSError, sqlite3.Error, ValueError):
        parser.error(
            "Use a new, unchanged delegation profile below the temporary directory"
        )


if __name__ == "__main__":
    main()

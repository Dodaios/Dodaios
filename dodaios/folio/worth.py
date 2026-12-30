"""Was it worth it? One question a week about one finished piece of work, answered with a tap.

Learnable is not the same as worthwhile, and only the person can say which results
were worth the effort. Their attention is scarce, so Folio asks rarely, and about the
piece of work whose answer it is least sure of. All of it is counting; no model is
asked.

* **The projects Folio looks after** (:func:`looked_after`): the ones the page shows,
  switched on or active and not gone, a blocked one included. One set serves the pass
  that asks and the page that shows, so a review that keeps the question from being
  asked also keeps it from being shown, and the other way round.
* **What can be asked about** (:func:`candidates`): a goal of a project Folio looks
  after that ended ``met`` or ``met_at_a_cost``, and a run that was merged, in the last
  :data:`PERIOD_MS`. Each is asked about once and never again. The pass reads runs and
  goals only from that period, and the questions asked so far (at most one a week), so
  its cost follows what changed, never the history.
* **Which one** (:func:`choose`): every candidate belongs to a *topic* in its project:
  its kind of goal (``goal:level``) or its cell (``cell:scout/fix/1``). The topic with
  the fewest answers so far comes first; among those, the one whose answers are most
  evenly split; then the newest piece of work.
* **When** (:func:`step`): at most one question in :data:`WEEK_MS`, counted from the
  moment the last one was asked, answered or not; never while the switch is off; never
  while a run of a project Folio looks after waits for the person's review, and an open
  question is not shown then either (:func:`shown`). A run of a project switched off,
  gone or no longer active holds nothing back: the page shows that project no more, so
  the person could neither see nor decide it. Nothing is spoken and no notice is sent:
  the question is an ordinary row of the page's "Needs you".
* **Unanswered**: a question disappears after :data:`OPEN_MS`. That is no answer, not
  "no": it is counted nowhere.
* **The answer** (:func:`answer`): ``worth`` or ``not_worth``, and an optional sentence
  kept word for word. A refusal carries a code (:data:`REFUSALS`) the page words in the
  person's language.
* **What follows**: the counts per kind of goal and per cell go into the record
  (:func:`counts`). Two "not worth it" in a row on one kind of goal rest that kind in
  its project for :data:`REST_MS` (:func:`resting`): Folio opens no goal of that kind
  then (``goals.review``). A goal of that kind that is open stays open: its bet stands.
  A "worth it" on the kind ends the rest at once.
* **The switch** (:data:`META_ASKING`, :func:`set_asking`): off, nothing is asked and an
  open question ends unanswered. Nothing else changes: answers, counts and rests stay
  as they were.

What a goal or a cell is measured with is not touched: an answer only counts, and a
rest only keeps a kind of goal from opening.

The table ``worth`` lives in ``folio.db`` and belongs to this module, like the
capability map's tables: the store lends its connection and the table is created here.
A question, once asked, keeps what it asked, and once it ended (answered or not) it
stays as it ended; ``folio.db`` itself refuses either update.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import weakref
from collections.abc import Callable, Collection, Iterable, Sequence
from dataclasses import dataclass
from typing import Any, Final

from .store import FolioStore, Project, Proposal, Run, _loads

_DAY_MS: Final[int] = 86_400_000
#: Seven days: the most the person is asked, counted from the last question asked.
WEEK_MS: Final[int] = 7 * _DAY_MS
#: An unanswered question disappears after three days: long enough to be seen on the
#: visits of an ordinary week, short enough never to stand beside the next one.
OPEN_MS: Final[int] = 3 * _DAY_MS
#: What finished in the last fourteen days can be asked about: two weekly questions, so a
#: week in which no question could be shown (a run waited for review) loses nothing.
PERIOD_MS: Final[int] = 14 * _DAY_MS
#: How long a kind of goal rests after two "not worth it" in a row: four weekly
#: questions. Longer than a source rests (14 days), because the person said it twice.
REST_MS: Final[int] = 28 * _DAY_MS
#: "Not worth it" this many times in a row on a kind of goal rests it.
REST_AFTER: Final[int] = 2
#: Fewer answers on a topic than this, and the page and the API say it is too few to
#: say: the three a goal's prediction needs (``goals.PREDICT_FROM``).
ANSWERS_NEEDED: Final[int] = 3
#: The longest sentence the person may add. Kept word for word, so a longer one is
#: refused rather than cut. The route takes no longer one, and the page reads it from the
#: question (:func:`to_json`), so the three never disagree.
NOTE_CHARS: Final[int] = 1_000
#: The two answers.
ANSWERS: Final[tuple[str, ...]] = ("worth", "not_worth")
#: How the goals end that can be asked about: the target was reached.
ASKED_GOALS: Final[tuple[str, ...]] = ("met", "met_at_a_cost")
#: The goals of one project one look reads, the newest opened first.
GOALS_READ: Final[int] = 200
#: The switch, in ``meta``: ``"0"`` is off; anything else (and nothing) is on.
META_ASKING: Final[str] = "worth.asking"
#: Why an answer is refused, as the route sends it and the page words it.
REFUSALS: Final[tuple[str, ...]] = ("wrong_answer", "too_long", "no_question", "not_open")

_SCHEMA: Final[str] = """
CREATE TABLE IF NOT EXISTS worth (
    id          TEXT PRIMARY KEY,
    project     TEXT NOT NULL,
    about       TEXT NOT NULL,
    ref         TEXT NOT NULL,
    topic       TEXT NOT NULL,
    facts       TEXT NOT NULL DEFAULT '{}',
    finished_ms INTEGER NOT NULL,
    asked_ms    INTEGER NOT NULL,
    until_ms    INTEGER NOT NULL,
    state       TEXT NOT NULL DEFAULT 'open',
    answer      TEXT NOT NULL DEFAULT '',
    note        TEXT NOT NULL DEFAULT '',
    closed_ms   INTEGER NOT NULL DEFAULT 0,
    UNIQUE (about, ref)
);
CREATE INDEX IF NOT EXISTS worth_asked ON worth(asked_ms);
CREATE INDEX IF NOT EXISTS worth_project ON worth(project, state);
CREATE TRIGGER IF NOT EXISTS worth_keeps_its_question
BEFORE UPDATE OF id, project, about, ref, topic, facts, finished_ms, asked_ms, until_ms ON worth
BEGIN SELECT RAISE(ABORT, 'a question keeps what it asked'); END;
CREATE TRIGGER IF NOT EXISTS worth_keeps_its_end
BEFORE UPDATE ON worth WHEN OLD.state <> 'open'
BEGIN SELECT RAISE(ABORT, 'a question that ended stays as it ended'); END;
"""
_COLS: Final[str] = (
    "id, project, about, ref, topic, facts, finished_ms, asked_ms, until_ms, state, answer,"
    " note, closed_ms"
)
#: The stores whose connection already holds the table.
_READY: weakref.WeakSet[FolioStore] = weakref.WeakSet()


class Refused(ValueError):
    """An answer that cannot be taken. ``code`` (one of :data:`REFUSALS`) says why for the
    page, which words it in the person's language; the message says it in English."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class Candidate:
    """A finished piece of work that may be asked about."""

    project: str
    #: ``goal`` or ``run``.
    about: str
    #: The goal's or the run's id.
    ref: str
    #: What the answers are counted under: ``goal:<kind>`` or ``cell:<source>/<kind>/<level>``.
    topic: str
    #: What the page names it by: the goal's kind, subject, numbers and end, or the run's
    #: title and kind of work (its cell is the topic).
    facts: dict[str, Any]
    #: When the goal ended or the run was merged.
    finished_ms: int


@dataclass(slots=True)
class Question:
    """One question asked, and how it ended."""

    id: str
    project: str
    about: str
    ref: str
    topic: str
    facts: dict[str, Any]
    finished_ms: int
    asked_ms: int
    #: It disappears unanswered at this moment.
    until_ms: int
    #: ``open``, ``answered`` or ``unanswered``.
    state: str = "open"
    #: ``worth`` or ``not_worth`` once answered; ``""`` otherwise.
    answer: str = ""
    #: The person's sentence, word for word; ``""`` when they gave none.
    note: str = ""
    closed_ms: int = 0


def _db(store: FolioStore) -> tuple[sqlite3.Connection, threading.RLock]:
    conn, lock = store.database()
    if store not in _READY:
        with lock:
            conn.executescript(_SCHEMA)
        _READY.add(store)
    return conn, lock


def _question(row: Any) -> Question:
    return Question(
        id=str(row[0]),
        project=str(row[1]),
        about=str(row[2]),
        ref=str(row[3]),
        topic=str(row[4]),
        facts=_loads(row[5], {}),
        finished_ms=int(row[6]),
        asked_ms=int(row[7]),
        until_ms=int(row[8]),
        state=str(row[9]),
        answer=str(row[10]),
        note=str(row[11]),
        closed_ms=int(row[12]),
    )


def questions(
    store: FolioStore, project: str = "", *, states: Sequence[str] = ()
) -> list[Question]:
    """The questions asked, the newest first."""
    where: list[str] = []
    args: list[Any] = []
    if project:
        where.append("project = ?")
        args.append(project)
    if states:
        where.append(f"state IN ({', '.join('?' for _ in states)})")
        args.extend(states)
    clause = f" WHERE {' AND '.join(where)}" if where else ""
    conn, lock = _db(store)
    with lock:
        rows = conn.execute(
            f"SELECT {_COLS} FROM worth{clause} ORDER BY asked_ms DESC, id DESC",  # noqa: S608 - fixed columns, bound values
            args,
        ).fetchall()
    return [_question(row) for row in rows]


def question(store: FolioStore, question_id: str) -> Question | None:
    conn, lock = _db(store)
    with lock:
        row = conn.execute(
            f"SELECT {_COLS} FROM worth WHERE id = ?",  # noqa: S608 - fixed column list
            (question_id,),
        ).fetchone()
    return _question(row) if row else None


# ------------------------------------------------------------------ the switch


def asking(store: FolioStore) -> bool:
    """Is the question on? It is until the person switches it off."""
    return store.meta(META_ASKING, "1") != "0"


def set_asking(store: FolioStore, on: bool, now: int) -> bool:
    """The person's switch. Off ends an open question unanswered; nothing else changes.

    True when an open question ended. Both happen under the store's lock, as the pass's
    last look at the switch and its question do (:func:`_ask`).
    """
    _conn, lock = _db(store)
    with lock:
        store.set_meta(META_ASKING, "1" if on else "0")
        if on:
            return False
        return _close_open(store, now, only_due=False)


def _close_open(store: FolioStore, now: int, *, only_due: bool) -> bool:
    """End open questions unanswered: every one, or only those whose time is up."""
    conn, lock = _db(store)
    clause = " AND until_ms <= ?" if only_due else ""
    args: tuple[Any, ...] = (now, now) if only_due else (now,)
    with lock:
        done = conn.execute(
            "UPDATE worth SET state = 'unanswered', closed_ms = ?"  # noqa: S608 - fixed clause
            f" WHERE state = 'open'{clause}",
            args,
        )
        conn.commit()
    return bool(done.rowcount)


# ------------------------------------------------------------------ what can be asked


def looked_after(projects: Iterable[Project]) -> list[Project]:
    """The projects the question is about, and whose runs in review hold it back: those
    the page shows, switched on (or ``auto`` and active) and not gone.

    A blocked project counts: it keeps its tab, and its runs in review stay in the page's
    "Needs you". Folio's pass (:func:`step`) and the page (:func:`page`) both take this
    set; were they to differ, a question could be asked that the page never shows, and
    disappear unanswered.
    """
    return [project for project in projects if project.enabled]


def cell_topic(proposal: Proposal) -> str:
    """The topic of a run: its cell, ``cell:<source>/<kind>/<level>``."""
    return f"cell:{proposal.source}/{proposal.kind}/{proposal.level}"


def _asked(store: FolioStore, project: str) -> set[tuple[str, str]]:
    conn, lock = _db(store)
    with lock:
        rows = conn.execute("SELECT about, ref FROM worth WHERE project = ?", (project,)).fetchall()
    return {(str(row[0]), str(row[1])) for row in rows}


def candidates(
    store: FolioStore, project: str, runs: list[Run], proposals: list[Proposal], now: int
) -> list[Candidate]:
    """What finished in ``project`` in the last :data:`PERIOD_MS` and was never asked about:
    goals that reached their target, and merged runs."""
    since = now - PERIOD_MS
    asked = _asked(store, project)
    found: list[Candidate] = []
    for goal in store.goals(project, states=ASKED_GOALS, limit=GOALS_READ, settled_after=since):
        if ("goal", goal.id) in asked:
            continue
        facts = {
            "kind": goal.kind,
            "subject": goal.subject,
            "target": goal.target,
            "span": goal.span,
            "state": goal.state,
        }
        found.append(
            Candidate(project, "goal", goal.id, f"goal:{goal.kind}", facts, goal.settled_ms)
        )
    by_id = {p.id: p for p in proposals}
    for run in runs:
        proposal = by_id.get(run.proposal)
        if run.state != "merged" or run.updated_ms <= since or proposal is None:
            continue
        if ("run", run.id) in asked:
            continue
        facts = {"title": proposal.title, "kind": proposal.kind}
        found.append(Candidate(project, "run", run.id, cell_topic(proposal), facts, run.updated_ms))
    return found


def tally(store: FolioStore, project: str = "") -> dict[tuple[str, str], tuple[int, int]]:
    """The answers so far per ``(project, topic)``: ``(worth, not worth)``.

    Only answered questions count: one that disappeared unanswered is no answer.
    """
    counted: dict[tuple[str, str], tuple[int, int]] = {}
    for asked in questions(store, project, states=("answered",)):
        worth, not_worth = counted.get((asked.project, asked.topic), (0, 0))
        if asked.answer == "worth":
            worth += 1
        else:
            not_worth += 1
        counted[(asked.project, asked.topic)] = (worth, not_worth)
    return counted


def rank(candidate: Candidate, counted: dict[tuple[str, str], tuple[int, int]]) -> tuple[Any, ...]:
    """The order of the choice, smallest first: the fewest answers on its topic, then the
    most evenly split, then the newest piece of work."""
    worth, not_worth = counted.get((candidate.project, candidate.topic), (0, 0))
    return (worth + not_worth, abs(worth - not_worth), -candidate.finished_ms, candidate.ref)


def choose(
    found: Sequence[Candidate], counted: dict[tuple[str, str], tuple[int, int]]
) -> Candidate | None:
    """The candidate whose answer teaches most; ``None`` when there is none."""
    if not found:
        return None
    return min(found, key=lambda candidate: rank(candidate, counted))


# ------------------------------------------------------------------ asking


def _waiting_review(store: FolioStore, projects: Collection[str]) -> bool:
    """A run of one of ``projects`` (those Folio looks after) waits for the person's
    review: no question is asked or shown meanwhile. Only these count: the page shows no
    other project, so a review elsewhere is one the person can neither see nor decide."""
    return any(store.runs(project=key, states=("review",), limit=1) for key in projects)


def _waits(now: int) -> tuple[str, tuple[int, ...]]:
    """The clause of a question that keeps the next one waiting at ``now``, and its value:
    one asked in the last :data:`WEEK_MS`, or one that is open."""
    return "asked_ms > ? OR state = 'open'", (now - WEEK_MS,)


def due(store: FolioStore, now: int) -> bool:
    """No question was asked in the last :data:`WEEK_MS`, and none is open."""
    clause, args = _waits(now)
    conn, lock = _db(store)
    with lock:
        row = conn.execute(
            f"SELECT COUNT(*) FROM worth WHERE {clause}",  # noqa: S608 - fixed clause
            args,
        ).fetchone()
    return not (row and int(row[0]))


def _ask(store: FolioStore, chosen: Candidate, now: int) -> Question | None:
    """Write the question about ``chosen``; ``None`` when the switch went off since the pass
    read it, or another process over the same file asked meanwhile. The person's switch runs
    in a thread of its own and can land while the pass reads the period, so it is read again
    under the store's lock, which writing it takes too: either the question is written first
    and the switch ends it, or nothing is asked. The write is one statement that asks only
    while no question keeps it waiting (:func:`due`) and none was asked about this piece of
    work: of two processes that ask at the same moment, the second asks nothing."""
    asked = Question(
        id=f"{chosen.about}-{chosen.ref}",
        project=chosen.project,
        about=chosen.about,
        ref=chosen.ref,
        topic=chosen.topic,
        facts=dict(chosen.facts),
        finished_ms=chosen.finished_ms,
        asked_ms=now,
        until_ms=now + OPEN_MS,
    )
    clause, args = _waits(now)
    conn, lock = _db(store)
    with lock:
        if not asking(store):
            return None
        conn.execute(
            f"INSERT INTO worth ({_COLS}) SELECT ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?"  # noqa: S608 - fixed column list
            f" WHERE NOT EXISTS (SELECT 1 FROM worth WHERE {clause} OR (about = ? AND ref = ?))",
            (
                asked.id,
                asked.project,
                asked.about,
                asked.ref,
                asked.topic,
                json.dumps(asked.facts),
                asked.finished_ms,
                asked.asked_ms,
                asked.until_ms,
                asked.state,
                asked.answer,
                asked.note,
                asked.closed_ms,
                *args,
                asked.about,
                asked.ref,
            ),
        )
        written = conn.execute("SELECT changes()").fetchone()[0]
        conn.commit()
    return asked if written else None


def step(
    store: FolioStore,
    projects: Sequence[Project],
    facts: Callable[[str, int], tuple[list[Run], list[Proposal]]],
    now: int,
) -> bool:
    """Blocking: end the question that is due, then ask this week's, if one may be asked.

    ``projects``: the projects Folio looks after; ``facts(project, since)``: one project's
    runs merged after ``since`` and their proposals, so a pass reads what finished in the
    last :data:`PERIOD_MS` and never the whole history. True when a question was asked or
    ended.
    """
    changed = _close_open(store, now, only_due=True)
    looked_after = [project.key for project in projects]
    if not asking(store) or _waiting_review(store, looked_after) or not due(store, now):
        return changed
    since = now - PERIOD_MS
    found = [
        candidate
        for project in projects
        for candidate in candidates(store, project.key, *facts(project.key, since), now)
    ]
    chosen = choose(found, tally(store))
    if chosen is None:
        return changed
    return _ask(store, chosen, now) is not None or changed


def answer(store: FolioStore, question_id: str, said: str, note: str, now: int) -> Question:
    """The person's answer to an open question: ``worth`` or ``not_worth``, and their
    sentence word for word. Refused for a question that is not open any more."""
    if said not in ANSWERS:
        raise Refused("wrong_answer", "the answer is worth or not_worth")
    if len(note) > NOTE_CHARS:
        raise Refused("too_long", f"the sentence is longer than {NOTE_CHARS} characters")
    asked = question(store, question_id)
    if asked is None:
        raise Refused("no_question", "no such question")
    if asked.state != "open" or asked.until_ms <= now:
        raise Refused("not_open", "this question is not open any more")
    kept = note if note.strip() else ""
    conn, lock = _db(store)
    with lock:
        done = conn.execute(
            "UPDATE worth SET state = 'answered', answer = ?, note = ?, closed_ms = ?"
            " WHERE id = ? AND state = 'open'",
            (said, kept, now, question_id),
        )
        conn.commit()
    if not done.rowcount:
        raise Refused("not_open", "this question is not open any more")
    asked.state, asked.answer, asked.note, asked.closed_ms = "answered", said, kept, now
    return asked


# ------------------------------------------------------------------ what follows


def resting(store: FolioStore, project: str, now: int) -> dict[str, int]:
    """The kinds of goal of ``project`` that rest right now, with the moment each rest ends.

    A kind rests for :data:`REST_MS` from its :data:`REST_AFTER`-th "not worth it" in a
    row; questions that went unanswered are no answer and neither break nor lengthen it.
    """
    answered: dict[str, list[Question]] = {}
    for asked in questions(store, project, states=("answered",)):
        if asked.about == "goal":
            answered.setdefault(asked.topic.removeprefix("goal:"), []).append(asked)
    rests: dict[str, int] = {}
    for kind, said in answered.items():
        said.sort(key=lambda q: (q.closed_ms, q.id), reverse=True)
        last = said[:REST_AFTER]
        if len(last) < REST_AFTER or any(q.answer != "not_worth" for q in last):
            continue
        until = last[0].closed_ms + REST_MS
        if until > now:
            rests[kind] = until
    return rests


def _count(worth: int, not_worth: int) -> dict[str, Any]:
    answered = worth + not_worth
    return {
        "worth": worth,
        "not_worth": not_worth,
        "answered": answered,
        "too_few": answered < ANSWERS_NEEDED,
        "needed": ANSWERS_NEEDED,
    }


def counts(store: FolioStore, project: str, now: int) -> dict[str, Any]:
    """The answers of one project per kind of goal and per cell, for the record.

    ``{"goals": [{"kind", "worth", "not_worth", "answered", "too_few", "needed",
    "rest_until_ms"}], "cells": [{"source", "kind", "level", ...the same counts}]}``.
    Every number is a count; with fewer than :data:`ANSWERS_NEEDED` answers ``too_few``
    says so.
    """
    rests = resting(store, project, now)
    counted = tally(store, project)
    kinds = {topic.removeprefix("goal:") for _p, topic in counted if topic.startswith("goal:")}
    goals = [
        {
            "kind": kind,
            **_count(*counted.get((project, f"goal:{kind}"), (0, 0))),
            "rest_until_ms": rests.get(kind, 0),
        }
        for kind in sorted(kinds | set(rests))
    ]
    cells: list[dict[str, Any]] = []
    for (_project, topic), numbers in sorted(counted.items()):
        if not topic.startswith("cell:"):
            continue
        source, kind, level = (topic.removeprefix("cell:").split("/") + ["", "", ""])[:3]
        cells.append(
            {
                "source": source,
                "kind": kind,
                "level": int(level) if level.isdigit() else 0,
                **_count(*numbers),
            }
        )
    return {"goals": goals, "cells": cells}


def shown(store: FolioStore, now: int, projects: Collection[str]) -> Question | None:
    """The question the page shows: open, not due yet, of a project Folio looks after, the
    switch on, and no run of those projects waiting for the person's review."""
    if not asking(store) or _waiting_review(store, projects):
        return None
    for asked in questions(store, states=("open",)):
        if asked.until_ms > now and asked.project in projects:
            return asked
    return None


def to_json(asked: Question) -> dict[str, Any]:
    """A question as the page gets it, with the longest sentence its answer may carry."""
    return {
        "id": asked.id,
        "project": asked.project,
        "about": asked.about,
        "ref": asked.ref,
        "topic": asked.topic,
        "facts": asked.facts,
        "finished_ms": asked.finished_ms,
        "asked_ms": asked.asked_ms,
        "until_ms": asked.until_ms,
        "note_chars": NOTE_CHARS,
    }


def page(store: FolioStore, now: int, projects: Collection[str]) -> dict[str, Any]:
    """What the page gets: whether the question is on, and the question it shows, if any."""
    asked = shown(store, now, projects)
    return {
        "asking": asking(store),
        "question": to_json(asked) if asked is not None else None,
    }

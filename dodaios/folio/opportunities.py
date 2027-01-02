"""Opportunities: capabilities a project does not have yet, found from outside its code.

Every other source of Folio's work looks at what exists (issues, untested files,
TODO notes), and a model asked "what is missing here" returns variants of what it
reads. A round here starts from four other inputs and names an explicit way of
varying for every candidate (docs/folio.md, "Opportunities"):

* **Sources** (:data:`SOURCES`): ``need``, what the person does again and again
  by hand or works around (their own coding threads in the project, the requests
  the self-build loop counted, the issues they wrote; only the person's own
  actions count as evidence); ``adjacent``, two capabilities on the map that
  together give a third; ``outside``, public primary sources read through
  :mod:`.sources` with a public subject name only; ``transfer``, how another
  field solves the same job.
* **Moves** (:data:`MOVES`), one per candidate: combine, transfer, invert an
  assumption of the charter's principles (never a hard limit), remove, automate
  a job done by hand, serve a new situation or audience.

A round asks for many cheap candidates in one call, then filters them in Python:

1. **The evidence rule** of each source (:func:`founded`).
2. **The charter.** A second call (one per :data:`CHECK_PAIRS` candidate-limit
   pairs) judges every candidate against every hard limit; Python refuses a
   candidate unless the answer says, for each limit, that it does not cross it
   (:func:`crossed`). A refused candidate stays in the table with the limit it
   crossed; one the answer left unjudged is asked about once more, and refused
   as unjudged if it still is, never as crossing a limit nobody named. An
   answer with no plain verdict in it at all (:func:`plain`) could not be read:
   its candidates are asked about once more, and a candidate no answer could
   be read for ends the round unfinished. One reshaping call asks for the same
   job without crossing that limit, and the reshaped candidates are judged
   again; a second refusal is final.
3. **Novelty.** The distance to the nearest current capability of the map and
   to the nearest earlier candidate that :func:`counts` (not one an evidence rule
   refused or no judgement could judge), by the map's own word measure
   (:class:`JobIndex`); below :data:`MIN_DISTANCE` it is a duplicate.

What passes is ranked by spread first (:func:`spread`): no two of the top
candidates share a source and a move. At most :data:`PASS_ON` of them are
``chosen``, the ones the next step (feature bets) may draft a case from.

A round runs only for a project whose charter is in force, whose capability map
is complete, with room in its build queue and a free model seat, and at most once
in :data:`ROUND_EVERY_MS`. A round that could not finish (no seat answered, or an
answer could not be read) stores nothing and waits :data:`RETRY_MS`, doubling,
before it runs again (:func:`defer`). Every call goes the way research asks
(:func:`dodaios.folio.investigate.answer`): a subscription or a local model, never
a per-token key, yielding to the person's own sessions, with a budget sized to the
longest answer Python reads from it and the time a slow local model needs for it
(:func:`dodaios.folio.capacity.seconds_for`). What reads the database or scores words
runs off the event loop.

The table ``opportunities`` lives in ``folio.db`` and belongs to this module (the
store lends its connection, as for the capability map). Nothing here is a
surface a learner can tune (``dodaios/self_change/surfaces.py``): the numbers
are fixed in code.
"""

from __future__ import annotations

import asyncio
import json
import math
import sqlite3
from collections import Counter
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from loguru import logger

from dodaios.core.trigger_context import CapacityDeferred

from . import capabilities, charter, sources
from . import investigate as inv
from .capacity import ForegroundActive
from .context import Deps
from .store import FolioStore, Project, _loads, new_id, now_ms
from .words import lang_of

#: Where a candidate comes from, in the order a round shows them to the model.
SOURCES: Final[tuple[str, ...]] = ("need", "adjacent", "outside", "transfer")
#: The named ways of varying; every candidate names one.
MOVES: Final[tuple[str, ...]] = ("combine", "transfer", "invert", "remove", "automate", "serve")
#: States a stored candidate can be in.
STATES: Final[tuple[str, ...]] = ("refused", "duplicate", "passed", "chosen")

#: Candidates a round asks for per source: many and cheap, so the filters have
#: something to choose from, while one answer stays a few kilobytes.
PER_SOURCE: Final[int] = 6
#: Candidates one round keeps at most (every source at its share).
ROUND_CANDIDATES: Final[int] = PER_SOURCE * len(SOURCES)
#: One or two sentences.
MAX_TEXT_CHARS: Final[int] = 320
#: The job it opens, worded like a capability on the map.
MAX_JOB_CHARS: Final[int] = 160
#: The other field a transfer names.
MAX_FIELD_CHARS: Final[int] = 80
#: Refs a candidate's evidence keeps. Every ref it cites is checked all the same.
MAX_REFS: Final[int] = 8
#: Below this distance (1 minus the weighted share of words held in common) a
#: candidate restates a capability or an earlier candidate. 0.4 lets "export a
#: board as a PDF file" count as "export a board to a file" while "share a board
#: with a link" is new against "share a board with someone".
MIN_DISTANCE: Final[float] = 0.4
#: Candidates of a round that go on to the next step (feature bets).
PASS_ON: Final[int] = 3
#: A project gets at most one round a week: new capabilities are rare, and the
#: person's attention for them is scarcer still.
ROUND_EVERY_MS: Final[int] = 7 * 86_400_000
#: Coding threads, counted requests and issues the need source is shown.
NEED_ITEMS: Final[int] = 20
#: Capabilities the round is shown (the current ones, by area).
MAP_SHOWN: Final[int] = 60
#: Earlier candidates' jobs the round is shown, so it does not repeat them. Novelty
#: is measured against every earlier candidate all the same.
EARLIER_SHOWN: Final[int] = 40
#: Characters of one public reading the round is shown.
READING_CHARS: Final[int] = 2_000
#: Characters of a judgement's reason that are kept.
WHY_CHARS: Final[int] = 240
#: Rows of the newest round ``GET /api/folio`` carries per project.
PAGE_ROWS: Final[int] = 60
#: A request counted at least this often by the self-build loop is a need.
NOTICED_TIMES: Final[int] = 2
#: Candidate-limit pairs one judgement call is asked about; a round with more is
#: judged in several calls.
CHECK_PAIRS: Final[int] = 48
#: Every call's budget: this much for the answer's frame, and room for each entry it
#: asks for at the longest Python reads, as indented JSON at about 3 characters a
#: token, so no answer in the asked form is cut off (a cut-off answer cannot be read).
ANSWER_BASE_TOKENS: Final[int] = 600
#: A candidate: a job of 160 characters, a text of 320, a field of 80 and 8 refs.
PROPOSE_TOKENS_PER_CANDIDATE: Final[int] = 340
#: The proposal's budget: 24 such candidates.
PROPOSE_MAX_TOKENS: Final[int] = (
    ANSWER_BASE_TOKENS + PROPOSE_TOKENS_PER_CANDIDATE * ROUND_CANDIDATES
)
#: A verdict on one candidate-limit pair, with a reason of :data:`WHY_CHARS`.
CHECK_TOKENS_PER_PAIR: Final[int] = 140
#: A reshaped candidate: a job of 160 characters and a text of 320.
RESHAPE_TOKENS_PER_CANDIDATE: Final[int] = 200
#: A round that could not finish (no seat answered, or an answer could not be read)
#: is tried again after an hour, so the large proposal call is not repeated every
#: research pass and discovery takes the passes in between.
RETRY_MS: Final[int] = 3_600_000
#: The wait doubles with every such round in a row, up to a day: a seat that never
#: finishes the round costs one attempt a day.
RETRY_MAX_MS: Final[int] = 86_400_000


def _key(kind: str, project: str) -> str:
    """The ``meta`` key of one project's newest ``round``, the ``subjects`` it read and
    the ``retry`` it waits for: each project has its own."""
    return f"opportunities.{kind}.{project}"


PROPOSE: Final[str] = f"""Propose capabilities a software project does not have yet. Work from
four sources and name one for each candidate:
- need: what the person does again and again by hand or works around. Use only the items in
  need and cite them in refs.
- adjacent: two capabilities on the map that together give a third. Cite both in refs.
- outside: what one of the public readings describes. Cite the reading in refs.
- transfer: how another field solves the same job. Name that field in field.
Name one move per candidate: combine (two things become one), transfer (from another field),
invert (turn one of the charter's principles around: give its number in inverts; never a
limit), remove (what could go away), automate (a job the person does by hand), serve (a new
situation or audience).
Stay inside the charter's limits and outside what it says the project is not. Do not restate
a capability on the map or an earlier candidate.
Return {{candidates: [{{source, move, job, text, refs, field, inverts}}]}} with at most
{PER_SOURCE} candidates per source. job is the job a user could then get done, in at most 12
words, worded like the map's jobs. text says what it is in one or two sentences."""

CHECK: Final[str] = """Check candidate capabilities of a software project against its hard
limits. For every candidate and every limit say whether the candidate, as written, would cross
the limit. Return {verdicts: [{candidate, limits: [{limit, crosses, why}]}]} with an entry for
every candidate and, in it, one for every limit, both by number. crosses is true or false; when
unsure, true. why is one short sentence when it crosses."""

RESHAPE: Final[str] = """Each candidate capability below crossed a hard limit of its project.
Reshape each one: the same job for the same people, done without crossing that limit. Return
{candidates: [{candidate, job, text}]} by number, job in at most 12 words, text in one or two
sentences. Leave a candidate out when its job cannot be done without crossing the limit."""

_CREATE_TABLE: Final[str] = """
CREATE TABLE IF NOT EXISTS opportunities (
    id            TEXT PRIMARY KEY,
    project       TEXT NOT NULL,
    round         TEXT NOT NULL,
    n             INTEGER NOT NULL,
    source        TEXT NOT NULL,
    move          TEXT NOT NULL,
    job           TEXT NOT NULL,
    text          TEXT NOT NULL,
    evidence      TEXT NOT NULL DEFAULT '[]',
    detail        TEXT NOT NULL DEFAULT '{}',
    state         TEXT NOT NULL,
    reason        TEXT NOT NULL DEFAULT '{}',
    reshaped_from TEXT NOT NULL DEFAULT '',
    distance      REAL,
    rank          INTEGER NOT NULL DEFAULT 0,
    created_ms    INTEGER NOT NULL,
    words         TEXT NOT NULL DEFAULT ''
)
"""
_CREATE_INDEX: Final[str] = (
    "CREATE INDEX IF NOT EXISTS opportunities_project ON opportunities(project, created_ms)"
)
_COLS: Final[str] = (
    "id, project, round, n, source, move, job, text, evidence, detail, state, reason,"
    " reshaped_from, distance, rank, created_ms"
)

Read = Callable[[str], Awaitable[list[dict[str, Any]]]]
Noticed = Callable[[], list[dict[str, str]]]


@dataclass
class Candidate:
    """One candidate capability, as the table holds it."""

    id: str
    project: str
    round: str
    #: Its place in the round, from 1, in the order it was written.
    n: int
    source: str
    move: str
    job: str
    text: str
    #: The refs it cites, as written; checked by :func:`founded`.
    refs: list[str] = field(default_factory=list)
    #: ``[{"ref", "text"}]``: what each ref it cites is (filled once it is founded).
    evidence: list[dict[str, str]] = field(default_factory=list)
    #: ``field`` (transfer), ``inverts`` and ``principle`` (invert), ``subject`` (outside).
    detail: dict[str, Any] = field(default_factory=dict)
    state: str = ""
    #: Why it is not passed on: ``{"code", ...}``; ``{}`` while it passes.
    reason: dict[str, Any] = field(default_factory=dict)
    #: The refused candidate this one reshapes.
    reshaped_from: str = ""
    #: To the nearest capability or earlier candidate, 0 (the same words) to 1 (none
    #: shared); ``None`` while it was not measured (refused before novelty).
    distance: float | None = None
    #: Its place among what passed, from 1; 0 when it did not pass.
    rank: int = 0
    created_ms: int = 0

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "project": self.project,
            "round": self.round,
            "source": self.source,
            "move": self.move,
            "title": self.job,
            "job": self.job,
            "text": self.text,
            "evidence": [dict(item) for item in self.evidence],
            "detail": dict(self.detail),
            "state": self.state,
            "reason": dict(self.reason),
            "reshaped_from": self.reshaped_from,
            "distance": None if self.distance is None else round(self.distance, 3),
            "rank": self.rank,
            "at_ms": self.created_ms,
        }


# ------------------------------------------------------------------ the table


def _ensure(store: FolioStore) -> None:
    conn, lock = store.database()
    with lock:
        held = {str(row[1]) for row in conn.execute("PRAGMA table_info(opportunities)")}
        if held and "words" not in held:
            _rebuild(conn)
        conn.execute(_CREATE_TABLE)
        conn.execute(_CREATE_INDEX)
        conn.commit()


def _rebuild(conn: sqlite3.Connection) -> None:
    """The table as an earlier build of this module wrote it, without the words of each
    job and with 1.0 as the distance of a candidate never measured: rebuilt in one
    transaction, every row kept, each job split into its words once."""
    jobs = conn.execute("SELECT id, job FROM opportunities").fetchall()
    conn.execute("BEGIN")
    with conn:
        conn.execute("ALTER TABLE opportunities RENAME TO opportunities_before")
        conn.execute(_CREATE_TABLE)
        conn.execute(
            f"INSERT INTO opportunities ({_COLS}) SELECT {_COLS} FROM opportunities_before"  # noqa: S608 - fixed columns
        )
        # Only what passed the evidence rules and the charter was ever measured.
        conn.execute("UPDATE opportunities SET distance = NULL WHERE state = 'refused'")
        conn.executemany(
            "UPDATE opportunities SET words = ? WHERE id = ?",
            [(_stored(capabilities._words(str(job))), key) for key, job in jobs],
        )
        conn.execute("DROP TABLE opportunities_before")


def _stored(words: Iterable[str]) -> str:
    """Words as the table keeps them: split once, when a candidate is written."""
    return " ".join(sorted(words))


def _row(row: Sequence[Any]) -> Candidate:
    return Candidate(
        id=str(row[0]),
        project=str(row[1]),
        round=str(row[2]),
        n=int(row[3]),
        source=str(row[4]),
        move=str(row[5]),
        job=str(row[6]),
        text=str(row[7]),
        evidence=[x for x in _loads(row[8], []) if isinstance(x, dict)],
        detail=_loads(row[9], {}),
        state=str(row[10]),
        reason=_loads(row[11], {}),
        reshaped_from=str(row[12]),
        distance=None if row[13] is None else float(row[13]),
        rank=int(row[14]),
        created_ms=int(row[15]),
    )


def candidates(
    store: FolioStore,
    project: str,
    *,
    states: Sequence[str] = STATES,
    round_id: str = "",
    limit: int | None = None,
) -> list[Candidate]:
    """A project's stored candidates, the newest round first and in its order; at most
    ``limit`` (``None``: all)."""
    _ensure(store)
    conn, lock = store.database()
    marks = ", ".join("?" for _ in states)
    where = "project = ? AND state IN (" + marks + ")" + (" AND round = ?" if round_id else "")
    args: list[Any] = [project, *states, *([round_id] if round_id else [])]
    with lock:
        rows = conn.execute(
            f"SELECT {_COLS} FROM opportunities WHERE {where}"  # noqa: S608 - fixed columns, bound values
            " ORDER BY created_ms DESC, n LIMIT ?",
            [*args, -1 if limit is None else int(limit)],
        ).fetchall()
    return [_row(row) for row in rows]


def counts(state: str, reason: str) -> bool:
    """Whether a stored candidate (its ``state`` and its ``reason`` as stored) is one later
    rounds measure novelty against: all but one refused for anything but crossing a
    hard limit. One that an evidence rule refused, or no judgement could judge
    (``unjudged``), was never judged as an idea: the same idea may come again, founded."""
    return state != "refused" or _loads(reason, {}).get("code") == "limit"


def _earlier(store: FolioStore, project: str) -> list[tuple[str, str, frozenset[str]]]:
    """``(id, job, words)`` of every earlier candidate of ``project`` that
    :func:`counts`, the newest first: what a round is shown and measures novelty
    against. Only what that needs is read, and no job is split again: its words were
    stored with it."""
    _ensure(store)
    conn, lock = store.database()
    with lock:
        rows = conn.execute(
            "SELECT id, job, words, state, reason FROM opportunities WHERE project = ?"
            " ORDER BY created_ms DESC, n",
            (project,),
        ).fetchall()
    return [
        (str(key), str(job), frozenset(str(words).split()))
        for key, job, words, state, reason in rows
        if counts(str(state), str(reason))
    ]


def chosen(store: FolioStore, project: str) -> list[dict[str, Any]]:
    """What the newest round passed on: at most :data:`PASS_ON`, best first. The
    feature bets read this (``id``, ``title``, ``text``, ``source``, ``move``)."""
    last = last_round(store, project)
    if not last:
        return []
    rows = candidates(store, project, states=("chosen",), round_id=str(last.get("id") or ""))
    return [row.to_json() for row in sorted(rows, key=lambda row: row.rank)]


def _save(store: FolioStore, rows: Sequence[Candidate], summary: dict[str, Any]) -> None:
    """Write a whole round at once, with its summary, the subject it read and the end
    of any wait (:func:`defer`), in one transaction: a round that stopped half way,
    even while it was being written, leaves nothing. Blocking."""
    _ensure(store)
    conn, lock = store.database()
    project = str(summary["project"])
    with lock, conn:
        conn.executemany(
            f"INSERT OR REPLACE INTO opportunities ({_COLS}, words)"  # noqa: S608 - fixed columns
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [
                (
                    row.id,
                    row.project,
                    row.round,
                    row.n,
                    row.source,
                    row.move,
                    row.job,
                    row.text,
                    json.dumps(row.evidence, ensure_ascii=False),
                    json.dumps(row.detail, ensure_ascii=False),
                    row.state,
                    json.dumps(row.reason, ensure_ascii=False),
                    row.reshaped_from,
                    row.distance,
                    row.rank,
                    row.created_ms,
                    _stored(capabilities._words(row.job)),
                )
                for row in rows
            ],
        )
        upsert = (
            "INSERT INTO meta (key, value) VALUES (?, ?)"
            " ON CONFLICT(key) DO UPDATE SET value = excluded.value"
        )
        conn.execute(upsert, (_key("round", project), json.dumps(summary)))
        subject = str(summary.get("subject") or "")
        if subject:
            found = conn.execute(
                "SELECT value FROM meta WHERE key = ?", (_key("subjects", project),)
            ).fetchone()
            read = [s for s in _loads(found[0] if found else "", []) if isinstance(s, str)]
            conn.execute(upsert, (_key("subjects", project), json.dumps([*read, subject][-60:])))
        # A round that finished ends the wait of the ones that could not.
        conn.execute("DELETE FROM meta WHERE key = ?", (_key("retry", project),))


def last_round(store: FolioStore, project: str) -> dict[str, Any]:
    """The summary of a project's newest round, ``{}`` before the first."""
    found = _loads(store.meta(_key("round", project)), {})
    return found if isinstance(found.get("at_ms"), int) else {}


def deferred(store: FolioStore, project: str) -> dict[str, int]:
    """The wait of a round that could not finish: ``{"at_ms", "times"}``, when it may
    run again and how many rounds in a row did not finish; ``{}`` when none waits."""
    found = _loads(store.meta(_key("retry", project)), {})
    if not isinstance(found, dict):
        return {}
    at, times = _number(found.get("at_ms")), _number(found.get("times"))
    return {"at_ms": at, "times": times} if at is not None and times else {}


def defer(store: FolioStore, project: str, stamp: int) -> int:
    """Note that a round of ``project`` could not finish at ``stamp``; returns when it
    may run again: :data:`RETRY_MS` after, doubling with every such round in a row,
    at most :data:`RETRY_MAX_MS`."""
    times = deferred(store, project).get("times", 0) + 1
    at = stamp + min(RETRY_MAX_MS, RETRY_MS * 2 ** min(times - 1, 16))
    store.set_meta(_key("retry", project), json.dumps({"at_ms": at, "times": times}))
    return at


def due(store: FolioStore, project: str, stamp: int) -> bool:
    """At most one round per project in :data:`ROUND_EVERY_MS`, and none while a round
    that could not finish waits (:func:`defer`)."""
    last = last_round(store, project)
    if last and stamp - int(last["at_ms"]) < ROUND_EVERY_MS:
        return False
    return stamp >= deferred(store, project).get("at_ms", 0)


# ------------------------------------------------------------------ the filters


def _norm(text: str) -> str:
    return " ".join(text.split()).casefold()


def _clean(value: Any, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit] if isinstance(value, str) else ""


def _number(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def parse(
    raw: Mapping[str, Any], *, project: str, round_id: str, stamp: int
) -> tuple[list[Candidate], int]:
    """The candidates of an answer, at most :data:`PER_SOURCE` per source, over every
    entry of it (its budget bounds it). Returns them and how many entries, wherever
    they stand, could not be read (no known source or move, no job or text)."""
    rows = raw.get("candidates")
    found: list[Candidate] = []
    unreadable = 0
    per: Counter[str] = Counter()
    for entry in rows if isinstance(rows, list) else []:
        if not isinstance(entry, dict):
            unreadable += 1
            continue
        source = _clean(entry.get("source"), 20).casefold()
        move = _clean(entry.get("move"), 20).casefold()
        job = _clean(entry.get("job"), MAX_JOB_CHARS)
        text = _clean(entry.get("text"), MAX_TEXT_CHARS)
        if source not in SOURCES or move not in MOVES or not job or not text:
            unreadable += 1
            continue
        if per[source] >= PER_SOURCE:
            continue
        per[source] += 1
        refs = entry.get("refs")
        detail: dict[str, Any] = {}
        other = _clean(entry.get("field"), MAX_FIELD_CHARS)
        if other:
            detail["field"] = other
        inverts = _number(entry.get("inverts"))
        if inverts is not None:
            detail["inverts"] = inverts
        found.append(
            Candidate(
                id=new_id(),
                project=project,
                round=round_id,
                n=len(found) + 1,
                source=source,
                move=move,
                job=job,
                text=text,
                # Every ref it cites: the evidence rule checks them all.
                refs=list(
                    dict.fromkeys(
                        ref.strip()
                        for ref in (refs if isinstance(refs, list) else [])
                        if isinstance(ref, str) and ref.strip()
                    )
                ),
                detail=detail,
                created_ms=stamp,
            )
        )
    return found, unreadable


def founded(
    candidate: Candidate,
    *,
    need: Mapping[str, str],
    capability: Mapping[str, str],
    readings: Mapping[str, str],
    principles: Sequence[str],
    limits: Sequence[str],
) -> dict[str, Any] | None:
    """Why ``candidate`` breaks the evidence rule of its source or move, ``None`` when
    it keeps it. Every ref it cites is checked; its evidence is filled from the refs
    that hold, at most :data:`MAX_REFS`.

    * ``need`` cites only the person's own actions: refs of ``need`` and nothing else;
    * ``adjacent`` cites two different capabilities of the map;
    * ``outside`` cites a public reading of this round;
    * ``transfer`` names the field it borrows from;
    * the move ``invert`` names one of the charter's principles, never a limit.
    """
    known = {**need, **capability, **readings}
    candidate.evidence = [
        {"ref": ref, "text": known[ref]} for ref in candidate.refs if ref in known
    ][:MAX_REFS]
    reason = _source_unfounded(candidate, need=need, capability=capability, readings=readings)
    if reason is not None:
        return reason
    if candidate.move == "invert":
        number = candidate.detail.get("inverts")
        if not isinstance(number, int) or not 1 <= number <= len(principles):
            return {"code": "invert_no_principle"}
        principle = principles[number - 1]
        if _norm(principle) in {_norm(limit) for limit in limits}:
            return {"code": "invert_limit", "limit": principle}
        candidate.detail["principle"] = principle
    return None


def _source_unfounded(
    candidate: Candidate,
    *,
    need: Mapping[str, str],
    capability: Mapping[str, str],
    readings: Mapping[str, str],
) -> dict[str, Any] | None:
    """Why ``candidate`` breaks the evidence rule of its source, ``None`` when it keeps
    it (see :func:`founded`)."""
    if candidate.source == "need":
        foreign = [ref for ref in candidate.refs if ref not in need]
        if not candidate.refs or foreign:
            return {"code": "need_not_person", "refs": foreign[:MAX_REFS]}
    elif candidate.source == "adjacent":
        if len({ref for ref in candidate.refs if ref in capability}) < 2:
            return {"code": "adjacent_no_pair"}
    elif candidate.source == "outside":
        if not any(ref in readings for ref in candidate.refs):
            return {"code": "outside_no_source"}
    elif candidate.source == "transfer" and not candidate.detail.get("field"):
        return {"code": "transfer_no_field"}
    return None


@dataclass(frozen=True)
class Judged:
    """What a judgement says of one candidate."""

    #: The limits (from 1) it says the candidate crosses, each with why.
    crosses: tuple[tuple[int, str], ...] = ()
    #: The limits it says nothing plain about: no verdict, or neither true nor false.
    unanswered: tuple[int, ...] = ()

    @property
    def clear(self) -> bool:
        """Every limit plainly not crossed."""
        return not self.crosses and not self.unanswered

    def then(self, later: Judged) -> Judged:
        """This judgement with what ``later``, a second one of the same candidate, adds:
        a limit it says is crossed is crossed, and a limit still unanswered is one
        neither said plainly is not crossed."""
        named = {limit for limit, _why in later.crosses}
        crosses = (*[c for c in self.crosses if c[0] not in named], *later.crosses)
        return Judged(
            tuple(sorted(crosses)),
            tuple(
                limit
                for limit in self.unanswered
                if limit in later.unanswered and limit not in named
            ),
        )


#: How plainly a verdict speaks, the plainer crossing winning: ``crosses`` is true,
#: neither true nor false, or false.
_TRUE, _UNCLEAR, _FALSE = 2, 1, 0


def crossed(answer: Mapping[str, Any], count: int, limits: Sequence[str]) -> dict[int, Judged]:
    """Per candidate (1 to ``count``), what the answer says of each limit (from 1).

    A limit is passed only where the answer says, for that candidate and that limit,
    ``crosses: false``, and nowhere says otherwise; a ``true`` anywhere wins. A
    verdict the answer leaves out, or words neither true nor false, is unanswered:
    not passed, since a hard limit is not passed on a guess, and not a crossing
    either, since no judgement said so.
    """
    said: dict[tuple[int, int], tuple[int, str]] = {}
    verdicts = answer.get("verdicts")
    for entry in verdicts if isinstance(verdicts, list) else []:
        if not isinstance(entry, dict):
            continue
        number, rows = _number(entry.get("candidate")), entry.get("limits")
        if number is None or not isinstance(rows, list):
            continue
        for row in rows:
            limit = _number(row.get("limit")) if isinstance(row, dict) else None
            if limit is None:
                continue
            value = row.get("crosses")
            level = _TRUE if value is True else _FALSE if value is False else _UNCLEAR
            before = said.get((number, limit))
            if before is None or level > before[0]:
                said[(number, limit)] = (level, inv.text_field(row, "why", WHY_CHARS))
    out: dict[int, Judged] = {}
    for number in range(1, count + 1):
        levels = [
            (limit, *said.get((number, limit), (_UNCLEAR, "")))
            for limit in range(1, len(limits) + 1)
        ]
        out[number] = Judged(
            tuple((limit, why) for limit, level, why in levels if level == _TRUE),
            tuple(limit for limit, level, _why in levels if level == _UNCLEAR),
        )
    return out


def plain(verdicts: Mapping[int, Judged], limits: int) -> bool:
    """Whether a judgement (:func:`crossed`) says anything plain: of one candidate and
    one limit, that it crosses it or does not. An answer that says nothing plain was
    not read (prose, cut off before its first verdict, numbers written as text)."""
    return any(v.crosses or len(v.unanswered) < limits for v in verdicts.values())


class Unreadable(ValueError):
    """An answer the round cannot read: the round could not finish (:func:`defer`)."""


class JobIndex:
    """Jobs to measure a new one against, by the capability map's measure
    (:meth:`capabilities.CapabilityMap.nearest`): a weighted Dice coefficient over the
    words that can name a job, a word weighing :func:`capabilities.weight` when ``n``
    of the ``N`` jobs held hold it.

    A job is held with its words, split once (an earlier candidate's when it was
    stored), and a measure scores only the jobs that can still be the nearest
    (:meth:`nearest`)."""

    def __init__(self, jobs: Iterable[tuple[str, str, frozenset[str]]] = ()) -> None:
        #: ``(key, job, words)`` in the order held.
        self._jobs: list[tuple[str, str, frozenset[str]]] = []
        self._held: Counter[str] = Counter()
        self._holding: dict[str, list[int]] = {}
        for key, job, words in jobs:
            self.add(key, job, words)

    def add(self, key: str, job: str, words: frozenset[str]) -> None:
        """Hold ``job``, measured by ``words`` (:func:`capabilities._words` of it, or of
        it and its area)."""
        place = len(self._jobs)
        self._jobs.append((key, job, words))
        self._held.update(words)
        for word in words:
            self._holding.setdefault(word, []).append(place)

    def nearest(self, job: str) -> tuple[str, str, float]:
        """The job held nearest to ``job``, as ``(key, job, score)``, the first held of
        equals; ``("", "", 0.0)`` when none shares a word with it.

        The words of ``job`` are taken the weightiest first, and the jobs holding each
        are scored. A job holding none of the words taken so far shares at most the
        rest, of weight ``R``, and its own words weigh at least what it shares, so it
        scores at most ``2R / (asked + R)``: once that is below the best score found, no
        job left can be nearer, and none is scored. A job that shares only words most
        jobs hold is scored only while nothing nearer has been found."""
        query = capabilities._words(job)
        total = len(self._jobs)
        if not query or not total:
            return "", "", 0.0
        weights: dict[str, float] = {}

        def weighs(word: str) -> float:
            found = weights.get(word)
            if found is None:
                found = weights[word] = capabilities.weight(self._held[word], total)
            return found

        order = sorted(query, key=lambda word: (-weighs(word), word))
        asked = math.fsum(weighs(word) for word in order)
        best: tuple[str, str, float] = ("", "", 0.0)
        first = total  # the place of the best: of equals, the first held
        scored: set[int] = set()
        for i, word in enumerate(order):
            rest = math.fsum(weighs(w) for w in order[i:])
            if 2 * rest / (asked + rest) < best[2] - _EVEN:
                break
            for place in self._holding.get(word, ()):
                if place in scored:
                    continue
                scored.add(place)
                key, text, bag = self._jobs[place]
                score = _score(query, bag, weighs, asked)
                if score > best[2] or (score == best[2] and place < first):
                    best, first = (key, text, score), place
        return best


#: How far a bound may fall below the best score by rounding alone: a job that could
#: tie the best is still scored.
_EVEN: Final[float] = 1e-12


def _score(
    query: frozenset[str], bag: frozenset[str], weighs: Callable[[str], float], asked: float
) -> float:
    """The weighted Dice coefficient of ``query`` (its words weighing ``asked``) and one
    job held with the words ``bag``. Summed exactly (``math.fsum``), so the score does
    not depend on the order a set yields its words in, nor on the Python version."""
    return 2 * math.fsum(weighs(w) for w in query & bag) / (asked + math.fsum(map(weighs, bag)))


def novelty(capability: JobIndex, earlier: JobIndex, job: str) -> tuple[float, dict[str, Any]]:
    """The distance of ``job`` to the nearest current capability of the map (held with
    the words of its job and area, as the map measures) and to the nearest earlier
    candidate, whichever is nearer, and what it is nearest to."""
    key, text, score = capability.nearest(job)
    to_map = 1.0 - score
    before, said, near = earlier.nearest(job)
    to_earlier = 1.0 - near
    if key and to_map <= to_earlier:
        return to_map, {"of": "capability", "id": key, "job": text}
    if before:
        return to_earlier, {"of": "candidate", "id": before, "job": said}
    return 1.0, {}


def spread(passed: Sequence[Candidate]) -> list[Candidate]:
    """``passed`` ranked by spread first: a candidate whose source and move no
    candidate before it has comes first, then one with a new source, then one with a
    new move; among equals the more distant (newer) one, then the order written."""
    order: list[Candidate] = []
    rest = list(passed)
    while rest:
        pairs = {(c.source, c.move) for c in order}
        seen_sources = {c.source for c in order}
        seen_moves = {c.move for c in order}
        best = min(
            rest,
            key=lambda c: (
                (c.source, c.move) in pairs,
                c.source in seen_sources,
                c.move in seen_moves,
                -(c.distance or 0.0),
                c.n,
            ),
        )
        order.append(best)
        rest.remove(best)
    return order


def pick(ranked: Sequence[Candidate]) -> list[Candidate]:
    """The top of ``ranked``: at most :data:`PASS_ON`, no two from the same source and move."""
    out: list[Candidate] = []
    pairs: set[tuple[str, str]] = set()
    for candidate in ranked:
        if len(out) >= PASS_ON:
            break
        if (candidate.source, candidate.move) in pairs:
            continue
        pairs.add((candidate.source, candidate.move))
        out.append(candidate)
    return out


def _measure(
    rows: Sequence[Candidate],
    current: Sequence[capabilities.Entry],
    earlier: Sequence[tuple[str, str, frozenset[str]]],
) -> None:
    """Mark duplicates of the map's ``current`` entries, of the ``earlier`` candidates
    (``(id, job, words)``) and of a candidate of the round that passed before; rank what
    passes by spread; choose the top. The distance is kept to three places, and the
    state follows the number kept. Blocking: it scores words."""
    capability = JobIndex(
        (entry.id, entry.job, capabilities._words(f"{entry.job} {entry.area}")) for entry in current
    )
    before = JobIndex(earlier)
    passed: list[Candidate] = []
    for row in sorted(rows, key=lambda r: r.n):
        distance, near = novelty(capability, before, row.job)
        row.distance = round(distance, 3)
        if row.distance < MIN_DISTANCE:
            row.state = "duplicate"
            row.reason = {"code": "duplicate", **near, "distance": row.distance}
            continue
        row.state = "passed"
        passed.append(row)
        before.add(row.id, row.job, capabilities._words(row.job))
    ranked = spread(passed)
    for place, row in enumerate(ranked, 1):
        row.rank = place
    for row in pick(ranked):
        row.state = "chosen"


# ------------------------------------------------------------------ the inputs


def self_build_noticed() -> list[dict[str, str]]:
    """The requests the self-build loop counted more than once: the person's own words
    (voice and typed; never tool output or another agent's), newest first. Blocking."""
    from dodaios.self_build import loop as self_build_loop
    from dodaios.self_build.miner import WINDOW_DAYS

    running = self_build_loop.current()
    store = getattr(running, "store", None)
    if store is None:
        return []
    since = now_ms() - WINDOW_DAYS * 86_400_000
    found: list[dict[str, str]] = []
    for cluster in store.clusters_since(since):
        turns = store.turns_of(cluster.id, since_ms=since)
        if len(turns) >= NOTICED_TIMES:
            words = " ".join(str(turns[-1].text).split())[:MAX_TEXT_CHARS]
            if words:
                found.append({"ref": f"noticed:{cluster.id}", "text": words})
        if len(found) >= NEED_ITEMS:
            break
    return found


def _subject(store: FolioStore, project: str) -> str:
    """The public subject this round reads: one this project's research chose before,
    else any; the one read longest ago first. Only a name of :data:`sources.SUBJECTS`
    is ever chosen, so no private word reaches a public search."""
    chosen_before = [
        str(item.data.get("subject"))
        for item in store.investigations(project)
        if item.data.get("subject") in sources.SUBJECTS
    ]
    pool = list(dict.fromkeys(chosen_before)) or list(sources.SUBJECTS)
    read = [s for s in _loads(store.meta(_key("subjects", project)), []) if isinstance(s, str)]

    def last_read(subject: str) -> int:
        return max((i for i, s in enumerate(read) if s == subject), default=-1)

    return min(pool, key=lambda subject: (last_read(subject), pool.index(subject)))


def _inputs(
    store: FolioStore, project: str
) -> tuple[list[capabilities.Entry], str, list[tuple[str, str, frozenset[str]]]]:
    """What a round reads of ``folio.db`` before it asks: the map's current entries (a
    stale one is a capability the project lost), the public subject it reads and every
    earlier candidate (:func:`_earlier`). Blocking."""
    current = capabilities.CapabilityMap(store).entries(project, states=("current",))
    return current, _subject(store, project), _earlier(store, project)


# ------------------------------------------------------------------ a round


@dataclass
class Round:
    """What one round did, for its summary and the tests."""

    id: str
    project: str
    at_ms: int
    subject: str = ""
    calls: int = 0
    unreadable: int = 0
    rows: list[Candidate] = field(default_factory=list)

    def summary(self) -> dict[str, Any]:
        """Counts, never a share: ``written`` candidates, and how each of them ended
        (``refused``, ``duplicate``, ``passed``, ``chosen``; they add up to ``written``).
        A reshaped candidate ends as its reshaping did; ``reshaped`` counts those."""
        written = [row for row in self.rows if not row.reshaped_from]
        ended = [row for row in self.rows if not row.reason.get("reshaped_into")]
        counts = Counter(row.state for row in ended)
        return {
            "id": self.id,
            "project": self.project,
            "at_ms": self.at_ms,
            "subject": self.subject,
            "calls": self.calls,
            "written": len(written),
            "unreadable": self.unreadable,
            "reshaped": sum(1 for row in self.rows if row.reshaped_from),
            **{state: counts.get(state, 0) for state in STATES},
        }


class Opportunities:
    """The discovery round of one Folio: :meth:`step` is research's second kind of
    investigation."""

    def __init__(
        self,
        deps: Deps,
        *,
        read: Read,
        occupied_seats: Callable[[], set[str]] | None = None,
        noticed: Noticed = self_build_noticed,
    ) -> None:
        self.deps = deps
        self.read = read
        self.occupied_seats = occupied_seats
        self.noticed = noticed

    @property
    def store(self) -> FolioStore:
        return self.deps.store

    async def ask(self, instruction: str, data: Any, *, max_tokens: int) -> dict[str, Any]:
        config = self.deps.config()
        return await inv.answer(
            config,
            instruction,
            data,
            lang_of(config),
            occupied_seats=self.occupied_seats,
            max_tokens=max_tokens,
        )

    def seat_free(self) -> bool:
        """Whether a subscription or a local model may answer now and the person's own
        sessions leave one free. Blocking (login probes)."""
        from dodaios.self_build import brain

        config = self.deps.config()
        if not brain.available(config):
            return False
        if self.occupied_seats is None:
            return True
        busy = self.occupied_seats()
        if "*" in busy:
            return False
        seats = brain.seats(config)
        return not seats or any(seat.provider not in busy for seat in seats)

    def map_complete(self, project: str) -> bool:
        """Novelty is measured against the map, so a round waits until no surface of
        the project waits to be sorted into a job."""
        status = capabilities.CapabilityMap(self.store).status(project)
        return bool(status["revision"]) and status["sorted"] >= status["of"]

    async def step(self, project: Project, threads: Sequence[str], *, room: int) -> bool:
        """Run a round for ``project`` when one may run. True when it took research's
        slot (it asked a model).

        Nothing runs, and nothing is stored or logged as a failure, when the build
        queue is full, the charter is not in force, a round ran within
        :data:`ROUND_EVERY_MS` or one that could not finish waits (:func:`defer`), the
        map is not complete or no seat is free.

        When the person takes the seat mid-round, :class:`ForegroundActive` goes up to
        the loop, which waits for them as for any research step. When no seat answers
        mid-round (a seat that was free gave nothing, even while another is the
        person's), nothing is stored, the round waits (:func:`defer`) and the
        :class:`CapacityDeferred` goes up to the loop, which backs off as for a
        discovery the seat did not answer; the passes in between go to discovery. An
        answer that could not be read (:class:`Unreadable`) waits the same way; it took
        research's slot, so the pass is over."""
        if room <= 0 or project.blocked:
            return False
        stamp = now_ms()
        if not await asyncio.to_thread(due, self.store, project.key, stamp):
            return False
        lines = await asyncio.to_thread(charter.in_force, self.store.path, project.key)
        if lines is None:
            return False
        if not await asyncio.to_thread(self.map_complete, project.key):
            return False
        if not await asyncio.to_thread(self.seat_free):
            return False
        try:
            await self.round(project, threads, lines)
        except ForegroundActive:
            raise  # the person took the seat: the loop waits, as for research
        except (CapacityDeferred, Unreadable) as exc:
            # Not a round: nothing is stored or counted, and the week is not used up.
            until = await asyncio.to_thread(defer, self.store, project.key, now_ms())
            logger.info("folio: opportunities of {} wait until {} ({})", project.name, until, exc)
            if isinstance(exc, CapacityDeferred):
                raise  # no seat answered: research backs off as well
        return True

    async def _need(self, project: Project, threads: Sequence[str]) -> dict[str, str]:
        """The person's own actions: their coding threads in the project (Folio's own
        are never among them), the requests the self-build loop counted, and the open
        issues they wrote. Nothing else is evidence for a need."""
        found = {f"thread:{i}": text for i, text in enumerate(threads[:NEED_ITEMS], 1) if text}
        try:
            noticed = await asyncio.to_thread(self.noticed)
        except Exception as exc:  # noqa: BLE001  # broad-except: the self-build store unreadable: the other needs stay
            logger.info("folio: counted requests unreadable ({})", type(exc).__name__)
            noticed = []
        for item in noticed[:NEED_ITEMS]:
            if item.get("ref", "").startswith("noticed:") and item.get("text"):
                found[item["ref"]] = item["text"]
        host = self.deps.host() if project.repo else None
        if host is not None:
            try:
                snap = await asyncio.to_thread(host.snapshot, project.repo)
                login = str(await asyncio.to_thread(host.login) or "").casefold()
            except Exception as exc:  # noqa: BLE001  # broad-except: GitHub not answering: the other needs stay
                logger.info("folio: issues of {} unreadable ({})", project.repo, type(exc).__name__)
            else:
                mine = [i for i in snap.issues if login and str(i.author).casefold() == login]
                for issue in mine[:NEED_ITEMS]:
                    found[f"issue:{issue.number}"] = " ".join(str(issue.title).split())[:200]
        return found

    async def _readings(self, subject: str) -> dict[str, dict[str, str]]:
        """Public primary sources on ``subject`` (a public subject name, nothing else)."""
        try:
            rows = await self.read(subject)
        except Exception as exc:  # noqa: BLE001  # broad-except: no reading: the other sources still run
            logger.info("folio: public sources unreadable ({})", type(exc).__name__)
            return {}
        out: dict[str, dict[str, str]] = {}
        for row in rows:
            text = str(row.get("text") or "")[:READING_CHARS]
            if text.strip():
                out[f"source:{len(out) + 1}"] = {
                    "url": str(row.get("url") or ""),
                    "title": str(row.get("title") or "")[:240],
                    "text": text,
                }
        return out

    async def round(
        self, project: Project, threads: Sequence[str], lines: Mapping[str, list[str]]
    ) -> Round:
        """One round: write, found, judge against the charter (and reshape once), measure
        novelty, rank, and store it all at once. Raises :class:`Unreadable` when an
        answer could not be read (see :meth:`_judge` for the judgement's): then nothing
        is stored."""
        store = self.store
        stamp = now_ms()
        work = Round(new_id(), project.key, stamp)
        current, work.subject, earlier = await asyncio.to_thread(_inputs, store, project.key)
        entries = current[:MAP_SHOWN]
        capability = {f"map:{entry.id}": entry.job for entry in entries}
        need = await self._need(project, threads)
        readings = await self._readings(work.subject)
        principles = list(lines.get("principles") or [])
        limits = list(lines.get("limits") or [])
        raw = await self.ask(
            PROPOSE,
            {
                "charter": {
                    "audience": lines.get("audience") or [],
                    "jobs": lines.get("jobs") or [],
                    "principles": [{"n": i, "text": t} for i, t in enumerate(principles, 1)],
                    "limits": limits,
                    "not": lines.get("not") or [],
                },
                "capabilities": [
                    {"ref": f"map:{entry.id}", "job": entry.job, "area": entry.area}
                    for entry in entries
                ],
                "need": [{"ref": ref, "text": text} for ref, text in need.items()],
                "readings": [
                    {"ref": ref, "title": row["title"], "text": row["text"]}
                    for ref, row in readings.items()
                ],
                "earlier": [job for _key, job, _words in earlier[:EARLIER_SHOWN]],
            },
            max_tokens=PROPOSE_MAX_TOKENS,
        )
        work.calls += 1
        if not isinstance(raw.get("candidates"), list):
            # Not a round in which the model proposed nothing: its answer could not be
            # read (not JSON, or cut off).
            raise Unreadable("the proposal could not be read")
        written, work.unreadable = parse(raw, project=project.key, round_id=work.id, stamp=stamp)
        if work.unreadable and not written:
            # It proposed, but not one entry could be read: no more a round than prose.
            raise Unreadable("no candidate of the proposal could be read")
        texts = {ref: row["url"] or row["title"] for ref, row in readings.items()}
        open_: list[Candidate] = []
        for candidate in written:
            reason = founded(
                candidate,
                need=need,
                capability=capability,
                readings=texts,
                principles=principles,
                limits=limits,
            )
            if candidate.source == "outside":
                candidate.detail["subject"] = work.subject
            if reason is not None:
                candidate.state, candidate.reason = "refused", reason
            else:
                open_.append(candidate)
        work.rows.extend(written)
        open_ = await self._charter(work, open_, limits)
        await asyncio.to_thread(_measure, open_, current, earlier)
        summary = work.summary()
        await asyncio.to_thread(_save, store, work.rows, summary)
        logger.info(
            "folio: opportunities of {}: {} chosen, {} passed, {} duplicate, {} refused of {}",
            project.name,
            summary["chosen"],
            summary["passed"],
            summary["duplicate"],
            summary["refused"],
            summary["written"],
        )
        return work

    async def _check(
        self, work: Round, rows: Sequence[Candidate], limits: Sequence[str]
    ) -> list[Judged | None]:
        """One judgement call per :data:`CHECK_PAIRS` candidate-limit pairs, each with a
        budget sized to what it is asked, so no answer is cut off; ``rows`` in order.
        ``None`` for each candidate of an answer that says nothing plain
        (:func:`plain`): that answer could not be read."""
        per_call = max(1, CHECK_PAIRS // len(limits))
        out: list[Judged | None] = []
        for start in range(0, len(rows), per_call):
            batch = rows[start : start + per_call]
            answer = await self.ask(
                CHECK,
                {
                    "limits": [{"limit": i, "text": text} for i, text in enumerate(limits, 1)],
                    "candidates": [
                        {"candidate": i, "job": row.job, "text": row.text}
                        for i, row in enumerate(batch, 1)
                    ],
                },
                max_tokens=ANSWER_BASE_TOKENS + CHECK_TOKENS_PER_PAIR * len(batch) * len(limits),
            )
            work.calls += 1
            verdicts = crossed(answer, len(batch), limits)
            readable = plain(verdicts, len(limits))
            out.extend(verdicts[i] if readable else None for i in range(1, len(batch) + 1))
        return out

    async def _judge(
        self, work: Round, rows: Sequence[Candidate], limits: Sequence[str]
    ) -> list[Judged]:
        """What the judgement says of each of ``rows``. A candidate whose answer left a
        limit unanswered, and named none it crosses, is asked about once more, and so is
        one whose answer could not be read. What a readable answer said stands when the
        second cannot be read: a limit still unanswered is unanswered. A candidate
        that no answer could be read for, twice, was never judged at all: the round
        could not finish (:class:`Unreadable`)."""
        judged = await self._check(work, rows, limits)
        again = [
            i
            for i, verdict in enumerate(judged)
            if verdict is None or (verdict.unanswered and not verdict.crosses)
        ]
        later = await self._check(work, [rows[i] for i in again], limits) if again else []
        second = dict(zip(again, later, strict=True))
        out: list[Judged] = []
        for i, first in enumerate(judged):
            then = second.get(i)
            if first is None:
                if then is None:
                    raise Unreadable("the judgement could not be read")
                out.append(then)
            else:
                out.append(first if then is None else first.then(then))
        return out

    async def _charter(
        self, work: Round, rows: list[Candidate], limits: Sequence[str]
    ) -> list[Candidate]:
        """Check every hard limit; reshape what crossed one, once, and check it again."""
        if not rows or not limits:
            return rows
        verdicts = await self._judge(work, rows, limits)
        kept: list[Candidate] = []
        refused: list[Candidate] = []
        for row, verdict in zip(rows, verdicts, strict=True):
            if verdict.crosses:
                _refuse(row, verdict, limits, final=False)
                refused.append(row)
            elif verdict.unanswered:
                _refuse(row, verdict, limits, final=True)
            else:
                kept.append(row)
        if not refused:
            return kept
        answer = await self.ask(
            RESHAPE,
            {
                "candidates": [
                    {
                        "candidate": i,
                        "job": row.job,
                        "text": row.text,
                        "limits": row.reason["limits"],
                    }
                    for i, row in enumerate(refused, 1)
                ]
            },
            max_tokens=ANSWER_BASE_TOKENS + RESHAPE_TOKENS_PER_CANDIDATE * len(refused),
        )
        work.calls += 1
        reshaped = _reshapings(work, refused, answer)
        work.rows.extend(reshaped)
        if not reshaped:
            return kept
        verdicts = await self._judge(work, reshaped, limits)
        for row, verdict in zip(reshaped, verdicts, strict=True):
            if verdict.clear:
                kept.append(row)
            else:
                _refuse(row, verdict, limits, final=True)
        return kept


def _refuse(row: Candidate, verdict: Judged, limits: Sequence[str], *, final: bool) -> None:
    """Refuse ``row``: naming the limit the judgement says it crosses (``limit``), or,
    where it named none, the limits it left unanswered (``unjudged``, final: there is
    nothing to reshape it around). A limit no judgement said is crossed is never
    named as crossed."""
    row.state = "refused"
    unanswered = [limits[i - 1] for i in verdict.unanswered]
    if not verdict.crosses:
        row.reason = {"code": "unjudged", "unanswered": unanswered, "final": True}
        return
    row.reason = {
        "code": "limit",
        "limit": limits[verdict.crosses[0][0] - 1],
        "limits": [limits[i - 1] for i, _why in verdict.crosses],
        "why": next((why for _i, why in verdict.crosses if why), ""),
        "final": final,
    }
    if unanswered:
        row.reason["unanswered"] = unanswered


# ------------------------------------------------------------------ the page


def _reshapings(
    work: Round, refused: Sequence[Candidate], answer: Mapping[str, Any]
) -> list[Candidate]:
    """The reshaped version of each refused candidate the answer brought back, as new
    rows after the round's; a refusal whose reshaping did not come back is final.

    An entry is placed by its number alone (an integer naming a refused candidate).
    A placed entry with a job and a text is a reshaping; one that leaves both empty,
    null or out declines it, as if it were left out. Any other entry is counted in
    ``work.unreadable``. Raises :class:`Unreadable` for an answer that is not a list
    of candidates (not JSON, cut off) or none of whose entries can be placed (numbers
    written as text, say): that is no answer that left every candidate out."""
    entries = answer.get("candidates")
    if not isinstance(entries, list):
        raise Unreadable("the reshaping could not be read")
    by_number: dict[int, tuple[str, str]] = {}
    placed = False
    for entry in entries:
        number = _number(entry.get("candidate")) if isinstance(entry, dict) else None
        if number is None or not 1 <= number <= len(refused):
            work.unreadable += 1
            continue
        placed = True
        job = _clean(entry.get("job"), MAX_JOB_CHARS)
        text = _clean(entry.get("text"), MAX_TEXT_CHARS)
        if job and text:
            by_number.setdefault(number, (job, text))
        elif job or text or not all(isinstance(entry.get(k), str | None) for k in ("job", "text")):
            work.unreadable += 1  # neither a reshaping nor a decline
    if entries and not placed:
        raise Unreadable("no entry of the reshaping names a refused candidate")
    reshaped: list[Candidate] = []
    for number, original in enumerate(refused, 1):
        if number not in by_number:
            original.reason["final"] = True  # no reshaping came back: the refusal stands
            continue
        job, text = by_number[number]
        again = Candidate(
            id=new_id(),
            project=original.project,
            round=original.round,
            n=len(work.rows) + len(reshaped) + 1,
            source=original.source,
            move=original.move,
            job=job,
            text=text,
            refs=list(original.refs),
            evidence=[dict(item) for item in original.evidence],
            detail=dict(original.detail),
            reshaped_from=original.id,
            created_ms=original.created_ms,
        )
        original.reason["reshaped_into"] = again.id
        reshaped.append(again)
    return reshaped


def page(store: FolioStore, project: str) -> dict[str, Any]:
    """A project's newest round for ``GET /api/folio``: its counts (``written``, and of
    them ``refused``, ``duplicate``, ``passed``, ``chosen``; never a share) and its rows:
    every ranked one by rank (the chosen are the top of it), then the unranked ones in
    the order written. Before the first round ``round`` is ``null``: none ran yet.
    ``next_ms`` is the earliest time the next round may run as far as the week and any
    wait (:func:`defer`) go; a time at or before now means they let it run now. The end
    of a wait stays once it has passed, so it is 0 only while no round ran and none had
    to wait."""
    last = last_round(store, project)
    rows = (
        candidates(store, project, round_id=str(last.get("id") or ""), limit=PAGE_ROWS)
        if last
        else []
    )
    regular = int(last["at_ms"]) + ROUND_EVERY_MS if last else 0
    return {
        "project": project,
        "round": last or None,
        "next_ms": max(regular, deferred(store, project).get("at_ms", 0)),
        "candidates": [row.to_json() for row in sorted(rows, key=lambda r: (r.rank or 999, r.n))],
    }

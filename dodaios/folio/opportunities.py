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
   asked again, it ends the round unfinished if it still cannot be. One
   reshaping call asks for the same job without crossing that limit, and the
   reshaped candidates are judged again; a second refusal is final.
3. **Novelty.** The distance to the nearest current capability
   (:func:`dodaios.folio.capabilities.nearest`) and to the nearest earlier
   candidate (:func:`closest`), one no judgement left unjudged; below
   :data:`MIN_DISTANCE` it is a duplicate.

What passes is ranked by spread first (:func:`spread`): no two of the top
candidates share a source and a move. At most :data:`PASS_ON` of them are
``chosen`` (:func:`rank`), the ones the next step (feature bets) drafts a case
from (:meth:`Opportunities.cases`).

**Taste** (#2361). A cell is one source with one move. The bets drafted from a
cell's candidates are its record (``record.bet_cells``): the chosen slots go to
the cells the person's decisions favour (``record.taste``: few decided cases,
or bets that were kept), one slot in :data:`LOT_EVERY` to a cell drawn by lot,
and none to a cell that rests (``record.bet_rest``). A round is shown the
person's latest "no"s with their reasons, word for word, and a candidate that
resembles one of them by words (:func:`resembles`) without saying in one
sentence how it differs is refused (``turned_down``).

A round runs only for a project whose charter is in force, whose capability map
is complete, with room in its build queue and a free model seat, and at most once
in :data:`ROUND_EVERY_MS`. A round that could not finish (no seat answered, or the
proposal or the judgement could not be read) stores nothing and waits
:data:`RETRY_MS`, doubling, before it runs again (:func:`defer`). Every call goes
the way research asks (:func:`dodaios.folio.investigate.answer`): a subscription
or a local model, never a per-token key, yielding to the person's own sessions.

The table ``opportunities`` lives in ``folio.db`` and belongs to this module (the
store lends its connection, as for the capability map). Nothing here is a
surface a learner can tune (``dodaios/self_change/surfaces.py``): the numbers
are fixed in code.
"""

from __future__ import annotations

import asyncio
import json
import math
import random
from collections import Counter
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from loguru import logger

from dodaios.core.trigger_context import CapacityDeferred

from . import bets, capabilities, charter, record, sources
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
#: Refs one candidate may cite.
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
#: Earlier candidates' jobs the round is shown, so it does not repeat them.
EARLIER_SHOWN: Final[int] = 40
#: Earlier candidates a new one is compared with (the newest).
EARLIER_COMPARED: Final[int] = 1_000
#: Characters of one public reading the round is shown.
READING_CHARS: Final[int] = 2_000
#: Room for 24 candidates of two sentences each.
PROPOSE_MAX_TOKENS: Final[int] = 5_000
#: Rows of the newest round ``GET /api/folio`` carries per project.
PAGE_ROWS: Final[int] = 60
#: A request counted at least this often by the self-build loop is a need.
NOTICED_TIMES: Final[int] = 2
#: Candidate-limit pairs one judgement call is asked about. Each verdict is about
#: 60 tokens of indented JSON with its reason, so 48 of them fit the call's budget
#: with room to spare; a round with more is judged in several calls.
CHECK_PAIRS: Final[int] = 48
#: The budget of a judgement call: this much for the answer's frame, and
#: :data:`CHECK_TOKENS_PER_PAIR` for every pair it is asked about.
CHECK_BASE_TOKENS: Final[int] = 600
#: A verdict with a one-sentence reason, indented, at about 3 characters a token.
CHECK_TOKENS_PER_PAIR: Final[int] = 60
#: A round that could not finish (no seat answered, or the proposal or the
#: judgement could not be read) is tried again after an hour, so the large proposal
#: call is not repeated every research pass and discovery takes the passes in between.
RETRY_MS: Final[int] = 3_600_000
#: The wait doubles with every such round in a row, up to a day: a seat that never
#: finishes the round costs one attempt a day.
RETRY_MAX_MS: Final[int] = 86_400_000
#: One chosen slot in this many goes to a cell drawn by lot (#2361): counted over the cases
#: drafted for the project, so every third case the person sees comes from a cell the
#: record did not pick, and a cell the first answers put low still gets heard.
LOT_EVERY: Final[int] = 3
#: What seeds the lot, with the project and the slot's place: the same slot draws the same.
LOT_SEED: Final[str] = "folio-opportunity-lot"
#: A candidate resembles a case the person turned down when its job and the case's title,
#: or the job the case was drafted from, have at least this Dice score over their words
#: (:func:`likeness`, 0 to 1): "export a month to the calendar" resembles "export the week
#: as a calendar file" (0.57, two words of three and four), "export the week as a calendar
#: file offline" resembles it too (0.89). Each case is measured on its own, so whether a
#: candidate resembles one never depends on which other cases the person turned down.
RESEMBLES: Final[float] = 0.4
#: ... sharing at least this many of those words: one word in common ("share a board with a
#: link" and "read the board aloud") is the project's subject, not a resemblance.
RESEMBLES_SHARED: Final[int] = 2
#: One sentence on how a candidate differs from a case the person turned down.
MAX_DIFFERS_CHARS: Final[int] = 240
#: A draft refused for these is asked again on a later pass: there was no room for a case
#: (the person's cases wait), or the candidate has its case already. Any other refusal is
#: about what the draft says, and the candidate is owed no other draft.
DRAFT_AGAIN: Final[frozenset[str]] = frozenset({"bet_too_many_cases", "bet_opportunity_taken"})

_META_ROUND: Final[str] = "opportunities.round."
_META_SUBJECTS: Final[str] = "opportunities.subjects."
_META_RETRY: Final[str] = "opportunities.retry."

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
turned_down lists cases the person said no to, by number, each with their reason in their own
words. A candidate that resembles one of them must say in one sentence how it differs from
each one it resembles, in differs: [{{case, how}}].
Return {{candidates: [{{source, move, job, text, refs, field, inverts, differs}}]}} with at most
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

_TABLE: Final[str] = """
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
    distance      REAL NOT NULL DEFAULT 1.0,
    rank          INTEGER NOT NULL DEFAULT 0,
    created_ms    INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS opportunities_project ON opportunities(project, created_ms);
"""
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
    #: To the nearest capability or earlier candidate, 0 (the same words) to 1 (none shared).
    distance: float = 1.0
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
            "distance": round(self.distance, 3),
            "rank": self.rank,
            "at_ms": self.created_ms,
        }


# ------------------------------------------------------------------ the table


def _ensure(store: FolioStore) -> None:
    conn, lock = store.database()
    with lock:
        conn.executescript(_TABLE)
        conn.commit()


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
        distance=float(row[13]),
        rank=int(row[14]),
        created_ms=int(row[15]),
    )


def candidates(
    store: FolioStore,
    project: str,
    *,
    states: Sequence[str] = STATES,
    round_id: str = "",
    limit: int = EARLIER_COMPARED,
) -> list[Candidate]:
    """A project's stored candidates, the newest round first and in its order."""
    _ensure(store)
    conn, lock = store.database()
    marks = ", ".join("?" for _ in states)
    where = "project = ? AND state IN (" + marks + ")" + (" AND round = ?" if round_id else "")
    args: list[Any] = [project, *states, *([round_id] if round_id else []), int(limit)]
    with lock:
        rows = conn.execute(
            f"SELECT {_COLS} FROM opportunities WHERE {where}"  # noqa: S608 - fixed columns, bound values
            " ORDER BY created_ms DESC, n LIMIT ?",
            args,
        ).fetchall()
    return [_row(row) for row in rows]


def _earlier(store: FolioStore, project: str) -> list[Candidate]:
    """The earlier candidates a round is shown and measures novelty against: all but
    those no judgement could judge (``unjudged``), which may come again."""
    return [row for row in candidates(store, project) if row.reason.get("code") != "unjudged"]


def chosen(store: FolioStore, project: str) -> list[dict[str, Any]]:
    """What the newest round passed on: at most :data:`PASS_ON`, best first. The
    feature bets read this (``id``, ``title``, ``text``, ``source``, ``move``)."""
    last = last_round(store, project)
    if not last:
        return []
    rows = candidates(store, project, states=("chosen",), round_id=str(last.get("id") or ""))
    return [row.to_json() for row in sorted(rows, key=lambda row: row.rank)]


def _save(store: FolioStore, rows: Sequence[Candidate], summary: dict[str, Any]) -> None:
    """Write a whole round at once, with its summary: a round that stopped half way
    leaves nothing."""
    _ensure(store)
    conn, lock = store.database()
    with lock:
        conn.executemany(
            f"INSERT OR REPLACE INTO opportunities ({_COLS})"  # noqa: S608 - fixed columns
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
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
                    float(row.distance),
                    row.rank,
                    row.created_ms,
                )
                for row in rows
            ],
        )
        conn.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?)"
            " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (_META_ROUND + summary["project"], json.dumps(summary)),
        )
        # A round that finished ends the wait of the ones that could not.
        conn.execute("DELETE FROM meta WHERE key = ?", (_META_RETRY + summary["project"],))
        conn.commit()


def last_round(store: FolioStore, project: str) -> dict[str, Any]:
    """The summary of a project's newest round, ``{}`` before the first."""
    found = _loads(store.meta(_META_ROUND + project), {})
    return found if isinstance(found.get("at_ms"), int) else {}


def deferred(store: FolioStore, project: str) -> dict[str, int]:
    """The wait of a round that could not finish: ``{"at_ms", "times"}``, when it may
    run again and how many rounds in a row did not finish; ``{}`` when none waits."""
    found = _loads(store.meta(_META_RETRY + project), {})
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
    store.set_meta(_META_RETRY + project, json.dumps({"at_ms": at, "times": times}))
    return at


def due(store: FolioStore, project: str, stamp: int) -> bool:
    """At most one round per project in :data:`ROUND_EVERY_MS`, none while a round that
    could not finish waits (:func:`defer`), and none with a bets share of zero
    (``bets.may_discover``'s first rule; its second, a discovery within the share's seven
    days, is this weekly cadence already)."""
    if bets.shares(store, project)["bets"] <= 0:
        return False
    last = last_round(store, project)
    if last and stamp - int(last["at_ms"]) < ROUND_EVERY_MS:
        return False
    return stamp >= deferred(store, project).get("at_ms", 0)


def _undefer(store: FolioStore, project: str) -> None:
    """End the wait of a round or a drafting that could not finish."""
    conn, lock = store.database()
    with lock:
        conn.execute("DELETE FROM meta WHERE key = ?", (_META_RETRY + project,))
        conn.commit()


def undrafted(store: FolioStore, project: str) -> list[Candidate]:
    """The chosen candidates of the newest round a case is still owed for, best first:
    none has a bet (``bets.Bet.opportunity``) and no draft of it was refused. Drafting
    that stopped half way (the person took the seat, no seat answered) or found no room
    leaves them; :meth:`Opportunities.step` drafts them before any new round."""
    last = last_round(store, project)
    if not last:
        return []
    rows = candidates(store, project, states=("chosen",), round_id=str(last.get("id") or ""))
    have = {bet.opportunity for bet in bets.bets(store, project) if bet.opportunity}
    return sorted(
        (row for row in rows if row.id not in have and "draft" not in row.detail),
        key=lambda row: row.rank,
    )


def _draft_refused(store: FolioStore, row: Candidate, code: str) -> None:
    """Mark that the checks refused the case drafted from ``row`` (``code``): it is owed
    no other draft."""
    row.detail["draft"] = {"refused": code}
    conn, lock = store.database()
    with lock:
        conn.execute(
            "UPDATE opportunities SET detail = ? WHERE id = ?",
            (json.dumps(row.detail, ensure_ascii=False), row.id),
        )
        conn.commit()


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
    """The candidates of an answer, at most :data:`PER_SOURCE` per source. Returns them
    and how many entries could not be read (no known source or move, no job or text)."""
    rows = raw.get("candidates")
    found: list[Candidate] = []
    unreadable = 0
    per: Counter[str] = Counter()
    for entry in (rows if isinstance(rows, list) else [])[: ROUND_CANDIDATES * 2]:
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
        differs = _differs(entry.get("differs"))
        if differs:
            detail["differs"] = differs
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
                refs=list(
                    dict.fromkeys(
                        ref.strip()
                        for ref in (refs if isinstance(refs, list) else [])
                        if isinstance(ref, str) and ref.strip()
                    )
                )[:MAX_REFS],
                detail=detail,
                created_ms=stamp,
            )
        )
    return found, unreadable


def _differs(raw: Any) -> list[dict[str, Any]]:
    """``[{"case": n, "how": sentence}]`` as written, one per case number, the sentence
    cut to :data:`MAX_DIFFERS_CHARS`; entries without a number or a sentence are left out."""
    found: dict[int, str] = {}
    for entry in raw if isinstance(raw, list) else []:
        number = _number(entry.get("case")) if isinstance(entry, dict) else None
        how = _clean(entry.get("how"), MAX_DIFFERS_CHARS) if isinstance(entry, dict) else ""
        if number is not None and how and number not in found:
            found[number] = how
    return [{"case": number, "how": how} for number, how in found.items()]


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
    it keeps it. Fills its evidence from the refs that hold.

    * ``need`` cites only the person's own actions: refs of ``need`` and nothing else;
    * ``adjacent`` cites two different capabilities of the map;
    * ``outside`` cites a public reading of this round;
    * ``transfer`` names the field it borrows from;
    * the move ``invert`` names one of the charter's principles, never a limit.
    """
    known = {**need, **capability, **readings}
    candidate.evidence = [
        {"ref": ref, "text": known[ref]} for ref in candidate.refs if ref in known
    ]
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
            return {"code": "need_not_person", "refs": foreign}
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
                said[(number, limit)] = (level, inv.text_field(row, "why", 240))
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


def scores(job: str, others: Sequence[tuple[str, str]]) -> list[tuple[str, str, float]]:
    """How near each of ``others`` (``(id, text)``) is to ``job`` by words, as
    ``(id, text, score)`` in their order, 0 (no word shared) to 1.

    The capability map's measure (:meth:`capabilities.CapabilityMap.nearest`): a
    weighted Dice coefficient over the words that can name a job, a word weighing
    ``log(1 + (N - n + 0.5) / (n + 0.5))`` when ``n`` of the ``N`` others hold it."""
    query = capabilities._words(job)
    bags = [(key, text, capabilities._words(text)) for key, text in others]
    if not query or not bags:
        return [(key, text, 0.0) for key, text in others]
    held: Counter[str] = Counter(word for _key, _text, bag in bags for word in bag)
    total = len(bags)

    def weight(word: str) -> float:
        n = held.get(word, 0)
        return math.log(1 + (total - n + 0.5) / (n + 0.5))

    asked = sum(weight(word) for word in query)
    out: list[tuple[str, str, float]] = []
    for key, text, bag in bags:
        shared = query & bag
        score = (
            2 * sum(weight(w) for w in shared) / (asked + sum(weight(w) for w in bag))
            if shared
            else 0.0
        )
        out.append((key, text, score))
    return out


def closest(job: str, others: Sequence[tuple[str, str]]) -> tuple[str, str, float]:
    """The one of ``others`` (``(id, job)``) whose job is nearest to ``job`` by words
    (:func:`scores`), as ``(id, job, score)``; ``("", "", 0.0)`` when none shares a word."""
    best: tuple[str, str, float] = ("", "", 0.0)
    for key, text, score in scores(job, others):
        if score > best[2]:
            best = (key, text, score)
    return best


def novelty(
    cmap: capabilities.CapabilityMap, project: str, job: str, earlier: Sequence[tuple[str, str]]
) -> tuple[float, dict[str, Any]]:
    """The distance of ``job`` to the nearest current capability of the map
    (:meth:`capabilities.CapabilityMap.nearest`) and to the nearest earlier candidate
    (:func:`closest`), whichever is nearer, and what it is nearest to. A stale entry
    is a capability the project lost, so only current ones count."""
    near = next(
        (
            found
            for found in cmap.nearest(project, job, limit=capabilities.NEAREST)
            if found.entry.state == "current"
        ),
        None,
    )
    to_map = 1.0 - near.score if near is not None else 1.0
    key, text, score = closest(job, earlier)
    to_earlier = 1.0 - score
    if near is not None and to_map <= to_earlier:
        return to_map, {"of": "capability", "id": near.entry.id, "job": near.entry.job}
    if key:
        return to_earlier, {"of": "candidate", "id": key, "job": text}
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
                -c.distance,
                c.n,
            ),
        )
        order.append(best)
        rest.remove(best)
    return order


# ------------------------------------------------------------------ taste (#2361)


def _cell(candidate: Candidate) -> record.BetCellKey:
    return (candidate.source, candidate.move)


def lot_slot(place: int) -> bool:
    """Whether the chosen slot at ``place`` (from 0, over the cases drafted for the
    project) goes to a cell drawn by lot: the last of every :data:`LOT_EVERY`."""
    return place % LOT_EVERY == LOT_EVERY - 1


def draw(project: str, place: int, cells: Sequence[record.BetCellKey]) -> record.BetCellKey:
    """The cell the lot gives the slot at ``place``: one of ``cells``, each as likely. Seeded
    with the project and the place, so the same slot draws the same."""
    pool = sorted(set(cells))
    luck = random.Random(f"{LOT_SEED}:{project}:{place}")  # noqa: S311 - a seeded lot, not a secret
    return pool[luck.randrange(len(pool))]


def rank(
    passed: Sequence[Candidate],
    cells: Mapping[record.BetCellKey, record.BetCell],
    resting: Mapping[record.BetCellKey, Any],
    *,
    project: str,
    shown: int,
) -> list[Candidate]:
    """Choose from ``passed`` and rank it; returns the chosen, best first.

    At most :data:`PASS_ON` slots, no two from the same cell and none from a cell that
    rests. The slot at place ``shown + i`` (``shown``: the cases drafted for the project so
    far) goes to a cell drawn by lot when :func:`lot_slot` says so (its candidate is marked
    ``detail["drawn"]``), else to the cell the person's decisions favour most
    (``record.taste``), among equals the one with fewer decided cases, then the order of
    :func:`spread`. In a drawn cell the candidate first in spread order stands. Every
    passed candidate gets its ``rank``: the chosen first, then the rest by spread."""
    order = spread(passed)
    place = {id(row): i for i, row in enumerate(order)}

    def favour(row: Candidate) -> tuple[Any, ...]:
        cell = cells.get(_cell(row))
        return (-record.taste(cell), cell.decided if cell else 0, place[id(row)])

    chosen: list[Candidate] = []
    used: set[record.BetCellKey] = set()
    for slot in range(PASS_ON):
        open_ = [row for row in order if _cell(row) not in used and _cell(row) not in resting]
        if not open_:
            break
        if lot_slot(shown + slot):
            cell = draw(project, shown + slot, [_cell(row) for row in open_])
            best = next(row for row in open_ if _cell(row) == cell)
            best.detail["drawn"] = True
        else:
            best = min(open_, key=favour)
        chosen.append(best)
        used.add(_cell(best))
    picked = {id(row) for row in chosen}
    for number, row in enumerate([*chosen, *(r for r in order if id(r) not in picked)], 1):
        row.rank = number
    return chosen


def likeness(job: str, text: str) -> float:
    """How alike ``job`` and ``text`` are by words, 0 to 1: the Dice coefficient over the
    words that can name a job (``capabilities._words``), 0 when they share fewer than
    :data:`RESEMBLES_SHARED`. The two texts alone decide it: no other text weighs in."""
    mine, theirs = capabilities._words(job), capabilities._words(text)
    shared = len(mine & theirs)
    if shared < RESEMBLES_SHARED:
        return 0.0
    return 2 * shared / (len(mine) + len(theirs))


def resembles(
    job: str, turned: Sequence[Mapping[str, Any]]
) -> list[tuple[int, Mapping[str, Any], float]]:
    """The cases the person turned down (numbered from 1, as a round shows them) that
    ``job`` resembles by words: a :func:`likeness` of at least :data:`RESEMBLES` to the
    case's title or to the job of the candidate it was drafted from, whichever is nearer.
    Each case on its own: the others the person turned down change nothing."""
    found: list[tuple[int, Mapping[str, Any], float]] = []
    for number, case in enumerate(turned, 1):
        score = max(
            likeness(job, str(case.get("title") or "")),
            likeness(job, str(case.get("job") or "")),
        )
        if score >= RESEMBLES:
            found.append((number, case, score))
    return found


def unaddressed(candidate: Candidate, turned: Sequence[Mapping[str, Any]]) -> dict[str, Any] | None:
    """Why ``candidate`` is refused for resembling a case the person turned down without
    saying how it differs from it (``differs`` names the case's number with a sentence);
    ``None`` when it resembles none, or says how it differs from each it resembles."""
    said = {
        entry.get("case")
        for entry in candidate.detail.get("differs") or []
        if isinstance(entry, dict) and entry.get("how")
    }
    for number, case, score in resembles(candidate.job, turned):
        if number not in said:
            return {
                "code": "turned_down",
                "case": str(case.get("id") or ""),
                "title": str(case.get("title") or ""),
                "reason": str(case.get("reason") or ""),
                "score": round(score, 3),
            }
    return None


def _name_cases(candidate: Candidate, turned: Sequence[Mapping[str, Any]]) -> None:
    """Name the bet behind each case number a candidate's ``differs`` gives; a number the
    round did not show is left out."""
    named = []
    for entry in candidate.detail.get("differs") or []:
        number = entry.get("case")
        if isinstance(number, int) and 1 <= number <= len(turned):
            named.append({**entry, "bet": str(turned[number - 1].get("id") or "")})
    if named:
        candidate.detail["differs"] = named
    else:
        candidate.detail.pop("differs", None)


def _turned_down_shown(known: Taste) -> list[dict[str, Any]]:
    """The person's latest "no"s as a round is shown them: numbered, in their own words."""
    return [
        {
            "case": number,
            "title": case["title"],
            "problem": case["problem"],
            "reason": case["reason"],
        }
        for number, case in enumerate(known.turned, 1)
    ]


def _screen(
    written: Sequence[Candidate],
    known: Taste,
    *,
    subject: str,
    need: Mapping[str, str],
    capability: Mapping[str, str],
    readings: Mapping[str, str],
    principles: Sequence[str],
    limits: Sequence[str],
) -> list[Candidate]:
    """Refuse each written candidate that breaks the evidence rule of its source or move,
    or resembles a case the person turned down without saying how it differs; returns
    the rest."""
    open_: list[Candidate] = []
    for candidate in written:
        reason = founded(
            candidate,
            need=need,
            capability=capability,
            readings=readings,
            principles=principles,
            limits=limits,
        )
        if candidate.source == "outside":
            candidate.detail["subject"] = subject
        if reason is None:
            reason = unaddressed(candidate, known.turned)
        _name_cases(candidate, known.turned)
        if reason is not None:
            candidate.state, candidate.reason = "refused", reason
        else:
            open_.append(candidate)
    return open_


@dataclass
class Taste:
    """What the person made of a project's bets, as a round reads it."""

    #: Per cell of bets, its record (``record.bet_cells``).
    cells: dict[record.BetCellKey, record.BetCell] = field(default_factory=dict)
    #: The cells that rest now, with since when, until when and why.
    resting: dict[record.BetCellKey, dict[str, Any]] = field(default_factory=dict)
    #: Cases drafted from the project's opportunities so far: where the next slot stands.
    shown: int = 0
    #: The person's latest "no"s, newest first, each with the job of its candidate.
    turned: list[dict[str, Any]] = field(default_factory=list)


def linked(store: FolioStore, project: str, ids: Sequence[str]) -> dict[str, tuple[str, str, str]]:
    """``{id: (source, move, job)}`` of the project's candidates among ``ids``."""
    wanted = sorted({key for key in ids if key})
    if not wanted:
        return {}
    _ensure(store)
    conn, lock = store.database()
    found: dict[str, tuple[str, str, str]] = {}
    for start in range(0, len(wanted), 400):
        chunk = wanted[start : start + 400]
        marks = ", ".join("?" for _ in chunk)
        with lock:
            rows = conn.execute(
                "SELECT id, source, move, job FROM opportunities"  # noqa: S608 - fixed columns, bound values
                f" WHERE project = ? AND id IN ({marks})",
                [project, *chunk],
            ).fetchall()
        found.update({str(r[0]): (str(r[1]), str(r[2]), str(r[3])) for r in rows})
    return found


def taste(store: FolioStore, project: str, stamp: int) -> Taste:
    """Read the project's bets as a round needs them. Blocking; counts only."""
    every = bets.bets(store, project)
    links = linked(store, project, [bet.opportunity for bet in every])
    cells = record.bet_cells(every, {key: (v[0], v[1]) for key, v in links.items()})
    resting = {key: found for key, cell in cells.items() if (found := record.bet_rest(cell, stamp))}
    turned = [
        {**row, "job": links.get(str(row["opportunity"]), ("", "", ""))[2]}
        for row in record.turned_down(every)
    ]
    shown = sum(1 for bet in every if bet.opportunity)
    return Taste(cells=cells, resting=resting, shown=shown, turned=turned)


def bets_record(store: FolioStore, project: str, stamp: int) -> dict[str, Any]:
    """The project's record of bets for ``GET /api/folio`` (``record.bets_json``)."""
    every = bets.bets(store, project)
    links = linked(store, project, [bet.opportunity for bet in every])
    return record.bets_json(every, {key: (v[0], v[1]) for key, v in links.items()}, stamp)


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
    read = [s for s in _loads(store.meta(_META_SUBJECTS + project), []) if isinstance(s, str)]

    def last_read(subject: str) -> int:
        return max((i for i, s in enumerate(read) if s == subject), default=-1)

    return min(pool, key=lambda subject: (last_read(subject), pool.index(subject)))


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

    async def ask(self, instruction: str, data: Any, max_tokens: int = 2_600) -> dict[str, Any]:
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
        """Run a round for ``project`` when one may run, or draft the cases a stored round
        still owes. True when it took research's slot (it asked a model).

        Nothing runs, and nothing is stored or logged as a failure, when the build
        queue is full, the person's share for bets is zero, ``bets.MAX_CASES`` cases
        wait for the person already, the charter is not in force, no seat is free, or
        one that could not finish waits (:func:`defer`). A new round also waits
        :data:`ROUND_EVERY_MS` after the last and for a complete map.

        After a stored round, a case is drafted from each chosen candidate while there
        is room (:meth:`cases`). A chosen candidate of the newest round that has no case
        yet (:func:`undrafted`: drafting stopped half way, or there was no room) is
        drafted on a later pass, before any new round.

        When the person takes the seat mid-round or mid-drafting, :class:`ForegroundActive`
        goes up to the loop, which waits for them as for any research step. When no seat
        answers (a seat that was free gave nothing, even while another is the person's),
        the round or the drafting waits (:func:`defer`) and the :class:`CapacityDeferred`
        goes up to the loop, which backs off as for a discovery the seat did not answer;
        the passes in between go to discovery. An answer that could not be read
        (:class:`Unreadable`) waits the same way; it took research's slot, so the pass is
        over. A round that stops before it is stored leaves nothing; one that stops while
        drafting keeps what it stored and drafted, and its other chosen candidates wait
        for a pass."""
        if room <= 0 or project.blocked:
            return False
        stamp = now_ms()
        # A bets share of zero stops discovery and the drafting a round still owes (``due``
        # says the same for the page).
        if (await asyncio.to_thread(bets.shares, self.store, project.key))["bets"] <= 0:
            return False
        if await asyncio.to_thread(self._waiting, project.key) >= bets.MAX_CASES:
            return False
        owed = await asyncio.to_thread(undrafted, self.store, project.key)
        if owed:
            if stamp < (await asyncio.to_thread(deferred, self.store, project.key)).get("at_ms", 0):
                return False
        elif not await asyncio.to_thread(due, self.store, project.key, stamp):
            return False
        lines = await asyncio.to_thread(charter.in_force, self.store.path, project.key)
        if lines is None:
            return False
        if not owed and not await asyncio.to_thread(self.map_complete, project.key):
            return False
        if not await asyncio.to_thread(self.seat_free):
            return False
        try:
            if not owed:
                work = await self.round(project, threads, lines)
                # It counts against the bets share of self-started work (``bets.within_shares``).
                await asyncio.to_thread(bets.note_discovery, self.store, project.key, work.at_ms)
                owed = [row for row in work.rows if row.state == "chosen"]
            await self.cases(project, owed, lines)
        except ForegroundActive:
            raise  # the person took the seat: the loop waits, as for research
        except (CapacityDeferred, Unreadable) as exc:
            # A round that stopped is not stored or counted and the week is not used up; a
            # drafting that stopped keeps its round, and the rest of it waits (``undrafted``).
            until = await asyncio.to_thread(defer, self.store, project.key, now_ms())
            logger.info("folio: opportunities of {} wait until {} ({})", project.name, until, exc)
            if isinstance(exc, CapacityDeferred):
                raise  # no seat answered: research backs off as well
        return True

    def _waiting(self, project: str) -> int:
        return len(bets.bets(self.store, project, stages=("case",)))

    async def cases(
        self, project: Project, owed: Sequence[Candidate], lines: Mapping[str, list[str]]
    ) -> list[bets.Bet]:
        """Draft a case from each of ``owed`` (chosen candidates without a case), best first,
        while fewer than ``bets.MAX_CASES`` cases wait: one model call each (``bets.draft``,
        through :meth:`ask`). A case starts nothing; it waits for the person. A draft the
        checks refuse is logged and marked (``detail["draft"]``), so it is not asked
        again; a candidate without room stays owed (:func:`undrafted`). A finished pass
        ends the wait of one no seat answered (:func:`defer`)."""
        chosen = sorted(owed, key=lambda r: r.rank)
        room = bets.MAX_CASES - await asyncio.to_thread(self._waiting, project.key)
        jobs = [
            entry.job
            for entry in capabilities.CapabilityMap(self.store).entries(
                project.key, states=("current",)
            )[:MAP_SHOWN]
        ]
        drafted: list[bets.Bet] = []
        for row in chosen[: max(0, room)]:
            try:
                bet = await bets.draft(
                    self.store,
                    project,
                    row.to_json(),
                    self.deps.config(),
                    in_force=lines,
                    capabilities=jobs,
                    ask=self.ask,
                )
            except bets.Refused as exc:
                logger.info("folio: no case drafted from candidate {} ({})", row.id, exc)
                if str(exc) not in DRAFT_AGAIN:
                    await asyncio.to_thread(_draft_refused, self.store, row, str(exc))
                continue
            drafted.append(bet)
        await asyncio.to_thread(_undefer, self.store, project.key)
        if drafted:
            self.deps.changed()
        return drafted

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
        novelty, rank, and store it all at once. Raises :class:`Unreadable` when the
        proposal or the judgement could not be read: then nothing is stored."""
        store = self.store
        stamp = now_ms()
        work = Round(new_id(), project.key, stamp)
        cmap = capabilities.CapabilityMap(store)
        entries = cmap.entries(project.key, states=("current",))[:MAP_SHOWN]
        capability = {f"map:{entry.id}": entry.job for entry in entries}
        need = await self._need(project, threads)
        work.subject = _subject(store, project.key)
        readings = await self._readings(work.subject)
        earlier = _earlier(store, project.key)
        known = await asyncio.to_thread(taste, store, project.key, stamp)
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
                "earlier": [row.job for row in earlier[:EARLIER_SHOWN]],
                "turned_down": _turned_down_shown(known),
            },
            max_tokens=PROPOSE_MAX_TOKENS,
        )
        work.calls += 1
        if not isinstance(raw.get("candidates"), list):
            # Not a round in which the model proposed nothing: its answer could not be
            # read (not JSON, or cut off).
            raise Unreadable("the proposal could not be read")
        written, work.unreadable = parse(raw, project=project.key, round_id=work.id, stamp=stamp)
        open_ = _screen(
            written,
            known,
            subject=work.subject,
            need=need,
            capability=capability,
            readings={ref: row["url"] or row["title"] for ref, row in readings.items()},
            principles=principles,
            limits=limits,
        )
        work.rows.extend(written)
        open_ = await self._charter(work, open_, limits)
        self._novelty(work, open_, earlier, known)
        await asyncio.to_thread(_save, store, work.rows, work.summary())
        read = [
            s for s in _loads(store.meta(_META_SUBJECTS + project.key), []) if isinstance(s, str)
        ]
        store.set_meta(_META_SUBJECTS + project.key, json.dumps([*read, work.subject][-60:]))
        summary = work.summary()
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
        self, work: Round, rows: Sequence[Candidate], limits: Sequence[str], *, last: bool
    ) -> list[Judged]:
        """One judgement call per :data:`CHECK_PAIRS` candidate-limit pairs, each with a
        budget sized to what it is asked, so no answer is cut off; ``rows`` in order.
        An answer that says nothing plain (:func:`plain`) leaves its candidates
        unanswered; on the ``last`` asking it raises :class:`Unreadable`."""
        per_call = max(1, CHECK_PAIRS // len(limits))
        out: list[Judged] = []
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
                max_tokens=CHECK_BASE_TOKENS + CHECK_TOKENS_PER_PAIR * len(batch) * len(limits),
            )
            work.calls += 1
            verdicts = crossed(answer, len(batch), limits)
            if last and not plain(verdicts, len(limits)):
                raise Unreadable("the judgement could not be read")
            out.extend(verdicts[i] for i in range(1, len(batch) + 1))
        return out

    async def _judge(
        self, work: Round, rows: Sequence[Candidate], limits: Sequence[str]
    ) -> list[Judged]:
        """What the judgement says of each of ``rows``. A candidate whose answer left a
        limit unanswered, and named none it crosses, is asked about once more; an
        answer that could not be read at all leaves all of its candidates so."""
        judged = await self._check(work, rows, limits, last=False)
        again = [
            i for i, verdict in enumerate(judged) if verdict.unanswered and not verdict.crosses
        ]
        if again:
            later = await self._check(work, [rows[i] for i in again], limits, last=True)
            for i, verdict in zip(again, later, strict=True):
                judged[i] = judged[i].then(verdict)
        return judged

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

    def _novelty(
        self,
        work: Round,
        rows: Sequence[Candidate],
        earlier: Sequence[Candidate],
        known: Taste | None = None,
    ) -> None:
        """Mark duplicates; choose by the person's taste and the lot, and rank (:func:`rank`).
        A reshaped candidate that resembles a turned-down case without saying how it
        differs is refused first, as a written one was before the charter."""
        known = known or Taste()
        cmap = capabilities.CapabilityMap(self.store)
        compared = [(row.id, row.job) for row in earlier]
        passed: list[Candidate] = []
        for row in sorted(rows, key=lambda r: r.n):
            if row.reshaped_from:
                refusal = unaddressed(row, known.turned)
                if refusal is not None:
                    row.state, row.reason = "refused", refusal
                    continue
            distance, near = novelty(cmap, work.project, row.job, compared)
            row.distance = round(distance, 3)
            if distance < MIN_DISTANCE:
                row.state = "duplicate"
                row.reason = {"code": "duplicate", **near, "distance": row.distance}
                continue
            row.state = "passed"
            rests = known.resting.get(_cell(row))
            if rests is not None:
                row.reason = {
                    "code": "cell_rests",
                    "since_ms": rests["since_ms"],
                    "until_ms": rests["until_ms"],
                }
            passed.append(row)
            compared.append((row.id, row.job))
        for row in rank(
            passed, known.cells, known.resting, project=work.project, shown=known.shown
        ):
            row.state = "chosen"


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
    rows after the round's; a refusal whose reshaping did not come back is final."""
    reshaped: list[Candidate] = []
    entries = answer.get("candidates")
    by_number: dict[int, Mapping[str, Any]] = {}
    for entry in entries if isinstance(entries, list) else []:
        number = _number(entry.get("candidate")) if isinstance(entry, dict) else None
        if number is not None and 1 <= number <= len(refused) and number not in by_number:
            by_number[number] = entry
    for number, original in enumerate(refused, 1):
        entry = by_number.get(number)
        job = _clean(entry.get("job"), MAX_JOB_CHARS) if entry else ""
        text = _clean(entry.get("text"), MAX_TEXT_CHARS) if entry else ""
        if not job or not text:
            original.reason["final"] = True  # no reshaping came back: the refusal stands
            continue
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
    them ``refused``, ``duplicate``, ``passed``, ``chosen``; never a share) and its rows,
    what was chosen first. Before the first round ``round`` is ``null``: none ran yet.
    ``next_ms`` is when the next may run, 0 when it may run now and none ran yet."""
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

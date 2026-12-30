"""``folio.db``: everything Folio knows, in one SQLite file in the data directory.

| Table | Holds |
| --- | --- |
| ``projects`` | one row per library project: the person's choice, the mode, the activity |
| ``proposals`` | work Dodaios proposes for a project, with the prompt for a coding agent |
| ``runs`` | one coding run per started proposal: branch, thread, checks, pull request |
| ``journal`` | what happened to a run, one dated line per step (never changed) |
| ``checks`` | commands that proved a change before, reused for a later change in that area |
| ``lessons`` | what a run that did not merge as built taught and what it still established |
| ``rests`` | a source of proposals Folio starts nothing from for a while, with the counts |
| ``goals`` | the measurable goals Folio set itself, open and settled, with their numbers |
| ``capabilities`` | what a project can do today, as jobs with evidence (``capabilities.py``) |
| ``meta`` | single values: paused, the first visit, holds |

No embeddings and no vector index: look-ups are by project, by path prefix and
by words. A run keeps the cell it was started in, and the level of that cell;
how it ended (whether the person corrected it, how many follow-up orders it
needed) is also kept in columns, so a cell's runs are counted over an index.

The table ``charters`` is in this file too, but belongs to :mod:`.charter`, which
creates and reads it on its own connection. So is ``decisions``, Folio's decision
log, which belongs to :mod:`.decisions` and uses this store's connection.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Final

from dodaios.core.redact import redact_secrets

DB_NAME: Final[str] = "folio.db"

PROPOSAL_OPEN: Final[tuple[str, ...]] = ("proposed", "queued", "running", "review")
RUN_SETTLED: Final[tuple[str, ...]] = ("merged", "closed", "failed", "declined", "stopped")

_SCHEMA: Final[str] = """
CREATE TABLE IF NOT EXISTS projects (
    key         TEXT PRIMARY KEY,
    folder      TEXT NOT NULL,
    name        TEXT NOT NULL DEFAULT '',
    repo        TEXT NOT NULL DEFAULT '',
    choice      TEXT NOT NULL DEFAULT 'auto',
    mode        INTEGER NOT NULL DEFAULT 1,
    active      INTEGER NOT NULL DEFAULT 0,
    activity    TEXT NOT NULL DEFAULT '{}',
    blocked     TEXT NOT NULL DEFAULT '',
    has_tests   INTEGER NOT NULL DEFAULT 0,
    gone        INTEGER NOT NULL DEFAULT 0,
    scouted_ms  INTEGER NOT NULL DEFAULT 0,
    explored_ms INTEGER NOT NULL DEFAULT 0,
    updated_ms  INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS proposals (
    id         TEXT PRIMARY KEY,
    project    TEXT NOT NULL,
    source     TEXT NOT NULL,
    kind       TEXT NOT NULL,
    title      TEXT NOT NULL,
    why        TEXT NOT NULL DEFAULT '',
    prompt     TEXT NOT NULL,
    hypothesis TEXT NOT NULL DEFAULT '',
    measure    TEXT NOT NULL DEFAULT '',
    objection  TEXT NOT NULL DEFAULT '',
    size       TEXT NOT NULL DEFAULT 'small',
    level      INTEGER NOT NULL DEFAULT 1,
    evidence   TEXT NOT NULL DEFAULT '[]',
    state      TEXT NOT NULL DEFAULT 'proposed',
    sealed     INTEGER NOT NULL DEFAULT 0,
    note       TEXT NOT NULL DEFAULT '',
    run        TEXT NOT NULL DEFAULT '',
    dedupe     TEXT NOT NULL,
    created_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL,
    UNIQUE (project, dedupe)
);
CREATE INDEX IF NOT EXISTS proposals_state ON proposals(project, state);
CREATE INDEX IF NOT EXISTS proposals_ended ON proposals(project, updated_ms, id);
CREATE INDEX IF NOT EXISTS proposals_source ON proposals(project, source, updated_ms, id);
CREATE INDEX IF NOT EXISTS proposals_waiting ON proposals(project, state, updated_ms, id);
CREATE TABLE IF NOT EXISTS runs (
    id         TEXT PRIMARY KEY,
    proposal   TEXT NOT NULL,
    project    TEXT NOT NULL,
    mode       INTEGER NOT NULL DEFAULT 1,
    state      TEXT NOT NULL DEFAULT 'building',
    stage      TEXT NOT NULL DEFAULT 'worktree',
    data       TEXT NOT NULL DEFAULT '{}',
    note       TEXT NOT NULL DEFAULT '',
    started_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL,
    cell       TEXT NOT NULL DEFAULT '',
    level      INTEGER NOT NULL DEFAULT 1,
    corrected  INTEGER NOT NULL DEFAULT 0,
    nudges     INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS runs_state ON runs(state);
CREATE INDEX IF NOT EXISTS runs_ended ON runs(project, updated_ms, id);
CREATE INDEX IF NOT EXISTS runs_started ON runs(project, started_ms);
CREATE TABLE IF NOT EXISTS journal (
    id    INTEGER PRIMARY KEY AUTOINCREMENT,
    run   TEXT NOT NULL,
    ts_ms INTEGER NOT NULL,
    kind  TEXT NOT NULL,
    text  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS journal_run ON journal(run);
CREATE TABLE IF NOT EXISTS checks (
    id         TEXT PRIMARY KEY,
    project    TEXT NOT NULL,
    title      TEXT NOT NULL DEFAULT '',
    command    TEXT NOT NULL,
    trigger    TEXT NOT NULL DEFAULT '',
    origin     TEXT NOT NULL DEFAULT '',
    passes     INTEGER NOT NULL DEFAULT 0,
    fails      INTEGER NOT NULL DEFAULT 0,
    state      TEXT NOT NULL DEFAULT 'candidate',
    created_ms INTEGER NOT NULL,
    used_ms    INTEGER NOT NULL DEFAULT 0,
    kept_ms    INTEGER NOT NULL DEFAULT 0,
    UNIQUE (project, command)
);
CREATE TABLE IF NOT EXISTS merges (
    run   TEXT NOT NULL,
    head  TEXT NOT NULL,
    at_ms INTEGER NOT NULL,
    PRIMARY KEY (run, head)
);
CREATE TABLE IF NOT EXISTS lessons (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    project TEXT NOT NULL,
    run     TEXT NOT NULL DEFAULT '',
    ts_ms   INTEGER NOT NULL,
    text    TEXT NOT NULL,
    kind    TEXT NOT NULL DEFAULT 'warning',
    finding TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS rests (
    project   TEXT NOT NULL,
    source    TEXT NOT NULL,
    since_ms  INTEGER NOT NULL,
    until_ms  INTEGER NOT NULL,
    declined  INTEGER NOT NULL DEFAULT 0,
    discarded INTEGER NOT NULL DEFAULT 0,
    last      TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (project, source)
);
CREATE TABLE IF NOT EXISTS goals (
    id         TEXT PRIMARY KEY,
    project    TEXT NOT NULL,
    kind       TEXT NOT NULL,
    subject    TEXT NOT NULL DEFAULT '',
    metric     TEXT NOT NULL,
    target     INTEGER NOT NULL,
    span       INTEGER NOT NULL,
    unit       TEXT NOT NULL,
    baseline   TEXT NOT NULL DEFAULT '{}',
    after_ms   INTEGER NOT NULL DEFAULT 0,
    state      TEXT NOT NULL DEFAULT 'open',
    result     TEXT NOT NULL DEFAULT '{}',
    opened_ms  INTEGER NOT NULL,
    settled_ms INTEGER NOT NULL DEFAULT 0,
    trigger    TEXT NOT NULL DEFAULT '{}',
    prediction TEXT NOT NULL DEFAULT '{}',
    guardrails TEXT NOT NULL DEFAULT '[]',
    parents    TEXT NOT NULL DEFAULT '[]',
    reason     TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS goals_project ON goals(project, state);
CREATE INDEX IF NOT EXISTS goals_settled ON goals(project, state, settled_ms);
CREATE TABLE IF NOT EXISTS investigations (
    id TEXT PRIMARY KEY, project TEXT NOT NULL, question TEXT NOT NULL,
    revision TEXT NOT NULL, basis TEXT NOT NULL, state TEXT NOT NULL, data TEXT NOT NULL,
    proposal TEXT NOT NULL DEFAULT '', version INTEGER NOT NULL DEFAULT 0,
    updated_ms INTEGER NOT NULL,
    UNIQUE(project, question, revision, basis)
);
CREATE UNIQUE INDEX IF NOT EXISTS investigations_open_question
    ON investigations(project, question COLLATE NOCASE)
    WHERE state NOT IN ('closed','measured','unknown');
CREATE INDEX IF NOT EXISTS investigations_project ON investigations(project, state);
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""
_FTS: Final[str] = (
    "CREATE VIRTUAL TABLE IF NOT EXISTS lessons_fts USING fts5(text, project UNINDEXED)"
)

#: A lesson is a ``warning`` (what went wrong) or ``established`` (what a run that did not
#: merge still reached or showed).
LESSON_KINDS: Final[tuple[str, ...]] = ("warning", "established")
#: Columns a ``folio.db`` from before the second kind lacks. Each is added by name when it
#: is missing, so this step has no number and no place in an order of steps.
_LESSON_ADDED: Final[dict[str, str]] = {
    "kind": "TEXT NOT NULL DEFAULT 'warning'",
    "finding": "TEXT NOT NULL DEFAULT ''",
}
#: An established entry also names the files and checks behind it, so it may be longer.
_LESSON_CHARS: Final[dict[str, int]] = {"warning": 600, "established": 900}
#: Two titles name the same finding when they share at least this many plain words ...
SAME_FINDING_WORDS: Final[int] = 3
#: ... and those are at least 4 of every 5 words the two hold together. Lower, and a
#: proposal about something else in the same area would be dropped without anyone seeing it.
SAME_FINDING_SHARE: Final[tuple[int, int]] = (4, 5)

_PROPOSAL_COLS: Final[str] = (
    "id, project, source, kind, title, why, prompt, hypothesis, measure, objection, size,"
    " level, evidence, state, sealed, note, run, dedupe, created_ms, updated_ms"
)
_RUN_COLS: Final[str] = (
    "id, proposal, project, mode, state, stage, data, note, started_ms, updated_ms, cell, level"
)
#: The cell of a run's proposal, in SQL: the same words as :func:`scope`. Used once, for the
#: runs of a file from before runs kept the cell they were started in (``runs.cell``).
_PROPOSAL_CELL: Final[str] = (
    "SELECT p.source || '/' || p.kind || '/' || p.level FROM proposals p WHERE p.id = runs.proposal"
)
#: A ``folio.db`` from before a run held its level reads each run at the level of its cell
#: (the digits after its last ``/``, :func:`cell_parts`), else, for a run kept without one,
#: the level the run kept in its data, else 1: as the level was read then.
_RUN_LEVEL: Final[str] = (
    "UPDATE runs SET level = COALESCE("
    "NULLIF(CAST(substr(cell, length(rtrim(cell, '0123456789')) + 1) AS INTEGER), 0),"
    " CASE WHEN json_valid(data) THEN NULLIF(CAST(json_extract(data, '$.level') AS INTEGER), 0)"
    " END, 1)"
)
_PROJECT_COLS: Final[str] = (
    "key, folder, name, repo, choice, mode, active, activity, blocked, has_tests, gone,"
    " scouted_ms, explored_ms, updated_ms"
)
#: How the note of a run that changed nothing began while it was still recorded as failed.
_OLD_DECLINED: Final[str] = "the coding agent changed nothing: "
#: How a run whose coding CLI kept failing was written down before such runs were held.
_OLD_CRASHED: Final[str] = "no progress after % follow-up orders: the turn ended with an error: %"
_REST_COLS: Final[str] = "project, source, since_ms, until_ms, declined, discarded, last"
_GOAL_COLS: Final[str] = (
    "id, project, kind, subject, metric, target, span, unit, baseline, after_ms, state,"
    " result, opened_ms, settled_ms, trigger, prediction, guardrails, parents, reason"
)
#: What a goal holds since it became a bet, with the empty value a goal from before reads as.
_GOAL_ADDED: Final[tuple[tuple[str, str], ...]] = (
    ("trigger", "{}"),
    ("prediction", "{}"),
    ("guardrails", "[]"),
    ("parents", "[]"),
    ("reason", "{}"),
)
#: How a goal can end. ``open`` is the only state before.
GOAL_ENDS: Final[tuple[str, ...]] = ("met", "met_at_a_cost", "missed", "given_up", "superseded")
#: The database itself refuses to rewrite what a goal asked for, or a goal that ended.
_GOAL_GUARDS: Final[str] = """
CREATE TRIGGER IF NOT EXISTS goals_keep_their_bet
BEFORE UPDATE OF id, project, kind, subject, metric, target, span, unit, baseline, after_ms,
    "trigger", prediction, guardrails, parents, opened_ms ON goals
BEGIN SELECT RAISE(ABORT, 'a goal keeps what it asked for'); END;
CREATE TRIGGER IF NOT EXISTS goals_keep_their_end
BEFORE UPDATE ON goals WHEN OLD.state <> 'open'
BEGIN SELECT RAISE(ABORT, 'a goal that ended stays as it ended'); END;
"""


def now_ms() -> int:
    return int(time.time() * 1000)


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def _narrowed(
    project: str, states: Collection[str] | None, ids: Collection[str] = (), **equal: Any
) -> tuple[list[str], list[Any]]:
    """``WHERE`` conditions and their values: rows of ``project``, in one of ``states``,
    named in ``ids``, with each column named in ``equal`` at its value; each only when
    given (``None`` is not given)."""
    where: list[str] = []
    args: list[Any] = []
    for column, values in (
        ("project", [project] if project else []),
        ("state", states),
        ("id", ids),
        *((name, [] if value is None else [value]) for name, value in equal.items()),
    ):
        if values:
            where.append(f"{column} IN ({', '.join('?' for _ in values)})")
            args.extend(values)
    return where, args


def scope(source: str, kind: str, level: int) -> str:
    """A cell (``record.py``) as one word, ``"source/kind/level"``: the kind of work a run was
    started in."""
    return f"{source}/{kind}/{level}"


def cell_parts(cell: str) -> tuple[str, str, int] | None:
    """The ``(source, kind, level)`` of a cell :func:`scope` wrote; ``None`` for a run kept
    without one (a file from before runs kept theirs, whose proposal was gone)."""
    source, _, rest = cell.partition("/")
    kind, _, level = rest.rpartition("/")
    return (source, kind, int(level)) if source and kind and level.isdigit() else None


def end_key(row: Run | Proposal) -> tuple[int, str]:
    """The order runs and proposals are read in, in Python as in every ``ORDER BY`` of this
    store: when they ended (``updated_ms``), then their id among those that ended in the
    same millisecond."""
    return (row.updated_ms, row.id)


def corrected(data: dict[str, Any]) -> bool:
    """Did the person change a run's work before it merged (``data.corrected``)? The one
    reading of it: ``capability.clean`` and the column ``runs.corrected`` both use it."""
    return bool(data.get("corrected"))


def nudges(data: dict[str, Any]) -> int:
    """How many follow-up orders a run needed (``data.nudges``). The one reading of it:
    ``record.nudges_of`` and the column ``runs.nudges`` both use it."""
    return int(data.get("nudges") or 0)


def _loads(raw: Any, default: Any) -> Any:
    try:
        value = json.loads(raw or "")
    except (TypeError, ValueError):  # a damaged cell reads as empty, never as a crash
        return default
    return value if isinstance(value, type(default)) else default


@dataclass(slots=True)
class Project:
    key: str
    folder: str
    name: str = ""
    repo: str = ""
    #: What the person set: ``auto`` (Dodaios decides from activity), ``on`` or ``off``.
    choice: str = "auto"
    mode: int = 1
    #: Dodaios' own reading of the activity.
    active: bool = False
    activity: dict[str, Any] = field(default_factory=dict)
    blocked: str = ""
    has_tests: bool = False
    gone: bool = False
    scouted_ms: int = 0
    explored_ms: int = 0
    updated_ms: int = 0

    @property
    def enabled(self) -> bool:
        if self.gone or self.choice == "off":
            return False
        return self.choice == "on" or self.active

    @property
    def host(self) -> str:
        return "github" if self.repo else "local"


@dataclass(slots=True)
class Proposal:
    id: str
    project: str
    source: str
    kind: str
    title: str
    prompt: str
    why: str = ""
    hypothesis: str = ""
    measure: str = ""
    objection: str = ""
    size: str = "small"
    level: int = 1
    evidence: list[str] = field(default_factory=list)
    state: str = "proposed"
    #: The person approved it (the seal).
    sealed: bool = False
    note: str = ""
    run: str = ""
    dedupe: str = ""
    created_ms: int = 0
    updated_ms: int = 0


@dataclass(slots=True)
class Run:
    id: str
    proposal: str
    project: str
    mode: int = 1
    state: str = "building"
    stage: str = "worktree"
    #: Everything a step needs to carry on or to undo: branch, worktree, base,
    #: base_sha, head, session_id, provider, seat (the background seat its coding CLI
    #: bills), pr, tests, changed, summary, critic, nudges, answers, released, ci_fixes.
    data: dict[str, Any] = field(default_factory=dict)
    note: str = ""
    started_ms: int = 0
    updated_ms: int = 0
    #: The cell of its proposal when it was opened (:func:`scope`): the kind of work it was
    #: started in, never changed after, also when its proposal's kind or level is. Everything
    #: that files a run by its kind of work reads it from here: the record of its kind of work
    #: and the choice (``record.py``, ``choice.py``).
    cell: str = ""
    #: The level of that cell (:meth:`FolioStore.open_run`), never moved since; for a run kept
    #: without a cell (its proposal was gone before runs kept theirs), the level it was read
    #: at then. The one fact everything that files a run by level reads: the project's level,
    #: the goals and the page.
    level: int = 1


@dataclass(slots=True)
class Check:
    id: str
    project: str
    command: str
    title: str = ""
    #: A path prefix (``dodaios/folio/``); empty applies to every change.
    trigger: str = ""
    origin: str = ""
    passes: int = 0
    fails: int = 0
    #: ``candidate`` (seen once), ``active`` (proved a merged change), ``archived``.
    state: str = "candidate"
    created_ms: int = 0
    used_ms: int = 0
    #: When a merge kept it (it is in effect from then on); 0 while it is a candidate.
    kept_ms: int = 0


@dataclass(frozen=True, slots=True)
class Rest:
    """A source of proposals Folio starts nothing from by itself until ``until_ms``."""

    project: str
    source: str
    since_ms: int
    until_ms: int
    #: How the proposals that began the rest ended.
    declined: int = 0
    discarded: int = 0
    #: The newest proposal of the row that began it, so one row is counted once.
    last: str = ""


@dataclass(slots=True)
class Goal:
    """A measurable goal Folio set itself for one project, held as a bet.

    Everything but ``state``, ``result``, ``reason`` and ``settled_ms`` is written once,
    when the goal opens, and never again.
    """

    id: str
    project: str
    #: ``level`` (reach the next level), ``source`` (propose better work), ``nudges``.
    kind: str
    #: What it is about: the level whose runs count, or the source of the proposals.
    subject: str
    #: ``clean_runs`` (at least), ``bad_proposals`` (at most), ``median_nudges`` (at most).
    metric: str
    target: int
    #: How many runs or proposals after the goal was opened are counted.
    span: int
    #: ``runs`` or ``proposals``.
    unit: str
    #: The numbers it started from.
    baseline: dict[str, Any] = field(default_factory=dict)
    #: Only what settled after this moment counts.
    after_ms: int = 0
    #: ``open``, then one of :data:`GOAL_ENDS`.
    state: str = "open"
    #: The numbers it ended with: ``counted``, ``value`` and one reading per guardrail.
    result: dict[str, Any] = field(default_factory=dict)
    opened_ms: int = 0
    settled_ms: int = 0
    #: Why it was opened: ``{"kind", "runs", "proposals"}``, the observation and the ids of
    #: the runs or proposals behind it.
    trigger: dict[str, Any] = field(default_factory=dict)
    #: What Folio expected when it opened the goal: ``{"value", "span", "so_far",
    #: "too_few", "needed"}``. ``value`` is the metric expected over the window, ``None``
    #: when ``so_far`` held too few to say.
    prediction: dict[str, Any] = field(default_factory=dict)
    #: What must not get worse while it is open: ``[{"metric", "baseline"}]``.
    guardrails: list[dict[str, Any]] = field(default_factory=list)
    #: Where it came from: ``[{"kind": "goal" | "lesson", "id"}]``.
    parents: list[dict[str, Any]] = field(default_factory=list)
    #: Why it ended: ``{"code", ...}``; empty while open and for a goal from before.
    reason: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class Investigation:
    id: str
    project: str
    question: str
    revision: str
    state: str
    data: dict[str, Any]
    proposal: str = ""
    version: int = 0


class FolioStore:
    def __init__(self, path: Path) -> None:
        self._path = Path(path)
        self._lock = threading.RLock()
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self._path), check_same_thread=False, timeout=5.0)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._conn.executescript(_SCHEMA)
        try:
            self._conn.execute(_FTS)
            self._fts = True
        except sqlite3.OperationalError:  # this SQLite has no FTS5: lessons are matched by LIKE
            self._fts = False
        self._add_lesson_columns()
        self._add_run_cells()
        self._add_run_level()
        self._add_run_ends()
        self._order_runs_project_by_id()
        # Its UPDATE opens the transaction that the steps below share and the commit ends:
        # so after the migrations of runs, each of which begins its own (_add_run_columns).
        self._date_kept_checks()
        self._adopt_declined()
        self._adopt_crashed()
        self._adopt_goal_bets()
        self._conn.commit()

    def _add_lesson_columns(self) -> None:
        """A file from before lessons had a kind gets the columns; its lessons are warnings."""
        have = {str(row[1]) for row in self._conn.execute("PRAGMA table_info(lessons)")}
        for name, declared in _LESSON_ADDED.items():
            if name not in have:
                self._conn.execute(f"ALTER TABLE lessons ADD COLUMN {name} {declared}")

    def _date_kept_checks(self) -> None:
        """A file from before Folio wrote down when a merge kept a check gets the column. A
        check kept without that date (in such a file, or by an older version since) is dated
        when it was noted, the only time the file holds for it. On every open, so a file
        whose column was added and not yet filled (the process ended in between) is filled
        the next time: a merge of this version dates every check it keeps."""
        have = {str(row[1]) for row in self._conn.execute("PRAGMA table_info(checks)")}
        if "kept_ms" not in have:
            self._conn.execute("ALTER TABLE checks ADD COLUMN kept_ms INTEGER NOT NULL DEFAULT 0")
        self._conn.execute(
            "UPDATE checks SET kept_ms = created_ms WHERE state <> 'candidate' AND kept_ms = 0"
        )

    def _add_run_columns(self, declared: dict[str, str], fill: str | None = None) -> None:
        """A file from before runs held the columns ``declared`` gets them, and ``fill`` (SQL,
        else :meth:`_fill_run_ends`) sets them, once, in one transaction: columns that are
        there were filled, whatever stopped an earlier opening of the file."""
        have = {str(row[1]) for row in self._conn.execute("PRAGMA table_info(runs)")}
        if set(declared) <= have:
            return
        self._conn.execute("BEGIN")
        with self._conn:  # committed whole, or rolled back whole on any error
            for name, kind in declared.items():
                self._conn.execute(f"ALTER TABLE runs ADD COLUMN {name} {kind}")
            if fill is None:
                self._fill_run_ends()
            else:
                self._conn.execute(fill)

    def _add_run_cells(self) -> None:
        """A file from before runs kept their cell gets each run's from its proposal, once."""
        self._add_run_columns(
            {"cell": "TEXT NOT NULL DEFAULT ''"},
            f"UPDATE runs SET cell = COALESCE(({_PROPOSAL_CELL}), '')",  # noqa: S608 - fixed clause
        )

    def _add_run_level(self) -> None:
        """A file from before a run held its level gets the column, each run the level of its
        cell, or the one it was read at then (:data:`_RUN_LEVEL`), once; and the indexes that
        read runs by level and by cell."""
        self._add_run_columns({"level": "INTEGER NOT NULL DEFAULT 1"}, _RUN_LEVEL)
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS runs_level ON runs(project, level, updated_ms, id)"
        )
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS runs_cell ON runs(project, cell, updated_ms, id)"
        )

    def _add_run_ends(self) -> None:
        """A file from before runs kept how they ended in columns gets ``corrected`` and
        ``nudges``, each run's read from its data (:func:`corrected`, :func:`nudges`), once;
        and the index a cell's runs are counted over (:meth:`cell_record`)."""
        self._add_run_columns(
            {"corrected": "INTEGER NOT NULL DEFAULT 0", "nudges": "INTEGER NOT NULL DEFAULT 0"}
        )
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS runs_ends ON runs(project, cell, state, corrected, nudges)"
        )

    def _order_runs_project_by_id(self) -> None:
        """The index a project's runs in one state are read over, in the order every read of
        runs keeps (:func:`end_key`): ``runs_project``. As an earlier version wrote it, it
        lacked ``id``, so such a read went past every run of the project; it is built again
        with it, once."""
        have = [str(row[2]) for row in self._conn.execute("PRAGMA index_info(runs_project)")]
        if have and "id" not in have:
            self._conn.execute("DROP INDEX runs_project")
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS runs_project ON runs(project, state, updated_ms, id)"
        )

    def _fill_run_ends(self) -> None:
        """Each run's ``corrected`` and ``nudges`` read from its data, as :meth:`save_run`
        writes them."""
        rows = self._conn.execute("SELECT id, data FROM runs").fetchall()
        self._conn.executemany(
            "UPDATE runs SET corrected = ?, nudges = ? WHERE id = ?",
            [
                (int(corrected(found)), nudges(found), str(row[0]))
                for row in rows
                for found in (_loads(row[1], {}),)
            ],
        )

    def _adopt_declined(self) -> None:
        """Before ``declined`` existed, a run whose agent changed nothing was written down as
        failed, with a note that began with :data:`_OLD_DECLINED`. Those are declined runs:
        read them as such, so they stop counting against the project's level."""
        rest_of_note = len(_OLD_DECLINED) + 1
        for table in ("runs", "proposals"):
            self._conn.execute(
                f"UPDATE {table} SET state = 'declined', note = substr(note, ?)"  # noqa: S608 - one of two fixed names
                " WHERE state = 'failed' AND note LIKE ?",
                (rest_of_note, _OLD_DECLINED + "%"),
            )

    def _adopt_crashed(self) -> None:
        """Before such runs were held, a run whose coding CLI failed on every turn of a
        standstill was written down as failed (:data:`_OLD_CRASHED`). The agent never got to
        work: the run is read as stopped, its proposal is offered again, and the lesson it
        left, which was about the CLI and not about the work, is dropped."""
        if self._fts:
            self._conn.execute(
                "DELETE FROM lessons_fts WHERE rowid IN (SELECT id FROM lessons WHERE run IN"
                " (SELECT id FROM runs WHERE state = 'failed' AND note LIKE ?))",
                (_OLD_CRASHED,),
            )
        self._conn.execute(
            "DELETE FROM lessons WHERE run IN"
            " (SELECT id FROM runs WHERE state = 'failed' AND note LIKE ?)",
            (_OLD_CRASHED,),
        )
        self._conn.execute(
            "UPDATE proposals SET state = CASE WHEN sealed THEN 'queued' ELSE 'proposed' END"
            " WHERE state = 'failed' AND note LIKE ?",
            (_OLD_CRASHED,),
        )
        self._conn.execute(
            "UPDATE runs SET state = 'stopped' WHERE state = 'failed' AND note LIKE ?",
            (_OLD_CRASHED,),
        )

    def _adopt_goal_bets(self) -> None:
        """Before a goal was a bet it held no trigger, prediction, guardrails, parents or
        reason. A file from then gets the columns; its goals read with them empty."""
        held = {str(row[1]) for row in self._conn.execute("PRAGMA table_info(goals)")}
        for name, empty in _GOAL_ADDED:
            if name not in held:
                self._conn.execute(
                    f"ALTER TABLE goals ADD COLUMN {name} TEXT NOT NULL DEFAULT '{empty}'"  # noqa: S608 - fixed names and values
                )
        self._conn.executescript(_GOAL_GUARDS)

    @property
    def path(self) -> Path:
        return self._path

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def database(self) -> tuple[sqlite3.Connection, threading.RLock]:
        """The connection and its lock, for a module that keeps tables of its own in this
        file (``capabilities.py``). Every statement on the connection runs under the lock."""
        return self._conn, self._lock

    # ------------------------------------------------------------ meta

    def meta(self, key: str, default: str = "") -> str:
        with self._lock:
            row = self._conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return str(row[0]) if row else default

    def set_meta(self, key: str, value: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO meta (key, value) VALUES (?, ?)"
                " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
            self._conn.commit()

    # ------------------------------------------------------------ projects

    @staticmethod
    def _project(row: Any) -> Project:
        return Project(
            key=str(row[0]),
            folder=str(row[1]),
            name=str(row[2]),
            repo=str(row[3]),
            choice=str(row[4]),
            mode=int(row[5]),
            active=bool(row[6]),
            activity=_loads(row[7], {}),
            blocked=str(row[8]),
            has_tests=bool(row[9]),
            gone=bool(row[10]),
            scouted_ms=int(row[11]),
            explored_ms=int(row[12]),
            updated_ms=int(row[13]),
        )

    def projects(self, *, include_gone: bool = False) -> list[Project]:
        with self._lock:
            rows = self._conn.execute(
                f"SELECT {_PROJECT_COLS} FROM projects ORDER BY name COLLATE NOCASE"  # noqa: S608 - fixed column list
            ).fetchall()
        found = [self._project(r) for r in rows]
        return found if include_gone else [p for p in found if not p.gone]

    def project(self, key: str) -> Project | None:
        with self._lock:
            row = self._conn.execute(
                f"SELECT {_PROJECT_COLS} FROM projects WHERE key = ?",  # noqa: S608 - fixed column list
                (key,),
            ).fetchone()
        return self._project(row) if row else None

    def sync_project(
        self,
        key: str,
        *,
        folder: str,
        name: str,
        repo: str,
        active: bool,
        activity: dict[str, Any],
        blocked: str,
        has_tests: bool,
    ) -> None:
        """Write what Dodaios read about a project; the person's choice and mode stay."""
        with self._lock:
            self._conn.execute(
                "INSERT INTO projects (key, folder, name, repo, active, activity, blocked,"
                " has_tests, gone, updated_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?)"
                " ON CONFLICT(key) DO UPDATE SET folder = excluded.folder, name = excluded.name,"
                " repo = excluded.repo, active = excluded.active, activity = excluded.activity,"
                " blocked = excluded.blocked, has_tests = excluded.has_tests, gone = 0,"
                " updated_ms = excluded.updated_ms",
                (
                    key,
                    folder,
                    name,
                    repo,
                    int(active),
                    json.dumps(activity),
                    blocked,
                    int(has_tests),
                    now_ms(),
                ),
            )
            self._conn.commit()

    def mark_gone(self, keep: set[str]) -> None:
        """Projects that left the library stay on record, hidden."""
        with self._lock:
            for (key,) in self._conn.execute("SELECT key FROM projects").fetchall():
                if key not in keep:
                    self._conn.execute("UPDATE projects SET gone = 1 WHERE key = ?", (key,))
            self._conn.commit()

    def set_project(self, key: str, **fields: Any) -> Project | None:
        allowed = {"choice", "mode", "scouted_ms", "explored_ms"}
        sets = {k: v for k, v in fields.items() if k in allowed and v is not None}
        if sets:
            with self._lock:
                assignments = ", ".join(f"{name} = ?" for name in sets)
                self._conn.execute(
                    f"UPDATE projects SET {assignments}, updated_ms = ? WHERE key = ?",  # noqa: S608 - names from a fixed set
                    (*sets.values(), now_ms(), key),
                )
                self._conn.commit()
        return self.project(key)

    # ------------------------------------------------------------ proposals

    @staticmethod
    def _proposal(row: Any) -> Proposal:
        return Proposal(
            id=str(row[0]),
            project=str(row[1]),
            source=str(row[2]),
            kind=str(row[3]),
            title=str(row[4]),
            why=str(row[5]),
            prompt=str(row[6]),
            hypothesis=str(row[7]),
            measure=str(row[8]),
            objection=str(row[9]),
            size=str(row[10]),
            level=int(row[11]),
            evidence=[str(e) for e in _loads(row[12], [])],
            state=str(row[13]),
            sealed=bool(row[14]),
            note=str(row[15]),
            run=str(row[16]),
            dedupe=str(row[17]),
            created_ms=int(row[18]),
            updated_ms=int(row[19]),
        )

    def add_proposal(self, proposal: Proposal) -> Proposal | None:
        """Store a new proposal; ``None`` when this project already had it (``dedupe``),
        or when a declined run already settled its finding (:meth:`settled`). What the
        person typed in is never dropped for the second reason."""
        with self._lock, self._conn:
            if proposal.source != "person" and self.settled(proposal.project, proposal.title):
                return None
            return self._insert_proposal(proposal)

    def _insert_proposal(self, proposal: Proposal) -> Proposal | None:
        stamp = now_ms()
        proposal.id = proposal.id or new_id()
        proposal.dedupe = proposal.dedupe or proposal.id
        proposal.created_ms = proposal.created_ms or stamp
        proposal.updated_ms = stamp
        try:
            self._conn.execute(
                f"INSERT INTO proposals ({_PROPOSAL_COLS}) VALUES"  # noqa: S608 - fixed column list
                " (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    proposal.id,
                    proposal.project,
                    proposal.source,
                    proposal.kind,
                    proposal.title,
                    proposal.why,
                    proposal.prompt,
                    proposal.hypothesis,
                    proposal.measure,
                    proposal.objection,
                    proposal.size,
                    proposal.level,
                    json.dumps(proposal.evidence),
                    proposal.state,
                    int(proposal.sealed),
                    proposal.note,
                    proposal.run,
                    proposal.dedupe,
                    proposal.created_ms,
                    proposal.updated_ms,
                ),
            )
        except sqlite3.IntegrityError:  # the same finding was proposed before: nothing new
            return None
        return proposal

    def start_investigation(self, item: Investigation) -> bool:
        with self._lock, self._conn:
            added = self._conn.execute(
                "INSERT OR IGNORE INTO investigations "
                "(id,project,question,revision,basis,state,data,updated_ms) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (
                    item.id,
                    item.project,
                    item.question,
                    item.revision,
                    item.data.get("basis", ""),
                    item.state,
                    json.dumps(item.data),
                    now_ms(),
                ),
            )
            return added.rowcount == 1

    def adopt_idea(self, proposal: Proposal, revision: str) -> bool:
        """Move a still-unapproved legacy model idea into research without losing its history."""
        with self._lock, self._conn:
            changed = self._conn.execute(
                "UPDATE proposals SET state='superseded',updated_ms=? WHERE id=? "
                "AND state='proposed' AND sealed=0 AND dedupe LIKE 'idea:%'",
                (now_ms(), proposal.id),
            )
            if changed.rowcount != 1:
                return False
            data = {
                "reason": proposal.why,
                "prior": proposal.prompt,
                "level": proposal.level,
                "from_team": proposal.source == "signal",
                "terms": [],
                "subject": "",
            }
            self._conn.execute(
                "INSERT OR IGNORE INTO investigations "
                "(id,project,question,revision,basis,state,data,updated_ms) "
                "VALUES (?,?,?,?,?,'scope',?,?)",
                (
                    new_id(),
                    proposal.project,
                    proposal.title,
                    revision,
                    proposal.id,
                    json.dumps(data),
                    now_ms(),
                ),
            )
        return True

    def investigations(self, project: str, *, active: bool = False) -> list[Investigation]:
        where = " AND state NOT IN ('closed','measured','unknown')" if active else ""
        limit = "" if active else " LIMIT 50"
        with self._lock:
            rows = self._conn.execute(
                "SELECT id,project,question,revision,state,data,proposal,version "
                "FROM investigations WHERE project=?" + where + " ORDER BY updated_ms DESC" + limit,
                (project,),
            ).fetchall()
        return [
            Investigation(
                row[0], row[1], row[2], row[3], row[4], _loads(row[5], {}), row[6], row[7]
            )
            for row in rows
        ]

    def advance_investigation(
        self,
        item: Investigation,
        state: str,
        proposal: Proposal | None = None,
    ) -> bool:
        """Commit a checkpoint and its optional build order together, once per version."""
        with self._lock, self._conn:
            ref = proposal.id if proposal else item.proposal
            moved = self._conn.execute(
                "UPDATE investigations SET state=?,data=?,proposal=?,version=version+1,"
                "updated_ms=? WHERE id=? AND version=?",
                (state, json.dumps(item.data), ref, now_ms(), item.id, item.version),
            )
            if moved.rowcount != 1:
                return False
            if proposal and self._insert_proposal(proposal) is None:
                raise ValueError("the investigation stage already has a proposal")
        return True

    def revisit_if_stale(self, proposal: Proposal, revision: str, base_ref: str = "HEAD") -> bool:
        """Withdraw a researched order whose checked tree changed before the build started."""
        with self._lock, self._conn:
            row = self._conn.execute(
                "SELECT id,data FROM investigations WHERE proposal=? AND state='building'",
                (proposal.id,),
            ).fetchone()
            data = _loads(row[1], {}) if row else {}
            if not row or data.get("checked") == revision:
                return False
            data["base_ref"] = base_ref
            self._conn.execute(
                "UPDATE investigations SET state='inspect',proposal='',data=?,version=version+1,"
                "updated_ms=? WHERE id=?",
                (json.dumps(data), now_ms(), row[0]),
            )
            self._conn.execute(
                "UPDATE proposals SET state='superseded',updated_ms=? WHERE id=?",
                (now_ms(), proposal.id),
            )
            return True

    def proposal(self, proposal_id: str) -> Proposal | None:
        with self._lock:
            row = self._conn.execute(
                f"SELECT {_PROPOSAL_COLS} FROM proposals WHERE id = ?",  # noqa: S608 - fixed column list
                (proposal_id,),
            ).fetchone()
        return self._proposal(row) if row else None

    def proposals(
        self,
        *,
        project: str = "",
        states: tuple[str, ...] | list[str] | None = None,
        ids: Collection[str] = (),
        limit: int | None = 200,
    ) -> list[Proposal]:
        """Proposals, the last changed first (:func:`end_key`); only those named in ``ids`` when
        it names any. ``limit=None``: every one."""
        where, args = _narrowed(project, states, ids)
        clause = f" WHERE {' AND '.join(where)}" if where else ""
        with self._lock:
            rows = self._conn.execute(
                f"SELECT {_PROPOSAL_COLS} FROM proposals{clause}"  # noqa: S608 - fixed columns, bound values
                " ORDER BY updated_ms DESC, id DESC LIMIT ?",
                (*args, -1 if limit is None else int(limit)),
            ).fetchall()
        return [self._proposal(r) for r in rows]

    def update_proposal(self, proposal_id: str, **fields: Any) -> Proposal | None:
        allowed = {
            "state",
            "sealed",
            "note",
            "run",
            "objection",
            "hypothesis",
            "measure",
            "why",
            "level",
            "size",
            "kind",
        }
        sets = {k: v for k, v in fields.items() if k in allowed and v is not None}
        if "sealed" in sets:
            sets["sealed"] = int(bool(sets["sealed"]))
        if sets:
            with self._lock:
                assignments = ", ".join(f"{name} = ?" for name in sets)
                self._conn.execute(
                    f"UPDATE proposals SET {assignments}, updated_ms = ? WHERE id = ?",  # noqa: S608 - names from a fixed set
                    (*sets.values(), now_ms(), proposal_id),
                )
                self._conn.commit()
        return self.proposal(proposal_id)

    # ------------------------------------------------------------ runs

    @staticmethod
    def _run(row: Any) -> Run:
        return Run(
            id=str(row[0]),
            proposal=str(row[1]),
            project=str(row[2]),
            mode=int(row[3]),
            state=str(row[4]),
            stage=str(row[5]),
            data=_loads(row[6], {}),
            note=str(row[7]),
            started_ms=int(row[8]),
            updated_ms=int(row[9]),
            cell=str(row[10]),
            level=int(row[11]),
        )

    def open_run(self, proposal: Proposal, mode: int) -> Run:
        """A new run of ``proposal``, in the proposal's cell and at its level, as it is now."""
        stamp = now_ms()
        run = Run(
            id=new_id(),
            proposal=proposal.id,
            project=proposal.project,
            mode=mode,
            started_ms=stamp,
            updated_ms=stamp,
            cell=scope(proposal.source, proposal.kind, proposal.level),
            level=proposal.level,
        )
        with self._lock:
            self._conn.execute(
                f"INSERT INTO runs ({_RUN_COLS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",  # noqa: S608 - fixed column list
                (
                    run.id,
                    run.proposal,
                    run.project,
                    run.mode,
                    run.state,
                    run.stage,
                    "{}",
                    "",
                    stamp,
                    stamp,
                    run.cell,
                    run.level,
                ),
            )
            self._conn.commit()
        return run

    def run(self, run_id: str) -> Run | None:
        with self._lock:
            row = self._conn.execute(
                f"SELECT {_RUN_COLS} FROM runs WHERE id = ?",  # noqa: S608 - fixed column list
                (run_id,),
            ).fetchone()
        return self._run(row) if row else None

    def runs(
        self,
        *,
        project: str = "",
        states: tuple[str, ...] | list[str] | None = None,
        stages: tuple[str, ...] = (),
        ids: Collection[str] = (),
        limit: int = 100,
        updated_after: int | None = None,
    ) -> list[Run]:
        """Runs, the last changed first (:func:`end_key`); only those named in ``ids`` when it
        names any, and in one of ``stages`` when it names any; with ``updated_after``, only
        those updated later."""
        where, args = _narrowed(project, states, ids)
        if stages:
            where.append(f"stage IN ({', '.join('?' for _ in stages)})")
            args.extend(stages)
        if updated_after is not None:
            where.append("updated_ms > ?")
            args.append(updated_after)
        clause = f" WHERE {' AND '.join(where)}" if where else ""
        with self._lock:
            rows = self._conn.execute(
                f"SELECT {_RUN_COLS} FROM runs{clause} ORDER BY updated_ms DESC, id DESC LIMIT ?",  # noqa: S608 - fixed columns, bound values
                (*args, int(limit)),
            ).fetchall()
        return [self._run(r) for r in rows]

    # ------------------------------------------------------------ what ended, in order

    def _ended(
        self,
        cols: str,
        table: str,
        where: list[str],
        args: list[Any],
        *,
        after_ms: int | None,
        until_ms: int | None,
        oldest_first: bool,
        limit: int | None,
    ) -> list[Any]:
        """The rows of ``table`` that ``where`` holds, in the order they ended
        (:func:`end_key`), within ``after_ms`` (not at it) and ``until_ms`` (at it too)."""
        where, args = [*where], [*args]
        if after_ms is not None:
            where.append("updated_ms > ?")
            args.append(after_ms)
        if until_ms is not None:
            where.append("updated_ms <= ?")
            args.append(until_ms)
        order = "ASC" if oldest_first else "DESC"
        with self._lock:
            return self._conn.execute(
                f"SELECT {cols} FROM {table} WHERE {' AND '.join(where)}"  # noqa: S608 - fixed columns and tables, bound values
                f" ORDER BY updated_ms {order}, id {order} LIMIT ?",
                (*args, -1 if limit is None else int(limit)),
            ).fetchall()

    def runs_ended(
        self,
        project: str,
        *,
        states: Collection[str],
        level: int | None = None,
        cell: str | None = None,
        after_ms: int | None = None,
        until_ms: int | None = None,
        oldest_first: bool = False,
        limit: int | None = None,
    ) -> list[Run]:
        """The runs of ``project`` that ended in one of ``states``, in the order they ended
        (:func:`end_key`): the newest first, or the oldest with ``oldest_first``. Only those
        that ended after ``after_ms`` and at or before ``until_ms`` when given, at ``level``
        (:attr:`Run.level`) and in ``cell`` (:attr:`Run.cell`) when given; at most
        ``limit``, every one with ``None``. Read from the table itself, never from a page of
        it: what a goal is judged by is read here (``goals.window``)."""
        where, args = _narrowed(project, states, level=level, cell=cell)
        rows = self._ended(
            _RUN_COLS,
            "runs",
            where,
            args,
            after_ms=after_ms,
            until_ms=until_ms,
            oldest_first=oldest_first,
            limit=limit,
        )
        return [self._run(r) for r in rows]

    def cell_record(
        self, project: str, *, states: Collection[str], cells: Collection[str] | None, newest: int
    ) -> dict[str, tuple[list[tuple[str, bool, int, int]], list[Run]]]:
        """Per cell of ``project`` (those named in ``cells``, else every cell a run was kept
        in): how its runs that ended in one of ``states`` ended, counted as ``(state,
        corrected, nudges, runs)`` over the index ``runs_ends``, and the ``newest`` of them
        one by one (:meth:`runs_ended`, over ``runs_cell``). One hold of the lock, so the
        counts and the runs agree. Blocking."""
        if cells is not None and not cells:
            return {}
        where, args = _narrowed(project, states)
        if cells is None:
            where.append("cell != ''")
        else:
            where.append(f"cell IN ({', '.join('?' for _ in cells)})")
            args.extend(cells)
        found: dict[str, tuple[list[tuple[str, bool, int, int]], list[Run]]] = {}
        clause = " AND ".join(where)
        with self._lock:
            rows = self._conn.execute(
                f"SELECT cell, state, corrected, nudges, COUNT(*) FROM runs WHERE {clause}"  # noqa: S608 - fixed columns, bound values
                " GROUP BY 1, 2, 3, 4",
                args,
            ).fetchall()
            for row in rows:
                counted = (str(row[1]), bool(row[2]), int(row[3]), int(row[4]))
                found.setdefault(str(row[0]), ([], []))[0].append(counted)
            for cell, (_counted, runs) in found.items():
                runs.extend(self.runs_ended(project, states=states, cell=cell, limit=newest))
        return found

    def proposals_ended(
        self,
        project: str,
        *,
        states: Collection[str],
        source: str | None = None,
        after_ms: int | None = None,
        until_ms: int | None = None,
        oldest_first: bool = False,
        limit: int | None = None,
    ) -> list[Proposal]:
        """:meth:`runs_ended` for proposals: those of ``project`` in one of ``states``, of
        ``source`` when given, in the order they were last changed (:func:`end_key`)."""
        where, args = _narrowed(project, states, source=source)
        rows = self._ended(
            _PROPOSAL_COLS,
            "proposals",
            where,
            args,
            after_ms=after_ms,
            until_ms=until_ms,
            oldest_first=oldest_first,
            limit=limit,
        )
        return [self._proposal(r) for r in rows]

    def save_run(
        self,
        run: Run,
        *,
        state: str | None = None,
        stage: str | None = None,
        note: str | None = None,
        **data: Any,
    ) -> Run:
        """Write ``run`` back with the given changes merged into its ``data``."""
        if state is not None:
            run.state = state
        if stage is not None:
            run.stage = stage
        if note is not None:
            run.note = note
        run.data.update(data)
        run.updated_ms = now_ms()
        with self._lock:
            self._write_run(run)
            self._conn.commit()
        return run

    def _write_run(self, run: Run) -> None:
        self._conn.execute(
            "UPDATE runs SET state = ?, stage = ?, data = ?, note = ?, updated_ms = ?,"
            " corrected = ?, nudges = ? WHERE id = ?",
            (
                run.state,
                run.stage,
                json.dumps(run.data),
                redact_secrets(run.note),
                run.updated_ms,
                int(corrected(run.data)),
                nudges(run.data),
                run.id,
            ),
        )

    def runs_since(self, since_ms: int, *, project: str = "") -> int:
        where = "started_ms >= ?" + (" AND project = ?" if project else "")
        args: tuple[Any, ...] = (since_ms, project) if project else (since_ms,)
        with self._lock:
            row = self._conn.execute(
                f"SELECT COUNT(*) FROM runs WHERE {where}",  # noqa: S608 - fixed clause, bound values
                args,
            ).fetchone()
        return int(row[0]) if row else 0

    # ------------------------------------------------------------ journal

    def write(self, run_id: str, kind: str, text: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO journal (run, ts_ms, kind, text) VALUES (?, ?, ?, ?)",
                (run_id, now_ms(), kind, redact_secrets(text.strip())[:1200]),
            )
            self._conn.commit()

    def journal(self, run_id: str, limit: int | None = 80) -> list[dict[str, Any]]:
        """A run's newest journal lines, the oldest of them first; every one with ``None``."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT ts_ms, kind, text FROM journal WHERE run = ? ORDER BY id DESC LIMIT ?",
                (run_id, -1 if limit is None else int(limit)),
            ).fetchall()
        return [{"ts_ms": int(r[0]), "kind": str(r[1]), "text": str(r[2])} for r in reversed(rows)]

    # ------------------------------------------------------------ checks

    @staticmethod
    def _check(row: Any) -> Check:
        return Check(
            id=str(row[0]),
            project=str(row[1]),
            title=str(row[2]),
            command=str(row[3]),
            trigger=str(row[4]),
            origin=str(row[5]),
            passes=int(row[6]),
            fails=int(row[7]),
            state=str(row[8]),
            created_ms=int(row[9]),
            used_ms=int(row[10]),
            kept_ms=int(row[11]),
        )

    def checks(self, project: str = "", *, states: tuple[str, ...] = ()) -> list[Check]:
        where: list[str] = []
        args: list[Any] = []
        if project:
            where.append("project = ?")
            args.append(project)
        if states:
            where.append(f"state IN ({', '.join('?' for _ in states)})")
            args.extend(states)
        clause = f" WHERE {' AND '.join(where)}" if where else ""
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, project, title, command, trigger, origin, passes, fails, state,"  # noqa: S608 - fixed columns, bound values
                f" created_ms, used_ms, kept_ms FROM checks{clause}"
                " ORDER BY used_ms DESC, created_ms DESC",
                args,
            ).fetchall()
        return [self._check(r) for r in rows]

    def note_check(
        self, project: str, command: str, *, trigger: str, origin: str, title: str = ""
    ) -> None:
        """Remember a command a run checked its change with (a candidate until it proves one)."""
        with self._lock:
            self._conn.execute(
                "INSERT OR IGNORE INTO checks (id, project, title, command, trigger, origin,"
                " created_ms) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (new_id(), project, title, command, trigger, origin, now_ms()),
            )
            self._conn.commit()

    def count_check(self, check_id: str, *, passed: bool) -> None:
        column = "passes" if passed else "fails"
        with self._lock:
            self._conn.execute(
                f"UPDATE checks SET {column} = {column} + 1, used_ms = ? WHERE id = ?",  # noqa: S608 - one of two fixed names
                (now_ms(), check_id),
            )
            self._conn.commit()

    def set_check_state(self, check_id: str, state: str) -> None:
        with self._lock:
            self._conn.execute("UPDATE checks SET state = ? WHERE id = ?", (state, check_id))
            self._conn.commit()

    def keep_merged(
        self,
        run_id: str,
        head: str,
        *,
        project: str = "",
        commands: Sequence[str] | None = None,
        trigger: str | None = None,
        ends: Run | None = None,
        corrected: bool = False,
    ) -> bool:
        """A merge of ``head``, a commit of the run, was seen: settle it, once.

        The merge is written down (``merges``) in the transaction that keeps its checks, so
        a later pass, or another process that sees the same merge, keeps nothing again; two
        that see it at the same moment wait for each other (``BEGIN IMMEDIATE``) and the
        second finds it written down. Returns whether this call settled it. A run merged
        twice (its pull request while a follow-up was built, then the follow-up's) is
        settled once for each commit (``review.settle_merge``, the only caller).

        ``commands`` are the ``CHECK:`` commands that passed on the merged commit (the
        judgements of that very commit, ``checks.proved``; none when the judge never passed
        it, ``review._kept``), stored for ``project`` by whichever run named them first.
        Only those: a command the run named for an earlier version of its change, which
        that version passed and a later one failed or left out, proved nothing about the
        change that was merged. ``None`` (a run judged before Folio wrote them down) keeps
        the candidates the run itself named, as Folio did then.

        ``trigger`` is the folder the merged change lived in (``checks.area``; ``""`` is
        the project's root); every check kept here guards that folder from then on. A
        candidate carries the folder of the change it first passed, which may be a change
        that was never merged and lay elsewhere: that proved nothing about its folder.
        ``None`` (a run judged before Folio wrote the folder down) leaves the folder as it
        was noted. A check that is kept already keeps its folder, and an archived one stays
        archived. Each check kept here is dated now (``kept_ms``): it is in effect from the
        merge on, not from when it was noted.

        ``ends`` is the run when this merge ends it: the same transaction writes it down
        ``merged`` and still ``landing`` (with ``corrected``), also when the merge was
        settled already, and ``ends`` takes that on once it is committed. Then a failure
        leaves the run in review, merge and checks unwritten, and the next look settles it.
        """
        where, args = "origin = ?", [run_id]
        if commands is not None:
            named = list(dict.fromkeys(commands)) if project else []
            where = f"project = ? AND command IN ({', '.join('?' for _ in named)})"
            args = [project, *named]
        # In effect from this merge on: the Learning Book dates the check from here.
        kept = "state = 'active', kept_ms = ?"
        values: list[Any] = [now_ms()]
        if trigger is not None:
            kept += ", trigger = ?"
            values.append(trigger)
        ended = None
        if ends is not None:
            data = {**ends.data, "corrected": corrected}
            ended = replace(ends, state="merged", stage="landing", data=data, updated_ms=now_ms())
        # The connection commits the transaction, or rolls all of it back on any error:
        # then nothing of the merge is written, nor the run's end.
        with self._lock, self._conn:
            self._conn.execute("BEGIN IMMEDIATE")
            settled = self._conn.execute(
                "INSERT OR IGNORE INTO merges (run, head, at_ms) VALUES (?, ?, ?)",
                (run_id, head, now_ms()),
            ).rowcount
            if settled:
                self._conn.execute(
                    f"UPDATE checks SET {kept} WHERE state = 'candidate' AND ({where})",  # noqa: S608 - fixed columns, bound values
                    [*values, *args],
                )
            if ended is not None:
                self._write_run(ended)
        if ends is not None and ended is not None:
            ends.state, ends.stage, ends.data = ended.state, ended.stage, ended.data
            ends.updated_ms = ended.updated_ms
        return bool(settled)

    def merges(self, run_id: str) -> list[str]:
        """The commits of the run whose merge was settled, in the order they were."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT head FROM merges WHERE run = ? ORDER BY at_ms, rowid", (run_id,)
            ).fetchall()
        return [str(row[0]) for row in rows]

    # ------------------------------------------------------------ rests

    def rests(self, project: str = "") -> list[Rest]:
        clause = " WHERE project = ?" if project else ""
        with self._lock:
            rows = self._conn.execute(
                f"SELECT {_REST_COLS} FROM rests{clause} ORDER BY project, source",  # noqa: S608 - fixed columns, bound values
                (project,) if project else (),
            ).fetchall()
        return [
            Rest(
                project=str(r[0]),
                source=str(r[1]),
                since_ms=int(r[2]),
                until_ms=int(r[3]),
                declined=int(r[4]),
                discarded=int(r[5]),
                last=str(r[6]),
            )
            for r in rows
        ]

    def set_rest(self, rest: Rest) -> None:
        with self._lock:
            self._conn.execute(
                f"INSERT OR REPLACE INTO rests ({_REST_COLS}) VALUES (?, ?, ?, ?, ?, ?, ?)",  # noqa: S608 - fixed column list
                (
                    rest.project,
                    rest.source,
                    rest.since_ms,
                    rest.until_ms,
                    rest.declined,
                    rest.discarded,
                    rest.last,
                ),
            )
            self._conn.commit()

    def clear_rest(self, project: str, source: str) -> None:
        with self._lock:
            self._conn.execute(
                "DELETE FROM rests WHERE project = ? AND source = ?", (project, source)
            )
            self._conn.commit()

    # ------------------------------------------------------------ goals

    @staticmethod
    def _goal(row: Any) -> Goal:
        return Goal(
            id=str(row[0]),
            project=str(row[1]),
            kind=str(row[2]),
            subject=str(row[3]),
            metric=str(row[4]),
            target=int(row[5]),
            span=int(row[6]),
            unit=str(row[7]),
            baseline=_loads(row[8], {}),
            after_ms=int(row[9]),
            state=str(row[10]),
            result=_loads(row[11], {}),
            opened_ms=int(row[12]),
            settled_ms=int(row[13]),
            trigger=_loads(row[14], {}),
            prediction=_loads(row[15], {}),
            guardrails=_loads(row[16], []),
            parents=_loads(row[17], []),
            reason=_loads(row[18], {}),
        )

    def goals(
        self,
        project: str = "",
        *,
        states: tuple[str, ...] = (),
        ids: tuple[str, ...] = (),
        settled_after: int = 0,
        limit: int | None = 200,
    ) -> list[Goal]:
        """Goals, the newest first; only those named in ``ids`` when it names any, only those
        that ended after ``settled_after`` when it is set. ``limit=None``: every one."""
        where, args = _narrowed(project, states, ids)
        if settled_after:
            where.append("settled_ms > ?")
            args.append(settled_after)
        clause = f" WHERE {' AND '.join(where)}" if where else ""
        with self._lock:
            rows = self._conn.execute(
                f"SELECT {_GOAL_COLS} FROM goals{clause}"  # noqa: S608 - fixed columns, bound values
                " ORDER BY opened_ms DESC, rowid DESC LIMIT ?",
                (*args, -1 if limit is None else int(limit)),
            ).fetchall()
        return [self._goal(r) for r in rows]

    def open_goal(self, goal: Goal) -> Goal:
        """Write a new goal with everything it asks for and expects. The only call that does."""
        goal.id = goal.id or new_id()
        goal.opened_ms = goal.opened_ms or now_ms()
        with self._lock:
            self._conn.execute(
                f"INSERT INTO goals ({_GOAL_COLS}) VALUES"  # noqa: S608 - fixed column list
                " (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    goal.id,
                    goal.project,
                    goal.kind,
                    goal.subject,
                    goal.metric,
                    goal.target,
                    goal.span,
                    goal.unit,
                    json.dumps(goal.baseline),
                    goal.after_ms,
                    goal.state,
                    json.dumps(goal.result),
                    goal.opened_ms,
                    goal.settled_ms,
                    json.dumps(goal.trigger),
                    json.dumps(goal.prediction),
                    json.dumps(goal.guardrails),
                    json.dumps(goal.parents),
                    json.dumps(goal.reason),
                ),
            )
            self._conn.commit()
        return goal

    def settle_goal(
        self,
        goal: Goal,
        state: str,
        result: dict[str, Any],
        stamp: int,
        *,
        reason: dict[str, Any] | None = None,
    ) -> Goal:
        """Write an open goal's end: one of :data:`GOAL_ENDS`, its numbers and the reason.

        What it asked for and expected (metric, target, span, prediction, guardrails) is
        never written again. A goal that already ended keeps its end: it is returned as
        it was given, unchanged.
        """
        if state not in GOAL_ENDS:
            raise ValueError(f"not an end of a goal: {state!r}")
        with self._lock:
            done = self._conn.execute(
                "UPDATE goals SET state = ?, result = ?, reason = ?, settled_ms = ?"
                " WHERE id = ? AND state = 'open'",
                (state, json.dumps(result), json.dumps(reason or {}), stamp, goal.id),
            )
            self._conn.commit()
        if done.rowcount:
            goal.state, goal.result, goal.settled_ms = state, dict(result), stamp
            goal.reason = dict(reason or {})
        return goal

    # ------------------------------------------------------------ lessons

    def add_lesson(
        self, project: str, text: str, *, run: str = "", kind: str = "warning", finding: str = ""
    ) -> None:
        """Keep a lesson. ``kind`` is one of :data:`LESSON_KINDS`; ``finding`` is the title of
        the proposal an established entry settles (no later proposal for it is stored)."""
        if kind not in LESSON_KINDS:
            raise ValueError(f"unknown lesson kind: {kind}")
        text = " ".join(text.split())[: _LESSON_CHARS[kind]]
        if not text:
            return
        with self._lock:
            cursor = self._conn.execute(
                "INSERT INTO lessons (project, run, ts_ms, text, kind, finding)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (project, run, now_ms(), text, kind, " ".join(finding.split())[:200]),
            )
            if self._fts:
                self._conn.execute(
                    "INSERT INTO lessons_fts (rowid, text, project) VALUES (?, ?, ?)",
                    (cursor.lastrowid, text, project),
                )
            self._conn.commit()

    def lessons(
        self, project: str = "", limit: int = 30, *, kind: str = ""
    ) -> list[dict[str, Any]]:
        """The newest lessons, of both kinds unless ``kind`` names one."""
        where: list[str] = []
        args: list[Any] = []
        if project:
            where.append("project = ?")
            args.append(project)
        if kind:
            where.append("kind = ?")
            args.append(kind)
        clause = f" WHERE {' AND '.join(where)}" if where else ""
        with self._lock:
            rows = self._conn.execute(
                f"SELECT id, project, text, ts_ms, kind FROM lessons{clause}"  # noqa: S608 - fixed clause, bound values
                " ORDER BY id DESC LIMIT ?",
                (*args, limit),
            ).fetchall()
        return [
            {
                "id": str(r[0]),
                "project": str(r[1]),
                "text": str(r[2]),
                "ts_ms": int(r[3]),
                "kind": str(r[4]),
            }
            for r in rows
        ]

    def recall(
        self, project: str, words: str, limit: int = 4, *, kind: str = "warning"
    ) -> list[str]:
        """Lessons of one ``kind`` in ``project`` that share words with ``words``, best first."""
        terms = [w for w in _terms(words) if len(w) > 3][:12]
        if not terms:
            return []
        with self._lock:
            if self._fts:
                query = " OR ".join(f'"{t}"' for t in terms)
                try:
                    rows = self._conn.execute(
                        "SELECT lessons_fts.text FROM lessons_fts"
                        " JOIN lessons ON lessons.id = lessons_fts.rowid"
                        " WHERE lessons_fts MATCH ? AND lessons_fts.project = ?"
                        " AND lessons.kind = ? ORDER BY lessons_fts.rank LIMIT ?",
                        (query, project, kind, int(limit)),
                    ).fetchall()
                    return [str(r[0]) for r in rows]
                except sqlite3.OperationalError:  # an odd token broke the match query: use LIKE
                    pass
            likes = " OR ".join("text LIKE ?" for _ in terms)
            rows = self._conn.execute(
                f"SELECT text FROM lessons WHERE project = ? AND kind = ? AND ({likes})"  # noqa: S608 - fixed clause, bound values
                " ORDER BY id DESC LIMIT ?",
                (project, kind, *[f"%{t}%" for t in terms], int(limit)),
            ).fetchall()
        return [str(r[0]) for r in rows]

    def settled(self, project: str, title: str) -> str:
        """The established entry that already answers a proposal with this title, or ``""``.

        Only an entry that carries a finding counts: a run its agent declined with an
        explanation (the thing exists already, the premise was wrong).
        """
        with self._lock:
            rows = self._conn.execute(
                "SELECT finding, text FROM lessons WHERE project = ? AND kind = 'established'"
                " AND finding != '' ORDER BY id DESC",
                (project,),
            ).fetchall()
        return next((str(text) for finding, text in rows if same_finding(str(finding), title)), "")


_EDGES: Final[str] = ".,;:!?()[]{}<>\"'`*"
_NAME_MARKS: Final[str] = "/\\._#"


def _finding_words(title: str) -> tuple[set[str], set[str]]:
    """``(names, plain words)`` of a title. A name identifies one thing: a path, a number,
    an identifier (the word holds a digit or one of :data:`_NAME_MARKS`)."""
    names: set[str] = set()
    plain: set[str] = set()
    for raw in title.lower().split():
        word = raw.strip(_EDGES)
        if any(char.isdigit() or char in _NAME_MARKS for char in word):
            names.add(word)
        elif len(word) > 2:
            plain.add(word)
    return names, plain


def same_finding(one: str, other: str) -> bool:
    """Do two proposal titles name the same finding, also when worded a little differently?

    Every path, number and identifier must be the same in both: "tests for a.py" is never
    "tests for b.py", and issue #12 is never issue #13. Of the plain words,
    :data:`SAME_FINDING_WORDS` must be shared, and the shared ones must be
    :data:`SAME_FINDING_SHARE` of all the plain words the two titles hold together.
    """
    names, plain = _finding_words(one)
    other_names, other_plain = _finding_words(other)
    if names != other_names:
        return False
    shared, every = len(plain & other_plain), len(plain | other_plain)
    part, whole = SAME_FINDING_SHARE
    return shared >= SAME_FINDING_WORDS and shared * whole >= every * part


def _terms(text: str) -> list[str]:
    out: list[str] = []
    word = ""
    for char in text.lower():
        if char.isalnum() or char == "_":
            word += char
        elif word:
            out.append(word)
            word = ""
    if word:
        out.append(word)
    seen: set[str] = set()
    unique: list[str] = []
    for term in out:
        if term not in seen:
            seen.add(term)
            unique.append(term)
    return unique

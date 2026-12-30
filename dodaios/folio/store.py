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
by words. A run keeps the cell it was started in. A lesson also holds the cell
it was learned in, how many prompts held it and the cells of their runs, and
whether it is still offered (``lesson_worth.py``). What a lesson is judged by is
counted as runs end (``cell_ends``, ``lesson_ends``), so reading it never reads
the history.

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

from . import old_counts

DB_NAME: Final[str] = "folio.db"

PROPOSAL_OPEN: Final[tuple[str, ...]] = ("proposed", "queued", "running", "review")
RUN_SETTLED: Final[tuple[str, ...]] = ("merged", "closed", "failed", "declined", "stopped")
#: A run in one of these has not come to an end yet: its coding agent works, or its change
#: waits for the person. Every other state is in :data:`RUN_SETTLED`.
RUN_UNDER_WAY: Final[tuple[str, ...]] = ("building", "review")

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
    cell       TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS runs_state ON runs(state);
CREATE INDEX IF NOT EXISTS runs_updated ON runs(updated_ms);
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
    UNIQUE (project, command)
);
CREATE TABLE IF NOT EXISTS lessons (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    project TEXT NOT NULL,
    run     TEXT NOT NULL DEFAULT '',
    ts_ms   INTEGER NOT NULL,
    text    TEXT NOT NULL,
    kind    TEXT NOT NULL DEFAULT 'warning',
    finding TEXT NOT NULL DEFAULT '',
    cell    TEXT NOT NULL DEFAULT '',
    uses    INTEGER NOT NULL DEFAULT 0,
    state   TEXT NOT NULL DEFAULT 'active',
    archived_ms INTEGER NOT NULL DEFAULT 0,
    worth   TEXT NOT NULL DEFAULT '{}',
    shown_in TEXT NOT NULL DEFAULT '[]',
    opened  INTEGER NOT NULL DEFAULT 0,
    due     INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS lesson_runs (
    lesson     INTEGER NOT NULL,
    started_ms INTEGER NOT NULL,
    run        TEXT NOT NULL,
    PRIMARY KEY (lesson, started_ms, run)
);
CREATE TABLE IF NOT EXISTS run_ends (
    project    TEXT NOT NULL,
    started_ms INTEGER NOT NULL,
    run        TEXT NOT NULL,
    cell       TEXT NOT NULL,
    clean      INTEGER NOT NULL,
    recorded   INTEGER NOT NULL,
    PRIMARY KEY (project, started_ms, run)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS run_ends_cell
    ON run_ends(project, cell, started_ms, run, clean, recorded);
CREATE TABLE IF NOT EXISTS cell_ends (
    project    TEXT NOT NULL,
    cell       TEXT NOT NULL,
    bare       INTEGER NOT NULL DEFAULT 0,
    bare_clean INTEGER NOT NULL DEFAULT 0,
    held       INTEGER NOT NULL DEFAULT 0,
    held_clean INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (project, cell)
);
CREATE TABLE IF NOT EXISTS lesson_ends (
    lesson         INTEGER NOT NULL,
    cell           TEXT NOT NULL,
    with_runs      INTEGER NOT NULL DEFAULT 0,
    with_clean     INTEGER NOT NULL DEFAULT 0,
    bare_runs      INTEGER NOT NULL DEFAULT 0,
    bare_clean     INTEGER NOT NULL DEFAULT 0,
    left_out       INTEGER NOT NULL DEFAULT 0,
    left_out_clean INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (lesson, cell)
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
#: Columns a ``folio.db`` from before the second kind, or before lessons had a scope, a use
#: count, the cells they were shown in, a state and their counts, lacks. Each is added by
#: name when it is missing, so this step has no number and no place in an order of steps.
_LESSON_ADDED: Final[dict[str, str]] = {
    "kind": "TEXT NOT NULL DEFAULT 'warning'",
    "finding": "TEXT NOT NULL DEFAULT ''",
    "cell": "TEXT NOT NULL DEFAULT ''",
    "uses": "INTEGER NOT NULL DEFAULT 0",
    "state": "TEXT NOT NULL DEFAULT 'active'",
    "archived_ms": "INTEGER NOT NULL DEFAULT 0",
    "worth": "TEXT NOT NULL DEFAULT '{}'",
    "shown_in": "TEXT NOT NULL DEFAULT '[]'",
    "opened": "INTEGER NOT NULL DEFAULT 0",
    "due": "INTEGER NOT NULL DEFAULT 0",
}
#: A lesson is offered to coding agents while ``active``; an ``archived`` one never again.
LESSON_ACTIVE: Final[str] = "active"
LESSON_ARCHIVED: Final[str] = "archived"
_LESSON_COLS: Final[str] = (
    "id, project, run, ts_ms, text, kind, finding, cell, uses, state, archived_ms, worth,"
    " shown_in, opened, due"
)
#: The same columns, named by table, for a query that joins ``lessons_fts``.
_LESSON_COLS_JOINED: Final[str] = ", ".join(f"lessons.{c.strip()}" for c in _LESSON_COLS.split(","))
#: The cell of a run's proposal, in SQL: the same words as :func:`scope`. Used once, for the
#: runs of a file from before runs kept the cell they were started in (``runs.cell``).
_PROPOSAL_CELL: Final[str] = (
    "SELECT p.source || '/' || p.kind || '/' || p.level FROM proposals p WHERE p.id = runs.proposal"
)
#: The counts of ``lesson_ends``, in the order :meth:`FolioStore.lesson_ends` gives them.
_LESSON_ENDS: Final[tuple[str, ...]] = (
    "with_runs",
    "with_clean",
    "bare_runs",
    "bare_clean",
    "left_out",
    "left_out_clean",
)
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
    "id, proposal, project, mode, state, stage, data, note, started_ms, updated_ms, cell"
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
_GOAL_GUARDS: Final[tuple[str, ...]] = (
    """CREATE TRIGGER IF NOT EXISTS goals_keep_their_bet
BEFORE UPDATE OF id, project, kind, subject, metric, target, span, unit, baseline, after_ms,
    "trigger", prediction, guardrails, parents, opened_ms ON goals
BEGIN SELECT RAISE(ABORT, 'a goal keeps what it asked for'); END""",
    """CREATE TRIGGER IF NOT EXISTS goals_keep_their_end
BEFORE UPDATE ON goals WHEN OLD.state <> 'open'
BEGIN SELECT RAISE(ABORT, 'a goal that ended stays as it ended'); END""",
)
#: The ``meta`` keys of the lessons' counts (``_count_ends``), written with them: when the
#: file was first counted (a run with no record of its prompts that started before then is an
#: earlier version's), and the newest ``runs.updated_ms`` whose write was counted (a newer one
#: was written by an earlier version, after a downgrade, so the file is counted again).
_COUNTED: Final[str] = "lessons_counted_at"
_COUNTED_THROUGH: Final[str] = "lessons_counted_through"


def now_ms() -> int:
    return int(time.time() * 1000)


def new_id() -> str:
    return uuid.uuid4().hex[:12]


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
    #: base_sha, head, session_id, provider, pr, tests, changed, summary, critic,
    #: nudges, answers, released, ci_fixes.
    data: dict[str, Any] = field(default_factory=dict)
    note: str = ""
    started_ms: int = 0
    updated_ms: int = 0
    #: The cell of its proposal when it was opened (:func:`scope`): the kind of work it was
    #: started in, never changed after, also when its proposal's kind or level is. Everything
    #: that files a run reads it from here: the lessons it is offered and counted for, the
    #: record of its kind of work, the choice, and its level (``record.py``, ``capability.py``).
    cell: str = ""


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


def scope(source: str, kind: str, level: int) -> str:
    """A cell (``record.py``) as one word, ``"source/kind/level"``: where a lesson was
    learned, and so where it applies."""
    return f"{source}/{kind}/{level}"


def cell_parts(cell: str) -> tuple[str, str, int] | None:
    """The ``(source, kind, level)`` of a cell :func:`scope` wrote; ``None`` for a run kept
    without one (a file from before runs kept theirs, whose proposal was gone)."""
    source, _, rest = cell.partition("/")
    kind, _, level = rest.rpartition("/")
    return (source, kind, int(level)) if source and kind and level.isdigit() else None


@dataclass(frozen=True, slots=True)
class LookCounts:
    """Everything a look at a lesson's first runs reads, read at one moment
    (:meth:`FolioStore.look_counts`): the lesson; where the last of its runs opened; per cell
    (runs, merged as built) of those of them that ended and of the ended runs opened after
    the last of them that count without it; its counts and its project's as runs ended
    (``lesson_ends``, ``cell_ends``); the runs of its project still under way; and when the
    file was first counted (a run with no record that started before then is an earlier
    version's, :meth:`FolioStore._end`)."""

    lesson: Lesson
    last: tuple[int, str]
    with_it: dict[str, tuple[int, int]]
    later: dict[str, tuple[int, int]]
    kept: dict[str, tuple[int, int, int, int, int, int]]
    ends: dict[str, tuple[int, int, int, int]]
    under_way: list[Run]
    counted_at: int


def lessons_held(data: dict[str, Any]) -> frozenset[int] | None:
    """The lessons a run's prompts held (``data["lessons"]``, :meth:`FolioStore.offered`);
    ``None`` for a run whose prompts were not written down."""
    ids = data.get("lessons")
    return frozenset(int(x) for x in ids) if isinstance(ids, list) else None


@dataclass(frozen=True, slots=True)
class Lesson:
    """One lesson as Folio keeps it (``lessons``, ``lesson_worth.py``)."""

    id: int
    project: str
    text: str
    ts_ms: int
    #: One of :data:`LESSON_KINDS`.
    kind: str = "warning"
    #: The run it came from; empty for a lesson no run taught (a missed goal's).
    run: str = ""
    #: The cell it was learned in (:func:`scope`); empty when it applies to the project.
    cell: str = ""
    #: How many prompts sent to a coding agent held it.
    uses: int = 0
    #: :data:`LESSON_ACTIVE` or :data:`LESSON_ARCHIVED`.
    state: str = LESSON_ACTIVE
    archived_ms: int = 0
    #: The verdict of its last look and the counts it was taken on (``lesson_worth.review``),
    #: kept once archived; empty before its first look.
    worth: dict[str, Any] = field(default_factory=dict)
    #: The cells whose runs it was put in front of (:meth:`FolioStore.offered`): its own,
    #: and those it was offered to because none of their own lessons matched.
    shown_in: tuple[str, ...] = ()
    #: How many runs its prompts were sent to (``lesson_runs``, the run it came from left out).
    opened: int = 0
    #: How many of those its next look takes, the first opened (``lesson_worth.review``); 0
    #: before the first look, which takes ``lesson_worth.MIN_RUNS``.
    due: int = 0

    @property
    def applies_in(self) -> tuple[str, ...]:
        """The cells it applies in: its own and every cell whose runs it was put in front of.
        ``()`` for a lesson without a cell: it applies to every run of its project."""
        return tuple(sorted({self.cell, *self.shown_in})) if self.cell else ()

    def to_json(self) -> dict[str, Any]:
        return {
            "id": str(self.id),
            "project": self.project,
            "text": self.text,
            "ts_ms": self.ts_ms,
            "kind": self.kind,
            "cell": self.cell,
            "runs": [self.run] if self.run else [],
            "uses": self.uses,
            "state": self.state,
            "archived_ms": self.archived_ms,
            "worth": dict(self.worth),
            "shown_in": list(self.shown_in),
        }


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
        # Tables and indexes a file lacks, each made only if missing: safe to break off.
        self._conn.executescript(_SCHEMA)
        try:
            self._conn.execute(_FTS)
            self._fts = True
        except sqlite3.OperationalError:  # this SQLite has no FTS5: lessons are matched by LIKE
            self._fts = False
        self._migrate()

    def _migrate(self) -> None:
        """Bring a file from an earlier version up to date in one transaction: the columns it
        lacks, what fills them and the counts its runs say, with what marks each as done.
        Broken off anywhere (a crash, a full disk, a lock), the file stays as it was and the
        next open does it all again."""
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            self._add_run_cells()
            self._add_lesson_columns()
            self._adopt_declined()
            self._adopt_crashed()
            self._adopt_goal_bets()
            counted = self._conn.execute(
                "SELECT value FROM meta WHERE key = ?", (_COUNTED,)
            ).fetchone()
            self._counted_at = int(counted[0]) if counted else now_ms()
            through = self._conn.execute(
                "SELECT (SELECT MAX(updated_ms) FROM runs),"
                " (SELECT CAST(value AS INTEGER) FROM meta WHERE key = ?)",
                (_COUNTED_THROUGH,),
            ).fetchone()
            if counted is None or (through[0] or 0) > (through[1] or 0):
                self._count_ends(int(through[0] or 0))
            self._conn.commit()
        except BaseException:  # broad-except: whatever broke it off, keep nothing of it
            self._conn.rollback()
            raise

    def _add_run_cells(self) -> None:
        """A file from before runs kept their cell gets each run's from its proposal, once."""
        have = {str(row[1]) for row in self._conn.execute("PRAGMA table_info(runs)")}
        if "cell" not in have:
            self._conn.execute("ALTER TABLE runs ADD COLUMN cell TEXT NOT NULL DEFAULT ''")
            self._conn.execute(f"UPDATE runs SET cell = COALESCE(({_PROPOSAL_CELL}), '')")  # noqa: S608 - fixed clause

    def _add_lesson_columns(self) -> None:
        """A file from before lessons had a kind gets the columns; its lessons are warnings.
        A file from before lessons had a cell gets each lesson's cell from the run it came
        from, once; a lesson no run taught applies to the whole project, as before. Every
        lesson starts active and unused: what was in earlier prompts was never written."""
        have = {str(row[1]) for row in self._conn.execute("PRAGMA table_info(lessons)")}
        for name, declared in _LESSON_ADDED.items():
            if name not in have:
                self._conn.execute(f"ALTER TABLE lessons ADD COLUMN {name} {declared}")
        if "cell" not in have:
            self._conn.execute(
                "UPDATE lessons SET cell = COALESCE((SELECT cell FROM runs"
                " WHERE runs.id = lessons.run), '') WHERE run != ''"
            )

    def _count_ends(self, newest: int) -> None:
        """A file from before lessons were counted as runs end gets the counts from its runs
        (``old_counts.py``), by the rule :meth:`_add_end` and :meth:`_opened_with` keep: once,
        and again when an earlier version wrote runs since (``newest``, the newest
        ``runs.updated_ms``, is past :data:`_COUNTED_THROUGH`)."""
        for table in ("cell_ends", "lesson_ends", "lesson_runs", "run_ends"):
            self._conn.execute(f"DELETE FROM {table}")  # noqa: S608 - one of four fixed names
        lessons = [
            (int(lesson), str(project), str(origin), int(ts))
            for lesson, project, origin, ts in self._conn.execute(
                "SELECT id, project, run, ts_ms FROM lessons"
            )
        ]
        rows = self._conn.execute(f"SELECT {_RUN_COLS} FROM runs").fetchall()  # noqa: S608 - fixed columns
        runs = [
            (run, None if end is None else end[0])
            for run, end in ((run, self._end(run)) for run in map(self._run, rows))
        ]
        found = old_counts.count(
            lessons,
            [
                (run.project, run.id, run.started_ms, run.cell, clean, lessons_held(run.data))
                for run, clean in runs
            ],
        )
        self._conn.executemany(
            "INSERT INTO cell_ends (project, cell, bare, bare_clean, held, held_clean)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            [(project, cell, *tally) for (project, cell), tally in found.cells.items()],
        )
        self._conn.executemany(
            f"INSERT INTO lesson_ends (lesson, cell, {', '.join(_LESSON_ENDS)})"  # noqa: S608 - fixed columns
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [(lesson, cell, *row) for (lesson, cell), row in found.lessons.items()],
        )
        self._conn.executemany(
            "INSERT INTO run_ends (project, started_ms, run, cell, clean, recorded)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            found.ends,
        )
        self._conn.executemany(
            "INSERT OR IGNORE INTO lesson_runs (lesson, started_ms, run) VALUES (?, ?, ?)",
            found.opens,
        )
        self._conn.execute(
            "UPDATE lessons SET opened = (SELECT COUNT(*) FROM lesson_runs"
            " WHERE lesson_runs.lesson = lessons.id)"
        )
        self._conn.executemany(
            "INSERT INTO meta (key, value) VALUES (?, ?)"
            " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            [(_COUNTED, str(self._counted_at)), (_COUNTED_THROUGH, str(newest))],
        )

    def _counted_through(self, updated_ms: int) -> None:
        """A run was written at ``updated_ms`` and its counts with it (:data:`_COUNTED_THROUGH`)."""
        self._conn.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE"
            " SET value = excluded.value"
            " WHERE CAST(excluded.value AS INTEGER) > CAST(meta.value AS INTEGER)",
            (_COUNTED_THROUGH, str(updated_ms)),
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
        for guard in _GOAL_GUARDS:
            self._conn.execute(guard)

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
        limit: int = 200,
    ) -> list[Proposal]:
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
                f"SELECT {_PROPOSAL_COLS} FROM proposals{clause}"  # noqa: S608 - fixed columns, bound values
                " ORDER BY updated_ms DESC LIMIT ?",
                (*args, int(limit)),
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
        )

    def open_run(self, proposal: Proposal, mode: int) -> Run:
        stamp = now_ms()
        run = Run(
            id=new_id(),
            proposal=proposal.id,
            project=proposal.project,
            mode=mode,
            started_ms=stamp,
            updated_ms=stamp,
            cell=scope(proposal.source, proposal.kind, proposal.level),
        )
        with self._lock:
            self._conn.execute(
                f"INSERT INTO runs ({_RUN_COLS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",  # noqa: S608 - fixed column list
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
                ),
            )
            self._counted_through(stamp)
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
        limit: int = 100,
    ) -> list[Run]:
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
                f"SELECT {_RUN_COLS} FROM runs{clause} ORDER BY updated_ms DESC LIMIT ?",  # noqa: S608 - fixed columns, bound values
                (*args, int(limit)),
            ).fetchall()
        return [self._run(r) for r in rows]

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
            was = self._conn.execute(
                "SELECT state, data, cell FROM runs WHERE id = ?", (run.id,)
            ).fetchone()
            self._conn.execute(
                "UPDATE runs SET state = ?, stage = ?, data = ?, note = ?, updated_ms = ?"
                " WHERE id = ?",
                (
                    run.state,
                    run.stage,
                    json.dumps(run.data),
                    redact_secrets(run.note),
                    run.updated_ms,
                    run.id,
                ),
            )
            if was is not None:
                self._count_end(run, str(was[0]), str(was[1]), str(was[2]))
            self._counted_through(run.updated_ms)
            self._conn.commit()
        return run

    def _end(self, run: Run) -> tuple[bool, frozenset[int] | None] | None:
        """How ``run`` counts for the lessons of its cell: whether it merged as built, and the
        lessons its first prompt held (``None``: an earlier version's run, which wrote none
        down). ``None`` while it has not ended (``record.SETTLED``), for a run without a cell,
        and for a run of this version that ended before its prompt was sent (no record, and
        opened after the file was first counted): like a stopped run, it counts for no lesson."""
        from . import record  # record reads this module, so it is imported when it is used

        if not run.cell or run.state not in record.SETTLED:
            return None
        held = lessons_held(run.data)
        if held is None and run.started_ms >= self._counted_at:
            return None
        return record.outcome(run) == "clean", held

    def _count_end(self, run: Run, state: str, data: str, cell: str) -> None:
        """``run`` was written over a row in ``state`` with ``data``: count what changed in how
        it ended (:meth:`_end`), so the counts are those of the table as it now stands."""
        from . import record

        if state not in record.SETTLED and run.state not in record.SETTLED:
            return
        now = self._end(replace(run, cell=cell))
        before = self._end(replace(run, state=state, data=_loads(data, {}), cell=cell))
        if before != now:
            for sign, end in ((-1, before), (1, now)):
                if end is not None:
                    self._add_end(run, cell, sign, *end)

    def _add_end(
        self, run: Run, cell: str, sign: int, clean: bool, held: frozenset[int] | None
    ) -> None:
        """Count the end of ``run`` (``sign`` 1), or no longer (-1), for its cell
        (``cell_ends``) and for the lessons it says something about (``lesson_ends``): those
        its prompts held, the lessons it taught (it is left out of theirs) and, when what its
        prompts held was not written down, every lesson written after it started."""
        one, good = sign, sign * int(clean)
        kept = held is not None
        where = (run.project, run.started_ms, run.id)
        self._conn.execute(
            "DELETE FROM run_ends WHERE project = ? AND started_ms = ? AND run = ?", where
        )
        if sign > 0:
            self._conn.execute(
                "INSERT INTO run_ends (project, started_ms, run, cell, clean, recorded)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (*where, cell, int(clean), int(kept)),
            )
        self._conn.execute(
            "INSERT INTO cell_ends (project, cell, bare, bare_clean, held, held_clean)"
            " VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (project, cell) DO UPDATE SET"
            " bare = bare + excluded.bare, bare_clean = bare_clean + excluded.bare_clean,"
            " held = held + excluded.held, held_clean = held_clean + excluded.held_clean",
            (run.project, cell, 0 if kept else one, 0 if kept else good, kept * one, kept * good),
        )
        if held is None:
            self._add_to_lessons(
                "project = ? AND ts_ms > ? AND run != ?",
                (run.project, run.started_ms, run.id),
                cell,
                bare=(one, good),
            )
            return
        self._add_to_lessons("run = ?", (run.id,), cell, left_out=(one, good))
        if held:
            among = f"id IN ({', '.join('?' for _ in held)}) AND run != ?"
            self._add_to_lessons(among, (*held, run.id), cell, with_=(one, good))

    def _add_to_lessons(
        self,
        where: str,
        args: tuple[Any, ...],
        cell: str,
        *,
        with_: tuple[int, int] = (0, 0),
        bare: tuple[int, int] = (0, 0),
        left_out: tuple[int, int] = (0, 0),
    ) -> None:
        """Add to the counts of ``cell`` (``lesson_ends``) of every lesson ``where`` names."""
        added = ", ".join(f"{name} = {name} + excluded.{name}" for name in _LESSON_ENDS)
        self._conn.execute(
            f"INSERT INTO lesson_ends (lesson, cell, {', '.join(_LESSON_ENDS)})"  # noqa: S608 - fixed clauses, bound values
            f" SELECT id, ?, ?, ?, ?, ?, ?, ? FROM lessons WHERE {where}"
            f" ON CONFLICT (lesson, cell) DO UPDATE SET {added}",
            (cell, *with_, *bare, *left_out, *args),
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

    def journal(self, run_id: str, limit: int = 80) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT ts_ms, kind, text FROM journal WHERE run = ? ORDER BY id DESC LIMIT ?",
                (run_id, int(limit)),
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
                f" created_ms, used_ms FROM checks{clause} ORDER BY used_ms DESC, created_ms DESC",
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

    def promote_checks(
        self, run_id: str, *, project: str = "", commands: Sequence[str] = ()
    ) -> None:
        """The run's change was merged: the commands that checked it are kept for reuse.

        Those are the candidates the run first named, and those of ``project`` whose
        command is in ``commands`` (the ones that passed on the merged change, though
        an earlier run of the project named them first).
        """
        named = list(dict.fromkeys(commands)) if project else []
        where = "origin = ?"
        args: list[Any] = [run_id]
        if named:
            where += f" OR (project = ? AND command IN ({', '.join('?' for _ in named)}))"
            args += [project, *named]
        with self._lock:
            self._conn.execute(
                f"UPDATE checks SET state = 'active' WHERE state = 'candidate' AND ({where})",  # noqa: S608 - fixed columns, bound values
                args,
            )
            self._conn.commit()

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
        self, project: str = "", *, states: tuple[str, ...] = (), limit: int = 200
    ) -> list[Goal]:
        """Goals, the newest first."""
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
                f"SELECT {_GOAL_COLS} FROM goals{clause}"  # noqa: S608 - fixed columns, bound values
                " ORDER BY opened_ms DESC, rowid DESC LIMIT ?",
                (*args, int(limit)),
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
        self,
        project: str,
        text: str,
        *,
        run: str = "",
        kind: str = "warning",
        finding: str = "",
        cell: str | None = None,
    ) -> None:
        """Keep a lesson. ``kind`` is one of :data:`LESSON_KINDS`; ``finding`` is the title of
        the proposal an established entry settles (no later proposal for it is stored).
        ``cell`` is where it applies (:func:`scope`); left out, it is the cell of the proposal
        ``run`` started from, and with no run the whole project."""
        if kind not in LESSON_KINDS:
            raise ValueError(f"unknown lesson kind: {kind}")
        text = " ".join(text.split())[: _LESSON_CHARS[kind]]
        if not text:
            return
        with self._lock:
            if cell is None:
                cell = self._cell_of_run(run)
            cursor = self._conn.execute(
                "INSERT INTO lessons (project, run, ts_ms, text, kind, finding, cell)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (project, run, now_ms(), text, kind, " ".join(finding.split())[:200], cell),
            )
            lesson = int(cursor.lastrowid or 0)
            # An earlier version's runs that ended count without it: they all started before.
            self._conn.execute(
                "INSERT INTO lesson_ends (lesson, cell, bare_runs, bare_clean)"
                " SELECT ?, cell, bare, bare_clean FROM cell_ends WHERE project = ? AND bare != 0",
                (lesson, project),
            )
            # The run it came from, when it ended already, is left out of its counts.
            taught = self.run(run) if run else None
            end = self._end(taught) if taught else None
            if taught and end:
                clean = int(end[0])
                if end[1] is None:
                    self._add_to_lessons("id = ?", (lesson,), taught.cell, bare=(-1, -clean))
                else:
                    self._add_to_lessons("id = ?", (lesson,), taught.cell, left_out=(1, clean))
            if self._fts:
                self._conn.execute(
                    "INSERT INTO lessons_fts (rowid, text, project) VALUES (?, ?, ?)",
                    (lesson, text, project),
                )
            self._conn.commit()

    def _cell_of_run(self, run: str) -> str:
        """The cell of the proposal ``run`` started from; ``""`` when there is none."""
        row = self._conn.execute("SELECT cell FROM runs WHERE id = ?", (run,)).fetchone()
        return str(row[0]) if row else ""

    @staticmethod
    def _lesson(row: Any) -> Lesson:
        return Lesson(
            id=int(row[0]),
            project=str(row[1]),
            run=str(row[2]),
            ts_ms=int(row[3]),
            text=str(row[4]),
            kind=str(row[5]),
            cell=str(row[7]),
            uses=int(row[8]),
            state=str(row[9]),
            archived_ms=int(row[10]),
            worth=_loads(row[11], {}),
            shown_in=tuple(str(cell) for cell in _loads(row[12], [])),
            opened=int(row[13]),
            due=int(row[14]),
        )

    def lesson_rows(
        self,
        project: str = "",
        limit: int | None = 30,
        *,
        kind: str = "",
        state: str = "",
        due: int = 0,
        archived: int = 0,
    ) -> list[Lesson]:
        """The newest lessons, of both kinds and states unless ``kind`` or ``state`` names one;
        ``limit`` ``None`` reads every one. With ``due``, only those due a look: their prompts
        were sent to at least ``due`` runs, and at least as many as their next look takes
        (:attr:`Lesson.due`). With ``archived``, up to that many of the lessons archived last
        are among them too, however old: a lesson is archived only after many prompts and runs
        with it, so it is seldom among the newest."""
        rows = self._lesson_rows(project, limit, kind, state, due, "id DESC")
        if archived and state in ("", LESSON_ARCHIVED):
            have = {lesson.id for lesson in rows}
            last = self._lesson_rows(
                project, archived, kind, LESSON_ARCHIVED, 0, "archived_ms DESC, id DESC"
            )
            rows = sorted(
                [*rows, *(lesson for lesson in last if lesson.id not in have)],
                key=lambda lesson: lesson.id,
                reverse=True,
            )
        return rows

    def _lesson_rows(
        self, project: str, limit: int | None, kind: str, state: str, due: int, order: str
    ) -> list[Lesson]:
        where: list[str] = []
        args: list[Any] = []
        for column, value in (("project", project), ("kind", kind), ("state", state)):
            if value:
                where.append(f"{column} = ?")
                args.append(value)
        if due:
            where.append("opened >= MAX(due, ?)")
            args.append(int(due))
        clause = f" WHERE {' AND '.join(where)}" if where else ""
        with self._lock:
            rows = self._conn.execute(
                f"SELECT {_LESSON_COLS} FROM lessons{clause} ORDER BY {order} LIMIT ?",  # noqa: S608 - fixed clauses, bound values
                (*args, -1 if limit is None else int(limit)),
            ).fetchall()
        return [self._lesson(r) for r in rows]

    def lessons(
        self,
        project: str = "",
        limit: int = 30,
        *,
        kind: str = "",
        state: str = "",
        archived: int = 0,
    ) -> list[dict[str, Any]]:
        """:meth:`lesson_rows` as plain data (:meth:`Lesson.to_json`)."""
        found = self.lesson_rows(project, limit, kind=kind, state=state, archived=archived)
        return [lesson.to_json() for lesson in found]

    def cell_ends(self, project: str) -> dict[str, tuple[int, int, int, int]]:
        """Per cell of ``project``, its settled runs as they ended: ``(bare, bare_clean, held,
        held_clean)``, an earlier version's runs, which kept no record of what their prompts
        held, and the runs with one, and how many of each merged as built (:meth:`_end`). Kept
        as runs end, never read from the runs."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT cell, bare, bare_clean, held, held_clean FROM cell_ends WHERE project = ?",
                (project,),
            ).fetchall()
        return {str(r[0]): (int(r[1]), int(r[2]), int(r[3]), int(r[4])) for r in rows}

    def lesson_ends(
        self, lessons: Collection[int]
    ) -> dict[int, dict[str, tuple[int, int, int, int, int, int]]]:
        """Per lesson and cell, the counts kept as its runs end (``lesson_ends``, in the order
        of :data:`_LESSON_ENDS`): the runs whose first prompt held it and how many merged as
        built; an earlier version's runs that started before it; the runs that do not count
        for it (the one it came from)."""
        if not lessons:
            return {}
        with self._lock:
            rows = self._conn.execute(
                f"SELECT lesson, cell, {', '.join(_LESSON_ENDS)} FROM lesson_ends"  # noqa: S608 - fixed columns, bound values
                f" WHERE lesson IN ({', '.join('?' for _ in lessons)})",
                [int(x) for x in lessons],
            ).fetchall()
        found: dict[int, dict[str, tuple[int, int, int, int, int, int]]] = {}
        for r in rows:
            found.setdefault(int(r[0]), {})[str(r[1])] = (
                int(r[2]),
                int(r[3]),
                int(r[4]),
                int(r[5]),
                int(r[6]),
                int(r[7]),
            )
        return found

    def offer(
        self, project: str, words: str, limit: int = 4, *, kind: str = "warning", cell: str = ""
    ) -> list[Lesson]:
        """The active lessons of one ``kind`` a run of ``cell`` is shown: those of its own
        cell that share words with ``words``, best first; only when none of its own cell
        does, those of the rest of the project. An archived lesson is never offered."""
        terms = [w for w in _terms(words) if len(w) > 3][:12]
        if not terms:
            return []
        with self._lock:
            own = self._match(project, terms, kind, cell, own=True, limit=limit)
            return own or self._match(project, terms, kind, cell, own=False, limit=limit)

    def _match(
        self, project: str, terms: list[str], kind: str, cell: str, *, own: bool, limit: int
    ) -> list[Lesson]:
        where = "lessons.kind = ? AND lessons.state = ? AND " + (
            "lessons.cell = ?" if own else "lessons.cell != ?"
        )
        bound = (kind, LESSON_ACTIVE, cell)
        if self._fts:
            query = " OR ".join(f'"{t}"' for t in terms)
            try:
                rows = self._conn.execute(
                    f"SELECT {_LESSON_COLS_JOINED} FROM lessons_fts"  # noqa: S608 - fixed clause, bound values
                    " JOIN lessons ON lessons.id = lessons_fts.rowid"
                    f" WHERE lessons_fts MATCH ? AND lessons_fts.project = ? AND {where}"
                    " ORDER BY lessons_fts.rank LIMIT ?",
                    (query, project, *bound, int(limit)),
                ).fetchall()
                return [self._lesson(r) for r in rows]
            except sqlite3.OperationalError:  # an odd token broke the match query: use LIKE
                pass
        likes = " OR ".join("lessons.text LIKE ?" for _ in terms)
        rows = self._conn.execute(
            f"SELECT {_LESSON_COLS_JOINED} FROM lessons"  # noqa: S608 - fixed clause, bound values
            f" WHERE lessons.project = ? AND {where} AND ({likes})"
            " ORDER BY lessons.id DESC LIMIT ?",
            (project, *bound, *[f"%{t}%" for t in terms], int(limit)),
        ).fetchall()
        return [self._lesson(r) for r in rows]

    def recall(
        self, project: str, words: str, limit: int = 4, *, kind: str = "warning", cell: str = ""
    ) -> list[str]:
        """The words of the lessons :meth:`offer` picks."""
        return [lesson.text for lesson in self.offer(project, words, limit, kind=kind, cell=cell)]

    def offered(self, run: Run, lessons: Sequence[int]) -> None:
        """The prompt sent to the coding agent of ``run`` held ``lessons``: the use count of
        each rises by one and each keeps the run's cell among those it was shown in
        (``shown_in``). The run's first prompt also fixes which lessons it counts for
        (``data["lessons"]``, also when it held none, and ``lesson_runs``): a later prompt
        that starts its coding agent again (its chat was lost) counts as a use, not as a run
        with the lessons it adds. Called only once the prompt was sent, so a count rises only
        for a lesson that was really in a prompt."""
        with self._lock:
            row = self._conn.execute("SELECT data FROM runs WHERE id = ?", (run.id,)).fetchone()
            first = lessons_held(_loads(row[0] if row else "", {}))
            held = sorted({*map(int, lessons)} if first is None else first)
            cell = self._cell_of_run(run.id)
            for lesson in lessons:
                self._conn.execute("UPDATE lessons SET uses = uses + 1 WHERE id = ?", (lesson,))
                row = self._conn.execute(
                    "SELECT shown_in FROM lessons WHERE id = ?", (lesson,)
                ).fetchone()
                if row and cell:
                    self._conn.execute(
                        "UPDATE lessons SET shown_in = ? WHERE id = ?",
                        (json.dumps(sorted({*_loads(row[0], []), cell})), lesson),
                    )
                if first is None:
                    self._opened_with(lesson, run.id)
            self.save_run(run, lessons=held)

    def _opened_with(self, lesson: int, run: str) -> None:
        """The first prompt of ``run`` to hold ``lesson`` was sent: the run takes its place in
        the lesson's order of runs, by when it was opened (``lesson_runs``). The run a lesson
        came from takes none."""
        first = self._conn.execute(
            "INSERT OR IGNORE INTO lesson_runs (lesson, started_ms, run)"
            " SELECT lessons.id, runs.started_ms, runs.id FROM lessons, runs"
            " WHERE lessons.id = ? AND runs.id = ? AND lessons.run != runs.id",
            (int(lesson), run),
        )
        if first.rowcount:
            self._conn.execute("UPDATE lessons SET opened = opened + 1 WHERE id = ?", (lesson,))

    def look_counts(self, lesson: int, size: int) -> LookCounts | None:
        """Everything a look at the first ``size`` runs whose first prompt held ``lesson`` reads,
        under one hold of the lock, so a run that ends meanwhile is in all of it or in none:
        the lesson as it stands; where the last of those runs opened (``started_ms``, then
        ``id``); per cell, how many of them ended and how many merged as built; per cell, the
        same of the runs of the cells it applies in opened after the last of them that ended
        and count without it (the rule of :meth:`_add_end`); its kept counts, its project's,
        and the runs under way. Read from the kept tables, and the rows of the runs under
        way. ``None`` before ``size`` runs were opened with it, or once it is not active."""
        with self._lock:
            row = self._conn.execute(
                f"SELECT {_LESSON_COLS} FROM lessons WHERE id = ? AND state = ?",  # noqa: S608 - fixed columns
                (int(lesson), LESSON_ACTIVE),
            ).fetchone()
            last = (
                row
                and self._conn.execute(
                    "SELECT started_ms, run FROM lesson_runs WHERE lesson = ?"
                    " ORDER BY started_ms, run LIMIT 1 OFFSET ?",
                    (int(lesson), size - 1),
                ).fetchone()
            )
            if not row or not last:
                return None
            found = self._lesson(row)
            at, run = int(last[0]), str(last[1])
            cells = found.applies_in
            among = f" AND cell IN ({', '.join('?' for _ in cells)})" if cells else ""
            with_it = self._conn.execute(
                # CROSS JOIN: each of its runs looked up by key, not the project's ends scanned.
                "SELECT cell, COUNT(*), SUM(clean) FROM (SELECT started_ms, run FROM lesson_runs"
                " WHERE lesson = ? ORDER BY started_ms, run LIMIT ?) AS look"
                " CROSS JOIN run_ends USING (started_ms, run) WHERE project = ? GROUP BY cell",
                (found.id, size, found.project),
            ).fetchall()
            later = self._conn.execute(
                "SELECT cell, SUM(side), SUM(side * clean) FROM ("  # noqa: S608 - placeholders only
                " SELECT cell, clean, (recorded OR started_ms < ?) AS side FROM run_ends"
                f" WHERE project = ?{among} AND (started_ms, run) > (?, ?) AND run != ?"
                " UNION ALL SELECT cell, clean, -1 FROM lesson_runs"
                " CROSS JOIN run_ends USING (started_ms, run) WHERE lesson = ? AND project = ?"
                " AND (lesson_runs.started_ms, lesson_runs.run) > (?, ?)"
                ") GROUP BY cell",
                (found.ts_ms, found.project, *cells, at, run, found.run)
                + (found.id, found.project, at, run),
            ).fetchall()
            return LookCounts(
                found,
                (at, run),
                {str(cell): (int(n), int(good)) for cell, n, good in with_it},
                {str(cell): (int(n), int(good)) for cell, n, good in later if n or good},
                self.lesson_ends([found.id]).get(found.id, {}),
                self.cell_ends(found.project),
                self.runs_under_way(found.project),
                self._counted_at,
            )

    def kept_counts(
        self, lessons: Sequence[Lesson]
    ) -> tuple[
        dict[int, dict[str, tuple[int, int, int, int, int, int]]],
        dict[str, dict[str, tuple[int, int, int, int]]],
    ]:
        """The counts of ``lessons`` as their runs ended (:meth:`lesson_ends`) and their
        projects' (:meth:`cell_ends`), read under one hold of the lock."""
        with self._lock:
            return self.lesson_ends([lesson.id for lesson in lessons]), {
                project: self.cell_ends(project)
                for project in {lesson.project for lesson in lessons}
            }

    def runs_under_way(self, project: str) -> list[Run]:
        """The runs of ``project`` that have not come to an end (:data:`RUN_UNDER_WAY`)."""
        with self._lock:
            rows = self._conn.execute(
                f"SELECT {_RUN_COLS} FROM runs"  # noqa: S608 - fixed columns, bound values
                f" WHERE state IN ({', '.join('?' for _ in RUN_UNDER_WAY)}) AND project = ?",
                (*RUN_UNDER_WAY, project),
            ).fetchall()
        return [self._run(r) for r in rows]

    def judge_lesson(
        self, lesson: int, worth: dict[str, Any], *, due: int, archive_at: int = 0
    ) -> bool:
        """Keep the verdict of an active lesson's look with the counts it was taken on
        (``worth``) and how many runs opened with it its next look takes (``due``). With
        ``archive_at``, the lesson is archived then: never deleted, never offered again. True
        when it was active."""
        with self._lock:
            done = self._conn.execute(
                "UPDATE lessons SET worth = ?, due = ?, state = ?, archived_ms = ?"
                " WHERE id = ? AND state = ?",
                (
                    json.dumps(worth),
                    int(due),
                    LESSON_ARCHIVED if archive_at else LESSON_ACTIVE,
                    int(archive_at),
                    int(lesson),
                    LESSON_ACTIVE,
                ),
            )
            self._conn.commit()
        return bool(done.rowcount)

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

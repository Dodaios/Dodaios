"""What ``folio.db`` holds: its tables (:data:`SCHEMA`) and the rows ``store.py`` reads
from them. ``FolioStore`` writes and reads them; these are only their shapes."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Final

SCHEMA: Final[str] = """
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
    nudges     INTEGER NOT NULL DEFAULT 0,
    keeps_record INTEGER NOT NULL DEFAULT 0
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
CREATE INDEX IF NOT EXISTS lessons_run ON lessons(run);
CREATE INDEX IF NOT EXISTS lessons_written ON lessons(project, ts_ms);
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
INSERT OR IGNORE INTO meta (key, value) VALUES ('runs_written', '0');
CREATE TRIGGER IF NOT EXISTS runs_written_by_insert AFTER INSERT ON runs BEGIN
    UPDATE meta SET value = CAST(value AS INTEGER) + 1 WHERE key = 'runs_written';
END;
CREATE TRIGGER IF NOT EXISTS runs_written_by_update AFTER UPDATE ON runs BEGIN
    UPDATE meta SET value = CAST(value AS INTEGER) + 1 WHERE key = 'runs_written';
END;
"""
FTS: Final[str] = (
    "CREATE VIRTUAL TABLE IF NOT EXISTS lessons_fts USING fts5(text, project UNINDEXED)"
)

#: A lesson is a ``warning`` (what went wrong) or ``established`` (what a run that did not
#: merge still reached or showed).
LESSON_ACTIVE: Final[str] = "active"
LESSON_ARCHIVED: Final[str] = "archived"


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
    #: The cell of its proposal when it was opened (``store.scope``): the kind of work it was
    #: started in, never changed after, also when its proposal's kind or level is. Everything
    #: that files a run by its kind of work reads it from here: the lessons it is offered and
    #: counted for, the record of its kind of work and the choice (``record.py``, ``choice.py``).
    cell: str = ""
    #: The level of that cell (``FolioStore.open_run``), never moved since; for a run kept
    #: without a cell (its proposal was gone before runs kept theirs), the level it was read
    #: at then. The one fact everything that files a run by level reads: the project's level,
    #: the goals and the page.
    level: int = 1
    #: Opened by this version (``FolioStore.open_run`` writes it, never changed after), which
    #: writes down what a run's first prompt held (``data["lessons"]``). A run of an earlier
    #: version, before or after a downgrade, has it unset (``runs.keeps_record`` 0): with no
    #: record, it is that version's, not one that ended before its prompt was sent.
    keeps_record: bool = True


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


@dataclass(frozen=True, slots=True)
class LookCounts:
    """Everything a look at a lesson's first runs reads, read at one moment
    (:meth:`FolioStore.look_counts`): the lesson; where the last of its runs opened; per cell
    (runs, merged as built) of those of them that ended and of the ended runs opened after
    the last of them that count without it; its counts and its project's as runs ended
    (``lesson_ends``, ``cell_ends``); and the runs of its project still under way."""

    lesson: Lesson
    last: tuple[int, str]
    with_it: dict[str, tuple[int, int]]
    later: dict[str, tuple[int, int]]
    kept: dict[str, tuple[int, int, int, int, int, int]]
    ends: dict[str, tuple[int, int, int, int]]
    under_way: list[Run]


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
    #: The cell it was learned in (``store.scope``); empty when it applies to the project.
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

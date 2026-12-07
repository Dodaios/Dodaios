"""The capability map: what a project can do today, as jobs a user can get done.

Not :mod:`dodaios.folio.capability` (the level a project's record carries). An
entry here is one job in one sentence ("schedule a task to run every morning"),
the area of the product it belongs to, and the evidence that it exists: files,
routes, commands, settings or doc headings of the committed tree at a
revision. A later step measures novelty against this list: a proposal is new
only if it opens a job that is not on it (:func:`nearest`).

Built in steps, so that no call reads a whole repository:

1. Plain Python collects the surfaces a user can reach (:mod:`.reachable`).
2. One model call per round groups at most :data:`ROUND_SURFACES` of them into
   at most :data:`ROUND_JOBS` jobs. The call goes the way Folio's research
   asks (``investigate.answer``): a subscription or a local model, never a
   per-token key, and it yields to the person's own sessions.
3. Python keeps only what cites surfaces of that round, and refuses an entry
   whose evidence path is not a file of the revision.

Each surface is put to a model once. At a new revision the evidence of every
entry is checked again in Python: an entry none of whose evidence is left is
marked ``stale`` (and becomes ``current`` again when its evidence returns or a
later round attaches new evidence to it); only surfaces that are new cost a
model call.

What the person changes wins over a rebuild: a corrected wording is never
rewritten, and a removed or merged entry stays as a tombstone, so that the
surfaces behind it are not grouped into the same job again.

The tables live in ``folio.db`` and belong to this module (the store only
lends its connection): ``capabilities`` with one row per entry, and
``capability_surfaces`` with the surfaces already put to a model. Both are
created here when missing; no schema step of the store is involved.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from typing import Any, Final

from loguru import logger

from . import investigate as inv
from . import reachable
from .reachable import Surface, Tree
from .store import FolioStore, Project, _loads, _terms, new_id, now_ms

#: Surfaces one model call is given: enough to see what belongs together, and a
#: prompt of a few kilobytes whatever the size of the repository.
ROUND_SURFACES: Final[int] = 40
#: Jobs one model call may return. Forty surfaces rarely show more than a dozen
#: distinct jobs; more is a sign of one job per surface, which is not a map.
ROUND_JOBS: Final[int] = 12
#: Entries already on the map that a round is shown, so it can add evidence to
#: one of them instead of wording the same job again.
KNOWN_SHOWN: Final[int] = 60
#: Unreadable answers after which a batch of surfaces is left out, so that one
#: batch a model cannot answer does not hold up the rest of the map for ever.
ROUND_TRIES: Final[int] = 3
#: Evidence items one entry keeps: enough to check, short enough to read.
EVIDENCE_LIMIT: Final[int] = 24
#: Entries :func:`nearest` returns unless asked otherwise.
NEAREST: Final[int] = 5
JOB_LIMIT: Final[int] = 160
AREA_LIMIT: Final[int] = 40

#: The states the map shows. ``removed`` and ``merged`` are the person's tombstones.
LISTED: Final[tuple[str, ...]] = ("current", "stale")
TOMBSTONES: Final[tuple[str, ...]] = ("removed", "merged")
_EVIDENCE_KINDS: Final[frozenset[str]] = frozenset({*reachable.KINDS, "file"})

_SCHEMA: Final[str] = """
CREATE TABLE IF NOT EXISTS capabilities (
    n           INTEGER PRIMARY KEY AUTOINCREMENT,
    id          TEXT NOT NULL UNIQUE,
    project     TEXT NOT NULL,
    job         TEXT NOT NULL,
    area        TEXT NOT NULL DEFAULT '',
    evidence    TEXT NOT NULL DEFAULT '[]',
    revision    TEXT NOT NULL DEFAULT '',
    state       TEXT NOT NULL DEFAULT 'current',
    edited      INTEGER NOT NULL DEFAULT 0,
    merged_into TEXT NOT NULL DEFAULT '',
    created_ms  INTEGER NOT NULL,
    updated_ms  INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS capabilities_project ON capabilities(project, state);
CREATE TABLE IF NOT EXISTS capability_surfaces (
    project TEXT NOT NULL,
    surface TEXT NOT NULL,
    PRIMARY KEY (project, surface)
);
"""
_FTS: Final[str] = (
    "CREATE VIRTUAL TABLE IF NOT EXISTS capabilities_fts"
    " USING fts5(job, area, project UNINDEXED, tokenize = 'porter unicode61')"
)
_COLS: Final[str] = (
    "id, project, job, area, evidence, revision, state, edited, merged_into, created_ms, updated_ms"
)

GROUP: Final[str] = """Group the reachable surfaces of a product into jobs a user can get done
with it today. surfaces are commands, routes, settings, pages and documentation headings found
in its repository. A job is one sentence in the user's words that starts with a verb, such as
"schedule a task to run every morning"; never name a file, a function or a technology in it.
area is the part of the product the job belongs to, in one to three words. Every job lists in
surfaces the numbers (n) of the given surfaces that show it exists; use only numbers that were
given. When a surface shows a job that is already in known, return that job with into set to
its id instead of wording it again. Never return a job that is listed in removed. Leave out
surfaces that show nothing a user can do, such as internals, licences or rules for contributors.
Return {"jobs": [{"job", "area", "surfaces": [n], "into"}]} with at most the given limit of
jobs, the widest first."""

Ask = Callable[[str, Any], Awaitable[dict[str, Any]]]


class Refused(ValueError):
    """The entry was not stored; the message says why."""


@dataclass
class Entry:
    id: str
    project: str
    job: str
    area: str = ""
    #: ``{"kind", "path", "text"}`` each, with ``"gone": True`` once it left the tree.
    evidence: list[dict[str, Any]] = field(default_factory=list)
    #: The last revision at which evidence of this entry was seen to exist.
    revision: str = ""
    state: str = "current"
    #: The person worded or confirmed it: a rebuild never rewrites it.
    edited: bool = False
    merged_into: str = ""
    created_ms: int = 0
    updated_ms: int = 0

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "project": self.project,
            "job": self.job,
            "area": self.area,
            "state": self.state,
            "edited": self.edited,
            "revision": self.revision,
            "evidence": [
                {
                    "kind": str(item.get("kind", "file")),
                    "path": str(item.get("path", "")),
                    "text": str(item.get("text", "")),
                    "gone": bool(item.get("gone")),
                }
                for item in self.evidence
            ],
        }


def _item_key(item: dict[str, Any]) -> str:
    return f"{item.get('kind', 'file')}|{item.get('path', '')}|{item.get('text', '')}"


def _items(evidence: Iterable[Any]) -> list[dict[str, Any]]:
    """Evidence as given (paths, or ``{"kind", "path", "text"}``) in the stored shape."""
    kept: dict[str, dict[str, Any]] = {}
    for raw in evidence:
        if isinstance(raw, str):
            raw = {"path": raw}
        if not isinstance(raw, dict) or not isinstance(raw.get("path"), str):
            continue
        kind = raw.get("kind")
        item = {
            "kind": kind if kind in _EVIDENCE_KINDS else "file",
            "path": raw["path"].strip(),
            "text": " ".join(str(raw.get("text") or "").split()),
        }
        if item["path"]:
            kept.setdefault(_item_key(item), item)
    return list(kept.values())


def _same_words(text: str) -> str:
    return " ".join(_terms(text))


def _stem(term: str) -> str:
    """A word without its plural ending, for the count of shared words without FTS5
    (whose own stemmer does more)."""
    return term[:-1] if len(term) > 3 and term.endswith("s") else term


def _clean(text: str, limit: int) -> str:
    return " ".join(text.split())[:limit]


class CapabilityMap:
    """The ``capabilities`` table of one ``folio.db`` and everything that writes it."""

    def __init__(self, store: FolioStore) -> None:
        self.store = store
        self._conn, self._lock = store.database()
        #: project key -> (revision, tree, the surfaces put to a model, every surface key)
        self._surveyed: dict[str, tuple[str, Tree, list[Surface], frozenset[str]]] = {}
        with self._lock:
            self._conn.executescript(_SCHEMA)
            try:
                self._conn.execute(_FTS)
                self._fts = True
            except sqlite3.OperationalError:  # this SQLite has no FTS5: words are matched here
                self._fts = False
            self._conn.commit()

    # ------------------------------------------------------------ reading

    @staticmethod
    def _entry(row: Any) -> Entry:
        return Entry(
            id=str(row[0]),
            project=str(row[1]),
            job=str(row[2]),
            area=str(row[3]),
            evidence=[x for x in _loads(row[4], []) if isinstance(x, dict)],
            revision=str(row[5]),
            state=str(row[6]),
            edited=bool(row[7]),
            merged_into=str(row[8]),
            created_ms=int(row[9]),
            updated_ms=int(row[10]),
        )

    def entries(self, project: str, *, states: tuple[str, ...] = LISTED) -> list[Entry]:
        """A project's entries in ``states``, by area and then in the order they were found."""
        marks = ", ".join("?" for _ in states)
        with self._lock:
            rows = self._conn.execute(
                f"SELECT {_COLS} FROM capabilities WHERE project = ? AND state IN ({marks})"  # noqa: S608 - fixed columns, bound values
                " ORDER BY area, n",
                (project, *states),
            ).fetchall()
        return [self._entry(row) for row in rows]

    def get(self, entry_id: str) -> Entry | None:
        with self._lock:
            row = self._conn.execute(
                f"SELECT {_COLS} FROM capabilities WHERE id = ?",  # noqa: S608 - fixed columns
                (entry_id,),
            ).fetchone()
        return self._entry(row) if row else None

    def nearest(self, project: str, text: str, limit: int = NEAREST) -> list[Entry]:
        """The entries of ``project`` closest to ``text`` by words, the closest first.

        Current and stale entries are both returned (``state`` tells them apart):
        whether a vanished capability still counts is the caller's decision."""
        terms = [w for w in _terms(text) if len(w) > 2][:16]
        if not terms:
            return []
        if self._fts:
            query = " OR ".join(f'"{t}"' for t in terms)
            columns = ", ".join(f"c.{name.strip()}" for name in _COLS.split(","))
            try:
                with self._lock:
                    rows = self._conn.execute(
                        f"SELECT {columns} FROM capabilities_fts JOIN capabilities c"  # noqa: S608 - fixed columns, bound values
                        " ON c.n = capabilities_fts.rowid WHERE capabilities_fts MATCH ?"
                        " AND c.project = ? ORDER BY bm25(capabilities_fts) LIMIT ?",
                        (query, project, int(limit)),
                    ).fetchall()
                return [self._entry(row) for row in rows]
            except sqlite3.OperationalError:  # an odd token broke the match query: count words
                pass
        scored = []
        for entry in self.entries(project):
            words = f"{entry.job} {entry.area}".lower()
            hits = sum(1 for term in terms if _stem(term) in words)
            if hits:
                scored.append((-hits, -entry.updated_ms, entry.id, entry))
        return [row[3] for row in sorted(scored, key=lambda row: row[:3])[: int(limit)]]

    # ------------------------------------------------------------ writing

    def _save(self, entry: Entry, *, commit: bool = True) -> Entry:
        entry.updated_ms = now_ms()
        entry.created_ms = entry.created_ms or entry.updated_ms
        with self._lock:
            self._conn.execute(
                f"INSERT INTO capabilities ({_COLS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"  # noqa: S608 - fixed columns, bound values
                " ON CONFLICT(id) DO UPDATE SET job = excluded.job, area = excluded.area,"
                " evidence = excluded.evidence, revision = excluded.revision,"
                " state = excluded.state, edited = excluded.edited,"
                " merged_into = excluded.merged_into, updated_ms = excluded.updated_ms",
                (
                    entry.id,
                    entry.project,
                    entry.job,
                    entry.area,
                    json.dumps(entry.evidence, ensure_ascii=False),
                    entry.revision,
                    entry.state,
                    int(entry.edited),
                    entry.merged_into,
                    entry.created_ms,
                    entry.updated_ms,
                ),
            )
            if self._fts:
                row = self._conn.execute(
                    "SELECT n FROM capabilities WHERE id = ?", (entry.id,)
                ).fetchone()
                self._conn.execute("DELETE FROM capabilities_fts WHERE rowid = ?", (row[0],))
                if entry.state in LISTED:
                    self._conn.execute(
                        "INSERT INTO capabilities_fts (rowid, job, area, project)"
                        " VALUES (?, ?, ?, ?)",
                        (row[0], entry.job, entry.area, entry.project),
                    )
            if commit:
                self._conn.commit()
        return entry

    @staticmethod
    def checked(evidence: Iterable[Any], tree: Tree) -> list[dict[str, Any]]:
        """The evidence in its stored shape, or :class:`Refused`: an entry needs evidence,
        and every path of it must be a file of the tree's revision."""
        items = _items(evidence)[:EVIDENCE_LIMIT]
        if not items:
            raise Refused("an entry needs evidence: a file, route, command or doc page")
        missing = [item["path"] for item in items if not tree.has(item["path"])]
        if missing:
            raise Refused(
                f"no such file at revision {tree.rev[:12] or 'unknown'}: " + ", ".join(missing[:5])
            )
        return items

    def add(
        self,
        project: str,
        job: str,
        area: str,
        evidence: Iterable[Any],
        tree: Tree,
        *,
        by_person: bool = True,
    ) -> Entry:
        """A new entry, refused when its evidence does not exist at the tree's revision."""
        job = _clean(job, JOB_LIMIT)
        if not job:
            raise Refused("an entry needs a job: one sentence about what a user can get done")
        entry = Entry(
            id=new_id(),
            project=project,
            job=job,
            area=_clean(area, AREA_LIMIT),
            evidence=self.checked(evidence, tree),
            revision=tree.rev,
            edited=by_person,
        )
        return self._save(entry)

    def _listed(self, entry_id: str) -> Entry:
        entry = self.get(entry_id)
        if entry is None or entry.state not in LISTED:
            raise Refused(f"no such entry on the map: {entry_id}")
        return entry

    def correct(
        self,
        entry_id: str,
        *,
        job: str | None = None,
        area: str | None = None,
        evidence: Iterable[Any] | None = None,
        tree: Tree | None = None,
    ) -> Entry:
        """The person's correction. From now on a rebuild leaves the wording alone."""
        entry = self._listed(entry_id)
        if job is not None:
            entry.job = _clean(job, JOB_LIMIT)
            if not entry.job:
                raise Refused("an entry needs a job: one sentence about what a user can get done")
        if area is not None:
            entry.area = _clean(area, AREA_LIMIT)
        if evidence is not None:
            if tree is None:
                raise Refused("evidence can only be checked against a revision")
            entry.evidence = self.checked(evidence, tree)
            entry.revision = tree.rev
            entry.state = "current"
        entry.edited = True
        return self._save(entry)

    def merge(self, keep_id: str, other_ids: Iterable[str]) -> Entry:
        """Fold ``other_ids`` into ``keep_id``: its wording stays, the evidence is joined."""
        keep = self._listed(keep_id)
        others = [self._listed(other) for other in dict.fromkeys(other_ids) if other != keep_id]
        if any(other.project != keep.project for other in others):
            raise Refused("entries of different projects cannot be merged")
        joined = {_item_key(item): item for item in keep.evidence}
        for other in others:
            for item in other.evidence:
                joined.setdefault(_item_key(item), item)
            other.state = "merged"
            other.merged_into = keep.id
            other.edited = True
            self._save(other, commit=False)
        keep.evidence = list(joined.values())[:EVIDENCE_LIMIT]
        if any(not item.get("gone") for item in keep.evidence):
            keep.state = "current"
        keep.edited = True
        return self._save(keep)

    def remove(self, entry_id: str) -> None:
        """Take an entry off the map. It stays as a tombstone a rebuild does not bring back."""
        entry = self._listed(entry_id)
        entry.state = "removed"
        entry.edited = True
        self._save(entry)

    # ------------------------------------------------------------ a new revision

    def recheck(self, project: str, tree: Tree, surfaces: frozenset[str]) -> int:
        """Check every entry's evidence at the tree's revision; the number that went stale.

        An evidence item is still there when its path is a file of the revision and,
        for a declaration (a route, a command, a setting, a heading), the collectors
        still find it in that file. An entry with nothing left is ``stale``; one whose
        evidence is back is ``current`` again."""
        went = 0
        for entry in self.entries(project):
            for item in entry.evidence:
                declared = item.get("kind", "file") != "file" and item.get("text")
                alive = tree.has(str(item.get("path", ""))) and (
                    not declared or _item_key(item) in surfaces
                )
                if alive:
                    item.pop("gone", None)
                else:
                    item["gone"] = True
            left = any(not item.get("gone") for item in entry.evidence)
            went += int(not left and entry.state == "current")
            entry.state = "current" if left else "stale"
            if left:
                entry.revision = tree.rev
            self._save(entry, commit=False)
        with self._lock:
            self._conn.commit()
        return went

    def survey(self, project: Project, rev: str) -> tuple[Tree, list[Surface]]:
        """Collect the project's surfaces at ``rev`` (blocking; once per revision) and
        check the map against them. Returns the tree and the surfaces put to a model."""
        known = self._surveyed.get(project.key)
        if known and known[0] == rev:
            return known[1], known[2]
        tree = Tree(project.folder, rev)
        found = reachable.collect(tree)
        keys = frozenset(surface.key for surface in found)
        offered = reachable.shortlist(found)
        stale = self.recheck(project.key, tree, keys)
        if stale:
            logger.info("folio: {} capabilities of {} went stale", stale, project.name)
        self._surveyed[project.key] = (rev, tree, offered, keys)
        self._note(project.key, rev, offered)
        return tree, offered

    def pending(self, project: str, offered: list[Surface]) -> list[Surface]:
        """The surfaces no model was asked about yet."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT surface FROM capability_surfaces WHERE project = ?", (project,)
            ).fetchall()
        seen = {str(row[0]) for row in rows}
        return [surface for surface in offered if surface.key not in seen]

    def _seen(self, project: str, batch: list[Surface]) -> None:
        with self._lock:
            self._conn.executemany(
                "INSERT OR IGNORE INTO capability_surfaces (project, surface) VALUES (?, ?)",
                [(project, surface.key) for surface in batch],
            )
            self._conn.commit()

    def _note(self, project: str, rev: str, offered: list[Surface]) -> None:
        done = len(offered) - len(self.pending(project, offered))
        self.store.set_meta(
            f"capabilities.status.{project}",
            json.dumps({"revision": rev, "sorted": done, "of": len(offered)}),
        )

    def status(self, project: str) -> dict[str, Any]:
        """``{"revision", "sorted", "of"}``: how far the map of ``project`` is built."""
        raw = _loads(self.store.meta(f"capabilities.status.{project}"), {})
        return {
            "revision": str(raw.get("revision") or ""),
            "sorted": int(raw.get("sorted") or 0),
            "of": int(raw.get("of") or 0),
        }

    # ------------------------------------------------------------ building

    async def step(self, project: Project, ask: Ask) -> bool:
        """At most one model call for the map of ``project``. True when one was made.

        Every other pass is left to research, so a map that is still being built
        never keeps a project's investigations waiting."""
        turn = f"capabilities.turn.{project.key}"
        if self.store.meta(turn) == "1":
            self.store.set_meta(turn, "")
            return False
        rev = await asyncio.to_thread(inv.revision, project)
        if not rev:
            return False
        status = self.status(project.key)
        if status["revision"] == rev and status["sorted"] >= status["of"]:
            return False
        tree, offered = await asyncio.to_thread(self.survey, project, rev)
        waiting = self.pending(project.key, offered)
        if not waiting:
            return False
        await self.round(project.key, tree, waiting, ask)
        self._note(project.key, rev, offered)
        self.store.set_meta(turn, "1")
        return True

    def _related(self, entries: list[Entry], batch: list[Surface]) -> list[Entry]:
        """The entries a round is shown: those with evidence next to the batch first."""
        folders = {surface.path.rpartition("/")[0] for surface in batch}

        def far(entry: Entry) -> tuple[bool, int]:
            near = any(
                str(item.get("path", "")).rpartition("/")[0] in folders for item in entry.evidence
            )
            return (not near, -entry.updated_ms)

        return sorted(entries, key=far)[:KNOWN_SHOWN]

    async def round(self, project: str, tree: Tree, waiting: list[Surface], ask: Ask) -> int:
        """Group one batch of surfaces into jobs; the number of entries added or extended."""
        batch = sorted(waiting, key=lambda s: (s.path, s.kind, s.text))[:ROUND_SURFACES]
        entries = self.entries(project)
        removed = [entry.job for entry in self.entries(project, states=TOMBSTONES)]
        reply = await ask(
            GROUP,
            {
                "surfaces": [{"n": n, **s.to_json()} for n, s in enumerate(batch, start=1)],
                "known": [
                    {"id": e.id, "job": e.job, "area": e.area, "stale": e.state == "stale"}
                    for e in self._related(entries, batch)
                ],
                "removed": removed[-KNOWN_SHOWN:],
                "limit": ROUND_JOBS,
            },
        )
        jobs = reply.get("jobs")
        tries_key = f"capabilities.tries.{project}"
        if not isinstance(jobs, list):
            tries = int(self.store.meta(tries_key, "0") or 0) + 1
            if tries < ROUND_TRIES:
                self.store.set_meta(tries_key, str(tries))
                return 0
            logger.info(
                "folio: {} surfaces left out of the capability map after {} unreadable answers",
                len(batch),
                tries,
            )
            jobs = []
        self.store.set_meta(tries_key, "0")
        by_id = {entry.id: entry for entry in entries}
        by_words = {_same_words(entry.job): entry for entry in entries}
        taken_back = {_same_words(job) for job in removed}
        changed = 0
        for raw in jobs[:ROUND_JOBS]:
            if not isinstance(raw, dict):
                continue
            cited = _cited(raw.get("surfaces"), batch)
            job = inv.text_field(raw, "job", JOB_LIMIT)
            target = by_id.get(inv.text_field(raw, "into")) or by_words.get(_same_words(job))
            if not cited or _same_words(job) in taken_back:
                continue
            if target is None:
                try:
                    target = self.add(
                        project,
                        job,
                        inv.text_field(raw, "area", AREA_LIMIT),
                        cited,
                        tree,
                        by_person=False,
                    )
                except Refused as exc:
                    logger.info("folio: a capability without evidence was refused ({})", exc)
                    continue
                by_id[target.id] = target
                by_words[_same_words(target.job)] = target
            else:
                try:
                    fresh = self.checked(cited, tree)
                except Refused as exc:
                    logger.info("folio: evidence for a capability was refused ({})", exc)
                    continue
                joined = {_item_key(item): item for item in target.evidence}
                for item in fresh:
                    joined[_item_key(item)] = item
                target.evidence = list(joined.values())[:EVIDENCE_LIMIT]
                target.state = "current"
                target.revision = tree.rev
                self._save(target)
            changed += 1
        self._seen(project, batch)
        return changed

    # ------------------------------------------------------------ the page

    def page(self, project: str) -> dict[str, Any]:
        """The map of one project for ``GET /api/folio``: counts, never a share.

        ``complete`` is false while surfaces still wait to be sorted into jobs (or
        none were collected yet); the list is then a part of the map, and says so."""
        status = self.status(project)
        entries = self.entries(project)
        return {
            "project": project,
            "revision": status["revision"],
            "complete": bool(status["revision"]) and status["sorted"] >= status["of"],
            "surfaces": {"sorted": status["sorted"], "of": status["of"]},
            "stale": {"count": sum(1 for e in entries if e.state == "stale"), "of": len(entries)},
            "entries": [entry.to_json() for entry in entries],
        }


def _cited(value: Any, batch: list[Surface]) -> list[dict[str, str]]:
    """The surfaces of the batch a job names by number; anything else is not evidence."""
    if not isinstance(value, list):
        return []
    numbers = [n for n in value if isinstance(n, int) and not isinstance(n, bool)]
    picked = dict.fromkeys(n for n in numbers if 1 <= n <= len(batch))
    return [batch[n - 1].to_json() for n in picked]


def nearest(store: FolioStore, project: str, text: str, limit: int = NEAREST) -> list[Entry]:
    """The entries of ``project``'s capability map closest to ``text`` by words."""
    return CapabilityMap(store).nearest(project, text, limit)

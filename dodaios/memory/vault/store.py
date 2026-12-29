"""The personal memory vault: one SQLite file that holds what the assistant
knows about the user (ADR-0044).

Rules the store enforces:

- A memory row is never rewritten. An edit or a changed fact is a new row
  that supersedes the old one; the old one is closed with a date.
- Forgetting purges the text everywhere (row, search index, audit log, the
  memories merged into it, waiting summaries) and leaves a tombstone, so no
  import and no inferred write can bring it back.
- Secrets are refused at the door, and withheld from what is kept beside the
  text (the quote behind it, names, reasons).
- A memory on a private topic (health, religion, politics, sexuality) is
  sensitive whatever its writer says, and never inferred.
"""

from __future__ import annotations

import functools
import json
import logging
import math
import re
import secrets
import sqlite3
import threading
from collections.abc import Callable, Iterable, Sequence
from contextlib import AbstractContextManager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Concatenate, ParamSpec, TypeVar

from dodaios.core.profile_vocabulary import private_topic
from dodaios.memory.vault.models import (
    KINDS,
    ORIGINS,
    SCOPES,
    SENSITIVITIES,
    Erased,
    Memory,
    SearchHit,
    WriteResult,
    content_hash,
    normalize_text,
    places,
)
from dodaios.rsi import params

log = logging.getLogger(__name__)

P = ParamSpec("P")
T = TypeVar("T")

_BUSY_TIMEOUT_MS = 5000  # what sqlite3.connect() sets
_LOG_RETRY_S = 5.0

SCHEMA_VERSION = 2

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS memory (
    id            TEXT PRIMARY KEY,
    content_hash  TEXT NOT NULL,
    kind          TEXT NOT NULL,
    text          TEXT NOT NULL,
    scope         TEXT NOT NULL DEFAULT 'global',
    valid_from    TEXT,
    valid_to      TEXT,
    recorded_at   TEXT NOT NULL,
    expired_at    TEXT,
    supersedes_id TEXT,
    origin        TEXT NOT NULL,
    source        TEXT NOT NULL DEFAULT '{}',
    confidence    REAL NOT NULL DEFAULT 1.0,
    sensitivity   TEXT NOT NULL DEFAULT 'normal',
    pinned        INTEGER NOT NULL DEFAULT 0,
    use_count     INTEGER NOT NULL DEFAULT 0,
    last_used_at  TEXT
);
CREATE INDEX IF NOT EXISTS memory_hash ON memory(content_hash);
CREATE INDEX IF NOT EXISTS memory_kind ON memory(kind);
CREATE INDEX IF NOT EXISTS memory_supersedes ON memory(supersedes_id);
CREATE INDEX IF NOT EXISTS memory_active_kind ON memory(expired_at, kind, recorded_at);
CREATE TABLE IF NOT EXISTS entity (
    id         TEXT PRIMARY KEY,
    name       TEXT NOT NULL,
    name_key   TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS memory_entity (
    memory_id TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    PRIMARY KEY (memory_id, entity_id)
);
CREATE INDEX IF NOT EXISTS memory_entity_by_entity ON memory_entity(entity_id);
CREATE TABLE IF NOT EXISTS audit (
    seq       INTEGER PRIMARY KEY AUTOINCREMENT,
    at        TEXT NOT NULL,
    action    TEXT NOT NULL,
    memory_id TEXT,
    detail    TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS tombstone (
    id           TEXT PRIMARY KEY,
    content_hash TEXT NOT NULL,
    forgotten_at TEXT NOT NULL,
    reason       TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS tombstone_hash ON tombstone(content_hash);
CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(
    id UNINDEXED,
    text,
    entities,
    tokenize = 'unicode61 remove_diacritics 2'
);
"""

_COLUMNS = (
    "id, content_hash, kind, text, scope, valid_from, valid_to, recorded_at, "
    "expired_at, supersedes_id, origin, source, confidence, sensitivity, pinned, "
    "use_count, last_used_at, due_at"
)

_CURRENT = "m.expired_at IS NULL AND (m.valid_to IS NULL OR m.valid_to > ?)"

_TOKEN = re.compile(r"\w+", re.UNICODE)

#: ``meta`` key: where the messages behind forgotten memories were said.
_FORGOTTEN_PLACES = "forgotten_places"

#: Order of kinds in the always-on profile block.
_PROFILE_ORDER = ("profile", "preference", "procedural", "relationship", "project", "reference")

_PROFILE_HEADINGS = {
    "profile": "About the user",
    "preference": "Preferences",
    "procedural": "Standing instructions",
    "relationship": "People",
    "project": "Current projects",
    "reference": "Where things are",
    "pinned": "Pinned",
}


# The class below defines a method called ``list``, which would shadow the builtin
# inside its annotations; ``_List`` is the builtin for those.
_List = list


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _new_id() -> str:
    stamp = datetime.now(UTC).strftime("%Y%m%d%H%M%S")
    return f"mem_{stamp}_{secrets.token_hex(6)}"


def _secret_check(text: str) -> bool:
    from dodaios.memory.secret_guard import contains_secret

    return contains_secret(text)


_WITHHELD = "[withheld]"


def _quotes(source: dict[str, Any]) -> dict[str, str]:
    """The user's words kept beside a memory."""
    return {key: str(source[key]) for key in ("evidence", "said") if source.get(key)}


def _withheld(value: Any) -> Any:
    """``value`` without the texts in it that look like a secret."""
    if isinstance(value, str):
        return _WITHHELD if _secret_check(value) else value
    if isinstance(value, dict):
        return {key: _withheld(item) for key, item in value.items()}
    return [_withheld(item) for item in value] if isinstance(value, list) else value


def _said_hashes(text: str) -> tuple[str, ...]:
    """What a memory that says ``text`` can be stored as: the hash also holds the kind."""
    return tuple(content_hash(kind, text) for kind in KINDS)


def _clean_entities(names: Iterable[str]) -> tuple[str, ...]:
    seen: dict[str, str] = {}
    for name in names:
        label = " ".join(str(name).split())
        if label and label.casefold() not in seen:
            seen[label.casefold()] = label
    return tuple(seen.values())


def _locked(
    read: Callable[Concatenate[MemoryVault, P], T],
) -> Callable[Concatenate[MemoryVault, P], T]:
    """Read under the lock :meth:`MemoryVault.close` takes: a file that is closed while another
    thread reads it takes the whole process down."""

    @functools.wraps(read)
    def under_lock(self: MemoryVault, *args: P.args, **kwargs: P.kwargs) -> T:
        with self._lock:
            return read(self, *args, **kwargs)

    return under_lock


class MemoryVault:
    """Read/write handle for ``vault.db``. Safe to share between threads."""

    def __init__(self, path: str | Path, *, clock: Callable[[], str] = utc_now) -> None:
        self.path = Path(path)
        self._clock = clock
        self._lock = threading.RLock()
        self._log_retry_waits = False
        if str(path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        with self._lock:
            if str(path) != ":memory:":
                self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("PRAGMA foreign_keys=ON")
            # Not every SQLite build overwrites what is deleted on its own.
            self._db.execute("PRAGMA secure_delete=ON")
            self._db.executescript(_SCHEMA)
            self._migrate()
            self._db.execute(
                "INSERT OR IGNORE INTO meta(key, value) VALUES ('schema_version', ?)",
                (str(SCHEMA_VERSION),),
            )
            self._db.execute(
                "INSERT OR IGNORE INTO meta(key, value) VALUES ('vault_id', ?)",
                (f"vault_{secrets.token_hex(8)}",),
            )
            self._db.commit()

    # -- lifecycle ---------------------------------------------------------

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def __enter__(self) -> MemoryVault:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    @property
    @_locked
    def vault_id(self) -> str:
        row = self._db.execute("SELECT value FROM meta WHERE key='vault_id'").fetchone()
        return str(row["value"])

    def now(self) -> str:
        return self._clock()

    def exclusive(self) -> AbstractContextManager[Any]:
        """Hold off every other writer, for a read and the writes that depend on it."""
        return self._lock

    @_locked
    def get_meta(self, key: str) -> str | None:
        row = self._db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return None if row is None else str(row["value"])

    def set_meta(self, key: str, value: str) -> None:
        with self._lock:
            self._db.execute(
                "INSERT INTO meta(key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )
            self._db.commit()

    # -- writes ------------------------------------------------------------

    def remember(
        self,
        text: str,
        kind: str = "profile",
        *,
        entities: Sequence[str] = (),
        origin: str = "user",
        source: dict[str, Any] | None = None,
        scope: str = "global",
        confidence: float = 1.0,
        sensitivity: str = "normal",
        pinned: bool = False,
        valid_from: str | None = None,
        valid_to: str | None = None,
        due_at: str | None = None,
        asked: bool = True,
    ) -> WriteResult:
        """Store one memory, or return the identical one that is already current.

        ``asked`` is False when a user-origin write is the assistant's own idea:
        then a forgotten sentence stays forgotten.
        """
        raw, text = text, " ".join(text.split())
        self._validate(text, kind, origin, sensitivity)
        refused = self._refusal(raw, text, origin, sensitivity)
        if refused is not None:
            return refused
        digest = content_hash(kind, text)
        with self._lock:
            now = self.now()
            existing = self._current_by_hash(digest, scope, now)
            if existing is None and scope == "global":
                # The same sentence the user marked work or private is not new.
                existing = self._current_by_hash_any_scope(digest, now)
            if existing is not None:
                pinned_changed = pinned and not existing.pinned
                if pinned_changed:
                    self.pin(existing.id, True)
                now_sensitive = (
                    existing.sensitivity == "normal"
                    and existing.source.get("private") is not False
                    and (sensitivity == "sensitive" or private_topic(text))
                )
                if now_sensitive:
                    self._mark_sensitive([existing.id])
                    self._db.commit()
                return WriteResult(
                    "existing",
                    self.get(existing.id),
                    pinned_changed=pinned_changed,
                    now_sensitive=now_sensitive,
                )
            if not self._may_return(text, origin, asked):
                return WriteResult("blocked", reason="the user asked to forget this")
            if kind == "ephemeral" and valid_to is None:
                raise ValueError("an ephemeral memory needs valid_to")
            memory = Memory(
                id=_new_id(),
                content_hash=digest,
                kind=kind,
                text=text,
                recorded_at=now,
                origin=origin,
                entities=_clean_entities(entities),
                scope=scope,
                valid_from=valid_from or now,
                valid_to=valid_to,
                source=dict(source or {}),
                confidence=max(0.0, min(1.0, float(confidence))),
                sensitivity=sensitivity,
                pinned=pinned,
                due_at=due_at,
            )
            memory = self._insert(memory)
            self._audit("add", memory.id, {"kind": kind, "origin": origin})
            self._db.commit()
            return WriteResult("added", memory)

    def supersede(
        self,
        old_id: str,
        text: str,
        *,
        kind: str | None = None,
        entities: Sequence[str] | None = None,
        origin: str = "user",
        source: dict[str, Any] | None = None,
        confidence: float | None = None,
        sensitivity: str = "normal",
        valid_from: str | None = None,
        valid_to: str | None = None,
        due_at: str | None = None,
        asked: bool = True,
    ) -> WriteResult:
        """Replace a memory with a newer version and close the old one.

        A sensitive memory stays sensitive, whoever edits it: ``sensitivity`` can only add the
        mark, and only :meth:`set_sensitive` takes it back. After that it adds none either:
        the owner's word lasts until they say otherwise.
        """
        raw, text = text, " ".join(text.split())
        with self._lock:
            old = self.get(old_id)
            if old is None:
                raise KeyError(old_id)
            now = self.now()
            if not old.is_current(now):
                raise ValueError(f"{old_id} is no longer current")
            new_kind = kind or old.kind
            source = dict(source or {})
            if old.sensitivity == "sensitive":
                sensitivity = "sensitive"
            elif old.source.get("private") is False:
                source["private"], sensitivity = False, "normal"
            self._validate(text, new_kind, origin, sensitivity)
            refused = self._refusal(raw, text, origin, sensitivity, source)
            if refused is not None:
                return refused
            digest = content_hash(new_kind, text)
            if digest == old.content_hash:
                return WriteResult("existing", old)
            if not self._may_return(text, origin, asked):
                return WriteResult("blocked", reason="the user asked to forget this")
            memory = Memory(
                id=_new_id(),
                content_hash=digest,
                kind=new_kind,
                text=text,
                recorded_at=now,
                origin=origin,
                entities=_clean_entities(old.entities if entities is None else entities),
                scope=old.scope,
                valid_from=valid_from or now,
                valid_to=valid_to,
                supersedes_id=old.id,
                source=source,
                confidence=old.confidence if confidence is None else confidence,
                sensitivity=sensitivity,
                pinned=old.pinned,
                due_at=old.due_at if due_at is None else (due_at or None),
            )
            self._close(old.id, valid_to=memory.valid_from, expired_at=now)
            memory = self._insert(memory)
            self._audit("supersede", memory.id, {"replaces": old.id, "origin": origin})
            self._db.commit()
            return WriteResult("superseded", memory)

    def invalidate(
        self, memory_id: str, *, reason: str = "", when: str | None = None, corrected_by: str = ""
    ) -> bool:
        """Mark a fact as no longer true without a replacement ("I quit that job").

        ``corrected_by`` is a memory that was saved on its own and says what holds now: the
        ended one becomes its earliest version, so its timeline and a forget reach it.
        """
        with self._lock:
            memory = self.get(memory_id)
            now = self.now()
            if memory is None or not memory.is_current(now):
                return False
            versions = [m.id for m in self.history(corrected_by)]
            if versions and memory_id not in versions:
                self._db.execute(
                    "UPDATE memory SET supersedes_id=? WHERE id=?", (memory_id, versions[0])
                )
            self._close(memory_id, valid_to=when or now, expired_at=None)
            self._audit("invalidate", memory_id, {"reason": reason})
            self._db.commit()
            return True

    def forget(self, memory_id: str, *, reason: str = "user request") -> int:
        """:meth:`forget_many` for one memory; returns how many rows were erased."""
        return len(self.forget_many([memory_id], reason=reason).memories)

    def forget_many(self, memory_ids: Iterable[str], *, reason: str = "user request") -> Erased:
        """Erase memories with everything in :meth:`erased_with`; :meth:`restore` undoes it.

        The text is gone from the row, the search index, the audit log, the quotes
        behind other memories, the summaries that wait to become episodes and the
        files; a tombstone per row remains.
        """
        with self._lock:
            memories = self.erased_with(*memory_ids)
            if not memories:
                return Erased()
            now = self.now()
            said_at = self.forgotten_places()
            for memory in memories:
                said_at |= places(memory.source)
                self._db.execute(
                    "INSERT OR REPLACE INTO tombstone(id, content_hash, forgotten_at, reason) "
                    "VALUES (?, ?, ?, ?)",
                    (memory.id, content_hash(memory.kind, memory.text), now, reason),
                )
                self._purge(memory.id)
            quotes = self._withhold_quotes(memories)
            self._audit("forget", None, {"count": len(memories), "reason": reason})
            self.set_meta(_FORGOTTEN_PLACES, json.dumps(sorted(said_at)))  # commits it all
            from dodaios.memory.vault import episodes

            # What still waits would bring it back.
            summaries = episodes.forget(self, [m.text for m in memories])
            self._sweep_files()
            return Erased(memories, quotes, summaries)

    def erased_with(self, *memory_ids: str) -> _List[Memory]:
        """What :meth:`forget` erases: the memory, its earlier and later versions, what the
        tidy-up merged with it, and every other row that says the same as one of them. A
        reminder, task or appointment that is still open stays: it only has the same words."""
        chain = self._chain_ids(*memory_ids, merges=self._merges())
        found = {m.id: m for m in map(self.get, chain) if m is not None}
        hashes = sorted({h for m in found.values() for h in _said_hashes(m.text)})
        now = self.now()
        for start in range(0, len(hashes), 500):  # older SQLite builds take 999 values
            part = hashes[start : start + 500]
            rows = self._db.execute(
                f"SELECT {_COLUMNS} FROM memory "  # noqa: S608
                f"WHERE content_hash IN ({','.join('?' * len(part))})",
                part,
            )
            for m in map(self._row_to_memory, rows.fetchall()):
                own_matter = m.due_at or m.source.get("reminder") or m.source.get("task")
                if not (own_matter and m.is_current(now)):
                    found.setdefault(m.id, m)
        return [found[i] for i in sorted(found)]

    def _withhold_quotes(self, erased: _List[Memory]) -> dict[str, str]:
        """Take the quotes that tell an erased memory off the others, and off the reasons for
        ending them; returns the memories' own as they were."""
        from dodaios.memory.vault.runtime import says

        told = {normalize_text(m.text) for m in erased}
        for m in erased:
            told |= {normalize_text(q) for q in _quotes(m.source).values() if says(q, m.text)}
        told = {text for text in told if len(text) >= 8}  # "tea" is in "steal"
        before: dict[str, str] = {}
        for row in self._db.execute("SELECT id, source FROM memory").fetchall():
            source = json.loads(row["source"] or "{}")
            quotes = {key: normalize_text(quote) for key, quote in _quotes(source).items()}
            hit = {k: _WITHHELD for k, q in quotes.items() if any(text in q for text in told)}
            if hit:
                before[row["id"]] = row["source"]
                self._set_source(row["id"], {**source, **hit})
        ended = self._db.execute("SELECT seq, detail FROM audit WHERE action='invalidate'")
        for row in ended.fetchall():
            reason = normalize_text(str(json.loads(row["detail"]).get("reason") or ""))
            if any(text in reason for text in told):
                detail = json.dumps({"reason": _WITHHELD})
                self._db.execute("UPDATE audit SET detail=? WHERE seq=?", (detail, row["seq"]))
        return before

    def _set_source(self, memory_id: str, source: dict[str, Any]) -> None:
        text = json.dumps(source, ensure_ascii=False, sort_keys=True)
        self._db.execute("UPDATE memory SET source=? WHERE id=?", (text, memory_id))

    def forgotten_places(self) -> set[str]:
        """Where the messages behind forgotten memories were said (:func:`.models.places`)."""
        return set(json.loads(self.get_meta(_FORGOTTEN_PLACES) or "[]"))

    def pin(self, memory_id: str, pinned: bool = True) -> bool:
        with self._lock:
            cur = self._db.execute(
                "UPDATE memory SET pinned=? WHERE id=?", (1 if pinned else 0, memory_id)
            )
            if cur.rowcount:
                self._audit("pin" if pinned else "unpin", memory_id, {})
            self._db.commit()
            return bool(cur.rowcount)

    def set_scope(self, memory_id: str, scope: str) -> bool:
        """Mark a memory ``work``, ``private`` or back to unmarked (``global``).

        A label like a pin: the sentence and its versions stay as they are;
        a later version inherits it (:meth:`supersede`).
        """
        if scope not in SCOPES:
            raise ValueError(f"unknown scope {scope!r}")
        with self._lock:
            cur = self._db.execute("UPDATE memory SET scope=? WHERE id=?", (scope, memory_id))
            if cur.rowcount:
                self._audit("scope", memory_id, {"scope": scope})
            self._db.commit()
            return bool(cur.rowcount)

    def set_sensitive(self, memory_id: str, sensitive: bool) -> bool:
        """The owner says whether a memory is private; their word outranks the word list."""
        with self._lock:
            memory = self.get(memory_id)
            if memory is None:
                return False
            self._set_source(memory_id, {**memory.source, "private": sensitive})
            self._db.execute(
                "UPDATE memory SET sensitivity=? WHERE id=?",
                ("sensitive" if sensitive else "normal", memory_id),
            )
            self._audit("sensitive" if sensitive else "not_sensitive", memory_id, {})
            self._db.commit()
            return True

    def mark_private(self, memory_id: str) -> bool:
        """The assistant's model says a memory is private; False when the owner said it is not."""
        with self._lock:
            memory = self.get(memory_id)
            if memory is None or memory.source.get("private") is False:
                return False
            self._mark_sensitive([memory_id])
            self._db.commit()
            return True

    def mark_used(self, memory_ids: Iterable[str]) -> None:
        ids = list(memory_ids)
        if not ids:
            return
        with self._lock:
            now = self.now()
            self._db.executemany(
                "UPDATE memory SET use_count = use_count + 1, last_used_at=? WHERE id=?",
                [(now, mid) for mid in ids],
            )
            self._db.commit()

    # -- reads -------------------------------------------------------------

    @_locked
    def get(self, memory_id: str) -> Memory | None:
        row = self._db.execute(
            f"SELECT {_COLUMNS} FROM memory WHERE id=?",  # noqa: S608
            (memory_id,),
        ).fetchone()
        return self._row_to_memory(row) if row else None

    @_locked
    def saying(self, text: str) -> _List[Memory]:
        """The current memories that say exactly ``text``, of any kind."""
        now = self.now()
        found = (self._current_by_hash_any_scope(h, now) for h in _said_hashes(text))
        return [m for m in found if m is not None]

    @_locked
    def list(
        self,
        *,
        kind: str | None = None,
        scope: str | None = None,
        include_closed: bool = False,
        limit: int | None = None,
    ) -> _List[Memory]:
        """Memories, newest first. Current ones only unless asked otherwise."""
        where: _List[str] = []
        args: _List[Any] = []
        if not include_closed:
            where.append(_CURRENT)
            args.append(self.now())
        if kind:
            where.append("m.kind = ?")
            args.append(kind)
        if scope:
            where.append("m.scope IN ('global', ?)")
            args.append(scope)
        sql = f"SELECT {_prefixed()} FROM memory m"  # noqa: S608
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY m.recorded_at DESC, m.id DESC"
        if limit:
            sql += f" LIMIT {int(limit)}"
        return [self._row_to_memory(r) for r in self._db.execute(sql, args)]

    @_locked
    def history(self, memory_id: str) -> _List[Memory]:
        """Every version of a memory, oldest first."""
        ids = self._chain_ids(memory_id)
        found = {m.id: m for m in (self.get(i) for i in ids) if m is not None}
        # Follow the supersede links; time alone cannot order two versions
        # recorded in the same second.
        depth: dict[str, int] = {}

        def _depth(mid: str) -> int:
            if mid not in depth:
                prev = found[mid].supersedes_id
                depth[mid] = 0 if prev not in found else _depth(prev) + 1
            return depth[mid]

        return sorted(found.values(), key=lambda m: (_depth(m.id), m.recorded_at, m.id))

    @_locked
    def about(self, entity: str, *, include_closed: bool = True) -> _List[Memory]:
        """Every memory that names an entity, oldest first ("where did I live before?")."""
        rows = self._db.execute(
            f"SELECT {_prefixed()} FROM memory m "  # noqa: S608
            "JOIN memory_entity me ON me.memory_id = m.id "
            "JOIN entity e ON e.id = me.entity_id WHERE e.name_key = ? "
            "ORDER BY m.recorded_at, m.id",
            (entity.casefold().strip(),),
        )
        memories = [self._row_to_memory(r) for r in rows]
        if include_closed:
            return memories
        now = self.now()
        return [m for m in memories if m.is_current(now)]

    @_locked
    def entities(self) -> _List[dict[str, Any]]:
        rows = self._db.execute(
            "SELECT e.id, e.name, e.created_at, COUNT(me.memory_id) AS uses FROM entity e "
            "LEFT JOIN memory_entity me ON me.entity_id = e.id GROUP BY e.id ORDER BY e.name"
        )
        return [dict(r) for r in rows]

    @_locked
    def search(
        self,
        query: str,
        *,
        limit: int = 8,
        kinds: Sequence[str] | None = None,
        scope: str | None = None,
        include_closed: bool = False,
    ) -> _List[SearchHit]:
        """Keyword search with entity and recency boosts. Best hit first.

        Each word matches as a prefix, any word may match (OR), and BM25
        ranks the rows; a hit that names an entity from the query, or that
        is pinned or recent, moves up.
        """
        tokens = [t for t in _TOKEN.findall(query.casefold()) if len(t) > 1]
        if not tokens:
            return []
        match = " OR ".join(f'"{t}"*' for t in dict.fromkeys(tokens))
        where = ["memory_fts MATCH ?"]
        args: _List[Any] = [match]
        if not include_closed:
            where.append(_CURRENT)
            args.append(self.now())
        if kinds:
            where.append(f"m.kind IN ({','.join('?' * len(kinds))})")
            args.extend(kinds)
        if scope:
            where.append("m.scope IN ('global', ?)")
            args.append(scope)
        sql = (
            f"SELECT {_prefixed()}, bm25(memory_fts) AS rank FROM memory_fts "  # noqa: S608
            "JOIN memory m ON m.id = memory_fts.id WHERE "
            + " AND ".join(where)
            + " ORDER BY rank LIMIT ?"
        )
        args.append(max(limit * int(params.get("recall.fetch_factor")), 20))
        try:
            rows = self._db.execute(sql, args).fetchall()
        except sqlite3.OperationalError:
            log.warning("memory vault: search failed for %r", query, exc_info=True)
            return []
        query_words = set(tokens)
        entity_boost = float(params.get("recall.entity_boost"))
        pinned_boost = float(params.get("recall.pinned_boost"))
        floor = float(params.get("recall.recency_floor"))
        fade_days = float(params.get("recall.recency_days"))
        now = self.now()
        hits: _List[SearchHit] = []
        for row in rows:
            memory = self._row_to_memory(row)
            score = -float(row["rank"])  # bm25 is lower-is-better
            entity_words = {w for e in memory.entities for w in _TOKEN.findall(e.casefold())}
            if entity_words & query_words:
                score *= entity_boost
            if memory.pinned:
                score *= pinned_boost
            score *= _recency(memory.recorded_at, now, floor=floor, fade_days=fade_days)
            hits.append(SearchHit(memory, score))
        hits.sort(key=lambda h: h.score, reverse=True)
        return hits[:limit]

    def profile_selection(
        self, *, max_chars: int = 2400, scope: str | None = None
    ) -> _List[tuple[str, _List[Memory]]]:
        """Which memories the always-on block holds, as ``(section, memories)``.

        Pinned memories first, then the stable kinds in a fixed order. Episodes
        and sensitive memories stay out; they reach the model through search.
        A budget cut drops whole lines, least used first.
        """
        current = [
            m
            for m in self.list(scope=scope)
            if m.sensitivity == "normal" and (m.pinned or m.kind in _PROFILE_ORDER)
        ]
        groups: dict[str, _List[Memory]] = {}
        for m in current:
            groups.setdefault("pinned" if m.pinned else m.kind, []).append(m)
        sections: _List[tuple[str, _List[Memory]]] = []
        budget = max_chars
        has_prefs_or_rules = bool(groups.get("preference") or groups.get("procedural"))
        for key in ("pinned", *_PROFILE_ORDER):
            if key in ("preference", "procedural"):
                # Explicit user preferences and newer updates outrank older/inferred ones.
                items = sorted(
                    groups.get(key, []),
                    key=lambda m: (m.origin == "user", m.recorded_at, m.use_count),
                    reverse=True,
                )
            else:
                items = sorted(
                    groups.get(key, []),
                    key=lambda m: (m.origin == "user", m.use_count, m.recorded_at),
                    reverse=True,
                )
            if not items:
                continue
            heading = f"{_PROFILE_HEADINGS[key]}:"
            # Keep long profile lists from crowding out active preferences/rules.
            section_budget = (
                max(len(heading) + 1, budget // 2)
                if key == "profile" and has_prefs_or_rules
                else budget
            )
            if len(heading) + 1 > budget:
                break
            chosen: _List[Memory] = []
            used = len(heading) + 1
            for m in items:
                line = f"- {m.text}"
                if used + len(line) + 1 > section_budget:
                    break
                chosen.append(m)
                used += len(line) + 1
            if chosen:
                sections.append((key, chosen))
                budget -= used
        return sections

    def profile_block(self, *, max_chars: int = 2400, scope: str | None = None) -> str:
        """The always-on summary for the system prompt (see :meth:`profile_selection`)."""
        lines: _List[str] = []
        for key, memories in self.profile_selection(max_chars=max_chars, scope=scope):
            lines.append(f"{_PROFILE_HEADINGS[key]}:")
            lines.extend(f"- {m.text}" for m in memories)
        return "\n".join(lines)

    @_locked
    def stats(self) -> dict[str, Any]:
        now = self.now()
        by_kind = {
            r["kind"]: r["n"]
            for r in self._db.execute(
                f"SELECT kind, COUNT(*) AS n FROM memory m WHERE {_CURRENT} GROUP BY kind",  # noqa: S608
                (now,),
            )
        }
        total = self._db.execute("SELECT COUNT(*) FROM memory").fetchone()[0]
        forgotten = self._db.execute("SELECT COUNT(*) FROM tombstone").fetchone()[0]
        return {
            "current": sum(by_kind.values()),
            "by_kind": by_kind,
            "all_versions": total,
            "forgotten": forgotten,
            "entities": self._db.execute("SELECT COUNT(*) FROM entity").fetchone()[0],
        }

    @_locked
    def end_reason(self, memory_id: str) -> str | None:
        """Why a memory was ended without a replacement (its last ``invalidate``), else None."""
        row = self._db.execute(
            "SELECT detail FROM audit WHERE memory_id=? AND action='invalidate' "
            "ORDER BY seq DESC LIMIT 1",
            (memory_id,),
        ).fetchone()
        if row is None:
            return None
        try:
            detail = json.loads(row["detail"] or "{}")
        except ValueError:  # an unreadable audit row still says it was ended
            return ""
        return str(detail.get("reason") or "") if isinstance(detail, dict) else ""

    @_locked
    def audit_log(self, *, limit: int | None = None) -> _List[dict[str, Any]]:
        sql = "SELECT seq, at, action, memory_id, detail FROM audit ORDER BY seq"
        if limit:
            sql += f" DESC LIMIT {int(limit)}"
        rows = [dict(r) for r in self._db.execute(sql)]
        for r in rows:
            r["detail"] = json.loads(r["detail"] or "{}")
        return rows

    @_locked
    def tombstones(self) -> _List[dict[str, Any]]:
        return [
            dict(r)
            for r in self._db.execute(
                "SELECT id, content_hash, forgotten_at, reason FROM tombstone "
                "ORDER BY forgotten_at, id"
            )
        ]

    @_locked
    def upcoming(self, *, days: int = 14) -> _List[Memory]:
        """Current memories that fall due within ``days`` (overdue ones first)."""
        now = self.now()
        horizon = (datetime.fromisoformat(now) + timedelta(days=days)).isoformat(timespec="seconds")
        rows = self._db.execute(
            f"SELECT {_prefixed()} FROM memory m WHERE {_CURRENT} "  # noqa: S608
            "AND m.due_at IS NOT NULL AND m.due_at <= ? ORDER BY m.due_at, m.id",
            (now, horizon),
        )
        return [self._row_to_memory(r) for r in rows]

    # -- learning pause ------------------------------------------------------

    def pause_learning(self, until: str | None) -> None:
        """Stop background learning until ``until`` (ISO time), "forever", or resume (None)."""
        if until is None:
            with self._lock:
                self._db.execute("DELETE FROM meta WHERE key='learning_paused_until'")
                self._db.commit()
            self._audit_commit("resume", {})
            return
        self.set_meta("learning_paused_until", until)
        self._audit_commit("pause", {"until": until})

    def learning_paused_until(self) -> str | None:
        """The pause end ("forever" for no end), or None when learning runs."""
        value = self.get_meta("learning_paused_until")
        if value is None:
            return None
        if value != "forever" and value <= self.now():
            return None
        return value

    def _audit_commit(self, action: str, detail: dict[str, Any]) -> None:
        with self._lock:
            self._audit(action, None, detail)
            self._db.commit()

    def _migrate(self) -> None:
        """Bring an older vault file up to the current schema (additive only)."""
        columns = {r["name"] for r in self._db.execute("PRAGMA table_info(memory)")}
        if "due_at" not in columns:
            self._db.execute("ALTER TABLE memory ADD COLUMN due_at TEXT")
        self._db.execute("CREATE INDEX IF NOT EXISTS memory_due ON memory(due_at)")
        self._db.execute(
            "CREATE INDEX IF NOT EXISTS memory_active_kind "
            "ON memory(expired_at, kind, recorded_at)"
        )
        if self.get_meta("private_topics_marked") is None:
            # Once: earlier versions learned a private topic nobody had asked to keep. What
            # the owner said or pinned stays as it is; they can mark it on the Memory page.
            rows = self._db.execute(
                "SELECT id, text FROM memory "
                "WHERE sensitivity='normal' AND origin='inferred' AND pinned=0"
            )
            self._mark_sensitive([r["id"] for r in rows.fetchall() if private_topic(r["text"])])
            self._db.execute("INSERT INTO meta(key, value) VALUES ('private_topics_marked', '1')")
        self._db.execute(
            "INSERT INTO meta(key, value) VALUES ('schema_version', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (str(SCHEMA_VERSION),),
        )

    # -- import support (used by vault.portable) ----------------------------

    def has(self, memory_id: str) -> bool:
        return (
            self._db.execute("SELECT 1 FROM memory WHERE id=?", (memory_id,)).fetchone() is not None
        )

    def has_hash_version(self, memory: Memory) -> bool:
        """True if the same statement is already here, current or as the same version."""
        row = self._db.execute(
            f"SELECT 1 FROM memory m WHERE m.content_hash=? AND m.scope=? "  # noqa: S608
            f"AND (m.recorded_at=? OR {_CURRENT})",
            (memory.content_hash, memory.scope, memory.recorded_at, self.now()),
        ).fetchone()
        return row is not None

    def insert_imported(self, memory: Memory, forgotten: Iterable[str]) -> bool:
        """Insert a memory as exported. False if it is known, a secret or forgotten.

        ``forgotten`` are the content hashes of what was forgotten here before
        the import: a bundle that holds a sentence and an old tombstone of it
        was exported after the user had saved it again.
        """
        with self._lock:
            if self.has(memory.id) or self._is_tombstoned_id(memory.id):
                return False
            self._validate(memory.text, memory.kind, memory.origin, memory.sensitivity)
            gone = not set(_said_hashes(memory.text)).isdisjoint(forgotten)
            if gone or _secret_check(memory.text):
                return False
            self._insert(replace(memory, content_hash=content_hash(memory.kind, memory.text)))
            self._audit("import", memory.id, {"kind": memory.kind})
            self._db.commit()
            return True

    def restore(self, erased: Erased | Iterable[Memory]) -> int:
        """Bring back versions that were just forgotten (the short undo window).

        Lifts the tombstone of each version and inserts it as it was, links
        included. Versions that exist again in the meantime are skipped. The
        quotes and summaries that named them come back too. Returns how many
        memories came back.
        """
        from dodaios.memory.vault import episodes

        beside = erased if isinstance(erased, Erased) else Erased()
        memories = erased.memories if isinstance(erased, Erased) else erased
        brought = 0
        with self._lock:
            for memory in memories:
                if self.has(memory.id):
                    continue
                self._db.execute("DELETE FROM tombstone WHERE id=?", (memory.id,))
                self._insert(memory)
                brought += 1
            if brought:
                for memory_id, source in beside.quotes.items():
                    self._set_source(memory_id, json.loads(source))
                episodes.bring_back(self, beside.summaries)
                self._audit("restore", None, {"count": brought})
                self._db.commit()
        return brought

    def apply_tombstone(self, memory_id: str, digest: str, forgotten_at: str, reason: str) -> None:
        with self._lock:
            gone = self._db.execute(
                "SELECT id FROM memory WHERE id=? OR content_hash=?", (memory_id, digest)
            ).fetchall()
            for row in gone:
                self._purge(row["id"])
            # A deletion another tool recorded can arrive without its content
            # hash. It gets the hash from the first bundle that knows it;
            # nothing else about a tombstone that is already here changes.
            self._db.execute(
                "INSERT INTO tombstone(id, content_hash, forgotten_at, reason) "
                "VALUES (?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET content_hash=excluded.content_hash "
                "WHERE tombstone.content_hash=''",
                (memory_id, digest, forgotten_at, reason),
            )
            self._db.commit()
            if gone:
                self._sweep_files()

    # -- internals ---------------------------------------------------------

    def _validate(self, text: str, kind: str, origin: str, sensitivity: str) -> None:
        if not text:
            raise ValueError("a memory needs text")
        if len(text) > 2000:
            raise ValueError("a memory is one statement; split long text")
        if kind not in KINDS:
            raise ValueError(f"unknown kind {kind!r}")
        if origin not in ORIGINS:
            raise ValueError(f"unknown origin {origin!r}")
        if sensitivity not in SENSITIVITIES:
            raise ValueError(f"unknown sensitivity {sensitivity!r}")

    def _refusal(
        self,
        raw: str,
        text: str,
        origin: str,
        sensitivity: str,
        source: dict[str, Any] | None = None,
    ) -> WriteResult | None:
        """Why this text is not stored. Both spellings count: a header is known by its line."""
        if _secret_check(raw) or _secret_check(text):
            return WriteResult("refused", reason="looks like a secret")
        # An inferred write says "sensitive" when the user did ask (vault.reconcile).
        settled = (source or {}).get("private") is False
        if origin == "inferred" and sensitivity == "normal" and not settled and private_topic(text):
            return WriteResult("refused", reason="a private topic the user did not ask to keep")
        return None

    def _insert(self, m: Memory) -> Memory:
        """Write one row the way it may be kept; returns what was stored."""
        told = m.source.get("private") is not False and private_topic(m.text)
        sensitive = m.sensitivity == "sensitive" or told
        source = _withheld(m.source)
        for key, quote in _quotes(source).items():
            if not sensitive and private_topic(quote):
                source[key] = _WITHHELD
        m = replace(
            m,
            entities=tuple(name for name in m.entities if not _secret_check(name)),
            source=source,
            sensitivity="sensitive" if sensitive else "normal",
        )
        self._db.execute(
            f"INSERT INTO memory({_COLUMNS}) VALUES ({','.join('?' * 18)})",  # noqa: S608
            (
                m.id,
                m.content_hash,
                m.kind,
                m.text,
                m.scope,
                m.valid_from,
                m.valid_to,
                m.recorded_at,
                m.expired_at,
                m.supersedes_id,
                m.origin,
                m.source_json(),
                m.confidence,
                m.sensitivity,
                1 if m.pinned else 0,
                m.use_count,
                m.last_used_at,
                m.due_at,
            ),
        )
        self._db.execute(
            "INSERT INTO memory_fts(id, text, entities) VALUES (?, ?, ?)",
            (m.id, m.text, " ".join(m.entities)),
        )
        for name in m.entities:
            key = name.casefold()
            row = self._db.execute("SELECT id FROM entity WHERE name_key=?", (key,)).fetchone()
            if row is None:
                entity_id = f"ent_{secrets.token_hex(6)}"
                self._db.execute(
                    "INSERT INTO entity(id, name, name_key, created_at) VALUES (?, ?, ?, ?)",
                    (entity_id, name, key, m.recorded_at),
                )
            else:
                entity_id = row["id"]
            self._db.execute(
                "INSERT OR IGNORE INTO memory_entity(memory_id, entity_id) VALUES (?, ?)",
                (m.id, entity_id),
            )
        return m

    def _mark_sensitive(self, memory_ids: Iterable[str]) -> None:
        for memory_id in memory_ids:
            self._db.execute("UPDATE memory SET sensitivity='sensitive' WHERE id=?", (memory_id,))
            self._audit("sensitive", memory_id, {})

    def _close(self, memory_id: str, *, valid_to: str | None, expired_at: str | None) -> None:
        self._db.execute(
            "UPDATE memory SET valid_to = COALESCE(?, valid_to), expired_at = ? WHERE id=?",
            (valid_to, expired_at, memory_id),
        )

    def _purge(self, memory_id: str) -> None:
        self._db.execute("DELETE FROM memory WHERE id=?", (memory_id,))
        self._db.execute("DELETE FROM memory_fts WHERE id=?", (memory_id,))
        self._db.execute("DELETE FROM memory_entity WHERE memory_id=?", (memory_id,))
        self._db.execute(
            "UPDATE audit SET detail='{}', memory_id=NULL WHERE memory_id=?", (memory_id,)
        )
        self._db.execute("DELETE FROM entity WHERE id NOT IN (SELECT entity_id FROM memory_entity)")
        # Rows that pointed at a forgotten version keep pointing at nothing.
        self._db.execute("UPDATE memory SET supersedes_id=NULL WHERE supersedes_id=?", (memory_id,))

    def _sweep_files(self, waited_s: float = 0.0) -> None:
        """Take purged text out of the files: the index keeps the words of a deleted row until
        its segments are merged, and the write-ahead log keeps every page until it is emptied.

        Somebody else who uses the file can hold that up. Nobody waits for them; it is tried
        again until the log is empty or the vault is closed.
        """
        with self._lock:
            try:
                self._db.execute("PRAGMA busy_timeout=0")
                self._db.execute("INSERT INTO memory_fts(memory_fts) VALUES ('optimize')")
                self._db.commit()
                busy = self._db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]
            except sqlite3.OperationalError:  # another writer, or a read of this vault
                self._db.rollback()
                busy = 1
            except sqlite3.ProgrammingError:  # closed meanwhile
                return
            self._db.execute(f"PRAGMA busy_timeout={_BUSY_TIMEOUT_MS}")
            if waited_s:  # this was the retry
                self._log_retry_waits = False
            if not busy or self._log_retry_waits:
                return
            self._log_retry_waits = True
        log.info("memory vault: the file is in use; erased text leaves it a little later")
        wait_s = min(max(2 * waited_s, _LOG_RETRY_S), 300.0)
        again = threading.Timer(wait_s, self._sweep_files, (wait_s,))
        again.daemon = True
        again.start()

    def _merges(self) -> dict[str, set[str]]:
        """Which memories the tidy-up merged with each other, both ways."""
        links: dict[str, set[str]] = {}
        pairs: _List[tuple[str, str]] = []
        for row in self._db.execute(
            "SELECT memory_id, detail FROM audit "
            "WHERE action='invalidate' AND detail LIKE '%\"merged into %'"
        ):
            reason = str(json.loads(row["detail"]).get("reason") or "")
            pairs.append((str(row["memory_id"] or ""), reason.removeprefix("merged into ")))
        for row in self._db.execute(
            "SELECT id, source FROM memory WHERE source LIKE '%\"merged\"%'"
        ):
            merged = json.loads(row["source"] or "{}").get("merged") or []
            pairs += [(str(other), row["id"]) for other in merged]
        for one, other in pairs:
            links.setdefault(one, set()).add(other)
            links.setdefault(other, set()).add(one)
        return links

    def _chain_ids(
        self, *memory_ids: str, merges: dict[str, set[str]] | None = None
    ) -> _List[str]:
        """The memories with their earlier and later versions, over ``merges`` as well."""
        seen = {mid for mid in memory_ids if self.has(mid)}
        frontier = _List(seen)
        while frontier:
            mid = frontier.pop()
            row = self._db.execute("SELECT supersedes_id FROM memory WHERE id=?", (mid,)).fetchone()
            linked = [row["supersedes_id"]] if row and row["supersedes_id"] else []
            linked += [
                r["id"]
                for r in self._db.execute("SELECT id FROM memory WHERE supersedes_id=?", (mid,))
            ]
            linked += [other for other in (merges or {}).get(mid, ()) if self.has(other)]
            for other in linked:
                if other not in seen:
                    seen.add(other)
                    frontier.append(other)
        return sorted(seen)

    def _current_by_hash(self, digest: str, scope: str, now: str) -> Memory | None:
        row = self._db.execute(
            f"SELECT {_prefixed()} FROM memory m "  # noqa: S608 - constant columns
            f"WHERE m.content_hash=? AND m.scope=? AND {_CURRENT}",
            (digest, scope, now),
        ).fetchone()
        return self._row_to_memory(row) if row else None

    def _current_by_hash_any_scope(self, digest: str, now: str) -> Memory | None:
        row = self._db.execute(
            f"SELECT {_prefixed()} FROM memory m "  # noqa: S608 - constant columns
            f"WHERE m.content_hash=? AND {_CURRENT} LIMIT 1",
            (digest, now),
        ).fetchone()
        return self._row_to_memory(row) if row else None

    def _may_return(self, text: str, origin: str, asked: bool) -> bool:
        """False when the user had ``text`` forgotten, under any kind, and did not ask for it now.

        Asking for it again lifts every tombstone of the sentence.
        """
        hashes = _said_hashes(text)
        holes = ",".join("?" * len(hashes))
        found = self._db.execute(
            f"SELECT 1 FROM tombstone WHERE content_hash IN ({holes})",  # noqa: S608
            hashes,
        ).fetchone()
        if found is None:
            return True
        if origin != "user" or not asked:
            return False
        self._db.execute(f"DELETE FROM tombstone WHERE content_hash IN ({holes})", hashes)  # noqa: S608
        return True

    def _is_tombstoned_id(self, memory_id: str) -> bool:
        return (
            self._db.execute("SELECT 1 FROM tombstone WHERE id=?", (memory_id,)).fetchone()
            is not None
        )

    def _audit(self, action: str, memory_id: str | None, detail: dict[str, Any]) -> None:
        self._db.execute(
            "INSERT INTO audit(at, action, memory_id, detail) VALUES (?, ?, ?, ?)",
            (self.now(), action, memory_id, json.dumps(_withheld(detail), ensure_ascii=False)),
        )

    def _row_to_memory(self, row: sqlite3.Row) -> Memory:
        names = [
            r["name"]
            for r in self._db.execute(
                "SELECT e.name FROM memory_entity me JOIN entity e ON e.id = me.entity_id "
                "WHERE me.memory_id=? ORDER BY e.name",
                (row["id"],),
            )
        ]
        return Memory(
            id=row["id"],
            content_hash=row["content_hash"],
            kind=row["kind"],
            text=row["text"],
            recorded_at=row["recorded_at"],
            origin=row["origin"],
            entities=tuple(names),
            scope=row["scope"],
            valid_from=row["valid_from"],
            valid_to=row["valid_to"],
            expired_at=row["expired_at"],
            supersedes_id=row["supersedes_id"],
            source=json.loads(row["source"] or "{}"),
            confidence=float(row["confidence"]),
            sensitivity=row["sensitivity"],
            pinned=bool(row["pinned"]),
            use_count=int(row["use_count"]),
            last_used_at=row["last_used_at"],
            due_at=row["due_at"],
        )


def _prefixed() -> str:
    return ", ".join(f"m.{c.strip()}" for c in _COLUMNS.split(","))


def _recency(recorded_at: str, now: str, *, floor: float = 0.7, fade_days: float = 365.0) -> float:
    """1.0 for today, sliding to ``floor`` for memories a few years old."""
    try:
        age_days = (
            datetime.fromisoformat(now) - datetime.fromisoformat(recorded_at)
        ).total_seconds() / 86400
    except ValueError:  # an unparsable stamp gets no recency penalty, by design
        return 1.0
    return floor + (1.0 - floor) * math.exp(-max(age_days, 0.0) / fade_days)

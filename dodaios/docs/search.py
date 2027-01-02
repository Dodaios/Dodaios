"""SQLite FTS5 wrapper for the doc full-text index.

Why FTS5: BM25 ranking and the ``snippet()`` function are built-in, no Algolia
account required, no frontend index bundle bloat. ~50-100 Markdown files in a
single-user app fit easily into one SQLite file (~500 KB).

A single-connection pattern is fine for SQLite (WAL mode + multi-thread). The
registry holds one instance; REST routes read through its methods. Production
uses an in-memory database because this is a derived index rebuilt at every
start. Tests and offline tooling may still pass a path when persistence itself
is the behavior under test.
"""
from __future__ import annotations

import logging
import os
import sqlite3
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path

from dodaios.memory.wiki_semantic import (
    EmbedFn,
    SemanticDocument,
    SemanticHit,
    configure_semantic_schema,
    delete_semantic_row,
    fuse_hybrid_rankings,
    replace_semantic_rows,
    search_semantic_rows,
    upsert_semantic_row,
)

from .schema import Doc

log = logging.getLogger(__name__)


def _to_semantic_doc(doc: Doc) -> SemanticDocument:
    return SemanticDocument(
        doc_id=doc.frontmatter.slug,
        title=doc.frontmatter.title,
        text=doc.body,
        category=doc.frontmatter.diataxis.value,
        phase=doc.frontmatter.phase,
        tags=" ".join(doc.frontmatter.tags),
        headings=" ".join(text for _level, text, _slug in doc.headings),
    )


@dataclass(frozen=True, slots=True)
class SearchResult:
    """A search result from FTS5 with snippet and BM25 score."""
    slug: str
    title: str
    diataxis: str
    phase: str
    snippet: str
    score: float


class DocSearch:
    """SQLite FTS5 index over all doc bodies and headings.

    Not thread-safe by itself; all methods are wrapped with a
    ``threading.Lock`` because watchdog reloads can write from a foreign
    thread.
    """

    def __init__(
        self,
        db_path: Path | None,
        *,
        embed_fn: EmbedFn | None = None,
        use_fastembed: bool = True,
    ) -> None:
        self.db_path = Path(db_path) if db_path is not None else None
        if self.db_path is not None:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._embed_fn = embed_fn
        self._use_fastembed = use_fastembed
        self._lock = threading.Lock()
        # ``check_same_thread=False`` because watchdog wants to upsert from a
        # different thread. We serialise access via the lock.
        self._conn = self._connect(self.db_path)
        self._init_schema()

    # ------------------------------------------------------------------
    # Schema
    # ------------------------------------------------------------------

    @staticmethod
    def _connect(path: Path | None) -> sqlite3.Connection:
        return sqlite3.connect(
            ":memory:" if path is None else str(path),
            check_same_thread=False,
            isolation_level=None,
        )

    @staticmethod
    def _configure_connection(
        connection: sqlite3.Connection,
        *,
        use_wal: bool,
    ) -> None:
        if use_wal:
            connection.execute("PRAGMA journal_mode=WAL")
        else:
            connection.execute("PRAGMA journal_mode=DELETE")
        connection.execute(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS docs_index USING fts5(
                slug UNINDEXED,
                title,
                diataxis UNINDEXED,
                phase UNINDEXED,
                tags,
                headings,
                body,
                tokenize='unicode61 remove_diacritics 2'
            )
            """
        )
        configure_semantic_schema(connection)

    def _init_schema(self) -> None:
        with self._lock:
            self._configure_connection(
                self._conn,
                use_wal=self.db_path is not None,
            )

    # ------------------------------------------------------------------
    # Upsert / Delete
    # ------------------------------------------------------------------

    def upsert(self, doc: Doc) -> None:
        """Writes a doc into the index. Uses ``DELETE`` + ``INSERT`` because
        FTS5 does not support native ``UPSERT`` on virtual tables."""
        slug = doc.frontmatter.slug
        title = doc.frontmatter.title
        diataxis = doc.frontmatter.diataxis.value
        phase = doc.frontmatter.phase
        tags = " ".join(doc.frontmatter.tags)
        headings = " ".join(text for _level, text, _slug in doc.headings)
        with self._lock:
            self._conn.execute(
                "DELETE FROM docs_index WHERE slug = ?", (slug,),
            )
            self._conn.execute(
                """
                INSERT INTO docs_index
                    (slug, title, diataxis, phase, tags, headings, body)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (slug, title, diataxis, phase, tags, headings, doc.body),
            )
            try:
                upsert_semantic_row(
                    self._conn,
                    _to_semantic_doc(doc),
                    embed_fn=self._embed_fn,
                    use_fastembed=self._use_fastembed,
                )
            except (sqlite3.Error, ValueError, RuntimeError):
                log.warning(
                    "doc semantic upsert failed for %r; lexical index kept", slug, exc_info=True
                )

    def delete(self, slug: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM docs_index WHERE slug = ?", (slug,))
            try:
                delete_semantic_row(self._conn, slug)
            except sqlite3.Error:
                log.debug("doc semantic delete skipped for %r", slug, exc_info=True)

    def replace_all(self, docs: list[Doc]) -> None:
        """Atomically replace the index with a newly built SQLite database.

        Deleting FTS rows leaves previous pages recoverable in SQLite's free
        list and WAL. Building a fresh connection or file prevents retired
        engineering docs or local paths from surviving a scope reduction.
        """
        rows = [
            (
                doc.frontmatter.slug,
                doc.frontmatter.title,
                doc.frontmatter.diataxis.value,
                doc.frontmatter.phase,
                " ".join(doc.frontmatter.tags),
                " ".join(text for _level, text, _slug in doc.headings),
                doc.body,
            )
            for doc in docs
        ]
        semantic_docs = [_to_semantic_doc(doc) for doc in docs]
        with self._lock:
            if self.db_path is None:
                # The production index is derived and rebuilt on every start.
                # Swap a fully populated in-memory connection so concurrent
                # desktop starts, test runs, and dev worktrees never contend
                # for one user-global SQLite WAL on Windows.
                replacement = self._connect(None)
                try:
                    self._populate_replacement(
                        replacement,
                        rows,
                        semantic_docs,
                        embed_fn=self._embed_fn,
                        use_fastembed=self._use_fastembed,
                    )
                except Exception:
                    replacement.close()
                    raise
                previous = self._conn
                self._conn = replacement
                previous.close()
                return

            db_path = self.db_path
            descriptor, raw_temp_path = tempfile.mkstemp(
                prefix=f".{db_path.name}.",
                suffix=".tmp",
                dir=db_path.parent,
            )
            os.close(descriptor)
            temp_path = Path(raw_temp_path)
            temp_connection: sqlite3.Connection | None = None
            current_connection_closed = False
            try:
                temp_connection = self._connect(temp_path)
                self._populate_replacement(
                    temp_connection,
                    rows,
                    semantic_docs,
                    embed_fn=self._embed_fn,
                    use_fastembed=self._use_fastembed,
                )
                temp_connection.close()
                temp_connection = None

                # Flush the complete replacement before exposing it at the
                # stable path. ``os.replace`` is atomic within this directory.
                # Windows requires a writable descriptor for ``fsync``.
                with temp_path.open("rb+") as replacement_file:
                    os.fsync(replacement_file.fileno())

                try:
                    self._conn.close()
                finally:
                    current_connection_closed = True
                self._remove_sidecars(db_path)
                os.replace(temp_path, db_path)

                self._conn = self._connect(db_path)
                current_connection_closed = False
                self._configure_connection(self._conn, use_wal=True)
            except Exception:
                if temp_connection is not None:
                    try:
                        temp_connection.execute("ROLLBACK")
                    except sqlite3.Error:
                        pass
                if current_connection_closed:
                    # A failed swap must leave the previous database usable.
                    self._conn = self._connect(db_path)
                    current_connection_closed = False
                    self._configure_connection(self._conn, use_wal=True)
                raise
            finally:
                if temp_connection is not None:
                    temp_connection.close()
                temp_path.unlink(missing_ok=True)
                self._remove_sidecars(temp_path)

    @classmethod
    def _populate_replacement(
        cls,
        connection: sqlite3.Connection,
        rows: list[tuple[str, str, str, str, str, str, str]],
        semantic_docs: list[SemanticDocument] | None = None,
        *,
        embed_fn: EmbedFn | None = None,
        use_fastembed: bool = True,
    ) -> None:
        """Build a complete replacement without exposing a partial index."""
        # DELETE mode keeps a file-backed replacement self-contained; no
        # temporary WAL can be orphaned during its rename. It is harmless for
        # an in-memory database.
        cls._configure_connection(connection, use_wal=False)
        connection.execute("BEGIN IMMEDIATE")
        try:
            connection.executemany(
                """
                INSERT INTO docs_index
                    (slug, title, diataxis, phase, tags, headings, body)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
            if semantic_docs is not None:
                try:
                    replace_semantic_rows(
                        connection,
                        semantic_docs,
                        embed_fn=embed_fn,
                        use_fastembed=use_fastembed,
                    )
                except (sqlite3.Error, ValueError, RuntimeError):
                    log.warning("doc semantic rebuild failed; keeping lexical index", exc_info=True)
            connection.execute("COMMIT")
        except Exception:
            connection.execute("ROLLBACK")
            raise

    @staticmethod
    def _remove_sidecars(path: Path) -> None:
        for suffix in ("-wal", "-shm", "-journal"):
            Path(f"{path}{suffix}").unlink(missing_ok=True)

    # ------------------------------------------------------------------
    # Query
    # ------------------------------------------------------------------

    def query(
        self,
        q: str,
        diataxis: str | None = None,
        limit: int = 20,
    ) -> list[SearchResult]:
        """Hybrid FTS5 BM25 + local semantic retrieval with fail-open fallback.

        FTS5 MATCH syntax accepts spaces as implicit AND, ``"phrase match"``
        as a phrase, and ``-keyword`` as negation. User input is only lightly
        sanitised — trailing operators are stripped. When the local semantic
        index is available, lexical and semantic rankings are merged via
        Reciprocal Rank Fusion; any semantic error fails open to pure FTS5.
        """
        clean = self._sanitize_query(q)
        if not clean:
            return []
        fetch_limit = max(limit * 2, 20)
        lexical = self._query_lexical(clean, q, diataxis=diataxis, limit=fetch_limit)
        semantic = self._query_semantic(clean, diataxis=diataxis, limit=fetch_limit)
        if not semantic:
            return lexical[:limit]
        has_quoted_phrase = '"' in clean and clean.count('"') >= 2
        return self._fuse_results(
            lexical, semantic, limit=limit, lexical_only_ids=has_quoted_phrase
        )

    def _query_lexical(
        self,
        clean: str,
        raw_q: str,
        *,
        diataxis: str | None,
        limit: int,
    ) -> list[SearchResult]:
        params: list[object] = [clean]
        sql = (
            "SELECT slug, title, diataxis, phase, "
            "snippet(docs_index, 6, '<mark>', '</mark>', '...', 12) AS snip, "
            "rank "
            "FROM docs_index WHERE docs_index MATCH ?"
        )
        if diataxis:
            sql += " AND diataxis = ?"
            params.append(diataxis)
        sql += " ORDER BY rank LIMIT ?"
        params.append(limit)

        with self._lock:
            try:
                cursor = self._conn.execute(sql, params)
                rows = cursor.fetchall()
            except sqlite3.OperationalError as exc:
                # User input can break FTS5 MATCH — e.g. bare operators only
                log.debug("FTS5 query failed for q=%r: %s", raw_q, exc)
                return []

        return [
            SearchResult(
                slug=row[0], title=row[1], diataxis=row[2],
                phase=row[3], snippet=row[4],
                score=float(row[5]) if row[5] is not None else 0.0,
            )
            for row in rows
        ]

    def _query_semantic(
        self,
        clean: str,
        *,
        diataxis: str | None,
        limit: int,
    ) -> list[SemanticHit]:
        with self._lock:
            try:
                return search_semantic_rows(
                    self._conn,
                    clean,
                    category=diataxis,
                    limit=limit,
                    embed_fn=self._embed_fn,
                    use_fastembed=self._use_fastembed,
                )
            except (sqlite3.Error, ValueError, RuntimeError):
                log.debug("doc semantic search failed open for q=%r", clean, exc_info=True)
                return []

    @staticmethod
    def _fuse_results(
        lexical: list[SearchResult],
        semantic: list[SemanticHit],
        *,
        limit: int,
        lexical_only_ids: bool,
    ) -> list[SearchResult]:
        lex_by_slug = {hit.slug: hit for hit in lexical}
        sem_by_slug = {hit.doc_id: hit for hit in semantic}
        fused = fuse_hybrid_rankings(
            [hit.slug for hit in lexical],
            semantic,
            lexical_only_ids=lexical_only_ids,
        )
        out: list[SearchResult] = []
        for slug, score in fused[:limit]:
            lex_hit = lex_by_slug.get(slug)
            if lex_hit is not None:
                out.append(
                    SearchResult(
                        slug=lex_hit.slug,
                        title=lex_hit.title,
                        diataxis=lex_hit.diataxis,
                        phase=lex_hit.phase,
                        snippet=lex_hit.snippet,
                        score=round(score, 6),
                    )
                )
                continue
            sem_hit = sem_by_slug.get(slug)
            if sem_hit is not None:
                out.append(
                    SearchResult(
                        slug=sem_hit.doc_id,
                        title=sem_hit.title,
                        diataxis=sem_hit.category,
                        phase=sem_hit.phase,
                        snippet=sem_hit.preview,
                        score=round(score, 6),
                    )
                )
        return out

    @staticmethod
    def _sanitize_query(q: str) -> str:
        """Trims, removes bare user operators, and neutralises hyphens.

        FTS5 breaks on ``"hello`` (unclosed quote) and treats ``-foo`` as
        negation. Because our doc bodies are full of hyphenated word pairs
        (``Voice-Pipeline``, ``Jarvis-Agent-Spawn``), we split hyphenated tokens
        into individual words. The ``unicode61`` tokeniser already does this in
        the index — the query just needs to avoid the negation pattern.

        Examples:
            ``Voice-Pipeline`` -> ``Voice Pipeline`` (implicit AND)
            ``"hello world`` -> ``hello world`` (unclosed quote removed)
            ``-foo`` -> ``foo`` (leading negation removed — caution pattern)
            ``+++`` -> ``""``
        """
        s = q.strip()
        if not s:
            return ""
        # Odd number of quotes → remove all quotes
        if s.count('"') % 2 == 1:
            s = s.replace('"', "")
        # Replace hyphens in token interiors with spaces; split and filter tokens.
        # A leading ``-`` (negation) would be FTS5-valid, but we do not allow
        # user negation in v1 — everything becomes an AND match.
        out_tokens: list[str] = []
        for tok in s.replace("-", " ").split():
            tok = tok.strip("+-*&|^()")
            if not tok:
                continue
            out_tokens.append(tok)
        return " ".join(out_tokens)

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def close(self) -> None:
        with self._lock:
            self._conn.close()

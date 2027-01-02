"""Local fail-open SQLite hybrid semantic index for wiki and knowledge Markdown pages.

Zero mandatory third-party dependencies:
- Out of the box, computes pure-Python word + character n-gram TF-IDF cosine
  similarity stored in a lightweight SQLite table (``semantic_docs``).
- If ``fastembed`` is installed in the environment, transparently upgrades to
  local dense embeddings (loaded lazily on first use, never on module import).
- Always fail-open: a missing table, corrupted vector blob, or broken optional
  embedding backend logs at debug/warning level and returns empty semantic hits
  so callers cleanly fall back to lexical FTS5/BM25 retrieval.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import logging
import math
import re
import sqlite3
import struct
import threading
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

log = logging.getLogger(__name__)

DEFAULT_FASTEMBED_MODEL: Final[str] = "BAAI/bge-small-en-v1.5"
DEFAULT_MIN_TFIDF_SIMILARITY: Final[float] = 0.15
DEFAULT_MIN_DENSE_SIMILARITY: Final[float] = 0.35
DEFAULT_RRF_K: Final[int] = 60
_MAX_TFIDF_FEATURES: Final[int] = 256
_PREVIEW_CHARS: Final[int] = 220

EmbedFn = Callable[[Sequence[str]], Sequence[Sequence[float]]]

_WORD_RE = re.compile(r"[a-z0-9]+")
_STOPWORDS: Final[frozenset[str]] = frozenset(
    (
        "a an and are as at be by for from has have how in into is it its of on or "
        "that the their there these this to was were what when where which who why with"
    ).split()
)
_SUFFIXES: Final[tuple[str, ...]] = (
    "ations",
    "ation",
    "ments",
    "ment",
    "ings",
    "ing",
    "ers",
    "ies",
    "ied",
    "ed",
    "es",
    "s",
)

_SCHEMA_SQL: Final[str] = """
CREATE TABLE IF NOT EXISTS semantic_docs (
    doc_id     TEXT PRIMARY KEY,
    title      TEXT NOT NULL DEFAULT '',
    category   TEXT NOT NULL DEFAULT '',
    phase      TEXT NOT NULL DEFAULT '',
    preview    TEXT NOT NULL DEFAULT '',
    text_hash  TEXT NOT NULL,
    tfidf_json TEXT NOT NULL,
    dense_blob BLOB,
    dense_dim  INTEGER NOT NULL DEFAULT 0,
    model_name TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS semantic_docs_category ON semantic_docs(category);
"""

_FASTEMBED_LOCK = threading.Lock()
_FASTEMBED_CACHE: dict[str, Any] = {}
_FASTEMBED_DISABLED: set[str] = set()


@dataclass(frozen=True, slots=True)
class SemanticDocument:
    """Normalized document input for the local semantic index."""

    doc_id: str
    title: str
    text: str
    category: str = ""
    phase: str = ""
    tags: str = ""
    headings: str = ""
    preview: str = ""


@dataclass(frozen=True, slots=True)
class SemanticHit:
    """One semantic candidate returned by the local index."""

    doc_id: str
    title: str
    category: str
    phase: str
    preview: str
    score: float
    backend: str


def reset_fastembed_cache() -> None:
    """Clear the cached fastembed loader state (primarily for tests)."""
    with _FASTEMBED_LOCK:
        _FASTEMBED_CACHE.clear()
        _FASTEMBED_DISABLED.clear()


def fold_text(text: str) -> str:
    """Normalize Unicode, strip combining accents, and lowercase."""
    normalized = unicodedata.normalize("NFKD", unicodedata.normalize("NFKC", text or ""))
    stripped = "".join(ch for ch in normalized if unicodedata.category(ch) != "Mn")
    return stripped.casefold()


def _light_stem(token: str) -> str:
    if len(token) <= 4 or token.isdigit():
        return token
    for suffix in _SUFFIXES:
        if token.endswith(suffix) and len(token) - len(suffix) >= 3:
            stem = token[: -len(suffix)]
            if suffix in ("ies", "ied"):
                return stem + "y"
            return stem
    return token


def _extract_weighted_features(text: str, weight: float, counts: dict[str, float]) -> None:
    words = [w for w in _WORD_RE.findall(fold_text(text)) if len(w) >= 2 and w not in _STOPWORDS]
    stems: list[str] = []
    for word in words:
        stem = _light_stem(word)
        stems.append(stem)
        wkey = f"w:{stem}"
        counts[wkey] = counts.get(wkey, 0.0) + weight
        if len(word) >= 3:
            padded = f"^{word}$"
            for i in range(len(padded) - 2):
                tri = f"c3:{padded[i : i + 3]}"
                counts[tri] = counts.get(tri, 0.0) + weight * 0.35
        if len(word) >= 4:
            for i in range(len(word) - 3):
                quad = f"c4:{word[i : i + 4]}"
                counts[quad] = counts.get(quad, 0.0) + weight * 0.45
    for idx in range(len(stems) - 1):
        bkey = f"b:{stems[idx]}_{stems[idx + 1]}"
        counts[bkey] = counts.get(bkey, 0.0) + weight * 0.75


def build_term_weights(
    title: str,
    text: str,
    *,
    tags: str = "",
    headings: str = "",
    max_features: int = _MAX_TFIDF_FEATURES,
) -> dict[str, float]:
    """Build a compact sublinear TF feature map for a document or query."""
    raw: dict[str, float] = {}
    if title:
        _extract_weighted_features(title, 2.2, raw)
    if tags:
        _extract_weighted_features(tags, 1.8, raw)
    if headings:
        _extract_weighted_features(headings, 1.4, raw)
    if text:
        _extract_weighted_features(text, 1.0, raw)
    if not raw:
        return {}
    weighted = {k: round(1.0 + math.log(v), 5) for k, v in raw.items() if v > 0.0}
    if len(weighted) <= max_features:
        return weighted
    top_items = sorted(weighted.items(), key=lambda pair: (-pair[1], pair[0]))[:max_features]
    return dict(top_items)


def _cosine_sparse(
    left: dict[str, float],
    right: dict[str, float],
    idf: dict[str, float] | None = None,
) -> float:
    if not left or not right:
        return 0.0
    dot = 0.0
    norm_left = 0.0
    norm_right = 0.0
    for term, weight in left.items():
        scale = idf.get(term, 1.0) if idf else 1.0
        lw = weight * scale
        norm_left += lw * lw
        rw_raw = right.get(term)
        if rw_raw is not None:
            dot += lw * (rw_raw * scale)
    if dot <= 0.0:
        return 0.0
    for term, weight in right.items():
        scale = idf.get(term, 1.0) if idf else 1.0
        rw = weight * scale
        norm_right += rw * rw
    denom = math.sqrt(norm_left) * math.sqrt(norm_right)
    return dot / denom if denom > 0.0 else 0.0


def tfidf_cosine_similarity(query: str, document: str, *, title: str = "") -> float:
    """Compute pure-Python word + char n-gram cosine similarity in ``[0.0, 1.0]``."""
    q_vec = build_term_weights("", query)
    d_vec = build_term_weights(title, document)
    return _cosine_sparse(q_vec, d_vec)


def _pack_vector(vector: Sequence[float]) -> bytes:
    return struct.pack(f"<{len(vector)}f", *(float(v) for v in vector))


def _unpack_vector(blob: bytes | memoryview, dim: int) -> tuple[float, ...]:
    if dim <= 0:
        return ()
    raw = bytes(blob)
    if len(raw) != dim * 4:
        raise ValueError(f"dense vector byte length {len(raw)} does not match dim {dim}")
    return struct.unpack(f"<{dim}f", raw)


def _dense_cosine(left: Sequence[float], right: Sequence[float]) -> float:
    if not left or len(left) != len(right):
        return 0.0
    dot = 0.0
    norm_left = 0.0
    norm_right = 0.0
    for a, b in zip(left, right, strict=True):
        dot += a * b
        norm_left += a * a
        norm_right += b * b
    denom = math.sqrt(norm_left) * math.sqrt(norm_right)
    if denom <= 0.0:
        return 0.0
    return max(0.0, min(1.0, dot / denom))


def _try_load_fastembed(model_name: str = DEFAULT_FASTEMBED_MODEL) -> Any | None:
    """Lazily load ``fastembed.TextEmbedding`` when installed; return ``None`` otherwise."""
    with _FASTEMBED_LOCK:
        if model_name in _FASTEMBED_DISABLED:
            return None
        cached = _FASTEMBED_CACHE.get(model_name)
        if cached is not None:
            return cached
    try:
        mod = importlib.import_module("fastembed")
        embedding_cls = mod.TextEmbedding
    except (ImportError, AttributeError):
        # fastembed is an optional dependency; absence disables dense mode cleanly.
        with _FASTEMBED_LOCK:
            _FASTEMBED_DISABLED.add(model_name)
        return None
    try:
        model = embedding_cls(model_name=model_name)
    except Exception:  # broad-except: optional fastembed model init never breaks search
        log.warning(
            "wiki_semantic: fastembed model %r unavailable; using TF-IDF",
            model_name,
            exc_info=True,
        )
        with _FASTEMBED_LOCK:
            _FASTEMBED_DISABLED.add(model_name)
        return None
    with _FASTEMBED_LOCK:
        _FASTEMBED_CACHE[model_name] = model
    return model


def resolve_embed_fn(
    embed_fn: EmbedFn | None = None,
    *,
    use_fastembed: bool = True,
    model_name: str = DEFAULT_FASTEMBED_MODEL,
) -> tuple[EmbedFn | None, str]:
    """Return ``(callable, backend_name)`` for dense embeddings, or ``(None, 'tfidf-ngram')``."""
    if embed_fn is not None:
        return embed_fn, "dense-custom"
    if not use_fastembed:
        return None, "tfidf-ngram"
    model = _try_load_fastembed(model_name)
    if model is None:
        return None, "tfidf-ngram"

    def _embed(texts: Sequence[str]) -> list[list[float]]:
        return [list(vec) for vec in model.embed(list(texts))]

    return _embed, "fastembed"


def _compute_dense_vectors(
    texts: Sequence[str],
    embed_fn: EmbedFn | None,
) -> list[list[float] | None]:
    if embed_fn is None or not texts:
        return [None] * len(texts)
    try:
        raw_vectors = list(embed_fn(texts))
    except Exception:  # broad-except: optional dense embedder fails open to TF-IDF
        log.warning("wiki_semantic: dense embedding failed; falling back to TF-IDF", exc_info=True)
        return [None] * len(texts)
    if len(raw_vectors) != len(texts):
        log.warning(
            "wiki_semantic: embedder returned %d vectors for %d texts; ignoring dense vectors",
            len(raw_vectors),
            len(texts),
        )
        return [None] * len(texts)
    out: list[list[float] | None] = []
    for vec in raw_vectors:
        vals = [float(x) for x in vec]
        out.append(vals if vals else None)
    return out


def _doc_preview(doc: SemanticDocument) -> str:
    raw = doc.preview or doc.text or doc.title
    collapsed = " ".join(raw.split())
    return collapsed[:_PREVIEW_CHARS]


def _doc_hash(doc: SemanticDocument) -> str:
    payload = f"{doc.title}\n{doc.tags}\n{doc.headings}\n{doc.text}"
    return hashlib.sha256(payload.encode("utf-8", errors="replace")).hexdigest()[:24]


def _encode_doc_row(
    doc: SemanticDocument,
    dense: Sequence[float] | None,
    model_name: str,
) -> tuple[Any, ...]:
    weights = build_term_weights(doc.title, doc.text, tags=doc.tags, headings=doc.headings)
    dense_blob = _pack_vector(dense) if dense else None
    dense_dim = len(dense) if dense else 0
    return (
        doc.doc_id,
        doc.title,
        doc.category,
        doc.phase,
        _doc_preview(doc),
        _doc_hash(doc),
        json.dumps(weights, separators=(",", ":"), sort_keys=True),
        dense_blob,
        dense_dim,
        model_name if dense else "",
    )


def configure_semantic_schema(connection: sqlite3.Connection) -> None:
    """Create the ``semantic_docs`` table and index on ``connection``."""
    connection.executescript(_SCHEMA_SQL)


def upsert_semantic_row(
    connection: sqlite3.Connection,
    doc: SemanticDocument,
    *,
    embed_fn: EmbedFn | None = None,
    use_fastembed: bool = True,
    model_name: str = DEFAULT_FASTEMBED_MODEL,
) -> None:
    """Upsert one document's semantic vector row (fail-open on embedder failure)."""
    resolved_fn, _ = resolve_embed_fn(
        embed_fn, use_fastembed=use_fastembed, model_name=model_name
    )
    dense_text = f"{doc.title}\n{doc.tags}\n{doc.headings}\n{doc.text}".strip()
    dense = _compute_dense_vectors([dense_text], resolved_fn)[0]
    row = _encode_doc_row(doc, dense, model_name)
    connection.execute(
        """
        INSERT INTO semantic_docs
            (doc_id, title, category, phase, preview, text_hash,
             tfidf_json, dense_blob, dense_dim, model_name)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(doc_id) DO UPDATE SET
            title      = excluded.title,
            category   = excluded.category,
            phase      = excluded.phase,
            preview    = excluded.preview,
            text_hash  = excluded.text_hash,
            tfidf_json = excluded.tfidf_json,
            dense_blob = excluded.dense_blob,
            dense_dim  = excluded.dense_dim,
            model_name = excluded.model_name
        """,
        row,
    )


def delete_semantic_row(connection: sqlite3.Connection, doc_id: str) -> None:
    """Remove a document from ``semantic_docs``."""
    connection.execute("DELETE FROM semantic_docs WHERE doc_id = ?", (doc_id,))


def replace_semantic_rows(
    connection: sqlite3.Connection,
    docs: Sequence[SemanticDocument],
    *,
    embed_fn: EmbedFn | None = None,
    use_fastembed: bool = True,
    model_name: str = DEFAULT_FASTEMBED_MODEL,
) -> None:
    """Replace all semantic rows inside ``connection`` (caller manages transactions)."""
    resolved_fn, _ = resolve_embed_fn(
        embed_fn, use_fastembed=use_fastembed, model_name=model_name
    )
    texts = [f"{d.title}\n{d.tags}\n{d.headings}\n{d.text}".strip() for d in docs]
    dense_vectors = _compute_dense_vectors(texts, resolved_fn)
    rows = [
        _encode_doc_row(doc, dense, model_name)
        for doc, dense in zip(docs, dense_vectors, strict=True)
    ]
    connection.execute("DELETE FROM semantic_docs")
    if rows:
        connection.executemany(
            """
            INSERT INTO semantic_docs
                (doc_id, title, category, phase, preview, text_hash,
                 tfidf_json, dense_blob, dense_dim, model_name)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )


def _load_candidate_rows(
    connection: sqlite3.Connection,
    category: str | None,
) -> list[tuple[Any, ...]]:
    sql = (
        "SELECT doc_id, title, category, phase, preview, tfidf_json, dense_blob, dense_dim "
        "FROM semantic_docs"
    )
    params: list[Any] = []
    if category:
        sql += " WHERE category = ?"
        params.append(category)
    return list(connection.execute(sql, params).fetchall())


def _parse_sparse_vectors(
    rows: Sequence[tuple[Any, ...]],
) -> tuple[list[tuple[tuple[Any, ...], dict[str, float]]], dict[str, float]]:
    parsed: list[tuple[tuple[Any, ...], dict[str, float]]] = []
    doc_freq: dict[str, int] = {}
    for row in rows:
        try:
            raw_map = json.loads(row[5] or "{}")
            if not isinstance(raw_map, dict):
                continue
            vec = {str(k): float(v) for k, v in raw_map.items()}
        except (ValueError, TypeError):
            log.debug("wiki_semantic: skipping corrupted tfidf_json for %r", row[0])
            continue
        parsed.append((row, vec))
        for term in vec:
            doc_freq[term] = doc_freq.get(term, 0) + 1
    total = len(parsed)
    idf = {term: math.log((total + 1.0) / (df + 1.0)) + 1.0 for term, df in doc_freq.items()}
    return parsed, idf


def _score_semantic_row(
    row: tuple[Any, ...],
    d_sparse: dict[str, float],
    q_sparse: dict[str, float],
    idf: dict[str, float],
    q_dense: Sequence[float] | None,
    *,
    backend_name: str,
    min_tfidf: float,
    min_dense: float,
) -> SemanticHit | None:
    sparse_sim = _cosine_sparse(q_sparse, d_sparse, idf) if q_sparse else 0.0
    dense_sim: float | None = None
    if q_dense is not None and row[6] is not None and int(row[7] or 0) == len(q_dense):
        try:
            d_dense = _unpack_vector(row[6], int(row[7]))
            dense_sim = _dense_cosine(q_dense, d_dense)
        except (ValueError, struct.error):
            log.debug("wiki_semantic: ignoring corrupted dense_blob for %r", row[0])
    if dense_sim is not None:
        combined = 0.7 * dense_sim + 0.3 * sparse_sim
        threshold = min_dense if sparse_sim < min_tfidf else min(min_tfidf, min_dense)
        used_backend = backend_name
    else:
        combined = sparse_sim
        threshold = min_tfidf
        used_backend = "tfidf-ngram"
    if combined < threshold:
        return None
    return SemanticHit(
        doc_id=str(row[0]),
        title=str(row[1]),
        category=str(row[2]),
        phase=str(row[3]),
        preview=str(row[4]),
        score=round(combined, 6),
        backend=used_backend,
    )


def search_semantic_rows(
    connection: sqlite3.Connection,
    query: str,
    *,
    category: str | None = None,
    limit: int = 20,
    min_tfidf: float = DEFAULT_MIN_TFIDF_SIMILARITY,
    min_dense: float = DEFAULT_MIN_DENSE_SIMILARITY,
    embed_fn: EmbedFn | None = None,
    use_fastembed: bool = True,
    model_name: str = DEFAULT_FASTEMBED_MODEL,
) -> list[SemanticHit]:
    """Search ``semantic_docs`` with TF-IDF cosine + optional dense upgrade.

    Always fail-open: returns ``[]`` if the table is missing or unreadable.
    """
    cleaned = (query or "").strip()
    if not cleaned or limit <= 0:
        return []
    q_sparse = build_term_weights("", cleaned)
    try:
        rows = _load_candidate_rows(connection, category)
    except sqlite3.Error:
        log.debug("wiki_semantic: semantic_docs unavailable; failing open", exc_info=True)
        return []
    if not rows:
        return []

    resolved_fn, backend_name = resolve_embed_fn(
        embed_fn, use_fastembed=use_fastembed, model_name=model_name
    )
    q_dense = _compute_dense_vectors([cleaned], resolved_fn)[0]
    parsed, idf = _parse_sparse_vectors(rows)
    hits: list[SemanticHit] = []
    for row, d_sparse in parsed:
        hit = _score_semantic_row(
            row,
            d_sparse,
            q_sparse,
            idf,
            q_dense,
            backend_name=backend_name,
            min_tfidf=min_tfidf,
            min_dense=min_dense,
        )
        if hit is not None:
            hits.append(hit)
    hits.sort(key=lambda h: (-h.score, h.doc_id))
    return hits[:limit]


def fuse_hybrid_rankings(
    lexical_ids: Sequence[str],
    semantic_hits: Sequence[SemanticHit],
    *,
    rrf_k: int = DEFAULT_RRF_K,
    lexical_weight: float = 1.0,
    semantic_weight: float = 0.85,
    lexical_only_ids: bool = False,
) -> list[tuple[str, float]]:
    """Reciprocal Rank Fusion (RRF) combining lexical BM25 and semantic rankings."""
    scores: dict[str, float] = {}
    lexical_set = set(lexical_ids)
    for rank, doc_id in enumerate(lexical_ids, start=1):
        scores[doc_id] = scores.get(doc_id, 0.0) + lexical_weight / (rrf_k + rank)
    for rank, hit in enumerate(semantic_hits, start=1):
        if lexical_only_ids and hit.doc_id not in lexical_set:
            continue
        rrf_contrib = semantic_weight / (rrf_k + rank)
        sim_bonus = 0.005 * hit.score
        scores[hit.doc_id] = scores.get(hit.doc_id, 0.0) + rrf_contrib + sim_bonus
    return sorted(scores.items(), key=lambda pair: (-pair[1], pair[0]))


class LocalSemanticIndex:
    """Standalone fail-open SQLite semantic index (thread-safe)."""

    def __init__(
        self,
        db_path: Path | str | None = None,
        *,
        embed_fn: EmbedFn | None = None,
        use_fastembed: bool = True,
        model_name: str = DEFAULT_FASTEMBED_MODEL,
    ) -> None:
        self.db_path = Path(db_path) if db_path is not None else None
        if self.db_path is not None:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._embed_fn = embed_fn
        self._use_fastembed = use_fastembed
        self._model_name = model_name
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(
            ":memory:" if self.db_path is None else str(self.db_path),
            check_same_thread=False,
            isolation_level=None,
        )
        with self._lock:
            if self.db_path is not None:
                self._conn.execute("PRAGMA journal_mode=WAL")
            configure_semantic_schema(self._conn)

    @property
    def backend_name(self) -> str:
        _, name = resolve_embed_fn(
            self._embed_fn,
            use_fastembed=self._use_fastembed,
            model_name=self._model_name,
        )
        return name

    def upsert(self, doc: SemanticDocument) -> None:
        with self._lock:
            upsert_semantic_row(
                self._conn,
                doc,
                embed_fn=self._embed_fn,
                use_fastembed=self._use_fastembed,
                model_name=self._model_name,
            )

    def delete(self, doc_id: str) -> None:
        with self._lock:
            delete_semantic_row(self._conn, doc_id)

    def replace_all(self, docs: Sequence[SemanticDocument]) -> None:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                replace_semantic_rows(
                    self._conn,
                    docs,
                    embed_fn=self._embed_fn,
                    use_fastembed=self._use_fastembed,
                    model_name=self._model_name,
                )
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def search(
        self,
        query: str,
        *,
        category: str | None = None,
        limit: int = 20,
        min_tfidf: float = DEFAULT_MIN_TFIDF_SIMILARITY,
        min_dense: float = DEFAULT_MIN_DENSE_SIMILARITY,
    ) -> list[SemanticHit]:
        with self._lock:
            return search_semantic_rows(
                self._conn,
                query,
                category=category,
                limit=limit,
                min_tfidf=min_tfidf,
                min_dense=min_dense,
                embed_fn=self._embed_fn,
                use_fastembed=self._use_fastembed,
                model_name=self._model_name,
            )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> LocalSemanticIndex:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

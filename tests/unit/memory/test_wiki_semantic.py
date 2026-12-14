"""Unit tests for the local fail-open SQLite hybrid semantic wiki index."""

from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

from dodaios.docs.schema import Doc, DocFrontmatter
from dodaios.docs.search import DocSearch
from dodaios.memory import wiki_semantic as ws
from dodaios.memory.wiki_semantic import (
    LocalSemanticIndex,
    SemanticDocument,
    fuse_hybrid_rankings,
    tfidf_cosine_similarity,
)
from dodaios.society.runtime import SocietyRuntime


def _doc(
    slug: str,
    title: str,
    body: str,
    *,
    diataxis: str = "explanation",
    tags: list[str] | None = None,
) -> Doc:
    fm = DocFrontmatter(
        title=title,
        slug=slug,
        diataxis=diataxis,
        phase="5",
        tags=tags or [],
    )
    return Doc(path=Path("docs") / f"{slug}.md", frontmatter=fm, body=body)


def test_pure_python_tfidf_ngram_semantic_index_basic(tmp_path: Path) -> None:
    with LocalSemanticIndex(tmp_path / "sem.sqlite", use_fastembed=False) as idx:
        assert idx.backend_name == "tfidf-ngram"
        idx.upsert(
            SemanticDocument(
                doc_id="deploy-guide",
                title="Deploying to Production",
                text="Steps for deploying containerised services behind a reverse proxy.",
                category="howto",
                tags="deployment docker",
            )
        )
        idx.upsert(
            SemanticDocument(
                doc_id="coffee-notes",
                title="Café Espresso Notes",
                text="Grind beans finely and brew at 9 bars of pressure.",
                category="reference",
            )
        )

        # Inflected / morphological query matches without exact FTS word equality.
        hits = idx.search("production deployment containers")
        assert hits
        assert hits[0].doc_id == "deploy-guide"
        assert hits[0].backend == "tfidf-ngram"

        # Diacritic folding works transparently.
        accent_hits = idx.search("cafe espresso")
        assert accent_hits and accent_hits[0].doc_id == "coffee-notes"

        # Category filter isolates results.
        assert idx.search("cafe espresso", category="howto") == []

        # Completely unrelated query stays below threshold.
        assert idx.search("quantum entanglement quarks") == []

        # Delete removes the document cleanly.
        idx.delete("coffee-notes")
        assert idx.search("cafe espresso") == []


def test_replace_all_and_corrupted_rows_fail_open(tmp_path: Path) -> None:
    db_path = tmp_path / "corrupt.sqlite"
    with LocalSemanticIndex(db_path, use_fastembed=False) as idx:
        idx.replace_all(
            [
                SemanticDocument(
                    doc_id="good",
                    title="Firewall Rules",
                    text="Configure inbound firewall rules for port forwarding.",
                    category="howto",
                ),
                SemanticDocument(
                    doc_id="broken",
                    title="Broken Row",
                    text="Placeholder text",
                    category="howto",
                ),
            ]
        )
        # Corrupt one row's JSON and dense blob directly in SQLite.
        idx._conn.execute(
            "UPDATE semantic_docs SET tfidf_json = '{not-json', "
            "dense_blob = X'0102', dense_dim = 4 WHERE doc_id = 'broken'"
        )
        hits = idx.search("firewall forwarding")
        assert [h.doc_id for h in hits] == ["good"]

        # Drop table completely -> fails open with [] instead of raising.
        idx._conn.execute("DROP TABLE semantic_docs")
        assert idx.search("firewall forwarding") == []


def test_transparent_fastembed_upgrade_and_fail_open_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws.reset_fastembed_cache()
    # Synthetic dense space where "automobile" and "vehicle" share a vector even
    # though they share zero lexical tokens or character n-grams.
    vectors = {
        "car-doc": [1.0, 0.0, 0.0],
        "boat-doc": [0.0, 1.0, 0.0],
    }

    class FakeTextEmbedding:
        def __init__(self, model_name: str) -> None:
            self.model_name = model_name

        def embed(self, texts: list[str]):
            for text in texts:
                low = text.lower()
                if "automobile" in low or "vehicle" in low:
                    yield vectors["car-doc"]
                elif "sailboat" in low or "maritime" in low:
                    yield vectors["boat-doc"]
                else:
                    yield [0.0, 0.0, 1.0]

    fake_mod = types.ModuleType("fastembed")
    fake_mod.TextEmbedding = FakeTextEmbedding  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "fastembed", fake_mod)
    try:
        with LocalSemanticIndex(None, use_fastembed=True) as idx:
            assert idx.backend_name == "fastembed"
            idx.upsert(
                SemanticDocument(
                    doc_id="car-doc",
                    title="Automobile Maintenance",
                    text="Oil change intervals and tire rotation.",
                )
            )
            idx.upsert(
                SemanticDocument(
                    doc_id="boat-doc",
                    title="Sailboat Rigging",
                    text="Halyard tension and jib sheets.",
                )
            )
            # Zero lexical overlap with "Automobile Maintenance", yet dense cosine matches!
            hits = idx.search("vehicle")
            assert hits
            assert hits[0].doc_id == "car-doc"
            assert hits[0].backend == "fastembed"
    finally:
        ws.reset_fastembed_cache()

    # If a dense embedder raises at runtime, index fails open to TF-IDF.
    def broken_embedder(_texts):
        raise RuntimeError("onnx runtime fault")

    with LocalSemanticIndex(None, embed_fn=broken_embedder) as idx:
        idx.upsert(
            SemanticDocument(
                doc_id="fallback",
                title="Backup Strategy",
                text="Automated nightly snapshot backups for SQLite vaults.",
            )
        )
        hits = idx.search("snapshot backup vault")
        assert hits
        assert hits[0].doc_id == "fallback"
        assert hits[0].backend == "tfidf-ngram"


def test_doc_search_hybrid_retrieval_and_fail_open(tmp_path: Path) -> None:
    search = DocSearch(tmp_path / "docs.sqlite", use_fastembed=False)
    try:
        search.replace_all(
            [
                _doc(
                    "deploy-runbook",
                    "Deploying Services",
                    "Guide for deploying background workers and restarting daemons safely.",
                    diataxis="howto",
                ),
                _doc(
                    "voice-setup",
                    "Voice Pipeline Setup",
                    "Microphone calibration and wake word detection configuration.",
                    diataxis="howto",
                ),
            ]
        )

        # FTS5 exact match for "deployments" fails because the doc says "deploying",
        # yet hybrid semantic search recovers the document cleanly.
        results = search.query("deployments restarting")
        assert results
        assert results[0].slug == "deploy-runbook"

        # Lexical FTS5 match still preserves <mark> snippets and ranks accurately.
        lex_results = search.query("Microphone calibration")
        assert lex_results
        assert lex_results[0].slug == "voice-setup"
        assert "<mark>" in lex_results[0].snippet

        # Dropping semantic_docs fails open seamlessly to pure FTS5 lexical search.
        search._conn.execute("DROP TABLE semantic_docs")
        fail_open = search.query("Microphone calibration")
        assert len(fail_open) == 1
        assert fail_open[0].slug == "voice-setup"
        assert "<mark>" in fail_open[0].snippet
    finally:
        search.close()


def test_fuse_hybrid_rankings_promotes_consensus_hits() -> None:
    sem_hits = [
        ws.SemanticHit("doc-b", "B", "", "", "", 0.92, "tfidf-ngram"),
        ws.SemanticHit("doc-a", "A", "", "", "", 0.85, "tfidf-ngram"),
        ws.SemanticHit("doc-c", "C", "", "", "", 0.70, "tfidf-ngram"),
    ]
    fused = fuse_hybrid_rankings(["doc-a", "doc-b"], sem_hits)
    ids = [doc_id for doc_id, _ in fused]
    assert set(ids) == {"doc-a", "doc-b", "doc-c"}
    # Consensus docs (in both lexical and semantic) beat semantic-only doc-c.
    assert ids.index("doc-a") < ids.index("doc-c")
    assert ids.index("doc-b") < ids.index("doc-c")

    # lexical_only_ids prevents semantic-only candidates from entering phrase queries.
    restricted = fuse_hybrid_rankings(["doc-a"], sem_hits, lexical_only_ids=True)
    assert [doc_id for doc_id, _ in restricted] == ["doc-a"]


@pytest.mark.asyncio
async def test_society_memory_recall_hybrid_and_isolated(tmp_path: Path) -> None:
    assert tfidf_cosine_similarity("deployments", "Deploying cluster nodes") > 0.22
    runtime = SocietyRuntime(tmp_path / "society", seed_starter_team=False)
    await runtime.ensure_started()
    try:
        await runtime.roster.create(name="Scout")
        await runtime.roster.create(name="Archivist")
        scout = await runtime.roster.get("scout")
        archivist = await runtime.roster.get("archivist")
        vault = tmp_path / "vault"
        await runtime.memory.note(
            scout,
            "Deploying Clusters",
            "Deploying container clusters on Falkenstein nodes.",
            root=vault,
        )
        await runtime.memory.note(
            archivist,
            "Deployment Secrets",
            "Private archivist deployment notes.",
            root=vault,
        )
        # "deployment" does not match exact token "deploying", yet hybrid recall finds Scout's note.
        hits = await runtime.memory.recall(scout, "deployment", root=vault)
        assert len(hits) == 1
        assert hits[0].scope == "own"
        assert hits[0].path.startswith("society/scout/")
    finally:
        await runtime.close()

"""Tests for wake-word accent normalization, strict-mode guard, and recall shutdown."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from dodaios.core.wake_constants import (
    normalize_phrase,
    normalize_phrase_for_match,
    phrase_core_for_match,
    strip_diacritics,
)
from dodaios.memory import recall as recall_mod
from dodaios.memory.recall import RecallStore
from dodaios.speech.pipeline import SpeechPipeline
from dodaios.speech.wake_phrase import (
    _canonical_keyword,
    compile_wake_matcher,
    strict_wake_match,
)


def test_diacritic_normalization_preserves_and_folds_multilingual_names() -> None:
    assert strip_diacritics("Darío") == "Dario"
    assert strip_diacritics("Inês") == "Ines"
    assert strip_diacritics("Sexta-Feira") == "Sexta-Feira"
    assert strip_diacritics("Straße") == "Strasse"  # i18n-allow

    assert normalize_phrase("Hey Darío") == ["hey", "darío"]
    assert normalize_phrase("Hey Inês") == ["hey", "inês"]
    assert normalize_phrase("Sexta-Feira") == ["sexta", "feira"]

    assert normalize_phrase_for_match("Hey Darío") == ["hey", "dario"]
    assert normalize_phrase_for_match("Hey Inês") == ["hey", "ines"]
    assert phrase_core_for_match("Hey Darío") == ["dario"]
    assert _canonical_keyword("Hey Darío") == "dario"
    assert _canonical_keyword("Hey Inês") == "ines"
    assert _canonical_keyword("Hey Sexta-Feira") == "sexta_feira"


def test_accented_wake_names_match_accented_and_ascii_transcripts() -> None:
    for phrase, transcripts in (
        ("Hey Darío", ("Hey Darío", "hey dario", "Hallo Darío, tudo bem")),
        ("Hey Inês", ("Hey Inês", "hey ines", "ok inês")),
        ("Sexta-Feira", ("Sexta-Feira", "sexta feira", "hey sexta-feira")),
    ):
        matcher = compile_wake_matcher(phrase, strict=True)
        for text in transcripts:
            assert matcher.search(text) is not None, (phrase, text)


def test_strict_mode_rejects_fuzzy_near_misses_and_substring_false_activations() -> None:
    dario = compile_wake_matcher("Hey Darío", strict=True)
    assert dario.search("hey dario") is not None
    assert dario.search("hey mario") is None
    assert dario.search("hey diario") is None
    assert dario.search("dario") is None  # bare core rejected for prefixed phrase
    assert dario.search("hey calendario") is None

    ines = compile_wake_matcher("Inês", strict=True)
    assert ines.search("Inês") is not None
    assert ines.search("ines") is not None
    assert ines.search("inesperado") is None
    assert ines.search("vines") is None

    sexta = compile_wake_matcher("Sexta-Feira", strict=True)
    assert sexta.search("sexta feira") is not None
    assert sexta.search("sextafeirinha") is None
    assert sexta.search("sexta") is None


def test_strict_wake_match_require_leading_rejects_mid_sentence_chatter() -> None:
    assert (
        strict_wake_match("Hey Darío", "Hey Dario, que horas são?", require_leading=True)
        == "hey dario"
    )
    assert strict_wake_match(
        "Hey Darío",
        "I told my friend hey dario yesterday",
        require_leading=True,
    ) is None
    assert strict_wake_match("Hey Darío", "I told my friend hey dario yesterday") == "hey dario"
    assert strict_wake_match("", "hey dario") is None
    assert strict_wake_match("Hey Darío", "") is None


@pytest.mark.asyncio
async def test_recall_store_failed_open_cleans_up_connection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _boom(_conn: object) -> None:
        raise RuntimeError("migration failed")

    monkeypatch.setattr(recall_mod, "run_migrations", _boom)
    store = RecallStore(tmp_path / "broken.db")
    with pytest.raises(RuntimeError, match="migration failed"):
        await store.open()
    assert store._conn is None
    assert store not in recall_mod._OPEN_STORES


@pytest.mark.asyncio
async def test_pipeline_aclose_closes_brain_and_open_recall_stores(
    tmp_path: Path,
) -> None:
    store = RecallStore(tmp_path / "pipeline_shutdown.db")
    await store.open()
    assert store._conn is not None

    brain_closed = False

    class _FakeBrain:
        async def aclose(self) -> None:
            nonlocal brain_closed
            brain_closed = True

    pipe = SpeechPipeline.__new__(SpeechPipeline)
    pipe._brain = _FakeBrain()

    await pipe.aclose()
    assert brain_closed is True
    assert store._conn is None


@pytest.mark.asyncio
async def test_pipeline_close_recall_stores_is_bounded_on_hung_brain() -> None:
    class _HungBrain:
        async def aclose(self) -> None:
            await asyncio.sleep(30.0)

    pipe = SpeechPipeline.__new__(SpeechPipeline)
    pipe._brain = _HungBrain()

    # Must return promptly rather than hanging shutdown.
    closed = await pipe._close_recall_stores(timeout_s=0.05)
    assert isinstance(closed, int)

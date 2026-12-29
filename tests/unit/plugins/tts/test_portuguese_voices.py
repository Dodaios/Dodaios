"""A European Portuguese turn ("pt" / "pt-PT") speaks with a Portuguese voice.

Every TTS family that picks a voice or a language code per reply language must
map ``pt`` to a Portuguese voice instead of falling through to the German or
English default. No network: voice resolution and payload normalisation are
pure, and the factory test only needs a fake credential lookup.
"""
from __future__ import annotations

import pytest

import dodaios.core.config as cfg
import dodaios.plugins.tts as tts_pkg
from dodaios.core.config import TTSConfig
from dodaios.plugins.tts import curated_catalog as cc
from dodaios.plugins.tts.gemini_flash_tts import _sapi5_voice_preferences


def _keys(*env_names: str):
    have = set(env_names)

    def fake(candidates: tuple[tuple[str, str], ...]) -> str | None:
        for _keyring, env in candidates:
            if env in have:
                return "KEY"
        return None

    return fake


# ---- Inworld ---------------------------------------------------------------








# ---- Cartesia --------------------------------------------------------------






# ---- Grok + SAPI5 ----------------------------------------------------------




@pytest.mark.parametrize(
    ("code", "first"),
    [("pt-PT", "Portugal"), ("pt", "Portugal"), ("es-ES", "Spain"), ("de-DE", "German")],
)
def test_sapi5_prefers_the_regional_voice(code: str, first: str) -> None:
    prefs = _sapi5_voice_preferences(code)
    assert prefs[0] == first
    assert prefs[-1] == "English"


def test_sapi5_unknown_language_uses_english() -> None:
    assert _sapi5_voice_preferences(None) == ("English",)


# ---- Curated catalog -------------------------------------------------------


@pytest.mark.parametrize(
    ("family", "model_id"),
    [
        ("inworld", "inworld-tts-2"),
        ("cartesia", "sonic-3.5"),
        ("gemini-flash-tts", "gemini-3.1-flash-tts-preview"),
        ("elevenlabs", "eleven_flash_v2_5"),
        ("grok-voice", "grok-voice-tts-1.0"),
    ],
)
def test_documented_portuguese_models_list_pt(family: str, model_id: str) -> None:
    models = cc.allowed_models(family=family, language="pt-PT")
    assert any(m.model_id == model_id for m in models)


def test_inworld_curates_a_european_portuguese_voice() -> None:
    pt = cc.allowed_voices("inworld", "inworld-tts-2", language="pt")
    assert any(v.id == "Leonor" and v.language == "pt" for v in pt)
    assert cc.voice_gender("Leonor") == cc.FEMININE
    assert cc.voice_gender("Heitor") == cc.MASCULINE


# ---- Piper (local) ---------------------------------------------------------


def test_piper_ships_a_european_portuguese_default_voice() -> None:
    from dodaios.speech.local_models import PIPER_DEFAULT_VOICES, SHERPA_BUNDLES

    bundle = SHERPA_BUNDLES["vits-piper-pt_PT-tugao-medium"]
    assert bundle.language == "pt"
    assert bundle.required_files[0] == "pt_PT-tugao-medium.onnx"
    assert bundle.archive_url is not None
    assert bundle.archive_url.endswith("/vits-piper-pt_PT-tugao-medium.tar.bz2")
    assert "vits-piper-pt_PT-tugao-medium" in PIPER_DEFAULT_VOICES


def test_piper_download_size_covers_every_default_voice() -> None:
    """Five ~67 MB voices (de/en/es/pt/fr): the card and the docs say 340 MB."""
    from pathlib import Path

    from dodaios.speech.local_models import PIPER_DEFAULT_VOICES, get_local_provider

    entry = get_local_provider("piper-local")
    assert entry is not None
    assert entry.bundles == PIPER_DEFAULT_VOICES
    assert len(PIPER_DEFAULT_VOICES) == 5
    assert entry.download_size == "about 340 MB"
    doc = (
        Path(__file__).resolve().parents[4]
        / "docs/product/personalize-and-connect/languages-and-voices.md"
    )
    assert "downloads about 340 MB" in doc.read_text(encoding="utf-8")


def test_piper_voice_is_on_the_writer_allowlist_and_picker() -> None:
    from dodaios.brain.model_catalog import TTS_CATALOG
    from dodaios.core.config_writer import _VOICES_FOR_PROVIDER

    assert "vits-piper-pt_PT-tugao-medium" in _VOICES_FOR_PROVIDER["piper-local"]
    _field, models = TTS_CATALOG["piper-local"]
    assert any(m.id == "vits-piper-pt_PT-tugao-medium" for m in models)

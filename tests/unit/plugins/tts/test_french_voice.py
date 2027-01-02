"""A French turn speaks with the French Piper voice, not with the English one (#2010)."""
from __future__ import annotations

import pytest

from dodaios.speech import local_models

_SIWIS = "vits-piper-fr_FR-siwis-medium"


def test_the_french_voice_is_downloaded_listed_and_accepted() -> None:
    from dodaios.brain.model_catalog import TTS_CATALOG
    from dodaios.core.config_writer import _VOICES_FOR_PROVIDER

    entry = local_models.get_local_provider("piper-local")
    assert entry is not None
    assert _SIWIS in entry.bundles
    assert _SIWIS in {model.id for model in TTS_CATALOG["piper-local"][1]}
    assert _SIWIS in _VOICES_FOR_PROVIDER["piper-local"]


def test_every_catalogued_piper_voice_is_listed_and_accepted() -> None:
    # Three lists name the voices; French was in the first one only.
    from dodaios.brain.model_catalog import TTS_CATALOG
    from dodaios.core.config_writer import _VOICES_FOR_PROVIDER

    voices = {mid for mid, bundle in local_models.SHERPA_BUNDLES.items() if bundle.language}
    assert {model.id for model in TTS_CATALOG["piper-local"][1]} == voices
    assert _VOICES_FOR_PROVIDER["piper-local"] == voices


def test_the_download_covers_every_reply_language_with_a_voice() -> None:
    # A reply language may have no Piper voice at all; one that has a voice must ship it.
    from dodaios.i18n.locales import REPLY_LANGUAGE_CHOICES

    spoken = {
        local_models.SHERPA_BUNDLES[mid].language for mid in local_models.PIPER_DEFAULT_VOICES
    }
    voiced = {bundle.language for bundle in local_models.SHERPA_BUNDLES.values()}
    assert "fr" in spoken
    assert spoken == set(REPLY_LANGUAGE_CHOICES) & voiced


@pytest.mark.parametrize("profile", ["masculine", "feminine"])
def test_a_french_turn_picks_the_french_voice(
    monkeypatch: pytest.MonkeyPatch, profile: str
) -> None:
    from dodaios.plugins.tts.piper_local import PiperLocalTTS

    monkeypatch.setattr(local_models, "bundle_present", lambda _mid: True)
    tts = PiperLocalTTS(gender=profile)
    assert tts._resolve_voice(None, "fr-FR") == _SIWIS
    assert tts._resolve_voice(None, "en-US") != _SIWIS

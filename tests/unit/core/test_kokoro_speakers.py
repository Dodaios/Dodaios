"""Guards for the one Kokoro speaker table (``dodaios/core/kokoro_speakers.py``).

Three readers share it: the Kokoro TTS plugin (speaker number per generation),
the voice picker and the config writer's voice allowlist. A wrong speaker
number does not fail anywhere, it speaks with somebody else's voice, so the
numbers are pinned here against the model's own ``speaker2id`` metadata.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from dodaios.brain.model_catalog import TTS_CATALOG
from dodaios.core import config_writer, kokoro_speakers
from dodaios.core.kokoro_speakers import (
    KOKORO_DEFAULT_SPEAKER,
    KOKORO_SPEAKERS,
    KOKORO_TTS_DEFAULTS,
    KOKORO_VOICE_IDS,
    KokoroSpeaker,
)
from dodaios.plugins.tts import kokoro_local

#: ``speaker2id`` of Kokoro-82M v1.0 (``model.onnx`` metadata), English speakers.
_UPSTREAM_SPEAKER2ID = {
    "af_bella": 2,
    "af_heart": 3,
    "af_nicole": 6,
    "af_sarah": 9,
    "am_adam": 11,
    "am_eric": 13,
    "am_michael": 16,
    "am_onyx": 17,
    "bf_alice": 20,
    "bf_emma": 21,
    "bf_isabella": 22,
    "bf_lily": 23,
    "bm_daniel": 24,
    "bm_fable": 25,
    "bm_george": 26,
    "bm_lewis": 27,
}

_ACCENT_BY_PREFIX = {"a": "us", "b": "gb"}
_GENDER_BY_PREFIX = {"m": "masculine", "f": "feminine"}
_ACCENT_WORDS = {"us": "American English", "gb": "British English"}


def test_speaker_numbers_match_the_model_metadata() -> None:
    assert {name: s.speaker_id for name, s in KOKORO_SPEAKERS.items()} == _UPSTREAM_SPEAKER2ID


def test_speaker_numbers_are_unique() -> None:
    ids = [s.speaker_id for s in KOKORO_SPEAKERS.values()]
    assert len(ids) == len(set(ids))


@pytest.mark.parametrize("name", sorted(KOKORO_SPEAKERS))
def test_name_prefix_agrees_with_accent_and_gender(name: str) -> None:
    """``bm_`` is British masculine, ``af_`` American feminine: the plugin picks
    the lexicon and eSpeak voice from ``accent``, so a mismatch reads the
    speaker with the wrong pronunciation."""
    speaker = KOKORO_SPEAKERS[name]
    accent_prefix, gender_prefix, sep = name[0], name[1], name[2]
    assert sep == "_"
    assert speaker.accent == _ACCENT_BY_PREFIX[accent_prefix]
    assert speaker.gender == _GENDER_BY_PREFIX[gender_prefix]


@pytest.mark.parametrize("name", sorted(KOKORO_SPEAKERS))
def test_label_names_the_speaker_accent_and_gender(name: str) -> None:
    speaker = KOKORO_SPEAKERS[name]
    given_name = name.split("_", 1)[1].capitalize()
    assert speaker.label == f"{given_name} — {_ACCENT_WORDS[speaker.accent]}, {speaker.gender}"


def test_every_accent_has_a_lexicon_in_the_plugin() -> None:
    accents = {s.accent for s in KOKORO_SPEAKERS.values()}
    assert accents <= set(kokoro_local._ACCENTS)


def test_default_speaker_is_in_the_table() -> None:
    assert KOKORO_DEFAULT_SPEAKER in KOKORO_SPEAKERS


def test_speaker_is_immutable() -> None:
    speaker = KOKORO_SPEAKERS[KOKORO_DEFAULT_SPEAKER]
    with pytest.raises(dataclasses.FrozenInstanceError):
        speaker.speaker_id = 0  # type: ignore[misc]
    assert not hasattr(speaker, "__dict__")


def test_voice_ids_are_the_table_keys() -> None:
    assert isinstance(KOKORO_VOICE_IDS, frozenset)
    assert KOKORO_VOICE_IDS == set(KOKORO_SPEAKERS)


def test_tts_defaults_pick_the_default_speaker_for_both_languages() -> None:
    assert KOKORO_TTS_DEFAULTS == {
        "model": "",
        "voice_de": KOKORO_DEFAULT_SPEAKER,
        "voice_en": KOKORO_DEFAULT_SPEAKER,
        "language_code": "auto",
    }


def test_public_names_are_exported() -> None:
    assert set(kokoro_speakers.__all__) == {
        "KOKORO_DEFAULT_SPEAKER",
        "KOKORO_SPEAKERS",
        "KOKORO_TTS_DEFAULTS",
        "KOKORO_VOICE_IDS",
        "KokoroSpeaker",
    }
    assert all(hasattr(kokoro_speakers, n) for n in kokoro_speakers.__all__)
    assert KokoroSpeaker is type(KOKORO_SPEAKERS[KOKORO_DEFAULT_SPEAKER])


# --- the three readers see the same table ------------------------------------


def test_plugin_reads_the_shared_table() -> None:
    assert kokoro_local.KOKORO_VOICES is KOKORO_SPEAKERS
    assert kokoro_local.DEFAULT_VOICE == KOKORO_DEFAULT_SPEAKER


@pytest.mark.parametrize("requested", [None, "", "  ", "Charon", "BM_GEORGE"])
def test_plugin_falls_back_to_the_default_speaker(requested: str | None) -> None:
    assert kokoro_local.resolve_voice(requested) == KOKORO_DEFAULT_SPEAKER


def test_plugin_keeps_a_known_speaker() -> None:
    assert kokoro_local.resolve_voice(" af_heart ") == "af_heart"


def test_picker_lists_every_speaker_with_its_label() -> None:
    selects, models = TTS_CATALOG["kokoro-local"]
    assert selects == "voice"
    assert [(m.id, m.label) for m in models] == [
        (name, s.label) for name, s in KOKORO_SPEAKERS.items()
    ]


def test_config_writer_uses_the_shared_allowlist_and_a_copy_of_the_defaults() -> None:
    assert config_writer._VOICES_FOR_PROVIDER["kokoro-local"] is KOKORO_VOICE_IDS
    writer_defaults = config_writer._TTS_DEFAULTS["kokoro-local"]
    assert writer_defaults == KOKORO_TTS_DEFAULTS
    assert writer_defaults is not KOKORO_TTS_DEFAULTS


@pytest.fixture
def _no_drift_sync(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the provider switch on the temp TOML; the drift-sync layers would
    touch the live config-soll.json and environment."""  # i18n-allow
    monkeypatch.setattr(
        config_writer,
        "_sync_tts_provider_drift_soll",  # i18n-allow
        lambda _: None,
    )


def _tts_toml(tmp_path: Path, voice: str) -> Path:
    p = tmp_path / "jarvis.toml"
    p.write_text(
        f'[tts]\nprovider = "gemini-flash-tts"\nvoice_de = "{voice}"\nvoice_en = "{voice}"\n',
        encoding="utf-8",
    )
    return p


@pytest.mark.usefixtures("_no_drift_sync")
def test_switch_to_kokoro_replaces_a_foreign_voice_with_the_default(tmp_path: Path) -> None:
    p = _tts_toml(tmp_path, "Charon")
    config_writer.set_tts_provider("kokoro-local", path=p)
    body = p.read_text(encoding="utf-8")
    assert f'voice_de = "{KOKORO_DEFAULT_SPEAKER}"' in body
    assert f'voice_en = "{KOKORO_DEFAULT_SPEAKER}"' in body


@pytest.mark.usefixtures("_no_drift_sync")
def test_switch_to_kokoro_keeps_a_chosen_speaker(tmp_path: Path) -> None:
    p = _tts_toml(tmp_path, "bf_emma")
    config_writer.set_tts_provider("kokoro-local", path=p)
    body = p.read_text(encoding="utf-8")
    assert 'voice_de = "bf_emma"' in body
    assert 'voice_en = "bf_emma"' in body

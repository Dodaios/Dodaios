"""The bundled one-word detector serves the word "Dodaios" and nothing else."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from dodaios.plugins.wake.dodaios_provider import DodaiosWakeProvider
from dodaios.speech import wake_phrase
from dodaios.speech.pipeline import SpeechPipeline


def _plan(phrase: str, engine: str = "auto") -> wake_phrase.WakeWordPlan:
    return wake_phrase.resolve_wake_plan(
        SimpleNamespace(phrase=phrase, engine=engine, custom_model_path=""),
        local_whisper_available=True,
        vosk_available=False,
    )


@pytest.mark.parametrize("phrase", ["Dodaios", " dodaios! "])
def test_auto_picks_the_bundled_detector_for_its_own_word(phrase: str) -> None:
    plan = _plan(phrase)
    assert plan.engine == "dodaios"
    assert plan.wake_available and not plan.degraded and not plan.verify_prefix


@pytest.mark.parametrize("phrase", ["Nelson", "Hey Dodaios", "Dodaios Nelson", ""])
def test_auto_keeps_every_other_phrase_on_the_generic_engines(phrase: str) -> None:
    assert _plan(phrase).engine != "dodaios"


def test_forcing_it_accepts_a_prefix_but_never_another_word() -> None:
    assert _plan("Hey Dodaios", "dodaios").engine == "dodaios"
    assert _plan("Nelson", "dodaios").engine == "stt_match"


def test_a_damaged_model_falls_back_to_the_generic_engines(monkeypatch) -> None:
    monkeypatch.setattr(wake_phrase, "wake_model_verified", lambda: False)
    assert _plan("Dodaios").engine == "stt_match"


def test_pipeline_arms_the_detector_at_start_and_on_a_live_switch() -> None:
    booted = SpeechPipeline(tts=SimpleNamespace(), wake_plan=_plan("Dodaios"))
    assert isinstance(booted._wake, DodaiosWakeProvider)

    switched = SpeechPipeline(tts=SimpleNamespace())
    assert not isinstance(switched._wake, DodaiosWakeProvider)
    switched.set_wake_plan(_plan("Dodaios"))
    assert isinstance(switched._wake, DodaiosWakeProvider)
    assert switched._openwakeword_enabled
    assert not switched._whisper_wake_enabled

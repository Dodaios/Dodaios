"""One BCP-47 map for the whole speech pipeline.

The de/en/es → BCP-47 mapping was hand-copied at four call sites, one of which
(the task-ack prerender) silently dropped ``es`` — so a Spanish turn there got
no language pin and the multilingual TTS could code-switch. ``_bcp47`` is the
single source; every site routes through it.
"""
from __future__ import annotations

from dodaios.speech.pipeline import SpeechPipeline


def test_bcp47_covers_all_three_locales() -> None:
    assert SpeechPipeline._bcp47("de") == "de-DE"
    assert SpeechPipeline._bcp47("en") == "en-US"
    assert SpeechPipeline._bcp47("es") == "es-ES"


def test_bcp47_is_case_insensitive() -> None:
    assert SpeechPipeline._bcp47("DE") == "de-DE"


def test_bcp47_unknown_returns_none() -> None:
    assert SpeechPipeline._bcp47("xx") is None
    assert SpeechPipeline._bcp47(None) is None
    assert SpeechPipeline._bcp47("") is None


def test_a_fixed_english_phrase_in_a_french_conversation_keeps_the_english_voice() -> None:
    # French has no translated phrases: "Let me pull the latest on that." was
    # read with the voice of the other language (#2010).
    voice = SpeechPipeline._voice_bcp47
    assert voice("fr", "Let me pull the latest on that.") == "en-US"
    assert voice("fr", "Il fait beau à Nantes aujourd'hui.") == "fr-FR"
    assert voice("fr", "Nantes") == "fr-FR"
    # A language with its own phrases is never overruled by the text.
    assert voice("de", "Let me pull the latest on that.") == "de-DE"
    assert voice(None, "Let me pull the latest on that.") is None

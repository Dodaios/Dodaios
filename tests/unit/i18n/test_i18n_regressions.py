"""Cross-subsystem i18n regression tests for the Dodaios audit fixes."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest


def test_spawn_announcement_never_maps_french_or_estonian_to_spanish() -> None:
    from dodaios.brain.ack_brain.spawn_announcement import _resolve_language

    assert _resolve_language("fr", "Bonjour") == "en"
    assert _resolve_language("fr-FR", "Bonjour") == "en"
    assert _resolve_language("estonian", "Tere") == "en"
    assert _resolve_language("es-ES", "Hola") == "es"
    assert _resolve_language("pt-PT", "Olá") == "pt"  # i18n-allow


def test_number_speller_norm_lang_rejects_estonian_prefix_collision() -> None:
    from dodaios.voice.number_speller import _norm_lang

    assert _norm_lang("estonian") == "estonian"
    assert _norm_lang("es-ES") == "es"
    assert _norm_lang("pt_PT") == "pt"
    assert _norm_lang("de-DE") == "de"


def test_tts_plugins_strip_auto_language_sentinel() -> None:
    from dodaios.plugins.tts.gemini_flash_tts import GeminiFlashTTS
    from dodaios.plugins.tts.piper_local import PiperLocalTTS

    gemini = GeminiFlashTTS()
    cfg_auto = gemini._build_config("Charon", language_code="auto")
    assert cfg_auto.speech_config.language_code is None
    cfg_unknown = gemini._build_config("Charon", language_code="unknown")
    assert cfg_unknown.speech_config.language_code is None
    cfg_pt = gemini._build_config("Charon", language_code="pt-PT")
    assert cfg_pt.speech_config.language_code == "pt-PT"

    piper = PiperLocalTTS()
    assert piper._resolve_voice(None, "auto") == piper._resolve_voice(None, None)
    assert piper._resolve_voice(None, "de_DE") == piper._resolve_voice(None, "de-DE")


def test_dictation_cleanup_preserves_portuguese_preposition_em() -> None:
    from dodaios.dictation.cleanup import FILLER_WORDS

    assert "em" not in FILLER_WORDS["de"]
    assert "em" not in FILLER_WORDS["es"]
    assert "em" not in FILLER_WORDS["pt"]


def test_dictation_take_normalizes_whisper_language_names() -> None:
    from dodaios.dictation.take import _language_tag

    assert _language_tag("German") == "de"
    assert _language_tag("Portuguese") == "pt"
    assert _language_tag("French") == "fr"
    assert _language_tag("pt-PT") == "pt"


def test_notify_when_spanish_por_la_manana_stays_today() -> None:
    from dodaios.notify.when import parse_when

    tz = ZoneInfo("Europe/Madrid")
    now = datetime(2026, 6, 15, 7, 0, tzinfo=tz)
    parsed = parse_when("hoy por la mañana", now=now)
    assert parsed is not None
    assert parsed.at.date() == now.date()
    assert parsed.at.hour == 8


def test_bootstrap_runner_does_not_match_prose_words_as_language_codes() -> None:
    from dodaios.memory.bootstrap_runner import _detect_languages

    assert _detect_languages("I like it when answers are short.") == []
    assert _detect_languages("Hablo de programación todos los días.") == []
    assert _detect_languages("de, en") == ["de", "en"]
    assert _detect_languages("English and Portuguese") == ["en", "pt"]


def test_missions_coerce_mission_language_accepts_bcp47() -> None:
    from dodaios.missions.events import coerce_mission_language

    assert coerce_mission_language("pt-PT") == "pt"
    assert coerce_mission_language("de_DE") == "de"
    assert coerce_mission_language("fr-FR") == "en"


def test_browser_commit_gate_and_consent_walls_cover_spanish_and_portuguese() -> None:
    from dodaios.society.browser.commit_gate import _DISMISS, _KINDS
    from dodaios.society.browser.consent_walls import WORDS

    kind_map = dict(_KINDS)
    assert kind_map["buy"].search("Comprar ahora")
    assert kind_map["buy"].search("Pagar agora")
    assert kind_map["close_account"].search("Eliminar mi cuenta")
    assert kind_map["close_account"].search("Apagar a minha conta")
    assert kind_map["send"].search("Enviar")
    assert kind_map["transfer"].search("Transferir")
    assert _DISMISS.search("Cancelar")
    assert _DISMISS.search("Fechar")
    assert "rechazar todo" in WORDS["strong"]
    assert "rejeitar tudo" in WORDS["strong"]


def test_workflows_seed_and_core_memory_have_no_hardcoded_german_defaults() -> None:
    from dodaios.memory.core_memory import default_core_memory
    from dodaios.workflows.seed import SEED_WORKFLOWS

    mem = default_core_memory()
    assert mem["preferences"]["language_default"] == "auto"
    assert "Deutsch" not in mem["persona"]["style"]  # i18n-allow

    for wf in SEED_WORKFLOWS:
        for step in wf.steps:
            for attr in ("prompt", "text"):
                val = str(getattr(step, attr, "") or "")
                assert "in German" not in val
                assert "Inbox leer" not in val
                assert "Dein Standup" not in val


def test_select_tests_picks_catalog_tests_for_locale_json_edits() -> None:
    from scripts.ci.select_tests import _needles

    needles = _needles("dodaios/i18n/locales/pt.json")
    assert "dodaios.i18n" in needles


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("de-DE", "de"),
        ("pt_PT", "pt"),
        ("fr-FR", "fr"),
        ("et-EE", "en"),
        (None, "en"),
    ],
)
def test_hangup_and_overlay_normalize_bcp47_and_none(raw: str | None, expected: str) -> None:
    from dodaios.dodaiosx.overlay.controller import texts_for
    from dodaios.speech.hangup import hangup_cancelled_reply, hangup_confirmation_question

    q = hangup_confirmation_question(raw)
    c = hangup_cancelled_reply(raw)
    assert q and c
    if expected == "pt":
        assert "desligar" in q
    elif expected == "de":
        assert "auflegen" in q  # i18n-allow
    elif expected == "fr":
        assert "raccrocher" in q
    else:
        assert "hang up" in q

    overlay = texts_for(raw or "")
    assert "stop" in overlay

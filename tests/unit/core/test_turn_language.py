"""Turn-language resolution (live forensic 2026-06-10 23:12, data/jarvis_desktop.log).

``[stt].language = "de"`` pins Groq Whisper to German, and Whisper echoes the
pin back in its response — so EVERY transcript was tagged ``language=german``,
even ``text="What's weather like tomorrow?"``. The pipeline trusted that tag
(``lang = transcript.language``) and drove the ack-brain, TTS voice and phrase
pickers with the wrong language.

``resolve_turn_language`` fixes this at the root: the transcribed TEXT decides
when it is clearly one language; the STT tag is only a tie-breaker for
ambiguous text (single proper nouns etc.). It also normalizes the two tag
shapes seen live — Whisper language NAMES ("german") from the cloud API vs
ISO codes ("de") from local faster-whisper — to codes, so downstream maps like
``{"de": "de-DE"}.get(lang)`` (TTS voice pin) stop silently missing.
"""
from __future__ import annotations

import pytest

from dodaios.core.turn_language import (
    DEFAULT_LOCALE,
    detect_conversation_language,
    detect_language_request,
    detect_text_language,
    normalize_any_language_tag,
    normalize_language_tag,
    resolve_conversation_language,
    resolve_output_language,
    resolve_transcript_language,
    resolve_turn_language,
    validate_output_language,
)

# ---------------------------------------------------------------------------
# Tag normalization: names ("german") and codes ("de") → codes.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    ("tag", "expected"),
    [
        ("german", "de"),
        ("German", "de"),
        ("deutsch", "de"),  # i18n-allow: language-name fixture
        ("de", "de"),
        ("de-DE", "de"),
        ("english", "en"),
        ("en", "en"),
        ("en-US", "en"),
        ("spanish", "es"),
        ("es", "es"),
        ("", "unknown"),
        (None, "unknown"),
        ("klingon", "unknown"),
    ],
)
def test_normalize_language_tag(tag: str | None, expected: str) -> None:
    assert normalize_language_tag(tag) == expected


@pytest.mark.parametrize(
    ("tag", "expected"),
    [
        ("turkish", "tr"),
        ("Turkish", "tr"),
        ("tr-TR", "tr"),
        ("tr_TR", "tr"),
        ("tur", "tr"),
        ("jpn", "ja"),
        ("english", "en"),
        ("de-AT", "de"),
        ("português", "pt"),
        ("klingon", "unknown"),
        ("", "unknown"),
        ("unknown", "unknown"),
        (None, "unknown"),
    ],
)
def test_normalize_any_language_tag(tag: str | None, expected: str) -> None:
    assert normalize_any_language_tag(tag) == expected


# ---------------------------------------------------------------------------
# Text heuristic: clear-cut utterances are decidable from text alone.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("What's weather like tomorrow?", "en"),
        (
            "Hey, what's the weather like today? Please give me an honest "
            "review and tell me what's the weather.",
            "en",
        ),
        ("Wie ist das Wetter morgen?", "de"),  # i18n-allow: German voice fixture
        ("Oeffne bitte den Browser und zeig mir die Logs", "de"),  # i18n-allow: fixture
        ("Mach das Licht an", "de"),  # i18n-allow: German voice fixture
        # The first word of a new chat: without it the reply had no language.
        ("Hallo", "de"),  # i18n-allow: German greeting fixture
        ("¿Qué tiempo hace mañana en Madrid?", "es"),
        ("Spotify.", "unknown"),
        ("", "unknown"),
        ("GitHub", "unknown"),
    ],
)
def test_detect_text_language(text: str, expected: str) -> None:
    assert detect_text_language(text) == expected


def test_umlauts_bias_german() -> None:
    # Script hint: umlauts/ß are a strong German signal even without
    # function-word overlap.
    text = "Müllabfuhr Königstraße"  # i18n-allow: German voice fixture
    assert detect_text_language(text) == "de"


# ---------------------------------------------------------------------------
# Resolution: text wins when decisive, STT tag breaks ties, default last.
# ---------------------------------------------------------------------------

def test_english_text_beats_pinned_german_stt_tag() -> None:
    """THE live bug: STT pinned to de tags English speech as 'german'."""
    assert resolve_turn_language("german", "What's weather like tomorrow?") == "en"


def test_german_text_beats_wrong_english_stt_tag() -> None:
    text = "Mach bitte das Licht im Wohnzimmer an"  # i18n-allow: German voice fixture
    assert resolve_turn_language("english", text) == "de"


def test_ambiguous_text_falls_back_to_stt_tag() -> None:
    assert resolve_turn_language("german", "Spotify.") == "de"


def test_codes_pass_through_on_ambiguous_text() -> None:
    assert resolve_turn_language("de", "ok") == "de"


def test_unknown_everything_falls_back_to_default() -> None:
    assert resolve_turn_language(None, "") == "en"
    assert resolve_turn_language("unknown", "Hmm", default="de") == "de"


# ---------------------------------------------------------------------------
# resolve_output_language: the SINGLE authoritative per-turn output language
# every spoken/written layer must consume. Precedence: explicit reply-language
# pin (de/en/es) > detected input language (text > STT tag) > default locale.
# This is the contract enforced by the "Runtime Output Language" doctrine in
# AGENTS.md (2026-06-18 forensic: a German utterance mis-transcribed as English
# made the whole chain go English because each layer re-derived language).
# ---------------------------------------------------------------------------


def test_default_locale_is_a_supported_code() -> None:
    assert DEFAULT_LOCALE in ("de", "en", "es")


def test_explicit_pin_wins_over_detected_input_language() -> None:
    # The user selected German; STT mis-transcribed German speech as clean
    # English text — the pin must override the detection (THE 2026-06-18 bug).
    assert (
        resolve_output_language("de", "english", "Mask it up.") == "de"
    )


def test_explicit_spanish_pin_wins() -> None:
    assert resolve_output_language("es", "german", "Wie ist das Wetter?") == "es"


def test_explicit_pin_is_case_and_whitespace_insensitive() -> None:
    assert resolve_output_language("  EN ", "german", "Mach das Licht an") == "en"


@pytest.mark.parametrize("pin", ["auto", "", None, "klingon"])
def test_non_pin_falls_through_to_detection(pin: str | None) -> None:
    # "auto"/empty/None/unknown are NOT a pin → mirror the detected input.
    assert resolve_output_language(pin, "english", "Mach das Licht an") == "de"
    assert resolve_output_language(pin, "german", "Turn on the lights") == "en"


def test_auto_mode_ambiguous_text_uses_stt_tag_then_default() -> None:
    # Ambiguous text, STT tag decides; no tag at all → DEFAULT_LOCALE.
    assert resolve_output_language("auto", "german", "Spotify.") == "de"
    assert resolve_output_language("auto", None, "") == DEFAULT_LOCALE


def test_default_override_respected_in_auto_mode() -> None:
    assert resolve_output_language(None, None, "", default="es") == "es"


# ---------------------------------------------------------------------------
# Conversation stickiness: a one/two-word interjection ("Now", "Stop", a lone
# loanword) must NOT flip an established conversation's language — only a
# substantive turn switches it. Natural-flow forensic 2026-06-18: a German voice
# chat said a single English "Now" and the whole turn (ack + status + readback)
# went English.
# ---------------------------------------------------------------------------


def test_thin_english_interjection_does_not_flip_german_conversation() -> None:
    # THE bug: a one-word "Now." in a running German conversation.
    assert resolve_output_language(
        "auto", "english", "Now.", conversation_language="de"
    ) == "de"


def test_thin_two_word_interjection_inherits_conversation() -> None:
    assert resolve_output_language(
        "auto", None, "Stop now", conversation_language="de"
    ) == "de"


def test_substantive_turn_switches_conversation_language() -> None:
    # A full sentence in the other language is a real switch, not an interjection.
    assert resolve_output_language(
        "auto", "german", "What is the weather like in Berlin tomorrow?",
        conversation_language="de",
    ) == "en"


def test_german_sentence_with_english_loanword_stays_german() -> None:
    # "Startup" is a content word, not a language signal — the German structure
    # words win, so a German sentence peppered with an English noun stays German.
    assert resolve_output_language(
        "auto", None, "Mach mir bitte ein Startup-Konzept",
        conversation_language="de",
    ) == "de"


def test_thin_turn_without_conversation_falls_back_to_detection() -> None:
    # No conversation established yet → a thin turn is resolved normally.
    assert resolve_output_language("auto", None, "Now.", conversation_language="") == "en"


def test_pin_still_wins_over_conversation_stickiness() -> None:
    assert resolve_output_language(
        "en", None, "Mach das Licht an", conversation_language="de"
    ) == "en"


def test_conversation_language_used_as_default_for_ambiguous_substantive() -> None:
    # A longer but signal-less turn (proper nouns) inherits the conversation
    # rather than snapping to the global default.
    assert resolve_output_language(
        "auto", None, "Spotify Netflix Berlin", conversation_language="de"
    ) == "de"


@pytest.mark.parametrize("previous", ["de", "en", "es"])
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("auf Deutsch", "de"),  # i18n-allow: spoken correction
        ("sprich Deutsch", "de"),  # i18n-allow: spoken correction
        ("Sprich bitte Deutsch", "de"),  # i18n-allow: medial politeness
        ("Antworte bitte auf Englisch", "en"),  # i18n-allow: medial politeness
        ("Sollst auf deutsch antworten.", "de"),  # i18n-allow: incident final turn
        ("Jarvis, bitte auf Deutsch!", "de"),  # i18n-allow: spoken correction
        ("Could you please reply in German?", "de"),
        ("in English", "en"),
        ("Please speak English.", "en"),
        ("Kannst du bitte auf Englisch antworten?", "en"),  # i18n-allow
        ("en español", "es"),
        ("Por favor, habla en español.", "es"),
        ("Habla por favor en inglés", "en"),
        ("Cambia a inglés", "en"),
        ("Please switch to Spanish", "es"),
    ],
)
def test_explicit_correction_overrides_stickiness_and_wrong_stt(
    previous: str, text: str, expected: str,
) -> None:
    wrong_tag = "es" if expected != "es" else "de"
    assert resolve_output_language(
        "auto", wrong_tag, text, conversation_language=previous,
    ) == expected


@pytest.mark.parametrize(
    "text",
    [
        "Do not speak Spanish", "Don't reply in German", "No hables en inglés",
        "Sprich nicht Deutsch",  # i18n-allow: negative instruction
        'Translate "in English" into Spanish', 'He said "auf Deutsch".',  # i18n-allow
        '"in English"', "`en español`", "What does speak English mean?",
        "Write a poem in Spanish", "English", "German shepherd",
        "Please explain how to speak German",
    ],
)
def test_language_mentions_are_not_explicit_corrections(text: str) -> None:
    assert detect_language_request(text) == ""


@pytest.mark.parametrize("language", ["de", "en", "es"])
@pytest.mark.parametrize("text", ["Spotify Netflix Berlin", "Álvaro García Madrid", "now now now"])
def test_weak_evidence_cannot_flip_established_language(language: str, text: str) -> None:
    for tag in ("de", "en", "es"):
        assert resolve_output_language(
            "auto", tag, text, conversation_language=language,
        ) == language


def test_language_correction_respects_explicit_ui_pin() -> None:
    assert resolve_output_language(
        "en", "es", "auf Deutsch", conversation_language="es",  # i18n-allow
    ) == "en"


# ---------------------------------------------------------------------------
# resolve_transcript_language — whose word list may DELETE tokens (2026-07-30)
# ---------------------------------------------------------------------------
#
# Stricter than resolve_turn_language on purpose: that one picks the language we
# answer IN, where a wrong guess merely sounds odd. This one picks the language
# whose filler/phonetic tables are run OVER what the user said, where a wrong
# guess removes words and reports success. So it never invents a default — an
# unplaceable tag resolves to "unknown", meaning "run no rules at all".


def test_a_wrong_provider_tag_loses_to_the_text() -> None:
    # The live shape: a cloud Whisper endpoint answering "English" for German
    # speech. Trusting the tag ran the English filler list over the sentence and
    # deleted the preposition "um" out of its middle.
    assert resolve_transcript_language(
        "English", "Kümmere dich um das Update"  # i18n-allow: fixture under test
    ) == "de"


def test_a_pinned_tag_echoed_back_loses_to_the_text() -> None:
    # `[stt].language = "de"` makes the provider echo "german" for speech in any
    # language at all (forensic 2026-06-10).
    assert resolve_transcript_language("german", "Please open the report") == "en"


def test_an_agreeing_tag_stands_as_a_code() -> None:
    assert resolve_transcript_language("German", "Mach bitte das Licht an") == "de"


def test_an_unplaceable_tag_stays_unknown_rather_than_guessing() -> None:
    # detect_text_language only knows de/en/es, so letting it overrule a French
    # tag would relabel French as whichever of the three it scored highest on and
    # then run THAT language's rules over it. "unknown" = run nothing.
    assert resolve_transcript_language("French", "Je pense que c'est bien") == "unknown"


def test_ambiguous_text_leaves_the_tag_standing() -> None:
    assert resolve_transcript_language("English", "Spotify Berlin") == "en"


def test_no_tag_at_all_is_answered_from_the_text() -> None:
    for tag in ("", None, "auto", "unknown"):
        assert resolve_transcript_language(tag, "Mach bitte das Licht an") == "de"


def test_no_text_at_all_falls_back_to_the_tag() -> None:
    assert resolve_transcript_language("German", "") == "de"
    assert resolve_transcript_language("", "") == "unknown"


# ---------------------------------------------------------------------------
# Deterministic output-language validation. The caller passes the result of
# resolve_output_language; the validator never chooses a target language.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("resolved_language", "text", "detected_language"),
    [
        (
            "de",
            "Das Wetter ist heute gut und wir sind bereit.",  # i18n-allow: German output fixture
            "de",
        ),
        ("en", "The weather is good today and we are ready.", "en"),
        ("es", "El tiempo está muy bien hoy y quiero saber más.", "es"),
        ("es", "Hoy hay información útil para mí, y está muy bien así.", "es"),
    ],
)
def test_output_language_validator_accepts_supported_languages(
    resolved_language: str,
    text: str,
    detected_language: str,
) -> None:
    result = validate_output_language(text, resolved_language=resolved_language)

    assert result.status == "match"
    assert result.detected_language == detected_language
    assert result.should_block is False


@pytest.mark.parametrize(
    ("resolved_language", "text", "detected_language"),
    [
        ("de", "Xin chào, tôi có thể giúp bạn bằng tiếng Việt.", "vi"),
        ("en", "这是一个完全错误的中文回答，需要立即阻止。", "zh"),
        ("es", "The answer is in the wrong language and should not be spoken.", "en"),
    ],
)
def test_output_language_validator_blocks_high_confidence_mismatches(
    resolved_language: str,
    text: str,
    detected_language: str,
) -> None:
    result = validate_output_language(text, resolved_language=resolved_language)

    assert result.status == "mismatch"
    assert result.detected_language == detected_language
    assert result.should_block is True


@pytest.mark.parametrize(
    "text",
    [
        "",
        "Okay.",
        "Danke.",  # i18n-allow: short German output fixture
        "HTTP 500, CPU 95%, API v2.1.",
        "OpenAI GitHub Spotify HTTP Berlin",
        "```python\nfor item in items:\n    return item\n```",
        "Use `response.status_code == 500`.",
    ],
)
def test_output_language_validator_keeps_ambiguous_content_non_blocking(
    text: str,
) -> None:
    result = validate_output_language(text, resolved_language="de")

    assert result.status == "indeterminate"
    assert result.should_block is False


def test_output_language_validator_does_not_reject_a_chinese_name() -> None:
    result = validate_output_language(
        "The Beijing office uses 北京 for its local label.",
        resolved_language="en",
    )

    assert result.should_block is False
    assert result.detected_language != "zh"


@pytest.mark.parametrize(
    "text",
    [
        "Name: 中华人民共和国",
        "中华人民共和国",
        "Label: 中华人民共和国",
        "The organization 中华人民共和国 is listed with the correct English name.",
    ],
)
def test_output_language_validator_keeps_short_han_names_non_blocking(
    text: str,
) -> None:
    result = validate_output_language(text, resolved_language="en")

    assert result.detected_language != "zh"
    assert result.should_block is False


def test_output_language_validator_still_blocks_long_han_corruption() -> None:
    result = validate_output_language(
        "这是一个完全错误的中文回答必须立即阻止不能向用户播放",
        resolved_language="en",
    )

    assert result.status == "mismatch"
    assert result.detected_language == "zh"
    assert result.should_block is True


def test_output_language_validator_does_not_reject_a_vietnamese_name() -> None:
    result = validate_output_language(
        "The meeting with Nguyễn Văn Bình is today.",
        resolved_language="en",
    )

    assert result.status == "match"
    assert result.detected_language == "en"
    assert result.should_block is False


def test_output_language_validator_does_not_misread_repeated_the_as_vietnamese() -> None:
    text = "The answer is the same as the question, and the result is clear."

    result = validate_output_language(text, resolved_language="en")

    assert result.status == "match"
    assert result.detected_language == "en"
    assert result.should_block is False


@pytest.mark.parametrize(
    "text",
    [
        "the the the the the",
        "ban ban ban ban ban",
        "bạn bạn bạn bạn bạn",
    ],
)
def test_output_language_validator_does_not_count_repeated_tokens_as_vietnamese(
    text: str,
) -> None:
    result = validate_output_language(text, resolved_language="en")

    assert result.detected_language != "vi"
    assert result.should_block is False


def test_output_language_validator_keeps_unknown_target_non_blocking() -> None:
    result = validate_output_language(
        "这是一个很长的中文回答，应当保持安全。",
        resolved_language="ko",
    )

    assert result.status == "indeterminate"
    assert result.resolved_language == "unknown"
    assert result.should_block is False


def test_output_language_validator_matches_japanese_with_kanji_and_kana() -> None:
    result = validate_output_language(
        "本日の予定を確認しました。問題ありません。",
        resolved_language="ja",
    )

    assert result.status == "match"
    assert result.resolved_language == "ja"
    assert result.detected_language == "ja"
    assert result.should_block is False


# ---------------------------------------------------------------------------
# European Portuguese ("pt"): Portuguese shares accents and many function words
# with Spanish, so only distinctive words and characters may decide it.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("tag", "expected"),
    [
        ("portuguese", "pt"),
        ("Portuguese", "pt"),
        ("pt", "pt"),
        ("pt-PT", "pt"),
        ("pt_BR", "pt"),
        ("por", "pt"),
        ("português", "pt"),
    ],
)
def test_normalize_portuguese_tags(tag: str, expected: str) -> None:
    assert normalize_language_tag(tag) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Olá, podes abrir o ficheiro no ecrã?", "pt"),
        ("Obrigado, isso está muito bom.", "pt"),
        ("Hoje está muito calor e eu vou à praia.", "pt"),
        ("Eu quero saber o tempo para amanhã em Lisboa", "pt"),
        # Typed without accents.
        ("Nao sei, voce pode fazer isso agora?", "pt"),
        ("Está bem", "pt"),
        # Spanish, German and English stay where they were.
        ("¿Qué tiempo hace mañana en Madrid?", "es"),
        ("Hola, puedes abrir el archivo por favor", "es"),
        ("Gracias, eso está muy bien", "es"),
        ("Está bien", "es"),
        ("Kümmere dich um das Update", "de"),  # i18n-allow: German voice fixture
        ("Wie ist das Wetter morgen?", "de"),  # i18n-allow: German voice fixture
        ("What is the weather like today?", "en"),
        ("open google.com please", "en"),
    ],
)
def test_detect_portuguese_without_stealing_other_languages(
    text: str, expected: str,
) -> None:
    assert detect_text_language(text) == expected


def test_portuguese_and_spanish_token_sets_are_disjoint() -> None:
    from dodaios.core import turn_language

    sets = dict(turn_language._SETS)
    codes = sorted(sets)
    for i, first in enumerate(codes):
        for second in codes[i + 1:]:
            assert not sets[first] & sets[second], (first, second)


def test_portuguese_pin_wins() -> None:
    assert resolve_output_language(
        "pt", "german", "Wie ist das Wetter?",  # i18n-allow: German voice fixture
    ) == "pt"
    assert resolve_output_language(" PT ", None, "What time is it?") == "pt"


def test_french_and_japanese_pins_are_catalog_languages_and_korean_is_not() -> None:
    """French and Japanese have phrase catalogs; a language without one reads English."""
    assert resolve_output_language("fr", None, "Quel temps fait-il ?") == "fr"
    assert resolve_output_language("ja", None, "今日の天気は？") == "ja"
    assert resolve_output_language("ko", None, "오늘 날씨는 어때요?") == DEFAULT_LOCALE


@pytest.mark.parametrize("previous", ["de", "en", "es"])
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Responde em português", "pt"),
        ("Fala português, por favor.", "pt"),
        ("Podes falar em português?", "pt"),
        ("Escreve sempre em português", "pt"),
        ("Please speak Portuguese.", "pt"),
        ("Antworte bitte auf Portugiesisch", "pt"),  # i18n-allow: spoken correction
        ("Habla en portugués", "pt"),
        ("Responde em inglês", "en"),
        ("Fala alemão", "de"),
        ("Muda para espanhol", "es"),
    ],
)
def test_portuguese_language_request(previous: str, text: str, expected: str) -> None:
    assert detect_language_request(text) == expected
    assert resolve_output_language(
        "auto", "es", text, conversation_language=previous,
    ) == expected


@pytest.mark.parametrize(
    "text",
    ["Não fales em português", "Traduz isto para português: hello", "português"],
)
def test_portuguese_mentions_are_not_explicit_corrections(text: str) -> None:
    assert detect_language_request(text) == ""


@pytest.mark.parametrize(
    "text",
    [
        "Hoje o tempo está muito bom e eu vou abrir o ficheiro agora.",
        "Não consegui encontrar isso, mas já estou a procurar outra vez.",
    ],
)
def test_output_language_validator_accepts_portuguese_under_pt_pin(text: str) -> None:
    result = validate_output_language(text, resolved_language="pt")

    assert result.status == "match"
    assert result.detected_language == "pt"
    assert result.should_block is False


@pytest.mark.parametrize(
    ("text", "detected_language"),
    [
        ("Hoy el tiempo está muy bien y quiero saber más del clima.", "es"),
        ("The answer is in the wrong language and should not be spoken.", "en"),
    ],
)
def test_output_language_validator_flags_wrong_language_under_pt_pin(
    text: str, detected_language: str,
) -> None:
    result = validate_output_language(text, resolved_language="pt")

    assert result.status == "mismatch"
    assert result.detected_language == detected_language
    assert result.should_block is True


def test_output_language_validator_flags_portuguese_under_es_pin() -> None:
    result = validate_output_language(
        "Não consegui encontrar isso, mas já estou a procurar outra vez.",
        resolved_language="es",
    )

    assert result.status == "mismatch"
    assert result.detected_language == "pt"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # French must never be misclassified as Portuguese or Spanish
        ("Bonjour, comment ça va aujourd'hui ?", "fr"),
        ("Je ne peux pas ouvrir ce fichier, c'est cassé.", "fr"),
        ("Qu'est-ce que tu penses de cette idée ?", "fr"),
        # Turkish / Hungarian / Polish / Czech / Vietnamese must not be vetoed by shared diacritics
        ("Merhaba, nasılsın? Saat kaç?", "tr"),
        ("Güzel bir gün, lütfen yardım et.", "tr"),
        ("Szia, köszönöm szépen a segítséget!", "hu"),
        # Spanish vs Portuguese disambiguation (no false PT from shared words/diacritics)
        ("Creo que está mal, vamos a revisar todo hoy.", "es"),
        ("Fala das regras de segurança para abrir o ficheiro.", "pt"),
        # NFD decomposed Unicode (macOS clipboard/filesystem)
        ("C\u0327a va tre\u0300s bien, je voudrais un cafe\u0301.", "fr"),
        ("Na\u0303o consigo abrir o ficheiro agora.", "pt"),
        # Mixed CJK + Latin technical queries
        ("请帮我修复这个 bug in main.py please", "zh"),
        ("この TypeError in utils.py を直してください", "ja"),
        # Code fences / URLs / paths stripped before detection
        (
            "Bitte schau dir https://example.com/the/and/for/with an:\n"  # i18n-allow
            "```python\ndef foo(): return True\n```",
            "de",
        ),
    ],
)
def test_detect_conversation_language_edge_cases(text: str, expected: str) -> None:
    from dodaios.core.turn_language import detect_conversation_language

    assert detect_conversation_language(text) == expected


def test_resolve_conversation_language_honors_french_and_bcp47_pins() -> None:
    from dodaios.core.turn_language import resolve_conversation_language

    assert resolve_conversation_language("fr", "auto", "ok") == "fr"
    assert resolve_conversation_language("fr-FR", "auto", "ok") == "fr"
    assert resolve_conversation_language("pt-PT", "auto", "ok") == "pt"
    assert resolve_conversation_language("de_DE", "auto", "ok") == "de"
    # Output language still narrows non-catalog pins like 'ko' to DEFAULT_LOCALE ('en')
    assert resolve_output_language("fr", "auto", "ok") == "fr"
    assert resolve_output_language("ja", "auto", "ok") == "ja"
    assert resolve_output_language("ko", "auto", "ok") == "en"
    assert resolve_output_language("pt-PT", "auto", "ok") == "pt"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("¿Puedes responder en español?", "es"),
        ("¿Puedes hablar en alemán por favor?", "de"),
        ("Parle en français s'il te plaît", "fr"),
        ("请用中文回答", "zh"),
        # Must NOT false-trigger on English noun phrases ("a German", "a French")
        ("Tell me a German joke", ""),
        ("I watched a French movie yesterday", ""),
        ("He is a Spanish engineer", ""),
    ],
)
def test_detect_language_request_expanded_and_guarded(text: str, expected: str) -> None:
    assert detect_language_request(text) == expected


@pytest.mark.parametrize(
    ("text", "expected_detected"),
    [
        ("Привет, вот ответ на твой вопрос про проект.", "ru"),
        ("こんにちは、プロジェクトについての回答です。", "ja"),
        ("안녕하세요, 프로젝트에 대한 답변입니다.", "ko"),
        ("Bonjour, voici la réponse complète à votre question sur le projet.", "fr"),
    ],
)
def test_output_language_validator_catches_non_catalog_language_under_supported_pin(
    text: str, expected_detected: str
) -> None:
    result = validate_output_language(text, resolved_language="en")
    assert result.status == "mismatch"
    assert result.detected_language == expected_detected
    assert result.should_block is True


@pytest.mark.parametrize(
    "text",
    [
        "Quel temps fait-il à Nantes ?",
        "Ouvre la porte",
        "Mets de la musique dans le salon",
        "Éteins la lumière de la cuisine",
        "Mets un minuteur de dix minutes",
        "Cherche un restaurant à Lyon",
        "Envoie un message à Paul",
        "Ferme la fenêtre",
        "Joue de la musique",
        "Rappelle-moi d'acheter du pain",
        "Rappelle-moi d’acheter du pain",
    ],
)
def test_short_french_commands_are_french(text: str) -> None:
    """"la"/"un" counted for Spanish and "du" for German, never for French (#2010)."""
    assert detect_conversation_language(text) == "fr"
    assert resolve_conversation_language("auto", None, text) == "fr"


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("Abre la puerta grande", "es"),
        ("Pon la música en el salón", "es"),
        ("Kannst du mir helfen", "de"),  # i18n-allow
        ("What is the question on the table", "en"),
    ],
)
def test_words_french_shares_never_turn_another_language_french(text: str, code: str) -> None:
    assert detect_conversation_language(text) == code


@pytest.mark.parametrize(
    ("conversation", "text"),
    [
        ("de", "Spiel La vie en rose von Edith Piaf"),
        ("de", "Spiel Je veux von Zaz"),
        ("en", "Play Je ne regrette rien"),
        ("es", "Pon la canción La vie en rose"),
    ],
)
def test_a_french_title_does_not_switch_the_conversation(conversation: str, text: str) -> None:
    assert (
        resolve_conversation_language("auto", None, text, conversation_language=conversation)
        == conversation
    )

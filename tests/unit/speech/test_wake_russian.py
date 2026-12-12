"""Russian transcript normalization and legacy wake configuration migration."""

from dodaios.core.config import TriggerConfig
from dodaios.core.wake_constants import (
    normalize_phrase,
    normalize_phrase_for_match,
    phrase_core,
    phrase_core_for_match,
)


def test_cyrillic_normalization_preserves_letters_and_folds_yo() -> None:
    assert normalize_phrase("Привет, Джарвис!") == ["привет", "джарвис"]
    assert normalize_phrase_for_match("Привет, Артём!") == ["привет", "артем"]
    # Distinct Cyrillic й stays й instead of collapsing onto и via NFKD.
    assert normalize_phrase_for_match("Эй, Окей!") == ["эй", "окей"]
    # Latin diacritics and sharp-s keep their existing folding.
    assert normalize_phrase_for_match("Grüß Café!") == ["gruss", "cafe"]  # i18n-allow


def test_russian_wake_prefixes_strip_from_core() -> None:
    for prefix in ("Привет", "Эй", "Окей", "Ок", "Алло", "Слушай"):
        assert phrase_core(f"{prefix}, Джарвис") == ["джарвис"]
        assert phrase_core_for_match(f"{prefix}, Артём") == ["артем"]


def test_russian_legacy_wake_settings_migrate_without_enabling_the_microphone() -> None:
    config = TriggerConfig.model_validate({
        "wake_word": {"phrase": "Привет, Артём", "language": "ru-RU", "engine": "vosk_kws"}
    })
    assert config.wake_word.phrase == "Dodaios"
    assert config.wake_word.engine == "dodaios"
    assert not config.wake_word_enabled

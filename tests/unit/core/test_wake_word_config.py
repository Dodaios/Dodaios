"""Migrate existing installations without changing microphone consent."""

import pytest

from dodaios.core.config import TriggerConfig


@pytest.mark.parametrize("enabled", [False, True])
@pytest.mark.parametrize(
    "engine", ["openwakeword", "auto", "vosk_kws", "custom_onnx", "stt_match", "unknown"]
)
def test_old_settings_are_migrated_on_read(enabled, engine):
    cfg = TriggerConfig.model_validate(
        {
            "wake_word_enabled": enabled,
            "heavy_local_whisper": True,
            "require_hey_prefix": True,
            "wake_word": {
                "engine": engine,
                "phrase": "Hey old",
                "custom_model_path": "private.onnx",
                "provider": engine,
                "language": "es",
                "keyword": "other",
            },
        }
    )
    assert cfg.wake_word_enabled is enabled
    assert cfg.wake_word.model_dump() == {"phrase": "Dodaios", "engine": "dodaios"}


def test_fresh_install_is_opt_in():
    assert not TriggerConfig().wake_word_enabled
    assert TriggerConfig().wake_word.phrase == "Dodaios"

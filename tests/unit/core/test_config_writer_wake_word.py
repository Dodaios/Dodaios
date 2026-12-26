"""Activation rewrites legacy wake settings only through the config writer."""

import tomllib

from dodaios.core import config_writer


def test_atomic_activation_migration_preserves_user_settings(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        '# keep this comment\n[trigger]\nhotkey_call = "F6"\nheavy_local_whisper = true\n'
        '[trigger.wake_word]\nengine = "custom_onnx"\nphrase = "Old"\n'
        'custom_model_path = "old.onnx"\n'
        'language = "en"\nfuture = 7\n[ui]\nlanguage = "pt"\n',
        encoding="utf-8-sig",
    )
    for enabled in (True, False):
        config_writer.set_wake_word_enabled(enabled, path=path)
        text = path.read_text(encoding="utf-8")
        assert text.startswith("\ufeff# keep this comment")
        data = tomllib.loads(text.lstrip("\ufeff"))
        assert data["trigger"] == {
            "hotkey_call": "F6",
            "wake_word_enabled": enabled,
            "wake_word": {"phrase": "Dodaios", "engine": "dodaios", "future": 7},
        }
        assert data["ui"]["language"] == "pt"

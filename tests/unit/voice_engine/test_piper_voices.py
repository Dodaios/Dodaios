"""Custom Piper voices: discovery under ``piper-custom/`` and resolution."""

from __future__ import annotations

from pathlib import Path

import pytest

from dodaios.voice_engine.tts import piper


def _voice_dir(base: Path, name: str) -> Path:
    path = base / "piper-custom" / name
    path.mkdir(parents=True)
    (path / "voice.onnx").write_bytes(b"onnx")
    (path / "tokens.txt").write_text("a 1\n", encoding="utf-8")
    (path / "espeak-ng-data").mkdir()
    return path


def test_lists_only_complete_voice_dirs(tmp_path: Path) -> None:
    _voice_dir(tmp_path, "en-amy")
    _voice_dir(tmp_path, "de-thorsten-custom")
    (tmp_path / "piper-custom" / "broken").mkdir(parents=True)  # no model files
    (tmp_path / "piper-custom" / "en-stray.onnx").write_bytes(b"x")  # not a dir

    assert piper.list_custom_voices(root=tmp_path) == ["de-thorsten-custom", "en-amy"]
    assert piper.list_custom_voices("en", root=tmp_path) == ["en-amy"]
    assert piper.list_custom_voices("fr", root=tmp_path) == []


def test_missing_root_lists_nothing(tmp_path: Path) -> None:
    assert piper.list_custom_voices(root=tmp_path) == []


def test_resolve_named_custom_voice(tmp_path: Path) -> None:
    expected = _voice_dir(tmp_path, "en-amy")

    assert piper.resolve_voice_dir("en", voice="en-amy", root=tmp_path) == expected
    # Short names resolve as <language>-<voice>.
    assert piper.resolve_voice_dir("en", voice="amy", root=tmp_path) == expected


def test_resolve_unknown_voice_names_installed(tmp_path: Path) -> None:
    _voice_dir(tmp_path, "en-amy")

    with pytest.raises(RuntimeError, match="en-amy"):
        piper.resolve_voice_dir("en", voice="nope", root=tmp_path)


def test_resolve_default_voice_uses_registry(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, object] = {}

    def fake_present(name: str) -> bool:
        seen["name"] = name
        return True

    monkeypatch.setattr(piper, "is_present", fake_present)
    monkeypatch.setattr(piper, "model_path", lambda name: Path(f"/models/{name}"))

    assert piper.resolve_voice_dir("en") == Path("/models/piper-en-ryan-medium")
    assert seen["name"] == "piper-en-ryan-medium"


def test_resolve_default_voice_missing_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(piper, "is_present", lambda name: False)

    with pytest.raises(RuntimeError, match="no Piper voice"):
        piper.resolve_voice_dir("en")

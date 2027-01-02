"""The wake models this package ships: two word-agnostic backbones and one detector."""

import hashlib
from pathlib import Path

import pytest

from dodaios import assets
from dodaios.core.wake_model import wake_model_verified
from dodaios.plugins.wake.dodaios_provider import Detector


def test_backbones_are_bundled_and_resolvable():
    models = assets.bundled_wakeword_models()
    assert models is not None, "backbones must be present in a clean checkout"
    assert models["melspec"].is_file()
    assert models["embedding"].is_file()


def test_wakeword_dir_holds_only_word_agnostic_onnx_models():
    d = Path(assets.__file__).resolve().parent / "wakeword"
    onnx = sorted(p.name for p in d.glob("*.onnx"))
    assert onnx == ["embedding_model.onnx", "melspectrogram.onnx"], (
        f"only word-agnostic backbones allowed, found: {onnx}"
    )


def test_dodaios_detector_model_is_shipped() -> None:
    path = assets.bundled_wake_model()
    assert path and path.name == "dodaios.npz"
    assert wake_model_verified()
    assert path.stat().st_size < 200_000
    assert hashlib.sha256(path.read_bytes()).hexdigest() == (
        "b93727fdd5dfcb4d3dd8a8205197a71fa475ab42669e5aad4082f1d54653dc76"
    )


def test_damaged_asset_never_triggers_a_fallback(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(assets, "_WAKEWORD_DIR", tmp_path)
    assert not wake_model_verified()
    with pytest.raises(FileNotFoundError):
        Detector()
    (tmp_path / "dodaios.npz").write_bytes(b"not weights")
    (tmp_path / "dodaios.sha256").write_text("wrong")
    assert not wake_model_verified()
    with pytest.raises(ValueError, match="checksum"):
        Detector()

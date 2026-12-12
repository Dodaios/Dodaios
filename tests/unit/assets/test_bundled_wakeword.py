"""The offline wake model is an ordinary package asset."""

import hashlib

import pytest

from dodaios import assets
from dodaios.core.wake_model import wake_model_verified
from dodaios.plugins.wake.dodaios_provider import Detector


def test_only_dodaios_model_is_shipped() -> None:
    path = assets.bundled_wake_model()
    assert path and path.name == "dodaios.npz"
    assert wake_model_verified()
    assert not list(path.parent.glob("*.onnx"))
    assert path.stat().st_size < 200_000
    assert hashlib.sha256(path.read_bytes()).hexdigest() == (
        "b7172ba895eb52278971b1c1f5ead493c6a0b734dff02af9f9eab6347997031e"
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

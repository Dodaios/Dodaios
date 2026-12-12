"""Verify the bundled speech detector before use. No network fallback."""

import hashlib

from dodaios import assets


def read_wake_model() -> bytes:
    """Verify the exact bytes that will be deserialized."""
    path = assets.bundled_wake_model()
    if path is None:
        raise FileNotFoundError("Bundled Dodaios wake model is missing")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != path.with_suffix(".sha256").read_text(
        encoding="ascii"
    ).strip():
        raise ValueError("Invalid Dodaios wake model checksum")
    return data


def wake_model_verified() -> bool:
    """Read-only installer and settings check."""
    try:
        read_wake_model()
    except (OSError, ValueError):
        return False  # A damaged or unreadable installation cannot arm the detector.
    return True

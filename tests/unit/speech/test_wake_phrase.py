"""The detector has a closed vocabulary on every platform."""

from dodaios import assets
from dodaios.speech.wake_phrase import resolve_wake_plan


def test_fixed_word_and_threshold():
    plan = resolve_wake_plan()
    assert plan.phrase == "Dodaios" and plan.engine == "dodaios"
    assert plan.wake_available and plan.threshold == 0.85


def test_no_download_when_asset_is_missing(monkeypatch, tmp_path):
    monkeypatch.setattr(assets, "_WAKEWORD_DIR", tmp_path)
    assert not resolve_wake_plan().wake_available
    assert not list(tmp_path.iterdir())

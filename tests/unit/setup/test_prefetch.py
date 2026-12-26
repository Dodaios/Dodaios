"""prefetch_all: resolves the same models the runtime uses; degrades cleanly."""

import pytest

from dodaios.setup import prefetch


@pytest.fixture(autouse=True)
def _no_real_compile(monkeypatch) -> None:
    """Compiling the package starts worker processes; these tests only read the report."""
    monkeypatch.setattr(prefetch, "_compile_app_modules", lambda: True)


def test_reports_bundled_wakeword(monkeypatch) -> None:
    lines: list[str] = []
    monkeypatch.setattr(prefetch, "_wakeword_bundle_present", lambda: True)
    monkeypatch.setattr(prefetch, "_faster_whisper_available", lambda: False)
    rc = prefetch.prefetch_all(echo=lines.append)
    assert rc == 0
    assert any("Dodaios wake model" in line for line in lines)
    assert any("skipped" in line.lower() for line in lines)  # whisper skipped


def test_downloads_only_configured_transcription(monkeypatch) -> None:
    downloaded: list[str] = []
    monkeypatch.setattr(prefetch, "_wakeword_bundle_present", lambda: True)
    monkeypatch.setattr(prefetch, "_faster_whisper_available", lambda: True)
    monkeypatch.setattr(prefetch, "_download_whisper_model", downloaded.append)
    monkeypatch.setattr(prefetch, "_whisper_models_needed", lambda: ["base"])
    rc = prefetch.prefetch_all(echo=lambda _line: None)
    assert rc == 0
    assert downloaded == ["base"]


def test_download_failure_is_nonfatal(monkeypatch) -> None:
    def _boom(_name: str) -> None:
        raise OSError("mirror down")

    monkeypatch.setattr(prefetch, "_wakeword_bundle_present", lambda: True)
    monkeypatch.setattr(prefetch, "_faster_whisper_available", lambda: True)
    monkeypatch.setattr(prefetch, "_download_whisper_model", _boom)
    monkeypatch.setattr(prefetch, "_whisper_models_needed", lambda: ["base"])
    lines: list[str] = []
    rc = prefetch.prefetch_all(echo=lines.append)
    assert rc == 1
    assert any("first launch" in line for line in lines)  # honest fallback note


def test_no_language_or_whisper_download_for_wake(monkeypatch) -> None:
    from types import SimpleNamespace

    cfg = SimpleNamespace(stt=SimpleNamespace(provider="cloud", model="large"))
    monkeypatch.setattr(prefetch, "_load_config", lambda: cfg)
    monkeypatch.setattr(prefetch, "_faster_whisper_available", lambda: True)
    downloaded = []
    monkeypatch.setattr(prefetch, "_download_whisper_model", downloaded.append)
    assert prefetch.prefetch_all() == 0
    assert downloaded == []
    cfg.stt.provider = "faster-whisper"
    assert prefetch.prefetch_all() == 0
    assert downloaded == ["large"]


def test_broken_config_or_missing_asset_never_downloads_a_fallback(monkeypatch) -> None:
    monkeypatch.setattr(prefetch, "_load_config", lambda: None)
    monkeypatch.setattr(prefetch, "_faster_whisper_available", lambda: True)
    monkeypatch.setattr(prefetch, "_wakeword_bundle_present", lambda: False)
    downloaded = []
    monkeypatch.setattr(prefetch, "_download_whisper_model", downloaded.append)
    assert prefetch.prefetch_all() == 1
    assert not downloaded


def test_app_modules_are_compiled_first_and_a_failure_is_not_an_install_failure(
    monkeypatch,
) -> None:
    monkeypatch.setattr(prefetch, "_wakeword_bundle_present", lambda: True)
    monkeypatch.setattr(prefetch, "_faster_whisper_available", lambda: False)

    lines: list[str] = []
    assert prefetch.prefetch_all(echo=lines.append) == 0
    assert lines[0] == "app modules: compiled for a fast first start"

    monkeypatch.setattr(prefetch, "_compile_app_modules", lambda: False)
    lines.clear()
    assert prefetch.prefetch_all(echo=lines.append) == 0
    assert "first start compiles them instead" in lines[0]

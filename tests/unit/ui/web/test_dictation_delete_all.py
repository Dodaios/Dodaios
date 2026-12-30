"""Delete all never reports success while something it promises to remove is left."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.dictation.audio import save_dictation_audio
from dodaios.dictation.history import DictationHistory
from dodaios.dictation.stats import DictationStats
from dodaios.ui.web.dictation_routes import router


@pytest.fixture
def history(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> DictationHistory:
    path = tmp_path / "data" / "dictation_history.json"
    monkeypatch.setattr("dodaios.dictation.history.default_history_path", lambda: path)
    store = DictationHistory(path)
    entry = store.add(raw_text="my words", text="my words", outcome="failed", duration_s=2)
    assert entry is not None
    audio = save_dictation_audio(entry.id, b"\x01\x02" * 800, directory=store.audio_dir)
    store.update(entry.id, audio_path=str(audio))
    return store


def _delete_all_succeeds() -> bool:
    app = FastAPI()
    app.include_router(router)
    answer = TestClient(app).delete("/api/dictation/history")
    return answer.status_code == 200 and answer.json().get("ok") is True


def test_a_recording_that_cannot_be_deleted_is_reported(
    history: DictationHistory, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = Path.unlink

    def held_open(self: Path, missing_ok: bool = False) -> None:
        if self.suffix == ".wav":
            raise PermissionError(13, "file is used by another process", str(self))
        real(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", held_open)
    succeeded = _delete_all_succeeds()

    assert list(history.audio_dir.glob("*.wav"))
    assert not succeeded


def test_counters_that_cannot_be_reset_are_reported(
    history: DictationHistory, monkeypatch: pytest.MonkeyPatch
) -> None:
    def locked(self: DictationStats, *_args: object) -> None:
        raise PermissionError(13, "file is used by another process")

    monkeypatch.setattr(DictationStats, "_write", locked)

    assert not _delete_all_succeeds()


def test_a_half_written_recording_is_removed_too(history: DictationHistory) -> None:
    (history.audio_dir / ".dictation_audio_x.tmp").write_bytes(b"RIFF my voice")
    (history.path.parent / ".dictation_history_x.tmp").write_text("my words", encoding="utf-8")

    assert _delete_all_succeeds()
    assert list(history.audio_dir.iterdir()) == []
    assert not list(history.path.parent.glob(".dictation_*"))

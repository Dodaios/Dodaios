"""Kept recordings go when their days are over, whatever is dictated afterwards."""

import os
import time

import pytest

import dodaios.dictation.audio as audio_module
import dodaios.dictation.history as history_module
from dodaios.core.config import DictationConfig
from tests.unit.dictation.test_delivery_and_bar import _pipeline


async def _dictate(text, error="", **cfg):
    pipe, _ = _pipeline(DictationConfig(**cfg))
    await pipe._finish_dictation(
        raw_text=text, language="en", duration_s=2.0, target="chat", hung_up=False,
        audio=b"\x01\x02" * 800, stt_error=error or None,
    )
    task = getattr(pipe, "_dictation_history_task", None)
    if task:
        await task


@pytest.mark.parametrize("later", [
    {"text": "hello there"},
    {"text": "", "error": "AuthenticationError: 401", "keep_failed_audio": False},
])
async def test_a_kept_recording_is_gone_after_the_retention_days(tmp_path, monkeypatch, later):
    monkeypatch.setattr(history_module, "default_history_path", lambda: tmp_path / "h.json")
    folder = history_module.DictationHistory().audio_dir
    await _dictate("", "AuthenticationError: 401")
    (kept,) = folder.glob("*.wav")
    old = time.time() - 40 * 86_400
    os.utime(kept, (old, old))
    await _dictate(**later)
    assert not kept.exists()


async def test_the_app_start_ages_recordings_out_too(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from dodaios.core import boot_queue
    from dodaios.ui.web.server_parts.background import BackgroundServicesMixin

    monkeypatch.setattr(history_module, "default_history_path", lambda: tmp_path / "h.json")
    folder = history_module.DictationHistory().audio_dir
    folder.mkdir(parents=True)
    kept = folder / "a.wav"
    kept.write_bytes(b"RIFF")
    os.utime(kept, (1, 1))
    queued = {}
    monkeypatch.setattr(
        boot_queue, "submit", lambda name, work, **_kw: queued.setdefault(name, work))
    BackgroundServicesMixin._schedule_dictation_audio_prune(
        SimpleNamespace(cfg=SimpleNamespace(dictation=DictationConfig())))
    assert kept.exists()  # nothing on the boot path itself
    await queued["dictation-audio-prune"]()
    assert not kept.exists()


async def test_a_recording_saved_after_delete_all_does_not_stay(tmp_path, monkeypatch):
    monkeypatch.setattr(history_module, "default_history_path", lambda: tmp_path / "h.json")
    store = history_module.DictationHistory()
    real_save = audio_module.save_dictation_audio

    def person_deletes_all_first(*args, **kwargs):
        store.clear()
        return real_save(*args, **kwargs)

    monkeypatch.setattr(audio_module, "save_dictation_audio", person_deletes_all_first)
    await _dictate("", "AuthenticationError: 401")
    assert list(store.audio_dir.iterdir()) == []


def test_delete_all_also_removes_a_half_written_recording(tmp_path):
    store = history_module.DictationHistory(tmp_path / "h.json")
    store.audio_dir.mkdir(parents=True, exist_ok=True)
    left = store.audio_dir / ".dictation_audio_x1.tmp"
    left.write_bytes(b"RIFF")
    assert store.clear()
    assert not left.exists()

"""A Whisper checkpoint with a file missing is completed, not used as it is.

On 2026-12-16 a download ended without ``config.json``. The hub client kept
answering "it is here", the engine built and failed on its first clip, and
every dictation after that waited 15 to 20 s for nothing.
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import ModuleType

import pytest

from dodaios.core import whisper_checkpoint
from dodaios.plugins.stt import fwhisper

_FILES = ("config.json", "model.bin", "tokenizer.json", "vocabulary.json")


class _Hub:
    """A cache folder and a downloader with the hub client's two habits.

    It answers a cache lookup with the folder as soon as that holds anything,
    and on its first run it can lose one file and end with an error.
    """

    def __init__(self, folder: Path, *, present: tuple[str, ...], loses: str = "") -> None:
        self.folder = folder
        self.loses = loses
        self.online = True
        self.downloads = 0
        self.built_from: list[list[str]] = []
        folder.mkdir()
        for name in present:
            (folder / name).write_text("x", encoding="utf-8")

    def files(self) -> list[str]:
        return sorted(path.name for path in self.folder.iterdir())

    def download_model(self, name: str, local_files_only: bool = False) -> str:
        if local_files_only or not self.online:
            if not self.files():
                raise FileNotFoundError(name)
            return str(self.folder)
        self.downloads += 1
        lost = self.loses if self.downloads == 1 else ""
        for file in _FILES:
            if file != lost:
                (self.folder / file).write_text("x", encoding="utf-8")
        if lost:
            raise OSError(1314, "A required privilege is not held by the client")
        return str(self.folder)


def _install(monkeypatch: pytest.MonkeyPatch, hub: _Hub) -> None:
    class Model:
        def __init__(self, name: str, *, local_files_only: bool = False, **_: object) -> None:
            assert local_files_only, "the engine must not fetch files by itself"
            hub.download_model(name, local_files_only=True)  # a miss raises, like the real one
            hub.built_from.append(hub.files())

    package = ModuleType("faster_whisper")
    package.WhisperModel = Model  # type: ignore[attr-defined]
    utils = ModuleType("faster_whisper.utils")
    utils.download_model = hub.download_model  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "faster_whisper", package)
    monkeypatch.setitem(sys.modules, "faster_whisper.utils", utils)


def _build() -> None:
    fwhisper._new_whisper_model("large-v3-turbo", "cpu", "int8")


def test_a_partial_checkpoint_is_completed_before_the_engine_is_built(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    hub = _Hub(tmp_path / "m", present=("model.bin", "tokenizer.json", "vocabulary.json"))
    _install(monkeypatch, hub)
    _build()
    assert hub.downloads == 1
    assert hub.built_from == [sorted(_FILES)]


def test_a_first_download_that_loses_a_file_is_run_again(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    hub = _Hub(tmp_path / "m", present=(), loses="config.json")
    _install(monkeypatch, hub)
    _build()
    assert hub.downloads == 2
    assert hub.built_from == [sorted(_FILES)]


def test_a_whole_checkpoint_never_goes_online(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    hub = _Hub(tmp_path / "m", present=_FILES)
    _install(monkeypatch, hub)
    _build()
    assert hub.downloads == 0
    assert hub.built_from == [sorted(_FILES)]


def test_offline_a_partial_checkpoint_is_an_error_that_names_the_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    hub = _Hub(tmp_path / "m", present=("config.json", "tokenizer.json", "vocabulary.json"))
    hub.online = False
    _install(monkeypatch, hub)
    with pytest.raises(OSError, match="model.bin"):
        _build()
    assert hub.built_from == []


def test_an_empty_file_counts_as_missing(tmp_path: Path) -> None:
    for name in _FILES:
        (tmp_path / name).write_text("x", encoding="utf-8")
    assert whisper_checkpoint.missing_files(tmp_path) == []
    (tmp_path / "model.bin").write_bytes(b"")
    assert whisper_checkpoint.missing_files(tmp_path) == ["model.bin"]

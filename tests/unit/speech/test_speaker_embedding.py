"""The optional speaker model: pinned, lazy, one worker, never a silent match."""

from __future__ import annotations

import dataclasses
import hashlib
import sys
import threading
import types
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from dodaios.speech import local_models, sherpa_models, speaker_embedding
from dodaios.speech.local_models import SHERPA_BUNDLES, sherpa_model_dir
from dodaios.speech.speaker_embedding import (
    SPEAKER_MODEL_FILE,
    SPEAKER_MODEL_ID,
    SpeakerEmbedder,
    Unavailable,
)

WEIGHTS = b"speaker weights"
ONE_SECOND = [0.1] * 16000


class _Script:
    """What the fake runtime returns, and what it saw."""

    def __init__(self) -> None:
        self.vector: list[float] = [0.5, 0.5, 0.5, 0.5]
        self.dim = 4
        self.ready = True
        self.valid = True
        self.raise_on_load: Exception | None = None
        self.loads = 0
        self.threads: set[str] = set()
        self.configs: list[dict[str, Any]] = []
        self.started = threading.Event()
        self.release: threading.Event | None = None


def _fake_runtime(script: _Script) -> types.ModuleType:
    class Config:
        def __init__(self, **kwargs: Any) -> None:
            script.configs.append(kwargs)

        def validate(self) -> bool:
            return script.valid

    class Stream:
        def accept_waveform(self, sample_rate: int, waveform: Any) -> None:
            assert sample_rate == 16000

        def input_finished(self) -> None:
            pass

    class Extractor:
        def __init__(self, config: Config) -> None:
            if script.raise_on_load is not None:
                raise script.raise_on_load
            script.loads += 1
            self.dim = script.dim

        def create_stream(self) -> Stream:
            return Stream()

        def is_ready(self, stream: Stream) -> bool:
            return script.ready

        def compute(self, stream: Stream) -> list[float]:
            script.threads.add(threading.current_thread().name)
            script.started.set()
            if script.release is not None:
                script.release.wait(5)
            return list(script.vector)

    module = types.ModuleType("sherpa_onnx")
    module.SpeakerEmbeddingExtractorConfig = Config  # type: ignore[attr-defined]
    module.SpeakerEmbeddingExtractor = Extractor  # type: ignore[attr-defined]
    return module


@pytest.fixture
def script(monkeypatch: pytest.MonkeyPatch) -> _Script:
    script = _Script()
    monkeypatch.setitem(sys.modules, "sherpa_onnx", _fake_runtime(script))
    bundle = SHERPA_BUNDLES[SPEAKER_MODEL_ID]
    monkeypatch.setitem(
        local_models.SHERPA_BUNDLES,
        SPEAKER_MODEL_ID,
        dataclasses.replace(bundle, sha256=hashlib.sha256(WEIGHTS).hexdigest()),
    )
    return script


def _install(data_dir: Path, content: bytes = WEIGHTS) -> Path:
    model = sherpa_model_dir(SPEAKER_MODEL_ID, data_dir=str(data_dir)) / SPEAKER_MODEL_FILE
    model.parent.mkdir(parents=True, exist_ok=True)
    model.write_bytes(content)
    return model


@pytest.fixture
def embedder(tmp_path: Path):
    made: list[SpeakerEmbedder] = []

    def make(**kwargs: Any) -> SpeakerEmbedder:
        instance = SpeakerEmbedder(data_dir=str(tmp_path), **kwargs)
        made.append(instance)
        return instance

    yield make
    for instance in made:
        instance.close()


def test_the_model_is_pinned_and_attributed() -> None:
    bundle = SHERPA_BUNDLES[SPEAKER_MODEL_ID]

    assert bundle.required_files == (SPEAKER_MODEL_FILE,)
    assert bundle.file_url and bundle.file_url.endswith(SPEAKER_MODEL_FILE)
    assert bundle.sha256 == "ce2c5db3fb2c438f1d58de35577c951bc27ea0d41ef74968de4a480a1a59e39b"
    assert "CC BY 4.0" in speaker_embedding.SPEAKER_MODEL_NOTICE
    assert "WeSpeaker" in speaker_embedding.SPEAKER_MODEL_NOTICE


def test_setup_refuses_without_the_notice_accepted(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fetched: list[str] = []
    monkeypatch.setattr(
        sherpa_models, "download_sherpa_model", lambda model_id, **_: fetched.append(model_id)
    )

    with pytest.raises(PermissionError):
        speaker_embedding.install_speaker_model(notice_accepted=False, data_dir=str(tmp_path))

    assert fetched == []


def test_setup_fetches_the_pinned_bundle_once_accepted(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fetched: list[str] = []

    def _download(model_id: str, **_: Any) -> Path:
        fetched.append(model_id)
        return tmp_path

    monkeypatch.setattr(sherpa_models, "download_sherpa_model", _download)

    assert speaker_embedding.install_speaker_model(
        notice_accepted=True, data_dir=str(tmp_path)
    ) == tmp_path
    assert fetched == [SPEAKER_MODEL_ID]


def test_nothing_loads_or_downloads_until_asked(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, embedder: Any
) -> None:
    monkeypatch.delitem(sys.modules, "sherpa_onnx", raising=False)
    monkeypatch.setattr(
        sherpa_models, "download_sherpa_model", lambda *a, **k: pytest.fail("downloaded")
    )
    before = {t.name for t in threading.enumerate()}

    instance = embedder()
    result = instance.embed(ONE_SECOND, 16000)

    assert result.vector is None
    assert result.unavailable is Unavailable.MODEL_MISSING
    assert "sherpa_onnx" not in sys.modules
    assert {t.name for t in threading.enumerate()} == before


def test_an_installed_model_embeds_on_one_dedicated_worker(
    script: _Script, tmp_path: Path, embedder: Any
) -> None:
    _install(tmp_path)
    instance = embedder()

    first = instance.embed(ONE_SECOND, 16000)
    second = instance.embed(ONE_SECOND, 16000)

    assert first.unavailable is None
    assert first.vector == (0.5, 0.5, 0.5, 0.5)
    assert second.vector == first.vector
    assert script.loads == 1
    assert script.configs[0]["provider"] == "cpu"
    assert script.configs[0]["num_threads"] == 1
    assert len(script.threads) == 1
    assert script.threads != {threading.current_thread().name}


def test_a_numpy_buffer_is_accepted(script: _Script, tmp_path: Path, embedder: Any) -> None:
    _install(tmp_path)

    result = embedder().embed(np.full(16000, 0.1, dtype=np.float32), 16000)

    assert result.unavailable is None


def test_a_model_that_is_not_the_pinned_file_is_corrupt(
    script: _Script, tmp_path: Path, embedder: Any
) -> None:
    _install(tmp_path, b"something else")

    result = embedder().embed(ONE_SECOND, 16000)

    assert result.unavailable is Unavailable.MODEL_CORRUPT
    assert script.loads == 0


@pytest.mark.parametrize("failure", ["invalid", "raises"])
def test_a_model_the_runtime_rejects_is_corrupt(
    script: _Script, tmp_path: Path, embedder: Any, failure: str
) -> None:
    _install(tmp_path)
    if failure == "invalid":
        script.valid = False
    else:
        script.raise_on_load = RuntimeError("bad graph")

    result = embedder().embed(ONE_SECOND, 16000)

    assert result.vector is None
    assert result.unavailable is Unavailable.MODEL_CORRUPT


def test_a_missing_runtime_is_reported(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, embedder: Any
) -> None:
    bundle = SHERPA_BUNDLES[SPEAKER_MODEL_ID]
    monkeypatch.setitem(
        local_models.SHERPA_BUNDLES,
        SPEAKER_MODEL_ID,
        dataclasses.replace(bundle, sha256=hashlib.sha256(WEIGHTS).hexdigest()),
    )
    monkeypatch.setitem(sys.modules, "sherpa_onnx", None)
    _install(tmp_path)

    result = embedder().embed(ONE_SECOND, 16000)

    assert result.unavailable is Unavailable.RUNTIME_MISSING


def test_a_replaced_model_file_is_loaded_again(
    script: _Script, tmp_path: Path, embedder: Any
) -> None:
    model = _install(tmp_path, b"something else")
    instance = embedder()
    assert instance.embed(ONE_SECOND, 16000).unavailable is Unavailable.MODEL_CORRUPT

    model.write_bytes(WEIGHTS)

    assert instance.embed(ONE_SECOND, 16000).unavailable is None


@pytest.mark.parametrize(
    ("vector", "dim"),
    [
        ([0.5, 0.5, 0.5], 4),
        ([0.5, float("nan"), 0.5, 0.5], 4),
        ([0.0, 0.0, 0.0, 0.0], 4),
    ],
    ids=["short", "nan", "zero"],
)
def test_a_malformed_embedding_is_unavailable(
    script: _Script, tmp_path: Path, embedder: Any, vector: list[float], dim: int
) -> None:
    _install(tmp_path)
    script.vector = vector
    script.dim = dim

    result = embedder().embed(ONE_SECOND, 16000)

    assert result.vector is None
    assert result.unavailable is Unavailable.MALFORMED


def test_audio_too_short_for_the_model_is_unavailable(
    script: _Script, tmp_path: Path, embedder: Any
) -> None:
    _install(tmp_path)
    script.ready = False

    assert embedder().embed([0.1] * 800, 16000).unavailable is Unavailable.TOO_SHORT


@pytest.mark.parametrize(
    ("samples", "rate"),
    [([], 16000), ([0.1, float("inf")], 16000), (ONE_SECOND, 0)],
    ids=["empty", "inf", "rate"],
)
def test_unusable_audio_never_reaches_the_worker(
    script: _Script, tmp_path: Path, embedder: Any, samples: list[float], rate: int
) -> None:
    _install(tmp_path)

    result = embedder().embed(samples, rate)

    assert result.unavailable is Unavailable.INVALID_AUDIO
    assert script.loads == 0


def test_a_slow_embedding_misses_its_deadline(
    script: _Script, tmp_path: Path, embedder: Any
) -> None:
    _install(tmp_path)
    script.release = threading.Event()
    instance = embedder(deadline_s=0.05)
    try:
        result = instance.embed(ONE_SECOND, 16000)
    finally:
        script.release.set()

    assert result.vector is None
    assert result.unavailable is Unavailable.DEADLINE


def test_a_full_queue_answers_busy_at_once(
    script: _Script, tmp_path: Path, embedder: Any
) -> None:
    _install(tmp_path)
    script.release = threading.Event()
    instance = embedder(max_pending=1, deadline_s=5.0)
    waiting = threading.Thread(target=instance.embed, args=(ONE_SECOND, 16000))
    waiting.start()
    try:
        assert script.started.wait(5)
        result = instance.embed(ONE_SECOND, 16000)
    finally:
        script.release.set()
        waiting.join(5)

    assert result.unavailable is Unavailable.BUSY
    assert instance.embed(ONE_SECOND, 16000).unavailable is None


def test_a_closed_embedder_answers_closed(
    script: _Script, tmp_path: Path, embedder: Any
) -> None:
    _install(tmp_path)
    instance = embedder()
    instance.close()

    assert instance.embed(ONE_SECOND, 16000).unavailable is Unavailable.CLOSED

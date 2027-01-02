"""The optional speaker model: voice in, a 256-number voiceprint out.

Off until the owner installs it. Nothing here runs at boot: the runtime is
imported and the model loaded on the first request, on one worker thread that
owns the engine alone. Every way this can fail is an explicit ``Unavailable``
reason, never an embedding that could be matched to someone by accident.

``embed`` blocks for at most its deadline; async callers use
``asyncio.to_thread``.
"""

from __future__ import annotations

import logging
import math
import threading
from collections.abc import Callable, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

from dodaios.speech import sherpa_models
from dodaios.speech.local_models import (
    SHERPA_BUNDLES,
    SPEAKER_MODEL_FILE,
    SPEAKER_MODEL_ID,
    import_runtime,
    sherpa_model_dir,
)

log = logging.getLogger("dodaios.speech.speaker_embedding")

#: Shown, and accepted, before the model is downloaded.
SPEAKER_MODEL_NOTICE = (
    "Speaker recognition uses the WeSpeaker ResNet34-LM model trained on "
    "VoxCeleb, by the WeSpeaker project, converted by sherpa-onnx. The model is "
    "licensed CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/); the "
    "WeSpeaker code is Apache-2.0. It runs on this computer only."
)


class Unavailable(StrEnum):
    """Why no voiceprint came back."""

    MODEL_MISSING = "model_missing"
    MODEL_CORRUPT = "model_corrupt"
    RUNTIME_MISSING = "runtime_missing"
    INVALID_AUDIO = "invalid_audio"
    TOO_SHORT = "too_short"
    MALFORMED = "malformed"
    BUSY = "busy"
    DEADLINE = "deadline"
    CLOSED = "closed"


@dataclass(frozen=True, slots=True)
class EmbeddingResult:
    vector: tuple[float, ...] | None
    unavailable: Unavailable | None = None


def install_speaker_model(
    *,
    notice_accepted: bool,
    data_dir: str | None = None,
    progress: Callable[[str], None] | None = None,
) -> Path:
    """Download the pinned model; refused until the notice was accepted."""
    if not notice_accepted:
        raise PermissionError("The speaker model notice must be accepted before setup.")
    return sherpa_models.download_sherpa_model(
        SPEAKER_MODEL_ID, data_dir=data_dir, progress=progress
    )


def _unavailable(reason: Unavailable) -> EmbeddingResult:
    return EmbeddingResult(None, reason)


class SpeakerEmbedder:
    """One lazily loaded speaker engine behind a bounded queue."""

    def __init__(
        self,
        *,
        data_dir: str | None = None,
        max_pending: int = 2,
        deadline_s: float = 3.0,
    ) -> None:
        self._model = sherpa_model_dir(SPEAKER_MODEL_ID, data_dir=data_dir) / SPEAKER_MODEL_FILE
        self._deadline_s = deadline_s
        self._slots = threading.BoundedSemaphore(max_pending)
        self._lock = threading.Lock()
        self._executor: ThreadPoolExecutor | None = None
        self._closed = False
        # Touched only on the worker thread.
        self._engine: Any = None
        self._loaded_stamp: tuple[int, int] | None = None
        self._load_failure: Unavailable | None = None

    def embed(self, samples: Sequence[float], sample_rate: int) -> EmbeddingResult:
        if self._closed:
            return _unavailable(Unavailable.CLOSED)
        if len(samples) == 0 or sample_rate <= 0 or not all(math.isfinite(s) for s in samples):
            return _unavailable(Unavailable.INVALID_AUDIO)
        if not self._model.is_file():
            return _unavailable(Unavailable.MODEL_MISSING)
        if not self._slots.acquire(blocking=False):
            return _unavailable(Unavailable.BUSY)
        try:
            future = self._submit(samples, sample_rate)
        except RuntimeError:
            self._slots.release()
            log.debug("Speaker embedder closed while a request was submitted.")
            return _unavailable(Unavailable.CLOSED)
        future.add_done_callback(lambda _f: self._slots.release())
        try:
            return future.result(timeout=self._deadline_s)
        except FutureTimeout:
            future.cancel()
            log.info("Speaker embedding missed its %.1fs deadline.", self._deadline_s)
            return _unavailable(Unavailable.DEADLINE)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            executor, self._executor = self._executor, None
        if executor is not None:
            executor.shutdown(wait=False, cancel_futures=True)

    def _submit(self, samples: Sequence[float], sample_rate: int) -> Future[EmbeddingResult]:
        with self._lock:
            if self._closed:
                raise RuntimeError("closed")
            if self._executor is None:
                self._executor = ThreadPoolExecutor(
                    max_workers=1, thread_name_prefix="speaker-embedding"
                )
            return self._executor.submit(self._run, samples, sample_rate)

    def _run(self, samples: Sequence[float], sample_rate: int) -> EmbeddingResult:
        failure = self._ensure_loaded()
        if failure is not None:
            return _unavailable(failure)
        engine = self._engine
        try:
            stream = engine.create_stream()
            stream.accept_waveform(sample_rate, samples)
            stream.input_finished()
            if not engine.is_ready(stream):
                return _unavailable(Unavailable.TOO_SHORT)
            vector = tuple(float(v) for v in engine.compute(stream))
        except Exception as exc:  # broad-except: a native engine can fail in many ways
            log.warning("Speaker embedding failed: %s: %s", type(exc).__name__, exc)
            return _unavailable(Unavailable.MALFORMED)
        if (
            len(vector) != engine.dim
            or not all(math.isfinite(v) for v in vector)
            or not any(vector)
        ):
            log.warning("Speaker model returned an unusable embedding (%d values).", len(vector))
            return _unavailable(Unavailable.MALFORMED)
        return EmbeddingResult(vector)

    def _ensure_loaded(self) -> Unavailable | None:
        """Load once per model file; a replaced file is checked and loaded again."""
        try:
            info = self._model.stat()
        except OSError as exc:
            log.info("Speaker model is gone: %s", exc)
            return Unavailable.MODEL_MISSING
        stamp = (info.st_size, info.st_mtime_ns)
        if stamp == self._loaded_stamp:
            return self._load_failure
        self._loaded_stamp = stamp
        self._engine = None
        self._load_failure = self._load()
        return self._load_failure

    def _load(self) -> Unavailable | None:
        expected = SHERPA_BUNDLES[SPEAKER_MODEL_ID].sha256
        if sherpa_models._sha256_of(self._model) != expected:
            log.warning("Speaker model at %s is not the pinned file; not loaded.", self._model)
            return Unavailable.MODEL_CORRUPT
        try:
            runtime = import_runtime(
                "sherpa-onnx",
                needs=("SpeakerEmbeddingExtractor", "SpeakerEmbeddingExtractorConfig"),
            )
        except ImportError as exc:
            log.info("Speaker recognition runtime is not available: %s", exc)
            return Unavailable.RUNTIME_MISSING
        try:
            config = runtime.SpeakerEmbeddingExtractorConfig(
                model=str(self._model), num_threads=1, provider="cpu"
            )
            if not config.validate():
                log.warning("Speaker model config did not validate; not loaded.")
                return Unavailable.MODEL_CORRUPT
            self._engine = runtime.SpeakerEmbeddingExtractor(config)
        except Exception as exc:  # broad-except: a native engine can fail in many ways
            log.warning("Speaker model could not be loaded: %s: %s", type(exc).__name__, exc)
            return Unavailable.MODEL_CORRUPT
        return None


__all__ = [
    "SPEAKER_MODEL_FILE",
    "SPEAKER_MODEL_ID",
    "SPEAKER_MODEL_NOTICE",
    "EmbeddingResult",
    "SpeakerEmbedder",
    "Unavailable",
    "install_speaker_model",
]

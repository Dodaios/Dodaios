"""Piper voices through sherpa-onnx: the TTS floor that runs on every CPU.

sherpa-onnx's Apache-2.0 runtime replaces the GPL ``piper1`` package; only the
voice files come from Piper. Besides the two pinned voices, users can drop
custom Piper voices into ``<models>/piper-custom/<name>/`` — a directory with
one ``*.onnx`` model, ``tokens.txt`` and ``espeak-ng-data/`` — and select one
through ``tts_options`` (``{"voice": "<name>"}``, ``{"speed": 1.1}``,
``{"sid": 0}``). Names are matched exactly or as ``<language>-<voice>``.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from pathlib import Path

import numpy as np

from dodaios.voice_engine.models import is_present, model_path
from dodaios.voice_engine.paths import models_dir
from dodaios.voice_engine.stt import default_threads

VOICES = {"de": "piper-de-thorsten-medium", "en": "piper-en-ryan-medium"}
CUSTOM_DIRNAME = "piper-custom"


def custom_voices_root(root: Path | None = None) -> Path:
    return (root or models_dir()) / CUSTOM_DIRNAME


def _is_voice_dir(path: Path) -> bool:
    return path.is_dir() and any(path.glob("*.onnx")) and (path / "tokens.txt").is_file()


def list_custom_voices(language: str | None = None, *, root: Path | None = None) -> list[str]:
    """Names of user-installed Piper voices under the model store."""
    base = custom_voices_root(root)
    if not base.is_dir():
        return []
    prefix = f"{language.lower()}-" if language else ""
    return sorted(
        path.name for path in base.iterdir()
        if path.is_dir() and (not prefix or path.name.lower().startswith(prefix))
        and _is_voice_dir(path)
    )


def resolve_voice_dir(
    language: str, *, voice: str | None = None, root: Path | None = None
) -> Path:
    """Pick the voice directory for one language; custom voices win only when named."""
    if voice:
        base = custom_voices_root(root)
        wanted = voice if "-" in voice else f"{language}-{voice}"
        for candidate in (base / voice, base / wanted):
            if _is_voice_dir(candidate):
                return candidate
        available = list_custom_voices(language, root=root)
        raise RuntimeError(
            f"no custom Piper voice {voice!r} for language {language!r}; "
            f"installed: {', '.join(available) or 'none'}"
        )
    name = VOICES.get(language)
    if name is None or not is_present(name):
        raise RuntimeError(f"no Piper voice installed for language {language!r}")
    return model_path(name)


class PiperTts:
    name = "piper"

    def __init__(
        self,
        voice_dir: Path,
        *,
        threads: int | None = None,
        sid: int = 0,
        speed: float = 1.0,
    ) -> None:
        import sherpa_onnx  # noqa: PLC0415 - heavy runtime, imported on use

        onnx = next(p for p in sorted(voice_dir.glob("*.onnx")))
        config = sherpa_onnx.OfflineTtsConfig(
            model=sherpa_onnx.OfflineTtsModelConfig(
                vits=sherpa_onnx.OfflineTtsVitsModelConfig(
                    model=str(onnx),
                    tokens=str(voice_dir / "tokens.txt"),
                    data_dir=str(voice_dir / "espeak-ng-data"),
                ),
                num_threads=threads or default_threads(),
                provider="cpu",
            ),
        )
        self._tts = sherpa_onnx.OfflineTts(config)
        self._sid = sid
        self._speed = speed
        self.sample_rate = int(self._tts.sample_rate)

    @classmethod
    def for_language(
        cls,
        language: str,
        *,
        voice: str | None = None,
        threads: int | None = None,
        sid: int = 0,
        speed: float = 1.0,
        root: Path | None = None,
    ) -> PiperTts:
        return cls(
            resolve_voice_dir(language, voice=voice, root=root),
            threads=threads,
            sid=sid,
            speed=speed,
        )

    def stream(self, text: str, *, stop: threading.Event | None = None) -> Iterator[np.ndarray]:
        if stop is not None and stop.is_set():
            return
        audio = self._tts.generate(text, sid=self._sid, speed=self._speed)
        yield np.asarray(audio.samples, dtype=np.float32)

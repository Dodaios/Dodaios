"""On-device text-to-speech: Piper voices played through sherpa-onnx.

The speaking half of the local voice path — the first TTS in this repo that
needs no key and sends no text anywhere. Piper is the de-facto standard for
offline neural speech: small VITS voices exported to ONNX, real time on a
Raspberry Pi, and the only widely-used open family with genuine German voices
(Kokoro, the prettier alternative, ships nine languages and German is not one).

Two decisions worth stating, because both are easy to get wrong later:

**Licensing.** This adapter loads ONNX voice files with sherpa-onnx instead
of the piper1-gpl runtime. Sherpa's top-level Apache-2.0 license does not
describe every component in its native binaries: builds can include
GPL-licensed eSpeak through piper-phonemize. Redistributors must inspect the
exact binary and preserve its applicable licenses and source obligations.
Voice-model licenses are separate from the runtime license.

**One voice speaks one language.** Unlike a cloud TTS, a Piper voice is
monolingual. The pipeline resolves ONE output language per turn
(``resolve_output_language``) and hands it here as a BCP-47 code; this provider
maps it to the matching voice. That mapping is the whole reason the local voice
can honour the runtime-language doctrine instead of answering German text in an
English accent.
"""

from __future__ import annotations

import asyncio
import logging
import queue
import re
import shutil
import subprocess
import sys
import threading
from collections.abc import AsyncIterator
from contextlib import suppress
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as package_version
from pathlib import Path
from typing import Any

import numpy as np

from dodaios.core.protocols import AudioChunk
from dodaios.plugins.tts.piper_dsp import PiperDspProcessor, PiperDspSettings

log = logging.getLogger(__name__)

#: int16 full scale — Piper emits float32 in [-1, 1]; the pipeline plays int16.
_INT16_FULL_SCALE = 32767.0

#: Speed factor handed to the synthesiser. 1.0 is the voice's natural pace.
_DEFAULT_SPEED = 1.0

#: Markdown a model may emit: emphasis, code and heading marks anywhere, and a
#: list dash or quote mark at the start of a line. eSpeak reads "**" aloud as
#: "astérisque astérisque"; a voice must say the words, not the markup.
_MARKUP_RE = re.compile(r"[*_`#~|]+|^[ \t]*(?:[-•>]|\d+[.)])[ \t]+", re.MULTILINE)


#: The sherpa-onnx major version the app installs (``SHERPA_ONNX_PACKAGE`` caps
#: the requirement below 2), used when a runtime does not say its version.
_PINNED_SHERPA_MAJOR = 1


def _sherpa_major_version(module: Any = None) -> int:
    """Major version of the sherpa-onnx runtime that will speak.

    Asked of the loaded module first. The desktop installers freeze the
    runtime into the app without its ``dist-info`` folder, so the package
    metadata is not there to ask: the voice then failed with "No package
    metadata was found for sherpa-onnx" although the runtime itself worked.
    The metadata is the second source, for a caller that has not loaded the
    module, and a runtime that answers neither is taken as the pinned release.
    """
    if module is None:
        module = sys.modules.get("sherpa_onnx")
    candidates: list[Any] = [
        getattr(module, "__version__", None),
        getattr(module, "version", None),
    ]
    try:
        candidates.append(package_version("sherpa-onnx"))
    except PackageNotFoundError:
        log.debug("sherpa-onnx carries no package metadata here.")
    for raw in candidates:
        if isinstance(raw, str):
            match = re.match(r"\s*v?(\d+)", raw)
            if match:
                return int(match.group(1))
    log.warning(
        "The sherpa-onnx runtime does not say its version; assuming %d.x.",
        _PINNED_SHERPA_MAJOR,
    )
    return _PINNED_SHERPA_MAJOR


def _speech_text(text: str) -> str:
    """The words of ``text`` without Markdown, on one line."""
    return " ".join(_MARKUP_RE.sub(" ", text or "").split())


def pcm16(samples: Any) -> bytes:
    """float32 samples in [-1, 1] as the int16 PCM the pipeline plays."""
    values = np.asarray(samples, dtype=np.float32)
    if values.size == 0:
        return b""
    return (np.clip(values, -1.0, 1.0) * _INT16_FULL_SCALE).astype(np.int16).tobytes()


class PiperLocalTTS:
    """Local neural text-to-speech (keyless, on-device, multilingual by voice)."""

    name = "piper-local"
    supports_streaming = True
    #: Which voice actually spoke last — read by the per-turn transcript label,
    #: so a new provider that leaves these unset makes the label lie.
    last_voice: str | None = None
    last_voice_provider: str | None = None
    #: Nothing spoken here leaves the machine. Mirrors the STT-side declaration
    #: so a caller can ask the same question of both halves of the voice path.
    runs_on_device = True

    def __init__(
        self,
        *,
        voice: str | None = None,
        gender: str | None = None,
        num_threads: int = 2,
        speed: float | None = None,
        dsp: PiperDspSettings | None = None,
        custom_voices_dir: Path | None = None,
    ) -> None:
        self._preferred_voice = (voice or "").strip() or None
        # Voice PROFILE rather than a single voice id: the pipeline may switch
        # language between turns, and the replacement must be the same kind of
        # speaker. Without this a language switch also switches sex, which is
        # the BUG-086 complaint in a different provider.
        self._gender = (gender or "").strip().lower() or "masculine"
        self._num_threads = max(1, int(num_threads))
        self._speed = float(speed) if speed is not None and speed > 0 else _DEFAULT_SPEED
        self._speed_explicit = speed is not None
        self._dsp = dsp if dsp is not None else PiperDspSettings()
        self._custom_voices_dir = custom_voices_dir
        #: model_id -> loaded engine. Voices load lazily and stay cached; a
        #: German-only conversation never pays for the Spanish voice.
        self._engines: dict[str, Any] = {}
        self._load_lock = asyncio.Lock()
        self._workers: set[asyncio.Task[Any]] = set()

    # -- voice selection ----------------------------------------------------
    def _catalog(self) -> dict[str, Any]:
        from dodaios.speech.local_models import SHERPA_BUNDLES

        return {model_id: bundle for model_id, bundle in SHERPA_BUNDLES.items() if bundle.language}

    def _custom_voices_root(self) -> Path:
        if self._custom_voices_dir is not None:
            return self._custom_voices_dir
        from dodaios.speech.local_models import models_root

        return models_root() / "piper-custom"

    @staticmethod
    def _is_custom_voice_dir(path: Path) -> bool:
        return (
            path.is_dir()
            and any(path.glob("*.onnx"))
            and (path / "tokens.txt").is_file()
            and (path / "espeak-ng-data").is_dir()
        )

    @staticmethod
    def _custom_voice_language(name: str) -> str:
        head, sep, _ = name.lower().partition("-")
        if sep and 2 <= len(head) <= 3 and head.isalpha():
            return head
        return ""

    def _installed_custom_voices(self) -> dict[str, Path]:
        """User-installed Piper voices under ``<models>/piper-custom/<name>/``."""
        base = self._custom_voices_root()
        if not base.is_dir():
            return {}
        return {
            path.name: path
            for path in sorted(base.iterdir())
            if self._is_custom_voice_dir(path)
        }

    def _installed_voices(self) -> dict[str, Any]:
        """Catalogued voices whose files are actually on this machine.

        A voice that is merely *listed* is not offerable: picking it would fail
        at synthesis time, which in a voice assistant means silence.
        """
        from dodaios.speech.local_models import bundle_present

        return {
            model_id: bundle
            for model_id, bundle in self._catalog().items()
            if bundle_present(model_id)
        }

    @staticmethod
    def _requested_voice(
        requested: str, language: str, installed: dict[str, Any], custom: dict[str, Path]
    ) -> str | None:
        if requested in installed or requested in custom:
            return requested
        localized = f"{language}-{requested}"
        return localized if language and localized in custom else None

    def _fallback_voice(self, installed: dict[str, Any], custom: dict[str, Path]) -> str:
        fallback_pool = list(installed) or list(custom)
        preferred = [
            model for model in fallback_pool
            if model in installed and installed[model].gender == self._gender
        ]
        return (preferred or fallback_pool)[0]

    def _choose_catalog_voice(self, candidates: list[str], installed: dict[str, Any]) -> str:
        # Same speaker profile across languages where possible.
        preferred = [m for m in candidates if installed[m].gender == self._gender]
        return (preferred or candidates)[0]

    def _resolve_voice(self, voice: str | None, language_code: str | None) -> str | None:
        """Pick the voice for ONE turn: explicit request, else language + profile.

        Returns None when nothing is installed — the caller then raises the
        honest "no voice downloaded" error rather than emitting silence.
        """
        installed = self._installed_voices()
        custom = self._installed_custom_voices()
        if not installed and not custom:
            return None

        raw_lang = (language_code or "").strip().lower().replace("_", "-")
        language = (
            ""
            if raw_lang in ("", "auto", "automatic", "unknown", "und")
            else raw_lang.split("-", 1)[0]
        )
        requested = (voice or self._preferred_voice or "").strip()
        if requested:
            selected = self._requested_voice(requested, language, installed, custom)
            if selected:
                return selected

        candidates = [
            model_id
            for model_id, bundle in installed.items()
            if not language or bundle.language == language
        ]
        if candidates:
            return self._choose_catalog_voice(candidates, installed)

        custom_matches = [
            name
            for name in custom
            if not language or self._custom_voice_language(name) == language
        ]
        if custom_matches:
            return custom_matches[0]

        # The turn's language has no local voice. Speaking it in another
        # language's accent is the wrong trade-off to make silently, but
        # saying nothing is worse — so fall back and say so in the log.
        log.warning(
            "No local Piper voice is installed for language %r; using another "
            "installed voice. Download the matching voice from the API-Keys "
            "view to fix the accent.",
            language or "unknown",
        )
        return self._fallback_voice(installed, custom)

    def list_voices(self, language: str | None = None) -> list[str]:
        """Installed voices (catalogued + custom), optionally filtered by language."""
        installed = self._installed_voices()
        custom = self._installed_custom_voices()
        short = ""
        if language:
            norm = language.strip().lower().replace("_", "-").split("-", 1)[0]
            if norm and norm not in ("auto", "automatic", "unknown", "und"):
                short = norm
        catalog_list = [
            m for m, b in installed.items() if not short or b.language == short
        ]
        custom_list = [
            name
            for name in custom
            if name not in installed
            and (not short or self._custom_voice_language(name) == short)
        ]
        return [*catalog_list, *custom_list]

    def _voice_language(self, model_id: str) -> str:
        from dodaios.speech.local_models import SHERPA_BUNDLES

        bundle = SHERPA_BUNDLES.get(model_id)
        if bundle is not None and bundle.language:
            return bundle.language
        return self._custom_voice_language(model_id) or "en"

    def _effective_speed(self, model_language: str, *, sherpa2: bool) -> float:
        base = (
            0.90
            if sherpa2 and model_language == "fr" and not self._speed_explicit
            else self._speed
        )
        return self._dsp.compensated_speed(base)

    def _encode_samples(
        self,
        samples: Any,
        dsp_holder: list[PiperDspProcessor | None],
        sample_rate: int,
    ) -> bytes:
        if self._dsp.is_neutral:
            return pcm16(samples)
        processor = dsp_holder[0]
        if processor is None:
            processor = PiperDspProcessor(self._dsp, sample_rate or 22_050)
            dsp_holder[0] = processor
        return pcm16(processor.process(samples))

    def _resolve_model_files(self, model_id: str) -> tuple[Path | None, Path | None, Path | None]:
        custom_dir = self._installed_custom_voices().get(model_id)
        if custom_dir is not None:
            onnx = next(iter(sorted(custom_dir.glob("*.onnx"))), None)
            return onnx, custom_dir / "tokens.txt", custom_dir / "espeak-ng-data"
        from dodaios.speech.sherpa_models import model_paths

        paths = model_paths(model_id)
        onnx = next((p for name, p in paths.items() if name.endswith(".onnx")), None)
        return onnx, paths.get("tokens.txt"), paths.get("espeak-ng-data")

    # -- engine -------------------------------------------------------------
    def _build_engine(self, model_id: str) -> Any:
        from dodaios.speech.local_models import import_runtime

        try:
            # Loaded through the readiness module, so a runtime that does not
            # load also stops the card from saying "ready".
            sherpa_onnx = import_runtime(
                "sherpa-onnx",
                needs=(
                    "OfflineTts",
                    "OfflineTtsConfig",
                    "OfflineTtsModelConfig",
                    "OfflineTtsVitsModelConfig",
                ),
            )
        except ImportError as exc:
            raise RuntimeError(
                "The local speech runtime (sherpa-onnx) is not installed or "
                f"cannot be loaded ({exc}), so the on-device voice cannot "
                "speak. Install it from the API-Keys view."
            ) from exc

        onnx, tokens, data_dir = self._resolve_model_files(model_id)
        if onnx is None or tokens is None or data_dir is None:
            raise RuntimeError(f"Voice '{model_id}' is not catalogued correctly.")
        missing = [p.name for p in (onnx, tokens, data_dir) if not p.exists()]
        if missing:
            raise RuntimeError(
                f"The voice '{model_id}' is not fully downloaded (missing: "
                f"{', '.join(missing)}). Download it from the API-Keys view."
            )

        # sherpa-onnx >= 2.0 needs explicit phonemes for legacy Piper voices.
        if _sherpa_major_version(sherpa_onnx) >= 2:
            if shutil.which("espeak-ng") is None:
                raise RuntimeError(
                    "Piper with sherpa-onnx 2 requires eSpeak NG for "
                    "text phonemization. Install espeak-ng to enable local TTS."
                )

        log.info("Loading local Piper voice %s", model_id)
        config = sherpa_onnx.OfflineTtsConfig(
            model=sherpa_onnx.OfflineTtsModelConfig(
                vits=sherpa_onnx.OfflineTtsVitsModelConfig(
                    model=str(onnx),
                    tokens=str(tokens),
                    # espeak-ng's phoneme rules: how letters become sounds. A
                    # Piper voice cannot speak without them.
                    data_dir=str(data_dir),
                ),
                num_threads=self._num_threads,
                provider="cpu",
            ),
        )
        return sherpa_onnx.OfflineTts(config)

    @staticmethod
    def _phonemize(text: str, language_code: str) -> list[list[int]]:
        """Run an external eSpeak NG frontend for sherpa-onnx 2.x.

        Reject unknown IPA characters rather than emitting silent audio.
        This synchronous helper runs in the existing synthesis worker thread.
        """
        from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

        language = language_code.lower().replace("_", "-")
        voice_language = language.split("-", 1)[0]
        if shutil.which("espeak-ng") is None:
            raise RuntimeError("eSpeak NG is required for local Piper TTS.")
        # The text goes on stdin, never as an argument: a clause starting with
        # "-" (a Markdown bullet) was read as an option and returned nothing,
        # which ended the whole answer mid-way (BC-250 2026-10-29).
        result = subprocess.run(  # noqa: S603 - fixed executable and arguments
            ["espeak-ng", "-q", "-v", voice_language, "--ipa", "--stdin"],
            input=text,
            capture_output=True,
            text=True,
            encoding="utf-8",
            creationflags=NO_WINDOW_CREATIONFLAGS,
            timeout=15,
            check=True,
        )
        # sherpa-onnx expects one outer group per synthesis segment: supplying
        # one group per word can end playback after the first. Inside that one
        # group the word spaces and the stress marks stay. Piper voices are
        # trained on eSpeak IPA with both (the French voice maps ' ' to id 3
        # and 'ˈ' 'ˌ' to 120 and 121); without them a clause is read as one
        # long word, too fast and with swallowed words (BC-250 2026-10-29,
        # siwis: 12-18 % shorter, round-trip word error 32 % against 11 %).
        ipa = " ".join(result.stdout.split())
        if not ipa:
            raise RuntimeError("eSpeak NG did not return phonemes for Piper.")
        return [[ord(char) for char in ipa]]

    @staticmethod
    def _prosody_segments(text: str) -> list[tuple[str, int]]:
        """Split on clause punctuation; delay is milliseconds AFTER segment.

        Never split on whitespace: sherpa 2 needs one phoneme group per
        generated clause, not one group per individual word.
        """
        protected = re.sub(r"(?<=\d)\.(?=\d)", "∯", text)
        parts = re.findall(r"[^,;:!?。！？.]+[,;:!?。！？.]?|[^,;:!?。！？.]+$", protected)
        segments: list[tuple[str, int]] = []
        for part in parts:
            chunk = part.replace("∯", ".").strip()
            # Nothing to say (a lone mark, a list dash): skip it rather than
            # fail the whole answer on a clause without phonemes.
            if not any(char.isalnum() for char in chunk):
                continue
            punctuation = chunk[-1]
            pause = 310 if punctuation in ".!?。！？" else 170 if punctuation in ",;:" else 0
            segments.append((chunk, pause))
        return segments or [(text, 0)]

    async def _engine_for(self, model_id: str) -> Any:
        engine = self._engines.get(model_id)
        if engine is not None:
            return engine
        async with self._load_lock:
            engine = self._engines.get(model_id)
            if engine is None:
                engine = await asyncio.to_thread(self._build_engine, model_id)
                self._engines[model_id] = engine
        return engine

    # -- synthesis ----------------------------------------------------------
    async def synthesize(
        self,
        text: str,
        voice: str | None = None,
        language_code: str | None = None,
    ) -> AsyncIterator[AudioChunk]:
        """Speak *text* with the voice matching this turn's output language."""
        spoken = _speech_text(text)
        if not spoken:
            return
        model_id = self._resolve_voice(voice, language_code)
        if model_id is None:
            raise RuntimeError(
                "No local voice is downloaded yet, so the on-device voice cannot "
                "speak. Download the voices from the API-Keys view, or switch "
                "voice output to a provider you have a key for."
            )
        engine = await self._engine_for(model_id)
        model_language = self._voice_language(model_id)
        sample_rate = int(getattr(engine, "sample_rate", 0) or 0)
        chunks: queue.Queue[bytes | object] = queue.Queue(maxsize=8)
        end = object()
        stopped = threading.Event()
        failure: list[Exception] = []
        emitted = threading.Event()
        dsp_holder: list[PiperDspProcessor | None] = [None]

        def _put(value: bytes | object) -> bool:
            while not stopped.is_set():
                try:
                    chunks.put(value, timeout=0.05)
                    return True
                except queue.Full:
                    # Consumer is just behind — retry until stopped, not an error.
                    continue
            return False

        nonlocal_rate = [sample_rate]

        def _generate() -> None:
            try:
                sherpa2 = _sherpa_major_version() >= 2
                effective_speed = self._effective_speed(model_language, sherpa2=sherpa2)
                segments = (
                    self._prosody_segments(spoken)
                    if sherpa2 and model_language == "fr"
                    else [(spoken, 0)]
                )
                for index, (segment, pause_ms) in enumerate(segments):
                    if stopped.is_set():
                        break
                    segment_emitted = threading.Event()

                    def segment_callback(
                        samples: Any,
                        progress: float,
                        segment_emitted: threading.Event = segment_emitted,
                    ) -> int:
                        data = self._encode_samples(samples, dsp_holder, nonlocal_rate[0])
                        if data:
                            emitted.set()
                            segment_emitted.set()
                            if not _put(data):
                                return 0
                        # sherpa-onnx: 1 continues generation, 0 cancels it.
                        return 0 if stopped.is_set() else 1

                    if sherpa2:
                        import sherpa_onnx  # only required for real sherpa 2 engines

                        options = sherpa_onnx.GenerationConfig()
                        options.speed = effective_speed
                        options.phoneme_codepoints = self._phonemize(segment, model_language)
                        try:
                            audio = engine.generate(segment, options, callback=segment_callback)
                        except TypeError as exc:
                            if not any(
                                m in str(exc).lower()
                                for m in (
                                    "callback",
                                    "incompatible function arguments",
                                    "unexpected keyword",
                                )
                            ):
                                raise
                            audio = engine.generate(segment, options)
                    else:
                        try:
                            audio = engine.generate(
                                segment, 0, effective_speed, callback=segment_callback
                            )
                        except TypeError as exc:
                            if not any(
                                m in str(exc).lower()
                                for m in (
                                    "callback",
                                    "incompatible function arguments",
                                    "unexpected keyword",
                                )
                            ):
                                raise
                            audio = engine.generate(segment, 0, effective_speed)

                    if not sample_rate:
                        rate = int(getattr(audio, "sample_rate", 0) or 0)
                        if rate:
                            nonlocal_rate[0] = rate
                    if not segment_emitted.is_set():
                        data = self._encode_samples(
                            getattr(audio, "samples", ()), dsp_holder, nonlocal_rate[0]
                        )
                        if data:
                            emitted.set()
                            segment_emitted.set()
                            _put(data)
                    if not segment_emitted.is_set():
                        raise RuntimeError(
                            f"Local Piper voice '{model_id}' generated no audio "
                            f"for segment {index + 1}."
                        )
                    # Pauses between completed clauses only; trailing pause is unnecessary.
                    if index + 1 < len(segments) and pause_ms and not stopped.is_set():
                        rate = nonlocal_rate[0] or int(getattr(engine, "sample_rate", 0) or 0)
                        if rate <= 0:
                            raise RuntimeError("Cannot insert speech pause without sample rate.")
                        _put(bytes(int(rate * pause_ms / 1000) * 2))
            except Exception as exc:  # broad-except: forwarded to async owner
                log.debug("_generate: forwarded to async owner", exc_info=True)
                failure.append(exc)
            finally:
                _put(end)

        worker = asyncio.create_task(asyncio.to_thread(_generate), name="piper-tts")
        self._workers.add(worker)
        worker.add_done_callback(self._workers.discard)
        self.last_voice = model_id
        self.last_voice_provider = self.name
        try:
            while True:
                item = await asyncio.to_thread(chunks.get)
                if item is end:
                    break
                assert isinstance(item, bytes)
                rate = nonlocal_rate[0] or int(getattr(engine, "sample_rate", 0) or 0)
                if rate <= 0:
                    raise RuntimeError("The local voice returned no sample rate.")
                yield AudioChunk(
                    pcm=item,
                    sample_rate=rate,
                    timestamp_ns=0,
                    channels=1,
                )
            await worker
            if failure:
                raise failure[0]
            if not emitted.is_set():
                raise RuntimeError(
                    f"Local Piper voice '{model_id}' generated no audio. "
                    "Check its phonemization frontend, lexicon and model."
                )
        finally:
            stopped.set()
            # A cancelled reader may still be blocked in chunks.get() on an
            # executor thread, and the producer no longer puts `end` once
            # stopped. Wake it, or asyncio.run() waits for it forever on exit.
            with suppress(queue.Full):
                chunks.put_nowait(end)
            if not worker.done():
                with suppress(TimeoutError):
                    await asyncio.wait_for(asyncio.shield(worker), timeout=1.0)

    async def _ensure_client(self) -> None:
        """Warm-up hook the speech pipeline calls; loads the default voice.

        Kept cheap and failure-tolerant: warming is an optimisation, and a host
        with no voices downloaded must still boot and tell the user why it
        cannot speak when a turn actually needs it.
        """
        model_id = self._resolve_voice(None, None)
        if model_id is None:
            return
        try:
            await self._engine_for(model_id)
        except Exception as exc:  # broad-except: warm-up must never break boot
            log.debug("Local voice warm-up skipped (%s).", exc)

    async def aclose(self) -> None:
        """Drop the loaded voices so a switched-away provider frees its memory."""
        # Native generation must finish before releasing engine references.
        # A cancelled caller may have left the worker draining in the background.
        if self._workers:
            await asyncio.gather(*tuple(self._workers), return_exceptions=True)
        self._engines.clear()


def voice_files(model_id: str) -> dict[str, Path]:
    """Paths of one voice's files — exposed for diagnostics and tests."""
    from dodaios.speech.sherpa_models import model_paths

    return model_paths(model_id)


# -- shared with the other sherpa-onnx voices --------------------------------
# The Kokoro provider reaches the local model catalog through these, so the one
# plugin -> speech dependency stays in this module (scripts/ci/check_layers.py).


def bundle_installed(model_id: str) -> bool:
    """Whether the catalogued bundle *model_id* is completely on disk."""
    from dodaios.speech.local_models import bundle_present

    return bundle_present(model_id)


def load_sherpa_runtime(needs: tuple[str, ...]) -> Any:
    """The sherpa-onnx module, loaded through the readiness probe.

    Raises ``RuntimeError`` with the sentence a user can act on when the runtime
    is missing or does not load.
    """
    from dodaios.speech.local_models import import_runtime

    try:
        return import_runtime("sherpa-onnx", needs=needs)
    except ImportError as exc:
        raise RuntimeError(
            "The local speech runtime (sherpa-onnx) is not installed or "
            f"cannot be loaded ({exc}), so the on-device voice cannot "
            "speak. Install it from the API-Keys view."
        ) from exc


def sherpa_major_version() -> int:
    """Major version of the loaded sherpa-onnx runtime."""
    return _sherpa_major_version()


def speech_text(text: str) -> str:
    """The words of *text* without Markdown, on one line."""
    return _speech_text(text)

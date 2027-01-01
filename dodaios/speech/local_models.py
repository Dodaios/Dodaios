"""On-disk truth about the OPTIONAL local speech engines and their models.

Why this module exists — the 2026-07-03 lesson. A user-selectable
"Faster-Whisper (local)" STT card already shipped once and had to be REMOVED
(v1.0.1) for two reasons, both of which were the same defect wearing different
clothes: **the UI asserted a readiness nobody had verified.** The card reported
"ready" on a base install where the engine package was never installed, and its
model picker listed every Whisper checkpoint regardless of what had actually
been downloaded. Picking it produced a provider that could not transcribe a
single word.

So the local providers get exactly one gate, and this is it. Nothing may claim a
local engine is usable except by asking here, and every answer separates the two
independent facts a local path needs:

* **engine** — is the inference runtime importable in THIS interpreter
  (``faster_whisper`` / ``sherpa_onnx``)? Both are opt-in extras the cloud-first
  base install deliberately omits, so on a fresh install
  the honest answer is "no".
* **model** — are the weights on disk? An installed engine with no weights is
  not readiness; it is a download away from it, and saying so is the whole
  point.

Design contract, mirroring ``dodaios.setup.model_report``:

- **Read-only and network-free.** Probing must never download: the Whisper probe
  uses ``local_files_only``, the sherpa probe is a directory check. A status
  route polls these, so a probe that reached the network would turn a UI refresh
  into a multi-gigabyte surprise.
- **Best-effort, never raising.** Every probe degrades to "absent". An uncertain
  answer is "not ready" — that is the fail-closed direction, because claiming
  readiness we cannot prove is the exact bug this module exists to prevent.
- **Capability, never hardware or provider names** (AP-21). Nothing here asks
  what GPU is installed or which vendor a provider belongs to.
"""

from __future__ import annotations

import ast
import importlib
import importlib.util
import logging
import os
import sys
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Literal

log = logging.getLogger("dodaios.speech.local_models")

#: Import names of the two optional local inference runtimes. These are module
#: names for ``find_spec``, NOT pip requirement strings — the installable
#: specifier lives with the install route that pins it to the ``[local-voice]``
#: extra, so the two never drift apart in opposite directions.
FASTER_WHISPER_MODULE = "faster_whisper"
SHERPA_ONNX_MODULE = "sherpa_onnx"

Runtime = Literal["faster-whisper", "sherpa-onnx"]

# Keep the cache probe aligned with faster-whisper.utils.download_model. Its
# snapshot filter deliberately excludes repository documentation and metadata.
_WHISPER_MODEL_ALLOW_PATTERNS = (
    "config.json",
    "preprocessor_config.json",
    "model.bin",
    "tokenizer.json",
    "vocabulary.*",
)
_WHISPER_MODEL_REQUIRED_FILES = ("config.json", "model.bin", "tokenizer.json")
# Cache issue for a checkpoint that was never downloaded: the common first-run
# state, which gets the plain "download it once" sentence instead of a file list.
_WHISPER_NOT_DOWNLOADED = "the model has not been downloaded yet"

#: Runtime id -> module to probe. A runtime the app does not know about is
#: reported absent rather than guessed at.
_RUNTIME_MODULES: dict[str, str] = {
    "faster-whisper": FASTER_WHISPER_MODULE,
    "sherpa-onnx": SHERPA_ONNX_MODULE,
}

#: Runtime id -> why its last real load failed in this process. The cheap probe
#: (``runtime_installed``) only looks for the package; a provider that then
#: fails to load it writes the reason here, and from that moment the card says
#: so instead of "ready". Emptied by a load that works and by a new install.
_LOAD_FAILURES: dict[str, str] = {}


@dataclass(frozen=True, slots=True)
class LocalModelStatus:
    """Whether one local provider can actually run right now, and if not, why.

    ``ready`` is deliberately the conjunction of both facts rather than a third
    stored flag: a single source of truth cannot contradict itself.
    """

    #: Which inference runtime this provider needs.
    runtime: str
    #: The runtime package is importable in this interpreter.
    engine_installed: bool
    #: The weights this provider would load are on disk.
    model_present: bool
    #: Human-readable model name, for the UI and for log lines.
    model_label: str
    #: One honest English sentence explaining the state — shown verbatim in the
    #: provider card, so it must read as an answer, not a status code.
    detail: str

    @property
    def ready(self) -> bool:
        """True only when the engine AND its weights are both usable."""
        return self.engine_installed and self.model_present


@dataclass(frozen=True)
class AcceleratorStatus:
    """Whether the local recognizer will really run on the GPU it was asked for.

    ``requested`` is the configured device (``[stt].device``), ``effective`` the
    one the engine will actually build on once it loads, ``reason`` a stable
    code for the difference (``""`` when there is none):

    * ``not_requested`` — the config asks for the CPU;
    * ``unsupported_os`` — no CUDA on this platform (macOS);
    * ``cuda_libraries_missing`` — the cuBLAS/cuDNN wheels are not in this
      interpreter, so the load fails and the provider self-heals onto the CPU
      (the live 2026-08-22 finding: 36 silent CPU fallbacks in one log);
    * ``gpu_probe_failed`` — the libraries are there but the out-of-process
      inference probe recorded a hang (AP-25);
    * ``unverified`` — libraries present, no probe verdict on disk yet; the
      engine will try the GPU.

    ``installable`` says whether the in-app installer can fix the reason.
    """

    requested: str
    effective: str
    reason: str
    libraries_present: bool
    verified: bool | None
    installable: bool
    detail: str


def accelerator_status(runtime: str, *, requested_device: str) -> AcceleratorStatus | None:
    """GPU truth for *runtime*, or ``None`` for a runtime that never uses CUDA.

    Cheap: an on-disk library look plus the cached probe verdict — never a
    CUDA call, never the blocking probe (AP-26). Only the CTranslate2 runtime
    has a GPU path today; the ONNX-Runtime providers run on the CPU by design
    and report nothing here rather than a misleading "CPU fallback".
    """
    if runtime != "faster-whisper":
        return None
    requested = (requested_device or "cpu").strip().lower() or "cpu"
    try:
        from dodaios.plugins.stt.fwhisper import cuda_runtime_libraries_present

        libraries = cuda_runtime_libraries_present()
    except Exception as exc:  # noqa: BLE001 — a probe failure reads as "absent"
        log.debug("CUDA library probe failed (%s); reporting absent.", exc)
        libraries = False
    verified: bool | None = None
    try:
        from dodaios.plugins.stt import wake_gpu_probe_cached

        verified = wake_gpu_probe_cached()
    except Exception as exc:  # noqa: BLE001 — no verdict is an honest state
        log.debug("GPU probe cache unreadable (%s); treating as unprobed.", exc)
        verified = None

    if requested == "cpu":
        return AcceleratorStatus(
            requested=requested,
            effective="cpu",
            reason="not_requested",
            libraries_present=libraries,
            verified=verified,
            installable=False,
            detail="Runs on the CPU, as configured.",
        )
    if sys.platform == "darwin":
        return AcceleratorStatus(
            requested=requested,
            effective="cpu",
            reason="unsupported_os",
            libraries_present=False,
            verified=None,
            installable=False,
            detail="There is no CUDA on macOS — the local recognizer runs on the CPU here.",
        )
    if not libraries:
        return AcceleratorStatus(
            requested=requested,
            effective="cpu",
            reason="cuda_libraries_missing",
            libraries_present=False,
            verified=verified,
            installable=True,
            detail=(
                "The GPU libraries (cuBLAS/cuDNN) are not installed in this app, "
                "so the local recognizer falls back to the CPU — roughly eight "
                "times slower. Install them from here (about 700 MB, once)."
            ),
        )
    if verified is False:
        return AcceleratorStatus(
            requested=requested,
            effective="cpu",
            reason="gpu_probe_failed",
            libraries_present=True,
            verified=False,
            installable=False,
            detail=(
                "The GPU libraries are installed, but a real test run on this "
                "GPU hung, so the recognizer stays on the CPU until the runtime "
                "changes."
            ),
        )
    return AcceleratorStatus(
        requested=requested,
        effective=requested,
        reason="" if verified else "unverified",
        libraries_present=True,
        verified=verified,
        installable=False,
        detail=(
            f"Runs on the GPU ({requested}) — verified with a real test run."
            if verified
            else f"The GPU ({requested}) is requested and its libraries are present. "
            "The first decode will check whether it works."
        ),
    )


def runtime_installed(runtime: str) -> bool:
    """True when *runtime*'s inference package is importable here.

    ``find_spec`` rather than a real import: this runs on status polls and on
    the provider-list path, and importing ctranslate2/onnxruntime eagerly would
    put a heavy load on a route that only asked a question (AP-26).

    Two things a bare ``find_spec`` gets wrong are answered here. A folder an
    interrupted uninstall left behind is importable as an empty namespace
    package, and a package that is there but failed to load cannot run either:
    both read as "not installed".
    """
    module = _RUNTIME_MODULES.get(runtime)
    if module is None:
        log.debug("Unknown local runtime %r -- reporting absent.", runtime)
        return False
    if runtime in _LOAD_FAILURES:
        return False
    try:
        spec = importlib.util.find_spec(module)
    except Exception as exc:  # noqa: BLE001 — a broken sys.path is "not installed"
        log.debug("Probe for local runtime %r failed: %s", runtime, exc)
        return False
    # A namespace package has no file of its own: no code, so no engine.
    return spec is not None and spec.origin not in (None, "namespace")


def runtime_load_failure(runtime: str) -> str | None:
    """Why *runtime* failed to load in this process, or None if it has not."""
    return _LOAD_FAILURES.get(runtime)


def forget_runtime_load_failure(runtime: str) -> None:
    """Let the next probe look again, after an install changed the files."""
    _LOAD_FAILURES.pop(runtime, None)


def import_runtime(runtime: str, *, needs: tuple[str, ...] = ()) -> Any:
    """Import *runtime* for real and return its module. Raises ``ImportError``.

    The one place a provider loads its engine, so a failure is remembered for
    the readiness probe: the card must not keep saying "ready" over a runtime
    that just refused to load. *needs* names the module attributes the caller
    is about to use; a module without them is as unusable as a missing one.
    """
    module_name = _RUNTIME_MODULES.get(runtime)
    if module_name is None:
        raise ImportError(f"'{runtime}' is not a local speech runtime.")
    try:
        module = importlib.import_module(module_name)
        missing = [name for name in needs if not hasattr(module, name)]
        if missing:
            raise ImportError(
                f"{module_name} is on this machine but incomplete "
                f"(no {', '.join(missing)})."
            )
    except Exception as exc:  # noqa: BLE001 — a native library can fail in many ways
        # A package that was simply never installed needs no note: the cheap
        # probe sees that by itself, also after the package arrives later.
        absent = isinstance(exc, ModuleNotFoundError) and exc.name == module_name
        if not absent:
            reason = " ".join(f"{type(exc).__name__}: {exc}".split())[:300]
            _LOAD_FAILURES[runtime] = reason
            log.warning("Local speech runtime %s could not be loaded: %s", runtime, reason)
        if isinstance(exc, ImportError):
            raise
        raise ImportError(f"{module_name} could not be loaded: {exc}") from exc
    _LOAD_FAILURES.pop(runtime, None)
    return module


def _runtime_missing_detail(runtime: str, *, never_installed: str) -> str:
    """The card's sentence for a runtime that cannot be used right now."""
    reason = runtime_load_failure(runtime)
    if reason is None:
        return never_installed
    return (
        "The local speech runtime is on this machine but could not be loaded "
        f"({reason}). Install it again from here."
    )


def whisper_model_cached(name: str) -> bool:
    """True when faster-whisper checkpoint *name* is already in the HF cache.

    Pure cache lookup — ``local_files_only`` guarantees no network call. Any
    failure (not cached, engine missing, unfamiliar cache layout) reads as
    "not present", which is the fail-closed direction for a readiness claim.
    """
    return _whisper_model_cache_issue(name) is None


def _whisper_model_cache_issue(name: str) -> str | None:
    """Explain why a faster-whisper checkpoint is not usable from the cache."""
    if not name.strip():
        return "no model was selected"
    try:
        directory = Path(name)
        if not directory.is_dir():
            # Importing even faster_whisper.utils executes the package initializer
            # and loads CTranslate2/Transformers. Read its literal alias table as
            # data instead, so status polls never initialize inference (RUB-37).
            repo_id = name
            if "/" not in name:
                spec = importlib.util.find_spec("faster_whisper")
                if spec is None or spec.origin is None:
                    return "the faster-whisper runtime could not be located"
                source = Path(spec.origin).with_name("utils.py").read_text(encoding="utf-8")
                aliases = {}
                for node in ast.parse(source).body:
                    if isinstance(node, ast.Assign) and any(
                        isinstance(target, ast.Name) and target.id == "_MODELS"
                        for target in node.targets
                    ):
                        aliases = ast.literal_eval(node.value)
                        break
                repo_id = aliases.get(name, "")
                if not isinstance(repo_id, str) or not repo_id:
                    return "the model name is not available in the installed faster-whisper runtime"
            from huggingface_hub import snapshot_download
            from huggingface_hub.errors import LocalEntryNotFoundError

            try:
                directory = Path(
                    snapshot_download(
                        repo_id,
                        local_files_only=True,
                        allow_patterns=list(_WHISPER_MODEL_ALLOW_PATTERNS),
                    )
                )
            except LocalEntryNotFoundError:
                log.debug("Whisper checkpoint %r has not been downloaded yet", name)
                return _WHISPER_NOT_DOWNLOADED
        # A snapshot directory alone can be a partial download. The tokenizer
        # must also be local, otherwise the recognizer fetches one during boot.
        missing = [
            file
            for file in _WHISPER_MODEL_REQUIRED_FILES
            if not (directory / file).is_file() or (directory / file).stat().st_size == 0
        ]
        if not any(
            file.is_file() and file.stat().st_size > 0 for file in directory.glob("vocabulary.*")
        ):
            missing.append("vocabulary.*")
        if missing:
            return f"missing or empty model files: {', '.join(missing)}"
        return None
    except Exception as exc:  # noqa: BLE001 — an uncertain cache is not ready
        log.debug("Whisper checkpoint %r is not cached locally: %s", name, exc)
        return "the required model files could not be read from the local cache"


def models_root(data_dir: str | None = None) -> Path:
    """Directory holding the locally downloaded speech models.

    Honours the same ``JARVIS__MEMORY__DATA_DIR`` seam as the wake-model
    fetcher, so a headless install that relocated its data dir (ADR-0027) keeps
    every model in one place instead of scattering them across two conventions.
    Without either, the runtime data dir (``JARVIS_DATA_DIR`` or
    ``<checkout>/data``), never the cwd (#458).
    """
    base = data_dir or os.environ.get("JARVIS__MEMORY__DATA_DIR")
    if not base:
        from dodaios.core.paths import runtime_data_dir

        base = str(runtime_data_dir())
    return Path(base) / "models"


def sherpa_model_dir(model_id: str, *, data_dir: str | None = None) -> Path:
    """Where the sherpa-onnx bundle for *model_id* is unpacked."""
    return models_root(data_dir) / model_id


def sherpa_model_present(
    model_id: str,
    *,
    data_dir: str | None = None,
    required_files: tuple[str, ...] = (),
) -> bool:
    """True when *model_id*'s ONNX bundle is unpacked and complete on disk.

    A partially-extracted bundle (interrupted download, killed process) is the
    realistic failure here, and it must not read as ready — an incomplete
    directory would fail at model-load time with a stack trace instead of an
    honest "download it again". So presence means: the directory exists AND
    every file the loader needs is in it. With no ``required_files`` given, the
    weaker "directory holds at least one .onnx file" test applies.
    """
    directory = sherpa_model_dir(model_id, data_dir=data_dir)
    try:
        if not directory.is_dir():
            return False
        if required_files:
            # ``exists``, not ``is_file``: a Piper voice's ``espeak-ng-data`` is
            # a DIRECTORY of phoneme rules, and requiring a file here reported
            # every correctly-downloaded voice as missing.
            missing = [f for f in required_files if not (directory / f).exists()]
            if missing:
                log.debug(
                    "Local model %r is incomplete -- missing %s.",
                    model_id,
                    ", ".join(missing),
                )
                return False
            return True
        return any(directory.glob("*.onnx"))
    except Exception as exc:  # noqa: BLE001 — an unreadable dir is not ready
        log.debug("Probe for local model %r failed: %s", model_id, exc)
        return False


def whisper_status(model: str) -> LocalModelStatus:
    """Readiness of the local Whisper voice-input path for checkpoint *model*.

    The three states a user can actually be in, each with the sentence that
    tells them what to do next.
    """
    engine = runtime_installed("faster-whisper")
    cache_issue = _whisper_model_cache_issue(model) if engine else None
    cached = engine and cache_issue is None
    if not engine:
        detail = _runtime_missing_detail(
            "faster-whisper",
            never_installed=(
                "The local speech engine is not installed yet. Install it from here "
                "to transcribe on this machine without an API key."
            ),
        )
    elif cache_issue == _WHISPER_NOT_DOWNLOADED:
        detail = (
            f"The engine is installed, but the {model} model still has to be downloaded"
            + (" (about 3 GB, once)." if model == WHISPER_VOICE_MODEL else ".")
        )
    elif cache_issue is not None:
        detail = f"The engine is installed, but the {model} model is not ready: {cache_issue}."
    else:
        detail = f"Ready — {model} runs entirely on this machine."
    return LocalModelStatus(
        runtime="faster-whisper",
        engine_installed=engine,
        model_present=cached,
        model_label=model,
        detail=detail,
    )


def bundle_present(model_id: str, *, data_dir: str | None = None) -> bool:
    """True when the catalogued bundle *model_id* is complete on disk."""
    bundle = SHERPA_BUNDLES.get(model_id)
    if bundle is None:
        return False
    return sherpa_model_present(model_id, data_dir=data_dir, required_files=bundle.required_files)


def sherpa_status(
    model_ids: tuple[str, ...],
    *,
    model_label: str,
    download_size: str,
    data_dir: str | None = None,
) -> LocalModelStatus:
    """Readiness of a sherpa-onnx backed local provider (STT or TTS).

    ALL of *model_ids* must be present. For the local voice that means one
    voice per supported language: a provider that can only answer in German is
    not ready for an assistant whose reply language follows the conversation.
    """
    engine = runtime_installed("sherpa-onnx")
    present = (
        all(bundle_present(mid, data_dir=data_dir) for mid in model_ids)
        if engine and model_ids
        else False
    )
    if not engine:
        detail = _runtime_missing_detail(
            "sherpa-onnx",
            never_installed=(
                "The local speech runtime is not installed yet. Install it from here "
                "to run this model on your own machine."
            ),
        )
    elif not present:
        detail = (
            f"The runtime is installed, but {model_label} still has to be "
            f"downloaded ({download_size}, once)."
        )
    else:
        detail = f"Ready — {model_label} runs entirely on this machine."
    return LocalModelStatus(
        runtime="sherpa-onnx",
        engine_installed=engine,
        model_present=present,
        model_label=model_label,
        detail=detail,
    )


# ---------------------------------------------------------------------------
# The catalog — which local providers exist and what each one needs on disk
# ---------------------------------------------------------------------------
# ONE declaration shared by the provider card, the activation gate, the download
# route and the plugins themselves. A second list anywhere would be the BUG-008
# shape (the same fact spelled twice, drifting apart), and here it would drift
# into precisely the lie this module exists to prevent: a card offering a model
# the downloader never fetches.


@dataclass(frozen=True, slots=True)
class SherpaBundle:
    """One downloadable ONNX model bundle: where it comes from, what it is.

    Three shapes, because the upstreams differ: an ASR model is a handful of
    loose files in a model repo, a Piper voice is a tar.bz2 whose payload
    includes a 390-file phoneme-data directory that would be absurd to fetch one
    file at a time, and the speaker model is one loose file in a release.
    Exactly one of ``archive_url`` / ``hf_repo`` / ``file_url`` is set.
    """

    #: Directory name under ``data/models/`` — also how every other layer names
    #: this bundle.
    model_id: str
    #: Human-readable name for the UI.
    label: str
    #: Files that must be present for the bundle to count as complete. Doubles
    #: as the download list for ``hf_repo`` bundles, so a bundle can never be
    #: declared ready against a shorter list than the one that was fetched.
    required_files: tuple[str, ...]
    #: A tar.bz2 whose single top-level directory is stripped on extraction.
    archive_url: str | None = None
    #: A HuggingFace repo whose ``required_files`` are fetched individually.
    hf_repo: str | None = None
    #: One file, saved as the single entry of ``required_files``.
    file_url: str | None = None
    #: SHA-256 of the file behind ``archive_url`` or ``file_url``; the download is refused
    #: when it differs. Empty means not pinned. Only an archive whose digest a
    #: second source confirms is pinned (see ``_PIPER_ARCHIVE_SHA256``): the
    #: upstream project replaces these release files in place now and then, so
    #: a pin holds until the next upload and then stops that download until it
    #: is renewed.
    sha256: str = ""
    #: Voice bundles only: the language it speaks and the voice's gender, so the
    #: per-turn voice pick can stay consistent across a language switch (a voice
    #: that changes sex mid-conversation is BUG-086's shape).
    language: str = ""
    gender: str = ""


@dataclass(frozen=True, slots=True)
class LocalProvider:
    """A provider that runs on this machine, and what it needs to do so."""

    #: Matches the ``jarvis.stt`` / ``jarvis.tts`` entry-point name AND the
    #: ProviderSpec id, so no layer has to translate between two vocabularies.
    provider_id: str
    #: "stt" or "tts" — which tier the card belongs to.
    tier: str
    #: Which inference runtime must be importable.
    runtime: str
    #: Whisper checkpoint name, or the directory name of an unpacked sherpa
    #: bundle under ``data/models/``.
    model_id: str
    #: What to call the model in the UI.
    model_label: str
    #: Download size, phrased for a human ("about 3 GB").
    download_size: str
    #: The pip requirement that provides ``runtime``. Declared HERE, next to the
    #: model it powers, so the in-app installer and the ``[local-voice]`` extra
    #: in pyproject.toml can be checked against one another instead of drifting
    #: apart in two files that never meet.
    pip_package: str
    #: Bundle ids this provider needs on disk, in download order. Usually one;
    #: a local TTS needs one voice PER LANGUAGE, because a Piper voice speaks
    #: exactly one — and a provider that can only answer in German is not a
    #: usable voice for a multilingual assistant. Empty for Whisper, whose
    #: engine manages its own cache.
    bundles: tuple[str, ...] = ()


#: The Whisper checkpoint the local voice-input card offers. ONE checkpoint, not
#: a picker over all seven: the removed 2026-07-03 card listed every size
#: regardless of what was downloaded, and a list of mostly-absent options is a
#: worse answer than one option that is actually there. ``large-v3`` is the
#: accuracy pick (the multilingual full model) — the wake word keeps its own,
#: much smaller checkpoint via ``[stt].wake_model`` and is untouched by this.
WHISPER_VOICE_MODEL = "large-v3"

#: pip requirement for the CTranslate2-backed Whisper engine. Torch-free,
#: cross-platform wheels; the cloud-first base install omits it on purpose
#:, which is why it can be installed from inside the app.
FASTER_WHISPER_PACKAGE = "faster-whisper>=1.0"

#: pip requirement for the ONNX-Runtime speech stack (Apache-2.0, torch-free,
#: wheels for Windows/macOS/Linux). The FLOOR IS LOAD-BEARING: multilingual
#: Nemotron needs the ``prompt_index`` encoder input that landed in 1.13.3
#: (PR #3671, released 2026-06-15). An older wheel loads the same files and
#: then transcribes every language as English — a silent wrong answer, which is
#: worse than a refusal, so the version is pinned rather than hoped for.
SHERPA_ONNX_PACKAGE = "sherpa-onnx>=1.13.3,<2"

#: The multilingual Nemotron 3.5 streaming bundle, int8-quantised at a 560 ms
#: chunk. Choices worth stating: MULTILINGUAL (the ``-en-`` sibling would
#: mangle German into English words, the same trap the English-only Whisper
#: checkpoints carry), int8 (about a third of the size, and this must run on a
#: machine with no GPU), and 560 ms (the middle of the offered 80–1120 ms
#: chunk sizes: low enough to feel live, long enough that accuracy holds).
NEMOTRON_MODEL_ID = "nemotron-3.5-asr-streaming-0.6b-560ms-int8"
NEMOTRON_HF_REPO = "csukuangfj2/sherpa-onnx-nemotron-3.5-asr-streaming-0.6b-560ms-int8-2026-06-11"

#: Parakeet TDT 0.6B v3, int8: the fast one-pass recognizer. One archive from
#: the sherpa-onnx project's releases, 25 European languages, CPU only.
PARAKEET_MODEL_ID = "parakeet-tdt-0.6b-v3-int8"
_PARAKEET_ARCHIVE = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/"
    "sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8.tar.bz2"
)

#: The speaker-recognition model: 256-dim embeddings, CPU, about 26 MB.
SPEAKER_MODEL_ID = "wespeaker-en-voxceleb-resnet34-lm"
SPEAKER_MODEL_FILE = "wespeaker_en_voxceleb_resnet34_LM.onnx"

#: Where the sherpa-onnx project publishes its converted TTS voices.
_PIPER_RELEASE = "https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/"

#: SHA-256 of the voice archives that are pinned. These two are the archives
#: the voice engine's model store pins as well (``dodaios/voice_engine/models.py``;
#: a test keeps the digests equal), and the upstream release reports the same
#: digest for them (checked 2026-11-23). A voice missing here is downloaded
#: unpinned.
_PIPER_ARCHIVE_SHA256: dict[str, str] = {
    "vits-piper-de_DE-thorsten-medium": (
        "50487d9c95fdf2191f31d2588569381063ba1591dcd4c7d4bdd30f12b2191714"
    ),
    "vits-piper-en_US-ryan-medium": (
        "c546af78b6395b4e7c4ce1ed899438b64426a362f5d4ec5fecd090ded9ad7505"
    ),
}


def _piper_bundle(name: str, *, label: str, language: str, gender: str) -> SherpaBundle:
    """One Piper voice, named the way the upstream release names it.

    Each archive carries its own copy of ``espeak-ng-data`` (the phoneme rules
    Piper needs to turn text into sounds), which is why a 30 MB voice arrives as
    a ~67 MB download.
    """
    voice = name.removeprefix("vits-piper-")
    return SherpaBundle(
        model_id=name,
        label=label,
        required_files=(f"{voice}.onnx", "tokens.txt", "espeak-ng-data"),
        archive_url=f"{_PIPER_RELEASE}{name}.tar.bz2",
        language=language,
        gender=gender,
        sha256=_PIPER_ARCHIVE_SHA256.get(name, ""),
    )


#: Kokoro-82M v1.0 as the sherpa-onnx project converts it: one ONNX model, one
#: style table holding every speaker (``voices.bin``), and the English
#: lexicons plus ``espeak-ng-data`` for words a lexicon does not list. Unlike a
#: Piper voice the bundle is MULTI-speaker: the speaker is a number handed to
#: each generation, so one download serves every Kokoro voice.
KOKORO_MODEL_ID = "kokoro-multi-lang-v1_0"


#: Every model bundle the local providers can use, keyed by id.
#:
#: The voices are picked for CONSISTENCY across languages rather than one at a
#: time: the same perceived speaker in German, English, Spanish and Portuguese,
#: so switching language mid-conversation does not switch who is talking
#: (BUG-086). A second,
#: feminine set is listed so a user can change voice without losing that
#: property — it is downloadable, not downloaded by default.
SHERPA_BUNDLES: dict[str, SherpaBundle] = {
    NEMOTRON_MODEL_ID: SherpaBundle(
        model_id=NEMOTRON_MODEL_ID,
        label="Nemotron 3.5 (streaming)",
        required_files=(
            "encoder.int8.onnx",
            "decoder.int8.onnx",
            "joiner.int8.onnx",
            "tokens.txt",
        ),
        hf_repo=NEMOTRON_HF_REPO,
    ),
    PARAKEET_MODEL_ID: SherpaBundle(
        model_id=PARAKEET_MODEL_ID,
        label="Parakeet v3",
        required_files=(
            "encoder.int8.onnx",
            "decoder.int8.onnx",
            "joiner.int8.onnx",
            "tokens.txt",
        ),
        archive_url=_PARAKEET_ARCHIVE,
    ),
    "vits-piper-de_DE-thorsten-medium": _piper_bundle(
        "vits-piper-de_DE-thorsten-medium",
        label="Thorsten (German)",
        language="de",
        gender="masculine",
    ),
    "vits-piper-en_US-ryan-medium": _piper_bundle(
        "vits-piper-en_US-ryan-medium",
        label="Ryan (English)",
        language="en",
        gender="masculine",
    ),
    "vits-piper-es_ES-davefx-medium": _piper_bundle(
        "vits-piper-es_ES-davefx-medium",
        label="Dave (Spanish)",
        language="es",
        gender="masculine",
    ),
    # The only European Portuguese Piper voice (pt_PT, CC0 dataset). There is
    # no feminine pt_PT voice upstream, so the feminine set falls back to this
    # one for Portuguese rather than to a Brazilian accent.
    "vits-piper-pt_PT-tugao-medium": _piper_bundle(
        "vits-piper-pt_PT-tugao-medium",
        label="Tugão (European Portuguese)",
        language="pt",
        gender="masculine",
    ),
    "vits-piper-fr_FR-siwis-medium": _piper_bundle(
        "vits-piper-fr_FR-siwis-medium",
        label="Siwis (French)",
        language="fr",
        gender="feminine",
    ),
    "vits-piper-de_DE-ramona-low": _piper_bundle(
        "vits-piper-de_DE-ramona-low",
        label="Ramona (German)",
        language="de",
        gender="feminine",
    ),
    "vits-piper-en_US-amy-medium": _piper_bundle(
        "vits-piper-en_US-amy-medium",
        label="Amy (English)",
        language="en",
        gender="feminine",
    ),
    "vits-piper-es_ES-sharvard-medium": _piper_bundle(
        "vits-piper-es_ES-sharvard-medium",
        label="Sharvard (Spanish)",
        language="es",
        gender="feminine",
    ),
    # Not tagged with a language or gender: those describe a single-speaker
    # Piper voice, and the Piper provider picks its voices by them. Kokoro's
    # speakers are chosen inside the bundle by the Kokoro provider.
    KOKORO_MODEL_ID: SherpaBundle(
        model_id=KOKORO_MODEL_ID,
        label="Kokoro-82M v1.0",
        required_files=(
            "model.onnx",
            "voices.bin",
            "tokens.txt",
            "espeak-ng-data",
            "lexicon-us-en.txt",
            "lexicon-gb-en.txt",
        ),
        archive_url=f"{_PIPER_RELEASE}{KOKORO_MODEL_ID}.tar.bz2",
    ),
    # The optional speaker-recognition model (BL-010). The release tag is
    # misspelled upstream. Pinned against the release's own digest and a
    # download of it (checked 2027-01-01).
    SPEAKER_MODEL_ID: SherpaBundle(
        model_id=SPEAKER_MODEL_ID,
        label="WeSpeaker ResNet34-LM (speaker recognition)",
        required_files=(SPEAKER_MODEL_FILE,),
        file_url=(
            "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
            f"speaker-recongition-models/{SPEAKER_MODEL_FILE}"
        ),
        sha256="ce2c5db3fb2c438f1d58de35577c951bc27ea0d41ef74968de4a480a1a59e39b",
    ),
}

#: The voices the local TTS install fetches — one per reply language. Anything
#: less would read that language in another one's accent. All the same gender
#: except French: of the masculine voices upstream, Tom's data is AGPL and Gilles
#: had twice the word errors of Siwis in a speech recognition round trip (#2010).
PIPER_DEFAULT_VOICES: tuple[str, ...] = (
    "vits-piper-de_DE-thorsten-medium",
    "vits-piper-en_US-ryan-medium",
    "vits-piper-es_ES-davefx-medium",
    "vits-piper-pt_PT-tugao-medium",
    "vits-piper-fr_FR-siwis-medium",
)

#: One medium Piper archive, voice plus its ``espeak-ng-data`` copy: each of the
#: default voices measures 67.2 MB upstream. The provider card's download size
#: is derived from it, so adding a default voice cannot leave the label stale.
_PIPER_VOICE_DOWNLOAD_MB = 67

LOCAL_PROVIDERS: tuple[LocalProvider, ...] = (
    LocalProvider(
        provider_id="faster-whisper",
        tier="stt",
        runtime="faster-whisper",
        model_id=WHISPER_VOICE_MODEL,
        model_label=f"Whisper {WHISPER_VOICE_MODEL}",
        download_size="about 3 GB",
        pip_package=FASTER_WHISPER_PACKAGE,
    ),
    LocalProvider(
        provider_id="nemotron-local",
        tier="stt",
        runtime="sherpa-onnx",
        model_id=NEMOTRON_MODEL_ID,
        model_label="Nemotron 3.5 (streaming)",
        download_size="about 690 MB",
        pip_package=SHERPA_ONNX_PACKAGE,
        bundles=(NEMOTRON_MODEL_ID,),
    ),
    LocalProvider(
        provider_id="parakeet-local",
        tier="stt",
        runtime="sherpa-onnx",
        model_id=PARAKEET_MODEL_ID,
        model_label="Parakeet v3",
        download_size="about 490 MB",
        pip_package=SHERPA_ONNX_PACKAGE,
        bundles=(PARAKEET_MODEL_ID,),
    ),
    LocalProvider(
        provider_id="piper-local",
        tier="tts",
        runtime="sherpa-onnx",
        model_id=PIPER_DEFAULT_VOICES[0],
        model_label="Piper voices",
        download_size=f"about {round(len(PIPER_DEFAULT_VOICES) * _PIPER_VOICE_DOWNLOAD_MB, -1)} MB",
        pip_package=SHERPA_ONNX_PACKAGE,
        bundles=PIPER_DEFAULT_VOICES,
    ),
    LocalProvider(
        provider_id="kokoro-local",
        tier="tts",
        runtime="sherpa-onnx",
        model_id=KOKORO_MODEL_ID,
        model_label="Kokoro-82M",
        download_size="about 350 MB",
        pip_package=SHERPA_ONNX_PACKAGE,
        bundles=(KOKORO_MODEL_ID,),
    ),
)


def whisper_card_model(cfg: Any, *, dictation: Any = None) -> str:
    """Respect a pinned worker checkpoint, then the active STT checkpoint."""
    stt = getattr(cfg, "stt", None)
    if dictation is None:
        dictation = getattr(cfg, "dictation", None)
    if getattr(dictation, "local_engine", True) and "local_model" in getattr(
        dictation, "model_fields_set", ()
    ):
        pinned = str(getattr(dictation, "local_model", "") or "").strip()
        if pinned:
            return pinned
    if getattr(stt, "provider", None) == "faster-whisper":
        return str(getattr(stt, "model", "") or "").strip() or WHISPER_VOICE_MODEL
    return WHISPER_VOICE_MODEL


def get_local_provider(
    provider_id: str, *, model_override: str | None = None
) -> LocalProvider | None:
    """The catalog entry for *provider_id*, or None when it is not a local one.

    Callers branch on the RESULT (does this provider need a local runtime?),
    never on the provider's name — the AP-21 capability rule applied to
    "is this thing local".
    """
    for entry in LOCAL_PROVIDERS:
        if entry.provider_id == provider_id:
            if (
                entry.runtime == "faster-whisper"
                and model_override
                and model_override != entry.model_id
            ):
                return replace(
                    entry, model_id=model_override, model_label=f"Whisper {model_override}",
                    download_size="",
                )
            return entry
    return None


def local_status(
    provider_id: str,
    *,
    model_override: str | None = None,
    data_dir: str | None = None,
) -> LocalModelStatus | None:
    """Readiness of local provider *provider_id*, or None if it is not local.

    ``model_override`` lets a caller ask about the checkpoint the CONFIG names
    rather than the catalog default, so a user who pinned another Whisper size
    in ``jarvis.toml`` sees the truth about THEIR model instead of a reassuring
    answer about one they never selected.
    """
    entry = get_local_provider(provider_id)
    if entry is None:
        return None
    if entry.runtime == "faster-whisper":
        return whisper_status(model_override or entry.model_id)
    return sherpa_status(
        entry.bundles,
        model_label=entry.model_label,
        download_size=entry.download_size,
        data_dir=data_dir,
    )


__all__ = [
    "LOCAL_PROVIDERS",
    "WHISPER_VOICE_MODEL",
    "AcceleratorStatus",
    "LocalModelStatus",
    "accelerator_status",
    "LocalProvider",
    "forget_runtime_load_failure",
    "get_local_provider",
    "import_runtime",
    "local_status",
    "models_root",
    "runtime_installed",
    "runtime_load_failure",
    "sherpa_model_dir",
    "sherpa_model_present",
    "sherpa_status",
    "whisper_model_cached",
    "whisper_status",
]

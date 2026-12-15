"""Download-everything prefetch shared by the installer and the app.

Called by ``python -m dodaios --prefetch`` (which ``install/installer.py``
invokes) so that when the install command finishes, the first launch has
nothing left to download. Resolution reuses the SAME config defaults the
runtime reads, so the installer and the app can never disagree about which
models are needed.

Every step is best-effort: a failed download prints an honest note and the
runtime's lazy download remains the safety net — a flaky mirror must never
brick an install. Works headless: no audio device,
GPU, or keyring is touched, only the on-disk model caches.
"""
from __future__ import annotations

import importlib.util
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any


def _wakeword_bundle_present() -> bool:
    """Check the local model without attempting a download."""
    from dodaios.core.wake_model import wake_model_verified

    return wake_model_verified()


def _faster_whisper_available() -> bool:
    """True when the optional local-Whisper stack is installed."""
    return importlib.util.find_spec("faster_whisper") is not None


def _load_config() -> Any:
    """Seam for tests — the heavy config import stays out of module import."""
    from dodaios.core.config import load_config

    return load_config()


def _whisper_models_needed() -> list[str]:
    """Only explicit local transcription needs a speech model."""
    cfg = _load_config()
    return [cfg.stt.model] if cfg.stt.provider == "faster-whisper" else []


def _download_whisper_model(name: str) -> None:
    """Fetch one faster-whisper model into the standard HuggingFace cache —
    the exact cache ``WhisperModel(name)`` resolves at runtime."""
    from faster_whisper.utils import download_model

    from dodaios.speech.local_models import _whisper_model_cache_issue

    # The Hub may return an existing partial snapshot when its remote is
    # unreachable. Check the returned directory before announcing success.
    directory = name if Path(name).is_dir() else download_model(name)
    issue = _whisper_model_cache_issue(directory)
    if issue is not None:
        raise OSError(f"{name}: {issue}")


def _compile_app_modules() -> bool:
    """Seam for tests — compiling the package starts worker processes."""
    from dodaios.core.bytecode import compile_package

    return compile_package()


def prefetch_all(
    echo: Callable[[str], None] = print,
) -> int:
    """Check the bundled wake model and prefetch configured transcription."""
    # First, and never a failure of the install: without it the first start
    # compiles about a thousand modules while the window is loading.
    if _compile_app_modules():
        echo("app modules: compiled for a fast first start")
    else:
        echo("app modules: not compiled ahead; the first start compiles them instead")

    # Tame the Hugging Face downloader BEFORE it is imported (both env vars
    # are read at import time): no tqdm progress bars — they shred the
    # installer's line-oriented transcript (Intel-Mac field report
    # 2026-07-16) — and no "unauthenticated requests / set HF_TOKEN" warning,
    # because anonymous downloads ARE the intended end-user path and telling
    # a downloader to create a HF token is pure confusion. ``setdefault``
    # keeps any explicit user override in force.
    os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
    os.environ.setdefault("HF_HUB_VERBOSITY", "error")

    failed = False

    if _wakeword_bundle_present():
        echo("Dodaios wake model: bundled and verified")
    else:
        failed = True
        echo("Dodaios wake model missing or corrupt. Repair the installation.")

    if not _faster_whisper_available():
        echo(
            "local Whisper models: skipped (faster-whisper not installed - "
            "cloud STT is the default)"
        )
        return 1 if failed else 0

    try:
        whisper_models = _whisper_models_needed()
    except Exception as exc:  # noqa: BLE001 - report config failure via installer echo
        failed = True
        whisper_models = []
        echo(f"Speech-model config could not be read ({exc}).")
    for name in whisper_models:
        echo(f"downloading speech model '{name}' (one-time, cached for every later start)")
        try:
            _download_whisper_model(name)
            echo(f"speech model '{name}': ready")
        except Exception as exc:  # noqa: BLE001 — honest note, never fatal
            failed = True
            echo(
                f"speech model '{name}' could not be downloaded ({exc}); "
                "it will download on first launch instead"
            )
    return 1 if failed else 0


__all__ = ["prefetch_all"]

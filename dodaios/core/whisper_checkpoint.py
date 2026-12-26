"""Fetch a Whisper checkpoint whole, and finish one that is not.

A checkpoint in the Hugging Face cache is a folder of five files. The hub
client treats that folder as "the model is here" as soon as it exists, also
when a file is missing from it. The engine then builds, fails on its first
clip, and nothing downloads the missing file: every dictation after that waits
for a start that cannot succeed (2026-12-16, one lost ``config.json``).

On Windows the client produces such a folder by itself. It downloads the files
in parallel and tests once whether the folder takes symbolic links. A file that
finishes while that test runs is linked as if it did, the link is refused, and
the download ends with an error and without that file. The test result is known
from then on, so the same download succeeds when it is simply run again.
"""

from __future__ import annotations

import logging
from pathlib import Path

log = logging.getLogger(__name__)

#: What the engine reads; the vocabulary has one of two endings. Without the
#: tokenizer the engine would fetch one from the network while it starts.
REQUIRED_FILES = ("config.json", "model.bin", "tokenizer.json")


def missing_files(directory: Path) -> list[str]:
    """The files of a checkpoint that are absent from *directory* or empty."""
    missing = [
        file
        for file in REQUIRED_FILES
        if not (directory / file).is_file() or (directory / file).stat().st_size == 0
    ]
    if not any(
        file.is_file() and file.stat().st_size > 0 for file in directory.glob("vocabulary.*")
    ):
        missing.append("vocabulary.*")
    return missing


def partial_issue(missing: list[str]) -> str:
    return f"missing or empty model files: {', '.join(missing)}"


def download_checkpoint(name: str) -> str:
    """Download *name*, or only what is missing from it; return its folder.

    Raises ``OSError`` with the reason when the checkpoint is not whole
    afterwards. Files that are already there are not fetched again.
    """
    from faster_whisper.utils import download_model

    if Path(name).is_dir():
        directory = name
    else:
        try:
            directory = str(download_model(name))
        except OSError as exc:
            log.info("Whisper model %s: the download stopped early (%s); once more.", name, exc)
            directory = str(download_model(name))
    # Offline, the hub client hands back the folder it has, whole or not.
    missing = missing_files(Path(directory))
    if missing:
        raise OSError(f"{name}: {partial_issue(missing)}")
    return directory


def finish_partial_checkpoint(name: str) -> None:
    """Complete a checkpoint that is only partly in the cache; else do nothing."""
    if Path(name).is_dir():
        return  # the person's own folder; the engine says what is wrong with it
    try:
        from faster_whisper.utils import download_model

        directory = Path(str(download_model(name, local_files_only=True)))
    except (ImportError, OSError, ValueError) as exc:
        # No runtime, nothing in the cache or an unknown name: there is no
        # partial checkpoint, and the engine's constructor reports the rest.
        log.debug("Whisper model %s is not in the cache: %s", name, exc)
        return
    missing = missing_files(directory)
    if not missing:
        return
    log.warning(
        "Whisper model %s is incomplete on this computer (%s); fetching the rest.",
        name,
        ", ".join(missing),
    )
    download_checkpoint(name)


__all__ = [
    "REQUIRED_FILES",
    "download_checkpoint",
    "finish_partial_checkpoint",
    "missing_files",
    "partial_issue",
]

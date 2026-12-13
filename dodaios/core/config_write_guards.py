"""Checks on proposed configuration edits. Writes stay in config_writer."""

import logging
from pathlib import Path

import tomlkit

log = logging.getLogger(__name__)
_BOM = "\ufeff"


class ConfigSectionLossError(RuntimeError):
    """A config write would have removed whole top-level entries.

    Every config writer is a read-modify-write that sets or deletes a
    single key: none of them may make a top-level table disappear. When one
    would, the outgoing document is not an edit of the file on disk — it was
    built from a partial or empty parse — and completing the write destroys
    settings nobody asked to change.
    """


def _top_level_names(raw: str) -> set[str] | None:
    """Top-level table/key names in ``raw``, or ``None`` when unparsable.

    ``None`` deliberately disables the loss guard rather than blocking a write:
    a file that cannot be parsed is exactly the file an in-app repair must
    still be able to overwrite.
    """
    text = raw[len(_BOM) :] if raw.startswith(_BOM) else raw
    if not text.strip():
        return set()
    try:
        return set(tomlkit.parse(text).keys())
    except (ValueError, tomlkit.exceptions.TOMLKitError):  # — an unparsable file is not a veto
        log.debug("Config loss guard could not parse a TOML document.", exc_info=True)
        return None


def assert_no_top_level_loss(path: Path, content: str) -> None:
    """Refuse a write that would drop whole top-level entries.

    The maintainer's live ``jarvis.toml`` went from 53 KB (2026-07-17 backup,
    ``[brain.realtime]`` included) to 183 bytes holding only the keys that boot
    migrations and the wake/dictation writers happen to touch. No writer here
    can produce that from a populated file — but an empty or half-read one
    can, and nothing anywhere noticed. This guard turns that class of loss into
    a refused write with a named cause instead of a silent deletion.

    Legitimate removals stay legal: the worker-tier migration drops the NESTED
    ``[brain.sub_jarvis]`` table and the persona heal drops the NESTED
    ``[persona] name`` key, neither of which is a top-level entry.
    """
    try:
        existing = path.read_text(encoding="utf-8")
    except OSError:
        # No readable predecessor means nothing can be lost.
        return
    before = _top_level_names(existing)
    if not before:
        return
    after = _top_level_names(content)
    if after is None:
        return
    lost = before - after
    if not lost:
        return
    raise ConfigSectionLossError(
        f"Refusing to write {path}: it would remove the top-level "
        f"configuration entries {sorted(lost)}. A config writer only ever "
        "sets or clears a single key, so this write was built from an "
        "incomplete read of the file."
    )


def command_references_root(command: str, root: str, *, windows: bool | None = None) -> bool:
    """Whether a launch command points into the given directory.

    Separator-normalized on every platform; case-INSENSITIVE only on
    Windows — lowercasing both sides everywhere (the old behavior) made two
    distinct case-sensitive POSIX paths compare equal. ``windows`` exists so
    tests can pin the other platform's semantics without patching the global
    ``os`` module (which breaks pathlib mid-session).
    """
    import os as _os

    if windows is None:
        windows = _os.name == "nt"
    sep = "\\" if windows else "/"
    needle = root.replace("/", sep).replace("\\", sep)
    haystack = command.replace("/", sep).replace("\\", sep)
    if windows:
        needle = needle.lower()
        haystack = haystack.lower()
    return needle in haystack

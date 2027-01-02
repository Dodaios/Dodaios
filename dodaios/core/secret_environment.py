"""Remove one credential slot from the app's environment fallback sources."""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path

from dodaios.core.config_writer import _WRITE_LOCK, _atomic_write_text
from dodaios.core.env_prefix import accepted_names

log = logging.getLogger(__name__)

#: The name a ``.env`` line assigns, also as ``export NAME=...`` or in quotes.
_ASSIGNED_NAME = re.compile(r"""\s*(?:export\s+)?["']?([^"'=\s]+)["']?\s*=""")


def delete_secret_environment(key: str, path: Path, env_fallback: str | None) -> bool:
    """Clear the exact slot spellings used by credential readers."""
    if env_fallback == "":
        # An empty fallback declares the slot has no environment credential
        # source, so no env spelling — not even KEY.upper() — may be touched.
        return True
    names = set(accepted_names(key.upper()))
    if env_fallback:
        names.update(accepted_names(env_fallback))
    try:
        _remove_dotenv_credentials(path, names)
        for name in names:
            os.environ.pop(name, None)
    except (OSError, UnicodeError):
        log.warning("Could not clear the credential environment fallback.")
        return False
    return True


def _remove_dotenv_credentials(path: Path, names: set[str]) -> None:
    """Atomically remove exact variable assignments, preserving other lines."""
    with _WRITE_LOCK:
        try:
            original = path.read_bytes().decode("utf-8")
        except FileNotFoundError:  # The optional fallback file is already absent.
            return
        bom = "\ufeff" if original.startswith("\ufeff") else ""
        kept = []
        for line in original.removeprefix(bom).splitlines(keepends=True):
            assigned = _ASSIGNED_NAME.match(line)
            if not (assigned and assigned[1] in names):
                kept.append(line)
        updated = bom + "".join(kept)
        if updated != original:
            _atomic_write_text(path, updated)

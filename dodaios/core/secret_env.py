"""Delete the environment-resident copies of a credential."""

from __future__ import annotations

import logging
import os
from contextlib import suppress
from pathlib import Path

from .env_prefix import accepted_names

log = logging.getLogger(__name__)


def secret_env_names(key: str, env_fallback: str | None = None) -> tuple[str, ...]:
    """Every environment spelling through which ``key`` can still be read."""
    if env_fallback == "":
        return ()
    names: dict[str, None] = {}
    for candidate in (env_fallback, key.upper()):
        if not candidate:
            continue
        for name in accepted_names(candidate):
            names.setdefault(name)
    return tuple(names)


def delete_secret_env(
    key: str,
    env_fallback: str | None,
    project_root: Path,
) -> tuple[bool, bool]:
    """Remove ``key`` from the process environment and ``.env``: ``(none left, changed)``."""
    names = set(secret_env_names(key, env_fallback))
    if not names:
        return True, False

    changed = False
    for name in names:
        if name in os.environ:
            os.environ.pop(name, None)
            changed = True

    env_file = project_root / ".env"
    try:
        try:
            lines = env_file.read_text(encoding="utf-8").splitlines(keepends=True)
        except FileNotFoundError:  # a missing .env is already deleted
            return True, changed
        kept: list[str] = []
        removed = False
        for line in lines:
            stripped = line.strip()
            if stripped and not stripped.startswith("#") and "=" in line:
                name, _sep, _value = line.partition("=")
                if name.strip() in names:
                    removed = True
                    continue
            kept.append(line)
        if not removed:
            return True, changed

        mode = env_file.stat().st_mode & 0o777
        tmp = env_file.with_name(f".{env_file.name}.tmp.{os.getpid()}")
        replaced = False
        try:
            tmp.unlink(missing_ok=True)
            descriptor = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode or 0o600)
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                stream.write("".join(kept))
            os.replace(tmp, env_file)
            replaced = True
        finally:
            if not replaced:
                # Cleanup is best-effort; the original failure decides the result.
                with suppress(OSError):
                    tmp.unlink(missing_ok=True)
        return True, True
    except (OSError, UnicodeError) as exc:
        # The caller fails closed, so an unreadable or unwritable .env means the
        # credential may still be there. Keep the exception type in the log only.
        log.debug("environment copy of %s could not be deleted (%s)", key, type(exc).__name__)
        return False, changed

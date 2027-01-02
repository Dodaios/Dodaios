"""Keep ``tmp_path`` working when pytest's shared temp folder belongs to someone else.

pytest puts every run under ``<temp>/pytest-of-<user>``. On Windows that folder can
be left with an ACL the current account cannot read (another account of the same
name made it, or a profile was migrated); every test using ``tmp_path`` then errors
at setup with ``PermissionError``, before it runs. In that case the suite moves to a
folder of its own under the same temp directory.
"""

from __future__ import annotations

import getpass
import os
import sys
import tempfile
from pathlib import Path

TEMPROOT_ENV = "PYTEST_DEBUG_TEMPROOT"


def _user() -> str:
    """The user name pytest itself puts in ``pytest-of-<user>``."""
    try:
        return getpass.getuser()
    except (ImportError, OSError, KeyError):
        return "unknown"


def unreadable(folder: Path) -> bool:
    """True when ``folder`` exists but the current account may not list it."""
    try:
        with os.scandir(folder):
            return False
    except FileNotFoundError:
        return False
    except PermissionError:
        return True


def fallback_temproot(temp: Path, user: str) -> Path | None:
    """The temp root to use instead of ``temp``, or ``None`` when ``temp`` works."""
    if not unreadable(temp / f"pytest-of-{user}"):
        return None
    return temp / f"dodaios-pytest-{user}"


def redirect_if_unreadable(basetemp: object) -> None:
    """Point pytest at a private temp root when the shared one cannot be read."""
    if basetemp or os.environ.get(TEMPROOT_ENV):
        return
    user = _user()
    temp = Path(tempfile.gettempdir())
    target = fallback_temproot(temp, user)
    if target is None:
        return
    target.mkdir(exist_ok=True)
    os.environ[TEMPROOT_ENV] = str(target)
    sys.stderr.write(
        f"[conftest] {temp / f'pytest-of-{user}'} is not readable by this account; "
        f"temporary test folders go under {target}.\n"
    )

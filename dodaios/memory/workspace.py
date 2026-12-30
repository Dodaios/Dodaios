"""Workspace layout for the persistent Dodaios document (`Dodaios.md`).

Uses `data/workspace/Dodaios.md` as the single Markdown workspace document
alongside the SQLite vault database (`vault.db`). Any legacy files
(`USER.md`, `SOUL.md`, `BOOTSTRAP.md`, `people/*.md`) are migrated once into
`Dodaios.md` and archived under `.legacy_migrated/`.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path

from .dodaios_doc import DODAIOS_MD_FILENAME, ensure_dodaios_doc

log = logging.getLogger(__name__)


DODAIOS_MD = DODAIOS_MD_FILENAME
USER_MD = "USER.md"
SOUL_MD = "SOUL.md"
BOOTSTRAP_MD = "BOOTSTRAP.md"
PEOPLE_DIR = "people"


# Filename-safe slug: e.g. "Laura Müller" -> "laura_mueller"  # i18n-allow: umlaut folding
_UMLAUT_MAP = str.maketrans(
    {
        "ä": "ae",  # i18n-allow: umlaut lookup
        "ö": "oe",  # i18n-allow: umlaut lookup
        "ü": "ue",  # i18n-allow: umlaut lookup
        "ß": "ss",  # i18n-allow: umlaut lookup
        "Ä": "Ae",  # i18n-allow: umlaut lookup
        "Ö": "Oe",  # i18n-allow: umlaut lookup
        "Ü": "Ue",  # i18n-allow: umlaut lookup
    }
)
_NON_SAFE = re.compile(r"[^a-z0-9_-]+")


def fold_umlauts(text: str) -> str:
    return text.translate(_UMLAUT_MAP)


def person_slug(name: str) -> str:
    """Normalise a name to a safe filename slug.

    Examples:
        "Laura Müller"  -> "laura_mueller"  # i18n-allow: umlaut example
        "Dr. Paul O."   -> "dr_paul_o"
        "Anne-Marie"    -> "anne-marie"
    """
    s = fold_umlauts(name.strip()).lower()
    s = s.replace(" ", "_")
    s = _NON_SAFE.sub("", s)
    return s or "unknown"


@dataclass
class Workspace:
    """Central path container. Ensures ``Dodaios.md`` exists and migrates legacy files."""

    root: Path

    @classmethod
    def ensure(cls, root: Path | str, *, db_path: Path | str | None = None) -> Workspace:
        """Ensure the workspace directory and ``Dodaios.md`` exist.

        Migrates any legacy ``SOUL.md``, ``USER.md``, ``BOOTSTRAP.md``, or
        ``people/*.md`` files once into ``Dodaios.md`` and archives them under
        ``.legacy_migrated/``. Never recreates legacy files.
        """
        p = Path(root)
        ensure_dodaios_doc(p, db_path=db_path)
        return cls(root=p)

    # ------------------------------------------------------------------
    # Paths
    # ------------------------------------------------------------------

    @property
    def dodaios_doc_path(self) -> Path:
        return self.root / DODAIOS_MD

    @property
    def user_path(self) -> Path:
        return self.root / USER_MD

    @property
    def soul_path(self) -> Path:
        return self.root / SOUL_MD

    @property
    def bootstrap_path(self) -> Path:
        return self.root / BOOTSTRAP_MD

    @property
    def people_dir(self) -> Path:
        return self.root / PEOPLE_DIR

    def person_path(self, name: str) -> Path:
        return self.people_dir / f"{person_slug(name)}.md"

    def list_people(self) -> list[Path]:
        if not self.people_dir.exists():
            return []
        return sorted(p for p in self.people_dir.glob("*.md") if p.is_file())

    def is_bootstrap_needed(self) -> bool:
        """Return False once ``Dodaios.md`` is present (legacy bootstrap is retired)."""
        if self.bootstrap_path.exists():
            return True
        return not self.dodaios_doc_path.exists()

    def consume_bootstrap(self) -> None:
        """Delete BOOTSTRAP.md if a legacy copy is present."""
        try:
            self.bootstrap_path.unlink()
        except FileNotFoundError:
            pass

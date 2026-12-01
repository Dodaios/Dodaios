"""The sentences Folio stores for the person, in their interface language."""

from __future__ import annotations

from typing import Any


def lang_of(config: Any) -> str:
    ui = getattr(config, "ui", None)
    return str(getattr(ui, "language", "") or "en")


def say(config: Any, key: str, **fields: Any) -> str:
    """``folio.<key>`` of the phrase catalog in the person's language."""
    from dodaios.i18n import t

    return t(f"folio.{key}", lang_of(config), **fields)

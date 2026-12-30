"""Every value of Folio's rules has words on the Self-improvement page, in every language.

The page shows each learned value by its title (``self_improvement.folio.setting.<key>``)
and an order by a word per item (``self_improvement.folio.item.<name>``). The settings are
the ones :data:`dodaios.folio.policy.SETTINGS` declares, so a value added there without its
words fails here, not in front of a person.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from dodaios.folio import policy

CHUNKS = (
    Path(__file__).resolve().parents[3]
    / "dodaios"
    / "ui"
    / "web"
    / "frontend"
    / "src"
    / "i18n"
    / "locales"
    / "self_improvement"
)
LOCALES = sorted(path.stem for path in CHUNKS.glob("*.json"))


def _words(locale: str) -> dict[str, Any]:
    """The ``self_improvement.folio`` part of one language's page strings."""
    tree = json.loads((CHUNKS / f"{locale}.json").read_text(encoding="utf-8"))
    return dict(tree["self_improvement"]["folio"])


def _key(name: str) -> str:
    """The key the page looks a setting up by (``paramKey`` in ``selfImprovement/words.ts``)."""
    return re.sub(r"[^\w]", "_", name)


def test_every_language_of_the_page_is_checked() -> None:
    assert {"en", "de", "es", "pt", "zh"} <= set(LOCALES)


@pytest.mark.parametrize("locale", LOCALES)
def test_every_value_has_a_title(locale: str) -> None:
    titles = _words(locale)["setting"]
    assert len(policy.SETTINGS) >= 15
    for setting in policy.SETTINGS:
        assert str(titles.get(_key(setting.name)) or "").strip(), (locale, setting.name)


@pytest.mark.parametrize("locale", LOCALES)
def test_every_name_in_an_order_has_a_word(locale: str) -> None:
    items = _words(locale)["item"]
    names = {name for s in policy.SETTINGS if isinstance(s.default, tuple) for name in s.default}
    assert {"new", "losing", "due", "learning", "mastered", "flat", "issue", "scout"} <= names
    for name in sorted(names):
        assert str(items.get(name) or "").strip(), (locale, name)

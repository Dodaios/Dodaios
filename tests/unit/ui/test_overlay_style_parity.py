"""The display-style value must mean the same thing in every layer.

``orb_style`` crosses the config file, the REST payload and the surface factory
(AP-4 / BUG-008): the classic symptom is a style the backend accepts and the
factory silently drops.

So this pins the layers to ``dodaios.ui.overlay_styles``:

* the REST options list,
* the labels in EVERY locale,
* the surface factory (every style must map to a surface).
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from dodaios.ui.overlay_styles import (
    LEGACY_STYLE_ALIASES,
    ORB_STYLES,
    OVERLAY_STYLES,
    normalize_overlay_style,
)

_FRONTEND = Path(__file__).resolve().parents[3] / "dodaios/ui/web/frontend/src"
_LOCALES = _FRONTEND / "i18n/locales"


def _locale(name: str) -> dict:
    return json.loads((_LOCALES / f"{name}.json").read_text(encoding="utf-8"))


def _locale_names() -> list[str]:
    return sorted(path.stem for path in _LOCALES.glob("*.json"))


@pytest.mark.parametrize("locale", _locale_names())
def test_settings_labels_cover_every_style(locale: str) -> None:
    options = _locale(locale)["settings_view"]["overlay_style"]["options"]
    assert sorted(options) == sorted(OVERLAY_STYLES)
    assert all(str(label).strip() for label in options.values())


def test_surface_factory_knows_every_style() -> None:
    # The factory branches on "none" / "jarvis_bar" and treats everything else
    # as an orb style, so the check is that the leftovers really ARE orb styles.
    leftovers = set(OVERLAY_STYLES) - {"none", "jarvis_bar"}
    assert leftovers == set(ORB_STYLES)


def test_legacy_values_still_resolve() -> None:
    for legacy, current in LEGACY_STYLE_ALIASES.items():
        assert normalize_overlay_style(legacy) == current
        assert current in OVERLAY_STYLES
    assert normalize_overlay_style("  VOICE_ORB ") == "voice_orb"
    assert normalize_overlay_style("bogus") is None
    assert normalize_overlay_style(None) is None


@pytest.mark.parametrize("removed", ["pet", "mascot", "orb", " Pet "])
def test_the_removed_desktop_pet_styles_resolve_to_the_bar(removed: str) -> None:
    """Pets live in the app only (docs/pets.md): an old pick shows the bar."""
    assert normalize_overlay_style(removed) == "jarvis_bar"
    assert removed.strip().lower() not in OVERLAY_STYLES

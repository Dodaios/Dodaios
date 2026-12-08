"""The provider families, under their old path for the UI.

The grouping now lives in ``dodaios.providers.families``, which imports nothing from
``dodaios.ui`` so that code below the UI layer can read it. This module holds no state: it
re-exports the public names, and each one is the same object as in the families module.
Private names are read from ``dodaios.providers.families``.
"""

from __future__ import annotations

from dodaios.providers.families import (
    LOCAL_FAMILY,
    SUBSCRIPTION_FAMILY,
    build_families,
    family_of,
)

__all__ = ["LOCAL_FAMILY", "SUBSCRIPTION_FAMILY", "build_families", "family_of"]

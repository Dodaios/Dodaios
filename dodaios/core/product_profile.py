"""Product profiles: one install, two shapes of the product.

``work`` keeps the full surface — missions, agents, workflows, the company
vault. ``consumer`` is the same assistant without the work surfaces that
consult the profile: the Command Center and the company workspaces answer
404 rather than half-working.

The profile resolves from ``[product].profile`` in the config, then
``JARVIS_PRODUCT_PROFILE``, defaulting to ``work`` so an existing install
changes nothing until the person picks Consumer.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Final, Literal, cast

log = logging.getLogger(__name__)

ProductProfile = Literal["work", "consumer"]

PROFILES: Final[tuple[str, ...]] = ("work", "consumer")
DEFAULT_PROFILE: Final[ProductProfile] = "work"
_ENV = "JARVIS_PRODUCT_PROFILE"


def normalize(value: Any) -> ProductProfile | None:
    """A known profile name, or ``None`` for anything else."""
    text = str(value or "").strip().casefold()
    return cast(ProductProfile, text) if text in PROFILES else None


def resolve(config: Any = None) -> ProductProfile:
    """The active profile: config first, then the environment, then default."""
    if config is not None:
        try:
            product = getattr(config, "product", None)
            value = getattr(product, "profile", None) if product is not None else None
            if value is None and isinstance(config, dict):
                value = (config.get("product") or {}).get("profile")
            found = normalize(value)
            if found is not None:
                return found
        except Exception as exc:  # noqa: BLE001 # broad-except: a broken config reads as unset
            log.debug("product_profile.resolve ignored broken config: %s", exc)
    found = normalize(os.environ.get(_ENV))
    return found or DEFAULT_PROFILE


def work_surfaces_enabled(config: Any = None) -> bool:
    """Whether missions/agents/companies/Command Center may run or show."""
    return resolve(config) == "work"

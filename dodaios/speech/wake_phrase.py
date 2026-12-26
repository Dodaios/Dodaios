"""Resolve the only supported wake word without importing an audio stack."""

from __future__ import annotations

from dataclasses import dataclass

from dodaios.assets import bundled_wake_model
from dodaios.core.wake_constants import DEFAULT_WAKE_PHRASE, PRODUCTION_WAKE_THRESHOLD


@dataclass(frozen=True)
class WakeWordPlan:
    wake_available: bool
    phrase: str = DEFAULT_WAKE_PHRASE
    engine: str = "dodaios"
    threshold: float = PRODUCTION_WAKE_THRESHOLD


def resolve_wake_plan() -> WakeWordPlan:
    return WakeWordPlan(wake_available=bundled_wake_model() is not None)

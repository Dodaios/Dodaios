"""Safe self-improvement: one versioned, gated, reversible record of every self-change.

See :mod:`dodaios.self_change.registry` for the flow and docs/self-change.md for
the rules (what is core, what the gate checks, how rollback works).
"""

from __future__ import annotations

from .gate import Draft, Gate
from .registry import (
    GATE,
    LOCKED_REASON,
    MEASUREMENT,
    OWNER,
    NotLockable,
    SelfChangeError,
    SelfChangeRegistry,
    StaleEvidence,
    TargetLocked,
    UnknownTarget,
)
from .surfaces import LOCKABLE, State, Surface

_current: SelfChangeRegistry | None = None


def current() -> SelfChangeRegistry | None:
    """The running app's registry, or ``None`` before boot (tests, headless tools)."""
    return _current


def set_current(registry: SelfChangeRegistry | None) -> None:
    global _current
    _current = registry


__all__ = [
    "GATE",
    "LOCKABLE",
    "LOCKED_REASON",
    "MEASUREMENT",
    "OWNER",
    "Draft",
    "Gate",
    "NotLockable",
    "SelfChangeError",
    "SelfChangeRegistry",
    "StaleEvidence",
    "State",
    "Surface",
    "TargetLocked",
    "UnknownTarget",
    "current",
    "set_current",
]

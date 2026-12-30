"""The config writer and pending store the app's REST surfaces share, and what a read hides.

One pair per app (``app.state``): a confirm arrives in a later request, possibly on
another surface, and must find the entry an earlier one parked. The audit is the
one of the rest of self-mod, so voice, UI, REST and CLI changes land in one log.
"""

from __future__ import annotations

from typing import Any

from dodaios.core.config import resolve_config_path

from .audit import SelfModAudit
from .forbidden import is_forbidden
from .pending import PendingMutationStore
from .writer import AtomicConfigWriter


def control_writer(state: Any) -> AtomicConfigWriter:
    """The app's writer; its EventBus carries ``ConfigReloaded`` to the live settings."""
    writer = getattr(state, "control_writer", None)
    if writer is None:
        writer = AtomicConfigWriter(
            config_path=resolve_config_path(),
            bus=getattr(state, "bus", None),
            audit=getattr(state, "self_mod_audit", None) or SelfModAudit(),
        )
        state.control_writer = writer
    return writer


def pending_store(state: Any) -> PendingMutationStore:
    """The app's store: a safe setting applies at once, any other waits for its confirm."""
    store = getattr(state, "control_pending_store", None)
    if store is None:
        store = PendingMutationStore(writer=control_writer(state), auto_confirm_safe=True)
        state.control_pending_store = store
    return store


def redact_forbidden(prefix: str, value: Any) -> Any:
    """``value`` without the protected keys, at any depth of nested mappings and lists."""
    if isinstance(value, list):
        return [redact_forbidden(prefix, item) for item in value]
    if not isinstance(value, dict):
        return value
    cleaned: dict[str, Any] = {}
    for key, item in value.items():
        child_path = f"{prefix}.{key}" if prefix else str(key)
        if not is_forbidden(child_path):
            cleaned[key] = redact_forbidden(child_path, item)
    return cleaned


__all__ = ["control_writer", "pending_store", "redact_forbidden"]

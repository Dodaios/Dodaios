"""The WebSocket wire models moved to :mod:`dodaios.channels.ws_schema`.

This module only re-exports the same objects, so every existing import keeps
working. Packages below ``dodaios.ui`` import from the new place.
"""

from __future__ import annotations

from dodaios.channels.ws_schema import (
    WSAudioLevel,
    WSCommand,
    WSEventEnvelope,
    WSMessageIn,
    WSWelcome,
    dumps_ws_json,
    event_to_ws_envelope,
)

__all__ = [
    "WSAudioLevel",
    "WSCommand",
    "WSEventEnvelope",
    "WSMessageIn",
    "WSWelcome",
    "dumps_ws_json",
    "event_to_ws_envelope",
]

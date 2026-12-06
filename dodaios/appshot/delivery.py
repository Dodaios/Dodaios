"""Hand an appshot to a running voice call.

Every continuous voice session (``dodaios.live``) that can take a picture
exposes ``attach_appshot(image, mime, note)``: GPT-Live puts it into its
thinking backend's context, native live providers receive it as a video
frame. The call stays silent — an appshot is context for what the user says
next, not a question of its own.
"""

from __future__ import annotations

import logging
import threading
from typing import Any

log = logging.getLogger(__name__)


# The desktop subscription client runs outside the browser-session registry.
_desktop_call = ""
_desktop_lock = threading.Lock()


def desktop_call_opened(call_id: str) -> None:
    global _desktop_call
    with _desktop_lock:
        _desktop_call = call_id


def desktop_call_closed(call_id: str) -> None:
    from dodaios.core.image_references import get_store

    global _desktop_call
    with _desktop_lock:
        if _desktop_call == call_id:
            _desktop_call = ""
        get_store().clear_scope("live:" + call_id)


def live_call_running() -> bool:
    with _desktop_lock:
        if _desktop_call:
            return True
    try:
        from dodaios.live.runtime import active  # noqa: PLC0415

        return any(getattr(session, "is_active", False) for session in active())
    except Exception:  # noqa: BLE001 - a probe failure means "no call"
        log.debug("appshot: live-session probe failed", exc_info=True)
        return False


async def deliver_to_live(image: bytes, mime: str, note: str) -> bool:
    """``True`` when a running voice call accepted the picture."""
    try:
        from dodaios.live.runtime import active  # noqa: PLC0415

        sessions: tuple[Any, ...] = active()
    except Exception:  # noqa: BLE001 - no live package state means no call
        log.debug("appshot: live runtime unavailable", exc_info=True)
        return False
    for session in sessions:
        attach = getattr(session, "attach_appshot", None)
        if not callable(attach) or not getattr(session, "is_active", False):
            continue
        try:
            if await attach(image, mime, note):
                return True
        except Exception:  # noqa: BLE001 - fall back to the next message
            log.warning("appshot: the voice call rejected the appshot", exc_info=True)
    from dodaios.core.image_references import ImageReferenceError, get_store, ttl_for

    with _desktop_lock:
        if _desktop_call:
            scope = "live:" + _desktop_call
            try:
                get_store().add(scope, image, mime, source="appshot", ttl_s=ttl_for(scope))
                return True
            except ImageReferenceError as exc:
                log.warning("Desktop call could not accept the appshot: %s", exc)
    return False


__all__ = ["deliver_to_live", "live_call_running"]

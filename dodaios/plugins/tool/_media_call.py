"""Shared helpers for querying and steering OS media sessions across tools."""

from __future__ import annotations

import asyncio
import inspect
import logging
from typing import Any

log = logging.getLogger(__name__)


def _accepts_query(fn: Any) -> bool:
    """True when *fn* accepts a ``query`` keyword argument."""
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError) as exc:
        log.debug("media_call: cannot inspect %r signature: %s", fn, exc)
        return False
    if "query" in sig.parameters:
        return True
    return any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
    )


async def call_media_with_query(fn: Any, target: str | None) -> Any:
    """Invoke *fn(query=target)* when supported, otherwise *fn()*."""
    if target and _accepts_query(fn):
        return await fn(query=target)
    return await fn()


def media_capability_error(entry: Any, verb: str) -> str | None:
    """Return an explanatory error if *entry* explicitly disables *verb*."""
    flag_map = {
        "play": ("can_play", "play"),
        "pause": ("can_pause", "pause"),
        "toggle": ("can_toggle", "toggle"),
        "next": ("can_next", "next"),
        "previous": ("can_previous", "previous"),
    }
    attr, label = flag_map.get(verb, ("", verb))
    flag = getattr(entry, attr, None) if attr else None
    if flag is False:
        can_toggle = getattr(entry, "can_toggle", None) is True
        if verb == "play" and can_toggle and not entry.is_playing:
            return None
        if verb == "pause" and can_toggle and entry.is_playing:
            return None
        name = entry.title or entry.app
        return f"The player for '{name}' does not advertise '{label}' control right now."
    return None


async def control_blind_media(
    media: Any,
    verb: str,
    note: str | None,
    *,
    target: str | None,
    blind_pause_sent: bool,
) -> tuple[dict[str, Any], bool]:
    """Steer via blind media keys when the OS cannot inspect active sessions."""
    if target:
        return (
            {
                "error": (
                    f"This machine cannot read session titles to match {target!r}. "
                    + (note or "")
                ).strip()
            },
            blind_pause_sent,
        )
    if verb == "play" and not blind_pause_sent:
        return (
            {
                "error": (
                    "Nothing is known to be paused, and this machine cannot see "
                    "what is playing, so play was not pressed."
                )
            },
            blind_pause_sent,
        )
    ok = bool(await getattr(media, verb)())
    if not ok:
        return {"error": f"The player did not accept '{verb}'."}, blind_pause_sent
    next_blind_pause = blind_pause_sent
    if verb == "pause":
        next_blind_pause = True
    elif verb == "play":
        next_blind_pause = False
    elif verb == "toggle":
        next_blind_pause = not blind_pause_sent
    return (
        {
            "ok": True,
            "action": verb,
            "verified": False,
            "note": (
                "Sent as a media key to whichever player is current; this machine "
                "cannot confirm that anything changed. "
                + (note or "")
            ).strip(),
        },
        next_blind_pause,
    )


async def read_os_media_now_playing(
    media: Any,
    *,
    target: str | None,
    no_session_message: str,
    include_backend: bool = False,
    include_source: bool = False,
) -> dict[str, Any]:
    """Read current/matching OS media session into a structured dict."""
    cap = await media.capability()
    if not cap.can_read:
        out: dict[str, Any] = {"is_playing": False}
        if include_backend:
            out["backend"] = cap.backend
        out["message"] = "This machine cannot read what is playing."
        if cap.note:
            out["note"] = cap.note
        return out
    entry = await call_media_with_query(media.now_playing, target)
    if entry is None:
        out = {
            "is_playing": False,
            "message": (
                f"No active media session matching {target!r}."
                if target
                else no_session_message
            ),
        }
        if include_backend:
            out["backend"] = cap.backend
        return out
    res = dict(entry.as_dict())
    if include_backend:
        res["backend"] = cap.backend
    if include_source:
        res["source"] = (
            "youtube_music_app"
            if entry.is_youtube_music_app
            else ("browser" if entry.is_browser else "other_player")
        )
    return res


async def control_os_media_session(
    media: Any,
    verb: str,
    *,
    target: str | None,
    no_session_message: str,
    blind_pause_sent: bool,
    next_delay_s: float = 0.5,
    include_backend: bool = False,
    include_controls: bool = False,
) -> tuple[dict[str, Any], bool]:
    """Validate capability, target session, and dispatch a media control command."""
    cap = await media.capability()
    if not cap.can_control:
        return (
            {"error": "This machine cannot control playback. " + (cap.note or "")},
            blind_pause_sent,
        )
    if not cap.can_read:
        return await control_blind_media(
            media, verb, cap.note, target=target, blind_pause_sent=blind_pause_sent
        )
    before = await call_media_with_query(media.now_playing, target)
    if before is None:
        msg = (
            f"No active media session matching {target!r}."
            if target
            else no_session_message
        )
        return {"error": msg}, blind_pause_sent
    blocked = media_capability_error(before, verb)
    if blocked:
        return {"error": blocked}, blind_pause_sent
    ok = bool(await call_media_with_query(getattr(media, verb), target))
    if not ok:
        return {"error": f"The player did not accept '{verb}'."}, blind_pause_sent
    out: dict[str, Any] = {
        "ok": True,
        "action": verb,
        "verified": True,
        "app": before.app,
    }
    if include_backend:
        out["backend"] = cap.backend
    if include_controls:
        controls = before.controls_dict() if hasattr(before, "controls_dict") else {}
        if controls:
            out["controls"] = controls
    if verb in ("next", "previous"):
        await asyncio.sleep(next_delay_s)
        after = await call_media_with_query(media.now_playing, target)
        if after is not None:
            out["now"] = after.as_dict()
    else:
        out["track"] = before.title
        out["artist"] = before.artist
    return out, blind_pause_sent

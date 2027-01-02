"""media_control tool — OAuth-free local playback inspection and control.

Steers whatever is playing on this machine (Chrome tabs, YouTube videos,
Spotify, desktop media players) directly through ``dodaios.platform.media_session``
(WinRT GSMTC on Windows, MPRIS on Linux, MediaRemote on macOS). Requires no
OAuth token and no connected music plugin.
"""

from __future__ import annotations

import logging
from typing import Any

from dodaios.core.protocols import ExecutionContext, ToolResult
from dodaios.platform import media_session as _media_session

from ._media_call import (
    call_media_with_query,
    control_os_media_session,
    read_os_media_now_playing,
)

log = logging.getLogger(__name__)

_NO_SESSION = (
    "Nothing is registered as playing on this machine, so there is nothing to "
    "report or control here."
)


class MediaControlTool:
    name: str = "media_control"
    risk_tier: str = "monitor"
    description: str = (
        "Read and control local media playback on this computer (browser tabs, "
        "YouTube videos, Spotify, media players) via the OS media session "
        "without OAuth or a connected music plugin. Actions: now_playing, "
        "list_sessions, play, pause, toggle, next, previous. Pass target to "
        "select a specific tab, title, artist, or app."
    )
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": [
                    "now_playing",
                    "list_sessions",
                    "play",
                    "pause",
                    "toggle",
                    "next",
                    "previous",
                ],
                "default": "now_playing",
            },
            "target": {
                "type": "string",
                "description": (
                    "Optional title, artist, tab name, or app name to target "
                    "(e.g. 'Python tutorial', 'Radiohead', 'Chrome')."
                ),
            },
        },
        "required": ["action"],
    }

    def __init__(self, media: Any | None = None) -> None:
        self._media = media
        self._blind_pause_sent = False

    def _media_controller(self) -> Any:
        if self._media is None:
            self._media = _media_session.make_media_session_controller()
        return self._media

    def risk_tier_for_args(self, args: dict[str, Any]) -> str:
        action = str(args.get("action") or "now_playing").strip()
        if action in ("now_playing", "list_sessions"):
            return "safe"
        if action in ("play", "pause", "toggle", "next", "previous"):
            return "monitor"
        return "ask"

    def read_only_for_args(self, args: dict[str, Any]) -> bool:
        return self.risk_tier_for_args(args) == "safe"

    def describe_args(self, args: dict[str, Any]) -> dict[str, str]:
        return {
            "level": "read" if self.read_only_for_args(args) else "write",
            "task": str(args.get("target") or ""),
        }

    async def list_sessions(self, *, target: str | None = None) -> dict[str, Any]:
        media = self._media_controller()
        cap = await media.capability()
        if not cap.can_read:
            out: dict[str, Any] = {
                "sessions": [],
                "count": 0,
                "backend": cap.backend,
                "message": "This machine cannot read active media sessions.",
            }
            if cap.note:
                out["note"] = cap.note
            return out
        list_fn = getattr(media, "list_sessions", None)
        if list_fn is not None:
            entries = await call_media_with_query(list_fn, target)
        else:
            single = await call_media_with_query(media.now_playing, target)
            entries = [single] if single is not None else []
        return {
            "sessions": [entry.as_dict() for entry in entries],
            "count": len(entries),
            "backend": cap.backend,
        }

    async def now_playing(self, *, target: str | None = None) -> dict[str, Any]:
        return await read_os_media_now_playing(
            self._media_controller(),
            target=target,
            no_session_message=_NO_SESSION,
            include_backend=True,
        )

    async def control(
        self, verb: str, *, target: str | None = None
    ) -> dict[str, Any]:
        out, self._blind_pause_sent = await control_os_media_session(
            self._media_controller(),
            verb,
            target=target,
            no_session_message=_NO_SESSION,
            blind_pause_sent=self._blind_pause_sent,
            next_delay_s=0.5,
            include_backend=True,
            include_controls=True,
        )
        return out

    async def execute(self, args: dict[str, Any], ctx: ExecutionContext) -> ToolResult:
        action = str(args.get("action") or "now_playing").strip()
        target = str(args.get("target") or "").strip() or None
        try:
            if action == "now_playing":
                out = await self.now_playing(target=target)
            elif action == "list_sessions":
                out = await self.list_sessions(target=target)
            elif action in ("play", "pause", "toggle", "next", "previous"):
                out = await self.control(action, target=target)
            else:
                return ToolResult(
                    success=False, output=None, error=f"unknown action {action!r}"
                )
        except Exception as exc:  # broad-except: tool errors must return cleanly
            log.warning("media_control failed", exc_info=True)
            return ToolResult(success=False, output=None, error=str(exc))

        if isinstance(out, dict) and out.get("error"):
            return ToolResult(success=False, output=None, error=str(out["error"]))
        return ToolResult(success=True, output=out)


__all__ = ["MediaControlTool"]

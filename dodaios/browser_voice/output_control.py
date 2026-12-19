"""Session-scoped output policy for every browser voice transport."""

from __future__ import annotations

import asyncio
from typing import Any

from dodaios.core.events import VoiceSpeakerMuteChanged


class BrowserOutputControl:
    """Serialize speaker snapshots with PCM; never queue speech across a mute."""

    def __init__(self, *, bus: Any, pipeline: Any, send_json: Any,
                 send_binary: Any, volume: float = 1.0) -> None:
        self._bus = bus
        self._pipeline = pipeline
        self._json = send_json
        self._binary = send_binary
        self._lock = asyncio.Lock()
        self._state = {"muted": volume <= 0, "volume": volume, "revision": 0}
        self._watching = False
        self._bus_captions = False
        # Older clients still consume the final transcript on this socket.
        self.transcript_via_events = False

    def snapshot(self) -> dict[str, Any]:
        getter = getattr(self._pipeline, "speaker_output_state", None)
        return getter() if callable(getter) else dict(self._state)

    async def start(self) -> None:
        if self._bus is not None:
            self._bus.subscribe(VoiceSpeakerMuteChanged, self._changed)
            self._watching = True
        async with self._lock:
            await self._json({"type": "output_state", **self.snapshot()})

    def close(self) -> None:
        if self._watching:
            self._bus.unsubscribe(VoiceSpeakerMuteChanged, self._changed)
            self._watching = False

    async def _changed(self, event: VoiceSpeakerMuteChanged) -> None:
        self._state = {"muted": event.muted, "volume": event.volume,
                       "revision": event.revision}
        async with self._lock:
            if self._watching:
                await self._json({"type": "output_state", **self.snapshot()})

    async def send_binary(self, data: bytes) -> None:
        before = self.snapshot()
        async with self._lock:
            current = self.snapshot()
            if before["muted"] or current["muted"] or before["revision"] != current["revision"]:
                return
            await self._binary(data)

    async def send_json(self, message: dict[str, Any]) -> None:
        # The browser renders these snapshots from VoiceTranscriptUpdated.
        # The session publishes that event before offering a mirror here.
        # Never start the redundant write: once a socket write is under way
        # neither cancelling it nor writing PCM concurrently is safe.
        if (
            self._bus_captions and message.get("type") == "transcript"
            and (message.get("is_final") is False
                 or (self.transcript_via_events and message.get("is_final") is True))
            and message.get("event_id")
            and "fragment" not in message and message.get("role") in {"user", "assistant"}
        ):
            return
        async with self._lock:
            if message.get("type") in {"audio_ready", "audio_transport"}:
                self._bus_captions = bool(
                    self._bus is not None and message.get("output_transport") == "timed_pcm"
                    and (message.get("webrtc_answer_sdp") or message.get("reuse_webrtc"))
                )
                state = self.snapshot()
                message = {**message, "output_muted": state["muted"],
                           "output_volume": state["volume"],
                           "output_revision": state["revision"]}
            await self._json(message)

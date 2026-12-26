"""Ordered control and audio dispatch for continuous Live sidebands."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

from dodaios.live.playback import AudioArrivalTiming

if TYPE_CHECKING:
    from dodaios.live.session import LiveVoiceSession


@dataclass(slots=True)
class _Caption:
    event: dict
    epoch: int

    def extend_input(self, newer: dict, epoch: int) -> bool:
        """Only a growing full snapshot can replace a pending input revision."""
        old = self.event
        if (
            self.epoch != epoch
            or old.get("type") != "session.input_transcript.delta"
            or not old.get("snapshot") or not newer.get("snapshot")
            or not old.get("segment_id") or old["segment_id"] != newer.get("segment_id")
            or old.get("is_final") or newer.get("is_final")
            or not newer.get("transcript", "").startswith(old.get("transcript", ""))
        ):
            return False
        self.event = newer
        return True


async def receive_events(session: LiveVoiceSession) -> None:
    """Let PCM pass both speakers' captions while their ledger or UI is busy.

    Final transcripts, delegation and recovery still observe earlier captions
    in order. Keep every incremental fragment and every output timing cue.
    """
    # A running desktop can have prewarmed the session class before an update
    # and import this pump for the first time afterwards. Keep its old timing
    # hook and all fragments until the adapter declares snapshot support.
    observe = getattr(session, "_observe_wire_event", session._note_startup_event)
    input_snapshots = getattr(session, "input_snapshots", False)
    captions: asyncio.Queue[_Caption] = asyncio.Queue(maxsize=32)
    tail: _Caption | None = None

    async def publish_captions() -> None:
        nonlocal tail
        while True:
            caption = await captions.get()
            if caption is tail:
                tail = None  # Only queued snapshots can change, never one in flight.
            try:
                await session._event(caption.event, caption_epoch=caption.epoch)
            finally:
                captions.task_done()

    arrival = AudioArrivalTiming()
    async with asyncio.TaskGroup() as tasks:
        publisher = tasks.create_task(publish_captions(), name="live-captions")
        try:
            while not session._closed.is_set():
                before_read = time.monotonic()
                try:
                    event = await session._connection.receive()
                except Exception:  # broad-except: each wire adapter raises its own read errors
                    # Preserve completed caption writes before recovery reads the ledger.
                    await captions.join()
                    if session._closing:
                        return
                    session._had_unconfirmed_wire = True
                    if not await session._wait_for_connection():
                        return
                    arrival = AudioArrivalTiming()
                    continue
                arrival.observe(event, before_read, time.monotonic())
                if session._output_transport() == "timed_pcm":
                    session._playback_marker.observe(event)
                observe(event)
                kind = event.get("type")
                if kind in {"session.input_transcript.delta", "session.output_transcript.delta"}:
                    epoch = session._playback_epoch
                    if (input_snapshots and kind == "session.input_transcript.delta"
                            and tail is not None
                            and tail.extend_input(event, epoch)):
                        continue
                    tail = _Caption(event, epoch)
                    await captions.put(tail)
                else:
                    # A clear must cut queued speech even during a slow caption
                    # write. Its epoch invalidates that caption's playback cue.
                    if kind not in {
                        "session.output_audio.delta",
                        "output_audio_buffer.cleared",
                        "subscription.ignored",
                    }:
                        await captions.join()
                    await session._event(event)
        finally:
            publisher.cancel()

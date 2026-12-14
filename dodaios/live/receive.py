"""Ordered control and audio dispatch for continuous Live sidebands."""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING

from dodaios.live.playback import AudioArrivalTiming

if TYPE_CHECKING:
    from dodaios.live.session import LiveVoiceSession


async def receive_events(session: LiveVoiceSession) -> None:
    """Let PCM pass non-final output captions while their ledger or UI is busy.

    Input revisions, final transcripts and recovery observe earlier
    captions in order. Backpressure bounds the backlog if persistence stops.
    """
    captions: asyncio.Queue[tuple[dict, int]] = asyncio.Queue(maxsize=32)

    async def publish_captions() -> None:
        while True:
            caption, epoch = await captions.get()
            try:
                await session._event(caption, caption_epoch=epoch)
            finally:
                captions.task_done()

    arrival = AudioArrivalTiming()
    async with asyncio.TaskGroup() as tasks:
        publisher = tasks.create_task(publish_captions(), name="live-output-captions")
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
                snapshots = getattr(session, "_output_snapshots", None)
                if snapshots is not None:
                    queued = snapshots.offer(event, session._playback_epoch)
                    if queued is None:
                        continue
                    event = queued
                if session._output_transport() == "timed_pcm":
                    session._playback_marker.observe(event)
                session._note_startup_event(event)
                kind = event.get("type")
                if kind == "session.output_transcript.delta":
                    await captions.put((event, session._playback_epoch))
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

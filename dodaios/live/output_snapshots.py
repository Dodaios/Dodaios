"""Bound redundant screen and ledger work without dropping source-time cues."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from dodaios.core.events import VoiceTranscriptUpdated
    from dodaios.live.session import LiveVoiceSession

# Above this limit start another queue entry, retaining the pump's backpressure.
_MAX_CUES = 32
_OUTPUT = "session.output_transcript.delta"


class _Snapshot(dict):
    """Only the producer may extend a snapshot, and only until it is claimed."""

    def __init__(self, event: dict, epoch: int) -> None:
        super().__init__(event)
        self.epoch = epoch
        self.claimed = False
        self.cues: list[tuple[int, str, object, object]] = []

    def extend(self, event: dict, epoch: int) -> bool:
        if (
            self.claimed or self.epoch != epoch or len(self.cues) >= _MAX_CUES - 1
            or self["segment_id"] != event["segment_id"]
            or self.get("timestamp_source") != event.get("timestamp_source")
            or self.get("start_ms") != event.get("start_ms")
            or self["transcript"] + event["delta"] != event["transcript"]
        ):
            return False
        self.cues.append((
            len(self["transcript"]), self["delta"],
            self.get("fragment_start_ms"), self.get("fragment_end_ms"),
        ))
        self.clear()
        self.update(event)
        return True


class OutputSnapshots:
    """Combine adjacent, growing assistant snapshots, never finals or user input."""

    def __init__(self) -> None:
        self._tail: _Snapshot | None = None
        self.segments: dict[str, None] = {}

    def remember(self, segment: str) -> None:
        self.segments[segment] = None
        if len(self.segments) > 256:
            self.segments.pop(next(iter(self.segments)))

    def offer(self, event: dict, epoch: int) -> dict | None:
        kind = event.get("type")
        if kind in {"session.output_audio.delta", "subscription.ignored"}:
            return event
        # Admission, not a delayed observer, determines whether this segment
        # predates a result that is about to be handed to the speaker.
        if kind in {_OUTPUT, "session.output_transcript.done"} and event.get("snapshot"):
            segment = event.get("segment_id") or event.get("turn_id") or event.get("event_id")
            if segment:
                self.remember(str(segment))
        tail, self._tail = self._tail, None
        if (
            kind != _OUTPUT or not event.get("snapshot") or event.get("is_final")
            or not event.get("segment_id") or not event.get("delta")
            or not event.get("transcript")
        ):
            return event
        if tail is not None and tail.extend(event, epoch):
            self._tail = tail
            return None
        self._tail = _Snapshot(event, epoch)
        return self._tail

    def claim(self, event: dict) -> None:
        if isinstance(event, _Snapshot):
            event.claimed = True
            if event is self._tail:
                self._tail = None


async def deliver_cues(
    session: LiveVoiceSession, event: dict, caption: VoiceTranscriptUpdated, epoch: int | None,
) -> None:
    """Preserve each original prefix, including its UTF-16 offsets and pauses."""
    if event.get("timestamp_source") != "source_audio":
        return
    if isinstance(event, _Snapshot) and event["transcript"] == caption.text:
        # Never reconstruct unredacted prefixes from a corrected display line.
        for stop, delta, start_ms, end_ms in event.cues:
            if not session._is_current_output_caption(caption.role, epoch):
                return
            await session._speech_timing(
                replace(caption, text=caption.text[:stop]), delta, start_ms, end_ms,
            )
    if session._is_current_output_caption(caption.role, epoch):
        await session._speech_timing(
            caption, str(event.get("delta") or ""),
            event.get("fragment_start_ms"), event.get("fragment_end_ms"),
        )

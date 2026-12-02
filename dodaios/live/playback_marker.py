"""On-demand, content-free timing snapshots for the GPT Live PCM renderer."""

from __future__ import annotations

import asyncio
import json
import logging
from collections import deque
from collections.abc import Awaitable, Callable
from pathlib import Path
from time import monotonic as clock
from uuid import uuid4

from dodaios.core.paths import user_data_dir

log = logging.getLogger(__name__)
WINDOW_MS = 15_000
MAX_ROWS = 1024

# Speech-recognition vocabulary. Match whole utterances in supported locales.
_COMMANDS = {
    "markier die stelle",  # i18n-allow: spoken recognition vocabulary
    "markiere die stelle",  # i18n-allow: spoken recognition vocabulary
    "mark this spot",
    "mark this moment",
    "marca este punto",
    "marca este momento",
    "marque este momento",
    "标记这里",
    "標記這裡",
}


def _words(text: str) -> str:
    return " ".join(text.casefold().strip().strip(".!?,;:。！？").split())


class _SpokenMarker:
    """Keep only plausible command prefixes across incremental ASR fragments."""

    def __init__(self) -> None:
        self.prefix = ""
        self.matched = False
        self.last_end = -1.0
        self.turn = ""
        self.last_input = 0.0
        self.seen: deque[str] = deque(maxlen=64)

    def _begin_fragment(self, event: dict) -> None:
        turn = event.get("turn_id") or event.get("segment_id")
        start = event.get("start_ms")
        now = clock()
        if isinstance(turn, str) and turn:
            new_turn = turn != self.turn
            self.turn = turn
        elif isinstance(start, (int, float)):
            new_turn = start - self.last_end > 1500
        else:
            new_turn = now - self.last_input > 1.5
        self.last_input = now
        if new_turn:
            self.prefix, self.matched = "", False
        end = event.get("end_ms")
        if isinstance(end, (int, float)):
            self.last_end = end

    def accepts(self, event: dict) -> bool:
        final = event["type"] == "session.input_transcript.done"
        identifier = event.get("event_id")
        if isinstance(identifier, str) and identifier:
            identifier = identifier[:256]
            if identifier in self.seen:
                return False
            self.seen.append(identifier)
        self._begin_fragment(event)
        snapshot = event.get("transcript")
        delta = event.get("delta", "")
        text = snapshot if isinstance(snapshot, str) else self.prefix + str(delta)[:80]
        words = _words(text) if len(text) <= 80 else ""
        hit = words in _COMMANDS and not self.matched
        self.matched |= hit
        # A non-command prefix prevents a quoted command later in the same utterance.
        self.prefix = (
            text if any(cmd.startswith(words) for cmd in _COMMANDS) and len(text) <= 80 else "~"
        )
        if final:
            self.prefix, self.matched = "", False
        return hit


def _rows(value: object, *, playback: bool) -> list[list[int]] | None:
    if not isinstance(value, list) or len(value) > MAX_ROWS:
        return None
    result = []
    for row in value:
        if not isinstance(row, list) or len(row) != 3 or any(type(n) is not int for n in row):
            return None
        packet, start, end = row
        if not 0 <= packet <= 2**53 - 1 or not -WINDOW_MS <= start <= 0:
            return None
        if not (start <= end <= 0 if playback else 0 <= end <= WINDOW_MS):
            return None
        result.append([packet, start, end])
    return result


def _metrics(wire: list[list[int]], device: dict | None) -> dict:
    wire_gap = max((b[0] - a[0] - a[1] for a, b in zip(wire, wire[1:], strict=False)), default=None)
    delay = overlap = None
    if device is not None:
        arrivals = {packet: at for packet, at, _ in device["arrivals"]}
        first: dict[int, int] = {}
        last_end = None
        for packet, start, end in sorted(device["playback"], key=lambda row: row[1]):
            if packet in arrivals:
                first.setdefault(packet, start)
            if last_end is not None:
                overlap = max(overlap or 0, min(last_end, end) - start)
            last_end = max(last_end if last_end is not None else end, end)
        delay = max((at - arrivals[packet] for packet, at in first.items()), default=None)
    return {
        "wire_gap": None if wire_gap is None else max(0, wire_gap),
        "max_playout_delay": delay,
        "playout_overlap": overlap,
    }


def _save(record: dict) -> None:
    folder = Path(user_data_dir()) / "diagnostics" / "live-marks"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{uuid4().hex}.tmp"
    try:
        path.write_text(json.dumps(record, separators=(",", ":")), encoding="utf-8")
        path.replace(path.with_suffix(".json"))
    finally:
        path.unlink(missing_ok=True)


class PlaybackMarker:
    def __init__(self, send: Callable[[dict], Awaitable[None]]) -> None:
        self.send = send
        self.command = _SpokenMarker()
        self.wire: deque[tuple[int, int]] = deque(maxlen=MAX_ROWS)
        self.pending: dict[str, asyncio.Future] = {}
        self.jobs: set[asyncio.Task] = set()

    def observe(self, event: dict) -> None:
        kind = event.get("type")
        if kind == "session.output_audio.delta":
            audio = event.get("delta")
            if isinstance(audio, str) and audio:
                # The two GPT Live routes deliver base64-encoded PCM16 at 24 kHz.
                size = len(audio) // 4 * 3 - int(audio.endswith("=")) - int(audio.endswith("=="))
                self.wire.append((round(clock() * 1000), round(size / 48)))
        elif kind in {"session.input_transcript.delta", "session.input_transcript.done"}:
            if self.command.accepts(event):
                self.mark()

    def mark(self) -> None:
        if len(self.jobs) >= 4:
            log.warning("Live timing marker backlog is full")
            return
        now = round(clock() * 1000)
        wire = [[at - now, duration] for at, duration in self.wire if at >= now - WINDOW_MS]
        token = uuid4().hex
        result = asyncio.get_running_loop().create_future()
        self.pending[token] = result
        job = asyncio.create_task(self._capture(token, wire, result), name="live-playback-marker")
        self.jobs.add(job)
        job.add_done_callback(self.jobs.discard)

    def reply(self, message: dict) -> None:
        token = message.get("token")
        future = self.pending.get(token) if isinstance(token, str) else None
        if future is None or future.done():
            return
        arrivals = _rows(message.get("arrivals"), playback=False)
        playback = _rows(message.get("playback"), playback=True)
        if arrivals is not None and playback is not None:
            future.set_result({"arrivals": arrivals, "playback": playback})

    async def _capture(self, token: str, wire: list[list[int]], result: asyncio.Future) -> None:
        device = None
        try:
            async with asyncio.timeout(2):
                await self.send({"type": "playback_marker_request", "token": token})
                device = await result
        except Exception:  # broad-except: a disconnected surface still leaves wire evidence
            log.info("Live timing marker has no device observation")
        finally:
            self.pending.pop(token, None)
        record = {
            "version": 1,
            "window_ms": WINDOW_MS,
            "wire_arrivals": wire,
            "device": device,
            "timing_ms": _metrics(wire, device),
        }
        try:
            await asyncio.to_thread(_save, record)
        except OSError:
            log.warning("Live timing marker could not be saved", exc_info=True)

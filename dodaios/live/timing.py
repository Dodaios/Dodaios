"""Content-free startup and reply timings on separate monotonic clocks."""

from __future__ import annotations

import logging
import math
import time

log = logging.getLogger(__name__)


class ReplyTiming:
    """Measure browser-reported pauses through playout on the host clock.

    The microphone detector has hangover. A falling edge is a useful local
    proxy for the pause, never the timestamp of the last word or a model turn.
    """

    def __init__(self) -> None:
        self._talking = False
        self._last_sample = 0.0
        self._pause: float | None = None
        self._signal: float | None = None

    def media(self, talking: bool, playing: bool, now: float) -> None:
        if talking or now - self._last_sample > 1.5:
            self._pause = None
        elif self._talking:
            self._pause = now
            self._signal = None
        self._last_sample = now
        self._talking = talking
        if playing and self._pause is not None:
            delay = now - self._pause
            if self._signal is not None and delay < 30:
                log.info(
                    "Live reply mic_pause_to_signal_ms=%.0f mic_pause_to_playback_ms=%.0f",
                    (self._signal - self._pause) * 1000, delay * 1000,
                )
            self._pause = None

    def audio(self, encoded: str, now: float) -> None:
        from dodaios.live.playback import has_signal

        if self._pause is not None and self._signal is None and has_signal(encoded):
            self._signal = now


BROWSER_PHASES = frozenset({
    "microphone_ready", "worklet_ready", "capture_ready", "first_capture_frame",
    "offer_ready", "socket_open", "control_ready",
    "answer_received", "media_connected", "input_released", "first_output_audio",
    "context_prepared", "context_created", "worklet_loaded", "context_running",
    "input_started", "input_caught_up", "first_output_packet",
    "local_requests_dispatched", "rtc_destination_begin", "rtc_destination_ready",
    "peer_created", "offer_requested", "ticket_ready", "connect_permit", "socket_requested",
})


class StartupTimings:
    """Measure readiness separately from first input/output; never log audio or SDP."""

    def __init__(self, session_id: str, started_at: float | None = None) -> None:
        self.session_id = session_id
        self.started_at = time.monotonic() if started_at is None else started_at
        self.marks: dict[str, float] = {}
        self.browser_marks: dict[str, float] = {}

    def mark(self, phase: str) -> None:
        if phase in self.marks:
            return
        elapsed = max(0.0, (time.monotonic() - self.started_at) * 1000)
        self.marks[phase] = elapsed
        log.info("Voice startup session=%s clock=backend phase=%s elapsed_ms=%.1f",
                 self.session_id, phase, elapsed)

    def browser(self, marks: object) -> None:
        # Client telemetry is untrusted. Only a bounded numeric allowlist can
        # reach logs; client offsets are NEVER subtracted from server clocks.
        if not isinstance(marks, dict) or len(marks) > len(BROWSER_PHASES):
            return
        for phase, elapsed in marks.items():
            if (phase not in BROWSER_PHASES or phase in self.browser_marks
                    or isinstance(elapsed, bool) or not isinstance(elapsed, (int, float))
                    or not math.isfinite(elapsed) or not 0 <= elapsed <= 300_000):
                continue
            self.browser_marks[phase] = elapsed
            log.info("Voice startup session=%s clock=browser phase=%s elapsed_ms=%.1f",
                     self.session_id, phase, elapsed)

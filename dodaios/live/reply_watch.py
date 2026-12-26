"""Bounded recovery when a subscription call stays in listening."""

from __future__ import annotations

from dodaios.live.session import _says_something
from dodaios.speech.interrupt_intent import INTERRUPT_STOP, classify_interrupt

# Short hesitations are common in an unfinished sentence. A provider-finalized
# turn is stronger evidence. Neither alone is proof the microphone is quiet.
_OPEN_PAUSE_S = 4.0
_FINAL_PAUSE_S = 2.0
_NOTICE_AFTER_S = 5.0
_MAX_SAMPLE_GAP_S = 0.75
_LAST_WORD_GRACE_S = 1.5
_MAX_HINTS_PER_CALL = 3
_TRAILING = " \t\r\n.,!?;:…"


class ReplyWatch:
    """Advance only on fresh browser readings. Retain no speech or transcripts."""

    def __init__(self) -> None:
        self.segment = ""
        self.revision = 0
        self.pending = False
        self._final = False
        self._hinted = False
        self._hints = 0
        self._quiet_since: float | None = None
        self._last_sample: float | None = None
        self._talking = False
        self._new_speech: float | None = None
        self._length = 0
        self._prefix = 0
        self._phase_start = 0
        self._waiting = False

    def clear(self) -> None:
        # A late final spelling correction must not reopen an answered turn.
        self.revision += 1
        self.pending = False
        self._quiet_since = None
        self._new_speech = None

    def _extension(self, text: str) -> str:
        """Only new, separate words after an unchanged prefix are a continuation."""
        n = self._length
        if not n or len(text) <= n or text[n].isalnum() or hash(text[:n]) != self._prefix:
            return ""
        return text[n:].lstrip(_TRAILING)

    def _fresh_speech(self, now: float) -> bool:
        return (
            self._new_speech is not None and self._last_sample is not None
            and 0 <= now - self._last_sample <= _MAX_SAMPLE_GAP_S
            and 0 <= now - self._new_speech <= _LAST_WORD_GRACE_S
        )

    def input(self, segment: str, *, final: bool, text: str, now: float) -> None:
        """Never convert ASR into work. Only decide whether to watch for speech."""
        text = text.rstrip(_TRAILING)
        new_segment = segment != self.segment
        if new_segment and not _says_something(text):
            return
        extra = text if new_segment else self._extension(text)
        self._length, self._prefix = len(text), hash(text)
        self.revision += 1
        self.segment = segment
        # A provider final can correct the spelling or even add missing words
        # after an answer. Only a fresh streaming extension can reopen a turn.
        if new_segment or (not final and self._fresh_speech(now) and _says_something(extra)):
            self._phase_start = len(text) - len(extra)
            self._new_speech = None
            self.pending = self._hints < _MAX_HINTS_PER_CALL
            self._hinted = False
        self._final = final
        self._quiet_since = None
        # A partial "wait" may still grow into "wait, what happened?".
        # This affects reminders only, never actual interruption decisions.
        self._waiting = (
            self.pending and len(text) - self._phase_start <= 100
            and classify_interrupt(text[self._phase_start:]) == INTERRUPT_STOP
        )

    def sample(self, now: float, *, quiet: bool, talking: bool) -> str | None:
        """Detect sustained silence, never a timer firing during a stalled loop."""
        if self._last_sample is None or now - self._last_sample > _MAX_SAMPLE_GAP_S:
            self._new_speech = None
            self._quiet_since = None
        elif talking and not self._talking:
            # Keep observing the microphone after a reply or warning. Losing
            # the meter, thinking and playing audio are not speech edges.
            self.revision += 1
            self._new_speech = now
        self._last_sample = now
        self._talking = talking
        if talking and self._new_speech is not None:
            self._new_speech = now
        if not self.pending or not quiet or talking or self._waiting:
            self._quiet_since = None
            return None
        if self._quiet_since is None:
            self._quiet_since = now
        elapsed = now - self._quiet_since
        if self._hinted:
            if elapsed >= _NOTICE_AFTER_S:
                self.clear()
                return "notice"
        elif elapsed >= (_FINAL_PAUSE_S if self._final else _OPEN_PAUSE_S):
            self._hinted = True
            self._hints += 1
            self._quiet_since = now
            return "hint"
        return None

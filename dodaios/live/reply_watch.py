"""One bounded recovery hint for a subscription call stuck in listening."""

from __future__ import annotations

# Short hesitations are common in an unfinished sentence. A provider-finalized
# turn is stronger evidence. Neither alone is proof the microphone is quiet.
_OPEN_PAUSE_S = 4.0
_FINAL_PAUSE_S = 2.0
_NOTICE_AFTER_S = 5.0
_MAX_SAMPLE_GAP_S = 0.75


class ReplyWatch:
    """Advance only on fresh browser readings. Retain no speech or transcripts."""

    def __init__(self) -> None:
        self.segment = ""
        self.revision = 0
        self.pending = False
        self._final = False
        self._hinted = False
        self._quiet_since: float | None = None
        self._last_sample = 0.0

    def clear(self) -> None:
        # A late final spelling correction must not reopen an answered turn.
        self.revision += 1
        self.pending = False
        self._quiet_since = None

    def input(self, segment: str, *, final: bool) -> None:
        self.revision += 1
        if segment != self.segment:
            self.segment = segment
            self.pending = True
            self._hinted = False
        self._final = final
        self._quiet_since = None

    def sample(self, now: float, *, quiet: bool) -> str | None:
        """Detect sustained silence, never a timer firing during a stalled loop."""
        if not self.pending or not quiet:
            self._quiet_since = None
            return None
        if self._quiet_since is None or now - self._last_sample > _MAX_SAMPLE_GAP_S:
            self._quiet_since = now
        self._last_sample = now
        elapsed = now - self._quiet_since
        if self._hinted:
            if elapsed >= _NOTICE_AFTER_S:
                self.clear()
                return "notice"
        elif elapsed >= (_FINAL_PAUSE_S if self._final else _OPEN_PAUSE_S):
            self._hinted = True
            self._quiet_since = now
            return "hint"
        return None

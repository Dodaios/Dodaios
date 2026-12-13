"""Shared speech-to-text synchronization and live-caption stitching primitives.

Provider-neutral timing and transcript helpers used across every voice engine
(OpenAI Live, ChatGPT Live, Gemini Live, Vertex Live, Google subscription,
Grok Realtime, Local Voice, Local Realtime, OpenAI Realtime, and classic TTS).
Pure Python stdlib only so every layer (``core``, ``live``, ``realtime``,
``speech``) can import it with zero cycles or optional-extra dependencies.
"""

from __future__ import annotations

import array
import difflib
import re
import sys
from dataclasses import dataclass

_WORD_RE = re.compile(r"[\u3400-\u9fff\u3040-\u30ff]|[^\s\u3400-\u9fff\u3040-\u30ff]+")

#: Empirical punctuation-weighted speech rate at 1.0x speed (measured across
#: real live calls). Online EMA calibration refines this per session after each
#: cleanly completed utterance.
DEFAULT_WEIGHT_PER_S = 19.0
MIN_WEIGHT_PER_S = 13.0
MAX_WEIGHT_PER_S = 26.0
SENTENCE_PAUSE_WEIGHT = 6.0
CLAUSE_PAUSE_WEIGHT = 2.5

#: Peak PCM16 amplitude that distinguishes real vocal onset from leading digital
#: silence (~-45 dBFS).
_AUDIBLE_PCM16_PEAK = 180
#: Cap leading-silence deferral so an ultra-quiet whisper or zero-filled test
#: fixture still emits live cues before ``turn_complete``.
_MAX_SILENCE_DEFER_MS = 500.0


def utf16_len(text: str) -> int:
    """Browser string offsets count UTF-16 code units, including astral chars."""
    return len(text.encode("utf-16-le")) // 2


def char_index_from_utf16(text: str, utf16_offset: int) -> int:
    """Convert a UTF-16 code-unit offset back into a Python ``str`` index."""
    if utf16_offset <= 0:
        return 0
    units = 0
    for idx, ch in enumerate(text):
        units += 2 if ord(ch) > 0xFFFF else 1
        if units >= utf16_offset:
            return idx + 1
    return len(text)


def word_spans(text: str) -> list[tuple[int, int, float, float]]:
    """Return ``(char_start, char_end, start_weight, end_weight)`` per word."""
    matches = list(_WORD_RE.finditer(text))
    spans: list[tuple[int, int, float, float]] = []
    acc = 0.0
    last_idx = len(matches) - 1
    for idx, match in enumerate(matches):
        token = match.group()
        start_w = acc
        acc += max(2, len(token))
        if idx < last_idx:
            tail = token[-1]
            if tail in ".!?。！？":
                acc += SENTENCE_PAUSE_WEIGHT
            elif tail in ",;:，；：":
                acc += CLAUSE_PAUSE_WEIGHT
        spans.append((match.start(), match.end(), start_w, acc))
    return spans


def spoken_utf16_for_elapsed(
    text: str,
    played_s: float,
    *,
    rate: float = DEFAULT_WEIGHT_PER_S,
    anchor: int = 0,
    current_utf16: int = 0,
) -> int:
    """Compute the monotonic UTF-16 spoken cursor for ``played_s`` seconds."""
    if not text or played_s <= 0.0:
        return max(0, current_utf16)
    anchor_idx = max(0, min(anchor, len(text)))
    tail = text[anchor_idx:]
    spans = word_spans(tail)
    if not spans:
        return max(current_utf16, utf16_len(text[:anchor_idx]))
    budget = played_s * max(MIN_WEIGHT_PER_S, min(MAX_WEIGHT_PER_S, rate))
    reached_tail = 0
    for _start_i, end_i, start_w, _end_w in spans:
        if start_w <= budget:
            reached_tail = end_i
        else:
            break
    return max(current_utf16, utf16_len(text[: anchor_idx + reached_tail]))


def best_sentence_end(text: str, expected_weight: float) -> int | None:
    """Find the sentence-ending char index in ``text`` closest to ``expected_weight``."""
    candidates: list[tuple[float, int]] = []
    for _start_i, end_i, _start_w, end_w in word_spans(text):
        if end_i < len(text) and text[end_i - 1] in ".!?。！？":
            candidates.append((abs(end_w - expected_weight), end_i))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0])
    return candidates[0][1]


def calibrate_rate(
    current_rate: float, text_weight: float, audio_seconds: float,
) -> float:
    """Refine the per-session speaking-rate estimate using a bounded EMA."""
    if audio_seconds < 0.7 or text_weight < 12.0:
        return current_rate
    observed = text_weight / audio_seconds
    if not (9.0 <= observed <= 34.0):
        return current_rate
    blended = 0.65 * current_rate + 0.35 * observed
    return max(MIN_WEIGHT_PER_S, min(MAX_WEIGHT_PER_S, blended))


def pcm16_first_audible_ms(
    pcm: bytes, sample_rate: int, *, threshold: int = _AUDIBLE_PCM16_PEAK,
) -> float | None:
    """Return the ms offset of the first non-silent 10 ms window in PCM16 mono."""
    sample_count = len(pcm) // 2
    if sample_count <= 0 or sample_rate <= 0:
        return None
    samples = array.array("h")
    samples.frombytes(pcm[: sample_count * 2])
    if sys.byteorder != "little":
        samples.byteswap()
    step = max(1, sample_rate // 100)  # 10 ms window
    for offset in range(0, sample_count, step):
        window = samples[offset : offset + step]
        if max(abs(min(window)), abs(max(window))) >= threshold:
            return offset * 1000.0 / sample_rate
    return None


def strip_leading_ellipsis(text: str) -> tuple[bool, str]:
    """Strip a sliding-window leading ``…`` or ``...`` marker, returning ``(had_it, body)``."""
    clean = " ".join(text.split())
    if clean.startswith("…"):
        return True, clean[1:].lstrip()
    if clean.startswith("..."):
        return True, clean[3:].lstrip()
    return False, clean


def _aligned_case(text: str) -> str:
    """Keep one character per source position when comparing splice offsets.

    Unicode case folding can expand a single letter. Using a folded index to
    slice the original string then duplicates letters at a sliding boundary.
    """
    folded = text.casefold()
    if len(folded) == len(text):
        return folded
    return "".join(c if len(lower := c.lower()) != 1 else lower for c in text)


def merge_heard(accumulated: str, incoming: str) -> str:
    """Stitch single-line sliding status-row transcripts into one full paragraph."""
    ellipsized, body = strip_leading_ellipsis(incoming)
    if not body:
        return accumulated
    if not accumulated:
        return body
    if not ellipsized and (
        len(accumulated) <= len(body) + 25
        or accumulated[:12].casefold() == body[:12].casefold()
    ):
        return body

    window_start = max(0, len(accumulated) - max(len(body) * 2, 140))
    tail = accumulated[window_start:]
    tail_low = _aligned_case(tail)
    body_low = _aligned_case(body)

    min_prefix = min(len(body_low), 6)
    for k in range(len(body_low), min_prefix - 1, -1):
        pos = tail_low.rfind(body_low[:k])
        if pos != -1 and len(tail) - (pos + k) <= max(35, len(body) // 2):
            return accumulated[: window_start + pos] + body

    matcher = difflib.SequenceMatcher(None, tail_low, body_low, autojunk=False)
    best = max(matcher.get_matching_blocks(), key=lambda block: block.size)
    if best.size >= 8 and best.b <= len(body) // 2:
        splice = max(0, best.a - best.b)
        if best.b > 0 and splice > 0 and not tail[splice - 1].isspace():
            space = tail.rfind(" ", 0, splice)
            if space != -1 and splice - space <= 15:
                splice = space + 1
        prefix = accumulated[: window_start + splice].rstrip()
        return f"{prefix} {body}".strip() if prefix else body

    return f"{accumulated.rstrip()} {body}".strip()


def combine_said_and_heard(said: str, heard: str) -> str:
    """Combine a committed partial user line with live status-row continuation."""
    if not heard:
        return said
    if not said:
        return heard
    if heard.casefold().startswith(said.casefold()):
        return heard
    if said.casefold().startswith(heard.casefold()):
        return said
    window_start = max(0, len(said) - max(len(heard) * 2, 140))
    tail_low = _aligned_case(said[window_start:])
    heard_low = _aligned_case(heard)
    min_prefix = min(len(heard_low), 8)
    for k in range(len(heard_low), min_prefix - 1, -1):
        pos = tail_low.rfind(heard_low[:k])
        if pos != -1 and len(tail_low) - (pos + k) <= max(35, len(heard) // 2):
            return said[: window_start + pos] + heard
    return f"{said.rstrip()} {heard}".strip()


def _matches_said_tail(body_low: str, said_low: str, *, ellipsized: bool) -> bool:
    body_words = [w for w in re.findall(r"\w+", body_low) if len(w) >= 2]
    said_words = [w for w in re.findall(r"\w+", said_low) if len(w) >= 2]
    if not body_words or not said_words:
        return False
    if len(body_words) <= len(said_words) and said_words[-len(body_words) :] == body_words:
        return True
    if not ellipsized or len(body_words) < 3:
        return False
    tail_words = set(re.findall(r"\w+", said_low[-max(len(body_low) * 2, 160) :]))
    matched = sum(1 for w in body_words if w in tail_words)
    return matched / len(body_words) >= 0.6


def heard_is_stale_tail(
    heard: str, said: str, stale_heard: str, *, can_linger: bool = False,
) -> bool:
    """True when ``heard`` is merely the status row lingering from ``said``."""
    clean_heard = " ".join(heard.split())
    if not clean_heard or (stale_heard and clean_heard == stale_heard):
        return True
    ellipsized, body = strip_leading_ellipsis(clean_heard)
    if not body:
        return True
    said_low = said.casefold()
    body_low = body.casefold()
    if body_low == said_low or (ellipsized and body_low in said_low):
        return True
    if (ellipsized or can_linger) and said_low:
        return _matches_said_tail(body_low, said_low, ellipsized=ellipsized)
    return False


def merge_live_user_transcript(
    previous: str, incoming: str, *, append_fragment: bool = False,
) -> str:
    """Merge a live user transcript update without dropping earlier words.

    Handles three provider shapes transparently:
    - Sliding ``…``-ellipsized windows (stitched via :func:`merge_heard`).
    - Cumulative full-turn snapshots (replaced when growing/revising, stitched
      if truncated to a trailing window).
    - Incremental chunk streams when ``append_fragment=True`` (concatenated
      cleanly without duplicating overlapping boundaries).
    """
    if not incoming:
        return previous
    ellipsized, _body = strip_leading_ellipsis(incoming)
    if ellipsized:
        return merge_heard(previous, incoming)
    if not previous:
        return incoming
    if not append_fragment:
        if len(incoming) + 25 < len(previous) and not previous.casefold().startswith(
            incoming[: min(12, len(incoming))].casefold()
        ):
            return merge_heard(previous, incoming)
        return incoming
    # Incremental chunk provider: avoid doubling if provider re-sent cumulative text.
    if incoming.casefold().startswith(previous.casefold()):
        return incoming
    if previous.endswith((" ", "\n")) or incoming.startswith(
        (" ", "\n", ".", ",", "!", "?", ";", ":")
    ):
        return previous + incoming
    return f"{previous} {incoming}"


@dataclass(frozen=True, slots=True)
class SpeechCue:
    """One contiguous word-timing cue aligned to a session's PCM audio timeline."""

    line_id: str
    text: str
    char_start: int
    char_end: int
    start_ms: float
    end_ms: float


class AudioAnchoredCuePlanner:
    """Map PCM audio chunks + streaming text onto ``speech_timing`` cues.

    Used by every browser-audio voice engine whose upstream wire does not supply
    per-word source timestamps (Gemini Live, Vertex Live, Grok Realtime, Local
    Voice, Local Realtime, OpenAI Realtime). Because the browser's
    ``PcmPlayback`` worklet advances ``DevicePlaybackTimeline`` strictly from
    hardware ``audibleContextTime(ctx)``, cues only turn white as their PCM
    samples actually leave the speaker — pausing on underruns and staying grey
    after barge-in.
    """

    def __init__(self, *, rate: float = DEFAULT_WEIGHT_PER_S) -> None:
        self.rate = rate
        self.timeline_ms = 0.0
        self._line_id = ""
        self._text = ""
        self._cued_chars = 0
        self._turn_audio_start_ms: float | None = None
        self._turn_first_pcm_ms: float | None = None
        self._turn_audio_end_ms = 0.0
        self._emitted: list[SpeechCue] = []

    def on_audio(self, pcm: bytes, sample_rate: int) -> tuple[float, float, list[SpeechCue]]:
        """Stamp one PCM16 mono chunk onto the session timeline and flush ready cues."""
        sample_count = len(pcm) // 2
        rate_hz = max(1, int(sample_rate or 24_000))
        dur_ms = sample_count * 1000.0 / rate_hz
        start_ms = self.timeline_ms
        end_ms = start_ms + dur_ms
        self.timeline_ms = end_ms
        if self._turn_first_pcm_ms is None:
            self._turn_first_pcm_ms = start_ms
        if self._turn_audio_start_ms is None:
            onset = pcm16_first_audible_ms(pcm, rate_hz)
            if onset is not None:
                self._turn_audio_start_ms = start_ms + onset
            elif end_ms - self._turn_first_pcm_ms >= _MAX_SILENCE_DEFER_MS:
                self._turn_audio_start_ms = self._turn_first_pcm_ms
        self._turn_audio_end_ms = end_ms
        cues = self._emit_ready_cues(final=False) if self._turn_audio_start_ms is not None else []
        return start_ms, end_ms, cues

    def on_transcript(self, line_id: str, text: str) -> list[SpeechCue]:
        """Accept a cumulative assistant caption snapshot and emit ready word cues."""
        if not line_id or not text:
            return []
        if line_id != self._line_id or (self._text and not text.startswith(self._text)):
            if self._line_id and self._emitted:
                # A second caption segment in the same audio turn starts where the first ended.
                self._turn_audio_start_ms = max(self._turn_audio_end_ms, self._emitted[-1].end_ms)
                self._turn_first_pcm_ms = self._turn_audio_start_ms
            self._line_id = line_id
            self._text = ""
            self._cued_chars = 0
            self._emitted = []
        self._text = text
        if self._turn_audio_start_ms is None:
            return []
        return self._emit_ready_cues(final=False)

    def on_turn_complete(self) -> list[SpeechCue]:
        """Flush trailing words, tighten overshot tail cues to real audio end, and calibrate."""
        cues = self._emit_ready_cues(final=True)
        anchor = (
            self._turn_audio_start_ms
            if self._turn_audio_start_ms is not None
            else self._turn_first_pcm_ms
        )
        if self._emitted and anchor is not None and self._turn_audio_end_ms > anchor + 50.0:
            actual_ms = self._turn_audio_end_ms - anchor
            est_end = self._emitted[-1].end_ms
            if est_end > self._turn_audio_end_ms + 40.0 and est_end > anchor:
                cues.extend(self._rescale_emitted(anchor, actual_ms / (est_end - anchor)))
            spans = word_spans(self._text)
            if spans:
                self.rate = calibrate_rate(self.rate, spans[-1][3], actual_ms / 1000.0)
        self._reset_turn()
        return cues

    def on_clear(self, *, reset_timeline: bool = False) -> None:
        """Discard the active turn after barge-in or cancel; keep calibrated rate."""
        self._reset_turn()
        if reset_timeline:
            self.timeline_ms = 0.0

    def _reset_turn(self) -> None:
        self._line_id = ""
        self._text = ""
        self._cued_chars = 0
        self._turn_audio_start_ms = None
        self._turn_first_pcm_ms = None
        self._turn_audio_end_ms = 0.0
        self._emitted = []

    def _rescale_emitted(self, anchor: float, scale: float) -> list[SpeechCue]:
        updated: list[SpeechCue] = []
        for cue in self._emitted:
            s_ms = anchor + (cue.start_ms - anchor) * scale
            e_ms = anchor + (cue.end_ms - anchor) * scale
            s_ms = max(anchor, min(s_ms, self._turn_audio_end_ms - 1.0))
            e_ms = max(s_ms + 1.0, min(e_ms, self._turn_audio_end_ms))
            updated.append(
                SpeechCue(
                    line_id=cue.line_id,
                    text=self._text,
                    char_start=cue.char_start,
                    char_end=cue.char_end,
                    start_ms=s_ms,
                    end_ms=e_ms,
                )
            )
        return updated

    def _emit_ready_cues(self, *, final: bool) -> list[SpeechCue]:
        anchor = (
            self._turn_audio_start_ms
            if self._turn_audio_start_ms is not None
            else self._turn_first_pcm_ms
        )
        if anchor is None or not self._line_id or not self._text:
            return []
        spans = word_spans(self._text)
        if not spans:
            return []
        text_complete = final or self._text[-1].isspace() or self._text[-1] in ".!?,;:。！？，；："
        limit = len(spans) if text_complete else len(spans) - 1
        emitted: list[SpeechCue] = []
        for idx in range(limit):
            _w_start, w_end, start_w, end_w = spans[idx]
            if w_end <= self._cued_chars:
                continue
            c_end_idx = len(self._text) if (final and idx == limit - 1) else w_end
            char_start = utf16_len(self._text[: self._cued_chars])
            char_end = utf16_len(self._text[:c_end_idx])
            if char_end <= char_start:
                continue
            start_ms = anchor + (start_w / self.rate) * 1000.0
            end_ms = anchor + (end_w / self.rate) * 1000.0
            if self._emitted:
                start_ms = max(start_ms, self._emitted[-1].start_ms)
            if end_ms <= start_ms + 1.0:
                end_ms = start_ms + 40.0
            cue = SpeechCue(
                line_id=self._line_id,
                text=self._text,
                char_start=char_start,
                char_end=char_end,
                start_ms=start_ms,
                end_ms=end_ms,
            )
            self._emitted.append(cue)
            emitted.append(cue)
            self._cued_chars = c_end_idx
        return emitted


class PlaybackCursorTracker:
    """Map desktop ``AudioPlayer`` / ``DesktopRealtimePlayback`` progress to UTF-16 chars."""

    def __init__(self, *, rate: float = DEFAULT_WEIGHT_PER_S) -> None:
        self.rate = rate
        self._text = ""
        self._cursor = 0

    @property
    def cursor(self) -> int:
        return self._cursor

    def reset(self) -> None:
        self._text = ""
        self._cursor = 0

    def update(self, text: str, played_seconds: float) -> int:
        """Advance the monotonic UTF-16 spoken cursor for ``text`` at ``played_seconds``."""
        if not text:
            return 0
        if self._text and not text.startswith(self._text):
            self._cursor = 0
        self._text = text
        self._cursor = spoken_utf16_for_elapsed(
            text, played_seconds, rate=self.rate, current_utf16=self._cursor,
        )
        return self._cursor

    def complete(self, text: str, audio_seconds: float) -> int:
        """Snap cursor to the end of ``text`` and calibrate the per-session rate."""
        if not text:
            self.reset()
            return 0
        spans = word_spans(text)
        if spans and audio_seconds > 0.0:
            self.rate = calibrate_rate(self.rate, spans[-1][3], audio_seconds)
        end = utf16_len(text)
        self.reset()
        return end

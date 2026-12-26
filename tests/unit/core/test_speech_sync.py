"""Unit tests for the shared provider-neutral speech_sync module."""

from __future__ import annotations

import struct

from dodaios.core.speech_sync import (
    DEFAULT_WEIGHT_PER_S,
    AudioAnchoredCuePlanner,
    PlaybackCursorTracker,
    combine_said_and_heard,
    merge_live_user_transcript,
    pcm16_first_audible_ms,
    spoken_utf16_for_elapsed,
    utf16_len,
)


def _pcm(ms: int, *, rate: int = 24_000, amplitude: int = 0) -> bytes:
    count = int(rate * ms / 1000)
    return struct.pack(f"<{count}h", *([amplitude] * count))


def test_pcm16_first_audible_ms_skips_leading_silence():
    silent = _pcm(120, amplitude=0)
    voiced = _pcm(100, amplitude=4000)
    assert pcm16_first_audible_ms(silent, 24_000) is None
    onset = pcm16_first_audible_ms(silent + voiced, 24_000)
    assert onset is not None
    assert 115.0 <= onset <= 125.0


def test_cue_planner_buffers_text_until_audible_onset_and_emits_contiguous_cues():
    planner = AudioAnchoredCuePlanner()
    # Text arrives before any audio chunk.
    assert planner.on_transcript("live:s1:a1", "Hello world, this works.") == []
    # 100 ms of leading silence, then 200 ms of speech.
    s1, e1, cues1 = planner.on_audio(_pcm(100, amplitude=0), 24_000)
    assert (s1, e1) == (0.0, 100.0)
    assert cues1 == []
    s2, e2, cues2 = planner.on_audio(_pcm(200, amplitude=5000), 24_000)
    assert (s2, e2) == (100.0, 300.0)
    assert cues2
    assert cues2[0].start_ms == 100.0
    assert cues2[0].char_start == 0
    assert cues2[-1].char_end == utf16_len("Hello world, this works.")
    for prev, nxt in zip(cues2, cues2[1:], strict=False):
        assert nxt.char_start == prev.char_end
        assert nxt.start_ms >= prev.start_ms


def test_cue_planner_holds_partial_token_and_rescales_overshot_tail_on_turn_complete():
    planner = AudioAnchoredCuePlanner()
    # Leading audio arrives first (e.g. laggy transcription provider).
    planner.on_audio(_pcm(1800, amplitude=3500), 24_000)
    # Partial word without trailing space or punctuation is held back until completed.
    cues_part = planner.on_transcript("live:s1:a1", "Hel")
    assert cues_part == []
    cues_full = planner.on_transcript(
        "live:s1:a1", "Hello everyone, this fast voice finishes quickly.",
    )
    assert cues_full
    # Voice actually finished in 1.8s (~25.8 wt/s) — faster than 19 wt/s (~2.5s estimate).
    tail_cues = planner.on_turn_complete()
    assert tail_cues
    assert max(c.end_ms for c in tail_cues) <= 1800.0 + 1e-6
    # Online calibration adjusted the speaking rate upward toward the faster voice.
    assert planner.rate > DEFAULT_WEIGHT_PER_S


def test_cue_planner_clear_preserves_calibrated_rate():
    planner = AudioAnchoredCuePlanner(rate=22.5)
    planner.on_audio(_pcm(300, amplitude=3000), 24_000)
    planner.on_transcript("live:s1:a1", "Interrupted reply.")
    planner.on_clear()
    assert planner.rate == 22.5
    assert planner.timeline_ms == 300.0
    assert planner.on_turn_complete() == []


def test_playback_cursor_tracker_advances_monotonically_and_calibrates():
    tracker = PlaybackCursorTracker()
    text = "First sentence here. Second sentence follows."
    c1 = tracker.update(text, 0.2)
    c2 = tracker.update(text, 1.0)
    assert 0 < c1 < c2 <= utf16_len(text)
    end = tracker.complete(text, 2.0)
    assert end == utf16_len(text)
    assert tracker.rate > DEFAULT_WEIGHT_PER_S


def test_spoken_utf16_handles_surrogate_pairs_and_onset():
    text = "Hi 😀 there"
    assert spoken_utf16_for_elapsed(text, 0.01) == utf16_len("Hi")
    assert spoken_utf16_for_elapsed(text, 2.0) == utf16_len(text)


def test_window_offsets_survive_expanding_unicode_case_folds():
    prefix = "Groß, Straße, "  # i18n-allow: speech with expanding letters
    before = prefix + "send it on Friday"
    revision = "send it on Tuesday"
    assert merge_live_user_transcript(before, "…" + revision) == prefix + revision
    assert combine_said_and_heard(before, revision) == prefix + revision


def test_merge_live_user_transcript_covers_sliding_cumulative_and_chunk_modes():
    # Sliding ellipsis window stitching.
    s = merge_live_user_transcript("", "Today we want to test a very long spoken paragraph")
    s = merge_live_user_transcript(s, "… a very long spoken paragraph with multiple clauses")
    s = merge_live_user_transcript(s, "… spoken paragraph with multiple clauses and no lost words")
    assert s == (
        "Today we want to test a very long spoken paragraph "
        "with multiple clauses and no lost words"
    )
    # Incremental chunk appending without doubling cumulative repeats.
    c = merge_live_user_transcript("First part", "second part.", append_fragment=True)
    assert c == "First part second part."
    c2 = merge_live_user_transcript(c, "First part second part. Third.", append_fragment=True)
    assert c2 == "First part second part. Third."

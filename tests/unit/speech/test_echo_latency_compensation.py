"""Tests for output-device latency compensation in post-speech echo suppression."""

from __future__ import annotations

import builtins
import math
import time
from types import SimpleNamespace

import pytest

from dodaios.speech.echo_guard import (
    DEFAULT_OUTPUT_LATENCY_CAP_S,
    compute_post_speech_suppression_s,
    resolve_output_latency_s,
)
from dodaios.speech.pipeline import SpeechPipeline


class _PlayerWithLatency:
    def __init__(self, latency: object) -> None:
        self.output_latency_s = latency


class _RaisingPlayer:
    @property
    def output_latency_s(self) -> float:
        raise RuntimeError("audio backend unavailable")


def test_resolve_output_latency_reads_and_bounds_player_latency() -> None:
    assert resolve_output_latency_s(_PlayerWithLatency(0.24)) == pytest.approx(0.24)
    assert resolve_output_latency_s(_PlayerWithLatency((0.08, 0.32))) == pytest.approx(0.32)
    assert resolve_output_latency_s(
        _PlayerWithLatency(9.5), max_latency_s=1.2
    ) == pytest.approx(1.2)
    assert resolve_output_latency_s(
        _PlayerWithLatency(99.0)
    ) == pytest.approx(DEFAULT_OUTPUT_LATENCY_CAP_S)


@pytest.mark.parametrize(
    "bad_value",
    [None, 0.0, -0.5, math.nan, math.inf, -math.inf, "not-a-number", True, []],
)
def test_resolve_output_latency_handles_malformed_values_with_fallback(
    bad_value: object,
) -> None:
    assert resolve_output_latency_s(
        _PlayerWithLatency(bad_value), fallback_s=0.15
    ) == pytest.approx(0.15)
    assert resolve_output_latency_s(_RaisingPlayer(), fallback_s=0.2) == pytest.approx(0.2)
    assert resolve_output_latency_s(None) == 0.0


def test_resolve_output_latency_headless_probe_degrades_safely(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_import = builtins.__import__

    def _missing_sd(name: str, *args: object, **kwargs: object) -> object:
        if name == "sounddevice":
            raise ImportError("no PortAudio on headless host")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _missing_sd)
    assert resolve_output_latency_s(None, probe_device=True, fallback_s=0.12) == pytest.approx(0.12)


def test_resolve_output_latency_probe_device_uses_sounddevice_info(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_sd = SimpleNamespace(
        query_devices=lambda *args, **kwargs: {
            "default_high_output_latency": 0.42,
            "default_low_output_latency": 0.10,
        }
    )
    monkeypatch.setitem(__import__("sys").modules, "sounddevice", fake_sd)
    assert resolve_output_latency_s(None, probe_device=True) == pytest.approx(0.42)


def test_compute_post_speech_suppression_respects_disabled_base() -> None:
    assert compute_post_speech_suppression_s(
        0.0, player=_PlayerWithLatency(0.4)
    ) == (0.0, 0.0)
    assert compute_post_speech_suppression_s(
        -1.0, player=_PlayerWithLatency(0.4)
    ) == (0.0, 0.0)
    assert compute_post_speech_suppression_s(
        math.nan, player=_PlayerWithLatency(0.4)
    ) == (0.0, 0.0)


def test_compute_post_speech_suppression_adds_bounded_latency() -> None:
    total, latency = compute_post_speech_suppression_s(
        0.6, player=_PlayerWithLatency(0.35)
    )
    assert latency == pytest.approx(0.35)
    assert total == pytest.approx(0.95)


def test_pipeline_suppress_after_tts_compensates_output_device_latency() -> None:
    pipe = SpeechPipeline.__new__(SpeechPipeline)
    pipe._post_tts_listen_suppression_s = 0.5
    pipe._input_suppressed_until_ns = 0
    pipe._player = _PlayerWithLatency(0.4)

    before_ns = time.time_ns()
    pipe._suppress_session_input_after_tts("response")
    delta_s = (pipe._input_suppressed_until_ns - before_ns) / 1_000_000_000

    # Base 0.5s + output latency 0.4s = 0.9s (allow small scheduling slack).
    assert 0.85 <= delta_s <= 1.25


def test_pipeline_suppress_after_tts_headless_without_player() -> None:
    pipe = SpeechPipeline.__new__(SpeechPipeline)
    pipe._post_tts_listen_suppression_s = 0.5
    pipe._input_suppressed_until_ns = 0
    pipe._player = None

    before_ns = time.time_ns()
    pipe._suppress_session_input_after_tts("response")
    delta_s = (pipe._input_suppressed_until_ns - before_ns) / 1_000_000_000

    assert 0.45 <= delta_s <= 0.85

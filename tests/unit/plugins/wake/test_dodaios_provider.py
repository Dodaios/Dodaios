"""Replay synthetic development clips through the shipped numerical path."""

from pathlib import Path

import numpy as np
import pytest

from dodaios.core.protocols import AudioChunk
from dodaios.plugins.wake import dodaios_provider
from dodaios.plugins.wake.dodaios_provider import STRIDE, Detector, DodaiosWakeProvider

FIXTURE = Path(__file__).resolve().parents[3] / "fixtures" / "dodaios-wake.npz"


@pytest.fixture
def quiet_output(monkeypatch):
    monkeypatch.setattr(dodaios_provider, "_output_active", lambda: False)


async def test_output_probe_works_on_detector_worker():
    import asyncio

    assert isinstance(await asyncio.to_thread(dodaios_provider._output_active), bool)


async def test_playback_rejects_faint_copy_but_allows_speech(monkeypatch):
    provider = DodaiosWakeProvider()
    target = clip("target")
    faint = (target * 0.01).astype("<i2").tobytes()
    peaks = iter([True, False])
    monkeypatch.setattr(dodaios_provider, "_output_active", lambda: next(peaks, False))
    assert not [word async for word in provider.detect(chunks(faint))]
    assert provider.stats()["playback_windows"] >= 2
    assert [word async for word in provider.detect(chunks(faint))] == ["Dodaios"]
    monkeypatch.setattr(dodaios_provider, "_output_active", lambda: True)
    provider = DodaiosWakeProvider()
    assert [word async for word in provider.detect(chunks(target.tobytes()))] == ["Dodaios"]


async def test_two_near_matches_and_a_single_peak_do_not_wake(monkeypatch):
    provider = DodaiosWakeProvider()
    scores = iter((0.948, 0.9732, 0.9999, 0.975))
    monkeypatch.setattr(Detector, "score", lambda self, pcm: next(scores))
    assert not [word async for word in provider.detect(chunks(bytes(8 * STRIDE)))]
    assert provider.stats()["triggers"] == 0


def clip(name):
    with np.load(FIXTURE, allow_pickle=False) as data:
        return data[name]


async def chunks(pcm):
    for i in range(0, len(pcm), 1024):
        yield AudioChunk(pcm=pcm[i : i + 1024], sample_rate=16000, timestamp_ns=i * 31250)


@pytest.mark.parametrize("gain", [0.005, 0.02, 0.25, 1, 2])
async def test_quiet_and_normal_microphones_trigger_only_dodaios(gain, quiet_output):
    provider = DodaiosWakeProvider()
    assert provider._model is None
    assert provider.supported_keywords == ("Dodaios",)
    pcm = (clip("target") * gain).astype("<i2").tobytes()
    assert [word async for word in provider.detect(chunks(pcm))] == ["Dodaios"]
    assert provider.stats()["triggers"] == 1
    await provider.stop()
    assert provider._model is None


async def test_negatives_silence_and_fan_noise_stay_idle():
    provider = DodaiosWakeProvider()
    fan = np.random.default_rng(42).normal(0, 1000, 160000).astype("<i2")
    for samples in (clip("close"), clip("other"), fan, np.zeros(48000, "<i2")):
        assert not [word async for word in provider.detect(chunks(samples.tobytes()))]


async def test_near_silent_bleed_and_unvoiced_noise_stay_idle_across_rearms():
    target = clip("target")
    # A faint copy just clears the old single-sample peak gate. Randomizing
    # phase every 2.5 ms keeps the spectral envelope but breaks periodicity.
    bleed = (target * 0.003).astype("<i2")
    blocks = np.pad(target, (0, -len(target) % 40)).reshape(-1, 40)
    magnitude = np.abs(np.fft.rfft(blocks))
    phase = np.random.default_rng(42).uniform(0, 2 * np.pi, magnitude.shape)
    noise = np.fft.irfft(magnitude * np.exp(1j * phase)).astype("<i2")
    provider = DodaiosWakeProvider()
    for samples in (bleed, noise, bleed, noise):
        before = provider.stats()["unvoiced_windows"]
        assert not [word async for word in provider.detect(chunks(samples.tobytes()))]
        assert provider.stats()["unvoiced_windows"] > before
    assert provider.stats()["triggers"] == 0
    assert [word async for word in provider.detect(chunks(target.tobytes()))] == ["Dodaios"]


async def test_cooldown_survives_rearming(monkeypatch):
    from dodaios.plugins.wake import dodaios_provider as mod

    class Clock:
        now = 1.0

        @classmethod
        def monotonic(cls):
            return cls.now

    monkeypatch.setattr(mod, "time", Clock)
    provider = DodaiosWakeProvider(cooldown_s=2)
    for now, expected in ((1.0, ["Dodaios"]), (2.9, []), (3.0, ["Dodaios"])):
        Clock.now = now
        assert [
            word async for word in provider.detect(chunks(clip("target").tobytes()))
        ] == expected


def test_arbitrary_fragments_stream_identically_and_reset_discards_partial_word():
    data = clip("target").tobytes()
    whole, split = Detector(), Detector()
    expected = whole.feed(data)
    scores = []
    for i in range(0, len(data), 339):
        scores.extend(split.feed(data[i : i + 339]))
    assert scores == expected
    assert len(split.pending) < 2 * STRIDE
    split.reset()
    assert split.feed(bytes(2 * STRIDE)) == [0]
    assert not split.pending


def test_single_peak_is_not_an_activation(monkeypatch):
    model = Detector()
    sequence = iter((0.99, 0.01, 0.95, 0.96))
    monkeypatch.setattr(model, "score", lambda x: next(sequence))
    assert model.feed(bytes(8 * STRIDE)) == [0, 0.01, 0.01, 0.95]


async def test_score_observer_shares_existing_capture_and_stops_cleanly():
    provider = DodaiosWakeProvider()
    observer = provider.stream()
    assert not [word async for word in provider.detect(chunks(bytes(2 * STRIDE)))]
    assert await anext(observer) == 0
    await provider.stop()
    assert await anext(observer, None) is None


@pytest.mark.parametrize("channel", [0, 1])
async def test_bare_word_rejects_loud_render_copy_but_accepts_unrelated_output(
    monkeypatch, channel
):
    from dodaios.plugins.wake.playback_reference import PlaybackReference

    target = clip("target")
    reference = PlaybackReference()
    monkeypatch.setattr(reference, "touch", lambda: None)
    monkeypatch.setattr(dodaios_provider, "PlaybackReference", lambda: reference)
    monkeypatch.setattr(dodaios_provider, "_output_active", lambda: True)
    provider = DodaiosWakeProvider()
    provider._compare_output = True
    # Inverted, delayed, quieter render signal on only one stereo channel.
    stereo = np.zeros((32000, 2), dtype=np.float32)
    stereo[7200 : 7200 + len(target), channel] = -target.astype(float) / 65536
    reference._blocks.append(stereo)
    noisy = target + np.random.default_rng(42).normal(0, 50, len(target))
    assert not [word async for word in provider.detect(chunks(noisy.astype("<i2").tobytes()))]
    assert provider.stats()["echo_windows"] >= 2
    assert not reference._blocks
    assert reference._stop.is_set()

    reference = PlaybackReference()
    monkeypatch.setattr(reference, "touch", lambda: None)
    other = clip("other").astype(np.float32) / 32768
    reference._blocks.append(np.column_stack((other, other)))
    assert [word async for word in provider.detect(chunks(target.tobytes()))] == ["Dodaios"]


def test_output_reference_never_falls_back_to_input(monkeypatch):
    import sys
    from types import SimpleNamespace

    from dodaios.plugins.wake.playback_reference import PlaybackReference

    mic = SimpleNamespace(id="same", isloopback=False)
    wrong = SimpleNamespace(id="other", isloopback=True)
    devices = SimpleNamespace(
        default_speaker=lambda: SimpleNamespace(id="same"),
        all_microphones=lambda include_loopback: [mic, wrong],
    )
    monkeypatch.setitem(sys.modules, "soundcard", devices)
    with pytest.raises(RuntimeError, match="No monitor"):
        PlaybackReference()._capture()


def test_output_capture_sleeps_between_blocks_unless_behind(monkeypatch):
    """The capture library polls the device in a tight loop; waiting first keeps it idle."""
    import sys
    import time
    from types import SimpleNamespace

    from dodaios.plugins.wake import playback_reference
    from dodaios.plugins.wake.playback_reference import PlaybackReference

    reference = PlaybackReference()
    events: list[str | float] = []
    # A perf_counter that only record() moves, so how long each read took is exact:
    # two blocks already waiting (a backlog), then blocks the device still had to fill.
    now = 0.0
    takes = iter([0.0005, 0.0005, 0.005, 0.005])

    class Stream:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def record(self, numframes):
            nonlocal now
            took = next(takes, None)
            if took is None:
                reference._stop.set()
                took = 0.0
            now += took
            events.append("read")
            return np.zeros((numframes, 2), dtype=np.float32)

    sizes: list[int] = []

    def recorder(samplerate, channels, blocksize):
        sizes.append(blocksize)
        return Stream()

    speaker = SimpleNamespace(id="out")
    loopback = SimpleNamespace(id="out", isloopback=True, recorder=recorder)
    monkeypatch.setitem(
        sys.modules,
        "soundcard",
        SimpleNamespace(
            default_speaker=lambda: speaker,
            all_microphones=lambda include_loopback: [loopback],
        ),
    )
    monkeypatch.setattr(
        playback_reference,
        "time",
        SimpleNamespace(monotonic=time.monotonic, perf_counter=lambda: now),
    )
    stop = reference._stop
    monkeypatch.setattr(
        reference, "_stop", SimpleNamespace(is_set=stop.is_set, set=stop.set, wait=events.append)
    )
    reference._last_input = time.monotonic() + 60

    reference._capture()

    pace = playback_reference._PACE
    # Backlog reads go on at once, each filled read waits one pace, the last finds the stop.
    assert events == ["read", "read", "read", pace, "read", pace, "read"]
    assert sizes == [playback_reference._BUFFER]
    assert len(reference._blocks) == 4


async def test_loud_playback_during_monitor_startup_does_not_wake(monkeypatch):
    from dodaios.plugins.wake.playback_reference import PlaybackReference

    monkeypatch.setattr(PlaybackReference, "touch", lambda self: None)
    peaks = iter([True, False])
    monkeypatch.setattr(dodaios_provider, "_output_active", lambda: next(peaks, False))
    provider = DodaiosWakeProvider()
    provider._compare_output = True
    pcm = clip("target").tobytes()
    assert not [word async for word in provider.detect(chunks(pcm))]
    assert provider.stats()["playback_windows"] >= 2
    assert [word async for word in provider.detect(chunks(pcm))] == ["Dodaios"]


@pytest.mark.parametrize("speed", [0.995, 1.002, 1.01])
async def test_resampled_room_echo_is_rejected_after_playback_ends(
    monkeypatch, speed, quiet_output
):
    from dodaios.plugins.wake.playback_reference import PlaybackReference

    target = clip("target").astype(float)
    samples = np.arange(len(target))
    echo = np.interp(samples * speed, samples, target)
    echo += 0.4 * np.roll(echo, 301) + 0.3 * np.roll(echo, 424)
    echo += np.random.default_rng(42).normal(0, 20, len(echo))
    pcm = echo.astype("<i2").tobytes()
    assert [word async for word in DodaiosWakeProvider().detect(chunks(pcm))] == ["Dodaios"]

    reference = PlaybackReference()
    stereo = np.zeros((32000, 2), dtype=np.float32)
    stereo[6413 : 6413 + len(target), 1] = -target / 65536
    reference._blocks.append(stereo)
    monkeypatch.setattr(reference, "touch", lambda: None)
    monkeypatch.setattr(dodaios_provider, "PlaybackReference", lambda: reference)
    provider = DodaiosWakeProvider()
    provider._compare_output = True
    assert not [word async for word in provider.detect(chunks(pcm))]
    assert provider.stats()["echo_windows"] > 0


def _fft_shaped(noise: np.ndarray, weights: np.ndarray, rms: float = 0.05) -> np.ndarray:
    spec = np.fft.rfft(noise) * weights
    shaped = np.fft.irfft(spec, n=len(noise)).astype(np.float32)
    cur = float(np.sqrt(np.mean(shaped * shaped)))
    return shaped * (rms / cur) if cur > 0 else shaped


def test_voicing_prefilter_rejects_low_freq_rumble_and_unvoiced_transients(monkeypatch):
    rng = np.random.default_rng(7)
    n = dodaios_provider.WINDOW
    freqs = np.fft.rfftfreq(n, 1 / dodaios_provider.RATE)
    t = np.arange(n, dtype=np.float32) / dodaios_provider.RATE

    brown = _fft_shaped(rng.normal(0, 1, n), np.where(freqs > 0, 1.0 / np.maximum(freqs, 1.0), 0.0))
    rumble_100 = _fft_shaped(rng.normal(0, 1, n), ((freqs >= 15) & (freqs <= 100)).astype(float))
    hum_250 = _fft_shaped(
        rng.normal(0, 1, n), ((freqs >= 20) & (freqs <= 220)).astype(float), rms=0.04
    ) + (0.04 * np.sin(2 * np.pi * 60 * t) + 0.03 * np.sin(2 * np.pi * 120 * t)).astype(np.float32)

    bumps = np.zeros(n, dtype=np.float32)
    for start in (2000, 6500, 11000):
        seg_t = np.arange(1600, dtype=np.float32) / dodaios_provider.RATE
        bumps[start : start + 1600] += 0.25 * np.exp(-seg_t / 0.02) * np.sin(2 * np.pi * 55 * seg_t)

    clicks = np.zeros(n, dtype=np.float32)
    for start in (1500, 3800, 6100, 8400, 10700, 13000):
        seg_t = np.arange(64, dtype=np.float32) / dodaios_provider.RATE
        clicks[start : start + 64] += (
            0.3 * np.exp(-seg_t / 0.0015) * rng.normal(0, 1, 64).astype(np.float32)
        )

    breath = np.zeros(n, dtype=np.float32)
    for start in (1600, 6400, 11200):
        burst = _fft_shaped(
            rng.normal(0, 1, 2400),
            ((np.fft.rfftfreq(2400, 1 / dodaios_provider.RATE) >= 300)
             & (np.fft.rfftfreq(2400, 1 / dodaios_provider.RATE) <= 3500)).astype(float),
            rms=0.06,
        )
        breath[start : start + 2400] = burst * np.hanning(2400).astype(np.float32)

    silence = np.zeros(n, dtype=np.float32)
    dc_only = np.full(n, 0.5, dtype=np.float32)
    clipped_dc = np.full(n, 1.0, dtype=np.float32)
    nan_pcm = np.full(n, np.nan, dtype=np.float32)

    detector = Detector()
    monkeypatch.setattr(dodaios_provider, "predict", lambda _x, _p: 0.999)
    for label, sample in (
        ("brown", brown),
        ("rumble_100", rumble_100),
        ("hum_250", hum_250),
        ("bumps", bumps),
        ("clicks", clicks),
        ("breath", breath),
        ("silence", silence),
        ("dc_only", dc_only),
        ("clipped_dc", clipped_dc),
        ("nan_pcm", nan_pcm),
    ):
        assert dodaios_provider._has_voicing(sample) is False, label
        before = detector.unvoiced_windows
        assert detector.score(sample) == 0.0, label
        if label not in ("silence", "nan_pcm"):
            assert detector.unvoiced_windows == before + 1, label


def test_score_rejects_nonfinite_samples_in_prefix_and_nonfinite_model_output(monkeypatch):
    target = clip("target").astype(np.float32) / 32768.0
    n = dodaios_provider.WINDOW
    base = np.zeros(n, dtype=np.float32)
    base[-min(n, len(target)) :] = target[: min(n, len(target))]
    assert dodaios_provider._has_voicing(base) is True

    detector = Detector()
    for bad_value in (np.nan, np.inf, -np.inf):
        corrupted = base.copy()
        # Placed in pcm[:160], outside _has_voicing()'s trailing 15,360-sample slice.
        corrupted[10] = bad_value
        score = detector.score(corrupted)
        assert score == 0.0

    for bad_score in (float("nan"), float("inf"), float("-inf")):
        monkeypatch.setattr(dodaios_provider, "predict", lambda _x, _p, s=bad_score: s)
        assert detector.score(base) == 0.0


async def test_voicing_prefilter_preserves_quiet_and_rumble_mixed_speech(quiet_output):
    target = clip("target").astype(np.float32) / 32768.0
    quiet = target * 0.005
    # Quiet speech window still passes voicing.
    n = dodaios_provider.WINDOW
    quiet_win = np.zeros(n, dtype=np.float32)
    quiet_win[: min(n, len(quiet))] = quiet[: min(n, len(quiet))]
    assert dodaios_provider._has_voicing(quiet_win) is True

    # Target mixed with 10 dB low-frequency (<100 Hz) rumble still wakes cleanly.
    rng = np.random.default_rng(13)
    freqs = np.fft.rfftfreq(len(target), 1 / dodaios_provider.RATE)
    target_rms = float(np.sqrt(np.mean(target * target)))
    rumble_rms = target_rms / (10 ** (10.0 / 20.0))
    rumble = _fft_shaped(
        rng.normal(0, 1, len(target)),
        ((freqs >= 15) & (freqs <= 100)).astype(float),
        rms=rumble_rms,
    )
    mixed = np.clip((target + rumble) * 32768.0, -32768, 32767).astype("<i2")
    provider = DodaiosWakeProvider()
    assert [word async for word in provider.detect(chunks(mixed.tobytes()))] == ["Dodaios"]


async def test_macos_compare_output_suppresses_loud_speakers_but_allows_headphones_and_muted(
    monkeypatch,
):
    from dodaios.plugins.wake import macos_output
    from dodaios.plugins.wake.macos_output import MacOutputStatus

    monkeypatch.setattr(dodaios_provider.sys, "platform", "darwin")
    monkeypatch.setattr(macos_output.sys, "platform", "darwin")

    def _forbid_loopback():
        raise AssertionError("macOS must not start PlaybackReference loopback capture")

    monkeypatch.setattr(dodaios_provider, "PlaybackReference", _forbid_loopback)

    pcm = clip("target").tobytes()

    # Loud MacBook speaker playback is suppressed when compare_output=True.
    speaker_playing = MacOutputStatus(
        running=True,
        muted=False,
        volume=0.6,
        transport="bltn",
        headphone=False,
        duplex_with_input=False,
    )
    monkeypatch.setattr(macos_output, "read_macos_output_status", lambda: speaker_playing)
    provider = DodaiosWakeProvider(compare_output=True)
    assert provider._compare_output is False
    assert provider._guard_unmonitored_output is True
    assert not [word async for word in provider.detect(chunks(pcm))]
    assert provider.stats()["playback_windows"] >= 2
    assert provider.stats()["triggers"] == 0

    # Headphones, muted speakers, zero volume, duplex USB, and idle speakers all wake normally.
    for allowed_status in (
        MacOutputStatus(True, False, 0.7, "blue", True, False),
        MacOutputStatus(True, True, 0.7, "bltn", False, False),
        MacOutputStatus(True, False, 0.0, "bltn", False, False),
        MacOutputStatus(True, False, 0.7, "usb ", False, True),
        MacOutputStatus(False, False, 0.7, "bltn", False, False),
    ):
        monkeypatch.setattr(
            macos_output, "read_macos_output_status", lambda s=allowed_status: s
        )
        fresh = DodaiosWakeProvider(compare_output=True)
        assert [word async for word in fresh.detect(chunks(pcm))] == ["Dodaios"]

    # compare_output=False keeps faint-only suppression so loud speech wakes on macOS too.
    monkeypatch.setattr(macos_output, "read_macos_output_status", lambda: speaker_playing)
    unmonitored = DodaiosWakeProvider(compare_output=False)
    assert [word async for word in unmonitored.detect(chunks(pcm))] == ["Dodaios"]


def test_compare_output_platform_flags(monkeypatch):
    for plat in ("win32", "linux"):
        monkeypatch.setattr(dodaios_provider.sys, "platform", plat)
        p = DodaiosWakeProvider(compare_output=True)
        assert p._compare_output is True
        assert p._guard_unmonitored_output is False

    monkeypatch.setattr(dodaios_provider.sys, "platform", "darwin")
    mac_on = DodaiosWakeProvider(compare_output=True)
    assert mac_on._compare_output is False
    assert mac_on._guard_unmonitored_output is True
    mac_off = DodaiosWakeProvider(compare_output=False)
    assert mac_off._compare_output is False
    assert mac_off._guard_unmonitored_output is False


def _room_reverb(audio: np.ndarray, rt60: float, seed: int, wet: float = 0.45) -> np.ndarray:
    """Convolve mono float32 audio with a synthetic exponential-decay room impulse response."""
    rng = np.random.default_rng(seed)
    rir_len = max(64, int(dodaios_provider.RATE * rt60))
    t = np.arange(rir_len, dtype=np.float32) / dodaios_provider.RATE
    decay = np.exp(-6.9078 * t / rt60)
    tail = rng.normal(0.0, 1.0, rir_len).astype(np.float32) * decay
    tail[:40] = 0.0  # Direct path arrives before diffuse reflections.
    norm = float(np.sqrt(np.sum(tail * tail)))
    rir = (tail * (wet / norm)) if norm > 0 else np.zeros(rir_len, dtype=np.float32)
    rir[0] = 1.0
    n_fft = 1 << (len(audio) + rir_len - 1).bit_length()
    out = np.fft.irfft(np.fft.rfft(audio, n_fft) * np.fft.rfft(rir, n_fft), n_fft)
    return out[: len(audio) + rir_len // 2].astype(np.float32)


def _to_pcm16_bytes(audio: np.ndarray) -> bytes:
    return np.clip(audio * 32768.0, -32768, 32767).astype("<i2").tobytes()


async def test_end_to_end_negatives_noise_transients_chimes_and_reverberant_speech_stay_idle(
    quiet_output,
):
    rng = np.random.default_rng(19)
    n = 2 * dodaios_provider.RATE
    freqs = np.fft.rfftfreq(n, 1 / dodaios_provider.RATE)

    pink = _fft_shaped(
        rng.normal(0, 1, n), np.where(freqs > 0, 1.0 / np.sqrt(np.maximum(freqs, 1.0)), 0.0)
    )
    brown = _fft_shaped(rng.normal(0, 1, n), np.where(freqs > 0, 1.0 / np.maximum(freqs, 1.0), 0.0))
    rumble = _fft_shaped(rng.normal(0, 1, n), ((freqs >= 15) & (freqs <= 100)).astype(float))

    clicks = np.zeros(n, dtype=np.float32)
    for start in range(1200, n - 200, 2600):
        seg_t = np.arange(80, dtype=np.float32) / dodaios_provider.RATE
        clicks[start : start + 80] += (
            0.35 * np.exp(-seg_t / 0.0015) * rng.normal(0, 1, 80).astype(np.float32)
        )

    coughs = np.zeros(n, dtype=np.float32)
    for start in (3200, 14400, 24000):
        f_seg = np.fft.rfftfreq(3200, 1 / dodaios_provider.RATE)
        burst = _fft_shaped(
            rng.normal(0, 1, 3200), ((f_seg >= 250) & (f_seg <= 3200)).astype(float), rms=0.08
        )
        coughs[start : start + 3200] = burst * np.hanning(3200).astype(np.float32)

    chimes = np.zeros(n, dtype=np.float32)
    for i, base_hz in enumerate((261.63, 329.63, 392.0, 523.25)):
        start = i * 7000
        seg_t = np.arange(8000, dtype=np.float32) / dodaios_provider.RATE
        env = np.exp(-seg_t / 0.18).astype(np.float32)
        tone = (
            0.12 * np.sin(2 * np.pi * base_hz * seg_t)
            + 0.06 * np.sin(2 * np.pi * 2 * base_hz * seg_t)
            + 0.03 * np.sin(2 * np.pi * 3 * base_hz * seg_t)
        )
        chimes[start : start + 8000] += (tone * env).astype(np.float32)

    rev_close = _room_reverb(clip("close").astype(np.float32) / 32768.0, rt60=0.40, seed=21)
    rev_other = _room_reverb(clip("other").astype(np.float32) / 32768.0, rt60=0.40, seed=22)

    provider = DodaiosWakeProvider()
    for label, sample in (
        ("pink", pink),
        ("brown", brown),
        ("rumble", rumble),
        ("clicks", clicks),
        ("coughs", coughs),
        ("chimes", chimes),
        ("rev_close", rev_close),
        ("rev_other", rev_other),
    ):
        assert not [word async for word in provider.detect(chunks(_to_pcm16_bytes(sample)))], label
    assert provider.stats()["triggers"] == 0


@pytest.mark.parametrize(
    "variant",
    ["speed_0.88", "speed_1.12", "reverb_0.35", "far_field", "pink_10db"],
)
async def test_end_to_end_positives_speed_reverb_far_field_and_pink_noise_wake(
    variant, quiet_output
):
    target = clip("target").astype(np.float32) / 32768.0
    if variant == "speed_0.88":
        xs = np.arange(0, len(target), 0.88)
        sample = np.interp(xs, np.arange(len(target)), target).astype(np.float32)
    elif variant == "speed_1.12":
        xs = np.arange(0, len(target), 1.12)
        sample = np.interp(xs, np.arange(len(target)), target).astype(np.float32)
    elif variant == "reverb_0.35":
        sample = _room_reverb(target, rt60=0.35, seed=31, wet=0.45)
    elif variant == "far_field":
        sample = _room_reverb(target * 0.03, rt60=0.55, seed=32, wet=0.60)
    else:
        rng = np.random.default_rng(33)
        freqs = np.fft.rfftfreq(len(target), 1 / dodaios_provider.RATE)
        target_rms = float(np.sqrt(np.mean(target * target)))
        pink = _fft_shaped(
            rng.normal(0, 1, len(target)),
            np.where(freqs > 0, 1.0 / np.sqrt(np.maximum(freqs, 1.0)), 0.0),
            rms=target_rms / (10 ** (10.0 / 20.0)),
        )
        sample = (target + pink).astype(np.float32)

    provider = DodaiosWakeProvider()
    assert [word async for word in provider.detect(chunks(_to_pcm16_bytes(sample)))] == ["Dodaios"]



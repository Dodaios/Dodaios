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
    paces: list[float] = []
    # Two blocks already waiting (a backlog), then blocks the device still had to fill.
    delays = iter([0.0, 0.0, 0.005, 0.005])

    class Stream:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def record(self, numframes):
            delay = next(delays, None)
            if delay is None:
                reference._stop.set()
                delay = 0.0
            time.sleep(delay)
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
    stop = reference._stop
    monkeypatch.setattr(
        reference, "_stop", SimpleNamespace(is_set=stop.is_set, set=stop.set, wait=paces.append)
    )
    reference._last_input = time.monotonic() + 60

    reference._capture()

    assert paces == [playback_reference._PACE, playback_reference._PACE]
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

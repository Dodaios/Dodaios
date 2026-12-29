"""The person's microphone is part of a screen recording, and never a reason to lose one."""

from __future__ import annotations

import asyncio
import json
import queue
import threading
import time
from types import SimpleNamespace

import pytest

np = pytest.importorskip("numpy")

from dodaios.appshot import recording, recording_audio, recording_microphone  # noqa: E402
from dodaios.appshot.recording_audio import AudioMixer  # noqa: E402
from dodaios.appshot.recording_options import RecordingOptions  # noqa: E402

RATE = 48000


def _tone(hz: float, seconds: float, level: float = 0.2):
    wave = np.sin(np.arange(round(seconds * RATE)) * hz * 2 * np.pi / RATE) * level
    return np.stack([wave, wave]).astype(np.float32)


def _all(mixer: AudioMixer, clock: int, *, final: bool = True):
    parts = []
    while (taken := mixer.take(clock, final=final)) is not None:
        parts.append(taken)
    return parts


# -- one track from several sources -----------------------------------------


def test_two_sources_are_added_up_where_they_overlap():
    mixer = AudioMixer(2)
    mixer.add(0, np.full((2, 100), 0.25, np.float32), 0)
    mixer.add(1, np.full((2, 100), 0.5, np.float32), 50)
    ((mixed, pts),) = _all(mixer, 150)
    assert pts == 0 and mixed.shape == (2, 150)
    assert mixed[0, 10] == 0.25 and mixed[0, 75] == 0.75 and mixed[1, 140] == 0.5


def test_loud_sources_are_limited_instead_of_wrapping_around():
    mixer = AudioMixer(2)
    for source in range(2):
        mixer.add(source, np.full((2, 10), 0.9, np.float32), 0)
    assert _all(mixer, 10)[0][0].max() == 1


def test_the_mix_waits_for_a_late_source_but_not_for_a_dead_one():
    mixer = AudioMixer(2)
    mixer.add(0, np.full((2, RATE), 0.1, np.float32), 0)
    assert mixer.take(RATE) is None  # The second source may still deliver this stretch.
    later = RATE + recording_audio.MIX_WAIT_FRAMES
    assert sum(part.shape[1] for part, _ in _all(mixer, later, final=False)) == RATE


def test_a_lost_microphone_leaves_silence_up_to_the_end_in_small_steps():
    mixer = AudioMixer(1)
    mixer.add(0, np.full((2, 100), 0.5, np.float32), 0)
    parts = _all(mixer, 10 * RATE)
    assert max(part.shape[1] for part, _ in parts) <= RATE
    assert [pts for _, pts in parts] == list(range(0, 10 * RATE, RATE))
    assert not parts[-1][0].any()


def test_sound_after_the_stop_is_cut_off():
    mixer = AudioMixer(1)
    mixer.add(0, np.ones((2, 1000), np.float32), 0)
    assert _all(mixer, 400)[0][0].shape[1] == 400


# -- the capture ------------------------------------------------------------


class FakeCapture:
    """Stands in for the app's microphone: 20 ms blocks until it is closed."""

    opened: list[dict] = []
    failure: Exception | None = None

    def __init__(self, **options):
        self.options = options

    async def __aenter__(self):
        if self.failure is not None:
            raise self.failure
        type(self).opened.append(self.options)
        return self

    async def __aexit__(self, *_exc):
        self.options["closed"] = True

    async def stream(self):
        pcm = (_tone(440, 0.02)[0] * 32767).astype("<i2").tobytes()
        while True:
            await asyncio.sleep(0.005)
            yield SimpleNamespace(pcm=pcm, timestamp_ns=time.time_ns())


@pytest.fixture
def capture(monkeypatch):
    from dodaios.audio import capture as module
    from dodaios.audio import topology

    monkeypatch.setattr(FakeCapture, "opened", [])
    monkeypatch.setattr(FakeCapture, "failure", None)
    monkeypatch.setattr(module, "MicrophoneCapture", FakeCapture)
    monkeypatch.setattr(topology, "refresh_audio_backend", lambda _player: True)
    return FakeCapture


def _wait(condition, timeout=5.0):
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.005)


def test_the_chosen_microphone_opens_only_when_the_recording_starts(capture):
    microphone = recording_microphone.RecordingMicrophone("Headset", ["USB"])
    time.sleep(0.05)
    assert not capture.opened and microphone.state() == "starting"
    microphone.start(time.perf_counter())
    _wait(lambda: microphone.state() == "on")
    microphone.stop()
    (options,) = capture.opened
    assert options["device"] == "Headset" and options["device_priority"] == ("USB",)
    assert options["closed"] and not microphone.held
    samples, _pts = microphone.chunks.get_nowait()
    assert samples.shape == (2, 960) and np.abs(samples).max() > 0.1  # Heard on both ears.


def test_a_cancelled_selection_never_opens_the_microphone(capture):
    microphone = recording_microphone.RecordingMicrophone("auto-headset")
    microphone.cancel()
    _wait(lambda: not microphone.held)
    assert not capture.opened


def test_blocks_continue_without_a_gap(capture):
    microphone = recording_microphone.RecordingMicrophone("auto-headset")
    microphone.start(time.perf_counter())
    _wait(lambda: microphone.chunks.qsize() >= 5)
    microphone.stop()
    positions = [microphone.chunks.get_nowait()[1] for _ in range(5)]
    assert np.diff(positions).tolist() == [960] * 4


def test_an_unplugged_microphone_is_reported(capture):
    microphone = recording_microphone.RecordingMicrophone("auto-headset")
    microphone.start(time.perf_counter())
    _wait(lambda: microphone.state() == "on")
    microphone.stop()
    microphone._last_block -= 10
    assert microphone.state() == "unavailable"


# -- the finished video -----------------------------------------------------


def _record(tmp_path, *, microphone=None, system_audio=False):
    pytest.importorskip("av")
    qt = pytest.importorskip("PySide6.QtGui")
    from dodaios.appshot.video_encoder import VideoEncoder

    encoder = VideoEncoder(
        tmp_path / "capture.mp4", microphone=microphone,
        options=RecordingOptions(resolution="native", fps=30, system_audio=system_audio),
    )
    encoder.frames = queue.Queue()
    image = qt.QImage(64, 48, qt.QImage.Format.Format_RGBA8888)
    image.fill(qt.QColor("red"))
    for frame in range(30):
        encoder.submit(image, frame / 30)
    encoder.stop(1.0)
    encoder._run()
    assert encoder.error == ""
    return encoder.path


class Source:
    """A finished capture: everything it heard is already queued."""

    def __init__(self, samples=None, error=""):
        self.chunks = queue.Queue()
        if samples is not None:
            self.chunks.put((samples, 0))
        self.stopping, self.ready = threading.Event(), threading.Event()
        self.error = error

    def start(self, *_epoch):
        self.ready.set()

    def stop(self):
        self.stopping.set()


def _spectrum(path):
    import av

    with av.open(str(path)) as source:
        assert len(source.streams.audio) == 1
        data = np.concatenate([f.to_ndarray() for f in source.decode(source.streams.audio[0])], 1)
    levels = np.abs(np.fft.rfft(data[0][:RATE])) / data.shape[1]
    return lambda hz: levels[hz - 3:hz + 4].max()


def test_the_voice_is_in_the_video(tmp_path):
    loud = _spectrum(_record(tmp_path, microphone=Source(_tone(440, 1))))
    assert loud(440) > 0.02 and loud(1000) < 0.002


def test_voice_and_system_sound_share_the_one_track_players_use(tmp_path, monkeypatch):
    monkeypatch.setattr(
        recording_audio, "SystemAudioCapture", lambda _epoch: Source(_tone(1000, 1))
    )
    loud = _spectrum(_record(tmp_path, microphone=Source(_tone(440, 1)), system_audio=True))
    assert loud(440) > 0.02 and loud(1000) > 0.02


def test_a_refused_microphone_still_saves_the_video(tmp_path, capture, monkeypatch):
    import av

    monkeypatch.setattr(capture, "failure", PermissionError("denied"))
    microphone = recording_microphone.RecordingMicrophone("auto-headset")
    microphone.start(0)
    _wait(lambda: microphone.error)
    path = _record(tmp_path, microphone=microphone)
    assert microphone.state() == "unavailable"
    with av.open(str(path)) as source:
        assert not source.streams.audio and len(list(source.decode(video=0))) == 30


# -- starting a recording ---------------------------------------------------


@pytest.fixture
def start(monkeypatch, tmp_path):
    """Run the checks behind one press; returns the options, the source and the gate."""
    from dodaios.core import config
    from dodaios.platform import screen_access
    from dodaios.platform.permissions import PermissionId
    from tests.fakes.fake_permission_service import FakePermissionService

    gate = FakePermissionService()
    gate.script(PermissionId.SCREEN_RECORDING, "granted")
    gate.script(PermissionId.MICROPHONE, "denied")
    monkeypatch.setattr(screen_access, "permission_gate", lambda: gate)
    monkeypatch.setattr(recording, "recording_dir", lambda: tmp_path)
    monkeypatch.setattr(recording, "capability", lambda: {"available": True})

    def run(platform="linux", device="Headset", enabled=True):
        monkeypatch.setattr(recording, "sys", SimpleNamespace(platform=platform))
        monkeypatch.setattr(config, "load_config", lambda: SimpleNamespace(
            screen_context=SimpleNamespace(enabled=True), ui=SimpleNamespace(language="en"),
            audio=SimpleNamespace(input_device=device, input_device_priority=["USB"]),
            appshot=SimpleNamespace(recording_microphone=enabled),
        ))
        _folder, _language, options, source = recording._start_checks()
        return options, source, gate.ensure_calls(PermissionId.MICROPHONE)

    return run


@pytest.mark.parametrize("platform", ["win32", "linux"])
def test_a_recording_uses_the_microphone_of_the_app(start, platform):
    options, source, asked = start(platform)
    assert options["microphone"] and not asked
    assert source == {"device": "Headset", "priority": ["USB"]}


def test_macos_is_asked_once_and_a_refusal_does_not_stop_the_recording(start):
    _options, source, asked = start("darwin")
    assert source is not None and len(asked) == 1
    assert asked[0].interactive is True


@pytest.mark.parametrize("setting", [{"enabled": False}, {"device": "none"}])
def test_a_switched_off_microphone_is_neither_asked_for_nor_opened(start, setting):
    options, source, asked = start("darwin", **setting)
    assert options["microphone"] is False and source is None and not asked


async def test_the_recorder_gets_the_microphone_with_the_start_command(tmp_path):
    from dodaios.appshot.recording_runtime import RecordingRuntime

    sent = []

    async def drain():
        pass

    runtime = RecordingRuntime()
    runtime._process = SimpleNamespace(
        returncode=None, stdin=SimpleNamespace(write=sent.append, drain=drain)
    )
    source = {"device": "Headset", "priority": []}
    await runtime.take(tmp_path / "a.mp4", "en", options={}, microphone=source)
    assert json.loads(sent[0])["microphone"] == source


# -- the recording bar ------------------------------------------------------


def test_the_bar_shows_the_microphone_only_when_it_is_part_of_the_recording(monkeypatch):
    widgets = pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = widgets.QApplication.instance() or widgets.QApplication([])
    from dodaios.appshot.recording_hud import RecordingToolbar
    from dodaios.appshot.recording_labels import LABELS

    bar = RecordingToolbar(LABELS["en"], lambda: None)
    try:
        assert not bar.set_microphone("off", 0) and bar.microphone.isHidden()
        plain = bar.sizeHint().width()
        assert bar.set_microphone("starting", 0) and not bar.microphone.isHidden()
        assert bar.sizeHint().width() > plain
        assert not bar.set_microphone("on", 0.3)  # No jumping bar while the person speaks.
        assert bar.microphone._shown[1] > 0 and bar.microphone.toolTip() == "Microphone on"
        bar.set_microphone("unavailable", 0)
        assert bar.microphone.toolTip() == "No microphone"
        assert not bar.microphone.grab().isNull()
    finally:
        bar.deleteLater()
        app.processEvents()


def test_every_language_names_both_microphone_states():
    from dodaios.appshot.recording_labels import LABELS

    assert all(text["microphone_on"] and text["microphone_unavailable"] for text in LABELS.values())

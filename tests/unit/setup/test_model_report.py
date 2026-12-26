"""voice_model_report: honest on-disk verification of what the voice path needs.

Every probe is a module-level seam so these tests inject fakes without touching
a real config, the network, or the model cache. Mirrors the hermetic style of
test_prefetch.py.
"""

from dodaios.setup import model_report as mr


class _Stt:
    provider = "groq-api"
    model = "large-v3-turbo"


class _Cfg:
    stt = _Stt()


def _patch_bundled(
    monkeypatch,
    *,
    wake: bool = True,
    vad: bool = True,
    silero_runtime: bool = True,
    webrtc: bool = True,
) -> None:
    monkeypatch.setattr(mr, "_wake_model_present", lambda: wake)
    monkeypatch.setattr(mr, "_vad_present", lambda: vad)
    monkeypatch.setattr(mr, "_silero_runtime_available", lambda: silero_runtime)
    monkeypatch.setattr(mr, "_webrtc_vad_available", lambda: webrtc)


def test_wake_requires_only_bundled_artifact_on_every_platform(monkeypatch):
    for runtime in (False, True):
        for available in (False, True):
            _patch_bundled(monkeypatch, wake=available, silero_runtime=runtime)
            monkeypatch.setattr(mr, "_faster_whisper_available", lambda: False)
            items = mr.voice_model_report(_Cfg())
            assert mr.report_complete(items) is available
            assert items[0].required and items[0].present is available
            assert "Dodaios" in items[0].label
            assert "custom-wake" not in str(mr.format_report(items))
            assert "WebRTC" in items[1].detail or runtime


def test_no_neural_vad_degrades_to_energy(monkeypatch):
    _patch_bundled(monkeypatch, silero_runtime=False, webrtc=False)
    assert "energy" in mr.voice_model_report(_Cfg())[1].detail


def test_full_profile_checks_transcription_separately(monkeypatch):
    _patch_bundled(monkeypatch)
    monkeypatch.setattr(mr, "_faster_whisper_available", lambda: True)
    cached = []
    monkeypatch.setattr(mr, "_whisper_cached", lambda name: cached.append(name) or False)
    assert mr.report_complete(mr.voice_model_report(_Cfg(), full_profile=True))
    assert cached == []
    monkeypatch.setattr(_Stt, "provider", "faster-whisper")
    assert not mr.report_complete(mr.voice_model_report(_Cfg(), full_profile=True))
    assert cached == [_Stt.model]


def test_broken_probe_reports_missing(monkeypatch):
    def fail():
        raise OSError("missing")

    monkeypatch.setattr(mr, "_wake_model_present", fail)
    assert not mr.report_complete(mr.voice_model_report(_Cfg()))

"""Use the detector's first exact window through lazy preview decoding."""

from types import SimpleNamespace

from dodaios.dictation.local_preview import LocalPreviewTranscriber
from dodaios.plugins.stt.fwhisper import _single_window_model


def test_auto_preview_reuses_the_detection_window_until_segments_are_consumed():
    class Model:
        calls = 0

        def encode(self, features):
            self.calls += 1
            return object()

        def transcribe(self, samples, **_kwargs):
            first = self.encode(samples)

            def segments():
                assert self.encode(samples.copy()) is first
                yield SimpleNamespace(text="hello", start=0.1, end=0.9)

            return segments(), SimpleNamespace(language="en", language_probability=.99)

    engine = LocalPreviewTranscriber()
    model = _single_window_model(Model)()
    engine._model = model
    text, _, _, timings = engine._transcribe_sync_detailed(b"\x00\x08" * 16000, None)
    assert text == "hello"
    assert timings == [{"text": "hello", "start": .1, "end": .9}]
    assert model.calls == 1
    assert model._first_encoding is None

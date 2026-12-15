"""Real Qt video selection under the offscreen plugin, without reading pixels."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from dodaios.appshot.recording_labels import LABELS
from dodaios.appshot.recording_options import RecordingOptions


def test_repeated_video_selections_keep_only_hidden_pixel_free_windows(monkeypatch):
    widgets = pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
    from PySide6.QtCore import QPointF

    from dodaios.appshot.picker import renderer
    from dodaios.appshot.recording_picker import RecordingPicker

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = widgets.QApplication.instance() or widgets.QApplication([])
    if app.platformName() != "offscreen":
        pytest.skip("This test must never open a real desktop overlay.")
    monkeypatch.setattr(renderer, "_claim_keyboard", lambda _window: None)
    monkeypatch.setattr(renderer, "_emit", lambda _event: None)
    monkeypatch.setattr(renderer, "grab_preview", lambda _s: pytest.fail("unexpected pixel read"))
    picker = RecordingPicker(app)
    picker.prepare()
    screen = app.primaryScreen()
    _, window, panel = picker._prepared[screen]
    assert not window.isVisible()
    selections = []
    try:
        for i in range(12):
            labels = LABELS["en" if i % 2 else "de"]
            session = SimpleNamespace(
                stop=lambda: selections.append("cancelled"),
                select=lambda _screen, frac: selections.append(frac),
            )
            picker.begin(session, labels, RecordingOptions(bitrate_mbps=10 + i))
            assert picker._prepared[screen][1] is window
            assert window.isVisible() and panel.isVisible() and window._frozen is None
            assert panel.full_button.text().strip() == labels["full"]
            assert f"{10 + i} Mbps" in panel.hint.text()
            window._pointer = window._start = QPointF(20, 10)
            if i % 2:
                picker.finish(None, None)
                assert selections[-1] == "cancelled"
            else:
                panel.full_button.click()
                assert selections[-1] == (0, 0, 1, 1)
            assert not window.isVisible() and not picker._windows
            assert window._start is None and window._pointer is None
            assert picker._session is None and picker._focused is None
        assert len(selections) == 12
    finally:
        for item in app.screens():
            picker.discard(item)
        picker.deleteLater()

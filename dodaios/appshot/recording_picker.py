"""Reusable, pixel-free video area selector in the desktop sidecar."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QScreen

from dodaios.appshot.picker.renderer import Picker, _SelectWindow
from dodaios.appshot.recording_hud import RecordingHint
from dodaios.appshot.recording_labels import LABELS
from dodaios.appshot.recording_options import RecordingOptions, effective_fps, output_size
from dodaios.appshot.region import selection_fractions


class RecordingSelectWindow(_SelectWindow):
    """Finish a video selection immediately, without screenshot annotation tools."""

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton or self._start is None:
            return
        end = event.position()
        frac = selection_fractions(
            self._start.x(), self._start.y(), end.x(), end.y(), self.width(), self.height()
        )
        self._start = None
        self._end = None
        if frac is not None:
            self._owner.finish(self, frac)
        else:
            self.update()


class RecordingPicker(Picker):
    @staticmethod
    def _grab(screen):
        # A recording selects a live area. Copying all monitors for a
        # still preview needlessly delays the drag and retains pixels.
        return None

    def __init__(self, app) -> None:
        super().__init__(app)
        self._prepared: dict[QScreen, tuple[tuple, RecordingSelectWindow, RecordingHint]] = {}
        self._session = None
        self._labels = LABELS["en"]
        self._options = RecordingOptions()
        app.screenRemoved.connect(self.discard)

    def prepare(self) -> None:
        """Paint each selector once off screen, without activating the desktop."""
        for screen in self._app.screens():
            window = self.make_window(screen, None)
            window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
            try:
                window.show()
                window.repaint()
            finally:
                window.hide()
                window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, False)

    def begin(self, session, labels: dict[str, str], options: RecordingOptions) -> None:
        self._session = session
        self._labels = labels
        self._options = options
        self.start()

    def discard(self, screen) -> None:
        old = self._prepared.pop(screen, None)
        if old is not None:
            if old[1] in self._windows:
                self.finish(None, None)
            old[1].deleteLater()

    def make_window(self, screen, frozen):
        # Only the live, translucent selection UI survives between presses.
        # No capture, device, timer or Session belongs to these windows.
        dpr = screen.devicePixelRatio()
        key = (screen.geometry().getRect(), dpr)
        preferences = self._options
        size = output_size(
            round(screen.size().width() * dpr), round(screen.size().height() * dpr),
            preferences.resolution,
        )
        screen_labels = dict(self._labels)
        screen_labels["select"] += (
            f"\n{screen.name()} · {size[0]} × {size[1]} · "
            f"{effective_fps(preferences.fps, screen.refreshRate())} FPS · "
            f"{preferences.bitrate_mbps} Mbps"
        )
        if preferences.microphone:
            # Said before the recording starts: what the person says will be in it.
            screen_labels["select"] += f" · {self._labels['microphone_on']}"
        old = self._prepared.get(screen)
        if old is not None and old[0] == key:
            _, window, panel = old
            panel.refresh(screen_labels)
        else:
            self.discard(screen)
            window = RecordingSelectWindow(screen, None, self)
            panel = RecordingHint(
                window,
                screen_labels,
                lambda: self.finish(window, (0, 0, 1, 1)),
                window.devicePixelRatioF(),
            )
            self._prepared[screen] = key, window, panel
        panel.move(max(0, (window.width() - panel.width()) // 2), 24)
        return window

    def finish(self, window, frac, **_unused) -> None:
        if self._done or self._session is None:
            return
        self._done = True
        session, self._session = self._session, None
        for win in self._windows:
            win.hide()
            win.clear_pointer()
        self._started = False
        self._windows.clear()
        self._focused = None
        if window is None or frac is None:
            session.stop()
        else:
            session.select(window.screen_ref, frac)

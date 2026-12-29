"""Warm desktop runtime; capture and visible UI require an explicit start command."""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from dodaios.appshot.hdr_recording import HdrCapture
    from dodaios.appshot.recording_microphone import RecordingMicrophone


def emit(phase: str, **values: object) -> None:
    try:
        print(json.dumps({"phase": phase, **values}), flush=True)
    except OSError:
        # Parent exited: finishing the local file and closing the UI still matter.
        pass


def run(
    output: Path | None, language: str = "en", *, standby: bool = False,
    options: dict | None = None,
) -> int:
    import importlib

    # Load native DLLs on the sidecar main thread before Qt's event loop.
    # Importing NumPy on the encoder thread can stall Windows DLL loading
    # while the GUI thread is inside a screen grab. The main app stays lazy.
    for module in ("av", "numpy"):
        importlib.import_module(module)
    # Keep all Qt imports inside the desktop sidecar (headless/base boot is safe).
    from PySide6.QtCore import QObject, QRect, Qt, QTimer, Signal
    from PySide6.QtGui import QImage, QPainter, QPen, QScreen

    # Importing the backend in standby opens no capture device or portal.
    from PySide6.QtMultimedia import QMediaCaptureSession, QScreenCapture, QVideoSink
    from PySide6.QtWidgets import (
        QApplication,
        QLabel,
        QPushButton,
        QVBoxLayout,
        QWidget,
    )

    from dodaios.appshot.recording_frame import owned_capture_image
    from dodaios.appshot.recording_hud import RecordingHud
    from dodaios.appshot.recording_labels import LABELS
    from dodaios.appshot.recording_options import RecordingOptions, effective_fps
    from dodaios.appshot.recording_picker import RecordingPicker
    from dodaios.appshot.video_encoder import FirstFramePoster, VideoEncoder
    from dodaios.platform.probes import is_wayland

    app = QApplication(["Dodaios — Screen recording"])
    from dodaios.platform.qt_sidecar import hide_from_dock

    hide_from_dock()  # macOS: no "Python" Dock icon for the standby recorder
    app.setQuitOnLastWindowClosed(False)
    labels = LABELS.get(language, LABELS["en"])
    preferences = RecordingOptions.model_validate(options or {})
    microphone_source: dict | None = None

    class ParentPipe(QObject):
        stop = Signal(bool)
        start = Signal(dict)

        def read(self) -> None:
            try:
                for line in sys.stdin:
                    if line.strip() == "stop":
                        self.stop.emit(False)
                        continue
                    try:
                        command = json.loads(line)
                    except ValueError:
                        continue  # Ignore non-protocol input; EOF still stops the worker.
                    if isinstance(command, dict) and command.get("cmd") == "start":
                        self.start.emit(command)
            except OSError:
                pass  # A closed pipe means the parent exited: always stop below.
            self.stop.emit(True)

    class Preview(QWidget):
        """Wayland crops the portal-approved source in a visible preview."""

        def __init__(self, image: QImage, owner: Session) -> None:
            super().__init__()
            self.image = image
            self.owner = owner
            self.start = None
            self.end = None
            self.setMinimumSize(480, 270)
            self.resize(900, max(270, round(900 * image.height() / image.width())))

        def image_rect(self) -> QRect:
            size = self.image.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
            return QRect(
                (self.width() - size.width()) // 2,
                (self.height() - size.height()) // 2,
                size.width(),
                size.height(),
            )

        def paintEvent(self, _event) -> None:  # noqa: N802
            painter = QPainter(self)
            painter.fillRect(self.rect(), self.palette().window())
            painter.drawImage(self.image_rect(), self.image)
            if self.start is not None and self.end is not None:
                painter.setPen(QPen(self.palette().highlight().color(), 2))
                painter.drawRect(QRect(self.start, self.end).normalized())

        def mousePressEvent(self, event) -> None:  # noqa: N802
            if event.button() == Qt.MouseButton.LeftButton:
                self.start = event.position().toPoint()
                self.end = self.start

        def mouseMoveEvent(self, event) -> None:  # noqa: N802
            if self.start is not None:
                self.end = event.position().toPoint()
                self.update()

        def mouseReleaseEvent(self, event) -> None:  # noqa: N802
            if self.start is None or event.button() != Qt.MouseButton.LeftButton:
                return
            bounds = self.image_rect()
            rect = QRect(self.start, event.position().toPoint()).normalized().intersected(bounds)
            if rect.width() >= 8 and rect.height() >= 8:
                self.owner.select(
                    None,
                    (
                        (rect.x() - bounds.x()) / bounds.width(),
                        (rect.y() - bounds.y()) / bounds.height(),
                        rect.width() / bounds.width(),
                        rect.height() / bounds.height(),
                    ),
                )
            self.start = None
            self.update()

    class Session(QWidget):
        def __init__(self) -> None:
            super().__init__()
            self.setWindowTitle(labels["title"])
            self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint)
            self.layout_box = QVBoxLayout(self)
            self.label = QLabel(labels["portal"])
            self.layout_box.addWidget(self.label)
            self.stop_button = QPushButton(labels["cancel"])
            self.stop_button.clicked.connect(self.stop)
            self.layout_box.addWidget(self.stop_button)
            assert output is not None
            self.output = output
            self.encoder: VideoEncoder | None = None
            self.source_screen: QScreen | None = None
            self.frac: tuple[float, float, float, float] | None = None
            self.started: float | None = None
            self.reported = False
            self.finishing = False
            self.completed = False
            self.error = ""
            self.last_image: QImage | None = None
            self.poster = FirstFramePoster()
            self.hud: RecordingHud | None = None
            #: Full-depth capture when the monitor runs HDR / wide gamut (Windows).
            self.hdr: HdrCapture | None = None
            self.preview: Preview | None = None
            self.capture: QScreenCapture | None = None
            self.capture_session: QMediaCaptureSession | None = None
            self.sink: QVideoSink | None = None
            self.picker: RecordingPicker | None = None
            self.last_frame = 0.0
            self.dimensions: tuple[int, int] | None = None
            self.permission_checked = 0.0
            self.fps = effective_fps(preferences.fps, None)
            self.refresh_hz: float | None = None
            self.monitor_name = ""
            #: ``off``, or the last seen :meth:`RecordingMicrophone.state`.
            self.microphone_state = "off"
            self.microphone: RecordingMicrophone | None = None
            if microphone_source is not None:
                from dodaios.appshot.recording_microphone import RecordingMicrophone

                # Loads the audio library during the selection. Opens no device yet.
                self.microphone_state = "starting"
                self.microphone = RecordingMicrophone(**microphone_source)
            self.timer = QTimer(self)
            self.timer.setTimerType(Qt.TimerType.PreciseTimer)
            self.timer.timeout.connect(self.tick)
            self.selection_deadline = time.perf_counter() + 180
            self.timer.start(180_000)  # No frame-rate wakeups during selection.

        def begin(self) -> None:
            emit("selecting")
            if is_wayland():
                self.show()
                self.start_capture()
            else:
                self.picker = picker
                self.picker.begin(self, labels, preferences)
                if self.finishing:
                    return
                # ``at`` lets the parent log press-to-visible across processes.
                emit("selection_ready", at=time.time())

        def start_capture(self) -> None:
            self.capture_session = QMediaCaptureSession(self)
            self.capture = QScreenCapture(self)
            self.sink = QVideoSink(self)
            if self.source_screen is not None:
                self.capture.setScreen(self.source_screen)
            self.capture_session.setScreenCapture(self.capture)
            self.capture_session.setVideoSink(self.sink)
            self.sink.videoFrameChanged.connect(self.portal_frame)
            self.capture.activeChanged.connect(
                lambda active: None if active or self.finishing else self.stop()
            )
            self.capture.errorOccurred.connect(
                lambda _code, _text: self.fail(
                    "Screen capture was denied or unavailable. Check screen sharing permissions."
                )
            )
            self.capture.start()

        def portal_frame(self, frame) -> None:
            now = time.perf_counter()
            if self.finishing:
                return
            self.last_frame = now
            image = owned_capture_image(frame, opaque_desktop=sys.platform == "win32")
            if image.isNull():
                return
            self.last_image = image
            if self.encoder is not None and self.encoder.first_frame_at is None:
                self.tick()  # Hand over the first usable frame without waiting another tick.
                self.timer.start()
            if is_wayland() and self.preview is None and self.frac is None:
                self.label.setText(labels["preview"])
                self.preview = Preview(image, self)
                self.layout_box.insertWidget(1, self.preview)
                full = QPushButton(labels["full"])
                full.clicked.connect(lambda: self.select(None, (0, 0, 1, 1)))
                self.layout_box.insertWidget(2, full)
                self.full_button = full
                self.adjustSize()

        def select(self, screen, frac) -> None:
            if self.finishing or self.frac is not None:
                return
            self.selected_at = time.perf_counter()
            self.source_screen = screen
            self.frac = frac
            if self.preview is not None:
                self.preview.hide()
                self.full_button.hide()
            self.label.setText(labels["starting"])
            self.stop_button.setText(labels["stop"])
            if screen is not None:
                self.hud = RecordingHud(screen, frac, labels, self.stop)
                self.hide()
                self.hud.show()
            else:
                # The portal does not expose the source's global screen position.
                self.resize(290, 90)
                self.show()
            # Allow two display refreshes for the compositor to retire the
            # overlays. No fixed quarter-second delay on high-refresh screens.
            hz = screen.refreshRate() if screen is not None else None
            delay = round(2000 / effective_fps(120, hz))
            QTimer.singleShot(delay, self, self.start_encoder)

        def start_encoder(self) -> None:
            if self.finishing:
                return
            self.last_image = None  # Discard any pre-selection portal frame.
            screen = self.source_screen
            self.refresh_hz = screen.refreshRate() if screen is not None else None
            self.monitor_name = screen.name() if screen is not None else ""
            self.fps = effective_fps(preferences.fps, self.refresh_hz)
            self.timer.setInterval(max(1, 1000 // self.fps))
            if self.hud is not None:
                from dodaios.appshot.hdr_recording import choose_hdr_capture

                # An HDR or wide-gamut monitor is read at full depth instead.
                assert self.frac is not None
                self.hdr = choose_hdr_capture(
                    int(self.hud.frame.winId()), self.frac,
                    preferences.resolution, self.fps,
                )
            # Python 3.11's Windows monotonic clock can tick only every 15.6 ms.
            # QPC keeps 60/120 FPS frames and the audio epoch distinguishable.
            self.started = time.perf_counter()
            self.encoder = VideoEncoder(
                self.output, options=preferences, fps=self.fps, epoch=self.started,
                hdr=self.hdr is not None, microphone=self.microphone,
            )
            self.encoder.start()
            if self.hdr is not None:
                self.hdr.start(self.encoder, self.started)
            elif self.capture is None:
                self.start_capture()

        def tick(self) -> None:
            try:
                self._tick()
            except Exception:
                import logging

                logging.getLogger(__name__).exception("appshot: screen capture failed")
                self.fail("The selected screen is no longer available. The recording stopped.")

        def _tick(self) -> None:
            if self.finishing:
                if self.encoder is None or self.encoder.done.is_set():
                    self.finish()
                return
            if self.started is None or self.encoder is None:
                if time.perf_counter() > self.selection_deadline:
                    self.stop()
                return
            if self.encoder.error:
                self.fail(self.encoder.error)
                return
            elapsed = time.perf_counter() - self.started
            if sys.platform == "darwin" and elapsed - self.permission_checked >= 1.0:
                from dodaios.platform import screen_access

                self.permission_checked = elapsed
                if not screen_access.state_allows_capture(screen_access.screen_recording_state()):
                    self.fail("Screen recording permission was revoked. The recording stopped.")
                    return
            if not self.reported and elapsed > 15:
                self.fail(
                    "The recorder did not receive usable frames. Check screen recording permission."
                )
                return
            if self.source_screen is not None:
                if effective_fps(preferences.fps, self.source_screen.refreshRate()) != self.fps:
                    self.fail("The display refresh rate changed. Start a new recording.")
                    return
            if self.hdr is not None:
                if self.hdr.error:
                    self.fail(self.hdr.error)
                    return
                if self.poster.image is None and self.hdr.poster:
                    self.poster.image = self.hdr.poster
                self.report(elapsed)
                return
            image = self.last_image
            if image is None or image.isNull():
                return  # Startup above has a bounded first-frame deadline.
            size = (image.width(), image.height())
            if self.dimensions is not None and size != self.dimensions:
                self.fail("The screen resolution changed. Start a new recording for the new size.")
                return
            self.dimensions = size
            assert self.frac is not None
            x, y, width, height = self.frac
            rect = QRect(
                round(x * size[0]),
                round(y * size[1]),
                max(1, round(width * size[0])),
                max(1, round(height * size[1])),
            )
            rect = rect.intersected(image.rect())
            # QImage is implicitly shared and the encoder only reads it. Avoid
            # copying a full 4K frame on every GUI tick when no crop is needed.
            crop = image if rect == image.rect() else image.copy(rect)
            self.encoder.submit(crop, elapsed)
            self.poster.observe(crop)
            self.report(elapsed)

        def report(self, elapsed: float) -> None:
            assert self.encoder is not None
            microphone = self.microphone.state() if self.microphone else self.microphone_state
            changed = microphone != self.microphone_state
            self.microphone_state = microphone
            if self.encoder.ready.is_set() and (changed or not self.reported):
                self.reported = True
                first = self.encoder.first_frame_at
                emit("recording", width=self.encoder.size[0], height=self.encoder.size[1],
                     first_frame_ms=round((first - self.selected_at) * 1000, 1) if first else None,
                     confirmed_ms=round((time.perf_counter() - self.selected_at) * 1000, 1),
                     fps=self.fps, bitrate_mbps=preferences.bitrate_mbps,
                     system_audio=preferences.system_audio, microphone=microphone,
                     display_name=self.monitor_name, refresh_hz=self.refresh_hz)
            if self.reported:
                seconds = int(elapsed)
                sound = labels.get(f"microphone_{microphone}", "")
                self.label.setText(f"Recording · {seconds // 60:02d}:{seconds % 60:02d}"
                                   + (f"\n{sound}" if sound else ""))
                if self.hud is not None:
                    self.hud.update_elapsed(elapsed)
                    self.hud.update_microphone(
                        microphone, self.microphone.level if self.microphone else 0.0)

        def fail(self, message: str) -> None:
            self.error = message
            self.stop()

        def stop(self) -> None:
            if self.finishing:
                return
            self.finishing = True
            if self.hud is not None:
                self.hud.hide()
            if self.picker:
                self.picker.finish(None, None)
            if self.capture:
                self.capture.stop()
            if self.hdr is not None:
                self.hdr.stop()
            self.label.setText(labels["saving"])
            self.stop_button.setEnabled(False)
            if self.encoder is None:
                if self.microphone is not None:
                    self.microphone.cancel()
                self.finish()
                return
            assert self.started is not None
            self.encoder.stop(max(0, time.perf_counter() - self.started))
            # A stuck native encoder cannot keep recording or leave an orphan.
            QTimer.singleShot(15000, self, self.force_finish)

        def force_finish(self) -> None:
            if self.encoder and not self.encoder.done.is_set():
                self.error = "The recording could not finish writing."
            self.finish()

        def finish(self) -> None:
            if self.completed:
                return
            self.completed = True
            self.timer.stop()
            error = self.error or (self.encoder.error if self.encoder else "")
            if error:
                emit("error", message=error)
            elif self.encoder and self.output.is_file():
                emit(
                    "saved",
                    duration_s=round(self.encoder.duration, 1),
                    width=self.encoder.size[0],
                    height=self.encoder.size[1],
                    fps=self.fps,
                    bitrate_mbps=preferences.bitrate_mbps,
                    system_audio=preferences.system_audio,
                    # Stopped before the first sound arrived: there is none in the file.
                    microphone="unavailable" if self.microphone_state == "starting"
                    else self.microphone_state,
                    display_name=self.monitor_name,
                    refresh_hz=self.refresh_hz,
                    dropped_frames=self.encoder.dropped_frames,
                    **self.save_preview(),
                )
            else:
                emit("cancelled")
            if self.hud is not None:
                self.hud.close()
            if self.encoder and self.microphone and self.microphone.held:
                # A driver that does not let go would keep listening in standby,
                # and could hold up an ordinary exit too.
                os._exit(0)
            if error or closing or not standby:
                app.quit()
                return
            # Drop every buffer and native capture object before announcing
            # standby. Never reuse an encoder, its audio device or a timer.
            self.hide()
            self.poster.image = None
            self.last_image = self.encoder = self.hdr = self.microphone = None
            self.preview = self.picker = self.hud = None
            self.destroyed.connect(retired)
            self.deleteLater()

        def save_preview(self) -> dict:
            try:
                return self._save_preview()
            except Exception:
                import logging

                logging.getLogger(__name__).warning(
                    "appshot: saved video preview is unavailable", exc_info=True
                )
                return {}

        def _save_preview(self) -> dict:
            if self.poster.image is None:
                return {}
            thumbnail = self.poster.image.scaled(
                560, 560, Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            poster = self.output.with_suffix(".jpg")
            if not thumbnail.save(str(poster), "JPG", 82):
                return {}  # An optional poster failure does not invalidate the video.
            screen = self.source_screen or app.primaryScreen()
            if screen is None:
                return {}
            area = screen.geometry()
            return {
                "preview": True, "screen_name": screen.name(),
                "monitor": [area.x(), area.y(), area.width(), area.height()],
                "rect": list(self.frac) if self.frac is not None else [0, 0, 1, 1],
            }

        def closeEvent(self, event) -> None:  # noqa: N802
            if self.completed:
                event.accept()
                return
            event.ignore()
            self.stop()

    picker = RecordingPicker(app)
    session = None
    closing = False
    pipe = ParentPipe()

    def retired() -> None:
        nonlocal session
        session = None
        # The destroyed signal comes just before Qt destroys the children.
        QTimer.singleShot(0, ready)

    def ready() -> None:
        if closing:
            app.quit()
        else:
            emit("ready")

    def stop(eof: bool = True) -> None:
        nonlocal closing
        closing = closing or eof
        if session is not None:
            session.stop()
        elif closing:
            app.quit()

    def begin(command=None) -> None:
        nonlocal session, output, labels, preferences, microphone_source
        if session is not None or closing:
            return
        if command is not None:
            value = command.get("output")
            if not isinstance(value, str) or not value:
                emit("error", message="The recording output is missing.")
                stop()
                return
            output = Path(value)
            labels = LABELS.get(command.get("language", "en"), LABELS["en"])
            try:
                preferences = RecordingOptions.model_validate(command.get("options", {}))
            except ValueError:
                emit("error", message="The recording settings are invalid.")
                stop()
                return
            microphone_source = command.get("microphone")
        session = Session()
        try:
            if sys.platform == "darwin":
                from dodaios.platform import screen_access

                if not screen_access.state_allows_capture(screen_access.screen_recording_state()):
                    session.fail("Allow Screen Recording for the app before recording this screen.")
                    return
            if not app.screens():
                session.fail("No screen is available for recording.")
                return
            session.begin()
        except Exception:
            import logging

            logging.getLogger(__name__).exception("appshot: capture initialization failed")
            session.fail("Screen capture could not start. Check desktop support and permissions.")

    def warm_up() -> None:
        """Create hidden native surfaces without reading or showing the desktop."""
        if not is_wayland() and not closing:
            try:
                if sys.platform == "win32":
                    importlib.import_module("dodaios.platform.window_state")
                picker.prepare()
            except Exception as exc:  # noqa: BLE001 - the first press retries
                sys.stderr.write(f"appshot-recording: warm-up failed ({exc!r}).\n")
        ready()

    pipe.stop.connect(stop)
    pipe.start.connect(begin)
    threading.Thread(target=pipe.read, name="appshot-recording-parent", daemon=True).start()
    if standby:
        QTimer.singleShot(0, warm_up)
    else:
        QTimer.singleShot(0, begin)
    return app.exec()


def main() -> int:
    from dodaios.appshot.recording_labels import LABELS

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--standby", action="store_true")
    parser.add_argument("--language", choices=tuple(LABELS), default="en")
    args = parser.parse_args()
    if not args.standby and args.output is None:
        parser.error("--output is required unless --standby is used")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        return run(args.output, args.language, standby=args.standby)
    except Exception:
        import logging

        logging.getLogger(__name__).exception("appshot: recorder unavailable")
        emit("error", message="The desktop recorder is unavailable on this computer.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

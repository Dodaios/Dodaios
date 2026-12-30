"""User-started, local screen recordings in an isolated desktop sidecar.

No GUI, capture framework or encoder is imported by the web server. Closing
the parent pipe stops the sidecar; only finalized files are downloadable.
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib.util
import json
import logging
import re
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)
ACTIVE_PHASES = frozenset({"selecting", "recording", "stopping"})


def recording_dir() -> Path:
    from dodaios.core.paths import user_data_dir

    return user_data_dir() / "appshot-recordings"


def recording_file(recording_id: str) -> Path | None:
    """Resolve only finalized recordings, never arbitrary client paths."""
    if not re.fullmatch(r"[0-9a-f]{32}", recording_id):
        return None
    path = recording_dir() / f"{recording_id}.mp4"
    return path if path.is_file() and not path.is_symlink() else None


def recent_recordings() -> list[dict[str, Any]]:
    """Keep finalized videos discoverable after navigation and app restarts."""
    videos: list[dict[str, Any]] = []
    for path in recording_dir().glob("*.mp4"):
        if recording_file(path.stem) is not None:
            try:
                videos.append({"id": path.stem, "created_at": path.stat().st_mtime})
            except OSError:
                log.debug("appshot: recording disappeared during listing", exc_info=True)
    return sorted(videos, key=lambda video: video["created_at"], reverse=True)[:10]


def capability() -> dict[str, Any]:
    from dodaios.platform.probes import display_present
    from dodaios.platform.qt_sidecar import missing_system_library as qt_missing

    detail = ""
    permission = False
    if not display_present():
        detail = "Screen recording requires an interactive desktop."
    elif not all(importlib.util.find_spec(name) for name in ("PySide6", "av", "numpy")):
        detail = "Screen recording requires the desktop capture and video packages."
    elif importlib.util.find_spec("PySide6.QtMultimedia") is None:
        detail = "Screen recording requires the desktop multimedia package."
    elif qt_missing():
        detail = f"{qt_missing()}."
    elif sys.platform == "darwin":
        from dodaios.platform import screen_access

        permission = not screen_access.state_allows_capture(screen_access.screen_recording_state())
        if permission:
            detail = "Allow Screen Recording for Dodaios in macOS System Settings."
    from dodaios.appshot.recording_audio import capability as audio_capability
    from dodaios.appshot.recording_microphone import capability as microphone_capability

    return {"available": not detail, "detail": detail, "permission_required": permission,
            "system_audio": audio_capability(), "microphone": microphone_capability()}


def _warm_checks() -> dict[str, Any]:
    # The first press should not have to build the options validation model.
    importlib.import_module("dodaios.appshot.recording_options")
    return capability()


def _start_checks() -> tuple[Path, str, dict[str, Any], dict[str, Any] | None]:
    """One blocking job per press, always reading live settings and capabilities."""
    from dodaios.appshot.recording_options import RecordingOptions
    from dodaios.core.config import load_config

    config = load_config()
    if not config.screen_context.enabled:
        raise ValueError("Enable AppShots before starting a screen recording.")
    if sys.platform == "darwin":
        from dodaios.platform.screen_access import ScreenCaptureRefused, require_screen_recording

        try:
            require_screen_recording("appshot")
        except ScreenCaptureRefused as exc:
            raise ValueError(exc.user_detail) from exc
    ready = capability()
    if not ready["available"]:
        raise ValueError(ready["detail"])
    options = RecordingOptions.from_config(getattr(config, "appshot", None))
    if options.system_audio and not ready["system_audio"]["available"]:
        raise ValueError(ready["system_audio"]["detail"])
    microphone = None
    if options.microphone:
        from dodaios.appshot.recording_microphone import ask_access, source_from_config

        microphone = source_from_config(config)
        if microphone is None:
            options = options.model_copy(update={"microphone": False})
        elif sys.platform == "darwin":
            ask_access()  # A refusal does not stop the video; the recorder shows it.
    folder = recording_dir()
    folder.mkdir(parents=True, exist_ok=True)
    return folder, str(getattr(config.ui, "language", "en")), options.model_dump(), microphone


class RecordingService:
    """One owned process; repeated starts cannot create concurrent recorders."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._process: asyncio.subprocess.Process | None = None
        self._reader: asyncio.Task[None] | None = None
        self._state: dict[str, Any] = {"phase": "idle", "id": "", "message": ""}
        self._started: float | None = None
        from dodaios.appshot.recording_runtime import RecordingRuntime

        self._runtime = RecordingRuntime()
        # The default executor can be queued behind unrelated long-running jobs.
        self._checks = ThreadPoolExecutor(max_workers=1, thread_name_prefix="appshot-record")
        self._saved_tasks: set[asyncio.Task[None]] = set()
        self._warm_enabled = False
        self._warm_task: asyncio.Task[None] | None = None
        self._requested: float | None = None
        #: Wall clock of the press and of the start command sent to the recorder.
        self._pressed = 0.0
        self._requested_wall = 0.0

    async def set_warm(self, enabled: bool) -> None:
        """Prepare after boot; disabling/reloading shortcuts never stops an active video."""
        self._warm_enabled = enabled
        if enabled:
            self._schedule_warm()
            return
        task, self._warm_task = self._warm_task, None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        await self._runtime.close()

    def _schedule_warm(self) -> None:
        if self._process is None and (self._warm_task is None or self._warm_task.done()):
            self._warm_task = asyncio.create_task(self._prepare(), name="appshot-recorder-warm")

    async def _prepare(self) -> None:
        try:
            ready = await asyncio.get_running_loop().run_in_executor(self._checks, _warm_checks)
            if ready["available"] or ready.get("permission_required"):
                await self._runtime.prewarm()
        except Exception:
            log.warning(
                "appshot: recorder preparation failed; next start will retry", exc_info=True
            )

    async def close(self) -> None:
        await self.set_warm(False)
        await self.stop()
        self._checks.shutdown(wait=False, cancel_futures=True)
        if self._saved_tasks:
            await asyncio.gather(*self._saved_tasks)

    def status(self) -> dict[str, Any]:
        state = dict(self._state)
        if state["phase"] == "recording" and self._started is not None:
            state["duration_s"] = round(time.monotonic() - self._started, 1)
        return state

    async def start(self) -> dict[str, Any]:
        pressed = time.time()
        loop = asyncio.get_running_loop()
        async with self._lock:
            if self._process is not None:
                if self._state["phase"] in ACTIVE_PHASES or self._reader is None:
                    return self.status()
                # A terminal event may precede the worker teardown by one Qt tick.
                await self._await_finalization(self._process, timeout_s=2)
            self._pressed = pressed
            folder, language, options, microphone = await loop.run_in_executor(
                self._checks, _start_checks
            )
            recording_id = uuid.uuid4().hex
            self._started = None
            self._state = {"phase": "selecting", "id": recording_id, "message": ""}
            self._requested = time.perf_counter()
            self._requested_wall = time.time()
            try:
                self._process = await self._runtime.take(
                    folder / f"{recording_id}.mp4", language, options=options,
                    microphone=microphone,
                )
            except asyncio.CancelledError:
                self._state["phase"] = "cancelled"
                raise
            except (OSError, TimeoutError) as exc:
                self._state.update(phase="error", message="The recorder could not start.")
                log.exception("appshot: recorder spawn failed")
                raise ValueError(self._state["message"]) from exc
            self._reader = asyncio.create_task(self._read(self._process), name="appshot-recording")
            return self.status()

    def _log_picker_visible(self, event: dict[str, Any]) -> None:
        """Split press-to-picker into the checks here and the recorder's own part.

        ``at`` is the recorder's wall clock when the picker was on the glass, so
        a busy event loop that reads the line late does not inflate the number.
        """
        now = time.time()
        at = event.get("at")
        visible = at if isinstance(at, int | float) and 0 <= now - at < 60 else now
        log.info(
            "appshot: recording picker visible %.0f ms after the press "
            "(checks %.0f ms, recorder %.0f ms)",
            (visible - self._pressed) * 1000,
            (self._requested_wall - self._pressed) * 1000,
            (visible - self._requested_wall) * 1000,
        )

    def _on_event(self, event: dict[str, Any]) -> None:
        phase = event.get("phase")
        if phase == "selection_ready" and self._requested is not None:
            self._log_picker_visible(event)
            return
        if phase not in {"selecting", "recording", "saved", "cancelled", "error"}:
            return
        self._state.update(
            {
                key: event[key]
                for key in ("phase", "message", "width", "height", "duration_s", "fps",
                            "bitrate_mbps", "system_audio", "microphone", "display_name",
                            "refresh_hz", "dropped_frames")
                if key in event
            }
        )
        if phase == "recording" and self._started is None:
            self._started = time.monotonic()
            log.info(
                "appshot: recording first frame queued %s ms after selection, confirmed %s ms",
                event.get("first_frame_ms"), event.get("confirmed_ms"),
            )

    @staticmethod
    async def _after_save(recording_id: str, preview: dict[str, Any] | None) -> None:
        if preview is not None:
            from dodaios.appshot.recording_cards import show_recording_preview

            await show_recording_preview(recording_id, preview)
        await _trim_old_captures()

    def _check_exit(self, code: int) -> None:
        phase = self._state["phase"]
        if phase in ACTIVE_PHASES or (code != 0 and phase != "error"):
            self._state.update(phase="error", message="The recorder stopped unexpectedly.")
            log.warning("appshot: recorder exited with code %s", code)

    async def _read(self, process: asyncio.subprocess.Process) -> None:
        assert process.stdout is not None
        preview = None
        standby = None
        try:
            async for raw in process.stdout:
                try:
                    event = json.loads(raw.decode("utf-8"))
                except (ValueError, UnicodeError):
                    log.debug("appshot: ignoring non-protocol recorder output")
                    continue
                if not isinstance(event, dict):
                    continue
                self._on_event(event)
                if event.get("phase") == "saved" and event.get("preview"):
                    preview = event
                if event.get("phase") == "ready" and self._state["phase"] in {"cancelled", "saved"}:
                    # Only a fresh ready after teardown returns a reusable process.
                    if self._warm_enabled:
                        standby = process
                        break
                    if process.stdin:
                        process.stdin.close()
            if standby is None:
                self._check_exit(await process.wait())
            if self._state["phase"] == "saved":
                # A card launch or large library scan must not hold the next shortcut.
                task = asyncio.create_task(
                    self._after_save(self._state["id"], preview), name="appshot-after-save"
                )
                self._saved_tasks.add(task)
                task.add_done_callback(self._saved_tasks.discard)
        except Exception:
            log.exception("appshot: recorder monitor failed")
            self._state.update(phase="error", message="The recorder connection was lost.")
            if process.returncode is None:
                process.kill()
                await process.wait()
        finally:
            if standby is None and process.stdin:
                process.stdin.close()
            self._process = None
            self._runtime.release(standby)
            if self._warm_enabled and standby is None:
                self._schedule_warm()

    async def stop(self) -> dict[str, Any]:
        async with self._lock:
            process = self._process
            if process is None:
                return self.status()
            if self._state["phase"] in ACTIVE_PHASES:
                self._state["phase"] = "stopping"
                if process.stdin:
                    with contextlib.suppress(BrokenPipeError, ConnectionResetError):
                        process.stdin.write(b"stop\n")
                        await process.stdin.drain()
            await self._await_finalization(process, timeout_s=20)
            return self.status()

    async def _await_finalization(
        self, process: asyncio.subprocess.Process, timeout_s: int
    ) -> None:
        if self._reader is None:
            return
        try:
            await asyncio.wait_for(asyncio.shield(self._reader), timeout=timeout_s)
        except TimeoutError:
            log.warning("appshot: recorder finalization timed out; terminating sidecar")
            if process.returncode is None:
                process.kill()
            await self._reader
            self._state.update(phase="error", message="The recording could not finish writing.")

    async def toggle(self) -> dict[str, Any]:
        if self._process is not None and self._state["phase"] in ACTIVE_PHASES:
            return await self.stop()
        return await self.start()


_service: RecordingService | None = None


async def _trim_old_captures() -> None:
    """Apply ``[appshot].keep_newest`` once a recording was saved. Never raises."""
    try:
        from dodaios.appshot import retention
        from dodaios.core.config import load_config

        config = await asyncio.to_thread(load_config)
        await asyncio.to_thread(retention.apply, retention.keep_newest(config))
    except Exception:  # noqa: BLE001 - the recording is saved; trimming waits for the next one
        log.warning("appshot: could not trim old captures", exc_info=True)


def get_recording_service() -> RecordingService:
    global _service
    if _service is None:
        _service = RecordingService()
    return _service


async def warm_recording_service(enabled: bool) -> None:
    if enabled:
        await get_recording_service().set_warm(True)
    elif _service is not None:
        await _service.set_warm(False)


async def close_recording_service() -> None:
    global _service
    service, _service = _service, None
    if service is not None:
        await service.close()

"""Prepare one pixel-free recording process and transfer it on explicit start."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import sys
from pathlib import Path

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

log = logging.getLogger(__name__)
_READY_TIMEOUT_S = 20.0
#: Idle timeout before a standby recorder exits to reclaim ~65 MB RAM.
_IDLE_DISPOSE_S = 300.0


class RecordingRuntime:
    """Own a dormant worker until RecordingService takes responsibility for it."""

    def __init__(self, *, idle_dispose_s: float = _IDLE_DISPOSE_S) -> None:
        self._lock = asyncio.Lock()
        self._process: asyncio.subprocess.Process | None = None
        self._active = False
        self._idle_dispose_s = max(0.0, float(idle_dispose_s))
        self._idle_timer: asyncio.TimerHandle | None = None
        self._idle_task: asyncio.Task[None] | None = None

    def _cancel_idle_dispose(self) -> None:
        timer, self._idle_timer = self._idle_timer, None
        if timer is not None:
            timer.cancel()

    def _arm_idle_dispose(self) -> None:
        self._cancel_idle_dispose()
        if self._idle_dispose_s <= 0 or self._process is None:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            log.debug("appshot: no running loop for recorder idle timer")
            return
        self._idle_timer = loop.call_later(self._idle_dispose_s, self._trigger_idle_dispose)

    def _trigger_idle_dispose(self) -> None:
        self._idle_timer = None
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            log.debug("appshot: loop closed before recorder idle disposal")
            return
        if self._idle_task is not None and not self._idle_task.done():
            return
        self._idle_task = loop.create_task(self._dispose_if_idle(), name="appshot-recorder-idle")

    async def _dispose_if_idle(self) -> None:
        async with self._lock:
            if self._active or self._process is None or self._process.returncode is not None:
                return
            log.info(
                "appshot: releasing idle standby recorder after %.0f s",
                self._idle_dispose_s,
            )
            await self._dispose()

    async def prewarm(self) -> None:
        async with self._lock:
            if not self._active:
                await self._ensure()

    async def _ensure(self) -> asyncio.subprocess.Process:
        if self._process is not None and self._process.returncode is None:
            return self._process
        await self._dispose()
        spawn = asyncio.create_task(asyncio.create_subprocess_exec(
            sys.executable, "-m", "dodaios.appshot.recording_worker", "--standby",
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL, creationflags=NO_WINDOW_CREATIONFLAGS,
        ))
        try:
            try:
                self._process = await asyncio.shield(spawn)
            except asyncio.CancelledError:
                self._process = await spawn  # A cancelled spawn still owns its late child.
                raise
            async with asyncio.timeout(_READY_TIMEOUT_S):
                assert self._process.stdout is not None
                while raw := await self._process.stdout.readline():
                    try:
                        event = json.loads(raw.decode("utf-8"))
                    except (ValueError, UnicodeError):
                        log.debug("appshot: ignoring non-protocol recorder startup output")
                        continue
                    if isinstance(event, dict) and event.get("phase") == "ready":
                        self._arm_idle_dispose()
                        return self._process
                raise OSError("The recording runtime closed before becoming ready.")
        except BaseException:
            await self._dispose()
            raise

    async def take(
        self, output: Path, language: str, *, options: dict | None = None
    ) -> asyncio.subprocess.Process:
        async with self._lock:
            process = await self._ensure()
            try:
                assert process.stdin is not None
                command = {"cmd": "start", "output": str(output), "language": language}
                if options is not None:
                    command["options"] = options
                process.stdin.write((json.dumps(command) + "\n").encode("utf-8"))
                await process.stdin.drain()
            except BaseException:
                await self._dispose()
                raise
            self._cancel_idle_dispose()
            self._process = None  # The recording service now owns shutdown and stdout.
            self._active = True
            return process

    def release(self) -> None:
        """The transferred worker has exited; another standby may now be prepared."""
        self._active = False

    async def _dispose(self) -> None:
        self._cancel_idle_dispose()
        process, self._process = self._process, None
        if process is None:
            return
        if process.stdin is not None:
            process.stdin.close()  # EOF quits standby without ever starting capture.
        try:
            await asyncio.wait_for(process.wait(), 2)
        except TimeoutError:
            log.debug("appshot: terminating an unresponsive standby recorder")
            if process.returncode is None:
                process.kill()
            await process.wait()

    async def close(self) -> None:
        self._cancel_idle_dispose()
        idle_task, self._idle_task = self._idle_task, None
        if idle_task is not None and not idle_task.done():
            idle_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await idle_task
        async with self._lock:
            await self._dispose()

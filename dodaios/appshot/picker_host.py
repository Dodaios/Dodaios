"""A warm, pixel-free picker runtime; one visible selection at a time.

Qt lives in a child process. Only an explicit pick command takes a fresh
desktop image; standby imports the GUI without opening a window. Readers are
joined before reuse and a cancelled or timed-out request discards its process,
so a late result can never complete the next request.

A shortcut press opens the warm picker straight from the listener's thread
(:meth:`PickerHost.open_now`), before the event loop, the config and the
screen freeze have had their turn: the overlay is up in a frame, like a
native screenshot tool. Until the parent has frozen the screens, the overlay
is hidden from screen captures, so the appshot never contains it.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import logging
import subprocess
import sys
import threading
import time
from typing import Any

from dodaios.appshot import picker as wire
from dodaios.appshot import region

log = logging.getLogger(__name__)
_START_TIMEOUT_S = 5.0
#: Idle timeout before a warm picker sidecar exits to reclaim ~84 MB RAM.
_IDLE_DISPOSE_S = 300.0
#: Opening on the press needs the overlay hidden from captures meanwhile.
FAST_OPEN = sys.platform == "win32"


class PickerHost:
    def __init__(self, *, idle_dispose_s: float = _IDLE_DISPOSE_S) -> None:
        self._lock = asyncio.Lock()
        self._proc: subprocess.Popen[str] | None = None
        self._active: asyncio.Task | None = None
        self._layout: asyncio.Task[None] | None = None
        #: Guards the picker's stdin and the fast-open state across threads.
        self._io = threading.RLock()
        self._picking = False
        #: Monotonic time of a press that already opened the picker, not yet picked.
        self._opened_at: float | None = None
        self._shielded = False
        self._language = "en"
        self._keep_area = False
        self._keep_ready = False
        self._idle_dispose_s = max(0.0, float(idle_dispose_s))
        self._idle_timer: asyncio.TimerHandle | None = None
        self._idle_task: asyncio.Task[None] | None = None

    def configure(self, language: str, keep_area: bool) -> None:
        """What the next press opens with, before the config is read again."""
        with self._io:
            self._language = language or "en"
            self._keep_area = bool(keep_area)

    def open_now(self) -> bool:
        """Show the warm picker at once. Safe from any thread; never blocks.

        ``False`` when it cannot (no warm picker, one already open, not
        Windows): the normal path then opens it as before.
        """
        if not FAST_OPEN:
            return False
        pressed = time.perf_counter()
        with self._io:
            proc = self._proc
            if self._picking or self._opened_at is not None:
                return False
            if proc is None or proc.poll() is not None:
                return False
            try:
                self._send(
                    proc,
                    {
                        "cmd": wire.CMD_START,
                        "language": self._language,
                        "keep_area": self._keep_area,
                        "shield": True,
                    },
                )
            except (OSError, ValueError, region.RegionUnavailable):
                log.debug("appshot: fast open skipped; the take opens the picker", exc_info=True)
                return False
            self._opened_at = pressed
            self._shielded = True
            return True

    async def discard_opened(self, *, before: float | None = None) -> None:
        """Close a refused press without tearing down a newer shortcut."""
        if self._opened_at is None or self._picking:
            return
        async with self._lock:
            if self._opened_at is None or (before is not None and self._opened_at > before):
                return
            log.info("appshot: closing the picker the press opened; nothing was selected")
            # Its "ready" and the cancel's answer are still in the pipe: a fresh
            # process is the only way the next pick cannot read them.
            await self._dispose()
            try:
                await self._ensure()
            except Exception:  # noqa: BLE001 - the next press retries
                log.debug("appshot: picker re-warm failed", exc_info=True)

    async def prewarm(self, *, keep_ready: bool = False) -> None:
        """Only an armed area shortcut needs standby across long idle periods."""
        if not (await asyncio.to_thread(region.picker_capability))[0]:
            return
        async with self._lock:
            self._keep_ready = keep_ready
            await self._ensure()

    @staticmethod
    def _standby(proc: subprocess.Popen[str]) -> bool:
        assert proc.stdout is not None
        for line in proc.stdout:
            payload = wire.decode(line)
            if payload and payload.get("event") == wire.EVENT_STANDBY:
                return True
        return False

    @staticmethod
    def _send(proc: subprocess.Popen[str], payload: dict) -> None:
        if proc.stdin is None or proc.poll() is not None:
            raise region.RegionUnavailable("The selection overlay stopped unexpectedly.")
        proc.stdin.write(wire.encode(payload))
        proc.stdin.flush()

    def _write(self, proc: subprocess.Popen[str], payload: dict) -> None:
        with self._io:
            self._send(proc, payload)

    def prepare_layout(self) -> None:
        """After permission checks, overlap window snapping with the parent's freeze."""
        if FAST_OPEN and self._opened_at is not None and self._proc is not None:
            self._start_layout(self._proc, probe=True)

    def _start_layout(self, proc: subprocess.Popen[str], *, probe: bool = False) -> None:
        if self._layout is None:
            self._layout = asyncio.create_task(
                self._send_layout(proc, probe), name="appshot-snap-layout"
            )

    def _send_if_active(
        self, proc: subprocess.Popen[str], owner: asyncio.Task | None, command: dict
    ) -> None:
        # A late layout or Escape must not affect a subsequent pick, even
        # though the process and its pipes are the same.
        with self._io:
            if owner is not None and self._layout is owner and self._proc is proc:
                self._send(proc, command)

    async def _send_layout(self, proc: subprocess.Popen[str], probe: bool) -> None:
        try:
            # Only the early Windows path precedes the normal region grant.
            if probe and not await asyncio.to_thread(region.preview_capture_allowed):
                return
            layout = await asyncio.to_thread(region.snap_layout, skip_pid=proc.pid)
            command = {"cmd": wire.CMD_LAYOUT, **layout}
            await asyncio.to_thread(self._send_if_active, proc, asyncio.current_task(), command)
        except Exception:
            log.debug("appshot: snap layout unavailable", exc_info=True)

    async def _stop_layout(self) -> None:
        task, self._layout = self._layout, None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    def _cancel_idle_dispose(self) -> None:
        timer, self._idle_timer = self._idle_timer, None
        if timer is not None:
            timer.cancel()

    def _arm_idle_dispose(self) -> None:
        self._cancel_idle_dispose()
        if self._keep_ready or self._idle_dispose_s <= 0 or self._proc is None:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            log.debug("appshot: no running loop for picker idle timer")
            return
        self._idle_timer = loop.call_later(self._idle_dispose_s, self._trigger_idle_dispose)

    def _trigger_idle_dispose(self) -> None:
        self._idle_timer = None
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            log.debug("appshot: loop closed before picker idle disposal")
            return
        if self._idle_task is not None and not self._idle_task.done():
            return
        self._idle_task = loop.create_task(self._dispose_if_idle(), name="appshot-picker-idle")

    async def _dispose_if_idle(self) -> None:
        async with self._lock:
            with self._io:
                if self._keep_ready or self._picking or self._opened_at is not None:
                    return
            if self._proc is None or self._proc.poll() is not None:
                return
            log.info(
                "appshot: releasing idle picker sidecar after %.0f s",
                self._idle_dispose_s,
            )
            await self._dispose()

    async def _dispose(self) -> None:
        self._cancel_idle_dispose()
        with self._io:
            proc, self._proc = self._proc, None
            self._opened_at = None
            self._shielded = False
        await self._stop_layout()
        if proc is None:
            return
        try:
            await asyncio.to_thread(self._write, proc, {"cmd": wire.CMD_QUIT})
        except (OSError, ValueError, region.RegionUnavailable):
            log.debug("appshot: picker pipe already closed during shutdown")
        await asyncio.to_thread(region._reap, proc)

    async def _ensure(self) -> subprocess.Popen[str]:
        if self._proc is not None and self._proc.poll() is None:
            self._arm_idle_dispose()
            return self._proc
        await self._dispose()
        spawn = asyncio.create_task(asyncio.to_thread(region._spawn, resident=True))
        reader = None
        try:
            try:
                self._proc = await asyncio.shield(spawn)
            except asyncio.CancelledError:
                # to_thread cannot cancel Popen: acquire the late child first.
                self._proc = await spawn
                raise
            reader = asyncio.create_task(asyncio.to_thread(self._standby, self._proc))
            ready = await asyncio.wait_for(asyncio.shield(reader), _START_TIMEOUT_S)
            if not ready:
                code = self._proc.poll()
                raise region.RegionUnavailable(region._exit_message(code or 1))
            self._arm_idle_dispose()
            return self._proc
        except BaseException:
            await self._dispose()
            if reader is not None:
                await reader  # reap closes stdout, including a stuck startup
            raise

    async def pick(
        self, timeout_s: float, language: str, *, keep_area: bool = False
    ) -> tuple[Any, int | None, bool]:
        async with self._lock:
            self._active = asyncio.current_task()
            self.configure(language, keep_area)
            with self._io:
                self._picking = True
                opened_at, self._opened_at = self._opened_at, None
                opened_proc = self._proc if opened_at is not None else None
            try:
                self._cancel_idle_dispose()
                return await self._pick(timeout_s, language, keep_area, opened_at, opened_proc)
            finally:
                with self._io:
                    self._picking = False
                    self._shielded = False
                self._active = None
                self._arm_idle_dispose()

    async def _pick(
        self,
        timeout_s: float,
        language: str,
        keep_area: bool,
        opened_at: float | None = None,
        opened_proc: subprocess.Popen[str] | None = None,
    ) -> tuple[Any, int | None, bool]:
        started = time.perf_counter()
        proc = await self._ensure()
        # The press opened this very process; a replaced one never saw it.
        preopened = opened_at is not None and opened_proc is proc
        escape = None
        reader = None
        payload = None
        timed_out = False
        try:
            if preopened and self._shielded:
                # The caller froze the screens before picking: captures may see it.
                self._shielded = False
                await asyncio.to_thread(self._write, proc, {"cmd": wire.CMD_UNSHIELD})
            elif not preopened:
                start = {"cmd": wire.CMD_START, "language": language, "keep_area": keep_area}
                await asyncio.to_thread(self._write, proc, start)
            loop = asyncio.get_running_loop()
            # Dragging and cancelling work even while a desktop is slow to
            # enumerate its windows. Snapping becomes available when they arrive.
            self._start_layout(proc)
            cancel = functools.partial(
                self._send_if_active, proc, self._layout, {"cmd": wire.CMD_CANCEL}
            )
            escape = loop.create_task(region._escape_cancels(cancel), name="appshot-region-esc")

            def marking() -> None:
                loop.call_soon_threadsafe(escape.cancel)

            def ready(event: dict[str, Any]) -> None:
                at = event.get("shown")
                shown = float(at) if isinstance(at, (int, float)) else time.perf_counter()
                since = opened_at if preopened and opened_at is not None else started
                log.info(
                    "appshot: picker visible %.1f ms after the %s",
                    (shown - since) * 1000,
                    "press" if preopened else "request",
                )

            def option(payload: dict[str, Any]) -> None:
                if isinstance(payload.get("keep_area"), bool):
                    self.configure(language, payload["keep_area"])
                    loop.call_soon_threadsafe(_remember_keep_area, payload["keep_area"])

            reader = asyncio.create_task(
                asyncio.to_thread(region._read_result, proc, marking, ready, option)
            )
            try:
                payload = await asyncio.wait_for(asyncio.shield(reader), timeout_s)
            except TimeoutError:
                log.info("appshot: selection timed out; closing the picker")
                timed_out = True
        finally:
            await self._stop_layout()
            if escape is not None:
                escape.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await escape
            if payload is None:
                await self._dispose()
            if reader is not None:
                await reader
        return payload, proc.poll(), timed_out

    async def close(self) -> None:
        self._keep_ready = False
        self._cancel_idle_dispose()
        idle_task, self._idle_task = self._idle_task, None
        if idle_task is not None and not idle_task.done():
            idle_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await idle_task
        active = self._active
        if active is not None and active is not asyncio.current_task():
            active.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await active
        async with self._lock:
            await self._dispose()


#: Saves of the "adjust before taking" switch still being written.
_saving: set[asyncio.Task] = set()


def _remember_keep_area(keep: bool) -> None:
    """Write the switch into ``[appshot].region_keep_area`` off the event loop."""

    def write() -> None:
        from dodaios.core.config_writer import set_appshot_settings  # noqa: PLC0415

        set_appshot_settings({"region_keep_area": keep})

    async def save() -> None:
        try:
            await asyncio.to_thread(write)
        except Exception:  # noqa: BLE001 - the switch still holds for this selection
            log.warning("appshot: could not remember the area switch", exc_info=True)

    task = asyncio.get_running_loop().create_task(save(), name="appshot-keep-area")
    _saving.add(task)
    task.add_done_callback(_saving.discard)


_host: PickerHost | None = None


def get_picker_host() -> PickerHost:
    global _host
    if _host is None:
        _host = PickerHost()
    return _host


async def close_picker_host() -> None:
    global _host
    host, _host = _host, None
    if host is not None:
        await host.close()

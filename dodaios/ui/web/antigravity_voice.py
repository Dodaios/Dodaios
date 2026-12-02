"""A local browser owns the lifetime of an official-client voice handoff."""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
from pathlib import Path

from fastapi import WebSocket, WebSocketDisconnect

from dodaios.ui.web.surface_security import credentials_valid, is_loopback_request

log = logging.getLogger(__name__)


def _client_path() -> str | None:
    windows = os.name == "nt"
    name = "agy.exe" if windows else "agy"
    found = shutil.which(name)
    if found:
        return found
    directory = (
        Path(os.environ.get("LOCALAPPDATA", "")) / "agy" / "bin"
        if windows
        else Path.home() / ".local" / "bin"
    )
    return shutil.which(name, path=str(directory))


async def antigravity_voice_call(ws: WebSocket) -> None:
    await ws.accept()
    if not credentials_valid(ws.scope):
        await ws.close(code=4401)
        return
    if not is_loopback_request(ws.scope):
        await ws.send_text("local_only")
        await ws.close()
        return
    try:
        if await asyncio.wait_for(ws.receive_text(), 10) != "start":
            await ws.close(code=4400)
            return
        state = ws.app.state
        if not hasattr(state, "antigravity_voice_lock"):
            state.antigravity_voice_lock = asyncio.Lock()
        lock = state.antigravity_voice_lock
        if lock.locked():
            await ws.send_text("busy")
            await ws.close()
            return
        async with lock:
            executable = _client_path()
            if not executable:
                await ws.send_text("missing_cli")
                await ws.close()
                return
            from dodaios.live.antigravity_handoff import run_voice_client
            from dodaios.terminal.pty_manager import PtyManager

            await ws.send_text("checking")
            call = asyncio.create_task(run_voice_client(PtyManager(), executable, ws.send_text))
            stop = asyncio.create_task(ws.receive_text())
            try:
                done, _ = await asyncio.wait({call, stop}, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    task.result()
            finally:
                for task in (call, stop):
                    if not task.done():
                        task.cancel()
                await asyncio.gather(call, stop, return_exceptions=True)
            await ws.close()
    except WebSocketDisconnect:
        # Closing the handoff page is a hang-up.
        log.debug("Official voice handoff page closed")
        return
    except TimeoutError:
        log.debug("Voice handoff closed while waiting for the start message")
        await ws.close(code=4408)
    except (OSError, RuntimeError) as exc:
        log.warning("Official voice client unavailable (%s)", type(exc).__name__)
        try:
            await ws.send_text("unavailable")
            await ws.close()
        except (OSError, RuntimeError, WebSocketDisconnect):
            log.debug("Voice handoff error could not be delivered to the closed page")
            return

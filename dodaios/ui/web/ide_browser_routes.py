"""REST API for the desktop shell behind the Agentic IDE's browser panel.

    GET  /api/ide-browser/shell          which shell runs, and whether the managed one is installed
    POST /api/ide-browser/shell/install  install the managed desktop shell in the background
"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Request

router = APIRouter(prefix="/api/ide-browser", tags=["ide-browser"])


@router.get("/shell", operation_id="shell_status")
async def ide_browser_shell_status(request: Request) -> dict[str, Any]:
    """Report the active desktop shell (electron/pywebview/headless) and runtime status."""
    from dodaios.core.config import DATA_DIR
    from dodaios.ui.electron_host import active_electron_host, electron_cdp_url
    from dodaios.ui.electron_runtime import install_snapshot

    desktop = getattr(request.app.state, "desktop_app", None)
    electron = active_electron_host(desktop)
    if electron is not None:
        active_shell = "electron"
        surfaces = await asyncio.to_thread(electron.list_browser_surfaces)
        cdp_url = electron_cdp_url(desktop)
    elif getattr(desktop, "_window", None) is not None:
        active_shell = "pywebview"
        surfaces = []
        cdp_url = ""
    else:
        active_shell = "headless"
        surfaces = []
        cdp_url = ""
    runtime = await asyncio.to_thread(install_snapshot, DATA_DIR)
    return {
        "ok": True,
        "active_shell": active_shell,
        "native_webcontents": active_shell == "electron",
        "cdp_url": cdp_url,
        "surfaces": surfaces,
        "runtime": runtime,
    }


@router.post(
    "/shell/install",
    operation_id="shell_install",
    openapi_extra={"x-jarvis-dangerous": True},
)
async def ide_browser_shell_install() -> dict[str, Any]:
    """Start installing the managed Electron desktop shell runtime in the background."""
    from dodaios.core.config import DATA_DIR
    from dodaios.ui.electron_runtime import start_electron_install

    snapshot = await asyncio.to_thread(start_electron_install, DATA_DIR)
    return {"ok": True, "runtime": snapshot}

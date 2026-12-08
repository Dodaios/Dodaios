"""POST /api/settings/open-path — open a chat file link on this computer.

The desktop window is a web view. Following a file or folder address there
reloads the app, so chat asks this route to hand the path to the operating
system instead. Only an existing file or folder on this computer is opened;
programs and scripts are refused, and a headless host has no native file
actions and returns 404.
"""

from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

log = logging.getLogger(__name__)

# No prefix: settings_routes includes this router under /api/settings.
router = APIRouter(tags=["settings"])


class OpenPathBody(BaseModel):
    path: str = Field(min_length=1, max_length=4096)
    # The folder the chat works in: a relative link resolves inside it first.
    cwd: str = Field(default="", max_length=4096)


@router.post("/open-path")
async def open_local_path(body: OpenPathBody, request: Request) -> dict[str, object]:
    """Open a local file or folder from a chat link with the OS default app."""
    if not bool(getattr(request.app.state, "native_file_actions", False)):
        raise HTTPException(status_code=404, detail="native-file-actions-disabled")
    from dodaios.platform.open_path import ChatOpenRejected, open_file, prepare_chat_open

    try:
        target = prepare_chat_open(body.path, cwd=body.cwd or None)
    except ChatOpenRejected as exc:
        status = 404 if exc.reason == "not-found" else 400
        raise HTTPException(status_code=status, detail=exc.reason) from exc
    opened = await asyncio.to_thread(open_file, target)
    log.info("open-path: opened=%s path=%s", opened, target)
    return {"opened": bool(opened)}

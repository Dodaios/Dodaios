"""A coding thread in its CLI's own voice mode."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request

from dodaios.agentic_ide import thread_voice
from dodaios.ui.web import agent_chat_routes as _r

router = APIRouter()


@router.post(
    "/sessions/{session_id}/cli-voice",
    summary="Start the coding agent's own voice mode in this thread",
    description=(
        "Opens the thread's conversation in the coding CLI's terminal and turns on the "
        "voice mode that CLI ships. Dodaios does no speech recognition here: the CLI "
        "uses the microphone and the person's subscription. Messages sent to the thread "
        "wait until the terminal is closed."
    ),
)
async def start_cli_voice(session_id: str, request: Request) -> dict[str, Any]:
    svc = await _r._async_service(request)
    try:
        pane = await thread_voice.open_pane(svc, session_id)
    except thread_voice.VoiceUnavailable as exc:
        status = 404 if exc.code == "gone" else 409
        raise HTTPException(status, detail={"code": exc.code, "message": str(exc)}) from exc
    return {"session_id": session_id, "pane": pane}


@router.delete(
    "/sessions/{session_id}/cli-voice",
    summary="End the coding agent's voice mode and return to the thread",
    description="Closes the terminal. What was said there is added to the thread.",
)
async def stop_cli_voice(session_id: str) -> dict[str, Any]:
    return {"session_id": session_id, "closed": await thread_voice.close_pane(session_id)}

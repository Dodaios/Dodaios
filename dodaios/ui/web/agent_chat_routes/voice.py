"""A coding thread in its CLI's own voice mode, or in its vendor's desktop app."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from dodaios.agent_chat import desktop_app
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
    await _announce(request)
    return {"session_id": session_id, "pane": pane}


@router.delete(
    "/sessions/{session_id}/cli-voice",
    summary="End the coding agent's voice mode and return to the thread",
    description="Closes the terminal. What was said there is added to the thread.",
)
async def stop_cli_voice(session_id: str, request: Request) -> dict[str, Any]:
    closed = await thread_voice.close_pane(session_id)
    if closed:
        await _announce(request)
    return {"session_id": session_id, "closed": closed}


@router.post(
    "/sessions/{session_id}/cli-voice/{button}",
    summary="Mute the running voice call, send what was dictated, or stop the agent's work",
    description="Presses the coding CLI's own key for it in the call's terminal.",
)
async def press_cli_voice(
    session_id: str, button: Literal["mute", "send", "stop"]
) -> dict[str, Any]:
    try:
        await thread_voice.press(session_id, button)
    except thread_voice.VoiceUnavailable as exc:
        raise HTTPException(409, detail={"code": exc.code, "message": str(exc)}) from exc
    return {"session_id": session_id, "pressed": button}


class Said(BaseModel):
    text: str = Field(min_length=1, max_length=100_000)


@router.post(
    "/sessions/{session_id}/cli-voice-message",
    summary="Type a message into the running voice call",
    description="It reaches the agent in the call's own terminal, beside what is spoken.",
)
async def say_in_cli_voice(session_id: str, body: Said) -> dict[str, Any]:
    try:
        await thread_voice.say(session_id, body.text)
    except thread_voice.VoiceUnavailable as exc:
        raise HTTPException(409, detail={"code": exc.code, "message": str(exc)}) from exc
    return {"session_id": session_id, "sent": True}


async def _announce(request: Request) -> None:
    """Every open window learns that a terminal workspace came or went."""
    from dodaios.agentic_ide.session import get_registry
    from dodaios.ui.web.agentic_ide_routes import _announce_workspace

    # "updated", not "opened": the grid must not come to the front for it.
    await _announce_workspace(request, get_registry().session, "updated")


@router.post(
    "/sessions/{session_id}/open-in-app",
    summary="Open this thread's conversation in the coding agent's desktop app",
    description=(
        "Runs the coding CLI's own command for it. The app continues the same "
        "conversation, so write in one of the two at a time."
    ),
)
async def open_in_app(session_id: str, request: Request) -> dict[str, Any]:
    svc = await _r._async_service(request)
    try:
        await desktop_app.open_in_app(svc, session_id)
    except desktop_app.HandoffRefused as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"session_id": session_id, "opened": True}

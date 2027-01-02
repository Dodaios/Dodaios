"""A Devin thread's gate state and the answers to its two dialogs."""

from __future__ import annotations

import asyncio
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from dodaios.agent_chat import devin_state
from dodaios.ui.web import agent_chat_routes as _r

router = APIRouter()

_DIGEST = r"^[0-9a-f]{64}$"
_PROVIDERS = ("devin", "devin-cloud")


class DevinFolderTrustBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    settings_digest: str = Field(pattern=_DIGEST)


class DevinCloudConsentBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    history_choice: Literal["send", "omit"]
    history_decided_through_seq: int = Field(ge=0)
    repository_warnings: list[str] = Field(max_length=16)
    repository_check_digest: str = Field(pattern=_DIGEST)


async def _thread(request: Request, session_id: str, providers: tuple[str, ...]) -> Any:
    service = await _r._async_service(request)
    session = service.store.get_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="session not found")
    if session.provider not in providers or session.surface != "agent":
        raise HTTPException(status_code=400, detail="Devin is not selected for this thread")
    return service, session


@router.get(
    "/sessions/{session_id}/devin",
    summary="Read a Devin thread's gates and cloud state without starting Devin",
)
async def get_devin_state(session_id: str, request: Request) -> dict[str, Any]:
    service, session = await _thread(request, session_id, _PROVIDERS)
    return await asyncio.to_thread(devin_state.thread_state, service.store, session)


@router.put(
    "/sessions/{session_id}/devin/folder-trust",
    summary="Trust the Devin project settings shown for the thread's folder",
    # Trusting lets a folder's own settings run tools: only the person decides.
    openapi_extra={"x-jarvis-dangerous": True},
)
async def trust_devin_folder(
    session_id: str, body: DevinFolderTrustBody, request: Request
) -> dict[str, Any]:
    service, session = await _thread(request, session_id, ("devin",))
    trusted = await asyncio.to_thread(
        devin_state.trust_folder, service.store, session, body.settings_digest
    )
    if not trusted:
        raise HTTPException(status_code=409, detail="The folder's Devin settings changed")
    return {"trusted": True}


@router.put(
    "/sessions/{session_id}/devin/cloud-consent",
    summary="Record what the person lets a Devin Cloud send include",
    # It allows local history to leave the computer: only the person decides.
    openapi_extra={"x-jarvis-dangerous": True},
)
async def record_devin_cloud_consent(
    session_id: str, body: DevinCloudConsentBody, request: Request
) -> dict[str, Any]:
    service, session = await _thread(request, session_id, ("devin-cloud",))
    through = await asyncio.to_thread(
        devin_state.record_cloud_consent,
        service.store,
        session,
        history_choice=body.history_choice,
        through_seq=body.history_decided_through_seq,
        warnings=body.repository_warnings,
        check_digest=body.repository_check_digest,
    )
    if through is None:
        raise HTTPException(status_code=409, detail="The thread or its repository changed")
    return {"recorded": True, "history_decided_through_seq": through}

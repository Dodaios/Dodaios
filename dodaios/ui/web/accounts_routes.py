"""REST API for the 5-account registry, Chrome profile discovery, and isolation.

Never returns tokens, cookies, passwords, or raw provider headers.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from dodaios.accounts import (
    ACCOUNT_SERVICES,
    APPROVED_ACCOUNT_EMAILS,
    SERVICE_STATUSES,
    AccountConnectManager,
    AccountRegistry,
)

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/accounts", tags=["accounts"])


class AccountSelectionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    selected: bool
    services: list[str] | None = Field(default=None, max_length=64)
    display_name: str | None = Field(default=None, max_length=80)


class ChromeProfileBindingBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    profile_dir: str | None = Field(default=None, max_length=64)
    profile_name: str | None = Field(default=None, max_length=80)


class CharacterBindingBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    character_id: str | None = Field(default=None, max_length=80)


class AgentAccountBindingBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account_id: str | None = Field(default=None, max_length=120)


class VoiceAccountBindingBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account_id: str | None = Field(default=None, max_length=120)
    session_id: str | None = Field(default=None, max_length=120)
    verify: bool = False


class VoiceVerifyBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account_id: str | None = Field(default=None, max_length=120)
    service_id: str = Field(default="gemini", max_length=40)
    session_id: str | None = Field(default=None, max_length=120)


class ChatAccountBindingBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account_id: str | None = Field(default=None, max_length=120)


class CustomServiceBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    service_id: str = Field(min_length=1, max_length=64)
    label: str = Field(min_length=1, max_length=80)
    url: str = Field(default="", max_length=300)
    method: str = Field(default="custom_connector", max_length=40)


class ConnectStartBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    open_browser: bool = True


class VerifyServiceBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm_browser: bool = False


def _registry(request: Request) -> AccountRegistry:
    reg = getattr(request.app.state, "account_registry", None)
    if reg is None:
        cfg = getattr(request.app.state, "config", None)
        data_dir = getattr(getattr(cfg, "memory", None), "data_dir", None)
        reg_path = Path(data_dir) / "accounts" / "registry.json" if data_dir else None
        reg = AccountRegistry(path=reg_path)
        request.app.state.account_registry = reg
    return reg


def _connect_manager(request: Request) -> AccountConnectManager:
    mgr = getattr(request.app.state, "account_connect_manager", None)
    if mgr is None:
        mgr = AccountConnectManager(registry=_registry(request))
        request.app.state.account_connect_manager = mgr
    return mgr


@router.get("")
def list_accounts(request: Request) -> dict[str, Any]:
    reg = _registry(request)
    return {
        "accounts": reg.list_accounts(),
        "summary": reg.wizard_summary(),
        "approved_emails": list(APPROVED_ACCOUNT_EMAILS),
        "service_catalog": [s.to_dict() for s in ACCOUNT_SERVICES],
        "statuses": list(SERVICE_STATUSES),
    }


@router.get("/chrome-profiles")
def discover_chrome_profiles_route(
    request: Request, auto_bind: bool = False
) -> dict[str, Any]:
    reg = _registry(request)
    return reg.match_chrome_profiles(auto_bind_exact_email=auto_bind)


@router.get("/wizard/summary")
def wizard_summary_route(request: Request) -> dict[str, Any]:
    return _registry(request).wizard_summary()


@router.get("/voice/context")
def get_voice_account_context_route(
    request: Request,
    session_id: str | None = None,
    agent_id: str | None = None,
) -> dict[str, Any]:
    from dodaios.live.google_access import resolve_voice_account

    reg = _registry(request)
    try:
        return resolve_voice_account(
            session_id=session_id,
            agent_id=agent_id,
            registry=reg,
        ).to_dict()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/voice/binding")
async def bind_voice_account_route(
    body: VoiceAccountBindingBody, request: Request
) -> dict[str, Any]:
    from dodaios.live.google_access import (
        bind_voice_account,
        resolve_voice_account,
        verify_voice_account,
    )

    reg = _registry(request)
    try:
        ctx = bind_voice_account(
            body.account_id,
            session_id=body.session_id,
            registry=reg,
        )
        verification: dict[str, Any] | None = None
        if body.verify and ctx.account_id:
            verification = await verify_voice_account(
                ctx.account_id,
                session_id=body.session_id,
                registry=reg,
            )
            ctx = resolve_voice_account(
                ctx.account_id,
                session_id=body.session_id,
                registry=reg,
            )
        payload: dict[str, Any] = {
            "ok": True,
            "binding": ctx.to_dict(),
            "summary": reg.wizard_summary(),
        }
        if verification is not None:
            payload["verification"] = verification
        return payload
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/voice/verify")
async def verify_voice_account_route(
    request: Request, body: VoiceVerifyBody | None = None
) -> dict[str, Any]:
    from dodaios.live.google_access import resolve_voice_account, verify_voice_account

    reg = _registry(request)
    opts = body or VoiceVerifyBody()
    try:
        verification = await verify_voice_account(
            opts.account_id,
            service_id=opts.service_id,
            session_id=opts.session_id,
            registry=reg,
        )
        ctx = resolve_voice_account(
            opts.account_id,
            session_id=opts.session_id,
            registry=reg,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "verification": verification, "context": ctx.to_dict()}


@router.put("/chats/{session_id}/binding")
def bind_chat_account_route(
    session_id: str, body: ChatAccountBindingBody, request: Request
) -> dict[str, Any]:
    reg = _registry(request)
    try:
        binding = reg.bind_chat_account(session_id, body.account_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "binding": binding}


@router.get("/chats/{session_id}/context")
def get_chat_account_context_route(session_id: str, request: Request) -> dict[str, Any]:
    reg = _registry(request)
    return reg.resolve_chat_account_context(session_id).to_dict()


@router.put("/agents/{agent_id}/binding")
def bind_agent_account(
    agent_id: str, body: AgentAccountBindingBody, request: Request
) -> dict[str, Any]:
    reg = _registry(request)
    try:
        binding = reg.bind_agent_account(agent_id, body.account_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "binding": binding}


@router.get("/agents/{agent_id}/context")
def get_agent_account_context(agent_id: str, request: Request) -> dict[str, Any]:
    reg = _registry(request)
    return reg.resolve_agent_account_context(agent_id).to_dict()


@router.patch("/{account_id}/select")
def select_account(
    account_id: str, body: AccountSelectionBody, request: Request
) -> dict[str, Any]:
    reg = _registry(request)
    try:
        account = reg.set_selected(
            account_id,
            selected=body.selected,
            services=body.services,
            display_name=body.display_name,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "account": account, "summary": reg.wizard_summary()}


@router.put("/{account_id}/chrome-profile")
def bind_chrome_profile(
    account_id: str, body: ChromeProfileBindingBody, request: Request
) -> dict[str, Any]:
    reg = _registry(request)
    try:
        account = reg.bind_chrome_profile(
            account_id,
            profile_dir=body.profile_dir,
            profile_name=body.profile_name,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "account": account}


@router.put("/{account_id}/character")
def bind_character(
    account_id: str, body: CharacterBindingBody, request: Request
) -> dict[str, Any]:
    reg = _registry(request)
    try:
        account = reg.bind_character(account_id, character_id=body.character_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "account": account}


@router.post("/{account_id}/custom-services")
def add_custom_service(
    account_id: str, body: CustomServiceBody, request: Request
) -> dict[str, Any]:
    reg = _registry(request)
    try:
        account = reg.register_custom_service(
            account_id,
            service_id=body.service_id,
            label=body.label,
            url=body.url,
            method=body.method,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "account": account}


@router.post("/{account_id}/services/{service_id}/connect/start")
async def start_account_service_connect(
    account_id: str,
    service_id: str,
    request: Request,
    body: ConnectStartBody | None = None,
) -> dict[str, Any]:
    mgr = _connect_manager(request)
    try:
        return await mgr.start_connect(
            account_id,
            service_id,
            open_browser=body.open_browser if body else True,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{account_id}/services/{service_id}/verify")
async def verify_account_service_route(
    account_id: str,
    service_id: str,
    request: Request,
    body: VerifyServiceBody | None = None,
) -> dict[str, Any]:
    mgr = _connect_manager(request)
    try:
        state = await mgr.verify_service(
            account_id,
            service_id,
            confirm_browser=body.confirm_browser if body else False,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "state": state}


@router.delete("/{account_id}/services/{service_id}")
async def disconnect_account_service(
    account_id: str, service_id: str, request: Request
) -> dict[str, Any]:
    mgr = _connect_manager(request)
    try:
        state = await mgr.disconnect_service(account_id, service_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "state": state}


__all__ = ["router"]

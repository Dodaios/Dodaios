"""Official Google client entitlement probe and 5-account voice binding."""
from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any

from dodaios.accounts import (
    AccountRegistry,
    VoiceAccountContext,
    verify_account_service,
)
from dodaios.core.google_access import (
    PROVIDER,
    Access,
    access_mode,
    client_path,
    model_id_ok,
    subscription_selected,
)
from dodaios.core.plugin_token_store import TokenStore, account_token_scope
from dodaios.platform.chromium_profile import resolve_chrome_profile_directory
from dodaios.platform.open_path import open_url

__all__ = [
    "Access",
    "PROVIDER",
    "VoiceAccountContext",
    "access_mode",
    "bind_voice_account",
    "check_subscription",
    "client_models",
    "client_path",
    "open_voice_signin",
    "parse_models",
    "resolve_voice_account",
    "subscription_selected",
    "verify_voice_account",
    "voice_chrome_profile",
    "voice_token_scope",
]

log = logging.getLogger(__name__)
_MODELS_TIMEOUT_S = 20.0
_MODELS_TTL_S = 600.0
#: ``Gemini 4 Neon (High)``: the model's name, then how hard it thinks.
_EFFORT = re.compile(r"(.*\S)\s*\((minimal|low|medium|high|xhigh|max)\)", re.I)
_models: tuple[float, tuple[dict[str, str], ...]] | None = None
_VOICE_GOOGLE_SERVICES = frozenset({"gemini", "antigravity"})


def _context_from_account_dict(acct: dict[str, Any]) -> VoiceAccountContext:
    services = acct.get("services") or {}
    google_svc = None
    for sid in ("gemini", "antigravity"):
        cand = services.get(sid)
        if isinstance(cand, dict) and (
            cand.get("identity_mismatch")
            or cand.get("status") != "not_connected"
            or cand.get("verified_email")
        ):
            google_svc = cand
            break
    if google_svc is None:
        cand = services.get("gemini") or services.get("antigravity")
        google_svc = cand if isinstance(cand, dict) else None
    return VoiceAccountContext(
        account_id=acct.get("id"),
        account_email=acct.get("email"),
        chrome_profile_dir=acct.get("chrome_profile_dir"),
        chrome_profile_name=acct.get("chrome_profile_name"),
        agent_account_ids=dict(acct.get("agent_account_ids") or {}),
        google_service_id=google_svc.get("service_id") if google_svc else None,
        google_service_status=google_svc.get("status") if google_svc else None,
        verified_email=google_svc.get("verified_email") if google_svc else None,
        identity_mismatch=bool(google_svc.get("identity_mismatch")) if google_svc else False,
        mismatch_message=google_svc.get("mismatch_message") if google_svc else None,
    )


def _with_chrome_profile_fallback(
    ctx: VoiceAccountContext, *, user_data: Path | None = None
) -> VoiceAccountContext:
    if ctx.chrome_profile_dir or not ctx.account_email:
        return ctx
    matched_dir = resolve_chrome_profile_directory(ctx.account_email, user_data=user_data)
    if not matched_dir:
        return ctx
    return replace(ctx, chrome_profile_dir=matched_dir)


def resolve_voice_account(
    account_id_or_email: str | None = None,
    *,
    session_id: str | None = None,
    agent_id: str | None = None,
    registry: AccountRegistry | None = None,
    user_data: Path | None = None,
) -> VoiceAccountContext:
    """Resolve the strictly isolated approved account context for voice.

    Precedence:
    1. Explicit *account_id_or_email* (must be one of the 5 approved accounts).
    2. Explicit *agent_id* (strict 1-to-1 agent binding; never leaks siblings).
    3. Explicit *session_id* (bound chat/voice session, falling back to the
       persisted voice binding when the session itself has no override).
    4. Persisted voice account binding in *registry*.
    """
    reg = registry or AccountRegistry()
    if account_id_or_email is not None and str(account_id_or_email).strip():
        acct = reg.get_account(account_id_or_email)
        return _with_chrome_profile_fallback(
            _context_from_account_dict(acct), user_data=user_data
        )
    if agent_id is not None and str(agent_id).strip():
        agent_ctx = reg.resolve_agent_account_context(agent_id)
        if not agent_ctx.account_id:
            return VoiceAccountContext(
                account_id=None,
                account_email=None,
                chrome_profile_dir=None,
                chrome_profile_name=None,
                agent_account_ids={},
            )
        acct = reg.get_account(agent_ctx.account_id)
        return _with_chrome_profile_fallback(
            _context_from_account_dict(acct), user_data=user_data
        )
    if session_id is not None and str(session_id).strip():
        sid = str(session_id).strip()
        candidates = (sid, sid.removeprefix("voice:")) if sid.startswith("voice:") else (sid,)
        for cand in candidates:
            if not cand:
                continue
            chat_ctx = reg.resolve_chat_account_context(cand)
            if chat_ctx.account_id:
                acct = reg.get_account(chat_ctx.account_id)
                return _with_chrome_profile_fallback(
                    _context_from_account_dict(acct), user_data=user_data
                )
    return _with_chrome_profile_fallback(
        reg.resolve_voice_account_context(), user_data=user_data
    )


def bind_voice_account(
    account_id_or_email: str | None,
    *,
    session_id: str | None = None,
    registry: AccountRegistry | None = None,
    user_data: Path | None = None,
) -> VoiceAccountContext:
    """Bind one of the 5 approved accounts (or clear with ``None``) for voice."""
    reg = registry or AccountRegistry()
    if session_id is not None and str(session_id).strip():
        sid = str(session_id).strip()
        binding = reg.bind_chat_account(sid, account_id_or_email)
        if not binding.get("account_id"):
            return VoiceAccountContext(
                account_id=None,
                account_email=None,
                chrome_profile_dir=None,
                chrome_profile_name=None,
                agent_account_ids={},
            )
        acct = reg.get_account(str(binding["account_id"]))
        return _with_chrome_profile_fallback(
            _context_from_account_dict(acct), user_data=user_data
        )
    reg.bind_voice_account(account_id_or_email)
    return _with_chrome_profile_fallback(
        reg.resolve_voice_account_context(), user_data=user_data
    )


def voice_chrome_profile(
    account_id_or_email: str | None = None,
    *,
    session_id: str | None = None,
    agent_id: str | None = None,
    registry: AccountRegistry | None = None,
    user_data: Path | None = None,
) -> str | None:
    """Return the bound Chrome profile directory for the voice account, if any."""
    return resolve_voice_account(
        account_id_or_email,
        session_id=session_id,
        agent_id=agent_id,
        registry=registry,
        user_data=user_data,
    ).chrome_profile_dir


def open_voice_signin(
    account_id_or_email: str | None = None,
    *,
    url: str = "https://gemini.google.com",
    session_id: str | None = None,
    registry: AccountRegistry | None = None,
    open_browser: bool = True,
    user_data: Path | None = None,
) -> dict[str, Any]:
    """Open Google sign-in in the voice account's isolated Chrome profile."""
    ctx = resolve_voice_account(
        account_id_or_email,
        session_id=session_id,
        registry=registry,
        user_data=user_data,
    )
    opened = bool(open_url(url, chrome_profile=ctx.chrome_profile_dir)) if open_browser else False
    return {
        "ok": True,
        "account_id": ctx.account_id,
        "account_email": ctx.account_email,
        "chrome_profile_dir": ctx.chrome_profile_dir,
        "open_url": url,
        "opened_by_server": opened,
    }


@contextmanager
def voice_token_scope(
    account_id_or_email: str | None = None,
    *,
    session_id: str | None = None,
    agent_id: str | None = None,
    registry: AccountRegistry | None = None,
) -> Iterator[VoiceAccountContext]:
    """Isolate ``TokenStore`` operations during a voice call to the bound account."""
    ctx = resolve_voice_account(
        account_id_or_email,
        session_id=session_id,
        agent_id=agent_id,
        registry=registry,
    )
    with account_token_scope(ctx.account_email):
        yield ctx


async def verify_voice_account(
    account_id_or_email: str | None = None,
    *,
    service_id: str = "gemini",
    session_id: str | None = None,
    registry: AccountRegistry | None = None,
    token_store: TokenStore | None = None,
    transport: Any = None,
) -> dict[str, Any]:
    """Verify the bound voice account's Google identity and persist non-secret state."""
    if service_id not in _VOICE_GOOGLE_SERVICES:
        raise ValueError(f"Unsupported voice verification service {service_id!r}")
    reg = registry or AccountRegistry()
    ctx = resolve_voice_account(
        account_id_or_email,
        session_id=session_id,
        registry=reg,
    )
    if not ctx.account_email or not ctx.account_id:
        return {
            "bound": False,
            "service_id": service_id,
            "status": "unbound",
            "account_id": None,
            "account_email": None,
            "chrome_profile_dir": None,
            "chrome_profile_name": None,
            "verified": False,
            "verified_email": None,
            "identity_mismatch": False,
            "mismatch_message": None,
            "capability_state": None,
            "capability_reason": "voice_account_unbound",
            "last_error": None,
        }
    res = await verify_account_service(
        ctx.account_email,
        service_id,
        token_store=token_store,
        transport=transport,
    )
    reg.update_service_status(
        ctx.account_id,
        service_id,
        status=res.status,
        verified_email=res.verified_email,
        identity_mismatch=res.identity_mismatch,
        mismatch_message=res.mismatch_message,
        capability_state=res.capability_state,
        capability_reason=res.capability_reason,
        last_error=res.last_error,
    )
    return {
        "bound": True,
        "service_id": service_id,
        "status": res.status,
        "account_id": ctx.account_id,
        "account_email": ctx.account_email,
        "chrome_profile_dir": ctx.chrome_profile_dir,
        "chrome_profile_name": ctx.chrome_profile_name,
        "verified": res.status == "verified" and not res.identity_mismatch,
        "verified_email": res.verified_email,
        "identity_mismatch": res.identity_mismatch,
        "mismatch_message": res.mismatch_message,
        "capability_state": res.capability_state,
        "capability_reason": res.capability_reason,
        "last_error": res.last_error,
    }


def parse_models(text: str) -> tuple[dict[str, str], ...]:
    """The client's ``models`` listing: one ``id<TAB>name`` line per choice."""
    found = []
    for line in text.splitlines():
        ident, tab, label = line.partition("\t")
        ident, label = ident.strip(), label.strip()
        # Only an id the call can be started with is offered.
        if not tab or not label or not model_id_ok(ident):
            continue
        effort = _EFFORT.fullmatch(label)
        found.append({
            "id": ident,
            "label": label,
            "family": effort.group(1) if effort else label,
            "effort": effort.group(2).lower() if effort else "",
        })
    return tuple(found)


async def client_models(
    account_id_or_email: str | None = None,
    *,
    session_id: str | None = None,
    registry: AccountRegistry | None = None,
) -> tuple[dict[str, str], ...]:
    """The thinking models the signed-in account may use; ``()`` when unknown.

    Asked from the official client itself, so the list is the account's own
    and follows Google's releases. Kept for ten minutes: the client needs a
    few seconds and a network round trip to answer.
    """
    global _models
    if account_id_or_email is not None or session_id is not None or registry is not None:
        ctx = resolve_voice_account(
            account_id_or_email, session_id=session_id, registry=registry
        )
        if ctx.identity_mismatch:
            return ()
    if _models is not None and time.monotonic() - _models[0] < _MODELS_TTL_S:
        return _models[1]
    executable = client_path()
    if not executable:
        return ()
    from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
    from dodaios.live.antigravity_handoff import _client_env

    try:
        process = await asyncio.create_subprocess_exec(
            executable, "models",
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env=_client_env(),
            creationflags=NO_WINDOW_CREATIONFLAGS,
        )
    except OSError as exc:
        log.info("Google client models unavailable (%s)", type(exc).__name__)
        return ()
    try:
        output, _ = await asyncio.wait_for(process.communicate(), _MODELS_TIMEOUT_S)
    except TimeoutError:
        process.kill()
        await process.wait()
        log.info("Google client did not list its models within %.0f s", _MODELS_TIMEOUT_S)
        return ()
    models = parse_models(output.decode("utf-8", "replace"))
    if models:
        _models = (time.monotonic(), models)
    return models


async def check_subscription(
    account_id_or_email: str | None = None,
    *,
    session_id: str | None = None,
    registry: AccountRegistry | None = None,
) -> str:
    """Ask the official client's plan reporter without starting voice or inference."""
    from dodaios.live.antigravity_handoff import run_voice_client
    from dodaios.terminal.pty_manager import PtyManager

    explicit = account_id_or_email is not None or session_id is not None or registry is not None
    ctx = resolve_voice_account(
        account_id_or_email,
        session_id=session_id,
        registry=registry,
    )
    if ctx.account_email:
        verification = await verify_voice_account(
            ctx.account_email,
            service_id="gemini",
            session_id=session_id,
            registry=registry,
        )
        if verification["identity_mismatch"]:
            return "identity_mismatch"
        if explicit:
            if verification["status"] == "unsupported":
                return "missing_cli"
            if verification["status"] == "not_connected":
                return "signed_out"

    executable = client_path()
    if not executable:
        return "missing_cli"
    result = "unavailable"

    async def report(state: str) -> None:
        nonlocal result
        result = state

    await run_voice_client(PtyManager(), executable, report, check_only=True)
    return result

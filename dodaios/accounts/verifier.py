"""Identity and capability verification for per-account service connections.

Never logs or persists raw tokens, cookies, or provider error payloads.
Detects identity mismatches when a user signs in with a different email than
the selected approved account.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any

import httpx

from dodaios.core.plugin_token_store import Tokens, TokenStore
from dodaios.marketplace.catalog_data import load_catalog
from dodaios.marketplace.connection_verification import (
    CAPABILITY_FORBIDDEN,
    CAPABILITY_RATE_LIMITED,
    CAPABILITY_UNAUTHORIZED,
    CAPABILITY_UNAVAILABLE,
    ConnectionVerificationError,
    verify_connection,
)

from .models import SERVICE_SPEC_BY_ID, ServiceStatus, normalize_email

log = logging.getLogger(__name__)

_GOOGLE_USERINFO_URL = "https://www.googleapis.com/oauth2/v2/userinfo"

_GOOGLE_EMAIL_PROBES: dict[str, tuple[str, dict[str, str], tuple[str, ...]]] = {
    "gmail": (
        "https://gmail.googleapis.com/gmail/v1/users/me/profile",
        {},
        ("emailAddress",),
    ),
    "google_drive": (
        "https://www.googleapis.com/drive/v3/about",
        {"fields": "user(emailAddress,displayName)"},
        ("user", "emailAddress"),
    ),
    "google_calendar": (
        "https://www.googleapis.com/calendar/v3/calendars/primary",
        {},
        ("id",),
    ),
    "youtube_studio": (
        _GOOGLE_USERINFO_URL,
        {},
        ("email",),
    ),
}


@dataclass(frozen=True, slots=True)
class VerificationResult:
    """Outcome of checking one (account, service) connection."""

    status: ServiceStatus
    verified_email: str | None = None
    identity_mismatch: bool = False
    mismatch_message: str | None = None
    capability_state: str | None = None
    capability_reason: str | None = None
    last_error: str | None = None


def _extract_nested(payload: Any, path: tuple[str, ...]) -> str | None:
    cur: Any = payload
    for key in path:
        if not isinstance(cur, dict):
            return None
        cur = cur.get(key)
    return str(cur).strip() if isinstance(cur, str) and cur.strip() else None


def _mismatch_result(
    expected_email: str, actual_email: str, *, capability_state: str | None = None
) -> VerificationResult:
    return VerificationResult(
        status="failed",
        verified_email=actual_email,
        identity_mismatch=True,
        mismatch_message=f"Signed in as {actual_email}, expected {expected_email}.",
        capability_state=capability_state,
        capability_reason="identity_mismatch",
        last_error="identity_mismatch",
    )


def _extract_google_email_from_payload(
    service_id: str, payload: Any, path: tuple[str, ...]
) -> str | None:
    email = _extract_nested(payload, path)
    if email and "@" in email:
        return email
    if service_id == "google_calendar":
        alt = _extract_nested(payload, ("email",))
        if alt and "@" in alt:
            return alt
        return None
    return email


def _status_to_capability_reason(status_code: int) -> str | None:
    if status_code == 401:
        return CAPABILITY_UNAUTHORIZED
    if status_code == 403:
        return CAPABILITY_FORBIDDEN
    if status_code == 429:
        return CAPABILITY_RATE_LIMITED
    if status_code >= 400:
        return CAPABILITY_UNAVAILABLE
    return None


async def _probe_http_json(
    url: str,
    params: dict[str, str],
    access_token: str,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[Any, int | None, str | None]:
    try:
        async with httpx.AsyncClient(
            timeout=15.0, follow_redirects=False, transport=transport
        ) as client:
            resp = await client.get(
                url,
                params=params,
                headers={"Authorization": f"Bearer {access_token}"},
            )
            reason = _status_to_capability_reason(resp.status_code)
            if reason is not None:
                return None, resp.status_code, reason
            return resp.json(), resp.status_code, None
    except (httpx.HTTPError, ValueError) as exc:
        log.debug("google identity probe failed for %s: %s", url, type(exc).__name__)
        return None, None, CAPABILITY_UNAVAILABLE


async def _fetch_google_email(
    service_id: str,
    access_token: str,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[str | None, int | None, str | None]:
    url, params, path = _GOOGLE_EMAIL_PROBES[service_id]
    payload, status_code, reason = await _probe_http_json(
        url, params, access_token, transport=transport
    )
    if reason is not None:
        return None, status_code, reason
    email = _extract_google_email_from_payload(service_id, payload, path)
    if email is None and service_id == "google_calendar":
        ui_payload, _ui_status, ui_reason = await _probe_http_json(
            _GOOGLE_USERINFO_URL, {}, access_token, transport=transport
        )
        if ui_reason is None:
            email = _extract_nested(ui_payload, ("email",))
    return email, status_code, None


def _has_userinfo_email_scope(tokens: Tokens) -> bool:
    raw = str(tokens.extra.get("scope") or "")
    if not raw:
        return True
    scopes = set(raw.split())
    return bool(
        scopes
        & {
            "https://www.googleapis.com/auth/userinfo.email",
            "userinfo.email",
            "email",
        }
    )


async def _run_google_capability_check(
    service_id: str,
    tokens: Tokens,
    *,
    verified_email: str | None,
) -> VerificationResult | None:
    spec = load_catalog().by_id(service_id)
    if spec is None:
        return None
    try:
        await verify_connection(spec, tokens)
    except ConnectionVerificationError as exc:
        log.info("google capability check failed for %s: %s", service_id, exc.reason)
        if exc.rejected:
            return VerificationResult(
                status="expired",
                verified_email=verified_email,
                capability_state="degraded",
                capability_reason=exc.reason,
                last_error="provider_rejected",
            )
        return VerificationResult(
            status="connected_awaiting_verification",
            verified_email=verified_email,
            capability_state="degraded",
            capability_reason=exc.reason,
            last_error=exc.reason,
        )
    return None


async def _verify_google_plugin(
    expected_email: str,
    service_id: str,
    tokens: Tokens,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> VerificationResult:
    if tokens.needs_reauth:
        return VerificationResult(
            status="expired",
            capability_state="degraded",
            capability_reason=CAPABILITY_UNAUTHORIZED,
            last_error=tokens.reauth_reason or "expired",
        )
    actual_email, http_status, probe_reason = await _fetch_google_email(
        service_id, tokens.access, transport=transport
    )
    if (
        service_id == "youtube_studio"
        and transport is None
        and http_status in (401, 403)
        and not _has_userinfo_email_scope(tokens)
    ):
        # Legacy/unscoped YouTube tokens lack userinfo.email; verify YouTube access
        # directly before claiming expiry.
        http_status = 200
        probe_reason = None
    if http_status == 401:
        return VerificationResult(
            status="expired",
            capability_state="degraded",
            capability_reason=CAPABILITY_UNAUTHORIZED,
            last_error="provider_rejected",
        )
    if actual_email is None and probe_reason is None:
        actual_email = (tokens.extra.get("id_token_email") or "").strip() or None
    if actual_email and normalize_email(actual_email) != normalize_email(expected_email):
        return _mismatch_result(expected_email, actual_email, capability_state="degraded")
    if probe_reason is not None:
        return VerificationResult(
            status="connected_awaiting_verification",
            verified_email=actual_email,
            capability_state="degraded",
            capability_reason=probe_reason,
            last_error=probe_reason,
        )
    if transport is None:
        cap_failure = await _run_google_capability_check(
            service_id, tokens, verified_email=actual_email
        )
        if cap_failure is not None:
            return cap_failure
    if not actual_email:
        return VerificationResult(
            status="connected_awaiting_verification",
            verified_email=None,
            identity_mismatch=False,
            capability_state="verified",
            capability_reason="identity_email_unavailable",
            last_error="identity_email_unavailable",
        )
    return VerificationResult(
        status="verified",
        verified_email=actual_email,
        identity_mismatch=False,
        capability_state="verified",
    )


def _codex_cli_installed() -> bool:
    import shutil

    if shutil.which("codex"):
        return True
    try:
        from dodaios.codex_auth import CodexAuthService

        if CodexAuthService()._resolve_binary():  # noqa: SLF001
            return True
    except (ImportError, OSError, RuntimeError) as exc:
        log.debug("codex binary probe failed: %s", type(exc).__name__)
    try:
        from dodaios.live.login_helper import find_installed_helper

        if find_installed_helper():
            return True
    except (ImportError, OSError, RuntimeError) as exc:
        log.debug("codex login helper probe failed: %s", type(exc).__name__)
    return False


def _select_codex_snapshot(
    snaps: list[Any], expected_email: str, cli_account_id: str | None
) -> Any | None:
    chosen = (
        next((s for s in snaps if s.account.id == cli_account_id), None)
        if cli_account_id
        else None
    )
    if chosen is not None:
        return chosen
    return next(
        (s for s in snaps if normalize_email(s.email) == normalize_email(expected_email)),
        None,
    )


def _verify_codex_cli(expected_email: str, cli_account_id: str | None) -> VerificationResult:
    from dodaios import agent_accounts

    if "codex" not in agent_accounts.platforms():
        return VerificationResult(
            status="unsupported",
            capability_state="unavailable",
            capability_reason="codex_platform_unavailable",
            last_error="codex_platform_unavailable",
        )
    chosen = _select_codex_snapshot(
        agent_accounts.snapshots("codex"), expected_email, cli_account_id
    )
    if chosen is not None and chosen.mode == "expired":
        return VerificationResult(
            status="expired",
            verified_email=(chosen.email or "").strip() or None,
            capability_state="degraded",
            capability_reason=CAPABILITY_UNAUTHORIZED,
            last_error="expired",
        )
    if chosen is None or not chosen.connected:
        if not _codex_cli_installed():
            return VerificationResult(
                status="unsupported",
                capability_state="unavailable",
                capability_reason="cli_not_installed",
                last_error="cli_not_installed",
            )
        return VerificationResult(status="not_connected")
    actual = (chosen.email or "").strip()
    if actual and normalize_email(actual) != normalize_email(expected_email):
        return _mismatch_result(expected_email, actual, capability_state="degraded")
    if not actual:
        reason = (
            "api_key_no_account_email"
            if chosen.mode == "api_key"
            else "identity_email_unavailable"
        )
        return VerificationResult(
            status="connected_awaiting_verification",
            capability_state="verified",
            capability_reason=reason,
            last_error=reason,
        )
    return VerificationResult(
        status="verified",
        verified_email=actual,
        capability_state="verified",
    )


def _verify_google_cli(expected_email: str) -> VerificationResult:
    from dodaios.google_cli.auth_service import GoogleCliAuthService

    status = GoogleCliAuthService().status()
    if not status.installed:
        return VerificationResult(
            status="unsupported",
            capability_state="unavailable",
            capability_reason="cli_not_installed",
            last_error="cli_not_installed",
        )
    if not status.connected:
        return VerificationResult(status="not_connected")
    actual = (status.user_email or "").strip()
    if actual and normalize_email(actual) != normalize_email(expected_email):
        return _mismatch_result(expected_email, actual, capability_state="degraded")
    if not actual:
        reason = (
            "api_key_no_account_email"
            if status.mode == "api_key"
            else "identity_email_unavailable"
        )
        return VerificationResult(
            status="connected_awaiting_verification",
            capability_state="verified",
            capability_reason=reason,
            last_error=reason,
        )
    return VerificationResult(
        status="verified",
        verified_email=actual,
        capability_state="verified",
    )


async def _verify_cloudflare(
    tokens: Tokens | None,
    *,
    skip_network: bool = False,
) -> VerificationResult:
    if tokens is None:
        return VerificationResult(status="not_connected")
    if tokens.needs_reauth:
        return VerificationResult(
            status="expired",
            capability_state="degraded",
            capability_reason=CAPABILITY_UNAUTHORIZED,
            last_error=tokens.reauth_reason or "expired",
        )
    if skip_network:
        return VerificationResult(
            status="verified",
            verified_email=None,
            capability_state="verified",
            capability_reason="identity_check_not_supported",
        )
    spec = load_catalog().by_id("cloudflare")
    if spec is None:
        return VerificationResult(
            status="unsupported",
            capability_state="unavailable",
            capability_reason="catalog_missing",
            last_error="catalog_missing",
        )
    try:
        await verify_connection(spec, tokens)
    except ConnectionVerificationError as exc:
        log.info("cloudflare capability check failed: %s", exc.reason)
        if exc.rejected:
            return VerificationResult(
                status="expired",
                capability_state="degraded",
                capability_reason=exc.reason,
                last_error="provider_rejected",
            )
        return VerificationResult(
            status="connected_awaiting_verification",
            capability_state="degraded",
            capability_reason=exc.reason,
            last_error=exc.reason,
        )
    return VerificationResult(
        status="verified",
        verified_email=None,
        capability_state="verified",
        capability_reason="identity_check_not_supported",
    )


def _verify_chatgpt(current_status: ServiceStatus) -> VerificationResult:
    if current_status == "verified":
        return VerificationResult(
            status="verified",
            verified_email=None,
            capability_state="unverified",
            capability_reason="browser_session_manual_confirm",
        )
    if current_status in ("waiting_for_sign_in", "connected_awaiting_verification"):
        return VerificationResult(
            status="connected_awaiting_verification",
            verified_email=None,
            capability_state="unverified",
            capability_reason="browser_session_manual_confirm",
        )
    return VerificationResult(
        status="not_connected",
        capability_state="unverified",
        capability_reason="browser_session_manual_confirm",
    )


def _verify_custom(
    expected_email: str,
    service_id: str,
    store: TokenStore,
    custom_url: str | None,
    current_status: ServiceStatus,
) -> VerificationResult:
    tokens = store.load(service_id, account=expected_email)
    if tokens is not None:
        if tokens.needs_reauth:
            return VerificationResult(
                status="expired",
                capability_state="degraded",
                capability_reason=CAPABILITY_UNAUTHORIZED,
                last_error=tokens.reauth_reason or "expired",
            )
        return VerificationResult(
            status="verified",
            verified_email=None,
            capability_state="verified",
            capability_reason="identity_check_not_supported",
        )
    if current_status == "verified":
        return VerificationResult(
            status="verified",
            verified_email=None,
            capability_state="unverified",
            capability_reason="custom_connector_manual_confirm",
        )
    if custom_url:
        return VerificationResult(
            status="connected_awaiting_verification",
            capability_state="unverified",
            capability_reason="custom_connector_manual_confirm",
        )
    return VerificationResult(
        status="not_connected",
        capability_reason="custom_connector_not_configured",
    )


async def verify_account_service(
    expected_email: str,
    service_id: str,
    *,
    token_store: TokenStore | None = None,
    cli_account_id: str | None = None,
    custom_url: str | None = None,
    current_status: ServiceStatus = "not_connected",
    transport: httpx.AsyncBaseTransport | None = None,
    skip_network: bool = False,
) -> VerificationResult:
    """Verify connection & account identity for *(expected_email, service_id)*."""
    store = token_store or TokenStore()
    spec = SERVICE_SPEC_BY_ID.get(service_id)

    if service_id in _GOOGLE_EMAIL_PROBES:
        tokens = store.load(service_id, account=expected_email)
        if tokens is None:
            return VerificationResult(status="not_connected")
        return await _verify_google_plugin(
            expected_email, service_id, tokens, transport=transport
        )

    if service_id == "cloudflare":
        tokens = store.load("cloudflare", account=expected_email)
        return await _verify_cloudflare(tokens, skip_network=skip_network)

    if service_id == "codex":
        return await asyncio.to_thread(_verify_codex_cli, expected_email, cli_account_id)

    if service_id in ("antigravity", "gemini"):
        return await asyncio.to_thread(_verify_google_cli, expected_email)

    if service_id == "chatgpt":
        return _verify_chatgpt(current_status)

    if service_id == "custom" or service_id.startswith("custom:"):
        return _verify_custom(expected_email, service_id, store, custom_url, current_status)

    if spec is not None and not spec.supported:
        return VerificationResult(status="unsupported", last_error=spec.support_reason)

    return VerificationResult(status="unsupported", last_error="unknown_service")


__all__ = ["VerificationResult", "verify_account_service"]

"""DeviceFlowHandler — covers GitHub.

GitHub's OAuth Device Flow (RFC 8628). The user sees a short user-code
in the Jarvis dialog, opens `verification_uri` in their browser, types
the code, approves; meanwhile our backend polls `token_url` every
`interval` seconds until the auth server returns a token.

Why this for GitHub: it's the only GitHub flow that doesn't require a
client_secret in the binary AND supports refresh tokens. Same flow that
`gh auth login` uses.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

import httpx

from dodaios.core.branding import HTTP_USER_AGENT
from dodaios.marketplace.auth.base import (
    ERROR_DENIED,
    ERROR_PROVIDER_UNREACHABLE,
    ERROR_TIMEOUT,
    ERROR_UNKNOWN,
    AuthSession,
    ClientRegistrationRejected,
    FlowResult,
    sanitize_provider_error,
    session_id,
)
from dodaios.marketplace.token_store import Tokens

log = logging.getLogger(__name__)

_MIN_POLL_INTERVAL_SECONDS = 1
_MAX_POLL_INTERVAL_SECONDS = 60
_MIN_EXPIRES_IN_SECONDS = 60
_MAX_EXPIRES_IN_SECONDS = 3600


def _safe_https_url(raw: object) -> str | None:
    """Return a clean HTTPS URL without userinfo or control chars, or ``None``."""
    if not isinstance(raw, str):
        return None
    value = raw.strip()
    if not value or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value):
        return None
    try:
        parsed = urlsplit(value)
        _ = parsed.port
    except ValueError:
        log.debug("ignoring unparseable device-flow URL")
        return None
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
    ):
        return None
    return value


def _same_https_origin(first: str, second: str) -> bool:
    p1 = urlsplit(first)
    p2 = urlsplit(second)
    return (
        p1.scheme == p2.scheme
        and (p1.hostname or "").lower() == (p2.hostname or "").lower()
        and (p1.port or 443) == (p2.port or 443)
    )


def _clamp_int(raw: object, default: int, lo: int, hi: int) -> int:
    if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
        return default
    try:
        val = int(raw)
    except (TypeError, ValueError, OverflowError):
        log.debug("ignoring non-numeric device-flow timing field")
        return default
    return max(lo, min(hi, val))


@dataclass(frozen=True)
class DeviceFlowConfig:
    plugin_id: str
    device_url: str
    verify_url: str
    token_url: str
    client_id: str
    scopes: list[str]
    timeout_seconds: int = 10


@dataclass
class _PendingDeviceFlow:
    config: DeviceFlowConfig
    device_code: str
    interval: int
    expires_at: datetime
    cancelled: bool = False


_CLIENT_REJECTION_CODES = frozenset(
    {
        "device_flow_disabled",
        "incorrect_client_credentials",
        "invalid_client",
        "unauthorized_client",
    }
)


def _client_rejected(response: httpx.Response) -> bool:
    """True when the device-code endpoint refused the client id itself."""
    if response.status_code == 404:
        return True
    try:
        payload = response.json()
    except ValueError:
        # A non-JSON body is not a client verdict; the caller's status check
        # reports it as a generic provider failure.
        return False
    return isinstance(payload, dict) and payload.get("error") in _CLIENT_REJECTION_CODES


def _classify_device_error(exc: BaseException) -> str:
    """Map a device-flow failure to a dialog-grade error code."""
    msg = str(exc).lower()
    if "denied" in msg:
        return ERROR_DENIED
    if "expired" in msg or "too long" in msg:
        return ERROR_TIMEOUT
    if "unreachable" in msg or "network" in msg or "request failed" in msg:
        return ERROR_PROVIDER_UNREACHABLE
    return ERROR_UNKNOWN


class DeviceFlowHandler:
    """One handler per device-flow plugin (GitHub today)."""

    def __init__(self, config: DeviceFlowConfig) -> None:
        self.plugin_id = config.plugin_id
        self._config = config
        self._pending: dict[str, _PendingDeviceFlow] = {}

    # ------------------------------------------------------------------

    async def start(self, plugin_spec: object) -> AuthSession:
        device_url = _safe_https_url(self._config.device_url)
        if device_url is None:
            raise RuntimeError("device_code endpoint must be HTTPS")
        scope_str = " ".join(self._config.scopes)
        body = {"client_id": self._config.client_id}
        if scope_str:
            body["scope"] = scope_str
        timeout = httpx.Timeout(self._config.timeout_seconds)
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                r = await client.post(
                    device_url,
                    data=body,
                    headers={
                        "Accept": "application/json",
                        "User-Agent": HTTP_USER_AGENT,
                    },
                )
        except httpx.HTTPError as exc:
            raise RuntimeError(f"device_code request failed: {exc}") from exc
        if _client_rejected(r):
            # GitHub answers an unknown, deleted or suspended OAuth App with
            # 404 here, and one without device flow with device_flow_disabled.
            # Neither recovers on retry.
            raise ClientRegistrationRejected(
                f"device_code HTTP {r.status_code}: provider rejected the OAuth client"
            )
        if r.status_code != 200:
            raise RuntimeError(
                f"device_code HTTP {r.status_code}: {sanitize_provider_error(r.text)}"
            )
        try:
            payload = r.json()
        except ValueError as exc:
            raise RuntimeError("device_code response was not valid JSON") from exc
        if not isinstance(payload, dict):
            raise RuntimeError("device_code response was not a JSON object")
        device_code = payload.get("device_code")
        user_code = payload.get("user_code")
        if (
            not isinstance(device_code, str)
            or not device_code.strip()
            or not isinstance(user_code, str)
            or not user_code.strip()
        ):
            raise RuntimeError("device_code response missing required fields")

        verification_uri = _safe_https_url(payload.get("verification_uri")) or _safe_https_url(
            self._config.verify_url
        )
        if verification_uri is None:
            raise RuntimeError("device_code response has invalid verification_uri")
        raw_complete = _safe_https_url(payload.get("verification_uri_complete"))
        verification_uri_complete = (
            raw_complete
            if raw_complete is not None and _same_https_origin(raw_complete, verification_uri)
            else None
        )

        sid = session_id()
        interval = _clamp_int(
            payload.get("interval"), 5, _MIN_POLL_INTERVAL_SECONDS, _MAX_POLL_INTERVAL_SECONDS
        )
        expires_in = _clamp_int(
            payload.get("expires_in"), 900, _MIN_EXPIRES_IN_SECONDS, _MAX_EXPIRES_IN_SECONDS
        )
        expires_at = datetime.now(UTC) + timedelta(seconds=expires_in)
        self._pending[sid] = _PendingDeviceFlow(
            config=self._config,
            device_code=device_code,
            interval=interval,
            expires_at=expires_at,
        )
        return AuthSession(
            flow_id=sid,
            plugin_id=self.plugin_id,
            kind="device_flow",
            open_url=verification_uri_complete or verification_uri,
            user_code=user_code,
            verification_uri=verification_uri,
            verification_uri_complete=verification_uri_complete,
            expires_at_ms=int(expires_at.timestamp() * 1000),
            interval=interval,
        )

    # ------------------------------------------------------------------

    async def await_completion(self, session: AuthSession) -> FlowResult:
        pending = self._pending.get(session.flow_id)
        if pending is None:
            return FlowResult(tokens=None, error="unknown flow_id", error_code=ERROR_UNKNOWN)

        try:
            tokens = await self._poll(pending)
            return FlowResult(tokens=tokens, error=None)
        except RuntimeError as exc:
            return FlowResult(
                tokens=None,
                error=str(exc),
                error_code=_classify_device_error(exc),
            )
        finally:
            self._pending.pop(session.flow_id, None)

    async def cancel(self, session: AuthSession) -> None:
        """Flag the pending device flow as cancelled and drop it, so the
        polling loop below observes the flag on its next tick and stops
        instead of polling until expiry."""
        pending = self._pending.pop(session.flow_id, None)
        if pending is not None:
            pending.cancelled = True

    async def _poll(self, pending: _PendingDeviceFlow) -> Tokens:
        """Polls the token endpoint until success, denial, or expiry.

        GitHub's four error codes (per docs):
          - authorization_pending: keep polling
          - slow_down: increase interval by 5 seconds
          - expired_token: device_code is dead, user took too long
          - access_denied: user rejected, abort
        """
        interval = pending.interval
        timeout = httpx.Timeout(pending.config.timeout_seconds)

        while datetime.now(UTC) < pending.expires_at:
            await asyncio.sleep(interval)
            if pending.cancelled:
                raise RuntimeError("connect cancelled")
            try:
                async with httpx.AsyncClient(timeout=timeout) as client:
                    r = await client.post(
                        pending.config.token_url,
                        data={
                            "client_id": pending.config.client_id,
                            "device_code": pending.device_code,
                            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                        },
                        headers={
                            "Accept": "application/json",
                            "User-Agent": HTTP_USER_AGENT,
                        },
                    )
            except httpx.HTTPError as exc:
                log.warning("device-flow poll http error: %s", exc)
                continue  # network blip — retry next tick

            if r.status_code != 200:
                # GitHub returns 200 even on `authorization_pending`; a
                # non-200 means a real protocol error.
                raise RuntimeError(
                    f"token poll HTTP {r.status_code}: {sanitize_provider_error(r.text)}"
                )

            payload = r.json()
            err = payload.get("error")

            if err is None and "access_token" in payload:
                expires_in = payload.get("expires_in")
                expires_at = (
                    datetime.now(UTC) + timedelta(seconds=int(expires_in))
                    if expires_in is not None
                    else None
                )
                extra: dict[str, str] = {"client_id": pending.config.client_id}
                if "scope" in payload:
                    extra["scope"] = payload["scope"]
                if "token_type" in payload:
                    extra["token_type"] = payload["token_type"]
                return Tokens(
                    access=payload["access_token"],
                    refresh=payload.get("refresh_token"),
                    expires_at=expires_at,
                    extra=extra,
                )

            if err == "authorization_pending":
                continue
            if err == "slow_down":
                interval = min(interval + 5, _MAX_POLL_INTERVAL_SECONDS)
                continue
            if err == "expired_token":
                raise RuntimeError("device code expired — user took too long; please retry")
            if err == "access_denied":
                raise RuntimeError("user denied authorization")
            # Unknown error (payload redacted — it can echo secrets back).
            raise RuntimeError(
                f"unknown error from token endpoint: {sanitize_provider_error(str(err))}"
            )

        raise RuntimeError("device code expired locally before user approved")

    # ------------------------------------------------------------------

    async def refresh(self, current: Tokens) -> Tokens:
        if not current.refresh:
            raise RuntimeError("no refresh token stored")
        # GitHub device-flow refresh: same token endpoint, no client_secret
        # required (the killer feature of device flow).
        timeout = httpx.Timeout(self._config.timeout_seconds)
        # Refresh grants remain bound to their issuing client even when the
        # publisher registration or expert override changes afterwards.
        client_id = current.extra.get("client_id") or self._config.client_id
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                r = await client.post(
                    self._config.token_url,
                    data={
                        "client_id": client_id,
                        "grant_type": "refresh_token",
                        "refresh_token": current.refresh,
                    },
                    headers={
                        "Accept": "application/json",
                        "User-Agent": HTTP_USER_AGENT,
                    },
                )
        except httpx.HTTPError:
            raise RuntimeError("refresh request failed: provider unavailable") from None
        payload = r.json()
        if r.status_code != 200 or payload.get("error"):
            err = payload.get("error", f"HTTP {r.status_code}")
            if err == "invalid_grant" or err == "bad_refresh_token":
                raise RuntimeError("revoked")
            raise RuntimeError(f"refresh failed: {sanitize_provider_error(str(err))}")
        access = payload.get("access_token")
        if not access:
            raise RuntimeError("refresh response missing access_token")
        expires_in = payload.get("expires_in")
        expires_at = (
            datetime.now(UTC) + timedelta(seconds=int(expires_in))
            if expires_in is not None
            else None
        )
        return Tokens(
            access=access,
            refresh=payload.get("refresh_token") or current.refresh,
            expires_at=expires_at,
            extra={**current.extra, "client_id": client_id},
        )

    @staticmethod
    def auth_header(tokens: Tokens) -> dict[str, str]:
        return {"Authorization": f"Bearer {tokens.access}"}

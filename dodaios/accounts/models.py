"""Domain constants and metadata models for the 5-account setup & isolation layer.

Strictly secret-free: nothing in this package stores OAuth tokens, cookies,
passwords, or raw provider headers. Credentials stay inside OS keyring via
``dodaios.core.plugin_token_store.TokenStore`` or isolated CLI directories via
``dodaios.agent_accounts``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Final, Literal, cast

#: Exact 5 approved accounts for Stage 1 multi-account setup and isolation.
APPROVED_ACCOUNT_EMAILS: Final[tuple[str, ...]] = (
    "demovedu1345@gmail.com",
    "krishnarawal156@gmail.com",
    "rawal.mahesh3@gmail.com",
    "abhayrawal88033@gmail.com",
    "visuals.marketings@gmail.com",
)

ServiceStatus = Literal[
    "not_connected",
    "waiting_for_sign_in",
    "connected_awaiting_verification",
    "verified",
    "expired",
    "failed",
    "unsupported",
]

SERVICE_STATUSES: Final[tuple[ServiceStatus, ...]] = (
    "not_connected",
    "waiting_for_sign_in",
    "connected_awaiting_verification",
    "verified",
    "expired",
    "failed",
    "unsupported",
)

SERVICE_STATUS_LABELS: Final[dict[str, str]] = {
    "not_connected": "Not connected",
    "waiting_for_sign_in": "Waiting for sign-in",
    "connected_awaiting_verification": "Connected awaiting verification",
    "verified": "Verified",
    "expired": "Expired",
    "failed": "Failed",
    "unsupported": "Unsupported",
}

ConnectionMethod = Literal[
    "oauth_pkce_loopback",
    "hosted_mcp_oauth_dcr",
    "cli_isolated",
    "browser_session",
    "custom_connector",
    "unsupported",
]


@dataclass(frozen=True, slots=True)
class AccountServiceSpec:
    """Static definition of a per-account connectable service."""

    id: str
    label: str
    connection_method: ConnectionMethod
    connection_summary: str
    plugin_id: str | None = None
    cli_platform: str | None = None
    official_url: str | None = None
    supports_identity_check: bool = True
    supported: bool = True
    support_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "connection_method": self.connection_method,
            "connection_summary": self.connection_summary,
            "plugin_id": self.plugin_id,
            "cli_platform": self.cli_platform,
            "official_url": self.official_url,
            "supports_identity_check": self.supports_identity_check,
            "supported": self.supported,
            "support_reason": self.support_reason,
        }


ACCOUNT_SERVICES: Final[tuple[AccountServiceSpec, ...]] = (
    AccountServiceSpec(
        id="gmail",
        label="Gmail",
        connection_method="oauth_pkce_loopback",
        connection_summary=(
            "Official Google OAuth sign-in with loopback PKCE and email verification."
        ),
        plugin_id="gmail",
        official_url="https://mail.google.com",
    ),
    AccountServiceSpec(
        id="google_drive",
        label="Drive",
        connection_method="oauth_pkce_loopback",
        connection_summary="Official Google Drive OAuth sign-in with Drive user email check.",
        plugin_id="google_drive",
        official_url="https://drive.google.com",
    ),
    AccountServiceSpec(
        id="google_calendar",
        label="Calendar",
        connection_method="oauth_pkce_loopback",
        connection_summary="Official Google Calendar OAuth sign-in with primary calendar check.",
        plugin_id="google_calendar",
        official_url="https://calendar.google.com",
    ),
    AccountServiceSpec(
        id="youtube_studio",
        label="YouTube/Studio",
        connection_method="oauth_pkce_loopback",
        connection_summary="Official YouTube Studio OAuth sign-in with channel & account check.",
        plugin_id="youtube_studio",
        official_url="https://studio.youtube.com",
    ),
    AccountServiceSpec(
        id="gemini",
        label="Gemini",
        connection_method="cli_isolated",
        connection_summary=(
            "Google Gemini CLI / Google subscription status with account verification."
        ),
        cli_platform="antigravity",
        official_url="https://gemini.google.com",
    ),
    AccountServiceSpec(
        id="antigravity",
        label="Antigravity",
        connection_method="cli_isolated",
        connection_summary="Antigravity CLI session & Google account verification.",
        cli_platform="antigravity",
        official_url="https://antigravity.google",
    ),
    AccountServiceSpec(
        id="chatgpt",
        label="ChatGPT",
        connection_method="browser_session",
        connection_summary=(
            "Official ChatGPT web session in the bound Chrome profile (manual verification)."
        ),
        official_url="https://chatgpt.com",
        supports_identity_check=False,
        supported=True,
        support_reason=(
            "ChatGPT web has no public OAuth profile API; opens in the bound Chrome profile."
        ),
    ),
    AccountServiceSpec(
        id="codex",
        label="Codex",
        connection_method="cli_isolated",
        connection_summary="Isolated OpenAI Codex CLI subscription directory per account.",
        cli_platform="codex",
        official_url="https://chatgpt.com",
    ),
    AccountServiceSpec(
        id="cloudflare",
        label="Cloudflare",
        connection_method="hosted_mcp_oauth_dcr",
        connection_summary="Official Cloudflare Hosted MCP OAuth (Dynamic Client Registration).",
        plugin_id="cloudflare",
        official_url="https://dash.cloudflare.com",
        supports_identity_check=False,
    ),
    AccountServiceSpec(
        id="custom",
        label="Custom",
        connection_method="custom_connector",
        connection_summary=(
            "Custom MCP or REST connector bound to this account via the shared tool contract."
        ),
        supports_identity_check=False,
    ),
)

SERVICE_SPEC_BY_ID: Final[dict[str, AccountServiceSpec]] = {s.id: s for s in ACCOUNT_SERVICES}


def account_id_for_email(email: str) -> str:
    """Return a stable, URL-safe id for an approved email address."""
    norm = normalize_email(email)
    return re.sub(r"[^a-z0-9]+", "-", norm).strip("-")


def normalize_email(email: str | None) -> str:
    return str(email or "").strip().casefold()


APPROVED_EMAIL_BY_ID: Final[dict[str, str]] = {
    account_id_for_email(email): email for email in APPROVED_ACCOUNT_EMAILS
}


def resolve_approved_email(account_id_or_email: str | None) -> str | None:
    """Resolve an approved account id or email to its canonical email, or ``None``."""
    raw = str(account_id_or_email or "").strip()
    if not raw:
        return None
    norm = normalize_email(raw)
    if norm in APPROVED_ACCOUNT_EMAILS:
        return norm
    return APPROVED_EMAIL_BY_ID.get(raw.casefold())


def is_approved_email(email: str | None) -> bool:
    return normalize_email(email) in APPROVED_ACCOUNT_EMAILS


@dataclass
class AccountServiceState:
    """Persisted non-secret connection state for one (account, service) pair."""

    service_id: str
    label: str
    connection_method: str
    status: ServiceStatus = "not_connected"
    verified_email: str | None = None
    expected_email: str = ""
    identity_mismatch: bool = False
    mismatch_message: str | None = None
    capability_state: str | None = None
    capability_reason: str | None = None
    last_error: str | None = None
    last_checked_at: str | None = None
    flow_id: str | None = None
    custom_connector_id: str | None = None
    custom_url: str | None = None
    supported: bool = True
    support_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "service_id": self.service_id,
            "label": self.label,
            "status_label": SERVICE_STATUS_LABELS.get(self.status, self.status),
            "connection_method": self.connection_method,
            "status": self.status,
            "verified_email": self.verified_email,
            "expected_email": self.expected_email,
            "identity_mismatch": self.identity_mismatch,
            "mismatch_message": self.mismatch_message,
            "capability_state": self.capability_state,
            "capability_reason": self.capability_reason,
            "last_error": self.last_error,
            "last_checked_at": self.last_checked_at,
            "flow_id": self.flow_id,
            "custom_connector_id": self.custom_connector_id,
            "custom_url": self.custom_url,
            "supported": self.supported,
            "support_reason": self.support_reason,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any], *, expected_email: str = "") -> AccountServiceState:
        raw_status = str(data.get("status") or "not_connected")
        status: ServiceStatus = cast(
            ServiceStatus,
            raw_status if raw_status in SERVICE_STATUSES else "not_connected",
        )
        return cls(
            service_id=str(data.get("service_id") or ""),
            label=str(data.get("label") or data.get("service_id") or ""),
            connection_method=str(data.get("connection_method") or "custom_connector"),
            status=status,
            verified_email=data.get("verified_email") or None,
            expected_email=str(data.get("expected_email") or expected_email),
            identity_mismatch=bool(data.get("identity_mismatch", False)),
            mismatch_message=data.get("mismatch_message") or None,
            capability_state=data.get("capability_state") or None,
            capability_reason=data.get("capability_reason") or None,
            last_error=data.get("last_error") or None,
            last_checked_at=data.get("last_checked_at") or None,
            flow_id=data.get("flow_id") or None,
            custom_connector_id=data.get("custom_connector_id") or None,
            custom_url=data.get("custom_url") or None,
            supported=bool(data.get("supported", True)),
            support_reason=data.get("support_reason") or None,
        )


@dataclass
class ApprovedAccountRecord:
    """One approved user account with its bound Chrome profile, character, and services."""

    id: str
    email: str
    display_name: str
    selected: bool = False
    chrome_profile_dir: str | None = None
    chrome_profile_name: str | None = None
    character_id: str | None = None
    voice_bound: bool = False
    agent_account_ids: dict[str, str] = field(default_factory=dict)
    selected_services: list[str] = field(
        default_factory=lambda: ["gmail", "google_drive", "google_calendar"]
    )
    services: dict[str, AccountServiceState] = field(default_factory=dict)
    custom_services: list[dict[str, str]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "email": self.email,
            "display_name": self.display_name,
            "selected": self.selected,
            "chrome_profile_dir": self.chrome_profile_dir,
            "chrome_profile_name": self.chrome_profile_name,
            "character_id": self.character_id,
            "voice_bound": self.voice_bound,
            "agent_account_ids": dict(self.agent_account_ids),
            "selected_services": list(self.selected_services),
            "services": {k: v.to_dict() for k, v in self.services.items()},
            "custom_services": [dict(item) for item in self.custom_services],
        }

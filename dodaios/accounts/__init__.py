"""Approved 5-account setup, Chrome profile binding, verification, and isolation."""

from __future__ import annotations

from .connect import AccountConnectManager
from .models import (
    ACCOUNT_SERVICES,
    APPROVED_ACCOUNT_EMAILS,
    APPROVED_EMAIL_BY_ID,
    SERVICE_SPEC_BY_ID,
    SERVICE_STATUS_LABELS,
    SERVICE_STATUSES,
    AccountServiceSpec,
    AccountServiceState,
    ApprovedAccountRecord,
    ServiceStatus,
    account_id_for_email,
    is_approved_email,
    normalize_email,
    resolve_approved_email,
)
from .registry import (
    AccountRegistry,
    AgentAccountContext,
    ChatAccountContext,
    VoiceAccountContext,
    remember_session_account,
    session_account_for,
    voice_account_snapshot,
)
from .verifier import VerificationResult, verify_account_service

__all__ = [
    "ACCOUNT_SERVICES",
    "APPROVED_ACCOUNT_EMAILS",
    "APPROVED_EMAIL_BY_ID",
    "SERVICE_SPEC_BY_ID",
    "SERVICE_STATUSES",
    "SERVICE_STATUS_LABELS",
    "AccountConnectManager",
    "AccountRegistry",
    "AccountServiceSpec",
    "AccountServiceState",
    "AgentAccountContext",
    "ApprovedAccountRecord",
    "ChatAccountContext",
    "ServiceStatus",
    "VerificationResult",
    "VoiceAccountContext",
    "account_id_for_email",
    "is_approved_email",
    "normalize_email",
    "remember_session_account",
    "resolve_approved_email",
    "session_account_for",
    "verify_account_service",
    "voice_account_snapshot",
]

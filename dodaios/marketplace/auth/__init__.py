"""Auth handlers for the redirect-based connect flow."""

from dodaios.marketplace.auth.base import (
    ERROR_CLIENT_REJECTED,
    ERROR_DENIED,
    ERROR_MISCONFIGURED,
    ERROR_PORT_IN_USE,
    ERROR_PROVIDER_UNREACHABLE,
    ERROR_TIMEOUT,
    ERROR_UNKNOWN,
    AuthHandler,
    AuthSession,
    ClientRegistrationRejected,
    FlowRegistry,
    FlowResult,
    SessionKind,
    get_registry,
    now_ms,
    pkce_pair,
    random_state,
    record_refresh_expiry,
    refresh_expires_at,
    sanitize_provider_error,
    session_id,
)
from dodaios.marketplace.auth.oauth_dcr import DcrConfig, HostedMcpDcrHandler
from dodaios.marketplace.auth.oauth_device import (
    DeviceFlowConfig,
    DeviceFlowHandler,
)
from dodaios.marketplace.auth.oauth_pkce_loopback import (
    PkceLoopbackConfig,
    PkceLoopbackHandler,
)

__all__ = [
    "AuthHandler",
    "AuthSession",
    "ClientRegistrationRejected",
    "DcrConfig",
    "DeviceFlowConfig",
    "DeviceFlowHandler",
    "ERROR_CLIENT_REJECTED",
    "ERROR_DENIED",
    "ERROR_MISCONFIGURED",
    "ERROR_PORT_IN_USE",
    "ERROR_PROVIDER_UNREACHABLE",
    "ERROR_TIMEOUT",
    "ERROR_UNKNOWN",
    "FlowRegistry",
    "FlowResult",
    "HostedMcpDcrHandler",
    "PkceLoopbackConfig",
    "PkceLoopbackHandler",
    "SessionKind",
    "get_registry",
    "now_ms",
    "pkce_pair",
    "random_state",
    "record_refresh_expiry",
    "refresh_expires_at",
    "sanitize_provider_error",
    "session_id",
]

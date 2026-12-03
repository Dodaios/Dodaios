"""Official Google client entitlement probe for Gemini Live subscriptions."""
from __future__ import annotations

from dodaios.core.google_access import (
    PROVIDER,
    Access,
    access_mode,
    client_path,
    subscription_selected,
)

__all__ = [
    "Access",
    "PROVIDER",
    "access_mode",
    "check_subscription",
    "client_path",
    "subscription_selected",
]


async def check_subscription() -> str:
    """Ask the official client's plan reporter without starting voice or inference."""
    from dodaios.live.antigravity_handoff import run_voice_client
    from dodaios.terminal.pty_manager import PtyManager

    executable = client_path()
    if not executable:
        return "missing_cli"
    result = "unavailable"

    async def report(state: str) -> None:
        nonlocal result
        result = state

    await run_voice_client(PtyManager(), executable, report, check_only=True)
    return result

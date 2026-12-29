"""The ways a provider can be paid that work right now, for the model pickers.

Claude is one catalog row a person can pay two ways: a saved Anthropic API key,
or their Claude plan through Claude Code. The picker offers exactly the ways
listed here and stores the choice as a reserved ``account_id``
(``catalog.ACCESS_ACCOUNTS``).
"""

from __future__ import annotations

import os

_CLAUDE = "claude-api"
#: A Claude subscription (OAuth) token, never an Anthropic API key.
_CLAUDE_LOGIN_PREFIX = "sk-ant-oat"


def _claude_key_saved() -> bool:
    from dodaios.core.config import get_jarvis_agent_secret, resolve_provider_endpoint

    saved = resolve_provider_endpoint(
        _CLAUDE, vendor_default_base_url="https://api.anthropic.com"
    ).credential
    key = (get_jarvis_agent_secret(_CLAUDE) or saved or "").strip()
    # A subscription login saved in the key slot is refused by the API as a key.
    return bool(key) and not key.startswith(_CLAUDE_LOGIN_PREFIX)


def _claude_plan_signed_in() -> bool:
    """Whether Claude Code is signed in to a plan; only ``claude auth status`` is asked."""
    from dodaios import agent_accounts
    from dodaios.claude_auth import (
        cli_login_env,
        is_subscription_login,
        native_subscription_login,
    )

    account = agent_accounts.active_account("claude")
    # An API key in this app's own environment must not pass for the plan.
    base = {k: v for k, v in os.environ.items() if not k.upper().startswith("ANTHROPIC_")}
    env = agent_accounts.spawn_env("claude", account.id, base=base)
    binary, login = native_subscription_login(cli_login_env(env))
    return binary is not None and is_subscription_login(login)


def access_choices() -> dict[str, list[str]]:
    """Per two-way provider, ``"api"`` and/or ``"subscription"``. Blocking
    (keyring, one short ``claude auth status``)."""
    ways = []
    if _claude_key_saved():
        ways.append("api")
    if _claude_plan_signed_in():
        ways.append("subscription")
    return {_CLAUDE: ways} if ways else {}

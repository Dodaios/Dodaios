"""Bridge a Telegram marketplace connect into the existing TelegramChannel.

"Connecting Telegram" is not an MCP tool — it enables the in-repo bidirectional
channel (``dodaios/channels/telegram.py``). We mirror the validated bot token
into the canonical ``telegram_bot_token`` secret and flip
``[integrations.telegram].enabled`` so the channel boots. Disconnecting reverses
both. The numeric owner ID is stored through the local config writer.
"""

from __future__ import annotations

import logging

from dodaios.core.config import delete_secret, set_secret
from dodaios.core.credential_file import unreadable_copy

log = logging.getLogger(__name__)

_SECRET_KEY = "telegram_bot_token"  # noqa: S105 — keyring entry name, not a secret


def _set_telegram_enabled(on: bool) -> None:
    from dodaios.core.config_writer import set_telegram_enabled

    set_telegram_enabled(on)


def _set_telegram_owner_id(user_id: int) -> None:
    from dodaios.core.config_writer import set_telegram_owner_id

    set_telegram_owner_id(user_id)


def on_telegram_connected(token: str, allowed_user_id: int | None = None) -> None:
    """Store the bot token + enable the channel. Raises on a secret-store error.

    The optional ID from the Marketplace owner field becomes the sole local
    owner. If absent, an already configured owner or environment value is needed.
    """
    from dodaios.channels.telegram_access import valid_owner_id

    if allowed_user_id is not None and not valid_owner_id(allowed_user_id):
        raise ValueError("Telegram owner user ID must be a positive numeric ID")
    if not set_secret(_SECRET_KEY, token):
        raise RuntimeError("could not store telegram_bot_token in the credential store")
    # Write the owner before enabling so a failed write cannot open the channel.
    if allowed_user_id is not None:
        _set_telegram_owner_id(allowed_user_id)
    _set_telegram_enabled(True)
    log.info("telegram connected via marketplace — channel enabled")


def on_telegram_disconnected() -> None:
    """Disable the channel + clear the bot token. Raises when the token cannot be removed."""
    _set_telegram_enabled(False)
    if delete_secret(_SECRET_KEY) is False and unreadable_copy(_SECRET_KEY) is None:
        raise RuntimeError("could not remove telegram_bot_token from the credential store")
    log.info("telegram disconnected via marketplace — channel disabled")

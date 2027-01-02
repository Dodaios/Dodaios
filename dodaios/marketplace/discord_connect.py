"""Bridge a Discord marketplace connect into the existing DiscordChannel.

"Connecting Discord" is not an MCP tool — it enables the in-repo bidirectional
channel (``dodaios/channels/discord.py``), exactly like Telegram. We mirror the
validated bot token into the canonical ``discord_bot_token`` secret and flip
``[integrations.discord].enabled`` so the channel boots. An explicit owner user
id locks the allowlist and turns trust-on-first-DM off. Disconnecting reverses
the secret + enable flag. This reuses the channel's allowlist + voice-scrub
conventions instead of running a separate Node MCP server.
"""

from __future__ import annotations

import logging

from dodaios.core.config import delete_secret, set_secret
from dodaios.core.credential_file import unreadable_copy

log = logging.getLogger(__name__)

_SECRET_KEY = "discord_bot_token"  # noqa: S105 — keyring entry name, not a secret


def _set_discord_enabled(on: bool) -> None:
    from dodaios.core.config_writer import set_discord_enabled

    set_discord_enabled(on)


def _lock_discord_to_owner(user_id: int) -> None:
    from dodaios.core.config_writer import lock_channel_to_owner

    lock_channel_to_owner("discord", user_id)


def on_discord_connected(token: str, allowed_user_id: int | None = None) -> None:
    """Store the bot token + enable the channel. Raises on a secret-store error.

    When ``allowed_user_id`` is given, lock the bot to that owner: the id replaces
    the allowlist (an earlier owner, whoever paired before) and trust-on-first-DM
    goes off, so nobody else can command it.
    """
    # Owner-lock first, in one write: neither a failed step nor a crash puts the
    # new bot on a channel that whoever writes first can claim.
    if allowed_user_id is not None:
        _lock_discord_to_owner(int(allowed_user_id))
    if not set_secret(_SECRET_KEY, token):
        raise RuntimeError("could not store discord_bot_token in the credential store")
    _set_discord_enabled(True)
    log.info("discord connected via marketplace — channel enabled")


def on_discord_disconnected() -> None:
    """Disable the channel + clear the bot token. Raises when the token cannot be removed."""
    _set_discord_enabled(False)
    if delete_secret(_SECRET_KEY) is False and unreadable_copy(_SECRET_KEY) is None:
        raise RuntimeError("could not remove discord_bot_token from the credential store")
    log.info("discord disconnected via marketplace — channel disabled")

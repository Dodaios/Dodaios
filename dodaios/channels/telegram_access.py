"""Single owner identity gate for Telegram inbound updates and approvals."""

from __future__ import annotations

import os
import re
from typing import Any

OWNER_ID_ENV = "DODAIOS_TELEGRAM_OWNER_ID"


def valid_owner_id(value: object) -> bool:
    """A Telegram user ID as the owner field accepts it: a positive int, 16 digits max."""
    return type(value) is int and 0 < value and len(str(value)) <= 16


def owner_user_id(config: Any = None) -> int | None:
    """Return the owner ID; an explicitly set environment value takes priority."""
    value = os.environ.get(OWNER_ID_ENV)
    if value is None:
        value = getattr(config, "owner_user_id", "")
    if not isinstance(value, str):
        return None
    if len(value) > 16 or not re.fullmatch(r"[1-9][0-9]*", value):
        return None
    return int(value)


def is_owner_private(user: Any, chat: Any, config: Any = None) -> bool:
    """Accept only the configured Telegram user in a private conversation."""
    owner = owner_user_id(config)
    if owner is None or user is None or chat is None:
        return False
    user_id = getattr(user, "id", None)
    chat_id = getattr(chat, "id", None)
    return (
        type(user_id) is int
        and user_id == owner
        and getattr(chat, "type", None) == "private"
        and type(chat_id) is int
        and chat_id == owner
    )

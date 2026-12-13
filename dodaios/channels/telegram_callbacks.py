"""Short-token store and prefix callback router for Telegram inline keyboards.

Telegram Bot API limits ``callback_data`` to 64 UTF-8 bytes. Full session IDs,
pending-resume UUIDs, and provider/model slugs routinely exceed that cap. This
module maps compact 8-character tokens to in-memory payloads and dispatches
``apr:``, ``lim:``, and ``q:`` callback queries through one owner-checked
entrypoint.
"""

from __future__ import annotations

import logging
import secrets
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Final

log = logging.getLogger(__name__)

#: Telegram Bot API hard limit for callback_data in UTF-8 bytes.
MAX_CALLBACK_BYTES: Final[int] = 64
#: Default TTL for short callback tokens (24 hours).
TOKEN_TTL_S: Final[float] = 24 * 3600.0
#: Maximum live tokens kept in memory before oldest entries are evicted.
MAX_TOKENS: Final[int] = 2048

#: One inline keyboard button: ``(label, callback_data)``.
Button = tuple[str, str]
#: Inline keyboard grid: rows of buttons.
ButtonGrid = list[list[Button]]


@dataclass(slots=True)
class CallbackOutcome:
    """Result of handling one Telegram callback query."""

    handled: bool = False
    #: Short toast shown via ``query.answer(toast)``.
    toast: str = ""
    #: Replacement message text when the message should be edited.
    edit_text: str | None = None
    #: Replacement inline keyboard when ``edit_text`` is set (``None`` drops buttons).
    edit_buttons: ButtonGrid | None = None
    #: Whether ``edit_text`` should be rendered with ``telegram_html``.
    edit_html: bool = True
    #: Legacy approval behaviour: append ``toast`` to original message and drop buttons.
    keep_original_append: bool = False


PrefixHandler = Callable[[str, int | None], Awaitable[CallbackOutcome]]


class ShortTokenStore:
    """Bounded TTL map from 8-char hex tokens to arbitrary callback context."""

    def __init__(
        self,
        *,
        ttl_s: float = TOKEN_TTL_S,
        max_entries: int = MAX_TOKENS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ttl_s = ttl_s
        self._max_entries = max_entries
        self._clock = clock
        self._entries: dict[str, tuple[float, dict[str, Any]]] = {}

    def issue(self, payload: dict[str, Any]) -> str:
        """Store ``payload`` and return a fresh 8-char hex token."""
        self._gc()
        token = secrets.token_hex(4)
        while token in self._entries:
            token = secrets.token_hex(4)
        self._entries[token] = (self._clock() + self._ttl_s, dict(payload))
        self._trim()
        return token

    def get(self, token: str) -> dict[str, Any] | None:
        """Return the payload for ``token``, or ``None`` if unknown or expired."""
        entry = self._entries.get(token)
        if entry is None:
            return None
        expires_at, payload = entry
        if self._clock() > expires_at:
            self._entries.pop(token, None)
            return None
        return payload

    def update(self, token: str, **fields: Any) -> bool:
        """Update fields in-place on an active token; False if missing/expired."""
        payload = self.get(token)
        if payload is None:
            return False
        payload.update(fields)
        return True

    def drop(self, token: str) -> None:
        """Remove a token once its interaction is settled."""
        self._entries.pop(token, None)

    def _gc(self) -> None:
        now = self._clock()
        expired = [k for k, (exp, _) in self._entries.items() if exp < now]
        for k in expired:
            self._entries.pop(k, None)

    def _trim(self) -> None:
        while len(self._entries) > self._max_entries:
            oldest = next(iter(self._entries))
            self._entries.pop(oldest, None)

    def __len__(self) -> int:
        self._gc()
        return len(self._entries)


def safe_callback_data(prefix: str, token: str, action: str) -> str:
    """Build ``<prefix><token>:<action>`` and verify it fits Telegram's 64-byte cap."""
    data = f"{prefix}{token}:{action}"
    if len(data.encode("utf-8")) > MAX_CALLBACK_BYTES:
        raise ValueError(f"Telegram callback_data exceeds {MAX_CALLBACK_BYTES} bytes: {data!r}")
    return data


class TelegramCallbackRouter:
    """Routes ``apr:``, ``lim:``, and ``q:`` callback queries to registered handlers."""

    def __init__(self, *, tokens: ShortTokenStore | None = None) -> None:
        self.tokens = tokens or ShortTokenStore()
        self._handlers: dict[str, PrefixHandler] = {}

    def register(self, prefix: str, handler: PrefixHandler) -> None:
        """Register an async handler for callback data starting with ``prefix``."""
        self._handlers[prefix] = handler

    async def dispatch(self, data: str, from_user: int | None) -> CallbackOutcome:
        """Dispatch ``data`` to the matching prefix handler."""
        raw = str(data or "")
        for prefix, handler in self._handlers.items():
            if raw.startswith(prefix):
                try:
                    return await handler(raw, from_user)
                except Exception as exc:  # noqa: BLE001 — isolated per handler
                    log.warning("Telegram callback handler %r failed: %s", prefix, exc)
                    return CallbackOutcome(handled=True, toast="")
        return CallbackOutcome(handled=False)


__all__ = [
    "Button",
    "ButtonGrid",
    "CallbackOutcome",
    "MAX_CALLBACK_BYTES",
    "PrefixHandler",
    "ShortTokenStore",
    "TOKEN_TTL_S",
    "TelegramCallbackRouter",
    "safe_callback_data",
]

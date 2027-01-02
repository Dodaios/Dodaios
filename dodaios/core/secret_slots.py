"""Every name a credential is stored under that is fixed, and the shape of a computed one.

``set_secret(key, value)`` files a credential under ``key`` in the OS
credential store. A credential store cannot be listed portably, so anything
that has to visit every stored credential (the one-time copy to a renamed
service, the uninstaller) needs the names:

* ``KNOWN_SECRET_KEYS`` -- the fixed names, spelled as literals or module
  constants at the place that saves them (here).
* The modules that compute a name at runtime (from a table, a catalog, or a
  record the user created) and how to list the ones that exist right now are in
  ``dodaios.setup.secret_slot_sources``, which reads the packages above core.

``tests/unit/setup/test_secret_slots_coverage.py`` reads every ``set_secret``
and ``set_password`` call in the package: a fixed name must be listed here, and
a computed one must come from a module in ``DYNAMIC_SLOT_SOURCES``. A name
that cannot be listed is still safe: ``dodaios.core.config.get_secret`` reads
the legacy service whenever the current one has nothing for a slot, so the
listing is an optimisation for the copy and a completeness aid for the
uninstaller, never the thing that keeps a credential reachable.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass

# The fixed names: each is saved (or read) under exactly this spelling.
KNOWN_SECRET_KEYS: frozenset[str] = frozenset(
    {
        # dodaios.core.control_key.KEYRING_SLOT
        "jarvis_control_api_key",
        # dodaios.admin.client.ADMIN_HMAC_KEY
        "jarvis_admin_hmac",
        # dodaios.channels.telegram, dodaios.marketplace.telegram_connect
        "telegram_bot_token",
        # dodaios.marketplace.discord_connect
        "discord_bot_token",
        # dodaios.channels.slack, dodaios.ui.web.slack_channel_routes
        "slack_bot_token",
        "slack_app_token",
        # dodaios.friends.identity.PRIVKEY_SECRET_KEY
        "socials_node_privkey",
        # dodaios.computers.identity.PRIVATE_KEY_SECRET
        "computers_ssh_private_key",
        # dodaios.mobile.webpush.VAPID_PRIVATE_KEY_SECRET
        "mobile_vapid_private_key",
        # dodaios.ui.web.telephony_routes
        "twilio_auth_token",
        # dodaios.core.config (team proxy credential)
        "team_proxy_token",
        # Read by name in provider adapters; saved through the wizard table.
        "cartesia_api_key",
        "codex_openai_api_key",
        "huggingface",
        "inworld_api_key",
        "openai_api_key",
        "zai_api_key",
    }
)


@dataclass(frozen=True)
class SlotSource:
    """A module that computes credential names at runtime."""

    # What the names look like, for a reader of this table.
    shape: str
    # Lists the names that exist right now, or ``None`` when that needs work
    # this module should not do (a database query, a network call).
    lister: Callable[[], Iterable[str]] | None = None


__all__ = ["KNOWN_SECRET_KEYS", "SlotSource"]

"""The credential names that are computed at runtime, and how to list the ones that exist now.

``dodaios.core.secret_slots`` holds the fixed names. This module holds
``DYNAMIC_SLOT_SOURCES`` -- every module that computes a name at runtime (from a
table, a catalog, or a record the user created), with what the names look like
and, where it is cheap and side-effect free, how to list the ones that exist
right now -- and the two functions that join both lists. It sits in
``dodaios.setup`` because the listers read the wizard table and the feature
packages that own the other names; ``dodaios.core`` takes the names as an
argument (``identity_credentials.migrate_credentials``).

Importing this module imports nothing else from the package; each lister
imports its source lazily and only when called.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Any

from dodaios.core.secret_slots import KNOWN_SECRET_KEYS, SlotSource

log = logging.getLogger(__name__)


def _wizard_keys() -> Iterable[str]:
    from dodaios.setup.wizard import SECRETS

    return (spec.key for spec in SECRETS)


def _provider_candidate_keys() -> Iterable[str]:
    from dodaios.core.config import PROVIDER_SECRET_CANDIDATES

    return (key for pairs in PROVIDER_SECRET_CANDIDATES.values() for key, _env in pairs)


def _cloud_provider_keys() -> Iterable[str]:
    from dodaios.computers.cloud import PROVIDERS

    return (spec.keyring_slot for spec in PROVIDERS.values())


def _computer_keys() -> Iterable[str]:
    from dodaios.computers.service import (
        _passphrase_slot,
        _password_slot,
        _private_key_slot,
    )
    from dodaios.computers.store import ComputerStore

    for computer in ComputerStore().all():
        yield _password_slot(computer.id)
        yield _private_key_slot(computer.id)
        yield _passphrase_slot(computer.id)


def _paired_server_keys() -> Iterable[str]:
    from dodaios.computers.pairing import _slot, get_pairing

    return (_slot(server.id) for server in get_pairing().servers())


def _cli_keys() -> Iterable[str]:
    from dodaios.clis.catalog import load_catalog

    return (key for spec in load_catalog().values() for key in spec.auth.secret_keys)


def _mcp_keys() -> Iterable[str]:
    from dodaios.mcp.registry import MCPRegistry

    registry = MCPRegistry()
    registry.load_from_mcp_json()
    return (key for spec in registry.all_specs() for key in spec.required_auth)


def _oauth_families() -> set[str]:
    from dodaios.marketplace.catalog_data import load_catalog
    from dodaios.marketplace.publisher_clients import (
        SHIPPED_PUBLIC_CLIENT_IDS,
        SHIPPED_TOKEN_BROKERS,
    )

    families = set(SHIPPED_PUBLIC_CLIENT_IDS) | set(SHIPPED_TOKEN_BROKERS)
    families.update(
        plugin.oauth_client_family
        for plugin in load_catalog().plugins
        if plugin.oauth_client_family
    )
    return families


def _oauth_client_keys() -> Iterable[str]:
    from dodaios.marketplace.publisher_clients import (
        publisher_secret_names,
        publisher_secret_names_secret,
    )

    for family in sorted(_oauth_families()):
        yield f"{family}_oauth_client_id"
        yield f"{family}_oauth_client_secret"
        yield publisher_secret_names(family)[0]
        yield publisher_secret_names_secret(family)[0]


def _plugin_token_keys() -> Iterable[str]:
    from dodaios.core.plugin_token_store import _keyring_key
    from dodaios.marketplace.catalog_data import load_catalog

    # The head entry of each plugin's token blob. A long blob continues in
    # chunk entries named after the head; those are read through the legacy
    # fallback until the plugin saves its tokens again.
    for plugin in load_catalog().plugins:
        try:
            yield _keyring_key(plugin.id)
        except ValueError:
            # The token store refuses this id, so nothing can be stored under it.
            log.debug("catalog plugin id %r has no token slot", plugin.id)


def _data_root() -> Path:
    from dodaios.core.config import load_config

    return Path(load_config().memory.data_dir)


def _agent_credential_keys() -> Iterable[str]:
    from dodaios.society.credentials import CredentialVault

    root = _data_root() / "credentials"
    vault: Any = CredentialVault(root)  # its own ``list`` hides the built-in one from mypy
    for index in root.glob("*.json"):
        agent = index.stem
        for row in vault.list(agent):
            yield vault._slot(agent, row.env)
        for login in vault.list_logins(agent):
            yield vault._login_slot(agent, login.key, "username")
            yield vault._login_slot(agent, login.key, "password")


def _routine_keys() -> Iterable[str]:
    import sqlite3
    from contextlib import closing

    from dodaios.tasks import source_credentials, webhook_auth

    path = _data_root() / "jarvis.db"
    if not path.is_file():
        return
    with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as db:
        rows = db.execute("SELECT id, created_at_ns FROM tasks").fetchall()
    for task_id, created in rows:
        row = {"id": task_id, "created_at_ns": created}
        yield webhook_auth._slot(row)
        for name in source_credentials.FIELDS:
            yield source_credentials.slot(row, name)


_SOURCES: dict[str, SlotSource] = {
    "dodaios.core.config": SlotSource(
        "provider slots of PROVIDER_SECRET_CANDIDATES", _provider_candidate_keys
    ),
    "dodaios.setup.wizard": SlotSource("the keys of the SECRETS table", _wizard_keys),
    "dodaios.ui.web.control_routes": SlotSource(
        "a key of the wizard SECRETS table (ALLOWED_SECRET_KEYS)", _wizard_keys
    ),
    "dodaios.ui.web.provider_routes": SlotSource(
        "a key of the wizard SECRETS table, or its provider family's slot", _wizard_keys
    ),
    "dodaios.computers.cloud": SlotSource(
        "<provider>_api_token from the PROVIDERS table", _cloud_provider_keys
    ),
    "dodaios.computers.service": SlotSource(
        "computer_password_<id>, computer_private_key_<id>, computer_key_passphrase_<id>",
        _computer_keys,
    ),
    "dodaios.computers.pairing": SlotSource("paired_server_<id>", _paired_server_keys),
    "dodaios.clis.auth": SlotSource(
        "auth.secret_keys of a CLI catalog entry", _cli_keys
    ),
    "dodaios.cli_ctl.config": SlotSource(
        "cli_login_control_key.<folder hash>.<scheme>.<host>.<port>"
    ),
    "dodaios.ui.web.mcp_routes": SlotSource(
        "required_auth of an MCP server spec", _mcp_keys
    ),
    "dodaios.marketplace.publisher_clients": SlotSource(
        "<family>_oauth_client_id/_secret, publisher_<family>_oauth_client_id/_secret",
        _oauth_client_keys,
    ),
    "dodaios.core.plugin_token_store": SlotSource(
        "plugin_<id>_tokens, plus chunk entries <head>__<n> / <head>__b<bank>_<n>",
        _plugin_token_keys,
    ),
    "dodaios.society.credentials": SlotSource(
        "society_credential.<agent>.<ENV_NAME>, and two slots per website login",
        _agent_credential_keys,
    ),
    "dodaios.tasks.source_credentials": SlotSource(
        "routine_source_<id>_<created_at_ns>_<field>", _routine_keys
    ),
    "dodaios.tasks.webhook_auth": SlotSource("routine_webhook_<id>_<created_at_ns>"),
    "dodaios.ui.web.routine_hooks_routes": SlotSource(
        "routine_webhook_<id>_<created_at_ns> (dodaios.tasks.webhook_auth)"
    ),
}

#: Module name -> how it names credentials at runtime.
DYNAMIC_SLOT_SOURCES: Mapping[str, SlotSource] = MappingProxyType(_SOURCES)


def dynamic_secret_keys() -> frozenset[str]:
    """The computed names that exist right now, from every source that can list them.

    A source that fails (a store that does not exist yet, a catalog that does
    not parse) is logged and skipped: the others still count.
    """
    found: set[str] = set()
    for module, source in DYNAMIC_SLOT_SOURCES.items():
        if source.lister is None:
            continue
        try:
            found.update(key for key in source.lister() if key)
        except Exception as exc:  # noqa: BLE001 — one unlistable source must not hide the rest
            log.info("credential names of %s not listed (%s)", module, type(exc).__name__)
    return frozenset(found)


def all_secret_keys() -> frozenset[str]:
    """Every credential name that can be known without the store listing itself."""
    return KNOWN_SECRET_KEYS | dynamic_secret_keys()


__all__ = [
    "DYNAMIC_SLOT_SOURCES",
    "all_secret_keys",
    "dynamic_secret_keys",
]

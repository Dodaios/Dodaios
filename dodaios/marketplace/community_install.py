"""Persist community plugin installs into the user's ``data/`` catalog.

"Install" was always designed to be a file write (public-marketplace-analysis
§1): the catalog loader keeps override entries the seed does not know, so a
community plugin becomes a first-class store card by appending its converted
`PluginSpec` to ``data/plugin_catalog.json``. Uninstall removes exactly that
entry — seed plugins are structurally out of reach here because the loader
re-adds them from the package on every merge.

Writes are atomic (tmp + replace) and go through one place, under one lock:
an install reads the credential store first and therefore runs in a worker
thread, so two of them can overlap.
"""

from __future__ import annotations

import json
import logging
import re
import threading
from functools import lru_cache
from pathlib import Path
from typing import Any

from dodaios.core.credential_file import refused_file
from dodaios.core.plugin_token_store import StoreRefused, UnverifiedDeletion, keyring_holds
from dodaios.marketplace import catalog_data
from dodaios.marketplace.catalog import PluginSpec
from dodaios.marketplace.token_store import TokenStore

logger = logging.getLogger(__name__)

#: Held from reading the override catalog to writing it back.
_WRITE_LOCK = threading.Lock()


@lru_cache(maxsize=1)
def seed_plugin_ids() -> frozenset[str]:
    """Ids shipped in the package seed — reserved against community installs."""
    try:
        raw = json.loads(catalog_data._PACKAGE_SEED_PATH.read_text(encoding="utf-8-sig"))
        return frozenset(
            str(plugin["id"])
            for plugin in raw.get("plugins", [])
            if isinstance(plugin, dict) and plugin.get("id")
        )
    except (OSError, ValueError):
        # An unreadable seed already degrades catalog loading; the guard then
        # fails open and the loader's own validation still applies.
        logger.warning("seed catalog unreadable — reserved-id guard is empty")
        return frozenset()


def _read_override() -> dict[str, Any]:
    """The user's override document, or a fresh skeleton matching the seed."""
    try:
        raw = json.loads(catalog_data._DEFAULT_CATALOG_PATH.read_text(encoding="utf-8-sig"))
        if isinstance(raw, dict) and isinstance(raw.get("plugins"), list):
            return raw
        logger.warning("plugin catalog override has no plugins list — rebuilding")
    except FileNotFoundError:
        pass  # no override file yet — a fresh skeleton is built below
    except (OSError, ValueError) as exc:
        # Never silently discard a user's catalog: an unreadable override is
        # surfaced to the caller instead of being overwritten with a skeleton.
        raise RuntimeError(
            f"data/plugin_catalog.json exists but cannot be parsed ({exc}); "
            "fix or remove it before installing community plugins"
        ) from exc
    version, schema_version = 1, "2026-05-09"
    try:
        seed = json.loads(catalog_data._PACKAGE_SEED_PATH.read_text(encoding="utf-8-sig"))
        version = int(seed.get("version", version))
        schema_version = str(seed.get("schema_version", schema_version))
    except (OSError, ValueError):
        logger.warning("seed catalog unreadable — using skeleton catalog header")
    return {"version": version, "schema_version": schema_version, "plugins": []}


def _write_override(document: dict[str, Any]) -> None:
    catalog_data._DEFAULT_CATALOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = catalog_data._DEFAULT_CATALOG_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(catalog_data._DEFAULT_CATALOG_PATH)
    catalog_data.clear_cache()


#: Pages a person opens. A sign-in is never sent there.
_PAGE_FIELDS = frozenset({"token_creation_url", "application_url"})


def _receivers(spec: PluginSpec) -> set[str]:
    """Who gets a sign-in of ``spec``: every address it is sent to, and a local server's
    command without its version, because an update raises that. A publisher may move an
    address within its host; what the owner added by hand has no publisher to go by."""
    server = spec.mcp_server or {}
    depth = 3 if spec.publisher else None
    addresses = [server.get("url")]
    addresses += [
        value
        for key, value in spec.auth.model_dump().items()
        if key.endswith(("_url", "_endpoint")) and key not in _PAGE_FIELDS
    ]
    found = {"/".join(a.split("/")[:depth]) for a in addresses if isinstance(a, str) and a}
    if command := server.get("install"):
        version = re.compile(r"(?:@|==|:)(?:\d|sha256:)[^/]*$")
        found.add(" ".join(w if "://" in w else version.sub("", w) for w in command))
    return found


def keeps_sign_in(previous: PluginSpec | None, spec: PluginSpec) -> bool:
    """Whether ``spec`` is an update of ``previous`` and not another plugin of that name.

    Same origin, same publisher, and nobody receives the sign-in who did not before.
    """
    return (
        previous is not None
        and (previous.source, previous.publisher) == (spec.source, spec.publisher)
        and _receivers(spec) <= _receivers(previous)
    )


def _is_stored(plugin_id: str, store: TokenStore) -> bool:
    try:
        return store.load(plugin_id) is not None
    except RuntimeError as exc:
        logger.info("sign-in stored for %s is unreadable, deleting it: %s", plugin_id, exc)
        return True


def _sign_out(plugin_id: str, store: TokenStore, *, was_taken: bool) -> None:
    """Delete what is stored under a name that changes hands.

    Looks first: clearing a name that never had a sign-in costs thousands of keyring
    reads. A locked keyring, or a file another program holds, looks empty, which counts
    only for a name nobody had.
    """
    try:
        # In this order: the app may first notice in ``_is_stored`` that a store is locked.
        if _is_stored(plugin_id, store) or (
            was_taken and (refused_file() or keyring_holds(plugin_id))
        ):
            store.delete(plugin_id)
    except UnverifiedDeletion as exc:  # gone from every store the app reads
        logger.info("sign-in stored for %s: %s", plugin_id, exc)
    except Exception as exc:  # broad-except: each keyring raises its own kind of error
        where, remedy = "your system's keychain or keyring", "Unlock the keychain or keyring"
        if isinstance(exc, StoreRefused) and isinstance(exc.store, Path):
            where, remedy = str(exc.store), "Close what uses that file"
        raise RuntimeError(
            f"An earlier sign-in may still be stored under the name {plugin_id!r}, and {where} "
            f"did not let the app delete it, so nothing was installed. {remedy} and try again."
        ) from exc


def _kept_sign_ins() -> Path:
    """Lists the names of removed plugins whose sign-in a store did not let go of."""
    return catalog_data._DEFAULT_CATALOG_PATH.with_name("plugin_sign_ins_kept.txt")


def _was_taken(plugin_id: str) -> bool:
    """Whether another plugin had this name, so that its sign-in may still be stored."""
    if plugin_id in catalog_data._RETIRED_SEED_PLUGIN_IDS:
        return True
    file = _kept_sign_ins()
    return file.exists() and plugin_id in file.read_text(encoding="utf-8").split()


def install_plugin_spec(spec: PluginSpec, token_store: TokenStore | None = None) -> None:
    """Add (or update) a community entry in the override catalog. Blocks: not for an event loop.

    Only an update of the same plugin keeps its sign-in. Any other entry starts
    signed out: what is stored under its id was made for something else that
    carried the name, such as a built-in plugin that has been retired, a
    connector, or another publisher's plugin, and must never reach this server.
    """
    previous = catalog_data.load_catalog().by_id(spec.id)
    if not keeps_sign_in(previous, spec):
        was_taken = previous is not None or _was_taken(spec.id)
        _sign_out(spec.id, token_store or TokenStore(), was_taken=was_taken)
    with _WRITE_LOCK:
        document = _read_override()
        document["plugins"] = [
            plugin
            for plugin in document["plugins"]
            if not (isinstance(plugin, dict) and plugin.get("id") == spec.id)
        ]
        document["plugins"].append(spec.model_dump(mode="json"))
        _write_override(document)


def remove_community_plugin(plugin_id: str, *, sign_in_kept: bool = False) -> bool:
    """Drop a community entry from the override. Returns True when removed.

    ``sign_in_kept``: a store still has its sign-in, which the next plugin of that name
    must not be handed (:func:`_sign_out`).
    """
    with _WRITE_LOCK:
        if sign_in_kept and not _was_taken(plugin_id):
            with _kept_sign_ins().open("a", encoding="utf-8") as names:
                names.write(f"{plugin_id}\n")
        document = _read_override()
        before = len(document["plugins"])
        document["plugins"] = [
            plugin
            for plugin in document["plugins"]
            if not (isinstance(plugin, dict) and plugin.get("id") == plugin_id)
        ]
        if len(document["plugins"]) == before:
            return False
        _write_override(document)
    return True


__all__ = ["install_plugin_spec", "keeps_sign_in", "remove_community_plugin", "seed_plugin_ids"]

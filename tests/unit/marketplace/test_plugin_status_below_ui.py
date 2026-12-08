"""A plugin's stored auth state lives in the marketplace package, below ui.

The privacy overview reads it from ``dodaios.marketplace.plugin_status`` and
imports nothing from ``dodaios.ui``. The marketplace routes use the very same
function object, so the plugins view and the privacy overview can never drift
apart. Only status words, timestamps and ``REAUTH_*`` / capability codes leave
the function: never a token, never a provider's raw error.
"""

from __future__ import annotations

import ast
import inspect
from types import ModuleType, SimpleNamespace

import pytest

from dodaios.core.plugin_token_store import REAUTH_PROVIDER_REJECTED
from dodaios.marketplace import plugin_status
from dodaios.marketplace.token_store import InMemoryBackend, Tokens, TokenStore
from dodaios.trust import privacy
from dodaios.ui.web import marketplace_routes

_PLANTED_ACCESS = "planted-access-value"  # noqa: S105 - a test marker, not a credential
_PLANTED_REFRESH = "planted-refresh-value"  # noqa: S105 - a test marker, not a credential


def _imported_modules(module: ModuleType) -> list[str]:
    """Every module the source names in an import, at any depth, plus import_module strings.

    A relative import is resolved against the module's own package, so ``from ..ui``
    counts as ``dodaios.ui``.
    """
    tree = ast.parse(inspect.getsource(module))
    package = (module.__package__ or "").split(".")
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = package[: len(package) - node.level + 1] if node.level else []
            found.append(".".join([*base, *([node.module] if node.module else [])]))
            if node.module is None:
                found += [".".join([*base, alias.name]) for alias in node.names]
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if node.value.startswith("dodaios.ui"):
                found.append(node.value)
    return found


@pytest.mark.parametrize("module", [privacy, plugin_status], ids=["privacy", "plugin_status"])
def test_the_module_imports_nothing_from_ui(module: ModuleType) -> None:
    hits = [
        name
        for name in _imported_modules(module)
        if name == "dodaios.ui" or name.startswith("dodaios.ui.")
    ]
    assert hits == []


def test_the_routes_use_the_same_function_and_keys() -> None:
    assert marketplace_routes.plugin_status_meta is plugin_status.plugin_status_meta
    assert marketplace_routes.CAPABILITY_STATE_KEY is plugin_status.CAPABILITY_STATE_KEY
    assert marketplace_routes.CAPABILITY_REASON_KEY is plugin_status.CAPABILITY_REASON_KEY
    assert plugin_status.plugin_status_meta.__module__ == "dodaios.marketplace.plugin_status"
    assert plugin_status.PluginStatusMeta.__module__ == "dodaios.marketplace.plugin_status"
    # The private names are gone from the routes, not copied.
    assert not hasattr(marketplace_routes, "_plugin_status_meta")
    assert not hasattr(marketplace_routes, "_PluginStatusMeta")


def test_the_status_carries_codes_and_never_a_secret() -> None:
    store = TokenStore(InMemoryBackend())
    store.save(
        "p",
        Tokens(
            access=_PLANTED_ACCESS,
            refresh=_PLANTED_REFRESH,
            needs_reauth=True,
            reauth_reason=REAUTH_PROVIDER_REJECTED,
            extra={
                plugin_status.CAPABILITY_STATE_KEY: "degraded",
                plugin_status.CAPABILITY_REASON_KEY: "unauthorized",
                "raw_error": f"invalid_grant for {_PLANTED_ACCESS}",
            },
        ),
    )
    meta = plugin_status.plugin_status_meta("p", store)
    assert meta.status == "needs_reauth"
    assert meta.reauth_reason == REAUTH_PROVIDER_REJECTED
    assert meta.capability_state == "degraded"
    assert meta.capability_reason == "unauthorized"
    served = repr(meta)
    assert _PLANTED_ACCESS not in served
    assert _PLANTED_REFRESH not in served


def test_a_store_that_cannot_be_read_says_error_without_its_message() -> None:
    class _Broken(TokenStore):
        def load(self, plugin_id: str) -> Tokens | None:  # type: ignore[override]
            raise RuntimeError(f"keyring said {_PLANTED_ACCESS}")

    meta = plugin_status.plugin_status_meta("p", _Broken(InMemoryBackend()))
    assert meta == plugin_status.PluginStatusMeta("error")
    assert _PLANTED_ACCESS not in repr(meta)


def test_the_privacy_overview_lists_accounts_through_the_moved_function(monkeypatch) -> None:
    store = TokenStore(InMemoryBackend())
    store.save("gmail", Tokens(access=_PLANTED_ACCESS))
    store.save("slack", Tokens(access="x", needs_reauth=True))
    catalog = SimpleNamespace(
        plugins=[
            SimpleNamespace(id="gmail", name="Gmail", category="mail"),
            SimpleNamespace(id="slack", name="Slack", category="chat"),
            SimpleNamespace(id="notion", name="Notion", category="docs"),
        ]
    )
    # privacy imports both lazily from these modules, so the stand-ins are seen and the
    # person's real token store and catalog are never read.
    monkeypatch.setattr("dodaios.marketplace.catalog_data.load_catalog", lambda: catalog)
    monkeypatch.setattr("dodaios.marketplace.token_store.TokenStore", lambda: store)
    rows = privacy.connected_accounts()
    assert [(r["id"], r["status"]) for r in rows] == [
        ("gmail", "connected"),
        ("slack", "needs_reauth"),
    ]
    assert _PLANTED_ACCESS not in repr(rows)

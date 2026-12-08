"""The plugin status reading lives below ui; the routes and the privacy overview share it."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import cast

import dodaios.marketplace.plugin_status as plugin_status
import dodaios.trust.privacy as privacy
from dodaios.marketplace.token_store import TokenStore
from dodaios.ui.web import marketplace_routes


def test_the_routes_use_the_same_objects() -> None:
    assert marketplace_routes._PluginStatusMeta is plugin_status.PluginStatusMeta
    assert marketplace_routes._plugin_status_meta is plugin_status.plugin_status_meta
    assert marketplace_routes._CAPABILITY_STATE_KEY == plugin_status.CAPABILITY_STATE_KEY
    assert marketplace_routes._CAPABILITY_REASON_KEY == plugin_status.CAPABILITY_REASON_KEY


def _imported_modules(path: str) -> set[str]:
    tree = ast.parse(Path(path).read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
        elif isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
    return found


def test_neither_module_imports_ui() -> None:
    for module in (plugin_status, privacy):
        assert module.__file__
        names = _imported_modules(module.__file__)
        assert not [n for n in names if n == "dodaios.ui" or n.startswith("dodaios.ui.")]


class _Store:
    def __init__(self, tokens: object | None = None, fail: bool = False) -> None:
        self._tokens = tokens
        self._fail = fail

    def load(self, plugin_id: str) -> object | None:
        if self._fail:
            raise RuntimeError("locked")
        return self._tokens


def test_the_reading_of_a_missing_and_an_unreadable_grant() -> None:
    empty = cast(TokenStore, _Store())
    locked = cast(TokenStore, _Store(fail=True))
    assert plugin_status.plugin_status_meta("x", empty).status == "not_connected"
    assert plugin_status.plugin_status_meta("x", locked).status == "error"

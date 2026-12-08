"""The old modules in ``dodaios.ui`` hand out the very objects that moved.

Nothing is copied or wrapped: each public name of an old module is the same object as
the one in the module that now defines it, and the old module defines nothing itself.
"""

from __future__ import annotations

import importlib
import inspect
import types

import pytest

PAIRS = [
    ("dodaios.ui.icon_utils", "dodaios.desktop_shell.icon_utils"),
    ("dodaios.ui.msix_redirection", "dodaios.desktop_shell.msix_redirection"),
    ("dodaios.ui.foreground_grant", "dodaios.platform.foreground_grant"),
    ("dodaios.ui.relauncher", "dodaios.desktop_shell.relauncher"),
    ("dodaios.ui.desktop_log", "dodaios.desktop_shell.desktop_log"),
    ("dodaios.ui.native_dialog", "dodaios.desktop_shell.native_dialog"),
]


def _public(module: types.ModuleType) -> list[str]:
    return [name for name in vars(module) if not name.startswith("_") and name != "annotations"]


@pytest.mark.parametrize(("old", "new"), PAIRS)
def test_every_public_name_is_the_same_object(old: str, new: str) -> None:
    old_module, new_module = importlib.import_module(old), importlib.import_module(new)
    assert _public(old_module)
    for name in _public(old_module):
        assert getattr(old_module, name) is getattr(new_module, name), name
    assert sorted(old_module.__all__) == sorted(_public(old_module))


@pytest.mark.parametrize(("old", "new"), PAIRS)
def test_the_old_module_defines_nothing(old: str, new: str) -> None:
    old_module = importlib.import_module(old)
    for name, value in vars(old_module).items():
        if inspect.isfunction(value) or inspect.isclass(value):
            assert value.__module__ == new, name


@pytest.mark.parametrize(("old", "new"), PAIRS)
def test_every_public_name_of_the_new_module_is_still_reachable_at_the_old_path(
    old: str, new: str
) -> None:
    old_module, new_module = importlib.import_module(old), importlib.import_module(new)
    wanted = [
        name
        for name, value in vars(new_module).items()
        if not name.startswith("_") and inspect.isfunction(value) and value.__module__ == new
    ]
    assert wanted
    assert [name for name in wanted if not hasattr(old_module, name)] == []

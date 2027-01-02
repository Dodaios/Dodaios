"""The bar's placement code lives below ui; ``interaction`` hands out the very same objects.

``dodaios.desktop_shell.bar_placement`` defines the drag/click thresholds, the placement
geometry and the saved ``[jarvisbar]`` position. ``dodaios.ui.dodaiosbar.interaction``
keeps only the click resolver (it reads the bar's drawn design) and re-exports the rest:
nothing is copied or wrapped, so module state and the config write lock exist once.
"""

from __future__ import annotations

import ast
import inspect
from pathlib import Path

from dodaios.core import config_writer
from dodaios.desktop_shell import bar_placement
from dodaios.ui.dodaiosbar import interaction, modes

_REPO = Path(__file__).resolve().parents[4]
OLD = "dodaios.ui.dodaiosbar.interaction"
NEW = "dodaios.desktop_shell.bar_placement"


def _public(module: object) -> list[str]:
    return [name for name in vars(module) if not name.startswith("_") and name != "annotations"]


def test_every_moved_name_is_the_same_object_at_the_old_path() -> None:
    moved = [name for name in _public(bar_placement) if name != "Path"]
    assert moved
    for name in moved:
        assert getattr(interaction, name) is getattr(bar_placement, name), name


def test_the_old_module_defines_only_the_click_resolver() -> None:
    own = {
        name
        for name, value in vars(interaction).items()
        if (inspect.isfunction(value) or inspect.isclass(value)) and value.__module__ == OLD
    }
    assert own == {"resolve_click"}
    for name in _public(interaction):
        value = getattr(interaction, name)
        if name == "resolve_click" or name in vars(modes):
            continue
        assert value is getattr(bar_placement, name), name


def test_the_old_module_exports_every_moved_function() -> None:
    wanted = {
        name
        for name, value in vars(bar_placement).items()
        if not name.startswith("_") and inspect.isfunction(value) and value.__module__ == NEW
    }
    assert wanted
    assert wanted | {"PLACEMENT", "WorkArea", "resolve_click"} == set(interaction.__all__)


def _imports(path: Path) -> list[str]:
    found: list[str] = []
    for node in ast.walk(ast.parse(path.read_bytes(), filename=str(path))):
        if isinstance(node, ast.Import):
            found += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module:
            found += [node.module] + [f"{node.module}.{alias.name}" for alias in node.names]
    return found


def test_bar_placement_imports_nothing_from_ui() -> None:
    imported = _imports(_REPO / "dodaios" / "desktop_shell" / "bar_placement.py")
    assert [name for name in imported if name.startswith("dodaios.ui")] == []


def test_the_saved_position_is_written_under_the_one_config_lock(tmp_path: Path) -> None:
    cfg = tmp_path / "jarvis.toml"
    cfg.write_text("[voice]\nmode = 'x'\n", encoding="utf-8")
    seen: list[bool] = []
    real_lock = config_writer._WRITE_LOCK

    class _Spy:
        def __enter__(self) -> None:
            seen.append(True)
            real_lock.acquire()

        def __exit__(self, *exc: object) -> None:
            real_lock.release()

    config_writer._WRITE_LOCK = _Spy()  # type: ignore[assignment]
    try:
        bar_placement.save_jarvisbar_position(cfg, 10, 20)
    finally:
        config_writer._WRITE_LOCK = real_lock
    assert seen == [True]
    assert bar_placement.load_jarvisbar_position(cfg) == (10, 20)

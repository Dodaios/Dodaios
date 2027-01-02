"""The split route packages read patchable names through their facade, at call time.

``agentic_ide_routes`` and ``settings_routes`` are packages: ``__init__`` is the facade that
older tests, scripts and callers patch (``monkeypatch.setattr(agentic_ide_routes, "x", ...)``);
the area modules hold the code. A moved function that read ``x`` from its own module would
ignore such a patch, so the area modules read every name the facade serves as ``_r.x``.
"""

from __future__ import annotations

import ast
import builtins
import importlib
import pkgutil
import symtable
from pathlib import Path
from types import ModuleType

import pytest

PACKAGES = ("dodaios.ui.web.agentic_ide_routes", "dodaios.ui.web.settings_routes")


def _area_modules(package: str) -> list[ModuleType]:
    facade = importlib.import_module(package)
    names = [m.name for m in pkgutil.iter_modules(facade.__path__) if not m.name.startswith("__")]
    return [importlib.import_module(f"{package}.{name}") for name in names]


def _function_globals(table: symtable.SymbolTable, inside_function: bool = False) -> set[str]:
    """Names a function body reads from module scope (nested scopes included)."""
    out: set[str] = set()
    in_function = inside_function or table.get_type() == "function"
    for symbol in table.get_symbols():
        if in_function and symbol.is_global():
            out.add(symbol.get_name())
    for child in table.get_children():
        out |= _function_globals(child, in_function)
    return out


@pytest.mark.parametrize("package", PACKAGES)
def test_area_modules_read_facade_names_only_through_the_facade(package: str) -> None:
    facade = importlib.import_module(package)
    modules = _area_modules(package)
    own = {name for module in modules for name in vars(module) if not name.startswith("__")}
    served = {
        name
        for name in vars(facade)
        if not name.startswith("__") and name not in {"annotations", "router", "logging"}
    }
    served -= {m.__name__.rsplit(".", 1)[1] for m in modules}  # the area modules themselves
    builtin_names = set(dir(builtins))
    offenders: dict[str, set[str]] = {}
    for module in modules:
        source = Path(module.__file__).read_text(encoding="utf-8")
        used = _function_globals(symtable.symtable(source, module.__file__, "exec"))
        direct = {n for n in used if n in served and n not in builtin_names and n != "_r"}
        # `router` is the module's own APIRouter and the only sanctioned direct global.
        if direct:
            offenders[module.__name__] = direct
    assert not offenders, (
        "function bodies read facade-served names directly; use _r.<name> so a patch on the "
        f"package takes effect: {offenders}"
    )
    assert own  # the packages are not empty


@pytest.mark.parametrize("package", PACKAGES)
def test_every_area_module_reaches_the_one_facade(package: str) -> None:
    facade = importlib.import_module(package)
    for module in _area_modules(package):
        reader = getattr(module, "_r", None)
        if reader is not None:
            assert reader is facade, module.__name__


@pytest.mark.parametrize("package", PACKAGES)
def test_module_level_state_exists_exactly_once(package: str) -> None:
    """A top-level name is defined in one area module only, and the facade holds that object."""
    facade = importlib.import_module(package)
    seen: dict[str, str] = {}
    for module in _area_modules(package):
        source = Path(module.__file__).read_text(encoding="utf-8")
        for node in ast.parse(source).body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names = [node.name]
            elif isinstance(node, ast.Assign):
                names = [t.id for t in node.targets if isinstance(t, ast.Name)]
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                names = [node.target.id]
            else:
                continue
            for name in names:
                if name == "router":
                    continue
                assert name not in seen, f"{name} defined in {seen[name]} and {module.__name__}"
                seen[name] = module.__name__
                assert getattr(facade, name) is getattr(module, name), (
                    f"{name}: the facade holds another object than {module.__name__}"
                )
    assert seen


def test_a_patch_on_settings_routes_reaches_code_that_moved_to_another_module(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dodaios.ui.web import settings_routes
    from dodaios.ui.web.settings_routes import audio_bar

    assert audio_bar._normalise_silence_window_ms(9999) == settings_routes._SILENCE_WINDOW_MAX
    monkeypatch.setattr(settings_routes, "_SILENCE_WINDOW_MAX", 777)
    assert audio_bar._normalise_silence_window_ms(9999) == 777
    monkeypatch.setattr(settings_routes, "_SILENCE_WINDOW_AUTOMATIC", -5)
    assert audio_bar._normalise_silence_window_ms(0) == -5


def test_a_patch_on_agentic_ide_routes_reaches_code_that_moved_to_another_module(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dodaios.ui.web import agentic_ide_routes
    from dodaios.ui.web.agentic_ide_routes import terminal_views

    class _EmptyRegistry:
        sessions: list = []

        def find_terminal(self, name: str) -> None:
            return None

    class _Refused(Exception):
        def __init__(self, status_code: int, detail: str) -> None:
            super().__init__(detail)
            self.status_code = status_code

    # ``get_registry`` and ``HTTPException`` are imported names of the old module: tests patch
    # them there, and the moved function must see both patches.
    monkeypatch.setattr(agentic_ide_routes, "get_registry", lambda: _EmptyRegistry())
    monkeypatch.setattr(agentic_ide_routes, "HTTPException", _Refused)
    with pytest.raises(_Refused) as raised:
        terminal_views._terminal_or_http_error("t9")
    assert raised.value.status_code == 409


def test_a_cache_patched_on_the_facade_is_the_cache_the_code_reads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import time
    from types import SimpleNamespace

    from dodaios.ui.web import agentic_ide_routes
    from dodaios.ui.web.agentic_ide_routes import overview

    assert agentic_ide_routes._agent_checkouts is overview._agent_checkouts
    term = SimpleNamespace(folder="", name="t1")
    session = SimpleNamespace(folder="/x")
    monkeypatch.setattr(agentic_ide_routes, "_pane_record", lambda _s, _t: None)
    seeded = {("w1", "t1"): (time.monotonic(), [("seeded", "/seeded")])}
    monkeypatch.setattr(agentic_ide_routes, "_agent_checkouts", seeded)
    assert overview._agent_checkouts_of("w1", session, term) == [("seeded", "/seeded")]

"""``dodaios.core`` imports no package above it, at module level or inside a function.

Only the foundation layer (``platform``, ``i18n``, ``assets`` in ``scripts/ci/layers.json``)
sits below core, so those are the only other packages core may import. There is no
baseline: a site that cannot be removed yet is listed in ``UNDONE`` with the reason, and the
test fails when a listed site is gone (delete the entry) or a new one appears.
"""

from __future__ import annotations

import ast
import importlib.util
import json
import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[3]
_GATE = _REPO / "scripts" / "ci" / "check_layers.py"
_spec = importlib.util.spec_from_file_location("check_layers", _GATE)
assert _spec is not None and _spec.loader is not None
gate = importlib.util.module_from_spec(_spec)
sys.modules.setdefault("check_layers", gate)
_spec.loader.exec_module(gate)

#: ``(importing core module, imported package) -> why it is still there``.
UNDONE: dict[tuple[str, str], str] = {
    ("dodaios.core.music_service", "dodaios.marketplace"): (
        "connected_music_services reads the plugin token store inside a cached core function. "
        "Its callers sit in the plugin layer (which may not import the marketplace) and in "
        "settings_routes (forget_connected_music_services), so the function can neither move "
        "up nor take the store as an argument without a registered callback that no entry "
        "point can be proven to set."
    ),
}


def core_upward_sites(root: Path, cfg: dict) -> list[tuple[str, str, int, bool]]:
    """``(core module, imported module, line, inside a function)`` above core."""
    core_rank = gate.layer_of("core", cfg)
    found = []
    for edge in gate.collect_edges(root):
        src_top, dst_top = gate._top(edge["src"]), gate._top(edge["dst"])
        if src_top != "core" or not dst_top or dst_top == "core":
            continue
        if gate.layer_of(dst_top, cfg) > core_rank:
            found.append((edge["src"], edge["dst"], edge["line"], bool(edge["func"])))
    return sorted(found)


def _package_sites(sites: list[tuple[str, str, int, bool]]) -> set[tuple[str, str]]:
    """One entry per (core module, higher top-level package)."""
    return {(src, ".".join(dst.split(".")[:2])) for src, dst, _line, _func in sites}


def test_core_imports_no_higher_package() -> None:
    cfg = gate.load_config()
    sites = core_upward_sites(_REPO, cfg)
    current = _package_sites(sites)
    listed = set(UNDONE)
    assert current - listed == set(), "core imports a higher package: " + ", ".join(
        f"{s} -> {d}" for s, d in sorted(current - listed)
    )
    assert listed - current == set(), "listed site is gone, delete it from UNDONE: " + ", ".join(
        f"{s} -> {d}" for s, d in sorted(listed - current)
    )


def test_every_undone_site_names_a_reason() -> None:
    assert all(len(reason) > 40 for reason in UNDONE.values())


def _tree(tmp_path: Path, files: dict[str, str]) -> list[tuple[str, str, int, bool]]:
    for rel, source in files.items():
        path = tmp_path / "dodaios" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
    return core_upward_sites(tmp_path, gate.load_config())


def test_a_planted_module_level_import_is_found(tmp_path: Path) -> None:
    sites = _tree(tmp_path, {"core/a.py": "from dodaios.brain import x\n", "brain/x.py": ""})
    assert [(s, d, f) for s, d, _l, f in sites] == [
        ("dodaios.core.a", "dodaios.brain", False),
        ("dodaios.core.a", "dodaios.brain.x", False),
    ]


def test_a_planted_function_level_import_is_found(tmp_path: Path) -> None:
    source = "def f():\n    import dodaios.ui.relauncher\n"
    sites = _tree(tmp_path, {"core/a.py": source, "ui/relauncher.py": ""})
    assert sites and all(func for _s, _d, _l, func in sites)
    assert {d for _s, d, _l, _f in sites} >= {"dodaios.ui.relauncher"}


def test_a_relative_import_of_a_higher_package_is_found(tmp_path: Path) -> None:
    sites = _tree(
        tmp_path, {"core/a.py": "def f():\n    from ..setup import state\n", "setup/state.py": ""}
    )
    assert {d for _s, d, _l, _f in sites} >= {"dodaios.setup"}


def test_foundation_core_and_type_checking_imports_are_allowed(tmp_path: Path) -> None:
    source = (
        "from typing import TYPE_CHECKING\n"
        "from dodaios.platform import clipboard\n"
        "from dodaios.i18n import locales\n"
        "from dodaios.core import b\n"
        "def f():\n"
        "    from dodaios.assets import icons\n"
        "if TYPE_CHECKING:\n"
        "    from dodaios.ui import z\n"
    )
    files = {
        "core/a.py": source,
        "core/b.py": "",
        "platform/clipboard.py": "",
        "i18n/locales.py": "",
    }
    assert _tree(tmp_path, files) == []


def test_the_gate_sees_a_site_inside_a_class_or_a_try(tmp_path: Path) -> None:
    source = (
        "try:\n    from dodaios.mcp import registry\nexcept ImportError:\n    registry = None\n"
    )
    assert _tree(tmp_path, {"core/a.py": source, "mcp/registry.py": ""})


# ---------------------------------------------------------------- links the import graph cannot see

#: String constants in core that spell a module of a higher package. Both start a
#: subprocess or name the launcher an updater runs; neither is an import.
_KNOWN_MODULE_STRINGS = {
    ("dodaios/core/background_service.py", "dodaios.ui.web.launcher"),
    ("dodaios/core/update_contract.py", "dodaios.ui.web.launcher"),
}
_FOUNDATION_AND_CORE = {"core", "platform", "i18n", "assets"}


def _indirect_links(root: Path) -> tuple[list[str], set[tuple[str, str]]]:
    calls: list[str] = []
    strings: set[tuple[str, str]] = set()
    for path in sorted((root / "dodaios" / "core").rglob("*.py")):
        rel = path.relative_to(root).as_posix()
        tree = ast.parse(path.read_bytes())
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = node.func
                name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
                if name in {"import_module", "__import__"}:
                    calls.append(f"{rel}:{node.lineno}")
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                value = node.value
                parts = value.split(".")
                if (
                    len(parts) > 1
                    and parts[0] == "dodaios"
                    and all(p.isidentifier() for p in parts)
                    and parts[1] not in _FOUNDATION_AND_CORE
                    and (
                        (root / "dodaios" / parts[1]).is_dir()
                        or (root / "dodaios" / f"{parts[1]}.py").is_file()
                    )
                ):
                    strings.add((rel, value))
    return calls, strings


def test_core_loads_no_module_by_name_and_names_no_higher_module() -> None:
    calls, strings = _indirect_links(_REPO)
    assert calls == [], "importlib.import_module or __import__ in core: " + ", ".join(calls)
    assert strings == _KNOWN_MODULE_STRINGS


def test_the_indirect_scan_finds_planted_links(tmp_path: Path) -> None:
    source = (
        'import importlib\nx = importlib.import_module("dodaios.ui.a")\ny = "dodaios.brain.b"\n'
    )
    path = tmp_path / "dodaios" / "core" / "a.py"
    path.parent.mkdir(parents=True)
    (tmp_path / "dodaios" / "ui").mkdir()
    (tmp_path / "dodaios" / "brain").mkdir()
    path.write_text(source, encoding="utf-8")
    calls, strings = _indirect_links(tmp_path)
    assert calls == ["dodaios/core/a.py:2"]
    assert strings == {
        ("dodaios/core/a.py", "dodaios.ui.a"),
        ("dodaios/core/a.py", "dodaios.brain.b"),
    }


def test_layers_config_still_puts_only_the_foundation_below_core() -> None:
    cfg = json.loads((_REPO / "scripts" / "ci" / "layers.json").read_text(encoding="utf-8"))
    assert cfg["layers"][0] == ["platform", "i18n", "assets"]
    assert cfg["layers"][1] == ["core"]

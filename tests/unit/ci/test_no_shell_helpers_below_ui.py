"""No package below ``dodaios.ui`` reaches the app-icon, MSIX or foreground helpers through ui.

The helpers live in ``dodaios.desktop_shell.icon_utils``, ``dodaios.desktop_shell.msix_redirection`` and
``dodaios.platform.foreground_grant``; the modules of the same name in ``dodaios.ui`` only
re-export them. Code outside ``dodaios/ui`` imports them from their real place. Every import
form counts, at module level, inside a function and under ``TYPE_CHECKING``, absolute or
relative, and a file that cannot be read or parsed fails the test instead of being skipped.
There is no list of allowed sites.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[3]

UI = "dodaios.ui"
MOVED = ("icon_utils", "msix_redirection", "foreground_grant")
PATHS = tuple(f"{UI}.{name}" for name in MOVED)


def _module_of(path: Path, root: Path) -> tuple[str, bool]:
    parts = list(path.relative_to(root).with_suffix("").parts)
    is_package = parts[-1] == "__init__"
    if is_package:
        parts.pop()
    return ".".join(parts), is_package


def _absolute(node: ast.ImportFrom, module: str, is_package: bool) -> str:
    if not node.level:
        return node.module or ""
    base = module.split(".")
    if not is_package:
        base = base[:-1]
    if node.level > 1:
        base = base[: len(base) - (node.level - 1)]
    return ".".join(base + ([node.module] if node.module else []))


def _is_moved(name: str) -> bool:
    return any(name == path or name.startswith(path + ".") for path in PATHS)


def _hits(tree: ast.AST, module: str, is_package: bool) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if _is_moved(alias.name):
                    found.append((node.lineno, f"import {alias.name}"))
        elif isinstance(node, ast.ImportFrom):
            source = _absolute(node, module, is_package)
            names = [a.name for a in node.names]
            if _is_moved(source):
                found.append((node.lineno, f"from {source} import {', '.join(names)}"))
            elif source == UI and (set(names) & set(MOVED) or "*" in names):
                found.append((node.lineno, f"from {source} import {', '.join(names)}"))
        elif isinstance(node, ast.Call):
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
            first = node.args[0] if node.args else None
            if (
                name in ("import_module", "__import__")
                and isinstance(first, ast.Constant)
                and isinstance(first.value, str)
                and _is_moved(first.value)
            ):
                found.append((node.lineno, f"{name}({first.value!r})"))
    return found


def shell_helper_sites(root: Path) -> list[tuple[str, int, str]]:
    """``(module, line, statement)`` for every reach into the helpers through the UI."""
    sites: list[tuple[str, int, str]] = []
    for path in sorted((root / "dodaios").rglob("*.py")):
        relative = path.relative_to(root).parts
        if "__pycache__" in relative or relative[:2] == ("dodaios", "ui"):
            continue
        module, is_package = _module_of(path, root)
        try:
            tree = ast.parse(path.read_bytes(), filename=str(path))
        except (SyntaxError, ValueError, RecursionError) as exc:
            raise RuntimeError(f"{path.relative_to(root).as_posix()} cannot be parsed") from exc
        sites += [(module, line, text) for line, text in _hits(tree, module, is_package)]
    return sites


def test_no_package_below_ui_imports_the_shell_helpers_through_ui() -> None:
    assert shell_helper_sites(_REPO) == []


def _tree(tmp_path: Path, files: dict[str, str]) -> list[tuple[str, int, str]]:
    for relative, source in files.items():
        path = tmp_path / "dodaios" / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
    return shell_helper_sites(tmp_path)


_FORMS: list[tuple[str, str, str]] = [
    (
        "autostart/x.py",
        "from dodaios.ui.icon_utils import project_icon_path\n",
        "from dodaios.ui.icon_utils",
    ),
    ("autostart/x.py", "import dodaios.ui.icon_utils\n", "import dodaios.ui.icon_utils"),
    (
        "autostart/x.py",
        "import dodaios.ui.msix_redirection as m\n",
        "import dodaios.ui.msix_redirection",
    ),
    ("autostart/x.py", "from dodaios.ui import icon_utils\n", "from dodaios.ui import icon_utils"),
    (
        "autostart/x.py",
        "from dodaios.ui import msix_redirection\n",
        "from dodaios.ui import msix_redirection",
    ),
    (
        "autostart/x.py",
        "from dodaios.ui import foreground_grant as g\n",
        "from dodaios.ui import foreground_grant",
    ),
    ("autostart/x.py", "from dodaios.ui import *\n", "from dodaios.ui import *"),
    (
        "autostart/x.py",
        "from dodaios.ui.foreground_grant import allow_foreground\n",
        "from dodaios.ui.foreground_grant",
    ),
    (
        "autostart/x.py",
        "from ..ui.icon_utils import project_icon_path\n",
        "from dodaios.ui.icon_utils",
    ),
    (
        "autostart/x.py",
        "from ..ui import msix_redirection\n",
        "from dodaios.ui import msix_redirection",
    ),
    (
        "autostart/deep/x.py",
        "from ...ui.msix_redirection import redirects_writes\n",
        "from dodaios.ui.msix_redirection",
    ),
    (
        "autostart/x.py",
        "def f():\n    from dodaios.ui.icon_utils import APP_USER_MODEL_ID\n",
        "from dodaios.ui.icon_utils",
    ),
    (
        "autostart/x.py",
        "def f():\n    import dodaios.ui.msix_redirection\n",
        "import dodaios.ui.msix_redirection",
    ),
    (
        "autostart/x.py",
        "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n"
        "    from dodaios.ui import icon_utils\n",
        "from dodaios.ui import icon_utils",
    ),
    (
        "autostart/x.py",
        "try:\n    from dodaios.ui.icon_utils import project_icon_path\n"
        "except ImportError:\n    pass\n",
        "from dodaios.ui.icon_utils",
    ),
    (
        "autostart/x.py",
        "import importlib\nx = importlib.import_module('dodaios.ui.icon_utils')\n",
        "import_module(",
    ),
    ("autostart/x.py", "x = __import__('dodaios.ui.msix_redirection')\n", "__import__("),
    (
        "__main__.py",
        "from dodaios.ui.icon_utils import project_icon_path\n",
        "from dodaios.ui.icon_utils",
    ),
]


@pytest.mark.parametrize(("path", "source", "expected"), _FORMS)
def test_every_import_form_is_found(tmp_path: Path, path: str, source: str, expected: str) -> None:
    found = _tree(tmp_path, {path: source})
    assert len(found) == 1, found
    module, _line, text = found[0]
    assert module == "dodaios." + path.removesuffix(".py").replace("/", ".")
    assert text.startswith(expected)


def test_a_relative_import_in_a_package_init_is_resolved(tmp_path: Path) -> None:
    found = _tree(tmp_path, {"autostart/__init__.py": "from ..ui import icon_utils\n"})
    assert [(m, t) for m, _l, t in found] == [
        ("dodaios.autostart", "from dodaios.ui import icon_utils")
    ]


def test_the_real_places_and_other_ui_imports_are_not_a_hit(tmp_path: Path) -> None:
    found = _tree(
        tmp_path,
        {
            "autostart/ok.py": (
                "from dodaios.desktop_shell.icon_utils import project_icon_path\n"
                "from dodaios.desktop_shell import msix_redirection\n"
                "from dodaios.platform.foreground_grant import allow_foreground\n"
                "from dodaios.ui.web import launcher\n"
                "from dodaios.ui import tray\n"
                "text = 'dodaios.ui.icon_utils in a sentence'\n"
            ),
        },
    )
    assert found == []


def test_the_ui_package_itself_is_not_scanned(tmp_path: Path) -> None:
    found = _tree(
        tmp_path,
        {"ui/tray.py": "from dodaios.ui.icon_utils import project_icon_path\n"},
    )
    assert found == []


def test_a_file_that_cannot_be_parsed_fails_instead_of_being_skipped(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="cannot be parsed"):
        _tree(tmp_path, {"autostart/broken.py": "def (:\n"})


def test_a_file_with_a_byte_order_mark_is_read(tmp_path: Path) -> None:
    path = tmp_path / "dodaios" / "autostart" / "bom.py"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"\xef\xbb\xbffrom dodaios.ui.icon_utils import project_icon_path\n")
    assert len(shell_helper_sites(tmp_path)) == 1

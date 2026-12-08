"""No package below ``dodaios.ui`` reaches the provider catalogue or the shell helpers through ui.

The catalogue and its company grouping live in ``dodaios.providers``. Code outside
``dodaios/ui`` imports them from there: reading ``dodaios.ui.web.provider_spec``,
``dodaios.ui.web.provider_families`` (or the lazy ``dodaios.ui.PROVIDERS``) from below would
tie the layer back to the UI. Every import form counts, at module level, inside a function
and under ``TYPE_CHECKING``, absolute or relative, and a file that cannot be read or parsed
fails the test instead of being skipped. There is no list of allowed sites.

The same holds for the app-icon, MSIX and foreground helpers, the restart helper, the
desktop file log and the native dialogs, which live in ``dodaios.desktop_shell`` and
``dodaios.platform``; ``dodaios.ui.icon_utils``, ``dodaios.ui.msix_redirection``,
``dodaios.ui.foreground_grant``, ``dodaios.ui.relauncher``, ``dodaios.ui.desktop_log`` and
``dodaios.ui.native_dialog`` only re-export them. The look manifest, loader and
installer live in ``dodaios.looks``; the modules of ``dodaios.ui.looks`` only
re-export them. The WebSocket wire models live in ``dodaios.channels.ws_schema``;
``dodaios.ui.web.schema`` and the lazy names of ``dodaios.ui.web`` only re-export them.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[3]

SHIMS = ("provider_spec", "provider_families", "schema")
#: The wire models ``dodaios.ui.web`` hands out lazily from its ``schema`` shim.
WEB_SCHEMA_NAMES = frozenset(
    {"WSCommand", "WSEventEnvelope", "WSMessageIn", "WSWelcome", "event_to_ws_envelope"}
)
SPECS = tuple(f"dodaios.ui.web.{name}" for name in SHIMS)
WEB = "dodaios.ui.web"
UI = "dodaios.ui"
#: The app-icon, MSIX and foreground helpers, the restart helper, the desktop file log and
#: the native dialogs moved to ``dodaios.desktop_shell`` and ``dodaios.platform``, the look
#: modules to ``dodaios.looks``; the modules of the same name in ui only re-export them.
MOVED = (
    "icon_utils",
    "msix_redirection",
    "foreground_grant",
    "relauncher",
    "desktop_log",
    "native_dialog",
    "looks",
)
MOVED_PATHS = tuple(f"{UI}.{name}" for name in MOVED)


def _is_moved(name: str) -> bool:
    return any(name == path or name.startswith(path + ".") for path in MOVED_PATHS)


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


def _is_shim(name: str) -> bool:
    return any(name == spec or name.startswith(spec + ".") for spec in SPECS)


def _hits(tree: ast.AST, module: str, is_package: bool) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if _is_shim(alias.name) or _is_moved(alias.name):
                    found.append((node.lineno, f"import {alias.name}"))
        elif isinstance(node, ast.ImportFrom):
            source = _absolute(node, module, is_package)
            names = [a.name for a in node.names]
            if _is_shim(source) or _is_moved(source):
                found.append((node.lineno, f"from {source} import {', '.join(names)}"))
            elif source == WEB and any(name in SHIMS or name in WEB_SCHEMA_NAMES for name in names):
                found.append((node.lineno, f"from {source} import {', '.join(names)}"))
            elif source == UI and set(names) & set(MOVED):
                found.append((node.lineno, f"from {source} import {', '.join(names)}"))
            elif source == UI and ("PROVIDERS" in names or "provider_spec" in names):
                found.append((node.lineno, f"from {source} import {', '.join(names)}"))
            elif source in (UI, WEB) and "*" in names:
                found.append((node.lineno, f"from {source} import *"))
        elif isinstance(node, ast.Call):
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
            first = node.args[0] if node.args else None
            if (
                name in ("import_module", "__import__")
                and isinstance(first, ast.Constant)
                and isinstance(first.value, str)
                and (_is_shim(first.value) or _is_moved(first.value))
            ):
                found.append((node.lineno, f"{name}({first.value!r})"))
    return found


def provider_spec_sites(root: Path) -> list[tuple[str, int, str]]:
    """``(module, line, statement)`` for every reach into the catalogue through the UI."""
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


def test_no_package_below_ui_imports_the_catalogue_through_ui() -> None:
    assert provider_spec_sites(_REPO) == []


def _tree(tmp_path: Path, files: dict[str, str]) -> list[tuple[str, int, str]]:
    for relative, source in files.items():
        path = tmp_path / "dodaios" / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
    return provider_spec_sites(tmp_path)


_FORMS: list[tuple[str, str, str]] = [
    (
        "brain/x.py",
        "from dodaios.ui.web.provider_spec import PROVIDERS\n",
        "from dodaios.ui.web.provider_spec",
    ),
    (
        "brain/x.py",
        "import dodaios.ui.web.provider_spec\n",
        "import dodaios.ui.web.provider_spec",
    ),
    (
        "brain/x.py",
        "import dodaios.ui.web.provider_spec as spec\n",
        "import dodaios.ui.web.provider_spec",
    ),
    (
        "brain/x.py",
        "from dodaios.ui.web import provider_spec\n",
        "from dodaios.ui.web import provider_spec",
    ),
    (
        "brain/x.py",
        "from dodaios.ui import PROVIDERS\n",
        "from dodaios.ui import PROVIDERS",
    ),
    (
        "brain/x.py",
        "from dodaios.ui.web import *\n",
        "from dodaios.ui.web import *",
    ),
    (
        "brain/x.py",
        "from ..ui.web.provider_spec import get_spec\n",
        "from dodaios.ui.web.provider_spec",
    ),
    (
        "brain/x.py",
        "from ..ui.web import provider_spec\n",
        "from dodaios.ui.web import provider_spec",
    ),
    (
        "brain/deep/x.py",
        "from ...ui.web import provider_spec\n",
        "from dodaios.ui.web import provider_spec",
    ),
    (
        "brain/deep/x.py",
        "from ...ui.web.provider_spec import get_spec\n",
        "from dodaios.ui.web.provider_spec",
    ),
    (
        "brain/x.py",
        "def f():\n    from dodaios.ui.web.provider_spec import get_spec\n",
        "from dodaios.ui.web.provider_spec",
    ),
    (
        "brain/x.py",
        "def f():\n    import dodaios.ui.web.provider_spec\n",
        "import dodaios.ui.web.provider_spec",
    ),
    (
        "brain/x.py",
        "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n"
        "    from dodaios.ui.web.provider_spec import ProviderSpec\n",
        "from dodaios.ui.web.provider_spec",
    ),
    (
        "brain/x.py",
        "try:\n    from dodaios.ui.web.provider_spec import PROVIDERS\n"
        "except ImportError:\n    PROVIDERS = ()\n",
        "from dodaios.ui.web.provider_spec",
    ),
    (
        "brain/x.py",
        "import importlib\nx = importlib.import_module('dodaios.ui.web.provider_spec')\n",
        "import_module(",
    ),
    (
        "__main__.py",
        "from dodaios.ui.web.provider_spec import PROVIDERS\n",
        "from dodaios.ui.web.provider_spec",
    ),
    (
        "self_build/x.py",
        "def f():\n    from dodaios.ui.web.provider_families import family_of\n",
        "from dodaios.ui.web.provider_families",
    ),
    (
        "brain/x.py",
        "from dodaios.ui.web import provider_families\n",
        "from dodaios.ui.web import provider_families",
    ),
    (
        "brain/x.py",
        "from ..ui.web.provider_families import build_families\n",
        "from dodaios.ui.web.provider_families",
    ),
    (
        "channels/x.py",
        "def f():\n    from dodaios.ui.web.schema import event_to_ws_envelope\n",
        "from dodaios.ui.web.schema",
    ),
    (
        "channels/x.py",
        "from dodaios.ui.web import schema\n",
        "from dodaios.ui.web import schema",
    ),
    (
        "channels/x.py",
        "from ..ui.web.schema import WSCommand\n",
        "from dodaios.ui.web.schema",
    ),
    (
        "channels/x.py",
        "import dodaios.ui.web.schema\n",
        "import dodaios.ui.web.schema",
    ),
    (
        "channels/x.py",
        "from dodaios.ui.web import event_to_ws_envelope\n",
        "from dodaios.ui.web import event_to_ws_envelope",
    ),
    (
        "channels/x.py",
        "import importlib\nx = importlib.import_module('dodaios.ui.web.schema')\n",
        "import_module(",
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
    found = _tree(tmp_path, {"brain/__init__.py": "from ..ui.web import provider_spec\n"})
    assert [(m, t) for m, _l, t in found] == [
        ("dodaios.brain", "from dodaios.ui.web import provider_spec")
    ]


def test_the_catalogue_package_and_other_ui_imports_are_not_a_hit(tmp_path: Path) -> None:
    found = _tree(
        tmp_path,
        {
            "brain/ok.py": (
                "from dodaios.providers.catalog import PROVIDERS\n"
                "from dodaios.providers import catalog\n"
                "from dodaios.providers.families import family_of\n"
                "from dodaios.ui.web import launcher\n"
                "from dodaios.desktop_shell import icon_utils\n"
                "from dodaios.ui import tray\n"
                "from dodaios.channels.ws_schema import event_to_ws_envelope\n"
                "from dodaios.channels import ws_schema\n"
                "from dodaios.ui.web import schemas_of_something_else\n"
                "text = 'dodaios.ui.web.provider_spec in a sentence'\n"
            ),
        },
    )
    assert found == []


def test_the_ui_package_itself_is_not_scanned(tmp_path: Path) -> None:
    found = _tree(
        tmp_path,
        {"ui/web/routes.py": "from dodaios.ui.web.provider_spec import PROVIDERS\n"},
    )
    assert found == []


def test_a_file_that_cannot_be_parsed_fails_instead_of_being_skipped(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match=r"brain/broken\.py cannot be parsed"):
        _tree(tmp_path, {"brain/broken.py": "def (:\n"})


_MOVED_FORMS: list[tuple[str, str, str]] = [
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
        "from dodaios.ui import foreground_grant as g\n",
        "from dodaios.ui import foreground_grant",
    ),
    (
        "autostart/x.py",
        "from ..ui.icon_utils import project_icon_path\n",
        "from dodaios.ui.icon_utils",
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
    (
        "cli/x.py",
        "def f():\n    from dodaios.ui.relauncher import finalize_pending_update\n",
        "from dodaios.ui.relauncher",
    ),
    ("terminal/x.py", "import dodaios.ui.relauncher as r\n", "import dodaios.ui.relauncher"),
    ("terminal/x.py", "from dodaios.ui import relauncher\n", "from dodaios.ui import relauncher"),
    (
        "cli/deep/x.py",
        "from ...ui.relauncher import UPDATE_RESULT_FILENAME\n",
        "from dodaios.ui.relauncher",
    ),
    (
        "terminal/x.py",
        "import importlib\nx = importlib.import_module('dodaios.ui.relauncher')\n",
        "import_module(",
    ),
    (
        "__main__.py",
        "def f():\n    from dodaios.ui.relauncher import main\n",
        "from dodaios.ui.relauncher",
    ),
    (
        "terminal/x.py",
        "def f():\n    from dodaios.ui.desktop_log import desktop_log_path\n",
        "from dodaios.ui.desktop_log",
    ),
    ("cli/x.py", "from dodaios.ui import native_dialog\n", "from dodaios.ui import native_dialog"),
    (
        "cli/x.py",
        "import dodaios.ui.native_dialog as d\n",
        "import dodaios.ui.native_dialog",
    ),
    (
        "marketplace/x.py",
        "from dodaios.ui.looks.manifest import LOOK_ID_RE\n",
        "from dodaios.ui.looks.manifest",
    ),
    (
        "marketplace/x.py",
        "def f():\n    from dodaios.ui.looks.install import allowed_url\n",
        "from dodaios.ui.looks.install",
    ),
    ("marketplace/x.py", "from dodaios.ui.looks import loader\n", "from dodaios.ui.looks"),
    ("marketplace/x.py", "from dodaios.ui import looks\n", "from dodaios.ui import looks"),
    ("marketplace/x.py", "import dodaios.ui.looks.install\n", "import dodaios.ui.looks.install"),
    (
        "marketplace/x.py",
        "from ..ui.looks.install import MAX_ARCHIVE_BYTES\n",
        "from dodaios.ui.looks.install",
    ),
    (
        "marketplace/x.py",
        "import importlib\nx = importlib.import_module('dodaios.ui.looks.manifest')\n",
        "import_module(",
    ),
]


@pytest.mark.parametrize(("path", "source", "expected"), _MOVED_FORMS)
def test_every_import_form_of_a_moved_helper_is_found(
    tmp_path: Path, path: str, source: str, expected: str
) -> None:
    found = _tree(tmp_path, {path: source})
    assert len(found) == 1, found
    module, _line, text = found[0]
    assert module == "dodaios." + path.removesuffix(".py").replace("/", ".")
    assert text.startswith(expected)


def test_the_real_places_of_the_moved_helpers_are_not_a_hit(tmp_path: Path) -> None:
    found = _tree(
        tmp_path,
        {
            "autostart/ok.py": (
                "from dodaios.desktop_shell.icon_utils import project_icon_path\n"
                "from dodaios.desktop_shell import msix_redirection\n"
                "from dodaios.platform.foreground_grant import allow_foreground\n"
                "from dodaios.desktop_shell.relauncher import spawn_detached\n"
                "from dodaios.desktop_shell import relauncher\n"
                "from dodaios.desktop_shell.desktop_log import desktop_log_path\n"
                "from dodaios.desktop_shell import native_dialog\n"
                "from dodaios.looks.manifest import LOOK_ID_RE\n"
                "from dodaios.looks import install, loader\n"
                "text = 'dodaios.ui.icon_utils in a sentence'\n"
            ),
        },
    )
    assert found == []

"""The package-interface gate: private cross-package imports and declared interfaces."""

from __future__ import annotations

import importlib.util
import json
import sys
import textwrap
from pathlib import Path

import pytest

_CI = Path(__file__).resolve().parents[3] / "scripts" / "ci"
sys.path.insert(0, str(_CI))


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, _CI / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    sys.modules[name] = mod  # worker processes pickle functions by module name
    spec.loader.exec_module(mod)
    return mod


gate = _load("check_package_interfaces")
imports = gate.p


def _tree(root: Path, files: dict[str, str]) -> Path:
    for rel, source in files.items():
        path = root / "dodaios" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(source), encoding="utf-8")
    for pkg in {Path(rel).parts[0] for rel in files if "/" in rel}:
        init = root / "dodaios" / pkg / "__init__.py"
        if not init.exists():
            init.write_text("", encoding="utf-8")
    (root / "dodaios" / "__init__.py").touch()
    return root


def _counts(root: Path) -> dict[str, int]:
    return imports.private_counts(imports.scan_imports(root))


def test_all_four_private_import_shapes_are_reported(tmp_path: Path) -> None:
    root = _tree(
        tmp_path,
        {
            "a/_impl.py": "def f(): ...\n",
            "a/api.py": "def _hidden(): ...\n",
            "b/mod.py": """
                from dodaios.a._impl import f
                from dodaios.a.api import _hidden

                def later():
                    from dodaios.a import _impl
                    from dodaios.a.api import _hidden as other
                    return _impl, other
            """,
        },
    )
    assert _counts(root) == {
        "dodaios/b/mod.py::private-module::module::dodaios.a._impl": 1,
        "dodaios/b/mod.py::private-module::function::dodaios.a._impl": 1,
        "dodaios/b/mod.py::private-name::module::dodaios.a.api:_hidden": 1,
        "dodaios/b/mod.py::private-name::function::dodaios.a.api:_hidden": 1,
    }


def test_allowed_imports_are_not_reported(tmp_path: Path) -> None:
    root = _tree(
        tmp_path,
        {
            "a/_impl.py": "x = 1\n",
            "a/api.py": "def pub(): ...\ndef _hidden(): ...\n__all__ = []\n",
            "a/inside.py": """
                from dodaios.a._impl import x
                from dodaios.a.api import _hidden
                from . import _impl
                from ._impl import x as y
            """,
            "b/mod.py": """
                from typing import TYPE_CHECKING

                from dodaios.a.api import pub
                from dodaios.a import api
                from dodaios import __version__
                import dodaios.a.api

                if TYPE_CHECKING:
                    from dodaios.a._impl import x
                    from dodaios.a.api import _hidden
            """,
            "tests/test_x.py": "from dodaios.a._impl import x\n",
        },
    )
    assert _counts(root) == {}


def test_relative_and_plain_import_forms_that_cross_a_package(tmp_path: Path) -> None:
    root = _tree(
        tmp_path,
        {
            "a/_impl.py": "x = 1\n",
            "a/sub/_deep.py": "y = 1\n",
            "b/mod.py": """
                from ..a._impl import x
                import dodaios.a._impl
                import dodaios.a.sub._deep as deep
            """,
        },
    )
    assert _counts(root) == {
        "dodaios/b/mod.py::private-module::module::dodaios.a._impl": 2,
        "dodaios/b/mod.py::private-module::module::dodaios.a.sub._deep": 1,
    }


def test_bom_is_tolerated(tmp_path: Path) -> None:
    root = _tree(tmp_path, {"a/_impl.py": "x = 1\n"})
    (root / "dodaios" / "b").mkdir()
    (root / "dodaios" / "b" / "mod.py").write_bytes(b"\xef\xbb\xbffrom dodaios.a._impl import x\n")
    assert _counts(root) == {"dodaios/b/mod.py::private-module::module::dodaios.a._impl": 1}


@pytest.mark.parametrize(
    "payload",
    [b"def broken(:\n", b"x = '\xff\xfe'\n", b"\x00\n"],
    ids=["syntax-error", "not-utf8", "null-byte"],
)
def test_unreadable_or_unparsable_file_fails_loudly(tmp_path: Path, payload: bytes) -> None:
    root = _tree(tmp_path, {"a/ok.py": "x = 1\n"})
    (root / "dodaios" / "a" / "bad.py").write_bytes(payload)
    with pytest.raises(RuntimeError, match=r"dodaios/a/bad\.py"):
        _counts(root)


def test_gate_exits_non_zero_when_a_file_cannot_be_parsed(tmp_path, monkeypatch, capsys) -> None:
    root = _tree(tmp_path, {"a/ok.py": "x = 1\n"})
    (root / "dodaios" / "a" / "bad.py").write_text("def broken(:\n", encoding="utf-8")
    monkeypatch.setattr(gate, "scan", lambda: _counts(root))
    monkeypatch.setattr(gate, "check_interfaces", lambda: [])
    assert gate.main(["--all"]) != 0
    assert "cannot be parsed" in capsys.readouterr().err


def test_baseline_key_survives_line_shifts_and_new_imports_fail(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(gate.r, "CI_DIR", tmp_path)
    root = _tree(
        tmp_path / "t",
        {"a/_impl.py": "x = 1\n", "b/mod.py": "from dodaios.a._impl import x\n"},
    )
    baseline = tmp_path / gate._BASELINE
    baseline.write_text(json.dumps({"files": _counts(root)}), encoding="utf-8")
    monkeypatch.setattr(gate, "check_interfaces", lambda: [])
    monkeypatch.setattr(gate, "scan", lambda: _counts(root))
    assert gate.main(["--all"]) == 0
    mod = root / "dodaios" / "b" / "mod.py"
    mod.write_text("# a comment\n\n\n" + mod.read_text(encoding="utf-8"), encoding="utf-8")
    assert gate.main(["--all"]) == 0
    mod.write_text(mod.read_text(encoding="utf-8") + "from dodaios.a._impl import x as z\n")
    assert gate.main(["--all"]) == 1


def test_update_refuses_to_add_a_private_import(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(gate.r, "CI_DIR", tmp_path)
    (tmp_path / gate._BASELINE).write_text('{"files": {"x.py::private-name::module::a:_b": 1}}')
    root = _tree(
        tmp_path / "t", {"a/_impl.py": "x = 1\n", "b/mod.py": "from dodaios.a._impl import x\n"}
    )
    monkeypatch.setattr(gate, "check_interfaces", lambda: [])
    monkeypatch.setattr(gate, "scan", lambda: _counts(root))
    assert gate.main(["--update"]) == 1


def test_the_gate_keeps_its_ratchet_when_another_test_reloads_the_module(
    tmp_path, monkeypatch
) -> None:
    """Other test files load ``_ratchet`` again; patching that copy would miss the gate."""
    monkeypatch.setitem(sys.modules, "_ratchet", gate.r)
    real = _CI / gate._BASELINE
    before = real.read_bytes()
    assert _load("_ratchet") is not gate.r
    monkeypatch.setattr(gate.r, "CI_DIR", tmp_path)
    (tmp_path / gate._BASELINE).write_text('{"files": {"x.py": 2}}', encoding="utf-8")
    monkeypatch.setattr(gate, "check_interfaces", lambda: [])
    monkeypatch.setattr(gate, "scan", lambda: {"x.py": 1})
    assert gate.main(["--update"]) == 0
    written = json.loads((tmp_path / gate._BASELINE).read_text(encoding="utf-8"))
    assert written["files"] == {"x.py": 1}
    assert real.read_bytes() == before


# ---- declared interfaces ---------------------------------------------------------


_GOOD = {
    "a/__init__.py": """
        from typing import TYPE_CHECKING, Any

        from dodaios import lazy_attr, lazy_names

        from .eager import Eager

        __all__ = ["Eager", "Lazy", "sub"]

        if TYPE_CHECKING:
            from dodaios.a.lazy_mod import Lazy

        _LAZY = {"Lazy": "lazy_mod"}

        def __getattr__(name: str) -> Any:
            return lazy_attr(__name__, _LAZY, name)
    """,
    "a/eager.py": "class Eager: ...\n",
    "a/lazy_mod.py": "class Lazy: ...\n",
    "a/sub.py": "x = 1\n",
}


def _problems(root: Path) -> list[str]:
    return gate.check_interfaces(root, ("a",))


def test_a_sound_interface_has_no_problems(tmp_path: Path) -> None:
    assert _problems(_tree(tmp_path, dict(_GOOD))) == []


@pytest.mark.parametrize(
    ("change", "expect"),
    [
        ({"a/lazy_mod.py": "class Other: ...\n"}, "cannot be proven"),
        (
            {"a/lazy_mod.py": "from dodaios.b import Lazy\n", "b/__init__.py": "Lazy = 1\n"},
            "foreign",
        ),
        ({"a/lazy_mod.py": "from .eager import *\n"}, "dynamic"),
        (
            {
                "a/lazy_mod.py": "from typing import TYPE_CHECKING\n"
                "if TYPE_CHECKING:\n    Lazy = 1\n"
            },
            "typeonly",
        ),
    ],
    ids=["undefined", "re-exported-from-another-package", "star-import", "type-only"],
)
def test_lazy_name_that_is_not_defined_in_the_package_fails(tmp_path, change, expect) -> None:
    errors = _problems(_tree(tmp_path, {**_GOOD, **change}))
    assert errors and any(expect in e for e in errors)


def test_lazy_table_must_match_all_and_type_checking(tmp_path: Path) -> None:
    init = _GOOD["a/__init__.py"]
    missing_all = init.replace('"Lazy", ', "")
    assert any(
        "not in `__all__`" in e
        for e in _problems(_tree(tmp_path / "1", {**_GOOD, "a/__init__.py": missing_all}))
    )
    no_tc = init.replace("from dodaios.a.lazy_mod import Lazy", "pass")
    assert any(
        "TYPE_CHECKING" in e
        for e in _problems(_tree(tmp_path / "2", {**_GOOD, "a/__init__.py": no_tc}))
    )
    bad_target = init.replace('"lazy_mod"', '"nowhere"')
    assert any(
        "not a module" in e
        for e in _problems(_tree(tmp_path / "3", {**_GOOD, "a/__init__.py": bad_target}))
    )


def test_lazy_name_must_not_hide_a_submodule_or_an_eager_name(tmp_path: Path) -> None:
    init = _GOOD["a/__init__.py"]
    hides = init.replace('"Lazy": "lazy_mod"', '"Lazy": "lazy_mod", "sub": "sub"').replace(
        "import Lazy", "import Lazy, sub"
    )
    errors = _problems(_tree(tmp_path / "1", {**_GOOD, "a/__init__.py": hides}))
    assert any("hides the submodule" in e for e in errors)
    shadow = init.replace('"Lazy": "lazy_mod"', '"Lazy": "lazy_mod", "Eager": "lazy_mod"').replace(
        "import Lazy", "import Lazy, Eager"
    )
    errors = _problems(_tree(tmp_path / "2", {**_GOOD, "a/__init__.py": shadow}))
    assert any("bound eagerly" in e for e in errors)


def test_all_name_nobody_provides_fails(tmp_path: Path) -> None:
    init = _GOOD["a/__init__.py"].replace('"sub"]', '"sub", "ghost"]')
    errors = _problems(_tree(tmp_path, {**_GOOD, "a/__init__.py": init}))
    assert any("'ghost'" in e and "not provided" in e for e in errors)


def test_non_literal_all_fails(tmp_path: Path) -> None:
    init = _GOOD["a/__init__.py"].replace('["Eager", "Lazy", "sub"]', "sorted(['Eager'])")
    assert any("literal" in e for e in _problems(_tree(tmp_path, {**_GOOD, "a/__init__.py": init})))


def test_repository_interfaces_hold_and_cover_fifteen_packages() -> None:
    assert len(gate.INTERFACE_PACKAGES) == 15
    assert gate.check_interfaces() == []

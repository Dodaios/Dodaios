"""The catalogue lives in ``dodaios.providers``; the old UI path gives the same objects.

Every public name must be the very same object through both paths, in a fresh
interpreter and in every import order, and nothing may exist twice: no copy of a table,
no wrapper, no second class. The new package must depend on core and nothing above it.
"""

from __future__ import annotations

import ast
import itertools
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.unit.providers import record

_REPO = Path(__file__).resolve().parents[3]

OLD = "dodaios.ui.web.provider_spec"
NEW = "dodaios.providers.catalog"
FAMILIES = "dodaios.providers.polish_families"
CLIENT = "dodaios.dictation.polish_client"

PUBLIC = [
    "DICTATION_FAMILY_BY_SPEC_ID",
    "DICTATION_SPEC_ID_BY_FAMILY",
    "PROVIDERS",
    "AltCredential",
    "AuthMode",
    "Billing",
    "ProviderSpec",
    "Tier",
    "all_secret_keys",
    "dictation_family_id",
    "dictation_spec_id",
    "get_spec",
    "provider_billing",
    "secret_slot_consumers",
]

_PROBE = """
import importlib, json, sys
for name in {order!r}:
    importlib.import_module(name)
old = sys.modules[{old!r}]
new = sys.modules[{new!r}]
client = sys.modules[{client!r}]
families = sys.modules[{families!r}]
print("PROBE " + json.dumps({{
    "same": [n for n in {public!r} if getattr(old, n) is getattr(new, n)],
    "families": client.POLISH_FAMILIES is families.POLISH_FAMILIES,
    "family_class": client.PolishFamily is families.PolishFamily,
    "rows": all(a is b for a, b in zip(client.POLISH_FAMILIES, families.POLISH_FAMILIES)),
    "catalog_uses_the_rows": new.POLISH_FAMILIES is families.POLISH_FAMILIES,
    "get_spec_module": new.get_spec.__module__,
    "provider_spec_module": old.ProviderSpec.__module__,
    "family_module": families.PolishFamily.__module__,
}}))
"""


def _run(code: str) -> object:
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(_REPO),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=dict(os.environ, PYTHONIOENCODING="utf-8"),
        timeout=300,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr[-2000:]
    line = next(x for x in proc.stdout.splitlines() if x.startswith("PROBE "))
    return json.loads(line[len("PROBE ") :])


@pytest.mark.parametrize(
    "order",
    [
        pytest.param(order, id=" > ".join(n.rsplit(".", 1)[1] for n in order))
        for order in itertools.permutations((OLD, NEW, CLIENT, FAMILIES))
    ],
)
def test_both_paths_give_the_same_objects_in_every_import_order(order: tuple[str, ...]) -> None:
    probe = _run(
        _PROBE.format(
            order=list(order), old=OLD, new=NEW, client=CLIENT, families=FAMILIES, public=PUBLIC
        )
    )
    assert isinstance(probe, dict)
    assert probe["same"] == PUBLIC
    assert probe["families"] is True
    assert probe["family_class"] is True
    assert probe["rows"] is True
    assert probe["catalog_uses_the_rows"] is True
    assert probe["get_spec_module"] == NEW
    assert probe["provider_spec_module"] == NEW
    assert probe["family_module"] == FAMILIES


def test_the_old_module_holds_no_state_of_its_own() -> None:
    import dodaios.providers.catalog as new
    import dodaios.ui.web.provider_spec as old

    own = {n for n in vars(old) if not n.startswith("__")}
    assert own == set(PUBLIC) | {"annotations"}
    assert set(old.__all__) == set(PUBLIC)
    for name in PUBLIC:
        assert getattr(old, name) is getattr(new, name), name
    tree = ast.parse(Path(old.__file__).read_text(encoding="utf-8-sig"))
    kinds = {type(node).__name__ for node in tree.body}
    assert kinds <= {"Expr", "ImportFrom", "Assign"}, kinds


def test_a_change_through_one_path_is_seen_through_the_other(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import dodaios.providers.catalog as new
    import dodaios.ui.web.provider_spec as old

    monkeypatch.setitem(old.DICTATION_SPEC_ID_BY_FAMILY, "made-up", "made-up-polish")
    assert new.DICTATION_SPEC_ID_BY_FAMILY["made-up"] == "made-up-polish"
    monkeypatch.setitem(new.DICTATION_FAMILY_BY_SPEC_ID, "made-up-polish", "made-up")
    assert old.dictation_family_id("made-up-polish") == "made-up"
    first_two = new.PROVIDERS[:2]
    monkeypatch.setattr(new, "PROVIDERS", first_two)
    assert new.get_spec(first_two[0].id) is first_two[0]
    assert new.get_spec("claude-api") is None
    assert old.get_spec("claude-api") is None
    assert old.all_secret_keys() == {k for s in first_two for k in s.secret_keys}
    # the old name still holds the unpatched tuple: a patch must target the catalogue module
    assert len(old.PROVIDERS) == 44


def test_the_catalogue_needs_neither_the_ui_nor_dictation() -> None:
    code = (
        "import sys, json\n"
        f"import {NEW}\n"
        "bad = sorted(n for n in sys.modules if n.startswith(('dodaios.ui', 'dodaios.dictation'))"
        " or n == 'dodaios.brain')\n"
        "print('PROBE ' + json.dumps(bad))\n"
    )
    assert _run(code) == []


def _imports(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, f"{path.name}: relative import"
            found.append(node.module or "")
    return found


def test_the_package_imports_core_and_itself_and_nothing_else() -> None:
    allowed = ("dodaios.core", "dodaios.providers")
    stdlib = set(sys.stdlib_module_names) | {"__future__"}
    files = sorted((_REPO / "dodaios" / "providers").glob("*.py"))
    assert [f.name for f in files] == ["__init__.py", "catalog.py", "polish_families.py"]
    for path in files:
        for module in _imports(path):
            top = module.split(".")[0]
            assert top in stdlib or module.startswith(allowed), f"{path.name}: {module}"


def test_every_definition_exists_once() -> None:
    root = _REPO / "dodaios"
    new_source = (root / "providers" / "catalog.py").read_text(encoding="utf-8")
    old_source = (root / "ui" / "web" / "provider_spec.py").read_text(encoding="utf-8-sig")
    for definition in ("class ProviderSpec", "class AltCredential", "\nPROVIDERS: tuple"):
        assert new_source.count(definition) == 1, definition
        assert old_source.count(definition) == 0, definition
    families = (root / "providers" / "polish_families.py").read_text(encoding="utf-8")
    client = (root / "dictation" / "polish_client.py").read_text(encoding="utf-8")
    assert families.count("class PolishFamily") == 1
    assert families.count("POLISH_FAMILIES: Final") == 1
    assert client.count("class PolishFamily") == 0
    assert client.count("POLISH_FAMILIES: Final") == 0


def test_the_records_were_taken_from_the_catalogue_module() -> None:
    assert record.catalogue().__name__ == NEW

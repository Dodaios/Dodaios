"""The Folio mutation check: its mutants still apply, cover every area, and plant cleanly."""

from __future__ import annotations

import importlib
import re
import sys
from collections import Counter
from pathlib import Path

import pytest

from scripts.ci import folio_mutation_check as check

ROOT = Path(__file__).resolve().parents[3]


def test_there_are_enough_mutants_in_every_area() -> None:
    areas = Counter(mutant.area for mutant in check.MUTANTS)
    assert len(check.MUTANTS) >= 10
    assert set(areas) == {"choice", "record", "goals", "lessons", "map", "judge"}
    assert all(count >= 2 for count in areas.values())
    assert len({mutant.name for mutant in check.MUTANTS}) == len(check.MUTANTS)


@pytest.mark.parametrize("mutant", check.MUTANTS, ids=lambda m: m.name)
def test_each_mutant_plants_into_the_code_as_it_is(mutant: check.Mutant, tmp_path: Path) -> None:
    """Its text is in its file exactly once (planting refuses anything else), and the
    planted copy still compiles: the fault it plants is the one it names."""
    copy = check.plant(mutant, check.SOURCE, tmp_path)
    planted = (copy / mutant.file).read_text(encoding="utf-8")
    assert mutant.find != mutant.replace
    assert mutant.replace in planted or not mutant.replace


@pytest.mark.parametrize("mutant", check.MUTANTS, ids=lambda m: m.name)
def test_each_mutant_names_tests_that_exist(mutant: check.Mutant) -> None:
    assert mutant.tests
    for test in mutant.tests:
        path, _, name = test.partition("::")
        assert f"def {name}(" in (ROOT / path).read_text(encoding="utf-8"), test


def test_planting_changes_only_the_copy(tmp_path: Path) -> None:
    mutant = check.MUTANTS[0]
    before = (check.SOURCE / mutant.file).read_text(encoding="utf-8")
    copy = check.plant(mutant, check.SOURCE, tmp_path)
    planted = (copy / mutant.file).read_text(encoding="utf-8")
    assert mutant.replace in planted and planted.count(mutant.find) == 0
    assert (check.SOURCE / mutant.file).read_text(encoding="utf-8") == before
    assert not list(copy.rglob("__pycache__"))


def test_a_mutant_that_no_longer_applies_is_refused(tmp_path: Path) -> None:
    gone = check.Mutant("gone", "goals", "goals.py", "no such text here", "x", ("t::t",), "-")
    with pytest.raises(ValueError, match="occurs 0 times"):
        check.plant(gone, check.SOURCE, tmp_path)


def test_the_redirect_loads_a_package_from_the_copy(tmp_path: Path) -> None:
    folder = tmp_path / "copy"
    folder.mkdir()
    (folder / "__init__.py").write_text("WHERE = 'copy'\n", encoding="utf-8")
    (folder / "part.py").write_text("VALUE = 42\n", encoding="utf-8")
    name = "folio_mutation_check_probe"
    finder = check.Redirect(name, folder)
    sys.meta_path.insert(0, finder)
    try:
        package = importlib.import_module(name)
        part = importlib.import_module(f"{name}.part")
        assert package.WHERE == "copy" and part.VALUE == 42
        assert Path(part.__file__ or "").parent == folder
    finally:
        sys.meta_path.remove(finder)
        for loaded in [m for m in sys.modules if m == name or m.startswith(f"{name}.")]:
            del sys.modules[loaded]


def test_only_changes_to_folio_or_its_harness_run_the_check() -> None:
    package = check.WATCHED[0]
    assert check.watched([package + "goals.py", "README.md"]) == [package + "goals.py"]
    assert check.watched(["tests/folio_world/driver.py"]) == ["tests/folio_world/driver.py"]
    assert check.watched(["tests/unit/folio/test_folio_world_scenarios.py"])
    assert check.watched(["tests\\folio_world\\truth.py"])
    assert check.watched(["tests/unit/folio/test_charter.py", "docs/folio.md"]) == []


def test_a_change_to_any_file_of_the_harness_runs_the_check() -> None:
    """Every file ``docs/folio-verification.md`` lists as the harness ("Where it lives"),
    the fake coding thread the world talks to included (#2376, item 6)."""
    doc = (ROOT / "docs" / "folio-verification.md").read_text(encoding="utf-8")
    section = doc.split("\n## Where it lives\n", 1)[1].split("\n## ", 1)[0]
    paths = re.findall(r"^\| `([^`]+)` \|", section, flags=re.MULTILINE)
    assert "tests/fakes/fake_folio_thread.py" in paths and len(paths) >= 10
    assert check.watched(paths) == paths


def test_a_change_to_a_test_that_judges_a_mutant_runs_the_check() -> None:
    """Weakening a test a mutant is judged by must not slip past the gate."""
    judges = sorted({test.partition("::")[0] for mutant in check.MUTANTS for test in mutant.tests})
    assert check.watched(judges) == judges


def test_the_gate_sees_what_the_static_gates_job_installs() -> None:
    """CI runs the gate with the static-gates job's light list (``ci.yml``) and the project
    without its dependencies; the end-to-end tests reach ``dodaios.society``, which imports
    aiosqlite (#2413)."""
    installed = check.gate_distributions()
    project = check.PACKAGE.partition(".")[0]
    assert {project, "pytest", "hypothesis", "fastapi", "aiosqlite"} <= installed
    assert "send2trash" not in installed


PROBE = """
import importlib
import importlib.util

import pytest

import dodaios.folio  # noqa: F401 - the worker runs only tests that load the copy


def test_what_the_static_gates_job_installs_imports():
    importlib.import_module("aiosqlite")


def test_what_it_does_not_install_is_missing():
    assert importlib.util.find_spec("send2trash") is None
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("send2trash")
"""


def test_a_test_the_gate_runs_cannot_import_what_ci_does_not_install(tmp_path: Path) -> None:
    """A test a mutant names that needs a package the static-gates job does not install
    fails in the gate here as it fails in CI, however much more is installed."""
    pytest.importorskip("send2trash")
    probe = tmp_path / "test_probe.py"
    probe.write_text(PROBE, encoding="utf-8")
    outcome = check.run_tests(None, [str(probe)])
    assert outcome.code == 0, outcome.tail

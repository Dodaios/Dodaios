"""The Folio mutation check: its mutants still apply, cover every area, and plant cleanly."""

from __future__ import annotations

import importlib
import sys
from collections import Counter
from pathlib import Path

import pytest

from dodaios.folio import record
from scripts.ci import folio_mutation_check as check

ROOT = Path(__file__).resolve().parents[3]


def test_there_are_enough_mutants_in_every_area() -> None:
    areas = Counter(mutant.area for mutant in check.MUTANTS)
    assert len(check.MUTANTS) >= 10
    assert set(areas) == {"choice", "record", "goals", "lessons", "map", "judge", "autopsy"}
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


def test_a_mutant_killed_by_a_name_its_text_lacks_was_never_planted(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A kill whose failure is the planted text's own NameError, ImportError or SyntaxError
    tested no rule: the mutant never ran, and the gate fails on it."""
    mutant = check.MUTANTS[0]
    crash = "    def window(...)\nE       NameError: name '_window' is not defined\n"
    assert check.NOT_PLANTED.search(crash)
    assert check.NOT_PLANTED.search("E   ModuleNotFoundError: No module named 'x'")
    assert not check.NOT_PLANTED.search("E       assert 2 == 3\nE        +  where NameError\n")
    broken = check.Outcome(mutant.name, check.KILLED, 1.0, "a::b", "NameError", crash, True)
    assert check._report([broken], [mutant]) is False
    assert "| NOT PLANTED |" in capsys.readouterr().out
    killed = check.Outcome(mutant.name, check.KILLED, 1.0, "a::b", "assert 2 == 3", "", False)
    assert check._report([killed], [mutant]) is True


@pytest.mark.parametrize(
    "name", ["NameError", "UnboundLocalError", "ImportError", "ModuleNotFoundError", "SyntaxError"]
)
def test_every_crash_the_docs_name_is_seen_as_not_planted(name: str) -> None:
    assert check.NOT_PLANTED.search(f"    x = y\nE       {name}: no such thing\n")
    assert not check.NOT_PLANTED.search(f"E       AssertionError: {name} was not raised\n")


def test_the_record_median_is_what_the_wiring_below_plants_into() -> None:
    """A plain test of ``record.median``: the target of the real runs below (the check loads
    ``dodaios.folio`` from its copy as this file is collected)."""
    assert record.median([3, 1, 2]) == 2.0


_TARGET = (
    "tests/unit/ci/test_folio_mutation_check.py"
    "::test_the_record_median_is_what_the_wiring_below_plants_into"
)
_MEDIAN = "    return float(statistics.median(values)) if values else 0.0\n"


@pytest.mark.parametrize(
    ("replace", "result"),
    [
        ("    return 0.0\n", "killed"),
        ("    raise NameError('planted')\n", "NOT PLANTED"),
        ("    from statistics import medain\n\n    return medain(values)\n", "NOT PLANTED"),
        ("    return float(statistics.median(values)) if values else valuez\n", "NOT PLANTED"),
        ("    return float(statistics.medain(values)) if values else 0.0\n", "NOT PLANTED"),
        ("    return float(statistics.median(values, 1)) if values else 0.0\n", "NOT PLANTED"),
    ],
    ids=["assertion", "name-error", "import-error", "undefined-name", "attribute", "call"],
)
def test_a_real_run_tells_a_planted_crash_from_a_kill(
    replace: str, result: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """The check end to end, over a copy of the package: a failed assertion kills; a crash
    of the planted text (an error the docs name, an attribute or a call raised on the
    planted line, or a name nothing defines, even on a line no test reaches, whose tests are
    then not run) is not planted, and fails the gate."""
    mutant = check.Mutant("wiring", "record", "record.py", _MEDIAN, replace, (_TARGET,), "-")
    outcome = check.run_tests(mutant, [_TARGET])
    assert check._report([outcome], [mutant]) is (result == "killed")
    assert f"| {result} |" in capsys.readouterr().out
    assert outcome.code == check.KILLED
    assert bool(outcome.failed) is ("valuez" not in replace), "a name nothing defines is not run"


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


def test_a_change_to_a_test_that_judges_a_mutant_runs_the_check() -> None:
    """Weakening a test a mutant is judged by must not slip past the gate."""
    judges = sorted({test.partition("::")[0] for mutant in check.MUTANTS for test in mutant.tests})
    assert check.watched(judges) == judges

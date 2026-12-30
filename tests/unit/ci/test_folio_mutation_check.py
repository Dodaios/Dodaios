"""The Folio mutation check: its mutants still apply, cover every area, and plant cleanly."""

from __future__ import annotations

import importlib
import json
import os
import subprocess
import sys
from collections import Counter
from importlib import metadata
from pathlib import Path

import pytest
import yaml
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from scripts.ci import folio_mutation_check as check

ROOT = Path(__file__).resolve().parents[3]


def test_there_are_enough_mutants_in_every_area() -> None:
    areas = Counter(mutant.area for mutant in check.MUTANTS)
    assert len(check.MUTANTS) >= 10
    assert set(areas) == {
        "choice",
        "record",
        "goals",
        "lessons",
        "map",
        "judge",
        "policy",
        "charter",
        "worth",
        "bets",
    }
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
    assert check.watched(["tests/unit/folio/test_research.py", "docs/folio.md"]) == []


def test_a_change_to_a_test_that_judges_a_mutant_runs_the_check() -> None:
    """Weakening a test a mutant is judged by must not slip past the gate."""
    judges = sorted({test.partition("::")[0] for mutant in check.MUTANTS for test in mutant.tests})
    assert check.watched(judges) == judges


# ------------------------------------------------------------------ the gate's own environment


def _gate_tools() -> list[str]:
    """What the ``folio-mutants`` job of ci.yml installs for the check: a light set, not
    the app's dependencies."""
    workflow = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    for step in workflow["jobs"]["folio-mutants"]["steps"]:
        given = step.get("with") or {}
        if str(step.get("uses", "")).endswith("install-locked") and given.get("tools-only"):
            return str(given["with"]).split()
    raise AssertionError("the folio-mutants job installs no light tool set")


def _with_requirements(names: list[str]) -> set[str]:
    """``names`` and everything they require, as installed here (no extras)."""
    found: set[str] = set()
    todo = list(names)
    while todo:
        name = canonicalize_name(todo.pop())
        if name in found:
            continue
        try:
            dist = metadata.distribution(name)
        except metadata.PackageNotFoundError:
            continue  # not installed here, so nothing of it can be imported either
        found.add(name)
        for line in dist.requires or ():
            wanted = Requirement(line)
            if wanted.marker is None or wanted.marker.evaluate({"extra": ""}):
                todo.append(wanted.name)
    return found


_MISSING = """
import importlib.abc, json, sys

class Missing(importlib.abc.MetaPathFinder):
    def __init__(self, names):
        self.names = names

    def find_spec(self, name, path=None, target=None):
        if name.partition(".")[0] in self.names:
            raise ModuleNotFoundError(f"No module named {name!r}", name=name)
        return None

sys.meta_path.insert(0, Missing(frozenset(json.loads(sys.argv[1]))))
import pytest

sys.exit(pytest.main(sys.argv[2:]))
"""


@pytest.mark.skipif(sys.platform != "linux", reason="the gate's job runs on ubuntu-latest only")
def test_the_unit_tests_mutants_are_judged_by_need_only_what_the_gate_installs(
    tmp_path: Path,
) -> None:
    """The gate runs where the gates job installed only its light tools. A test a mutant is
    judged by that imports more (say, a coding run reaching the coding threads' aiosqlite
    store) is red there before any mutant, and the gate fails (#2347). So they run here
    with every module the gates job would not have refused. The world harness is left to
    the gate itself, which runs it in minutes."""
    # The app itself goes in too, as the distribution of its package, but without its
    # requirements: those are what the light set leaves out.
    app = canonicalize_name(check.PACKAGE.partition(".")[0])
    allowed = _with_requirements(_gate_tools()) | {app}
    refused = sorted(
        top
        for top, dists in metadata.packages_distributions().items()
        if not {canonicalize_name(d) for d in dists} & allowed
        and top not in sys.stdlib_module_names
        and not (ROOT / top).exists()
        and not (ROOT / f"{top}.py").exists()
    )
    assert "aiosqlite" in refused or "aiosqlite" not in metadata.packages_distributions()
    plugins = [
        arg
        for point in metadata.entry_points(group="pytest11")
        if point.dist is not None and canonicalize_name(point.dist.name) in allowed
        for arg in ("-p", point.value.partition(":")[0])
    ]
    judges = sorted(
        {
            test
            for mutant in check.MUTANTS
            for test in mutant.tests
            if not test.startswith("tests/unit/folio/test_folio_world_")
        }
    )
    assert judges
    env = {key: value for key, value in os.environ.items() if key != "PYTEST_ADDOPTS"}
    done = subprocess.run(
        [sys.executable, "-c", _MISSING, json.dumps(refused), "-q", "-p", "no:cacheprovider"]
        + [f"--basetemp={tmp_path / 'judges'}", *plugins, *judges],
        cwd=ROOT,
        env={**env, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"},
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=900,
        check=False,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    assert done.returncode == 0, done.stdout[-4000:] + done.stderr[-2000:]


def test_a_ci_runner_judges_as_many_mutants_at_once_as_it_has_cores(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Nothing else shares a CI runner, and the gates job has 20 minutes for every gate."""
    monkeypatch.setattr(os, "cpu_count", lambda: 4)
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert check.default_jobs() == 4
    monkeypatch.delenv("GITHUB_ACTIONS")
    assert check.default_jobs() == check.JOBS == 2, "a shared machine stays usable"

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
from dodaios.folio import record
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
        "autopsy",
        "policy",
        "charter",
        "worth",
        "opportunities",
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


@pytest.mark.parametrize(
    ("code", "rule"),
    [
        ("def f():\n    return valuez\n", "F821"),
        ('__all__ = ["missing"]\n', "F822"),
        ("x = 1\n\n\ndef f():\n    print(x)\n    x = 2\n", "F823"),
    ],
    ids=["F821", "F822", "F823"],
)
def test_every_undefined_name_rule_the_docs_name_keeps_a_mutant_from_running(
    code: str, rule: str, tmp_path: Path
) -> None:
    """A name nothing defines (F821), one ``__all__`` names but nothing defines (F822), or a
    local read before it is set (F823): each is found before a mutant's tests run."""
    planted = tmp_path / "planted.py"
    planted.write_text(code, encoding="utf-8")
    assert rule in check.undefined_names(planted)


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
    assert check.watched(["tests/unit/folio/test_folio_runs.py", "docs/folio.md"]) == []


@pytest.mark.parametrize(
    ("case", "error"),
    [("missing", "exit 1"), ("failing", "exit 2"), ("absent", "cannot be started")],
    ids=["ruff-not-installed", "ruff-fails-silently", "no-such-executable"],
)
def test_the_planting_guard_never_reads_a_ruff_that_did_not_run_as_no_names(
    case: str, error: str, tmp_path: Path
) -> None:
    """Without ruff the guard would find no undefined name in any planted text, and a
    mutant killed by its own NameError would count as killed. So ruff that is not
    installed (this interpreter without its site-packages, as in a job that left ruff
    out), one that fails without a word, or no executable at all stops the check."""
    planted = tmp_path / "planted.py"
    planted.write_text("def f():\n    return valuez\n", encoding="utf-8")
    silent = tmp_path / "ruff_fails.py"
    silent.write_text("import sys\n\nsys.exit(2)\n", encoding="utf-8")
    ruff = {
        "missing": (sys.executable, "-I", "-S", "-m", "ruff"),
        "failing": (sys.executable, str(silent)),
        "absent": (str(tmp_path / "no-such-ruff"),),
    }[case]
    with pytest.raises(RuntimeError, match="ruff is needed for the planting guard") as stopped:
        check.undefined_names(planted, ruff)
    assert error in str(stopped.value)


def test_the_planting_guard_runs_in_the_job_that_plants() -> None:
    """The ``folio-mutants`` job installs ruff, so the guard checks every planted text
    there before its tests run (``undefined_names`` raises without it)."""
    assert "ruff" in _gate_tools()


_PLANT_IN_CHECK = """
import json, sys, types
from pathlib import Path

find, replace, path = json.loads(sys.argv[1])
text = Path(path).read_text(encoding="utf-8")
assert text.count(find) == 1, "the check mutant no longer applies"
import scripts.ci
name = "scripts.ci.folio_mutation_check"
module = types.ModuleType(name)
module.__file__ = path
sys.modules[name] = module
exec(compile(text.replace(find, replace), path, "exec"), module.__dict__)
scripts.ci.folio_mutation_check = module
import pytest

sys.exit(pytest.main(sys.argv[2:]))
"""


@pytest.mark.parametrize("mutant", check.CHECK_MUTANTS, ids=lambda m: m.name)
def test_each_fault_planted_in_the_check_itself_fails_its_tests(
    mutant: check.Mutant, tmp_path: Path
) -> None:
    """A guard of the check is tested as Folio's rules are: planted in the check, the fault
    makes a test it names fail on an assertion, not on a name the planted text lacks."""
    path = ROOT / "scripts" / "ci" / mutant.file
    done = subprocess.run(  # noqa: S603 - our own interpreter
        [
            sys.executable,
            "-c",
            _PLANT_IN_CHECK,
            json.dumps([mutant.find, mutant.replace, str(path)]),
        ]
        + ["-q", "-p", "no:cacheprovider", f"--basetemp={tmp_path / 'planted'}", *mutant.tests],
        cwd=ROOT,
        env={key: value for key, value in os.environ.items() if key != "PYTEST_ADDOPTS"},
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
        check=False,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    assert done.returncode == 1, done.stdout[-3000:] + done.stderr[-2000:]
    assert "failed" in done.stdout and not check.NOT_PLANTED.search(done.stdout), done.stdout[
        -3000:
    ]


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

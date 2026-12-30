"""The Folio mutation check: its mutants still apply, cover every area, and plant cleanly."""

from __future__ import annotations

import importlib
import json
import os
import re
import subprocess
import sys
from collections import Counter
from importlib import metadata
from pathlib import Path
from typing import Any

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
    replace: str, result: str, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """The check end to end, over a copy of the package: a failed assertion kills; a crash
    of the planted text (an error the docs name, an attribute or a call raised on the
    planted line, or a name nothing defines, even on a line no test reaches, whose tests are
    then not run) is not planted, and fails the gate."""
    mutant = check.Mutant("wiring", "record", "record.py", _MEDIAN, replace, (_TARGET,), "-")
    unseen = check.unseen_file(check.gate_distributions(), tmp_path)
    outcome = check.run_tests(mutant, [_TARGET], unseen)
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
    assert check.watched(["tests/unit/folio/test_research.py", "docs/folio.md"]) == []


def test_a_change_to_any_file_of_the_harness_runs_the_check() -> None:
    """Every file ``docs/folio-verification.md`` lists as the harness ("Where it lives"),
    the fake coding thread the world talks to included (#2376, item 6)."""
    doc = (ROOT / "docs" / "folio-verification.md").read_text(encoding="utf-8")
    section = doc.split("\n## Where it lives\n", 1)[1].split("\n## ", 1)[0]
    paths = re.findall(r"^\| `([^`]+)` \|", section, flags=re.MULTILINE)
    assert "tests/fakes/fake_folio_thread.py" in paths and len(paths) >= 10
    assert check.watched(paths) == paths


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


@pytest.mark.parametrize(
    "changed",
    [
        ".github/workflows/ci.yml",
        "uv.lock",
        ".github/actions/install-locked/action.yml",
        "scripts/ci/install_locked.py",
        "scripts/native_crypto_index.py",
    ],
)
def test_a_change_to_what_ci_installs_for_the_gate_runs_it(
    changed: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The light list of :data:`GATE_STEP`, its pins in ``uv.lock`` and the action and
    scripts that install it decide what a test the gate runs may import: a pull request
    that changes any of them runs the gate as run_gates.py calls it (``--base`` only), or
    the next Folio change finds it red (#2413)."""
    monkeypatch.setattr(check, "changed_paths", lambda base: [changed, "README.md"])
    monkeypatch.setattr(check, "fingerprints_agree", lambda: (False, "stopped after the skip"))
    assert check.main(["--base", "origin/main"]) == 1
    assert "skipped" not in capsys.readouterr().out

    monkeypatch.setattr(check, "changed_paths", lambda base: ["README.md"])
    assert check.main(["--base", "origin/main"]) == 0
    assert "skipped" in capsys.readouterr().out


def test_a_red_baseline_prints_everything_its_run_printed(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The cause of a red baseline is often near the start of its run (a traceback while
    the guarding tests load, say ``database is locked``), so the gate prints the whole run
    to the job log, not only the end a mutant that was not killed gets."""
    printed = "the cause, at the start of the run\n" + "a later line\n" * 1000

    def run(args: list[str], hash_seed: str = "0") -> tuple[int, str]:
        return (0, "busy_life:1:1\n") if args == ["--fingerprint"] else (1, printed)

    monkeypatch.setattr(check, "_call", run)
    assert check.main(["--always"]) == 1
    assert len(check.Outcome("", 1, 0.0, "", "", printed).tail) < len(printed)
    assert f"the harness is red without a mutant (exit 1):\n{printed}" in capsys.readouterr().out


def test_every_file_the_gate_step_installs_with_is_watched() -> None:
    """The gate's install step (:data:`GATE_STEP`) uses a local action, the action runs a
    script, and that script imports another: each decides what the folio-mutants job
    installs for the gate, so each is watched, and one added to that chain must be too."""
    import yaml

    def load(path: str) -> Any:
        return yaml.safe_load((ROOT / path).read_text(encoding="utf-8"))

    steps = load(".github/workflows/ci.yml")["jobs"][check.GATE_JOB]["steps"]
    (step,) = [s for s in steps if s.get("name") == check.GATE_STEP]
    action = f"{str(step['uses']).removeprefix('./')}/action.yml"
    runs = " ".join(str(s.get("run", "")) for s in load(action)["runs"]["steps"])
    scripts = re.findall(r"scripts/[\w/]+\.py", runs)
    imported = [
        name.replace(".", "/") + ".py"
        for script in scripts
        for name in re.findall(
            r"^from (scripts\.[\w.]+) import", (ROOT / script).read_text(encoding="utf-8"), re.M
        )
    ]
    inputs = [action, *scripts, *imported]
    assert {"scripts/ci/install_locked.py", "scripts/native_crypto_index.py"} <= set(inputs)
    assert check.watched(inputs) == inputs


def test_the_gate_sees_what_the_static_gates_job_installs() -> None:
    """CI runs the gate with the folio-mutants job's light list (``ci.yml``) and the project
    without its dependencies; the end-to-end tests reach ``dodaios.society``, which imports
    aiosqlite (#2413)."""
    installed = check.gate_distributions().allowed
    project = check.PACKAGE.partition(".")[0]
    assert {project, "pytest", "hypothesis", "fastapi", "aiosqlite"} <= installed
    assert "send2trash" not in installed


#: A lock of the shape ``uv lock`` writes: forks, markers, extras and one unrelated package.
LOCK = """\
version = 1
[[package]]
name = "Tool"
version = "1.0"
dependencies = [
    { name = "needed" },
    { name = "windows_only", marker = "sys_platform == 'win32'" },
    { name = "styled", extra = ["fancy"] },
    { name = "forked", version = "1.0", marker = "python_full_version < '3.12'" },
    { name = "forked", version = "2.0", marker = "python_full_version >= '3.12'" },
]
[[package]]
name = "needed"
version = "3.0"
[[package]]
name = "windows-only"
version = "1.0"
[[package]]
name = "styled"
version = "1.0"
[package.optional-dependencies]
fancy = [{ name = "colours" }]
plain = [{ name = "unasked" }]
[[package]]
name = "colours"
version = "1.0"
[[package]]
name = "unasked"
version = "1.0"
[[package]]
name = "forked"
version = "1.0"
resolution-markers = ["python_full_version < '3.12'"]
[[package]]
name = "forked"
version = "2.0"
resolution-markers = ["python_full_version >= '3.12'"]
[[package]]
name = "unrelated"
version = "1.0"
"""
LINUX_311 = {"sys_platform": "linux", "python_version": "3.11", "python_full_version": "3.11.9"}
WINDOWS_313 = {"sys_platform": "win32", "python_version": "3.13", "python_full_version": "3.13.1"}


@pytest.mark.parametrize(
    ("environment", "expected"),
    [
        pytest.param(
            LINUX_311,
            {"tool": "1.0", "needed": "3.0", "styled": "1.0", "colours": "1.0", "forked": "1.0"},
            id="linux-3.11",
        ),
        pytest.param(
            WINDOWS_313,
            {
                **{"tool": "1.0", "needed": "3.0", "styled": "1.0", "colours": "1.0"},
                **{"windows-only": "1.0", "forked": "2.0"},
            },
            id="windows-3.13",
        ),
    ],
)
def test_the_gate_reads_what_ci_installs_from_the_lock(
    environment: dict[str, str], expected: dict[str, str]
) -> None:
    """``install_locked.py --tools-only --with tool`` installs the tool and what its locked
    version needs: a dependency whose marker does not hold is left out, an extra is
    followed only where a dependency asks for it, and a forked package by its marker."""
    import tomllib

    lock = tomllib.loads(LOCK)
    closure = check.locked_closure(lock, ["tool"], environment)
    assert {name: version for name, (version, _extras) in closure.items()} == expected
    assert closure["styled"][1] == {"fancy"}
    # A forked package on the list itself: the entry whose resolution markers hold.
    alone = check.locked_closure(lock, ["forked"], environment)
    assert alone == {"forked": (expected["forked"], frozenset())}


def gate_root(tmp_path: Path, workflow: str = "") -> Path:
    """A checkout with a light list of one tool and :data:`LOCK`."""
    listed = '          tools-only: "true"\n          with: tool\n'
    (tmp_path / ".github" / "workflows").mkdir(parents=True)
    (tmp_path / ".github" / "workflows" / "ci.yml").write_text(
        workflow
        or (
            f"jobs:\n  {check.GATE_JOB}:\n    steps:\n      - uses: actions/checkout\n"
            f"      - name: {check.GATE_STEP}\n        with:\n{listed}"
        ),
        encoding="utf-8",
    )
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "The_App"\n', encoding="utf-8")
    (tmp_path / "uv.lock").write_text(LOCK, encoding="utf-8")
    return tmp_path


def test_what_the_gate_allows_follows_the_lock_not_what_is_installed(tmp_path: Path) -> None:
    """The tool is installed at its locked version, whose metadata here asks for more than
    the lock holds: the lock says what CI installs. ``needed`` is installed at another
    version than the lock's: what that version needs (no marker, or one that holds) stays
    allowed and is named, since hiding it would fail a test for a reason CI never meets."""
    metadata = {
        "tool": ("1.0", ["otel-api>=1", "needed"]),
        "needed": (
            "3.1",
            ["drift-dep", "for-all; extra == 'all'", "never; sys_platform == 'nonexistent'"],
        ),
        "drift-dep": ("1.0", ["drift-dep-dep; python_version >= '3'"]),
    }
    gate = check.gate_distributions(
        gate_root(tmp_path), environment=LINUX_311, installed=metadata.get
    )
    locked = {"tool", "needed", "styled", "colours", "forked"}
    assert gate.allowed == {"the-app", *locked, "drift-dep", "drift-dep-dep"}
    assert gate.beyond == {"drift-dep", "drift-dep-dep"}
    assert gate.drift == ("needed 3.1 (uv.lock: 3.0)",)


@pytest.mark.parametrize(
    "workflow",
    [
        pytest.param(f"jobs:\n  lint:\n    steps:\n      - name: {check.GATE_STEP}\n", id="no-job"),
        pytest.param(
            f"jobs:\n  {check.GATE_JOB}:\n    steps:\n      - name: Other\n", id="no-step"
        ),
        pytest.param(
            f"jobs:\n  {check.GATE_JOB}:\n    steps:\n      - name: {check.GATE_STEP}\n"
            "        with:\n          tools-only: 'true'\n",
            id="no-list",
        ),
        pytest.param(
            f"jobs:\n  {check.GATE_JOB}:\n    steps:\n      - name: {check.GATE_STEP}\n"
            f"        with: {{with: tool}}\n      - name: {check.GATE_STEP}\n",
            id="two-steps",
        ),
    ],
)
def test_a_workflow_the_gate_cannot_read_stops_it_with_its_own_message(
    tmp_path: Path, workflow: str
) -> None:
    with pytest.raises(SystemExit, match=re.escape(check.GATE_STEP)):
        check.gate_distributions(gate_root(tmp_path, workflow), installed=lambda name: None)


PROBE = """
import importlib
import importlib.metadata
import importlib.util

import pytest

import dodaios.folio  # noqa: F401 - the worker runs only tests that load the copy


def test_what_the_static_gates_job_installs_imports():
    importlib.import_module("aiosqlite")


def test_what_it_does_not_install_is_missing():
    assert importlib.util.find_spec("send2trash") is None
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("send2trash")
    with pytest.raises(importlib.metadata.PackageNotFoundError):
        importlib.metadata.version("send2trash")
"""


def test_a_test_the_gate_runs_cannot_import_what_ci_does_not_install(tmp_path: Path) -> None:
    """A test a mutant names that needs a package the folio-mutants job does not install
    fails in the gate here as it fails in CI, however much more is installed."""
    pytest.importorskip("send2trash")
    probe = tmp_path / "test_probe.py"
    probe.write_text(PROBE, encoding="utf-8")
    unseen = check.unseen_file(check.gate_distributions(), tmp_path)
    outcome = check.run_tests(None, [str(probe)], unseen)
    assert outcome.code == 0, outcome.tail


LOADS = """
import importlib, json, sys

import dodaios.folio  # noqa: F401 - the worker runs only tests that load the copy


def test_the_tests_the_gate_runs_load():
    for name in {names!r}:
        importlib.import_module(name)
    loaded = {{
        name: module.__file__.endswith("__init__.py")
        for name, module in list(sys.modules.items())
        if name.partition(".")[0] in {tops!r}
        and getattr(module, "__file__", None)
    }}
    with open({out!r}, "w", encoding="utf-8") as stream:
        json.dump(loaded, stream)
"""


@pytest.mark.skipif(sys.platform != "linux", reason="the gate's job runs on ubuntu-latest only")
def test_every_module_the_gate_loads_is_watched(tmp_path: Path) -> None:
    """The gate runs the tests its mutants name where only the folio-mutants job's install
    is visible. A change to anything they load there (their conftests, every module they
    and those import when they load, the check itself) can turn it red: say an import of a
    package that install lacks. So every such file is watched, and one a later change adds
    to what they load must be too (#2413). A module imported only while a test runs, inside
    a function, is not followed (docs/folio-verification.md)."""
    files = sorted({test.partition("::")[0] for mutant in check.MUTANTS for test in mutant.tests})
    conftests = sorted(
        {
            (folder.relative_to(ROOT) / "conftest.py").as_posix()
            for file in files
            for folder in (ROOT / file).parents
            if folder.is_relative_to(ROOT) and (folder / "conftest.py").is_file()
        }
    )
    names = [path.removesuffix(".py").replace("/", ".") for path in conftests + files]
    assert "conftest" in names and "tests.unit.folio.test_folio_runs" in names
    out = tmp_path / "loaded.json"
    probe = tmp_path / "test_loads.py"
    tops = {"conftest", check.PACKAGE.partition(".")[0], "scripts", "tests"}
    probe.write_text(LOADS.format(names=names, tops=tops, out=str(out)), encoding="utf-8")
    unseen = check.unseen_file(check.gate_distributions(), tmp_path)
    outcome = check.run_tests(None, [str(probe)], unseen)
    assert outcome.code == 0, outcome.tail
    loaded = json.loads(out.read_text(encoding="utf-8"))
    assert {"tests.unit.folio.world", f"{check.PACKAGE}.store"} <= set(loaded)
    assert "learning_book_routes" in {name.rpartition(".")[2] for name in loaded}
    paths = sorted(
        name.replace(".", "/") + ("/__init__.py" if package else ".py")
        for name, package in loaded.items()
    )
    unwatched = [path for path in paths if path not in check.watched(paths)]
    assert unwatched == [], "add these to WATCHED in scripts/ci/folio_mutation_check.py"


def install(site: Path, name: str, files: dict[str, str]) -> None:
    """``files`` in ``site``, recorded as installed by the distribution ``name``."""
    info = site / f"{name.replace('-', '_')}-1.0.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name}\nVersion: 1.0\n")
    record = [*files, f"{info.name}/METADATA", f"{info.name}/RECORD"]
    (info / "RECORD").write_text("".join(f"{path},,\n" for path in record), encoding="utf-8")
    for path, text in files.items():
        (site / path).parent.mkdir(parents=True, exist_ok=True)
        (site / path).write_text(text, encoding="utf-8")


HIDING = """
import importlib, importlib.metadata as metadata, importlib.util, pathlib, sys
root, site, later = sys.argv[1:4]
sys.path[:0] = [root, site]
sys.path.append(later)
from scripts.ci import folio_mutation_check as check
allowed = frozenset({"ns-kept", "pns-kept"})
lacks = check.gate_job_lacks(allowed, metadata.distributions(path=[site]))
check.hide(check.load_unseen(check.save_unseen(lacks, pathlib.Path(site) / "unseen.json")))
import ns.kept


def found(name):
    try:
        return importlib.util.find_spec(name) is not None
    except ModuleNotFoundError:  # its parent package is not found either
        return False


names = ("ns", "ns.kept", "ns.gone", "gone_alone", "gone_ns", "gone_ns.part", "elsewhere")
names += ("pns", "pns.kept", "pns.gone")
seen = {name: found(name) for name in names}
assert importlib.import_module("elsewhere").WHERE == "later", "found further along the path"
listed = {dist.metadata["Name"] for dist in metadata.distributions(path=[site])}
print(sorted(name for name, found in seen.items() if found), sorted(listed))
"""


#: A namespace package of the older kind: each distribution installs this same file.
PKGUTIL_INIT = "from pkgutil import extend_path\n__path__ = extend_path(__path__, __name__)\n"


def test_the_gate_hides_a_distribution_by_its_own_files(tmp_path: Path) -> None:
    """Two distributions share the namespace ``ns``: the one CI installs stays importable,
    the module the other put into ``ns`` does not, nor a namespace only it holds. A module
    of the same name further along the path, which it did not install, is found. Two more
    share ``pns`` the pkgutil way, both installing ``pns/__init__.py``: a file an allowed
    distribution installed too stays visible, so ``pns.kept`` imports and ``pns.gone`` does
    not. What the gate hides goes to the workers through a file and comes back whole."""
    site, later = tmp_path / "site", tmp_path / "later"
    install(site, "ns-kept", {"ns/kept/__init__.py": ""})
    install(site, "ns-gone", {"ns/gone/__init__.py": "", "gone_ns/part/__init__.py": ""})
    install(site, "gone-alone", {"gone_alone.py": "", "elsewhere/__init__.py": "WHERE = 'site'"})
    install(site, "pns-kept", {"pns/__init__.py": PKGUTIL_INIT, "pns/kept.py": ""})
    install(site, "pns-gone", {"pns/__init__.py": PKGUTIL_INIT, "pns/gone.py": ""})
    (later / "elsewhere").mkdir(parents=True)
    (later / "elsewhere" / "__init__.py").write_text("WHERE = 'later'", encoding="utf-8")
    script = tmp_path / "hiding.py"
    script.write_text(HIDING, encoding="utf-8")
    done = subprocess.run(  # noqa: S603 - our own interpreter and script
        [sys.executable, str(script), str(ROOT), str(site), str(later)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    assert done.returncode == 0, done.stderr
    seen = "['elsewhere', 'ns', 'ns.kept', 'pns', 'pns.kept'] ['ns-kept', 'pns-kept']"
    assert done.stdout.split("\n")[0] == seen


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
    """The gate runs where the folio-mutants job installed only its light tools. A test a mutant is
    judged by that imports more (say, an app dependency the light set leaves out, such as
    send2trash) is red there before any mutant, and the gate fails (#2347). So they run here
    with every module the folio-mutants job would not have refused. The world harness is left to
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
    assert "send2trash" in refused or "send2trash" not in metadata.packages_distributions()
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

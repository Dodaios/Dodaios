"""The folio-mutants CI job: the mutation check split into shards, run when its lane is on.

Every mutant is judged in exactly one shard, the split is the same in every process, a
shard proves determinism and its own baseline before its mutants, and a mutant that
survives fails its shard. ``detect`` turns the job on from the check's own ``WATCHED``,
and the CI gate fails when a shard fails or when the job skips while its lane is on.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from scripts.ci import classify_changes, required_results
from scripts.ci import folio_mutation_check as check

ROOT = Path(__file__).resolve().parents[3]
JOB = "folio-mutants"


def _jobs() -> dict[str, Any]:
    return yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))["jobs"]


def _mutant(name: str) -> check.Mutant:
    return check.Mutant(name, "choice", "loop.py", "a", "b", (f"tests/t.py::test_{name}",), "-")


# ------------------------------------------------------------------ the split


@pytest.mark.parametrize("count", [1, 2, 3, 4, 7, 8, len(check.MUTANTS)])
def test_every_mutant_is_judged_in_exactly_one_shard(count: int) -> None:
    shards = [check.shard(check.MUTANTS, index, count) for index in range(1, count + 1)]
    names = [mutant.name for part in shards for mutant in part]
    assert sorted(names) == sorted(mutant.name for mutant in check.MUTANTS)
    assert len(names) == len(set(names))
    sizes = [len(part) for part in shards]
    assert max(sizes) - min(sizes) <= 1 and min(sizes) >= 1


def test_the_split_follows_the_names_not_their_order() -> None:
    mutants = [_mutant(name) for name in "gfedcba"]
    expected = [["a", "d", "g"], ["b", "e"], ["c", "f"]]
    for order in (mutants, mutants[::-1], [mutants[i] for i in (3, 0, 6, 1, 5, 2, 4)]):
        assert [[m.name for m in check.shard(order, i, 3)] for i in (1, 2, 3)] == expected


_SPLIT = """
import json, sys
sys.path.insert(0, sys.argv[1])
from scripts.ci import folio_mutation_check as check
print(json.dumps([[m.name for m in check.shard(check.MUTANTS, i, 4)] for i in range(1, 5)]))
"""


def test_the_split_is_the_same_in_every_process() -> None:
    """Each shard runs on its own runner: two processes with different hash seeds must
    give every mutant to the same shard, or one could be judged twice and another never."""

    def split(hash_seed: str) -> list[list[str]]:
        done = subprocess.run(  # noqa: S603 - our own interpreter and script
            [sys.executable, "-c", _SPLIT, str(ROOT)],
            cwd=ROOT,
            env={**os.environ, "PYTHONHASHSEED": hash_seed},
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
            check=False,
            creationflags=NO_WINDOW_CREATIONFLAGS,
        )
        assert done.returncode == 0, done.stderr
        return json.loads(done.stdout)

    assert (
        split("1")
        == split("2")
        == [[m.name for m in check.shard(check.MUTANTS, i, 4)] for i in range(1, 5)]
    )


@pytest.mark.parametrize("text", ["0/4", "5/4", "4", "1/0", "-1/4", "a/b", "1/4/2", "\u00b2/4"])
def test_a_shard_that_is_not_one_of_n_is_refused(text: str, gate: _Gate) -> None:
    with pytest.raises(SystemExit) as stopped:
        check.main(["--always", "--shard", text])
    assert stopped.value.code == 2 and gate.events == []


# ------------------------------------------------------------------ one shard's run


class _Gate:
    """``fingerprints_agree`` and ``run_tests`` stood in for: what a shard asked of them,
    in order (``events``), with the faults a test asks for."""

    def __init__(
        self, survivor: str = "", broken: str = "", red: bool = False, differ: bool = False
    ) -> None:
        self.survivor, self.broken, self.red, self.differ = survivor, broken, red, differ
        self.events: list[str] = []
        self.baseline: list[str] | None = None
        self.planted: list[str] = []

    def fingerprints_agree(self) -> tuple[bool, str]:
        self.events.append("fingerprints")
        return not self.differ, "busy_life:1:1\n--\nbusy_life:1:2"

    def run_tests(self, mutant: check.Mutant | None, tests: Any, unseen: Any) -> check.Outcome:
        if mutant is None:
            self.events.append("baseline")
            self.baseline = list(tests)
            return check.Outcome("(no mutant)", int(self.red), 0.0, "", "", "the tail")
        self.events.append(mutant.name)
        self.planted.append(mutant.name)
        code = {self.survivor: 0, self.broken: 2}.get(mutant.name, check.KILLED)
        return check.Outcome(mutant.name, code, 0.1, f"{mutant.tests[0]}", "", "the tail")


def _stand_in(monkeypatch: pytest.MonkeyPatch, **faults: Any) -> _Gate:
    stand_in = _Gate(**faults)
    monkeypatch.setattr(check, "fingerprints_agree", stand_in.fingerprints_agree)
    monkeypatch.setattr(check, "run_tests", stand_in.run_tests)
    return stand_in


@pytest.fixture
def gate(monkeypatch: pytest.MonkeyPatch) -> _Gate:
    return _stand_in(monkeypatch)


def test_a_shard_proves_determinism_and_its_own_baseline_then_runs_only_its_mutants(
    gate: _Gate, capsys: pytest.CaptureFixture[str]
) -> None:
    part = check.shard(check.MUTANTS, 2, 3)
    assert check.main(["--always", "--shard", "2/3", "--jobs", "1"]) == 0
    assert gate.events[:2] == ["fingerprints", "baseline"]
    assert sorted(gate.events[2:]) == sorted(mutant.name for mutant in part)
    assert gate.baseline == sorted({test for mutant in part for test in mutant.tests})
    out = capsys.readouterr().out
    assert f"shard 2/3: {len(part)} of {len(check.MUTANTS)} mutants" in out
    assert f"{len(part)} of {len(part)} mutants killed" in out


@pytest.mark.parametrize("how", ["survivor", "broken"])
def test_a_mutant_that_is_not_killed_fails_its_shard_and_only_its_shard(
    how: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    victim = check.shard(check.MUTANTS, 1, 2)[0]
    _stand_in(monkeypatch, **{how: victim.name})
    assert check.main(["--always", "--shard", "1/2", "--jobs", "1"]) == 1
    out = capsys.readouterr().out
    word = "SURVIVED" if how == "survivor" else "BROKEN (exit 2)"
    assert f"| {victim.name} | {victim.area} | {word} |" in out
    assert f"--- {victim.name} ({victim.breaks}) ---" in out
    assert check.main(["--always", "--shard", "2/2", "--jobs", "1"]) == 0


@pytest.mark.parametrize(
    ("fault", "seen", "said"),
    [
        ("differ", ["fingerprints"], "the harness is not deterministic"),
        ("red", ["fingerprints", "baseline"], "the harness is red without a mutant"),
    ],
)
def test_a_shard_whose_harness_is_not_sound_plants_nothing(
    fault: str,
    seen: list[str],
    said: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Worlds that differ between processes, or guarding tests red on the unmutated copy,
    would make a killed mutant mean nothing: the shard fails before it plants one."""
    stand_in = _stand_in(monkeypatch, **{fault: True})
    assert check.main(["--always", "--shard", "1/4", "--jobs", "1"]) == 1
    assert stand_in.events == seen and stand_in.planted == []
    assert said in capsys.readouterr().out


def test_an_empty_shard_fails_before_it_runs_anything(
    gate: _Gate, capsys: pytest.CaptureFixture[str]
) -> None:
    only = check.MUTANTS[0].name
    assert check.main(["--always", "--only", only, "--shard", "2/2"]) == 1
    assert "shard 2/2: 0 of 1 mutants" in capsys.readouterr().out
    assert gate.events == []
    assert check.main(["--always", "--only", only, "--shard", "1/2"]) == 0
    assert gate.planted == [only]


# ------------------------------------------------------------------ when CI runs it


def test_the_folio_lane_follows_what_the_check_watches_and_nothing_else() -> None:
    """One place says when the check runs: ``WATCHED``. A pipeline change turns every
    other lane on, not this one; a full run and an unknown change set do."""
    for entry in check.WATCHED:
        assert classify_changes.classify([entry])["folio"], entry
    samples = [
        ["dodaios/folio/loop.py"],
        ["jarvis/folio/loop.py"],
        ["tests\\folio_world\\truth.py"],
        ["README.md", "dodaios/core/config.py"],
        ["scripts/ci/run_gates.py"],
        [".github/workflows/ci.yml", "docs/folio.md"],
    ]
    for paths in samples:
        lanes = classify_changes.classify(paths)
        expected = bool(check.watched(classify_changes._normalize(paths)))
        assert lanes["folio"] is expected, paths
    assert classify_changes.classify(["jarvis/folio/loop.py"])["folio"] is True
    # Imported only inside a function by what the check runs: not watched (folio-verification.md).
    assert classify_changes.classify(["dodaios/society/store.py"])["folio"] is False
    pipeline = classify_changes.classify(["scripts/ci/run_gates.py"])
    assert pipeline["python"] and pipeline["full"] and not pipeline["folio"]
    both = classify_changes.classify(["scripts/ci/run_gates.py", "tests/folio_world/truth.py"])
    assert both["full"] and both["folio"]
    assert classify_changes.classify([])["folio"]
    assert classify_changes.classify(["README.md"], full=True)["folio"]
    assert not classify_changes.classify(["dodaios/folio/loop.py"], proven=True)["folio"]


def test_detect_still_classifies_with_the_standard_library_alone() -> None:
    """``detect`` runs the classifier on the runner's bare python3, before anything is
    installed, and every job waits for it. The lane reads ``watched()`` from the check, so
    the check, and what it imports at load, must load without a third-party package."""
    done = subprocess.run(  # noqa: S603 - our own interpreter
        [sys.executable, "-I", "-S", "-c", _STDLIB_ONLY, str(ROOT)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        check=False,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.split() == ["True", "False"]


_STDLIB_ONLY = """
import sys
sys.path.insert(0, sys.argv[1])
from scripts.ci import classify_changes
print(classify_changes.classify(["dodaios/folio/loop.py"])["folio"])
print(classify_changes.classify(["README.md"])["folio"])
"""


def _needs(lane: str, result: str | None) -> dict[str, Any]:
    flags = {name: "false" for name in classify_changes.LANES}
    flags.update(full="false", macos="false", release="false", proven="false", desktop_legs="none")
    flags["folio"] = lane
    needs: dict[str, Any] = {
        "detect": {"result": "success", "outputs": flags},
        "gates": {"result": "success"},
        "zizmor": {"result": "success"},
    }
    if result is not None:
        needs[JOB] = {"result": result}
    return needs


@pytest.mark.parametrize(
    ("lane", "result", "ok"),
    [
        ("true", "success", True),
        ("true", "skipped", False),
        ("true", None, False),
        ("true", "failure", False),
        ("true", "cancelled", False),
        ("false", "skipped", True),
        ("false", "failure", False),
        ("", "skipped", False),
    ],
)
def test_the_ci_gate_holds_the_job_to_its_lane(lane: str, result: str | None, ok: bool) -> None:
    """GitHub reports a matrix job as one result: ``failure`` when any shard failed,
    ``cancelled`` when one was (its timeout included), ``skipped`` when its ``if`` was
    false. A missing or malformed lane flag fails the gate too."""
    assert required_results.evaluate(_needs(lane, result), pipeline=True)["ok"] is ok


def test_the_job_runs_every_shard_on_its_lane_with_its_own_timeout() -> None:
    jobs = _jobs()
    job = jobs[JOB]
    assert jobs["detect"]["outputs"]["folio"] == "${{ steps.lanes.outputs.folio }}"
    assert job["needs"] == "detect"
    assert job["if"] == "needs.detect.outputs.folio == 'true'"
    assert JOB in jobs["gate"]["needs"] and required_results.LANE_JOBS["folio"] == {JOB}
    # One mutant that hangs is reported by the check (TIMEOUT_S) before the job is cut off:
    # set-up, fingerprints and baseline took about two minutes a shard, five are allowed.
    assert job["timeout-minutes"] * 60 >= check.TIMEOUT_S + 300
    # Every shard reports, and none is empty: the check fails an empty shard.
    assert job["strategy"]["fail-fast"] is False
    shards = job["strategy"]["matrix"]["shard"]
    assert shards == list(range(1, len(shards) + 1)) and 1 < len(shards) <= len(check.MUTANTS)
    (step,) = [s for s in job["steps"] if "folio_mutation_check.py" in s.get("run", "")]
    assert step["env"] == {"SHARD": "${{ matrix.shard }}", "SHARDS": "${{ strategy.job-total }}"}
    assert '--always --shard "$SHARD/$SHARDS"' in step["run"]


def test_static_gates_leave_the_check_to_its_job_and_run_gates_keeps_it_whole() -> None:
    (step,) = [s for s in _jobs()["gates"]["steps"] if "run_gates.py" in s.get("run", "")]
    assert "args=(--skip folio-mutants)" in step["run"]
    from scripts.ci import run_gates

    (gate,) = [g for g in run_gates._gates("") if g.name == JOB]
    assert gate.commands == ((run_gates.PY, "scripts/ci/folio_mutation_check.py"),)

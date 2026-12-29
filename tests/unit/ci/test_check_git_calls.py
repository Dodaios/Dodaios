"""The git-call gate finds each way to start git, and only that."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

_CI = Path(__file__).resolve().parents[3] / "scripts" / "ci"
sys.path.insert(0, str(_CI))
_spec = importlib.util.spec_from_file_location("check_git_calls", _CI / "check_git_calls.py")
assert _spec is not None and _spec.loader is not None
gate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gate)

HERE = "dodaios/area/mod.py"


@pytest.fixture
def tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A repository whose product is one module, which each test writes."""
    monkeypatch.setattr(gate.r, "REPO", tmp_path)
    path = tmp_path / HERE
    path.parent.mkdir(parents=True)
    return path


@pytest.mark.parametrize(
    "line",
    [
        "subprocess.run(['git', 'status'], cwd=folder)",
        "subprocess.run(('git', 'status'))",
        "subprocess.run(['/usr/bin/git', 'status'])",
        "argv = ['git', *args]",
        "my_runner(['git', 'log'], folder)",
        "asyncio.create_subprocess_exec('git', 'status')",
        "subprocess.run('git status', shell=True)",
        "os.system(f'git -C {folder} status')",
        "subprocess.Popen(['sh', '-c', 'git status'])",
        "subprocess.run([git, 'status'])",
        "subprocess.run([self._git_bin, 'status'])",
        "program = shutil.which('git') or 'git'",
        "argv = [*safe_git_prefix(), 'status']",
        "argv = [*git_safe.person_git_prefix(hooks=True), 'commit']",
        "import git",
        "from git.repo import Repo",
    ],
)
def test_a_start_of_git_is_found(tree: Path, line: str) -> None:
    tree.write_text(f"class Area:\n    def look(self, folder):\n        {line}\n")
    assert gate.scan() == [(HERE, "Area.look", 3)]


@pytest.mark.parametrize(
    "line",
    [
        "argv, env = passive_git(folder, ['status'])",
        "if shutil.which('git') is None or not shutil.which('git'): pass",
        "if shutil.which('git'): pass",
        "tools = ('git', 'node')",
        "subprocess.run(['gh', 'repo', 'view'])",
        "log.debug('git status failed: %s', exc)",
        "from . import git",
        "from .git import status",
    ],
)
def test_what_starts_no_git_is_left_alone(tree: Path, line: str) -> None:
    tree.write_text(f"def look(folder):\n    {line}\n")
    assert gate.scan() == []


def test_a_new_start_fails_until_its_place_has_a_reason(tree: Path) -> None:
    tree.write_text("class Area:\n    def look(self):\n        run(['git', 'status'])\n")
    refused = [f"{HERE}:3: Area.look starts git without passive_git"]
    assert gate.problems({}) == refused
    assert gate.problems({f"{HERE}::Area.look": "a reason"}) == []
    assert gate.problems({f"{HERE}::Area": "a reason"}) == []
    assert gate.problems({f"{HERE}::Area": " "}) == [f"{HERE}::Area: has no reason"]
    other = f"{HERE}::Area.other"
    stale = f"{other}: starts no git any more, remove its entry"
    assert gate.problems({other: "a reason"}) == [*refused, stale]


def test_the_helper_itself_is_not_judged(tree: Path) -> None:
    helper = tree.parents[1] / "core" / "git_safe.py"
    helper.parent.mkdir()
    helper.write_text("argv = ['git']\n")
    assert gate.scan() == []


def test_a_file_that_cannot_be_read_is_not_skipped(
    tree: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tree.write_text("import git\ndef broken(:\n")
    assert gate.main() == 2
    assert f"{HERE} cannot be parsed" in capsys.readouterr().err


def test_the_product_has_no_start_without_a_reason() -> None:
    assert gate.problems(gate.ALLOWED) == []

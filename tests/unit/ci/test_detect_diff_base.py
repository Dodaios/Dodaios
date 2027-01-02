"""The diff base of a CI run, from the real ``detect`` step in a real repository."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

ROOT = Path(__file__).resolve().parents[3]


def _run(repo: Path, *cmd: str, **env: str) -> str:
    identity = {
        f"GIT_{role}_{key}": value
        for role in ("AUTHOR", "COMMITTER")
        for key, value in (("NAME", "t"), ("EMAIL", "t@example.com"))
    }
    return subprocess.run(
        cmd,
        cwd=repo,
        env={**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, **identity, **env},
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    ).stdout.strip()


def _commit(repo: Path, name: str) -> str:
    (repo / name).write_text(name, encoding="utf-8")
    _run(repo, "git", "add", name)
    _run(repo, "git", "commit", "-q", "-m", name)
    return _run(repo, "git", "rev-parse", "HEAD")


def _diff_base(repo: Path, **env: str) -> str:
    """Run the step that decides the diff base and return what it hands on."""
    bash = shutil.which("bash")
    if bash is None or os.name == "nt":
        pytest.skip("the detect job runs in Bash on Linux")
    ci = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    step = next(s for s in ci["jobs"]["detect"]["steps"] if s.get("id") == "mode")
    output = repo / ".git" / "step-output"
    _run(
        repo,
        bash,
        "--noprofile",
        "--norc",
        "-eo",
        "pipefail",
        "-c",
        "python3() { :; }\n" + step["run"],
        **{
            **dict.fromkeys(step["env"], ""),
            "GITHUB_OUTPUT": str(output),
            "GITHUB_REF": "refs/heads/main",
            **env,
        },
    )
    return dict(line.split("=", 1) for line in output.read_text("utf-8").splitlines())["base"]


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _run(tmp_path, "git", "init", "-q", "-b", "main")
    _commit(tmp_path, "start.txt")
    return tmp_path


def test_a_pull_request_is_not_charged_with_what_main_merged_since(repo: Path) -> None:
    opened_on = _run(repo, "git", "rev-parse", "HEAD")
    _run(repo, "git", "checkout", "-q", "-b", "topic")
    head = _commit(repo, "mine.txt")
    _run(repo, "git", "checkout", "-q", "main")
    main = _commit(repo, "someone-else.txt")
    _run(repo, "git", "merge", "-q", "--no-ff", "-m", "test merge", "topic")

    base = _diff_base(repo, EVENT="pull_request", PR_BASE=opened_on, PR_HEAD=head)

    assert base == main
    assert _run(repo, "git", "diff", "--name-only", base, "HEAD") == "mine.txt"


def test_a_head_that_merged_main_itself_keeps_all_its_commits(repo: Path) -> None:
    """Checked out without GitHub's test merge, the first parent is the branch itself."""
    opened_on = _run(repo, "git", "rev-parse", "HEAD")
    _run(repo, "git", "checkout", "-q", "-b", "topic")
    _commit(repo, "mine.txt")
    _run(repo, "git", "checkout", "-q", "main")
    _commit(repo, "someone-else.txt")
    _run(repo, "git", "checkout", "-q", "topic")
    _run(repo, "git", "merge", "-q", "-m", "update from main", "main")
    head = _run(repo, "git", "rev-parse", "HEAD")

    assert _diff_base(repo, EVENT="pull_request", PR_BASE=opened_on, PR_HEAD=head) == opened_on


def test_a_merge_queue_group_keeps_the_queue_base(repo: Path) -> None:
    queue_base = _run(repo, "git", "rev-parse", "HEAD")
    _commit(repo, "queued.txt")

    assert _diff_base(repo, EVENT="merge_group", PR_BASE=queue_base) == queue_base
